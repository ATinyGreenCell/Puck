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
import contextlib
import contextvars
import gzip
import json
import logging
import os
import re
import tempfile
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from .. import commands, record
from ..config import DATA_DIR
from .kinds import NTH, kind_of, known_kinds

log = logging.getLogger(__name__)

PRINTERS = ("prusalink", "elegoo")
CYCLERS = ("simpliamp", "puckos")   # thermal cyclers: a run finishes (hours later) and the watch is told, as a print is
WATCHED = (*PRINTERS, *CYCLERS)   # the kinds the alert watcher looks in on in the background (alerts.look_once)
SCOPES = ("read", "act", "start")
ID = re.compile(r"[a-z][a-z0-9_-]{0,30}")
ASK_S = 12.0            # one machine's answer, at most: someone is waiting
ACT_GRACE_S = 1.5       # between saying what Puck is about to do and doing it: time for "stop" to be said
STOPS_IN_S = 8.0        # what is under way on a machine and told to stop has stopped by then, or Puck says it hasn't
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
    kind: str                            # what it is, and so who drives it (kinds.py)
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


@lru_cache(maxsize=256)   # (asked for each name of each machine, for every piece of every sentence)
def _heard(name: str) -> str:
    """A name as a sentence holds it once Puck has heard it: lower case, without "the" (skills.plain)."""
    from ..skills import plain   # (skills imports commands, which imports this module lazily)
    words = plain(name.replace("_", " "))
    return re.sub(r"^(?:the|my|our) ", "", words).strip()


# ---- the records ----

_cache: tuple[tuple, list[Machine]] | None = None


def _signature(path: Path) -> tuple:
    try:
        return record.looks(path)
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
        if not ID.fullmatch(mid) or m.kind not in known_kinds():
            log.error("the machine %r in %s isn't one Puck knows how to reach", mid, path)
            continue
        out.append(m)
    _cache = (seen, out)
    return list(out)


class Unreadable(ValueError):
    """One of these files has a slip in it: what, and that nothing was changed, for whoever gave the command."""


def to_change(path: Path) -> dict:
    """What is in one of these files, to be changed and written back. (One that couldn't be read counted as empty: with
    a comma missing in machines.json, the next "machines add" wrote it without the other machines. A review,
    2026-12-22.)"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        why = f"line {e.lineno}: {e.msg}"
    except (OSError, ValueError) as e:
        why = str(e)
    else:
        if isinstance(raw, dict):
            return raw
        why = "it isn't a { ... } of names"
    raise Unreadable(f"{path} can't be read ({why}). Nothing was changed: written anew, it would lose what is in it. "
                     "Put it right first.")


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
    if not ID.fullmatch(m.id) or m.kind not in known_kinds():
        raise ValueError(f"{m.id!r} ({m.kind}) isn't a machine Puck can keep")
    raw = to_change(machines_file())
    raw[m.id] = {"called": m.called, "kind": m.kind, "address": m.address, "scopes": list(m.scopes),
                 "aliases": list(m.aliases), "extra": m.extra, "enrolled": m.enrolled or f"{date.today():%Y-%m-%d}"}
    _write_json(machines_file(), raw, 0o600)


def remove(mid: str) -> bool:
    """Forget a machine, and its secrets."""
    raw, keys = to_change(machines_file()), to_change(keys_file())
    if raw.pop(mid, None) is None:
        return False
    _write_json(machines_file(), raw, 0o600)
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
    keys = to_change(keys_file())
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

# How one is asked to be, well or not: "Is the box well?" went to the web, as a search for its status, and "Is the Prusa
# broken?" to the model, which can't see it (with the real model, 2026-12-22).
_WELL = (r"(?:(?:still|all|doing|running|working|feeling|looking|really|very|quite) )*(?:well|fine|good|great|healthy|happy|"
         r"ok(?:ay)?|all ?right|alright|normal|properly|in (?:good|bad) (?:shape|health|order)|broken|down|off|offline|online|"
         r"reachable|connected|responding|stuck|dead|frozen|hung|crashed|sick|ill|unwell|in trouble|having (?:trouble|problems|issues))"
         r"(?: again| now| right now| today)?")
_AILS = (r"(?:is )?(?:there )?(?:anything|something|everything|a problem|any problems?|any trouble|trouble) "
         r"(?:(?:wrong|the matter|going on|ok(?:ay)?|all ?right|alright|fine|good|well) )?(?:with|on)|"
         r"any (?:problems?|trouble|issues) (?:with|on)|what(?:'?s| is) (?:wrong|the matter|the problem|the trouble) with")


def _wellness_forms(n: str) -> list[str]:
    return [rf"(?:is|are) {n} {_WELL}", rf"(?:{_AILS}) {n}", rf"how (?:well|healthy) (?:is|are) {n}(?: doing| running| working)?",
            rf"(?:does|do) {n} (?:still )?(?:work|run|respond|(?:feel|look|seem) {_WELL})"]


_THEM = r"(?:machines|instruments|printers|computers)"
_ALL = re.compile(rf"(?:how are|check(?: on)?|what are) (?:all )?(?:of )?(?:my|our) {_THEM}(?: doing| up to)?|"
                  # (with "the" only when asked how they are doing: "What are the instruments?" may be about a method,
                  # and "Check the computers." said to somebody else)
                  rf"(?:how|what) are (?:all )?(?:of )?the {_THEM} (?:doing|up to)|"
                  r"(?:how(?:'?s| is) (?:everything|everyone)(?: with)?|status of|what(?:'?s| is) going on with) "
                  rf"(?:all )?(?:of )?(?:my|our|the) {_THEM}(?: doing| up to)?|"
                  r"(?:machine|printer|instrument|computer) status|" +
                  "|".join(_wellness_forms(rf"(?:(?:all|any) )?(?:of )?(?:my|our|the) {_THEM}")))
_ALL_OF_WHICH = re.compile(r"machine|printer|instrument|computer")
# "Can you tell me which systems are online?" (2026-12-22: "I can't see the status of your systems right now.") Which
# of them answer, by name, and not how each one is. ("What's up?" is nobody's machine, and "What's online?" may be the web.)
_UP = r"(?:online|offline|on line|connected|reachable|up and running)(?: right now| now| at the moment)?"
_ONLINE = re.compile(rf"(?:what|which)(?: of)?(?: (?:my|our|the|your))? (?:{_THEM}|systems|devices) (?:are|is) (?:currently |still )?"
                     rf"(?:{_UP}|up(?: right now| now)?)|(?:what|who)(?:'?s| is) (?:(?:currently|still) (?:online|offline)|(?:online|offline) (?:right )?now)|"
                     rf"(?:is|are) (?:everything|all (?:of )?(?:my|our|the) (?:{_THEM}|systems)|(?:my|our|the) (?:{_THEM}|systems)(?: all)?) "
                     rf"(?:currently |still )?{_UP}")
# (not "how long left on the print": a timer can be called "print", and that question was a timer's first)
_PRINT = re.compile(r"how(?:'?s| is) (?:the|my) print(?: going| doing| coming along)?|how far along is (?:the|my) print|"
                    r"what(?:'?s| is) printing")
_STAND_DOWN = re.compile(r"stand down|(?:stop|halt) (?:all (?:of )?)?(?:the |my |your )?machines")
_STAND_UP = re.compile(r"stand up|carry on with (?:the|my) machines|you can act again")
# (the printer is the one that is printing: "Pause the printer." went to the model, which said that it had -- a review,
# 2026-12-22)
# ("our print", "the current print", and "stop print", as it is said in a hurry: a review, 2027-01-01)
_THE_PRINT = r"(?:(?:the|my|our|that|this) )?(?:(?:current|running|whole|3d|three d) )*(?:print(?: job)?|printer)"
_PAUSE_PRINT = re.compile(rf"pause {_THE_PRINT}|pause (?:the )?printing")
_CANCEL = r"(?:stop|cancel|abort|end|kill)"
_CANCEL_PRINT = re.compile(rf"{_CANCEL} {_THE_PRINT}|{_CANCEL} printing(?: it| that| this)?")
# Said while something is being done on a machine, or on its way to one: all of it
_EVERYTHING = re.compile(rf"(?:{_CANCEL}|halt) (?:everything|it all|all of it)(?: now)?")
# ...and the ways to say so that are only about a print while one is on its way to the printer (_STARTS): with the last
# part still on the plate, "Wait!" is one of them, and so is "No, don't!"
_CALL_OFF = re.compile(rf"(?:(?:oh|no|wait|actually|sorry|hold on|hang on)[,.!]? )*(?:wait|hold on|hang on|"
                       rf"(?:{_CANCEL}|don'?t|do not)(?: (?:print|start|send|upload)(?:ing)?)?(?: (?P<what>.+))?)")
_IT = ("", "it", "that", "this", "the file", "the upload", "file", "upload")
# Starting a print: what is waiting, and asking for one (on a printer that may: the "start" scope, prints.py).
_PRINTS_WAITING = re.compile(r"what(?:'?s| is| are) (?:waiting|ready|queued|lined up|staged) (?:to (?:be )?print(?:ed)?|"
                             r"for (?:the |my )?(?:printers?|prusa))|what (?:can|could) you print|"
                             r"what(?:'?s| is) (?:queued(?: up)?|in (?:the |my )?(?:print )?queue)|"
                             r"what prints are (?:waiting|ready|queued)|(?:are there )?any prints (?:waiting|ready|queued)")
# (as heard: "Hey Puck, can you print please?" is "print" by the time it gets here -- skills.plain takes "can you" and
# "please" off -- and it was asked "What would you like me to print?" by the model, 2026-12-21)
_START_BARE = re.compile(r"(?:start|begin) (?:the |a |my )?(?:next |waiting |queued )?print(?:ing)?(?: job)?|"
                         r"start printing(?: it)?|"
                         r"print(?: it| that| this)?")
_PRINT_WHAT = re.compile(r"(?:print|start printing|begin printing) (?P<what>.+)")


# What its kind of machine is called, after its name: "the Prusa printer" (2026-12-21: not understood), "the PCR box"
# (looked up online, 2026-12-31).
_KIND_WORD = r"(?: (?:3d |three d |resin )?(?:printer|robot|machine|computer|incubator|box|thing|unit))?"


def _status_forms(name: str, kind: str) -> list[str]:
    n = rf"(?:the |my )?{name}{_KIND_WORD}"
    forms = [rf"how(?:'?s| is| are) {n}(?: doing| going| like| looking)?",
             # "What's the status on Jacques?" (and on Bronzino, and on the Prusa printer) went to the model, which said
             # "I can't see Jacques from here" (2026-12-21)
             rf"(?:what(?:'?s| is) )?(?:the )?status (?:on|of|for) {n}(?: right now| now)?",
             rf"what(?:'?s| is) (?:going on|happening|new) with {n}",
             rf"(?:is|are) {n} (?:running|busy|free|done|finished|printing|idle|ok(?:ay)?|alive|up|on|working|still "
             rf"(?:running|printing|going))",
             # (after a freeze: "Did Jacques stop?" went to the model, which can't see him)
             rf"(?:is|are) {n} (?:still )?(?:paused|stopped|frozen|moving|standing(?: still)?|held)(?: now)?",
             # (and "Have Jacques pause." is no question)
             rf"(?:(?:did|has) {n} (?:really )?(?:stop|pause|freeze|finish)|(?:did|has|have) {n} (?:really )?(?:stopped|paused|frozen?|finished))"
             rf"(?: yet| now| moving| printing| running)?",
             rf"(?:check on|check|look at|status of|any news from) {n}",
             rf"{n}(?:'?s|')? status",
             rf"what(?:'?s| is) {n} (?:printing|running|making|doing|up to)",
             rf"how(?:'?s| is) (?:the print on|the run on) {n}",
             # How long it still takes: "When's the Branzino done?" went to the model, which can't see it (2027-01-01). Not "how long does
             # Jacques take", nor "... for a plate": that is about what it does.
             rf"when(?:'?s| is|'?ll| will) {n} (?:be )?(?:done|finished|ready|free|through|over)(?: with (?:it|this|that|the (?:print|run)))?",
             rf"when (?:will|does) {n} finish", rf"(?:is|are) {n} (?:nearly|almost|about|close to|anywhere near) (?:done|finished|ready|there|through|being done)",
             rf"how much (?:longer|more time) (?:(?:does|will) {n} (?:still )?(?:need|take|be)|(?:on|for|with) {n})",
             rf"how (?:long|much (?:longer|time)) (?:will {n} (?:still )?(?:take|need|be)|does {n} (?:still (?:need|have)|need still|have to go))(?: still)?",
             rf"(?:when(?:'?s| is|'?ll| will)|is|how long (?:until|till|before)) (?:the|my) (?:print|run) on {n} (?:is |be )?(?:still going|done|finished|over|through|ready)",
             rf"how (?:long|much)(?: time)? (?:is |does )?(?:left (?:on|for|of) )?(?:the|my) (?:print|run) on {n}(?: (?:have|got|still need))?(?: left)?",
             *_wellness_forms(n)]
    if kind in PRINTERS:   # (only a printer's: "how long left on the incubator" is a timer's question)
        forms.append(rf"how long (?:is )?left on {n}(?:'s print)?")
    return forms


def _part_forms(part: str, names: str, alone: bool) -> list[str]:
    """"How hot is the lid right now?", "what temp is the block sitting at", "is the bed on the Prusa still warm": how warm a
    part of a machine is. alone: it is the only one that has such a part, so that nobody needs to name it. (Typed, "whats the
    lid temperature" was looked up online: 2026-12-31.)"""
    its = r"(?:the |its |my )?(?:pcr |print |heated (?!block))?" + part   # (a heat block, or a heated one, is a machine of its own)
    named = rf"(?:(?:the |my )?(?:{names})(?:'?s|')? (?:heated |print )?{part}|{its} (?:on|of|in|at) (?:the |my )?(?:{names}))"
    p = rf"(?:{named}|{its})" if alone else named
    now = r"(?: (?:right now|now|currently|at the moment|still|yet))*"
    warmth = r"temp(?:erature)?"
    return [rf"how (?:hot|warm|cold|cool)(?:'?s| is) {p}{now}",
            rf"how(?:'?s| is) {p}(?: doing| looking)?{now}",
            rf"(?:what|which) {warmth}(?:'?s| is) {p}(?: (?:sitting|holding|standing|running))?(?: at)?{now}",
            rf"(?:what(?:'?s| is) )?(?:the )?{warmth} (?:of|on|for|in|at) {p}{now}",
            rf"(?:what(?:'?s| is) )?{p}(?:'?s)? {warmth}{now}",
            rf"what(?:'?s| is) {p} (?:(?:sitting|holding|standing|running) )?at{now}",
            rf"is {p} (?:(?:still|already|too|even) )*(?:hot|warm|cold|cool|(?:heat|warm|cool)(?:ed|ing)(?: up| down)?|"
            rf"(?:up to|at) {warmth})(?: enough)?{now}",
            rf"(?:has|did) {p} (?:heat|warm|cool)(?:ed)?(?: up| down| off)?(?: enough)?{now}"]


def part_named_in(text: str) -> str:
    """The one part of a machine a sentence names, where no other machine here has one, with whose it is: "the SimpliAmp's
    lid". "" for none, or for several."""
    known, words = read(), _heard(text)
    found = {(m.called, p) for m in known for p in known_kinds()[m.kind].parts if re.search(rf"(?<!heat )(?<!ice )\b{p}\b", words)
             and sum(p in known_kinds()[k.kind].parts for k in known) == 1}
    return next(f"{called}'s {part}" for called, part in found) if len(found) == 1 else ""


def _part_asked_about(said: str, known: list["Machine"]) -> commands.Command | None:
    for part in dict.fromkeys(p for m in known for p in known_kinds()[m.kind].parts if re.search(rf"\b{p}\b", said)):
        having = [m for m in known if part in known_kinds()[m.kind].parts]
        for m in having:
            names = "|".join(re.escape(n) for n in _names_for(m, known))
            if any(_compiled(p).fullmatch(said) for p in _part_forms(part, names, len(having) == 1)):
                return commands.Command("machine_status", label=m.id, text=part)
    return None


# What its kind is called, and is something else when it is said without "the": a method, and two planets. "What can I do with
# PCR?" was told what Puck does on the cycler (a review, 2027-01-01).
_SOMETHING_ELSE = frozenset({"pcr", "saturn", "mars"})


def _can_forms(name: str, kind: str = "", own: bool = True) -> list[str]:
    """Asked what Puck can do with a machine: "Do you have control of my OpenTrons?" got the model's "No, I don't have
    control of your Opentrons" (2026-12-21), which it can't know either way. own: it is a name of its own, not its kind's."""
    the = r"(?:the |my |our )" if name in _SOMETHING_ELSE and not own else r"(?:(?:the|my|our|your) )?"
    n = rf"{the}{name}{_KIND_WORD}"
    # What drives an instrument is Puck's own too: "What can we do with the new nanodrop driver?" was looked up online, and what
    # came was Thermo's software (2026-12-31). A computer is none: what one can do with the box, or on a laptop, is anybody's guess.
    ours = [] if kind in ("box", "computer") else _driver_forms(name, the)
    return [*ours,
            rf"(?:do you have|have you got) (?:control|access|a connection) (?:of|over|to|with) {n}",
            rf"(?:can|could) you (?:control|operate|run|reach|see|talk to|access|use|check) {n}",
            # ("can you" is taken off by the time it gets here: skills.plain. Said bare, "control the OT-2" gets the same
            # answer, which only says what Puck can do with it.)
            rf"(?:control|operate|run|reach|see|talk to|access|use) {n}",
            rf"do you (?:control|operate|run|see) {n}",
            rf"are you (?:connected|hooked up|linked) (?:to|with) {n}",
            rf"what (?:can|could) you do (?:with|on|to|for) {n}"]


_DRIVER = r"(?:drivers?|integration|hook[ -]?up|connection)"
_OURS = r"(?:my|our|your|puck'?s)"
_ANY_CODE = rf"(?:{_DRIVER}|support|code|software)"   # ("the NanoDrop software" may be its maker's: these only as ours)


def _driver_forms(name: str, the: str = r"(?:(?:the|my|our|your) )?") -> list[str]:
    """...as "we" or "I", and as what was written for it: "our NanoDrop driver", "the driver we wrote for the NanoDrop"."""
    n, its = rf"{the}{name}{_KIND_WORD}", rf"{name}{_KIND_WORD}(?:'?s)?"
    wrote = r"(?:that |which )?(?:we|i|you)(?:'?ve| have)? (?:just |recently )?(?:wrote|written|made|built|did)"
    new = r"(?:(?:new|own|latest) )*"
    made = (rf"(?:(?:(?:the|this|that) )?{new}{its} {new}{_DRIVER}|"
            rf"{_OURS} {new}{its} {new}{_ANY_CODE}|"
            rf"(?:(?:the|this|that|{_OURS}) )?{new}{its} {new}{_ANY_CODE} {wrote}|"
            rf"(?:(?:the|this|that|{_OURS}) )?{new}{_ANY_CODE} {wrote} (?:for|to) {n}|"
            rf"(?:(?:the|this|that|{_OURS}) )?{new}{_DRIVER} (?:for|to|of|with) {n})")
    now = r"(?: now)?(?: that (?:it|he|she)(?:'?s| is| has) [^.?!]{1,40})?"   # ("... now that it's connected")
    # (and told to say it: "remind me what the driver we wrote for the cycler lets me do")
    what = r"(?:(?:(?:remind|show|tell) me|(?:i(?:'?d like| want) to )?know) )?what (?:all |else |things )?"
    could = r"(?:now |actually |even )?do (?:now )?"
    may = (rf"{what}(?:(?:can|could) (?:you|we|i) {could}|(?:you|we|i) (?:can|could) {could}|(?:are|am|is) (?:you|we|i) able to do )(?:with|on)")
    does = (r"(?:can |could )?(?:actually )?(?:do(?:es)?(?: for (?:us|me))?|offers?(?: (?:us|me))?|(?:handle|manage|add|support|cover|know)s?|"
            r"have|has|gives? (?:me|us)|lets? (?:me|us|you) do)")
    # (the name of it three times and no more: it is long, and made for every name of every machine)
    return [rf"{may} {n}(?: through you)?{now}", rf"{what}(?:can|could) {n} do(?: for (?:us|me))?{now}",
            rf"(?:{may} |what(?:'?s| is) new (?:in|with|about) |how do (?:i|we) use |(?:(?:tell me|what do you know) )?(?:more )?about |"
            rf"(?:explain|describe) |what (?:can|does) it do |"   # ("No, I mean the driver we wrote for the NanoDrop")
            rf"(?:no,? )?(?:(?:i|we)(?:'?m| am| was|'re| are)? (?:mean|meant|talking about|asking about) )?){made}{now}",
            rf"(?:{what}(?:(?:features |functions |commands |things )?(?:does|do|can|could|will) )?|what(?:'?s| is| are) |how (?:does|do) )"
            rf"{made} (?:{does}|good for|for|capable of|able to do|work){now}",
            rf"{made} what (?:does|can) it do",   # ("Our NanoDrop driver, what does it do?")
            rf"(?:do (?:we|you) have|have (?:we|you) got|did (?:we|you) write|is there) (?:a|an|our own|any) {_DRIVER} for {n}(?: in (?:you|puck))?"]


def _names_for(machine: "Machine", known: list["Machine"]) -> tuple[str, ...]:
    """Its own names, then its kind's ("my OpenTrons" is Jacques: kinds.py), when no other machine is of that kind."""
    if sum(k.kind == machine.kind for k in known) != 1:
        return machine.names
    return machine.names + tuple(n for n in known_kinds()[machine.kind].names if n not in machine.names)


def every_name(machine: "Machine") -> tuple[str, ...]:
    """What it is called here, as heard: its own names, and its kind's where it is the only one of it."""
    return _names_for(machine, read())


# All the Puck sticks together are the Puck net: what their owner calls them (2026-12-23). "How's the Puck net?" "What's on
# the Puck net?" "What is the Puck net?"
_NET_NAME = r"puck(?:'?s)?[ -]?net(?:s|work|works)?"
_NET = re.compile("|".join((*_status_forms(_NET_NAME, ""), *_status_forms("puck sticks?", ""),
                            rf"(?:what|who|(?:what|which) (?:sticks|machines|instruments))(?:'?s|'re| is| are)? (?:there )?"
                            rf"(?:(?:connected|plugged in|hooked up) )?(?:on|to|in|into) (?:the |my )?{_NET_NAME}(?: right now| now)?",
                            r"(?:what|which) (?:puck )?sticks (?:are (?:there|connected|on)|do you have|have you got)(?: right now| now)?")))
_WHAT_IS_THE_NET = re.compile(rf"what(?:'?s| is) (?:the |my |a )?{_NET_NAME}")


# "What machines do you have?" "Which machines can you control?"
_WHICH = re.compile(r"(?:what|which) (?:machines|instruments|devices) (?:do you have|have you got|can you (?:see|reach|"
                    r"control|check|access|talk to)|are you connected to|do you (?:control|see))(?: access to)?|"
                    r"what (?:can you do|do you do) with (?:my|our) machines")


def _act_forms(name: str, kind: str) -> list[tuple[str, str]]:
    """What its kind can be asked to do, by its name (each driver's own: kinds.py)."""
    return known_kinds()[kind].forms(name)


def _start_forms(name: str) -> list[str]:
    """Asking a printer to start a print: "print the P4 case on the Prusa", "start a print on the Prusa"."""
    n = rf"(?:the |my )?{name}{_KIND_WORD}"
    return [rf"(?:start|begin) (?:a |the |my )?print(?:ing)?(?: job)? (?:on|with) {n}|{n},? (?:start|begin) "
            rf"(?:a |the )?print(?:ing)?|start {n}|start printing (?:on|with) {n}",
            # ("Start a timer on the Prusa." looked for a print of that name: a review, 2027-01-01)
            rf"(?:print|start printing|begin printing|start|send) (?P<what>(?!(?:(?:an?|the|my|new|lab|another) )*"
            rf"(?:timer|alarm|reminder|note|entry|search|run|protocol)s?\b).+?) (?:on|to|with) {n}"]


def _stop_forms(name: str) -> list[str]:
    """Stopping what Puck is in the middle of on a machine (panel.Job), whatever that is: "stop the NanoDrop". Every machine
    with a panel has it by itself: it went to the language model, which can stop nothing, while the lamp flashed on."""
    n, soon = rf"(?:the |my )?{name}", stop_words._SOON   # ("... immediately": "I can't do that", a review, 2027-01-01)
    # (what is on it. Not "the timer on the cycler", which ran on)
    its = r"(?:(?!(?:timers?|clock|alarms?|countdown|reminders?|notes?|entry|music|beeping|search|order|next|for)\b)\S+ ){0,2}"
    return [rf"(?:(?:{_CANCEL}|halt) {n}(?:(?:'?s|')? (?:run|protocol|program|job|pcr))?|{_CANCEL} what(?:ever)? {n} is doing|{n},? stop|tell {n} to stop){soon}",
            rf"{_CANCEL} (?:the |that |this )?{its}(?:on|of|with) {n}{soon}"]


# Each machine's names stand in patterns of their own, and seven machines come to about 550 of them: more than Python keeps
# compiled for `re.fullmatch` (512), so every one was compiled again for every sentence, 0.4 s each time one was understood
# (2026-12-22). Kept here by their own text, which has the names in it: a renamed machine has new ones.
_compiled = lru_cache(maxsize=4096)(re.compile)


def _sample(hit: re.Match) -> str:
    """What they call the sample, in a form that lets them say so: "sample 2" (the second one is that too), "sample B3"."""
    said = hit.groupdict()
    called, nth = said.get("called") or "", said.get("nth") or ""
    called = {"to": "2", "too": "2", "for": "4"}.get(called, called)   # ("measure sample two", as it was heard)
    called = called or (str(NTH.index(nth) + 1) if nth in NTH else nth.rstrip("stndrh"))   # ("12th")
    return f"sample {called.replace(' ', '').upper()}" if called else ""


def frozen(mid: str = "") -> bool:
    """Does the emergency stop hold this machine (without one: any)? Then Puck does nothing on it (freeze.py)."""
    from .freeze import FREEZER
    return FREEZER.holds(mid) if mid else FREEZER.on


def why_not_now(m: Machine) -> str:
    """Why Puck does nothing on this machine now, out loud, or "" if it may: it is frozen, or Puck stands down."""
    if frozen(m.id):
        return f"{m.said} is frozen, so I won't. Say resume to let it go on."
    if standing_down():
        return "I'm standing down, so I won't. Say stand up to let me act on your machines again."
    return ""


def parse(text: str) -> commands.Command | None:
    """A sentence about your machines, or None. With none enrolled, only "how are my machines?" and "stand down"
    (which says there is nothing to act on) are taken."""
    if (cmd := _parse(text)) is not None:
        return cmd
    def of_these(front: str) -> commands.Command | None:
        cmd = _parse(front)
        return cmd if cmd is not None and (cmd.kind in (stop_words.FREEZE, stop_words.KILL) or cmd.kind == "machine_act" and cmd.text in ("pause", "cancel")) else None
    return stop_words.from_now_on(text or "", of_these)   # ("Pause the print while I change the filament.")


def _parse(text: str) -> commands.Command | None:
    """(parse, for these very words)"""
    from . import runs
    from ..routines import _INSIDE
    if _INSIDE.get():   # (a routine's step is never a machine's: acting on one isn't something a routine may do)
        return None
    from ..skills import plain
    said = plain(commands.strip_wake(text) or "")
    if not said or len(said) > 160:
        return None
    known = read()
    if (cmd := stop_words.parse(said, known, text)) is not None:
        return cmd
    if _STAND_DOWN.fullmatch(said) or _EVERYTHING.fullmatch(said) and under_way():
        return commands.Command("stand_down")
    if _STAND_UP.fullmatch(said):
        return commands.Command("stand_up")
    m = _ALL.fullmatch(said)
    if m is not None:
        return commands.Command("machine_all", text=_ALL_OF_WHICH.search(m.group())[0] + "s")
    if _ONLINE.fullmatch(said):
        return commands.Command("machine_all", text="online")
    if _WHAT_IS_THE_NET.fullmatch(said) or _NET.fullmatch(said):
        return commands.Command("machine_all", text="what the puck net is" if _WHAT_IS_THE_NET.fullmatch(said) else "puck net")
    if _WHICH.fullmatch(said):
        return commands.Command("machine_can")
    if not known:
        return None
    if _PRINT.fullmatch(said) and any(k.kind in PRINTERS for k in known):
        return commands.Command("machine_all", text="printing")
    if _PAUSE_PRINT.fullmatch(said) and any(k.kind in PRINTERS for k in known):
        return commands.Command("machine_act", text="pause")   # (whichever printer is printing: speak() decides)
    if _CANCEL_PRINT.fullmatch(said) and any(k.kind in PRINTERS for k in known):
        return commands.Command("machine_act", text="cancel")
    # (a bare "stop", or "cancel", stays Puck's own: a ringing timer comes first there -- Session.run_command)
    if _STARTS and not commands._STOP.match(said) and (hit := _CALL_OFF.fullmatch(said)) is not None:
        from . import prints
        for act in _STARTS.values():
            if (hit["what"] or "") in _IT or prints.find(hit["what"], [act.job]) is not None:
                return commands.Command("machine_act", label=act.m.id, text="cancel")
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
                    prints.fits(hit["what"], prints.kept(starters[0].id, meta=False)):
                return commands.Command("machine_print", label=starters[0].id, text=hit["what"])
    for kind in known_kinds().values():   # (without a name, when only one machine could do it: both hands busy at a NanoDrop)
        mine = [k for k in known if k.kind == kind.id] if kind.bare else []
        if len(mine) == 1:
            for pattern, action in kind.bare:
                if hit := _compiled(pattern).fullmatch(said):
                    return commands.Command("machine_act", label=mine[0].id, text=action, called=_sample(hit))
    if (cmd := _part_asked_about(said, known)) is not None:
        return cmd
    for machine in known:
        for name in _names_for(machine, known):
            esc = r"\s+".join(re.escape(w) for w in name.split())
            for pattern, action in _act_forms(esc, machine.kind):
                if hit := _compiled(pattern).fullmatch(said):
                    return commands.Command("machine_act", label=machine.id, text=action, called=_sample(hit))
            if name not in said:   # (the rest have it in them, and there are some dozens for every name)
                continue
            if (adapter := _adapter(machine.kind)) is not None and hasattr(adapter, "runs"):   # (protocols of its own: runs.py)
                if any(_compiled(p).fullmatch(said) for p in runs.list_forms(esc)):
                    return commands.Command("machine_runs", label=machine.id)
                for pattern in runs.forms(esc, name in machine.names):   # name-first only for its own name
                    if (hit := _compiled(pattern).fullmatch(said)) and not runs.NOT_ONE.fullmatch(hit.groupdict().get("what") or ""):
                        its = hit.groupdict()
                        return commands.Command("machine_run", label=machine.id, text=its.get("what") or "", called=its.get("called") or "")
            if known_kinds()[machine.kind].has_panel and any(_compiled(p).fullmatch(said) for p in _stop_forms(esc)):
                return commands.Command("machine_act", label=machine.id, text="cancel")
            if machine.kind in PRINTERS:   # (any printer: one that may not start prints says so, not the model)
                for pattern in _start_forms(esc):
                    hit = _compiled(pattern).fullmatch(said)
                    if hit is not None:
                        return commands.Command("machine_print", label=machine.id,
                                                text=hit.groupdict().get("what") or "")
            if any(_compiled(p).fullmatch(said) for p in _status_forms(esc, machine.kind)):
                return commands.Command("machine_status", label=machine.id)
            if any(_compiled(p).fullmatch(said) for p in _can_forms(esc, machine.kind, name in machine.names)):
                return commands.Command("machine_can", label=machine.id)
    return stop_words.pausing(said, known, text)


# "Home Jacques' axes", "start the run on the OT-2", "set the incubator to 40 degrees": something for a machine to do.
# (Not with one of these words in it: "cool, the Prusa is done", "run me through ... on Jacques", "open the paper on".)
_NO_ACT = (r"(?:(?:i|wa|ha|doe|need)s|(?:a|we)re|have|had|did|do|will|would|can|could|should|may|might|that|which|who|"
           r"if|when|while|because|until|before|after|me|us|through|how|what|why|where|of|about|entry|search|"
           r"(?:paper|page|manual|guide|note|list|timer|alarm|reminder|file|question|topic|subject|story)s?)\b")
_ASKED = (r"(?:home|park|calibrate|level|zero|tare|reset|restart|reboot|power cycle|start|stop|begin|run|pause|resume|"
          r"unpause|continue|cancel|abort|turn|switch|shut|power|wake|open|close|lock|unlock|move|load|unload|eject|"
          r"heat|preheat|cool|set|change|update|shake|clean|flush|purge|prime)(?: up| down| on| off)?"
          rf"(?:(?! (?:with|by|from|to) )(?: (?!{_NO_ACT})\S+){{1,6}} (?:on|in|at|with))? (?:the |my )?"
          rf"(?P<name>NAMES)(?:'?s|s|')?(?: (?!{_NO_ACT})\S+){{0,5}}")


def cannot(text: str) -> commands.Command | None:
    """Something asked of a machine by its name that Puck has no way to do there: it says that, and what it can do
    ("Home Jacques' axes." The model said "I can't control Jacques from here", and Puck switches its lights: live,
    2026-12-21). Asked only of what no command and no skill took (Session.command_for). An act Puck does have there, in
    words it doesn't know for it, isn't one of these: it would say that it can't."""
    from ..skills import plain
    said = plain(commands.strip_wake(text) or "")
    known = read()
    if not said or len(said) > 160 or not known:
        return None
    whose: dict[str, Machine] = {}
    for m in known:
        for name in _names_for(m, known):
            whose.setdefault(name, m)
    names = "|".join(re.escape(name) for name in sorted(whose, key=len, reverse=True))
    hit = re.fullmatch(_ASKED.replace("NAMES", names), said)
    if hit is None or re.search(known_kinds()[whose[hit["name"]].kind].its_words, said):
        return None
    if re.match(r"(?:stop|pause|cancel|abort|resume|unpause|continue)\b", said) and stop_words._held([whose[hit["name"]]]):
        return None   # ("Stop Jacques in an hour.": not like that, but it is never "I can't stop him" -- a review, 2027-01-01)
    return commands.Command("machine_can", label=whose[hit["name"]].id, text="asked")


# ---- names heard wrong ----

# How a name sounds, roughly, in letters (a key of its consonant sounds): what a speech recognizer keeps when it
# writes a name it doesn't know as a word it does -- "Jacques" was heard as "Jack" on the box, and the model, asked
# how "Jack" was doing, answered with another machine's numbers from earlier in the conversation (2026-12-20).
_SOUNDS = [(r"ques?$", "k"), (r"cq", "k"), (r"ck", "k"), (r"ph", "f"), (r"gh", ""), (r"th", "t"), (r"sch", "sk"),
           (r"zh", "j"), (r"sh", "s"), (r"ch(?=[rl])", "k"), (r"t?ch", "j"), (r"c(?=[eiy])", "s"), (r"c", "k"), (r"q", "k"),
           (r"x", "ks"),
           (r"dg", "j"), (r"g(?=[eiy])", "j"), (r"z", "s"), (r"wh", "w"), (r"^kn", "n"), (r"mb$", "m")]
_FOLD = str.maketrans("bdgvz", "ptkfs")   # (said with the voice or without, a recognizer mixes them up)


@lru_cache(maxsize=2048)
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
_names: frozenset[str] = frozenset()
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
    global _known, _names
    if _known is None:
        ordinary, names = ordinary_words(), _read_words(_NAMES_FILE)
        _names = frozenset(names)
        _known = frozenset(ordinary | names) if len(ordinary) >= _LEAST_WORDS and len(names) >= 1000 else frozenset()
    return _known


def names_of_people() -> frozenset[str]:
    """Of the known words, those that are a name, whatever else they are: "jock"."""
    return _names if known_words() else frozenset()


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


def _in_pieces(words: str, name: str) -> bool:
    """A long name that the recognizer wrote as words it knows: "Simply Amp" for the SimpliAmp (2026-12-31, the first time
    it was said aloud). The same sounds, and nearly the same letters: "sample map" has those sounds too, and is a plate's."""
    written = words.removesuffix("'s").replace(" ", "")
    return " " in words and " " not in name and len(name) >= 8 and sounds(written) == sounds(name) and \
        SequenceMatcher(None, written, name).ratio() >= 0.85


def _sounds_like(heard: str, whole: str = "", *, m: Machine) -> bool:
    """Do these words sound like one of the machine's own names (_spoken_names)? Only when they aren't ordinary words
    themselves -- "how's the strain doing?" is about a strain, and "is the press free?" about a press, whatever they
    sound like -- and closely: the same sounds for a short name, one sound off for a long one."""
    heard = _ARTICLE.sub("", heard.lower()).strip()
    whole = _ARTICLE.sub("", (whole or heard).lower()).strip()
    if not heard or len(heard) > 30:
        return False
    names = _spoken_names(m)
    if heard in names or any(_in_pieces(whole, name) for name in names):   # (its own name, said without its "the":
        return True                                                        # "how's Saturn doing?"; or in two words)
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


def _shouted_like(heard: str, whole: str, *, m: Machine) -> bool:
    """...for a stop, where a machine too many costs a word, and one too few an arm in a rack: a name a recognizer knows
    counts too ("Stop Jack!"), if it sounds the very same. An ordinary word never does ("Stop the press.")."""
    heard, whole = (_ARTICLE.sub("", w.lower()).strip() for w in (heard, whole or heard))
    key = sounds(heard)
    return len(key) >= 2 and _name_like(heard) and _name_like(whole) and key in {sounds(name) for name in _spoken_names(m)}


def _called_out(heard: str, front: str, *, m: Machine) -> bool:
    """...and the same with more said around it, one word and what stands in front of it: "stop jax" is Jacques too. Of the words that are ordinary
    ones as well only a name, where it is said like one: "Stop Jock!", and not "Stop the jock", "Stop the press"."""
    key, theirs = sounds(heard), {sounds(name) for name in _spoken_names(m)}
    if heard not in known_words():
        return key in theirs or key[:-1] in theirs and key.endswith("s")
    return _shouted_like(heard, "", m=m) or key in theirs and heard in names_of_people() and not _ARTICLE.match(m.called.lower()) and \
        not re.search(r"\b(?:the|an?|my|our) *$", front.lower())


_NO_MORE = re.compile(r"(?:(?:no|oh|hey|please|stop|now)\b ?)*")   # ("Stop Bronzino, no, no!")


def _says_more(words: str, m: Machine, known: list[Machine]) -> bool:
    """Is a name in these words, as it is or heard wrong, and something else beside it? Then they are no name, whatever they
    sound like: "the Prusa soon" has the sounds of Branzino, which stood still for "Stop the Prusa soon.", as it did for
    "Did Branzino stop?" and "Stop Branzino in an hour." (a review, 2027-01-01)."""
    said = [w.removesuffix("'s") for w in _ARTICLE.sub("", words.lower()).split()]
    parts = [(" ".join(said[i:k]), " ".join(said[:i] + said[k:])) for i in range(len(said)) for k in range(i + 1, len(said) + 1) if k - i < len(said)]
    whole = sounds(" ".join(said))
    if whole in {sounds(name) for name in _spoken_names(m)} and not any(sounds(part) == whole for part, _ in parts):
        return False   # ("the pressa mini" is the Prusa Mini, where there is a Prusa as well. "Branzino in" a minute sounds no other than Branzino)
    beside = [rest for part, rest in parts if part in _names_for(m, known) or _sounds_like(part, m=m)]
    if beside:
        return not any(_NO_MORE.fullmatch(rest) for rest in beside)
    return any(part in _names_for(k, known) or _sounds_like(part, m=k) for part, _ in parts for k in known if k is not m)


_MARK = "SLOTMARK"   # (where a name goes in a pattern: each place a group of its own, a pattern may name it twice)


@lru_cache(maxsize=512)   # (they were made again for the first name that was heard wrong, 0.2 s: as _compiled)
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


def _heard_wrong(hit: re.Match | None, m: Machine, known: list[Machine], like=_sounds_like) -> bool:
    return hit is not None and like(*_slot(hit), m=m) and not _says_more(_slot(hit)[1], m, known)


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
    acting, no_stop = not standing_down(), stop_words.is_none(said, text) or stop_words.is_a_plan(text) or \
        stop_words._states(said) and stop_words._NOT_NOW.search(said) is not None   # ("The Prusa caught fire last year.": "freeze the Prusa?")
    for m in known:
        # (a stop isn't offered, it is done: "Stop Jack!" The other machine that sounds like it stands still for it too)
        for kind, pattern in stop_words._one_forms(_MARK, m.kind).items() if stop_words._held([m]) and not no_stop else ():
            hit = _slotted(pattern).fullmatch(said)
            if _heard_wrong(hit, m, known) or kind == stop_words.FREEZE and _heard_wrong(hit, m, known, _shouted_like):
                found.setdefault(m.id, (commands.Command(kind, label=m.id), f"{stop_words.OFFERED[kind]} {m.called}"))
        # (an act is offered only where a yes would get it done: never on a machine Puck may only look at, nor while
        # it stands down -- the review found both offered, then refused after the yes)
        says = known_kinds()[m.kind].says
        for pattern, action in _act_forms(_MARK, m.kind) if acting and m.may("act") else []:
            hit = _slotted(pattern).fullmatch(said) if action in says else None   # (not "cancel": no act)
            if _heard_wrong(hit, m, known):
                found.setdefault(m.id, (commands.Command("machine_act", label=m.id, text=action),
                                        says[action][1].format(m.called)))
        for pattern in _stop_forms(_MARK) if known_kinds()[m.kind].has_panel else ():
            hit = _slotted(pattern).fullmatch(said)   # ("Stop the Simply Amp!" went to the language model, which can stop nothing)
            if _heard_wrong(hit, m, known):
                found.setdefault(m.id, (commands.Command("machine_act", label=m.id, text="cancel"), f"stop {m.called}"))
        for pattern in _status_forms(_MARK, m.kind):
            hit = _slotted(pattern).fullmatch(said)
            if _heard_wrong(hit, m, known):
                found.setdefault(m.id, (commands.Command("machine_status", label=m.id), f"how {m.called} is"))
        for pattern in _can_forms(_MARK, m.kind):
            hit = _slotted(pattern).fullmatch(said)
            if _heard_wrong(hit, m, known):
                found.setdefault(m.id, (commands.Command("machine_can", label=m.id), f"what I can do with {m.called}"))
    stops = [cmd.label for cmd, _ in found.values() if cmd.kind == stop_words.FREEZE]
    if stops:
        return commands.Command(stop_words.FREEZE, label=",".join(stops)), found[stops[0]][1]
    if len(found) != 1:   # (none, or two machines that sound alike: nothing is guessed)
        return None
    return next(iter(found.values()))


def _names_in(words: str, known: list[Machine]) -> list[tuple[int, int, Machine]]:
    """Where in these words (_heard) which machine is named, from and to: by a name of its own, or by its kind's where it is the
    only one of it. A name inside a longer one is none: "the Prusa Mini" was the Prusa as well (a review, 2027-01-01)."""
    found = [(*hit.span(), m) for m in known for n in _names_for(m, known) for hit in re.finditer(rf"(?<!\w){re.escape(n)}(?!\w)", words)]
    return [(at, to, m) for at, to, m in found if not any(a <= at and to <= b and (a, b) != (at, to) for a, b, _ in found)]


def named_in(text: str) -> list[Machine]:
    """The machines a sentence names, each once."""
    known = read()
    named = {m.id for _, _, m in _names_in(_heard(text), known)}
    return [m for m in known if m.id in named]


def time_left_on(text: str, timers: list[str]) -> commands.Command | None:
    """"How long until Jacques is done?", "How much time is left on the print?": how that machine is, where none of these timers goes
    by its name. ("No timers running.", it said of a robot at work: a review, 2027-01-01.)"""
    heard, running = _heard(text), {w for name in timers for w in re.findall(r"\w+", name.lower())}
    if commands._TIMER_WORD.search(heard):
        return None
    known = [m for m in read() if m.kind not in ("computer", "box")]
    named = [m for m in known if any(k.id == m.id for k in named_in(text))]
    if not named:   # ("How long does Bronzino have left?" was told of the timers, and "... on the resin print?" of every printer: a review, 2027-01-01)
        words = re.findall(r"[a-z0-9']+", heard)
        words += [f"{a} {b}" for a, b in zip(words, words[1:])]
        named = [m for m in known if any(name.endswith(" printer") and name.removesuffix("er") in words for name in _names_for(m, known)) or
                 any(w not in running and _sounds_like(w, m=m) and not _says_more(w, m, known) for w in words)]
    if len(named) == 1:
        its = {w for name in every_name(named[0]) for w in re.findall(r"\w+", name)} - {"the", "my"}
        return None if running & its else commands.Command("machine_status", label=named[0].id)
    if re.search(r"\bprint(?:er|ing)?\b", heard) and "print" not in running and any(m.kind in PRINTERS for m in known) and not named:
        return commands.Command("machine_all", text="printing")
    return None


# How a machine is right now, behind its name: "is the PCR box free", "robot still pipetting??", "pcr done yet". (PCR is a
# technique as well: "is PCR still the best way" says nothing of the machine, nor does "running a PCR".)
_RIGHT_NOW = re.compile(
    r"(?:(?:\w+ ){0,3}?|.*\bis it )(?:free|available|busy|idle|done|finished|through|ready|offline|online|down|up to|yet|hung|stuck|crashed|eta|"
    r"(?:still |already )?(?:going|running|cycling|printing|pipetting|moving|working)(?! (?:for|with|on|in|at|a|an|the|my)\b)|still on|"
    r"(?:look(?:ing?|s)|coming along|getting on|behaving|holding up)|(?:show(?:ing|s)? up|connected|connecting|responding|answering|reachable|unplugged|plugged in))\b", re.I)
_NOT_RIGHT_NOW = re.compile(
    r"\b(?:who|whose|why|where|when should|how (?:do|does|can|could|should|would|many|old|often|big|heavy|loud|good|accurate)|how long (?:does|do|should|can|would)|"
    r"what does|which|should|would|could|can (?:a|an|you|it|i|we)|does|if|buy|order|cost|price|manual|serial|firmware|version|"
    r"yesterday|ago|ever|always|usually|normally|typically|generally|best|better|products?|mix|reactions?|primers?|protocol|band|smear|"
    r"note|remind|remember|tell me when|let me know|(?:when|once|after|until|till) (?:the|it|my|that))\b", re.I)


def how_one_is(text: str, its_status: bool = False) -> str:
    """The name of the one machine here whose state right now a question asks for, in words that no command took; "" for any
    other question. The model has asked the web for that, and then it couldn't see the machine. its_status: it says itself that
    this is what they want ("SEARCH: SimpliAmp status")."""
    known, words = read(), _heard(text)
    if _NOT_RIGHT_NOW.search(words):
        return ""
    found: dict[str, int] = {}
    for _, to, m in _names_in(words, known):
        found[m.called] = max(to, found.get(m.called, 0))
    called, to = next(iter(found.items())) if len(found) == 1 else ("", len(words))
    return called if its_status or _RIGHT_NOW.match(words[to:].lstrip()) else ""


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
    unsure: bool = False     # an act: sent, or some of it, and nobody can say whether it was done
    card: dict | None = None  # something to show as well (a NanoDrop's reading: self.screen.reading on the watch)
    acting: bool = False     # an act of Puck's holds the machine just now, so its run state can't be read this look:
    #                          the watcher keeps what it last saw rather than read a false finish (alerts.look)
    # A printer's state in words every kind shares (alerts.py): printing, paused, attention, error, finished,
    # stopped, busy, idle; and the print's name and how far along it is, when it has one
    state: str = ""
    job: str = ""
    job_id: str = ""         # ...and what the printer itself knows that print by: a pause of Puck's is let go on by it (freeze.py)
    percent: int | None = None
    parts: dict[str, str] = field(default_factory=dict)   # of one part of it (Kind.parts), where the lines don't tell it
    detail: dict | None = None   # an act's: what came of it in figures, for the dashboard's tab for the machine (panel.py)


def _adapter(kind: str):
    return known_kinds()[kind].adapter


def stops_by_voice(m: Machine) -> bool:
    """Does "stop Seymour" end a run there? On a cycler with PuckOS it does. (On a SimpliAmp that is done in its tab, or on
    its own screen.)"""
    return hasattr(_adapter(m.kind), "asks")


# Puck looks for its own sake, and nobody is about to use that machine: its stick isn't left alone for that (sticks.Conn.used)
LOOKING = contextvars.ContextVar("looking", default=False)


async def status(m: Machine, quiet: bool = False) -> Reading:
    """How a machine is, in sentences: never raises, never waits more than ASK_S. quiet: Puck's own look, for nobody. It isn't
    written down (the printer alerts look every 20 s), not even when it can't be reached -- a printer switched off for the
    night was a warning a minute in Puck's log (the review, 2026-12-21); one that stops answering mid-print is an alert."""
    adapter = _adapter(m.kind)
    started = time.monotonic()
    LOOKING.set(quiet)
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


def _with_trouble(line: str, r: Reading) -> str:
    return f"{line} {r.trouble}" if r.trouble and r.trouble not in line else line


async def speak(cmd: commands.Command, show=None, offer=None, doing=None, heard=None,
                ask_which=None) -> AsyncIterator[str]:
    """What Puck says, and does, for a machine command. show(card), when given, is awaited with what an act has to
    show besides what is said (a NanoDrop's reading, for the watch's screen). offer(command, what), when given, is
    called with an act described and waiting for a yes (a print's start): the conversation keeps it, and once its
    question has been said to the end, the yes that follows is that command (Session._offer). Without it, nothing is
    offered, so nothing is started. doing(act), when given, is called with an act as it is announced (Act): the
    conversation says what ends it (Session._doing). Without it, an act that hasn't begun ends with these lines.
    heard(), when given, is awaited between an act's announcement and the act: it returns once all that was said so far
    has been heard (Session._heard). ask_which(choices, names), when given, is called with every "Which one?": the
    command each of the names said stands for, so that a name alone is an answer (Session._ask_which)."""
    if cmd.kind == "stand_down":
        stand_down(True)
        log.info("standing down: no machine acts until stand up")
        stopped = call_off(), stop_jobs()   # (a print on its way to a printer; a measurement, a block being heated)
        yield ("Standing down. I won't act on any machine, or draft any skill, until you say stand up. I'll still "
               "tell you how they are.")
        for told in stopped:
            async for line in told:
                yield line
        return
    if cmd.kind == "stand_up":
        was = standing_down()
        stand_down(False)
        yield "Standing up: I can act on your machines again." if was else "I wasn't standing down."
        return
    if cmd.kind in stop_words.KINDS:
        async for line in stop_words.speak(cmd, offer):
            yield line
        return
    from . import alerts
    known = read()
    if not known and cmd.kind in ("machine_all", "machine_can"):   # (none, or a list that can't be read?)
        try:
            to_change(machines_file())
        except Unreadable:
            yield "I can't read the list of your machines, so I can't reach any. There's a mistake in that file."
            return
    if cmd.kind == "machine_all" and cmd.text == "frozen":
        async for line in stop_words.how_it_stands():
            yield line
        return
    if cmd.kind == "machine_all" and "puck net" in cmd.text:
        for line in _net_lines(known, explained=cmd.text != "puck net"):
            yield line
        return
    if cmd.kind == "machine_all" and cmd.text == "online" and known:
        there = await asyncio.gather(*(status(m) for m in known))
        up, away = ([m.called for m, r in zip(known, there) if r.ok is ok] for ok in (True, False))
        names = lambda these, last="and": these[0] if len(these) == 1 else f"{', '.join(these[:-1])} {last} {these[-1]}"   # noqa: E731
        if up:
            yield f"{names(up)[:1].upper()}{names(up)[1:]} {'is' if len(up) == 1 else 'are'} online."
        if away:
            yield f"{'' if up else 'None of them: '}I can't reach {names(away, 'or')}."
        return
    if cmd.kind == "machine_all":
        which = "machines" if cmd.text == "online" else cmd.text
        chosen = [m for m in known if which == "machines" or
                  (which in ("printers", "printing") and m.kind in PRINTERS) or
                  (which == "computers" and m.kind in ("computer", "box")) or
                  (which == "instruments" and m.kind not in ("computer", "box"))]
        if not chosen:
            yield ("I can't reach any machine yet: none is enrolled." if not known else
                   f"None of your {which} is enrolled.")
            return
        under_way = [_STARTS[m.id] for m in chosen if m.id in _STARTS]   # (no print yet, and not nothing either)
        for act in under_way:
            yield starting(act)
        chosen = [m for m in chosen if m.id not in {act.m.id for act in under_way}]
        readings = dict(zip([m.id for m in chosen], await asyncio.gather(*(status(m) for m in chosen))))
        gone = []   # (the printers with a print on at the last look, and out of reach now)
        if which == "printing":
            busy, unknown = _printers(chosen, readings, "busy")
            # (what went wrong comes first: of a print that had failed, or waited at the printer's screen to begin, they
            # were told "Nothing is printing right now", and no more -- a review, 2026-12-22. And of the other printer,
            # when that one printed)
            for k in chosen:
                if k not in busy and (r := readings[k.id]).ok and r.trouble:
                    yield _with_trouble(r.lines[0], r)
            if not busy:
                if under_way:
                    return
                yield ("Nothing is printing right now." if not unknown else
                       f"I couldn't reach {' or '.join(m.called for m in unknown)}, so I can't say whether anything "
                       "is printing.")
                return
            chosen, gone = busy, [k for k in unknown if alerts.WATCHER.last(k.id)]
        for m in chosen[:MOST_TOLD]:
            reading = readings[m.id]
            yield _with_trouble(reading.lines[0] if which != "printing" else " ".join(reading.lines[:2]), reading)
        if len(chosen) > MOST_TOLD:
            yield f"And {len(chosen) - MOST_TOLD} more: ask me about each by name."
        for m in gone:   # (told of the one print alone, they took it that the other was fine: a review, 2026-12-22)
            was = alerts.doing(alerts.WATCHER.last(m.id))
            yield f"I can't reach {m.called} just now. At my last look it was {was}."
        if line := stop_words.frozen_line([m.id for m in chosen]):
            yield line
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
        if m is not None and cmd.text:   # (asked for something Puck can't do there: cannot)
            yield f"I can't do that on {m.called}."   # (as the nightly review knows a wish: review._CANT)
        for k in chosen[:MOST_TOLD]:
            yield can_say(k)
        if m is not None and not cmd.text and m.may("act") and (more := known_kinds()[m.kind].more):
            yield more   # (asked about this one: how it is used, and what else it does)
        if len(chosen) > MOST_TOLD:
            yield f"And {len(chosen) - MOST_TOLD} more: ask me about each by name."
        if standing_down() and any(k.may("act") for k in chosen):
            yield "I'm standing down, though: I act on none of them until you say stand up."
        elif frozen() and any(k.may("act") and frozen(k.id) for k in chosen):
            yield f"{'Everything' if m is None else 'It'} is frozen, though: I start nothing until you say resume."
        return
    if cmd.kind == "machine_status":
        if m is None:
            yield "I don't know that machine any more."
            return
        if m.id in _STARTS:
            yield starting(_STARTS[m.id])
            return
        reading = await status(m)
        for line in [reading.parts[cmd.text]] if cmd.text in reading.parts else reading.lines[:4]:
            yield line
        if line := stop_words.frozen_line([m.id]):
            yield line
        return
    if cmd.kind == "machine_act":
        if cmd.label and m is None:   # (offered, then gone before the yes: never "the print", whichever that is)
            yield "I don't know that machine any more."
            return
        async for line in _act(cmd, known, m, show, doing, heard, ask_which, offer):
            yield line
        return
    if cmd.kind == "machine_print_list":
        async for line in _waiting(known):
            yield line
        return
    if cmd.kind in ("machine_run", "machine_run_go", "machine_runs"):
        adapter = _adapter(m.kind) if m is not None else None
        if not hasattr(adapter, "runs"):
            yield "I don't know that machine any more." if m is None else f"I can't start anything on {m.called}."
            return
        from . import runs
        async for line in (runs.tell(m, adapter) if cmd.kind == "machine_runs" else
                           runs.offer(cmd, m, adapter, offer, ask_which) if cmd.kind == "machine_run" else
                           runs.start(cmd, m, adapter, doing, heard)):
            yield line
        return
    if cmd.kind in ("machine_print", "machine_print_go"):
        if m is None:
            yield "I don't know that printer any more."
            return
        async for line in (_offer_print(cmd, m, offer, ask_which) if cmd.kind == "machine_print" else
                           _start_print(cmd, m, doing, heard)):
            yield line


def _net_lines(known: list[Machine], explained: bool = False) -> list[str]:
    """The Puck net out loud: each stick, and what is on it. explained: what it is, first."""
    from ..situation import listed
    from . import sticks
    names, there = sorted(sticks.stick_keys()), {s["stick"]: s for s in sticks.status()}
    out = ["The Puck net is my sticks: small boards beside instruments that aren't on any network, passing each one's USB "
           "or Ethernet to me."] if explained else []
    if not names:
        return [*out, "There's no stick on the Puck net yet."]
    if len(names) > 1:
        away = len(names) - len(there)
        out.append(f"The Puck net has {len(names)} sticks" + (f", and {away} of them {'is' if away == 1 else 'are'} away."
                                                              if away else ", all connected."))
    # (the ones that are there first, and what doesn't fit is only counted)
    for name in sorted(names, key=lambda n: n not in there)[:MOST_TOLD]:
        who = f"The {name} stick"
        if name not in there:
            out.append(f"{who} isn't connected.")
            continue
        on = sticks.on_it(there[name], known)
        out.append(f"{who} has {listed(on)} on it." if on else f"{who} is connected, with nothing plugged into it.")
    if len(names) > MOST_TOLD:
        out.append(f"And {len(names) - MOST_TOLD} more.")
    return out


def can_say(m: Machine) -> str:
    """"Jacques is your OT-2: I can check how it is and what it ran last, and stop a run or switch its deck lights. I don't start
    runs on it." From its kind (kinds.py) and its scopes: never more than its driver really does."""
    k = known_kinds()[m.kind]
    can = k.reads
    if m.may("act") and k.acts:
        can += f", and {k.acts}"
    starts = m.may("start") and k.starts
    if starts:
        can += f", and {k.starts}"
    never = "" if starts else k.never
    bare = [re.sub(r"^(?:the|my|your) ", "", words.lower()) for words in (m.called, k.said)]
    which = f"With {m.called} I can" if bare[0] == bare[1] else f"{m.called[0].upper()}{m.called[1:]} is {k.said}: I can"
    return f"{which} {can}." + (f" {never}" if never else "")   # (never "The NanoDrop is your NanoDrop")


class Act:
    """What Puck has just said it is doing on a machine, from the saying to its end, in a task of its own.

    It was the reply's own until a review (2026-12-22): "Pausing the print on the Prusa", another printer's alert in the
    second and a half before it was done, or the watch out of range -- and no pause, nor a word of it. What cuts a reply
    short has nothing to do with the act: what was announced is done, and if it doesn't go as asked, whoever asked is
    told (unheard). Only a stop the person means ends it: before it has begun (stop), while a print's file is going up
    (called_off: a minute or two, in which they see the last part still on the plate), or between two steps of what a
    driver does as a job (panel.CALLED_OFF): a NanoDrop flashed its lamp to the end of a blank that had been tapped away
    (the review of 2026-12-23)."""

    def __init__(self, m: Machine, what: str, do, job=None) -> None:
        self.m, self.what = m, what          # (what: as it goes on after "You asked me to")
        self.job = job                       # a print's start: which (prints.Staged)
        self.announced = asyncio.Event()     # that has been heard: the moment to stop it in runs from here
        self.begun = asyncio.Event()         # ...and is over: it is being done, or won't be
        self.reading: Reading | None = None  # what came of it
        self._stopped = asyncio.Event()
        if job is not None:
            _STARTS[m.id] = self
        self.task = _go(self._run(do))

    @property
    def over(self) -> bool:
        return self.reading is not None

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def stop(self) -> None:
        self.announced.set()
        self._stopped.set()

    async def _run(self, do) -> None:
        try:
            await self._do(do)
        finally:
            if _STARTS.get(self.m.id) is self:
                del _STARTS[self.m.id]
                _STARTED.append((self, time.monotonic()))

    async def _do(self, do) -> None:
        await self.announced.wait()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stopped.wait(), ACT_GRACE_S)
        if self.stopped or why_not_now(self.m):
            log.info("machine %s: not done, stopped before it began (%s)", self.m.id, self.what)
            self.reading = Reading(["Okay, I didn't." if self.stopped else
                                    f"{self.m.said} is frozen now, so I didn't." if frozen(self.m.id) else
                                    "I'm standing down now, so I didn't."], ok=False)
            self.begun.set()
            return
        self.begun.set()
        from .panel import CALLED_OFF
        CALLED_OFF.set(self._stopped.is_set)   # (in this task of its own, and the thread its driver works in)
        try:
            self.reading = await do()
        except Exception:  # noqa: BLE001 -- (never without an end: somebody may be waiting for what came of it)
            log.exception("couldn't %s", self.what)
            self.reading = Reading([f"Something went wrong, so I can't say whether I did. Look at {self.m.called}."],
                                   ok=False, unsure=True)

    def unheard(self, ctx=None) -> None:
        """The reply that would have said what came of it was cut short: what a printer (or a cycler) didn't do as asked is an
        alert then (alerts.py), told to a conversation open now, or to the watch at its next check."""
        if self.m.kind in WATCHED:
            _go(self._tell(ctx))

    async def _tell(self, ctx) -> None:
        await asyncio.wait({self.task})
        r = self.reading
        if r is None or (not (r.ok or r.trouble or r.unsure) if self.stopped else r.ok):
            return
        from . import alerts
        came = f"ou asked me {'not ' if self.stopped else ''}to {self.what}. {' '.join(r.lines[:2])}"
        # (with its name, a start nobody could tell of is old news once it is seen to print: Watcher.look)
        alert = alerts.WATCHER.add(self.m.id, "asked", f"Y{came}", f"{alerts.AGO}, y{came}",
                                   self.job.called if self.job is not None and not self.stopped else "")
        log.warning("nobody heard what came of an act: %s", alert.text)
        if ctx is not None:
            await alerts.tell_open(ctx)


# The starts under way, by printer: from "Starting the P4 case on the Prusa" until it is known what came of it.
_STARTS: dict[str, Act] = {}
_STARTED: deque[tuple[Act, float]] = deque(maxlen=5)   # ...and the last ones that are over, and when (monotonic)
STARTED_LATELY_S = 600.0


def called_off(mid: str) -> bool:
    """Is the print on its way to this printer not to be started any more? Asked between the blocks of its file, in the
    thread that sends it (instruments.py): by a tap or a word from them (Act.stop), or a "stand down" from anywhere."""
    act = _STARTS.get(mid)
    return act is not None and act.stopped or standing_down() or frozen(mid)


def starting(act: Act) -> str:
    return f"I'm starting {act.job.called} on {act.m.called}: its file has to go up first."


def said_yes_before(name: str = "") -> str:
    """To a yes to a print's question when nothing is offered any more: what became of the print they had said it to
    before, and now say it again, for they never heard the answer (the watch out of range, as like as not). "" if none
    was sent to a printer of late, or they stopped it. name: the print that had been offered here, if one had.

    They were told "That offer had lapsed, so I didn't start anything" while its file went up, and when it printed: with
    that, one puts a hand into the printer, or sends it again (a review, 2026-12-22)."""
    lately = [act for act, over in reversed(_STARTED) if time.monotonic() - over < STARTED_LATELY_S]
    act = next((a for a in (*_STARTS.values(), *lately) if name in ("", a.job.name)), None)
    if act is None or act.stopped:
        return ""
    if not act.over:
        return starting(act)
    r = act.reading
    if r.ok:
        return f"I've started {act.job.called} on {act.m.called} already."
    return r.lines[0] if r.trouble or r.unsure else ""


def call_off(mid: str = "") -> AsyncIterator[str]:
    """Stops the prints on their way to a printer (to this one, if named), now; what to say of it: nothing, with none
    under way."""
    told = [stopping(act) for act in _STARTS.values() if not mid or act.m.id == mid]

    async def lines() -> AsyncIterator[str]:
        for said in told:
            async for line in said:
                yield line
    return lines()


def under_way(mid: str = "") -> bool:
    """Is Puck in the middle of something on this machine, or on any: a job, or a print on its way to it?"""
    from . import panel
    return any(mid in ("", act.m.id) for act in _STARTS.values()) or any(mid in ("", job.machine) for job in panel.going())


def stop_jobs(by: str = "", mid: str = "") -> AsyncIterator[str]:
    """Stops what is being done on any machine, or on this one, between two of its steps (panel.Job), now; what to say of
    it: nothing, with nothing under way. by: only what was asked for so ("voice")."""
    from . import panel
    jobs = [job for job in panel.going(by) if mid in ("", job.machine)]
    for job in jobs:
        job.stop()

    async def lines() -> AsyncIterator[str]:
        for job in jobs:
            m = next((k for k in read() if k.id == job.machine), None)
            who = m.said if m is not None else "It"
            if await panel.over(job, STOPS_IN_S):
                yield job.reading.lines[0] if job.by == "voice" else f"{who} has stopped." if job.stopped else \
                    f"{who} was done already."
            else:
                yield f"{who} hasn't stopped yet. Look at it."
    return lines()


def stopping(act: Act) -> AsyncIterator[str]:
    """Stops an act they want stopped, now; what to say of it. With a file on its way to a printer, what that came to
    takes a few seconds' look at the printer."""
    sending = act.job is not None and act.begun.is_set()
    act.stop()

    async def lines() -> AsyncIterator[str]:
        if sending:
            yield "Stopping it."
        await asyncio.wait({act.task})
        yield act.reading.lines[0]
    return lines()


_going: set[asyncio.Task] = set()   # (held here: Python may drop a task nobody holds, half way)


def _go(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _going.add(task)
    task.add_done_callback(_going.discard)
    return task


@contextlib.contextmanager
def _announcing(act: Act, doing):
    """Around the line that says what Puck is about to do. However the reply that says it ends, the act may begin then
    -- but for one that no conversation keeps (doing), which ends with the reply."""
    if doing is not None:
        doing(act)
    try:
        yield
    finally:
        act.announced.set()
        if doing is None and not act.begun.is_set():
            act.stop()


def _which(ask_which, cmd: commands.Command, names: dict[str, str]) -> None:
    """Puck asks "Which one?": the answer is this command again, for what the name they say stands for (speak). "The
    Prusa." went to the language model, which can pause nothing, and the print went on (a review, 2026-12-22)."""
    slot = "label" if cmd.kind == "machine_act" else "text"
    choices = {called: replace(cmd, **{slot: it}) for called, it in names.items()}
    if ask_which is not None:
        ask_which(choices, list(names)[:4])   # (those it names aloud: "the second one")


def asked_as(m: Machine, action: str) -> str:
    """An act, in the words it is asked for and offered in: "pause the print on the Prusa"."""
    said = known_kinds()[m.kind].says.get(action)
    return said[1].format(m.called) if said else action


def cant_act(m: Machine, action: str) -> str:
    """Why Puck doesn't do that on this machine now, out loud, or "" if it may."""
    if action not in getattr(_adapter(m.kind), "ACTS", {}):
        return f"That isn't something I can do on {m.called}."
    if not m.may("act"):
        return f"I may only look at {m.called}, not change anything on it. You can let me act on it with tools/puck."
    if action == "pause" and frozen(m.id):
        return f"{m.said} is frozen already. Say resume to let it go on."
    return why_not_now(m)


async def _act(cmd: commands.Command, known: list[Machine], m: Machine | None, show=None,
               doing=None, heard=None, ask_which=None, offer=None) -> AsyncIterator[str]:
    under_way = [a for a in _STARTS.values() if m is None or a.m.id == m.id]
    if cmd.text == "cancel" and m is not None and m.kind not in PRINTERS:   # "stop the NanoDrop": whoever asked for it
        stopped = False
        async for line in stop_jobs(mid=m.id):
            stopped = True
            yield line
        if stopped:
            return
        if not stops_by_voice(m):
            # (a run on a cycler goes on by itself, whoever started it: "there's nothing to stop" wasn't true of one)
            yield (f"I'm not doing anything on {m.called} just now, so there's nothing to stop." if m.kind not in CYCLERS else
                   f"I don't stop a run on {m.called} by voice. Stop it in its tab, or on its own screen.")
            return
        cmd = replace(cmd, text="stop")   # (what it does by itself, then: it says whether there is anything)
    if cmd.text == "cancel":   # "cancel the print": one whose file is still going up. (One that prints: freeze.py.)
        async for line in call_off(m.id if m is not None else ""):
            yield line
        if not under_way:
            yield (f"Nothing is on its way to {m.called} any more. If it's printing, say stop {m.called}." if m is not None else
                   "No print is on its way any more. If one is running, say stop the print.")
        return
    if cmd.text == "pause" and under_way:
        # They see the last part still on the plate: no printer is asked anything first. (Said without its name, another
        # printer's good print was paused for it; and with that one switched off, all they heard was that it couldn't be
        # reached, while this one began: a review, 2026-12-22)
        from . import alerts
        others = [k.called for k in known if m is None and k.kind in PRINTERS and k.id not in _STARTS
                  and (last := alerts.WATCHER.last(k.id)) and last.state in ("printing", "busy")]
        yield f"{starting(under_way[0])} Say cancel the print, and it won't." + (
            f" Or say pause {others[0]}, if you mean that one." if len(others) == 1 else
            " Or say pause, then the printer's name, if you mean another one." if others else "")
        return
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
            _which(ask_which, cmd, {k.called: k.id for k in busy})
            yield f"Both {' and '.join(k.called for k in busy)} are printing: which one? Say pause, then its name."
            return
        # (A resin print went wrong with its printer off the Wi-Fi, and the good one on the Prusa was paused for it,
        # without a word: a review, 2026-12-22. One switched off, and so not printing at the last look, is no question.)
        from . import alerts
        gone = [k for k in unknown if (last := alerts.WATCHER.last(k.id)) and last.state in ("printing", "busy")]
        if gone:
            _which(ask_which, cmd, {k.called: k.id for k in (busy[0], *gone)})
            yield (f"{busy[0].said} is printing. {' and '.join([gone[0].said, *(k.called for k in gone[1:])])} "
                   f"{'was' if len(gone) == 1 else 'were'} too, and I can't reach {'it' if len(gone) == 1 else 'them'} "
                   "just now. Which one? Say pause, then its name.")
            return
        m = busy[0]
    action = cmd.text
    adapter = _adapter(m.kind)
    if why := cant_act(m, action):
        yield why
        return
    if hasattr(adapter, "asks"):   # (what can't be taken back is done on a yes: puckos.Asked)
        try:
            first = await asyncio.wait_for(adapter.asks(m, secret(m.id), action), ASK_S)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't ask %s about %s: %s: %s", m.id, action, type(e).__name__, str(e)[:200])
            first = Reading([f"I couldn't reach {m.called}, so it didn't happen."], ok=False)
        if isinstance(first, Reading):
            for line in first.lines[:2]:
                yield line
            return
        if first is not None and offer is None:
            yield f"Ask me on your watch, and I'll {first.what} once you say yes."
            return
        if first is not None:
            yield first.question
            offer(commands.Command("machine_act", label=m.id, text=first.act), first.what)
            return
    async def do() -> Reading:
        if action == "pause":   # (Puck's own pause is no alert: alerts.py. From now, as it is sent...)
            from . import alerts
            expected = alerts.WATCHER.expected
            before = expected.get(m.id)
            alerts.WATCHER.expect(m.id, "paused")
            this = expected[m.id]
        started = time.monotonic()
        try:
            reading = await asyncio.wait_for(
                adapter.act(m, secret(m.id), action, **({"sample": cmd.called} if cmd.called else {})),
                getattr(adapter, "ACT_S", ASK_S))
        except asyncio.TimeoutError:
            reading = Reading([f"{m.said} didn't answer in time, so I can't say whether it happened."], ok=False,
                              unsure=True)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't %s on %s: %s: %s", action, m.id, type(e).__name__, str(e)[:200])
            reading = Reading([f"I couldn't reach {m.called}, so it didn't happen."], ok=False)
        if action == "pause" and not reading.ok and expected.get(m.id) is this:
            # (...and not if it didn't pause it, or can't say: what stops the print next is news. A pause tapped away,
            # or refused, held back the alert that the filament had run out a minute later: a review, 2026-12-22.
            # Asked for twice, the first one did pause it, and is still no news.)
            expected.pop(m.id)
            if before is not None:
                expected[m.id] = before
        if action == "pause" and reading.ok and reading.job_id:
            from .freeze import FREEZER
            FREEZER.paused(m.id, reading.job_id, "a voice")
        log.info("machine %s: %s (%s, %.1f s)", m.id, action, "done" if reading.ok else "not done",
                 time.monotonic() - started)
        return reading
    act = Act(m, asked_as(m, action), do)
    with _announcing(act, doing):   # (said before it is done, with a moment to say "stop" in: Act)
        yield (f"{cmd.called[:1].upper()}{cmd.called[1:]}. " if cmd.called else "") + \
            known_kinds()[m.kind].says.get(action, ("Doing that on {}.",))[0].format(m.called)
        if heard is not None:
            await heard()
        act.announced.set()
        await act.begun.wait()
    await asyncio.wait({act.task})
    reading = act.reading
    if reading.card and show is not None:
        try:
            await show(reading.card)
        except Exception as e:  # noqa: BLE001 -- the screen is extra: what is said still gets said
            log.debug("couldn't show %s's reading: %s", m.id, e)
    for line in reading.lines[:4]:   # (a NanoDrop's: the amount, its ratios, a word on them, "note it down yourself")
        yield line


# ---- starting a print (the "start" scope) ----

def _may_start(m: Machine) -> str:
    """Why Puck won't start a print on this printer, or "" if it may."""
    if getattr(_adapter(m.kind), "start", None) is None:
        return f"I can't start prints on {m.called}."
    if not m.may("start"):
        return (f"I may not start prints on {m.called}. You can let me, with tools/puck machines scopes {m.id} "
                "read,act,start.")
    return why_not_now(m)


async def _waiting(known: list[Machine]) -> AsyncIterator[str]:
    from . import prints
    under_way = list(_STARTS.values())
    kept = await asyncio.to_thread(prints.kept)
    for act in under_way:
        yield starting(act)
    going = {act.job.name for act in under_way}
    kept = [j for j in kept if j.name not in going]
    jobs, doubted = [j for j in kept if not j.sent], [j for j in kept if j.sent]
    if not jobs:
        yield f"Nothing {'else ' if going else ''}is waiting to print."
    else:
        yield (f"{len(jobs)} prints are waiting:" if len(jobs) > 1 else "One print is waiting:")
    for job in jobs[:MOST_TOLD]:
        for_ = next((k.called for k in known if k.id == job.printer), "")
        yield f"{job.said}, {job.how_much()}" + (f", for {for_}." if for_ else ".")
    for job in doubted[:MOST_TOLD]:
        yield f"I sent {job.called} {_when(job.sent)}, and can't say whether it started."


def _when(stamp: str) -> str:
    """When a print was queued, or sent, as said: "today at 2:05 PM"."""
    return commands.say_when(stamp[:16].replace("T", " "))


async def _offer_print(cmd: commands.Command, m: Machine, offer, ask_which=None) -> AsyncIterator[str]:
    """Said back, and offered: what it is, how long, how much filament, and "Is the bed clear?". Started only by the
    yes that follows (machine_print_go, carrying this file's hash)."""
    from . import prints
    why = _may_start(m)
    if why:
        yield why
        return
    for act in list(_STARTS.values()):   # (sent once: neither this printer another, nor this print a second time)
        if act.m.id == m.id or not prints.means_the_one(cmd.text) and prints.find(cmd.text, [act.job]) is not None:
            yield starting(act)
            return
    kept = [j for j in await asyncio.to_thread(prints.kept, m.id)
            if j.name not in {act.job.name for act in _STARTS.values()}]
    jobs, doubted = [j for j in kept if not j.sent], [j for j in kept if j.sent]
    # (one that may have been printed is offered only when it is asked for by its name: never as "the print" that waits)
    named = [] if prints.means_the_one(cmd.text) else prints.fits(cmd.text, jobs) or prints.fits(cmd.text, doubted)
    job = prints.find(cmd.text, named or jobs)
    if job is None and named:   # (never the first that fits: the older of two slices was printed so)
        if len({j.called for j in named}) == len(named):
            _which(ask_which, cmd, {j.called: j.called for j in named})
            yield (f"More than one goes by that name: {' or '.join(j.called for j in named[:4])}. Which one? "
                   "Say print, then its name.")
        else:   # (staged before a new one took the old one's place: prints.stage)
            each = ", and ".join(f"{j.how_much()}, from {_when(j.staged)}" for j in named[:4])
            yield (f"{len(named)} prints are waiting by that name: {each}. Take one out with tools/puck machines "
                   "unstage, and ask me again.")
        return
    if job is None and not jobs:
        yield (f"Nothing is waiting to print on {m.called}. " +
               (f"I sent {doubted[-1].called} {_when(doubted[-1].sent)}, and can't say whether it started: ask for it "
                "by name, and I'll send it again." if doubted else
                "Put a sliced file in its queue with tools/puck machines stage."))
        return
    if job is None:
        names = " or ".join(j.called for j in jobs[:4])
        if prints.means_the_one(cmd.text):   # ("start a print on the Prusa", with more than one waiting)
            _which(ask_which, cmd, {j.called: j.called for j in jobs})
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
    if job.sent:
        note = f"I sent it {_when(job.sent)} already, and can't say whether it was printed. {note}".rstrip()
    if job.replaced[1]:
        note = f"It takes the place of the one from {_when(job.replaced[1])}. {note}".rstrip()
    if others := [j.called for j in named if j.name != job.name]:   # (it is called so: they have it as an alias)
        others = " and ".join(others) + (" goes" if len(others) == 1 else " go")
        note = f"{others[0].upper()}{others[1:]} by that name too. {note}".rstrip()
    yield f"{job.said}: {job.how_much()}, on {m.called}." + (f" {note}" if note else "")
    yield "Is the bed clear? Say yes to start it."
    # Offered only now, once the question is asked: cut off before it (a tap, an alert), there is nothing a yes could
    # answer. (It was offered before the description, and a "yes" after a tap that cut it short started the print.)
    offer(commands.Command("machine_print_go", label=m.id, text=f"{job.name}@{job.sha}"),
          f"start {job.called} on {m.called}")
    log.info("machine %s: offered to print %s (%s)", m.id, job.name, job.sha)


async def _start_print(cmd: commands.Command, m: Machine, doing=None, heard=None) -> AsyncIterator[str]:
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
    for act in list(_STARTS.values()):   # (a second yes, on another watch, or once the connection was back: sent once)
        if act.m.id == m.id or act.job.name == job.name:
            yield starting(act)
            return
    adapter = _adapter(m.kind)
    loop, key = asyncio.get_running_loop(), secret(m.id)

    def note(how, *to) -> None:
        try:
            how(job, *to)
        except OSError as e:
            log.warning("couldn't take %s out of the print queue: %s", job.name, e)

    def send() -> Reading:
        """The start, and what follows from it, in its own thread to the end: what was sent leaves the queue, and is
        watched for alerts, also when nobody waits for the answer any more -- an alert said over it, or a big file
        outlasting START_S. Done after the wait, both were skipped then, and the print started all the same (the
        review, 2026-12-21). What the person says to stop it is seen in there (called_off)."""
        note(prints.doubt, m.id)   # (until it is known what came of it: Puck may be stopped meanwhile)
        try:
            reading = adapter.start(m, key, job)
        except Exception:
            note(prints.waits_on)
            raise
        if reading.ok:   # (watched for alerts from now: alerts.py, on the event loop that looks)
            from . import alerts
            try:
                loop.call_soon_threadsafe(alerts.WATCHER.started, m.id, job.called)
            except RuntimeError:   # (Puck is stopping)
                pass
        sent = reading.ok or reading.trouble   # (at least: never sent twice from the queue)
        note(prints.doubt if reading.unsure else prints.started if sent else prints.waits_on)
        return reading

    async def do() -> Reading:
        started = time.monotonic()
        try:
            reading = await asyncio.to_thread(send)
        except Exception as e:  # noqa: BLE001
            log.warning("couldn't start %s on %s: %s: %s", job.name, m.id, type(e).__name__, str(e)[:200])
            reading = Reading([f"I couldn't reach {m.called}, so it didn't start."], ok=False)
        log.info("machine %s: print %s (%s, %s, %.1f s)", m.id, job.name, job.sha,
                 "started" if reading.ok else "not started", time.monotonic() - started)
        return reading
    act = Act(m, f"print {job.called} on {m.called}", do, job)
    with _announcing(act, doing):   # (said before it is done, with a moment to say stop: Act)
        yield f"Starting {job.called} on {m.called}."
        if heard is not None:
            await heard()
        act.announced.set()
        await act.begun.wait()
    # (waited for as long as the file takes to go up: START_S at least, more for a big one -- adapter.start_s)
    await asyncio.wait({act.task}, timeout=adapter.start_s(job) if hasattr(adapter, "start_s") else adapter.START_S)
    if not act.over:
        yield f"{m.said} didn't answer in time, so I can't say whether it started. Ask me how it is."
        return
    reading = act.reading
    for line in reading.lines[:3]:
        yield line
    if reading.ok and job.minutes:
        from .instruments import _left
        yield f"About {_left(job.minutes * 60)} to go. Ask me how the print is going."


def spoken_names() -> tuple[str, ...]:
    """The machines Puck can reach, as said: for "what can you reach?" (situation.py)."""
    return tuple(m.called for m in read())


from . import stop_words  # noqa: E402 -- (it is made of the names and patterns above)
