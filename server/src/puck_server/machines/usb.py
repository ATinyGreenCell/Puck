"""USB devices Puck drives, as plain transfers (bulk, control), wherever the device is plugged in.

- `LocalUsb`: plugged into the machine this runs on, through libusb (pyusb): the NanoDrop on the laptop, or a
  software stick (softstick.py) serving it to Puck from there.
- `sticks.StickUsb`: plugged into a Puck stick on the network, which does each transfer and sends back the bytes.

A driver (nanodrop.py) is written once against `Transport` and runs on either. Everything here blocks: drivers run
in a worker thread (asyncio.to_thread), never on the event loop.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)

DEVICE = re.compile(r"([0-9a-f]{4}):([0-9a-f]{4})")


class UsbError(Exception):
    """A transfer that didn't happen: say what, never raise past the driver. ran: of a run, what went well before it."""
    ran: "Ran | None" = None


class Timeout(UsbError):
    pass


class Gone(UsbError):
    """The device, or the stick it hangs off, isn't there (unplugged, offline, never seen)."""


def device_id(text: str) -> tuple[int, int]:
    """"2457:1002" -> (0x2457, 0x1002); ValueError for anything else."""
    m = DEVICE.fullmatch(str(text).strip().lower())
    if not m:
        raise ValueError(f"not a USB vendor:product pair: {text!r}")
    return int(m[1], 16), int(m[2], 16)


RUN_WRITE_MS = 200     # each write in a run has this long (on a stick too: link.c)


@dataclass
class Ran:
    """A run: what each of its reads got, and when each step was over, in seconds from the start of the first."""
    reads: list[bytes] = field(default_factory=list)
    at: list[float] = field(default_factory=list)


class Transport(Protocol):
    def open(self) -> None: ...   # again, one that left and came back by itself: Gone until it is there
    def write(self, ep: int, data: bytes, timeout_ms: int = 1000) -> int: ...
    def read(self, ep: int, size: int, timeout_ms: int = 1000) -> bytes: ...
    def run(self, steps: list[tuple]) -> Ran: ...   # what has to be timed, done beside the device: ("write", ep, data),
    #                                                 ("wait", seconds) and ("read", ep, size, timeout_ms), one after another
    guards_lamp: bool    # True where something between here and the instrument sees to a NanoDrop's lamp by itself
    #                      (a stick does; a device on this computer's own USB has only the driver: nanodrop.py)
    def clear_halt(self, ep: int) -> None: ...
    def reset(self) -> None: ...
    def close(self) -> None: ...


def run_steps(link: Transport, steps: list[tuple], clock=time.perf_counter, sleep=time.sleep) -> Ran:
    """A run, on a link in this process. The first step that fails ends it."""
    ran, start = Ran(), clock()
    try:
        for what, *args in steps:
            if what == "write":
                link.write(*args, RUN_WRITE_MS)
            elif what == "read":
                ran.reads.append(link.read(*args))
            else:
                until = clock() + args[0]
                while (left := until - clock()) > 1e-6:
                    sleep(left - 0.002 if left > 0.003 else left if left < 0.0002 else 0.0002)   # (one ends late)
            ran.at.append(clock() - start)
    except UsbError as e:
        e.ran = ran
        raise
    return ran


def _usb():
    try:
        import usb.core   # noqa: F401 -- pyusb: only where a device is plugged in
        import usb.util   # noqa: F401
    except ImportError as e:
        raise UsbError("pyusb isn't installed here") from e
    return usb


def _find(usb, vid: int, pid: int) -> list:
    """The devices with this vendor:product. pyusb says it has no backend (libusb) with a ValueError, which the
    NanoDrop's driver and a stick took for something else: "I couldn't reach the NanoDrop", "a request it couldn't
    read" (the review, 2026-12-21). It is said as what it is."""
    try:
        return list(usb.core.find(find_all=True, idVendor=vid, idProduct=pid) or ())
    except usb.core.NoBackendError as e:
        raise UsbError("the computer it's plugged into has no USB library (libusb) installed") from e


def plugged_in(allowed: list[tuple[int, int]]) -> list[dict]:
    """The allowed devices plugged into this machine: [{"dev": "2457:1002", "serial": ..., "product": ...}]. Never
    any other device (a laptop's keyboard, its camera): what a stick reports is only what it was told to serve."""
    usb = _usb()
    found = []
    for vid, pid in allowed:
        for d in _find(usb, vid, pid):
            found.append({"dev": f"{vid:04x}:{pid:04x}", "bus": int(getattr(d, "bus", 0) or 0),
                          "address": int(getattr(d, "address", 0) or 0),
                          "serial": _string(d, "serial_number"), "product": _string(d, "product")})
    return found


def _string(d, name: str) -> str:
    try:
        return str(getattr(d, name) or "")[:64]
    except Exception:  # noqa: BLE001 -- a string descriptor it won't give (no permission, no such string)
        return ""


class LocalUsb:
    guards_lamp = False

    """One device on this machine's USB, by vendor:product (the first one, or the one with this serial)."""

    def __init__(self, vid: int, pid: int, serial: str = "") -> None:
        self._usb = _usb()
        self.vid, self.pid, self.serial = vid, pid, serial
        self.dev = None
        self.open()

    def open(self) -> None:
        usb = self._usb
        if self.dev is not None:
            self.close()
        devices = _find(usb, self.vid, self.pid)
        if self.serial:
            devices = [d for d in devices if _string(d, "serial_number") == self.serial]
        if not devices:
            raise Gone(f"no {self.vid:04x}:{self.pid:04x} plugged in")
        self.dev = devices[0]
        try:
            try:
                if self.dev.is_kernel_driver_active(0):
                    self.dev.detach_kernel_driver(0)
            except (NotImplementedError, usb.core.USBError):
                pass
            try:
                self.dev.get_active_configuration()
            except usb.core.USBError:
                self.dev.set_configuration()
            usb.util.claim_interface(self.dev, 0)
        except usb.core.USBError as e:
            raise UsbError(self._why(e)) from e

    def _why(self, e: Exception) -> str:
        errno = getattr(e, "errno", None)
        if errno == 13:
            return "the computer it's plugged into won't let me open it yet (it needs a udev rule)"
        if errno == 19:
            return "the device was unplugged"
        return f"{type(e).__name__}: {e}"

    def _do(self, call, *args):
        usb = self._usb
        try:
            return call(*args)
        except usb.core.USBTimeoutError as e:
            raise Timeout("no answer in time") from e
        except usb.core.USBError as e:
            if getattr(e, "errno", None) in (19, 5):   # ENODEV, EIO: gone
                raise Gone(self._why(e)) from e
            raise UsbError(self._why(e)) from e

    def write(self, ep: int, data: bytes, timeout_ms: int = 1000) -> int:
        return int(self._do(self.dev.write, ep, bytes(data), timeout_ms))

    def read(self, ep: int, size: int, timeout_ms: int = 1000) -> bytes:
        return bytes(self._do(self.dev.read, ep, size, timeout_ms))

    def run(self, steps: list[tuple]) -> Ran:
        return run_steps(self, steps)

    def clear_halt(self, ep: int) -> None:
        self._do(self.dev.clear_halt, ep)

    def reset(self) -> None:
        self._do(self.dev.reset)

    def close(self) -> None:
        try:
            self._usb.util.release_interface(self.dev, 0)
        except Exception:  # noqa: BLE001 -- closing: nothing left to say
            pass
        try:
            self._usb.util.dispose_resources(self.dev)
        except Exception:  # noqa: BLE001
            pass
