"""Another model on the Tiiny box for a while, and Puck's own brain back after: for trying a coding model where Puck lives.

    swap                    what is loaded, what else is on the box, and what would have to go for it
    swap qwen3.8            that one in (part of its name will do)
    swap qwen3.8 -- CMD     ...for as long as CMD runs, which finds it at $OPENAI_BASE_URL under the name $SWAP_MODEL
    swap share              no swap: code with Puck's own brain, which stops reading ahead for Puck meanwhile
    swap back               Puck's own again (or tell Puck: "take your brain back")

On the box itself, where tools/box-install puts it, or from your own computer: tools/puck swap qwen3.8.

The box has room for one big model and perhaps a smaller one. Loaded by hand over Puck's brain, another one was thrown out
again under your hands: every five minutes Puck has the box read the beginning of the next conversation
(TiinyBrain.keep_read), which names Puck's own model, and the bridge loads whatever is named; and a question that fails
has Puck take the box back (boxcheck.py). So a loan is written down first, in data/brain-lent.json, and everything that
would ask the box looks there:

* **Out** (it doesn't fit beside Puck's brain): Puck asks the box for nothing. Timers, notes, machines, alerts and whatever
  else needs no brain go on, and a question that needs one is told whose turn it is.
* **Beside** (it does): both are loaded, and Puck answers as ever.
* **Shared** (Puck's own brain): Puck answers, and only reads nothing ahead. The box keeps the last prompt it read and
  nothing else, so what Puck reads ahead costs a coding tool the whole of its own, tens of thousands of tokens, again.

In all three the night's work waits, as it does for somebody talking (talking.now). And a loan ends by itself once nothing
has been asked of the box for IDLE_MIN minutes: a model somebody forgot about is a Puck without a brain.

A loan made for a command ends with it, and the command with the loan, where its model had a place of its own: its next
question would name that model, and the bridge would load it again, over Puck's brain.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import fcntl
import json
import logging
import os
import re
import secrets
import signal
import subprocess
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .builds import _alive, _born, _family
from .config import DATA_DIR, SERVER_ROOT, Settings
from .environment import theirs
from .record import write_private

log = logging.getLogger(__name__)

FILE = DATA_DIR / "brain-lent.json"
_REAL = FILE
OUT, BESIDE, SHARED = "out", "beside", "shared"
IDLE_MIN = 30.0          # nothing asked of the box for this long, and the loan is over
LOOK_EVERY_S = 15.0      # how often the server looks whether it is: a request from another computer goes past the bridge and
#                          its log, and is only seen while the box is at it
FINISH_S = 20.0          # what Puck is in the middle of saying is let finish, this long at most, before its brain goes
WATCH_S = 0.5            # how often `swap NAME -- CMD` looks whether the model is still lent,
LETS_GO_S = 10.0         # ...how long CMD has to end when it isn't, before it is made to,
TAKEN_BACK = 75          # ...and what `swap` itself ends with then (EX_TEMPFAIL: later it may work)
# What of the NPU's memory no list of models shows: Puck's own voice and ear run there too. (26.2 GB of 47.9 in use with
# only its brain loaded, 23 GB; and Qwen3.8-27B, 48 + 52 = 100% by the list, took 26 s to say that it doesn't fit beside it,
# where Nemotron, 48 + 38, did: tried on the box, 2026-12-31.)
VOICE_AND_EAR = 8
BRIDGE_UNIT = "puck-bridge"   # the box's service whose log says when something was last asked


class Lent(RuntimeError):
    """Puck's brain is out on loan. Its words are said to whoever asked, as they stand (TiinyBrain._box_trouble)."""


class CantSwap(Exception):
    """...for the reason in it, told to whoever typed the command."""


@dataclass(frozen=True)
class Loan:
    model: str                    # whose turn it is: "Qwen/Qwen3.8-27B"
    how: str = OUT
    since: float = 0.0
    moved: tuple[str, ...] = ()   # what else was taken out for it, and goes in again after
    idle_min: float = IDLE_MIN    # (0: until it is given back)
    moving: str = ""              # "in" or "back": models are being loaded this moment
    id: str = ""                  # this loan and no other: a command gives back its own, not one that somebody made since
    pid: int = 0                  # of the command it is for (`swap NAME -- CMD`), and ends with. 0: lent by hand
    born: str = ""                # ...which process of that number, and in which run of the machine (builds._born)

    @property
    def quiet(self) -> bool:
        """Is Puck to have nothing read ahead?"""
        return self.how != BESIDE or bool(self.moving)

    @property
    def over(self) -> str:
        """Why nobody can have it any more, or "". (After a power cut, or a `kill -9`, Puck went without its brain for the whole of
        --idle, and with --idle 0 for good: a review, 2027-01-01.)"""
        boot = _born(os.getpid()).partition("/")[0]
        if self.born and boot and self.born.partition("/")[0] != boot:
            return "the box has been started anew"
        return "what it was for has ended" if self.pid and self.born and not _alive(self.pid, self.born) else ""


def short(model: str) -> str:
    """"Qwen/Qwen3.8-27B" -> "Qwen3.8-27B": as it is said."""
    return (model or "").split("/")[-1].split(":")[0] or "another model"


# ---- what everything that would ask the box looks at ----

_seen: tuple[tuple, Loan | None] = ((), None)
ASKED_BACK = "brain-asked-back"   # its date, in data/: when they last told Puck to take its brain back. The night's work lends it no more that night


def now() -> Loan | None:
    """The loan there is, or None. (A look at a file's date, mostly: this is asked before every question.)"""
    global _seen
    if FILE == _REAL and getattr(sys.modules.get("__main__"), "__package__", None) == "unittest":
        return None   # (the suite, run where a brain is lent just now, is no part of that: as talking.py)
    try:
        st = FILE.stat()
        mark = (str(FILE), st.st_ino, st.st_mtime_ns, st.st_size)
        if mark == _seen[0]:
            return _seen[1]
        d = json.loads(FILE.read_text(encoding="utf-8"))
        loan = Loan(str(d["model"]), str(d.get("how") or OUT), float(d.get("since") or 0.0), tuple(map(str, d.get("moved") or ())),
                    float(d.get("idle_min", IDLE_MIN)), str(d.get("moving") or ""),
                    str(d.get("id") or ""), int(d.get("pid") or 0), str(d.get("born") or ""))   # (none of these before 2027-01-01)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as e:
        log.warning("couldn't read who has my brain (%s): taken for nobody", type(e).__name__)
        return None
    _seen = (mark, loan)
    return loan


def out() -> Loan | None:
    """The loan, when it leaves Puck without a brain."""
    loan = now()
    return loan if loan is not None and (loan.how == OUT or loan.moving and loan.how != SHARED) else None


def refuse() -> None:
    """Before anything is asked of the box: raises Lent when Puck's brain isn't there to be asked."""
    if (loan := out()) is not None:
        raise Lent(said(loan))


def said(loan: Loan) -> str:
    if loan.moving == "back":
        return "My brain is on its way back. Ask me again in half a minute."
    return (f"I can't think about that now: {short(loan.model)} has my brain's place on the box. "
            "Say \"take your brain back\" when you're done with it.")


def trouble() -> str:
    """The same in half a sentence, for "is anything not working?" (health.py); "" when Puck has its brain."""
    loan = out()
    if loan is None:
        return ""
    return "on its way back" if loan.moving == "back" else f"lent to {short(loan.model)}, until you say \"take your brain back\""


# ---- what is said about it ----

_YOUR_BRAIN = r"your (?:own |real |usual |normal )?(?:brain|mind)"
_WHEN = r"(?: (?:now|again|please|right now|already|then|from (?:it|them|the coder)))*"
_DONE = (
    r"(?:(?:i'?m|i am|we'?re|we are) )?(?:all )?(?:done|finished|through) (?:with (?:the |that )?(?:coder|coding(?: model)?|other (?:model|brain)|box|loan|swap|it)|coding)"
    r"(?: (?:now|for (?:now|today|tonight)))?"
    r"|(?:unload|stop|quit|kick out|throw out) the (?:coder|coding model|other (?:model|brain))"
    r"|(?:i |we )?(?:don'?t|do not) need the (?:coder|coding model|other (?:model|brain)) any ?more"
    r"|swap back(?: (?:now|again|please))?|(?:end|stop|undo) the (?:loan|swap)(?: now)?"
    r"|you can have (?:the box|your (?:box|place|spot)) (?:back|again)(?: now)?")
_TAKE_IT = (
    rf"(?:(?:you (?:can|may|should)|i want you to|i'?d like you to|time to|go) )?(?:take|get|grab|have|want|put|bring|swap|switch|give yourself) "
    rf"(?:back {_YOUR_BRAIN}|{_YOUR_BRAIN} (?:back|again))(?: in| on)?{_WHEN}"
    rf"|(?:re)?(?:claim|load) (?:back )?{_YOUR_BRAIN}(?: back)?(?: in)?{_WHEN}"
    rf"|(?:swap|switch|change|go) back to {_YOUR_BRAIN}{_WHEN}"
    rf"|(?:go|switch|swap|change) (?:back )?to your own (?:brain|model|mind){_WHEN}"
    rf"|(?:end|stop|undo) the brain (?:loan|swap){_WHEN}")
_BACK = re.compile(rf"(?:(?:{_DONE})[,.;:]? (?:(?:so|and|now|then) )*)?(?:{_TAKE_IT})(?:[,.;:]? (?:(?:cause|because|since) )?(?:{_DONE}))?", re.I)
# Said while it is lent, these alone mean it too; at any other time they are only talk.
_DONE_WITH_IT = re.compile(rf"(?:{_DONE})(?:[,.;:]? (?:(?:so|and|now|then) )*(?:{_DONE}))?", re.I)
_ASKED = re.compile(
    rf"(?:where(?:'?s| is| did) {_YOUR_BRAIN}(?: go(?:ne)?| gone)?|(?:who|what)(?:'?s| is| has)?(?: (?:got|has|using|having|borrowing))? {_YOUR_BRAIN}|"
    rf"(?:is|was) {_YOUR_BRAIN} (?:(?:still|currently|already) )?(?:lent|loaned|on loan|out|away|gone|swapped|back|there|in|free|taken|available)(?: out)?|"
    rf"(?:do|did|have) you (?:(?:still|already) )?(?:have|got|get) {_YOUR_BRAIN}(?: back)?(?: yet)?)(?: (?:right now|now|at the moment|yet))?", re.I)
_CODER = r"(?:(?:a|an|the|my|another|some other|a different|an other) )?(?:(?:different|local|other|new) )?(?:cod(?:er|ing model|ing brain|e model)|language model|model|llm)"
_LEND = re.compile(
    rf"(?:can i |could i |i(?:'d like| want) to |let me |how do i )?(?:lend|loan|borrow|swap|switch|replace|give) (?:out )?{_YOUR_BRAIN}(?: (?:out|to|for|with) .{{1,40}})?"
    r"|(?:do a |a )?(?:quick ?)?brain (?:quick ?)?swap|(?:swap|switch|load|put|bring) (?:in|to|up)? ?(?:the|a|my) (?:coder|coding model|coding brain)"
    r"|(?:(?:how (?:do|can|could|would) (?:i|we)|can (?:i|we)|could (?:i|we)|i(?:'d like| want) to|let me|let's|is there a way to) )?"
    rf"(?:try|run|put|load|use|get|test)(?: out)? {_CODER} (?:on(?:to)?|in|with) (?:you|your box|the box|the tiiny|this box)(?: (?:locally|for a while|for a bit|instead))?", re.I)


def parse(bare: str):
    """What they say about lending it, as a command (commands.parse), or None."""
    from .commands import Command
    if _BACK.fullmatch(bare) or (now() is not None and _DONE_WITH_IT.fullmatch(bare)):
        return Command("brain_back")
    if _ASKED.fullmatch(bare):
        return Command("brain_ask")
    if _LEND.fullmatch(bare):
        return Command("brain_ask", text="lend")
    return None


# In any words at all: a model to code with, this box, and how they would get the one onto the other. ("If I ssh into you how
# do I swap in a coding model" was looked up online, 2026-12-31.)
_LOOSELY = (
    re.compile(r"\b(?:coders?|cod(?:ing|e) (?:model|brain|llm|agent)s?|(?:large )?language models?|llms?|qwen|nemotron|gemma)\b", re.I),
    re.compile(r"\b(?:(?:on|onto|into|in|inside|to) (?:you|yourself|your (?:box|brain)|(?:the |this |my )?(?:tiiny|tiny)(?: box)?|(?:the|this|my) box)|"
               r"make room|swap(?:ping)? in|your brain)\b(?! of)", re.I),
    re.compile(r"\b(?:how (?:do|can|could|would|should|might) (?:i|we)|(?:can|could|may) (?:i|we)|(?:can|could) you make room|"
               r"ways? (?:to|of)|i(?:'d like| want| would like) to|i wanna|let me)\b", re.I))


def loosely(text: str):
    """The same for a sentence that is no command at all (commands.parse_one)."""
    from .commands import Command
    return Command("brain_ask", text="lend") if all(p.search(text) for p in _LOOSELY) else None


HOW_TO = "On the box, type swap share to code with my own brain, or swap and a model's name for another one."
_coming_back: set[asyncio.Task] = set()


async def speak(cmd, on_box: bool = True):
    """What Puck says and does about it (Session)."""
    loan = now()
    if cmd.kind == "brain_back":
        # (However it stands: whoever talks to Puck at night has it back by their second word, and then this found nothing to take back,
        # and the coder went in again 45 minutes later.)
        with contextlib.suppress(OSError):
            FILE.with_name(ASKED_BACK).touch()
        if loan is None:
            yield "I have it: nobody else is using its place."
        elif loan.moving == "back" or _coming_back:
            yield "It's on its way back already. Give me half a minute."
        elif loan.how == SHARED:
            await asyncio.to_thread(give_back)
            yield "All mine again."
        else:
            begin_going_back()
            yield f"Taking it back from {short(loan.model)}. Give me half a minute."
        return
    if loan is not None and loan.moving:
        yield said(loan) if loan.moving == "back" else "Models are being swapped this moment. Give it half a minute."
    elif loan is not None and loan.how == SHARED:
        yield "Right here, shared with whatever you're coding with. I just don't read ahead."
    elif loan is not None and loan.how == BESIDE:
        yield f"Right here. {short(loan.model)} is loaded beside it."
    elif loan is not None:
        yield f"It's lent: {short(loan.model)} has had its place on the box {_for(time.time() - loan.since)}."
        yield "Say \"take your brain back\" when you're done with it."
    elif not on_box:
        yield "Right here. Lending it is something for a Puck that runs on a Tiiny box."
    elif cmd.text == "lend":
        yield HOW_TO
        yield "I keep your timers, notes and machines going meanwhile, and get my brain back when you're done."
    else:
        yield "Right here, and nobody else is using it."


def _for(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"for {minutes} minute{'' if minutes == 1 else 's'}"
    hours = round(minutes / 60)
    return f"for about {hours} hour{'' if hours == 1 else 's'}"


def begin_going_back() -> asyncio.Task:
    """give_back, behind the scenes: nobody waits for a model being loaded."""
    task = asyncio.create_task(asyncio.to_thread(give_back))
    _coming_back.add(task)

    def over(t: asyncio.Task) -> None:
        _coming_back.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.error("getting my brain back failed: %s", t.exception())
    task.add_done_callback(over)
    return task


# ---- the box ----

@dataclass(frozen=True)
class Model:
    id: str
    share: int       # of the NPU's memory, in percent, as Tiiny's store has it
    loaded: bool
    talks: bool      # a language model (not a voice, an ear, a painter)


class Kit:
    """The box itself, by way of tiinykit: the bridge's own library, and the only one that can take a model out of the NPU
    (the bridge says yes to an unload, and leaves the model where it is)."""

    def __init__(self) -> None:
        home = SERVER_ROOT.parent   # /data/puck, where the bridge has its settings too (server/systemd/box)
        if (home / "tiinykit.json").is_file():
            os.environ.setdefault("TIINYKIT_CONFIG", str(home / "tiinykit.json"))
            os.environ.setdefault("TIINYKIT_ROUTE_FILE", str(home / "tk-route.json"))
            os.environ.setdefault("TIINYKIT_OUTPUT_DIR", str(home / "tk-out"))
        for folder in (home, Path.home() / "tiny"):
            if (folder / "tiinykit" / "client.py").is_file() and str(folder) not in sys.path:
                sys.path.append(str(folder))
        try:
            from tiinykit import client
        except ImportError:
            raise CantSwap("tiinykit isn't here, and only it can take a model out of the box. Is this the machine Puck runs on?") from None
        try:
            self._client, self._box = client, client.Tiiny()
        except (SystemExit, OSError, ValueError) as e:   # (settings it can't read: it ends the program over them, and that was Puck's server)
            raise CantSwap(f"tiinykit doesn't start: {e}") from None

    def _asked(self, what, *args, **kw):
        try:
            return what(*args, **kw)
        except (self._client.TiinyError, OSError, ValueError) as e:
            said = " ".join(str(e).split("; container log")[0].split())
            raise CantSwap(f"the box said: {said[:200] or type(e).__name__}") from None

    def models(self) -> list[Model]:
        loaded = {m.id for m in self._asked(self._box.models, context=False) if m.loaded}
        out = []
        for raw in self._asked(self._box.models_raw, "downloaded"):
            name = self._client.model_id(raw)
            if name:
                out.append(Model(name, int(raw.get("npu_usage") or 0), name in loaded, self._client.kind_of(raw) == "chat"))
        return out

    def load(self, model: str) -> None:
        self._asked(self._box.load, model)
        if not self._asked(self._box.wait_loaded, model, timeout=240):
            raise CantSwap(f"{short(model)} didn't come up within four minutes")

    def unload(self, model: str) -> None:
        self._asked(self._box.unload, model)
        for _ in range(60):   # (it says yes at once, and lets go of the memory a little later)
            if not any(m.id == model and m.loaded for m in self.models()):
                return
            time.sleep(0.5)
        raise CantSwap(f"{short(model)} wouldn't go")

    def busy(self, model: str = "") -> bool:
        """Is anything being asked of it (of any, without a name) this moment, by anybody?"""
        status = self._asked(self._box.npu_status) or {}
        return any(int(m.get("active_request_count") or 0) for o in status.get("occupants") or [] if isinstance(o, dict)
                   for m in o.get("activate_model") or [] if isinstance(m, dict) and model in ("", m.get("model_name")))


def make_room(loaded: list[Model], want: Model, own: str) -> list[Model] | None:
    """What has to be taken out for `want`: as little as will do, and Puck's brain last. None: it doesn't fit on the box."""
    loaded = [m for m in loaded if m.id != want.id]
    free = 100 - VOICE_AND_EAR - sum(m.share for m in loaded)
    others, brain = [m for m in loaded if m.id != own], [m for m in loaded if m.id == own]
    for go in ([], others, brain, others + brain):
        if want.share <= free + sum(m.share for m in go):
            return go
    return None


def pick(name: str, models: list[Model]) -> Model:
    """The language model on the box that `name` means: its whole name, or a part only one of them has."""
    wanted = re.sub(r"[\s_]+", "-", name.strip().lower().removeprefix("tiiny/"))
    talks = [m for m in models if m.talks]
    fits = [m for m in talks if wanted in (m.id.lower(), short(m.id).lower())] or [m for m in talks if wanted and wanted in m.id.lower()]
    if len(fits) == 1:
        return fits[0]
    if fits:
        raise CantSwap(f"{name} could be any of these; give more of the name: " + ", ".join(short(m.id) for m in fits))
    raise CantSwap(f"There is no language model called {name} on the box. There are: " + ", ".join(short(m.id) for m in talks))


def own_model() -> str:
    """Puck's own brain, as the box calls it ("tiiny/" is the bridge's word for the box)."""
    return Settings.load().tiiny_model.removeprefix("tiiny/").split(":")[0]


@contextlib.contextmanager
def _alone(wait: bool = True):
    """One swap at a time: typed on the box, and asked of Puck meanwhile, they would each undo the other's half."""
    FILE.parent.mkdir(parents=True, exist_ok=True)
    if FILE.parent.stat().st_uid != os.geteuid():   # (what root writes down Puck can't read, and it took the box back: 2027-01-01)
        raise CantSwap("that is for the user that Puck runs as (so without sudo)")
    with open(FILE.with_suffix(".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def _under_way() -> bool:
    """Is somebody at it this moment? One that was killed half way has let go of the lock."""
    try:
        with open(FILE.with_suffix(".lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    return False


def _note(loan: Loan) -> Loan:
    write_private(FILE, json.dumps(asdict(loan)))
    return loan


def lend(name: str, kit=None, say=print, idle_min: float = IDLE_MIN, own: str = "", mine: str = "", command: bool = False) -> Loan:
    """The model `name` means, loaded, and what had to go for it gone. When it can't be: everything as it was, and why.
    (`mine`: the id it gets. `command`: it is for one, whose number _run writes down.)"""
    own = own or own_model()
    with _alone():
        kit = kit or Kit()
        before, models = now(), kit.models()
        want = pick(own if name == "share" else name, models)
        loaded = [m for m in models if m.loaded]
        moved = tuple(before.moved) if before else ()
        loan = Loan(want.id, SHARED, time.time(), idle_min=idle_min, id=mine or secrets.token_hex(4), born=_born(os.getpid()))
        lives = before is not None and not before.moving and not before.over
        if lives and (command or before.pid):
            if want.id == own and before.how == SHARED:
                return before   # (a second tool that codes with Puck's own brain: that is shared already, for as long as it is)
            # (The next loan took a command's model from under it, and was ended by that command's end: a review, 2027-01-01.)
            raise CantSwap(f"{short(before.model)} has had the box {_for(time.time() - before.since)}, " +
                           (f"for a command that still runs (process {before.pid})" if before.pid else "lent by hand") + ". swap back ends that")
        if want.id == own and before is None and any(m.id == own for m in loaded):
            return _note(loan)
        # (one lent after another, by hand: the first is done with, and isn't put back after)
        done_with = [m for m in loaded if before and m.id == before.model and m.id not in (own, want.id)]
        go = make_room([m for m in loaded if m not in done_with], want, own)
        if go is None:
            raise CantSwap(f"{short(want.id)} doesn't fit: it takes {want.share}% of the NPU's memory")
        stays = any(m.id == own for m in loaded) and own not in [m.id for m in go]
        how = SHARED if want.id == own else BESIDE if stays else OUT
        loan = _note(replace(loan, how=how, moved=tuple(dict.fromkeys((*moved, *(m.id for m in go if m.id != own)))), moving="in"))
        try:
            for m in [*done_with, *go]:
                say(f"taking out {short(m.id)}{' (Puck knows)' if m.id == own else ''} ...")
                if m.id == own:
                    _let_it_finish(kit, own)
                kit.unload(m.id)
            if not want.loaded:
                say(f"loading {short(want.id)} ...")
                try:
                    kit.load(want.id)
                except CantSwap as e:
                    if how != BESIDE:
                        raise
                    say(f"it doesn't fit beside Puck's brain after all ({e}): in its place, then")
                    loan = _note(replace(loan, how=OUT))
                    kit.unload(own)
                    kit.load(want.id)
            return _note(replace(loan, moving="", since=time.time()))
        except BaseException:   # (Ctrl-C in the middle of it, too)
            say("That didn't work. Putting everything back as it was ...")
            if not (lives and _as_it_was(before, {m.id for m in loaded}, kit, say)):
                _put_back(loan, kit, own, say)
            raise


def _as_it_was(before: Loan, loaded: set[str], kit, say) -> bool:
    """One lent after another, and the second can't be had: the first is in again, and still lent. (Puck's brain was put back
    instead, over whatever was being done with the first: a review, 2027-01-01.)"""
    try:
        there = {m.id for m in kit.models() if m.loaded}
        for other in there - loaded:
            kit.unload(other)
        for one in loaded - there:
            say(f"loading {short(one)} again ...")
            kit.load(one)
        _note(before)
    except (CantSwap, OSError) as e:
        say(f"{e}. Puck's own brain, then ...")
        return False
    return True


def _let_it_finish(kit, own: str) -> None:
    """An answer half said is heard to its end: nothing new begins, now that the loan is written down."""
    until = time.monotonic() + FINISH_S
    with contextlib.suppress(CantSwap):
        while kit.busy(own) and time.monotonic() < until:
            time.sleep(0.25)


def give_back(kit=None, say=log.info, own: str = "", mine: Loan | None = None) -> bool:
    """Puck's own brain in its place again, and whatever else had to go. True once it is there. `mine`: only that loan ends; what
    somebody else has by now stays. (A coding tool closed at night ended the loan of the night's work: a review, 2027-01-01.)"""
    with _alone():
        loan = now()
        if mine is not None and loan is not None and loan.id != mine.id:
            say(f"the box is lent to {short(loan.model)} now, and stays so")
            return True
        # (Puck has taken it back already, and then what it was for may have asked for its model once more, which loaded it again: so
        # there is a look at the box all the same. "Puck has its brain back" was said, and the coder was in its place.)
        loan = loan or mine
        if loan is None:
            return True
        if loan.how == SHARED and not loan.moving and not loan.moved:
            FILE.unlink(missing_ok=True)
            return True
        try:
            kit = kit or Kit()
        except CantSwap as e:
            say(f"can't ask the box: {e}")
            FILE.unlink(missing_ok=True)
            return False
        return _put_back(loan, kit, own or own_model(), say, running=mine is None)


def _let_it_end(loan: Loan, say) -> None:
    """The command it was for is stopped now by its `swap` (_run), and only then does the model go: the last question of a benchmark
    came just after that, and the bridge loaded the coder again in the middle of Puck's brain being loaded."""
    if not _alive(loan.pid, loan.born):
        return
    say(f"waiting for what it was for to end (process {loan.pid}) ...")
    its, until = {p: _born(p) for p in _family(loan.pid)}, time.monotonic() + 1.5 * LETS_GO_S
    while time.monotonic() < until and any(_alive(p, born) for p, born in its.items()):
        time.sleep(0.1)


def _put_back(loan: Loan, kit, own: str, say, running: bool = False) -> bool:
    """However it goes, the loan is over after this: a Puck still without its brain gets it by itself then (boxcheck.py).
    `running`: what it was for may still run."""
    with contextlib.suppress(OSError):   # (on a full disk this was the end of it, and the brain stayed out)
        _note(replace(loan, moving="back"))
    try:
        if running:
            _let_it_end(loan, say)
        models = kit.models()
        there, its = [m for m in models if m.loaded], next((m for m in models if m.id == own), None)
        loaded = {m.id for m in there}
        go = [loan.model] if loan.model != own and loan.model in loaded else []
        if own not in loaded and its is not None:   # (and what else leaves no room for it, the biggest first: left in by a loan that ended badly)
            rest = sorted((m for m in there if m.id not in go), key=lambda m: -m.share)
            while rest and make_room(rest, its, own):
                go.append(rest.pop(0).id)
        for one in go:
            say(f"taking out {short(one)} ...")
            kit.unload(one)
        if own not in loaded:
            say(f"loading {short(own)}, Puck's own brain ...")
            kit.load(own)
        for other in loan.moved:   # (nothing of Puck's: a pity, if one doesn't come up again)
            try:
                if other not in loaded:
                    say(f"loading {short(other)} again ...")
                    kit.load(other)
            except CantSwap as e:
                say(f"{short(other)} didn't come up again: {e}")
        return True
    except CantSwap as e:
        say(f"{e}. Puck will try for itself at the next question")
        return False
    finally:
        FILE.unlink(missing_ok=True)


# ---- a loan nobody uses any more ----

_looked_at, _used_at = float("-inf"), 0.0


def last_asked(puck_too: bool = True) -> float:
    """When the bridge was last asked something (its log says so, once it has answered), or 0. Puck asks at /api/chat,
    and a coding tool nearly always at /v1."""
    try:
        got = subprocess.run(["journalctl", "-u", BRIDGE_UNIT, "-n", "60", "-o", "short-unix", "--no-pager", "-q"],
                             capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    times = re.findall(rf"^(\d+(?:\.\d+)?) .*\bPOST /(?:v1/{'|api/(?:chat|generate)' if puck_too else ''})", got, re.M)
    return float(times[-1]) if times else 0.0


def used_lately(kit=None) -> float:
    """When something was last asked of what is lent, as well as can be told: now, if it is answering this moment. (Beside
    Puck's brain that is not what Puck asks its own: it reads ahead every five minutes, and the loan would never end.)"""
    loan = now()
    beside = loan is not None and loan.how == BESIDE
    try:
        if (kit or Kit()).busy(loan.model if beside else ""):
            return time.time()
    except CantSwap as e:
        log.debug("couldn't ask the box whether it is busy: %s", e)
    return last_asked(puck_too=not beside)


async def tend(used=used_lately, back=begin_going_back) -> bool:
    """Every few seconds (app._keep_read): is the loan over? True when it was just ended."""
    global _looked_at, _used_at
    loan = now()
    if loan is None or _coming_back or time.monotonic() - _looked_at < LOOK_EVERY_S:
        return False
    _looked_at = time.monotonic()
    if loan.moving:
        if _under_way():
            return False
        log.warning("a swap to %s was left half way: putting my brain back", short(loan.model))
    elif why := loan.over:
        log.info("the loan to %s is over (%s): taking my brain back", short(loan.model), why)
    elif loan.idle_min <= 0:
        return False
    else:
        asked, at = await asyncio.to_thread(used), time.time()
        # (What is still to come doesn't count. The clock had been set back, and a loan was in use until it was that late again.)
        _used_at = max((t for t in (_used_at, loan.since, asked) if 0 < t <= at), default=at)
        if at - _used_at < loan.idle_min * 60:
            return False
        log.info("nobody has asked %s anything for %.0f minutes: taking my brain back", short(loan.model), loan.idle_min)
    back()
    return True


# ---- the command ----

def _tell(line: str, to=None) -> None:
    with contextlib.suppress(OSError):   # (the terminal is gone: the connection dropped)
        print(line, file=to, flush=True)


def _bridge() -> str:
    return Settings.load().tiiny_url.rstrip("/")


def _try_out(model: str) -> float:
    """One word from it, by the way a coding tool will ask: how long that took."""
    body = {"model": f"tiiny/{model}", "max_tokens": 4, "messages": [{"role": "user", "content": "Say ready."}]}
    began = time.monotonic()
    req = urllib.request.Request(f"{_bridge()}/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        json.load(r)["choices"][0]
    return time.monotonic() - began


def _list(kit, own: str) -> None:
    loan, models = now(), kit.models()
    loaded = [m for m in models if m.loaded]
    _tell("On the box now: " + (", ".join(f"{short(m.id)} ({'Puck' + chr(39) + 's brain, ' if m.id == own else ''}{m.share}%)" for m in loaded) or "nothing"))
    if loan is not None:
        _tell({OUT: f"Puck's brain is lent to {short(loan.model)}, {_for(time.time() - loan.since)} now.",
               BESIDE: f"{short(loan.model)} is there for you, beside Puck's brain.",
               SHARED: "Puck's brain is shared with you: it reads nothing ahead."}[loan.how] + " swap back ends it.")
    others = sorted((m for m in models if m.talks and not m.loaded), key=lambda m: -m.share)
    if others:
        _tell("\nWhat else could be, and how much of the memory it takes:")
        for m in others:
            go = make_room(loaded, m, own)
            where = "doesn't fit" if go is None else "in the place of Puck's brain" if any(g.id == own for g in go) else "beside Puck's brain"
            _tell(f"  {short(m.id):34} {m.share:3}%   {where}")
    _tell("\nswap NAME     that one in          swap share    no swap: code with Puck's own"
          "\nswap back     Puck's own again     swap NAME -- CMD    for as long as CMD runs")


def _hung_up(*_) -> None:
    """Ctrl-C, or the connection is gone: once, for what follows puts Puck's brain back and isn't to be stopped half way."""
    for sig in _SIGNALS:
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


_HANGS_UP = (signal.SIGHUP, signal.SIGTERM)
_SIGNALS = (signal.SIGINT, *_HANGS_UP)


@contextlib.contextmanager
def _signals():
    before = {sig: signal.signal(sig, _hung_up) for sig in _SIGNALS}
    try:
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)


def _run(command: list[str], env: dict, loan: Loan | None = None) -> int:
    """What they code with, in this terminal. A Ctrl-C there is for it (it stops the model's answer, in most), not for us.
    `loan`: the one it has the model by. When that is over, so is the command: told "take your brain back", Puck did, and the next
    question of a benchmark put it out again, every time (a review, 2027-01-01)."""
    came: list[int] = []
    signal.signal(signal.SIGINT, lambda *_: None)   # (not SIG_IGN, which it would inherit)
    for sig in _HANGS_UP:   # (one that comes while it is being started waits until it can be stopped: it ran on, with Puck's brain put back in)
        signal.signal(sig, lambda sig, _: came.append(sig))
    try:
        child = subprocess.Popen(command, env=env)
    except OSError as e:
        print(f"swap: couldn't run {command[0]}: {e.strerror or e}", file=sys.stderr)
        return 127
    try:
        for sig in _HANGS_UP:
            signal.signal(sig, _hung_up)
        if came:
            _hung_up()
        if loan is not None:   # (it stands for as long as the command runs, should this be killed before it)
            with contextlib.suppress(OSError), _alone(wait=False):
                if (there := now()) is not None and there.id == loan.id:
                    _note(replace(there, pid=child.pid, born=_born(child.pid)))
        if loan is None or loan.how == SHARED:   # (it asks Puck's own, which harms nobody, lent or not)
            return child.wait()
        while (there := now()) is not None and there.id == loan.id and there.moving != "back":
            with contextlib.suppress(subprocess.TimeoutExpired):
                return child.wait(WATCH_S)
        _stop(child)
        _tell(f"swap: stopped {command[0]}: {short(loan.model)} isn't lent any more. Puck was told to take its brain back" +
              (f", or nothing was asked for {loan.idle_min:g} minutes" if loan.idle_min else "") +
              ". The next question would have loaded it again.", sys.stderr)
        return TAKEN_BACK
    except KeyboardInterrupt:
        _stop(child)
        return 130


def _stop(child: subprocess.Popen) -> None:
    """The command, and all that it has started, are asked to end, and made to after LETS_GO_S. Only then does the model go. (Of a
    shell line only the shell was stopped; and nothing, where it didn't listen. What ran on asked for its model by name, and the
    bridge loaded that over Puck's brain, just back: a review, 2027-01-01.)"""
    its, asked, kill_at = {child.pid: _born(child.pid)}, set(), time.monotonic() + LETS_GO_S
    while True:
        child.poll()   # (one that has ended is there until it is asked how)
        its = {p: born for p, born in its.items() if _alive(p, born)}
        kin: set[int] = set()
        for p in its:   # (also of those whose parent has ended, and who are of nobody's family any more)
            if p not in kin:
                kin.update(_family(p))
        its.update((p, _born(p)) for p in kin if p not in its)
        late = time.monotonic() - kill_at
        if its and late > 5:   # (root's, or stuck in the kernel)
            return _tell(f"swap: still there, and not to be stopped: {', '.join(map(str, its))}", sys.stderr)
        if not its:
            return
        for p in its:
            if late >= 0 or p not in asked:
                with contextlib.suppress(OSError):
                    os.kill(p, signal.SIGKILL if late >= 0 else signal.SIGTERM)
                    os.kill(p, signal.SIGCONT)   # (one that rests doesn't hear it else)
        asked.update(its)
        time.sleep(0.1)


def minutes(text: str) -> float:
    """(-5 and nan were both taken for 0, which is never.)"""
    if not 0 <= (n := float(text)) < float("inf"):
        raise argparse.ArgumentTypeError(f"{text} isn't a number of minutes (0: never)")
    return n


def main(argv: list[str] | None = None, kit=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[argv.index("--") + 1:] if "--" in argv else []
    argv = argv[:argv.index("--")] if "--" in argv else argv
    p = argparse.ArgumentParser(prog="swap", description="Another model on the box for a while, and Puck's own brain back after.",
                                epilog="swap NAME -- CMD: for as long as CMD runs, which finds the model at $OPENAI_BASE_URL as $SWAP_MODEL.")
    p.add_argument("name", nargs="?", default="", help="part of a model's name; or share, or back; none: what there is")
    p.add_argument("--idle", type=minutes, default=IDLE_MIN, metavar="MIN",
                   help=f"minutes without a question to it after which Puck takes its brain back (default {IDLE_MIN:g}; 0: never)")
    args = p.parse_args(argv)
    with _signals():
        return _do(args, command, own_model(), kit)


def _do(args, command: list[str], own: str, kit) -> int:
    mine, loan, code = secrets.token_hex(4), None, 1
    try:
        if not args.name:
            _list(kit or Kit(), own)
            return 0
        if args.name == "back":
            began, had = time.monotonic(), now()
            if "PUCK_NIGHT" not in os.environ:   # (as when it is said to Puck: speak. Typed between the two goes of a night, the coder went in again. The night itself tidies up with it too)
                with contextlib.suppress(OSError):
                    FILE.with_name(ASKED_BACK).touch()
            kit = kit or (Kit() if had is None else None)
            if had is None and any(m.id == own and m.loaded for m in kit.models()):
                _tell("Nothing to put back: Puck has its brain.")
                return 0
            # (None lent, and its brain isn't there: the box didn't answer for a moment as the last one was given back, and that one's model
            # stayed in. "Nothing to put back" was said to that, and Puck had no brain in the morning: a second review, 2027-01-01.)
            ok = give_back(kit, _tell, own, None if had is not None else Loan(own, OUT, time.time(), id=mine))
            _tell(f"Puck has its brain back ({time.monotonic() - began:.0f} s)." if ok else "Puck's brain isn't back yet: see above.")
            return 0 if ok else 1
        began = time.monotonic()
        loan = lend(args.name, kit, _tell, args.idle, own, mine, bool(command))
        name = f"tiiny/{loan.model}"
        _tell_how(loan, name, time.monotonic() - began)
        if command:
            code = _run(command, {**theirs(), "OPENAI_BASE_URL": f"{_bridge()}/v1", "OPENAI_API_BASE": f"{_bridge()}/v1",
                                  "OPENAI_API_KEY": "puck", "SWAP_MODEL": name}, loan if loan.id == mine else None)
        else:
            _tell("swap back when you're done, or tell Puck \"take your brain back\"." +
                  (f" After {loan.idle_min:g} minutes without a question to it, that happens by itself." if loan.idle_min else ""))
            code = 0
    except (CantSwap, OSError) as e:
        print(f"swap: {e}", file=sys.stderr)
    except KeyboardInterrupt:
        code = 130
    finally:
        if command:
            for sig in _SIGNALS:   # (one that comes now, with the command over, left Puck without its brain)
                signal.signal(sig, signal.SIG_IGN)
            if loan is None and (there := now()) is not None and there.id == mine:
                loan = there   # (it came just as this was lent)
            if loan is not None and loan.id == mine:
                if not give_back(kit, _tell, own, loan):
                    code = code or 1
                elif now() is None:
                    _tell("Puck has its brain back.")
    return code


def _tell_how(loan: Loan, name: str, took: float) -> None:
    if loan.how == SHARED:
        _tell("Puck's own brain is yours to code with. Puck still answers, and reads nothing ahead meanwhile.")
    else:
        _tell(f"{short(loan.model)} is in, after {took:.0f} s. " + (
            "Puck's brain stayed where it was." if loan.how == BESIDE else
            "Puck knows its brain is out: timers, notes and machines go on, questions wait."))
        with contextlib.suppress(OSError, ValueError, KeyError, IndexError):
            _tell(f"It answers: its first word took {_try_out(loan.model):.1f} s.")
    _tell(f"\n  address   {_bridge()}/v1   (as OpenAI's; any key will do)\n  model     {name}\n")


def typed() -> None:
    """`swap`, as it was typed (box/bin/swap)."""
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    sys.exit(main())


if __name__ == "__main__":
    typed()
