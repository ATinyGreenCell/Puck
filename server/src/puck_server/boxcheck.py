"""Is Puck's own brain the one loaded on the Tiiny box, and getting it back when it isn't.

The box keeps whichever model was loaded last, pinned with a ten-year expiry, and ignores an unload
(`{"keep_alive": 0}` answers `done_reason: "unload"` and the model stays). On 2026-12-17 a comparison of five
brains left Qwen3.8's 15.9 GB resident, Puck's 39.5 GB Qwen4 could not fit beside it in the box's 48 GB, and
every question for twenty minutes answered "The Tiiny box is busy right now" while the box's own log said
`cannot allocate ... bytes of model slot state`. Asking for Puck's model again does not help: that request is
what fails. Loading a *smaller* model does, and then Puck's own loads in about 11 seconds.

Two things come of knowing this:

* **What Puck says.** A box that is busy and a box whose memory is taken by somebody else's model are not the
  same trouble, and only one of them is Puck's to mend. It now says which.
* **Getting it back.** Only when Puck really has no brain: the box says its own model is not resident, a reply
  has just failed, and nothing has worked for a minute. The box is shared -- other programs use whatever chat
  model is loaded there -- so evicting one is not done quietly or often: at most once in ten minutes, and Puck
  says it out loud. Nor for nobody: what Puck reads ahead, as it starts and as a watch connects, only looks.

**Whether Puck has a brain is asked of the box, not read out of an error.** On the day it happened the server
never saw the allocation message at all: the box kept trying to load 39.5 GB past the 20-second read timeout,
so what arrived was a bare `TimeoutError` whose text is empty, and "The Tiiny box is busy right now" was all
anybody heard. `/api/ps` says what is resident in a few milliseconds and cannot be misread, so every box
failure starts a look there (`Box.look`), and the words of a failure are only ever a shortcut to the same
answer.
"""

from __future__ import annotations

import asyncio
import logging
import time

import aiohttp

from . import swap

log = logging.getLogger(__name__)

PS_TIMEOUT_S = 5.0
LOAD_TIMEOUT_S = 180.0     # a cold load of a 40 GB model over USB-C
AGAIN_AFTER_S = 600.0      # at most one eviction in ten minutes...
TRY_AGAIN_AFTER_S = 120.0  # ...unless it didn't work, and Puck still has no brain
BRAINLESS_FOR_S = 60.0     # ...and only when nothing has worked for this long
FRESH_S = 30.0             # how long an answer from /api/ps is worth repeating
# Loaded to evict whatever is stuck: the smallest of the box's own chat builds, so the eviction itself is quick.
# (A model the box doesn't have is answered with an error and changes nothing, which is why this is a list.)
TO_EVICT_WITH = ("tiiny/Qwen/Qwen3.5-9B", "tiiny/google/gemma-4-26B-A4B-it", "tiiny/google/gemma-4-31B-it")
# What the BRIDGE says when the box has no room for the model: the words differ with the build, so match on
# what is constant. Only ever read from an answer the bridge itself gave (a RuntimeError from _stream's
# "bridge answered ..."): the host running out of memory says "Cannot allocate memory" too, through a socket
# error, and that is not the box's trouble at all. "Container exited before readiness" is left out on purpose:
# a bridge whose container has died is a box that is away, and loading models at it helps nobody.
OUT_OF_ROOM = ("cannot allocate", "model slot state", "out of memory", "createbuffer failed")

# Said when Puck finds another model holding the box and starts loading its own back. It takes a minute or
# two, so this is a warning, not a report: the next question is the one that gets an answer.
TAKING_IT_BACK = ("Another model has taken the Tiiny box's memory, so I have no brain. I'm loading mine back "
                  "now, which takes a minute.")
# ...and when it has just tried that, or may not: the truth, and what would mend it.
NO_ROOM = "{model} has the Tiiny box's memory, so there's no room for my brain. Unloading it frees the box."
NO_ROOM_UNNAMED = ("Another model has the Tiiny box's memory, so there's no room for my brain. Loading a smaller "
                   "one on the box frees it.")
MEMORY_TAKEN = "another model has the Tiiny box's memory, so my brain can't load"


def short(model: str) -> str:
    """"tiiny/Qwen/Qwen3.8-27B:latest" -> "Qwen3.8-27B": how a model is named out loud."""
    return (model or "").split("/")[-1].split(":")[0] or "another model"


def out_of_room(failure: BaseException | str) -> bool:
    """Did the BRIDGE say the box had no room for the model? Only its own answers count: a socket error
    carrying the host's own "Cannot allocate memory" is the server's trouble, not the box's."""
    if isinstance(failure, BaseException) and not (type(failure) is RuntimeError):
        return False     # (ExtractionError is a RuntimeError subclass and carries the model's own words)
    said = str(failure or "").lower()
    return any(phrase in said for phrase in OUT_OF_ROOM)


class Box:
    """What is loaded on the box, and putting Puck's brain back when something else has crowded it out."""

    def __init__(self, url: str, model: str) -> None:
        # url: the bridge, as tiiny_brain has it ("http://127.0.0.1:11435/api/chat")
        self.base = (url or "").rsplit("/api/", 1)[0].rstrip("/")
        self.model = model
        self.away = False           # the box itself didn't answer the last time anything was loaded
        self.taking_back = False    # a load of Puck's own brain is in flight right now
        self.took_it_back_at: float | None = None   # when Puck last evicted something
        self.worked = True          # ...and whether it worked: a failed one may be tried again sooner
        self.squatter = ""          # the model holding the box, as /api/ps last said
        self.asked_at: float | None = None   # when that was
        self._working: asyncio.Task | None = None
        self._for_a_question = False   # ...and whether somebody asked something that failed (look)

    async def loaded(self, session: aiohttp.ClientSession) -> list[str] | None:
        """The models resident on the box, or None when the box couldn't be asked."""
        if not self.base:
            return None
        try:
            async with session.get(f"{self.base}/api/ps", timeout=aiohttp.ClientTimeout(total=PS_TIMEOUT_S)) as resp:
                if resp.status != 200:
                    log.warning("the box's /api/ps answered %d", resp.status)
                    return None
                body = await resp.json(content_type=None)
        except (TimeoutError, asyncio.TimeoutError, aiohttp.ClientError, ValueError) as e:
            log.warning("couldn't ask the box what it has loaded: %s", e)
            return None
        models = body.get("models") if isinstance(body, dict) else None
        if not isinstance(models, list):
            return None
        return [str(m.get("name") or m.get("model") or "") for m in models if isinstance(m, dict)]

    def is_ours(self, loaded: list[str]) -> bool:
        ours = short(self.model)
        return any(short(name) == ours for name in loaded)

    async def someone_else(self, session: aiohttp.ClientSession) -> str:
        """The name of another model holding the box, '' if Puck's own is there or nothing could be told."""
        loaded = await self.loaded(session)
        if loaded is None:
            return ""            # the box couldn't be asked: not the same as nobody there
        self.asked_at = time.monotonic()
        self.squatter = "" if not loaded or self.is_ours(loaded) else short(loaded[0])
        return self.squatter

    def knows_a_squatter(self) -> str:
        """A model seen holding the box recently enough to say so out loud."""
        if self.squatter and self.asked_at is not None and time.monotonic() - self.asked_at < FRESH_S:
            return self.squatter
        return ""

    async def look(self, session: aiohttp.ClientSession, last_worked_at: float | None, asked: bool = True) -> bool:
        """A reply has just failed: ask the box whether Puck's own model is even loaded, and if somebody else's
        is, take the box back. True when something was done about it.

        This is the honest check. The words of a failure are a shortcut; this is the answer.

        asked=False: it wasn't a reply. Puck, restarted for an update, read its prompt ahead, found no room, and threw
        the model another program was working with off the box: for nobody, and nobody was told (a review, 2026-12-22).
        Then whose model it is, is all that is found out: for what is said when somebody does ask."""
        if swap.now() is not None:
            return False         # (whatever is there was put there by them, and goes when they say so: swap.py)
        if asked and not self.may_take_it_back(last_worked_at):
            return False
        if not await self.someone_else(session):
            return False         # Puck's own brain is there (or the box is away): being busy is just busy
        return asked and await self.take_it_back(session)

    async def _load(self, session: aiohttp.ClientSession, model: str) -> bool:
        """One short request, which is how a model is loaded on this box. True if it answered. False with
        `away` set means the box itself isn't there, and loading anything at it is pointless."""
        body = {"model": model, "stream": False, "think": False,
                "options": {"num_predict": 1, "temperature": 0},
                "messages": [{"role": "user", "content": "Say ready."}]}
        try:
            async with session.post(f"{self.base}/api/chat", json=body,
                                    timeout=aiohttp.ClientTimeout(total=LOAD_TIMEOUT_S)) as resp:
                answer = await resp.json(content_type=None)
                if resp.status != 200 or (isinstance(answer, dict) and answer.get("error")):
                    log.warning("the box wouldn't load %s: %s", short(model),
                                str(answer)[:200] if answer else resp.status)
                    return False
        except (aiohttp.ClientConnectionError, aiohttp.ClientConnectorError) as e:
            log.warning("the box isn't there to load %s on: %s", short(model), e)
            self.away = True
            return False
        except (TimeoutError, asyncio.TimeoutError, aiohttp.ClientError, ValueError, RuntimeError) as e:
            log.warning("the box wouldn't load %s: %s", short(model), e)
            return False
        return True

    def may_take_it_back(self, last_worked_at: float | None) -> bool:
        """Is Puck brainless enough to evict somebody else's model? Not twice in ten minutes, and not while
        anything of Puck's own has worked in the last minute. One that did not work may be tried again sooner:
        a box left holding neither Puck's brain nor what was there before is worse than trying twice."""
        # (not `looking()`: this is called from inside that very task, which would then refuse itself)
        now = time.monotonic()
        if self.took_it_back_at is not None and \
                now - self.took_it_back_at < (AGAIN_AFTER_S if self.worked else TRY_AGAIN_AFTER_S):
            return False
        return last_worked_at is None or now - last_worked_at >= BRAINLESS_FOR_S

    async def take_it_back(self, session: aiohttp.ClientSession) -> bool:
        """Get Puck's brain onto the box: asked for plainly first, and if there is no room for it, a smaller model
        is loaded to evict whatever holds the memory. True when Puck has its brain again.

        Puck's own is asked for first so that nothing else is left resident when the box has freed itself in the
        meantime -- the evictor stays loaded beside Puck's brain, and 40 GB and 5 GB in 48 leave little room."""
        self.took_it_back_at, self.worked, self.away = time.monotonic(), False, False
        self.taking_back = True
        try:
            return await self._take_it_back(session)
        finally:
            self.taking_back = False

    async def _take_it_back(self, session: aiohttp.ClientSession) -> bool:
        loaded = await self.loaded(session)
        log.warning("taking the box back: it has %s, and Puck needs %s",
                    ", ".join(short(m) for m in loaded) if loaded else "nothing we can see", short(self.model))
        if await self._load(session, self.model):
            log.info("Puck's brain loaded without evicting anything (%s)", short(self.model))
            self.worked = True
            return True
        if self.away:
            log.warning("the box isn't answering at all: nothing to take back")
            return False
        for small in TO_EVICT_WITH:
            if await self._load(session, small):   # a smaller model fits beside the stuck one, and evicts it
                log.info("loaded %s to free the box's memory", short(small))
                break
            if self.away:
                return False
        else:
            log.warning("nothing the box has would load, so nothing was evicted")
        if await self._load(session, self.model):
            log.info("Puck's brain is loaded again (%s)", short(self.model))
            self.worked = True
            return True
        # Puck has no brain and the box is left holding whatever the eviction put there, which nothing can
        # unload. Worth saying loudly: the next try comes sooner than the usual ten minutes.
        log.error("Puck's brain still won't load (%s), and the box now holds %s", short(self.model),
                  ", ".join(short(m) for m in (await self.loaded(session) or [])) or "nothing we can see")
        return False

    def looking(self) -> bool:
        """Is a look at the box in flight? (Not the same as mending one: the look is milliseconds and usually
        finds nothing wrong.)"""
        return self._working is not None and not self._working.done()

    def working(self) -> bool:
        """Is Puck loading its brain back right now? Then every body that asks is told that, rather than one of
        them being sent to mend a box Puck is already mending."""
        return self.taking_back

    async def stop(self) -> None:
        """The server is closing: a load in flight is cancelled, never left to a closed session."""
        if self.working():
            self._working.cancel()
            await asyncio.gather(self._working, return_exceptions=True)

    def in_the_background(self, session: aiohttp.ClientSession, last_worked_at: float | None = None,
                          asked: bool = True) -> asyncio.Task | None:
        """look as a task, at most one at a time: nobody waits for /api/ps and a 40 GB load."""
        before = self._working if self.looking() else None
        if before is not None and (self._for_a_question or not asked):
            return before

        async def look() -> bool:
            if before is not None:   # (one that only looks: it takes milliseconds, and this one may do more)
                await asyncio.wait({before})
            return await self.look(session, last_worked_at, asked)
        self._for_a_question = asked
        self._working = asyncio.create_task(look())
        return self._working


class Nobody:
    """For a model server that isn't the Tiiny box (an OpenAI-style one: llama.cpp, LM Studio, vLLM): nothing to look
    at, no model of another to find holding it. Box's questions, each answered with nothing."""

    def __init__(self, *_) -> None:
        self.squatter = ""

    def in_the_background(self, *_args, **_kwargs) -> None:
        return None

    def working(self) -> bool:
        return False

    def knows_a_squatter(self) -> str:
        return ""

    async def stop(self) -> None:
        return None
