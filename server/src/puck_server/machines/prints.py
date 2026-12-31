"""Prints waiting for a printer: sliced files put on the box for Puck to start when you ask, and only then.

    tools/puck machines stage FILE.bgcode --called "the P4 case" [--alias NAME ...] [--for PRINTER]
    tools/puck machines staged                       what is waiting
    tools/puck machines unstage NAME                 take one out of the queue

Each waits in <data>/prints/NAME.bgcode (or .gcode), with NAME.json beside it: what it is called, its other names,
which printer it is for. What Puck says about one -- how long it takes, how much filament, which filament, for which
nozzle -- is read from the file itself (PrusaSlicer writes it there for the printer), never from anything said.
Once started it moves to <data>/prints/started/, stamped with when: nothing is started twice from here. So does one
whose name another is staged under: a part sliced again takes the older slice's place (stage). One that was
sent and never heard of again (the connection broke, the printer didn't say) is in doubt: it stays where it is, marked
with when it was sent, and no longer waits (doubt). Asked for by name, Puck says so, and offers to send it again. It is
marked before the first byte goes, and until it is known what came of it: Puck may be restarted meanwhile (cut_short).

Starting one is the printer's "start" scope (machines/__init__.py): Puck names the file, its time and filament, asks
whether the bed is clear, and starts exactly that file -- the same bytes, by their hash -- on the yes that follows.

A big file holds the conversation while it goes up: Puck waits for the printer's answer as long as the upload takes
(up to the Prusa's start_s: some 12 minutes for 100 MB), "thinking", and nothing else can be asked meanwhile. Left so on
purpose (the decision, 2026-12-21): it is rare, and a tap frees the conversation. The tap stops the print too (since
2026-12-22; until then the upload went on, and the printer started what they had just stopped), as "stop", "cancel the
print" and "stand down" do: the upload ends there, and the file waits on. A watch out of range stops nothing: the upload
goes on, what was sent leaves the queue and is watched for alerts (machines._start_print), and if it didn't start, they
are told (machines.Act).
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

from .. import record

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
    r"(?:what|whatever|thing|one|1|print|file|job)(?:'?s| is| that(?:'?s| is))? "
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
    material: str = ""           # "PETG"; of more than one filament, "PLA and PETG"
    filaments: int = 1           # how many it uses
    nozzle: float | None = None  # mm; None too when its filaments go through different ones
    model: str = ""              # what it was sliced for: "MK4IS"
    sha: str = ""                # the file's bytes, as a key: what was described is what is started
    staged: str = ""
    sent: str = ""               # when it was sent, if nobody can say whether it started (doubt)
    going_to: str = ""           # ...or not yet: the printer its file is going up to
    replaced: tuple[str, str] = ("", "")   # the one whose place it took: its file's name, and when that was staged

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
         "grams": rb"filament used \[g\]\s*=\s*([0-9., ]+)",
         "material": rb"(?<![a-z_])filament_type\s*=\s*([A-Za-z0-9+_;\"-]+)",
         "nozzle": rb"(?<![a-z_])nozzle_diameter\s*=\s*([0-9.,]+)",
         "model": rb"(?<![a-z_])printer_model\s*=\s*([A-Za-z0-9+_.-]+)"}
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


def _numbers(text: str) -> list[float]:
    """"0.00, 11.20" -> [0.0, 11.2]; [] if one of them isn't a number."""
    try:
        return [float(n) for n in text.strip(" ,").split(",")]
    except ValueError:
        return []


def _filaments(grams: list[float], materials: list[str], nozzles: list[float]) -> dict:
    """What a print uses, of what PrusaSlicer gives for each filament the printer can hold: "0.00, 11.20" grams of
    "PLA;PETG". (The first of each was taken for all: "1 gram of PLA. The Prusa has PETG loaded: load PLA, then ask me
    again", for a print that is PETG alone -- a review, 2026-12-22.)"""
    used = [i for i, g in enumerate(grams) if g > 0]
    if not used:   # (no weights: all it names, if they differ)
        used = range(1 if grams or len(set(materials)) == 1 else len(materials))
    names = list(dict.fromkeys(materials[i] for i in used if i < len(materials)))
    through = {nozzles[i if i < len(nozzles) else 0] for i in used if nozzles}
    out = {"grams": round(sum(grams), 2), "filaments": len(used),
           "nozzle": through.pop() if len(through) == 1 else None,
           "material": ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)}
    return {k: v for k, v in out.items() if v}


def read_meta(path: Path) -> dict:
    """What PrusaSlicer wrote into a print file for the printer, and its hash: {minutes, grams, material, filaments,
    nozzle, model, sha}. Kept while the file is unchanged.

    The hash is of every byte (what is started is what was described), but what it says is looked for only in its
    head and its tail (SEARCHED_BYTES each), where PrusaSlicer writes it: a .bgcode's printer metadata block comes
    first, all of it within 6 kB of the start; a .gcode's numbers and settings are its last 16 kB (2.9.7's files, both
    kinds, 2026-12-21). Searched whole, a 100 MB file took 4.7 s to describe (the review)."""
    st = path.stat()
    key = record.looks(path, st)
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
        out[k] = minutes_of(value) if k == "minutes" else value
    if lists := {k: out.pop(k) for k in ("grams", "material", "nozzle") if k in out}:
        out |= _filaments(_numbers(lists.get("grams", "")), lists.get("material", "").replace('"', "").split(";"),
                          _numbers(lists.get("nozzle", "")))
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
    return [j for j in kept(printer, meta) if not j.sent]


def kept(printer: str = "", meta: bool = True) -> list[Staged]:
    """Every print in the queue's folder: those waiting, and those in doubt (.sent: sent to a printer, and nobody can
    say whether it started them). One in doubt doesn't wait, or a print that did start would be started again on top of
    itself; and it isn't lost either (a review, 2026-12-22)."""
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
        old = side.get("replaced") if isinstance(side.get("replaced"), list) else []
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
                     material=str(info.get("material") or ""), filaments=info.get("filaments", 1),
                     nozzle=info.get("nozzle"),
                     model=str(info.get("model") or ""), sha=info["sha"], staged=str(side.get("staged") or ""),
                     sent=str(side.get("sent") or ""), going_to=str(side.get("going_to") or ""),
                     replaced=(*map(str, old), "", "")[:2])
        if not printer or job.printer in ("", printer):
            out.append(job)
    return sorted(out, key=lambda j: (j.staged, j.name))


def _name_in(heard: str) -> str:
    return re.sub(r"\s+(?:file|print|job|g ?code|b ?g ?code)$", "", _heard(heard or ""))


def fits(heard: str, jobs: list[Staged]) -> list[Staged]:
    """Every print this name could mean: what it is called, an alias, its file's name."""
    return [j for j in jobs if _name_in(heard) in j.names]


def find(heard: str, jobs: list[Staged]) -> Staged | None:
    """The one print these words name: "it" / "the print" when only one is waiting, the one called so, or the only one
    that goes by it. None when it could be another as well: the first that fitted was taken, which was the older of two
    slices of a part (a review, 2026-12-22)."""
    if not means_the_one(heard):
        jobs = fits(heard, jobs)
        jobs = [j for j in jobs if _heard(j.called) == _name_in(heard)] or jobs
    return jobs[0] if len(jobs) == 1 else None


def get(name: str) -> Staged | None:
    return next((j for j in kept() if j.name == name), None)


def stage(src: Path, called: str, aliases: tuple[str, ...] = (), printer: str = "") -> Staged:
    """Copy a sliced file into the queue, with what it is called. One waiting there by that name, or in a file of that
    name, makes way for it, and goes to started/ with the printed ones: a part sliced again is another file (PrusaSlicer
    puts the time in its name), and of the two it was the older slice that Puck described and printed (a review,
    2026-12-22). Not one for another printer: that is a slice of its own."""
    src = Path(src)
    if src.suffix not in SUFFIXES:
        raise ValueError(f"{src.name}: only a sliced file ({' or '.join(SUFFIXES)}) can wait for a printer")
    if not NAME.fullmatch(src.name):
        raise ValueError(f"{src.name}: name it with letters, digits, dots, dashes and underscores only")
    if not called.strip():
        raise ValueError("say what it is called: --called \"the P4 case\"")
    sha = read_meta(src)["sha"]
    base = folder()
    base.mkdir(parents=True, exist_ok=True)
    dest = base / src.name
    tmp = dest.with_name(f".{dest.name}.tmp")
    shutil.copyfile(src, tmp)
    replaced = ("", "")
    for job in kept(meta=False):
        if job.path == dest and read_meta(dest)["sha"] == sha:
            continue   # (the very same file again: only what is said of it changes)
        same_part = _heard(job.called) == _heard(called) and (job.printer == printer or "" in (job.printer, printer))
        if job.name == dest.stem or same_part and not job.sent:
            _put_away(job)
            if not job.sent:
                replaced = (job.name, job.staged)
    os.replace(tmp, dest)
    for other in SUFFIXES:   # (one name, one file: a .gcode left beside a .bgcode would be two prints called the same)
        if other != dest.suffix:
            dest.with_suffix(other).unlink(missing_ok=True)
    side = {"called": called.strip(), "aliases": [a.strip() for a in aliases if a.strip()], "printer": printer,
            "staged": datetime.now().isoformat(timespec="milliseconds"),   # (the queue's order: to the millisecond)
            "replaced": replaced}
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


def _unchanged(job: Staged) -> bool:
    """Is the file in the queue under its name still this one? Not one staged again meanwhile."""
    try:
        return read_meta(job.path)["sha"] == job.sha
    except (ValueError, FileNotFoundError):   # (staged again, and too big to send; or gone)
        return False


def doubt(job: Staged, going_to: str = "") -> None:
    """Sent, and nobody can say whether it started: it stays in the queue's folder, and doesn't wait any more. going_to:
    its file is about to go up to this printer, so nobody can say yet."""
    _mark(job, datetime.now().isoformat(timespec="seconds"), going_to)


def waits_on(job: Staged) -> None:
    """Its file didn't go up after all, or the printer wouldn't have it: it is as it was before (which may be in doubt,
    from another time)."""
    _mark(job, job.sent)


def cut_short() -> list[Staged]:
    """At Puck's start: the prints whose files were going up as the last one ended, restarted for an update or killed.
    They waited on as if nothing had been, and nobody was told: one that did start would have been printed again (a
    review, 2026-12-22). In doubt from now on."""
    out = [get(job.name) or job for job in kept(meta=False) if job.going_to]
    for job in out:
        _mark(job, job.sent)
    return out


def _mark(job: Staged, sent: str, going_to: str = "") -> None:
    if not _unchanged(job):
        return
    from . import _write_json
    path = job.path.with_suffix(".json")
    try:
        side = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        side = {}
    side = side if isinstance(side, dict) else {}
    _write_json(path, {**side, "called": job.called, "sent": sent, "going_to": going_to}, 0o644)


def seen_on_a_printer(job_name: str) -> None:
    """A printer names this as the print it has on: if it was in doubt, it isn't any more -- it was started. (One whose
    file is only going up is seen to by what sends it.)"""
    for job in kept(meta=False):   # (as much of a name as a printer's reading keeps: instruments.py)
        if job.sent and not job.going_to and job.name[:60] == job_name:
            started(get(job.name) or job)


def started(job: Staged) -> Path | None:
    """Out of the queue once it is started: kept in started/, stamped, so it is never started twice from here. Only
    the file that was started: one staged again under its name while it went up (minutes, for a big one) went out of
    the queue with it, never printed (the review, 2026-12-21) -- that one stays, and None is returned."""
    if not _unchanged(job):
        return None
    return _put_away(job)


def _put_away(job: Staged) -> Path:
    """Into started/, stamped with when, and what it is called with it."""
    done = folder() / "started"
    done.mkdir(parents=True, exist_ok=True)
    at = time.time()
    while (dest := done / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(at))}-{job.path.name}").exists():
        at += 1   # (two of one name in a second: neither is lost)
    os.replace(job.path, dest)
    try:
        os.replace(job.path.with_suffix(".json"), dest.with_suffix(".json"))
    except FileNotFoundError:
        pass
    return dest
