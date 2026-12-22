"""Kokoro on the Tiiny box's NPU (kokoro_box.py), as a process of its own that speaks Puck's kokoro_worker.py protocol,
so the server can start it the way it starts its other workers:

    /data/puck/kokoro-npu/venv/bin/python /data/puck/kokoro-npu/kokoro_box_worker.py /data/puck/kokoro-npu [fp32|int8]

On stdin: a length in bytes (4 bytes, little-endian), then JSON {"inputs": {name: [dtype, shape]}}, then each input's
bytes in that order (Kokoro's tokens, style and speed; and a voice's pitch and inflection, when it has them). On
stdout: a length, then JSON: {"samples": n} followed by n float32 at 24 kHz, or {"error": why}, after which it ends.
One {"ready": what loaded, "knobs": true} or {"error": why} first ("knobs": it takes pitch and inflection).
It ends when its stdin does. Every phrase gets an answer: one past the NPU's longest graph is finished by the
processor in here (from the same front), never handed back. Nothing here imports puck_server."""
import json
import os
import struct
import sys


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
        import numpy as np
        here = os.path.dirname(os.path.abspath(__file__))
        sys.path[:0] = [here, os.path.join(here, "src")]   # (kokoro_box, and the NPU runtime's tiiny_example beside it)
        from kokoro_box import BoxVoice
        voice = BoxVoice(sys.argv[1], front=(sys.argv[2:] or ["fp32"])[0])
    except Exception as e:
        say({"error": f"{type(e).__name__}: {e}"[:300]})
        return
    say({"ready": voice.describe(), "knobs": True})
    while True:
        header = json.loads(read(struct.unpack("<I", read(4))[0]))
        inputs = {}
        for name, (dtype, shape) in header["inputs"].items():
            kind = np.dtype(dtype)
            inputs[name] = np.frombuffer(read(kind.itemsize * int(np.prod(shape))), kind).reshape(shape)
        try:
            audio = np.asarray(voice.run(None, inputs)[0], np.float32).ravel()
        except Exception as e:
            say({"error": f"{type(e).__name__}: {e}"[:300]})
            return   # the NPU session may not recover in this process: the server starts another
        say({"samples": len(audio)}, audio.tobytes())


main()
