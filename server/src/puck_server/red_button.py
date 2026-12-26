"""The red button: the emergency stop (machines/freeze.py) without a conversation, from the watch and from the dashboard.

What is asked, and who may:

    freeze    everything, or some machines by their id. Anybody who may talk to Puck, as by voice. It is on its way before
              the answer to it is
    look      how it stands. With "seen", the number of the last answer, it waits for news (NEWS_S at the most), so that a
              screen shows a machine standing still when it does and not at its next look
    resume    lets go on what the freeze paused, of what could be seen to go on in the answer that the ticket is out of. One
              that couldn't be reached then, and has come to stand since, stays frozen: they were sent there to stop it by
              hand, and may have one in it
    kill      ends the jobs for good that could be ended in that answer, and no others: not one that has begun since, nor
              one on a machine that has been let go
    release   Puck may act again, and the machines stay as they are

A screen names the machines it is for ("machines"), as they stand on its button: "Resume Jacques" isn't for the printer that
nobody could reach, and that stays frozen. Without any it is for all of them.

The last three are their owner's, and must come with the ticket out of an answer that was only just given (Tickets). A
request can lie about in a network for longer than somebody waits for it: they take it that nothing came of it, put their
hand in, and the arm moves. So one that is late is refused, and one from before somebody pressed the red button again. The
very same one a second time does nothing more, and isn't refused either: the first has gone through, and whoever lost its
answer would hear that nothing was done.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass

from .machines import freeze

log = logging.getLogger(__name__)

TICKET_S = 6.0          # from an answer to what is asked for because of it. (A screen that is open looks every second)
NEWS_S = 1.0            # a look waits this long for news: that often the machines are asked, too (freeze.LOOK_IN_S)
FIRST_S = 0.6           # ...and the first look of a screen this long for the machines: what is known may be hours old
MOST_MACHINES = 20
LONGEST_BODY = 4096     # bytes
LONGEST_TICKET = 1000   # characters
ORDERS = ("freeze", "look", "resume", "kill", "release")

# (on the watch there is room for two short lines)
ONLY_YOURS = "Only your own paired watch, or the dashboard, can do that."
LOCKED = "Unlock the watch first."
NOTHING_TO_END = "Nothing there is frozen that could be ended."
TOO_LATE = "Too late, or something has changed: nothing was done. Look again."


class Refused(Exception):
    def __init__(self, status: int, words: str) -> None:
        super().__init__(words)
        self.status, self.words = status, words


@dataclass(frozen=True)
class Shown:
    """What an answer showed that could be done: which machines a Resume of all of them lets go on, which only one of their
    own, and which jobs could be ended (Freezer.can_end)."""
    goes: tuple[str, ...]
    alone: tuple[str, ...]
    ends: dict[str, str]

    @classmethod
    def now(cls) -> Shown:
        f = freeze.FREEZER
        return cls(tuple(it.id for it in f.would_go()), tuple(f.only_by_name()), f.can_end())

    def packed(self) -> str:
        """In a ticket: "jacques!1f3a…,~prusa!77b0…,.branzino!…": one that goes on with the others, one that does by its own
        button, and one that can only be ended."""
        marks = {**{mid: "." for mid in self.ends}, **{mid: "~" for mid in self.alone}, **{mid: "" for mid in self.goes}}
        return ",".join(f"{mark}{mid}{'!' + self.ends[mid] if mid in self.ends else ''}" for mid, mark in marks.items())

    @classmethod
    def unpacked(cls, text: str) -> Shown:
        its = [entry.partition("!") for entry in text.split(",") if entry]
        return cls(tuple(mid for mid, _, _ in its if mid[0] not in "~."), tuple(mid[1:] for mid, _, _ in its if mid[0] == "~"),
                   {mid.lstrip("~."): job for mid, mark, job in its if mark})


class Tickets:
    """Each answer carries one, for whoever asked: good for a few seconds, and only while nobody has frozen, let go or
    ended anything since (freeze.Freezer.stamp) -- so what it is used for uses it up. Nothing is kept of those that are out:
    nobody can make Puck forget the one the watch holds. So what that answer showed is in it (Shown)."""

    def __init__(self) -> None:
        self._secret = secrets.token_bytes(32)      # (a new one with each start of Puck)
        self._done: deque[tuple] = deque(maxlen=20)     # what the last ones were used for

    def new(self, who: str) -> str:
        made = f"{int(1000 * time.monotonic()):x}-{secrets.token_hex(8)}-{Shown.now().packed()}"
        return f"{made}-{self._mac(who, made)}"

    def take(self, who: str, ticket) -> Shown | None:
        """Is it good? Then what the answer showed that it came with."""
        if not isinstance(ticket, str) or len(ticket) > LONGEST_TICKET or ticket.count("-") < 3:
            return None
        made, mac = ticket.rsplit("-", 1)
        if not hmac.compare_digest(mac.encode("utf-8", "replace"), self._mac(who, made).encode()):
            return None
        at, _, shown = made.split("-", 2)
        if time.monotonic() - int(at, 16) / 1000 > TICKET_S:
            return None
        return Shown.unpacked(shown)

    def used(self, *order) -> None:
        self._done.append(order)

    def was_for(self, *order) -> bool:
        """The same order with the same ticket, from the same device: it was sent twice, and has been carried out."""
        return order in self._done

    def _mac(self, who: str, made: str) -> str:
        text = f"{who}\n{made}\n{freeze.FREEZER.stamp}"
        return hmac.new(self._secret, text.encode("utf-8", "replace"), hashlib.sha256).hexdigest()[:32]


TICKETS = Tickets()


async def carried_out(asked: dict, by: str, who: str, own: bool) -> dict:
    """What was asked, done, and how it stands. by: for the log ("the watch"). who: whom the ticket is for. own: is it their
    owner, who may let them go on?"""
    freezer = freeze.FREEZER
    do = asked.get("do")
    if do not in ORDERS:
        raise Refused(400, f"do: one of {', '.join(ORDERS)}")
    only = asked.get("machines") or ()
    understood = isinstance(only, (list, tuple)) and len(only) <= MOST_MACHINES and all(isinstance(m, str) and m for m in only)
    if do == "freeze":
        press = asked.get("press")
        freezer.freeze(by, only if understood else (), press=press[:64] if isinstance(press, str) else "")   # (in doubt, everything)
    elif do == "look":
        if type(seen := asked.get("seen")) is int:
            freezer.look_in()
            await freezer.news(seen, NEWS_S)
        else:
            await freezer.looked(FIRST_S)
    else:
        if not understood:
            raise Refused(400, "machines: a list of their ids, or nothing for all of them")
        if not own:
            raise Refused(403, ONLY_YOURS)
        if asked.get("locked"):
            raise Refused(403, LOCKED)
        order = who, do, tuple(only), str(asked.get("ticket"))
        if TICKETS.was_for(*order):
            return {**freezer.told(), "own": own, "ticket": TICKETS.new(who)}
        if (shown := TICKETS.take(who, asked.get("ticket"))) is None:
            log.warning("%s from %s was refused: no ticket, or one that is over", do, by)
            raise Refused(409, TOO_LATE)
        if do == "resume":
            freezer.resume(by, only, (*shown.goes, *shown.alone) if only else shown.goes)
        elif do == "kill":
            if not (ends := freezer.still_ends(shown.ends, only)):
                raise Refused(409, NOTHING_TO_END)
            freezer.kill(by, ends)
        else:
            freezer.release(by)
        TICKETS.used(*order)
    return {**freezer.told(), "own": own, "ticket": TICKETS.new(who)}
