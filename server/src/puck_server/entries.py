"""What becomes of a lab entry once it is in the notebook. (What is looked for in it, and how: entrycheck.py.)

1. At once and on the side, the box's model reads its amounts out of it, and what they will do later (TiinyBrain.listed:
   anything they ask meanwhile goes first).
2. Puck asks about the amounts that don't fit together, and offers to remind them: in the conversation that is still
   open, or in their next one; in a gap, one question at a time, and each of them once.
3. When nobody is talking to Puck any more, lines of its own go on top of the entry (notebook.put_on_top): a short version
   of a long one, a number put right, what is still to be checked, and what comes later, with its day.

Nothing of theirs is changed but a number they have said is wrong, and the entry as it was is kept in the day's history. An
entry that is right gets no question, and one that says nothing of later no offer.

What they answer is learned from (usual.py): what they make how strong, what is right as it stands though it doesn't look it, the
hour they like to be reminded at. And a kind of question that was for nothing most of the time isn't asked any more.

The same entry also fills the two registers that make the bench askable (`_register`, 2026-12-25): what is growing
(cultures.py) and what they made it on (recipes.py). Those ask them nothing at all -- a register is built quietly or
not at all -- and earn a line on top of the entry in one case only, a medium set with something other than the last
batch of it was.

Which entries still wait for that is in data/entry-checks.json, by day and time of day, and how the last questions were
answered: not a word of what is in them.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import commands, cultures, entrycheck, memory, notebook, recipes, record, reminders, talking, times, usual
from .commands import Command
from .config import DATA_DIR
from .entrycheck import Amount, Doubt, Later

log = logging.getLogger(__name__)

FILE = DATA_DIR / "entry-checks.json"
ASK_WITHIN_S = 12 * 3600.0   # a question about an entry is asked this long after it, then it is only written down
KEEP_S = 48 * 3600.0         # an entry gone on with is known again this long
CUT_OFF_WAITS_S = 600.0      # one that was cut off isn't looked over before this: they may go on with it
QUIET_S = 20.0               # nobody has talked to Puck for this long: its lines go on top
AGAIN_S = 3.0                # what gave way to something they asked is tried again after this...
FAILED_AGAIN_S = 60.0        # ...and where the box didn't answer after this, doubled each time,
MOST_TRIES = 6               # this often
MOST_CHARS = 6000            # of an entry, for the model
LONGEST_SHORT = 900          # tokens
MOST_KEPT = 50               # entries
IN_A_GAP_S = 1.2             # Puck asks this long after the last word
WAITS_S = 30.0               # for the answer
TAKEN_BACK_S = 60.0          # "change it back", this soon after a number was put right, is about that
FOR_NOTHING, OF_THE_LAST = 4, 6   # so many of the last questions of a kind were about something right: no more of them...
FOR_NOTHING_DAYS = 60             # ...for as long as they are not older than this
MOST_ANSWERS = 60                 # kept
MOST_NOTES = 2                    # lines on top of an entry about what it made up


@dataclass(eq=False)
class Check:
    """One entry that has been saved."""
    day: str                       # "2026-12-24"
    heading: str                   # "14:17"...
    nth: int                       # ...and which of those with that heading, from 0
    at: float                      # when (time.time())
    said: datetime                 # ...by the clock where they were: "on Friday" is meant by that one
    device: str
    quick: bool = False            # noted in one breath: only its amounts are looked at
    not_before: float = 0.0        # (time.time()) of the next try
    tries: int = 0                 # how often the box hasn't answered
    looked: bool = False           # its amounts and what comes later have been read out of it
    asked: bool = False            # ...and something was asked about it, before Puck was last restarted
    about: set = field(default_factory=set)       # what was asked about (_key)
    doubts: list[Doubt] = field(default_factory=list)     # still to be asked about
    laters: list[Later] = field(default_factory=list)     # reminders still to be offered
    to_check: list[Doubt] = field(default_factory=list)   # asked about, and not put right (yet)
    comes: list[Later] = field(default_factory=list)      # what they said they will do later
    right: list[str] = field(default_factory=list)        # what was put right: "4.26 grams per liter, not 3.26"
    notes: list[str] = field(default_factory=list)        # a word about what it made up, against the last batch of it (recipes.differs)
    registered: bool = False       # what is growing in it, and what it made up, are in their registers
    piece: int = 0                 # ...up to which piece of it (cultures.in_pieces), kept so a give-way costs nothing
    found: list = field(default_factory=list)             # the cultures those pieces have given so far
    stale: bool = True             # Puck's lines on top of it are still to be written
    block: str = ""                # ...and those it wrote there last (their hash)

    @property
    def key(self) -> tuple[str, str, int]:
        return self.day, self.heading, self.nth

    @property
    def path(self) -> Path:
        return notebook.day_of(date.fromisoformat(self.day))

    def may_ask(self, now: float) -> bool:
        return self.looked and bool(self.doubts or self.laters) and now - self.at < ASK_WITHIN_S

    def waits(self, now: float) -> bool:
        """Whether there is something to do about this entry *now*. Filling the registers is not in it: that waits
        for nobody to be talking, and saying it waits would have the looking-over loop wake every second for as long
        as a conversation is open, which is exactly when it must not."""
        return not self.looked or self.stale or self.may_ask(now)

    def public(self) -> dict:
        return {"day": self.day, "heading": self.heading, "nth": self.nth, "at": round(self.at), "device": self.device,
                "quick": self.quick, "asked": self.asked or bool(self.about), "done": self.looked and not self.stale,
                "block": self.block, "registered": self.registered, "notes": self.notes}


def _key(d: Doubt) -> tuple:
    return d.kind, *sorted((k, round(a.size, 12)) for k, a in d.amounts.items())


def _hash(block: str) -> str:
    return hashlib.sha256(block.strip().encode("utf-8")).hexdigest()[:16] if block.strip() else ""


class Checker:
    """The entries that wait, for as long as Puck runs (app.py)."""

    def __init__(self, ctx, file: Path | None = None):
        self.ctx, self.file = ctx, file or FILE
        self.checks: dict[tuple, Check] = {}
        self.answers: list[list[str]] = []   # [day, what kind of question, how it was answered], the newest last
        self.new = asyncio.Event()
        self._open_at = time.monotonic()   # when somebody was last talking to Puck
        self._read()

    # ---- which entries wait ----

    def saved(self, file: str, heading: str, device: str, said: datetime, *, went_on: bool = False, quick: bool = False,
              cut_off: bool = False) -> Check | None:
        """An entry was written just now, as the last of its day, or went on (went_on): all of it is looked over again."""
        path = Path(file)
        try:
            same = [e for e in notebook.read_day(path)[1] if e.heading == heading]
        except (OSError, ValueError) as e:
            log.warning("couldn't read the entry back: %s", type(e).__name__)
            return None
        if not same or not notebook.is_day_file(path):
            return None
        now = time.time()
        check = Check(path.stem, heading, len(same) - 1, now, said, device, quick=quick,
                      not_before=now + CUT_OFF_WAITS_S if cut_off else 0.0)
        was = self.checks.pop(check.key, None)
        if was is not None and went_on:
            check.about, check.asked, check.right, check.block = was.about, was.asked, was.right, was.block
            # ...and the word about what it made up. Without it, _on_top believed its own block was untouched and
            # wrote it again from nothing, rubbing out the line it had just put there -- and it cannot be worked out
            # a second time, the batch it was about having been written down by then (2026-12-25).
            check.notes = was.notes
        self.checks[check.key] = check
        for old in [*self.checks][:-MOST_KEPT]:
            del self.checks[old]
        self.keep()
        self.new.set()
        return check

    def keep(self) -> None:
        try:
            record.write_private(self.file, json.dumps({"entries": [c.public() for c in self.checks.values()],
                                                        "answers": self.answers}, indent=1))
        except OSError as e:
            log.error("couldn't write down which entries wait: %s", e)

    def _read(self) -> None:
        try:
            kept = json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("couldn't read which entries wait: %s", type(e).__name__)
            return
        rows, answers = (kept.get("entries"), kept.get("answers")) if isinstance(kept, dict) else (None, None)
        self.answers = [a for a in answers if isinstance(a, list) and len(a) == 3 and all(isinstance(x, str) for x in a)] \
            if isinstance(answers, list) else []
        for r in rows if isinstance(rows, list) else []:
            try:
                at = float(r["at"])
                check = Check(date.fromisoformat(r["day"]).isoformat(), str(r["heading"]), int(r["nth"]), at,
                              datetime.fromtimestamp(at), str(r["device"]), quick=bool(r["quick"]), asked=bool(r["asked"]),
                              looked=bool(r["done"]), stale=not r["done"], block=str(r["block"]),
                              registered=bool(r.get("registered")),
                              notes=[x for x in r.get("notes") or [] if isinstance(x, str)][:MOST_NOTES])
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            self.checks[check.key] = check

    def let_go(self) -> None:
        """Something was deleted for good (forget.AFTER_DELETING), and may have been one of these: nothing more is
        asked, and nothing more is written down about it either.

        The registers matter most here. An entry's own words stay -- the notebook is theirs -- but a register built
        out of them is Puck's own note, and the deletion has just taken those words out of it. An entry waiting to be
        looked over would have put them back minutes later, with the receipt already given: a cut-off entry waits ten
        minutes for its first look (CUT_OFF_WAITS_S), which is long enough to say "forget what I just said" in
        (2026-12-25)."""
        for c in [*self.checks.values()]:
            c.doubts, c.laters, c.comes = [], [], []
            c.registered, c.found, c.notes = True, [], []
        self.keep()

    def ask_nothing(self) -> None:
        """"Stop asking me about my lab entries.": nor what was still to be asked just now. It is only written down."""
        for c in self.checks.values():
            c.to_check += [d for d in c.doubts if d not in c.to_check]
            c.doubts, c.laters = [], []

    # ---- how its questions were answered ----

    def asked(self, kind: str) -> None:
        self.answers = [*self.answers, [f"{date.today()}", kind, "none"]][-MOST_ANSWERS:]
        self.keep()

    def answered(self, kind: str, how: str) -> None:
        """how: "right" (the entry was, and Puck asked for nothing) | "wrong" (it was, and is put right) | "later"."""
        for a in reversed(self.answers):
            if a[1] == kind:
                a[2] = how
                self.keep()
                return

    def worth_asking(self, kind: str) -> bool:
        since = f"{date.today() - timedelta(days=FOR_NOTHING_DAYS)}"
        last = [how for day, k, how in self.answers if k == kind and day >= since][-OF_THE_LAST:]
        return last.count("right") < FOR_NOTHING

    # ---- as long as Puck runs ----

    async def run(self) -> None:
        while True:
            try:
                await self.look()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 -- the entries are in the notebook whatever happens here
                log.exception("couldn't look the entries over")
                await asyncio.sleep(FAILED_AGAIN_S)
            waits = any(c.waits(time.time()) for c in self.checks.values())
            self.new.clear()
            try:
                await asyncio.wait_for(self.new.wait(), 1.0 if waits else 300.0)
            except asyncio.TimeoutError:
                pass

    def _sessions(self) -> list:
        return [*(getattr(self.ctx, "live_sessions", None) or {}).items()]

    async def look(self) -> None:
        """One look: the next thing there is to do now."""
        now = time.time()
        for key in [k for k, c in self.checks.items() if now - c.at > KEEP_S or c.at > now + 3600]:
            del self.checks[key]
            self.keep()
        sessions = self._sessions()
        if sessions:
            self._open_at = time.monotonic()
        for c in [*self.checks.values()][::-1]:   # (the newest first: that one they still have in mind)
            if not c.looked and now >= c.not_before and not any(s.busy or s.endpointer.in_speech for _, s in sessions):
                await self._try(c, self._read_out)
                break
        for c in [*self.checks.values()][::-1]:
            if c.may_ask(now):
                for device, s in sessions:
                    if (device == c.device or s.own_key) and await s.about_an_entry(c):
                        return
        if time.monotonic() - self._open_at >= QUIET_S:
            for c in [*self.checks.values()]:
                if c.looked and c.stale and now >= c.not_before:
                    await self._try(c, self._on_top)
                    return
            for c in [*self.checks.values()][::-1]:
                if c.looked and not c.registered and not c.quick and now >= c.not_before \
                        and not any(s.busy or s.endpointer.in_speech for _, s in sessions):
                    await self._try(c, self._registering)
                    break

    async def _registering(self, c: Check) -> None:
        """The registers' own step: nothing that goes wrong in it is the entry's (see `_register`), and nothing in it
        is ever asked of them, so it is simply given up on after MOST_TRIES like the rest."""
        try:
            await self._register(c)
        except talking.GaveWay:
            raise
        except (RuntimeError, OSError, asyncio.TimeoutError, ValueError, notebook.Unreadable) as e:
            c.tries += 1
            if c.tries >= MOST_TRIES:
                c.registered = True
                self.keep()
            log.warning("a lab entry's registers couldn't be filled (%s), try %d of %d",
                        type(e).__name__, c.tries, MOST_TRIES)
            raise

    async def _try(self, c: Check, do) -> None:
        try:
            await do(c)
        except talking.GaveWay:   # (they come first, however often)
            c.not_before = time.time() + AGAIN_S
        except (RuntimeError, OSError, asyncio.TimeoutError, ValueError, notebook.Unreadable) as e:   # (aiohttp's are OSErrors)
            c.tries += 1
            c.not_before = time.time() + FAILED_AGAIN_S * 2 ** (c.tries - 1)
            log.warning("a lab entry couldn't be looked over (%s), try %d of %d", type(e).__name__, c.tries, MOST_TRIES)
            if c.tries >= MOST_TRIES:
                c.looked, c.stale = True, False
                self.keep()

    # ---- 1: read out of it ----

    def find(self, c: Check) -> notebook.Entry | None:
        try:
            same = [e for e in notebook.read_day(c.path)[1] if e.heading == c.heading]
        except FileNotFoundError:
            return None
        return same[min(c.nth, len(same) - 1)] if same else None

    async def _listed(self, prompt: str, text: str, schema: dict, most: int) -> dict | None:
        ask = getattr(getattr(self.ctx, "brain", None), "listed", None)
        return await ask(prompt, text[:MOST_CHARS], schema, most=most) if ask is not None else None

    async def _read_out(self, c: Check) -> None:
        e = await asyncio.to_thread(self.find, c)
        if e is None:   # (taken out again already)
            self.checks.pop(c.key, None)
            self.keep()
            return
        words, sums, later = notebook.parted(e.text)[1], None, None
        known = await asyncio.to_thread(usual.known)
        if not (known.asks or known.writes):   # ("Stop checking my lab entries.")
            c.looked, c.stale = True, False
            self.keep()
            return
        asked_the_box = False
        if entrycheck.has_sums(words):
            sums, asked_the_box = await self._listed(entrycheck.AMOUNTS, words, entrycheck.AMOUNTS_SCHEMA, entrycheck.AMOUNTS_MOST), True
            if sums and (more := entrycheck.left_out(words, sums)) is not None:
                sums = entrycheck.put_in(sums, more, await self._listed(
                    entrycheck.LEFT_OUT.format(entry=words), more.question, more.schema, entrycheck.LEFT_OUT_MOST))
        if not c.quick and entrycheck.has_later(words, c.said):
            later, asked_the_box = await self._listed(entrycheck.LATER, words, entrycheck.LATER_SCHEMA, entrycheck.LATER_MOST), True
        doubts = entrycheck.doubts(words, sums, known)
        for what, amount in entrycheck.made(words, sums):
            await asyncio.to_thread(usual.made, what, amount, date.fromisoformat(c.day))
        c.comes = entrycheck.later(words, later, c.said)
        before = c.asked and not c.about   # (asked before Puck was last restarted: not again)
        ask_of = [] if before or not known.asks else \
            [d for d in doubts if _key(d) not in c.about and self.worth_asking(d.kind)][:entrycheck.MOST_QUESTIONS]
        c.doubts, c.to_check = ask_of, [d for d in doubts if d not in ask_of]
        on_the_list = await asyncio.to_thread(reminders.waiting) if c.comes else []
        c.laters = [] if before or not known.asks else \
            [x for x in c.comes if ("later", x.what) not in c.about and not reminders.has_one(x.what, x.at, on_the_list)
             and not known.wants_no_reminder(x.what)]
        c.looked, c.tries = True, 0
        self.keep()
        log.info("a lab entry looked over: %d amounts that don't fit, %d things for later", len(doubts), len(c.comes))
        if asked_the_box and (open_now := self._sessions()):   # (the box has read something else since)
            warm = getattr(self.ctx, "warm_brain", None)
            if warm is not None:
                warm(open_now[0][1].conversation)

    async def _register(self, c: Check) -> None:
        """What this entry says about the cultures on the bench (cultures.py) and about anything it made up
        (recipes.py), into their registers.

        Neither of these ever asks them a question: a register is built quietly or not at all. The one thing that
        earns a line on top of the entry is a medium set with something other than the last batch of it was, which is
        a mistake they have made and caught themselves a week late.

        **It is a step of its own, and its failures are its own.** It used to run inside the look at the entry, before
        that was written down as done, so a register nobody asked for could take the entry's own amount check down
        with it: the box answering the amounts and then failing on the cultures threw the amounts away too, six times
        over, and what came of it was no question, no "To check" line and no short version -- of an entry with a
        strength that did not match its weight (2026-12-25). Now the entry is through before this begins, and
        anything that goes wrong here is logged and dropped.
        """
        e = await asyncio.to_thread(self.find, c)
        if e is None:
            c.registered = True
            return
        words = notebook.parted(e.text)[1]
        day = date.fromisoformat(c.day)
        asked = False
        if cultures.spoken_of(words):
            # A piece at a time, because the box's model answers a whole bench evening with nothing; each piece's
            # cultures are held against the whole entry, since a name may be given in one piece and the culture
            # spoken of again in the next. What the pieces have given so far is kept on the entry, so that giving way
            # to a word of theirs does not throw it away and pay for it again.
            pieces = cultures.in_pieces(words)
            while c.piece < len(pieces):
                listed = await self._listed(cultures.CULTURES, pieces[c.piece], cultures.CULTURES_SCHEMA,
                                            cultures.cultures_most(pieces[c.piece]))
                asked = True
                read = await asyncio.to_thread(cultures.read, words, listed, day)   # (~0.3 s of pure work a piece)
                c.found = cultures.together(c.found, read)
                c.piece += 1
                self.keep()
            if c.found:
                unsure = await asyncio.to_thread(cultures.note, c.found, day)
                log.info("a lab entry's cultures: %d into the register, %d left for them to say which",
                         len(c.found) - len(unsure), len(unsure))
        if recipes.making(words):
            listed = await self._listed(recipes.RECIPE, words, recipes.RECIPE_SCHEMA, recipes.RECIPE_MOST)
            asked = True
            made = await asyncio.to_thread(recipes.read, words, listed, day)
            if made is not None:
                if word := await asyncio.to_thread(recipes.note, made):
                    c.notes = [*c.notes, word][-MOST_NOTES:]
                    c.stale = True            # (its line goes on top of the entry, even if that was written already)
                log.info("a lab entry made up %s: %d parts of it written down", made[0], len(made[1].parts))
        c.registered = True
        self.keep()
        if asked and (open_now := self._sessions()):   # (the box has read something else since)
            warm = getattr(self.ctx, "warm_brain", None)
            if warm is not None:
                warm(open_now[0][1].conversation)

    # ---- 3: on top of it ----

    async def _on_top(self, c: Check) -> None:
        e = await asyncio.to_thread(self.find, c)
        if e is None:
            self.checks.pop(c.key, None)
            self.keep()
            return
        there, words = notebook.parted(e.text)
        if not (await asyncio.to_thread(usual.known)).writes:
            pass
        elif _hash(there) != c.block:
            log.info("the lines on top of a lab entry were changed by hand: left as they are")
        else:
            lines = None
            if not c.quick and (n := len(words.split())) >= entrycheck.SHORT_FROM_WORDS and len(words) <= MOST_CHARS:
                lines = entrycheck.short(words, await self._listed(entrycheck.SHORT, words, entrycheck.SHORT_SCHEMA,
                                                                   min(LONGEST_SHORT, entrycheck.SHORT_MOST + n)))
            block = self._lines(c, lines, await asyncio.to_thread(reminders.waiting))
            if block != there:
                try:
                    await asyncio.to_thread(notebook.put_on_top, c.path, e.index, e.sha, block)
                except notebook.Changed:   # (just now: another time)
                    c.not_before = time.time() + AGAIN_S
                    return
                log.info("lines put on top of a lab entry: %d", block.count("\n") + 1 if block else 0)
            c.block = _hash(block)
        c.stale, c.tries = False, 0
        self.keep()

    def _lines(self, c: Check, short: list[str] | None, waiting: list) -> str:
        """What goes on top: "" where there is nothing to say."""
        doubts = [*c.to_check, *(d for d in c.doubts if d not in c.to_check)]
        if not (short or c.right or c.notes or doubts):
            return ""
        notes = [*(f"**Put right:** {x}" for x in c.right), *(f"**Last time:** {x}" for x in c.notes),
                 *(f"**To check:** {d.to_check()}" for d in doubts)]
        for x in c.comes:
            told = next((r for r in waiting if reminders.has_one(x.what, x.at, [r])), None)
            notes.append(f"**Later:** {x.what}, {x.at:%A} {x.at.day} {x.at:%B}" +
                         (f" (I'll remind you at {times.the_hour(told.at)})" if told is not None else ""))
        top = f"> {notebook.IN_SHORT} {short[0]}".rstrip() if short else f"> {notebook.BY_PUCK}"
        return "\n".join([top, *(f"> - {x}" for x in [*(short or [])[1:], *notes])])

    # ---- 2: put right ----

    def put_right(self, c: Check, d: Doubt, name: str, new: Amount) -> str | None:
        """One amount in their words, as they say it should be: the words then; None where it isn't in there any more.
        notebook.Unreadable and OSError: it couldn't be written."""
        for _ in range(3):
            e = self.find(c)
            if e is None:
                return None
            block, words = notebook.parted(e.text)
            if (fixed := entrycheck.put_right(words, d, name, new)) is None:
                return None
            try:
                notebook.change_entry(c.path, e.index, e.sha, f"{block}\n\n{fixed}" if block else fixed)
            except notebook.Changed:   # (Puck's own lines just went on top, or it went on)
                continue
            return fixed
        return None


class AboutEntries:
    """The session's part of it (session.Session)."""

    _entry_ask: tuple | None = None       # (entry, what doesn't fit in it, the amount asked for by its name, when)
    _entry_about: tuple | None = None     # ...and what the last such question was about, also once it is answered
    _entry_asking: Check | None = None    # the entry that may have more to be asked behind this answer
    _entry_saved: tuple | None = None     # the one saved last in this conversation, and in which turn
    _entry_offer: tuple | None = None     # (entry, the reminder offered from it), until that is answered
    _entry_fixed: tuple | None = None     # (entry, what didn't fit, as it is now, which amount, what it was, when): to take back

    def _look_over(self, left, *, went_on: bool = False, quick: bool = False, cut_off: bool = False) -> None:
        checker = getattr(self.ctx, "entry_checks", None)
        if checker is None or left is None:
            return
        check = checker.saved(left.file, left.heading, self.device_id, self._their_now(), went_on=went_on, quick=quick, cut_off=cut_off)
        self._entry_saved = (check, self._turn_no) if check is not None else None

    async def about_an_entry(self, check: Check) -> bool:
        """The next question about this entry, in a gap (IN_A_GAP_S), and in a conversation opened for something else not
        before that is answered. False where there is no gap now: it comes again in a second."""
        if not self.listening or not self._turn_no or self._no_time_for_news() \
                or time.monotonic() - max(self._last_words, self._last_activity) < IN_A_GAP_S:
            return False
        self.start(self._ask_about_an_entry(check))
        return True

    async def _ask_about_an_entry(self, check: Check) -> None:
        # (behind "Saved to your notebook." it is clear which one; else it is named)
        just_now = self._entry_saved is not None and self._entry_saved[0] is check and self._turn_no <= self._entry_saved[1] + 1
        if not (line := self._next_about(check)):
            return
        log.info("asking about a lab entry")
        lines = [line]
        if not just_now:
            ago = (self._their_now().date() - check.said.date()).days
            when = f"of {times.the_hour(check.said)}" if ago <= 0 else "from yesterday"
            lines = [f"About your {'note' if check.quick else 'lab entry'} {when}.", line]
        await self._speak_up(lines)

    def _next_about(self, check: Check) -> str:
        """The next question about it, open from now on; "" when there is none left."""
        self._entry_asking, now = check, self._their_now()
        if check.doubts:
            d = check.doubts.pop(0)
            self.ctx.entry_checks.asked(d.kind)
            check.about.add(_key(d))
            check.to_check.append(d)   # (until they say otherwise)
            self._entry_ask = (check, d, "", time.monotonic())
            self._entry_about = (check, d)
            return d.question()
        while check.laters:
            x = check.laters.pop(0)
            check.about.add(("later", x.what))
            if x.at <= now:
                continue
            what, when = reminders.to_them(x.what), times.aloud(x.at, now)
            self._entry_offer = (check, x)
            self._offer(Command("reminder_set", text=x.what, place=reminders.stamp(x.at), called="to"), f"remind you {when} to {what}")
            return f"Shall I remind you {when} to {what}?"
        self._entry_asking = None
        return ""

    def _and_about_the_entry(self, kinds: set[str]) -> str:
        """Behind an answer to one of these questions: the next one, in the same reply. (Anything else they say, and what
        is left comes in the next gap.)"""
        check = self._entry_asking
        if self._entry_offer is not None and kinds & {"reminder_set", "offer_declined", "reminder_none"}:
            of, x = self._entry_offer
            self._entry_offer = None
            of.stale = True   # (its lines on top say whether Puck will remind them)
            asyncio.get_running_loop().run_in_executor(None, usual.reminder_wanted, x.what, "reminder_set" in kinds, date.today())
        if check is None or self._entry_ask is not None or self._remind_ask is not None or self._unheard is not None:
            return ""
        self._entry_asking = None
        return self._next_about(check) if kinds and kinds <= ANSWERS else ""

    def _to_an_entry(self, text: str) -> Command | None:
        """What they say to Puck's question about an entry; and "change it back", right after a number was put right."""
        if self._entry_fixed is not None and time.monotonic() - self._entry_fixed[-1] < TAKEN_BACK_S and entrycheck.BACK.fullmatch(text):
            return Command("entry_back")
        if self._entry_ask is None or time.monotonic() - max(self._entry_ask[3], self.conversation.spoke_at) > WAITS_S:
            return None
        read = functools.partial(self._an_answer, self._entry_ask[1], self._entry_ask[2])
        return commands.in_one_breath(text, read) or read(text)

    def _leaves_it_open(self, text: str) -> bool:
        """"I don't know." is an answer to that question. (To "For how long?" it is a moment to think: commands.holds_on.)"""
        return self._entry_ask is not None and entrycheck.NO_IDEA.fullmatch(text) is not None

    @staticmethod
    def _an_answer(d: Doubt, name: str, text: str) -> Command | None:
        """name: the amount they have just been asked for ("What did you weigh?")."""
        if text in (commands.CALLED, commands.OKAYED):
            return None
        proposed = d.rather is not None and not name
        yes = proposed and Command("entry_fix", label=d.is_off, level=d.rather.value, place=d.rather.code)
        if yes and entrycheck.THATS_IT.fullmatch(text):
            return yes
        if entrycheck.NO_IDEA.fullmatch(text):
            return Command("entry_later")
        how, which_one, new = entrycheck.answered(d, text, name)
        if how == "change":
            return Command("entry_fix", label=which_one, level=new.value, place=new.code)
        if how == "right":
            return Command("entry_right")
        if how == "which":
            return Command("entry_ask", label=which_one)
        answer = commands.answer_to_offer(text, "entry_fix", f"change it to {d.rather.aloud()}" if proposed and d.kind != "ph" else "change it")
        if answer == "yes":
            return yes or Command("entry_ask", label=name)
        if answer == "no":
            return Command("entry_ask") if proposed else Command("entry_right")
        if answer in ("later", "unsure"):
            return Command("entry_later")
        return Command("entry_right") if commands.changes_mind(text) else None

    async def _entry(self, cmd: Command) -> AsyncIterator[str]:
        """What they answered, carried out."""
        checker = getattr(self.ctx, "entry_checks", None)
        if cmd.kind == "entry_back":
            async for line in self._taken_back(checker):
                yield line
            return
        if self._entry_about is None or checker is None:   # (nothing was asked)
            return
        check, d = self._entry_about
        on = date.fromisoformat(check.day)
        if cmd.kind == "entry_ask":
            self._entry_ask, self._entry_asking = (check, d, cmd.label, time.monotonic()), check
            yield entrycheck.ask_for(cmd.label)
            if not cmd.label:
                yield "Or say leave it."
            return
        if cmd.kind == "entry_right":
            check.to_check = [x for x in check.to_check if x is not d]
            check.stale = True
            checker.answered(d.kind, "right")
            if d.kind == "usual":
                await asyncio.to_thread(usual.made, d.what, d.amounts["strength"], on)
            elif d.kind != "ph" and d.what:
                await asyncio.to_thread(usual.right_as_it_is, d.what, d.said_strength(), d.came_to(), on)
            yield "Okay, I'll leave it as it is."
            if not checker.worth_asking(d.kind):
                yield "I've asked a few of these for nothing now, so I'll only write them down from here on."
            return
        if cmd.kind == "entry_later":
            checker.answered(d.kind, "later")
            yield "Okay. I'll mark it in the notebook as something to check."
            return
        new = entrycheck.an_amount(cmd.level, cmd.place)
        try:
            fixed = await asyncio.to_thread(checker.put_right, check, d, cmd.label, new) if new is not None else None
        except (OSError, notebook.Unreadable) as e:
            log.error("couldn't put a lab entry right: %s", type(e).__name__)
            yield "Sorry, I couldn't change your notebook."
            return
        if fixed is None:
            yield "I couldn't find that in the entry any more, so I left it as it is."
            return
        log.info("a number in a lab entry was put right")
        old = d.amounts[cmd.label]
        self._put_right_in_talk(d, cmd.label, new)
        said = entrycheck.fixed_aloud(old, new)
        check.right.append(said.removeprefix("Fixed: ").rstrip("."))
        now_it_is = entrycheck.with_amount(d, cmd.label, new)
        check.about.add(_key(now_it_is))
        check.to_check = [x for x in check.to_check if x is not d] + ([] if now_it_is.fits() else [now_it_is])
        check.doubts = entrycheck.still_in_doubt(check.doubts, old, new)
        check.stale = True
        checker.answered(d.kind, "wrong")
        self._entry_fixed = (check, d, now_it_is, cmd.label, time.monotonic())
        if now_it_is.fits():
            for what, amount in now_it_is.makes():
                await asyncio.to_thread(usual.made, what, amount, on)
        yield said
        try:   # (what Puck learned from it last night, for one)
            if await asyncio.to_thread(memory.put_right, d.what, old, new, said):
                yield "I've changed it in what I remember, too."
        except OSError as e:
            log.warning("couldn't put right what is remembered of it: %s", type(e).__name__)
        if not now_it_is.fits():
            yield "It still doesn't add up, so I'll mark it as something to check."

    async def _taken_back(self, checker: Checker) -> AsyncIterator[str]:
        """"No, change it back.": the number as they had said it, and nothing learned from the other."""
        check, was, now_it_is, name, _ = self._entry_fixed
        self._entry_fixed, old, new = None, was.amounts[name], now_it_is.amounts[name]
        try:
            back = await asyncio.to_thread(checker.put_right, check, now_it_is, name, old)
        except (OSError, notebook.Unreadable) as e:
            log.error("couldn't take back what was put right: %s", type(e).__name__)
            yield "Sorry, I couldn't change your notebook."
            return
        if back is None:
            yield "I couldn't find that in the entry any more, so I left it as it is."
            return
        self._put_right_in_talk(now_it_is, name, old)
        said = entrycheck.fixed_aloud(old, new).removeprefix("Fixed: ").rstrip(".")
        check.right = [x for x in check.right if x != said]
        check.to_check = [x for x in check.to_check if x is not now_it_is] + [was]
        check.stale = True
        for what, amount in now_it_is.makes():
            await asyncio.to_thread(usual.not_so, what, amount.aloud(), date.fromisoformat(check.day))
        if self._entry_offer is not None and self._entry_offer[0] is check:   # (asked in the same breath, and not answered)
            check.laters.insert(0, self._entry_offer[1])
            self._entry_offer = None
        self._entry_asking = check
        said = entrycheck.fixed_aloud(new, old)
        try:
            await asyncio.to_thread(memory.put_right, was.what, new, old, said)
        except OSError as e:
            log.warning("couldn't take back what is remembered of it: %s", type(e).__name__)
        yield said

    def _put_right_in_talk(self, d: Doubt, name: str, new: Amount) -> None:
        """The conversation remembers what they dictated: with the number as it is now."""
        for m in reversed(self.conversation.messages):
            if m.get("role") == "user" and m.get("dictated") and isinstance(m.get("content"), str) \
                    and (fixed := entrycheck.put_right(m["content"], d, name, new)) is not None:
                m["content"] = fixed
                return

    async def _in_short(self) -> tuple[str, list[str]] | None:
        """Their last entry in short: as it stands on top of it, or else made now. None: it is short enough as it is, or
        couldn't be made."""
        try:
            there = await asyncio.to_thread(notebook.last_in_short)
            if there is not None and there[1]:
                return there
            last = await asyncio.to_thread(notebook.last_entry)
            ask = getattr(self.ctx.brain, "listed", None)
            n = len(last[1].split()) if last is not None else 0
            if ask is None or n < entrycheck.SHORT_FROM_WORDS or len(last[1]) > MOST_CHARS:
                return None
            lines = entrycheck.short(last[1], await ask(entrycheck.SHORT, last[1], entrycheck.SHORT_SCHEMA,
                                                        most=min(LONGEST_SHORT, entrycheck.SHORT_MOST + n), for_them=True))
        except (talking.GaveWay, RuntimeError, OSError, asyncio.TimeoutError, ValueError) as e:
            log.warning("no short version of the last entry: %s", type(e).__name__)
            return None
        return (last[0], lines) if lines else None

    async def _usual(self, cmd: Command) -> AsyncIterator[str]:
        """What Puck has learned they usually do (usual.py), and whether it looks their entries over."""
        try:
            if cmd.kind == "entry_checks":
                said = await asyncio.to_thread(usual.set_checks, cmd.text)
                checker = getattr(self.ctx, "entry_checks", None)
                if checker is not None and not (await asyncio.to_thread(usual.known)).asks:
                    checker.ask_nothing()
                    self._entry_ask = self._entry_asking = self._entry_offer = None
                yield said
                return
            known = await asyncio.to_thread(usual.known)
            if cmd.kind == "usual_forget":
                gone = sum([await asyncio.to_thread(usual.unlearn, what) for what in {x.what for x in known.lines} if
                            commands.which.words(cmd.label) in (commands.which.words(what), commands.which.words(what) - {"stock"})])
                yield f"Okay, forgotten: {cmd.label}." if gone else f"I have nothing usual about {cmd.label}."
                return
        except (OSError, UnicodeError) as e:
            log.error("what is usual couldn't be changed: %s", type(e).__name__)
            yield "Sorry, I couldn't change your notebook."
            return
        lines = known.aloud(cmd.label)
        if not lines:
            yield f"I have nothing usual about {cmd.label} yet." if cmd.label else \
                "Nothing yet. I learn from your lab entries, and from what you answer when I ask about them."
            return
        for line in lines[:usual.MOST_ALOUD]:
            yield line
        if len(lines) > usual.MOST_ALOUD:
            yield f"And {len(lines) - usual.MOST_ALOUD} more, in usual.md in your notebook."


# These are about the entry Puck has asked about.
ABOUT_ONE = frozenset({"entry_fix", "entry_right", "entry_later", "entry_ask", "entry_back"})
# What answers one of the questions about an entry, and is done with it: the next one may follow.
ANSWERS = frozenset({"entry_fix", "entry_right", "entry_later", "entry_back", "reminder_set", "reminder_none", "offer_declined"})
