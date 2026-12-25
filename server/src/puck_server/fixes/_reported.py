"""The bugs you reported (bugs.py), looked at by night before anything else.

For each: what was heard then, what Puck made of it, and what you say it should have done. Where that comes down to a
sentence Puck understands, it is a case for the night (_night.Case): a fix that teaches Puck your words, waiting for your
yes on the watch. What it should have been is known
1. from the order itself, given as the answer to "What should I have done?" ("Turn off the flashlight.");
2. or from the same thing said again just after, when that worked;
3. or from the box's model, which may only pick one of the sentences Puck understands (sentences()), and is asked a
   second time, without the list, whether that is what you wanted.
Everything else is no wording: a slow answer, a wrong one, a word misheard, something on the watch. For those the night
writes under the bug what it could measure, for whoever works on Puck's code (tools/puck bugs shows each with all there
is to it). It never writes down there what was said, and no code a model wrote is ever run.
"""

from __future__ import annotations

import functools
import logging
import re
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from http.client import HTTPException

from .. import bugs, commands
from . import LONGEST_HEARD, NotTonight, does_as, for_heard

log = logging.getLogger(__name__)

MOST_LOOKED_AT = 6                      # in one night...
MOST_CASES = 2                          # ...and no more once there are this many to draft (_night.MOST_A_NIGHT)
BEFORE = timedelta(minutes=10)          # what was said this long before it, on the same device, belongs to the story
SLOW_S = 4.0                            # an answer that begins later than this was slow
TROUBLE = (urllib.error.URLError, HTTPException, OSError, RuntimeError, ValueError, TimeoutError)

# Sentences that Puck understands, beside those it offers itself (meant.WAYS) and asks for (meant.EXAMPLES): one for each
# thing it does that needs no name, number or words of yours. A test holds each to it.
MORE_SENTENCES = (
    "what's my heart rate", "how many steps today", "what's new", "what's waiting for me", "read my to-do list", "what are my reminders",
    "how are my machines", "what's on the bug list", "what's on my wish list", "what routines do you know", "what protocols do you have",
    "stop", "repeat that", "cancel the timer", "how long is left", "read my last note",
    "what have you learned from me", "stand down", "what sensors do you have", "how loud am i talking", "learn my voice",
    "undo the last fix")

SYSTEM = """A scientist talks to Puck, a voice assistant at a lab bench, and reported that something went wrong. You find out what they
wanted. You get what was heard, what Puck did, and what they said about it. Answer ONLY with one word and one number, such as "WORDS 12".

The word is what went wrong:
WORDS: Puck took their words for the wrong thing, or didn't see that they asked it to do something.
HEARD: what was heard can't be what they said: a word was misheard.
SLOW: it took too long, or they were cut off.
ANSWER: it did the right kind of thing, and what it said was wrong or no use.
OTHER: anything else.
The number is that of the one sentence in the list that asks for exactly what they wanted, or 0 if none of them does."""

AGAIN = ("Somebody talks to Puck, a voice assistant at a lab bench. You are told what was heard, what they say about what Puck did, and an "
         "order that Puck knows. Did they want just what that order does, as far as can be told? Not if it does something else besides, or "
         "leaves out part of what they asked for. Answer with one word: YES or NO.")


@functools.lru_cache(maxsize=1)
def sentences() -> dict[str, commands.Command]:
    """A sentence for each thing Puck can be asked for in fixed words -> the command it is."""
    from .. import meant
    from ._night import NOT_TAUGHT
    out: dict[str, commands.Command] = {}
    for s in (*MORE_SENTENCES, *(offer for ways in meant.WAYS.values() for _, offer in ways), *(e for said in meant.EXAMPLES.values() for e in said)):
        cmd = commands.understood(s)
        if cmd is not None and cmd.then is None and cmd.kind not in NOT_TAUGHT and cmd not in out.values():
            out[s] = cmd
    return out


def plain(like: str) -> tuple[str, list[str]]:
    """(Puck's own sentence for the same thing, or this one where it has none; the list it is in)"""
    orders = list(sentences())
    cmd = commands.parse(like)
    like = next((s for s, known in sentences().items() if known == cmd), like)
    return like, orders if like in orders else [*orders, like]


@dataclass
class Story:
    """What is known of a bug: the exchange it is about, as the logs have it (review.Turn), and what came before."""
    bug: bugs.Bug
    turn: object | None = None
    before: list = field(default_factory=list)

    @property
    def heard(self) -> str:
        from .. import review
        return review._bare(review.after_greeting(self.turn.heard, self.turn.greeting)).strip() if self.turn is not None else ""


def story(bug: bugs.Bug) -> Story:
    from .. import review
    try:
        day = datetime.strptime(bug.about[:8], "%Y%m%d").date()
        turns = review.without_forgotten(review.assemble(review.read_journal(day), day), day).turns
    except (ValueError, OSError, review.ReviewError):
        return Story(bug)
    review.mark_again(turns)
    n = next((i for i, t in enumerate(turns) if t.turn == bug.about), None)
    if n is None:
        return Story(bug)
    t = turns[n]
    return Story(bug, t, [b for b in turns[max(0, n - 6):n] if b.device == t.device and t.at - b.at < BEFORE][-2:])


def did(t) -> str:
    """What Puck did then, in words, for the model."""
    said = " ".join(t.said)
    answered = f" It said: \u201c{bugs._one_line(said, 300)}\u201d" if said else " It said nothing."
    if t.command and (cmd := commands.parse(t.heard)) is not None and cmd.kind == t.command:
        return f"It took that for an order to {does_as(cmd)}.{answered}"
    return (f"It took that for {t.command.replace('_', ' ')}." if t.command else "It saw no order in it: its language model answered.") + answered


def measured(t) -> str:
    """What can be said of an exchange in numbers, without a word of what was said in it."""
    if t is None:
        return ""
    out = []
    if t.latency is not None and t.latency >= SLOW_S:
        out.append(f"the answer began after {t.latency:.0f} seconds" + (", which the language model took to write it" if t.brain and not t.searches else
                                                                      ", with a search in it" if t.searches or t.own else ""))
    if t.search_failed:
        out.append("a search failed")
    if t.errors:
        out.append("there is an error in my log")
    if t.cut:
        out.append("it never got to the end of it")
    elif t.interrupted:
        out.append("the answer was cut short")
    return "; ".join(out)


FOUND = {
    "WORDS": "It isn't a wording that I could learn",
    "HEARD": "A word was misheard, which is my hearing's to get right",
    "SLOW": "It took too long",
    "ANSWER": "I did the right kind of thing, and the answer itself wasn't good",
    "OTHER": "It isn't about a wording",
    "UNDERSTOOD": "I understood what you wanted, and what I did about it wasn't right",
}


def needs(what: str, t) -> str:
    """For "Needs" under the bug: what was found, with no word of what was said."""
    facts = measured(t)
    return FOUND.get(what, FOUND["OTHER"]) + (f": {facts}" if facts else "") + ". That needs work on my code by hand"


def _as_said(bug: bugs.Bug) -> str:
    if bug.pointed:
        return f"They reported it as a bug. It should have: {bug.should}" if bug.should else "They reported it as a bug, without saying why."
    return f"They reported: {bug.text}" + (f". It should have: {bug.should}" if bug.should else "")


def question(s: Story, choices: list[str]) -> str:
    parts = [f"## What was heard\n\n\u201c{bugs._one_line(s.heard, 400)}\u201d", f"## What Puck did\n\n{did(s.turn)}", f"## What they say about it\n\n{_as_said(s.bug)}"]
    if s.turn.again is not None:
        parts.append(f"## What they said next\n\n\u201c{bugs._one_line(s.turn.again.heard, 300)}\u201d")
    if s.before:
        parts.insert(0, "## Before that\n\n" + "\n".join(f"- They said \u201c{bugs._one_line(b.heard, 200)}\u201d. {did(b)}" for b in s.before))
    parts.append("## The sentences Puck understands\n\n" + "\n".join(f"{n}. {c}" for n, c in enumerate(choices, 1)))
    return "\n\n".join(parts)


def _ask(ask: Callable, system: str, user: str) -> str:
    return ask([{"role": "system", "content": system}, {"role": "user", "content": user}])


def wanted(s: Story, ask: Callable) -> tuple[str, str]:
    """(the sentence Puck understands that this should have been, "") or ("", what else it is: a key of FOUND)."""
    from ._night import NOT_TAUGHT

    def order(text: str) -> bool:
        cmd = commands.understood(text)
        return cmd is not None and cmd == commands.parse(text) and cmd.kind not in NOT_TAUGHT
    heard = commands.parse(s.heard)
    for text in (s.bug.should, s.turn.again.heard if s.turn.again is not None and s.turn.again.command else ""):
        if not text:
            continue
        cmd = commands.parse(text)
        if cmd is not None and heard is not None and cmd.kind == heard.kind and cmd != heard and cmd.kind in NOT_TAUGHT:
            return "", "HEARD"   # ("Add melk to my list."): the right thing, with a word of theirs got wrong
        if order(text):
            return text.strip(), ""
    choices = list(sentences())
    answer = _ask(ask, SYSTEM, question(s, choices))
    # (it calls it a wrong answer or a slow one at times where the words were missed: so whatever it calls it, a sentence that
    # it names is asked about)
    got = re.search(r"\b(WORDS|HEARD|SLOW|ANSWER|OTHER)\b\W*(\d+)?", answer)
    what_else, n = (got[1], int(got[2] or 0)) if got is not None else ("OTHER", 0)
    if not 1 <= n <= len(choices):
        return "", what_else
    like = choices[n - 1]
    # (by the sentence alone: what does_as says is of all that belongs to it, and "what's new" was refused for "which build
    # I'm running, what changed in it, and what I remember of this conversation", 2026-12-24)
    sure = _ask(ask, AGAIN, f"What was heard: \u201c{bugs._one_line(s.heard, 400)}\u201d\n\n{_as_said(s.bug)}\n\nThe order: \u201c{like}\u201d")
    if re.match(r"\W*YES\b", sure.strip(), re.I) is None:
        return "", what_else
    return like, ""


def look(bug: bugs.Bug, ask: Callable):
    """What this bug comes to: a case for the night (_night.Case), or what to write under it: ("Fixed", why), ("Fix", the one
    it has already) or ("Needs", what was found)."""
    from ._night import Case, as_another, still_open
    s = story(bug)
    if s.turn is None:
        return "Needs", ("What was said then isn't kept any more, so there is nothing to go by" if bug.about and bug.pointed else
                         "It isn't about something I was asked, so it needs work on my code by hand")
    like, what = wanted(s, ask)
    if like and commands.parse(s.heard) == commands.parse(like) and s.turn.command == commands.parse(like).kind:
        like, what = "", "UNDERSTOOD"   # (then already: "Turn off the light." was understood, and the light stayed on)
    if not like:
        return "Needs", needs(what, s.turn)
    # (in Puck's own words where it has some: a fix ends up in its code, which is public)
    case = Case(s.heard, commands.parse(like).kind, f"{s.turn.at:%Y-%m-%d}", f"{s.turn.at:%H:%M}", plain(like)[0], bug=bug.key)
    if not still_open(case):
        return "Fixed", bugs.BY_NOW
    if (had := for_heard(case.heard, case.meant)) is not None:
        return ("Fix", f"{had.id}, drafted before; it waits for your yes on the watch") if had.state == "drafted" else \
            ("Needs", f"I drafted that before ({had.id}), and it was {had.state}")
    if len(case.heard) > LONGEST_HEARD:
        return "Needs", "What was said is too long for a wording to learn"
    if not as_another(case):
        return "Needs", needs("WORDS", s.turn)
    return case


def cases(ask: Callable, today: date) -> list:
    """The cases that tonight's bugs make. What came of the others is written under them."""
    bugs.refresh()
    out = []
    for bug in [b for b in bugs.waiting() if b.to_look_at()][:MOST_LOOKED_AT]:
        try:
            found = look(bug, ask)
        except NotTonight:
            log.info("a bug: the model can't be asked about it any more tonight")
            continue   # (the next may need no model)
        except TROUBLE as e:
            log.error("couldn't look at a bug: %s: %s", type(e).__name__, e)
            continue
        if isinstance(found, tuple):
            what, why = found
            bugs.note(bug, what, why, today)
            log.info("a bug that was reported: %s", {"Needs": "nothing a wording could teach", "Fixed": "understood by now"}.get(what, "has its fix"))
        else:
            out.append(found)
            if len(out) >= MOST_CASES:
                break
    return out


def came_of(case, fix, tries: int, today: date) -> None:
    """What became of a bug's case is written under it: the fix, or that none got through."""
    if not case.bug or (bug := bugs.by_key(case.bug)) is None:
        return
    if fix is not None:
        bugs.note(bug, "Fix", f"{fix.id}, waiting for your yes on the watch", today)
    elif tries >= 2:
        bugs.note(bug, "Needs", "I tried to learn that wording on two nights, and what I came up with didn't pass my tests", today)
    else:
        bugs.note(bug, "Looked", "what I came up with didn't pass my tests; I'll try once more", today)
