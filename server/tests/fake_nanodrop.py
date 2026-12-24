"""A NanoDrop ND-1000 to test against: the bytes it speaks, and how it behaves, as measured on one of them (2026-12-21
and 23). What matters of it:

- its detector integrates all the time, one integration after another. 0x09 gets the one in progress, at its end; it keeps
  that spectrum until it is fetched, and a second 0x09 before then is lost;
- its lamp doesn't glow, it flashes, about every ten milliseconds while it is lit, and a flash counts in the integration it
  falls in;
- read from while its lamp flashes, it comes off its USB, and stays lit;
- it keeps one answer (0x87) until that is fetched, and has none for what it is asked meanwhile;
- 0x01 (initialise) queues a spectrum nobody asked for;
- a USB reset empties what it had queued, and changes nothing else.

Its time is its own (`now`), moved on by what is asked of it, so that seconds of it take none. With a clock it runs in
real time, for the stick's own program (stick/test).
"""

from __future__ import annotations

import numpy as np

from puck_server.machines.usb import Gone, Timeout, run_steps

EP_CMD, EP_DATA, EP_TEXT = 0x02, 0x82, 0x87
PIXELS = 2048
COEFFS = (180.0, 0.36, -1.5e-5, -1e-9)
SERIAL = "A000"
BLACK = 235.0
NOISE = 2.7               # counts, in every pixel of every scan
SHOT = 0.08               # and this much of the light, as its variance
READOUT_S = 0.022
USB_S = 0.0004            # a command or a packet, beside the instrument
# After the lamp is told on: when each flash comes, how strong it is against the first, and how far the lamp's own
# clock wanders from scan to scan. Measured on an ND-1000, 2026-12-23: 465 counts at 260 nm for the first
# flash and about 240 for each one after it, and holds of 15 to 21 ms that gave a different number of flashes each time.
FLASHES_AT = (0.0145, 0.0205, 0.0275, 0.0345, 0.0415)
FLASH_LATER = 0.52
JITTER_S = 0.003
# One flash, arm down and dry: counts above the dark
LIGHT_NM = [180, 215, 225, 230, 240, 260, 280, 300, 320, 340, 400, 450, 478, 484, 490, 500, 600, 700, 750, 800, 900]
LIGHT = [0, 5, 54, 188, 300, 412, 356, 430, 309, 316, 700, 1162, 1300, 3056, 1300, 1114, 543, 228, 100, 44, 5]


def pack(pixels: np.ndarray) -> bytes:
    px = pixels.astype(np.uint16).reshape(32, 64)
    out = bytearray()
    for group in px:
        out += bytes((group & 0xFF).astype(np.uint8)) + bytes((group >> 8).astype(np.uint8))
    return bytes(out)


def flashes(on_s: float, shift: float = 0.0) -> list[tuple[float, float]]:
    """(when, how strong) of each flash of a lamp lit for so long, its own clock `shift` seconds out."""
    return [(at + shift, 1.0 if i == 0 else FLASH_LATER)
            for i, at in enumerate(FLASHES_AT) if at + shift < on_s]


class FakeND:
    """The sample's absorbance at the instrument's path is `self.absorb(nm)`."""

    def __init__(self, lamp_scale: float = 1.0, ng_ul: float = 0.0, offset: float = 0.0, path_r: float = 1.0,
                 path_m: float = 0.2, light_r: float = 0.85, clock=None):
        """path_r: the path with the magnet released (1 mm); path_m: with it engaged (one ND-1000's: 1/4.4
        of 1 mm, not Thermo's 0.2); light_r: how much of the light gets through at 1 mm, against the short path."""
        self.clock, self._now = clock, 100.0
        self.lamp = self.magnet = False
        self.lamp_scale, self.offset, self.path_r, self.path_m, self.light_r = lamp_scale, offset, path_r, path_m, light_r
        self.ng_ul = ng_ul
        self.on_sample = False     # the blank first, then the sample
        self.turbid = 0.0          # how much it scatters, as absorbance at 340 nm and 10 mm
        self.shape = None          # nm -> absorbance over 10 mm, for a sample that isn't DNA
        self.room = 0.0            # the arm up: counts a second of the room's light, at its brightest
        self.glows = None          # nm -> counts, seen in every integration (something that glows by itself)
        self.afterglow_s = 0.0     # what a flash leaves glowing, and for how long
        self.coeffs = COEFFS
        self.serial = SERIAL
        self.rng = np.random.default_rng(7)

        self.integration_ms = self._next_ms = 20
        self._begun = self.now     # the integration in progress
        self._asked = None         # (begins, ends) of the one that was asked for, until it is fetched
        self._magnet_then = False
        self.text = b""
        self.data = b""
        self.burns: list[list] = []     # [on, off or None, how far its flash clock is out]: when it has been lit

        self.told = []             # every command, in order
        self.reset_called = 0
        self.awake = True
        self.reads_lit = 0         # times it was read from while lit
        self.shy = True            # and it comes off its USB for that
        self.drops_on = {}         # {command: how many times it drops off its USB as it takes it}
        self.away_for = 3
        self.away = 0              # off its USB for this many more tries to open it (it stays as it is: a lamp stays lit)
        self.forgets = False       # and it had no power meanwhile: it has to be woken, and told everything again
        self.off_ignored = 0       # "lamp off" does nothing this many times
        self.off_needs_reset = False   # or not until it has been reset since it was lit
        self.reset_since_lit = True
        self.mum = False           # it doesn't answer 0xFE
        self.spoils = []           # what becomes of the next spectra: a function of their bytes, or None for nothing

    # ---- its time ----

    @property
    def now(self) -> float:
        return self.clock() if self.clock else self._now

    def sleep(self, seconds: float) -> None:
        if not self.clock:
            self._now += max(0.0, seconds)

    def monotonic(self) -> float:
        return self.now

    def lamp_on_now(self) -> None:
        """Its lamp lit by something other than an order: for a test that wants one that is already on."""
        self.lamp, self.reset_since_lit = True, False
        self.burns.append([self.now, None, self.rng.uniform(-JITTER_S, JITTER_S)])

    # ---- its light ----

    @property
    def nm(self) -> np.ndarray:
        p, c = np.arange(PIXELS, dtype=float), self.coeffs
        return c[0] + c[1] * p + c[2] * p ** 2 + c[3] * p ** 3

    def absorb(self, nm):
        if not self.on_sample:
            return np.zeros_like(nm)
        a10 = self.shape(nm) if self.shape else self.ng_ul / 50.0 * np.interp(nm, SHAPE_NM, SHAPE_A)
        # A cloudy sample scatters as well: Rayleigh, as the fourth power of the wavelength. `turbid` is how much
        # absorbance that is at 340 nm, at 10 mm.
        if self.turbid:
            a10 = a10 + self.turbid * (340.0 / np.asarray(nm, dtype=float)) ** 4
        return a10 * (self.path_m if self.magnet else self.path_r) / 10.0 + self.offset

    @property
    def lit_s(self) -> float:
        """For how long its lamp has been lit, in all."""
        return sum((off or self.now) - on for on, off, _ in self.burns)

    @property
    def flashed(self) -> int:
        """How many times it has."""
        return sum(len(flashes((off or self.now) - on, shift)) for on, off, shift in self.burns)

    def _light(self, begins: float, ends: float) -> np.ndarray:
        nm, energy, glow = self.nm, 0.0, 0.0
        for on, off, shift in self.burns:
            for at, strong in flashes((off or ends) - on, shift):
                strong *= 1 + self.rng.normal(0, 0.005)
                if begins <= on + at < ends:
                    energy += strong
                if self.afterglow_s and on + at < ends:
                    since = max(0.0, begins - on - at)
                    glow += strong * (np.exp(-since / self.afterglow_s) - np.exp(-(ends - on - at) / self.afterglow_s))
        light = (energy * self.lamp_scale * (1.0 if self.magnet else self.light_r) * np.interp(nm, LIGHT_NM, LIGHT)
                 * 10 ** (-self.absorb(nm)))
        light = light + self.room * (ends - begins) * np.exp(-((nm - 560) / 90) ** 2)
        if self.glows is not None:
            light = light + self.glows(nm)
        if glow:
            light = light + glow * self.lamp_scale * np.interp(nm, LIGHT_NM, LIGHT)
        light[:25] = 0             # (optically black, as the real one's are)
        return light

    def _spectrum(self, begins: float, ends: float) -> bytes:
        light = self._light(begins, ends)
        counts = BLACK + 0.011 * (ends - begins) * 1000 + light
        counts = counts + self.rng.normal(0, 1, PIXELS) * np.sqrt(NOISE ** 2 + SHOT * light)
        raw = pack(np.clip(np.round(counts), 0, 4095)) + b"\x69"
        spoil = self.spoils.pop(0) if self.spoils else None
        return spoil(raw) if spoil else raw

    def _roll(self) -> None:
        """To the integration that is in progress now."""
        while (over := self.now - self._begun - self.integration_ms / 1000) >= 0:
            ahead = int(over / (self.integration_ms / 1000)) if self.integration_ms == self._next_ms else 0
            self._begun += (1 + ahead) * self.integration_ms / 1000
            self.integration_ms = self._next_ms

    def _ask(self) -> None:
        self._roll()
        if self._asked is None and not self.data:
            self._asked = (self._begun, self._begun + self.integration_ms / 1000)

    # ---- its USB ----

    def _drop(self) -> None:
        self.away = self.away_for
        self.data, self._asked, self.text = b"", None, b""
        if self.forgets:
            if self.lamp:
                self.burns[-1][1] = self.now
            self.lamp = self.magnet = self.awake = False
            self.integration_ms = self._next_ms = 100

    def open(self):
        self.sleep(USB_S)
        if self.away:
            self.away -= 1
            raise Gone("it isn't plugged in")

    def write(self, ep, data, timeout_ms=1000):
        assert ep == EP_CMD, ep
        self.sleep(USB_S)
        if self.away:
            raise Gone("the device isn't plugged in")
        data = bytes(data)
        self.told.append(data)
        op, had = data[0], self.text
        if op == 0x01:
            self.awake = True
            self._ask()
        elif op == 0x02:
            self._roll()
            self._next_ms = data[1] | (data[2] << 8)
        elif op == 0x03 and data[1]:
            if not self.lamp:
                self.burns.append([self.now, None, self.rng.uniform(-JITTER_S, JITTER_S)])
            self.lamp, self.reset_since_lit = True, False
        elif op == 0x03 and self.off_ignored:
            self.off_ignored -= 1
        elif op == 0x03 and (self.reset_since_lit or not self.off_needs_reset):
            if self.lamp:
                self.burns[-1][1] = self.now
            self.lamp = False
        elif op == 0x05:
            text = {0: self.serial, 5: "0.9961", 14: "0", 15: "01 000 025", 16: "A40 F",
                    **{i + 1: repr(c) for i, c in enumerate(self.coeffs)}, **{i: "0" for i in range(6, 14)}}.get(data[1])
            if data[1] < 20:
                self.text = bytes([5, data[1]]) + (b"\xff" * 15 if text is None else text.encode().ljust(15, b"\0")[:15])
        elif op == 0x08:
            self.text = b"\x08" + self.serial.encode().ljust(16, b"\0")
        elif op == 0x09 and self.awake:
            self._ask()
        elif op == 0x0F:
            self.magnet = data[1] == 0xFF
        elif op == 0xFE and not self.mum:
            self._roll()
            self.text = (b"\x08\x00" + self._next_ms.to_bytes(2, "big") + bytes([self.lamp, 0, self._asked is not None])
                         ).ljust(16, b"\0")
        if had:
            self.text = had        # (one answer, until it is fetched)
        if self.drops_on.get(data):
            self.drops_on[data] -= 1
            self._drop()
        return len(data)

    def read(self, ep, size, timeout_ms=1000):
        if self.away:
            raise Gone("the device was unplugged")
        if ep == EP_TEXT:
            if not self.text:
                self.sleep(timeout_ms / 1000)
                raise Timeout("no answer in time")
            self.sleep(USB_S)
            out, self.text = self.text[:size], self.text[size:]
            return out
        assert ep == EP_DATA, ep
        if self.lamp:
            self.reads_lit += 1
            if self.shy:
                self._drop()
                raise Gone("it left the USB in the middle of it")
        if not self.data:
            ready = self._asked[1] if self._asked else float("inf")
            if self.now < ready:
                if self.clock or ready - self.now > timeout_ms / 1000:
                    self.sleep(timeout_ms / 1000)
                    raise Timeout("no answer in time")
                self._now = ready
            self.data, self._asked = self._spectrum(*self._asked), None
        self.sleep(READOUT_S * min(size, len(self.data)) / 4097)
        out, self.data = self.data[:size], self.data[size:]
        return out

    def run(self, steps):
        return run_steps(self, steps, clock=self.monotonic, sleep=self.sleep)

    def clear_halt(self, ep):
        self.sleep(USB_S)
        if self.away:
            raise Gone("the device isn't plugged in")

    def reset(self):
        self.sleep(0.4)
        if self.away:
            raise Gone("the device isn't plugged in")
        self.reset_called += 1     # (and the lamp stays as it is: a reset alone didn't put it out, 2026-12-23)
        self.reset_since_lit = True
        self.data, self._asked, self.text = b"", None, b""

    def close(self):
        pass


SHAPE_NM = [220, 230, 240, 250, 260, 270, 280, 290, 300, 320, 340, 400, 900]
SHAPE_A = [0.9, 0.45, 0.55, 0.85, 1.0, 0.85, 0.54, 0.25, 0.08, 0.0, 0.0, 0.0, 0.0]
