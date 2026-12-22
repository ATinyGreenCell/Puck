"""Your machines: what Puck may reach beyond itself, each enrolled by you, each with what Puck may do there.

    tools/puck machines list | add | remove | try | pubkey       on the machine Puck runs on (__main__.py)
    tools/puck-enroll-computer NAME [USER@]HOST                 from another computer: puts Puck's agent on one

Two kinds of machine, reached two ways:

- **Instruments** -- an Opentrons OT-2, a Prusa (PrusaLink), an Elegoo resin printer (SDCP), a reShape incubator
  (reShape's cloud API) -- through the interface each already has (instruments.py), with the credentials it needs
  kept in <data>/machine-keys.json, readable by Puck's user only and never said, logged or shown.
- **Computers** -- through Puck's agent on them (tools/puck-agent), over SSH, with a key of Puck's own that can run
  that agent and nothing else: no shell, no forwarding, every call written down on the computer too. The machine
  Puck runs on is read where it is (computers.py).

**What Puck may do on each** is its scopes: "read" for every machine -- how it is, its job and how far along,
temperatures, what has failed -- "act" only where you said so (an OT-2's deck lights, pausing a print), and "start"
only on a printer you gave it to: starting a print you put in its queue (prints.py), asked for by voice on your own
watch, said back with its time and filament, and started only on the yes to "Is the bed clear?" that follows --
exactly the file that was described. Starting a run on an OT-2 is never offered. An act is said aloud before it is
done. "Stand down" stops every act and every start, and the nightly drafting of skills, until "stand up".

Said to Puck: "how's Jacques?", "what's the Prusa printing?", "how long left on Branzino?", "how's the print going?",
"how are my machines?", "how's the lab PC?", "turn on Jacques' lights", "pause the Prusa", "print the P4 case on the
Prusa", "what's waiting to print?", "stand down". Only the names
of machines you enrolled are listened for: with none enrolled, only "how are my machines?" (and "my printers", "my
computers", "my instruments"), "printer status", "stand down" and "stand up" are taken, and say there is nothing to
reach. A name is never taken bare ("what is labpc?" is a question), and "how long left on..." is a printer's only
(a timer called "incubator" is still asked about the way it always was).
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .. import commands
from ..config import DATA_DIR

log = logging.getLogger(__name__)

KINDS = ("opentrons", "prusalink", "elegoo", "reshape", "nanodrop", "computer", "box")
PRINTERS = ("prusalink", "elegoo")
SCOPES = ("read", "act", "start")
ID = re.compile(r"[a-z][a-z0-9_-]{0,30}")
ASK_S = 12.0            # one machine's answer, at most: someone is waiting
ACT_GRACE_S = 1.5       # between saying what Puck is about to do and doing it: time for "stop" to be said
MOST_IN_PROMPT = 12     # machines named in the model's rule about them (prompt_rule)
TEND_FIRST_S = 300.0    # after a start, the first look in on the machines that need it (tend)
TEND_EVERY_S = 6 * 3600.0   # and then every six hours: well inside an OT-2's ten days
MOST_TOLD = 7           # machines told about in one answer ("how are my machines?")


def machines_file() -> Path:
    return Path(os.environ.get("PUCK_MACHINES") or DATA_DIR / "machines.json").expanduser()


def keys_file() -> Path:
    return machines_file().with_name("machine-keys.json")


def ssh_dir() -> Path:
    return machines_file().with_name("machine-ssh")


def _stand_down_file() -> Path:
    return machines_file().with_name("stand-down")


@dataclass(frozen=True)
class Machine:
    id: str                              # "jacques": how files and commands name it
    called: str                          # as it is said: "Jacques", "the Prusa"
    kind: str                            # KINDS
    address: str = ""                    # "192.0.2.10:31950", "you@labpc", "" for the box Puck runs on
    scopes: tuple[str, ...] = ("read",)
    aliases: tuple[str, ...] = ()        # other names it answers to: "the OT-2", "the resin printer"
    extra: dict = field(default_factory=dict, compare=False)   # what its kind needs: a mainboard id, a group
    enrolled: str = ""

    def may(self, scope: str) -> bool:
        return scope in self.scopes

    @property
    def names(self) -> tuple[str, ...]:
        """Every name it answers to, as heard: lower case, without "the" in front."""
        out = []
        for name in (self.called, *self.aliases, self.id):
            words = _heard(name)
            if words and words not in out:
                out.append(words)
        return tuple(out)

    @property
    def said(self) -> str:
        """Its name at the start of a sentence."""
        return self.called[:1].upper() + self.called[1:]


def _heard(name: str) -> str:
    """A name as a sentence holds it once Puck has heard it: lower case, without "the" (skills.plain)."""
    from ..skills import plain   # (skills imports commands, which imports this module lazily)
    words = plain(name.replace("_", " "))
    return re.sub(r"^(?:the|my|our) ", "", words).strip()


# ---- the records ----

_cache: tuple[tuple, list[Machine]] | None = None


def _signature(path: Path) -> tuple:
    try:
        st = path.stat()
        return str(path), st.st_mtime_ns, st.st_size, st.st_ino
    except OSError:
        return str(path), None, None, None


def read() -> list[Machine]:
    """Every enrolled machine (a record that can't be read is left out, and the log says so)."""
    global _cache
    path = machines_file()
    seen = _signature(path)
    if _cache is not None and _cache[0] == seen:
        return list(_cache[1])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        log.error("couldn't read %s: %s", path, e)
        raw = {}
    out = []
    for mid, rec in (raw.items() if isinstance(raw, dict) else []):
        try:
            m = Machine(id=mid, called=str(rec["called"]), kind=str(rec["kind"]), address=str(rec.get("address", "")),
                        scopes=tuple(s for s in rec.get("scopes", ["read"]) if s in SCOPES),
                        aliases=tuple(str(a) for a in rec.get("aliases", [])), extra=dict(rec.get("extra", {})),
                        enrolled=str(rec.get("enrolled", "")))
        except (KeyError, TypeError, ValueError) as e:
            log.error("the machine %r in %s can't be read: %s", mid, path, e)
            continue
        if not ID.fullmatch(mid) or m.kind not in KINDS:
            log.error("the machine %r in %s isn't one Puck knows how to reach", mid, path)
            continue
        out.append(m)
    _cache = (seen, out)
    return list(out)


def _write_json(path: Path, data: dict, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(m: Machine) -> None:
    """Enrol a machine, or change one: its record (no secret in it)."""
    if not ID.fullmatch(m.id) or m.kind not in KINDS:
        raise ValueError(f"{m.id!r} ({m.kind}) isn't a machine Puck can keep")
    path = machines_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    raw[m.id] = {"called": m.called, "kind": m.kind, "address": m.address, "scopes": list(m.scopes),
                 "aliases": list(m.aliases), "extra": m.extra, "enrolled": m.enrolled or f"{date.today():%Y-%m-%d}"}
    _write_json(path, raw, 0o600)


def remove(mid: str) -> bool:
    """Forget a machine, and its secrets."""
    path = machines_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if raw.pop(mid, None) is None:
        return False
    _write_json(path, raw, 0o600)
    keys = _keys()
    if keys.pop(mid, None) is not None:
        _write_json(keys_file(), keys, 0o600)
    return True


def _keys() -> dict:
    try:
        raw = json.loads(keys_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def secret(mid: str) -> dict:
    """What a machine's interface needs to let Puck in (a password, a token): never said, logged or shown."""
    value = _keys().get(mid)
    return dict(value) if isinstance(value, dict) else {}


def set_secret(mid: str, values: dict) -> None:
    keys = _keys()
    keys[mid] = {k: str(v) for k, v in values.items()}
    _write_json(keys_file(), keys, 0o600)


def find(words: str) -> Machine | None:
    """The machine these words name: its id, what it is called, or one of its other names."""
    heard = _heard(words)
    return next((m for m in read() if heard in m.names or words == m.id), None)


# ---- standing down ----

def standing_down() -> bool:
    return _stand_down_file().exists()


def stand_down(on: bool) -> None:
    path = _stand_down_file()
    if on:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


# ---- what is said ----

_ALL = re.compile(r"(?:how are|how(?:'s| is) (?:everything|everyone)(?: with)?|check(?: on)?|what are|status of|"
                  r"what(?:'s| is) going on with) (?:all )?(?:of )?(?:my|our) "
                  r"(?P<which>machines|instruments|printers|computers)(?: doing| up to)?|"
                  r"(?P<which2>machine|printer|instrument|computer) status")
# (not "how long left on the print": a timer can be called "print", and that question was a timer's first)
_PRINT = re.compile(r"how(?:'s| is) (?:the|my) print(?: going| doing| coming along)?|how far along is (?:the|my) print|"
                    r"what(?:'s| is) printing")
_STAND_DOWN = re.compile(r"stand down")
_STAND_UP = re.compile(r"stand up|carry on with (?:the|my) machines|you can act again")
_PAUSE_PRINT = re.compile(r"pause (?:the|my) print")
# Starting a print: what is waiting, and asking for one (on a printer that may: the "start" scope, prints.py).
_PRINTS_WAITING = re.compile(r"what(?:'s| is| are) (?:waiting|ready|queued|lined up|staged) (?:to (?:be )?print(?:ed)?|"
                             r"for (?:the |my )?(?:printers?|prusa))|what (?:can|could) you print|"
                             r"what(?:'s| is) (?:queued(?: up)?|in (?:the |my )?(?:print )?queue)|"
                             r"what prints are (?:waiting|ready|queued)|(?:are there )?any prints (?:waiting|ready|queued)")
# (as heard: "Hey Puck, can you print please?" is "print" by the time it gets here -- skills.plain takes "can you" and
# "please" off -- and it was asked "What would you like me to print?" by the model, 2026-12-21)
_START_BARE = re.compile(r"(?:start|begin) (?:the |a |my )?print(?:ing)?(?: job)?|start printing(?: it)?|"
                         r"print(?: it| that| this)?")
_PRINT_WHAT = re.compile(r"(?:print|start printing|begin printing) (?P<what>.+)")


# What its kind of machine is called, after its name: "the Prusa printer" (2026-12-21: not understood).
_KIND_WORD = r"(?: (?:3d |three d |resin )?(?:printer|robot|machine|computer|incubator))?"


def _status_forms(name: str, kind: str) -> list[str]:
    n = rf"(?:the |my )?{name}{_KIND_WORD}"
    forms = [rf"how(?:'s| is| are) {n}(?: doing| going| like| looking)?",
             # "What's the status on Jacques?" (and on Bronzino, and on the Prusa printer) went to the model, which said
             # "I can't see Jacques from here" (2026-12-21)
             rf"(?:what(?:'s| is) )?(?:the )?status (?:on|of|for) {n}(?: right now| now)?",
             rf"what(?:'s| is) (?:going on|happening|new) with {n}",
             rf"(?:is|are) {n} (?:running|busy|free|done|finished|printing|idle|ok(?:ay)?|alive|up|on|working|still "
             rf"(?:running|printing|going))",
             rf"(?:check on|check|look at|status of|any news from) {n}",
             rf"{n}(?:'s|')? status",
             rf"what(?:'s| is) {n} (?:printing|running|making|doing|up to)",
             rf"how(?:'s| is) (?:the print on|the run on) {n}"]
    if kind in PRINTERS:   # (only a printer's: "how long left on the incubator" is a timer's question)
        forms.append(rf"how long (?:is )?left on {n}(?:'s print)?")
    return forms


def _can_forms(name: str) -> list[str]:
    """Asked what Puck can do with a machine: "Do you have control of my OpenTrons?" got the model's "No, I don't have
    control of your Opentrons" (2026-12-21), which it can't know either way."""
    n = rf"(?:the |my )?{name}{_KIND_WORD}"
    return [rf"(?:do you have|have you got) (?:control|access|a connection) (?:of|over|to|with) {n}",
            rf"(?:can|could) you (?:control|operate|run|reach|see|talk to|access|use|check) {n}",
            # ("can you" is taken off by the time it gets here: skills.plain. Said bare, "control the OT-2" gets the same
            # answer, which only says what Puck can do with it.)
            rf"(?:control|operate|run|reach|see|talk to|access|use) {n}",
            rf"do you (?:control|operate|run|see) {n}",
            rf"are you (?:connected|hooked up|linked) (?:to|with) {n}",
            rf"what (?:can|could) you do (?:with|on|to|for) {n}"]


# Names a machine also answers to for its kind, when it is the only one of that kind: "my OpenTrons" is Jacques.
# (the names a scientist calls them by, and as a recognizer may write them)
KIND_NAMES = {"opentrons": ("opentrons", "open trons", "open tron", "ot-2", "ot 2", "ot2", "ot two", "o t 2", "o t two",
                            "robot", "liquid handler", "pipetting robot"),
              "prusalink": ("prusa", "prusa printer", "mk4", "mk 4", "filament printer", "fdm printer"),
              "elegoo": ("elegoo", "resin printer", "saturn", "mars"),
              "reshape": ("reshape", "incubator"),
              "nanodrop": ("nanodrop", "nano drop", "nanodrop spectrophotometer", "spectrophotometer")}


def _names_for(machine: "Machine", known: list["Machine"]) -> tuple[str, ...]:
    """Its own names, then its kind's, when no other machine is of that kind."""
    if sum(k.kind == machine.kind for k in known) != 1:
        return machine.names
    return machine.names + tuple(n for n in KIND_NAMES.get(machine.kind, ()) if n not in machine.names)


# "What machines do you have?" "Which machines can you control?"
_WHICH = re.compile(r"(?:what|which) (?:machines|instruments|devices) (?:do you have|have you got|can you (?:see|reach|"
                    r"control|check|access|talk to)|are you connected to|do you (?:control|see))(?: access to)?|"
                    r"what (?:can you do|do you do) with (?:my|our) machines")


def _act_forms(name: str, kind: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}(?:'s|s|')?"
    if kind == "opentrons":
        return [(rf"(?:turn|switch|put) on {n} (?:deck )?lights?|(?:turn|switch) {n} (?:deck )?lights? on|"
                 rf"{n} (?:deck )?lights? on|lights? on (?:on|for) (?:the )?{name}", "lights_on"),
                (rf"(?:turn|switch|put) off {n} (?:deck )?lights?|(?:turn|switch) {n} (?:deck )?lights? off|"
                 rf"{n} (?:deck )?lights? off|lights? off (?:on|for) (?:the )?{name}", "lights_off")]
    if kind in PRINTERS:
        return [(rf"pause (?:the print on )?{n}(?: print)?", "pause")]
    if kind == "nanodrop":
        on = rf"(?:on|with|using) {n}"
        return [(rf"blank {n}|blank (?:it |the sample |this )?{on}|{n} blank|take a blank {on}", "blank"),
                (rf"measure {n}|measure (?:the |my |this )?(?:sample |dna |ds ?dna |double[- ]stranded dna )?{on}|"
                 rf"{n} measure(?: dna| the sample| ds ?dna)?", "measure"),
                (rf"measure (?:the |my |this )?rna {on}|{n} measure rna", "measure_rna"),
                (rf"measure (?:the |my |this )?(?:ss ?dna|single[- ]stranded dna) {on}|"
                 rf"{n} measure (?:ss ?dna|single[- ]stranded dna)", "measure_ssdna")]
    return []


def _start_forms(name: str) -> list[str]:
    """Asking a printer to start a print: "print the P4 case on the Prusa", "start a print on the Prusa"."""
    n = rf"(?:the |my )?{name}{_KIND_WORD}"
    return [rf"(?:start|begin) (?:a |the |my )?print(?:ing)?(?: job)? (?:on|with) {n}|{n},? (?:start|begin) "
            rf"(?:a |the )?print(?:ing)?|start {n}|start printing (?:on|with) {n}",
            rf"(?:print|start printing|begin printing|start|send) (?P<what>.+?) (?:on|to|with) {n}"]


# Said without a name, when only one machine could do it (a NanoDrop, its arm down on the sample, both hands busy).
_BARE_ACTS = {"nanodrop": [(r"blank|blank it|take a blank|blank (?:the )?nano ?drop", "blank"),
                           (r"measure|measure (?:it|this|that|the sample|my sample|dna|ds ?dna|double[- ]stranded dna)|"
                            r"measure (?:the |my )?(?:dna|ds ?dna) (?:sample|concentration)", "measure"),
                           (r"measure (?:the |my )?rna(?: sample| concentration)?|measure it as rna", "measure_rna"),
                           (r"measure (?:the |my )?(?:ss ?dna|single[- ]stranded dna)(?: sample)?", "measure_ssdna")]}


def parse(text: str) -> commands.Command | None:
    """A sentence about your machines, or None. With none enrolled, only "how are my machines?" and "stand down"
    (which says there is nothing to act on) are taken."""
    from ..routines import _INSIDE
    if _INSIDE.get():   # (a routine's step is never a machine's: acting on one isn't something a routine may do)
        return None
    from ..skills import plain
    said = plain(commands.strip_wake(text) or "")
    if not said or len(said) > 160:
        return None
    if _STAND_DOWN.fullmatch(said):
        return commands.Command("stand_down")
    if _STAND_UP.fullmatch(said):
        return commands.Command("stand_up")
    m = _ALL.fullmatch(said)
    if m is not None:
        return commands.Command("machine_all", text=(m["which"] or m["which2"] or "machines").rstrip("s") + "s")
    known = read()
    if _WHICH.fullmatch(said):
        return commands.Command("machine_can")
    if not known:
        return None
    if _PRINT.fullmatch(said) and any(k.kind in PRINTERS for k in known):
        return commands.Command("machine_all", text="printing")
    if _PAUSE_PRINT.fullmatch(said) and any(k.kind in PRINTERS for k in known):
        return commands.Command("machine_act", text="pause")   # (whichever printer is printing: speak() decides)
    starters = [k for k in known if k.kind in PRINTERS and k.may("start")]
    if starters and _PRINTS_WAITING.fullmatch(said):
        return commands.Command("machine_print_list")
    if len(starters) == 1:   # (no printer named: only when one printer may start prints)
        if _START_BARE.fullmatch(said):
            return commands.Command("machine_print", label=starters[0].id)
        hit = _PRINT_WHAT.fullmatch(said)
        if hit is not None:   # ("print the protocol" is no print: only a name of one that is waiting is taken,
            from . import prints   # or words for the one waiting, said with none waiting: "nothing is", not a search)
            if prints.means_the_one(hit["what"]) or \
                    prints.find(hit["what"], prints.waiting(starters[0].id, meta=False)) is not None:
                return commands.Command("machine_print", label=starters[0].id, text=hit["what"])
    for kind, forms in _BARE_ACTS.items():
        mine = [k for k in known if k.kind == kind]
        if len(mine) == 1:
            for pattern, action in forms:
                if re.fullmatch(pattern, said):
                    return commands.Command("machine_act", label=mine[0].id, text=action)
    for machine in known:
        for name in _names_for(machine, known):
            esc = r"\s+".join(re.escape(w) for w in name.split())
            for pattern, action in _act_forms(esc, machine.kind):
                if re.fullmatch(pattern, said):
                    return commands.Command("machine_act", label=machine.id, text=action)
            if machine.kind in PRINTERS:   # (any printer: one that may not start prints says so, not the model)
                for pattern in _start_forms(esc):
                    hit = re.fullmatch(pattern, said)
                    if hit is not None:
                        return commands.Command("machine_print", label=machine.id,
                                                text=hit.groupdict().get("what") or "")
            if any(re.fullmatch(p, said) for p in _status_forms(esc, machine.kind)):
                return commands.Command("machine_status", label=machine.id)
            if any(re.fullmatch(p, said) for p in _can_forms(esc)):
                return commands.Command("machine_can", label=machine.id)
    return None


# ---- names heard wrong ----

# How a name sounds, roughly, in letters (a key of its consonant sounds): what a speech recognizer keeps when it
# writes a name it doesn't know as a word it does -- "Jacques" was heard as "Jack" on the box, and the model, asked
# how "Jack" was doing, answered with another machine's numbers from earlier in the conversation (2026-12-20).
_SOUNDS = [(r"ques?$", "k"), (r"cq", "k"), (r"ck", "k"), (r"ph", "f"), (r"gh", ""), (r"th", "t"), (r"sch", "sk"),
           (r"sh", "s"), (r"ch(?=[rl])", "k"), (r"t?ch", "j"), (r"c(?=[eiy])", "s"), (r"c", "k"), (r"q", "k"),
           (r"x", "ks"),
           (r"dg", "j"), (r"g(?=[eiy])", "j"), (r"z", "s"), (r"wh", "w"), (r"^kn", "n"), (r"mb$", "m")]
_FOLD = str.maketrans("bdgvz", "ptkfs")   # (said with the voice or without, a recognizer mixes them up)


def sounds(words: str) -> str:
    """"Jacques" and "Jack" are both "jk"; "Branzino" and "Bronzino" "prnsn"."""
    s = re.sub(r"[^a-z0-9]", "", words.lower())
    if not s:
        return ""
    for pattern, sub in _SOUNDS:
        s = re.sub(pattern, sub, s)
    if not s:
        return ""
    first = "a" if s[0] in "aeiouy" else s[0]
    s = (first + re.sub(r"[aeiouyhw]", "", s[1:])).translate(_FOLD)
    return re.sub(r"(.)\1+", r"\1", s)


def _apart(a: str, b: str) -> int:
    """How many letters apart two keys are (Levenshtein)."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


_ARTICLE = re.compile(r"^(?:the|my|our) +")
_WORDS_FILE = Path(__file__).with_name("ordinary_words.gz")   # (SCOWL's English words: ordinary_words.LICENSE)
_NAMES_FILE = Path(__file__).with_name("known_names.gz")      # (the same list's names, places, days and months)
_LAB_TALK_FILE = Path(__file__).with_name("lab_talk.txt")     # (bench words no dictionary has: "oligo", "miniprep")
_LEAST_WORDS = 10_000   # (fewer, and the list didn't load: then nothing at all is matched by its sound)
_ordinary: frozenset[str] | None = None
_known: frozenset[str] | None = None
# What people say that no dictionary has ("the cent of ya" was taken for a name):
_SPOKEN = frozenset("ya yah yeah yep yup nope nah uh um er erm hmm mm mhm huh gonna wanna gotta kinda sorta lemme dunno "
                    "ok okay yo hey hiya cuz cos coz y'all ain't".split())


def _read_words(path: Path) -> set[str]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip()}
    except (OSError, EOFError, UnicodeDecodeError):
        log.exception("couldn't read %s: no machine's name will be matched by its sound", path.name)
        return set()


def ordinary_words() -> frozenset[str]:
    """English words, and Puck's lab words: what a machine named with them ("the box", "the robot") is never matched
    by the sound of. Read once (about 64,000 words; app.py has them read at the start); empty when the list can't be
    read."""
    global _ordinary
    if _ordinary is None:
        words = _read_words(_WORDS_FILE)
        if len(words) >= _LEAST_WORDS:
            words |= _SPOKEN
            try:
                from ..speech import lab_words
                words.update(w for phrase in lab_words() for w in re.findall(r"[a-z]+", phrase.lower()))
                words.update(w for phrase in lab_words(_LAB_TALK_FILE) for w in re.findall(r"[a-z]+", phrase.lower()))
            except Exception:  # noqa: BLE001 -- the English words alone still do
                log.exception("couldn't read the lab words")
        _ordinary = frozenset(words)
    return _ordinary


def known_words() -> frozenset[str]:
    """The ordinary words and the names a recognizer knows -- Jake, Saturday, Prussia: what it writes when it heard
    them, and so never a machine's name heard wrong. Empty when either list can't be read."""
    global _known
    if _known is None:
        ordinary, names = ordinary_words(), _read_words(_NAMES_FILE)
        _known = frozenset(ordinary | names) if len(ordinary) >= _LEAST_WORDS and len(names) >= 1000 else frozenset()
    return _known


def _name_like(words: str, heard: bool = False) -> bool:
    """Is there a name among these words: letters with a digit ("MK4"), or a word that isn't an ordinary one -- nor,
    for words `heard`, a known name? Never when the lists couldn't be read: then nothing can be told from a name."""
    plain_words = known_words() if heard else ordinary_words()
    if len(plain_words) < _LEAST_WORDS:
        return False
    for w in re.findall(r"[a-z0-9']+", words.lower()):
        w = w.removesuffix("'s").strip("'")
        if len(w) < 2 or not any(c.isalpha() for c in w):   # ("a", "I", "2": no name; the list starts at two letters)
            continue
        if any(c.isdigit() for c in w) or w not in plain_words:
            return True
    return False


def _spoken_names(m: Machine) -> list[str]:
    """The machine's names as said that a recognizer may get wrong: its name and aliases, without "the" or "my",
    leaving out those made of ordinary words ("the box", "the robot", "the resin printer": a recognizer gets those
    right) and its id (Puck's own: "box" sounds like "bugs")."""
    out = []
    for name in (m.called, *m.aliases):
        bare = _ARTICLE.sub("", name.lower()).strip()
        if bare and _name_like(bare):
            out.append(bare)
    return out


def _sounds_like(heard: str, whole: str = "", *, m: Machine) -> bool:
    """Do these words sound like one of the machine's own names (_spoken_names)? Only when they aren't ordinary words
    themselves -- "how's the strain doing?" is about a strain, and "is the press free?" about a press, whatever they
    sound like -- and closely: the same sounds for a short name, one sound off for a long one."""
    heard = _ARTICLE.sub("", heard.lower()).strip()
    whole = _ARTICLE.sub("", (whole or heard).lower()).strip()
    if not heard or len(heard) > 30:
        return False
    names = _spoken_names(m)
    if heard in names:   # (its own name, said without its "the": "how's Saturn doing?")
        return True
    if not _name_like(heard, heard=True) or not _name_like(whole, heard=True):
        return False
    key = sounds(heard)
    if len(key) < 2:
        return False
    for name in names:
        theirs = sounds(name)
        if len(theirs) >= 2 and (key == theirs or (min(len(key), len(theirs)) >= 4 and _apart(key, theirs) <= 1)):
            return True
    return False


_MARK = "SLOTMARK"   # (where a name goes in a pattern: each place a group of its own, a pattern may name it twice)


def _slotted(pattern: str) -> re.Pattern:
    count = iter(range(1, 100))
    return re.compile(re.sub(_MARK, lambda _: f"(?P<slot{next(count)}>[a-z0-9][a-z0-9' -]{{0,29}}?)", pattern))


def _slot(hit: re.Match) -> tuple[str, str]:
    """(the words in the name's place, and the same with the rest of the last word): the forms let a plural or a
    possessive end follow a name, so "pause the process" puts "proces" there -- a word no dictionary has -- where
    "process" was said."""
    for k, v in hit.groupdict().items():
        if k.startswith("slot") and v:
            end = hit.end(k)
            while end < len(hit.string) and hit.string[end] != " ":
                end += 1
            return v.strip(), hit.string[hit.start(k):end].strip()
    return "", ""


def sounds_like(text: str) -> tuple[commands.Command, str] | None:
    """When nothing took a sentence: (the machine command it would be, had a machine's name been heard right, and
    that command as it would be said), when the name in it sounds like exactly one machine's. Asked of what is left
    over only (session._guess_command): a question is answered, naming the machine first; an act is offered, and
    waits for a yes -- a mishearing never buys an action."""
    from ..skills import plain
    said = plain(commands.strip_wake(text) or "")
    known = read()
    if not said or len(said) > 160 or not known:
        return None
    found: dict[str, tuple[commands.Command, str]] = {}
    acting = not standing_down()
    for m in known:
        # (an act is offered only where a yes would get it done: never on a machine Puck may only look at, nor while
        # it stands down -- the review found both offered, then refused after the yes)
        for pattern, action in _act_forms(_MARK, m.kind) if acting and m.may("act") else []:
            hit = _slotted(pattern).fullmatch(said)
            if hit is not None and _sounds_like(*_slot(hit), m=m):
                offer = _SAID_BEFORE[action].format(m.called).removesuffix(".")
                offer = (offer.replace("Turning", "turn").replace("Pausing", "pause").replace("Blanking", "blank")
                         .replace("Measuring", "measure"))
                found.setdefault(m.id, (commands.Command("machine_act", label=m.id, text=action), offer))
        for pattern in _status_forms(_MARK, m.kind):
            hit = _slotted(pattern).fullmatch(said)
            if hit is not None and _sounds_like(*_slot(hit), m=m):
                found.setdefault(m.id, (commands.Command("machine_status", label=m.id), f"how {m.called} is"))
        for pattern in _can_forms(_MARK):
            hit = _slotted(pattern).fullmatch(said)
            if hit is not None and _sounds_like(*_slot(hit), m=m):
                found.setdefault(m.id, (commands.Command("machine_can", label=m.id), f"what I can do with {m.called}"))
    if len(found) != 1:   # (none, or two machines that sound alike: nothing is guessed)
        return None
    return next(iter(found.values()))


def prompt_rule() -> str:
    """The model's rule about your machines, for its prompt (tiiny_brain.system): it can't see them, so it never says
    how one is -- '' with none enrolled."""
    names = [m.called.strip() for m in read() if m.called.strip()]
    if not names:
        return ""
    if len(names) > MOST_IN_PROMPT:   # (the box reads the whole prompt again for every answer)
        names = names[:MOST_IN_PROMPT - 1] + ["others"]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    # (no "if you didn't catch which machine, ask": the model then took "how is Bob doing?" for a machine -- live,
    # 2026-12-21 -- and every other name is a person or a thing, not one of these)
    # (and a name that isn't one of them is a person or a thing: after a few machine questions, the model answered
    # "how is Sam doing?" with "I don't have a machine called Sam. Did you mean Jacques?" -- live, 2026-12-21)
    # (and asked "do you have control of my OpenTrons?" it said "No" -- live, 2026-12-21: Puck can check on them
    # and do a few safe things on some, by name)
    return (f"- Puck itself checks on its machines, {listed}, when the scientist asks about one of them by name; it can "
            "also do a few safe things on some of them. You can't see them: never say how one of them is or what it is "
            "doing, even from earlier in this conversation. Any other name is someone or something else, not one of "
            "these machines.")


# ---- what Puck does, and says ----

@dataclass
class Reading:
    lines: list[str]
    ok: bool = True
    busy: bool = False       # running or printing, paused included: what "how's the print going?" asks about
    printing: bool = False   # printing now: what "pause the print" may pause
    trouble: str = ""        # what is wrong, said even when only one line is ("how are my machines?")
    card: dict | None = None  # something to show as well (a NanoDrop's reading: self.screen.reading on the watch)
    # A printer's state in words every kind shares (alerts.py): printing, paused, attention, error, finished,
    # stopped, busy, idle; and the print's name and how far along it is, when it has one
    state: str = ""
    job: str = ""
    percent: int | None = None


def _adapter(kind: str):
    from . import computers, instruments, nanodrop
    return {"opentrons": instruments.OT2, "prusalink": instruments.PRUSA, "elegoo": instruments.ELEGOO,
            "reshape": instruments.RESHAPE, "nanodrop": nanodrop.NANODROP, "computer": computers.COMPUTER,
            "box": computers.BOX}[kind]


async def status(m: Machine, quiet: bool = False) -> Reading:
    """How a machine is, in sentences: never raises, never waits more than ASK_S. quiet: not written down (the
    printer alerts look every 20 s), not even when it can't be reached -- a printer switched off for the night was a
    warning a minute in Puck's log (the review, 2026-12-21); one that stops answering mid-print is an alert."""
    adapter = _adapter(m.kind)
    started = time.monotonic()
    try:
        reading = await asyncio.wait_for(adapter.status(m, secret(m.id)), ASK_S)
    except asyncio.TimeoutError:
        reading = Reading([f"{m.said} didn't answer in time."], ok=False)
    except Exception as e:  # noqa: BLE001 -- a machine in trouble costs one sentence
        (log.debug if quiet else log.warning)("couldn't read %s: %s: %s", m.id, type(e).__name__, str(e)[:200])
        reading = Reading([f"I couldn't reach {m.called} just now."], ok=False)
    (log.debug if quiet else log.info)("machine %s: status (%s, %.1f s)", m.id, "ok" if reading.ok else "no answer",
                                       time.monotonic() - started)
    return reading


def tend() -> dict[str, bool | None]:
    """Look in on the machines that need it, asking nothing of them: {id: answered well (True), answered with an error
    (False), not reached (None)}. Only OT-2s, so far. "Stand down" doesn't stop it: it acts on nothing.

    An OT-2's server keeps its images in a folder it makes empty in /tmp at every start -- Opentrons' own startup file
    sets the database's folder twice where it meant the images' once (since 2025-10, still so in v10.2.0) -- and the
    robot's system deletes anything in /tmp that nothing has read for ten days (systemd's tmp.conf; /tmp is mounted
    strictatime, and a folder's age is its newest read, birth or change). Once that folder is gone the robot's health
    check fails, every time, until the robot restarts: so Jacques was found after 15 idle days. Its
    health check reads that folder, so a look every few hours keeps it. Only from home: never to an address on some
    other network."""
    global _home
    from .. import homenet
    looked: dict[str, bool | None] = {}
    known = [m for m in read() if getattr(_adapter(m.kind), "tend", None) is not None]
    if not known:
        return looked
    if not homenet.always():
        _home = _home or homenet.Home()
        if not _home.at_home(homenet.current()):
            return looked
    for m in known:
        try:
            looked[m.id] = bool(_adapter(m.kind).tend(m))
        except Exception as e:  # noqa: BLE001 -- one machine away is no reason not to look in on the rest
            log.debug("machine %s: not reached while looking in (%s)", m.id, type(e).__name__)
            looked[m.id] = None
    return looked


_home = None   # (homenet.Home, for tend: the same rule the server goes by, saying once what it can't tell)
_SEEN = {True: "its health check answers", False: "its health check is failing", None: "it isn't answering"}


async def tend_forever() -> None:
    """tend(), off the event loop: TEND_FIRST_S after the start, then every TEND_EVERY_S, for as long as Puck runs.
    What it finds is logged when it changes (a failing check as a warning), not every six hours."""
    await asyncio.sleep(TEND_FIRST_S)
    last: dict[str, bool | None] = {}
    while True:
        try:
            looked = await asyncio.to_thread(tend)
            for mid, how in looked.items():
                if last.get(mid, True) != how:
                    (log.warning if how is False else log.info)("machine %s: %s (Puck looks in every %g hours)",
                                                                mid, _SEEN[how], TEND_EVERY_S / 3600)
            last = looked
        except Exception:  # noqa: BLE001 -- never a reason to stop looking in
            log.exception("couldn't look in on the machines")
        await asyncio.sleep(TEND_EVERY_S)


def _printers(known: list[Machine], readings: dict[str, Reading], flag: str) -> tuple[list[Machine], list[Machine]]:
    """(the printers whose reading says `flag`, the printers that couldn't be read): one that can't be read is never
    taken for one that isn't printing (an unreachable Prusa had Puck say nothing was printing: the review)."""
    printers = [m for m in known if m.kind in PRINTERS and m.id in readings]
    return ([m for m in printers if readings[m.id].ok and getattr(readings[m.id], flag)],
            [m for m in printers if not readings[m.id].ok])


async def speak(cmd: commands.Command, show=None, offer=None) -> AsyncIterator[str]:
    """What Puck says, and does, for a machine command. show(card), when given, is awaited with what an act has to
    show besides what is said (a NanoDrop's reading, for the watch's screen). offer(command, what), when given, is
    called with an act described and waiting for a yes (a print's start): the conversation keeps it, and once its
    question has been said to the end, the yes that follows is that command (Session._offer). Without it, nothing is
    offered, so nothing is started."""
    if cmd.kind == "stand_down":
        stand_down(True)
        log.info("standing down: no machine acts until stand up")
        yield ("Standing down. I won't act on any machine, or draft any skill, until you say stand up. I'll still "
               "tell you how they are.")
        return
    if cmd.kind == "stand_up":
        was = standing_down()
        stand_down(False)
        yield "Standing up: I can act on your machines again." if was else "I wasn't standing down."
        return
    known = read()
    if cmd.kind == "machine_all":
        which = cmd.text
        chosen = [m for m in known if which == "machines" or
                  (which in ("printers", "printing") and m.kind in PRINTERS) or
                  (which == "computers" and m.kind in ("computer", "box")) or
                  (which == "instruments" and m.kind not in ("computer", "box"))]
        if not chosen:
            yield ("I can't reach any machine yet: none is enrolled." if not known else
                   f"None of your {which} is enrolled.")
            return
        readings = dict(zip([m.id for m in chosen], await asyncio.gather(*(status(m) for m in chosen))))
        if which == "printing":
            busy, unknown = _printers(chosen, readings, "busy")
            if not busy:
                yield ("Nothing is printing right now." if not unknown else
                       f"I couldn't reach {' or '.join(m.called for m in unknown)}, so I can't say whether anything "
                       "is printing.")
                return
            chosen = busy
        for m in chosen[:MOST_TOLD]:
            reading = readings[m.id]
            line = reading.lines[0] if which != "printing" else " ".join(reading.lines[:2])
            yield f"{line} {reading.trouble}" if reading.trouble and reading.trouble not in line else line
        if len(chosen) > MOST_TOLD:
            yield f"And {len(chosen) - MOST_TOLD} more: ask me about each by name."
        return
    # (lower case: the parser gives a label back as it was said, "Jacques", and an id is always lower case)
    m = next((k for k in known if k.id == cmd.label.lower()), None) if cmd.label else None
    if cmd.kind == "machine_can":
        if cmd.label and m is None:
            yield "I don't know that machine any more."
            return
        chosen = [m] if m is not None else known
        if not chosen:
            yield "None of your machines is enrolled yet, so I can't reach any."
            return
        for k in chosen[:MOST_TOLD]:
            yield can_say(k)
        if len(chosen) > MOST_TOLD:
            yield f"And {len(chosen) - MOST_TOLD} more: ask me about each by name."
        if standing_down() and any(k.may("act") for k in chosen):
            yield "I'm standing down, though: I act on none of them until you say stand up."
        return
    if cmd.kind == "machine_status":
        if m is None:
            yield "I don't know that machine any more."
            return
        reading = await status(m)
        for line in reading.lines[:4]:
            yield line
        return
    if cmd.kind == "machine_act":
        if cmd.label and m is None:   # (offered, then gone before the yes: never "the print", whichever that is)
            yield "I don't know that machine any more."
            return
        async for line in _act(cmd, known, m, show):
            yield line
        return
    if cmd.kind == "machine_print_list":
        async for line in _waiting(known):
            yield line
        return
    if cmd.kind in ("machine_print", "machine_print_go"):
        if m is None:
            yield "I don't know that printer any more."
            return
        async for line in (_offer_print(cmd, m, offer) if cmd.kind == "machine_print" else _start_print(cmd, m)):
            yield line


# What Puck can do with a machine, by its kind and what it may do (scopes): never more than the adapters do.
_KIND_SAID = {"opentrons": "your OT-2", "prusalink": "your Prusa printer", "elegoo": "your resin printer",
              "reshape": "your incubator", "nanodrop": "your NanoDrop", "computer": "a computer of yours",
              "box": "the box I run on"}
_CAN_READ = {"opentrons": "check how it is and what it ran last", "prusalink": "check how it is and how far along a print is",
             "elegoo": "check how it is and how far along a print is", "reshape": "check how it is",
             "nanodrop": "check that it's plugged in and when it was blanked",
             "computer": "check how busy it is", "box": "check how busy it is"}
_CAN_ACT = {"opentrons": "switch its deck lights", "prusalink": "pause a print", "elegoo": "pause a print",
            "nanodrop": "blank it, and measure DNA, RNA or single-stranded DNA on it"}
_NEVER = {"opentrons": "I don't start runs on it.", "prusalink": "I don't start prints.", "elegoo": "I don't start prints."}
_CAN_START = {"prusalink": "start a print you put in its queue, once you tell me the bed is clear"}


def can_say(m: Machine) -> str:
    """"Jacques is your OT-2: I can check how it is and what it ran last, and switch its deck lights. I don't start
    runs on it." From its kind and its scopes: what the adapters (instruments.py) really do."""
    what = _KIND_SAID.get(m.kind, "one of your machines")
    can = _CAN_READ.get(m.kind, "check how it is")
    if m.may("act") and m.kind in _CAN_ACT:
        can += f", and {_CAN_ACT[m.kind]}"
    starts = m.may("start") and m.kind in _CAN_START
    if starts:
        can += f", and {_CAN_START[m.kind]}"
    never = "" if starts else _NEVER.get(m.kind, "")
    return f"{m.called[0].upper()}{m.called[1:]} is {what}: I can {can}." + (f" {never}" if never else "")


_SAID_BEFORE = {"lights_on": "Turning on {}'s lights.", "lights_off": "Turning off {}'s lights.",
                "pause": "Pausing the print on {}.", "blank": "Blanking {}.", "measure": "Measuring DNA on {}.",
                "measure_rna": "Measuring RNA on {}.", "measure_ssdna": "Measuring single-stranded DNA on {}."}


async def _act(cmd: commands.Command, known: list[Machine], m: Machine | None, show=None) -> AsyncIterator[str]:
    if m is None:   # "pause the print": the one printer that is printing, or Puck asks which
        printers = [k for k in known if k.kind in PRINTERS]
        readings = dict(zip([k.id for k in printers], await asyncio.gather(*(status(k) for k in printers))))
        busy, unknown = _printers(printers, readings, "printing")
        if not busy and unknown:
            yield (f"I couldn't reach {' or '.join(k.called for k in unknown)}, so I can't tell whether it's printing. "
                   "Say pause, then the printer's name, to try it anyway.")
            return
        if not busy:
            yield "Nothing is printing, so there's nothing to pause."
            return
        if len(busy) > 1:
            yield f"Both {' and '.join(k.called for k in busy)} are printing: which one? Say pause, then its name."
            return
        m = busy[0]
    action = cmd.text
    adapter = _adapter(m.kind)
    if action not in getattr(adapter, "ACTS", {}):
        yield f"That isn't something I can do on {m.called}."
        return
    if not m.may("act"):
        yield f"I may only look at {m.called}, not change anything on it. You can let me act on it with tools/puck."
        return
    if standing_down():
        yield "I'm standing down, so I won't. Say stand up to let me act on your machines again."
        return
    yield _SAID_BEFORE.get(action, "Doing that on {}.").format(m.called)   # (said before it is done)
    if action == "pause":   # (Puck's own pause is no alert: alerts.py)
        from . import alerts
        alerts.WATCHER.expect(m.id, "paused")
    # (and a moment to say "stop" in: the next line is asked for as soon as this one is made, so without this the act
    # ran while it was being announced -- the review. "Stop" cancels this answer, and the act with it.)
    await asyncio.sleep(ACT_GRACE_S)
    started = time.monotonic()
    try:
        reading = await asyncio.wait_for(adapter.act(m, secret(m.id), action), getattr(adapter, "ACT_S", ASK_S))
    except asyncio.TimeoutError:
        reading = Reading([f"{m.said} didn't answer in time, so I can't say whether it happened."], ok=False)
    except Exception as e:  # noqa: BLE001
        log.warning("couldn't %s on %s: %s: %s", action, m.id, type(e).__name__, str(e)[:200])
        reading = Reading([f"I couldn't reach {m.called}, so it didn't happen."], ok=False)
    log.info("machine %s: %s (%s, %.1f s)", m.id, action, "done" if reading.ok else "not done",
             time.monotonic() - started)
    if reading.card and show is not None:
        try:
            await show(reading.card)
        except Exception as e:  # noqa: BLE001 -- the screen is extra: what is said still gets said
            log.debug("couldn't show %s's reading: %s", m.id, e)
    for line in reading.lines[:3]:
        yield line


# ---- starting a print (the "start" scope) ----

def _may_start(m: Machine) -> str:
    """Why Puck won't start a print on this printer, or "" if it may."""
    if getattr(_adapter(m.kind), "start", None) is None:
        return f"I can't start prints on {m.called}."
    if not m.may("start"):
        return (f"I may not start prints on {m.called}. You can let me, with tools/puck machines scopes {m.id} "
                "read,act,start.")
    if standing_down():
        return "I'm standing down, so I won't. Say stand up to let me act on your machines again."
    return ""


async def _waiting(known: list[Machine]) -> AsyncIterator[str]:
    from . import prints
    jobs = await asyncio.to_thread(prints.waiting)
    if not jobs:
        yield "Nothing is waiting to print."
        return
    yield (f"{len(jobs)} prints are waiting:" if len(jobs) > 1 else "One print is waiting:")
    for job in jobs[:MOST_TOLD]:
        for_ = next((k.called for k in known if k.id == job.printer), "")
        yield f"{job.said}, {job.how_much()}" + (f", for {for_}." if for_ else ".")


async def _offer_print(cmd: commands.Command, m: Machine, offer) -> AsyncIterator[str]:
    """Said back, and offered: what it is, how long, how much filament, and "Is the bed clear?". Started only by the
    yes that follows (machine_print_go, carrying this file's hash)."""
    from . import prints
    why = _may_start(m)
    if why:
        yield why
        return
    jobs = await asyncio.to_thread(prints.waiting, m.id)
    if not jobs:
        yield f"Nothing is waiting to print on {m.called}. Put a sliced file in its queue with tools/puck machines stage."
        return
    job = prints.find(cmd.text, jobs)
    if job is None:
        names = " or ".join(j.called for j in jobs[:4])
        if prints.means_the_one(cmd.text):   # ("start a print on the Prusa", with more than one waiting)
            yield f"Which one? Waiting: {names}."
        else:
            yield f"Nothing called {cmd.text} is waiting. Waiting: {names}."
        return
    if offer is None:   # (no conversation to keep the question in: nothing is started without its yes)
        yield f"Ask me on your watch, and I'll start {job.called} on {m.called} once you say the bed is clear."
        return
    adapter = _adapter(m.kind)
    try:
        ok, why, note = await asyncio.wait_for(asyncio.to_thread(adapter.ready, m, secret(m.id), job), ASK_S)
    except asyncio.TimeoutError:
        ok, why, note = False, f"{m.said} didn't answer in time, so I won't start anything on it.", ""
    except Exception as e:  # noqa: BLE001
        log.warning("couldn't ask %s whether it can print: %s: %s", m.id, type(e).__name__, str(e)[:200])
        ok, why, note = False, f"I couldn't reach {m.called}, so I won't start anything on it.", ""
    if not ok:
        yield why
        return
    yield f"{job.said}: {job.how_much()}, on {m.called}." + (f" {note}" if note else "")
    yield "Is the bed clear? Say yes to start it."
    # Offered only now, once the question is asked: cut off before it (a tap, an alert), there is nothing a yes could
    # answer. (It was offered before the description, and a "yes" after a tap that cut it short started the print.)
    offer(commands.Command("machine_print_go", label=m.id, text=f"{job.name}@{job.sha}"),
          f"start {job.called} on {m.called}")
    log.info("machine %s: offered to print %s (%s)", m.id, job.name, job.sha)


async def _start_print(cmd: commands.Command, m: Machine) -> AsyncIterator[str]:
    """The yes to "Is the bed clear?": the file that was described, unchanged, on a printer that can still take it."""
    from . import prints
    why = _may_start(m)
    if why:
        yield why
        return
    name, _, sha = cmd.text.partition("@")
    job = await asyncio.to_thread(prints.get, name)
    if job is None or job.sha != sha:
        yield "That print changed, or left the queue, since I described it, so I didn't start it. Ask me again."
        return
    if job.printer not in ("", m.id):
        yield f"{job.said} is for another printer, so I didn't start it."
        return
    adapter = _adapter(m.kind)
    yield f"Starting {job.called} on {m.called}."   # (said before it is done, with a moment to say stop)
    await asyncio.sleep(ACT_GRACE_S)
    started = time.monotonic()
    loop, key = asyncio.get_running_loop(), secret(m.id)

    def send() -> Reading:
        """The start, and what follows from it, in its own thread to the end: once the upload is on its way nothing
        calls it back, so what was sent leaves the queue, and is watched for alerts, also when nobody waits for the
        answer any more -- "stop" said during the upload, an alert said over it, or a big file outlasting START_S.
        Done after the wait, both were skipped then, and the print started all the same (the review, 2026-12-21)."""
        reading = adapter.start(m, key, job)
        if reading.ok:   # (watched for alerts from now: alerts.py, on the event loop that looks)
            from . import alerts
            try:
                loop.call_soon_threadsafe(alerts.WATCHER.started, m.id, job.called)
            except RuntimeError:   # (Puck is stopping)
                pass
        if reading.ok or reading.trouble:   # (sent, at least: out of the queue, so it is never sent twice from here)
            try:
                prints.started(job)
            except OSError as e:
                log.warning("couldn't move %s out of the print queue: %s", job.name, e)
        return reading
    # (as long as the file takes to go up: START_S at least, more for a big one -- adapter.start_s)
    limit = adapter.start_s(job) if hasattr(adapter, "start_s") else adapter.START_S
    try:
        reading = await asyncio.wait_for(asyncio.to_thread(send), limit)
    except asyncio.TimeoutError:
        reading = Reading([f"{m.said} didn't answer in time, so I can't say whether it started. Ask me how it is."],
                          ok=False)
    except Exception as e:  # noqa: BLE001
        log.warning("couldn't start %s on %s: %s: %s", job.name, m.id, type(e).__name__, str(e)[:200])
        reading = Reading([f"I couldn't reach {m.called}, so it didn't start."], ok=False)
    log.info("machine %s: print %s (%s, %s, %.1f s)", m.id, job.name, job.sha, "started" if reading.ok else "not started",
             time.monotonic() - started)
    for line in reading.lines[:3]:
        yield line
    if reading.ok and job.minutes:
        from .instruments import _left
        yield f"About {_left(job.minutes * 60)} to go. Ask me how the print is going."


def spoken_names() -> tuple[str, ...]:
    """The machines Puck can reach, as said: for "what can you reach?" (situation.py)."""
    return tuple(m.called for m in read())
