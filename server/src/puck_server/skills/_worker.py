"""One of your skills, in a process of its own: what runs it, on the far side of Puck's doors.

Puck (skills/__init__.py, _Worker) starts `python -I -c "...from puck_server.skills._worker import main..."` for each skill of yours it loads,
and the two talk in lines of JSON. Puck hands it the file's text -- the bytes you approved, checked against your
approval before they are sent, so a file swapped in afterwards is never the one that runs -- and then, a turn at a
time, what was said. The skill answers in the same lines, and asks for what it may have Puck do (ask.do, ask.think)
the same way: Puck checks each of those again on its own side, as if nothing here had.

Why a process (the second review, 2026-12-20): a thread can't stop Python that never lets go -- a regular expression
or a sum running for minutes held every thread, Puck's too, since Python runs one at a time. A process can be
stopped at once, whatever it is doing, and Puck does stop it the moment it stops waiting for an answer. Its time and
its memory are its own: it runs at a lower priority than Puck, under a ceiling on its memory (PUCK_SKILL_MEMORY_GB,
4 by default), and it is the first thing the machine lets go of if memory runs out. And nothing of Puck is in it --
not the conversation, not its settings beyond where its folders are, not its keys -- so there is nothing to reach
past the doors for. Your approval is still what decides that a skill runs: it is code, on your machine, as you -- but
one that a spoken yes turned on, which nobody has read, is shut in before any of it runs (_confine.py): no files, no
network, no other program or process.

What a skill prints goes to Puck's log, never into these lines.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import sys
import threading
import traceback
import types
from dataclasses import fields

from . import _confine

MOST_LINES = 6           # lines one run may send: as many as Puck says (skills.MOST_LINES), then it is done
# Both more than Puck takes, so that Puck sees there was more: it says so of an answer, and refuses to do half of what
# it is asked. A long note was cut here to what Puck allows, and "Noted." said of it (an audit, 2026-12-22).
LONGEST_LINE = 4000      # characters of a line sent
LONGEST_ASKED = 4000     # characters of what a skill asks Puck to do


class _Quiet(str):
    """A line Puck didn't say aloud (a light switched on): sent back as quiet, so it stays unsaid."""


def _limits() -> None:
    """Below Puck in every way that matters when something runs away: its priority, its memory, and its place in
    the queue if the machine runs out of memory. Set here, before any of the skill's own code runs."""
    try:
        os.nice(10)
    except OSError:
        pass
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass
    try:
        import resource
        gb = float(os.environ.get("PUCK_SKILL_MEMORY_GB") or 4)
        if gb > 0:
            limit = int(gb * 2 ** 30)
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass


class _Lines:
    """The lines to and from Puck, on file descriptors of their own: the skill's own print() and input() go to its
    log and to nothing, so nothing it does by accident can be read as one of these."""

    def __init__(self) -> None:
        self._out = os.fdopen(os.dup(1), "wb", buffering=0)
        self._in = os.fdopen(os.dup(0), "rb")
        nothing = os.open(os.devnull, os.O_RDONLY)
        os.dup2(nothing, 0)
        os.close(nothing)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        self._lock = threading.Lock()

    def send(self, msg: dict) -> None:
        line = json.dumps(msg, ensure_ascii=True).encode() + b"\n"
        with self._lock:
            self._out.write(line)

    def read(self) -> dict | None:
        line = self._in.readline()
        if not line:
            return None
        return json.loads(line)


def _formatted(e: BaseException) -> str:
    try:
        return "".join(traceback.format_exception(e))[-4000:]
    except BaseException:  # noqa: BLE001 -- an exception that can't even be printed
        try:
            return type(e).__name__
        except BaseException:  # noqa: BLE001
            return "an exception"


def _plain_list(value) -> list | None:
    """A tuple of strings as plain strings (subclasses and all), or None when it is anything else."""
    if not isinstance(value, (list, tuple)):
        return None
    out = []
    for v in value:
        if not isinstance(v, str):
            return None
        out.append(str.__str__(v)[:4000])
    return out


class Ask:
    """What your skill is handed here: the same as in Puck (skills.Ask), with the doors on the far side of a pipe."""

    def __init__(self, here: "_Here", rid: int, msg: dict) -> None:
        from puck_server.situation import Situation
        self.skill = here.skill
        self.text = str(msg.get("text", ""))
        known = {f.name for f in fields(Situation)}
        raw = msg.get("situation") if isinstance(msg.get("situation"), dict) else {}
        self.situation = Situation(**{k: tuple(v) if isinstance(v, list) else v for k, v in raw.items() if k in known})
        said_plainly = str(msg.get("plain", ""))
        self.match = next((m for p in self.skill._compiled if (m := p.fullmatch(said_plainly)) is not None), None)
        self._here = here
        self._rid = rid

    @property
    def slots(self) -> dict[str, str]:
        if self.match is None:
            return {}
        return {k: v for k, v in self.match.groupdict().items() if v is not None}

    async def _ask_puck(self, msg: dict) -> dict:
        return await self._here.ask_puck(self._rid, msg)

    async def do(self, words: str) -> list[str]:
        from puck_server.skills import Refused
        if not self.skill.does:
            raise Refused(f"{self.skill.name} says it changes nothing (does=False), so it can't have Puck do things")
        if not isinstance(words, str):
            raise Refused("what Puck is to do must be said in words")
        reply = await self._ask_puck({"op": "do", "words": str.__str__(words)[:LONGEST_ASKED]})
        if reply.get("refused") is not None:
            raise Refused(str(reply["refused"]))
        return [_Quiet(x.get("line", "")) if x.get("quiet") else str(x.get("line", ""))
                for x in reply.get("said") or [] if isinstance(x, dict)]

    async def think(self, question: str, *, system: str = "", most: int = 200) -> str:
        from puck_server.skills import Refused
        if "brain" not in self.skill.needs:
            raise Refused(f"{self.skill.name} doesn't say it needs the brain (needs=('brain',))")
        reply = await self._ask_puck({"op": "think", "question": str(question)[:4000], "system": str(system)[:4000],
                                      "most": int(most)})
        if reply.get("refused") is not None:
            raise Refused(str(reply["refused"]))
        return str(reply.get("answer", ""))


class _Here:
    """This process: the skill it loaded, the run going on, and the questions it has put to Puck."""

    def __init__(self, lines: _Lines, loop: asyncio.AbstractEventLoop) -> None:
        self.lines = lines
        self.loop = loop
        self.skill = None
        self._asked: dict[int, asyncio.Future] = {}
        self._next = 0

    # -- from Puck --

    def read_forever(self) -> None:
        while True:
            try:
                msg = self.lines.read()
            except (OSError, ValueError):
                msg = None
            if msg is None:   # Puck has gone: there is nobody to answer
                os._exit(0)
            self.loop.call_soon_threadsafe(self.handle, msg)

    def handle(self, msg) -> None:
        if not isinstance(msg, dict):
            return
        op = msg.get("op")
        if op == "load":
            self.load(msg)
        elif op == "run":
            self.loop.create_task(self.run(msg))
        elif op == "reply":
            fut = self._asked.pop(msg.get("ask"), None)
            if fut is not None and not fut.done():
                fut.set_result(msg)

    # -- loading --

    def load(self, msg: dict) -> None:
        from puck_server.skills import Skill
        if self.skill is not None:
            self.lines.send({"op": "failed", "kind": "broke", "said": "this process has a skill already"})
            return
        name, text, path = str(msg.get("name", "")), str(msg.get("text", "")), str(msg.get("path", ""))
        if msg.get("confined") is not False:   # (before any of its code runs)
            try:
                _confine.shut(text, path)
            except Exception as e:  # noqa: BLE001 -- whatever keeps the door from shutting, the skill doesn't run
                self.lines.send({"op": "failed", "kind": "open", "said": _short(e) or type(e).__name__})
                return
        module_name = f"puck_skill_{name}_{hashlib.sha256(text.encode()).hexdigest()[:8]}"
        module = types.ModuleType(module_name)
        module.__file__ = path
        # (in sys.modules, as any module is: a dataclass with `from __future__ import annotations` looks itself up)
        sys.modules[module_name] = module
        try:
            exec(compile(text, path, "exec"), module.__dict__)   # noqa: S102 -- approved by its owner, by hash
            skill = getattr(module, "SKILL", None)
            if not isinstance(skill, Skill):
                raise ValueError("it defines no SKILL = Skill(...)")
        except BaseException as e:  # noqa: BLE001 -- SystemExit at the top of a file is its own trouble too
            self.lines.send({"op": "failed", "kind": "broke", "said": f"{type(e).__name__}: {_short(e)}",
                             "trace": _formatted(e)})
            return
        self.skill = skill
        self.lines.send({"op": "loaded", "skill": {
            "name": str.__str__(skill.name) if isinstance(skill.name, str) else None,
            "said": str.__str__(skill.said)[:4000] if isinstance(skill.said, str) else None,
            "examples": _plain_list(skill.examples), "patterns": _plain_list(skill.patterns),
            "needs": _plain_list(skill.needs),
            "does": skill.does if type(skill.does) is bool else None,
            "listed": skill.listed if type(skill.listed) is bool else None,
            "runs": callable(skill.run)}})

    # -- a turn --

    async def ask_puck(self, rid: int, msg: dict) -> dict:
        self._next += 1
        fut = self.loop.create_future()
        self._asked[self._next] = fut
        self.lines.send({**msg, "id": rid, "ask": self._next})
        return await fut

    def _say(self, rid: int, value, sent: list[int]) -> None:
        if value is None:
            return
        for line in [value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else [value]:
            if sent[0] > MOST_LINES:   # (one more than Puck says, if there is one: then it knows there was more)
                return
            if isinstance(line, str):
                self.lines.send({"op": "say", "id": rid, "line": line[:LONGEST_LINE], "quiet": isinstance(line, _Quiet)})
            else:
                self.lines.send({"op": "say", "id": rid, "line": None, "what": type(line).__name__})
            sent[0] += 1

    async def run(self, msg: dict) -> None:
        from puck_server.skills import Refused
        rid = msg.get("id")
        sent = [0]
        try:
            if self.skill is None:
                raise RuntimeError("no skill is loaded in this process")
            result = self.skill.run(Ask(self, rid, msg))
            if inspect.isawaitable(result):
                result = await result
            if inspect.isasyncgen(result):
                async for piece in result:
                    self._say(rid, piece, sent)
                    if sent[0] >= MOST_LINES:
                        break
            elif inspect.isgenerator(result):
                for piece in result:
                    self._say(rid, piece, sent)
                    if sent[0] >= MOST_LINES:
                        break
            else:
                self._say(rid, result, sent)
            self.lines.send({"op": "end", "id": rid})
        except BaseException as e:  # noqa: BLE001 -- SystemExit too: a skill's exit is reported, and this goes on
            kind = "refused" if isinstance(e, Refused) else "cancelled" if isinstance(e, asyncio.CancelledError) \
                else "broke"
            self.lines.send({"op": "failed", "id": rid, "kind": kind, "said": _formatted(e)})


def _short(e: BaseException) -> str:
    try:
        return str(e)[:300]
    except BaseException:  # noqa: BLE001
        return ""


def main() -> None:
    _limits()
    lines = _Lines()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    here = _Here(lines, loop)
    threading.Thread(target=here.read_forever, name="from-puck", daemon=True).start()
    loop.run_forever()


if __name__ == "__main__":
    main()
