"""Recordings made on request in training mode, for training Puck later (its own wake word
detector; speech recognition tuned to the user). Kept apart from the everyday audio archive and
never pruned:

    data/training/wake_word/        "Hey Puck", said on purpose (positives)
    data/training/not_wake_word/    sound-alikes and bench talk that must not wake it (negatives)
    data/training/noise/            a minute of the room: the flow hood, the centrifuge... (augmentation)
    data/training/speech/           a lab word read aloud, labeled with the word
    data/training/manifest.tsv      time, category, file, seconds, level_dbfs, label, heard, device

All audio is 16 kHz mono 16-bit, and it is what the microphone that recorded it delivers -- which is
what a detector trained on it will hear. **Which microphone matters more than anything else here.** The
bench puck is two microphones behind a metal front, an ES7210 ADC, an echo canceller and a resample;
the watch is one microphone, Android's own processing, +10 dB in software and an Opus round trip. A
model trained on a mixture of the two learns neither, so every recording says which device it came
from, and a trainer must pick one and keep to it. A row with no `device` predates the column and came
from the puck, which was the only thing recording until 2026-12-18.

File names are claimed atomically and manifest lines appended one at a time, so a recording saved
from an executor thread never overwrites another.
"""

import logging
import threading
from datetime import datetime
from pathlib import Path

import numpy as np

from .audio_archive import create_new, level_dbfs, only_mine, tsv_field, write_wav
from .config import DATA_DIR

log = logging.getLogger(__name__)

TRAINING_DIR = DATA_DIR / "training"
CATEGORIES = ("wake_word", "not_wake_word", "noise", "speech")
SPOKEN = {"wake_word": "wake word", "not_wake_word": "not the wake word", "noise": "noise",
          "speech": "lab word"}
RATE = 16000
_lock = threading.Lock()


#: What a row means when it has no `device` column: everything recorded before 2026-12-18.
WAS_THE_PUCK = "puck"


def save(category: str, audio: np.ndarray, label: str = "", heard: str = "",
         root: Path | None = None, when: datetime | None = None, device: str = "") -> Path:
    if category not in CATEGORIES:
        raise ValueError(f"unknown training category {category!r}")
    root, when = root or TRAINING_DIR, when or datetime.now()
    folder = root / category
    folder.mkdir(parents=True, exist_ok=True)
    path, f = create_new(folder, f"{when:%Y%m%d-%H%M%S}", suffix="-{n:02d}")
    with f:
        write_wav(f, audio)
    line = (f"{when:%Y-%m-%d %H:%M:%S}\t{category}\t{category}/{path.name}\t{len(audio) / RATE:.2f}\t"
            f"{level_dbfs(audio):.1f}\t{tsv_field(label)}\t{tsv_field(heard)}\t"
            f"{tsv_field(device or WAS_THE_PUCK)}\n")
    manifest = root / "manifest.tsv"
    with _lock:
        new = not manifest.exists()
        with open(manifest, "a", encoding="utf-8", opener=only_mine) as m:
            m.write(("time\tcategory\tfile\tseconds\tlevel_dbfs\tlabel\theard\tdevice\n" if new else "") + line)
    log.info("training recording saved: %s on the %s (%s)", path, device or WAS_THE_PUCK, label or heard)
    return path
