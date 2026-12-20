"""What the puck has recorded, sorted into what a wake-word model needs.

Everything here comes from the puck's own microphones, which is the point: a model trained on
audio from somewhere else learns somebody else's microphone, case, room and codec. The puck's
chain is an ES7210 ADC with two microphones behind a metal front, its echo canceller, and a resample
to 16 kHz - and that is what the model will have to work with on the bench.

    positives   data/training/wake_word/      "Hey Puck", said on purpose, plus every real wake
    negatives   data/training/not_wake_word/  sound-alikes said on purpose
                data/audio/                   25 minutes of ordinary bench talk: the best
                                              negatives there are, because they are exactly what
                                              Puck hears all day and must not wake to
    background  data/training/noise/          the room itself, for augmentation

Run it to see what is there:

    python3 puck_data.py                    # on the server: copies its recordings into ./recordings
    python3 puck_data.py --server HOST      # on another computer, pulling them over ssh (rsync)
    python3 puck_data.py --local            # if the recordings are already here

The server's data folder is this repository's server/data; on another machine, the same place under
its home folder (--server-data PATH to say otherwise; a relative path is under the server's home).
"""

from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
import wave
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCAL = HERE / "recordings"          # where a copy from the server lands
SERVER = "localhost"                 # where puck-server runs, as ssh knows it (--server)
try:                                 # its data folder, relative to its home folder if it can be
    SERVER_DATA = str((HERE.parent / "server" / "data").relative_to(Path.home()))
except ValueError:
    SERVER_DATA = str(HERE.parent / "server" / "data")
RATE = 16000
# A wake word is about a second; microWakeWord trains on 3.2 s windows. A "positive" much longer
# than the phrase is something else that got recorded.
MAX_POSITIVE_S = 2.5
MIN_POSITIVE_S = 0.35


@dataclass
class Set:
    name: str
    files: list[Path] = field(default_factory=list)
    seconds: float = 0.0
    labels: Counter = field(default_factory=Counter)

    def add(self, path: Path, seconds: float, label: str = "") -> None:
        self.files.append(path)
        self.seconds += seconds
        self.labels[label or "-"] += 1


def duration_s(path: Path) -> float:
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / float(w.getframerate() or RATE)
    except (wave.Error, OSError):
        return 0.0


def pull(destination: Path = LOCAL, server: str = SERVER, data: str = SERVER_DATA) -> Path:
    """Copy the puck's recordings here. rsync, so running it again only fetches what is new: over ssh
    from another machine, straight from the folder when the server is this one."""
    destination.mkdir(parents=True, exist_ok=True)
    if shutil.which("rsync") is None:
        sys.exit("rsync isn't installed, so the recordings can't be fetched")
    here = server in ("localhost", "127.0.0.1")
    for folder in ("training", "audio"):
        source = f"{Path.home() / data}/{folder}/" if here else f"{server}:{data}/{folder}/"
        print(f"fetching {folder} from {server}...", flush=True)
        done = subprocess.run(["rsync", "-a", "--info=stats1", source, str(destination / folder)],
                              capture_output=True, text=True)
        if done.returncode != 0:
            sys.exit(f"couldn't fetch {folder}: {done.stderr.strip()[:200]}")
    return destination


def manifest_labels(root: Path) -> dict[str, str]:
    """file name -> label, from the training manifest (which position it was said from, or
    "check" where what was heard didn't match the category)."""
    labels: dict[str, str] = {}
    path = root / "training" / "manifest.tsv"
    if not path.exists():
        return labels
    with open(path, newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            name = (row.get("file") or "").strip()
            if name:
                labels[Path(name).name] = (row.get("label") or "").strip()
    return labels


def collect(root: Path) -> dict[str, Set]:
    """Sort everything the puck recorded into positives, negatives and background."""
    labels = manifest_labels(root)
    sets = {name: Set(name)
            for name in ("positive", "negative", "background", "trimmable", "rejected")}

    for path in sorted((root / "training" / "wake_word").glob("*.wav")):
        seconds, label = duration_s(path), labels.get(path.name, "")
        # "check" means what was heard wasn't a "Hey Puck" (the recognizer wrote down "HEPES",
        # "Apox", "Paper"): not a positive, and too uncertain to be a negative either.
        if label == "check":
            sets["rejected"].add(path, seconds, "not heard as the wake word")
        elif "more words" in label:
            # The mic check's "Hey Puck, can you hear me?": the wake word is there, but at the
            # start, and the training window keeps the end of a clip. Usable only once trimmed,
            # so it is kept apart rather than quietly trained on the wrong part.
            sets["trimmable"].add(path, seconds, label)
        elif not MIN_POSITIVE_S <= seconds <= MAX_POSITIVE_S:
            sets["rejected"].add(path, seconds, f"{seconds:.1f}s: too {'short' if seconds < MIN_POSITIVE_S else 'long'}")
        else:
            sets["positive"].add(path, seconds, label)

    for path in sorted((root / "training" / "not_wake_word").glob("*.wav")):
        sets["negative"].add(path, duration_s(path), labels.get(path.name, "said on purpose"))

    # Everything ever said to Puck: ordinary bench talk, which is what it must not wake to.
    for path in sorted((root / "audio").glob("*/*.wav")):
        sets["negative"].add(path, duration_s(path), "bench talk")

    for path in sorted((root / "training" / "noise").glob("*.wav")):
        sets["background"].add(path, duration_s(path), "the room")
    return sets


def report(sets: dict[str, Set]) -> None:
    print()
    for name in ("positive", "negative", "background", "trimmable", "rejected"):
        s = sets[name]
        print(f"{name:11} {len(s.files):5d} clips  {s.seconds / 60:7.1f} min")
        for label, count in s.labels.most_common(6):
            print(f"              {count:4d}  {label}")
    if sets["trimmable"].files:
        print("trimmable: the wake word is at the start, followed by more words (the mic check's\n"
              "  \"Hey Puck, can you hear me?\"). Usable as positives once trimmed; not used yet.\n")
    enough = verdict(sets)
    print(enough)


def verdict(sets: dict[str, Set]) -> str:
    """Whether there is enough to train on, said plainly."""
    positives = len(sets["positive"].files)
    background = sets["background"].seconds / 60
    negatives = sets["negative"].seconds / 60
    missing = []
    if positives < WANT_POSITIVES:
        missing.append(f"{WANT_POSITIVES - positives} more \"Hey Puck\" recordings "
                       f"(have {positives}; say \"learn my wake word\")")
    if background < WANT_BACKGROUND_MIN:
        missing.append(f"{WANT_BACKGROUND_MIN - background:.0f} more minutes of room noise "
                       f"(have {background:.1f}; say \"record background noise\", "
                       "with the flow hood on)")
    if negatives < WANT_NEGATIVE_MIN:
        missing.append(f"{WANT_NEGATIVE_MIN - negatives:.0f} more minutes of ordinary talk "
                       f"(have {negatives:.1f}; it accrues by itself)")
    if not missing:
        return "Enough to train on."
    return "Not enough to train a model worth trusting yet:\n  - " + "\n  - ".join(missing)


# What a model trained on one person's voice needs before it is worth the trouble. Fewer than this
# and it learns those particular renditions, not the phrase.
WANT_POSITIVES = 150
WANT_BACKGROUND_MIN = 10.0
WANT_NEGATIVE_MIN = 20.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--local", action="store_true", help="don't fetch; use what is already here")
    parser.add_argument("--root", type=Path, default=LOCAL)
    parser.add_argument("--server", default=SERVER, help="where puck-server runs, as ssh knows it")
    parser.add_argument("--server-data", default=SERVER_DATA,
                        help="its data folder (relative: under its home folder)")
    flags = parser.parse_args(argv)
    root = flags.root if flags.local else pull(flags.root, flags.server, flags.server_data)
    if not root.exists():
        sys.exit(f"nothing at {root}")
    report(collect(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
