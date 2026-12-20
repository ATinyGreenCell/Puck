"""Turn the puck's recordings into the feature files microWakeWord trains on.

The model and the feature frontend are microWakeWord's (`pymicro-features`, the same code that
runs on the ESP32, so what is trained on is what the puck will compute). What is different here
is everything that goes in:

- positives are "Hey Puck" as the puck heard it, not text-to-speech;
- the background used for augmentation is the puck's own room, not a downloaded noise corpus,
  so the model is hardened against this bench rather than somebody's living room;
- the test set is held-out real recordings, so the number at the end means something. Upstream
  warns that testing on augmented samples flatters a model, and it does.

    python3 make_features.py                 # from ./recordings, into ./features
    python3 make_features.py --repeats 40    # more augmented variants of each clip

Augmentation cannot invent renditions that were never said: forty variants of forty clips is
still forty ways of saying it. The number of real positives is what decides whether the model is
any good, which is why puck_data.py says plainly how many there are.
"""

from __future__ import annotations

import argparse
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "microWakeWord"))

import numpy as np  # noqa: E402

import puck_data  # noqa: E402

RATE = 16000
# microWakeWord's window: 3.2 s of audio, a feature every 10 ms (streaming on the device steps
# one frame at a time, so training sees the same spectrogram slid over by a frame).
WINDOW_S = 3.2
STEP_MS = 10


def staged_clips(paths: list[Path], into: Path) -> Path:
    """microWakeWord's Clips reads a folder, so put (links to) the chosen files in one."""
    if into.exists():
        shutil.rmtree(into)
    into.mkdir(parents=True)
    for i, path in enumerate(paths):
        target = into / f"{i:05d}-{path.name}"
        try:
            target.symlink_to(path.resolve())
        except OSError:
            shutil.copy2(path, target)
    return into


def split(paths: list[Path], seed: int = 7) -> dict[str, list[Path]]:
    """Hold back real recordings for validation and testing, before any augmentation. The same
    clip must never be in two splits: augmented copies of one utterance in both training and
    testing is how a model scores 99% and still fails on the bench."""
    shuffled = list(paths)
    random.Random(seed).shuffle(shuffled)
    n = len(shuffled)
    n_test = max(1, round(n * 0.2)) if n >= 5 else 0
    n_val = max(1, round(n * 0.15)) if n >= 7 else 0
    return {
        "testing": shuffled[:n_test],
        "validation": shuffled[n_test:n_test + n_val],
        "training": shuffled[n_test + n_val:],
    }


def build(root: Path, out: Path, repeats: int, seed: int) -> dict:
    from mmap_ninja.ragged import RaggedMmap
    from microwakeword.audio.augmentation import Augmentation
    from microwakeword.audio.clips import Clips
    from microwakeword.audio.spectrograms import SpectrogramGeneration

    sets = puck_data.collect(root)
    positives, negatives = sets["positive"].files, sets["negative"].files
    background = [str(p.parent) for p in sets["background"].files[:1]]
    if not positives:
        sys.exit("no positives yet: say \"learn my wake word\" to Puck first")

    # The room the puck is actually in. With none recorded, augmentation still runs, but without
    # anything to hide the wake word behind, which is the augmentation that matters most.
    if not background:
        print("! no room-noise recordings: training without background augmentation.\n"
              "  Say \"record background noise\" to Puck (ideally with the flow hood on).")
    probabilities = {
        "SevenBandParametricEQ": 0.25,   # the case and the microphone's own colouring
        "TanhDistortion": 0.1,
        "PitchShift": 0.25,              # a cold, a different time of day
        "BandStopFilter": 0.1,
        "AddColorNoise": 0.25,
        "Gain": 1.0,                     # distance, mostly
        "AddBackgroundNoise": 0.8 if background else 0.0,
        "RIR": 0.0,                      # the puck's recordings already contain this room
    }
    augmenter = Augmentation(
        augmentation_duration_s=WINDOW_S,
        augmentation_probabilities=probabilities,
        impulse_paths=[],
        background_paths=background,
        background_min_snr_db=-5,        # the wake word nearly buried: what across-the-room is
        background_max_snr_db=15,
        min_jitter_s=0.195,
        max_jitter_s=0.205,
    )

    out.mkdir(parents=True, exist_ok=True)
    counts: dict[str, dict[str, int]] = {}
    for kind, files in (("wakeword", positives), ("negative", negatives)):
        parts = split(files, seed)
        counts[kind] = {name: len(paths) for name, paths in parts.items()}
        for name, paths in parts.items():
            if not paths:
                continue
            staged = staged_clips(paths, out / "staged" / kind / name)
            # No splitting here: the split above is by recording, done before any augmentation,
            # so that no utterance appears in two sets.
            clips = Clips(input_directory=str(staged), file_pattern="*.wav",
                          max_clip_duration_s=None, remove_silence=False,
                          random_split_seed=None)
            # Testing uses the streaming model, so one spectrogram per clip; training and
            # validation slide the window to imitate streaming.
            spectrograms = SpectrogramGeneration(
                clips=clips, augmenter=augmenter, step_ms=STEP_MS,
                slide_frames=1 if name == "testing" else 10,
            )
            repetition = repeats if name == "training" else max(1, repeats // 4)
            # Positives and negatives go in separate trees: the trainer is told "everything under
            # here is the wake word" per directory, so mixing them would label them all alike.
            folder = out / ("positives" if kind == "wakeword" else "negatives") / name
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{kind}_mmap"
            if target.exists():
                shutil.rmtree(target)
            print(f"{kind:8} {name:11} {len(paths):4d} clips x{repetition} ...", flush=True)
            RaggedMmap.from_generator(
                out_dir=str(target),
                sample_generator=spectrograms.spectrogram_generator(repeat=repetition),
                batch_size=64,
                verbose=False,
            )
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=puck_data.LOCAL)
    parser.add_argument("--out", type=Path, default=HERE / "features")
    parser.add_argument("--repeats", type=int, default=20,
                        help="augmented variants per clip in the training split")
    parser.add_argument("--seed", type=int, default=7)
    flags = parser.parse_args(argv)
    if not flags.root.exists():
        sys.exit(f"no recordings at {flags.root}: run puck_data.py first")
    counts = build(flags.root, flags.out, flags.repeats, flags.seed)
    print()
    for kind, parts in counts.items():
        print(f"{kind}: " + ", ".join(f"{n} {name}" for name, n in parts.items()))
    print(f"\nfeatures in {flags.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
