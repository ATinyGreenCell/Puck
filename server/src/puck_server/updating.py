"""The watch app's own update, in a conversation (watchapp.py has the app; watch/.../Updates.kt puts it in).

It is the first thing at a wake: the watch has the update, or fetches it, and says so here. Android then needs about a
second, and Puck is back a moment later, listening. But whoever woke Puck may need it now. So it goes in only after a moment
in which nobody says anything, and Puck is in the middle of nothing. Whoever does begin to talk is answered first, without
having to say why: the update is put off without a word, and goes in when Puck is left alone.

Only this server knows whether somebody is speaking, or what else is under way, so in an open conversation it is the one to
say. Each of the messages here only says when: which app it is comes in the watch's config check, signed.

    the watch:  {"type": "update", "state": "coming"}     it is fetching the update
                                            "ready"       it has it: may it go in now?
                                            "not yet"     it is slow to come: another time, it is off the screen
                                            "later"       they tapped it away
                                            "going"       it goes in: the conversation ends here
    Puck:       {"type": "update", "say": "go"}           nobody said anything
                                          "wait"          somebody is talking, or something is going on: not while this lasts
                                          "now"           they asked for it
                                          "later"         they don't want it now; not before "at", if they said when
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

from . import bodies, commands, times, update_words, watchapp

log = logging.getLogger(__name__)

QUIET_S = 2.5           # nobody has said anything for so long since the watch spoke of it: it goes in
SPOKEN_OF_S = 45.0      # so long after the watch spoke of an update a bare "not now" is about that, if it is the next thing said
EVERY_S = 0.05
SOON_S = 0.6            # an arm that says it moves is known of by then, as a rule: nobody waits longer for that before Puck speaks
LONGEST_OFF = timedelta(days=7, hours=-1)   # the watch puts it off for no longer than a week (Updater.WEEK)


def put_off(cmd: commands.Command, now: datetime) -> tuple[datetime | None, str]:
    """Until when, if they have named a time, and what is said of it."""
    if not cmd.text:
        return None, ""
    if cmd.label == update_words.NOT_THEN:
        at = update_words.over(cmd.text, now)
        said = f"Okay, not {re.sub(r'^(?:To|This|At|On|In|The|Next|Later)', lambda m: m[0].lower(), cmd.text)}."
    else:
        at, said = next((w.at for w in times.every(cmd.text, now) if w.at is not None and w.at > now), None), "Okay."
    if at is None or at <= now:   # ("Not this afternoon", in the evening)
        return None, ""
    if at - now > LONGEST_OFF:
        at, said = (now + LONGEST_OFF).replace(minute=0, second=0, microsecond=0), "I can't put it off for longer than a week."
    return at, f"{said} I'll update {times.aloud(at, now)}, or later, when you aren't using me."


# ---- in a conversation ----

class Updating:
    """What a conversation has to do with it (Session)."""

    _update_spoken_of: float | None = None        # when the watch last said something of an update
    _update_told_in = -9                          # the turn in which Puck told of one itself (_turn_no)
    _update_turn: asyncio.Task | None = None      # it waits for a quiet moment
    _update_ready = False                         # ...and the watch has all of it
    _your_turn = False                            # the reply in flight only makes room for what they want to say (stop_tts)

    def _update_from_watch(self, msg: dict) -> None:
        state = msg.get("state")
        version = str(msg.get("version") or "")[:32]
        if state in ("coming", "ready"):
            self._update_spoken_of = time.monotonic()
            self._update_ready = state == "ready"
            if state == "coming":
                log.info("the watch is fetching its update to %s", version)
            if self._update_turn is None or self._update_turn.done():
                self._update_turn = self._spawn(self._let_it_update())
        elif state in ("later", "not yet"):
            log.info("the watch's update to %s is put off: %s", version, "tapped away" if state == "later" else "slow to come")
            self._no_update_now()
        elif state == "going":   # (this conversation ends here: Android stops the app for it)
            log.info("the watch puts its update in: %s", version)
            self._no_update_now()

    def _no_update_now(self) -> None:
        self._update_spoken_of, self._update_ready = None, False
        if self._update_turn is not None:
            self._update_turn.cancel()
            self._update_turn = None

    async def _let_it_update(self) -> None:
        """The watch has an update, or is fetching it. It may go in once it is all there and nobody has said anything for a
        moment; not at all while somebody talks, or something is going on."""
        asked, words, why = time.monotonic(), self._last_words, ""
        # (the machines are asked meanwhile: a robot that took a second to answer counted as one that stands still)
        moves, since, known = self._spawn(watchapp.not_now(QUIET_S)), asked, False
        try:
            while ((quiet_s := time.monotonic() - asked) < QUIET_S or not self._update_ready) and not why:
                await asyncio.sleep(EVERY_S)
                if self.closed:
                    return
                why = self._update_waits_for() or ("they said something" if self._last_words > words else "")
                if moves.done():
                    why, known = why or moves.result(), True
                    if not why and time.monotonic() - since > QUIET_S:   # (it takes long to come: they may have started since)
                        moves, since = self._spawn(watchapp.not_now(QUIET_S)), time.monotonic()
            if not why and not known:
                why = await moves
        finally:
            moves.cancel()
        if self.closed:
            return
        why = why or self._update_waits_for()   # (looked at once more: asking the machines may have taken a moment)
        with contextlib.suppress(ConnectionResetError):   # (they may be gone by now)
            if why:
                log.info("the watch's update waits: %s (%.1f s after it was first heard of)", why, quiet_s)
                await self.send_json({"type": "update", "say": "wait", "why": why})
            else:
                log.info("the watch may put its update in: nothing said for %.1f s", quiet_s)
                await self.send_json({"type": "update", "say": "go"})

    def _update_waits_for(self) -> str:
        """What an update would get in the way of now ("": nothing)."""
        if self.endpointer.in_speech or self._carry is not None:
            return "they are talking"
        if self.busy:
            return "they are being answered"
        if self._capturing():
            return "something is being recorded"
        if self._alarm_session or self._alerts_waiting:
            return "an alarm or an alert"
        if self._act is not None:
            return "something is being done on a machine"
        if self._question_open():
            return "Puck has asked something"
        if time.monotonic() < self._fix_view_until:
            return "a fix is being read"
        return ""

    def _says_of_the_update(self, text: str) -> commands.Command | None:
        """"Not now", "I need you", "tonight", "go ahead": right after the watch has said that it updates; or "Download latest", when
        Puck has just told of one. Not where the same words are the answer to something else that is open, or an order by
        themselves: the update waits for whatever is said."""
        from .session import READ_BACK_REST
        now = time.monotonic()
        read = update_words.answer if self._update_spoken_of is not None and now - self._update_spoken_of <= SPOKEN_OF_S else \
            update_words.follows if self._next_turn(self._update_told_in) and now - self.conversation.spoke_at <= SPOKEN_OF_S else None
        if read is None or self._question_open() \
                or self._just_asked() or self._alarm_session or self._ringing_at_wake or self._capturing() \
                or self._open_protocol()[1] is not None \
                or self.conversation.entry_left and self.conversation.last_said.endswith(READ_BACK_REST):
            return None
        own = commands.parts(commands.parse(text))
        if own and own[0].kind == "stop":
            return None   # (whatever else runs has to be told of, and may be what they mean)
        if (whole := read(text)) is not None:
            # ("Remind me in ten minutes" sets a timer; "Remind me tomorrow", of nothing, is what one says to an update)
            others = [c for c in own if not c.kind.startswith("update_") and not c.kind.endswith("_ask") and c.kind != "voice_speed"]
            return None if others else whole
        both = commands.in_one_breath(text, read)
        # (nor "Okay, set a timer", which is no yes to the update; and "Not now. What's EDTA?" is a question for the model)
        kinds = [c.kind for c in commands.parts(both)]
        return both if len(kinds) > 1 and "update_now" not in kinds and "not_done" not in kinds else None

    def _told_of_an_update(self) -> None:
        """Puck has just said which version this is. If there is a newer one, "Download latest." is an order to put that in."""
        app = getattr(self.ctx, "watch_apps", {}).get(self.device_id)
        if app is not None and (bodies.older_app(app) or watchapp.update_for(self.ctx.watches.get(self.device_id))[0] is not None):
            self._update_told_in = self._turn_no

    async def _about_the_update(self, cmd: commands.Command) -> AsyncIterator[str]:
        from .session import Quietly
        spoken_of, self._update_spoken_of = self._update_spoken_of is not None, None
        describe = getattr(self.ctx, "describe_updates", None)
        if not self._on_watch():   # (the puck puts its own in when it starts)
            yield describe(self.device_id) if describe else "I can't tell which build I'm running."
            return
        app, why = watchapp.update_for(self.ctx.watches.get(self.device_id))
        if cmd.kind == "update_later" and app is None and not spoken_of:
            yield "There's no update waiting."
        elif why and not spoken_of or app is None and cmd.kind == "update_now":   # (one it can't put in: nothing to be promised)
            yield describe(self.device_id) if describe else "I can't tell which build I'm running."
        elif cmd.kind == "update_later":
            self._no_update_now()
            at, line = put_off(cmd, datetime.now())
            await self.send_json({"type": "update", "say": "later", **({"at": int(at.timestamp())} if at is not None else {})})
            if at is not None:   # (the watch says so too, from its next check on)
                self.ctx.watches.get(self.device_id).put_off = int(at.timestamp())
            if line:
                yield line
            elif spoken_of:
                # (they need Puck now: it is gone from the screen, and Puck listens. Unless they said what for)
                self._your_turn = len(self._to_do) < 2
                yield Quietly("The update waits until I'm not needed.")
            else:
                yield "Okay. The update waits until you aren't using me."
        elif not self.own_key:
            yield "I only do that for your own watch."
        else:
            moves = self._spawn(watchapp.not_now(QUIET_S))
            await asyncio.wait({moves}, timeout=SOON_S)
            if not (why := moves.result() if moves.done() else ""):
                yield f"Updating my watch app to {app.version}. Back in a few seconds."
                await self._heard()   # (it is cut off otherwise)
                why = await moves     # (one that was slow to answer has had all this time)
            if why:
                yield f"Not while {why}: I'd be gone for a few seconds, and my red button with me. I'll do it after that."
                return
            log.info("they asked for the update to %s", app.version)
            await self.send_json({"type": "update", "say": "now"})
