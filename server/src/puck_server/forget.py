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
import hashlib
import hmac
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

from . import audio_archive, notebook, privlog, record, trace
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

    def asked(self) -> list[str]:
        """What was heard, and as the parsers, the model and the conversation were given it: without the "Hey Puck"
        in front (session._asked)."""
        from . import commands
        out = [self.heard]
        for without in (commands.strip_wake, commands.without_the_call):
            try:
                t = without(self.heard)
            except Exception:  # noqa: BLE001 -- the words as heard are still there
                continue
            if t and t not in out:
                out.append(t)
        return out

    def texts(self) -> list[str]:
        return [t for t in dict.fromkeys([*self.asked(), *self.said, " ".join(self.said), *self.searched,
                                          *(x for pair in self.pairs for x in pair), *self.learned]) if t.strip()]

    def near(self, at: datetime, s: float = NEAR_S) -> bool:
        return abs((at - self.at).total_seconds()) <= s

    def end(self) -> datetime:
        return max(self.until, self.at) if self.until is not None else self.at + timedelta(seconds=SPAN_S)

    def during(self, at: datetime, slack: float = 2) -> bool:
        return self.at - timedelta(seconds=slack) <= at <= self.end() + timedelta(seconds=slack)

    def label(self) -> str:
        return f"{self.at:%Y-%m-%d %H:%M:%S}" + (f", {self.device}" if self.device else "")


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

    def add(e: Exchange) -> None:
        for o in out:
            same = (o.turn == e.turn) if (o.turn and e.turn) else \
                (o.heard.strip() == e.heard.strip() and (o.near(e.at) or (o.until is not None and o.during(e.at))
                                                         or (e.until is not None and e.during(o.at))))
            if same:
                o.turn, o.audio, o.device = o.turn or e.turn, o.audio or e.audio, o.device or e.device
                o.said = o.said or e.said
                o.searched = sorted({*o.searched, *e.searched})
                o.at = min(o.at, e.at)
                ends = [x for x in (o.until, e.until) if x is not None]
                o.until = max(ends) if ends else None
                return
        out.append(e)

    # (a device only where it is known: the rich log's, Puck's own log's since 1.15 -- never the review's guess, the
    # device that connected last)
    for r in _rich_records(day):
        evs = [ev for ev in r.get("events", []) if isinstance(ev, dict)]
        heard = next((ev.get("text", "") for ev in evs if ev.get("kind") in ("heard", "dictated", "typed")), "")
        at = _parse_at(day, str(r.get("at", "")))
        if heard and at:
            add(Exchange(day, at, heard, [ev["text"] for ev in evs if ev.get("kind") == "say" and ev.get("text")],
                         str(r.get("device", "")), str(r.get("id", "")),
                         next((ev.get("file", "") for ev in evs if ev.get("kind") == "audio"), ""),
                         [ev["query"] for ev in evs if ev.get("kind") in ("search", "notes") and ev.get("query")],
                         until=_rich_end(r, at)))
    for e in record.read(day):
        if (at := _parse_at(day, e.get("at", ""))) is not None:
            add(Exchange(day, at, e["heard"], [str(s) for s in e.get("said") or []],
                         str(e.get("device", "")) if e.get("device_known") else "",
                         turn=str(e.get("turn", "")), audio=str(e.get("audio", "")),
                         searched=[str(s) for s in e.get("searches") or []]))
    try:
        from . import review
        for t in review.assemble(review.read_journal(day), day).turns:
            add(Exchange(day, t.at, t.heard, list(t.said), t.device if t.device_known else "", t.turn,
                         Path(t.audio).name if t.audio else "", list(t.searches), until=t.ended))
    except Exception as e:  # noqa: BLE001 -- the log is only one of the places it is found
        log.info("couldn't read the day's log for exchanges (%s): the record and the rich log are", type(e).__name__)
    return sorted(out, key=lambda e: e.at)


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
    return commands.parse_forget_last(commands.without_the_call(text)) is not None


class Unsure(Exception):
    """The last exchange can't be told to be the asking device's: nothing is deleted on a guess."""


def last(n: int = 1, device: str = "", today: date | None = None, before: datetime | None = None,
         asking: str = "") -> list[Exchange]:
    """The last n exchanges (of one device, if given), not counting the request to forget them: `asking`, the turn
    id of that request (by voice: whatever words it was said in), or -- without one -- the newest exchange if it is
    a way of asking that. Of one device: only an exchange known to be that device's; one whose device isn't known
    (Puck's log before 1.15, a record that doesn't say) raises Unsure rather than be taken, or passed over."""
    got: list[Exchange] = []
    skipped = False
    for day in [d for d in days_kept() if d <= (today or date.today())]:
        for e in reversed(exchanges(day)):
            if before is not None and e.at >= before:
                continue
            if asking and e.turn == asking:
                skipped = True   # the request itself
                continue
            if device and e.device and e.device != device:
                continue   # another device's, as is known
            if not got and not skipped and _is_forget_request(e.heard):
                skipped = True   # (asked from a computer: the request said just before, not what it meant)
                continue
            if device and not e.device:
                raise Unsure(e.label())
            got.append(e)
            if len(got) >= n:
                return got
    return got


def with_words(words: str, days: Iterable[date] | None = None) -> list[Exchange]:
    want = _norm(words)
    if not want:
        return []
    return [e for day in (days or days_kept()) for e in exchanges(day)
            if any(f" {want} " in f" {_norm(t)} " for t in (*e.asked(), *e.said))]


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

class Plain:
    """While deleting: each exchange's words, ids and recordings as they are -- searched for as text, fast. Never
    written down."""

    def __init__(self, gone: list[Exchange], recordings: dict[str, int] | None = None) -> None:
        self.texts = [e.texts() for e in gone]
        self.wins = [{w for t in texts for w in windows(t)} for texts in self.texts]
        self.ids = [{i for i in (e.turn, e.audio) if i and len(i) >= 12} for e in gone]
        self.recordings = recordings or {}     # sha256 of a recording's bytes -> which exchange
        # A run can only be in a text whose lower case holds its longest word: most files are passed over on that.
        self.anchors = {max(w.split(), key=len) for ws in self.wins for w in ws} | \
            {i.lower() for ids in self.ids for i in ids}

    def maybe(self, low: str) -> bool:
        return any(a in low for a in self.anchors)

    def hits(self, text: str) -> set[int]:
        flat = f" {_norm(text)} "
        return {i for i, ws in enumerate(self.wins) if any(f" {w} " in flat for w in ws)}

    def id_hits(self, text: str) -> set[int]:
        return {i for i, ids in enumerate(self.ids) if any(x in text for x in ids)}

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

    def __init__(self, fp: dict, key: bytes) -> None:
        self.key = key
        ex = fp.get("exchanges") or []
        self.wins = [set(e.get("windows", [])) for e in ex]
        self.ids = [set(e.get("ids", [])) for e in ex]
        self.sizes = {n for e in ex for n in e.get("sizes", ()) if isinstance(n, int) and SHORTEST <= n <= WINDOW}
        self.recordings = {h: int(i) for h, i in (fp.get("recordings") or {}).items()}

    def maybe(self, low: str) -> bool:
        return True   # (no word of it is kept to tell by: every file is read through)

    def hits(self, text: str) -> set[int]:
        words = _norm(text).split()
        if not self.sizes or len(words) < min(self.sizes):
            return set()
        hashed = {_h(self.key, " ".join(words[i:i + n])) for n in self.sizes for i in range(len(words) - n + 1)}
        return {i for i, ws in enumerate(self.wins) if ws & hashed}

    def id_hits(self, text: str) -> set[int]:
        hashed = {_h(self.key, t) for t in set(re.findall(r"[\w.\-]{12,}", text))}
        return {i for i, ids in enumerate(self.ids) if ids & hashed}

    def recording(self, raw: bytes) -> set[int]:
        if not self.recordings:
            return set()
        digest = _hb(self.key, raw)
        return {self.recordings[digest]} if digest in self.recordings else set()


# ── when a copy is one by right ──

_OWN_LINE = re.compile(r"(?:heard [\d.]+s of speech at -?[\d.]+ dBFS: |typed by .+?: |say: )", re.S)
_LOG_TEXT = re.compile(r"\d\d:\d\d:\d\d \w+ +[\w.]+: (.*)", re.S)
_REPORT_ENTRY = re.compile(r"\s*[-*]\s+\*\*(\d\d:\d\d:\d\d)\*\*\s+\"(.*?)\"")
_FACT = re.compile(r"^\s*[-*]\s+(?:\((?P<on>\d{4}-\d{2}-\d{2})\)\s*)?\S")


@dataclass
class Rules:
    """What is left behind, and what is there by right: in your own notebook; written before the exchange happened (so
    the same words said earlier, never a copy); or another exchange's own words, heard or said (said again)."""
    spans: list[tuple[datetime, datetime]]
    gone_turn: Callable[[str], bool]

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

    @classmethod
    def of(cls, gone: list[Exchange]) -> "Rules":
        turns = {e.turn for e in gone if e.turn}
        return cls([(e.at, e.end()) for e in gone], lambda t: t in turns)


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
        forms = {_norm(t) for e in gone for t in (*e.asked(), *(q for q, _ in e.pairs)) if _norm(t)}
        turns = {e.turn for e in gone if e.turn}
        # (from the day before: a turn begun just before midnight has its first lines in that day's files)
        first = min(min(e.day, e.at.date()) for e in gone) - timedelta(days=1)
        key = _secret()
        for day in sorted({e.day for e in gone}):
            _delete_recordings(day, [e for e in gone if e.day == day], gone, removed, key)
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
        removed.add("what Puck drafted from it and nobody approved (declined)", _from_drafts(gone, finder, forms, removed))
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
    from .skills._draft import is_draft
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
            d.update(why=why, heard=DELETED, alternative="")
            _replace(base / "fix.json", json.dumps(d, indent=1, ensure_ascii=False).encode("utf-8"))
            for p in (base / "before", base / "after"):
                shutil.rmtree(p, ignore_errors=True)
            for p in (base / "patch.diff", base / "notes.txt"):
                p.unlink(missing_ok=True)
            log.info("fix %s (%s): drafted from words deleted for good, and its copies of them gone", base.name,
                     d["state"])
            if d["state"] in ("failed", "undone"):
                out_of_code += 1
            else:
                n += 1
    removed.add("fixes that failed or were undone (their copies)", out_of_code)
    skills_dir, approvals = _skills_dirs()
    try:
        approved = json.loads(approvals.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        approved = {}
    for p in sorted(skills_dir.glob("*.py")) if skills_dir.is_dir() else []:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if p.stem in approved or not is_draft(text) or not _holds([text], finder, forms):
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
        if wish is not None:
            wishes.note(wish.key, "Declined", DRAFTED_FROM_DELETED)
        log.info("the draft %s: drafted from words deleted for good, so declined and deleted", p.stem)
        n += 1
    return n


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
        if not d.get("turn") and at is not None and any(
                e.at - timedelta(seconds=LOG_BEFORE_S) <= at <= e.end() + timedelta(seconds=LOG_AFTER_S)
                and (i in hit or _mentions(msg, e)) for i, e in enumerate(gone)):
            return None
        if not hit or (at is not None and at < min(gone[i].at for i in hit) - timedelta(seconds=2)) \
                or _own_log_message(msg):
            return line
        d["MESSAGE"], n = _redact(msg, grams)
        for e in gone:   # (an id or a recording's name, mentioned)
            for i in (e.turn, e.audio):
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
        heard = next((ev.get("text", "") for ev in d.get("events", []) if isinstance(ev, dict)
                      and ev.get("kind") in ("heard", "dictated", "typed")), "")
        if d.get("id") in turns or (at is not None and any(
                e.heard.strip() == str(heard).strip() and (not e.turn or not d.get("id")) and (e.near(at) or e.during(at))
                for e in gone)):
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
                e.heard.strip() == str(d.get("heard", "")).strip() and (not e.turn or not d.get("turn"))
                and (e.near(at) or e.during(at)) for e in gone)):
            return None
        if at is None or at < min(e.at for e in gone) - timedelta(seconds=2) or not finder.hits(line.decode("utf-8", "replace")):
            return line
        _, n = _scrub(d, grams, _record_own)
        return _dump(d) if n else line
    gone_n, changed = _rewrite_lines(p, change, worth=_could_hold(gone, turns, finder))
    removed.add("the record (exchanges)", gone_n)
    removed.add("the record (later exchanges that mentioned it)", changed)


def _delete_recordings(day: date, todays: list[Exchange], gone: list[Exchange], removed: Removed, key: bytes) -> None:
    folder = audio_archive.ARCHIVE_DIR / f"{day:%Y-%m-%d}"
    index = folder / "index.tsv"
    names = {e.audio: gone.index(e) for e in todays if e.audio}
    with audio_archive._lock:
        try:
            rows = index.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        except OSError:
            rows = []
        for row in rows[1:]:
            cells = row.rstrip("\n").split("\t")
            if len(cells) >= 6 and (at := _parse_at(day, cells[0])) is not None:
                for e in todays:
                    if (e.near(at, 30) or e.during(at, 30)) and _norm(e.heard) == _norm(cells[5]):
                        names.setdefault(cells[1], gone.index(e))
        for name, i in names.items():
            p = folder / Path(name).name
            try:
                raw = p.read_bytes()
                p.unlink()
            except OSError:
                continue
            removed.recordings[hashlib.sha256(raw).hexdigest()] = i
            removed.keyed_recordings[_hb(key, raw)] = i
            removed.add("recordings", 1)
        if rows and names:
            # (a row that isn't one -- empty, or cut short -- stays as it was)
            kept = [rows[0]] + [r for r in rows[1:] if not (len(r.split("\t")) > 1 and r.split("\t")[1] in names)]
            if len(kept) < len(rows):
                _replace(index, "".join(kept).encode("utf-8"))
                removed.add("the recordings' index (lines)", len(rows) - len(kept))


def _report_time(line: str, day: date | None) -> datetime | None:
    m = _REPORT_ENTRY.match(line)
    return datetime.combine(day, datetime.strptime(m[1], "%H:%M:%S").time()) if m and day else None


def _redact_report(p: Path, gone: list[Exchange], finder: Plain, rules: Rules) -> int:
    """The night's report quotes what was heard: its entry goes, with the lines that belong to it, and any other line
    with its words in it -- but another exchange's entry, quoting what that one heard, stays."""
    try:
        lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return 0
    day = _day_of(p)
    out, dropping, n = [], False, 0
    for line in lines:
        at = _report_time(line, day)
        hit = finder.hits(line) | finder.id_hits(line)
        quote = _REPORT_ENTRY.match(line)
        theirs = at is not None and quote is not None and any(
            e.during(at, 60) and _norm(quote[2]) in {_norm(t) for t in e.asked()} for e in gone)
        drop = theirs or (bool(hit) and not rules.kept(hit, at, own=quote is not None))
        if drop or (dropping and line.startswith("  ") and line.strip()):
            dropping = True
            n += 1
            continue
        dropping = False
        out.append(line)
    if n:
        _replace(p, "".join(out).encode("utf-8"))
    return n


_TEXT_FILES = (".md", ".txt", ".json", ".jsonl", ".tsv", ".csv")


def _from_pucks_notes(gone: list[Exchange], finder: Plain, grams: dict) -> int:
    """The other notes Puck writes into the notebook itself (_PUCKS_NOTEBOOK, but for the memory and the reports): a
    paper asked for in its words leaves the reading list, entry and all; any other run of its words in the papers'
    notes, the room's and the hearing checks' reports is taken out."""
    own = set().union(*(_own_texts(e) for e in gone)) if gone else set()
    n = 0
    for folder in ("papers", "puck-room", "puck-hearing"):
        root = notebook.NOTEBOOK_DIR / folder
        for p in sorted(root.rglob("*")) if root.is_dir() else []:
            if not p.is_file() or p.suffix.lower() not in _TEXT_FILES:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            k = 0
            if p.name == "reading-list.md":
                blocks = re.split(r"(?m)^(?=## )", text)
                left = [b for b in blocks if not (b.startswith("## ") and (m := re.search(r'^- Asked for: "(.*)"\s*$', b, re.M))
                                                  and (_norm(m[1]) in own or finder.hits(m[1])))]
                k, text = len(blocks) - len(left), "".join(left)
            lines = []
            for line in text.splitlines(keepends=True):
                line, m = _redact(line, grams)
                k += m
                lines.append(line)
            if k:
                _replace(p, "".join(lines).encode("utf-8"))
                n += k
    return n


def _strip(messages: list[dict], gone: list[Exchange], grams: dict | None = None) -> int:
    """The user's message and Puck's answers after it, out of one conversation's messages: a message that is the
    whole of what was heard (or of what was asked, the "Hey Puck" taken off), at its time where that is known -- never
    a message that only has those letters inside it. What went is kept on the exchange (its meaning-index keys)."""
    n, i = 0, 0
    while i < len(messages):
        m = messages[i]
        content = _norm(m.get("content") if isinstance(m.get("content"), str) else "")
        at = m.get("at")
        when = datetime.fromtimestamp(at) if isinstance(at, (int, float)) else None
        match = next((e for e in gone if content and content in {_norm(t) for t in e.asked()}
                      and (when is None or e.near(when, 120) or e.during(when, 120))), None) \
            if m.get("role") == "user" else None
        if match is not None:
            j = i + 1
            while j < len(messages) and messages[j].get("role") != "user":
                j += 1
            answer = " ".join(str(x.get("content")) for x in messages[i + 1:j] if isinstance(x.get("content"), str))
            match.pairs.append((str(m.get("content")), answer))
            n += j - i
            del messages[i:j]
            continue
        if grams and isinstance(m.get("query"), str):
            m["query"], _ = _redact(m["query"], grams)
        i += 1
    return n


def strip_conversations(gone: list[Exchange], live) -> int:
    """For the running server, on its own thread: out of its conversations in memory, which it writes down at once
    (live.write_conversations_now), so the file never has them again."""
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
        for heard in e.asked():
            keys.add(meaning._key(heard))
            for said in (e.said, [" ".join(e.said)]):
                keys.add(meaning._key(memory.as_searched({"heard": heard, "said": said})))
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


def users_own_texts(e: Exchange) -> set[str]:
    """What the user said in an exchange, normalised, as a fact learned from it names its source: as heard, as asked,
    as a command took it. Never what Puck said back: the dashboard's "delete for good" matched those too, and a fact
    whose source was "yes" took every exchange Puck had answered "Yes." in (the review, 2026-12-21)."""
    from . import commands
    out = set()
    for t in e.asked():
        out.add(_norm(t))
        try:
            cmd = commands.parse(t)
        except Exception:  # noqa: BLE001 -- the words themselves are still theirs
            cmd = None
        if cmd is not None and isinstance(getattr(cmd, "text", ""), str) and cmd.text:
            out.add(_norm(cmd.text))
    out.discard("")
    return out


def _own_texts(e: Exchange) -> set[str]:
    """An exchange's own words, normalised, as a fact learned from it names its source: as heard, as asked, as a
    command took them ("remember that the tips are in drawer two": "the tips are in drawer two"), and what was said
    back (whole, and as a correction quotes it: its first 200 characters)."""
    from . import commands
    out = set()
    for t in e.asked():
        out.add(_norm(t))
        try:
            cmd = commands.parse(t)
        except Exception:  # noqa: BLE001 -- the words themselves are still its own
            cmd = None
        if cmd is not None and isinstance(getattr(cmd, "text", ""), str) and cmd.text:
            out.add(_norm(cmd.text))
    said = " ".join(e.said)
    out |= {_norm(said), _norm(said[:200]), *(_norm(x) for x in e.said)}
    for q, a in e.pairs:
        out |= {_norm(q), _norm(a), _norm(a[:200])}
    return {x for x in out if x}


def _from_memory(gone: list[Exchange]) -> tuple[list[str], int]:
    """What the nightly memory learned from it (memory.py): each fact whose source is exactly one of its own texts
    (never one that only has some of its words in it: that is another exchange's), out of memory.md and memory-map.md,
    links.json and the memory's log. A fact they said to forget stays forgotten (memory.learn won't learn it again):
    where it holds the words, as a keyed hash. Each fact is kept on the exchange it came from (Exchange.learned), so
    that it is looked for, and taken out of Puck's own logs, with its words. Returns the facts, and how many places."""
    from . import memory
    if not memory.STATE_DIR.exists() and not memory.file().exists():
        return [], 0
    own = [_own_texts(e) for e in gone]

    def sources(words) -> set[int]:
        if not isinstance(words, list):
            return set()
        said = {_norm(w) for w in words if isinstance(w, str)}
        return {i for i, texts in enumerate(own) if said & texts}
    n = 0
    with memory._locked():
        facts, known = memory.read(), memory.links()
        log_path = memory.STATE_DIR / "log.jsonl"
        try:
            entries = log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            entries = []
        doomed: dict[str, set[int]] = {}
        for f in facts:
            if hit := sources(known.get(f.text, {}).get("from")):
                doomed[f.text] = hit
        for line in entries:
            d = _json_line(line)
            if d and isinstance(d.get("added"), str) and (hit := sources(d.get("from"))):
                fact = re.sub(r"^\s*-\s+(?:\(\d{4}-\d{2}-\d{2}\)\s*)?", "", d["added"]).strip()
                doomed[fact] = doomed.get(fact, set()) | hit
        if gone_facts := [f for f in facts if f.text in doomed]:
            facts = [f for f in facts if f.text not in doomed]
            memory._write(facts)
            memory._save_links({t: link for t, link in known.items() if t not in doomed}, facts)
            n += len(gone_facts)
        elif any(sources(link.get("from")) for link in known.values()):
            memory._save_links({t: link for t, link in known.items() if not sources(link.get("from"))}, facts)
            n += 1
        for fact, hit in doomed.items():
            for i in hit:
                gone[i].learned.append(fact)

        def about_it(d: dict) -> bool:
            texts = [str(v) for k, v in d.items() if k in ("added", "dropped", "forgotten", "instead_of")]
            return bool(sources(d.get("from"))) or any(t and t in s for t in doomed for s in texts)
        kept = [line for line in entries if not ((d := _json_line(line)) and about_it(d))]
        if len(kept) < len(entries):
            record.write_private(log_path, "".join(f"{line}\n" for line in kept))
            n += len(entries) - len(kept)
        # What they said to forget ("forget that ..."), never undone: kept, as a keyed hash where it holds the words
        finder = Plain(gone)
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
    with open(TOMBSTONES, "a", encoding="utf-8", opener=audio_archive.only_mine) as f:
        for e in gone:
            f.write(json.dumps({"day": f"{e.day:%Y-%m-%d}", "at": e.at.isoformat(timespec="seconds"),
                                "until": e.end().isoformat(timespec="seconds"),
                                "key": _h(key, f"{e.day:%Y-%m-%d}|{_norm(e.heard)}"),
                                **({"turn": _h(key, e.turn)} if e.turn else {})}) + "\n")


def forgotten(day: date, heard: str, at: datetime | None = None, turn: str = "") -> bool:
    """Was this exchange deleted? For the nightly jobs: a night that read the log before it went must not write it
    down again. By its id, or its words at its time."""
    try:
        lines = TOMBSTONES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    key = _secret(create=False)
    if key is None:
        return False
    words = _h(key, f"{day:%Y-%m-%d}|{_norm(heard)}")
    hturn = _h(key, turn) if turn else None
    for line in lines:
        t = _json_line(line)
        if not t:
            continue
        if hturn is not None and t.get("turn") == hturn:
            return True
        if t.get("day") != f"{day:%Y-%m-%d}" or t.get("key") != words:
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
_PUCKS_NOTEBOOK = ("memory.md", "memory-map.md", "puck-review", "puck-room", "puck-hearing", "papers")


def _yours(p: Path) -> bool:
    """A file of your own notebook (not one Puck writes into it)."""
    try:
        rel = p.relative_to(notebook.NOTEBOOK_DIR)
    except ValueError:
        return False
    return not rel.parts or rel.parts[0] not in _PUCKS_NOTEBOOK


def _why_yours(p: Path, rules: "Rules | None" = None) -> str:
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
    try:   # (a fix: what one you approved taught is Puck's own code, and its copies are for undoing it; before/,
        # after/ and the patch between them are copies of Puck's code, which holds what earlier fixes taught -- unless
        # this fix came from the words, and they went with it: _from_drafts)
        rel = p.resolve().relative_to(_fixes_dir().resolve())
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
    covered: set[int] = set()
    yours = _why_yours(p, rules)
    archive = (DATA_DIR / "archive") in p.parents   # (older installs' and benchmarks' material: Puck's, never kept by right)
    structured = p.suffix == ".jsonl" or p.suffix == ".tsv" or p.parent.name == "puck-review" or p.name == "memory.md"
    day = _day_of(p) or _day_of(p.parent)
    for n, line in enumerate(text.splitlines() or [text], 1):
        d = _json_line(line) if p.suffix in (".jsonl", ".json") else None
        if d is not None:
            strings = [_unescape(s) for _, s in _strings(d)]
            ids = set().union(*(finder.id_hits(s) for s in strings))
            hit = set().union(*(finder.hits(s) for s in strings))
        else:
            plain = _unescape(line)
            ids, hit = finder.id_hits(plain), finder.hits(plain)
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
        elif p.parent.name == "puck-review":
            kept = rules.kept(hit, _report_time(line, day), own=_REPORT_ENTRY.match(line) is not None)
        elif p.name == "memory.md" and (m := _FACT.match(line)) and not m["on"]:
            kept = "written by you in memory.md"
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
    return ""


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
                    "which": [{"when": f"{e.at:%Y-%m-%d %H:%M:%S}", "until": f"{e.end():%Y-%m-%d %H:%M:%S}",
                               "device": e.device} for e in gone]},
        "removed": removed.counts,
        "checked": {"places": [str(p) for p in places()], **read},
        "too_short": short,
        "fingerprints": f.keyed(key, removed.keyed_recordings),
        "left_behind": [x.__dict__ for x in left],
        "kept_elsewhere": [x.__dict__ for x in found if x.kept],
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
    p = RECEIPTS_DIR / f"{datetime.now():%Y-%m-%dT%H%M%S}-{secrets.token_hex(2)}.json"
    _replace_text(p, json.dumps(r, indent=1))
    return p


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
    finder = Keyed(fp, key)
    spans = []
    for w in r.get("deleted", {}).get("which", []):
        start = datetime.strptime(w["when"], "%Y-%m-%d %H:%M:%S")
        spans.append((start, datetime.strptime(w.get("until") or w["when"], "%Y-%m-%d %H:%M:%S")))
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
    """The answer to "forget what I just said"."""
    n = sum(r["removed"].values()) and len(r["removed"])
    places_ = f"{n} place{'s' if n != 1 else ''}"
    short = r.get("too_short", 0)
    count = r.get("deleted", {}).get("count", 1)
    if r["verdict"] == "gone":
        if not n:
            return "There was nothing of it to delete, and nothing of it is left."
        if short and short >= count:
            return (f"Deleted from {places_}. It was too short to look for by its words, so I looked for its "
                    "recording and its id instead, in every file I keep: neither is left.")
        return f"Deleted from {places_}, and I checked every file I keep: nothing of it is left."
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
             "review-flags",
             "body", "logs", "asr", "archive", "conversations.json", "protocol-runs.json", "voiceprint.json",
             "voiceprint_history.jsonl", "voiceprint.learned-*.json", "server.log"],
    "notebook": ["memory.md", "memory-map.md", "puck-review", "puck-room", "puck-hearing"],
}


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
    """"brain": everything in BRAIN; "factory": everything in the data folder and the notebook. The server must not
    be running (it would write its memory back). Receipts stay: they are the proof, and hold no words. Afterwards a
    reset mark (privlog.RESET_FILE, no words): the nightly jobs read nothing from before it -- else they would write
    the record back from a journal that still holds old lines."""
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
    else:
        targets = _expand(DATA_DIR, BRAIN["data"]) + _expand(notebook.NOTEBOOK_DIR, BRAIN["notebook"])
    outside = _links_out(targets)
    if outside:
        return {"verdict": "not done", "links_out": outside,
                "why": "these lead out of Puck's folders, and a reset deletes nothing outside them: move what they "
                       "point to into the data folder (or delete it yourself), then reset again. Nothing was deleted."}
    before: dict[str, str] = {}
    for t in targets:
        for p in _all_files(t):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if raw:   # (an empty file is no copy of anything: every empty file is the same)
                before[_shown(p)] = _hb(key, raw)
    for t in targets:
        _remove(t)
    _let_go()
    if level == "factory":
        _write_key(key)
    gone_hashes = set(before.values())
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
    from .config import _device_token
    req = urllib.request.Request(f"http://127.0.0.1:{port}/puck/local/forget", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Puck-Debug": "1",
                                          "Authorization": f"Bearer {_device_token()}"})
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
