"""How well Puck hears "Hey Puck", measured instead of guessed.

The wake word runs on the puck (MultiNet7) and only ever reports a word it is sure enough about,
so **a miss leaves no trace at all**. That is why the complaint "in sleep mode the wake word
seldom works" was so hard to pin down: the scores that got through tell you nothing about the ones
that didn't, and they pile up just above whatever the threshold is. Measured on 2026-12-13, with
the threshold at 0.15: fifteen wakes, every score between 0.151 and 0.393. The lowest was the
threshold plus a thousandth.

A hearing check holds the threshold right down for a few minutes (`self.wakeword.check` on the
puck), so nearly every "Hey Puck" is detected and its real score logged, including the attempts
that would have been missed. Each one is counted as it arrives. Afterwards the threshold goes
back -- the puck puts it back itself when the time is up, so a lost connection or a crashed
server cannot leave it waking at every noise -- and the scores say where the threshold should sit.

What it cannot do: it only sees the puck's log, which arrives over UDP on the LAN, so a check
needs the puck to be at home. And it measures this room, at this distance, with this voice. Doing
it where you actually stand, with the flow hood running, is the whole point.
"""

import json
import logging
import math
import re
import statistics
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR
from .notebook import NOTEBOOK_DIR

log = logging.getLogger(__name__)

TRIALS_DIR = DATA_DIR / "wake-checks"
REPORTS_DIR = NOTEBOOK_DIR / "puck-hearing"
# The firmware's own line, which is the only place a score is ever reported:
#   CustomWakeWord: Custom wake word detected: command_id=2, string= hd PcK, prob=0.189642
SCORE_LINE = re.compile(r"Custom wake word detected: command_id=(?P<id>\d+), "
                        r"string=(?P<word>.*?), prob=(?P<prob>[0-9.]+)\s*$")
# The threshold the puck settles on at boot, which is the one a check must compare against:
#   CustomWakeWord: Wake word threshold 0.15, window 3000 ms
# Deliberately NOT the line a running check logs when it moves the threshold down
# ("wake word threshold now 0.04"): taking that for the normal one would make the next check
# measure itself against the floor it had just set.
THRESHOLD_LINE = re.compile(r"Wake word threshold (?P<threshold>[0-9.]+), window")

MAX_HEARD = 400             # a single datagram can carry a thousand lines; stop counting here
DEFAULT_ATTEMPTS = 12       # enough to see the shape of it without being a chore
DEFAULT_FLOOR_PCT = 4       # the threshold during a check: low enough that almost nothing is lost
MAX_SECONDS = 15 * 60       # a check never runs longer than this, on either side
GRACE_S = 20.0              # after the last wanted attempt, keep listening this long for strays
SAFETY_MARGIN = 0.02        # below the worst attempt we want to keep catching
# No threshold below this is ever suggested. MultiNet ships at 20 and the puck is already down at
# 15; half of that is as far as guesswork should go without having measured what the room scores.
# When catching their voice would need less, the honest answer is that no number fixes it.
MIN_SENSIBLE_PCT = 8


@dataclass
class Attempt:
    at: float               # monotonic, when it arrived
    score: float
    word: str = ""

    @property
    def pct(self) -> int:
        return round(self.score * 100)


@dataclass
class Check:
    """One hearing check, from "test your hearing" to the verdict."""
    device: str
    want: int = DEFAULT_ATTEMPTS
    floor_pct: int = DEFAULT_FLOOR_PCT
    normal_pct: int = 15             # the threshold it goes back to
    started: float = field(default_factory=lambda: time.monotonic())
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    seconds: int = 300
    heard: list[Attempt] = field(default_factory=list)
    stopped: bool = False
    interrupted: bool = False        # the puck restarted part way through, so the floor went with it
    note: str = ""                   # what they called this check ("by the hood")

    # ---- while it runs ----------------------------------------------------------------------

    def saw(self, line: str) -> Attempt | None:
        """A log line from the puck. Returns the attempt if this line was one.

        Anything on the LAN can send to the log's port, so the number is treated as hostile: a
        score of four hundred digits parses as `inf` rather than raising, and `inf` went on to
        break the arithmetic further down. Only a real probability is taken."""
        if len(self.heard) >= MAX_HEARD:
            return None
        m = SCORE_LINE.search(line)
        if m is None:
            return None
        digits = m["prob"]
        if len(digits) > 12:
            return None
        try:
            score = float(digits)
        except (ValueError, ArithmeticError):
            return None
        if not math.isfinite(score) or not 0.0 <= score <= 1.0:
            return None
        attempt = Attempt(at=time.monotonic(), score=score, word=(m["word"] or "").strip()[:40])
        self.heard.append(attempt)
        return attempt

    @property
    def counted(self) -> int:
        return len(self.heard)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @property
    def finished(self) -> bool:
        """Done when they have said it enough times (plus a moment for a straggler), when the
        time runs out, or when they stop it."""
        if self.stopped or self.interrupted:
            return True
        if self.elapsed > self.seconds:
            return True
        if self.want <= 0 or not self.heard:
            return False
        return self.counted >= self.want and self.heard[-1].at + GRACE_S < time.monotonic()

    # ---- what it found ----------------------------------------------------------------------

    @property
    def scores(self) -> list[float]:
        return sorted(a.score for a in self.heard)

    def caught_at(self, pct: int) -> int:
        """How many of these attempts a threshold of `pct` would have woken Puck for.

        Compared the way the device compares it -- score against pct/100, not score*100 against
        pct -- because 0.29 * 100 is 28.999999999999996 and a real attempt would be counted out."""
        return sum(1 for s in self.scores if s >= pct / 100)

    def suggest(self) -> int | None:
        """The threshold to use, or None when there is too little to go on.

        Aim to catch every attempt but the worst one, with a small margin below it. The worst is
        left out on purpose: one mumbled or half-turned-away "Hey Puck" should not drag the
        threshold down to where the room starts waking it.

        None also means "no number I'm willing to suggest would do it" -- when their quiet
        attempts score so low that catching them needs a threshold the room would trip. Saying
        that plainly is worth more than a number that trades missed wakes for false ones.
        """
        scores = self.scores
        if len(scores) < 5:
            return None
        keep = scores[1] if len(scores) >= 8 else scores[0]
        pct = int((keep - SAFETY_MARGIN) * 100)
        if pct < MIN_SENSIBLE_PCT:
            # Too low to be worth suggesting -- but only say so if the floor really would not
            # help: the margin alone used to push 8-10% out of reach, so Puck claimed no number
            # could work while its own table showed 8% catching every attempt.
            pct = MIN_SENSIBLE_PCT
        pct = min(pct, self.normal_pct)   # never suggest a HIGHER threshold than the one in use
        if pct >= self.normal_pct or self.caught_at(pct) <= self.caught_at(self.normal_pct):
            return None                   # nothing to gain: no suggestion rather than a worse one
        return pct

    def catch_all_pct(self) -> int | None:
        """The threshold that would have caught every attempt, the worst included, or None when
        that is lower than is safe to suggest. suggest() leaves the worst attempt out on purpose;
        this is what it would cost to have that one too."""
        scores = self.scores
        if not scores:
            return None
        pct = int((scores[0] - SAFETY_MARGIN) * 100)
        return pct if pct >= MIN_SENSIBLE_PCT else None

    def offer_pct(self) -> int | None:
        """The threshold Puck actually offers out loud, if any: the one that catches all but the
        worst, else the one that catches the lot, so long as it beats the threshold in use."""
        for pct in (self.suggest(), self.catch_all_pct()):
            if pct and pct < self.normal_pct and self.caught_at(pct) > self.caught_at(self.normal_pct):
                return pct
        return None

    def summary(self) -> dict:
        scores = self.scores
        if not scores:
            # The full set of keys even when empty: written() reads them, and a KeyError here
            # cost the verdict in the one case where the message matters most.
            return {"heard": 0, "wanted": self.want, "lowest": None, "highest": None,
                    "median": None, "normal_pct": self.normal_pct, "floor_pct": self.floor_pct,
                    "caught_now": 0, "suggested_pct": None, "caught_if": None,
                    "started_at": self.started_at, "note": self.note, "scores": []}
        return {
            "heard": len(scores),
            "wanted": self.want,
            "lowest": round(scores[0], 3),
            "highest": round(scores[-1], 3),
            "median": round(statistics.median(scores), 3),
            "normal_pct": self.normal_pct,
            "floor_pct": self.floor_pct,
            "caught_now": self.caught_at(self.normal_pct),
            "suggested_pct": self.suggest(),
            "caught_if": self.caught_at(self.suggest()) if self.suggest() else None,
            "started_at": self.started_at,
            "note": self.note,
            "scores": [round(s, 3) for s in scores],
        }

    # ---- saying it --------------------------------------------------------------------------

    def spoken(self) -> list[str]:
        """The verdict, in the two or three sentences Puck says out loud."""
        s = self.summary()
        if self.interrupted and s["heard"] < self.want:
            return [f"The check was cut short: I restarted part way through, so I only have "
                    f"{s['heard']} of them. Say test your hearing to start again."]
        if not s["heard"]:
            return ["I didn't hear a single Hey Puck. Either nothing reached me, or the check "
                    "never started. Nothing has changed."]
        if s["heard"] < 5:
            return [f"I only caught {s['heard']} of them, which isn't enough to go on. "
                    f"Try again and say it at least eight times."]

        lines = [f"I heard {s['heard']}. At your threshold of {s['normal_pct']} percent, "
                 f"{s['caught_now']} of those would have woken me."]
        missed = s["heard"] - s["caught_now"]
        offer = self.offer_pct()
        if missed == 0:
            lines.append("Nothing was missed, so the threshold is about right where it is. "
                         "If it still misses you at the bench, the room is the problem, not the number.")
        elif offer:
            lines.append(f"At {offer} percent, {self.caught_at(offer)} of them would. "
                         f"Say use {offer} percent and I'll change it.")
        else:
            lines.append(f"The quietest was {round(s['lowest'] * 100)} percent. "
                         f"Catching that would mean a threshold the room trips, so the fix is a "
                         f"wake word trained on your voice, not a smaller number.")
        return lines

    # ---- keeping it -------------------------------------------------------------------------

    def save(self, root: Path | None = None) -> Path | None:
        """The numbers, so two checks can be compared: by the hood and away from it, say."""
        folder = root or TRIALS_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
            name = f"{datetime.now():%Y%m%d-%H%M%S}-{self.device.replace(':', '')[-6:]}.json"
            path = folder / name
            with tempfile.NamedTemporaryFile("w", dir=folder, delete=False, encoding="utf-8") as f:
                json.dump(self.summary(), f, indent=1)
                temp = Path(f.name)
            temp.replace(path)
            return path
        except OSError as e:
            log.warning("couldn't save the hearing check: %s", e)
            return None

    def written(self) -> str:
        """The report for the notebook: the numbers, and what each threshold would have caught."""
        s = self.summary()
        when = datetime.fromisoformat(s["started_at"]) if s.get("started_at") else datetime.now()
        out = [f"# Hearing check: {when:%A %-d %B %Y, %H:%M}", ""]
        if s["note"]:
            out += [f"Where: {s['note']}", ""]
        if not s["heard"]:
            return "\n".join(out + ["Nothing was heard.", ""])
        out += [
            f"{s['heard']} of {s['wanted']} \"Hey Puck\"s reached me, with the threshold held at "
            f"{s['floor_pct']}% so that misses would show.",
            "",
            f"- lowest {s['lowest']}, median {s['median']}, highest {s['highest']}",
            f"- at the threshold in use ({s['normal_pct']}%): **{s['caught_now']} of "
            f"{s['heard']}** would have woken it",
        ]
        offer = self.offer_pct()
        if offer:
            out.append(f"- at {offer}%: **{self.caught_at(offer)} of {s['heard']}**")
        out += ["", "| threshold | would have woken |", "|---|---|"]
        for pct in (4, 6, 8, 10, 12, 15, 20, 25, 30):
            out.append(f"| {pct}% | {self.caught_at(pct)} of {s['heard']} |")
        out += ["", "Every score: " + ", ".join(str(x) for x in s["scores"]), ""]
        out += ["A lower threshold catches more of your voice and more of the room with it. "
                "The scores here are this room, this distance, this voice: a check by the flow "
                "hood with it running says something a quiet-bench check cannot.", ""]
        return "\n".join(out)

    def write_report(self, root: Path | None = None) -> Path | None:
        folder = root or REPORTS_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{datetime.now():%Y-%m-%d-%H%M}.md"
            path.write_text(self.written(), encoding="utf-8")
            return path
        except OSError as e:
            log.warning("couldn't write the hearing report: %s", e)
            return None
