"""Prints waiting for a printer: sliced files put on the box for Puck to start when you ask, and only then.

    tools/puck machines stage FILE.bgcode --called "the P4 case" [--alias NAME ...] [--for PRINTER]
    tools/puck machines staged                       what is waiting
    tools/puck machines unstage NAME                 take one out of the queue

Each waits in <data>/prints/NAME.bgcode (or .gcode), with NAME.json beside it: what it is called, its other names,
which printer it is for. What Puck says about one -- how long it takes, how much filament, which filament, for which
nozzle -- is read from the file itself (PrusaSlicer writes it there for the printer), never from anything said.
Once started it moves to <data>/prints/started/, stamped with when: nothing is started twice from here.

Starting one is the printer's "start" scope (machines/__init__.py): Puck names the file, its time and filament, asks
whether the bed is clear, and starts exactly that file -- the same bytes, by their hash -- on the yes that follows.

A big file holds the conversation while it goes up: Puck waits for the printer's answer as long as the upload takes
(up to the Prusa's start_s: some 12 minutes for 100 MB), "thinking", and nothing else can be asked meanwhile. Left so on
purpose (the decision, 2026-12-21): it is rare, and a tap frees the conversation -- the upload goes on, and what was
sent still leaves the queue and is watched for alerts (machines._start_print). Only the answer isn't said.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SUFFIXES = (".bgcode", ".gcode")
MOST_BYTES = 128 * 1024 * 1024      # a print file bigger than this isn't one Puck sends over the network
SEARCHED_BYTES = 1024 * 1024        # of its head, and of its tail: where what it says about itself is (read_meta)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
# Said for "the one that is waiting", when only one is (as heard: machines._heard writes "one" as "1").
_THE_ONE_SAID = {"", "it", "that", "that one", "this", "this one", "print", "the print", "file", "the file", "job",
            "the job", "next one", "the next one", "waiting one", "the waiting one", "one waiting", "the one waiting",
            "what's waiting", "what is waiting", "staged one", "the staged one", "queued one", "the queued one",
            "next print", "the next print", "waiting print", "the waiting print"}


# ...and said as a description of it: "print what is queued up" (2026-12-21: it went to a web search for print
# queues), "whatever's waiting", "the one in the queue". As heard: "one" written "1", no "the" in front.
_THE_ONE_RE = re.compile(
    r"(?:what|whatever|thing|one|1|print|file|job)(?:'s| is| that(?:'s| is))? "
    r"(?:waiting|queued|staged|ready|lined up|in (?:the |my )?(?:print )?queue)(?: up)?"
    r"(?: (?:to (?:be )?print(?:ed)?|for (?:the |my )?printer|on (?:the |my )?printer))?|"
    r"what (?:i|we) (?:have|'ve got|got) (?:waiting|queued|staged|lined up)(?: up)?|(?:print )?queue|"
    r"(?:queued|staged|waiting|next) (?:print|file|job|one|1|thing)")


def means_the_one(heard: str) -> bool:
    """"It", "the print", "that one", "what's queued": the one waiting, whichever it is."""
    global _the_one
    if _the_one is None:
        _the_one = {_heard(x) for x in _THE_ONE_SAID} | {""}
    words = _heard(heard or "")
    return words in _the_one or bool(_THE_ONE_RE.fullmatch(words))


_the_one: set[str] | None = None


def folder() -> Path:
    from . import machines_file
    return machines_file().with_name("prints")


def _heard(words: str) -> str:
    from . import _heard as heard
    return heard(words)


@dataclass(frozen=True)
class Staged:
    name: str                    # its file's name without the suffix: "p4nano_case_base_black"
    path: Path
    called: str                  # as it is said: "the P4 case"
    aliases: tuple[str, ...] = ()
    printer: str = ""            # the machine it is for; "" for any printer that may start prints
    minutes: int | None = None   # PrusaSlicer's estimate, normal mode
    grams: float | None = None
    material: str = ""           # "PETG"
    nozzle: float | None = None  # mm
    model: str = ""              # what it was sliced for: "MK4IS"
    sha: str = ""                # the file's bytes, as a key: what was described is what is started
    staged: str = ""

    @property
    def names(self) -> tuple[str, ...]:
        out = []
        for name in (self.called, *self.aliases, self.name.replace("_", " ").replace("-", " ")):
            words = _heard(name)
            if words and words not in out:
                out.append(words)
        return tuple(out)

    @property
    def said(self) -> str:
        return self.called[:1].upper() + self.called[1:]

    def how_much(self) -> str:
        """"28 minutes and 11 grams of PETG": what it will take, from the file."""
        parts = []
        if self.minutes is not None:
            from .instruments import _left
            parts.append(_left(self.minutes * 60))
        if self.grams is not None:
            parts.append(f"{max(1, round(self.grams))} gram{'s' if round(self.grams) != 1 else ''}"
                         + (f" of {self.material}" if self.material else ""))
        elif self.material:
            parts.append(self.material)
        return " and ".join(parts) or "I can't tell how long it takes"


# ---- what the file says about itself ----

_KEYS = {"minutes": rb"estimated printing time \(normal mode\)\s*=\s*([^\n\r;\x00]+)",
         "grams": rb"filament used \[g\]\s*=\s*([0-9.]+)",
         "material": rb"(?<![a-z_])filament_type\s*=\s*([A-Za-z0-9+_-]+)",
         "nozzle": rb"(?<![a-z_])nozzle_diameter\s*=\s*([0-9.]+)",
         "model": rb"(?<![a-z_])printer_model\s*=\s*([A-Za-z0-9+_-]+)"}
_meta_cache: dict[tuple, dict] = {}
# (read from the event loop's threads and the start's at once: a check, then a clear() from another thread, then the
# get, was a KeyError out of waiting() -- the review, 2026-12-21)
_meta_lock = threading.Lock()


def minutes_of(text: str) -> int | None:
    """"1d 2h 3m 4s", "27m 57s" -> whole minutes, rounded up; None if it isn't a duration."""
    got = re.findall(r"(\d+)\s*([dhms])", text)
    if not got:
        return None
    s = sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in got)
    return -(-s // 60)


def read_meta(path: Path) -> dict:
    """What PrusaSlicer wrote into a print file for the printer, and its hash: {minutes, grams, material, nozzle, model,
    sha}. Kept while the file is unchanged.

    The hash is of every byte (what is started is what was described), but what it says is looked for only in its
    head and its tail (SEARCHED_BYTES each), where PrusaSlicer writes it: a .bgcode's printer metadata block comes
    first, all of it within 6 kB of the start; a .gcode's numbers and settings are its last 16 kB (2.9.7's files, both
    kinds, 2026-12-21). Searched whole, a 100 MB file took 4.7 s to describe (the review)."""
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _meta_lock:
        kept = _meta_cache.get(key)
    if kept is not None:
        return kept
    if st.st_size > MOST_BYTES:
        raise ValueError(f"{path.name} is {st.st_size // 1_000_000} MB: more than Puck sends to a printer")
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        head = f.read(SEARCHED_BYTES)
        digest.update(head)
        while chunk := f.read(1 << 20):
            digest.update(chunk)
        f.seek(max(len(head), f.tell() - SEARCHED_BYTES))
        tail = f.read()
    out: dict = {"sha": digest.hexdigest()[:16]}
    for k, pattern in _KEYS.items():
        hit = re.search(pattern, head) or re.search(pattern, tail)
        if hit is None:
            continue
        value = hit.group(1).decode("ascii", "replace").strip()
        if k == "minutes":
            out[k] = minutes_of(value)
        elif k in ("grams", "nozzle"):
            try:
                out[k] = float(value)
            except ValueError:
                pass
        else:
            out[k] = value
    with _meta_lock:
        if len(_meta_cache) > 64:
            _meta_cache.clear()
        _meta_cache[key] = out
    return out


# ---- the queue ----

def waiting(printer: str = "", meta: bool = True) -> list[Staged]:
    """The prints waiting, oldest first; with `printer`, those for it or for any printer. meta=False: their names only,
    nothing read from the files themselves (no hash, no time or filament) -- for what is said (machines.parse), which
    runs on the event loop: a file just staged was read whole and searched there, 4.7 s for 100 MB, every
    conversation silent meanwhile (the review, 2026-12-21)."""
    base = folder()
    if not base.is_dir():
        return []
    out = []
    for path in sorted(base.iterdir()):
        if path.suffix not in SUFFIXES or not path.is_file() or not NAME.fullmatch(path.name):
            continue
        try:
            side = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            side = {}
        side = side if isinstance(side, dict) else {}
        try:
            info = read_meta(path) if meta else {"sha": ""} if path.stat().st_size <= MOST_BYTES else None
        except (OSError, ValueError):
            continue
        if info is None:
            continue
        job = Staged(name=path.stem, path=path,
                     called=str(side.get("called") or path.stem.replace("_", " ")),
                     aliases=tuple(str(a) for a in side.get("aliases") or () if isinstance(a, str)),
                     printer=str(side.get("printer") or ""), minutes=info.get("minutes"), grams=info.get("grams"),
                     material=str(info.get("material") or ""), nozzle=info.get("nozzle"),
                     model=str(info.get("model") or ""), sha=info["sha"], staged=str(side.get("staged") or ""))
        if not printer or job.printer in ("", printer):
            out.append(job)
    return sorted(out, key=lambda j: (j.staged, j.name))


def find(heard: str, jobs: list[Staged]) -> Staged | None:
    """The waiting print these words name: one of its names, or "it" / "the print" when only one is waiting."""
    if means_the_one(heard):
        return jobs[0] if len(jobs) == 1 else None
    words = re.sub(r"\s+(?:file|print|job|g ?code|b ?g ?code)$", "", _heard(heard or ""))
    return next((j for j in jobs if words in j.names), None)


def get(name: str) -> Staged | None:
    return next((j for j in waiting() if j.name == name), None)


def stage(src: Path, called: str, aliases: tuple[str, ...] = (), printer: str = "") -> Staged:
    """Copy a sliced file into the queue (replacing one of the same name), with what it is called."""
    src = Path(src)
    if src.suffix not in SUFFIXES:
        raise ValueError(f"{src.name}: only a sliced file ({' or '.join(SUFFIXES)}) can wait for a printer")
    if not NAME.fullmatch(src.name):
        raise ValueError(f"{src.name}: name it with letters, digits, dots, dashes and underscores only")
    if not called.strip():
        raise ValueError("say what it is called: --called \"the P4 case\"")
    base = folder()
    base.mkdir(parents=True, exist_ok=True)
    dest = base / src.name
    tmp = dest.with_name(f".{dest.name}.tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)
    for other in SUFFIXES:   # (one name, one file: a .gcode left beside a .bgcode would be two prints called the same)
        if other != dest.suffix:
            dest.with_suffix(other).unlink(missing_ok=True)
    side = {"called": called.strip(), "aliases": [a.strip() for a in aliases if a.strip()], "printer": printer,
            "staged": datetime.now().isoformat(timespec="milliseconds")}   # (the queue's order: to the millisecond)
    dest.with_suffix(".json").write_text(json.dumps(side, indent=1) + "\n", encoding="utf-8")
    job = get(dest.stem)
    if job is None:
        raise ValueError(f"{src.name} was copied but can't be read back")
    return job


def unstage(name: str) -> bool:
    """Take one out of the queue, by its name (as `staged` lists it). Only a name a print in the queue can have:
    "unstage ../machines" deleted <data>/machines.json (the review, 2026-12-21)."""
    if not NAME.fullmatch(f"{name}.gcode") or name.startswith("."):
        return False
    gone = False
    for suffix in (*SUFFIXES, ".json"):
        path = folder() / f"{name}{suffix}"
        if path.exists():
            path.unlink()
            gone = True
    return gone


def called_for(job_name: str) -> str:
    """What a print a printer is printing was called in the queue, by its file's name ("p4nano_case_base_black"):
    the last one of that name started from here, or ""."""
    stem = job_name.rsplit("/", 1)[-1]
    for suffix in SUFFIXES:
        stem = stem.removesuffix(suffix)
    done = folder() / "started"
    # (the stamp started() puts in front, exactly: "*-lid.json" was also "...-case-lid.json", the case's lid -- the
    # review, 2026-12-21. And escaped: a name from the printer may hold [ or *)
    try:
        found = sorted(done.glob("[0-9]" * 8 + "-" + "[0-9]" * 6 + f"-{glob.escape(stem)}.json"))
    except OSError:
        return ""
    for path in reversed(found):
        try:
            called = json.loads(path.read_text(encoding="utf-8")).get("called")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(called, str) and called.strip():
            return called.strip()
    return ""


def started(job: Staged) -> Path | None:
    """Out of the queue once it is started: kept in started/, stamped, so it is never started twice from here. Only
    the file that was started: one staged again under its name while it went up (minutes, for a big one) went out of
    the queue with it, never printed (the review, 2026-12-21) -- that one stays, and None is returned."""
    try:
        same = read_meta(job.path)["sha"] == job.sha
    except ValueError:   # (staged again, and too big to send: not the one started either)
        same = False
    if not same:
        return None
    done = folder() / "started"
    done.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = done / f"{stamp}-{job.path.name}"
    os.replace(job.path, dest)
    try:
        os.replace(job.path.with_suffix(".json"), dest.with_suffix(".json"))
    except FileNotFoundError:
        pass
    return dest
