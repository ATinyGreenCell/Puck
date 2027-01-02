"""The emergency stop in a conversation (machines/freeze.py does it, machines/stop_words.py knows the words).

"Stop everything!" took what any command takes: the pause that ends a sentence, a moment more in case it goes on, and
what Puck says before it acts -- 2.7 s from the last word to the thing done, in the median (2026-12-25), while an arm goes
on into a rack. So here it is sent off from the words themselves, a quarter of a second into the pause behind them, and
what Puck says about it comes when it would have come anyway.

It is anybody's, over a locked watch too, and comes before whatever Puck has asked, or is being told. To let something go
on again, or to end it for good, is only for your own watch, unlocked, and after a yes.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

from . import commands, situation
from . import machines as machines_mod
from .machines import freeze, stop_words

log = logging.getLogger(__name__)

BARE_WAITS_S = 0.6       # "Freeze." alone: so much silence behind it, or it was "Freeze ... the aliquots"
ANSWERED_WITHIN_S = 30.0  # ...and a question of Puck's about it (session.MEANT_OFFER_S)
SAME_PRESS_S = 15.0      # the sentence whose first words sent it off is answered within this
ONLY_YOURS = "That's only for your own watch or puck, unlocked. If it can't wait, do it at the machine."
BY_HALF = "I froze your machines, because I heard \"{}\". Say resume to let them go on."
THE_REST_TOO = "The rest is paused as well, for now. Say resume when you want it to go on."
A_STOP_ALONE = re.compile(r"(?:(?:no|oh|okay|ok|hey|puck|please|now|right|wait|whoa|stop|it|that|this)\W*)+", re.I)


@dataclass
class Sent:
    """A stop that was sent off from the first words of a sentence, before anybody knew how it ends."""
    press: str
    cmd: commands.Command
    words: str
    at: float

    @property
    def fresh(self) -> bool:
        return time.monotonic() - self.at < SAME_PRESS_S


class Freezing:
    """What a conversation has to do with it (Session)."""

    _froze: Sent | None = None
    _freeze_soon: asyncio.TimerHandle | None = None      # "Freeze." was heard, and is sent off unless more is said
    _freeze_told = False                                 # a nudge to the watch is on its way

    def _a_stop(self, text: str) -> commands.Command | None:
        """Is this a stop for their machines? While what they say is being written down, or recorded, only in words
        that nobody dictates -- and it is a pause then, whichever word it was: nothing can be asked there."""
        try:
            cmd = stop_words.heard(text)
        except Exception:  # noqa: BLE001 -- (every sentence comes through here: this is never why one isn't answered)
            log.exception("couldn't look for a stop in what was said")
            return None
        if cmd is None or self._means_something_else(cmd):
            return None
        if self._dictation is not None or self._training is not None or self._guest is not None \
                or self._noise is not None or self._mic_check is not None:
            return replace(cmd, kind=stop_words.FREEZE) if stop_words.said_plainly(cmd) else None
        return cmd

    def _stops_that(self, text: str) -> commands.Command | None:
        """"Shut them both off!", as two timers ring, or as Puck measures: a stop, and none for their machines. (In an
        alarm's own conversation: commands.parse_alarm_reply.)"""
        if not (self._ringing_at_wake or machines_mod.under_way()):
            return None
        cmd = stop_words.heard(text) or commands.parse(text)
        return commands.Command("stop") if cmd is not None and cmd.kind in (stop_words.FREEZE, stop_words.KILL) and cmd.text == "it" else None

    def _says_which(self, text: str) -> commands.Command | None:
        """To "End the print on the Prusa for good?", "End the print!" is the yes, and "Resume Jacques." to "Let Jacques go
        on?": the same asked for once more, of the same machines and no others."""
        asked = self._meant
        again = {"machine_kill_go": stop_words.KILL, "machine_resume_go": stop_words.RESUME}.get(asked[0].kind if asked is not None else "")
        if again is None or asked[0] is self._half_asked or time.monotonic() - asked[1] >= ANSWERED_WITHIN_S or text.rstrip().endswith("?"):
            return None
        cmd = commands.parse(text)
        same = cmd is not None and cmd.kind == again and cmd.then is None and cmd.text != "cancel"
        return asked[0] if same and (set(stop_words.ids(cmd)) == set(stop_words.ids(asked[0])) or
                                     not stop_words.ids(cmd) and stop_words.asks_for_all(asked[0])) else None

    def _means_something_else(self, cmd: commands.Command) -> bool:
        """What these words may be about instead, and is there now."""
        rings = self._alarm_session or self._ringing_at_wake
        if cmd.text == "print":   # (the timer that rings may be called that; which one it is, an alarm's conversation can't say)
            return rings and (not self._rings or any("print" in name.lower() for name in self._rings))
        if cmd.text == "it":
            return rings or machines_mod.under_way()
        return cmd.text == "protocol" and self._open_protocol()[1] is not None

    def _freeze_at_once(self, asked: str, version: int) -> None:
        """The words so far, in a pause that may not be the end of the sentence yet: a stop in them is sent off now."""
        self._no_freeze_soon()
        cmd = self._a_stop(asked)
        if cmd is None:
            return
        wait = BARE_WAITS_S - self.endpointer.silence_s if cmd.text == "bare" else 0.0
        if wait > 0:
            self._freeze_soon = asyncio.get_running_loop().call_later(wait, self._freeze_if_still, cmd, version, asked)
        else:
            self._send_freeze(cmd, asked)

    def _freeze_if_still(self, cmd: commands.Command, version: int, asked: str) -> None:
        """They have said nothing since."""
        self._freeze_soon = None
        ep = self.endpointer
        if not self.closed and (ep.speech_version == version if ep.in_speech else ep.last_speech_version == version):
            self._send_freeze(cmd, asked)

    def _no_freeze_soon(self) -> None:
        if self._freeze_soon is not None:
            self._freeze_soon.cancel()
            self._freeze_soon = None

    def _send_freeze(self, cmd: commands.Command, asked: str) -> None:
        self._froze = Sent(secrets.token_hex(8), cmd, asked, time.monotonic())
        log.warning("a stop, from the words themselves: %r", asked[:80])
        freeze.FREEZER.freeze(self._who_froze(), stop_words.ids(cmd), self._froze.press)

    def _who_froze(self) -> str:
        return "a voice on the watch" if self._on_watch() else "a voice"

    def _stop_and_the_rest(self, stop: commands.Command, text: str) -> commands.Command:
        """The stop, and what else was asked for around it ("Stop Jacques. And set a timer for five minutes.")."""
        def stops(cmd: commands.Command | None) -> list[commands.Command]:
            return [c for c in commands.parts(cmd) if c.kind in (stop_words.FREEZE, stop_words.KILL)]

        def whose(cmd: commands.Command | None) -> set[str]:
            return {i for c in stops(cmd) for i in stop_words.ids(c) or ("all",)}
        whole, meant = commands.parse(text, left=False), stop_words.who_is_he(stop_words.put_right(text))
        if whose(whole) != whose(stop) or meant != text and any(c.kind == "not_done" for c in commands.parts(whole)):   # ("Stop Bronzino and note that the vat is empty.", and "Emergency! Stop Jacques!", where the cry stopped the others as well)
            tries = [(t, commands.parse(t, left=False)) for t in dict.fromkeys((meant, stop_words.orders_of(meant))) if t != text]
            less = [t for t in tries if whose(t[1]) == whose(stop)] or [t for t in tries if stops(t[1]) and not {*stop_words.ids(stop)} <= whose(whole)]
            text, whole = less[0] if less else (text, whole)
        if not stops(whole) and (both := stop_words.apart(meant)) is not None:
            text = both[1]   # ("What time is it stop Jacques", "Stop the gel timer and the Prusa.")
            whole = commands.parse(text, left=False)
        if not stop.label and any((c.kind, c.text) == ("machine_act", "pause") for c in commands.parts(whole)):
            others, whole = [c for c in commands.parts(whole) if (c.kind, c.text) != ("machine_act", "pause")], None
            for c in others:
                whole = commands.and_then(whole, c)   # ("Pause the print, my hand is in there!": everything stands still, the print as well)
        its = stops(whole)
        # ("The Prusa is stringing, stop it! What time is it?": the timer, the note and the question went without a word)
        its_own = any(c.kind == "stop" or c.kind == "note" and re.search(r"\bstop\b", c.text, re.I) is not None for c in commands.parts(whole))
        if any(c.kind == "machine_resume" for c in commands.parts(whole)) and not its:
            whole = commands.Command("not_done", text=commands.LEFT_OUT)   # ("It's leaking, stop it! Oh, and resume the Prusa.": not in one breath)
        cmd = whole if its else stop if whole is None or its_own else commands.and_then(stop, whole)
        # ("Stop Jacques and stop the Prusa!" is one stop, and answered as one)
        if len(its) == len(commands.parts(whole)) > 1 and {c.kind for c in its} == {stop.kind} and \
                (not stop.label or all(c.label and set(stop_words.ids(c)) <= set(stop_words.ids(stop)) for c in its)):
            cmd = stop
        elif its and all(c.label for c in its) and not (stop.label and set(stop_words.ids(stop)) <= {i for c in its for i in stop_words.ids(c)}):
            # (what was heard is done, whatever the rest was taken for: a review, 2027-01-01. And none of them is stopped twice: "Stop Jacques, look at the Prusa, it's smoking!")
            cmd = stop
            for c in commands.parts(whole):
                if not (c.kind == stop.kind and {*stop_words.ids(c)} <= {*stop_words.ids(stop)}):
                    cmd = commands.and_then(cmd, replace(c, then=None))
        cmd = commands.with_what_is_left(text, cmd)
        return commands.and_then(cmd, commands.Command("stop")) if self._alarm_session or self._ringing_at_wake else cmd

    async def _about_stopping(self, cmd: commands.Command) -> AsyncIterator[str]:
        """The commands of stop_words, carried out and answered."""
        self._no_freeze_soon()
        sent, self._froze = self._froze, None
        press, more = "", False
        if sent is not None and sent.fresh and cmd.kind in (stop_words.FREEZE, stop_words.KILL):
            was, now = stop_words.ids(sent.cmd), stop_words.ids(cmd)
            more = bool(now) and not set(was) <= set(now) or bool(now) and not was   # (its first words were about more than all of it)
            press = sent.press if was == now or more else ""
        mine = self.own_key and not self._locked
        if cmd.kind not in (stop_words.FREEZE, stop_words.KILL) and not mine:
            yield ONLY_YOURS
            return
        said = False
        async for line in stop_words.speak(cmd, self._offer if mine else None, self._who_froze(), press):
            said = True
            yield line
        if more:
            yield THE_REST_TOO
        if not said:   # ("Stop it!", and no machine was running: Puck's own stop, as ever)
            async for line in self._run_one(commands.Command("stop")):
                yield line

    def _froze_by_half(self, cmd: commands.Command | None) -> str:
        """The first words of this sentence were a stop, and the whole of it is something else ("Freeze ... the samples at
        minus eighty"), or nothing: what they have to hear, whatever else is answered."""
        self._no_freeze_soon()
        sent = self._froze
        if sent is None or any(c.kind in (stop_words.FREEZE, stop_words.KILL) for c in commands.parts(cmd)):
            return ""
        self._froze = None
        return BY_HALF.format(sent.words.strip(" .!?")[:40]) if sent.fresh and freeze.FREEZER.on else ""

    async def _after_a_stop(self) -> str:
        """"Stop." is Puck's own, and it is what is shouted at a machine too. With nothing that rang, and nothing of
        Puck's to stop: is one of their machines still running? Then "Okay." would be the wrong thing to hear. A cycler
        is off the red button, so a freeze won't stop it: "say stop Seymour", where that is done by voice, and else where
        it is done. (With a run on the SimpliAmp, Puck said to say "stop the SimpliAmp", and then that it doesn't do that by
        voice: a review, 2026-12-31.)"""
        if A_STOP_ALONE.fullmatch(self._utterance.strip()) is None:
            return ""
        runs = await freeze.running()
        if not runs:
            return ""
        cyclers = [m for m in machines_mod.read() if m.kind in machines_mod.CYCLERS and m.called in runs]
        by_hand = [m.called for m in cyclers if not machines_mod.stops_by_voice(m)]
        how = ["say freeze"] if len(cyclers) < len(runs) else []
        how += [f"say stop {m.called}" for m in cyclers if m.called not in by_hand]
        if by_hand:
            how.append(f"stop {'it' if len(runs) == 1 else situation.listed(by_hand)} " + (
                "in its tab, or on its own screen" if len(by_hand) == 1 else "in their tabs, or on their own screens"))
        said = f"{situation.listed(runs)} {'is' if len(runs) == 1 else 'are'} still running. If you meant that, {situation.listed(how)}."
        return said[0].upper() + said[1:]

    # ---- the watch that is listening ----

    def _freeze_from_watch(self, msg: dict) -> None:
        """The red button, over the conversation that is open: the same press comes over the network's other ways too
        (app.freeze_from_device), and the first one counts. Only this: what goes on, or ends for good, is asked for there."""
        only = [m for m in msg.get("machines") or [] if isinstance(m, str)][:20] if isinstance(msg.get("machines"), list) else []
        freeze.FREEZER.freeze("the watch", only, press=str(msg.get("press") or "")[:64])

    def _show_freezes(self, on: bool = True) -> None:
        """From the watch's hello to the end of the conversation."""
        told = freeze.FREEZER.on_change
        if self._freeze_changed in told:
            told.remove(self._freeze_changed)
        if on and self._on_watch():
            told.append(self._freeze_changed)
            self._freeze_changed()   # (also with nothing frozen: its red button is there if there is a machine to stop)

    def _freeze_changed(self) -> None:
        """The watch shows it, whoever pressed and wherever: it is told that there is something to look at, and looks
        (app.freeze_from_device)."""
        if self._freeze_told or self.closed or not self._on_watch():
            return
        self._freeze_told = True

        async def tell() -> None:
            await asyncio.sleep(0.05)   # (one machine after the other says how it is)
            self._freeze_told = False
            await self.send_json({"type": "freeze", "on": freeze.FREEZER.on, "shown": freeze.FREEZER.shown, "id": freeze.FREEZER.id,
                                  "none": freeze.FREEZER.none})
        self._spawn(tell())
