"""The overnight big read: weeks of conversations and the lab notebook, read in one go.

The nightly learning (memory.learn) sees one conversation at a time, so it misses what only shows over
weeks: a subject they keep coming back to, a result that settles an earlier plan, a remembered fact that
is out of date. By day nothing of this size can be read, as the box takes a second for every thousand
tokens and starts from nothing for every answer. At night nobody waits: 36,000 tokens take 35 s,
108,000 take 160 s (bench/20261216-memory-meaning/big_read.py).

The model proposes and this code decides, as in memory.py: names and numbers have to be in the
scientist's own words; something new has to come up on two days or more, or stand in their notebook; a remembered fact only gives way
to one that has newer words behind it, or that says all it said. What they asked to be remembered, or
wrote in the file themselves, is never touched. Everything replaced stays in data/memory/log.jsonl.

    .venv/bin/python -m puck_server.bigread --try     # what it would change, changing nothing
"""

import argparse
import logging
import re
import sys
import time
from datetime import date, datetime, timedelta

from . import lab, meaning, memory, notebook, record
from . import privlog
from .config import Settings

log = logging.getLogger(__name__)

DAYS = 60
CHARS = 200_000      # ~70,000 tokens: about a minute and a half for the box
DAY_CHARS = 40_000   # of one day
HEARD_CHARS, NOTE_CHARS = 400, 600   # of one thing said, and of one line of the notebook (forget.py knows them by it)
FORGOTTEN = 0.75     # as like as this to something they had it forget: not again

PROMPT = """\
You keep the long-term memory of Puck, a voice assistant in one scientist's plant and molecular biology lab. \
You are looking back over weeks at once. Every line is numbered: THEY is what Puck's microphone heard, NOTE is \
from their own lab notebook. The facts already remembered come after, with numbers of their own.

Much of what was heard was not said to Puck, or was heard wrong: ignore what doesn't clearly make sense. A question \
is not a fact: from questions you may only conclude what subject they are looking into.

Write down only what shows when you look at all of it together, and is not remembered yet:
- a lab subject they came back to on different days, and how it moved on;
- what a NOTE says they did, used, or found;
- what came of something they tried or planned earlier;
- a remembered fact that newer lines show to be out of date, or several that say the same thing: write the one \
fact that should stand instead, and give the numbers of the remembered facts it replaces.

Each as one short plain sentence without a subject, such as "Tried TDZ on tomato leaves in March, then went over to \
BAP." Use their names for things. No numbers, unless THEY or a NOTE gave them. Give the numbers of ALL the lines \
it comes from. "replaces" is an empty list unless a remembered fact should go. At most six. Nothing new to see: an \
empty list. Nothing about health, other people, news, or Puck itself."""
_NUMBERS = {"type": "array", "items": {"type": "integer"}}
SCHEMA = {"type": "object", "required": ["facts"], "properties": {"facts": {"type": "array", "maxItems": 6, "items": {
    "type": "object", "required": ["fact", "lines", "replaces"],
    "properties": {"fact": {"type": "string"}, "lines": _NUMBERS, "replaces": _NUMBERS}}}}}


def everything(today: date, chars: int = CHARS) -> list[dict]:
    """What they said and wrote in the last DAYS days, oldest first: {"at", "heard", "note"}, and "said": the exchange
    it is of, as the record has it. Over `chars` the oldest days are left out."""
    days: list[list[dict]] = []
    for i in range(DAYS):
        day = today - timedelta(days=i)
        lines = [{"at": e["at"][:10], "heard": e["heard"][:HEARD_CHARS], "note": False, "said": e}
                 for talk in memory.conversations(memory.worth_reading(record.read(day))) for e in talk]
        try:
            text = notebook.without_pucks(notebook.day_of(day).read_text(encoding="utf-8", errors=notebook.AS_SAVED))
        except OSError:
            text = ""
        lines += [{"at": f"{day:%Y-%m-%d}", "heard": line.strip()[:NOTE_CHARS], "note": True}
                  for line in text.splitlines() if line.strip() and not line.startswith("#")]
        room = DAY_CHARS   # (a table pasted into one day kept all the days before it from being read)
        lines = [e for e in lines if (room := room - len(e["heard"]) - 12) >= 0]
        chars -= sum(len(e["heard"]) + 12 for e in lines)
        if chars < 0:
            break
        days.append(lines)
    return [e for lines in reversed(days) for e in lines]


def why_not(fact: str, lines: list[int], replaces: list[memory.Fact], all_of_it: list[dict], links: dict[str, dict]) -> str:
    """Why this proposal isn't kept; "" if it is."""
    from_lines = [all_of_it[i - 1] for i in dict.fromkeys(lines) if isinstance(i, int) and 1 <= i <= len(all_of_it)]
    older = [{"heard": w, "old": True} for f in replaces for w in [f.text, *links.get(f.text, {}).get("from", [])]]
    if why := memory.why_not(fact, list(range(1, len(from_lines) + len(older) + 1)), from_lines + older):
        return why
    if not replaces:
        # One evening's questions are a passing interest; what they wrote in their notebook is not.
        return "" if len({e["at"] for e in from_lines}) > 1 or any(e["note"] for e in from_lines) else "from one day only"
    newer = any(e["at"] > f.on for e in from_lines for f in replaces)
    if len(replaces) == 1 and not newer and (memory.same(fact, replaces[0].text) or meaning.alike(fact, [replaces[0].text]) >= memory.SAID_AGAIN):
        return "only other words for what is remembered"
    for f in replaces:
        if links.get(f.text, {}).get("told") or not f.on:
            return "it would replace what they said or wrote themselves"
        if not memory._stems(f.text) & memory._stems(fact) and meaning.alike(fact, [f.text]) < FORGOTTEN:
            return f"it is about something else than {f.text!r}"
        whole = re.sub(r"[^a-z0-9]", "", fact.lower())
        lost = [n for n in memory._names(f.text) if re.sub(r"[^a-z0-9]", "", n.lower()) not in whole]
        if lost and not any(e["at"] > f.on for e in from_lines):
            return f"{', '.join(lost)} would be lost, with nothing newer behind it"
        if lost := memory.lost(f.text, fact):
            return f"{', '.join(lost)} would be lost, with nothing of the kind in its place"
    return ""


def _gone_since(lines: list[dict], replaces: list[memory.Fact]) -> bool:
    """Something this stands on was deleted for good while the model read, for minutes: one of its lines (forget.py's
    tombstones), or a fact it was to stand for. Written down now, it would be back, and out of reach of any deletion:
    the exchange is gone (2026-12-22)."""
    from . import forget   # (it imports memory)
    here = memory.read()
    if any(f not in here for f in replaces):
        return True
    said = [e["said"] for e in lines if e.get("said")]
    return any(forget.forgotten(date.fromisoformat(e["at"][:10]), e["heard"], datetime.fromisoformat(e["at"]),
                                str(e.get("turn") or "")) for e in said)


def read(settings: Settings, today: date, only_try: bool = False) -> list[str]:
    """Look back over everything at once. Returns the facts that are new or stand in for others."""
    if not only_try:
        with memory._locked():
            memory._by_hand()
    all_of_it, facts, links = everything(today), memory.read(), memory.links()
    if len({e["at"] for e in all_of_it}) < 2:
        return []
    shown, last = [], ""
    for i, e in enumerate(all_of_it, 1):
        if e["at"] != last:
            last = e["at"]
            shown.append(f"\n{last}")
        shown.append(f"{i}. {'NOTE' if e['note'] else 'THEY'}: {e['heard']}")
    remembered = "\n".join(f"{i}. ({f.on or 'their own line'}) {f.text}" for i, f in enumerate(facts, 1)) or "(nothing yet)"
    t0 = time.monotonic()
    answer = memory.box(settings, PROMPT, f"{lab.HEADING}\n{lab.read()}\n" + "\n".join(shown)
                        + f"\n\nAlready remembered:\n{remembered}", SCHEMA, most=1500, timeout_s=900)
    log.info("the big read: %d lines of %d days (%d characters) in %.0f s", len(all_of_it), len({e["at"] for e in all_of_it}),
             sum(map(len, shown)), time.monotonic() - t0)
    gone = [f["text"] for f in memory._state()["forgotten"] if f.get("text")]   # (or a keyed hash: said_to_forget)
    new: list[str] = []
    stood_for: list[memory.Fact] = []   # (out of the memory because these new ones took their place, not deleted)
    for p in answer["facts"]:
        if not isinstance(p, dict) or not isinstance(p.get("fact"), str) or not isinstance(p.get("lines"), list):
            continue
        fact = memory.tidy(p["fact"])
        old = [facts[n - 1] for n in dict.fromkeys(p.get("replaces") or []) if isinstance(n, int) and 1 <= n <= len(facts)]
        lines = [all_of_it[i - 1] for i in p["lines"] if isinstance(i, int) and 1 <= i <= len(all_of_it)]
        still = [f for f in old if f not in stood_for]
        if _gone_since(lines, still):
            log.info("not kept: some of what it is from was deleted for good meanwhile")   # (none of its words)
            continue
        why = why_not(fact, p["lines"], old, all_of_it, links)
        if not why and (gone and (any(memory.same(fact, g) for g in gone) or meaning.alike(fact, gone) >= FORGOTTEN)
                        or memory.said_to_forget(fact)):
            why = "they said to forget it"
        if not why and meaning.alike(fact, [f.text for f in memory.read() if f not in old]) >= memory.SAID_AGAIN:
            why = "known already"
        if why:
            log.info("not kept (%s): %s", why, fact)
            continue
        when = [e["said"]["at"] if e.get("said") else e["at"] for e in lines]
        if only_try or memory.add(fact, today - timedelta(days=1), [e["heard"] for e in lines], old, when=when,
                                  unless=lambda lines=lines, still=still: _gone_since(lines, still)):
            new.append(fact)
            stood_for += [] if only_try else old
            log.info("%s%s", fact, f"   (instead of: {' / '.join(f.text for f in old)})" if old else "")
    return new


def main(argv: list[str] | None = None) -> int:
    from . import review

    p = argparse.ArgumentParser(prog="python -m puck_server.bigread", description="Look back over weeks at once.")
    p.add_argument("--try", dest="only_try", action="store_true", help="say what it would change; change nothing")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    read(Settings.load(), date.today(), args.only_try)
    return 0


if __name__ == "__main__":
    # Puck's own log as well (privlog): what the night did, with the words in it, and the journal without them.
    privlog.setup(logging.Formatter("%(message)s"), stream="nightly")
    sys.exit(main())
