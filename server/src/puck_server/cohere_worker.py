"""Cohere Transcribe 2 on the graphics card, in a process and an environment of its own (cohere.py
starts it): torch is large, and whatever goes wrong with a GPU must not take Puck's server with it.

    .venv-cohere/bin/python cohere_worker.py MODEL_DIR

On stdin: a length in samples (4 bytes, little-endian), then that many float32 samples at 16 kHz. On
stdout: a length in bytes, then JSON, {"text": ...} or {"error": ...}; one {"ready": ...} first. It ends
when its stdin does, with the server. Nothing here imports puck_server."""

import json
import os
import struct
import sys

RATE = 16000


def main() -> None:
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)   # whatever a library prints goes to the log, not in between the answers

    def say(message: dict) -> None:
        data = json.dumps(message).encode()
        out.write(struct.pack("<I", len(data)) + data)
        out.flush()

    try:
        os.environ.update(HF_HUB_OFFLINE="1",   # everything is on disk: it never asks anyone for anything
                          HF_HUB_DISABLE_PROGRESS_BARS="1", TRANSFORMERS_VERBOSITY="error", TQDM_DISABLE="1")
        import numpy as np
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
        if not torch.cuda.is_available():
            raise RuntimeError("no graphics card to run on")
        processor = AutoProcessor.from_pretrained(sys.argv[1], local_files_only=True)
        model = AutoModelForSpeechSeq2Seq.from_pretrained(sys.argv[1], dtype=torch.float16,
                                                          local_files_only=True).to("cuda").eval()

        def transcribe(audio) -> str:
            with torch.inference_mode():
                x = processor.apply_transcription_request(audio, language="en").to(model.device, dtype=model.dtype)
                # nobody says ten tokens a second for long: an end to it if it ever repeats itself
                ids = model.generate(**x, max_new_tokens=min(440, 32 + 10 * len(audio) // RATE))
                text = processor.decode(ids, skip_special_tokens=True, audio_chunk_index=x["audio_chunk_index"])
            return (text[0] if isinstance(text, list) else text).strip()

        for seconds in (1, 3, 8):   # the first run at a new length is slow
            transcribe(np.random.default_rng(0).normal(0, 1e-3, seconds * RATE).astype(np.float32))
    except Exception as e:
        say({"error": f"{type(e).__name__}: {e}"})
        return
    say({"ready": torch.cuda.get_device_name()})
    while len(head := sys.stdin.buffer.read(4)) == 4:
        data = sys.stdin.buffer.read(4 * struct.unpack("<I", head)[0])
        try:
            say({"text": transcribe(np.frombuffer(data, "<f4").copy())})
        except Exception as e:
            say({"error": f"{type(e).__name__}: {e}"})
            return   # the card may not recover in this process: the server starts another


main()
