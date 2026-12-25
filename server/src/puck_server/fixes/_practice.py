"""Practice, on a night with nothing to fix: other ways to say what Puck already understands.

Asked for a thing in words it hasn't met, Puck hands the question to its language model, which takes several seconds and
may not do it at all. So on a night when no bug was reported and the review found nothing, Puck takes something it can be
asked for (_reported.sentences: its own examples, what you ask for most first), has the box's model put it in a dozen other ways,
and looks which of them it doesn't understand. The model is then asked blind what each of those means, among everything
Puck does and with a few sentences mixed in whose answer is known: only those that plainly mean this one thing count. Three
or more of them make one fix (_night.py), whose wording must take at least half of them, and it waits for your yes like any other.

Nothing you said is in it: a fix ends up in Puck's public code, so the sentences are Puck's own and the model's.
<data>/fixes/practised.json says which were gone through, and when.
"""

from __future__ import annotations

import collections
import json
import logging
import re
from collections.abc import Callable
from datetime import date, timedelta

from .. import commands
from . import NotTonight, _write, folder, waiting, wording_problem

log = logging.getLogger(__name__)

WAYS = 14                              # other ways to say it that the model is asked for
MISSED = 3                             # of which Puck must miss this many before it is worth a fix
MOST_A_NIGHT = 2                       # fixes from practice
MOST_GONE_THROUGH = 5                  # sentences, in a night: most are understood well enough
MOST_WAITING = 3                       # with this many fixes waiting for you already, practice adds none
AGAIN_AFTER = timedelta(days=90)       # the same sentence is practised again
KNOWN = 4                              # sentences mixed in whose answer is known...
KNOWN_RIGHT = 3                        # ...and as many the model must get right to be believed
USED_DAYS = 30

SAY_IT = f"""You help Puck, a voice assistant at a lab bench, to understand people however they put it. You get one thing that Puck can be
asked for. Write {WAYS} other ways in which scientists would really say it out loud to a voice assistant: short and everyday, the most
usual first, each asking for exactly the same thing and nothing else, and each clearly different from the others. Say it without
the name Puck. One a line, no numbers, no quotes, nothing else."""

WHICH = """Somebody says each of the sentences below to Puck, a voice assistant at a lab bench. For each, give the number of the one order
in the list that it plainly asks for, or 0 if it asks for none of them or could as well mean something else. Answer with one line for
each sentence, its letter, a colon and the number, such as "A: 12", and nothing else."""


def _file():
    return folder() / "practised.json"


def practised() -> dict[str, str]:
    """Puck's own sentence -> the day it was gone through last."""
    try:
        got = json.loads(_file().read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in got.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def _remember(like: str, today: date) -> None:
    _write(_file(), json.dumps(practised() | {like: today.isoformat()}, indent=1, ensure_ascii=False).encode())


def used(today: date, days: int = USED_DAYS) -> collections.Counter:
    """How often each command was asked for in the last weeks."""
    from ._night import understood_lately
    return collections.Counter(str(got["command"].get("kind", "")) for got in understood_lately(days, today) if isinstance(got.get("command"), dict))


def next_ones(today: date) -> list[str]:
    """What to go through: what you ask for most first, but not all of one command's sentences before another's."""
    from ._night import _A_NUMBER
    from ._reported import sentences
    # (not what has a number or a name in it: another way to say it would have another one)
    known = {s: cmd for s, cmd in sentences().items() if not re.search(r"\b[A-Z]\w", s) and not _A_NUMBER.search(s)}
    done, asked = practised(), used(today)
    recent = {s for s, day in done.items() if day > (today - AGAIN_AFTER).isoformat()}
    of_kind = collections.Counter(known[s].kind for s in recent if s in known)
    out = []
    left = [s for s in known if s not in recent]
    while left:
        best = max(left, key=lambda s: asked[known[s].kind] / (1 + of_kind[known[s].kind]))   # (the first of those alike)
        of_kind[known[best].kind] += 1
        out.append(best)
        left.remove(best)
    return out


def other_ways(like: str, ask: Callable) -> list[str]:
    """The model's other ways to say it, each once, as far as a wording could be written for them."""
    from ._night import _A_NUMBER
    out: dict[str, str] = {}
    for line in ask([{"role": "system", "content": SAY_IT}, {"role": "user", "content": like}]).splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d{1,2}[.):])\s*", "", line).strip().strip("\"\u201c\u201d'").strip()
        words = commands.words_of(line)
        if 2 <= len(words.split()) <= 14 and len(line) <= 100 and line.isprintable() and not _A_NUMBER.search(words) \
                and not wording_problem(words):
            out.setdefault(words, line)
    out.pop(commands.words_of(like), None)
    return list(out.values())[:WAYS]


def takes(said: str, cmd: commands.Command) -> bool:
    """Does Puck do that at once, by its patterns or by a guess it needn't ask about?"""
    from .. import meant
    if (got := commands.parse(said)) is not None:
        return True   # (as this or as something else: what is taken for another command isn't practice's to change)
    try:
        guessed = meant.guess(said, True)
    except Exception:  # noqa: BLE001 -- (without the model of meanings: no guess)
        log.exception("couldn't guess at a sentence")
        return False
    return guessed is not None and guessed[0] == cmd.kind and guessed[0] in meant.TELLS and (
        not guessed[3] or commands.parse(guessed[3]) == cmd)


def plainly(like: str, ways: list[str], ask: Callable) -> list[str]:
    """Those the model, asked blind, says mean just that; none when it gets those wrong whose answer is known."""
    from ._reported import plain
    like, orders = plain(like)
    at = orders.index(like)
    step = max(1, len(orders) // (KNOWN + 1))
    known = [orders[(at + step * n) % len(orders)] for n in range(1, KNOWN + 1)]
    mixed: list[str] = []
    for n in range(max(len(ways), len(known))):   # (one of them, one of the others: not all the same in a row)
        mixed += ways[n:n + 1] + known[n:n + 1]
    letters = [chr(ord("A") + n) for n in range(len(mixed))]
    answer = ask([{"role": "system", "content": WHICH}, {"role": "user", "content":
                  "## The orders\n\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(orders, 1)) + "\n\n## What is said\n\n" +
                  "\n".join(f"{a}: {s}" for a, s in zip(letters, mixed))}])
    said = {m[1]: int(m[2]) for m in re.finditer(r"^\W*([A-Z])\W*[:.)]\W*(\d{1,3})\b", answer, re.M)}
    means = {s: orders[n - 1] if 1 <= (n := said.get(a, 0)) <= len(orders) else "" for a, s in zip(letters, mixed)}
    if sum(means[s] == s for s in known) < KNOWN_RIGHT:
        log.info("practice: the model got the sentences wrong whose answer is known, so it isn't believed")
        return []
    return [s for s in ways if means[s] == like]


def cases(ask: Callable, today: date, most: int = MOST_A_NIGHT) -> list:
    """The cases (_night.Case) practice makes tonight: none on most nights, once the usual things are understood."""
    from .. import meaning, meant
    from ._night import Case, as_another
    from ._reported import TROUBLE, sentences
    if (already := len(waiting())) >= MOST_WAITING:
        log.info("no practice: %d fixes are waiting for a yes or no already", already)
        return []
    if meaning.available():
        meaning.learn(meant._all_phrasings(), None)   # (as the server has done long before anybody asks)
    out = []
    for like in next_ones(today)[:MOST_GONE_THROUGH]:
        cmd = sentences()[like]
        try:
            ways = other_ways(like, ask)
            missed = [w for w in ways if not takes(w, cmd)]
            log.info("practice: %r, put in %d other ways: %d not understood at once", like, len(ways), len(missed))
            if len(missed) >= MISSED:
                missed = plainly(like, missed, ask)
        except NotTonight:
            break
        except TROUBLE as e:
            log.error("couldn't practise: %s: %s", type(e).__name__, e)
            break
        if ways:
            _remember(like, today)
        if len(missed) < MISSED:
            continue
        case = Case(missed[0], cmd.kind, "", "", like, more=tuple(missed[1:]))
        if as_another(case):
            out.append(case)
        if len(out) >= most:
            break
    return out
