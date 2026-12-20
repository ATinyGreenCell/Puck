"""Train a wake word on what the puck heard, and say honestly how good it is.

This writes microWakeWord's training config and runs its trainer, then reports the two numbers
that matter on a bench:

    false rejects   how often a real "Hey Puck" is missed      (measured on held-out recordings)
    false accepts   how often something else wakes it          (measured on real bench talk)

    python3 train.py                  # train, convert to a streaming int8 model, test it
    python3 train.py --steps 8000     # longer

The model that comes out is `trained_models/puck/stream_state_internal_quant.tflite`, which is
what the firmware would load. Nothing here touches the puck: putting a model on it is a separate
step, and not one to take until these numbers are good.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
MWW = HERE / "microWakeWord"


def write_config(features: Path, out: Path, steps: list[int], window_step_ms: int = 10) -> Path:
    """microWakeWord's training config, pointed at the puck's own features.

    sampling_weight decides how often each set appears in a batch, penalty_weight how dearly a
    mistake on it is paid for. Negatives outnumber positives here by about fifteen to one, and
    they are the user's own bench talk: the cost of waking at the wrong moment is a Puck that
    interrupts, and the cost of missing is a Puck that ignores you. Missing is worse, so
    positives are sampled hard and negatives carry the heavier penalty.
    """
    config = {
        "window_step_ms": window_step_ms,
        "train_dir": str(out),
        "features": [
            {
                "features_dir": str(features / "positives"),
                "sampling_weight": 2.0,
                "penalty_weight": 1.0,
                "truth": True,
                "truncation_strategy": "truncate_start",
                "type": "mmap",
            },
            {
                "features_dir": str(features / "negatives"),
                "sampling_weight": 2.0,
                "penalty_weight": 1.5,
                "truth": False,
                "truncation_strategy": "random",
                "type": "mmap",
            },
        ],
        "training_steps": steps,
        "positive_class_weight": [1.0],
        "negative_class_weight": [1.0],
        "learning_rates": [0.001, 0.0005, 0.0001][: len(steps)],
        "batch_size": 64,
        "time_mask_max_size": [0],
        "time_mask_count": [0],
        "freq_mask_max_size": [0],
        "freq_mask_count": [0],
        "eval_step_interval": 250,
        "clip_duration_ms": 1500,
        # What counts as a detection on the device: how sure, and for how long.
        "target_minimization": 0.9,
        "minimization_metric": None,
        "maximization_metric": "average_viable_recall",
    }
    out.mkdir(parents=True, exist_ok=True)
    path = out / "training_config.yaml"
    path.write_text(yaml.dump(config, sort_keys=False))
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--features", type=Path, default=HERE / "features")
    parser.add_argument("--out", type=Path, default=HERE / "trained_models" / "puck")
    parser.add_argument("--steps", type=int, default=4000)
    parser.add_argument("--train", type=int, default=1, help="0: only convert and test what is there")
    flags = parser.parse_args(argv)

    for needed in ("positives/training", "negatives/training"):
        if not list((flags.features / needed).glob("*_mmap")):
            sys.exit(f"no features in {flags.features / needed}: run make_features.py first")

    steps = [flags.steps // 2, flags.steps // 3, flags.steps - flags.steps // 2 - flags.steps // 3]
    config = write_config(flags.features, flags.out, [s for s in steps if s > 0])
    print(f"config: {config}")
    # mixednet is the small streaming model the ESP32 runs; the defaults are upstream's.
    command = [
        sys.executable, "-m", "microwakeword.model_train_eval",
        "--training_config", str(config),
        "--train", str(flags.train),
        "--restore_checkpoint", "1",
        "--test_tf_nonstreaming", "0",
        "--test_tflite_nonstreaming", "0",
        "--test_tflite_nonstreaming_quantized", "0",
        "--test_tflite_streaming", "0",
        "--test_tflite_streaming_quantized", "1",
        "--use_weights", "best_weights",
        "mixednet",
        "--pointwise_filters", "48,48,48,48",
        "--repeat_in_block", "1,1,1,1",
        "--mixconv_kernel_sizes", "[5],[9],[13],[21]",
        "--residual_connection", "0,0,0,0",
        "--first_conv_filters", "32",
        "--first_conv_kernel_size", "5",
        "--stride", "3",
    ]
    print("$ " + " ".join(command[1:]), flush=True)
    return subprocess.run(command, cwd=str(HERE)).returncode


if __name__ == "__main__":
    raise SystemExit(main())
