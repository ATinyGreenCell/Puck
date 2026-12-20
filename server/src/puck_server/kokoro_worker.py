"""Kokoro on the graphics card, in a process and an environment of its own (voice_card.py starts it).

    .venv-cohere/bin/python kokoro_worker.py MODEL.onnx

On stdin: a length in bytes (4 bytes, little-endian), then JSON, {"inputs": {name: [dtype, shape]}}, and
each input's bytes in that order. On stdout: a length, then JSON: {"samples": n} followed by n float32,
{"refused": why} for a phrase it can't do now (the processor then does that one), or {"error": why}, after
which it ends; one {"ready": ...} first. It ends when its stdin does. Nothing here imports puck_server."""

import json
import os
import struct
import sys

import numpy as np

# The card has 8 GB and the hearing needs up to 5 of them: at most this much for a phrase, and all of it given
# back after each one (what stays is the model: 650 MB). No phrase of 160 characters needed more (2026-12-17).
MOST_BYTES = int(1.25 * 2 ** 30)


def main() -> None:
    out, stdin = os.fdopen(os.dup(1), "wb"), sys.stdin.buffer
    os.dup2(2, 1)   # whatever a library prints goes to the log, not in between the answers

    def say(message: dict, data: bytes = b"") -> None:
        text = json.dumps(message).encode()
        out.write(struct.pack("<I", len(text)) + text + data)
        out.flush()

    def read(n: int) -> bytes:
        data = stdin.read(n)
        if len(data) != n:
            sys.exit()   # the server is gone
        return data

    try:
        import onnxruntime as ort
        ort.set_default_logger_severity(4)   # it has ten lines to say about every phrase
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.log_severity_level = 4
        # DEFAULT: every phrase has a length of its own, and looking for the fastest way to do each one first
        # took longer than it saved.
        card = ("CUDAExecutionProvider", {"cudnn_conv_algo_search": "DEFAULT", "gpu_mem_limit": str(MOST_BYTES),
                                          "arena_extend_strategy": "kSameAsRequested"})
        session = ort.InferenceSession(sys.argv[1], sess_options=options, providers=[card, "CPUExecutionProvider"])
        if "CUDAExecutionProvider" not in session.get_providers():
            raise RuntimeError("no graphics card to run on")   # (it would go on without a word, on the processor)
        run = ort.RunOptions()
        run.log_severity_level = 4
        run.add_run_config_entry("memory.enable_memory_arena_shrinkage", "gpu:0")
    except Exception as e:
        say({"error": f"{type(e).__name__}: {e}"[:300]})
        return
    say({"ready": "the graphics card"})
    refused = 0
    while True:
        header = json.loads(read(struct.unpack("<I", read(4))[0]))
        inputs = {}
        for name, (dtype, shape) in header["inputs"].items():
            kind = np.dtype(dtype)
            inputs[name] = np.frombuffer(read(kind.itemsize * int(np.prod(shape))), kind).reshape(shape)
        try:
            audio = np.asarray(session.run(None, inputs, run)[0], np.float32).ravel()
        except Exception as e:
            refused += 1
            if refused >= 3:   # not this phrase then, but the card
                say({"error": f"{type(e).__name__}: {e}"[:300]})
                return
            say({"refused": f"{type(e).__name__}: {e}"[:300]})
            continue
        refused = 0
        say({"samples": len(audio)}, audio.tobytes())


main()
