"""The cultures on the bench, taken from the lab entries they dictate (asked for on 2026-12-25).

Eleven days of entries are full of living things with a history -- a callus line put onto fresh medium three weeks
ago, a plate of seed sown in November, a flask moved on last Tuesday -- and until now not one of them was anything
Puck could be asked about. What it kept was a line a day in its memory, a sentence about the day's subject, so
"how is the mint callus doing?" could only be answered vaguely, and "what needs moving on?" not at all. Two things
in their own entries are the whole case for this file: in the middle of naming plates, a line saying they would have
to go back to a list of their own to know which species one of them was, which is a register asked for out loud; and
a plan to move the rest of a batch on in a week, an interval nothing was keeping.

So each culture they speak of becomes a thing with a name, what it is, what it sits on, the day it was last moved
on, and what they have said about it, in their own words, in order. Nothing here is a judgement: Puck does not
decide that a culture is doing well, it reads back what they said on the day they said it.

    ~/puck/notebook/cultures.md        the register itself, and the only copy of it

        ## mint callus
        - what: mint
        - on: MS with BAP
        - moved on: 2026-12-06
        - also called: the mint
        - 2026-12-23: two clean shoots at the base, no sign of browning

The file is theirs, as the to-do list and usual.md are: what they change or take out holds from the next question.
That is why it is markdown and not a database, and why it is the register rather than a copy of one.

**How a culture gets in, and what is never guessed.** The box's model reads an entry and *quotes* from it: what they
called the culture, what it is, what it is on, when it was moved, what they said about it. It works nothing out,
exactly as it works out no arithmetic for entrycheck.py. Then this file checks every quoted thing against the entry
and drops what does not stand there (`read`), reads the day by rule (`_day_gone_by`, never a day ahead of the
entry), and does its own counting. A culture Puck invented would be worse than one it missed, and this is the only
guard against it.

**Telling one plate from another is the hard part, and it is not always possible.** In one evening's entry three
plates of the same callus line were spoken of, told apart only by where they came in the telling: "another one of
the mint", "this plate is from the 29th". Puck does not guess which is which. A mention is matched to a culture by
which.py's rule -- every telling word of the mention has to be in the culture's names -- and the day, when they say
one. Where that fits more than one culture, the observation goes to none of them and Puck says so when asked
("you have three mint callus plates; which one?"). Honest beats tidy here: a note on the wrong plate is a lie about
an experiment.

What it answers: "how's the mint callus?", "what have I got in culture?", "what needs moving on?", "when did I last
move the mint on?" (commands.parse_culture, the handlers on session.Session).
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

from . import notebook, which
from .entrycheck import flat as _flat
from .entrycheck import quoted as _quoted
from .quickparse import trimmed

log = logging.getLogger(__name__)

FILE_NAME = "cultures.md"
HEADER = ["# Cultures",
          "",
          "What Puck has taken from your lab entries: one culture a heading, what it is, what it is on, the day it was",
          "last moved on, and what you have said about it. Change or take out anything here -- it is your register, and",
          "Puck reads it as it stands.",
          ""]
MOST_CULTURES = 300          # in the file: the ones last spoken of, and a line in the log for any dropped
MOST_ROWS = 20               # cultures taken out of one piece of one entry (entrycheck._rows keeps as many)
MOST_SEEN = 12               # observations kept of one culture: the newest
MOST_SAID_CHARS = 400        # of one observation
MOST_NAME_CHARS = 60
MOST_ALOUD = 6               # cultures read out at once
ALOUD_CHARS = 200            # ...and of one of their observations, read out in an answer (the file keeps all of it)
LONG_ENOUGH_AGO = 21         # days since it was moved on: "what needs moving on" says these first
_lock = threading.Lock()

_HEADING = re.compile(r"^##\s+(?P<name>.+?)\s*$")
_FIELD = re.compile(r"^\s*[-*]\s+(?P<key>what|on|moved on|also called)\s*:\s*(?P<value>.+?)\s*$", re.I)
_SEEN = re.compile(r"^\s*[-*]\s+(?P<day>\d{4}-\d\d-\d\d)\s*:\s*(?P<said>.+?)\s*$")


class Seen(NamedTuple):
    """One thing they said about a culture, on the day they said it."""
    day: str      # "2026-12-23"
    said: str     # their own words, as they stand in the entry

    def line(self) -> str:
        return f"- {self.day}: {self.said}"


@dataclass
class Culture:
    name: str                                     # what they first called it: the heading
    what: str = ""                                # the plant or material, where they say it
    medium: str = ""                              # what it is on now
    moved: str = ""                               # the day it was last moved on: "2026-12-06", or ""
    names: list[str] = field(default_factory=list)    # the other ways they have called it
    seen: list[Seen] = field(default_factory=list)    # oldest first
    extra: list[str] = field(default_factory=list)    # lines of their own under this heading, kept word for word

    @property
    def called(self) -> list[str]:
        return [self.name, *self.names]

    def words(self) -> frozenset[str]:
        """Every telling word of every name it goes by, and of what it is."""
        return frozenset().union(*(which.words(n) for n in [*self.called, self.what] if n))

    def last(self) -> Seen | None:
        return self.seen[-1] if self.seen else None

    def day_moved(self) -> date | None:
        try:
            return date.fromisoformat(self.moved) if self.moved else None
        except ValueError:
            return None

    def days_since(self, today: date) -> int | None:
        moved = self.day_moved()
        return (today - moved).days if moved is not None and moved <= today else None

    def latest(self) -> str:
        """The day it was last heard of at all, for what is kept when the file is full."""
        return max([self.moved, *(s.day for s in self.seen)])

    def block(self) -> list[str]:
        """Back as markdown. Every observation it holds, not only what Puck would keep of its own (MOST_SEEN is
        what Puck *adds* up to; theirs are not Puck's to drop), and their own lines after them."""
        lines = [f"## {self.name}"]
        for key, value in (("what", self.what), ("on", self.medium), ("moved on", self.moved),
                           ("also called", ", ".join(self.names))):
            if value:
                lines.append(f"- {key}: {value}")
        return [*lines, *(s.line() for s in self.seen), *self.extra, ""]


def writing():
    """The lock this module writes the culture register under, for whoever must keep a write of their own out of the way of
    one here: deleting for good does (forget.py), because both read the file and write it back whole."""
    return _lock


def path() -> Path:
    return notebook.NOTEBOOK_DIR / FILE_NAME


# ---- what an entry says ------------------------------------------------------------------------

CULTURES = (
    "A scientist dictated this lab entry. List the cultures they speak of -- a plate, a callus line, a flask, a pot, "
    "a lot of seed, anything growing that they look at or move on. For each, copied word for word from the entry, and "
    "\"\" for what they do not say:\n"
    "name: what they call it (\"the mint callus\", \"plate B2-4\").\n"
    "what: the plant or material it is.\n"
    "medium: what it is growing on or in now, if they say they put it there.\n"
    "moved: when they say it was last moved on, plated or sown (\"December 6th\", \"today\", \"three weeks ago\").\n"
    "said: what they say about how it is, copied from the entry, at most two sentences.\n"
    "Only cultures the entry speaks of. Never work anything out, never fill in what they do not say, and never put "
    "down a culture they do not mention. An empty list where there are none.")
CULTURES_SCHEMA = {"type": "object", "required": ["cultures"], "properties": {"cultures": {"type": "array", "items": {
    "type": "object", "required": ["name", "what", "medium", "moved", "said"],
    "properties": {"name": {"type": "string"}, "what": {"type": "string"}, "medium": {"type": "string"},
                   "moved": {"type": "string"}, "said": {"type": "string"}}}}}}
CULTURES_MOST = 600
CULTURES_LONGEST = 1800


def cultures_most(words: str) -> int:
    """How much the model may write about one entry. A long bench evening names a dozen cultures, and a fixed 600
    tokens cut the JSON off in the middle, which parses as nothing at all: the entry of a day that named about ten
    came back empty from the box's own model (2026-12-25). So it grows with the entry, and is still capped, because
    the box writes about 50 tokens a second and serves one request at a time."""
    return min(CULTURES_LONGEST, CULTURES_MOST + 2 * len(words.split()))

# A culture is spoken of at all: something growing, or something done to it. Without one of these the entry never
# goes to the box (an entry about drying a solvent, or about the week's ordering, has no cultures in it).
# Every word here is written with its plural, and the moving ones with whatever may follow: on the box's own model an
# entry about two dishes of a culture, where the rest were "moved onto fresh medium", matched not one of a first list
# that said "dish" and "moved on" (2026-12-25). "pot" keeps its own plural rather than \w*, which would take
# potassium.
_GROWING = re.compile(
    r"\b(?:call(?:us|i)|plantlets?|explants?|shoots?|roots?|seedlings?|embryos?|meristems?|plates?|plated|plating|"
    r"dish(?:es)?|flasks?|pots?|potted|jars?|tubs?|containers?|cultures?|cultured|subcultur\w*|sub-?cultur\w*|"
    r"transferr?\w*|replat\w*|re-?plat\w*|mov(?:e|es|ed|ing)\s+(?:on|over|into|onto|to)\w*|sown|sows?|seeded|"
    r"germinat\w*|inoculat\w*|contaminat\w*|contam\b|necroti\w*|friable|compact|proliferat\w*|divid\w*|division|"
    r"regenerat\w*|fungus|fungal|mould|mold)\b", re.I)


def spoken_of(text: str) -> bool:
    """Whether this entry speaks of anything growing: the gate on asking the box at all."""
    return bool(_GROWING.search(text))


IN_ONE_GO = 170          # words of an entry the box's model is asked about at once
MOST_PIECES = 6          # ...and the most pieces one entry is cut into
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def in_pieces(words: str, in_one_go: int = IN_ONE_GO) -> list[str]:
    """A long entry, cut at its sentences into pieces the model can hold. One piece for a short entry.

    A bench evening runs to six or seven hundred words and names a dozen cultures. Asked about the whole of one, the
    box's model returned an empty list, and of another five rows with no name in any of them -- both of them entries
    rich in cultures, and a longer answer allowance changed neither (measured on their own entries, 2026-12-25). Cut
    into pieces of a paragraph each it answers as it does for a short entry. The pieces cost a call each, in a job
    that runs behind a conversation and gives way to it, so the number of them is capped rather than the words.
    """
    said = [s for s in _SENTENCE.split(words.strip()) if s.strip()]
    if not said:
        return []
    if len(words.split()) <= in_one_go:
        return [words.strip()]
    pieces, now, count = [], [], 0
    for sentence in said:
        n = len(sentence.split())
        if now and count + n > in_one_go:
            pieces.append(" ".join(now))
            now, count = [], 0
        now.append(sentence)
        count += n
    if now:
        pieces.append(" ".join(now))
    if len(pieces) <= MOST_PIECES:
        return pieces
    # Too many: the longest entry is read from its start, a piece at a time, and the rest is left (the register is
    # not worth a minute of the box).
    return pieces[:MOST_PIECES]


_MONTH_NAMES = (r"january|february|march|april|may|june|july|august|september|october|november|december")
_A_DAY = re.compile(
    rf"(?P<month>{_MONTH_NAMES})\s+(?P<nth>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:[\s,]+(?P<year>20\d\d))?(?![\d-])"
    rf"|(?P<nth2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<month2>{_MONTH_NAMES})(?:[\s,]+(?P<year2>20\d\d))?(?!\d)"
    r"|(?P<iso>\d{4}-\d\d-\d\d)"
    # "100 days ago" read as "00 days ago", which is the day of the entry: the engine skipped the first digit
    # (2026-12-25). Hence the boundary, and the same one on a bare ordinal.
    # "a week last Tuesday" is the Tuesday before last, and was read as last Tuesday -- seven days out, and the number
    # "what needs moving on" is read off (2026-12-25). It has to be tried before the rule below, which would otherwise
    # take the "a week ago" of "a week ago last Tuesday" and leave the Tuesday standing.
    r"|(?<!\d)(?P<span_n>\d{1,2}|a|an|one|two|three|four|five)\s+(?P<span>day|week|month|fortnight)s?\s+"
    r"(?:ago\s+)?last\s+(?P<span_day>monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|(?<!\d)(?P<ago>\d{1,3}|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
    r"(?P<unit>day|week|month|fortnight)s?\s+ago"
    r"|(?:on\s+|last\s+)?(?P<weekday>monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    # "the 29th", with no month of its own -- but not the "6th" of "the 6th of December", which is the rule above's
    # and carries a month and perhaps a year with it (the bare rule matched first, being leftmost, 2026-12-25).
    rf"|(?:the\s+)(?<!\d)(?P<bare>\d{{1,2}})(?:st|nd|rd|th)(?!\d)(?!\s+(?:of\s+)?(?:{_MONTH_NAMES}))"
    r"|(?P<today>today|this morning|this afternoon|this evening|just now|yesterday)", re.I)
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_HOW_MANY = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_UNIT_DAYS = {"day": 1, "week": 7, "fortnight": 14, "month": 30}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _day_gone_by(said: str, on: date) -> str:
    """The day they name, as a day on or before the day of the entry: "December 6th" said at Christmas is this year's,
    said in January last year's. A day that would fall ahead of the entry is a year earlier; one more than five years
    back is not believed. "" where they name no day at all."""
    m = _A_DAY.search(str(said or ""))
    if m is None:
        return ""
    try:
        if m["iso"]:
            got = date.fromisoformat(m["iso"])
        elif m["today"]:
            got = on - timedelta(days=1) if m["today"].lower() == "yesterday" else on
        elif m["ago"]:
            said = m["ago"].lower()
            n = int(said) if said.isdigit() else _HOW_MANY[said]
            got = on - timedelta(days=n * _UNIT_DAYS[m["unit"].lower()])
        elif m["span_day"]:
            # "a week last Tuesday": a week back from last Tuesday, not from the day of the entry.
            back = (on.weekday() - _WEEKDAYS.index(m["span_day"].lower())) % 7
            said = m["span_n"].lower()
            n = int(said) if said.isdigit() else _HOW_MANY[said]
            got = on - timedelta(days=(back or 7) + n * _UNIT_DAYS[m["span"].lower()])
        elif m["weekday"]:
            # "last Tuesday", "on Tuesday": the most recent one before the entry's own day (a week back when the
            # entry is of that weekday, since a culture is not moved on and written up as last week's).
            back = (on.weekday() - _WEEKDAYS.index(m["weekday"].lower())) % 7
            got = on - timedelta(days=back or 7)
        elif m["bare"]:
            # "the 29th", with no month: the most recent such day on or before the entry's.
            nth = int(m["bare"])
            got = date(on.year, on.month, nth) if nth <= on.day else _end_of_last_month(on, nth)
        else:
            month = _MONTHS.index((m["month"] or m["month2"]).lower()) + 1
            nth = int(m["nth"] or m["nth2"])
            if year := (m["year"] or m["year2"]):
                got = date(int(year), month, nth)
            else:
                got = date(on.year if (month, nth) <= (on.month, on.day) else on.year - 1, month, nth)
    except (ValueError, KeyError, TypeError, OverflowError):
        return ""
    if got > on or (on - got).days > 5 * 366:
        return ""
    return got.isoformat()


def _end_of_last_month(on: date, nth: int) -> date:
    """The nth of the month before this one, where there is such a day."""
    first = on.replace(day=1)
    before = first - timedelta(days=1)
    return date(before.year, before.month, nth)


def _name_of(words: str, quoted: str) -> str:
    """What they call it, where they really call it that. "The" and a trailing full stop are not part of a name."""
    name = trimmed(" ".join(str(quoted or "").split())[:MOST_NAME_CHARS], " .,;:!?-\"'")
    name = re.sub(r"^(?:the|my|our|this|that|these|those|a|an)\s+", "", name, flags=re.I)
    if len(name) < 2 or not which.words(name):
        return ""
    return name if _quoted(words, name, MOST_NAME_CHARS) else ""


def _moved_on(was: str, now: str) -> str:
    """The day a culture was last moved on, given what the register has and what an entry says.

    Only forward. They say both in one breath -- "I moved the mint on today; it had been on MS with BAP since the 6th" --
    and a model quoting the second clause is faithful to the entry and wrong about the last move. Taken as it came,
    the register then said a plate had sat three weeks when it was moved on on Tuesday, and that is the number
    `due` and "what needs moving on" are read off (2026-12-25). A day that really does go back belongs to them to
    put in the file."""
    if not now:
        return was
    if was and now < was:
        log.info("an entry gave an earlier day than the register has for a culture: kept the later one")
        return was
    return now


def _with(seen: list[Seen], one: Seen) -> list[Seen]:
    """This observation among those a culture already has: one of a day that says the same thing, or that says it in
    fewer words, is replaced rather than put beside it.

    A look at an entry that was gone on with, or one after a restart, quotes the same sentence and some of what
    follows it; filed as another observation, "how's X?" then read back the shorter, older half of what they had
    said, since it reads back the last of them (2026-12-25)."""
    want = _flat(one.said)
    kept = [k for k in seen if not (k.day == one.day and (_flat(k.said) in want or want in _flat(k.said)))]
    return [*kept, one][-MOST_SEEN:]


def together(found: list[Culture], more: list[Culture]) -> list[Culture]:
    """What several pieces of one entry said, as one list: a culture named in two of them keeps the first name it was
    given and gains whatever the later piece says that the earlier did not."""
    out = [*found]
    where = {_flat(c.name): i for i, c in enumerate(out)}
    for c in more:
        i = where.get(_flat(c.name))
        if i is None:
            # Said more briefly the second time -- "plant D", of the "plant marked D" a sentence before -- it is
            # the same plate, where exactly one of those already found can be meant by it. Where several can, it is
            # left as its own: that is the case of several plates of one line, and guessing between them is the one
            # thing this file must not do.
            want = which.words(c.name)
            fits = [j for j, k in enumerate(out) if want and want <= k.words()]
            if len(fits) != 1:
                where[_flat(c.name)] = len(out)
                out.append(c)
                continue
            i = fits[0]
        was = out[i]
        # What it is, what it is on and when it was moved: the later word wins. They name a plate, guess at what it
        # is and correct themselves a sentence later ("...no, that one is the marjoram"), and the guess was what
        # stayed in the register (2026-12-25).
        was.what = c.what or was.what
        was.medium = c.medium or was.medium
        was.moved = _moved_on(was.moved, c.moved)
        for s in c.seen:
            was.seen = _with(was.seen, s)
    return out


def read(words: str, listed: dict | None, on: date) -> list[Culture]:
    """What this entry says about cultures (CULTURES_SCHEMA), with everything the model wrote and the entry does not
    say dropped, and the day read by rule. One culture a name: where it names one twice, the first stands."""
    rows = listed.get("cultures") if isinstance(listed, dict) else None
    out: dict[str, Culture] = {}
    for row in (rows if isinstance(rows, list) else [])[:MOST_ROWS]:
        if not isinstance(row, dict):
            continue
        name = _name_of(words, row.get("name"))
        if not name or _flat(name) in {_flat(n) for n in out}:
            continue
        # Two of their sentences, which is what the prompt asks for; a name or a medium may cross none.
        said = _quoted(words, row.get("said"), MOST_SAID_CHARS, sentences=2)
        out[name] = Culture(name=name,
                            what=_name_of(words, row.get("what")),
                            medium=_quoted(words, row.get("medium"), MOST_SAID_CHARS),
                            moved=_day_gone_by(str(row.get("moved") or ""), on),
                            seen=[Seen(on.isoformat(), said)] if said else [])
    return [*out.values()]


# ---- the register -----------------------------------------------------------------------------

def _parse(text: str) -> tuple[list[str], list[Culture]]:
    """The file as it stands: what comes before the first culture, and the cultures. Anything in it that is not one of
    Puck's own lines -- a note of their own, a heading of their own, an observation it would not have written -- is
    kept word for word and written back by `_write`, under the heading it stood under.

    It did not use to be: `_write` built the file afresh out of the fields it understands, so a line of theirs was
    gone at the next entry, and a recipe or a culture written in a plainer shape than Puck's went with it. The file is
    theirs, and its own header says to change it (2026-12-25)."""
    before: list[str] = []
    out: list[Culture] = []
    for line in text.splitlines():
        if (m := _HEADING.match(line)) is not None:
            name = trimmed(" ".join(m["name"].split())[:MOST_NAME_CHARS], " .,;:!?-\"'")
            out.append(Culture(name=name or " ".join(m["name"].split()) or "-"))
            continue
        if not out:
            before.append(line)
            continue
        if (f := _FIELD.match(line)) is not None:
            key, value = f["key"].lower(), " ".join(f["value"].split())
            if key == "what":
                out[-1].what = value[:MOST_NAME_CHARS]
            elif key == "on":
                out[-1].medium = value[:MOST_SAID_CHARS]
            elif key == "moved on":
                out[-1].moved = value[:10] if re.fullmatch(r"\d{4}-\d\d-\d\d", value[:10]) else ""
            else:
                out[-1].names = [n for n in (" ".join(p.split())[:MOST_NAME_CHARS] for p in value.split(",")) if n]
        elif (s := _SEEN.match(line)) is not None:
            out[-1].seen.append(Seen(s["day"], " ".join(s["said"].split())[:MOST_SAID_CHARS]))
        elif line.strip():
            out[-1].extra.append(line.rstrip())
    return before, out


def _read() -> tuple[list[str], list[Culture]]:
    try:
        text = path().read_text(encoding="utf-8-sig", errors=notebook.AS_SAVED)
    except OSError:
        return [], []
    try:
        return _parse(text)
    except (ValueError, TypeError) as e:   # (a file somebody has been editing: never worth an answer that fails)
        log.warning("couldn't read the culture register: %s", type(e).__name__)
        return [], []


def all() -> list[Culture]:  # noqa: A001 -- it reads as what it is where it is called (cultures.all())
    """Every culture in the register, as the file has them."""
    return [c for c in _read()[1] if c.name.strip() and c.name != "-"]


def _write(known: list[Culture], before: list[str] | None = None) -> None:
    """The whole register, newest first, atomically, with whatever stood before the first culture kept as it was."""
    kept = sorted(known, key=lambda c: c.latest(), reverse=True)[:MOST_CULTURES]
    if len(kept) < len(known):
        log.info("the culture register is full: %d of the longest untouched are no longer in it", len(known) - len(kept))
    lines = [*(before if before else HEADER)]
    for c in kept:
        lines += c.block()
    notebook.write_list(path(), lines)


def find(asked: str, known: list[Culture] | None = None, today: date | None = None) -> list[Culture]:
    """Which cultures they mean by these words: every telling word of theirs has to be in one of its names or in what
    it is, which.py's rule. More than one back means Puck cannot tell which they mean, and must ask.

    What is never done here is fall back to what a culture *is* when its name does not fit. "The mint" already finds
    "mint callus" by the rule above; what the fallback did instead was make every plate of one line the same plate,
    and in doing so it moved one plate's day onto another's record (found 2026-12-25 by the test below it)."""
    known = all() if known is None else known
    # The day they name is not one of the words to match -- "the basil plate from December 6th" would then fit no
    # culture at all -- it is how one of several is picked out.
    day = _day_gone_by(asked, today or date.today())
    want = which.words(_A_DAY.sub(" ", asked) if day else asked)
    if not want:
        return []
    fits = [c for c in known if want <= c.words()]
    if len(fits) > 1 and day:
        fits = [c for c in fits if c.moved == day] or fits
    if len(fits) > 1:
        # Two headings of one name (a hand-edit, or a deletion that took a name out of one) are not a question
        # anybody could answer: "Which one? borage callus; borage callus". The first stands, so that every later
        # mention of it is not thrown away (2026-12-25).
        seen: set[str] = set()
        fits = [c for c in fits if not (_flat(c.name) in seen or seen.add(_flat(c.name)))]
    return fits


def due(today: date, known: list[Culture] | None = None) -> list[Culture]:
    """What has sat longest since it was moved on, the longest first. Puck never decides that something is overdue:
    only they know the interval. It says how long it has been."""
    known = all() if known is None else known
    with_days = [(c.days_since(today), c) for c in known]
    return [c for days, c in sorted(((d, c) for d, c in with_days if d is not None), key=lambda x: -x[0])]


def note(found: list[Culture], on: date) -> list[Culture]:
    """What an entry said, into the register: a culture Puck has not heard of is added, one it knows gains what is new
    about it, and one whose name fits more than one culture is left alone (`find`), because the observation would
    have to be guessed onto a plate. Returns the cultures it could not tell apart, for the log."""
    if not found:
        return []
    unsure: list[Culture] = []
    with _lock:
        before, known = _read()
        known = [c for c in known if c.name.strip() and c.name != "-"]
        # What a mention may be matched against is the register as it stood BEFORE this entry. Matched against the
        # list as it grows, the same two mentions in the other order gave another answer: a bare "the sage callus",
        # listed after "the sage callus from the 6th" of the same entry, was pinned to that plate and nothing was
        # reported as unsure, because by then exactly one thing fitted (2026-12-25).
        was_known = [*known]
        for c in found:
            fits = find(c.name, was_known, on)
            if len(fits) > 1:
                unsure.append(c)
                continue
            if not fits:
                known.append(c)
                continue
            was = fits[0]
            if c.what:
                was.what = c.what
            if c.medium:
                was.medium = c.medium
            was.moved = _moved_on(was.moved, c.moved)
            if (name := _flat(c.name)) and name != _flat(was.name) and name not in {_flat(n) for n in was.names}:
                was.names = [*was.names, c.name][-8:]
            for s in c.seen:
                was.seen = _with(was.seen, s)
        try:
            _write(known, before)
        except OSError as e:
            log.error("couldn't write the culture register: %s", e)
    if unsure:
        log.info("%d culture(s) in an entry fitted more than one in the register: left for them to say which", len(unsure))
    return unsure


def forget(name: str) -> bool:
    """Take one out, by its own name exactly ("forget the mint callus" goes through `find` first)."""
    with _lock:
        before, known = _read()
        left = [c for c in known if _flat(c.name) != _flat(name)]
        if len(left) == len(known):
            return False
        try:
            _write(left, before)
        except OSError as e:
            log.error("couldn't write the culture register: %s", e)
            return False
        return True


# ---- said out loud ----------------------------------------------------------------------------

def how_long(days: int | None) -> str:
    """How long since it was moved on. In days for the first month, because that is the span a subculture interval is
    decided in and "3 weeks" hides the difference between 19 days and 27."""
    if days is None:
        return ""
    if days == 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days <= 28:
        return f"{days} days ago"
    return f"{round(days / 7)} weeks ago" if days < 70 else f"{round(days / 30.44)} months ago"


def on_the_day(day: str, today: date | None = None) -> str:
    """"on the 23rd", "yesterday": how Puck dates what they said."""
    today = today or date.today()
    try:
        was = date.fromisoformat(day)
    except ValueError:
        return ""
    if was == today:
        return "today"
    if was == today - timedelta(days=1):
        return "yesterday"
    return f"on the {was.day}{'th' if 11 <= was.day % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(was.day % 10, 'th')}" \
        if (today - was).days < 300 else f"on {was.day} {was.strftime('%B')}"


def aloud(c: Culture, today: date) -> str:
    """One culture, as Puck says it: what it is, what it is on and how long since it was moved on, then the last thing
    they said about it, in their words and dated. Never a word about how it is doing: that is theirs to say."""
    first = c.name if not c.what or which.words(c.what) <= which.words(c.name) else f"{c.name} ({c.what})"
    days = c.days_since(today)
    head = ", ".join(x for x in (first[0].upper() + first[1:],
                                 f"on {c.medium}" if c.medium else "",
                                 f"moved on {how_long(days)}" if days is not None else "") if x)
    said = ""
    if (last := c.last()) is not None and last.said:
        when = on_the_day(last.day, today)
        quote = _short_enough(last.said)
        said = f"{when[0].upper() + when[1:]} you said: {quote}" if when else f"You said: {quote}"
    return " ".join(x.rstrip(".") + "." for x in (head, said) if x)


def _short_enough(said: str) -> str:
    """What they said, cut to something that can be heard in an answer: the register keeps all of it, but a culture's
    standing is asked in passing at the bench, and four hundred characters of it is twenty seconds of talking."""
    if len(said) <= ALOUD_CHARS:
        return said
    cut = said[:ALOUD_CHARS]
    at = max(cut.rfind(". "), cut.rfind("; "), cut.rfind(", "))
    return (cut[:at] if at >= ALOUD_CHARS // 2 else cut.rsplit(" ", 1)[0]).rstrip(" .,;") + ", and there's more."


# ---- what they ask ----------------------------------------------------------------------------

_WHICH = r"(?P<which>[^?.!,;]{2,80}?)"
_DOING = r"(?:\s+(?:doing|looking|getting on|coming along|going|at|now|today|these days))?"
_END = r"\s*[?.!]*$"
# "How's the mint callus?", "How is the basil plate doing?" -- but only ever of something in the register, because
# that shape is how they ask after the weather, the Wi-Fi and the printers too.
_HOW_IS = re.compile(r"^(?:so\s+|and\s+)?how(?:'?s|\s+(?:is|are|was|were|about))\s+" + _WHICH + _DOING + _END, re.I)
_TELL_ME = re.compile(r"^(?:tell me|what do you (?:have|know)|what'?s|remind me)\s+(?:about|on|for)\s+" + _WHICH + _END, re.I)
# What it sits on, and when it was last moved on.
_WHAT_ON = re.compile(r"^what(?:'?s| is| was)\s+" + _WHICH + r"\s+(?:on|in|growing on|sitting on|sat on)" + _END, re.I)
_WHEN_MOVED = re.compile(
    r"^when\s+(?:did\s+i\s+(?:last\s+)?|was\s+|did\s+we\s+(?:last\s+)?)"
    r"(?:move|transfer|replate|re-?plate|subculture|sub-?culture|plate|pot|sow)\s+" + _WHICH +
    r"(?:\s+(?:on|over|out|up))?" + _END, re.I)
# The whole register, and what has sat longest.
_THE_LIST = re.compile(
    r"^(?:(?:what|which)\s+(?:cultures?|plates?|lines?)\s+(?:do\s+i\s+have|have\s+i\s+got|are\s+(?:there|going))|"
    r"(?:what|what'?s)\s+(?:have\s+i\s+got|do\s+i\s+have)\s+in\s+culture|"
    r"what(?:'?s| is)\s+(?:in\s+culture|growing|on\s+the\s+bench)|"
    r"(?:list|read(?: me)?|run through|go through)\s+(?:my|the|all my|all the)?\s*cultures)" + _END, re.I)
# What has sat longest. This one asks the register nothing, so it has to be a question in its own right: with both
# of its leading parts optional it came down to a single word, and answered "Transferred." and "Waiting." -- which
# are things said at the bench, to nobody (2026-12-25).
_WHAT_IS_DUE = re.compile(
    r"^(?:so\s+|and\s+)?what(?:'?s| is| has|\s+has)?\s+"
    r"(?:(?:needs?|wants?)\s+(?:to\s+be\s+)?"
    r"(?:moving|moved|transferring|transferred|replating|re-?plating|subculturing|sub-?culturing)(?:\s+on)?|"
    r"(?:is\s+)?due(?:\s+(?:to\s+be\s+moved|for\s+a\s+move|a\s+move))?|"
    r"(?:been\s+)?(?:sitting|sat|waiting)(?:\s+(?:the\s+)?longest)?)" + _END, re.I)

# Taking one out, by voice. It deletes what they said about a plate, so it is held to the same gate as the questions --
# it must name something really in the register -- and Puck asks before it goes (session._forget_from_register).
# "Forget that" and "delete that" are forget_last's, and are parsed before this.
_FORGET = re.compile(r"^(?:please\s+)?(?:forget|delete|remove|discard)\s+(?:about\s+)?" + _WHICH +
                     r"(?:\s+from\s+(?:my\s+|the\s+)?(?:register|cultures|list))?" + _END, re.I)
_TAKE_OFF = re.compile(r"^(?:please\s+)?take\s+(?P<which>[^?.!,;]{2,80}?)\s+(?:off|out)(?:\s+of)?"
                       r"\s+(?:my\s+|the\s+)?(?:register|cultures|list)" + _END, re.I)


def parse(text: str, known: list[Culture] | None = None) -> "object | None":
    """What they ask of the register. The shape is matched first and the file read only then, so that an ordinary
    question costs nothing; and a question of the "how's X" shape is a culture's only where X is one, because that is
    also how they ask after the weather and the printers."""
    from .commands import Command   # (commands imports this module through parse_culture)
    said = " ".join(str(text or "").split())
    if _THE_LIST.match(said):
        return Command("culture_list")
    if _WHAT_IS_DUE.match(said):
        return Command("culture_due")
    for pattern, kind in ((_WHAT_ON, "culture_ask"), (_WHEN_MOVED, "culture_moved"),
                          (_HOW_IS, "culture_ask"), (_TELL_ME, "culture_ask"),
                          (_FORGET, "culture_forget"), (_TAKE_OFF, "culture_forget")):
        m = pattern.match(said)
        if m is not None and (which_ := m["which"].strip()) and find(which_, known):
            return Command(kind, text=which_)
    return None


def capital(name: str) -> str:
    """A culture's name at the start of a spoken sentence. Puck read out "mint callus, moved on 21 days ago." with a
    small letter, on the watch's screen as well (live on the box, 2026-12-25)."""
    return name[0].upper() + name[1:] if name else name


def which_one(fits: list[Culture]) -> str:
    """More than one fits what they asked: Puck names them and asks, rather than picking."""
    names = [c.name for c in fits[:MOST_ALOUD]]
    more = f", and {len(fits) - len(names)} more" if len(fits) > len(names) else ""
    return f"You have {len(fits)} of those: {'; '.join(names)}{more}. Which one?"
