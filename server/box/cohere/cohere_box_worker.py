"""Cohere Transcribe 2 on the Tiiny box, speaking cohere_worker.py's protocol, so cohere.py can start it in place of
the graphics-card worker (only the command differs):

    /data/puck/cohere/venv/bin/python cohere_box_worker.py /data/puck/cohere     (tools/box-install puts it there)

On stdin: a length in samples (4 bytes, little-endian), then that many float32 samples at 16 kHz. On stdout: a length
in bytes, then JSON, {"text": ...} or {"error": ...}; one {"ready": ...} first. It ends when its stdin does.
Speech in a piece longer than the encoder's longest graph gives {"error": "too long ..."} (cohere.py then uses Parakeet)."""

import json
import os
import struct
import sys


def main() -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)   # whatever a library prints goes to the log, not in between the answers

    def say(message: dict) -> None:
        data = json.dumps(message).encode()
        out.write(struct.pack("<I", len(data)) + data)
        out.flush()

    try:
        import numpy as np
        here = os.path.dirname(os.path.abspath(__file__))
        sys.path[:0] = [here, os.path.join(here, "src")]   # (cohere_box, and the NPU runtime's tiiny_example beside it)
        from cohere_box import CohereBox
        box = CohereBox(sys.argv[1])
        # The first run at each length allocates. All four graphs: a first long dictation on a cold one could take longer
        # than cohere.py waits, the worker be restarted, and come up cold again (an audit, 2026-12-19).
        for seconds in (1, 3, 8, 15, 30):
            box.transcribe(np.random.default_rng(0).normal(0, 1e-3, seconds * 16000).astype(np.float32))
    except Exception as e:
        say({"error": f"{type(e).__name__}: {e}"})
        return
    say({"ready": f"Tiiny NPU + CPU (loaded in {box.load_s:.1f} s)"})
    while len(head := sys.stdin.buffer.read(4)) == 4:
        data = sys.stdin.buffer.read(4 * struct.unpack("<I", head)[0])
        try:
            text, _ = box.transcribe(np.frombuffer(data, "<f4").copy())
            say({"text": text} if text is not None else {"error": "too long for the encoder's graphs"})
        except Exception as e:
            say({"error": f"{type(e).__name__}: {e}"})
            return   # the NPU session may not recover in this process: the server starts another
    box.close()


main()
