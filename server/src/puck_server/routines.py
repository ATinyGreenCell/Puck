"""Routines: what you teach Puck by voice, kept in your notebook beside the to-do list.

    ~/puck/notebook/routines.md

    # Routines

    - gel time: set a 45-minute gel timer; note that the gel started (taught 2026-12-20)

Said to Puck: "when I say gel time, set a 45-minute gel timer and note that the gel started" teaches one (or teaches
it again, differently), and Puck says back what it understood of each step; "gel time" -- or "it's gel time", "run
the gel time routine" -- runs it; "what routines do you know?" lists them; "forget the gel time routine" deletes one
("forget that routine", said right after teaching one, deletes that one).

**A routine is only ever Puck's own commands, said in order**: the ones a skill may have Puck do (skills.DOABLE) --
timers set and cancelled, a note, a to-do, the light, the screen, the volume. Each step is carried out exactly as if
it had been said then, through the same parser and the same code, with every guard it has: teaching one gives nobody
a way to do anything they couldn't have said. Nothing that asks back ("For how long?"), dictates, searches or deletes
can be a step. At most MOST_STEPS of them.

**Its words** can't be one of Puck's own commands, a skill's, words Puck would hear as other words ("yes please" is
heard as "please"), or words that mean something in a conversation ("go on", "next", "five minutes"): Puck says why
and keeps nothing. Right after Puck has asked you something, what you say is your answer, never a routine. A routine
is run as a skill (skills.Registry, origin "routine") by Puck's own code, in a thread, through the same doors.

**The file is yours**: edit a line or delete it, and Puck reads it again within seconds; a line it can't read is
left alone, and only the log says so. Like your notes and your to-do list it is your notebook's, so deleting what
was said (forget.py) leaves it, and says it was kept.
"""

from __future__ import annotations

import contextvars
import fcntl
import hashlib
import logging
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import commands, notebook
from .quickparse import normalize

log = logging.getLogger(__name__)

HEADER = "# Routines\n"
ABOUT = ("Taught to Puck by voice: \"when I say gel time, set a 45-minute gel timer and note that the gel "
         "started\". One routine a line; edit or delete lines as you like.")
MOST_STEPS = 5
LONGEST_TRIGGER = 40     # characters of the words that run it
MOST_TRIGGER_WORDS = 6
LONGEST_STEP = 200       # characters of one step
MOST_ROUTINES = 50
PARSES_AT_MOST = 24      # sentences tried as steps, for one teaching: a long ramble costs Puck's loop no more than this
CONTENT_KINDS = frozenset({"note", "todo_add"})   # steps whose words run on: "note that X, and Y" is one note
_LINE = re.compile(r"^\s*[-*]\s+(?P<trigger>[^:\n]{1,80}):\s+(?P<steps>.+?)(?:\s+\(taught (?P<taught>[^)]*)\))?\s*$")
_LONGEST_LINE = 2000     # characters: a longer line is no routine (and its pattern would take seconds over it)


def path() -> Path:
    return notebook.NOTEBOOK_DIR / "routines.md"


@dataclass(frozen=True)
class Routine:
    trigger: str              # the words that run it, as Puck matches them: "gel time"
    steps: tuple[str, ...]    # each as it was said: "set a 45-minute gel timer"
    taught: str = ""          # "2026-12-20"
    shown: str = ""           # the words as they were said, for saying them back: "PCR time"

    @property
    def words(self) -> str:
        return self.shown or self.trigger

    @property
    def said(self) -> str:
        """What it does, as Puck says it: "set a timer for 45 minutes called gel, then note down: The gel started"."""
        return said_of(self.steps)


# ---- the file ----

@contextmanager
def _locked():
    """One writer at a time, across processes too (a nightly job may read it while the server writes)."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p.parent / ".routines.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _lines() -> list[str]:
    p = path()
    try:
        return p.read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED).splitlines()
    except OSError:
        return []


def _write(lines: list[str]) -> None:
    """Atomically: a crash mid-write never leaves half a file."""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".routines-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines).rstrip("\n") + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def key(words: str) -> str:
    """The words that run a routine as Puck matches them: lower case, without "hey Puck", "please" or the stops."""
    from . import skills   # (skills imports this module)
    return skills.plain(words)


def _said_as(words: str) -> str:
    """The words as said, without the marks around them and with single spaces: what is said back, and stored."""
    words = words.replace("’", "'").strip(" \t\r\n,.!?;:\"“”'‘")
    return " ".join(words.split())


def _routine_of(line: str) -> Routine | None:
    line = line.rstrip()
    if len(line) > _LONGEST_LINE:
        return None
    m = _LINE.match(line)
    if m is None:
        return None
    steps = tuple(" ".join(s.split()) for s in m["steps"].split(";") if s.strip())
    trigger = key(m["trigger"])
    if not trigger or not steps:
        return None
    return Routine(trigger, steps, (m["taught"] or "").strip(), _said_as(m["trigger"]))


def read() -> list[Routine]:
    """Every routine in the file that can be read, first taught first (a line taught twice: the last one), with
    all its steps (one with too many can't run, and the registry says so: it isn't cut short in silence)."""
    out: dict[str, Routine] = {}
    for line in _lines():
        found = _routine_of(line)
        if found is not None:
            out.pop(found.trigger, None)
            out[found.trigger] = found
    return list(out.values())[:MOST_ROUTINES]


def signature() -> tuple:
    """What the file looks like now: when this changes, it is read again."""
    try:
        st = path().stat()
        return st.st_mtime_ns, st.st_size, st.st_ino
    except OSError:
        return (None, None, None)


def save(routine: Routine) -> Routine | None:
    """Keep it, in place of every line with the same words: returns the one it replaced, if any."""
    with _locked():
        lines = _lines() or [HEADER.rstrip("\n"), "", ABOUT, ""]
        before = None
        kept = []
        for line in lines:
            found = _routine_of(line)
            if found is not None and found.trigger == routine.trigger:
                before = found
                continue
            kept.append(line)
        steps = "; ".join(" ".join(s.replace(";", ",").split()) for s in routine.steps)
        kept.append(f"- {routine.words}: {steps} (taught {routine.taught})")
        _write(kept)
    return before


def remove(trigger: str) -> Routine | None:
    """Delete the routine these words run -- every line of it, a line written twice by hand included -- from the
    file: the one that ran, or None if there was none."""
    trigger = key(trigger)
    with _locked():
        lines, gone, kept = _lines(), None, []
        for line in lines:
            found = _routine_of(line)
            if found is not None and found.trigger == trigger:
                gone = found   # (the last of them: the one that ran)
                continue
            kept.append(line)
        if gone is not None:
            _write(kept)
    return gone


def known(words: str) -> Routine | None:
    """The routine these words name, if there is one."""
    trigger = key(words)
    return next((r for r in read() if r.trigger == trigger), None)


# ---- what is said ----

_LEAD = r"^\W*(?:(?:hey|hi|ok(?:ay)?|so|alright|all right|and|puck|from now on|listen|new routine)[\s,:]+)*"
_TEACHES = r"(?:when(?:ever)?|if|each time|every time|any ?time|once)\s+i\s+say"
_TEACH = re.compile(_LEAD + _TEACHES + r"\s+(?P<rest>.+?)\s*$", re.I | re.S)
_TEACH_IN = re.compile(r"\b" + _TEACHES + r"\b", re.I)
_QUOTED = re.compile(r"^[\"“'‘](?P<trigger>[^\"”'’]{1,60})[\"”'’]\s*[,:;.!?-]*\s*(?P<steps>.+)$", re.S)
# (a hyphen in the words is part of them -- "gel-time" -- and only a dash between spaces ends them)
_PUNCTUATED = re.compile(r"^(?P<trigger>[^,:;.!?\"“”]{1,60}?)(?:\s*[,:;.!?]+\s*|\s+[-–—]+\s+)(?P<steps>.+)$", re.S)
_STEPS_LEAD = re.compile(r"^(?:(?:then|and|also|you(?:'?ll| will| should| can| need to| have to)?|please|just|"
                         r"go ahead and|i want you to|i'?d like you to|i need you to|to|it means|that means|"
                         r"it should|that should|can you|could you|would you)[\s,]+)+", re.I)
# (a question, not steps: "can you set a timer" is a polite step, "will you stop the timer?" a question)
_QUESTION = re.compile(r"^(?:how|what|what'?s|why|when|where|who|which|whose|will|do|does|did|is|are|was|were|"
                       r"has|have|can|could|would|should|shall|may)\b", re.I)
_TALK = re.compile(r"^you (?:never|don't|do not|didn't|did not|always|keep|won't|will not|can't|cannot|just)\b", re.I)
_VERB = re.compile(r"^(?:set|start|begin|make|put|give|cancel|stop|delete|remove|clear|kill|end|note|take|jot|add|"
                   r"write|log|record|remind|turn|switch|flash ?light|torch|light|dim|brighten|lower|raise|go|"
                   r"blackout|black out|red|night|dark|volume|louder|quieter|mute|whisper|screen|brightness|mark)\b", re.I)
# (between steps: a comma or a semicolon, "and", "then", or the end of a sentence: "...a 45 minute timer. Also
# note that the gel started." was two steps, kept as one, and the note never written: the review)
_SEP = re.compile(r"\s*,\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+then\s+|\s+and\s+|\s*;\s*|(?<=[a-z0-9])[.!]\s+",
                  re.I)
_SAY_LIST = re.compile(
    r"(?:what|which)(?: are)?(?: the| my| your)? routines?(?: (?:do|have) (?:you|i)(?: got)?(?: know| have| taught(?: you)?)?|"
    r" have i taught you| are there| can you do| do i have)|"
    r"(?:what|which) are (?:my|your|the) routines|(?:do i have|have i taught you|are there) any routines|"
    r"(?:list|read|say|go through|tell me)(?: me)?(?: all)? (?:my|your|the) routines|(?:my|your) routines")
_FORGET = re.compile(r"(?:forget|delete|remove|drop|scrap|get rid of|unlearn|stop doing)(?: about)? "
                     r"(?:(?:the|my|that|this|your) )?(?:routine (?:called |named |for )?(?P<a>.+)|(?P<b>.+?) routine)")
_FORGET_WORDS = re.compile(r"(?:forget|delete|remove|unlearn) (?P<c>.+)")
_THAT_ONE = {"that", "this", "it", "the last", "my last", "last", "the last one"}
_INSIDE = contextvars.ContextVar("puck_reading_a_step", default=False)


def parse(text: str) -> commands.Command | None:
    """Teaching, listing or forgetting a routine, or None. (Running one is the skills' business: Registry.match.)
    "Forget that routine" is Command("routine_forget") with no words: the one just taught, as the session knows."""
    if _INSIDE.get():   # (a step is read with parse(), and a step is never itself a routine: no teaching inside one)
        return None
    said = commands.strip_wake(text) or ""
    m = _TEACH.match(said)
    if m is not None:
        taught = teaching(m["rest"])
        if taught is None:
            return None
        trigger, steps = taught
        if said.rstrip().endswith("?") and not all(_doable(step) for step in steps):
            return None   # ("When I say the wake word quietly, can you hear me okay?" is a question, for the model)
        return commands.Command("routine_teach", label=trigger, text="\n".join(steps))
    flat = key(said)
    if not flat or len(flat) > 200:
        return None
    if _SAY_LIST.fullmatch(flat):
        return commands.Command("routine_list")
    m = _FORGET.fullmatch(flat)
    if m is not None and (which := (m["a"] or m["b"] or "").strip()) and len(which) <= 80:
        # Only a routine there is: "forget that I have a morning routine" is a fact to forget, and "delete the routine
        # from my to-do list" a to-do (the review found both taken here)
        if which in _THAT_ONE:
            return commands.Command("routine_forget") if read() else None
        # (with its article too: "forget the plates routine" is the routine "the plates": the third review)
        whole = flat.split(" ", 1)[1].removeprefix("about ").removesuffix(" routine")
        for words in (which, whole):
            if (r := known(words)) is not None:
                return commands.Command("routine_forget", label=r.trigger)
        return None
    # "forget gel time": a routine's words, exactly as said ("forget about lunch today" is about lunch, not "lunch")
    m = _FORGET_WORDS.fullmatch(_said_as(said).lower())
    if m is not None and len(m["c"]) <= 80 and (r := known(m["c"])) is not None and key(m["c"]) == r.trigger \
            and m["c"] == r.words.lower():
        return commands.Command("routine_forget", label=r.trigger)
    return None


def teaching(rest: str) -> tuple[str, list[str]] | None:
    """("gel time", ["set a 45-minute gel timer", "note that the gel started"]) out of what follows "when I say" -- the
    words as said (teach() checks Puck would hear them so) -- or None when what follows is a question, or no step of it
    is a command Puck knows. Quotes or a comma say where the words end; without them, the shortest words before a step
    that reads."""
    rest = rest.strip()
    budget = [PARSES_AT_MOST]   # (shared by every way of reading it: commands.parse runs on Puck's own loop)
    for shape in (_QUOTED, _PUNCTUATED):
        m = shape.match(rest)
        if m is not None:
            if _TALK.match(m["steps"].strip()) or _QUESTION.match(_STEPS_LEAD.sub("", m["steps"].strip())):
                return None
            steps = steps_of(m["steps"], budget)
            if steps is not None:
                return _said_as(m["trigger"]), steps
    words = rest.split()
    for n in range(1, min(MOST_TRIGGER_WORDS, len(words) - 1) + 1):
        if _TALK.match(" ".join(words[n:])):
            return None   # ("when I say stop you never stop" is a complaint, for the model)
        tail = _STEPS_LEAD.sub("", " ".join(words[n:]))
        if _QUESTION.match(tail):
            return None
        if not _VERB.match(tail):
            continue
        steps = steps_of(tail, budget)
        if steps is not None:
            return _said_as(" ".join(words[:n])), steps
    return None


def _one(words: str) -> commands.Command | None:
    words = " ".join(words.split()).strip(" ,.!?;:")
    if not words or len(words) > LONGEST_STEP or _TEACH_IN.search(words):
        return None   # (a teaching inside a step is never a step: "...and when I say plates, set..." was one)
    token = _INSIDE.set(True)
    try:
        cmd = commands.parse_one(words)   # (where one step ends and the next begins is looked for here: steps_of)
    finally:
        _INSIDE.reset(token)
    return cmd if cmd is not None and cmd.then is None else None


def _doable(step: str) -> bool:
    from .skills import DOABLE   # (skills imports this module)
    cmd = _one(step)
    return cmd is not None and cmd.kind in DOABLE


def _tidy(step: str) -> str:
    return " ".join(_STEPS_LEAD.sub("", step.strip()).split()).strip(" ,.!?;:")


def steps_of(text: str, budget: list[int] | None = None) -> list[str] | None:
    """The steps in what was said, each a command on its own ("set a timer for 5 minutes and note that it started" is
    two, "note that the gel started and the buffer is fresh" one note). Split where each part reads; kept whole only
    where the whole is a note or a to-do, whose words run on. Otherwise, when no split reads, every part, so that
    teach() can say which one it can't do ("...set a 2 minute timer and text Dave" had the texting dropped without a
    word: the review). None when not even the first part is a command, or not within `budget` sentences tried."""
    budget = budget if budget is not None else [PARSES_AT_MOST]
    text = _STEPS_LEAD.sub("", text.strip()).strip(" ,.!?;:")
    if not text or len(text) > LONGEST_STEP * (MOST_STEPS + 3):
        return None
    seps = list(_SEP.finditer(text))[:2 * (MOST_STEPS + 3)]
    known_: dict[int, list[str] | None] = {}

    def reads(words: str) -> commands.Command | None:
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        return _one(words)

    def after(start: int, depth: int) -> list[str] | None:
        if depth >= MOST_STEPS + 3:   # (more than a routine may have: teach() says so, rather than a note taking them)
            return None
        if start in known_:
            return known_[start]
        found = None
        for m in seps:
            if m.start() <= start:
                continue
            if reads(text[start:m.start()]) is None:
                continue
            rest = after(m.end(), depth + 1)
            if rest is not None:
                found = [_tidy(text[start:m.start()]), *rest]
                break
        if found is None:
            whole = _tidy(text[start:])
            cmd = reads(whole)
            later = [m for m in seps if m.start() > start]
            if cmd is not None and (cmd.kind in CONTENT_KINDS or _covers(cmd, text[later[-1].end():] if later else "")):
                found = [whole]   # ("a 20 minute timer for the wash and stain": the timer's name holds the rest)
            elif cmd is not None and not later:
                found = _at_a_verb(whole, reads)   # ("set a 5 minute timer note that the wash started", unsaid commas)
        known_[start] = found
        return found
    steps = after(0, 0)
    if steps is not None:
        return steps
    parts = [p for p in (_tidy(x) for x in _SEP.split(text)) if p][:MOST_STEPS + 3]
    return parts if len(parts) > 1 and _one(parts[0]) is not None else None


_STEP_STARTS = re.compile(r"\s(?=(?:note that|make a note|add|turn|switch|set|start|dim|brighten|cancel)\b)", re.I)


def _covers(cmd: commands.Command, words: str) -> bool:
    """Does what was understood hold these words (they are the timer's name, the note's text)?"""
    have = set(re.findall(r"[a-z0-9]+", f"{cmd.label} {cmd.text}".lower()))
    want = set(re.findall(r"[a-z0-9]+", words.lower()))
    return bool(want) and want <= have


def _at_a_verb(text: str, reads) -> list[str] | None:
    """A command run on into another with no comma said ("set a 5 minute timer note that the wash started"): split
    before the second one's verb, when both halves read -- or kept whole when the whole holds every word."""
    whole = reads(text)
    for m in _STEP_STARTS.finditer(text):
        left, right = text[:m.start()].strip(), text[m.end():].strip()
        if whole is not None and _covers(whole, right):
            break
        if reads(left) is not None and reads(right) is not None:
            return [_tidy(left), _tidy(right)]
    return [_tidy(text)] if whole is not None else None


def described(cmd: commands.Command, step: str) -> str:
    """What Puck will do for a step, from what it understood of it -- not the words said back, which promised a note
    that was never written when the parser read only the first sentence of two (the review)."""
    kind = cmd.kind
    if kind == "timer_set" and cmd.seconds:
        return f"set a timer for {commands.say_duration(cmd.seconds)}" + (f" called {cmd.label}" if cmd.label else "")
    if kind == "timer_cancel":
        return "cancel all your timers" if cmd.every else f"cancel the {cmd.label} timer" if cmd.label else \
            "cancel the timer"
    if kind == "note" and cmd.text:
        return f"note down: {cmd.text.rstrip(' .')}"
    if kind == "todo_add" and cmd.text:
        return f"add {cmd.text.rstrip(' .')} to your to-do list"
    if kind == "flashlight":
        return "turn the flashlight off" if cmd.label == "off" else "turn the flashlight on" \
            if cmd.label in ("", "white") else f"turn on the {cmd.label.lower()} light"
    if kind == "screen_mode":
        return "switch to blackout mode" if cmd.label == "blackout" else "switch blackout mode off"
    if kind == "screen_brightness":
        if cmd.change:
            return "dim the screen" if cmd.level < 0 else "brighten the screen"
        return f"set the screen to {cmd.level:g} percent"
    if kind in ("whisper_on", "whisper_off"):
        return "whisper" if kind == "whisper_on" else "stop whispering"
    if kind == "volume":
        if cmd.change:
            return "turn the volume down" if cmd.level < 0 else "turn the volume up"
        return f"set the volume to {cmd.level:g} percent"
    return step.rstrip(" .")


def said_of(steps: tuple[str, ...] | list[str]) -> str:
    out = []
    for step in steps:
        cmd = _one(step)
        out.append(described(cmd, step) if cmd is not None else step.rstrip(" ."))
    return ", then ".join(out)


# ---- teaching ----

_MEANS_SOMETHING = re.compile(
    r"(?:yes|yes please|no|no thanks|yeah|yep|nope|nah|ok(?:ay)?|sure|right|fine|cool|great|nice|perfect|got it|i see|"
    r"next|what'?s next|back|done|all done|finished|stop|quiet|shut up|enough|go|start|again|more|tell me more|"
    r"what else|repeat|cancel|undo|never ?mind(?: that)?|delete that|scratch that|forget it|forget that|"
    r"go on|continue|carry on|keep going|go ahead|do it|skip|wait|hold on|hang on|one (?:sec|second|moment)|"
    r"where were we|end(?: the)? entry|not now|not yet|later|thanks|thank you|please|hey|hello|hi|bye|good ?bye|"
    r"good night|puck|what|why|how|really|and|so|then|help)")


def trigger_trouble(shown: str, new: bool = False) -> str:
    """Why these words -- as said -- can't run a routine, as Puck says it; '' when they can. new: it is being taught
    now, and may not start with an answer to something Puck offers either ("all clear", "print it"). One taught before
    those were answers (2026-12-22) goes on running: they are only one while Puck waits for one."""
    lower = shown.lower()
    if not lower or not re.search(r"[a-z]", lower):
        return "I didn't catch the words that should start it."
    if len(lower) > LONGEST_TRIGGER or len(lower.split()) > MOST_TRIGGER_WORDS:
        return f"\"{shown}\" is a lot to say. Pick something shorter to start a routine with."
    heard = key(shown)
    # (numbers are heard as digits, and that is all right: "round two" is matched as "round 2" whichever way it is
    # said. Anything else Puck would leave out of them -- "please", "for me", "hey Puck" -- makes them other words.)
    if heard != lower and heard != " ".join(normalize(lower).split()):
        return (f"I'd hear \"{shown}\" as just \"{heard}\". Pick words I'd hear whole." if heard else
                f"\"{shown}\" is just how a sentence starts when we talk, so it can't start a routine.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9 '.\-]*", heard):
        return f"I can only start a routine with plain words, and \"{shown}\" isn't."
    checks = (commands.is_backchannel, commands.is_go_ahead, commands.changes_mind, commands.is_repeat,
              commands.is_left_off, commands.is_guest_end, commands.is_stop_while_ringing,
              lambda t: commands.is_dictation_end(t), lambda t: commands.parse_followup(t) is not None,
              lambda t: commands.parse_duration_answer(t) is not None,
              lambda t: commands.parse_lone_duration(t) is not None, lambda t: commands.parse_training(t) is not None,
              lambda t: commands.answer_to_go_on(t) is not None, lambda t: commands.parse_hearing_apply(t) is not None,
              lambda t: commands.parse_protocol_step(t, offered_timer=True, after_step=True) is not None)
    if new:
        checks += (commands.answers_some_offer,)
    means = _MEANS_SOMETHING.fullmatch(heard) is not None
    for check in checks:
        if means:
            break
        try:
            means = bool(check(heard))
        except Exception:  # noqa: BLE001 -- a check that can't say is taken as a yes: better no routine than a hijack
            means = True
    if means:
        return f"\"{shown}\" already means something when we talk, so it can't start a routine."
    if commands.parse(heard) is not None:
        return f"\"{shown}\" is already one of my own commands, so it can't start a routine."
    return ""


_CAN = ("A routine can set and cancel timers, note something down, add to your to-do list, and switch the light, "
        "the screen and the volume.")


def teach(words: str, steps: list[str], registry=None, today: date | None = None) -> str:
    """Keep a routine, and say so -- or say why not, and keep nothing. `words`: the words that start it, as said."""
    return teach_one(words, steps, registry, today)[0]


def teach_one(words: str, steps: list[str], registry=None, today: date | None = None) -> tuple[str, Routine | None]:
    """(what Puck says, the routine kept or None)."""
    from . import skills
    shown = _said_as(words)
    if why := trigger_trouble(shown, new=True):
        return why, None
    trigger = key(shown)
    steps = [" ".join(s.split()) for s in steps if s.strip()]
    if not steps:
        return f"I didn't catch what {shown} should do.", None
    for step in steps:
        if _TEACH_IN.search(step):
            return "Teach me one routine at a time: say the second one after this.", None
    if len(steps) > MOST_STEPS:
        return f"A routine can have at most {MOST_STEPS} steps, and that was {len(steps)}. I kept nothing.", None
    for step in steps:
        cmd = _one(step)
        if cmd is None:
            return f"I can't make \"{step}\" a step: it isn't something I know how to do. I kept nothing.", None
        if cmd.kind == "note_start":
            return (f"\"{step}\" would start a dictation, which a routine can't. Say what to note instead: note that "
                    "the gel started."), None
        if cmd.kind not in skills.DOABLE:
            return f"\"{step}\" isn't something a routine can do, so I kept nothing. {_CAN}", None
    reg = registry if registry is not None else skills.registry()
    taken = reg.match(trigger)
    if taken is not None and not (taken.origin == "routine" and taken.examples[0] == trigger):
        return f"My {taken.called} already answers \"{shown}\", so it can't start a routine. Pick other words.", None
    existing = read()
    if len(existing) >= MOST_ROUTINES and all(r.trigger != trigger for r in existing):
        return f"I already know {MOST_ROUTINES} routines. Forget one first.", None
    routine = Routine(trigger, tuple(steps), f"{today or date.today():%Y-%m-%d}", shown)
    try:
        before = save(routine)
    except OSError:
        log.exception("couldn't write the routines file")
        return "I couldn't write that routine down, so I don't know it.", None
    trouble = reg.routines_changed()
    if trouble.get(trigger):   # (it can't be run after all: taken back, rather than kept and never run)
        remove(trigger)
        reg.routines_changed()
        return f"I can't keep that routine: {trouble[trigger].replace('_', ' ')}.", None
    if before is not None and before.steps != routine.steps:
        return f"Changed. When you say {shown}, I'll {said_of(routine.steps)} instead.", routine
    return f"Got it. When you say {shown}, I'll {said_of(routine.steps)}.", routine


def forget(which: str, registry=None) -> str:
    """Forget the routine these words name ('' -- "forget that routine" -- with nothing just taught: ask which)."""
    from . import skills
    if not which:
        return "Which routine? Say forget, then its words, then routine."
    try:
        gone = remove(which)
    except OSError:
        log.exception("couldn't write the routines file")
        return "I couldn't change the routines file."
    if gone is None:
        known_ = read()
        return (f"I don't have a routine called {which}." +
                (f" I know {_names(known_)}." if known_ else ""))
    (registry if registry is not None else skills.registry()).routines_changed()
    return f"Forgotten. {gone.words[0].upper()}{gone.words[1:]} doesn't do anything any more."


def _names(routines: list[Routine]) -> str:
    names = [r.words for r in routines]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def say_list(registry=None) -> list[str]:
    """The routines that run, as Puck will do them, and those that can't, with why (a hand-written line that can't
    run was read out as if it did: the review)."""
    from . import skills
    reg = registry if registry is not None else skills.registry()
    reg.routines_changed()
    running = {s.examples[0] for s in reg.all() if s.origin == "routine"}
    trouble = dict(reg.routine_trouble)
    every = read()
    good = [r for r in every if r.trigger in running]
    if not good and not trouble:
        return ["You haven't taught me any routines yet. Say something like: when I say gel time, set a 45-minute "
                "gel timer and note that the gel started."]
    out = [f"You've taught me {len(good)} routine{'s' if len(good) != 1 else ''}."] if good else []
    for r in good[:6]:
        out.append(f"{r.words[0].upper()}{r.words[1:]}: {said_of(r.steps)}.")
    if len(good) > 6:
        out.append(f"And {len(good) - 6} more, in routines.md in your notebook.")
    shown = {r.trigger: r.words for r in every}
    for trigger, why in list(trouble.items())[:3]:
        words = shown.get(trigger, trigger)
        out.append(f"{words[0].upper()}{words[1:]} can't run: {why.replace('_', ' ')}.")
    return out


# ---- as skills ----

def as_skill(routine: Routine):
    """A routine as the skills run it: Puck's own code, which has Puck do each step through ask.do, in order. A step
    Puck can't do is said, and the rest are done."""
    from . import skills

    async def run(ask):
        out: list[str] = []
        for step in routine.steps:
            try:
                out += await ask.do(step)
            except skills.Refused:
                out.append(f"I couldn't do \"{step}\": a routine can't do that.")
        return out

    esc = r"\s+".join(re.escape(w) for w in routine.trigger.split())
    # (its own name: "...buffer a" and "...buffer b" cut short, or "gel-time" and "gel time", were one name twice)
    slug = re.sub(r"[^a-z0-9]+", "_", routine.trigger).strip("_")[:22].strip("_") or "words"
    name = f"routine_{slug}_{hashlib.sha256(routine.trigger.encode()).hexdigest()[:8]}"
    # (its words alone, or asked for as a routine -- never "the plates", which answered a question about plates and
    # ran the plates routine: the second review)
    patterns = (rf"(?:(?:it'?s|its|time for)\s+)?{esc}(?:\s+routine)?",
                rf"(?:run|do|start)\s+(?:(?:the|my)\s+)?{esc}(?:\s+routine)?")
    return skills.Skill(
        name=name, said=f"{said_of(routine.steps)} when you say {routine.words}"[:skills.LONGEST_SAID],
        examples=(routine.trigger,), patterns=patterns, does=True, listed=False, run=run, origin="routine",
        file=str(path()))
