"""A lab entry while it is being dictated ("start a lab entry" ... "end entry"), and one that was cut off.

Every word of it counts, so nothing said may have to wait for anything here. The session cuts the sound into pieces
where they pause (audio.Endpointer) and puts them in line; they are written down one after the other while they talk
on. Until 2026-12-17 a piece was treated like a question: the microphone was ignored while it was being transcribed,
and the first real entry lost six seconds of speech that way, in three places, and nothing said so.

A call, the crown, a lost connection: the entry is in the notebook at once, as far as it got, and `Left` remembers
which one it was, so that they can go on with it.
"""

import itertools
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from . import notebook, quickparse
from .config import DATA_DIR

log = logging.getLogger(__name__)

RATE = 16000
SEAM_S = 7.0        # this much from either side of a seam is heard again, together
GO_ON_WITHIN_S = 3 * 3600.0   # an entry cut off longer ago isn't brought up again
LAST_WORDS = 12     # of a cut-off entry: enough to know where they were
STATE_FILE = DATA_DIR / "lab-entry.json"          # the one that was cut off
DRAFT_FILE = DATA_DIR / "lab-entry-draft.json"    # the one being dictated, should the server go down

_ENDS = re.compile(r"[.?!][\"')\]]*$")
# Never a name, so no capital in the middle of a sentence. For when a seam can't be heard.
_SMALL = frozenset("a an the and but or so then if as at by for from in into of on onto off out over to up with without "
                   "it its they them their we our you your he she his her this that these those there here is are was "
                   "were be been being has have had do does did will would can could should may might not no very just "
                   "also because which who when where while until after before about around some any all both each more "
                   "most other than too".split())


# A number, or what is left of one at the end of a piece ("two", "one hundred and") or at the beginning of the next
# ("Point five grams", "And twenty volts").
_FIGURE = rf"(?:\d(?:[\d.,:]*\d)?%?|(?:{quickparse._NUM_WORD})(?:-(?:{quickparse._NUM_WORD}))?)"
_ONE_NUMBER = rf"(?:a\s(?=hundred|thousand))?{_FIGURE}" \
              rf"(?:(?:(?:(?<=hundred)|(?<=thousand)|(?<=00))\sand)?\s{_FIGURE})*(?:\spoint(?:\s{_FIGURE})+)?"
_NUMBER_LAST = re.compile(rf"(?<!\S)({_ONE_NUMBER}(?:\s(?:and|point))?)[.,;:?!]*$", re.I)
_NUMBER_FIRST = re.compile(rf"((?:and\s)?{_ONE_NUMBER}|point(?:\s{_FIGURE})+)([.,;:?!]*)(?!\S)", re.I)
_NUMBER_IN = re.compile(rf"(?<!\S)(?:{_ONE_NUMBER}|point(?:\s{_FIGURE})+)(?=[.,;:?!]*(?:\s|$))", re.I)


def _plain(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def unfinished(text: str) -> bool:
    """It stops in the middle of a sentence: "So today we're going to focus on"."""
    return bool(text) and not _ENDS.search(text.rstrip())


def _halves(first: str, second: str, whole: str) -> bool:
    """Are these the two parts of that one number: "two" and "point five" of 2.5, "one hundred" and "and twenty" of
    120?"""
    def read(said: str) -> str:
        return quickparse.normalize(said.lower()).rstrip("%")
    one, a, b = read(whole), read(re.sub(r"(?i) (?:and|point)$", "", first)), read(re.sub(r"(?i)^and ", "", second))
    if read(f"{first} {second}") == one:
        return True
    if one in (a, b):   # (cut within the "point": all of it, and an end of it again: "2.5." "5 grams")
        return a.partition(".")[2] == b or b.startswith(f"{a}.")
    if not a.isdigit():
        return False
    if second.lower().startswith("point"):   # ("2" "point five")
        return one == a + b.removeprefix("0")
    return b.isdigit() and (one in (f"{a}.{b}", f"{a}:{b}")     # ("2" "5" with the point lost in the breath; "10" "30")
                            or one == a + b and (len(a), len(b)) == (1, 2)       # ("one" "fifty")
                            or one == str(int(a) + int(b)) and len(b) <= len(a) - len(a.rstrip("0")))   # ("100" "20")


def _number_across(a: list[str], b: list[str], heard: str) -> tuple[list[str], list[str]] | None:
    """A number with a breath in it: "We added two." "Point five grams of agar." Where the seam has one number between
    the same words, and the pieces have its two parts, that is it. Else only the full stop between them goes."""
    last, first = _NUMBER_LAST.search(" ".join(a[-8:])), _NUMBER_FIRST.match(" ".join(b[:8]))
    if last is None or first is None:
        return None
    ahead, behind = a[:-len(last[1].split())], b[len(first[0].split()):]
    for one in _NUMBER_IN.finditer(heard):
        same = [sum(1 for _ in itertools.takewhile(lambda xy: _plain(xy[0]) == _plain(xy[1]) != "", zip(*sides)))
                for sides in ((ahead[:-4:-1], heard[:one.start()].split()[::-1]),
                              (behind[:3], heard[one.end():].lstrip(".,;:?!").split()))]
        if all(n or not there for n, there in zip(same, (ahead, behind))) and \
                sum(same) >= min(2, len(ahead) + len(behind)):
            if _halves(last[1], first[1], one[0]):
                return ahead, [one[0] + first[2], *behind]
            break
    else:
        if not first[1].lower().startswith("point"):   # (no sentence begins with "Point five")
            return None
    return [*a[:-1], re.sub(r"[.,;:?!]+$", "", a[-1])], [b[0].lower(), *b[1:]]


def join(before: str, after: str, heard: str = "") -> str:
    """Two pieces as one text. A recognizer begins every piece with a capital and mostly ends it with a full stop,
    wherever it was cut: "focus on" + "Plating some". `heard` is the sound around the seam, heard in one go: how it
    writes the place where they meet is taken over -- the mark between them and that capital, never a word or a
    number, but for one number that was cut in two (_number_across)."""
    a, b, whole = before.split(), after.split(), heard.split()
    if not a or not b:
        return before.strip() or after.strip()
    left, right = [_plain(w) for w in a[-3:]], [_plain(w) for w in b[:3]]
    best, at = 0, 0
    for i in range(1, len(whole)):
        if _plain(whole[i - 1]) == left[-1] and _plain(whole[i]) == right[0] and left[-1] and right[0]:
            around = sum(x == y for x, y in zip([_plain(w) for w in whole[max(0, i - 3):i]][::-1], left[::-1])) + \
                sum(x == y for x, y in zip([_plain(w) for w in whole[i:i + 3]], right))
            if around > best:
                best, at = around, i
    if best >= min(4, len(left) + len(right)):
        mark = re.search(r"[.,;:?!]*$", whole[at - 1])[0]
        a[-1] = re.sub(r"[.,;:?!]+$", "", a[-1]) + mark
        if b[0][:1].isalpha() and whole[at][:1].isalpha() and b[0][1:] == b[0][1:].lower():
            b[0] = (b[0][0].upper() if whole[at][0].isupper() else b[0][0].lower()) + b[0][1:]
    elif (number := _number_across(a, b, heard)) is not None:
        a, b = number
    elif unfinished(before) and _plain(b[0]) in _SMALL and not re.match(r"I\b", b[0]):
        b[0] = b[0][0].lower() + b[0][1:]
    return " ".join(a + b)


def _edge(audio: np.ndarray, last: bool) -> np.ndarray:
    """About SEAM_S from the end (or the beginning) of a piece, from a soft moment and not from within a word."""
    n, win = int(SEAM_S * RATE), RATE // 20
    if len(audio) <= n * 4 // 3:
        return audio
    lo = len(audio) - n * 4 // 3 if last else n * 2 // 3
    spots = audio[lo:lo + n * 2 // 3]
    k = len(spots) // win
    at = lo + win * int(np.argmin(np.square(spots[:k * win].reshape(k, win)).mean(axis=1))) + win // 2
    return audio[at:] if last else audio[:at]


class Dictation:
    """One entry: what is written down, and the sound still waiting to be."""

    def __init__(self, hear: Callable[[np.ndarray], Awaitable[str]], first: str = "", after: "Left | None" = None,
                 goes_on: bool = False) -> None:
        """`first`: said in one breath with "start a lab entry". `after`: the entry it goes on from; with `goes_on`
        it goes on from one, even if that isn't known yet."""
        self._hear = hear
        self.text = first
        self.after, self.goes_on = after, goes_on
        self.parts = 1 if first else 0
        self.waiting: deque[np.ndarray] = deque()
        self.over = False     # they have said (or tapped) that it is: nothing more belongs to it
        self.orders: list = []      # a timer asked for just before they tapped: still to be set
        self._last: np.ndarray | None = None   # the sound of the piece before, for the seam

    @property
    def unfinished(self) -> bool:
        return unfinished(self.text)

    async def add(self, text: str, audio: np.ndarray) -> None:
        """One more piece, written down: at once, and once more when the seam has been heard."""
        before, last = self.text, self._last
        self.text, self._last = join(before, text), audio
        written = self.text
        self.parts += 1
        if before and last is not None:
            try:
                seam = await self._hear(np.concatenate([_edge(last, True), _edge(audio, False)]))
            except Exception as e:   # (not worth a word of the entry)
                log.warning("couldn't hear the seam in the lab entry: %s", e)
                return
            if self.text == written:   # (else it took too long, and what was late is noted behind this)
                self.text = join(before, text, seam)

    def gap(self, seconds: float, recording: str) -> None:
        """Said, and not written down: the entry says so, and where the recording is."""
        self.text = f"{self.text} [{seconds:.0f} s here could not be written down: {recording}]".strip()
        self._last = None


# ---- cut off, and picked up again ------------------------------------------------------------------

def _write(path: Path, what: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            json.dump(what, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        log.warning("couldn't write %s: %s", path.name, e)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        log.warning("couldn't remove %s: %s", path.name, e)


@dataclass
class Left:
    """The entry they were in the middle of when a call came, they left, or the connection went."""
    text: str
    at: float                  # time.time()
    file: str                  # the day's file it is in...
    heading: str               # ...and its heading there
    asked: bool = False        # "Shall we pick up where we left off?" has been said: once is enough

    def keep(self) -> None:
        _write(STATE_FILE, asdict(self))

    @property
    def last_words(self) -> str:
        """The end of what there is, from the beginning of a sentence if that isn't far."""
        words = self.text.split()[-LAST_WORDS:]
        starts = [i + 1 for i, w in enumerate(words[:-4]) if _ENDS.search(w)]
        return " ".join(words[starts[-1]:] if starts else words)


def left_off() -> Left | None:
    """The entry that was cut off, if there is one and it isn't long ago."""
    try:
        left = Left(**json.loads(STATE_FILE.read_text(encoding="utf-8")))
        return left if 0 <= time.time() - left.at < GO_ON_WITHIN_S else None
    except (OSError, ValueError, TypeError):
        return None


def done() -> None:
    """There is none any more: it was finished, or they said to leave it."""
    _remove(STATE_FILE)


def draft(text: str) -> None:
    """What there is of the entry being dictated. "" once it is in the notebook."""
    if text:
        _write(DRAFT_FILE, {"text": text, "at": time.time()})
    else:
        _remove(DRAFT_FILE)


def recover(keep: Callable[[str, datetime], bool] = lambda text, when: False) -> None:
    """At start-up: the server went down (a power cut, a crash) in the middle of an entry. As far as it had been
    written down it goes into the notebook, where they would look for it. `keep`: for a notebook that can't be written
    yet (its disk comes up later): the draft it would stay in is the next entry's."""
    try:
        found = json.loads(DRAFT_FILE.read_text(encoding="utf-8"))
        text, when = str(found["text"]).strip(), datetime.fromtimestamp(float(found["at"]))
    except FileNotFoundError:
        return
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as e:
        log.warning("couldn't read the lab entry from before the restart (%s): %s", DRAFT_FILE, e)
        return
    if text:
        try:
            path = notebook.add_entry(text, when)
        except (OSError, ValueError) as e:
            log.error("a lab entry from before the restart couldn't be written (it is in %s): %s", DRAFT_FILE, e)
            if keep(text, when):
                draft("")
            return
        log.info("a lab entry was cut off by the server's end: saved -> %s", path)
        Left(text, when.timestamp(), str(path), f"{when:%H:%M}").keep()
    draft("")
