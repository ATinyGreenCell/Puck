"""The NanoDrop ND-1000: blank it, measure a sample, and what the spectrum says (DNA, RNA, ssDNA).

On the USB it is an Ocean Optics USB2000 (2457:1002) running NanoDrop's own firmware. Its protocol was worked out and
published by others (open-teched-nanodrop, WUR Open Science & Education; PyLabRobot's nanodrop_1000 backend, 2026).
This is Puck's own implementation of what they found:

    OUT 0x02 commands, IN 0x87 text replies, IN 0x82 spectra
    0x08 wake; 0x01 initialise; 0x05 N: calibration slot N, as text after the reply's two first bytes (1-4: the
    wavelength cubic c0..c3 in nm by pixel); 0x02 LO HI: integration time in ms, little-endian (3..65535);
    0x03 FF|00 lamp on|off (off isn't reliable: a USB reset at the end makes sure); 0x0F FF|00 the arm's magnet
    down|up; 0x09: one spectrum, 4096 bytes in 64-byte packets, each 128 bytes the low bytes of 64 pixels then
    their high bytes: 2048 pixels, 0-24 optically black

What Puck adds to theirs: every exposure takes its own dark scan; the integration time is fitted to the blank (never
saturated, never starved); absorbance is normalised to 340 nm and scaled to a 10 mm path, as the NanoDrop's own
software reports it; and a blank is kept on disk, so a restart between blank and sample loses nothing.

    A(λ) = -log10((S - Ds) / (B - Db)), averaged over ±1 nm; A10(λ) = (A(λ) - A(340)) x 10 / path_mm
    ng/µL = A10(260) x 50 (dsDNA), 40 (RNA), 33 (ssDNA)

The paths, and how a reading picks one (as the NanoDrop's own software does, 2026-12-21): with the arm's magnet
released the arm rests on its stop and the light crosses 1 mm of sample; with it engaged (0x0F FF), the short path
(Thermo's 0.2 mm). A blank is taken at both. A sample is read at 1 mm first, and that reading stands while it is in
range: A260 at most 1.0 there (about 500 ng/µL of dsDNA), with at least 5% of the blank's light left at 260 nm.
Otherwise it is read at the short path, good to about 3,700 ng/µL (A260 1.5 there; more: dilute).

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
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from . import Machine, Reading
from .usb import Gone, Timeout, Transport, UsbError, device_id, plugged_in

log = logging.getLogger(__name__)

VID, PID = 0x2457, 0x1002
EP_CMD, EP_DATA, EP_TEXT = 0x02, 0x82, 0x87
PIXELS = 2048
FIRST_LIT = 26            # pixels before this are optically black, or next to it
FULL = 4095               # 12-bit counts
READ_SIZE = 8192          # a spectrum's read: a whole number of 64-byte packets, more than its 4097 bytes
SETTLE_S = 0.2            # after the lamp or the arm changes, before a scan (theirs)
INTEGRATION_MS = 20       # where the fitting starts (theirs)
INTEGRATION_RANGE = (3, 400)
WINDOW_NM = 1.0           # a wavelength's absorbance: the mean over ±1 nm (about 6 pixels)
BASELINE_NM = 340.0
CURVE_NM = (220, 350)     # what the NanoDrop shows for nucleic acids
BLANK_FOR_S = 30 * 60     # an older blank isn't used: blank again
SCANS = 5                 # averaged for each dark and each lit exposure (the NanoDrop's own software flashes on for
                          # seconds; one 40 ms scan was audibly short, and noisier)
FACTORS = {"dsdna": 50.0, "rna": 40.0, "ssdna": 33.0}
SAID = {"dsdna": "double-stranded DNA", "rna": "RNA", "ssdna": "single-stranded DNA"}
SHORT = {"dsdna": "dsDNA", "rna": "RNA", "ssdna": "ssDNA"}
ACT_KINDS = {"measure": "dsdna", "measure_rna": "rna", "measure_ssdna": "ssdna"}
RELEASED_PATH_MM = 1.0    # the magnet released, the arm on its stop: Thermo's 1 mm, the reference
NOMINAL_RATIO = 5.0       # 1 mm over the short path as Thermo gives them (0.2 mm): until three ratios are measured
USE_1MM_UP_TO = 1.0       # A260 at 1 mm, baseline off, above this (~500 ng/µL dsDNA): read at the short path
MIN_LIGHT_SHARE = 0.05    # at 1 mm, less of the blank's light than this left at 260 nm: too dark to trust
NO_LIGHT_SHARE = 0.03     # less than this left at 340 nm, where no nucleic acid takes any: the arm is up, or no flash
CALIBRATE_FROM = 0.3      # A260 at 1 mm from this up to USE_1MM_UP_TO: read at both paths, their ratio kept
RATIO_RANGE = (3.0, 7.0)  # a ratio outside this is a bad pair of readings, not the paths
RATIOS_KEPT = 25
RATIOS_TRUSTED = 3        # measured ratios before their median replaces the nominal one
TOO_STRONG_A = 1.5        # A260 at the short path above this: past what it reads well (dilute)
TOO_WEAK_NG = 2.0         # dsDNA ng/µL below this is noise on an ND-1000
# What ends an act: lamp off, magnet up, and then a USB reset, for the lamp-off command alone has left the lamp on. A
# stick does it by itself (sticks.py, "lost") if its connection ends in the middle of one.
OFF = (b"\x03\x00", b"\x0f\x00")
LOST = {"write": [[EP_CMD, base64.b64encode(data).decode()] for data in OFF], "reset": True}


class NanoDropError(Exception):
    """Said to the user as it is: what went wrong, in a sentence."""


# ---- the instrument ----

class ND1000:
    def __init__(self, link: Transport) -> None:
        self.link = link
        self.coeffs: list[float] | None = None
        self.integration_ms = INTEGRATION_MS

    def _cmd(self, *data: int) -> None:
        self.link.write(EP_CMD, bytes(data), 1000)

    def _flush(self, ep: int, size: int = 512) -> int:
        """Read until nothing more comes: whatever a scan that went wrong left queued (seen: 4161 bytes). How much."""
        drained = 0
        for _ in range(64):
            try:
                got = self.link.read(ep, size, 50)
            except Timeout:
                break
            if not got:
                break
            drained += len(got)
        return drained

    def setup(self, coeffs: list[float] | None = None) -> None:
        for ep in (EP_CMD, EP_DATA, EP_TEXT):
            try:
                self.link.clear_halt(ep)
            except Gone:
                raise
            except UsbError:   # (best effort: some systems refuse it on an endpoint that isn't halted)
                pass
        self._cmd(0x08)
        time.sleep(0.1)
        self._cmd(0x01)
        time.sleep(0.2)
        self.coeffs = coeffs or [self._slot(i) for i in (1, 2, 3, 4)]
        nm = self.wavelengths()
        if not (150 < nm[0] < 300 and 500 < nm[-1] < 1200 and np.all(np.diff(nm) > 0)):
            raise NanoDropError("its wavelength calibration doesn't make sense, so I won't trust a reading")

    def _slot(self, i: int) -> float:
        for attempt in range(2):
            self._cmd(0x05, i)
            time.sleep(0.05)
            reply = self.link.read(EP_TEXT, 64, 500)
            if len(reply) > 2 and (reply[0] != 0x05 or reply[1] != i) and attempt == 0:
                self._flush(EP_TEXT, 64)   # (a reply left from before: ask again)
                continue
            text = reply[2:].split(b"\0", 1)[0].decode("ascii", "replace").strip()
            try:
                return float(text)
            except ValueError:
                if attempt:
                    raise NanoDropError("it didn't give its calibration") from None
        raise NanoDropError("it didn't give its calibration")

    def wavelengths(self) -> np.ndarray:
        c0, c1, c2, c3 = self.coeffs or (0.0, 0.0, 0.0, 0.0)
        p = np.arange(PIXELS, dtype=float)
        return c0 + c1 * p + c2 * p ** 2 + c3 * p ** 3

    def _integration(self, ms: int) -> None:
        ms = int(min(max(ms, INTEGRATION_RANGE[0]), INTEGRATION_RANGE[1]))
        self.integration_ms = ms
        self._cmd(0x02, ms & 0xFF, ms >> 8)

    def scan(self) -> np.ndarray:
        """One spectrum. On the wire (measured on an ND-1000, 2026-12-21): 64 packets of 64 bytes, then a packet
        of one byte, 0x69. Every read asks for a whole number of packets, more than a spectrum: it ends on that short
        packet, and a packet never comes bigger than the room left for it (a read of 4031 bytes did: "Overflow")."""
        if left := self._flush(EP_DATA):
            log.info("nanodrop: %d bytes were still queued from before: drained", left)
        self._cmd(0x09)
        wait = 1500 + 2 * self.integration_ms
        raw = b""
        while len(raw) < 4097 and not (len(raw) == 4096 and raw[-1:] != b"\x69"):
            more = self.link.read(EP_DATA, READ_SIZE, wait)   # (a link that hands back less: asked again)
            if not more:
                break
            raw += more
            if len(more) % 64:   # (a short packet: the spectrum has ended)
                break
        if len(raw) < 4096:
            raise NanoDropError("a spectrum came back short")
        if len(raw) > 4096 and raw[4096] != 0x69:
            raise NanoDropError("a spectrum came back out of step")
        groups = np.frombuffer(raw[:4096], dtype=np.uint8).reshape(32, 128)
        low, high = groups[:, :64].reshape(-1).astype(np.uint16), groups[:, 64:].reshape(-1).astype(np.uint16)
        return ((high << 8) | low).astype(float)

    def exposure(self, scans: int = SCANS, magnet: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """(dark, lit): the mean of `scans` scans with the lamp off, then with it on; the arm's magnet engaged (the
        short path) or released (1 mm)."""
        self._cmd(0x03, 0x00)
        self._cmd(0x0F, 0xFF if magnet else 0x00)
        try:
            time.sleep(SETTLE_S)
            dark = np.mean([self.scan() for _ in range(scans)], axis=0)
            self._cmd(0x03, 0xFF)
            time.sleep(SETTLE_S)
            lit = np.mean([self.scan() for _ in range(scans)], axis=0)
        finally:
            try:
                self._cmd(0x03, 0x00)
                self._cmd(0x0F, 0x00)
            except UsbError:
                pass
        return dark, lit

    def blank(self, magnet: bool = True) -> "Blank":
        """A blank at one path, with the integration time fitted so the brightest of 230-300 nm sits well inside the
        counts."""
        nm = self.wavelengths()
        used = (nm >= 225) & (nm <= 345)    # everything a reading uses, the 340 nm baseline included
        band = (nm >= 230) & (nm <= 300)
        ms = INTEGRATION_MS
        for _ in range(4):
            self._integration(ms)
            dark, lit = self.exposure(1, magnet)   # (fitting: one scan is enough to see the counts)
            top = float(np.max((lit - dark)[band]))
            if np.max(lit[used]) >= FULL - 60 and ms > INTEGRATION_RANGE[0]:
                ms = max(INTEGRATION_RANGE[0], ms // 2)
                continue
            if top < 800 and ms < INTEGRATION_RANGE[1]:
                ms = min(INTEGRATION_RANGE[1], ms * 2)
                continue
            break
        dark, lit = self.exposure(SCANS, magnet)
        light = (lit - dark)[(nm >= 255) & (nm <= 265)]
        if float(np.median(light)) < 60:
            raise NanoDropError("there was almost no light at 260 nanometers. Is the arm down on the blank?")
        return Blank(dark=dark, lit=lit, integration_ms=self.integration_ms, coeffs=list(self.coeffs or ()),
                     at=time.time(), magnet=magnet)

    def sample(self, blank: "Blank") -> tuple[np.ndarray, np.ndarray]:
        """The sample at the blank's own path and integration time."""
        self._integration(blank.integration_ms)
        return self.exposure(SCANS, blank.magnet)

    def close(self) -> None:
        """See OFF."""
        for data in OFF:
            try:
                self._cmd(*data)
            except UsbError:
                pass
        try:
            self.link.reset()
        except UsbError:
            pass


@dataclass
class Blank:
    dark: np.ndarray
    lit: np.ndarray
    integration_ms: int
    coeffs: list[float]
    at: float
    magnet: bool = True     # taken at the short path (the magnet engaged), or at 1 mm


@dataclass
class Blanks:
    """A blank at each path: what every reading is measured against. Kept on disk (blank.npz, version 2): a blank
    from before the paths were both read (version 1, the short path alone) isn't used: blank again."""
    released: Blank
    magnet: Blank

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
        np.savez(tmp, v=2, coeffs=np.array(r.coeffs), dark_r=r.dark, lit_r=r.lit, ms_r=r.integration_ms, at_r=r.at,
                 dark_m=m.dark, lit_m=m.lit, ms_m=m.integration_ms, at_m=m.at)
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "Blanks | None":
        try:
            with np.load(path) as f:
                if int(f["v"]) != 2:
                    return None
                coeffs = [float(c) for c in f["coeffs"]]
                return cls(released=Blank(f["dark_r"], f["lit_r"], int(f["ms_r"]), coeffs, float(f["at_r"]), False),
                           magnet=Blank(f["dark_m"], f["lit_m"], int(f["ms_m"]), coeffs, float(f["at_m"]), True))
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
    too_strong: bool = False
    path_mm: float = RELEASED_PATH_MM
    short: bool = False           # read at the short path (the magnet engaged)


def _at(nm: np.ndarray, a: np.ndarray, where: float) -> float:
    near = np.abs(nm - where) <= WINDOW_NM
    if not np.any(near):
        return float(np.interp(where, nm, a))
    return float(np.mean(a[near]))


def absorbance(blank: Blank, dark: np.ndarray, lit: np.ndarray) -> np.ndarray:
    b = np.maximum(blank.lit - blank.dark, 1.0)
    s = np.maximum(lit - dark, 1.0)
    return -np.log10(s / b)


def a260_at_path(nm: np.ndarray, a: np.ndarray) -> float:
    """A260 at the instrument's own path, the 340 nm baseline taken off: what decides which path a reading uses."""
    lit_px = slice(FIRST_LIT, PIXELS - 1)
    return _at(nm[lit_px], a[lit_px], 260.0) - _at(nm[lit_px], a[lit_px], BASELINE_NM)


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


def analyse(nm: np.ndarray, a: np.ndarray, kind: str = "dsdna", path_mm: float = RELEASED_PATH_MM,
            lit: np.ndarray | None = None) -> Result:
    """From the absorbance by pixel (at the instrument's own path) to what is said and shown."""
    lit_px = slice(FIRST_LIT, PIXELS - 1)
    nm, a = nm[lit_px], a[lit_px]
    scale = 10.0 / path_mm
    base = _at(nm, a, BASELINE_NM)
    a260_raw = _at(nm, a, 260.0) - base
    a260, a280, a230 = (scale * (_at(nm, a, w) - base) for w in (260.0, 280.0, 230.0))
    ng = a260 * FACTORS[kind]
    r280 = a260 / a280 if a280 > 0.005 * scale else None
    r230 = a260 / a230 if a230 > 0.005 * scale else None
    curve = curve_of(nm, a, path_mm)
    notes, too_strong = [], False
    if lit is not None:
        band = (nm >= 225) & (nm <= 345)
        if np.max(lit[lit_px][band]) >= FULL - 20:
            notes.append("The sample saturated the detector, so I don't trust that reading.")
    if a260_raw > TOO_STRONG_A:
        too_strong = True
        notes.append("That's more than the NanoDrop reads well: dilute it ten times and measure again.")
    if a260 < -0.02 * scale:
        notes.append("It read lighter than the blank: blank again with the same buffer.")
    elif ng < TOO_WEAK_NG * FACTORS[kind] / 50:
        notes.append("That's at the bottom of what the NanoDrop can measure.")
    elif r230 is not None and r230 < 1.5:
        notes.append("260 over 230 is low: salt or guanidine carried over?")
    elif r280 is not None and r280 < (1.9 if kind == "rna" else 1.7):
        notes.append("260 over 280 is low: protein or phenol carried over?")
    return Result(kind=kind, ng_ul=ng, a260=a260, a280=a280, a230=a230, r280=r280, r230=r230, curve=curve,
                  notes=notes, too_strong=too_strong, path_mm=path_mm)


def _spoken_number(x: float) -> str:
    if abs(x) >= 20:
        return f"{x:.0f}"
    return f"{x:.1f}"


def said(r: Result) -> list[str]:
    floor = TOO_WEAK_NG * FACTORS[r.kind] / 50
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


def path_said(r: Result) -> str:
    return "1 mm" if not r.short else f"{r.path_mm:.2f} mm".replace(".00 mm", " mm")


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


def notebook_text(r: Result, called: str, blank_at: float, spectrum: str) -> str:
    ratios = ", ".join(x for x in (f"260/280 {r.r280:.2f}" if r.r280 is not None else "",
                                   f"260/230 {r.r230:.2f}" if r.r230 is not None else "") if x)
    text = (f"{called[:1].upper() + called[1:]}, {SHORT[r.kind]}: {r.ng_ul:.1f} ng/µL" + (f" ({ratios})" if ratios else "")
            + f". A260 {r.a260:.3f} at 10 mm, read at {path_said(r)}, blank from "
            f"{datetime.fromtimestamp(blank_at):%H:%M}.")
    if r.notes:
        text += " " + r.notes[0]
    return text + f" Spectrum: {spectrum}"


# ---- Puck's machine kind ----

def _instrument_dir(m: Machine) -> Path:
    from . import machines_file
    return machines_file().with_name("instruments") / m.id


class _NanoDrop:
    """A machine of kind "nanodrop" (machines/__init__.py): address "stick:NAME" (a Puck stick, sticks.py) or
    "local" (plugged into the machine Puck runs on). Acts: blank, measure (dsDNA), measure_rna, measure_ssdna."""
    ACTS = {"blank", "measure", "measure_rna", "measure_ssdna"}
    ACT_S = 45.0   # (a blank fits its integration time at both paths: up to ten exposures, through a stick)

    def __init__(self) -> None:
        self._locks: dict[str, threading.Lock] = {}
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

    def _status(self, m: Machine) -> Reading:
        from .sticks import HUB
        want = str(m.extra.get("usb") or f"{VID:04x}:{PID:04x}")
        if m.address.startswith("stick:"):
            stick = m.address.split(":", 1)[1]
            conn = HUB.live(stick)   # (connected, and still holding its key)
            if conn is None and HUB.loop is None:   # (tools/puck machines try: a process of its own, no sticks)
                return Reading([f"{m.said} is on {self._where(m)}. Only the running Puck sees its sticks: ask Puck "
                                "how it is."], ok=False)
            if conn is None:
                return Reading([f"I can't see {m.called}: {self._where(m)} isn't connected."], ok=False)
            if not any(d.get("dev") == want for d in conn.devices):
                return Reading([f"{self._where(m)[:1].upper() + self._where(m)[1:]} is connected, but {m.called} "
                                "isn't plugged into it."], ok=False)
        else:   # (nothing looked, and one lying unplugged on the bench "is plugged in": a review, 2026-12-22)
            try:
                there = plugged_in([device_id(want)])
            except UsbError as e:   # (no USB library, say)
                return Reading([f"I can't look at {m.called}: {e}."], ok=False)
            if not any(str(m.extra.get("serial") or "") in ("", d["serial"]) for d in there):
                return Reading([f"{m.said} isn't plugged into {self._where(m)}."], ok=False)
        b = self._last_blank(m)
        if b is None:
            blanked = "It hasn't been blanked at both paths yet."
        elif b.fresh:
            blanked = f"It was blanked {int(time.time() - b.at) // 60} minutes ago."
        else:   # ("blanked 45 minutes ago" sounded like one that would do, and measuring refuses it)
            blanked = "Its last blank is too old to measure with, so blank it again first."
        return Reading([f"{m.said} is plugged in through {self._where(m)}. {blanked}"])

    async def status(self, m: Machine, secret: dict) -> Reading:
        import asyncio
        return await asyncio.to_thread(self._status, m)

    def _act(self, m: Machine, action: str) -> Reading:
        lock = self._locks.setdefault(m.id, threading.Lock())
        if not lock.acquire(timeout=1.0):
            return Reading([f"{m.said} is already busy with a measurement."], ok=False)
        try:
            return self._do(m, action)
        finally:
            lock.release()

    def _do(self, m: Machine, action: str) -> Reading:
        blanks = None
        if action != "blank":
            blanks = self._blank(m)
            if blanks is None:
                return Reading([f"Blank {m.called} first: put the buffer on, lower the arm, and say blank."], ok=False)
        try:
            link = self._link(m)
        except Gone as e:
            log.info("nanodrop %s: not reached (%s)", m.id, e)
            return Reading([f"I can't reach {m.called}: {self._where(m)} doesn't have it."], ok=False)
        except UsbError as e:
            log.warning("nanodrop %s: couldn't open it: %s", m.id, e)
            return Reading([f"I couldn't open {m.called}: {e}."], ok=False)
        nd = ND1000(link)
        try:
            # (its calibration is asked for every time, which takes half a second: it may be another instrument in the
            # same place. Kept from the blank until the sample, it said nothing about the one that measured the sample,
            # and a wrong concentration was given without a word: a review, 2026-12-22)
            nd.setup()
            if action == "blank":
                b = Blanks(released=nd.blank(magnet=False), magnet=nd.blank(magnet=True))
                self._unsaved.pop(m.id, None)
                try:
                    b.save(self.blank_file(m))
                except OSError as e:   # (the file is for a restart: until then this one does. A full disk was said as
                    self._unsaved[m.id] = b      # "I couldn't reach the NanoDrop": a review, 2026-12-22)
                    log.warning("nanodrop %s: the blank wasn't kept on disk: %s", m.id, e)
                log.info("nanodrop %s: blanked (1 mm: %d ms, short path: %d ms)", m.id, b.released.integration_ms,
                         b.magnet.integration_ms)
                return Reading([f"Blanked, at both paths. Now the sample: lower the arm on it and say measure."])
            assert blanks is not None
            if blanks.coeffs and nd.coeffs and any(abs(x - y) > 1e-9 for x, y in zip(blanks.coeffs, nd.coeffs)):
                return Reading(["That blank came from another instrument's calibration: blank again."], ok=False)
            nm = nd.wavelengths()
            kind = ACT_KINDS[action]
            how = self._read_ranged(m, nd, blanks, nm)
            blank, dark, lit = how["blank"], how["dark"], how["lit"]
            if light_share(blank, dark, lit, nm, BASELINE_NM) < NO_LIGHT_SHARE:
                # (noise over noise was hundreds of nanograms per microliter, for the notebook too: an audit, 2026-12-22)
                raise NanoDropError("there was almost no light. Is the arm down on the sample?")
            result = analyse(nm, how["a"], kind, how["path_mm"], lit)
            result.short = how["short"]
        except NanoDropError as e:
            return Reading([f"{m.said}: {e}"], ok=False)
        except Gone:
            return Reading([f"{m.called[:1].upper() + m.called[1:]} went away in the middle of it."], ok=False)
        except (Timeout, UsbError) as e:
            log.warning("nanodrop %s: %s failed: %s: %s", m.id, action, type(e).__name__, e)
            return Reading([f"{m.said} stopped answering in the middle, so there's no reading."], ok=False)
        finally:
            nd.close()
            link.close()
        if how["ratio_measured"] is not None:
            self._keep_ratio(m, how["ratio_measured"])
            log.info("nanodrop %s: the paths' ratio, measured on this sample: %.3f (now %.3f)", m.id,
                     how["ratio_measured"], self.ratio(m))
        spectrum = self._keep(m, nm, blank, dark, lit, result, how)
        lines = said(result)
        try:
            from .. import notebook
            notebook.add_entry(notebook_text(result, m.called, blanks.at, spectrum))
        except (OSError, ValueError) as e:
            log.warning("nanodrop %s: the reading wasn't written to the notebook: %s", m.id, e)
            lines.append("I couldn't write that in your notebook, so note it down yourself.")
        log.info("nanodrop %s: %s %.1f ng/ul at %s (260/280 %s, 260/230 %s)", m.id, result.kind, result.ng_ul,
                 path_said(result),
                 f"{result.r280:.2f}" if result.r280 is not None else "-",
                 f"{result.r230:.2f}" if result.r230 is not None else "-")
        reading = Reading(lines)
        reading.card = card(result, m.called.removeprefix("the ").strip() or "NanoDrop")
        return reading

    def _read_ranged(self, m: Machine, nd: ND1000, blanks: Blanks, nm: np.ndarray) -> dict:
        """The sample at 1 mm, and at the short path when 1 mm can't read it (or, in range at both, to measure the
        paths' ratio): which exposure the reading stands on, and at what path."""
        dark1, lit1 = nd.sample(blanks.released)
        a1 = absorbance(blanks.released, dark1, lit1)
        a260_1 = a260_at_path(nm, a1)
        share = light_share(blanks.released, dark1, lit1, nm)
        ratio_now = self.ratio(m)
        out = {"a260_1mm": round(a260_1, 4), "light_1mm": round(share, 4), "ratio_used": round(ratio_now, 4),
               "ratio_measured": None}
        if a260_1 <= USE_1MM_UP_TO and share >= MIN_LIGHT_SHARE:
            out.update(blank=blanks.released, dark=dark1, lit=lit1, a=a1, path_mm=RELEASED_PATH_MM, short=False)
            if a260_1 >= CALIBRATE_FROM:
                darkm, litm = nd.sample(blanks.magnet)
                a260_m = a260_at_path(nm, absorbance(blanks.magnet, darkm, litm))
                out["a260_short"] = round(a260_m, 4)
                if a260_m > 0.02 and RATIO_RANGE[0] <= a260_1 / a260_m <= RATIO_RANGE[1]:
                    out["ratio_measured"] = a260_1 / a260_m
            return out
        darkm, litm = nd.sample(blanks.magnet)
        am = absorbance(blanks.magnet, darkm, litm)
        out["a260_short"] = round(a260_at_path(nm, am), 4)
        out.update(blank=blanks.magnet, dark=darkm, lit=litm, a=am, path_mm=RELEASED_PATH_MM / ratio_now, short=True)
        return out

    def _keep(self, m: Machine, nm: np.ndarray, blank: Blank, dark: np.ndarray, lit: np.ndarray, r: Result,
              how: dict | None = None) -> str:
        """The whole spectrum, raw counts and all, beside a summary: the reading can be worked out again from it."""
        now = datetime.now()
        folder = _instrument_dir(m) / f"{now:%Y}" / f"{now:%Y-%m-%d}"
        stem = f"{now:%H%M%S}-{r.kind}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            a = absorbance(blank, dark, lit)
            rows = ["pixel,nm,blank_dark,blank,sample_dark,sample,absorbance_instrument_path"]
            rows += [f"{p},{nm[p]:.3f},{blank.dark[p]:.0f},{blank.lit[p]:.0f},{dark[p]:.0f},{lit[p]:.0f},{a[p]:.5f}"
                     for p in range(PIXELS)]
            (folder / f"{stem}.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            summary = {"kind": r.kind, "ng_ul": round(r.ng_ul, 2), "a260_10mm": round(r.a260, 4),
                       "a280_10mm": round(r.a280, 4), "a230_10mm": round(r.a230, 4), "r280": r.r280, "r230": r.r230,
                       "path_mm": round(r.path_mm, 4), "read_at": path_said(r),
                       "integration_ms": blank.integration_ms, "blank_at": blank.at, "notes": r.notes,
                       "machine": m.id, "at": now.isoformat(timespec="seconds"),
                       **{k: v for k, v in (how or {}).items()
                          if k in ("a260_1mm", "a260_short", "light_1mm", "ratio_used", "ratio_measured")}}
            (folder / f"{stem}.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
        except OSError as e:
            log.warning("nanodrop %s: the spectrum wasn't kept: %s", m.id, e)
            return "(not kept)"
        return f"instruments/{m.id}/{now:%Y}/{now:%Y-%m-%d}/{stem}.csv"

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        import asyncio
        return await asyncio.to_thread(self._act, m, action)


NANODROP = _NanoDrop()
