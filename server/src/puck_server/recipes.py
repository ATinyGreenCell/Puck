"""The media and solutions they make, kept as whole recipes (asked for on 2026-12-25).

They make the same few media over and over, from memory, and the entries show what that costs. One evening's entry
says of a plate poured the week before that it had come out too hard -- set with agar, at a gelling agent's weight,
where every batch of that medium before it had gelrite -- and that they could not think why. Nothing could have said
so at the time, because nothing knew what that medium is usually made of. A week earlier the same thing happened with
a strength, and only the weight written beside it gave it away.

usual.py already learns one value for one thing ("MS salts: 4.26 grams per liter"), and entrycheck.py already holds
an entry's amounts against each other. Neither of them knows a *recipe*: that this medium, by the name they give
it, is these components at these strengths, in this volume, at this pH, set with this and not that. That is what is
here, and it is what "the same as last time?" needs.

    ~/puck/notebook/recipes.md

        ## wash buffer
        - 2026-12-23, 1 liter
          - sodium citrate: 2.94 grams per liter
          - pH 5.6, with one molar sodium hydroxide
          - no agar, no sugar

One heading a medium, the batches under it, the newest first. The file is theirs to change, as the register of
cultures and the to-do list are.

**Where it comes from, and what is never guessed.** The box's model is asked once per entry that makes something,
and only quotes: the name they give the medium, its volume, its pH, what went in. Every quoted thing is held
against the entry by entrycheck.quoted and dropped where it does not stand there. The amounts themselves come from
the entry's own words (entrycheck.places), so a strength here was read out of what they said, never worked out.

**What it does not do.** It does not tell them a batch is wrong. Whether a number fits its weight is entrycheck's,
and whether it is their usual strength is usual.py's; both of those already ask. This only remembers, and answers
when asked -- except for one thing worth a word, which is a medium set with something other than what the last
batch of it was set with (`differs`), because that is the mistake above and it is silent otherwise.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import cultures, entrycheck, notebook, which
from .quickparse import trimmed

log = logging.getLogger(__name__)

FILE_NAME = "recipes.md"
HEADER = ["# Recipes",
          "",
          "The media and solutions Puck has taken from your lab entries: one heading a medium, its batches newest",
          "first. Change or take out anything here -- Puck reads it as it stands.",
          ""]
MOST_RECIPES = 200        # media kept in the file
MOST_BATCHES = 6          # of one medium: the newest
MOST_PARTS = 24           # in one batch
MOST_NAME_CHARS = 60
MOST_PART_CHARS = 120
MOST_ALOUD = 8            # components read out at once...
ALOUD_CHARS = 320         # ...and the most of them in one answer (the file keeps all of it)
NEAR_CHARS = 90           # how far apart what a thing is and how much of it went in may stand in the entry
_lock = threading.Lock()

_HEADING = re.compile(r"^##\s+(?P<name>.+?)\s*$")
_BATCH = re.compile(r"^\s*[-*]\s+(?P<day>\d{4}-\d\d-\d\d)(?:\s*,\s*(?P<volume>.+?))?\s*$")
_PART = re.compile(r"^\s{2,}[-*]\s+(?P<said>.+?)\s*$")

# What a gelling agent is, because swapping one for the other is the mistake this file exists for. Their own words
# for it are kept; this is only how two batches are told to disagree.
GELS = ("gelrite", "gelzan", "phytagel", "agargel", "agarose", "plant agar", "bacto agar", "agar")
_GEL = re.compile(r"\b(?:" + "|".join(g.replace(" ", r"\s+") for g in GELS) + r")\b", re.I)
# A gelling agent they say they did NOT use is not what the batch was set with: they say "not adding agar" as often
# as "no agar", and "set with agar instead of gelrite" names the one that was not used second. At most two words
# may stand between, and no comma, so that "no sugar, and agar at 8 grams per liter" is still set with agar.
_NOT_THIS = re.compile(r"\b(?:no|not|without|instead\s+of|rather\s+than|omitting|skipping|leaving\s+out|minus)\s+"
                       r"(?:\w+\s+){0,2}$", re.I)
# How much of it, said of something that was deliberately left out.
_NONE_OF_IT = re.compile(r"(?:none|no|nil|zero|0|not any|not added|none added|left out|omitted|n/?a|\-+)\.?", re.I)


@dataclass
class Batch:
    """One making of one medium."""
    day: str                                        # "2026-12-23"
    volume: str = ""                                # as they said it: "1 liter"
    parts: list[str] = field(default_factory=list)  # a line each, in their words: "MS salts: 4.26 grams per liter"

    def gel(self) -> str:
        """What it was set with, where it says: lowercase, for holding two batches against each other. One they say
        they did not use is not it (_NOT_THIS)."""
        for p in self.parts:
            for m in _GEL.finditer(p):
                if _NOT_THIS.search(p[:m.start()]) is None:
                    return " ".join(m.group(0).lower().split())
        return ""

    def block(self) -> list[str]:
        head = f"- {self.day}" + (f", {self.volume}" if self.volume else "")
        return [head, *(f"  - {p}" for p in self.parts)]


@dataclass
class Recipe:
    name: str
    batches: list[Batch] = field(default_factory=list)   # newest first
    extra: list[str] = field(default_factory=list)       # lines of their own under this heading, kept word for word

    def words(self) -> frozenset[str]:
        return which.words(self.name)

    def last(self) -> Batch | None:
        """The newest batch by its day. Not the first in the file: a file they had kept themselves, oldest first,
        made `differs` compare today's batch with one from six weeks before the real last one, and the one thing
        this module says unasked said the wrong gelling agent (2026-12-25)."""
        return max(self.batches, key=lambda b: b.day) if self.batches else None

    def block(self) -> list[str]:
        lines = [f"## {self.name}"]
        for b in self.batches:
            lines += b.block()
        return [*lines, *self.extra, ""]


def writing():
    """The lock this module writes the recipes under, for whoever must keep a write of their own out of the way of
    one here: deleting for good does (forget.py), because both read the file and write it back whole."""
    return _lock


def path() -> Path:
    return notebook.NOTEBOOK_DIR / FILE_NAME


# ---- what an entry made -----------------------------------------------------------------------

RECIPE = (
    "A scientist dictated this lab entry. If they made up a medium, a solution, a buffer or a stock in it, describe "
    "that one making, every field copied word for word from the entry and \"\" for what they do not say:\n"
    "name: what they call what they made (\"the wash buffer\", \"the rooting mix\", \"my kanamycin stock\").\n"
    "volume: the volume they made up to (\"1 liter\", \"500 mL\").\n"
    "ph: the pH they took it to, and what with (\"5.6 with one molar sodium hydroxide\").\n"
    "parts: each thing that went in. For each one: what it is (\"sodium citrate\", \"the antibiotic\", "
    "\"agar\") and how much of it (\"2.94 grams per liter\", \"100 milligrams per liter\", \"none\"), each copied "
    "from the entry on its own.\n"
    "Never work anything out and never fill in what they do not say. Empty name where they made nothing up.")
RECIPE_SCHEMA = {"type": "object", "required": ["name", "volume", "ph", "parts"], "properties": {
    "name": {"type": "string"}, "volume": {"type": "string"}, "ph": {"type": "string"},
    "parts": {"type": "array", "items": {"type": "object", "required": ["what", "how_much"], "properties": {
        "what": {"type": "string"}, "how_much": {"type": "string"}}}}}}
RECIPE_MOST = 500

# Something was made up: without one of these the entry never goes to the box for a recipe.
_MAKING = re.compile(
    r"\b(?:mak(?:e|ing)|made|mix(?:ed|ing)?|prepar\w*|pour\w*|dissolv\w*|weigh\w*|adjust\w*|autoclav\w*|"
    r"bring\w*\s+(?:it\s+)?up|brought\s+(?:it\s+)?up|made\s+up)\b", re.I)
_A_MEDIUM = re.compile(
    r"\b(?:medi(?:um|a|ums)|solutions?|buffers?|stocks?|plates?|agar|agarose|gelrite|gelzan|phytagel|broths?|mix|"
    r"mixes|salts|antibiotics?|hormones?|ph\b|p\.?h\.?)\b", re.I)


def making(text: str) -> bool:
    """Whether this entry makes something up at all: the gate on asking the box."""
    return bool(_MAKING.search(text) and _A_MEDIUM.search(text))


def _part(words: str, said: object) -> str:
    """One component, in their words, where those words stand in the entry."""
    return entrycheck.quoted(words, said, MOST_PART_CHARS)


def _a_part(words: str, row: object) -> str:
    """One component as the model gives it -- what it is, and how much -- each held against the entry on its own and
    then put together here.

    It used to ask for the whole line at once and keep only what stood in the entry word for word. On their own
    entries that threw most of a medium away: the model writes "the salts at four grams per liter" for an entry that
    says it is "adding four grams per liter" of them, which is faithful but not one run of their words. Asking for
    the two halves apart costs nothing and keeps them (2026-12-25)."""
    if not isinstance(row, dict):
        return ""
    what = _part(words, row.get("what"))
    if not what:
        return ""
    how_much = str(row.get("how_much") or "")
    # A thing they say they left out is written as "no agar", so that it reads as what it is and `gel` cannot take it
    # for what the batch was set with. Said as "none", it went in as "agar, none" and the next batch was told it
    # disagreed with one set with agar -- of an entry that says none of it went in at all (2026-12-25).
    if _NONE_OF_IT.fullmatch(how_much.strip()):
        return f"no {what}"
    how_much = _part(words, how_much)
    if not how_much or entrycheck.flat(how_much) in entrycheck.flat(what):
        return what
    if not _near_each_other(words, what, how_much):
        return what
    return f"{what} at {how_much}" if re.search(r"\d", how_much) else f"{what}, {how_much}"


def _near_each_other(words: str, what: str, how_much: str, within: int = NEAR_CHARS) -> bool:
    """Whether these two really stand together in the entry.

    Each half is held against the whole entry on its own, which is what keeps a faithful phrase the model composed.
    But two true halves make an untrue pair: an entry that weighs the salts at one strength, says a hormone went in
    unweighed, and then tops up a stock at another strength gave the register the stock's strength on the hormone
    (2026-12-25). Both are quotes; the pairing was the model's. So they have to come from one stretch of the entry."""
    for hay in entrycheck._haystacks(words):
        a, b = entrycheck.flat(what), entrycheck.flat(how_much)
        at = hay.find(a)
        while at >= 0:
            near = hay[max(0, at - within):at + len(a) + within]
            if b in near:
                return True
            at = hay.find(a, at + 1)
    return False


def read(words: str, listed: dict | None, on: date) -> tuple[str, Batch] | None:
    """The medium this entry made (RECIPE_SCHEMA), with everything the model wrote and the entry does not say
    dropped. None where it made nothing, or nothing of it stood up."""
    if not isinstance(listed, dict):
        return None
    name = trimmed(" ".join(str(listed.get("name") or "").split())[:MOST_NAME_CHARS], " .,;:!?-\"'")
    name = re.sub(r"^(?:the|my|our|this|that|a|an)\s+", "", name, flags=re.I)
    if not name or not which.words(name) or not entrycheck.quoted(words, name, MOST_NAME_CHARS):
        return None
    got = listed.get("parts")
    parts = [p for p in (_a_part(words, row) for row in (got if isinstance(got, list) else [])[:MOST_PARTS]) if p]
    if (ph := _part(words, listed.get("ph"))):
        parts.append(ph if re.match(r"(?i)\s*ph\b", ph) else f"pH {ph}")
    seen: set[str] = set()
    parts = [p for p in parts if not (entrycheck.flat(p) in seen or seen.add(entrycheck.flat(p)))]
    if not parts:
        return None
    return name, Batch(day=on.isoformat(), volume=_part(words, listed.get("volume")), parts=parts)


# ---- the file ---------------------------------------------------------------------------------

def _parse(text: str) -> tuple[list[str], list[Recipe]]:
    """The file as it stands: what comes before the first medium, and the media. A line that is none of Puck's own
    is kept word for word, and so is a medium they wrote in a plainer shape than Puck's -- one with no dated batch
    in it was dropped from the file altogether at the next entry, heading and all (2026-12-25)."""
    before: list[str] = []
    out: list[Recipe] = []
    for line in text.splitlines():
        if (m := _HEADING.match(line)) is not None:
            name = trimmed(" ".join(m["name"].split())[:MOST_NAME_CHARS], " .,;:!?-\"'")
            name = re.sub(r"^(?:the|my|our)\s+", "", name, flags=re.I)      # ("Your the rooting mix", read aloud)
            out.append(Recipe(name=name or " ".join(m["name"].split()) or "-"))
            continue
        if not out:
            before.append(line)
            continue
        if (p := _PART.match(line)) is not None and out[-1].batches:
            out[-1].batches[-1].parts.append(" ".join(p["said"].split())[:MOST_PART_CHARS])
        elif (b := _BATCH.match(line)) is not None:
            out[-1].batches.append(Batch(day=b["day"], volume=" ".join((b["volume"] or "").split())[:MOST_PART_CHARS]))
        elif line.strip():
            out[-1].extra.append(line.rstrip())
    return before, out


def _read() -> tuple[list[str], list[Recipe]]:
    try:
        text = path().read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED)
    except OSError:
        return [], []
    try:
        return _parse(text)
    except (ValueError, TypeError) as e:
        log.warning("couldn't read the recipes: %s", type(e).__name__)
        return [], []


def all() -> list[Recipe]:  # noqa: A001 -- it reads as what it is where it is called (recipes.all())
    return [r for r in _read()[1] if r.name.strip() and r.name != "-"]


def _write(known: list[Recipe], before: list[str] | None = None) -> None:
    last = {id(r): (r.last().day if r.last() is not None else "") for r in known}
    kept = sorted(known, key=lambda r: last[id(r)], reverse=True)[:MOST_RECIPES]
    if len(kept) < len(known):
        log.info("the recipes are full: %d of the oldest are no longer in the file", len(known) - len(kept))
    lines = [*(before if before else HEADER)]
    for r in kept:
        lines += r.block()
    notebook.write_list(path(), lines)


def find(asked: str, known: list[Recipe] | None = None) -> list[Recipe]:
    """Which medium they mean: every telling word of theirs has to be in its name (which.py's rule)."""
    known = all() if known is None else known
    want = which.words(asked)
    return [r for r in known if want <= r.words()] if want else []


def note(made: tuple[str, Batch] | None) -> str:
    """One batch into the file. Returns a word about it where the last batch of the same medium was set with
    something else ("the last rooting mix was set with gelrite"), and "" otherwise."""
    if made is None:
        return ""
    name, batch = made
    with _lock:
        before, known = _read()
        known = [r for r in known if r.name.strip() and r.name != "-"]
        fits = find(name, known)
        if len(fits) > 1:
            # cultures.note leaves an ambiguous name alone; this one used to add another heading of the same name,
            # which then fitted too, so the register split further at every batch and `differs` -- the one thing it
            # ever volunteers -- was never said again for that medium (2026-12-25).
            log.info("a medium in an entry fitted more than one in the recipes: left for them to say which")
            return ""
        was = fits[0] if fits else None
        word = differs(was.last() if was is not None else None, batch, was.name if was is not None else name)
        if was is None:
            known.append(Recipe(name=name, batches=[batch]))
        else:
            # Two pours in an afternoon are two batches: keyed on the day alone, the second deleted the first.
            kept = [b for b in was.batches if (b.day, b.volume, b.parts) != (batch.day, batch.volume, batch.parts)]
            was.batches = sorted([batch, *kept], key=lambda b: b.day, reverse=True)[:MOST_BATCHES]
        try:
            _write(known, before)
        except OSError as e:
            log.error("couldn't write the recipes: %s", e)
            return ""
    return word


def differs(before: Batch | None, now: Batch, name: str) -> str:
    """What is worth a word about this batch against the last of the same medium: only that it was set with something
    else. Strengths are left to usual.py and entrycheck.py, which already ask about them; two words about one batch
    would be one too many."""
    if before is None:
        return ""
    was, is_now = before.gel(), now.gel()
    if was and is_now and was != is_now:
        return f"you set the {name} with {was}, {cultures.on_the_day(before.day)}."
    return ""


def forget(name: str) -> bool:
    with _lock:
        before, known = _read()
        left = [r for r in known if entrycheck.flat(r.name) != entrycheck.flat(name)]
        if len(left) == len(known):
            return False
        try:
            _write(left, before)
        except OSError as e:
            log.error("couldn't write the recipes: %s", e)
            return False
        return True


# ---- said out loud ----------------------------------------------------------------------------

# ---- what they ask ----------------------------------------------------------------------------

_WHICH = r"(?P<which>[^?.!,;]{2,80}?)"
_END = r"\s*[?.!]*$"
_A_RECIPE = r"(?:recipe|make-?up|composition|formula|ingredients)"
# "What's in my wash buffer?", "What's my rooting mix?", "How do I make the rooting mix?", "What did I put in it?"
_WHAT_IS_IN = re.compile(r"^what(?:'?s| is| was| goes)\s+(?:in|into)\s+(?:my|the|that|this|our)?\s*" + _WHICH + _END, re.I)
_WHAT_IS = re.compile(r"^what(?:'?s| is| was)\s+(?:my|the|our)\s+" + _WHICH + _END, re.I)
_HOW_MADE = re.compile(r"^how\s+(?:do|did|should)\s+(?:i|we|you)\s+(?:make|mix|prepare|make\s+up|do)\s+"
                       r"(?:my|the|that|this|our|a|an)?\s*" + _WHICH + _END, re.I)
_WHAT_PUT_IN = re.compile(r"^what\s+(?:did|do)\s+(?:i|we)\s+(?:put|use)\s+in(?:to)?\s+(?:my|the|that|this|our)?\s*"
                          + _WHICH + _END, re.I)
_THE_RECIPE = re.compile(r"^(?:(?:what(?:'?s| is| was)|read me|tell me|give me|remind me of)\s+)?"
                         r"(?:my|the|our)?\s*" + _A_RECIPE + r"\s+for\s+(?:my|the|that|this|our|a|an)?\s*" + _WHICH + _END, re.I)
_LAST_TIME = re.compile(r"^(?:what|how)\s+(?:did\s+i\s+make|was)\s+(?:my|the|our)?\s*" + _WHICH +
                        r"\s+(?:last\s+time|before|the\s+last\s+time)" + _END, re.I)
_THE_LIST = re.compile(r"^(?:(?:what|which)\s+(?:media|mediums?|recipes?|solutions?)\s+(?:do\s+i\s+have|have\s+i\s+"
                       r"(?:got|made)|are\s+there)|(?:list|read(?: me)?|run through|go through)\s+(?:my|the|all my|"
                       r"all the)?\s*(?:media|recipes?))" + _END, re.I)

# Taking one out, by voice: the same shape and the same gate as cultures._FORGET, and the same asking before it goes.
_FORGET = re.compile(r"^(?:please\s+)?(?:forget|delete|remove|discard)\s+(?:about\s+)?" + _WHICH +
                     r"(?:\s+from\s+(?:my\s+|the\s+)?(?:register|recipes|media|list))?" + _END, re.I)
_TAKE_OFF = re.compile(r"^(?:please\s+)?take\s+(?P<which>[^?.!,;]{2,80}?)\s+(?:off|out)(?:\s+of)?"
                       r"\s+(?:my\s+|the\s+)?(?:register|recipes|media|list)" + _END, re.I)


def parse(text: str, known: list[Recipe] | None = None) -> "object | None":
    """What they ask of the recipes. As in cultures.py, the shape is matched before the file is read, and a question
    of a shape that other things are asked in is a recipe's only where the medium is one Puck has written down."""
    from .commands import Command   # (commands imports this module through parse_recipe)
    said = " ".join(str(text or "").split())
    if _THE_LIST.match(said):
        return Command("recipe_list")
    for pattern, kind in ((_THE_RECIPE, "recipe_ask"), (_WHAT_IS_IN, "recipe_ask"), (_WHAT_PUT_IN, "recipe_ask"),
                          (_HOW_MADE, "recipe_ask"), (_LAST_TIME, "recipe_ask"), (_WHAT_IS, "recipe_ask"),
                          (_FORGET, "recipe_forget"), (_TAKE_OFF, "recipe_forget")):
        m = pattern.match(said)
        if m is not None and (which_ := m["which"].strip()) and find(which_, known):
            return Command(kind, text=which_)
    return None


def aloud(r: Recipe) -> str:
    """One medium as Puck reads it back: the last batch, in their words, in as much as can be heard in an answer.

    Eight components of a hundred and twenty characters each is over a minute of talking, and the day was read out
    as "two thousand and twenty six dash twelve dash twenty five" (2026-12-25)."""
    b = r.last()
    if b is None:
        return f"I have nothing written down for {r.name}."
    parts, chars = [], 0
    for one in b.parts[:MOST_ALOUD]:
        if parts and chars + len(one) > ALOUD_CHARS:
            break
        parts.append(one)
        chars += len(one)
    more = f", and {len(b.parts) - len(parts)} more" if len(b.parts) > len(parts) else ""
    made = f"{r.name}, {b.volume}" if b.volume else r.name
    return f"Your {made}, made {cultures.on_the_day(b.day)}: " + "; ".join(parts) + more + "."
