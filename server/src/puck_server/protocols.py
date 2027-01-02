"""Protocols Puck can walk you through, one step at a time, hands free.

Plain markdown, one file per protocol, beside the lab notebook:

    ~/puck/notebook/protocols/agrobacterium-colony-pcr.md

    # Agrobacterium Colony PCR

    Screening of transformed bacterial colonies via PCR.

    - source: https://app.notion.com/p/your-page-id
    - tags: Bacteria, PCR, DNA
    - warning: Ethidium bromide is a mutagen: gloves, and the gel waste bin.

    ## Materials

    - Taq polymerase master mix
    - ...

    ## Steps

    ### Add 20 microlitres of master mix to each labelled tube
    The full paragraph from the protocol, word for word, as long as it needs to be.

    ### Heat at 95 degrees for 5 minutes to lyse the cells  [5 min]
    The full paragraph...

A step's heading is its **cue**: the one line Puck says out loud when you reach it, short enough
to hear with your hands in a hood. Everything under the heading is the step as written, spoken
only when you ask for it ("more", "read it all"). `[5 min]` at the end of a heading is that step's
timer, offered when you get there and started when you say so, never before: the clock should
start when the jar is on the shaker, not when you hear the step.

Nothing here reaches a language model. Cues are written once, when a protocol is imported, so a
step is the same words every time and arrives as fast as the file can be read.
"""

import difflib
import hashlib
import json
import logging
import os
import re
import tempfile
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .config import DATA_DIR
from .notebook import AS_SAVED, NOTEBOOK_DIR

log = logging.getLogger(__name__)

PROTOCOLS_DIR = Path(os.environ.get("PUCK_PROTOCOLS_DIR") or NOTEBOOK_DIR / "protocols")
RUNS_FILE = DATA_DIR / "protocol-runs.json"
# Away from it this long and the next "next" says where you are instead of moving: coming back the
# day after and skipping a step you never saw is the one mistake this must not make.
STALE_AFTER = timedelta(hours=4)

# "[5 min]", "[90 s]", "[2 hours]", "[1 hr 30 min]" at the end of a cue. Anything else in brackets
# is left in the cue and is not a timer ("[overnight]", "[until red callus forms]").
_UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
          "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
          "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600}
_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)", re.I)
_TRAILING_BRACKET = re.compile(r"\s*\[([^\[\]]+)\]\s*$")
_META = re.compile(r"^-\s*(source|tags|warning|note)\s*:\s*(.*)$", re.I)
# "1." or "step 3)" at the start of a cue, which its position already says. The (?!\d) matters:
# without it, "2.5 mL of master mix into each tube" lost its "2." and Puck said "5 mL" -- a
# tenfold dose, spoken as fact, from a heading anyone might reasonably write.
_STEP_NUMBER = re.compile(r"^\s*(?:step\s*)?\d{1,3}\s*[.):](?!\d)\s*", re.I)
MAX_TIMER_S = 24 * 3600


def _duration(text: str) -> int:
    """'5 min' -> 300. 0 when it isn't a plain duration, so the bracket stays part of the cue."""
    parts = _PART.findall(text.strip())
    if not parts or _PART.sub("", text, count=len(parts)).strip(" ,and"):
        return 0  # words we don't understand: not a duration
    seconds = 0.0
    for number, unit in parts:
        if unit.lower() not in _UNITS:
            return 0
        seconds += float(number) * _UNITS[unit.lower()]
    return int(seconds) if 0 < seconds <= MAX_TIMER_S else 0


@dataclass(frozen=True)
class Step:
    cue: str                 # what Puck says when you reach it
    text: str = ""           # the step as written, said only when asked for
    seconds: int = 0         # its timer, 0 for none

    @property
    def has_more(self) -> bool:
        """True when the full text says more than the cue already did."""
        return bool(self.text) and _plain(self.text) != _plain(self.cue)


@dataclass(frozen=True)
class Protocol:
    slug: str
    title: str
    description: str = ""
    source: str = ""
    tags: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    materials: tuple[str, ...] = ()
    equipment: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    steps: tuple[Step, ...] = ()
    path: Path | None = None

    def __len__(self) -> int:
        return len(self.steps)

    @property
    def timers(self) -> int:
        return sum(1 for s in self.steps if s.seconds)

    @property
    def marks(self) -> list[str]:
        """To know each step by when the file has been edited (now_at): of its cue, and none of its words."""
        return [hashlib.sha256(s.cue.encode()).hexdigest()[:12] for s in self.steps]


def _plain(text: str) -> str:
    """For comparing two pieces of writing: letters and digits, lower case."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def slug_for(title: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9]+", "-", ascii_.lower())).strip("-") or "protocol"


def parse(text: str, slug: str = "", path: Path | None = None) -> Protocol | None:
    """One protocol file. None when it has no title or no steps: a half-written file is not
    offered rather than read out as an empty protocol."""
    title, description = "", ""
    source, tags = "", []
    warnings, materials, equipment, notes = [], [], [], []
    steps: list[tuple[str, list[str]]] = []
    section = "head"

    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("# ") and not title:
            title = stripped[2:].strip()
            continue
        if stripped.startswith("## "):
            section = stripped[3:].strip().lower()
            continue
        if stripped.startswith("### "):
            section = "steps"
            steps.append((stripped[4:].strip(), []))
            continue
        if section == "steps" and steps:
            steps[-1][1].append(line)
            continue
        if not stripped:
            continue
        meta = _META.match(stripped)
        if meta:
            key, value = meta[1].lower(), meta[2].strip()
            if key == "source":
                source = value
            elif key == "tags":
                tags = [t.strip() for t in value.split(",") if t.strip()]
            elif key == "warning" and value:
                warnings.append(value)
            elif key == "note" and value:
                notes.append(value)
            continue
        item = stripped[2:].strip() if stripped.startswith(("- ", "* ")) else stripped
        if section in ("materials", "material", "reagents"):
            materials.append(item)
        elif section in ("equipment", "tools"):
            equipment.append(item)
        elif section in ("notes", "note"):
            notes.append(item)
        elif section == "head" and not description:
            description = stripped

    if not title or not steps:
        return None

    made = []
    for heading, body in steps:
        cue, seconds = heading, 0
        bracket = _TRAILING_BRACKET.search(cue)
        if bracket:
            seconds = _duration(bracket[1])
            if seconds:
                cue = cue[:bracket.start()].rstrip()
        cue = _STEP_NUMBER.sub("", cue).strip()
        text = "\n".join(body).strip()
        if not cue:
            # A heading that is only a number ("### 5.") leaves nothing to say. Dropping the step
            # would renumber every step after it, moving someone mid-protocol without a word, so
            # the step is kept and its first written line stands in as the cue.
            first = next((line.strip() for line in text.splitlines() if line.strip()), "")
            cue = first[:120].rstrip() or "(this step says nothing)"
        made.append(Step(cue=cue, text=text, seconds=seconds))

    if not made:
        return None
    return Protocol(slug=slug or slug_for(title), title=title, description=description,
                    source=source, tags=tuple(tags), warnings=tuple(warnings),
                    materials=tuple(materials), equipment=tuple(equipment), notes=tuple(notes),
                    steps=tuple(made), path=path)


def load(path: Path) -> Protocol | None:
    try:
        text = path.read_text(encoding="utf-8-sig", errors=AS_SAVED)
    except OSError:
        return None
    return parse(text, slug=path.stem, path=path)


def all_protocols(root: Path | None = None) -> list[Protocol]:
    """Every protocol on disk, by title. Re-read each time: editing a file needs no restart, and
    there are a couple of dozen small files."""
    folder = root or PROTOCOLS_DIR
    found = []
    try:
        paths = sorted(folder.glob("*.md"))
    except OSError:
        return []
    for path in paths:
        protocol = load(path)
        if protocol is not None:
            found.append(protocol)
    return sorted(found, key=lambda p: p.title.lower())


# Words that say "protocol" rather than which one, and so never pick one on their own.
_NOISE = re.compile(r"\b(?:the|a|an|my|our|protocol|protocols|procedure|steps?|for|of|on|to|with|"
                    r"please|run|start|begin|open|load|do)\b", re.I)


def _words(text: str) -> set[str]:
    """The words that pick a protocol out. Trailing stops go ("E. coli" heard as "E coli" has to
    match the same title), and single letters with them, since they carry no choice on their own."""
    split = re.split(r"[^a-z0-9.]+", _NOISE.sub(" ", text.lower()))
    return {w for w in (part.strip(".") for part in split) if len(w) > 1}


def find(name: str, root: Path | None = None,
         among: list[Protocol] | None = None) -> tuple[Protocol | None, list[Protocol]]:
    """Which protocol they mean. Returns (the one, []) when it is clear, (None, several) when more
    than one fits as well ("colony PCR" is two of them), and (None, []) when none does.

    Heard speech has no spelling to rely on, so this is word overlap, not a fuzzy string distance:
    every word they said that isn't filler has to be in the title."""
    protocols = among if among is not None else all_protocols(root)
    if not protocols:
        return None, []
    said = _words(name)
    if not said:
        return None, []

    exact = [p for p in protocols if _plain(p.title) == _plain(name)]
    if len(exact) == 1:
        return exact[0], []

    scored = []
    for p in protocols:
        title = _words(p.title)
        if not title:
            continue
        hits = said & title
        if not hits:
            continue
        # Every word they said must land, so "E. coli colony PCR" never matches the Agrobacterium
        # one.
        if hits != said:
            continue
        scored.append((len(title - said), p))
    if not scored:
        return None, []
    if len(scored) == 1:
        return scored[0][1], []
    # Several fit. The only one that may still win is the one whose whole title they said: "TSS
    # competent E. coli cell prep" is that protocol, not the "Ultra Fast" one that also contains
    # every word of it. Otherwise it is a real choice -- "colony PCR" is two protocols, and
    # picking the shorter title would start the wrong organism's -- so hand both back and ask.
    named = [p for extra, p in scored if extra == 0]
    return (named[0], []) if len(named) == 1 else (None, [p for _, p in scored])


# ---- where you are in one, kept across sessions and restarts ----------------------------------

@dataclass
class Run:
    """A protocol open at a step. These run for hours or days — bleach for 20 minutes, replate for
    a fortnight — so where you are outlives the conversation, the session and a server restart."""
    slug: str
    step: int = 1                 # 1-based
    started: str = ""             # ISO, when the protocol was opened
    touched: str = ""             # ISO, when a step last moved
    timer_at: int = 0             # the step whose timer has been started, 0 for none
    marks: list[str] = field(default_factory=list)   # the file's steps, as those numbers mean them (Protocol.marks)
    lost: bool = False            # the step they were on isn't in the file any more as it was, and nobody has said so

    @property
    def stale(self) -> bool:
        return _age(self.touched) > STALE_AFTER

    def touch(self) -> None:
        self.touched = datetime.now().isoformat(timespec="seconds")


def _age(stamp: str) -> timedelta:
    try:
        return datetime.now() - datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return timedelta(0)


def seconds_since(stamp: str) -> float:
    return max(0.0, _age(stamp).total_seconds())


def said_when(stamp: str) -> str:
    """"a moment ago", "yesterday": how long a protocol has been sitting where it is."""
    age = _age(stamp)
    if age < timedelta(minutes=2):
        return "a moment ago"
    if age < timedelta(hours=1):
        return f"{int(age.total_seconds() // 60)} minutes ago"
    if age < timedelta(hours=20):
        hours = int(age.total_seconds() // 3600)
        return "an hour ago" if hours == 1 else f"{hours} hours ago"
    try:  # by the calendar, so 46 hours ago is two days, not "yesterday"
        days = (datetime.now().date() - datetime.fromisoformat(stamp).date()).days
    except (TypeError, ValueError):
        days = max(1, age.days)
    return "yesterday" if days <= 1 else f"{days} days ago"


def now_at(was: list[str], now: list[str], step: int) -> tuple[int, bool]:
    """Where step number `step` of the file as it `was` is in it now, and True. When it isn't there as it was: the
    first that comes after what was done before it, and False. (Without `was`, from an older Puck, there is only the
    number to go by.)"""
    if not was or was == now:
        return min(step, len(now)), True
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, was, now, autojunk=False).get_opcodes():
        if i1 < step <= i2:
            in_place = tag == "equal" or i2 - i1 == j2 - j1   # (as many steps there as before: reworded, most likely)
            return j1 + step - i1 if in_place else min(j1 + 1, len(now)), tag == "equal"
    return len(now), False


class Runs:
    """Every device's open protocol, and where each one stopped last time, in one small file."""

    def __init__(self, path: Path | None = None):
        self.path = path or RUNS_FILE
        self._state: dict = {"open": {}, "last": {}}
        self._load()

    def _load(self) -> None:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("couldn't read %s (%s): starting with no open protocol", self.path, e)
            return
        # Both halves have to be dicts keyed by device. Anything else is thrown away rather than
        # kept: `open` is read on EVERY utterance, so a list here once made the whole assistant
        # answer "something went wrong" to everything, protocol or not.
        if isinstance(loaded, dict):
            opened, last = loaded.get("open"), loaded.get("last")
            self._state = {"open": opened if isinstance(opened, dict) else {},
                           "last": last if isinstance(last, dict) else {}}

    def _save(self) -> None:
        """Written whole, then renamed: a half-written file would lose everyone's place."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False,
                                             encoding="utf-8") as f:
                json.dump(self._state, f, indent=1)
                temp = Path(f.name)
            temp.chmod(0o600)
            temp.replace(self.path)
        except OSError as e:
            log.warning("couldn't save the open protocol: %s", e)

    def open(self, device: str) -> Run | None:
        """The run this puck has open, or None. Every field is checked: a step of "2", 0 or -1
        would otherwise reach `steps[run.step - 1]` and either raise or quietly read a different
        step from the one whose number Puck says out loud."""
        raw = self._state["open"].get(device)
        if not isinstance(raw, dict) or not isinstance(raw.get("slug"), str):
            return None
        try:
            run = Run(**raw)
        except TypeError:
            return None
        if not isinstance(run.step, int) or isinstance(run.step, bool) or run.step < 1:
            run.step = 1
        if not isinstance(run.timer_at, int) or isinstance(run.timer_at, bool):
            run.timer_at = 0
        for when in ("started", "touched"):
            if not isinstance(getattr(run, when), str):
                setattr(run, when, "")
        run.marks, run.lost = _marks(run.marks), run.lost is True
        return run

    def start(self, device: str, slug: str, step: int = 1, marks: list[str] | None = None) -> Run:
        now = datetime.now().isoformat(timespec="seconds")
        run = Run(slug=slug, step=step, started=now, touched=now, marks=marks or [])
        self._state["open"][device] = asdict(run)
        self._save()
        return run

    def put(self, device: str, run: Run, touch: bool = True) -> None:
        if touch:
            run.touch()
        self._state["open"][device] = asdict(run)
        self._save()

    def follow(self, device: str, run: Run, protocol: Protocol) -> bool:
        """The file may have been edited by hand since the step last moved: whether it was. The run is then at that same
        step wherever it is now. Its number alone went on to mean another one: with a step above it taken out, "next"
        passed over one that nobody had heard (2026-12-22)."""
        now = protocol.marks
        if run.marks == now and run.step <= len(now):
            return False
        edited = bool(run.marks) or run.step > len(now)
        step, known = now_at(run.marks, now, run.step)
        timer_at, there = now_at(run.marks, now, run.timer_at) if run.timer_at else (0, True)
        if edited:
            log.info("%r was edited: step %d of %d is now %d of %d%s", run.slug, run.step, len(run.marks), step,
                     len(now), "" if known else ", or isn't there as it was")
        run.step, run.lost, run.timer_at, run.marks = step, run.lost or not known, timer_at if there else 0, now
        self.put(device, run, touch=False)
        return edited

    def close(self, device: str, bookmark: bool = True) -> Run | None:
        """Stopping remembers the step, so starting the same protocol again offers it back.

        `bookmark=False` for a protocol that was *finished*: bookmarking the last step there had
        the next run open on the last step and skip the whole protocol, while saying they had
        "stopped" at something they had in fact completed. And where it was stopped once, before it was
        picked up and finished, is forgotten then: every later run began there (2026-12-22)."""
        run = self.open(device)
        if run is not None:
            where = self._state["last"].get(device)
            if not isinstance(where, dict):
                where = self._state["last"][device] = {}
            if bookmark:
                where[run.slug] = {"step": run.step, "marks": run.marks}
            else:
                where.pop(run.slug, None)
            self._state["open"].pop(device, None)
            self._save()
        return run

    def _left(self, device: str, slug: str) -> dict:
        where = self._state["last"].get(device)
        left = where.get(slug) if isinstance(where, dict) else None
        return left if isinstance(left, dict) else {"step": left}   # (a number alone, from an older Puck)

    def last_step(self, device: str, slug: str) -> int:
        step = self._left(device, slug).get("step")
        return step if isinstance(step, int) and not isinstance(step, bool) and step > 1 else 0

    def last_marks(self, device: str, slug: str) -> list[str]:
        """The file's steps as they were then, which last_step's number is one of."""
        return _marks(self._left(device, slug).get("marks"))


def _marks(kept) -> list[str]:
    return kept if isinstance(kept, list) and all(isinstance(m, str) for m in kept) else []


def timer_name(title: str, step: int, limit: int) -> str:
    """What a step's timer is called: "Colony Cracking step 2". A long title is cut, never the number:
    two steps of "Stable Transformation of Lettuce Leaf Disks" used to have timers of the same name."""
    tail = f" step {step}"
    return title[:limit - len(tail)].strip() + tail


# What the puck's font has no sign for, written with those it has. Left out, as all of it was until 2027-01-01, "10⁶ cells"
# stood there as "10 cells", "1·5 mL" as "15 mL", and "5 μM", with the Greek letter, as "5 M".
_PLAINLY = str.maketrans({"µ": "u", "μ": "u", "°": " deg ", "º": " deg ", "—": "-", "–": "-", "−": "-", "‐": "-", "‑": "-", "’": "'", "‘": "'",
                          "′": "'", "“": '"', "”": '"', "″": '"', "×": "x", "·": ".", "⋅": ".", "⁄": "/", "÷": "/", "±": "+/-", "≤": "<=", "≥": ">=",
                          "≈": "~", "∼": "~", "≠": " not ", "‰": " per mille", "→": "->", "™": "", "®": "", "©": "", "•": "-",
                          **{c: " " + unicodedata.normalize("NFKD", c).replace("⁄", "/") for c in "½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅐⅛⅜⅝⅞⅑⅒"}})
_RAISED = re.compile("[⁺⁻⁰¹²³⁴-⁹]+")


def _in_plain_signs(text: str) -> str:
    text = _RAISED.sub(lambda m: "^" + unicodedata.normalize("NFKC", m[0]), text).translate(_PLAINLY)
    out = []
    for c in unicodedata.normalize("NFKD", text).translate(_PLAINLY):   # (again: a ℃ is a ° and a C only now)
        if c.isspace() or 32 <= ord(c) < 127:
            out.append(c)
        elif (name := unicodedata.name(c, "")).startswith("GREEK "):    # "α-tubulin", "ΔG"
            out.append(name.split()[3].lower() if "SMALL" in name else name.split()[3].capitalize())
        elif unicodedata.category(c)[0] in "LNS" and ord(c) < 0x1F000:  # (not an accent, nor an emoji)
            out.append("?")
    return "".join(out)


def screen_text(cue: str, limit: int = 150) -> str:
    """A cue for the puck's screen: its font has the Latin glyphs, not every sign a protocol may
    carry, and a long cue is cut at a word rather than mid-word."""
    text = re.sub(r"\s+", " ", _in_plain_signs(cue)).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."
