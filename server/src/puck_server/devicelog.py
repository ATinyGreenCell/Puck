"""The puck's own log, mirrored over UDP by the firmware (boards/puck/remote_log.cc), written to
data/logs/puck.log, so the puck can be debugged without a USB cable:

    tail -f ~/puck/server/data/logs/puck.log

Lines worth seeing at a glance (wake word, timers, errors, reboots) also go to the server log.
What was said to it and what it said are left out (Puck's own log has them: tools/puck-log -f).

Anyone on the LAN can send to the port, so what's written is made harmless: every line carries the
sender's address, terminal escape sequences and control characters are removed (a fake "erase the
line above" can't hide anything in `tail -f`), lines are capped, the file is rotated at
MAX_BYTES (one old file kept), and the server log gets at most a few notable lines per second.
"""

import asyncio
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

log = logging.getLogger("puck.device")

PORT = 8001
MAX_BYTES = 5_000_000  # then puck.log -> puck.log.1 (one old file kept)
MAX_LINE = 2000        # characters kept per line
NOTABLE_PER_10S = 30   # lines copied to the server log per 10 s, at most
MAX_LINES = 200        # per datagram: the puck sends a few at a time...
MAX_DATAGRAM = 8192    # ...in one packet, and UDP allows 64 KB
# ANSI/VT escape sequences: CSI (colours, cursor moves, erase), OSC (window title...), and the rest.
_ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]?|\x9b[0-?]*[ -/]*[@-~]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")  # all but \t and \n
# What was heard, and each sentence as it is said, as the firmware writes them (application.cc). A deletion can't take a
# line out of this file, which is open and has no day on its lines: they aren't written into it (2026-12-22).
_WORDS = re.compile(r"(\bApplication: (?:>>|<<) ).+")
_NOTABLE = re.compile(r"CustomWakeWord|Wake word|PuckTimers|silenced|^E \(|Rebooting|rolling back|"
                      r"Not rebooting|not rebooting|RemoteLog|Ending the conversation")


def clean_lines(data: bytes) -> list[str]:
    """The printable lines of a datagram: no escape sequences or control characters."""
    text = _ESCAPES.sub("", data[:MAX_DATAGRAM].decode("utf-8", "replace"))
    text = _CONTROL.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n"))
    return [_WORDS.sub(r"\1...", line.rstrip()[:MAX_LINE]) for line in text.split("\n") if line.strip()][:MAX_LINES]


class DeviceLog(asyncio.DatagramProtocol):
    def __init__(self, path: Path, max_bytes: int = MAX_BYTES,
                 accept: Callable[[str], bool] | None = None,
                 watch: Callable[[str, str], None] | None = None) -> None:
        self.path, self.max_bytes, self.accept = path, max_bytes, accept
        # Called with (sender address, line) for every line, after it has been made harmless.
        # The hearing check reads the wake word's scores from here (wakecheck.py); a watcher that
        # raises is dropped rather than allowed to stop the log.
        self.watch = watch
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(path, "a", encoding="utf-8")
        self._closed = False
        self._notable: list[float] = []

    def _reopen(self) -> bool:
        """The log file open for appending (after a failed rotation, or a vanished directory)."""
        if not self._file.closed:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "a", encoding="utf-8")
            return True
        except OSError as e:
            log.warning("puck log file can't be opened: %s", e)
            return False

    def _rotate(self) -> None:
        self._file.close()
        try:
            self.path.replace(self.path.with_name(self.path.name + ".1"))
        except OSError as e:  # keep logging to the same file rather than stopping for good
            log.warning("puck log rotation failed: %s", e)
        self._reopen()

    def datagram_received(self, data: bytes, addr) -> None:
        if self._closed or (self.accept is not None and not self.accept(addr[0])):
            return
        lines = clean_lines(data)
        if not lines or not self._reopen():
            return
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        try:
            self._file.write("".join(f"{stamp} {addr[0]} {line}\n" for line in lines))
            self._file.flush()
            size = self._file.tell()
        except OSError as e:  # disk full: drop the line, keep the server running
            log.warning("puck log not written: %s", e)
            return
        if self.watch is not None:
            for line in lines:
                try:
                    self.watch(addr[0], line)
                except Exception:
                    log.exception("a device-log watcher failed: dropping it")
                    self.watch = None
                    break
        now = time.monotonic()
        self._notable = [t for t in self._notable if now - t < 10]
        for line in lines:   # (only the ones copied are counted: the rest of a flood costs nothing)
            if len(self._notable) >= NOTABLE_PER_10S:
                break
            if _NOTABLE.search(line):
                self._notable.append(now)
                log.info("%s", line)
        if size > self.max_bytes:
            self._rotate()

    def close(self) -> None:
        self._closed = True
        self._file.close()


async def start(path: Path, port: int = PORT,
                accept: Callable[[str], bool] | None = None,
                watch: Callable[[str, str], None] | None = None
                ) -> tuple[asyncio.DatagramTransport, DeviceLog]:
    loop = asyncio.get_running_loop()
    return await loop.create_datagram_endpoint(lambda: DeviceLog(path, accept=accept, watch=watch),
                                               local_addr=("0.0.0.0", port))
