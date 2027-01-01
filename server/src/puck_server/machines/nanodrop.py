"""The NanoDrop ND-1000: blank it, measure a sample, and what the spectrum says (DNA, RNA, ssDNA).

On the USB it is an Ocean Optics USB2000 (2457:1002) running NanoDrop's own firmware. Its protocol was worked out and
published by others (open-teched-nanodrop, WUR Open Science & Education; PyLabRobot's nanodrop_1000 backend, 2026).
This is Puck's own implementation of what they found:

    OUT 0x02 commands, IN 0x87 text replies, IN 0x82 spectra
    0x08 wake (it answers with its serial number); 0x01 initialise (no reply, and it queues a spectrum by itself);
    0x05 N: slot N of its memory, as text after the reply's two first bytes (1-4: the wavelength cubic c0..c3 in nm by
    pixel, 5 stray light, 14-16 its order, grating, filter and slit); 0x02 LO HI: integration time in ms, little-endian
    (3..65535); 0x03 FF|00 lamp on|off; 0x0F FF|00 the arm's magnet down|up; 0x09: one spectrum, 4096 bytes in 64-byte
    packets, each 128 bytes the low bytes of 64 pixels then their high bytes: 2048 pixels, 0-24 optically black;
    0xFE: how it is, 16 bytes -- the pixels (0x0800) and the integration time, both high byte first, and whether its
    lamp is lit. Measured on an ND-1000, 2026-12-21 and 23.

    Never sent: 0x06 (write information), 0x07 (write serial), 0x69 (write I2C), or anything unknown. Those overwrite
    the memory its calibration lives in, and nobody could give that back. A Puck stick refuses them too (stick/main/
    nanodrop.c), and that is the list.

What Puck adds to theirs: a dark scan beside every lit one; absorbance normalised to 340 nm and scaled to a 10 mm path,
as the NanoDrop's own software reports it; and a blank kept on disk, so a restart between blank and sample loses
nothing.

The lamp. It is a xenon flash lamp, and it is next to impossible to replace, so it is lit for as little as there is any
use in. It doesn't glow: it flashes, about every ten milliseconds while it is lit (the first at 8 ms, the second by 20,
then one about every 9: measured). A measurement needs one or two of those, not the seconds of flashing the NanoDrop's
own software uses. And the instrument comes off its USB when it is read from while the lamp flashes -- four times in
four, against not once in nine bursts with nothing read (2026-12-23) -- and stays lit until it is back.

So a scan is a `run`: the stick does the steps beside the instrument, timed to the microsecond (sticks.py, stick/main/
usb_dev.c), and the lamp is lit for the one flash in the middle of it and out again before anything is read. Each
exposure comes with the dark scan before it and another after it: the one after shows by its own light whether the lamp
really went out, and catches a flash that fell in the wrong integration. Through a stick it is all held to that
whatever Puck asks: it is lit in a run that puts it out again within half a second, or not at all.

The detector integrates all the time, one integration after another. 0x09 marks the one in progress and gives it at its
end, and keeps it until it is fetched. So the flash is placed in the middle of the integration that 0x09 marked, which
is known from when the scan before it was delivered.

    A(λ) = -log10((S - Ds) / (B - Db)), averaged over ±1 nm; A10(λ) = (A(λ) - A(340)) x 10 / path_mm
    ng/µL = A10(260) x 50 (dsDNA), 40 (RNA), 33 (ssDNA)

The paths, and how a reading picks one (as the NanoDrop's own software does, 2026-12-21): with the arm's magnet
released the arm rests on its stop and the light crosses 1 mm of sample; with it engaged (0x0F FF), the short path
(Thermo's 0.2 mm). Every act presses the arm down first and lets it up again, so that the drop wets both ends and is
drawn out into a column: at 1 mm a small one may not reach the upper end by itself. A blank is taken at both. A sample
is read at 1 mm first, and that reading stands while it is in range: A260 at most 1.0 there (about 500 ng/µL of dsDNA),
with at least 5% of the blank's light left at 260 nm. Otherwise it is read at the short path, good to about
3,700 ng/µL (A260 1.5 there; more: dilute).

The short path's length is not taken on trust. On one ND-1000 the same drop absorbed 4.4 times as much at
1 mm as at the short path (260 and 280 nm, a midiprep), not the nominal 5: worked out as 0.2 mm, a reading would
jump about 12% where the paths change over. So every sample in range at both (A260 0.3-1.0 at 1 mm) is read at both,
and their ratio kept (instruments/<id>/paths.json); the short path is 1 mm over the median of those, once there are
three, and over 5 until then. The 1 mm path is the reference, as Thermo calibrates it.
(The first readings were worked out at 1 mm from exposures taken at the short path: about a fifth of the truth.)
"""

from __future__ import annotations

import base64
import json
import logging
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from . import Machine, Reading, assays, panel
from .kinds import NTH, Kind
from .usb import Gone, Timeout, Transport, UsbError, device_id, plugged_in

log = logging.getLogger(__name__)

VID, PID = 0x2457, 0x1002
EP_CMD, EP_DATA, EP_TEXT = 0x02, 0x82, 0x87
PIXELS = 2048
FIRST_LIT = 26            # pixels before this are optically black, or next to it
FULL = 4095               # 12-bit counts
READ_SIZE = 4160          # a spectrum's read: 65 packets of 64 bytes, for its 4097 (the last one short, and the end)
SETTLE_S = 0.2            # after the arm changes, before a scan (theirs)
PRESS_S = 0.4             # the arm held down on the drop at the start of an act...
DRAW_S = 0.4              # ...and up again, before the first scan at 1 mm
BACK_S = 5.0              # one that drops off its USB in the middle of an act is waited for this long
MISHAPS = 3               # and an act goes on after this many of those, or of scans that went wrong
SCAN_TRIES = 3            # one scan, asked for again after a mishap, this often in a row
LAMP_TRIES = 3            # and an instrument whose lamp is lit told to put it out this often, a reset in between
INTEGRATION_RANGE = (3, 65535)      # what it takes (ms)
READOUT_MS = 22           # from the end of an integration to the whole spectrum being here (measured: 22)
# How long to hold the lamp on for so many flashes. The lamp does not flash on an exact clock: a hold that ends near
# where a flash is due gives one flash on one scan and the next number on the next. Measured on an ND-1000
# (2026-12-23), the light at 260 nm comes in clean steps -- 465 counts for the first flash, about 240 for
# each one after it -- and only these holds gave the same count three times out of three:
#
#     hold    10    13    15    18    21  [23]  [25]    28  [31]    37  ms
#     flashes 0/1   0/1   0/1   1/2   1/2    2     2   2/3     3   3/4
#
# So those are the holds used. One flash alone cannot be had: no hold gives exactly one every time, and 15 ms -- which
# an earlier burst had suggested -- gave no flash at all in one scan of three. A scan with no light in it would read as
# an absorbance of nothing at all.
FLASH_MS = {2: 24, 3: 31}
ENOUGH = 500              # counts above the dark at the brightest of 230-300 nm: fewer, and it is flashed more often
ODD_SCAN = 0.12           # a lit scan this far from the middle one caught another flash than the rest: left out
LEAST_SCANS = 3           # ...as long as this many are left
MARGIN_MS = 12            # the least room for it at each end of the integration it has to fall inside
EXPOSE_MS = 100           # the integration a lit scan uses: long enough for that, short enough to be quick
DARK_MS = 100             # ...and what a dark scan uses when nothing else is asked for
LEAK_BAND = (450.0, 520.0)   # where the lamp is brightest and nothing in a sample takes any: there its light is seen
LEAK_COUNTS = 25.0        # more than this above the dark before it, in the dark after: some of the flash fell in it
BLACK = slice(2, 24)      # optically black: what the detector gives without light, in every scan (235 counts at
                          # 3 ms, 240 at 400: measured)
ROOM_NM = (500.0, 700.0)  # with the arm up the detector looks out into the room: its light is seen here, the lamp out...
ROOM_COUNTS = 25.0        # ...as more counts than this above the detector's floor in EXPOSE_MS. With the arm down there
                          # were 2 to 4 of them in every reading kept (five, over two days: measured)
NO_LIGHT = 60             # fewer counts than this above the dark at 260 nm is no light at all
WINDOW_NM = 1.0           # a wavelength's absorbance: the mean over ±1 nm (about 6 pixels)
BASELINE_NM = 340.0
SEEN_AT = (260.0, BASELINE_NM, 450.0, 600.0, 700.0)   # no sample takes all of the lamp's light at every one of these
CURVE_NM = (220, 350)     # what the NanoDrop shows for nucleic acids
BLANK_FOR_S = 30 * 60     # an older blank isn't used: blank again
SCANS = 5                 # pairs averaged for one exposure (one flash varies by 1-2% per pixel in the UV)
UV_FLASHES = 2            # what a reading is taken with: 705 counts at 260 nm, and 484 nm just short of saturating
FACTORS = {"dsdna": 50.0, "rna": 40.0, "ssdna": 33.0}
FACTOR_RANGE = (15.0, 150.0)   # what one of their own may be ("other": the manual's)
SAID = {"dsdna": "double-stranded DNA", "rna": "RNA", "ssdna": "single-stranded DNA", "other": "nucleic acid"}
SHORT = {"dsdna": "dsDNA", "rna": "RNA", "ssdna": "ssDNA", "other": "nucleic acid"}
ACT_KINDS = {"measure": "dsdna", "measure_rna": "rna", "measure_ssdna": "ssdna"}
# A pedestal with nothing left on it reads as its own blank. Thermo's own acceptance for that ("Troubleshooting", the
# blanking cycle): a re-measured blank "should be a spectrum that varies no more than 0.050 A (10mm absorbance
# equivalent)" and the pedestal is wiped and tried again "until the spectrum is within 0.005 A (1mm path)".
CLEAN_A = 0.050           # at 10 mm: at or under this, the pedestal is clean
CLEAN_AT = (230.0, 260.0, 280.0)   # where carryover shows: salts and organics, nucleic acid, protein
CLEAN_SCANS = 10          # a check averages this many pairs: with five, a clean pedestal read over the limit on noise
CLEAN_FLAT = (315.0, 345.0)   # nothing absorbs here, so what the absorbance does across it is this check's own noise
RELEASED_PATH_MM = 1.0    # the magnet released, the arm on its stop: Thermo's 1 mm, the reference
NOMINAL_RATIO = 5.0       # 1 mm over the short path as Thermo gives them (0.2 mm): until three ratios are measured
USE_1MM_UP_TO = 1.0       # A260 at 1 mm, baseline off, above this (~500 ng/µL dsDNA): read at the short path
MIN_LIGHT_SHARE = 0.05    # at 1 mm, less of the blank's light than this left at 260 nm: too dark to trust
NO_LIGHT_SHARE = 0.03     # less than this left at 340 nm, where no nucleic acid takes any: the arm is up, or no flash
CALIBRATE_FROM = 0.3      # A260 at 1 mm from this up: both paths are read, and their ratio kept
RATIO_RANGE = (3.0, 7.0)  # a ratio outside this is a bad pair of readings, not the paths
RATIOS_KEPT = 25
RATIOS_TRUSTED = 3        # measured ratios before their median replaces the nominal one
RATIOS_ENOUGH = 10        # ...and with so many, the lamp isn't flashed any more only to measure another
TOO_STRONG_A = 1.5        # A260 at the short path above this: past what it reads well (dilute)
TOO_WEAK_NG = 2.0         # dsDNA ng/µL below this is noise on an ND-1000
ND_SPECTRUM = 4096        # its bytes, and then one more, 0x69, in a packet of its own
FLASHES_IN = {ms: n for n, ms in FLASH_MS.items()}
# What a stick does with it if its connection to Puck ends in the middle of an act: lamp off and arm up (sticks.py,
# "lost"). It looks after the lamp by itself besides, and resets it if that is what it takes.
OFF = (b"\x03\x00", b"\x0f\x00")
LOST = {"write": [[EP_CMD, base64.b64encode(data).decode()] for data in OFF]}


class NanoDropError(Exception):
    """Said to the user as it is: what went wrong, in a sentence."""


class ArmUp(NanoDropError):
    """The room's light reaches the detector, so the arm isn't down: seen with the lamp out, before it is flashed at all,
    and in the dark half of every scan."""


# ---- the instrument ----

@dataclass
class Exposure:
    """What a reading stands on: the mean of `scans` pairs, each one dark scan and one lit scan of the same integration,
    with the lamp flashed in the middle of the lit one and out again before either was read."""
    dark: np.ndarray
    lit: np.ndarray
    integration_ms: int
    flashes: int                  # in each lit scan
    scans: int = 1
    spread: float = 0.0           # how much the lit scans differed from one another at the brightest (a fraction)
    lamp_s: float = 0.0           # how long the lamp was lit in all for it
    full: np.ndarray | None = None   # pixels that were at the top of the counts in any of its scans: not to be read
    dropped: int = 0              # scans left out because they caught another number of flashes than the rest

    @property
    def light(self) -> np.ndarray:
        return self.lit - self.dark


class ND1000:
    """One act on the instrument: setup(), press(), then exposures -- blank(), sample(), spectrum(), look() -- and
    close(). The lamp is lit only inside a scan, for one or two flashes, and never while anything is read."""

    def __init__(self, link: Transport, job: "panel.Job | None" = None) -> None:
        self.link = link
        self.job = job or panel.Job("", "")     # how far it is, and whether they want it stopped (panel.py)
        self.window = (0.0, 1.0)                # how much of the act the next exposure is, for that
        self.on_scan: Callable | None = None    # shown each scan as it comes, dark and lit
        self.careful = False                    # the arm was looked for, and was down (room_light)
        self.coeffs: list[float] | None = None
        self.integration_ms = 0                 # as it was last told, 0 for not yet
        self.magnet = False
        self.mishaps = 0
        self.left = False                       # it dropped off its USB, and didn't come back
        self.lamp_s = 0.0                       # how long its lamp was lit in this act, as asked for
        self.flashes = self.bursts = 0          # and how often it flashed, in how many goes
        self.leaks = 0                          # scans thrown away because the lamp's light wasn't all in them
        self.out: bool | None = None            # the lamp, as the instrument last said (close())

    # -- talking to it --

    def _cmd(self, *data: int) -> None:
        self.link.write(EP_CMD, bytes(data), 1000)

    def _drain(self, ep: int, size: int = READ_SIZE) -> int:
        """Read until nothing more comes: whatever a scan that went wrong, or 0x01, left queued. How much."""
        drained = 0
        for _ in range(66):
            try:
                got = self.link.read(ep, size, 50)
            except Timeout:
                break
            if not got:
                break
            drained += len(got)
        return drained

    def _wake(self) -> None:
        """Only ever with the lamp known to be out: reading a spectrum while it flashes is what takes it off the bus."""
        for ep in (EP_CMD, EP_DATA, EP_TEXT):
            try:
                self.link.clear_halt(ep)
            except Gone:
                raise
            except UsbError:   # (best effort: some systems refuse it on an endpoint that isn't halted)
                pass
        self._cmd(0x08)
        time.sleep(0.05)
        self._drain(EP_TEXT, 64)        # (its serial number, which Puck has no use for)
        self._cmd(0x01)
        time.sleep(0.2)
        self._drain(EP_DATA)            # (0x01 queues a spectrum nobody asked for)

    def status(self) -> dict | None:
        """How it is (0xFE), or None if it didn't say. It holds one reply until that is fetched, however old, so this
        asks twice and believes the second (2026-12-23)."""
        last = None
        for _ in range(2):
            self._cmd(0xFE)
            try:
                reply = self.link.read(EP_TEXT, 64, 500)
            except Timeout:
                return None
            last = reply if len(reply) == 16 and (reply[0] << 8 | reply[1]) == PIXELS else None
        if last is None:
            return None
        return {"pixels": last[0] << 8 | last[1], "integration_ms": last[2] << 8 | last[3], "lamp": bool(last[4]),
                "scan_asked": bool(last[6])}

    def lamp_is_out(self) -> bool | None:
        """True, False, or None where it didn't say."""
        now = self.status()
        return None if now is None else not now["lamp"]

    def _lamp_out(self, arm_up: bool = True) -> bool | None:
        """Its lamp out, and the instrument asked whether it is: before anything at all is read from it. One that says
        it is still lit is reset, which has put a stuck lamp out, and told again. True, False, or None where it
        wouldn't say.

        Nothing is ever read from a NanoDrop whose lamp may be flashing: that is what takes it off its USB, and it
        stays lit until it is back (2026-12-23). A stick holds to this by itself, whatever Puck does (stick/main/
        usb_dev.c); plugged straight into the box, this is all there is."""
        for again in range(LAMP_TRIES):
            if again:
                try:
                    self.link.reset()   # (what the published drivers end with: it has put a stuck lamp out)
                except UsbError:
                    pass
            self._cmd(0x03, 0x00)
            if arm_up:
                self._cmd(0x0F, 0x00)
                self.magnet = False
            self.out = self.lamp_is_out()
            if self.out is not False:
                return self.out
        return self.out

    def setup(self, coeffs: list[float] | None = None) -> None:
        if self._lamp_out() is False:
            raise NanoDropError("its lamp is lit and won't go out, so I won't measure. Unplug its power for a moment")
        self._wake()
        self.coeffs = coeffs or [float(self._slot(i)) for i in (1, 2, 3, 4)]
        nm = self.wavelengths()
        if not (150 < nm[0] < 300 and 500 < nm[-1] < 1200 and np.all(np.diff(nm) > 0)):
            raise NanoDropError("its wavelength calibration doesn't make sense, so I won't trust a reading")

    def _slot(self, i: int) -> str:
        """Slot i of its memory, as text. 0 is its serial number: never put that in a log or anywhere public."""
        for attempt in range(2):
            self._cmd(0x05, i)
            time.sleep(0.05)
            reply = self.link.read(EP_TEXT, 64, 500)
            if len(reply) > 2 and (reply[0] != 0x05 or reply[1] != i) and attempt == 0:
                self._drain(EP_TEXT, 64)   # (a reply left from before: ask again)
                continue
            text = reply[2:].split(b"\0", 1)[0].decode("ascii", "replace").strip()
            if text and (i not in (1, 2, 3, 4) or _is_number(text)):
                return text
        raise NanoDropError("it didn't give its calibration")

    def information(self) -> dict:
        """What it says of itself, by slot: the wavelength cubic, stray light, its order, grating, filter and slit. Its
        serial number is read and left here, never said or written down."""
        out = {}
        for i, name in ((5, "stray_light"), (14, "order"), (15, "grating_filter_slit"), (16, "detector")):
            try:
                out[name] = self._slot(i)
            except (NanoDropError, UsbError):
                pass
        return out

    def wavelengths(self) -> np.ndarray:
        c0, c1, c2, c3 = self.coeffs or (0.0, 0.0, 0.0, 0.0)
        p = np.arange(PIXELS, dtype=float)
        return c0 + c1 * p + c2 * p ** 2 + c3 * p ** 3

    def _integration(self, ms: int) -> None:
        ms = int(min(max(ms, INTEGRATION_RANGE[0]), INTEGRATION_RANGE[1]))
        if ms == self.integration_ms:
            return
        self._cmd(0x02, ms & 0xFF, ms >> 8)
        self._scan()                    # (the one in progress spans the change: thrown away)
        self.integration_ms = ms        # (only once it is really set: a scan is placed by it)

    # -- scans --

    @staticmethod
    def _counts(raw: bytes) -> np.ndarray:
        """A spectrum's bytes as counts by pixel. 32 groups of 64 pixels: the group's low bytes, then its high bytes."""
        if len(raw) < ND_SPECTRUM:
            raise NanoDropError("a spectrum came back short")
        if len(raw) > ND_SPECTRUM and raw[ND_SPECTRUM] != 0x69:
            raise NanoDropError("a spectrum came back out of step")
        groups = np.frombuffer(raw[:ND_SPECTRUM], dtype=np.uint8).reshape(32, 128)
        low, high = groups[:, :64].reshape(-1).astype(np.uint16), groups[:, 64:].reshape(-1).astype(np.uint16)
        return ((high << 8) | low).astype(float)

    def _scan(self) -> np.ndarray:
        """One spectrum, no lamp: the integration in progress, at its end."""
        if left := self._drain(EP_DATA):
            log.info("nanodrop: %d bytes were still queued from before: drained", left)
        self._cmd(0x09)
        raw = b""
        wait = 1500 + 2 * self.integration_ms
        while len(raw) < ND_SPECTRUM + 1:
            more = self.link.read(EP_DATA, READ_SIZE, wait)   # (a link that hands back less: asked again)
            if not more:
                break
            raw += more
            if len(more) % 64:          # (a short packet: the spectrum has ended)
                break
        return self._counts(raw)

    def scan(self) -> np.ndarray:
        return self._through(self._scan)

    def _pair(self, flash_ms: int) -> tuple[np.ndarray, np.ndarray]:
        """One dark scan and one lit scan of the same integration, in a single run beside the instrument: the lamp is
        lit for flash_ms in the middle of the integration the lit scan is of, and out before anything is read. A third
        scan after it shows by its own light whether the lamp went out and whether the flash was all in the lit one."""
        self.job.go_on()                    # (the lamp is out, so here it can be stopped: before every flash, that of a
        #                                      scan done again after a mishap too)
        if left := self._drain(EP_DATA):
            log.info("nanodrop: %d bytes were still queued from before: drained", left)
        free = self.integration_ms - READOUT_MS            # of the marked integration, after the one before is here
        if free < flash_ms + 2 * MARGIN_MS:
            raise NanoDropError(f"{self.integration_ms} ms is too short an integration for a flash of {flash_ms} ms")
        before = (free - flash_ms) / 2
        wait = (1500 + 3 * self.integration_ms) // 1
        self.lamp_s += flash_ms / 1000       # (counted before it is asked for: a run that fails may still have lit it)
        self.flashes += FLASHES_IN.get(flash_ms, 0)
        self.bursts += 1
        ran = self.link.run([
            ("write", EP_CMD, b"\x09"), ("read", EP_DATA, READ_SIZE, wait),            # the dark
            ("write", EP_CMD, b"\x09"), ("wait", before / 1000),                       # ...then the one to flash in
            ("write", EP_CMD, b"\x03\xff"), ("wait", flash_ms / 1000), ("write", EP_CMD, b"\x03\x00"),
            ("read", EP_DATA, READ_SIZE, wait),                                        # the lit one, the lamp out
            ("write", EP_CMD, b"\x09"), ("read", EP_DATA, READ_SIZE, wait),            # and a dark after it
        ])
        if not getattr(self.link, "guards_lamp", False) and self.lamp_is_out() is False:
            # Nothing between here and the instrument promised to see to the lamp, so the driver asks it itself.
            self._lamp_out(arm_up=False)
            raise NanoDropError("its lamp didn't go out when it was told to")
        dark, lit, after = (self._counts(raw) for raw in ran.reads)
        nm = self.wavelengths()
        band = (nm >= LEAK_BAND[0]) & (nm <= LEAK_BAND[1])
        leak = float(np.mean(after[band] - dark[band]))
        if leak > LEAK_COUNTS:
            self.leaks += 1
            raise NanoDropError(f"some of the lamp's light fell outside the scan it was for ({leak:.0f} counts after)")
        return dark, lit

    def expose(self, flashes: int = UV_FLASHES, scans: int = SCANS, ms: int = EXPOSE_MS) -> Exposure:
        """`scans` pairs, averaged."""
        flash_ms = FLASH_MS[flashes]
        self._through(lambda: self._integration(max(ms, flash_ms + READOUT_MS + 2 * MARGIN_MS)))
        was = self.lamp_s
        darks, lits, full = [], [], np.zeros(PIXELS, dtype=bool)
        scans, (lo, hi) = max(1, scans), self.window
        for i in range(scans):
            self.job.at(f"Reading {'the short path' if self.magnet else 'at 1 mm'}: scan {i + 1} of {scans}",
                        lo + (hi - lo) * i / scans)
            dark, lit = self._through(lambda: self._pair(flash_ms))
            self._still_down(dark, lit)
            darks.append(dark)
            lits.append(lit)
            full |= lit >= FULL
            if self.on_scan is not None:
                try:
                    self.on_scan(np.mean(darks, axis=0), np.mean(lits, axis=0), full)
                except Exception:  # noqa: BLE001 -- (a picture on the way there is never worth a reading's flashes)
                    log.exception("nanodrop: what there is of a reading so far couldn't be shown")
                    self.on_scan = None
        # How much they differed: at the brightest pixel that none of them saturated (a saturated one reads 4095 in
        # every scan, and would say they agreed perfectly).
        mean = np.mean(lits, axis=0)
        seen = np.zeros(PIXELS, dtype=bool)
        seen[FIRST_LIT:PIXELS - 1] = True
        usable = seen & ~full
        peak = int(np.argmax(np.where(usable, mean, -1.0)))
        at_peak = np.array([float(x[peak] - d[peak]) for x, d in zip(lits, darks)])
        # A scan that caught one flash more or fewer than the rest is not this sample's light: it is left out. The lamp
        # does not flash on an exact clock (FLASH_MS), and an old one may wander further than this one does.
        middle = float(np.median(at_peak))
        keep = np.abs(at_peak - middle) <= ODD_SCAN * max(1.0, abs(middle))
        if int(np.count_nonzero(keep)) < min(LEAST_SCANS, len(lits)):
            # No three alike. Their mean was a reading of nothing at all, given without a word: a drop that broke after
            # the first scan made a culture of OD 2.5 one of 9.5 (the review of 2026-12-23).
            if float(at_peak.max()) > NO_LIGHT:
                log.warning("nanodrop: no %d of its scans alike: %s counts at %.0f nm", LEAST_SCANS,
                            ", ".join(f"{v:.0f}" for v in at_peak), self.wavelengths()[peak])
                raise NanoDropError("its scans didn't agree with one another. Did the drop break, or was the arm lifted? "
                                    "Wipe it, put a fresh drop on, and try again")
            keep = np.ones(len(lits), dtype=bool)        # (no light in any of them, which is said as that)
        dropped = len(lits) - int(np.count_nonzero(keep))
        if dropped:
            log.info("nanodrop: %d of %d scans caught another number of flashes than the rest: left out", dropped,
                     len(lits))
        darks = [d for d, k in zip(darks, keep) if k]
        lits = [x for x, k in zip(lits, keep) if k]
        at_peak = at_peak[keep]
        spread = float(at_peak.max() - at_peak.min()) / max(1.0, float(at_peak.mean())) if len(lits) > 1 else 0.0
        return Exposure(dark=np.mean(darks, axis=0), lit=np.mean(lits, axis=0), integration_ms=self.integration_ms,
                        flashes=flashes, scans=len(lits), spread=spread, lamp_s=self.lamp_s - was, full=full,
                        dropped=dropped)

    def dark(self, ms: int = DARK_MS, scans: int = SCANS) -> np.ndarray:
        """Scans with no lamp at all: the detector's own floor, and whatever light reaches it without one (the arm up,
        a sample that glows). Any integration time it takes, 3 ms to 65 seconds."""
        self._through(lambda: self._integration(ms))
        return np.mean([self._through(self._scan) for _ in range(max(1, scans))], axis=0)

    def look(self, ms: int = 1000, scans: int = 1) -> Exposure:
        """What the detector sees with the lamp never lit: light from the room, or from the sample itself."""
        dark = self.dark(ms, scans)
        return Exposure(dark=np.zeros(PIXELS), lit=dark, integration_ms=self.integration_ms, flashes=0, scans=scans)

    def room_light(self) -> float:
        """Counts above the detector's own floor where the room would be seen, in a scan with the lamp out. Next to
        none with the arm down; it costs the lamp nothing to know."""
        return self._room_in(self.dark(EXPOSE_MS, 1))

    def _room_in(self, dark: np.ndarray) -> float:
        nm = self.wavelengths()
        return float(np.median(dark[(nm >= ROOM_NM[0]) & (nm <= ROOM_NM[1])]) - np.median(dark[BLACK]))

    def _still_down(self, dark: np.ndarray, lit: np.ndarray) -> None:
        """Raises ArmUp when this scan shows that the arm is up. Its dark half is there anyway, and costs nothing: without
        a look at it, an arm that was lifted, or never lowered, had the lamp flashed 25 times for nothing.

        Where the arm was looked for first (careful), the room's light alone says it has been lifted since. Where it
        wasn't -- out loud, or they say it is down -- only the room's light and none of the lamp's: a bright lamp beside
        the instrument never stands in the way of a reading that can be had."""
        room, nm, light = self._room_in(dark), self.wavelengths(), lit - dark
        seen = max(float(np.mean(light[np.abs(nm - w) <= WINDOW_NM])) for w in SEEN_AT)
        if room > ROOM_COUNTS and (self.careful or seen < NO_LIGHT):
            raise ArmUp(f"{room:.0f} counts of the room's light with the lamp out"
                        + ("" if self.careful else ", and none of the lamp's with it lit"))

    # -- what goes wrong in the middle --

    def _there(self, until: float) -> bool:
        """Is it on its USB, or back on it by then?"""
        while not self.left:
            try:
                self.link.open()
                return True
            except UsbError:
                self.left = time.monotonic() > until
                time.sleep(0.1)
        return False

    def _through(self, do: Callable):
        """do(), and again after a mishap in the middle of it, with everything as it was."""
        for again in range(SCAN_TRIES):
            try:
                return do()
            except (UsbError, NanoDropError) as e:
                self.mishaps += 1
                if self.mishaps > MISHAPS or again == SCAN_TRIES - 1 or not self._back(e):
                    raise
        raise NanoDropError("it didn't manage that scan")   # (not reached)

    def _back(self, why: Exception) -> bool:
        """One that dropped off its USB is waited for, any other is left a moment; then it is told again what it was
        told. Its lamp is the stick's own care, and out by now whatever happened (stick/main/usb_dev.c)."""
        at = time.monotonic()
        if not isinstance(why, (Gone, NanoDropError)):
            time.sleep(0.2)
        while self._there(at + BACK_S):
            try:
                # Plainly, not through _through: this is called from inside one, and a retry within a retry would
                # spend the whole act's mishaps on one scan, or go round for ever.
                was, self.magnet = self.magnet, False
                if self._lamp_out(arm_up=True) is False:   # (it comes back lit: nothing is read until it is out)
                    raise NanoDropError("its lamp wouldn't go out")
                self._wake()                              # (it may have had no power meanwhile, and forgotten it all)
                self.magnet = was
                self._cmd(0x0F, 0xFF if self.magnet else 0x00)
                if self.integration_ms:
                    self._cmd(0x02, self.integration_ms & 0xFF, self.integration_ms >> 8)
                    self._scan()
            except UsbError:
                self.left = time.monotonic() > at + BACK_S
                continue
            log.warning("nanodrop: %s, with the arm's magnet %s: going on after %.1f s", why,
                        "on" if self.magnet else "off", time.monotonic() - at)
            return True
        return False

    # -- the arm --

    def _arm(self, down: bool) -> None:
        if down != self.magnet:
            self.magnet = down
            self._through(lambda: self._cmd(0x0F, 0xFF if down else 0x00))
            time.sleep(SETTLE_S)

    def press(self) -> None:
        """The arm down on the drop and up again, before the first reading (see "The paths", above)."""
        self._arm(True)
        time.sleep(PRESS_S)
        self._arm(False)
        time.sleep(DRAW_S)

    # -- the acts --

    def blank(self, magnet: bool = True, flashes: int = UV_FLASHES) -> "Blank":
        """A blank at one path, flashed as many times as it takes: a lamp can't be made brighter by integrating longer,
        so where one flash or two leave too little light -- an old lamp, a pedestal that needs cleaning -- it is flashed
        more often, and where they saturate the detector where a reading is taken, less often."""
        nm = self.wavelengths()
        band = (nm >= 225) & (nm <= 350)
        read_at = (nm >= 230) & (nm <= 300)
        self._arm(magnet)
        counts = sorted(FLASH_MS)
        tried: list[int] = []
        first = 0.0
        while True:
            got = self.expose(flashes)
            tried.append(flashes)
            light = got.light
            first = first or float(np.mean(light[np.abs(nm - 260.0) <= WINDOW_NM]))
            if float(np.median(light[(nm >= 255) & (nm <= 265)])) < NO_LIGHT and flashes == max(counts):
                raise NanoDropError("there was almost no light at 260 nanometers. Is the arm down on the blank?")
            if bool(np.any(got.full & band)):
                # (none below the fewest flashes there are: it is read as it is, and the saturated pixels are left out)
                more = [n for n in counts if n < flashes]
            elif float(np.max(light[read_at])) < ENOUGH:
                more = [n for n in counts if n > flashes][:1]
            else:
                break
            if not more or more[-1] in tried:       # (saturated at the fewest, or too dim at the most: as it is)
                break
            flashes = more[-1]
        if float(np.median(got.light[(nm >= 255) & (nm <= 265)])) < NO_LIGHT:
            raise NanoDropError("there was almost no light at 260 nanometers. Is the arm down on the blank?")
        if len(tried) > 1:
            log.info("nanodrop: %d flashes a scan for this blank (tried %s)", flashes,
                     ", ".join(str(n) for n in tried[:-1]))
        return Blank(dark=got.dark, lit=got.lit, integration_ms=got.integration_ms, coeffs=list(self.coeffs or ()),
                     at=time.time(), magnet=magnet, flashes=got.flashes, scans=got.scans, spread=got.spread,
                     full=got.full, first=first)

    def sample(self, blank: "Blank") -> Exposure:
        """The sample at the blank's own path, integration time and flashes: what it is measured against."""
        self._arm(blank.magnet)
        return self.expose(blank.flashes, ms=blank.integration_ms)

    def close(self) -> bool:
        """The arm up, and the instrument asked whether its lamp is out. True: it says it is. Nothing is reset: a scan
        is never left running, and a stick sees to the lamp whatever happens to Puck (sticks.py, "lost")."""
        try:
            # One that came off its USB in the middle is waited for: its lamp is the whole reason to wait.
            self.left = False      # (given up on for a scan; for its lamp it is waited for again)
            if self.lamp_s and not self._there(time.monotonic() + BACK_S):
                raise NanoDropError("it isn't on its USB")
            self.out = self._lamp_out()
        except (UsbError, NanoDropError) as e:
            log.warning("nanodrop: it couldn't be asked whether its lamp is out: %s", e)
            self.out = None
        if self.out is False:
            log.warning("nanodrop: told to put its lamp out, it says it is still lit")
        if self.leaks:
            log.info("nanodrop: %d scans were thrown away because the flash wasn't all in them", self.leaks)
        log.info("nanodrop: its lamp was lit for %.0f ms in all, %d flashes", self.lamp_s * 1000, self.flashes)
        return self.out is True


def _is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


@dataclass
class Blank:
    dark: np.ndarray
    lit: np.ndarray
    integration_ms: int
    coeffs: list[float]
    at: float
    magnet: bool = True     # taken at the short path (the magnet engaged), or at 1 mm
    flashes: int = UV_FLASHES   # in each of its lit scans: a sample is read with the same, or it means nothing
    scans: int = SCANS
    spread: float = 0.0
    full: np.ndarray | None = None   # pixels that were at the top of the counts in any of its scans
    first: float = 0.0      # counts at 260 nm in its first exposure, which always has UV_FLASHES: how bright the lamp is


@dataclass
class Blanks:
    """A blank at each path: what every reading is measured against. Kept on disk (blank.npz, version 3): an older one
    isn't used -- version 1 had the short path alone, version 2 a lamp left flashing throughout -- so: blank again."""
    released: Blank
    magnet: Blank
    buffer: str = ""        # what it was taken on, where they said

    @property
    def at(self) -> float:
        return min(self.released.at, self.magnet.at)

    @property
    def fresh(self) -> bool:
        """Good to measure against. (One from the future: the clock was set back, and its age isn't known.)"""
        return 0 <= time.time() - self.at <= BLANK_FOR_S

    @property
    def coeffs(self) -> list[float]:
        return self.released.coeffs

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.npz")
        r, m = self.released, self.magnet
        np.savez(tmp, v=3, coeffs=np.array(r.coeffs), dark_r=r.dark, lit_r=r.lit, ms_r=r.integration_ms, at_r=r.at,
                 dark_m=m.dark, lit_m=m.lit, ms_m=m.integration_ms, at_m=m.at,
                 flashes=np.array([r.flashes, m.flashes]), scans=np.array([r.scans, m.scans]),
                 spread=np.array([r.spread, m.spread]), first=np.array([r.first, m.first]), buffer=self.buffer,
                 **{f"full_{k}": b.full for k, b in (("r", r), ("m", m)) if b.full is not None})
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Blanks | None":
        try:
            with np.load(path) as f:
                if int(f["v"]) != 3:
                    return None
                coeffs = [float(c) for c in f["coeffs"]]
                flashes, scans, spread = f["flashes"], f["scans"], f["spread"]
                first = f["first"] if "first" in f else (0.0, 0.0)   # (one from before 1.31.0 hasn't these three)
                full = [f[k] if k in f else None for k in ("full_r", "full_m")]
                return cls(released=Blank(f["dark_r"], f["lit_r"], int(f["ms_r"]), coeffs, float(f["at_r"]), False,
                                          int(flashes[0]), int(scans[0]), float(spread[0]), full[0], float(first[0])),
                           magnet=Blank(f["dark_m"], f["lit_m"], int(f["ms_m"]), coeffs, float(f["at_m"]), True,
                                        int(flashes[1]), int(scans[1]), float(spread[1]), full[1], float(first[1])),
                           buffer=str(f["buffer"]) if "buffer" in f else "")
        # (and one cut short -- the box losing power as it was written -- is no blank either: it raised, and Puck said
        # it couldn't reach the NanoDrop until it was blanked again. The review, 2026-12-21)
        except (OSError, KeyError, ValueError, EOFError, zipfile.BadZipFile):
            return None


# ---- what a spectrum says ----

@dataclass
class Result:
    kind: str                     # dsdna, rna, ssdna
    ng_ul: float
    a260: float                   # 10 mm, baseline taken off
    a280: float
    a230: float
    r280: float | None
    r230: float | None
    curve: list[float]            # A10 from CURVE_NM[0] to CURVE_NM[1], 1 nm apart
    notes: list[str] = field(default_factory=list)
    scatter: dict = field(default_factory=dict)    # the scattering baseline that was fitted (scatter_baseline)
    a260_scatter: float = 0.0     # A260 at 10 mm with that taken off instead of the 340 nm point
    ng_ul_scatter: float = 0.0
    too_strong: bool = False
    path_mm: float = RELEASED_PATH_MM
    short: bool = False           # read at the short path (the magnet engaged)
    factor: float = 50.0          # ng/µL for an A260 of 1 over 10 mm


def _at(nm: np.ndarray, a: np.ndarray, where: float) -> float:
    near = np.abs(nm - where) <= WINDOW_NM
    if not np.any(near):
        return float(np.interp(where, nm, a))
    return float(np.mean(a[near]))


def absorbance(blank: Blank, dark: np.ndarray, lit: np.ndarray) -> np.ndarray:
    b = np.maximum(blank.lit - blank.dark, 1.0)
    s = np.maximum(lit - dark, 1.0)
    return -np.log10(s / b)


# ---- scattering: the baseline a cloudy sample needs ----
#
# A cloudy sample -- a lysate, a phage prep, a miniprep that carried something over -- scatters light as well as
# absorbing it, and scattering is not flat: it falls as about the fourth power of the wavelength (Rayleigh). Taking a
# single point at 340 nm off the whole spectrum, as the NanoDrop's own software does, therefore takes too little off at
# 260 nm, where the reading is taken, and a cloudy sample reads high.
#
# The better baseline is to fit a scattering curve and subtract that:
#
#     A(lambda) = s * (340 / lambda)^4 + b
#
# written that way round on purpose: s is then the scattering's own absorbance at 340 nm, a number of the same size as
# the absorbances around it, and the two columns being fitted are of the same size as each other. Against 1 / lambda^4
# the two differ by twenty orders of magnitude, and the arithmetic that says how well the curve is pinned down comes
# back meaningless (the audit, 2026-12-23).
#
# The strategy -- fitting a Rayleigh curve over windows where a nucleic acid takes little, and dropping saturated
# pixels and their neighbours before fitting -- is Isaac Yonemoto's, from the Elixir driver for this instrument at
# https://github.com/Vidala-Labs/nanodrop (Vidala Labs, MIT; THIRD-PARTY.md carries the licence), used with his
# suggestion. Puck's fit differs from his in two ways, both of which were measured rather than assumed:
#
#   - his model has a wavelength offset, s / (lambda + c)^4 + b, fitted by Levenberg-Marquardt. With c free the curve is
#     steep enough to swallow a nucleic acid's own absorbance at 230 nm and carry it into 260. Held against known
#     samples it read 17% low on a clean one. With c held at 0 it cannot bend that far;
#   - he fits over 225-235 nm as well as 300-400. The 225-235 window is on the side of the 260 peak, and 300-310 still
#     has a little of its tail. Puck fits over 320-400 nm alone, where a nucleic acid takes nothing at all.
#
# On known samples (0 to 1.0 A of scattering at 340 nm, 10 mm) that reads 101.5 to 102.4 where the truth is 100, and
# recovers the scattering itself to within 0.01 A; the flat 340 nm baseline reads 101 on the clean one and 140 on the
# cloudy one. The number Puck says out loud is still the flat-baseline one, which is what the instrument's own software
# would give and what every reading so far has been held against; the scattering-corrected one is said beside it when
# the sample is cloudy enough for the two to differ, and both are kept in the reading's file.

SCATTER_WINDOWS = ((320.0, 400.0),)   # where a nucleic acid takes nothing, so what is left is scattering
# When the scattering is worth saying out loud: when taking it off moves the answer down, by this much of it and by
# this much outright. Not by how big the fitted curve is -- that is absorbance at the instrument's own path, which at
# the short path is multiplied by about 44 on its way to 10 mm, so every strong sample was called cloudy on a fit that
# had found nothing but noise. Nor by the fit's own standard error, which takes each pixel's noise for its own when
# sample and blank share one blank, and so calls three sigma to what happens half the time. What is left is the thing
# that matters: does it change the number? Against known samples it does by 0.1 to 0.4 percent when there is nothing
# there, and by 2 to 27 percent when there is (2026-12-23).
SCATTER_SHOWS = 0.015                 # of the reading...
SCATTER_LEAST_NG = 3.0                # ...and this much of it outright, as dsDNA: against known samples that is one
#                                       false alarm in 36 and four misses, all of them where it moved the answer under
#                                       two percent anyway. Widening the fit window changes nothing: the noise is what
#                                       the blank and the sample share, not how many pixels were fitted.
SCATTER_LEAST = 8                     # pixels to fit over, at the least


def scatter_baseline(nm: np.ndarray, a: np.ndarray, full: np.ndarray | None = None,
                     windows=SCATTER_WINDOWS) -> tuple[np.ndarray, dict]:
    """The scattering baseline over every wavelength, and what was fitted: s*(340/lambda)^4 + b, by least squares over
    the windows. The absorbance is at the instrument's own path, as `absorbance` gives it. `full` marks saturated pixels.

    With the shape held (the fourth power, no offset in lambda) the model is linear in s and b, so there is nothing to
    search for and nothing to converge on: one least-squares solve gives the only answer."""
    want = np.zeros_like(nm, dtype=bool)
    for lo, hi in windows:
        want |= (nm >= lo) & (nm <= hi)
    if full is not None and full.shape == nm.shape:
        want &= ~(full | np.roll(full, 1) | np.roll(full, -1))   # (a saturated pixel, and the two beside it)
    want &= np.isfinite(a) & (nm > 0)
    none = (np.zeros_like(nm), {"s": 0.0, "b": 0.0, "rms": 0.0, "se340": 0.0, "at340": 0.0, "fitted": 0})
    if int(np.count_nonzero(want)) < SCATTER_LEAST:
        return none
    x = np.power(BASELINE_NM / nm[want], 4)
    try:
        (s, b), *_ = np.linalg.lstsq(np.stack([x, np.ones_like(x)], axis=1), a[want], rcond=None)
    except np.linalg.LinAlgError:
        return none
    design = np.stack([x, np.ones_like(x)], axis=1)
    left = a[want] - (s * x + b)
    n = int(np.count_nonzero(want))
    rms = float(np.sqrt(np.mean(left ** 2)))
    # How well the fitted curve is pinned down where it is read, which is not the same as how much the points scatter:
    # two numbers fitted to n points. Var(at 340) = v' (X'X)^-1 v * residual variance.
    at = np.array([1.0, 1.0])              # (the curve at 340 nm: s * 1 + b)
    try:
        spread = float(at @ np.linalg.inv(design.T @ design) @ at) * float(np.sum(left ** 2)) / max(1, n - 2)
    except np.linalg.LinAlgError:
        spread = float("inf")
    se340 = float(np.sqrt(spread)) if spread >= 0 else float("inf")
    baseline = s * np.power(BASELINE_NM / np.maximum(nm, 1e-6), 4) + b
    if not (np.isfinite(baseline).all() and np.isfinite([s, b, rms, se340]).all()):
        return none
    return baseline, {"s": float(s), "b": float(b), "rms": rms, "se340": se340, "at340": float(s + b), "fitted": n}


def a260_at_path(nm: np.ndarray, a: np.ndarray, where: float = 260.0) -> float:
    """A260 (or where a protein is read, A280) at the instrument's own path, the 340 nm baseline taken off: what decides
    which path a reading uses."""
    lit_px = slice(FIRST_LIT, PIXELS - 1)
    return _at(nm[lit_px], a[lit_px], where) - _at(nm[lit_px], a[lit_px], BASELINE_NM)


def light_share(blank: Blank, dark: np.ndarray, lit: np.ndarray, nm: np.ndarray, at: float = 260.0) -> float:
    """How much of the blank's light the sample left at this wavelength (1: all of it)."""
    near = np.abs(nm - at) <= WINDOW_NM
    return float(np.mean((lit - dark)[near]) / max(1.0, float(np.mean((blank.lit - blank.dark)[near]))))


def curve_of(nm: np.ndarray, a: np.ndarray, path_mm: float, lo: float = CURVE_NM[0], hi: float = CURVE_NM[1],
             step: float = 1.0) -> list[float]:
    """The spectrum to draw: absorbance at 10 mm, the 340 nm baseline off, from lo to hi nm every `step` (the watch's
    card, the dashboard's readings). nm and a: the lit pixels only (analyse), or all of them (they are cut here)."""
    if len(nm) == PIXELS:
        nm, a = nm[FIRST_LIT:PIXELS - 1], a[FIRST_LIT:PIXELS - 1]
    base = _at(nm, a, BASELINE_NM)
    smooth = np.convolve(a, np.ones(5) / 5, mode="same")   # (a light boxcar for the picture only: the numbers average
    grid = np.arange(lo, hi + step / 2, step, dtype=float)  # ±1 nm by themselves)
    return [round(float(v), 4) for v in (10.0 / path_mm) * (np.interp(grid, nm, smooth) - base)]


def light_curve(nm: np.ndarray, light: np.ndarray, what: str = "the lamp's light, in counts") -> dict:
    """The light itself rather than what a sample took of it, 220 to 750 nm, to draw."""
    grid = np.arange(assays.SCAN_NM[0], assays.SCAN_NM[1] + 1, 2, dtype=float)
    lit_px = slice(FIRST_LIT, PIXELS - 1)
    return {"x0": assays.SCAN_NM[0], "dx": 2, "y": [round(float(v), 1) for v in np.interp(grid, nm[lit_px], light[lit_px])],
            "marks": [260], "what": what}


def _good(nm: np.ndarray, blank: "Blank", full: np.ndarray | None) -> np.ndarray:
    """The pixels that neither the blank nor the sample filled to the top. (A blank from before 1.31.0 doesn't say which
    they were: near enough to the top, then.)"""
    return assays.readable(nm, blank.full if blank.full is not None else blank.lit >= 0.97 * FULL, full)


def _runs(which: np.ndarray) -> list[list[int]]:
    """Pixels as their first and last of each run: [[812, 823]]."""
    at = np.flatnonzero(which)
    if not len(at):
        return []
    cuts = np.flatnonzero(np.diff(at) > 1)
    return [[int(a), int(b)] for a, b in zip(at[np.r_[0, cuts + 1]], at[np.r_[cuts, len(at) - 1]])]


def analyse(nm: np.ndarray, a: np.ndarray, kind: str = "dsdna", path_mm: float = RELEASED_PATH_MM,
            full: np.ndarray | None = None, factor: float | None = None) -> Result:
    """From the absorbance by pixel (at the instrument's own path) to what is said and shown. factor: their own, for a
    nucleic acid that is none of the three."""
    factor = factor or FACTORS[kind]
    lit_px = slice(FIRST_LIT, PIXELS - 1)
    nm, a = nm[lit_px], a[lit_px]
    scale = 10.0 / path_mm
    base = _at(nm, a, BASELINE_NM)
    a260_raw = _at(nm, a, 260.0) - base
    a260, a280, a230 = (scale * (_at(nm, a, w) - base) for w in (260.0, 280.0, 230.0))
    ng = a260 * factor
    r280 = a260 / a280 if a280 > 0.005 * scale else None
    r230 = a260 / a230 if a230 > 0.005 * scale else None
    curve = curve_of(nm, a, path_mm)
    # The same reading with the scattering baseline instead of the single point at 340 nm. The number Puck says stays
    # the one the instrument's own software would give, which is what every reading so far has been held against; this
    # one is said beside it when the sample is cloudy enough for the two to differ.
    a260_s = 0.0
    baseline, scatter = scatter_baseline(nm, a, None if full is None else full[lit_px])
    if scatter["fitted"]:
        a260_s = scale * _at(nm, a - baseline, 260.0)
    notes, too_strong = [], False
    if full is not None and bool(np.any(full[lit_px][(nm >= 225) & (nm <= 345)])):
        notes.append("The detector was saturated where I read it, so I don't trust that reading.")
    if a260_raw > TOO_STRONG_A:
        too_strong = True
        notes.append("That's more than the NanoDrop reads well: dilute it ten times and measure again.")
    if a260 < -0.02 * scale:
        notes.append("It read lighter than the blank: blank again with the same buffer.")
    elif ng < TOO_WEAK_NG * factor / 50:
        notes.append("That's at the bottom of what the NanoDrop can measure.")
    elif r230 is not None and r230 < 1.5:
        notes.append("260 over 230 is low: salt or guanidine carried over?")
    elif r280 is not None and r280 < (1.9 if kind == "rna" else 1.7):
        notes.append("260 over 280 is low: protein or phenol carried over?")
    moved = (a260 - a260_s) * factor      # (how many ng/uL of the reading were the sample scattering light)
    cloudy = bool(scatter["fitted"] and moved >= max(SCATTER_SHOWS * abs(ng), SCATTER_LEAST_NG * factor / 50))
    if cloudy:
        # Before the ratios, which it explains: a cloudy sample reads high everywhere, and 260 over 230 lowest of all.
        first = max((i for i, n in enumerate(notes) if "saturated" in n or "dilute" in n), default=-1) + 1
        notes.insert(first, f"It's cloudy: it scatters {scale * scatter['at340']:.2f} absorbance at 340 nanometers. "
                            f"Taking that off as a curve rather than a flat line, it reads "
                            f"{max(0.0, a260_s * factor):.0f} nanograms per microliter.")
    return Result(kind=kind, ng_ul=ng, a260=a260, a280=a280, a230=a230, r280=r280, r230=r230, curve=curve,
                  notes=notes, too_strong=too_strong, path_mm=path_mm, scatter=scatter, factor=factor,
                  a260_scatter=a260_s if scatter["fitted"] else 0.0,
                  ng_ul_scatter=(a260_s * factor) if scatter["fitted"] else 0.0)


def _spoken_number(x: float) -> str:
    if abs(x) >= 20:
        return f"{x:.0f}"
    return f"{x:.1f}"


def said(r: Result) -> list[str]:
    floor = TOO_WEAK_NG * r.factor / 50
    if r.ng_ul < floor:   # (water read "-0.4 nanograms per microliter" out loud: the card keeps the number)
        lines = [f"Nothing measurable: under {max(1, round(floor))} nanograms per microliter of {SAID[r.kind]}."]
        return lines + [n for n in r.notes if "bottom of what" not in n][:1]
    lines = [f"{_spoken_number(r.ng_ul)} nanograms per microliter of {SAID[r.kind]}."]
    ratios = []
    if r.r280 is not None:
        ratios.append(f"260 over 280 is {r.r280:.2f}")
    if r.r230 is not None:
        ratios.append(f"260 over 230 is {r.r230:.2f}")
    if ratios:
        lines.append(", and ".join(ratios) + ".")
    lines.extend(r.notes[:1])
    return lines


def path_said(r) -> str:
    return "1 mm" if not r.short else f"{r.path_mm:.2f} mm".replace(".00 mm", " mm")


def rows(r: Result) -> list[list[str]]:
    """Beside the number on the dashboard's tab."""
    out = [["260/280", f"{r.r280:.2f}"] if r.r280 is not None else None,
           ["260/230", f"{r.r230:.2f}"] if r.r230 is not None else None, ["A260", f"{r.a260:.3f}"],
           ["A280", f"{r.a280:.3f}"], ["A230", f"{r.a230:.3f}"], ["read at", path_said(r)]]
    if r.kind == "other":
        out.append(["ng/µL for an A260 of 1", f"{r.factor:g}"])
    return [x for x in out if x is not None]


def card(r: Result, title: str = "NanoDrop") -> dict:
    """What the watch shows (self.screen.reading)."""
    lines = []
    if r.r280 is not None:
        lines.append(f"260/280  {r.r280:.2f}")
    if r.r230 is not None:
        lines.append(f"260/230  {r.r230:.2f}")
    note = ""
    if r.notes:
        first = r.notes[0]
        note = ("too strong: dilute" if "dilute" in first else "lighter than blank" if "lighter" in first else
                "near the floor" if "bottom" in first else "260/230 low: salt?" if "230 is low" in first else
                "260/280 low: protein?" if "280 is low" in first else "saturated" if "saturated" in first else "")
    value = f"{r.ng_ul:.1f}" if r.ng_ul < 1000 else f"{r.ng_ul:.0f}"
    return {"title": f"{title} · {SHORT[r.kind]} · {path_said(r)}", "value": value, "unit": "ng/µL", "lines": lines,
            "note": note, "curve": {"x0": CURVE_NM[0], "dx": 1, "y": r.curve, "marks": [230, 260, 280]},
            "seconds": 300}


def named(called: str, sample: str) -> str:
    """How an entry in the notebook begins: "The NanoDrop, prep 3"."""
    return called[:1].upper() + called[1:] + (f", {sample}" if sample else "")


def notebook_text(r: Result, called: str, blank_at: float, spectrum: str, sample: str = "", buffer: str = "") -> str:
    ratios = ", ".join(x for x in (f"260/280 {r.r280:.2f}" if r.r280 is not None else "",
                                   f"260/230 {r.r230:.2f}" if r.r230 is not None else "") if x)
    text = (f"{named(called, sample)}, {SHORT[r.kind]}: {r.ng_ul:.1f} ng/µL" + (f" ({ratios})" if ratios else "")
            + f". A260 {r.a260:.3f} at 10 mm, read at {path_said(r)}, {blank_from(blank_at, buffer)}.")
    if r.notes:
        text += " " + r.notes[0]
    return text + f" Spectrum: {spectrum}"


def blank_from(at: float, buffer: str = "") -> str:
    return f"blank from {datetime.fromtimestamp(at):%H:%M}" + (f" ({buffer})" if buffer else "")


# ---- the lamp's own record ----

LAMP_KEEP_EVERY_S = 60.0   # written at most this often while nothing about it changes
LAMP_ALERT = ("Its lamp is lit and won't go out. Unplug its power for a moment: a NanoDrop's lamp is next to "
              "impossible to replace.")


def lamp_file(m: Machine) -> Path:
    return _instrument_dir(m) / "lamp.json"


def lamp_record(m: Machine) -> dict:
    """How long this instrument's lamp has been lit, in all, since Puck started counting. Anything missing or spoiled
    reads as nothing counted yet: it is a record, never a reason to refuse a measurement."""
    empty = {"total_s": 0.0, "times": 0, "found_lit": 0, "since": 0.0, "last_out": 0.0, "stuck_since": 0.0,
             "boot": "", "boot_s": 0.0, "boot_times": 0, "boot_found": 0, "written": 0.0}
    try:
        got = json.loads(lamp_file(m).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(got, dict):
        return empty
    out = dict(empty)
    for k, v in empty.items():
        if isinstance(got.get(k), (int, float)) and not isinstance(got.get(k), bool) and isinstance(v, (int, float)):
            out[k] = type(v)(got[k])
    if isinstance(got.get("boot"), str):
        out["boot"] = got["boot"][:16]
    return out


def _write_lamp(m: Machine, record: dict) -> None:
    path = lamp_file(m)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def flashes_for(seconds: float, times: int = 0) -> int:
    """About how many flashes that much lit time is. It is lit in short bursts, so the count goes by how long each one
    was, not by the total: 24 ms is two flashes, 31 is three, and then there is one about every 9 (FLASH_MS, measured on
    a real instrument). `times` is how many bursts there were; without it, taken as one."""
    if seconds <= 0:
        return 0
    each = seconds / max(1, times)
    ms = each * 1000
    known = sorted(FLASH_MS.items())                       # (flashes, the ms they take)
    n = known[0][0]
    for flashes, hold in known:
        if ms + 1 >= hold:
            n = flashes
    if ms > known[-1][1]:                                  # (longer than the table: one more about every 9 ms)
        n = known[-1][0] + int((ms - known[-1][1]) / 9.3)
    return max(1, n) * max(1, times)


def lamp_said(m: Machine, lamp: dict, boot: str) -> tuple[dict, bool]:
    """Fold what a stick says of the lamp into the record (sticks.py sends it as it finds it, every ten seconds while
    nobody uses the instrument). Its counters start at nothing each time the stick starts, which `boot` tells apart.
    Gives the record and whether it is worth writing now."""
    was = lamp_record(m)
    now = dict(was)
    fresh = boot != was["boot"]
    for whole, part, key in (("total_s", "boot_s", "on_s"), ("times", "boot_times", "times"),
                             ("found_lit", "boot_found", "found")):
        had = 0 if fresh else was[part]
        more = lamp.get(key, 0) - had
        if more > 0:            # (one that went backwards without a new boot: a stick's counters only ever rise)
            now[whole] = was[whole] + more
        now[part] = lamp.get(key, 0)
    now["boot"] = boot
    if not now["since"]:
        now["since"] = time.time()
    if lamp.get("lit") == 0:
        now["last_out"] = max(was["last_out"], lamp.get("at", 0.0))
    now["stuck_since"] = (was["stuck_since"] or time.time()) if lamp.get("stuck") else 0.0
    changed = any(now[k] != was[k] for k in ("total_s", "times", "found_lit", "stuck_since", "boot"))
    now["written"] = time.time() if changed or time.time() - was["written"] > LAMP_KEEP_EVERY_S else was["written"]
    return now, now["written"] != was["written"]


def lamp_counted(m: Machine, nd: "ND1000") -> None:
    """What an act lit the lamp for, where nothing between Puck and the instrument counts it (the box's own USB: a
    stick counts every flash of its own, Puck's or not)."""
    if not nd.lamp_s:
        return
    try:
        was = lamp_record(m)
        was.update(total_s=was["total_s"] + nd.lamp_s, times=was["times"] + nd.bursts,
                   since=was["since"] or time.time(), written=time.time(),
                   last_out=time.time() if nd.out else was["last_out"])
        _write_lamp(m, was)
    except OSError as e:
        log.warning("nanodrop %s: the lamp's record wasn't kept: %s", m.id, e)


def lamp_on_a_stick(stick: str) -> Machine | None:
    from . import read
    return next((m for m in read() if m.kind == "nanodrop" and m.address == f"stick:{stick}"), None)


async def lamp_news(stick: str, lamp: dict, boot: str) -> None:
    """A stick has said how it found a NanoDrop's lamp: kept, and said at once if it is stuck lit (machines/sticks.py
    calls this). Nothing here may raise: a stick's connection depends on it."""
    import asyncio
    try:
        m = lamp_on_a_stick(stick)
        if m is None:
            return
        record, write = await asyncio.to_thread(lamp_said, m, lamp, boot)
        if write:
            await asyncio.to_thread(_write_lamp, m, record)
        from . import alerts
        was_stuck = any(a.machine == m.id and a.kind == "lamp" and not a.over for a in alerts.WATCHER.alerts)
        if lamp.get("stuck") and not was_stuck:
            log.warning("nanodrop %s: its lamp is lit and the %s stick can't put it out", m.id, stick)
            alerts.WATCHER.add(m.id, "lamp", f"{m.said}: {LAMP_ALERT}",
                               f"{alerts.AGO}, {m.called} had its lamp lit and stuck. {LAMP_ALERT}")
        elif not lamp.get("stuck") and was_stuck:
            for a in list(alerts.WATCHER.alerts):
                if a.machine == m.id and a.kind == "lamp":
                    alerts.WATCHER._over(a)
            log.info("nanodrop %s: its lamp is out again", m.id)
    except Exception:  # noqa: BLE001 -- never a reason to drop a stick's connection
        log.exception("nanodrop: couldn't take in what the %s stick said of its lamp", stick)


def lamp_lines(m: Machine, lamp: dict | None, record: dict) -> list[str]:
    """How the lamp is, for "how's the NanoDrop"."""
    out = []
    if lamp is not None and lamp.get("stuck"):
        out.append(f"Its lamp is lit and won't go out: unplug its power for a moment.")
    elif lamp is not None and lamp.get("lit") == 1:
        out.append("Its lamp is lit just now.")
    elif lamp is not None and lamp.get("lit") == 0:
        out.append("Its lamp is out.")
    elif lamp is not None:
        out.append("It isn't saying whether its lamp is lit.")
    if record["total_s"] > 0:
        flashes = flashes_for(record["total_s"], record["times"])
        how_long = (f"{record['total_s'] * 1000:.0f} milliseconds" if record["total_s"] < 1
                    else f"{record['total_s']:.0f} seconds" if record["total_s"] < 120
                    else f"{record['total_s'] / 60:.0f} minutes")
        out.append(f"Its lamp has been lit {how_long} in all since I started counting, about {flashes:,} flashes."
                   + (f" {record['found_lit']} of those were it left lit by something other than a measurement."
                      if record["found_lit"] else ""))
    return out


# ---- Puck's machine kind ----

def _instrument_dir(m: Machine) -> Path:
    from . import machines_file
    return machines_file().with_name("instruments") / m.id


@dataclass(frozen=True)
class Ask:
    """What is asked of it: out loud one of ASKED, on the dashboard's tab anything it can do (nanodrop_panel.py)."""
    do: str                        # blank, measure, clean, look or press
    what: str = "dsdna"            # measured as: dsdna, rna, ssdna, other, protein, cells or uvvis
    sample: str = ""               # what they call it
    buffer: str = ""               # what a blank is taken on
    path: str = "auto"             # auto, 1mm or short
    factor: float | None = None    # for "other": ng/µL for an A260 of 1 over 10 mm
    protein: str = "1abs"          # one of assays.PROTEINS, or "own", with its e1
    e1: float = 10.0
    at: tuple[float, ...] = ()     # for "uvvis": the wavelengths to read
    base: str = "none"             # ...and its baseline: none, 340 or lowest
    careful: bool = False          # look for the room's light before the lamp is flashed: with the arm up, it isn't

    @property
    def nucleic(self) -> bool:
        return self.what in SAID


ASKED = {"blank": Ask("blank"), "measure": Ask("measure"), "measure_rna": Ask("measure", what="rna"),
         "measure_ssdna": Ask("measure", what="ssdna"), "clean": Ask("clean")}
LABELS = {"blank": "Blanking", "measure": "Measuring DNA", "measure_rna": "Measuring RNA",
          "measure_ssdna": "Measuring single-stranded DNA", "clean": "Checking whether it's clean"}
READ_AT = {"protein": assays.A280, "cells": assays.A600}   # nm: what decides the path, where it isn't 260
SCAN_AT = (230.0, 260.0, 280.0)   # a full spectrum is read here when no wavelengths are asked for
LOOK_MS = 1000                    # a look with the lamp out: long enough to see a dim room


class _NanoDrop:
    """A machine of kind "nanodrop" (kinds.py): address "stick:NAME" (a Puck stick, sticks.py) or "local" (plugged into
    the machine Puck runs on). Acts out loud: ASKED. Everything it can do: do(), for the dashboard's tab."""
    ACTS = set(ASKED)
    ACT_S = 45.0   # (a blank fits its integration time at both paths, through a stick, and may have to wait for it)

    def __init__(self) -> None:
        self._unsaved: dict[str, Blanks] = {}   # the last blank, where the disk wouldn't take it

    def _link(self, m: Machine) -> Transport:
        vid, pid = device_id(str(m.extra.get("usb") or f"{VID:04x}:{PID:04x}"))
        serial = str(m.extra.get("serial") or "")
        if m.address.startswith("stick:"):
            from .sticks import StickUsb
            return StickUsb(m.address.split(":", 1)[1], f"{vid:04x}:{pid:04x}", serial, lost=LOST)
        from .usb import LocalUsb
        return LocalUsb(vid, pid, serial)

    def _where(self, m: Machine) -> str:
        if m.address.startswith("stick:"):
            return f"the {m.address.split(':', 1)[1]} stick"
        return "the box"

    def blank_file(self, m: Machine) -> Path:
        return _instrument_dir(m) / "blank.npz"

    def _last_blank(self, m: Machine) -> Blanks | None:
        return self._unsaved.get(m.id) or Blanks.load(self.blank_file(m))

    def _blank(self, m: Machine) -> Blanks | None:
        b = self._last_blank(m)
        return b if b is not None and b.fresh else None

    def ratios_file(self, m: Machine) -> Path:
        return _instrument_dir(m) / "paths.json"

    def ratios(self, m: Machine) -> list[float]:
        try:
            got = json.loads(self.ratios_file(m).read_text(encoding="utf-8")).get("ratios", [])
        except (OSError, ValueError, AttributeError):
            return []
        return [float(r) for r in got if isinstance(r, (int, float)) and RATIO_RANGE[0] <= r <= RATIO_RANGE[1]]

    def ratio(self, m: Machine) -> float:
        """1 mm over the short path: the median of the ones measured on this instrument, or Thermo's 5 until there are
        three."""
        kept = self.ratios(m)
        return float(np.median(kept)) if len(kept) >= RATIOS_TRUSTED else NOMINAL_RATIO

    def blanks_file(self, m: Machine) -> Path:
        return _instrument_dir(m) / "blanks.jsonl"

    def blank_history(self, m: Machine, most: int = 200) -> list[dict]:
        """The last blanks taken, oldest first: when, on what, and how bright the lamp was. A lamp wears out by getting
        dimmer, so this is where it shows first."""
        try:
            lines = self.blanks_file(m).read_text(encoding="utf-8").splitlines()[-most:]
        except (OSError, ValueError):
            return []
        out = []
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:   # (one cut short, the box losing power as it was written)
                continue
            if isinstance(rec, dict) and isinstance(rec.get("at"), (int, float)):
                out.append(rec)
        return out

    def about_file(self, m: Machine) -> Path:
        return _instrument_dir(m) / "about.json"

    def about(self, m: Machine) -> dict:
        """What it said of itself the last time it was asked (a look): never its serial number."""
        try:
            got = json.loads(self.about_file(m).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return got if isinstance(got, dict) else {}

    def _keep_ratio(self, m: Machine, r: float) -> None:
        kept = (self.ratios(m) + [round(r, 4)])[-RATIOS_KEPT:]
        path = self.ratios_file(m)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"ratios": kept, "median": round(float(np.median(kept)), 4),
                                       "updated": datetime.now().isoformat(timespec="seconds")}, indent=1) + "\n",
                           encoding="utf-8")
            tmp.replace(path)
        except OSError as e:
            log.warning("nanodrop %s: the paths' ratio wasn't kept: %s", m.id, e)

    def reached(self, m: Machine) -> tuple[dict | None, str]:
        """(what its stick last said of its lamp, or None; why it can't be asked for anything, or "")"""
        from .sticks import HUB
        want = str(m.extra.get("usb") or f"{VID:04x}:{PID:04x}")
        if m.address.startswith("stick:"):
            stick = m.address.split(":", 1)[1]
            conn = HUB.live(stick)   # (connected, and still holding its key)
            if conn is None and HUB.loop is None:   # (tools/puck machines try: a process of its own, no sticks)
                return None, (f"{m.said} is on {self._where(m)}. Only the running Puck sees its sticks, and it isn't "
                              "running here.")
            if conn is None:
                return None, f"I can't see {m.called}: {self._where(m)} isn't connected."
            if not any(d.get("dev") == want for d in conn.devices):
                return conn.lamp, (f"{self._where(m)[:1].upper() + self._where(m)[1:]} is connected, but {m.called} "
                                   "isn't plugged into it.")
            return conn.lamp, ""
        if panel.current(m.id) is not None:   # (it is there, then; and nothing asks its USB for its name while it flashes)
            return None, ""
        try:   # (nothing looked, and one lying unplugged on the bench "is plugged in": a review, 2026-12-22)
            there = plugged_in([device_id(want)])
        except UsbError as e:   # (no USB library, say)
            return None, f"I can't look at {m.called}: {e}."
        if not any(str(m.extra.get("serial") or "") in ("", d["serial"]) for d in there):
            return None, f"{m.said} isn't plugged into {self._where(m)}."
        return None, ""

    def _status(self, m: Machine) -> Reading:
        lamp, trouble = self.reached(m)
        if trouble:
            return Reading([trouble], ok=False)
        b = self._last_blank(m)
        if b is None:
            blanked = "It hasn't been blanked at both paths yet."
        elif b.fresh:
            blanked = f"It was blanked {int(time.time() - b.at) // 60} minutes ago."
        else:   # ("blanked 45 minutes ago" sounded like one that would do, and measuring refuses it)
            blanked = "Its last blank is too old to measure with, so blank it again first."
        lines = [f"{m.said} is plugged in through {self._where(m)}. {blanked}"]
        lines += lamp_lines(m, lamp, lamp_record(m))
        return Reading(lines, ok=not (lamp is not None and lamp.get("stuck")))

    async def status(self, m: Machine, secret: dict) -> Reading:
        import asyncio
        return await asyncio.to_thread(self._status, m)

    def _act(self, m: Machine, action: str, sample: str = "") -> Reading:
        """Out loud. The instrument is one job's at a time, a voice's or the dashboard's (panel.py)."""
        return panel.now(m, panel.Job(m.id, action, LABELS[action]),
                         lambda job: self.do(m, replace(ASKED[action], sample=sample), job))

    def do(self, m: Machine, ask: Ask, job: "panel.Job") -> Reading:
        """Does it, start to end. The job is begun already, and is ended by whoever began it."""
        blanks = None
        if ask.do in ("measure", "clean"):
            blanks = self._blank(m)
            if blanks is None:
                return Reading([f"Blank {m.called} first: put the buffer on, lower the arm, and say blank."], ok=False)
        job.at("Waking it", 0.0)
        try:
            link = self._link(m)
        except Gone as e:
            log.info("nanodrop %s: not reached (%s)", m.id, e)
            return Reading([f"I can't reach {m.called}: {self._where(m)} doesn't have it."], ok=False)
        except UsbError as e:
            log.warning("nanodrop %s: couldn't open it: %s", m.id, e)
            return Reading([f"I couldn't open {m.called}: {e}."], ok=False)
        nd = ND1000(link, job)
        reading = taken = how = result = None
        try:
            # (its calibration is asked for every time, which takes half a second: it may be another instrument in the
            # same place. Kept from the blank until the sample, it said nothing about the one that measured the sample,
            # and a wrong concentration was given without a word: a review, 2026-12-22)
            nd.setup()
            nm = nd.wavelengths()
            if ask.careful and ask.do in ("blank", "measure", "clean"):
                job.at("Looking whether the arm is down", 0.06)
                if (room := nd.room_light()) > ROOM_COUNTS:
                    raise ArmUp(f"{room:.0f} counts of the room's light with the lamp out")
                nd.careful = True
            if ask.do == "blank":
                self._press(nd)
                nd.on_scan = lambda dark, lit, full: self._light_so_far(job, nm, lit - dark)
                nd.window = (0.12, 0.54)
                released = nd.blank(magnet=False)
                nd.window = (0.54, 0.97)
                taken = Blanks(released=released, magnet=nd.blank(magnet=True), buffer=ask.buffer)
            elif ask.do == "press":
                self._press(nd)
                reading = Reading(["The arm went down on it, and up again."])
            elif ask.do == "look":
                reading = self._look(m, nd, nm)
            elif blanks.coeffs and nd.coeffs and any(abs(x - y) > 1e-9 for x, y in zip(blanks.coeffs, nd.coeffs)):
                reading = Reading(["That blank came from another instrument's calibration: blank again."], ok=False)
            elif ask.do == "clean":
                self._press(nd)
                b = blanks.released                     # (1 mm: the path that shows a trace of anything)
                nd.window = (0.12, 0.97)
                clean = nd.expose(b.flashes, CLEAN_SCANS, b.integration_ms)
                how = {"a": absorbance(b, clean.dark, clean.lit), "spread": round(clean.spread, 4)}
            else:
                self._press(nd)
                how = self._read_ranged(m, nd, blanks, nm, ask)
                # (noise over noise was hundreds of nanograms per microliter, for the notebook too: an audit, 2026-12-22.
                # What isn't a nucleic acid may well take all the light at 340 nm: then anywhere will do.)
                seen = [light_share(how["blank"], how["dark"], how["lit"], nm, w)
                        for w in ((BASELINE_NM,) if ask.nucleic else SEEN_AT)]
                if max(seen) < NO_LIGHT_SHARE:
                    raise NanoDropError("there was almost no light. Is the arm down on the sample?")
                result = self._worked_out(ask, nm, blanks, how)
        except panel.Stopped:
            log.info("nanodrop %s: %s stopped, as asked", m.id, ask.do)
            reading = Reading(["Stopped, and nothing was kept."], ok=False)
        except ArmUp as e:
            log.info("nanodrop %s: %s %s: %s", m.id, ask.do, "given up" if nd.flashes else "not begun", e)
            much = f"I stopped after {nd.flashes} flashes" if nd.flashes else "I haven't flashed anything"
            reading = Reading([f"The arm looks up: {e}. {much}. Lower it onto the drop, and ask again."], ok=False)
            if ask.careful:
                reading.detail = {"again": {"label": "It is down: flash anyway", "with": {"anyway": True}}}
        except NanoDropError as e:
            log.warning("nanodrop %s: %s failed: %s", m.id, ask.do, e)
            reading = Reading([f"{m.said}: {e}" + ("" if str(e)[-1:] in ".?!" else ".")], ok=False)
        except Gone as e:
            log.warning("nanodrop %s: %s failed: %s", m.id, ask.do, e)
            reading = Reading([f"{m.said} came off its USB in the middle of it, which it does when something "
                               "disturbs the bus. Its lamp is out. Try again."], ok=False)
        except (Timeout, UsbError) as e:
            log.warning("nanodrop %s: %s failed: %s: %s", m.id, ask.do, type(e).__name__, e)
            reading = Reading([f"{m.said} stopped answering in the middle, so there's no reading."], ok=False)
        finally:
            nd.close()
            if not getattr(link, "guards_lamp", False):
                lamp_counted(m, nd)      # (a stick counts every flash itself, and says so: lamp_news)
            link.close()
        if reading is None and ask.do == "clean":
            reading = self._clean(m, nm, how)
        elif reading is None:
            reading = (self._reading(m, blanks, nm, how, result, ask) if taken is None
                       else self._keep_blank(m, taken, nm, "say measure" if job.by == "voice" else "press Measure"))
        lamp = ""
        if nd.out is False:
            log.warning("nanodrop %s: it says its lamp is still lit", m.id)
            lamp = "Its lamp is still lit, and it won't go out: unplug its power for a moment."
        elif nd.out is None and nd.lamp_s:
            lamp = "I couldn't get it to say whether its lamp went out."
        elif ask.do == "look":
            lamp = "Its lamp is out." if nd.out else "It doesn't say whether its lamp is out."
        first = reading.ok and ask.do != "look"   # (only four lines are said, and of a reading with a note it was the fifth)
        for lines in (reading.lines, (reading.detail or {}).get("lines")):   # (out loud, and on the page)
            if lamp and lines is not None:
                lines.insert(0 if first else len(lines), lamp)
        return reading

    @staticmethod
    def _press(nd: ND1000) -> None:
        nd.job.go_on()
        nd.job.at("Pressing the arm down", 0.08)
        nd.press()

    # -- shown while it is still being measured --

    @staticmethod
    def _light_so_far(job: "panel.Job", nm: np.ndarray, light: np.ndarray) -> None:
        job.so_far = {"curve": light_curve(nm, light)}

    @staticmethod
    def _curve_so_far(job: "panel.Job", ask: Ask, nm: np.ndarray, blank: Blank, path_mm: float) -> Callable:
        def show(dark: np.ndarray, lit: np.ndarray, full: np.ndarray) -> None:
            a = absorbance(blank, dark, lit)
            if ask.what in ("cells", "uvvis"):
                lit_px = slice(FIRST_LIT, PIXELS - 1)
                y = assays.curve_of(nm[lit_px], a[lit_px], _good(nm, blank, full)[lit_px], path_mm, 0.0,
                                    *assays.SCAN_NM, 2.0)
                job.so_far = {"curve": {"x0": assays.SCAN_NM[0], "dx": 2, "y": y, "marks": list(ask.at or SCAN_AT)}}
            else:
                job.so_far = {"curve": {"x0": CURVE_NM[0], "dx": 1, "y": curve_of(nm, a, path_mm),
                                        "marks": [230, 260, 280]}}
        return show

    # -- what comes of it --

    def _worked_out(self, ask: Ask, nm: np.ndarray, blanks: Blanks, how: dict) -> "Result | assays.Spectral":
        good = _good(nm, how["blank"], how["full"])
        if ask.nucleic:
            r = analyse(nm, how["a"], ask.what, how["path_mm"], ~good, ask.factor)
        else:
            lit_px = slice(FIRST_LIT, PIXELS - 1)
            at = nm[lit_px], how["a"][lit_px], good[lit_px]
            same = {"window": WINDOW_NM, "too_strong": TOO_STRONG_A}
            if ask.what == "protein":
                r = assays.protein(*at, ask.protein, ask.e1, how["path_mm"], **same)
            elif ask.what == "cells":
                r = assays.cells(*at, how["path_mm"], **same, spreads=((how["blank"].spread, how["blank"].scans),
                                                                       (how["spread"], how["scans"])))
            else:
                light = (how["blank"].lit - how["blank"].dark)[lit_px]
                r = assays.uvvis(*at, ask.at or SCAN_AT, ask.base, how["path_mm"], **same, lit=light >= NO_LIGHT)
        r.short = how["short"]
        return r

    def _look(self, m: Machine, nd: ND1000, nm: np.ndarray) -> Reading:
        """What the detector sees with the lamp never lit, and what the instrument says of itself."""
        nd.job.at("Looking, with its lamp out", 0.2)
        seen = nd.look(LOOK_MS)
        nd.job.go_on()
        nd.job.at("Looking as a reading does", 0.7)
        room = nd.room_light()          # (last, so that it is left with a short integration, as every act leaves it)
        nd.job.at("Asking it what it is", 0.9)
        about = {"nm": [round(float(nm[0]), 1), round(float(nm[-1]), 1)], **nd.information(), "asked": time.time()}
        try:
            path = self.about_file(m)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(about, indent=1) + "\n", encoding="utf-8")
            tmp.replace(path)
        except OSError as e:
            log.warning("nanodrop %s: what it says of itself wasn't kept: %s", m.id, e)
        up = room > ROOM_COUNTS
        log.info("nanodrop %s: looked with the lamp out: %.0f counts of the room's light in %d ms", m.id, room, EXPOSE_MS)
        reading = Reading([f"It sees the room, {room:.0f} counts of it: the arm is up, or something lets light in."
                           if up else f"It's dark in there ({max(0.0, room):.0f} counts), as it should be with the arm "
                                      "down."])
        light = seen.lit - float(np.median(seen.lit[BLACK]))
        reading.detail = {"title": "What it sees with the lamp out", "value": f"{max(0.0, room):.0f}",
                          "unit": f"counts in {EXPOSE_MS} ms", "rows": [["the arm", "looks up" if up else "looks down"]],
                          "notes": [], "curve": light_curve(nm, light, f"counts in {LOOK_MS} ms, the lamp out")}
        return reading

    def _clean(self, m: Machine, nm: np.ndarray, how: dict) -> Reading:
        """Is the pedestal clean? The blanking liquid read against its own blank: anything left on the glass from the
        last sample shows as absorbance. Read at 1 mm, where a trace shows most, and said at 10 mm, which is how
        Thermo's own limit is written ("no more than 0.050 A (10mm absorbance equivalent)").

        What is judged is the absorbance with the 340 nm baseline taken off, because that is what would carry into a
        reading. A flat lift of the whole spectrum is not dirt: the lamp drifting between the blank and now does that,
        and every reading takes it off at 340 nm. It is said separately when it is large.

        The check measures its own noise as it goes, from how the absorbance scatters across 315-345 nm, where nothing
        absorbs: it is the same drop and the same light, so whatever moves there is this measurement's own."""
        lit_px = slice(FIRST_LIT, PIXELS - 1)
        at_nm, a = nm[lit_px], how["a"][lit_px]
        scale = 10.0 / RELEASED_PATH_MM
        base = _at(at_nm, a, BASELINE_NM)
        found = {w: scale * (_at(at_nm, a, w) - base) for w in CLEAN_AT}
        flat = (at_nm >= CLEAN_FLAT[0]) & (at_nm <= CLEAN_FLAT[1])
        # ...and what is reported is the mean over a window of about six pixels, so its own uncertainty is that
        # scatter over the root of however many pixels went into it.
        window = max(1, int(np.count_nonzero(np.abs(at_nm - 260.0) <= WINDOW_NM)))
        noise = (scale * float(np.std(a[flat])) / np.sqrt(window)) if int(np.count_nonzero(flat)) > 8 else 0.0
        drift = scale * base
        worst = max(found, key=lambda w: abs(found[w]))
        biggest = abs(found[worst])
        left = found[260.0] * FACTORS["dsdna"]
        sure = "clean" if biggest + noise <= CLEAN_A else "not clean" if biggest - noise > CLEAN_A else "about at it"
        log.info("nanodrop %s: clean check: %s, baseline %+.3f, noise %.3f (10 mm): %s", m.id,
                 ", ".join(f"A{int(w)} {v:+.3f}" for w, v in found.items()), drift, noise,
                 sure if sure != "not clean" else f"not clean, worst at {int(worst)} nm")
        what = {230.0: "salt, or something organic", 260.0: "nucleic acid", 280.0: "protein"}[worst]
        if sure == "clean":
            lines = [f"Clean: {biggest:.3f} absorbance at the worst, well under the {CLEAN_A:.2f} Thermo calls clean.",
                     f"That's about {max(0.0, left):.1f} nanograms per microliter of carryover at 260."]
        elif sure == "about at it":
            lines = [f"About at the limit: {biggest:.3f} absorbance at {int(worst)} nanometers, against Thermo's "
                     f"{CLEAN_A:.2f}, and I can only measure it to {noise:.3f}.",
                     "Wipe both pedestals and check again if you want to be sure."]
        else:
            lines = [f"Not clean: {found[worst]:+.3f} absorbance at {int(worst)} nanometers, which looks like {what}.",
                     f"Thermo's limit is {CLEAN_A:.2f}. Wipe both pedestals and check again."]
        if abs(drift) > CLEAN_A:
            # (not dirt, and not counted as any: said so it isn't a puzzle)
            lines.append(f"The whole spectrum sits {drift:+.3f} off its blank, which is the lamp drifting rather than "
                         "anything on the glass. Blank it again if you are about to measure something faint.")
        reading = Reading(lines, ok=sure != "not clean")
        verdict = {"clean": "clean", "about at it": "about at the limit"}.get(sure, "not clean")
        reading.detail = {"title": "Clean check", "value": f"{biggest:.3f}", "unit": "A at 10 mm, at the worst",
                          "rows": [["verdict", verdict], *([f"A{int(w)}", f"{v:+.3f}"] for w, v in found.items()),
                                   ["noise", f"{noise:.3f}"], ["Thermo's limit", f"{CLEAN_A:.3f}"]], "notes": [],
                          "curve": {"x0": CURVE_NM[0], "dx": 1, "y": curve_of(at_nm, a, RELEASED_PATH_MM),
                                    "marks": [230, 260, 280]}}
        reading.card = {"title": f"{m.called.removeprefix('the ').strip() or 'NanoDrop'} · clean check",
                        "value": f"{biggest:.3f}", "unit": "A (10 mm)",
                        "lines": [f"A{int(w)}  {v:+.3f}" for w, v in found.items()] + [f"noise  {noise:.3f}"],
                        "note": {"clean": "clean", "about at it": "about at the limit"}.get(sure, "wipe and try again"),
                        "curve": {"x0": CURVE_NM[0], "dx": 1,
                                  "y": curve_of(at_nm, a, RELEASED_PATH_MM), "marks": [230, 260, 280]},
                        "seconds": 300}
        return reading

    def _keep_blank(self, m: Machine, b: Blanks, nm: np.ndarray, then: str = "say measure") -> Reading:
        self._unsaved.pop(m.id, None)
        try:
            b.save(self.blank_file(m))
        except OSError as e:   # (the file is for a restart: until then this one does. A full disk was said as "I
            self._unsaved[m.id] = b      # couldn't reach the NanoDrop": a review, 2026-12-22)
            log.warning("nanodrop %s: the blank wasn't kept on disk: %s", m.id, e)
        try:
            self.blanks_file(m).parent.mkdir(parents=True, exist_ok=True)
            with open(self.blanks_file(m), "a", encoding="utf-8") as f:
                f.write(json.dumps({"at": round(b.at), "buffer": b.buffer, "first": [round(b.released.first, 1),
                                                                                   round(b.magnet.first, 1)],
                                    "flashes": [b.released.flashes, b.magnet.flashes],
                                    "spread": [round(b.released.spread, 4), round(b.magnet.spread, 4)]},
                                   ensure_ascii=False) + "\n")
        except OSError as e:
            log.warning("nanodrop %s: how bright the lamp was wasn't kept: %s", m.id, e)
        light = [float(np.mean((x.lit - x.dark)[np.abs(nm - 260) <= WINDOW_NM])) for x in (b.released, b.magnet)]
        log.info("nanodrop %s: blanked (1 mm: %d flashes, %.0f counts at 260 nm, %.1f%% apart; short path: %d flashes, "
                 "%.0f counts, %.1f%%)", m.id, b.released.flashes, light[0], 100 * b.released.spread,
                 b.magnet.flashes, light[1], 100 * b.magnet.spread)
        reading = Reading([f"Blanked, at both paths. Now the sample: lower the arm on it and {then}."])
        reading.detail = {"title": "Blank" + (f" · {b.buffer}" if b.buffer else ""), "value": f"{light[0]:.0f}",
                          "unit": "counts at 260 nm",
                          "rows": [["at 1 mm", f"{light[0]:.0f} counts, {b.released.flashes} flashes a scan"],
                                   ["at the short path", f"{light[1]:.0f} counts, {b.magnet.flashes} flashes a scan"],
                                   ["scans apart", f"{100 * b.released.spread:.1f}% and {100 * b.magnet.spread:.1f}%"]],
                          "notes": [], "curve": light_curve(nm, b.released.lit - b.released.dark)}
        return reading

    def _reading(self, m: Machine, blanks: Blanks, nm: np.ndarray, how: dict, result: "Result | assays.Spectral",
                 ask: Ask = Ask("measure")) -> Reading:
        """A reading kept, written down and said."""
        if how["ratio_measured"] is not None:
            self._keep_ratio(m, how["ratio_measured"])
            log.info("nanodrop %s: the paths' ratio, measured on this sample: %.3f (%d kept, now %.3f)", m.id,
                     how["ratio_measured"], len(self.ratios(m)), self.ratio(m))
        nucleic = isinstance(result, Result)
        spectrum = self._keep(m, nm, how["blank"], how["dark"], how["lit"], result, how, ask.sample, blanks.buffer)
        lines, more = said(result) if nucleic else assays.said(result), []   # (more: what isn't its numbers in words)
        try:
            from .. import notebook
            notebook.add_entry(
                notebook_text(result, m.called, blanks.at, spectrum, ask.sample, blanks.buffer) if nucleic else
                f"{named(m.called, ask.sample)}, {assays.notebook_text(result, path_said(result)).rstrip('.')}. "
                f"B{blank_from(blanks.at, blanks.buffer)[1:]}. Spectrum: {spectrum}")
        except (OSError, ValueError) as e:
            log.warning("nanodrop %s: the reading wasn't written to the notebook: %s", m.id, e)
            more.append("I couldn't write that in your notebook, so note it down yourself.")
        if nucleic:
            log.info("nanodrop %s: %s %.1f ng/ul at %s (260/280 %s, 260/230 %s)", m.id, result.kind, result.ng_ul,
                     path_said(result),
                     f"{result.r280:.2f}" if result.r280 is not None else "-",
                     f"{result.r230:.2f}" if result.r230 is not None else "-")
        else:
            log.info("nanodrop %s: %s %s at %s", m.id, result.kind,
                     f"{assays.amount(result)} {result.unit}" if result.value is not None else "read", path_said(result))
        if result.short and not how.get("ratio_trusted"):
            # Said, not hidden: the number rests on a path length nobody has measured on this instrument yet.
            more.append(f"That was read at the short path, whose length I haven't measured on this one yet, so it "
                        f"could be out by a tenth. {RATIOS_TRUSTED - len(self.ratios(m))} more samples that "
                        f"read between about 150 and 500 will settle it.")
        reading = Reading(lines + more)
        reading.detail = {**self._detail(result, ask.sample, spectrum), "lines": more}
        if nucleic:
            reading.card = card(result, m.called.removeprefix("the ").strip() or "NanoDrop")
        return reading

    @staticmethod
    def _detail(r: "Result | assays.Spectral", sample: str, kept: str) -> dict:
        """For the dashboard's tab: the number, what stands beside it, the curve, and the reading it is kept as."""
        if isinstance(r, Result):
            value, unit, beside, label = f"{r.ng_ul:.1f}" if abs(r.ng_ul) < 1000 else f"{r.ng_ul:.0f}", "ng/µL", rows(r), \
                SHORT[r.kind]
            curve = {"x0": CURVE_NM[0], "dx": 1, "y": r.curve, "marks": [230, 260, 280]}
        else:
            value, unit, label = assays.amount(r) if r.value is not None else "", r.unit, r.label
            beside = assays.rows(r) + [["read at", path_said(r)]]
            curve = {"x0": r.curve_nm[0], "dx": r.curve_nm[1], "y": r.curve, "marks": r.marks}
        # (kept as instruments/<machine>/<year>/<day>/<time-kind>.csv; the readings' own name for it leaves the year out)
        parts = kept.removesuffix(".csv").split("/") if kept.endswith(".csv") else []
        return {"title": label + (f" · {sample}" if sample else ""), "value": value, "unit": unit, "rows": beside,
                "notes": list(r.notes), "curve": curve, "reading": "/".join((parts[1], *parts[3:])) if parts else ""}

    def _read_ranged(self, m: Machine, nd: ND1000, blanks: Blanks, nm: np.ndarray, ask: Ask = Ask("measure")) -> dict:
        """The sample at 1 mm, and at the short path when 1 mm can't read it (or, in range at both, to measure the
        paths' ratio): which exposure the reading stands on, and at what path. Or at the one path they chose."""
        path = "1mm" if ask.what == "cells" else ask.path   # (a millimeter of culture is thin enough for any of them)
        ratio_now = self.ratio(m)
        show = lambda blank, mm: self._curve_so_far(nd.job, ask, nm, blank, mm)   # noqa: E731
        if path == "short":
            nd.window, nd.on_scan = (0.12, 0.97), show(blanks.magnet, RELEASED_PATH_MM / ratio_now)
            only = nd.sample(blanks.magnet)
            return {"ratio_used": round(ratio_now, 4), "ratio_measured": None, "spread": round(only.spread, 4),
                    "scans": only.scans, "ratio_trusted": len(self.ratios(m)) >= RATIOS_TRUSTED,
                    "blank": blanks.magnet, "dark": only.dark, "lit": only.lit,
                    "a": absorbance(blanks.magnet, only.dark, only.lit), "path_mm": RELEASED_PATH_MM / ratio_now,
                    "short": True, "full": only.full}
        nd.window = (0.12, 0.97) if path == "1mm" else (0.12, 0.54)
        nd.on_scan = show(blanks.released, RELEASED_PATH_MM)
        got = nd.sample(blanks.released)
        dark1, lit1 = got.dark, got.lit
        a1 = absorbance(blanks.released, dark1, lit1)
        where, level = READ_AT.get(ask.what, 260.0), _at if ask.what == "cells" else a260_at_path
        if ask.what == "uvvis":   # (whichever of the wavelengths asked for takes the most, and no baseline taken off)
            level = _at
            where = max(ask.at or SCAN_AT, key=lambda w: _at(nm, a1, w))
        a260_1 = level(nm, a1, where)
        share = light_share(blanks.released, dark1, lit1, nm, where)
        out = {f"a{where:.0f}_1mm": round(a260_1, 4), "light_1mm": round(share, 4), "ratio_used": round(ratio_now, 4),
               "ratio_measured": None}
        out["spread"], out["scans"] = round(got.spread, 4), got.scans
        # Which reading stands. The 1 mm path is the one Thermo calibrates, so a reading taken there needs no ratio
        # at all; a short-path reading is only as good as the ratio it is divided by. While that ratio has not been
        # measured on this instrument -- Thermo's nominal 5 against the 4.4 to 4.8 seen here is a tenth of the answer
        # -- a 1 mm reading is preferred wherever it is usable at all, noisier though it is at the dark end.
        ratios = len(self.ratios(m))
        trusted = ratios >= RATIOS_TRUSTED
        stands = share >= MIN_LIGHT_SHARE and (a260_1 <= USE_1MM_UP_TO or not trusted)
        out["ratio_trusted"] = trusted
        # (too little absorbance for the pair to say anything about the paths, or nobody asked for the other one; and a
        # full spectrum's highest point is anywhere at all, on a steep slope as likely as not, so it says nothing of them.
        # And once the ratio is known well enough, a sample that doesn't need the other path isn't flashed for it: a strong
        # one, which is read at both anyway, still adds to it)
        if path == "1mm" or stands and (a260_1 < CALIBRATE_FROM or ask.what == "uvvis" or ratios >= RATIOS_ENOUGH):
            out.update(blank=blanks.released, dark=dark1, lit=lit1, a=a1, path_mm=RELEASED_PATH_MM, short=False,
                       full=got.full)
            return out
        nd.window, nd.on_scan = (0.54, 0.97), None if stands else show(blanks.magnet, RELEASED_PATH_MM / ratio_now)
        short = nd.sample(blanks.magnet)
        am = absorbance(blanks.magnet, short.dark, short.lit)
        a260_m = level(nm, am, where)
        out[f"a{where:.0f}_short"] = round(a260_m, 4)
        # Both paths were read, so their ratio is there to be had -- and it is kept whenever the 1 mm reading is one
        # that would have been trusted on its own: enough of the blank's light left at 260 nm. It used to be kept only
        # where the 1 mm reading was also the one that stood, which threw away every pair above A260 1.0 -- the first
        # real sample measured 4.82 that way and it went unused, leaving Thermo's nominal 5 in its place (2026-12-23).
        if ask.what != "uvvis" and share >= MIN_LIGHT_SHARE and a260_1 >= CALIBRATE_FROM and a260_m > 0.02 \
                and RATIO_RANGE[0] <= a260_1 / a260_m <= RATIO_RANGE[1]:
            out["ratio_measured"] = a260_1 / a260_m
        if stands:
            out.update(blank=blanks.released, dark=dark1, lit=lit1, a=a1, path_mm=RELEASED_PATH_MM, short=False,
                       full=got.full)
        else:
            out.update(blank=blanks.magnet, dark=short.dark, lit=short.lit, a=am,
                       path_mm=RELEASED_PATH_MM / ratio_now, short=True, full=short.full)
            out["spread"], out["scans"] = round(short.spread, 4), short.scans
        return out

    def _keep(self, m: Machine, nm: np.ndarray, blank: Blank, dark: np.ndarray, lit: np.ndarray,
              r: "Result | assays.Spectral", how: dict | None = None, sample: str = "", buffer: str = "") -> str:
        """The whole spectrum, raw counts and all, beside a summary: the reading can be worked out again from it."""
        now = datetime.now()
        folder = _instrument_dir(m) / f"{now:%Y}" / f"{now:%Y-%m-%d}"
        stem = f"{now:%H%M%S}-{r.kind}"
        while any((folder / f"{stem}{end}").exists() for end in (".json", ".csv")):   # (never over another reading: the
            now += timedelta(seconds=1)                                               # hour that comes twice, in autumn)
            folder, stem = _instrument_dir(m) / f"{now:%Y}" / f"{now:%Y-%m-%d}", f"{now:%H%M%S}-{r.kind}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            a = absorbance(blank, dark, lit)
            rows = ["pixel,nm,blank_dark,blank,sample_dark,sample,absorbance_instrument_path"]
            rows += [f"{p},{nm[p]:.3f},{blank.dark[p]:.0f},{blank.lit[p]:.0f},{dark[p]:.0f},{lit[p]:.0f},{a[p]:.5f}"
                     for p in range(PIXELS)]
            (folder / f"{stem}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            whose = {"sample": sample, "buffer": buffer}
            summary = {"kind": r.kind, **{k: v for k, v in whose.items() if v},
                       **(self._nucleic(r) if isinstance(r, Result) else self._other(r)),
                       "path_mm": round(r.path_mm, 4), "read_at": path_said(r),
                       "too_bright": _runs(~_good(nm, blank, (how or {}).get("full"))),
                       "integration_ms": blank.integration_ms, "blank_at": blank.at, "notes": r.notes,
                       "machine": m.id, "at": now.isoformat(timespec="seconds"),
                       **{k: v for k, v in (how or {}).items()
                          if k in ("light_1mm", "ratio_used", "ratio_measured", "spread") or
                          k[0] == "a" and k.endswith(("_1mm", "_short"))},
                       "flashes": blank.flashes, "scans": blank.scans}
            (folder / f"{stem}.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("nanodrop %s: the spectrum wasn't kept: %s", m.id, e)
            return "(not kept)"
        return f"instruments/{m.id}/{now:%Y}/{now:%Y-%m-%d}/{stem}.csv"

    @staticmethod
    def _nucleic(r: Result) -> dict:
        return {"ng_ul": round(r.ng_ul, 2), "a260_10mm": round(r.a260, 4), "a280_10mm": round(r.a280, 4),
                "a230_10mm": round(r.a230, 4), "r280": r.r280, "r230": r.r230,
                **({"factor": r.factor} if r.kind == "other" else {}),
                "a260_10mm_scatter_corrected": round(r.a260_scatter, 4),
                "ng_ul_scatter_corrected": round(r.ng_ul_scatter, 2),
                "scatter": {k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.scatter.items()}}

    @staticmethod
    def _other(r: assays.Spectral) -> dict:
        return {"label": r.label, "value": None if r.value is None else round(r.value, 4), "unit": r.unit,
                "at_10mm": {f"{w:g}": None if v is None else round(v, 4) for w, v in r.at.items()},
                "base_nm": r.base_nm, "r280": r.r280, "give_or_take": None if r.give is None else round(r.give, 4),
                "peaks": [round(p) for p in r.peaks], "rows": assays.rows(r)}

    async def act(self, m: Machine, secret: dict, action: str, sample: str = "") -> Reading:
        import asyncio
        return await asyncio.to_thread(self._act, m, action, sample)


NANODROP = _NanoDrop()


# What is asked to be measured, as it is said at the bench with the arm down on it: "it", "the next one", "my DNA", "sample",
# "RNA sample three", "the DNA in the second sample". (Until 2026-12-24 "Measure sample." went to the language model, which can
# measure nothing: only "the sample" was known.) A sample said with its number or its letter is kept under that, in the
# notebook too.
_NTH = rf"(?P<nth>{'|'.join(NTH)}|\d{{1,3}}(?:st|nd|rd|th))"
_ONE = (rf"(?:(?:the |my )?{_NTH} |(?:the |my |this |that |a |an |another |a second |(?:one|1) more )?"
        r"(?:next |new |same |other |last )?)")
_SAMPLE = r"samples?(?: (?:number |no\.? ?)?(?P<called>\d{1,4} ?[a-z]?|to|too|for|[a-z] ?\d{0,4}))?"


def _measured() -> list[tuple[str, str]]:
    """(how it is asked for, what is measured then) of every way that is known. Each is a pattern of its own, since a sample
    can be named only once in one."""
    do, which = r"(?:measure|quantify)", rf"(?:it|this|that|{_ONE}{_SAMPLE})"
    take = r"take (?:a |an |another |(?:one|1) more )?(?:new )?"
    out = [("measure", "measure"),
           (rf"{do} (?:it|this|that|{_ONE}(?:one|1)|(?:the |its )?concentration)", "measure"),
           (rf"{do} (?:the )?concentration (?:in|of) {which}", "measure")]
    for what, action in ((r"(?:ds ?dna|double[- ]stranded dna|dna)", "measure"), ("rna", "measure_rna"),
                         (r"(?:ss ?dna|single[- ]stranded dna)", "measure_ssdna")):
        its = rf"(?:{what} ){'?' if action == 'measure' else ''}"   # ("the next RNA sample"; DNA where none is said)
        out += [(rf"(?:{do}|nano ?drop) {_ONE}{its}{_SAMPLE}", action),
                (rf"{do} {_ONE}{what}(?: concentration)?", action),
                (rf"{do} (?:the )?{what}(?: concentration)? (?:in|of) {which}", action),
                (rf"{do} {which} as {what}", action),
                (rf"{take}{its}(?:reading|measurement)(?: (?:of|on|from) {which})?", action),
                (rf"{take}(?:reading|measurement) of {_ONE}{what}", action)]
    return out + [(r"nano ?drop (?:it|this|that)(?: one| 1)?", "measure")]   # (as a verb. Its name alone asks for nothing)


_MEASURED = _measured()


def _forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}(?:'?s|s|')?"
    on = rf"(?:on|with|using) {n}"
    return [(rf"blank {n}|blank (?:it |the sample |this )?{on}|{n} blank|take a blank {on}", "blank"),
            (rf"measure {n}|{n} measure(?: dna| the sample| ds ?dna)?", "measure"),
            *((rf"(?:{form}) {on}", action) for form, action in _MEASURED),
            (rf"{n} measure rna", "measure_rna"),
            (rf"{n} measure (?:ss ?dna|single[- ]stranded dna)", "measure_ssdna"),
            (rf"(?:is|are) {n} clean|(?:check|see|test) (?:if |whether )?{n} is clean|{n} clean check|"
             rf"clean check {on}|(?:check|test) (?:the )?pedestals? {on}", "clean")]


KINDS = (Kind(
    "nanodrop", "your NanoDrop", NANODROP, what="a spectrophotometer",
    names=("nanodrop", "nano drop", "nanodrop spectrophotometer", "spectrophotometer"),
    reads="check that it's plugged in and when it was blanked",
    acts="blank it, measure DNA, RNA or single-stranded DNA on it, and check whether it's clean",
    more="Say \"blank\" with your buffer on it, then \"measure DNA\" with the sample. Protein, cells and whole spectra are on its tab of the dashboard, "
         "and every reading is kept with its curve.",
    forms=_forms, its_words=r"\bblank|\bmeasur",
    # (without a name: a NanoDrop, its arm down on the sample, both hands busy)
    bare=((r"blank|blank it|take a blank|blank (?:the )?nano ?drop", "blank"),
          *_MEASURED,
          (r"clean check|check (?:if |whether )?(?:it'?s? |the pedestals? (?:is |are )?)?clean|"
           r"is (?:it|the pedestal) clean|did i get it clean|check the pedestals?", "clean"),
          (r"(?:stop|cancel|abort) (?:the |this |that )?(?:measurement|measuring|blank|blanking|flashing)", "cancel")),
    says={"blank": ("Blanking {}.", "blank {}"), "measure": ("Measuring DNA on {}.", "measure DNA on {}"),
          "measure_rna": ("Measuring RNA on {}.", "measure RNA on {}"),
          "measure_ssdna": ("Measuring single-stranded DNA on {}.", "measure single-stranded DNA on {}"),
          "clean": ("Checking whether {} is clean.", "check whether {} is clean")},
    address="stick:NAME (a Puck stick) or local (Puck's own USB)", usb=f"{VID:04x}:{PID:04x}",
    panel="nanodrop_panel:PANEL"),)
