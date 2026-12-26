"""A model on the graphics card, in a process and an environment of its own (.venv-cohere: CUDA and what needs
it are large, and whatever goes wrong with a GPU must not take Puck's server with it), and keeping one running.

What runs there is never needed: cohere.py (hearing) and voice_card.py (speaking) do the same work on this
machine's processor while it loads, when it fails or takes too long, and where there is no card at all."""

import glob
import json
import logging
import os
import struct
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from pathlib import Path

from .config import SERVER_ROOT

log = logging.getLogger(__name__)

PYTHON = SERVER_ROOT / ".venv-cohere" / "bin" / "python"
LOAD_S = 180                    # from a cold disk, then onto the card
RETRY_S = (5, 30, 120, 600)     # after a failure, then again and again
MAX_ANSWER = 1 << 20


def with_cuda(python: str) -> dict[str, str]:
    """The environment for a process of that Python: where its CUDA libraries are (pip puts them in folders
    that only torch looks in by itself)."""
    found = glob.glob(str(Path(python).parent.parent / "lib" / "python3*" / "site-packages" / "nvidia" / "*" / "lib"))
    return {**os.environ, "LD_LIBRARY_PATH": ":".join([*found, os.environ.get("LD_LIBRARY_PATH", "")]).strip(":")}


class Failed(Exception):
    pass


class Worker:
    """One process on the card. On its stdin a request, on its stdout a length in bytes and then JSON,
    {"ready": name} first of all. Used from one thread at a time."""

    def __init__(self, command: list[str], begun: Callable[["Worker"], None] | None = None) -> None:
        """begun: given it as soon as it runs, long before it is ready."""
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=with_cuda(command[0]))
        self.reader = ThreadPoolExecutor(1, thread_name_prefix="card")
        try:
            if begun is not None:
                begun(self)
            self.name = str(self._answer(LOAD_S).get("ready", "?"))
        except BaseException:
            self.stop()
            raise

    def _read(self, n: int) -> bytes:
        data = self.proc.stdout.read(n)
        if len(data) != n:
            raise Failed(f"it ended (exit code {self.proc.poll()})")
        return data

    def _message(self) -> dict:
        n = struct.unpack("<I", self._read(4))[0]
        if n > MAX_ANSWER:
            raise Failed("nonsense instead of an answer")
        try:
            message = json.loads(self._read(n))
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise Failed("nonsense instead of an answer")
        return message

    def _answer(self, limit_s: float) -> dict:
        try:
            message = self.reader.submit(self._message).result(limit_s)
        except Late:
            raise Failed(f"no answer in {limit_s:.1f} s") from None
        if "error" in message:
            raise Failed(str(message["error"])[:300])
        return message

    def exchange(self, request: bytes, limit_s: float, answer=None) -> Callable[[], object]:
        """Hand it a request; what comes back waits for the answer (and raises Failed). `answer`: how the
        answer is read, when it is more than a message."""
        started = time.monotonic()

        def both():   # writing can block too, on a process that has stopped reading
            try:
                self.proc.stdin.write(request)
                self.proc.stdin.flush()
            except OSError as e:
                raise Failed(f"it ended ({e})") from None
            return (answer or self._message)()
        coming = self.reader.submit(both)

        def wait():
            try:
                return coming.result(max(0.0, started + limit_s - time.monotonic()))
            except Late:
                raise Failed(f"no answer in {limit_s:.1f} s") from None
        return wait

    def stop(self) -> None:
        self.proc.kill()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:   # stuck in the driver: nothing more to be done from here
            log.error("the process on the graphics card can't be ended")
        self.reader.shutdown(wait=False)
        for pipe in (self.proc.stdin, self.proc.stdout):
            try:
                pipe.close()
            except OSError:
                pass


class Kept:
    """One worker, started in the background and started again whenever it fails."""

    what, otherwise = "it", "without it"   # for the log: "Cohere", "hearing with Parakeet alone"

    def __init__(self, command: list[str], after: Callable[[], bool] | None = None) -> None:
        """after: not before this is true (or a minute has gone by): another one has first call on the card."""
        self.command = command
        self.worker: Worker | None = None
        self._starting: Worker | None = None
        self.trouble: str | None = "still starting"   # why it isn't there, or None
        self._after = after
        self._failures = 0
        self._closed = threading.Event()
        self._lock = threading.Lock()

    def up(self, worker: Worker, took_s: float) -> None:
        """It is ready: for the log."""

    def _begun(self, worker: Worker) -> None:
        with self._lock:
            if self._closed.is_set():
                raise Failed("closed meanwhile")
            self._starting = worker

    def _start(self, after: Worker | None = None) -> None:
        threading.Thread(target=self._keep_trying, args=(after,), name="card-start", daemon=True).start()

    def _keep_trying(self, after: Worker | None = None) -> None:
        if after is not None:
            after.stop()   # first: the card has no room for two
        until = time.monotonic() + 60
        while self._after is not None and not self._after() and time.monotonic() < until and not self._closed.wait(0.2):
            pass
        while not self._closed.is_set():
            if self._failures:
                self._closed.wait(RETRY_S[min(self._failures, len(RETRY_S)) - 1])
                if self._closed.is_set():
                    return
            t = time.monotonic()
            try:
                worker = Worker(self.command, self._begun)
            except Exception as e:   # also: no such program, no memory
                if self._closed.is_set():
                    return
                self._failures += 1
                self.trouble = str(e)
                log.warning("%s didn't start (%s): %s", self.what, e, self.otherwise)
                continue
            with self._lock:
                if self._closed.is_set():
                    worker.stop()
                    return
                self.worker, self._starting, self.trouble = worker, None, None
            self.up(worker, time.monotonic() - t)
            return

    def _lost(self, worker: Worker, why: Exception) -> None:
        log.warning("%s failed (%s): %s, and starting it again", self.what, why, self.otherwise)
        with self._lock:
            self.worker, self.trouble = None, str(why)
        self._failures += 1
        self._start(after=worker)   # (stopped over there: somebody is waiting)

    def close(self) -> None:
        """Ended, and one that is still starting too: Python waits for the thread that reads from it, so Puck's own restart took
        as long as the model did to load, with every door closed (a review, 2026-12-26)."""
        self._closed.set()
        with self._lock:
            both, self.worker, self._starting = (self.worker, self._starting), None, None
        for worker in both:
            if worker is not None:
                worker.stop()
