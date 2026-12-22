"""Puck's voice on the Tiiny box's NPU, as a session kokoro-onnx accepts.

    from kokoro_npu import NpuVoice, NpuVoiceUnavailable
    try:
        k.sess = NpuVoice(k.sess)            # waits until the NPU voice is ready; raises NpuVoiceUnavailable if it can't be
        log.info("speech synthesis on %s", k.sess.name)
    except NpuVoiceUnavailable as e:
        log.warning("no NPU voice (%s): the processor speaks", e)
    ...
    k.sess.close()

Kokoro runs in a worker process with an environment of its own (ROOT/venv: torch and the NPU runtime, which Puck's
environment doesn't have): kokoro_box_worker.py, speaking Puck's kokoro_worker.py protocol. This module needs only
numpy and the standard library.

  - Construction starts the worker and waits for its {"ready": ...}. No NPU, a file or package missing, a graph that
    won't load, or no answer in LOAD_S: NpuVoiceUnavailable, and nothing is left running.
  - `name` says what loaded ("Tiiny NPU: decoder and vocoder, phrases up to 6.4 s (...), fp32 front ..., loaded in 9.8 s").
  - A phrase longer than the NPU's longest graph is finished by the processor inside the worker, from the same front
    (the int8 model's own decoder and vocoder): it is never computed twice.
  - If the worker fails or is late later on, `here` (the processor's session it replaced) speaks that phrase and every
    one after it until a new worker is ready (started in the background: after 5, 30, 120, then every 600 s).
  - `knobs` says whether a voice's "pitch" and "inflection" can be given to run() beside Kokoro's own inputs: the
    worker says so when it is ready. Puck asks before it gives them, and speaks such a voice with the processor's
    session if not.
  - Use it from one thread at a time (Puck's TTS pool has one)."""
import json
import logging
import os
import select
import struct
import subprocess
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

ROOT = "/data/puck/kokoro-npu"
LOAD_S = 180                       # loading and warming every graph takes ~10-20 s; a cold disk, more
LATE_S, LATE_PER_TOKEN_S = 3.0, 0.02   # 0.1-0.6 s on the NPU; a phrase past its graphs ~1-4 s on the processor
RETRY_S = (5, 30, 120, 600)
MAX_SAMPLES = 24000 * 120
MAX_ANSWER = 1 << 20


class NpuVoiceUnavailable(RuntimeError):
    """The NPU voice isn't there (not installed, no NPU, failed to load): speak with the processor."""


class _Failed(Exception):
    pass


class _Worker:
    def __init__(self, command, load_s):
        try:
            self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        except OSError as e:
            raise _Failed(f"couldn't start {command[0]}: {e}") from None
        try:
            message = self._message(time.monotonic() + load_s)
            if "error" in message:
                raise _Failed(str(message["error"])[:300])
            self.name = str(message.get("ready", "?"))
            self.knobs = message.get("knobs") is True     # it takes a voice's pitch and inflection
        except BaseException:
            self.stop()
            raise

    def _read(self, n, deadline):
        buf, fd = bytearray(), self.proc.stdout.fileno()
        while len(buf) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                raise _Failed("no answer in time")
            if not select.select([fd], [], [], left)[0]:
                continue
            chunk = os.read(fd, n - len(buf))
            if not chunk:
                raise _Failed(f"it ended (exit code {self.proc.poll()})")
            buf += chunk
        return bytes(buf)

    def _message(self, deadline):
        n = struct.unpack("<I", self._read(4, deadline))[0]
        if n > MAX_ANSWER:
            raise _Failed("nonsense instead of an answer")
        try:
            message = json.loads(self._read(n, deadline))
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise _Failed("nonsense instead of an answer")
        return message

    def speak(self, inputs):
        arrays = {name: np.ascontiguousarray(a) for name, a in inputs.items()}
        header = json.dumps({"inputs": {name: [a.dtype.str, list(a.shape)] for name, a in arrays.items()}}).encode()
        tokens = max((a.size for a in arrays.values() if a.dtype.kind in "iu"), default=0)
        deadline = time.monotonic() + LATE_S + LATE_PER_TOKEN_S * tokens
        try:
            self.proc.stdin.write(struct.pack("<I", len(header)) + header + b"".join(a.tobytes() for a in arrays.values()))
            self.proc.stdin.flush()
        except OSError as e:
            raise _Failed(f"it ended ({e})") from None
        message = self._message(deadline)
        if "error" in message:
            raise _Failed(str(message["error"])[:300])
        n = message.get("samples")
        if not isinstance(n, int) or not 0 <= n <= MAX_SAMPLES:
            raise _Failed("nonsense instead of an answer")
        return np.frombuffer(self._read(4 * n, deadline), "<f4")

    def stop(self):
        self.proc.kill()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:   # stuck in the driver: nothing more to be done from here
            log.error("the NPU voice's process can't be ended")
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass


class NpuVoice:
    def __init__(self, here=None, root: str = ROOT, front: str = "fp32", command: list[str] | None = None,
                 load_s: float = LOAD_S) -> None:
        """here: the processor's session this one replaces (it speaks when the NPU voice can't). front: "fp32"
        (the original's timing and intonation, ~50-100 ms more a phrase) or "int8" (as Puck's int8 model)."""
        self.here = here
        self.command = command or [f"{root}/venv/bin/python", f"{root}/kokoro_box_worker.py", root, front]
        missing = [p for p in self.command[:2] if not os.path.exists(p)]
        if missing:
            raise NpuVoiceUnavailable(f"not installed: no {missing[0]}")
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._failures = 0
        try:
            self.worker: _Worker | None = _Worker(self.command, load_s)
        except _Failed as e:
            raise NpuVoiceUnavailable(str(e)) from None
        self.name = self.worker.name
        self.loaded = True

    @property
    def knobs(self) -> bool:
        """Whether run() may be given "pitch" and "inflection" now: the worker's own word, while there is one."""
        worker = self.worker
        return worker is not None and worker.knobs

    # what kokoro-onnx reads from a session when a Kokoro is built from it (Puck builds it from the processor's)
    def get_inputs(self):
        return self.here.get_inputs()

    def get_outputs(self):
        return self.here.get_outputs()

    def run(self, names, inputs):
        """As onnxruntime's InferenceSession.run, for Kokoro's one output."""
        worker = self.worker
        if worker is not None:
            try:
                audio = worker.speak(inputs)
            except _Failed as e:
                self._lost(worker, e)
            else:
                self._failures = 0
                return [audio]
        if self.here is None:
            raise NpuVoiceUnavailable("the NPU voice is starting again")
        if not getattr(self.here, "knobs", False):      # a processor's session that knows only Kokoro's own inputs
            inputs = {name: a for name, a in inputs.items() if name not in ("pitch", "inflection")}
        return self.here.run(names, inputs)

    def _lost(self, worker, why):
        log.warning("the NPU voice failed (%s): the processor speaks until it is back", why)
        with self._lock:
            if self.worker is worker:
                self.worker = None
        worker.stop()
        self._failures += 1
        threading.Thread(target=self._again, name="npu-voice-start", daemon=True).start()

    def _again(self):
        while not self._closed.wait(RETRY_S[min(self._failures, len(RETRY_S)) - 1]):
            try:
                worker = _Worker(self.command, LOAD_S)
            except _Failed as e:
                self._failures += 1
                log.warning("the NPU voice didn't start again (%s)", e)
                continue
            with self._lock:
                if self._closed.is_set():
                    worker.stop()
                    return
                self.worker = worker
            log.info("speech synthesis on %s, again", worker.name)
            return

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            worker, self.worker = self.worker, None
        if worker is not None:
            worker.stop()


if __name__ == "__main__":      # python kokoro_npu.py [ROOT [fp32|int8]]: does it load, and how fast is one phrase?
    import sys
    t = time.monotonic()
    voice = NpuVoice(root=(sys.argv[1:] or [ROOT])[0], front=(sys.argv[2:] or ["fp32"])[0])
    print(f"ready in {time.monotonic() - t:.1f} s: {voice.name}")
    feed = {"tokens": np.array([[0, 50, 156, 86, 54, 0]], np.int64), "style": np.zeros((1, 256), np.float32),
            "speed": np.array([1.0], np.float32)}
    for _ in range(3):
        t = time.monotonic(); audio = voice.run(None, feed)[0]
        print(f"{len(audio)} samples in {1e3 * (time.monotonic() - t):.0f} ms")
    voice.close()
