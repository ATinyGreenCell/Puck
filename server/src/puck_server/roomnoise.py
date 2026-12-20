"""Measuring the room Puck has to hear through, and saying what it means.

"How loud is it?" answers from whatever the microphones happened to hear in the last few seconds.
This is the deliberate version: a minute of the room with nobody talking, measured properly, kept,
and compared with the last time. It answers the question that actually matters at a bench — can
Puck still hear "Hey Puck" in this — rather than reporting a number and leaving it there.

Three things come out of one minute of listening:

- **the floor**: how loud the room is when nothing is happening, from its quieter fifth;
- **how steady it is**: a flow hood is a constant hiss, a centrifuge spins up and down, and a
  radio is neither. A steady room is one a wake word can be tuned for; a lively one is not;
- **the headroom**: how far a voice from where they usually stand sits above that floor. Below
  about 10 dB, nothing tuned on the puck will save it — that is a microphone problem.

The recording is kept as training data too (`data/training/noise/`). A wake word trained on this
bench needs the noise of this bench to hide the wake word behind, and the false-wakes-per-hour of
any model can only be measured against long recordings of a real room: calibrating is how they
accrue.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from .audio import IN_RATE
from .notebook import NOTEBOOK_DIR
from .record import write_private

REPORTS_DIR = NOTEBOOK_DIR / "puck-room"

log = logging.getLogger(__name__)

LISTEN_S = 60.0          # a minute: long enough for a hood cycle, short enough to stand still for
FRAME_S = 0.03
# What the numbers mean, said plainly. A quiet lab sits near -70 dBFS; a flow hood at a metre is
# about -50; anything above -40 is loud enough to shout over.
ROOMS = ((-70.0, "very quiet"), (-60.0, "quiet"), (-50.0, "a bit noisy"), (-40.0, "noisy"))
STEADY_DB = 3.0          # spread between the quiet and loud fifths: below this it is a constant hiss
LIVELY_DB = 9.0          # above this, the room comes and goes and no single setting fits it
CLEAR_DB, HARD_DB = 20.0, 10.0   # a voice this far above the floor is clear / is hard work


def _db(x: float) -> float:
    return 20.0 * float(np.log10(max(float(x), 1e-6)))


def describe_room(floor_db: float) -> str:
    for ceiling, word in ROOMS:
        if floor_db <= ceiling:
            return word
    return "loud"


@dataclass(frozen=True)
class Room:
    """What a minute of listening found."""
    seconds: float
    floor_db: float       # the quieter fifth: the room itself
    median_db: float
    loud_db: float        # the louder fifth: whatever comes and goes
    peak_db: float
    when: str = ""

    @property
    def spread_db(self) -> float:
        return self.loud_db - self.floor_db

    @property
    def steadiness(self) -> str:
        if self.spread_db <= STEADY_DB:
            return "steady"
        return "lively" if self.spread_db >= LIVELY_DB else "a bit variable"

    def headroom_db(self, speech_db: float) -> float:
        return speech_db - self.floor_db


def measure(audio: np.ndarray, when: datetime | None = None) -> Room:
    """Measure a recording of the room. float32 in [-1, 1], as the session keeps it."""
    frame = max(1, int(IN_RATE * FRAME_S))
    usable = audio[: len(audio) // frame * frame]
    if usable.size < frame:
        return Room(seconds=0.0, floor_db=-120.0, median_db=-120.0, loud_db=-120.0, peak_db=-120.0,
                    when=(when or datetime.now()).isoformat(timespec="seconds"))
    frames = usable.reshape(-1, frame).astype(np.float64)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    return Room(
        seconds=len(audio) / IN_RATE,
        floor_db=_db(np.percentile(rms, 20)),
        median_db=_db(np.percentile(rms, 50)),
        loud_db=_db(np.percentile(rms, 80)),
        peak_db=_db(np.max(np.abs(usable)) if usable.size else 0.0),
        when=(when or datetime.now()).isoformat(timespec="seconds"),
    )


def say(room: Room, before: Room | None = None, speech_db: float | None = None) -> list[str]:
    """What Puck says about the room it just measured."""
    lines = [f"The room is at minus {abs(room.floor_db):.0f} dBFS: "
             f"{describe_room(room.floor_db)} and {room.steadiness}."]
    if room.steadiness == "lively":
        lines.append(f"It swings about {room.spread_db:.0f} dB, so it's something that comes and "
                     "goes rather than a constant hum.")
    if before is not None:
        change = room.floor_db - before.floor_db
        if abs(change) >= 3:
            louder = "louder" if change > 0 else "quieter"
            lines.append(f"That's {abs(change):.0f} dB {louder} than last time I measured.")
        else:
            lines.append("That's about the same as last time.")
    if speech_db is not None:
        headroom = room.headroom_db(speech_db)
        lines.append(f"Your voice came in at minus {abs(speech_db):.0f}, so it stands "
                     f"{headroom:.0f} dB above the room.")
        if headroom >= CLEAR_DB:
            lines.append("That's plenty: I should hear you reliably here.")
        elif headroom >= HARD_DB:
            lines.append("That's workable but thin. Expect me to miss you sometimes from there.")
        else:
            lines.append("That's too little. No setting on my side fixes that: either get closer, "
                         "or the room has to be quieter.")
    return lines


def save(room: Room, folder: Path, keep: int = 200) -> Path | None:
    """Keep the measurement, so the next one has something to compare against. The whole file or the old one:
    written in place, a crash half way left a file that reads as no history at all, and the next measurement
    then replaced every one before it (audit, 2026-12-19)."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "room-noise.json"
        history = load_all(path)
        history.append(asdict(room))
        write_private(path, json.dumps(history[-keep:], indent=1), mode=0o644)
        return path
    except OSError as e:
        log.warning("couldn't save the room measurement: %s", e)
        return None


def load_all(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text())
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []


def last(folder: Path) -> Room | None:
    """The previous measurement, to compare with."""
    rows = load_all(folder / "room-noise.json")
    for row in reversed(rows):
        try:
            return Room(**{k: row[k] for k in ("seconds", "floor_db", "median_db", "loud_db",
                                               "peak_db", "when")})
        except (KeyError, TypeError):
            continue
    return None


def write_report(text: str, folder: Path | None = None, when: datetime | None = None) -> Path | None:
    """Keep the note beside the lab notebook, as the hearing check does."""
    folder = folder or REPORTS_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{when or datetime.now():%Y-%m-%d-%H%M}.md"
        path.write_text(text, encoding="utf-8")
        return path
    except OSError as e:
        log.warning("couldn't write the room-noise note: %s", e)
        return None


def report(room: Room, before: Room | None, speech_db: float | None, clip: Path | None) -> str:
    """A note for the notebook: the numbers, and what they mean for hearing."""
    lines = [f"# Room noise, {room.when[:16].replace('T', ' ')}", ""]
    lines += [f"- Floor (the room itself): **{room.floor_db:.1f} dBFS** — {describe_room(room.floor_db)}",
              f"- Median: {room.median_db:.1f} dBFS, louder fifth: {room.loud_db:.1f} dBFS, "
              f"peak: {room.peak_db:.1f} dBFS",
              f"- Spread: {room.spread_db:.1f} dB — {room.steadiness}",
              f"- Measured over {room.seconds:.0f} seconds"]
    if before is not None:
        lines.append(f"- Last time ({before.when[:16].replace('T', ' ')}): {before.floor_db:.1f} dBFS "
                     f"({room.floor_db - before.floor_db:+.1f} dB)")
    if speech_db is not None:
        lines.append(f"- A voice from the bench: {speech_db:.1f} dBFS, "
                     f"**{room.headroom_db(speech_db):.0f} dB above the room**")
    if clip is not None:
        lines += ["", f"Recording kept as `{clip.name}`: background for training a wake word, and "
                      "the ambient material its false-wakes-per-hour is measured against."]
    return "\n".join(lines) + "\n"
