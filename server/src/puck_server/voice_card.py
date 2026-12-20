"""Speaking with the graphics card: the same Kokoro, the same sound, in a quarter of the time (0.1 s for the
first words of an answer instead of 0.4, 2026-12-17). It stands in for the model session inside kokoro_onnx,
so phonemes, voices and everything after them stay where they were.

It is never needed: while it loads, for a phrase it can't do, when it fails or takes too long, and where there
is no card, this machine's processor speaks, as it always did."""

import json
import logging
import struct
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .card import PYTHON, Failed, Kept, Worker

log = logging.getLogger(__name__)

WORKER = Path(__file__).with_name("kokoro_worker.py")
LATE_S, LATE_PER_PIECE_S = 1.0, 0.01   # it takes 0.1 to 0.5 s; a phrase has 20 to 200 pieces of sound (tokens)
MAX_SAMPLES = 24000 * 120


class CardVoice(Kept):
    what, otherwise = "The voice on the graphics card", "speaking with the processor"

    def __init__(self, here, model: Path, after: Callable[[], bool] | None = None,
                 command: list[str] | None = None) -> None:
        """here: the session on this machine's processor. after: see Kept (hearing comes first)."""
        super().__init__(command or [str(PYTHON), str(WORKER), str(model)], after)
        self.here = here
        self._start()

    def up(self, worker: Worker, took_s: float) -> None:
        log.info("speech synthesis on %s ready in %.1fs", worker.name, took_s)

    def run(self, names, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        """As onnxruntime's InferenceSession.run, for Kokoro's one output."""
        worker = self.worker
        if worker is not None:
            try:
                audio = self._on_the_card(worker, inputs)
            except Failed as e:
                self._lost(worker, e)
            except RuntimeError:   # closed this moment: the server is stopping
                pass
            else:
                self._failures = 0
                if audio is not None:
                    return [audio]
        return self.here.run(names, inputs)

    @staticmethod
    def _on_the_card(worker: Worker, inputs: dict[str, np.ndarray]) -> np.ndarray | None:
        arrays = {name: np.ascontiguousarray(a) for name, a in inputs.items()}
        header = json.dumps({"inputs": {name: [a.dtype.str, list(a.shape)] for name, a in arrays.items()}}).encode()
        request = struct.pack("<I", len(header)) + header + b"".join(a.tobytes() for a in arrays.values())

        def answer() -> tuple[dict, bytes]:
            message = worker._message()
            n = message.get("samples", 0)
            if not isinstance(n, int) or not 0 <= n <= MAX_SAMPLES:
                raise Failed("nonsense instead of an answer")
            return message, worker._read(4 * n)
        pieces = max((a.size for name, a in arrays.items() if a.dtype.kind in "iu"), default=0)
        message, data = worker.exchange(request, LATE_S + LATE_PER_PIECE_S * pieces, answer)()
        if "error" in message:
            raise Failed(str(message["error"])[:300])
        if not data:
            log.info("the card couldn't do that phrase (%s): the processor does", str(message.get("refused"))[:120])
            return None
        return np.frombuffer(data, "<f4")
