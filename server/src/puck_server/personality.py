"""Puck's personality: a humor setting and an honesty setting, 0 to 100 percent, after TARS's
in Interstellar ("humour 75%, honesty 90%"). Said to Puck ("set humor to 75 percent", "be more
blunt", "no more jokes", "what are your settings?") or set with tools/puck-voice personality, kept in
data/personality.json, and applied everywhere Puck talks:

* the model's instructions, for ordinary answers and for answers from a search or their notes,
  in both brains (the Tiiny box and Claude);
* the greeting a conversation opens with;
* now and then, when humor is high, one dry line after a command has been done and confirmed.

Honesty is candour, not truth: at 100 there is no diplomatic filter (every
relevant fact, plainly, bad news first); lower is more tactful in how things are put. At every
setting what Puck says stays true and exact, safety is always said plainly, and the guards are the
same (numbers it can't know, made-up lookups): no setting buys a guess.

At the defaults (40, 80) Puck is exactly what it was before these settings existed.
"""

import json
import logging
import os
import random
import re
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_HUMOR, DEFAULT_HONESTY = 40, 80
# The line Puck's prompts always had: what the defaults mean.
DEFAULT_MANNER = "- Be warm and a little playful, like a friendly phage, but never at the expense of brevity or accuracy."

PLAIN_GREETINGS = ["Listening.", "Puck here.", "Go ahead."]
GREETINGS = ["Hi! I'm listening.", "Hey there! What do you need?", "Puck here. What's up?"]
DRY_GREETINGS = ["Puck here. Fully operational.", "Listening. Systems nominal.", "Puck here. Standing by."]
ALL_GREETINGS = [*GREETINGS, *PLAIN_GREETINGS, *DRY_GREETINGS]  # all cached; all known as echoes

# Said after a command was done and confirmed, now and then, when humor is high. Never instead of
# the confirmation, never after a failure, never in the middle of anything.
QUIPS = {
    "timer": ["I'll watch the clock. You watch the bench.", "Counting. I don't get bored.",
              "Plenty of time to not touch it.", "Patience is a reagent too."],
    "note": ["Noted. Future you will be grateful.", "Saved. The notebook grows wiser.",
             "Written down, unlike most good intentions."],
    "todo_add": ["On the list. The list remains undefeated.", "Added, right after everything else."],
    "todo_done": ["One down. The list is shaken.", "Crossed off. Savour it."],
    "louder": ["The hallway will hear this too.", "Projecting."],
    "quieter": ["Library rules.", "Whispering, as instructed."],
    "blackout": ["Good luck finding your pipette.", "Darkness. Very scientific."],
    "flashlight": ["Let there be light.", "Illuminating, literally."],
    "voice": ["New voice. Same jokes.", "Same brain, different throat."],
    "forget": ["Already forgotten. What were we talking about?", "Clean slate. Mostly."],
}


def _humor_line(h: int) -> str:
    if h == 0:
        return "- Humor setting zero: no jokes and no playfulness at all; plain, efficient answers."
    if h <= 25:
        return (f"- Humor setting {h} percent: mostly plain and efficient, with a rare light touch of "
                "warmth, never a joke for its own sake.")
    if h <= 55:
        return DEFAULT_MANNER
    often = "now and then, about one answer in three" if h <= 85 else "in most answers"
    return (f"- Humor setting {h} percent: dry, deadpan wit {often}, in exactly the same flat tone as "
            "everything else, never explained or flagged. Wit goes after the facts, at most one short "
            "line, never inside numbers, names or safety information, and never about hazards, "
            "injuries or biosafety.")


def _honesty_line(o: int) -> str:
    if o >= 100:
        # (not "never hedge": saying it's unsure is honesty too, and a guess is what no setting buys)
        line = ("- Honesty setting 100 percent: no diplomatic filter. Every relevant fact, plainly, unwelcome "
                "ones first; never soften or flatter. If you're unsure, still say so.")
    elif o >= 86:
        line = f"- Honesty setting {o} percent: inconvenient facts stated plainly, with only a little tact."
    elif o >= 60:
        line = f"- Honesty setting {o} percent: direct, with ordinary tact."
    elif o >= 30:
        line = (f"- Honesty setting {o} percent: tactful: unwelcome news framed kindly and "
                "constructively, never left out.")
    else:
        line = (f"- Honesty setting {o} percent: very diplomatic and encouraging in how things are put, "
                "never in what is true.")
    return line + " Whatever the setting, nothing you say is untrue, and nothing that matters for safety is left out."


class Personality:
    def __init__(self, path: Path | None = None, humor: int = DEFAULT_HUMOR, honesty: int = DEFAULT_HONESTY,
                 rng: random.Random | None = None) -> None:
        self.path = path
        self.humor, self.honesty = humor, honesty
        self.rng = rng or random.Random()
        self._lock = threading.Lock()

    @classmethod
    def load(cls, path: Path) -> "Personality":
        p = cls(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return p
        except (OSError, ValueError, RecursionError) as e:
            log.error("%s unreadable (%s): using the default personality", path.name, e)
            return p
        if isinstance(raw, dict):
            p.humor = _percent(raw.get("humor"), DEFAULT_HUMOR)
            p.honesty = _percent(raw.get("honesty"), DEFAULT_HONESTY)
        return p

    def set(self, humor: float | None = None, honesty: float | None = None) -> tuple[int, int]:
        with self._lock:
            if humor is not None:
                self.humor = _percent(humor, self.humor)
            if honesty is not None:
                self.honesty = _percent(honesty, self.honesty)
            if self.path is not None:
                self._save()
            return self.humor, self.honesty

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".personality.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"humor": self.humor, "honesty": self.honesty}, f)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def manner(self) -> str:
        """The lines in the model's instructions for how it talks (the defaults: as it always was)."""
        lines = [_humor_line(self.humor)]
        if self.honesty != DEFAULT_HONESTY:
            lines.append(_honesty_line(self.honesty))
        return "\n".join(lines)

    def manner_brief(self) -> str:
        """The same, for answers from a search or their notes: one or two short sentences, or ''."""
        out = []
        if self.humor == 0:
            out.append("No jokes.")
        elif self.humor > 55:
            out.append("Dry, deadpan wit is welcome in a short last line, never in the facts.")
        if self.honesty >= 100:
            out.append("No softening: unwelcome facts first.")
        elif self.honesty < 60:
            out.append("Put unwelcome news kindly, never leaving it out.")
        return " ".join(out)

    def greeting(self) -> str:
        pool = PLAIN_GREETINGS if self.humor <= 10 else DRY_GREETINGS if self.humor >= 70 else GREETINGS
        return self.rng.choice(pool)

    def quip(self, kind: str | None) -> str | None:
        """One dry line after a confirmed command, sometimes: never below humor 60; a quarter of
        the time at 75, half at 100."""
        if not kind or kind not in QUIPS or self.humor < 60:
            return None
        return self.rng.choice(QUIPS[kind]) if self.rng.random() < (self.humor - 50) / 100 else None

    def describe(self) -> str:
        return f"Humor {self.humor} percent, honesty {self.honesty} percent."


def _percent(value, fallback: int) -> int:
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):  # a 400-digit number stopped the server starting
        return fallback
    return fallback if v != v else int(round(min(100.0, max(0.0, v))))


_FAILED = re.compile(r"^(?:Sorry|I can'?t|I couldn'?t|That comes with|I don'?t|That's as |Nothing|No |Which|"
                     r"There'?s no|There is no)", re.I)


def quip_kind(kind: str, label: str = "", level: float = 0.0, change: bool = True) -> str | None:
    """Which quips fit a command, or None for one that should stay plain."""
    if kind == "timer_set":
        return "timer"
    if kind in ("note", "note_end"):
        return "note"
    if kind in ("todo_add", "todo_done", "forget"):
        return kind
    if kind == "volume":  # a step only: "volume to minimum" is a setting, not "louder"
        return ("louder" if level > 0 else "quieter") if change else None
    if kind == "screen_mode" and label.lower() == "blackout":
        return "blackout"
    if kind == "flashlight" and label.lower() != "off":
        return "flashlight"
    if kind == "voice_set":
        return "voice"
    return None


def failed(line: str) -> bool:
    """A reply that says the command didn't happen, or asks something back: no joke after that."""
    line = line.strip()
    return bool(_FAILED.match(line)) or line.endswith("?")
