"""What Puck remembers for good: short facts about the scientist's work, in a file they can edit.

    ~/puck/notebook/memory.md        one fact a line: "- (2026-12-16) Compares kanamycin and hygromycin for ..."
    data/memory/log.jsonl            every fact added, replaced or forgotten, and the words it is from
    data/memory/state.json           which days have been learned from
    data/memory/links.json           for each fact: what kind it is, the things it is about, the words it is from
    ~/puck/notebook/memory-map.md    the same facts under each thing they are about (made from the two)

Two ways in: "remember that ..." (at once), and each night (systemd/puck-memory.timer) the box's
model reads the day's record (record.py) and proposes facts. It only proposes. Half of what the
microphone hears was never said to Puck, or was misheard, so this code decides: every name and
number has to be in the scientist's own words, never only in Puck's answers or a web page, and a
subject has to have come up more than once.

Facts about the same thing are linked (link, linked): asked what they tried on tomato, what came of the
TDZ in it is found too. The links hang on the fact's line: forget or delete the line, and they go with it.

Per question only the few facts that bear on it go to the model (relevant), by their words and by what
they mean (meaning.py): the box reads its whole prompt for every reply. They never go into a web search unless the scientist says the word
themselves (keep_home). "Forget that ..." takes one out, and so does deleting its line.

    .venv/bin/python -m puck_server.memory                       # the nightly run: days not done yet
    .venv/bin/python -m puck_server.memory --date 2026-12-14 --try    # what it would learn, changing nothing
"""

import argparse
import difflib
import fcntl
import functools
import json
import logging
import re
import sys
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from . import beside, lab, meaning, notebook, record, which
from . import privlog, swap
from .config import DATA_DIR, Settings
from .lookup import keywords
from .quickparse import lab_quantities, normalize, numbers_in, trimmed
from .text import speakable

log = logging.getLogger(__name__)

FILE_NAME = "memory.md"
MAP_NAME = "memory-map.md"
STATE_DIR = DATA_DIR / "memory"
HEADER = """# What Puck remembers

Short facts about your work, one a line. Puck adds to this each night from what you said, and when
you say "remember that ...". Change or delete any line: it counts from the next question.
"""
MAX_FACTS = 400            # past this the oldest it learned itself go (they stay in the log)
MAX_FACT_CHARS = 300       # of one it learned; what they said to remember may be longer
MAX_TOLD_CHARS = 400
SHOWN, SHOWN_CHARS = 5, 600   # facts that go along with a question: ~0.2 s of reading for the box
ABOUT_THEM = 8
LINKED = 2                 # facts that come along because they share a thing with those
SAME_WORDS = 0.12          # what sharing the question's rarest words is worth, on the scale of meaning.likeness
CLOSE = 0.10               # as near in meaning to the question as the nearest, give or take
SAID_AGAIN = 0.85          # two facts this alike say the same (meaning.alike)
KINDS = ("tried", "result", "plan", "has", "prefers", "looking into", "other")
CATCH_UP_DAYS = 7
CHUNK = 40                 # exchanges the model reads at a time: one conversation, or a piece of it
QUIET_S = 10 * 60          # this long between two exchanges: another conversation
IDLE_S, WAIT_S = 10 * 60, 2 * 3600   # learn only when nobody has talked to Puck for a while

# "What am I working on?": about them, with no word in it to find a fact by.
_ABOUT_THEM = re.compile(r"\b(?:am i|are we|have i|have we|do i|did i|was i|were we|i'm|i am|my|our)\b.{0,60}\b(?:work\w*|projects?|"
                         r"experiments?|research\w*|stud(?:y|ying)|grow\w*|usual\w*|normal\w*|prefer\w*|favou?rite|plans?|planning|interest\w*)\b", re.I)
_FACT = re.compile(r"^\s*[-*]\s+(?:\((?P<on>\d{4}-\d{2}-\d{2})\)\s*)?(?P<text>.+?)\s*$")


@dataclass(frozen=True)
class Fact:
    text: str
    on: str = ""     # the day it was learned; "" for a line they wrote themselves

    def line(self) -> str:
        return f"- ({self.on}) {self.text}" if self.on else f"- {self.text}"


def file() -> Path:
    return notebook.NOTEBOOK_DIR / FILE_NAME


def _stems(text: str) -> set[str]:
    """Words to match by: "regenerating" finds "regeneration"."""
    return {w[:7] for w in keywords(text)}


_cached: tuple[tuple, list[Fact]] | None = None


def read() -> list[Fact]:
    """The facts, oldest first. Read again whenever the file changes."""
    global _cached
    try:
        key = record.looks(file())
        if _cached is None or _cached[0] != key:
            text = file().read_text(encoding="utf-8", errors=notebook.AS_SAVED)
            found = [_FACT.match(line) for line in text.splitlines()]
            _cached = key, [Fact(m["text"], m["on"] or "") for m in found if m]
        return list(_cached[1])
    except OSError:
        return []


@contextmanager
def _locked():
    """The server and the nightly run both write the file."""
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(STATE_DIR / "lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def links() -> dict[str, dict]:
    """By the text of a fact: {"kind": "result", "about": ["tomato", "TDZ"], "from": [their words], "when": [the times
    each of them was said], "told": True if they said "remember that"}. What is not known yet is not there."""
    try:
        found = json.loads((STATE_DIR / "links.json").read_text(encoding="utf-8"))
        return {t: link for t, link in found.items() if isinstance(link, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def said_when(link: dict) -> list[tuple[str, str]]:
    """The words a fact is from (by its link, or its line in the log), each with when it was said: the time; or the day,
    for a line of the notebook; or "", where that wasn't kept (before 2026-12-22)."""
    words, when = (link[k] if isinstance(link.get(k), list) else [] for k in ("from", "when"))
    if len(when) != len(words):
        when = [[""]] * len(words)
    return [(w, t) for w, times in zip(words, when) if isinstance(w, str) and isinstance(times, list)
            for t in times if isinstance(t, str)]


def now() -> str:
    """The time, as a fact's link has it."""
    return datetime.now().isoformat(timespec="seconds")


def _from(links: list[dict], words: list[str], when: list[str]) -> dict:
    """What a fact is from, for its link: what it was from already (or the facts it takes the place of were), and now
    these words, each with every time it was said."""
    came: dict[str, list[str]] = {}
    for w, t in [*(said for link in links for said in said_when(link)), *zip(words, when)]:
        if t not in came.setdefault(w, []):
            came[w].append(t)
    return {"from": [*came][-12:], "when": [*came.values()][-12:]}


def _save_links(all_of_them: dict[str, dict], facts: list[Fact]) -> None:
    """Only those of facts that are still there. Called with the lock held, after _write."""
    here = {f.text for f in facts}
    kept = {t: {k: v for k, v in link.items() if v} for t, link in all_of_them.items() if t in here}
    record.write_private(STATE_DIR / "links.json", json.dumps(kept, ensure_ascii=False, indent=1))
    record.write_private(notebook.NOTEBOOK_DIR / MAP_NAME, _map(facts, kept))


def _map(facts: list[Fact], all_of_them: dict[str, dict]) -> str:
    things: dict[str, list[Fact]] = {}
    for f in facts:
        for thing in all_of_them.get(f.text, {}).get("about") or ["not sorted yet"]:
            things.setdefault(thing, []).append(f)
    out = ["# What Puck remembers, thing by thing", "", f"Made from {FILE_NAME}: change or delete facts there, this follows each night.", ""]
    for thing in sorted(things, key=lambda t: (t == "not sorted yet", -len(things[t]), t.lower())):
        out.append(f"## {thing}\n")
        for f in things[thing]:
            link = all_of_them.get(f.text, {})
            out.append(f.line() + (f" [{link['kind']}]" if link.get("kind") else ""))
            out += [f"  > {words}" for words in link.get("from", []) if not same(words, f.text)][-3:]
        out.append("")
    return "\n".join(out)


def _write(facts: list[Fact]) -> None:
    """In place: a fact that went loses its line and a new one goes at the end. Their headings, remarks and
    the order they put things in stay as they are."""
    try:
        old = file().read_text(encoding="utf-8", errors=notebook.AS_SAVED).splitlines()
    except FileNotFoundError:
        old = HEADER.splitlines()
    left, lines = Counter(facts), []
    for line in old:
        if m := _FACT.match(line):
            fact = Fact(m["text"], m["on"] or "")
            if not left[fact]:
                continue
            left[fact] -= 1
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    new = [f.line() for f in facts for _ in range(left.pop(f, 0))]
    if new and lines and not _FACT.match(lines[-1]):
        lines.append("")
    file().parent.mkdir(parents=True, exist_ok=True)
    record.write_private(file(), "\n".join([*lines, *new, ""]))


def _logged(**what) -> None:
    line = json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **what}, ensure_ascii=False) + "\n"
    with open(STATE_DIR / "log.jsonl", "ab+") as f:
        privlog.append_line(f.fileno(), line.encode("utf-8", "replace"))   # (never glued onto one cut short before it)
    (STATE_DIR / "log.jsonl").chmod(0o600)


# What promises more, and so is no end of a fact.
_DANGLES = re.compile(r"(?:[\s,;:–—-]+(?:and|or|but|with|without|of|in|on|at|to|for|from|by|as|than|the|a|an|across|into|about|also|"
                      r"then|is|was|are|were))*[\s,;:–—-]*$", re.I)


def _cut(text: str, most: int) -> str:
    """The beginning of a text that is longer than `most`: whole sentences if there are any, else what stands before a
    semicolon, else whole words. Ending there, not in the middle: of the 31 facts the nights had learned, five ended in a
    comma, a semicolon or half a bracket ("... and kanamycin (all"), 2026-12-24."""
    if (whole := re.match(rf".{{40,{most - 1}}}[.!?](?=\s)", text)) is not None:
        return whole[0]
    cut = (re.match(rf".{{40,{most}}}(?=;\s)", text) or re.match(rf".{{1,{most}}}(?=\s)", text) or re.match(rf".{{1,{most}}}", text))[0]
    while cut.count("(") > cut.count(")"):
        cut = cut[:cut.rindex("(")]
    return _DANGLES.sub("", cut) or text[:most]


def tidy(text: str, most: int = MAX_FACT_CHARS) -> str:
    text = trimmed(re.sub(r"\s+", " ", text), " -*\t")
    if len(text) > most:
        text = _cut(text, most)
    return text[:1].upper() + text[1:].rstrip()   # (strip() made "I select them" into "Iselect them", until 2026-12-22)


_NOT = re.compile(r"\b(?:not|no|never|none|without|no longer|stopped|\w+n't)\b", re.I)
# The words of one or two letters that don't say which thing is meant. Any other does, and so does the letter A.
_LITTLE = frozenset("a am an as at be by do go he hi i if in is it me my no of oh ok on or pm so to uh um up us vs "
                    "we".split())
_THE_LETTER_A = re.compile(r"(?<=[a-z0-9] )A\b|"
                           r"\ba(?= (?:is|was|has|and|or|in|on|at|to|from|with|for|goes|went)\b|[.,;]|$)")
_CLIPPED = re.compile(r"(?<=\w)['’](?:s|t|d|m|ll|re|ve)\b", re.I)
_BELOW_ZERO = re.compile(r"(?<![\w.)\]])[-–−]\s?(?=\d)")
_HOW_LONG = re.compile(r"\d[ -]?(second|minute|hour|day|week|month)")


def _as_said(text: str) -> str:
    """Its words, with each amount one way, however it was put: "5 µM" and "five micromolar" are the same."""
    return normalize(speakable(_BELOW_ZERO.sub("minus ", _CLIPPED.sub("", text)))).lower()


def _finer(text: str) -> tuple[set, set]:
    """What tells two things apart, and _stems leaves out or cuts off: the letter of "plasmid A", "LB" and "MS", the
    end of "pHREAC124", a minus sign, the unit of an amount (whether written out or not: "5 mM", "5 millimolar")."""
    t = _as_said(text)
    words = set(re.findall(r"[^\W\d_][^\W_]*", t))
    return lab_quantities(t), {w for w in words - _LITTLE if len(w) <= 2 or w == "minus" or re.search(r"\d", w)} | \
        set(_HOW_LONG.findall(t)) | {a.upper() for a in _THE_LETTER_A.findall(text)}


def same(a: str, b: str) -> bool:
    """Whether two facts say the same thing, near enough. Never with another number in it, or a "not" in one
    of them only: "my bike is at rack 14" was "known already", from when it was rack 12. Nor with another letter or
    unit: told of plasmid B after plasmid A, or of 5 µM after 5 mM, Puck knew that already, and kept neither
    (2026-12-22)."""
    x, y = _stems(a), _stems(b)
    if numbers_in(a) != numbers_in(b) or bool(_NOT.search(a)) != bool(_NOT.search(b)):
        return False
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= 0.75 and len(x & y) / max(len(x), len(y)) >= 0.5 \
        and _finer(a) == _finer(b) or tidy(a).lower().rstrip(".") == tidy(b).lower().rstrip(".")


def _another(a: str, b: str) -> bool:
    """Two short facts that are nearly the same, each with a word the other has in no form: "... in the red incubator" and
    "... in the blue incubator" are two; "every two days" and "every 2 days" are not (the night learned those again)."""
    x, y = _stems(_as_said(a)), _stems(_as_said(b))

    def has_its_own(x: set[str], y: set[str]) -> bool:   # ("45 min" is "45 minutes")
        return any(not any(w.startswith(v[:4]) or v.startswith(w[:4]) for v in y) for w in x)
    return min(len(_stems(a)), len(_stems(b))) < 7 and has_its_own(x, y) and has_its_own(y, x)


def _all_in(a: str, b: str) -> bool:
    """Whether every word of the one fact is in the other: then what they tell Puck is known already."""
    return _stems(a) <= _stems(b) or _stems(_as_said(a)) <= _stems(_as_said(b))


def add(text: str, on: date | None = None, words: list[str] | None = None, instead_of: Fact | list[Fact] | None = None,
        told: bool = False, unless=None, when: list[str] | None = None) -> bool:
    """Keep a fact. False if it was known already. `words`: what it is from; `when`: the time each of them was said,
    or its day (without it, now for what they tell it, and else the day the fact is of); `told`: they asked for it to be
    remembered; `unless`: asked with the lock held, True keeps nothing (what it came from was deleted for good:
    forget.py tombstones an exchange first, then takes what was learned from it out under this lock). Raises
    OSError."""
    old = [instead_of] if isinstance(instead_of, Fact) else instead_of or []
    fact = Fact(tidy(text, MAX_TOLD_CHARS if told else MAX_FACT_CHARS), f"{on or date.today():%Y-%m-%d}")
    # (by the day alone, a fact told in the morning was called left behind of the question it was read out to at noon)
    when = when or [now() if told and on is None else fact.on] * len(words or [])
    with _locked():
        if unless is not None and unless():
            return False
        _by_hand()
        facts, known = read(), links()
        # What they say to remember is known only if every word of it is: "the red incubator" isn't "the blue". And what
        # it learns by itself isn't when each of the two has a word of its own: the blue one was never written down.
        here = next((f for f in facts if f not in old and same(fact.text, f.text)
                     and (_all_in(fact.text, f.text) if told else not _another(fact.text, f.text))), None)
        if here is not None:
            if told and here.on:   # "I know that already" is a promise too: from now on no night replaces it
                # (and it is from this time as well: deleted, the fact stayed, and "nothing of it is left" was said)
                link = known.get(here.text, {})
                known[here.text] = {**link, **_from([link], words or [], when), "told": True}
                _save_links(known, facts)
            return False
        facts = [f for f in facts if f not in old] + [fact]
        # Too many: the oldest that it learned itself go, never what they said or wrote, however much that is: 450
        # lines of theirs, pasted in, lost the first 51 at the next "remember that ..." (2026-12-22). A list as long as
        # that leaves room for half as many of its own.
        its_own = [f for f in facts[:-1] if f.on and not known.get(f.text, {}).get("told")]
        room = max(MAX_FACTS - (len(facts) - len(its_own)), MAX_FACTS // 2)
        for gone in its_own[:max(0, len(its_own) - room)]:
            _logged(dropped=gone.line(), why=f"more than {MAX_FACTS}")
            facts.remove(gone)
        _write(facts)
        # a newer fact stands on the older one's words too
        known[fact.text] = {**_from([known.get(f.text, {}) for f in old], words or [], when), "told": told}
        _save_links(known, facts)
        _logged(added=fact.line(), **({"from": words, "when": [[t] for t in when]} if words else {}),
                **({"instead_of": " / ".join(f.line() for f in old)} if old else {}))
    return True


def _by_hand() -> None:
    """What they did to the file themselves since: a line they took out is forgotten, and isn't learned again; one
    they corrected is still the one they asked for. Called with the lock held."""
    facts, known = read(), links()
    here = {f.text for f in facts}
    gone = [t for t in known if t not in here]
    if not gone or not file().exists():
        return
    new = [f.text for f in facts if f.text not in known]
    state = _state()
    for text in gone:
        link = known.pop(text)
        if now := difflib.get_close_matches(text, new, n=1, cutoff=0.6):
            known[now[0]] = {**link, "told": True}   # in their own words now
            new.remove(now[0])
        else:
            state["forgotten"] = [*state["forgotten"], {"on": f"{date.today():%Y-%m-%d}", "text": text}][-200:]
            _logged(forgotten=f"- {text}", why="taken out of the file by hand")
    _save(state)
    _save_links(known, facts)


def nearest(about: str) -> Fact | None:
    """The fact that is nearest in meaning, when none has their words: to ask about, not to act on."""
    facts = read()
    near = meaning.likeness(about, [f.text for f in facts])
    best = max(range(len(facts)), key=near.__getitem__, default=None)
    return facts[best] if best is not None and near[best] >= meaning.BAR else None


def clear_day() -> None:
    """"Clear your memory": nothing said in the day before now is learned or found again, also when midnight has
    been since."""
    with _locked():
        state = _state()
        state["cleared"] = [*state["cleared"], datetime.now().isoformat(timespec="seconds")][-100:]
        _save(state)


def find(about: str) -> Fact | None:
    """The fact they mean by "forget that ...": all their words are in it (which.py), and in no other."""
    facts = read()
    fit = which.fitting(about, [f.text for f in facts])
    if len(fit) != 1:
        return None
    # Two words of theirs in it at least, or the whole of a short one ("I'm a postdoc"): on one word of a longer fact
    # ("forget about the PCR"), a fact was deleted for good without a word (the audit, 2026-12-19). Then it is asked
    # instead (session: "Do you mean ...? Say yes"), and the yes names all of it.
    asked = which.words(about)
    return max((f for f in facts if f.text == fit[0]), key=lambda f: f.on) \
        if len(asked) >= 2 or asked == which.words(fit[0]) else None


def find_loosely(about: str) -> Fact | None:
    """The fact with most of their words in it, however few: to ask about ("Do you mean...?"), never to act on. For
    when the meaning model can't say (nearest)."""
    asked = _stems(about)
    best = max(read(), key=lambda f: (len(asked & _stems(f.text)), f.on), default=None)
    return best if best is not None and asked & _stems(best.text) else None


def forget(about: str) -> Fact | None:
    """Take a fact out, for good: tonight's run doesn't learn it again from what was said today."""
    with _locked():
        _by_hand()
        fact = find(about)
        if fact is None:
            return None
        left = [f for f in read() if f != fact]
        _write(left)
        _save_links(links(), left)
        state = _state()
        state["forgotten"] = [*state["forgotten"], {"on": f"{date.today():%Y-%m-%d}", "text": fact.text}][-200:]
        _save(state)
        _logged(forgotten=fact.line())
    return fact


def forget_exactly(text: str, on: str = "") -> Fact | None:
    """forget(), for the fact with exactly these words (and that day, when given): the dashboard names the one it
    shows, where "forget that ..." has to find it. None when it isn't there (any more)."""
    with _locked():
        _by_hand()
        facts = read()
        fact = next((f for f in facts if f.text == text and (not on or f.on == on)), None)
        if fact is None:
            return None
        left = [f for f in facts if f != fact]
        _write(left)
        _save_links(links(), left)
        state = _state()
        state["forgotten"] = [*state["forgotten"], {"on": f"{date.today():%Y-%m-%d}", "text": fact.text}][-200:]
        _save(state)
        _logged(forgotten=fact.line(), why="taken out from the dashboard")
    return fact


def said_to_forget(fact: str, since: str = "") -> bool:
    """A fact they said to forget whose words were since deleted for good (forget.py keeps it as a keyed hash, so as
    not to keep the words): it is refused when it comes again, word for word."""
    gone = [f for f in _state()["forgotten"] if isinstance(f, dict) and f.get("on", "") >= since]
    hashed = {f["key"] for f in gone if isinstance(f.get("key"), str)}
    text = tidy(fact)
    as_before = text[:1] + text[1:].lstrip()   # "Iselect them": as it was kept, and forgotten, until 2026-12-22 (tidy)
    if as_before != text and any(same(as_before, f["text"]) for f in gone if isinstance(f.get("text"), str)):
        return True
    if not hashed:
        return False
    from . import forget
    key = forget._secret(create=False)
    return key is not None and any(forget._h(key, forget._norm(t)) in hashed for t in (text, as_before))


def relevant(question: str, loosely: bool = False) -> list[Fact]:
    """The few facts that bear on this question, and what is linked to them, oldest first. loosely: they asked
    what it remembers, so the nearest are worth a look even when they aren't very near."""
    facts = read()
    if not facts:
        return []
    words = [_stems(f.text) for f in facts]
    common = Counter(w for ws in words for w in ws)
    asked = _stems(question)
    scores = [sum(1 / common[w] for w in asked & ws) for ws in words]
    # One word that is in half of what it knows says nothing; a rare one, or two of them, do.
    good = [i for i, ws in enumerate(words) if scores[i] >= 0.3 or len(asked & ws) >= 2]
    top = max((scores[i] for i in good), default=0)
    near = meaning.likeness(question, [f.text for f in facts])
    bar = max(meaning.LOW_BAR if loosely else meaning.BAR, max(near) - CLOSE)
    worth = {i: near[i] + (SAME_WORDS * scores[i] / top if i in good else 0) for i in range(len(facts))
             if i in good and scores[i] >= top / 2 or near[i] >= bar}
    best = sorted(worth, key=lambda i: (-worth[i], -i))
    if len(best) < 2 and _ABOUT_THEM.search(question):
        best += [i for i in reversed(range(len(facts))) if i not in best][:ABOUT_THEM]
    else:
        best = best[:SHOWN]
        best += [facts.index(f) for f in linked([facts[i] for i in best], facts)[:LINKED]]
    picked, chars = [], 0
    for i in best[:ABOUT_THEM]:
        chars += len(facts[i].line())
        if chars > SHOWN_CHARS:
            break
        picked.append(i)
    return [facts[i] for i in sorted(picked)]


def linked(some: list[Fact], facts: list[Fact] | None = None) -> list[Fact]:
    """The other facts about the things these are about: those sharing the rarest thing first."""
    facts, all_of_them = read() if facts is None else facts, links()
    about = {f: {t.lower() for t in all_of_them.get(f.text, {}).get("about", [])} for f in facts}
    common = Counter(t for things in about.values() for t in things)
    wanted = set().union(*(about.get(f, set()) for f in some)) if some else set()
    # A thing that most of what it knows is about ("lettuce", for someone who only grows lettuce) links nothing.
    score = {f: sum(1 / common[t] for t in things & wanted if common[t] <= max(3, len(facts) / 4)) for f, things in about.items()}
    return sorted((f for f in facts if score[f] > 0 and f not in some), key=lambda f: -score[f])


def story(question: str, most: int = 12) -> str:
    """Everything it remembers that bears on a question and what that is linked to, in the order it was
    learned, each with its kind and the words it is from."""
    facts = read()
    some = relevant(question, loosely=True)
    chosen = (some + [f for f in linked(some, facts) if f not in some])[:most]
    all_of_them = links()
    out = []
    for f in sorted(chosen, key=facts.index):
        link = all_of_them.get(f.text, {})
        said = [w for w in link.get("from", []) if not same(w, f.text)][-2:]
        out.append(f.line() + (f" [{link['kind']}]" if link.get("kind") not in (None, "other") else "")
                   + (" They said: " + " / ".join(w[:160] for w in said) if said else ""))
    return "\n".join(out)


def keep_home(query: str, facts: list[Fact], said: str) -> str:
    """A web search without the words the model has only from memory: what they told Puck for good is
    as private as their notes, unless they say it again now (`said`)."""
    private = _stems(" ".join(f.text for f in facts)) - _stems(said)
    return " ".join(w for w in query.split() if not _stems(w) & private)


# ---- learning from a day ------------------------------------------------------------------------

PROMPT = """\
You keep the long-term memory of Puck, a voice assistant in one scientist's plant and molecular biology lab. You \
read what Puck's microphone heard in one conversation and write down the few things worth knowing weeks from \
now.

The lines are numbered. THEY is what was heard, PUCK is what Puck answered (only there so you can follow).
Careful:
- Much of it was not said to Puck: other people talking nearby, television, half sentences, words heard wrong. \
Ignore anything that doesn't clearly make sense.
- A question is not a fact. From questions you may only conclude what subject they are looking into.
- Puck's answers are often wrong and are never a source. Take nothing from them.

First list the lab subjects they came back to, each with the numbers of ALL the THEY lines about it. Then write \
the facts: one for each lab subject with two or more lines, naming the things they asked about, and one for \
anything they stated about their own work, even in passing ("the spin columns that I have" means they have \
spin columns).

A THEY line marked PUTTING PUCK RIGHT is the scientist correcting an answer. Write a fact from each of \
those, in their words, even when the subject came up only once and even if it reads like a passing \
remark: an answer they have corrected once will be wrong again tomorrow unless it is written down. If \
what they corrected is already remembered wrongly, say which fact it updates.

Worth keeping: what they work on, the organisms, plasmids, methods and equipment they use, results, choices and \
plans they state, how they want Puck to behave, and a lab subject they asked about several times that day.
Not worth keeping: one-off questions, general knowledge, news, weather, jokes, tests of Puck, questions about \
Puck itself or its files, health, and anything about other people.

Write each fact as one short plain sentence without a subject, such as "Grows lettuce in tissue culture." or \
"Was looking into tomato regeneration: explants and 2,4-D." Keep their spelling unless a word was clearly heard \
wrong. No numbers, unless THEY said them. Give the numbers of the THEY lines it comes from. If it updates or \
corrects something already remembered, give that one's number in "updates", else 0. At most five facts; nothing \
worth keeping: an empty list. Never write one that is remembered already."""

_LINES = {"type": "array", "items": {"type": "integer"}}
SCHEMA = {"type": "object", "required": ["subjects", "facts"], "properties": {
    "subjects": {"type": "array", "maxItems": 8, "items": {
        "type": "object", "required": ["subject", "lines"], "properties": {"subject": {"type": "string"}, "lines": _LINES}}},
    "facts": {"type": "array", "maxItems": 8, "items": {
    "type": "object", "required": ["fact", "lines", "updates"],
    "properties": {"fact": {"type": "string"}, "lines": _LINES,
                   "updates": {"type": "integer"}}}}}}
# What a day's commands did is not a fact about anyone, and these two are in the memory already.
_TALK = {"model", "search", "local", "lookup", "lookup_own", "think", "note", "dictate"}


_CLEARED = re.compile(r"\b(?:forget|clear|erase|wipe|reset|delete)\b", re.I)

# The scientist putting Puck right. Worth more than anything else said that day: it is the one thing
# they have told Puck it got wrong, and it will come back wrong tomorrow unless it is learned.
# "No worries", "no problem", "no thanks": agreeing, not correcting.
_JUST_NO = re.compile(r"^\s*no[,. ]+\s*(?:worries|problem|thanks|thank you|idea|rush|it'?s fine)\b", re.I)
_PUTTING_RIGHT = re.compile(
    r"^\s*(?:no|nope|wrong)\b[,. ]|"
    r"\b(?:that'?s (?:wrong|not right|incorrect|not what)|you(?:'?r?e| are| were)? (?:wrong|mistaken)|"
    r"that'?s not (?:it|right|what I)|i (?:said|meant)\b(?! that you)|"
    r"not \w+[,.]? (?:it'?s|it is|i said)|it'?s not \w+[,.]? it'?s|"
    r"actually,? (?:it'?s|it is|we|i|that'?s)|get that wrong|got that wrong)\b", re.I)


# How a correction reads in the memory file, so they can see where it came from and take it out.
PUT_RIGHT = "Put Puck right:"


# "No, how loud is my voice?" says no and states nothing: it is the question again. It was kept all
# the same, the minute it was said and for good, as "Put Puck right: No, how loud is my voice?"
# (2026-12-18), which is a fact about nothing. A no in front of a question is only a correction if
# something in the rest of it corrects ("No, I said tomato, didn't I?").
_LEADING_NO = re.compile(r"^\s*(?:no|nope|wrong)\b[,. ]+\s*", re.I)
_ASKED_AGAIN = re.compile(r"(?:how|what|what'?s|when|where|who|which|why|can|could|do|does|did|is|are|am|was|were|will|"
                          r"would|should)\b.*\?\s*$", re.I | re.S)


def putting_right(heard: str) -> bool:
    """Whether what they said corrects Puck. Their "no, I said tomato" is a fact; Puck's own answer is not,
    and neither is their own question asked a second time with a no in front of it."""
    if not heard or _JUST_NO.match(heard) or not _PUTTING_RIGHT.search(heard):
        return False
    rest = _LEADING_NO.sub("", heard, count=1)
    return rest == heard or not _ASKED_AGAIN.match(rest) or bool(_PUTTING_RIGHT.search(rest))


# "It's 72 degrees", "the plasmid is AB1234", "I said we use agarose". And not what is asked of someone.
_SAYS_WHAT_IS = re.compile(r"\b(?:is|are|was|were|should be|(?:it|that|they|those|these)['’](?:s|re)|use[sd]?|"
                           r"i (?:said|meant))\b", re.I)
_ASKS_FOR = re.compile(r"(?:please |now |just |then )*(?:tell|show|give|hand|pass|grab|fetch|remind|forget|put|get|set|"
                       r"look|search|find|ask|"
                       r"stop|go|let|make|take|play|read|say|open|close|turn|add|note|check|call|try|repeat|explain|"
                       r"compare|skip|leave|start|cancel|remember|wait|hold|bring|move|"
                       r"i (?:want|need|asked|was asking)|(?:i['’]d|i would) like|"
                       r"that['’]s (?:all|it|enough|fine|okay|good|great)\b)", re.I)
_OF_NO_SUBJECT = frozenset(w[:7] for w in """one ones other others first last next same good right wrong time times well
    okay yes yeah actually really said meant more here new old should instead anyway maybe sorry please""".split())
_NOT_THIS = re.compile(r"\bnot (?:the |an? |in |on |at |with )?([\w.-]+)")
_NO_UNIT = {"of", "and", "or", "to", "in", "at", "for", "x", "is"}
# "No, I already added 250 microliters.", "No, I spilled 250 microliters of it.": once, today, and nothing to keep
_ONLY_ONCE = re.compile(r"\b(?:already|just|left|spill\w*|thr[eo]w\w*|los[et]|dropp\w*|took|ran out|used up|only have|"
                        r"have only|borrow\w*)\b")
_WE_USE, _IN_USE = re.compile(r"\b(?:i|we) use\b"), re.compile(r"\bus(?:e[sd]?|ing)\b")
_TIME_WORDS = frozenset(w + s for w in "second minute hour day week month year".split() for s in ("", "s"))


def says_what_is_right(heard: str, asked: str, answer: str) -> bool:
    """Whether what puts Puck right is worth keeping the minute it's said: it says what is right, about something in
    the answer or the question before it. "No, Kim took the plates home" was said to somebody else, "No, I'm good for
    now" corrects nothing, and both were kept for good (an audit, 2026-12-22). What is put more loosely waits for the
    night, which reads what was said around it; not a plain "No, the tomatoes get ten micromolar TDZ", or Puck goes on
    with the wrong amount until then."""
    heard = " ".join(heard.split())
    if not putting_right(heard):
        return False
    said, before = normalize(_LEADING_NO.sub("", heard, count=1)).lower(), normalize(f"{asked}\n{answer}").lower()
    subjects = (_stems(before) | _units(before)) - _OF_NO_SUBJECT - _SCAFFOLD
    if any(_stems(m[1]) & subjects for m in _NOT_THIS.finditer(said)):
        return True   # "add 5, not 10"
    about = (_stems(said) | _units(said)) & subjects
    if _ASKS_FOR.match(said):
        return False
    if about and _SAYS_WHAT_IS.search(said) or _WE_USE.search(said) and _IN_USE.search(before):
        return True
    # An amount, or a number where there was one ("I moved it to rack 14"), of something that was spoken of: not how
    # long somebody will be, whatever took five minutes before, nor what they have done with it just now.
    return not _ONLY_ONCE.search(said) and any(w not in _TIME_WORDS and not w[0].isdigit() for w in about) and \
        bool(lab_quantities(said) or _beside_numbers(said) & _beside_numbers(before) & subjects)


def _units(text: str) -> set[str]:
    """The words that stand right behind its numbers: "72 degrees" can put "68 degrees" right."""
    return {m[1] for m in re.finditer(r"\d ?([a-z%°]+)", text)} - _NO_UNIT


def _beside_numbers(text: str) -> set[str]:
    """What its numbers are of: "72 degrees", "rack 12"."""
    return _units(text) | _stems(" ".join(re.findall(r"([a-z]+) \d", text)))


def worth_reading(day: list[dict]) -> list[dict]:
    """The exchanges to learn from: talk, not commands, and nothing from before they had Puck forget the
    day ("clear your memory"; a "fresh start" is only about the conversation). What they dictated has the numbers they put
    right afterwards."""
    day = _as_put_right(day)
    last = max((i for i, e in enumerate(day) if e.get("did") == "forget" and _CLEARED.search(e["heard"])), default=-1)
    return [e for e in day[last + 1:] if e.get("did") in _TALK and len(e["heard"].split()) >= 3 and not _cleared(e["at"])]


def _as_put_right(day: list[dict]) -> list[dict]:
    """"Fixed: 4.26 grams per liter, not 3.26." (entries.py): the record keeps what was said, and nothing may be learned
    from the number that was wrong. (A wrong strength went from a lab entry into the memory in one night, 2026-12-23.)"""
    from . import entrycheck
    out = list(day)
    for i, e in enumerate(day):
        for old, new in filter(None, map(entrycheck.what_was_fixed, e.get("said") or ())):
            for j in range(i - 1, -1, -1):
                if out[j].get("did") in ("dictate", "note") and (right := entrycheck.put_right_there_too(out[j]["heard"], old, new)):
                    out[j] = {**out[j], "heard": right}
                    break
    return out


def put_right(what: str, old, new, said: str) -> int:
    """An amount in a lab entry was wrong, and what was learned from that entry has it too: in how many facts it is put
    right. what: of what it is; old, new: entrycheck.Amount; said: Puck's sentence about it. Raises OSError."""
    from . import entrycheck
    names, n, known = which.words(what), 0, links()
    for fact in read() if names else []:
        if names <= which.words(fact.text) and (right := entrycheck.put_right_there_too(fact.text, old, new)):
            n += add(right, words=[said], instead_of=fact, told=bool(known.get(fact.text, {}).get("told")))
    return n


def _cleared(at: str) -> bool:
    """Said in the day before they had Puck forget it (the evening, cleared just after midnight)."""
    for when in _state()["cleared"]:
        try:
            if timedelta() <= datetime.fromisoformat(when) - datetime.fromisoformat(at) < timedelta(days=1):
                return True
        except (ValueError, TypeError):
            continue
    return False


def conversations(talk: list[dict]) -> list[list[dict]]:
    """Reading a day at a time, the model lost a quarter of an hour on the spin columns among 40 scraps."""
    out: list[list[dict]] = []
    for e in talk:
        at = datetime.fromisoformat(e["at"])
        if not out or len(out[-1]) >= CHUNK or (at - datetime.fromisoformat(out[-1][-1]["at"])).total_seconds() > QUIET_S:
            out.append([])
        out[-1].append(e)
    # A lone question is never kept (why_not), so the box needn't read it.
    return [c for c in out if len(c) > 1 or not c[0]["heard"].rstrip().endswith("?")]


def _ask_the_box(settings: Settings, talk: list[dict], known: list[Fact]) -> list[dict]:
    lines = []
    for i, e in enumerate(talk, 1):
        mark = " (PUTTING PUCK RIGHT)" if putting_right(e["heard"]) else ""
        lines.append(f"{i}. THEY{mark}: {e['heard'][:400]}")
        if said := " ".join(e.get("said") or []):
            lines.append(f"   PUCK: {said[:120]}")
    remembered = "\n".join(f"{i}. {f.text}" for i, f in enumerate(known, 1)) or "(nothing yet)"
    facts = box(settings, PROMPT, f"{lab.HEADING}\n{lab.read()}\n\nAlready remembered:\n{remembered}\n\n"
                                  f"Heard on {talk[0]['at'][:10]}:\n" + "\n".join(lines), SCHEMA)["facts"]
    return [f for f in facts if isinstance(f, dict) and isinstance(f.get("fact"), str)]


def box(settings: Settings, system: str, user: str, schema: dict, most: int = 1200, timeout_s: float = 300) -> dict:
    """The model's answer to one question, in the shape asked for: from the Tiiny box, or any model server that speaks
    Ollama's or OpenAI's way (PUCK_MODEL_API, modelapi.py). The nightly memory and the big read ask through here; on an
    OpenAI-style server they had asked Ollama's /api/chat, every night, and learned nothing (an audit, 2026-12-20)."""
    from . import modelapi
    swap.refuse()   # (waited for long enough, and still lent: another night)
    api = modelapi.API.of(getattr(settings, "model_api", "ollama"), settings.tiiny_url, settings.tiiny_model)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if api.kind == "ollama":   # what the Tiiny box has always been sent, byte for byte
        body = {"model": settings.tiiny_model, "stream": False, "think": False, "format": schema,
                "options": {"temperature": 0, "num_predict": most}, "messages": messages}
    else:
        body = api.body(messages, stream=False, most=most, temperature=0, schema=schema)
    req = urllib.request.Request(api.chat_url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r:
        answer = json.load(r)
    return json.loads(api.answer(answer))


_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_DIGIT = re.compile(r"\b(?:" + "|".join(_DIGITS) + r")\b", re.I)


def _names(text: str) -> list[str]:
    """What a fact can get wrong: names, abbreviations and numbers (not its first word)."""
    words = re.findall(r"[A-Za-z0-9][\w.,'%-]*", text)
    return [w.strip(".,'-").removesuffix("'s") for i, w in enumerate(words)
            if any(c.isdigit() for c in w) or (any(c.isupper() for c in w) and (i > 0 or w[1:] != w[1:].lower()))]


def lost(old: str, new: str) -> list[str]:
    """The names and numbers of a fact that a new one in its place has neither itself nor another of the kind for: BAP
    may stand where TDZ stood, but not "Waters the tomatoes" where "Selects the LucZ3 tomatoes on 25 mg/L spectinomycin" did."""
    def missing(of: str, there: str, numbers: bool) -> list[str]:
        whole = re.sub(r"[^a-z0-9]", "", there.lower())
        return [n for n in _names(of) if n not in _UNIT_SAID and bool(re.fullmatch(r"[\d.,]+%?", n)) == numbers
                and re.sub(r"[^a-z0-9]", "", n.lower()) not in whole]
    return [n for numbers in (False, True) for gone in [missing(old, new, numbers)]
            if len(gone) > len(missing(new, old, numbers)) for n in gone]


# A unit as a fact writes it, and the words it is said in: "mg/L" is said "milligrams per liter", and a true fact about
# selection plates "at 100 mg/L" was dropped because "L" wasn't in their words (the night of 2026-12-21).
# Whole words only, and each unit its own: a review found "um" (for uM) in "medium", and "M" taking "nanomolar" -- a
# fact a thousand times off, kept. (µ is read as u: "µM" is "uM", not "M".)
_UNIT_SAID = {
    "L": {"liter", "liters", "litre", "litres"},
    "mL": {"milliliter", "milliliters", "millilitre", "millilitres", "ml", "mls"},
    "uL": {"microliter", "microliters", "microlitre", "microlitres", "ul"},
    "M": {"molar"}, "mM": {"millimolar"}, "uM": {"micromolar"}, "nM": {"nanomolar"}, "pM": {"picomolar"},
    "C": {"celsius", "centigrade", "degree", "degrees"},
    "V": {"volt", "volts"}, "kV": {"kilovolt", "kilovolts"}, "W": {"watt", "watts"},
    "Da": {"dalton", "daltons"}, "kDa": {"kilodalton", "kilodaltons"},
    "Hz": {"hertz"}, "kHz": {"kilohertz"}, "Pa": {"pascal", "pascals"}, "kPa": {"kilopascal", "kilopascals"},
    "MPa": {"megapascal", "megapascals"}, "mA": {"milliamp", "milliamps", "milliampere", "milliamperes"},
}


_MICRO = str.maketrans({"\u00b5": "u", "\u03bc": "u"})


def _a_unit_they_said(name: str, words: set[str]) -> bool:
    forms = _UNIT_SAID.get(name)
    if forms is None or (name == "C" and "fahrenheit" in words):
        return False
    return bool(forms & words)


# What a fact is put together with rather than what it says ("Was looking into...", "Uses ... for ..."): these need not
# have been said by them. (Stems, as _stems makes them.)
_SCAFFOLD = frozenset(w[:7] for w in """use uses used using look looks looking looked into work works working worked study
    studies studying studied research researching interested interest plan plans planning planned need needs needed
    want wants wanted prefer prefers preferred like likes liked keep keeps kept make makes making made do does doing did
    done has have having had is are was were be being been get gets getting got usually often always sometimes currently
    now recently today daily user scientist they their them lab bench project projects experiment experiments thing
    things way ways also still just about with for from onto run runs running ran""".split())


def why_not(fact: str, lines: list[int], talk: list[dict]) -> str:
    """Why this proposal isn't kept; "" if it is."""
    those = [talk[i - 1] for i in lines if isinstance(i, int) and 1 <= i <= len(talk)]
    # (µM is uM, the unit, not M; on both sides: of what was typed with a real µ nothing was kept, "'uL' isn't in their words",
    # twice in the night of 2027-01-01.)
    theirs = [e["heard"].translate(_MICRO) for e in those]
    fact = fact.translate(_MICRO)
    if not theirs:
        return "no line it comes from"
    said = " ".join(theirs)
    said += " " + normalize(said) + " " + _DIGIT.sub(lambda m: str(_DIGITS.index(m[0].lower())), said)   # "two four D" is 2,4-D
    plain = set(re.findall(r"[a-z0-9]+(?:[.,]\d+)*", said.lower()))
    glued = set(re.findall(r"(?<=\d)[A-Za-z]+(?![A-Za-z0-9])", said))   # ("50uL", typed in one: with its capitals, for 5mM isn't 5 MM)
    numbers = numbers_in(said)
    for name in _names(fact):
        low = name.lower()
        if re.fullmatch(r"[\d.,]+%?", low):   # by value: 100 is not in "1100 psi", nor 2.5 in "25 liters"
            if numbers_in(low.rstrip("%")) - numbers:
                return f"{name!r} isn't in their words"
            continue
        if name in glued or _a_unit_they_said(name, plain | glued):
            continue
        near = difflib.get_close_matches(low, plain, n=1, cutoff=0.8) if not any(c.isdigit() for c in low) else []
        # As a word of its own, however it was spaced ("p CAMBIA 1301"): "Eva" is not in "evaluation".
        spelled = r"[^a-z0-9]*".join(re.sub(r"[^a-z0-9]", "", low))
        if not near and not re.search(rf"(?<![a-z0-9]){spelled}(?![a-z0-9])", said.lower()):
            return f"{name!r} isn't in their words"
    # Every number by value, spelled out or not, and no word of Puck's that they never said. Lowercase words and
    # spelled-out numbers passed the check above, and Puck's own answer became a fact about them: "Uses five
    # micromolar picloram for Petunia callus induction" -- which the next day let Puck say "5 micromolar"
    # plainly, its own guess now vouched for by their memory (the audit, 2026-12-19). A word of the fact's own
    # making ("moved", "gave") may stand: it is a word from Puck's answers that may not.
    if extra := sorted(numbers_in(normalize(fact)) - numbers):
        return f"{extra[0]:g} isn't in their words"
    about, heard = _stems(fact), _stems(said)
    puck = _stems(" ".join(line for e in talk for line in (e.get("said") or []) if isinstance(line, str)).translate(_MICRO))
    borrowed = [w for w in sorted((about & puck) - _SCAFFOLD)
                if w not in heard and not difflib.get_close_matches(w, heard, n=1, cutoff=0.8)]
    if borrowed:
        return f"{borrowed[0]!r} is Puck's word, not theirs"
    shared = {w for w in about if w in heard or difflib.get_close_matches(w, heard, n=1, cutoff=0.8)}
    if not shared or len(shared) * 3 < len(about):
        return "hardly any of it is in their words"
    # One question is not a subject they are looking into. A statement may stand alone.
    if len(set(theirs)) < 2 and theirs[0].rstrip().endswith("?"):
        return "one question only"
    # Every number is theirs, but is it said of the right thing? "Runs lysate with the short column at 1500 psi" was
    # kept out of a note that has 1100 for the short one and 1500 for the long one, and vouched for itself from then on.
    # By day such a sentence isn't spoken (an audit, 2026-12-22). Not by the words of a fact it replaces: there the old
    # number stands beside the very same words.
    if beside.says_it_of_the_wrong_thing(fact, "\n".join(e["heard"] for e in those if not e.get("old"))):
        return "one of its numbers belongs to something else in their words"
    return ""


def _state() -> dict:
    try:
        state = json.loads((STATE_DIR / "state.json").read_text(encoding="utf-8"))
        return {"learned": list(state["learned"]), "forgotten": list(state["forgotten"]), "look_back": state.get("look_back") is not False,
                "cleared": [c for c in state.get("cleared") or [] if isinstance(c, str)]}
    except (OSError, ValueError, KeyError, TypeError):
        return {"learned": [], "forgotten": [], "look_back": True, "cleared": []}


def _save(state: dict) -> None:
    record.write_private(STATE_DIR / "state.json", json.dumps(state, ensure_ascii=False))


def learn(day: date, settings: Settings, only_try: bool = False) -> list[str]:
    """Read a day's record and keep what is worth it. Returns the new facts."""
    if not only_try:
        with _locked():
            _by_hand()
    talk = worth_reading(record.read(day))
    gone = [f["text"] for f in _state()["forgotten"] if f.get("on", "") >= f"{day:%Y-%m-%d}" and f.get("text")]
    new: list[str] = []

    def deleted(part: list[dict]) -> list[dict]:
        """What of it was deleted for good (forget.py's tombstones) since the record was read."""
        from . import forget   # (it imports this module)
        return [e for e in part if forget.forgotten(day, e["heard"], datetime.fromisoformat(e["at"]),
                                                    str(e.get("turn") or ""))]
    for part in conversations(talk):
        # The model reads a part for minutes. An exchange deleted for good meanwhile -- from the dashboard, from a
        # computer -- had what was learned from it written down after the deletion (2026-12-21): its answer is
        # thrown away, unread and unlogged, and the rest asked again without it.
        for _ in range(3):
            known = read()[-100:]
            facts = _ask_the_box(settings, part, known)
            if not (gone_now := deleted(part)):
                break
            log.info("%s: %d of what the model read was deleted for good meanwhile: asked again without it",
                     day, len(gone_now))
            part, facts = [e for e in part if e not in gone_now], []
            if not part:
                break
        for p in facts:
            fact, lines = tidy(p["fact"]), p.get("lines") if isinstance(p.get("lines"), list) else []
            if why_not(fact, lines, part) and (bare := re.sub(r"\s*\([^()]*\)", "", fact)) != fact:
                fact = bare   # often only the explanation it put in brackets is its own
            why = why_not(fact, lines, part) or ("they said to forget it" if any(same(fact, g) for g in gone)
                                                 or said_to_forget(fact, f"{day:%Y-%m-%d}") else "")
            if why:
                log.info("%s: not kept (%s): %s", day, why, fact)
                continue
            n = p.get("updates")
            old = known[n - 1] if isinstance(n, int) and 1 <= n <= len(known) else None
            if old is not None and (not _stems(old.text) & _stems(fact) or lost(old.text, fact)):
                old = None   # about something else: both stay
            if old is not None and (not old.on or links().get(old.text, {}).get("told")):
                old = None   # what they wrote or said to remember is never replaced by what it made of a day
            said = [part[i - 1] for i in lines if isinstance(i, int) and 1 <= i <= len(part)]
            if only_try or add(fact, day, [e["heard"] for e in said], old, when=[e["at"] for e in said],
                               unless=lambda part=part: bool(deleted(part))):
                new.append(fact)
                log.info("%s: %s%s", day, fact, f"   (instead of: {old.text})" if old else "")
    return new


# ---- what each fact is about -----------------------------------------------------------------------

LINK_PROMPT = f"""\
These are short facts a lab assistant remembers about one scientist's work, numbered. For each, name the \
things it is about, so that facts about the same thing can be found together: organisms, chemicals, plasmids, \
genes, strains, methods, equipment, programs. Use the words of the fact, in the singular, one thing each \
("TDZ", not "TDZ and BAP"); where a thing is in the list of things already named, write it exactly as there. No \
general words such as "experiment", "lab", "protocol" or "requirement". At most six for a fact.

Then its kind: {", ".join(f'"{k}"' for k in KINDS)}. "tried": something they did or compared; "result": what came \
of it; "plan": what they mean to do; "has": what they own, grow or where it is; "prefers": how they like things \
done; "looking into": a subject they asked or read about."""
LINK_SCHEMA = {"type": "object", "required": ["facts"], "properties": {"facts": {"type": "array", "items": {
    "type": "object", "required": ["number", "things", "kind"], "properties": {
        "number": {"type": "integer"}, "things": {"type": "array", "maxItems": 6, "items": {"type": "string"}},
        "kind": {"type": "string", "enum": list(KINDS)}}}}}}
LINK_AT_ONCE = 25


def _one(thing: str) -> str:
    """To compare names of things by: "Shoots" is "shoot"."""
    low = re.sub(r"[^a-z0-9,. -]", "", thing.lower()).strip()
    return low[:-1] if len(low) > 3 and low.endswith("s") and not low.endswith(("ss", "us", "is")) else low


def link(settings: Settings, only_try: bool = False) -> dict[str, list[str]]:
    """Name the things each fact is about, for those that don't have them yet. Returns what it named."""
    named: dict[str, list[str]] = {}
    waiting = [f for f in read() if not links().get(f.text, {}).get("about")]
    for start in range(0, len(waiting), LINK_AT_ONCE):
        part, all_of_them = waiting[start:start + LINK_AT_ONCE], links()
        things = {_one(t): t for known in [*all_of_them.values()] for t in known.get("about", [])}
        answer = box(settings, LINK_PROMPT, "Things already named: " + (", ".join(things.values()) or "(none yet)") + "\n\n"
                     + "\n".join(f"{i}. {f.text}" for i, f in enumerate(part, 1)), LINK_SCHEMA, most=2000)
        here = read()
        for a in answer["facts"]:
            n = a.get("number")
            if not isinstance(n, int) or not 1 <= n <= len(part) or part[n - 1] not in here:   # (deleted meanwhile:
                continue                                                      # its words don't go into the log again)
            text = part[n - 1].text
            whole = re.sub(r"[^a-z0-9]", "", text.lower())
            # Only what the fact itself names: the model adds what it knows ("cytokinin" to TDZ).
            about = list(dict.fromkeys(things.setdefault(_one(t), t.strip()) for t in a.get("things", [])
                                       if isinstance(t, str) and _one(t) and re.sub(r"[^a-z0-9]", "", _one(t)) in whole))
            named[text] = about
            all_of_them[text] = {**all_of_them.get(text, {}), "about": about, "kind": a.get("kind") if a.get("kind") in KINDS else "other"}
            log.info("%s: about %s", text, ", ".join(about) or "nothing in particular")
        if not only_try:
            with _locked():   # what was added meanwhile stays
                now = links()
                for text in named:
                    if text in all_of_them:
                        now[text] = {**all_of_them[text],
                                     **{k: v for k, v in now.get(text, {}).items() if k in ("from", "when", "told")}}
                _save_links(now, read())
    return named


def _wait_for_quiet(give_up=None) -> None:
    """The box answers one at a time: a question asked while it reads a day would wait for that. Quiet: nobody has
    said anything for IDLE_S, and no conversation is open now (talking.py: one opened with a tap, nothing said yet).
    give_up(): the night's time for what waits is over (a cut-off, "stand down"): no more waiting for it."""
    from . import talking
    until = time.monotonic() + WAIT_S
    while time.monotonic() < until:
        if give_up is not None and give_up():
            return
        try:
            saved = json.loads((DATA_DIR / "conversations.json").read_text(encoding="utf-8"))
            last = max((float(c["at"]) for c in saved.values()), default=0.0)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            last = 0.0   # (no conversation kept: only an open one counts)
        if time.time() - last > IDLE_S and not talking.now():
            return
        time.sleep(60)


def main(argv: list[str] | None = None) -> int:
    from . import bigread, review   # (review reads the server's log)

    p = argparse.ArgumentParser(prog="python -m puck_server.memory", description="Write each day's record and learn from it.")
    p.add_argument("--date", help="only this day (YYYY-MM-DD), also if it was done before")
    p.add_argument("--since", help="every day since this one that isn't done yet (default: a week ago)")
    p.add_argument("--try", dest="only_try", action="store_true", help="say what would be learned; keep nothing")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    today, settings = date.today(), Settings.load()
    if args.date:
        days = [review.parse_day(args.date, today)]
    else:
        first = review.parse_day(args.since, today) if args.since else today - timedelta(days=CATCH_UP_DAYS)
        done = set(_state()["learned"])
        days = [d for i in range((today - first).days) if f"{(d := first + timedelta(days=i)):%Y-%m-%d}" not in done]
    failed, learned = False, False
    for day in days:
        try:
            turns = review.without_forgotten(review.assemble(review.read_journal(day), day), day)
            review.attach_audio(turns, review.AUDIO_DIR / f"{day:%Y-%m-%d}" / "index.tsv")
            if written := record.write(day, turns.turns):
                log.info("%s: %d exchanges -> %s", day, len(turns.turns), written)
            learned = learned or bool(worth_reading(record.read(day)))
            _wait_for_quiet()
            learn(day, settings, args.only_try)
        except (review.ReviewError, urllib.error.URLError, HTTPException, RuntimeError, OSError, ValueError, KeyError, TypeError) as e:
            log.error("%s: %s: %s", day, type(e).__name__, e)   # tried again tomorrow
            failed = True
            continue
        if not args.only_try and day < today:
            with _locked():
                state = _state()
                state["learned"] = sorted({*state["learned"], f"{day:%Y-%m-%d}"})[-400:]
                state["look_back"] = state["look_back"] or learned   # until it has been done
                _save(state)
    if args.date or args.only_try:
        return 1 if failed else 0
    # Then over everything at once, when a day brought something; and what each fact is about.
    if _state()["look_back"] and not failed:
        failed = _done("the big read", lambda: (_wait_for_quiet(), bigread.read(settings, today))) is False or failed
        if not failed:
            with _locked():
                state = _state()
                state["look_back"] = False
                _save(state)
    failed = _done("linking", lambda: link(settings)) is False or failed
    _done("finding by meaning", take_in_all)
    return 1 if failed else 0


def _done(what: str, work) -> bool:
    """One thing that goes wrong doesn't keep the rest from being done."""
    try:
        work()
        return True
    except (urllib.error.URLError, HTTPException, RuntimeError, OSError, ValueError, KeyError, TypeError) as e:
        log.error("%s: %s: %s", what, type(e).__name__, e)   # tried again tomorrow
        return False


def as_searched(e: dict) -> str:
    """An exchange as it is found by meaning."""
    return f"{e['heard'][:300]} {' '.join(e.get('said') or [])[:200]}".strip()


def past(days: int = 400) -> dict[str, list[dict]]:
    """The recorded talk of the last so many days, newest first, without what isn't worth finding again."""
    out, cleared = {}, len(_state()["cleared"])
    for path in sorted(record.RECORD_DIR.glob("*.jsonl"), reverse=True)[:days]:
        try:
            out[path.stem] = _talk_of(path.stem, path.stat().st_mtime_ns, str(path.parent), cleared)
        except (OSError, ValueError):
            continue
    return out


@functools.lru_cache(maxsize=500)
def _talk_of(day: str, _changed: int, root: str, _cleared: int = 0) -> list[dict]:
    return [e for e in worth_reading(record.read(date.fromisoformat(day), Path(root)))
            if e.get("did") not in ("lookup_own", "think")]   # (a search for something is not a mention of it)


def take_in_later(talk: list[dict] | None = None) -> None:
    """The same, behind the scenes: what was just said, or at the server's start everything there is."""
    if talk is None:
        talk = [e for day in past().values() for e in day]
        meaning.later([f.text for f in read()])
    meaning.later([as_searched(e) for e in talk])


def take_in_all() -> None:
    """Every fact and every recorded exchange, for finding by meaning; what is gone is thrown out."""
    from . import meant   # (its ways of asking are kept there too: thrown out every night, worked out every start)
    texts = [f.text for f in read()] + [as_searched(e) for talk in past().values() for e in talk] + meant._all_phrasings()
    t0 = time.monotonic()
    meaning.learn(texts)
    gone = meaning.tidy_up(texts)
    log.info("finding by meaning: %d texts in %.0f s, %d old ones gone", len(texts), time.monotonic() - t0, gone)


if __name__ == "__main__":
    # Puck's own log as well (privlog): what the night did, with the words in it, and the journal without them.
    privlog.setup(logging.Formatter("%(message)s"), stream="nightly")
    sys.exit(main())
