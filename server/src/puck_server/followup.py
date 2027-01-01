"""What comes later, in a conversation: the reminders (reminders.py) as they are asked for, changed, read out and told.
Part of session.Session, in a file of its own; what they mean and where they are kept is reminders.py's.

A day or an hour is always said back with the reminder, by the clock where they are: that is how a word heard wrong is
noticed. Right behind it, "cancel that" and "make it Thursday" are about it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime

from . import commands, reminders, times, usual
from .commands import Command

log = logging.getLogger(__name__)

WAITS_S = 30.0            # for the answer to "When?", and to an offer (session.MEANT_OFFER_S)
JUST_SET_S = 45.0         # "cancel that" and "make it ten", this soon after one was set, are about it (UNDO_WINDOW_S)
IN_A_GAP_S = 1.2          # a reminder is said this long after the last word, in a conversation that is open...
FIRST_THING_S = 6.0       # ...and this long after they tapped, while they have asked nothing yet
JUST_TOLD_S = 900.0       # "Remind me again in ten minutes", this soon after one was told, is about that one
A_DAY_S = commands.MAX_TIMER_S


class Reminding:
    """The session's part of reminders.py."""

    # ---- the clock where they are: the list is kept by the box's ----

    def _their_now(self) -> datetime:
        there = self._now_there()
        return (there or datetime.now()).replace(tzinfo=None)

    def _by_the_box(self, at: datetime) -> datetime:
        zone = self._here_zone()
        return at if zone is None else at.replace(tzinfo=zone).astimezone().replace(tzinfo=None)

    def _by_their_clock(self, at: datetime) -> datetime:
        zone = self._here_zone()
        return at if zone is None else at.astimezone().astimezone(zone).replace(tzinfo=None)

    # ---- what they say to a question about one, and right behind one ----

    def _ask_about_one(self, missing: str, cmd: Command) -> None:
        """Puck asks "When?" or "What should I remind you of?": what they say next is that, for this one."""
        self._remind_ask = (replace(cmd, kind="reminder_set", then=None), missing, time.monotonic())

    def _to_a_reminder(self, text: str) -> Command | None:
        """What they say, if it is about a reminder Puck asks about, offers, or has just set."""
        return self._to_its_question(text) or self._to_one_offered(text) or self._to_the_last_one(text)

    def _to_its_question(self, text: str) -> Command | None:
        if self._remind_ask is None or time.monotonic() - self._remind_ask[2] > WAITS_S:
            return None
        cmd, missing, _ = self._remind_ask
        if text in (commands.CALLED, commands.OKAYED):
            return None
        if commands.changes_mind(text):
            return Command("reminder_none")
        now = self._their_now()
        if missing == "when":
            def at_that(words: str) -> Command | None:
                said, when = reminders.answer_when(words, now)
                return self._for_then(cmd, said, when, now) if when is not None else None
            return at_that(text) or commands.in_one_breath(text, at_that)
        heard = commands.parse(text)
        if heard is not None and heard.kind == "timer_ask" and heard.called:   # ("Remind me to order agar.")
            return replace(cmd, text=heard.called)
        if heard is not None and heard.kind not in ("lookup", "lookup_own", "think", "todo_ask"):
            return heard
        if commands.only_a_yes(text) or not (what := reminders.what_for(text)):
            return Command("reminder_ask", place=cmd.place, called=cmd.called)
        return replace(cmd, text=what)

    def _for_then(self, cmd: Command, said: str, when: times.When, now: datetime) -> Command:
        """The reminder they want, for then: a length of up to a day is a timer's, which the watch counts by itself."""
        if when.at is not None and when.exact and when.seconds(now) <= A_DAY_S:
            return Command("timer_set", seconds=max(1, round(when.seconds(now))),
                           label=cmd.label or commands.timer_name(cmd.text))
        if when.at is None:
            return replace(cmd, kind="reminder_once" if when.why == "every" else "reminder_ask", place="", label=when.why)
        return replace(cmd, kind="reminder_set", place=said, label="")

    def _to_one_offered(self, text: str) -> Command | None:
        """"Yes, but at ten.", "Make it Thursday.", to "Shall I remind you on Wednesday at 9 AM ...?"."""
        offer = self._meant
        if offer is None or offer[0].kind != "reminder_set" or time.monotonic() - offer[1] > WAITS_S:
            return None
        now = self._their_now()
        if not (phrase := reminders.another_time(text, now)):
            return None
        was = reminders.its_time(offer[0].place, now)
        when = reminders.its_time(phrase, now, of=was.at if was is not None else None)
        return self._for_then(offer[0], reminders.stamp(when.at) if when.at is not None else "", when, now) if when else None

    def _to_the_last_one(self, text: str) -> Command | None:
        """"Cancel that.", "Make it ten.", right after one was set."""
        if self._last_reminder is None:
            return None
        r, at, turn = self._last_reminder
        if time.monotonic() - at > JUST_SET_S or not self._next_turn(turn) or self.conversation.unasked:
            return None
        its = Command("reminder_cancel", text=r.text, called=r.key)
        if phrase := reminders.another_time(text, self._their_now()):
            return replace(its, kind="reminder_move", place=phrase)
        undo = commands.parse_followup(text)
        return replace(its, then=undo.then) if undo is not None and undo.kind == "timer_cancel" else None

    # ---- carried out ----

    async def _reminder(self, cmd: Command) -> AsyncIterator[str]:
        try:
            async for line in getattr(self, f"_{cmd.kind}")(cmd):
                yield line
        except (OSError, UnicodeError) as e:
            log.error("the reminders: %s", e)
            yield "Sorry, I couldn't get at your reminders."

    async def _reminder_set(self, cmd: Command) -> AsyncIterator[str]:
        now = self._their_now()
        when = reminders.its_time(cmd.place, now)
        if when is None or when.at is None or when.at <= now:
            async for line in self._reminder_ask(replace(cmd, place="", label="past" if when is not None and when.at is not None
                                                         else when.why if when is not None else "")):
                yield line
            return
        r, new = await asyncio.to_thread(reminders.add, cmd.text, self._by_the_box(when.at))
        self._last_reminder = (r, time.monotonic(), self._turn_no)
        if self._entry_offer is not None and self._entry_offer[1].what == cmd.text:   # ("Yes, but at ten.")
            await self._another_hour(self._entry_offer[1].at, when.at)
        said = reminders.set_aloud(r.text, when.at, now, cmd.called)
        yield said if new else f"That one is set already. {said}"

    async def _reminder_ask(self, cmd: Command) -> AsyncIterator[str]:
        """label: why its time can't be told; and a reminder without what it is for."""
        if cmd.text:
            self._ask_about_one("when", replace(cmd, label=""))
            yield {"past": "That's already past. When should I remind you?", "unsure": "When exactly?"}.get(cmd.label, "When?")
            return
        self._ask_about_one("what", replace(cmd, label=""))
        yield "What should I remind you of?"

    async def _reminder_none(self, cmd: Command) -> AsyncIterator[str]:
        yield "Okay, no reminder."

    async def _reminder_once(self, cmd: Command) -> AsyncIterator[str]:
        if not cmd.text:
            yield "I can't repeat a reminder, only give it once."
            return
        self._ask_about_one("when", cmd)
        yield "I can only remind you once at a time. When first?"

    async def _reminder_again(self, cmd: Command) -> AsyncIterator[str]:
        last = await asyncio.to_thread(reminders.last_told)
        if last is None:
            yield "I haven't reminded you of anything today."
            return
        same = Command("reminder_set", text=last.text, place=cmd.place, called="to")
        async for line in self._reminder_set(same) if cmd.place else self._reminder_ask(same):
            yield line

    async def _reminder_list(self, cmd: Command) -> AsyncIterator[str]:
        now = self._their_now()
        if cmd.label == "told":   # ("What was that reminder?")
            last = await asyncio.to_thread(reminders.last_told)
            yield f"It was: {reminders.to_them(last.text)}." if last is not None else "I haven't reminded you of anything today."
            return
        these = [replace(r, at=self._by_their_clock(r.at)) for r in await asyncio.to_thread(reminders.waiting)]
        timers = await self._timers_beside() if cmd.then is None or cmd.then.kind != "timer_query" else ""
        if these or not timers:
            for line in reminders.list_aloud(these, now):
                yield line
        if timers:   # ("Remind me in ten minutes" is one of those)
            yield timers

    async def _timers_beside(self) -> str:
        """The timers that run, said, or "" where there are none (or nothing that has any)."""
        if self.body.kind not in ("puck", "watch"):
            return ""
        status, value = await self.device_tool("self.timer.list", {})
        return commands.say_timers(value) if status == "ok" and isinstance(value, dict) and value.get("timers") else ""

    async def _reminder_cancel(self, cmd: Command) -> AsyncIterator[str]:
        waiting = await asyncio.to_thread(reminders.waiting)
        if cmd.every and waiting:
            gone = [r for r in waiting if await asyncio.to_thread(reminders.cancel, r)]
            yield "Cancelled your reminder." if len(gone) == 1 else f"Cancelled all {len(gone)} reminders."
            return
        found, these = self._which_reminder(cmd, waiting)
        if not these and not cmd.called:   # (what is called a reminder may be a timer: "the gel reminder")
            if await self._timers_beside():
                async for line in self._run_one(Command("timer_cancel", label=cmd.label, every=cmd.every)):
                    yield line
                return
            yield "You have no reminders." if not waiting else "I have no such reminder." if not cmd.text else \
                f"I have no reminder about {reminders.to_them(reminders.clean(cmd.text))}."
            return
        if found != "one":
            yield self._which_of(these, cmd)
        elif await asyncio.to_thread(reminders.cancel, these[0]):
            self._last_reminder = None
            yield f"Cancelled: {reminders.to_them(these[0].text)}."
        else:
            yield "That one isn't on the list any more."

    async def _reminder_move(self, cmd: Command) -> AsyncIterator[str]:
        waiting, now = await asyncio.to_thread(reminders.waiting), self._their_now()
        found, these = self._which_reminder(cmd, waiting)
        if not these:
            yield "You have no reminders." if not waiting else "I have no such reminder."
            return
        if found != "one":
            yield self._which_of(these, cmd)
            return
        r = these[0]
        when = reminders.its_time(cmd.place, now, of=self._by_their_clock(r.at))
        if when is None or when.at is None or when.at <= now:
            yield "That's already past, so I left it as it was." if when is not None and when.at is not None else \
                "I didn't catch when, so I left it as it was."
            return
        moved = await asyncio.to_thread(reminders.move, r, self._by_the_box(when.at))
        if moved is None:
            yield "That one isn't on the list any more."
            return
        self._last_reminder = (moved, time.monotonic(), self._turn_no)
        await self._another_hour(self._by_their_clock(r.at), when.at)
        yield reminders.set_aloud(moved.text, when.at, now)

    async def _another_hour(self, was: datetime, to: datetime) -> None:
        """Puck took the hour for a day without one, and they make it another: after the second time it takes that one."""
        if was.date() == to.date() and was.time() == times.morning() != to.time():
            await asyncio.to_thread(usual.hour_changed, to.time(), self._their_now().date())

    def _which_reminder(self, cmd: Command, waiting: list) -> tuple[str, list]:
        """Those of the ones that wait that they mean: as reminders.find says it."""
        if cmd.called:   # (the very one: just set, or just asked about)
            return "one", [r for r in waiting if r.key == cmd.called]
        if not waiting:
            return "none", []
        if cmd.kind == "reminder_cancel" and cmd.place:   # ("the reminder for Friday")
            now = self._their_now()
            when = reminders.its_time(cmd.place, now)
            on = [r for r in waiting if when is not None and when.at is not None and
                  self._by_their_clock(r.at).date() == when.at.date()]
            return ("several" if len(on) > 1 else "one" if on else "none"), on
        if not cmd.text:
            last = self._last_reminder
            its = [r for r in waiting if last is not None and time.monotonic() - last[1] < JUST_TOLD_S and r == last[0]]
            return ("one", its) if its else ("one" if len(waiting) == 1 else "several", waiting)
        return reminders.find(cmd.text, waiting)

    def _which_of(self, these: list, cmd: Command) -> str:
        """Asked back: which one, where there are several; or whether they mean this one, where it is only like it."""
        now, act = self._their_now(), "cancel" if cmd.kind == "reminder_cancel" else "move"

        def its(r) -> Command:
            return replace(cmd, text=r.text, called=r.key, label="", every=False, then=None,
                           place=cmd.place if act == "move" else "")
        if len(these) == 1:
            self._meant = (its(these[0]), time.monotonic(), f"{act} the reminder to {reminders.to_them(these[0].text)}")
            return f"Do you mean: {reminders.to_them(these[0].text)}? Say yes, and I'll {act} it."
        names = {}
        for r in these:   # (two of one name are told apart by their day)
            name = reminders.to_them(r.text)
            names[name if name not in names else f"{name}, {times.aloud(self._by_their_clock(r.at), now)}"] = its(r)
        self._ask_which(names, [*names][:3])
        return "Which one: " + ", or ".join([*names][:3]) + "?"

    # ---- told ----

    async def remind(self, lines: list[str], told=None) -> bool:
        """A reminder whose time has come (machines/alerts.py: tell_open), said in the conversation that is open. Unlike a
        printer that needs them it can wait: for the end of what they say, dictate or are asked, and of what Puck says or
        does. False where there is no gap for it now: it comes again in a second, and on their watch once this ends."""
        now = time.monotonic()
        waited = now - max(self._last_words, self._last_activity)
        if not self.listening or self._no_time_for_news(alerts_too=True) or \
                waited < (IN_A_GAP_S if self._turn_no or self._for_an_alert else FIRST_THING_S):
            return False
        log.info("a reminder, or a build, in the conversation that is open")
        self.conversation.told_theirs.extend(lines)
        heard: list[str] = []
        self.start(self._say_alert(lines, heard))
        if told is not None:
            self.task.add_done_callback(lambda _: self._after_alert(heard, told))
        return True

    def _name_of_the_last(self, label: str) -> str:
        """"Remind me again in ten minutes", said to one just told: that timer is for the same thing."""
        if label or "again" not in self._utterance.lower():
            return label
        last = reminders.last_told(within_s=JUST_TOLD_S)
        return commands.timer_name(last.text) if last is not None else label

