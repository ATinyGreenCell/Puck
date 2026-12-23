"""The NanoDrop ND-1000 (machines/nanodrop.py) and Puck sticks (machines/sticks.py, softstick.py).

What these hold:
- the spectrum is unpacked as the instrument sends it, and the arithmetic gives back a known sample: a DNA-shaped
  spectrum of 100 ng/µL reads 100, its ratios come out right, and an offset over the whole spectrum (the 340 nm
  baseline's job) changes nothing;
- a blank fits its integration time (never saturated), a dark blank says to look at the arm, a sample too strong for
  the 1 mm path says to dilute, and no reading is taken without a fresh blank;
- the lamp is switched off and the device reset at the end of every act;
- a reading is said, shown (the watch's card), written in the notebook and kept whole as a spectrum file;
- "blank" and "measure" are taken only when one NanoDrop is enrolled;
- a stick proves who it is and Puck proves who it is; every frame is signed and in order; a stick that doesn't know
  the key is refused; and USB transfers go through end to end from a worker thread.
"""

import asyncio
import json
import os
import tempfile
import time
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import commands, machines, notebook
from puck_server.machines import Machine, nanodrop, sticks, softstick
from puck_server.machines.nanodrop import EP_CMD, EP_DATA, EP_TEXT, ND1000, NanoDropError
from puck_server.machines.usb import Timeout

COEFFS = (180.0, 0.36, -1.5e-5, -1e-9)
SHAPE_NM = [220, 230, 240, 250, 260, 270, 280, 290, 300, 320, 340, 400, 900]
SHAPE_A = [0.9, 0.45, 0.55, 0.85, 1.0, 0.85, 0.54, 0.25, 0.08, 0.0, 0.0, 0.0, 0.0]


def pack(pixels: np.ndarray) -> bytes:
    px = pixels.astype(np.uint16).reshape(32, 64)
    out = bytearray()
    for group in px:
        out += bytes((group & 0xFF).astype(np.uint8)) + bytes((group >> 8).astype(np.uint8))
    return bytes(out)


class FakeND:
    """Speaks the ND-1000's bytes. The sample's absorbance at the instrument's path is `self.absorb(nm)`."""

    def __init__(self, lamp_scale: float = 1.0, ng_ul: float = 0.0, offset: float = 0.0, path_r: float = 1.0,
                 path_m: float = 0.2, light_r: float = 0.85):
        """path_r: the path with the magnet released (1 mm); path_m: with it engaged (Thermo's 0.2 of 1 mm; an
        instrument's own may differ: Ranging's is 1/4.4); light_r: how much of the light gets through at 1 mm, against
        the short path."""
        self.lamp = self.magnet = False
        self.integration_ms = 20
        self.text = b""
        self.data = b""
        self.lamp_scale, self.offset, self.path_r, self.path_m, self.light_r = lamp_scale, offset, path_r, path_m, light_r
        self.ng_ul = ng_ul
        self.on_sample = False     # the blank first, then the sample
        self.reset_called = 0
        self.rng = np.random.default_rng(7)
        p = np.arange(2048, dtype=float)
        self.nm = COEFFS[0] + COEFFS[1] * p + COEFFS[2] * p ** 2 + COEFFS[3] * p ** 3

    def absorb(self, nm):
        if not self.on_sample:
            return np.zeros_like(nm)
        a10 = self.ng_ul / 50.0 * np.interp(nm, SHAPE_NM, SHAPE_A)
        return a10 * (self.path_m if self.magnet else self.path_r) / 10.0 + self.offset

    def write(self, ep, data, timeout_ms=1000):
        assert ep == EP_CMD
        op = data[0]
        if op == 0x05:
            self.text = (bytes([5, data[1]]) + repr(COEFFS[data[1] - 1]).encode() + b"\0").ljust(64, b"\0")
        elif op == 0x02:
            self.integration_ms = data[1] | (data[2] << 8)
        elif op == 0x03:
            self.lamp = data[1] == 0xFF
        elif op == 0x0F:
            self.magnet = data[1] == 0xFF
        elif op == 0x09:
            dark = 100 + self.rng.normal(0, 1.5, 2048)
            light = np.zeros(2048)
            if self.lamp:
                profile = (3000 * np.exp(-((self.nm - 450) / 300) ** 2) * self.lamp_scale * self.integration_ms / 20
                           * (1.0 if self.magnet else self.light_r))
                light = profile * 10 ** (-self.absorb(self.nm)) + self.rng.normal(0, 3, 2048)
            self.data = pack(np.clip(dark + light, 0, 4095)) + b"\x69"
        return len(data)

    def read(self, ep, size, timeout_ms=1000):
        if ep == EP_TEXT:
            if not self.text:
                raise Timeout("no answer in time")
            out, self.text = self.text[:size], self.text[size:]
            return out
        if ep == EP_DATA:
            if not self.data:
                raise Timeout("no answer in time")
            out, self.data = self.data[:size], self.data[size:]
            return out
        raise AssertionError(ep)

    def clear_halt(self, ep):
        pass

    def reset(self):
        self.reset_called += 1
        self.lamp = False

    def close(self):
        pass


class Spectra(unittest.TestCase):
    def test_bytes_unpacked_as_the_instrument_sends_them(self):
        pixels = (np.arange(2048) * 7) % 4096
        fake = FakeND()
        fake.data = pack(pixels)
        nd = ND1000(fake)
        fake.write(EP_CMD, b"\x09")   # (the scan below asks again: make sure what it reads is the packed one)
        fake.data = b"\x69"           # a sync byte left over from a previous scan is flushed first
        with mock.patch.object(fake, "write", lambda ep, data, timeout_ms=1000: setattr(fake, "data", pack(pixels))):
            got = nd.scan()
        np.testing.assert_array_equal(got, pixels.astype(float))

    def test_whatever_was_left_queued_is_drained_first(self):
        """Seen on the real ND-1000: a scan that went wrong left 4161 bytes queued, and the next read took them for its
        spectrum (then asked for 4031 bytes, which a 64-byte packet overflows)."""
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        fake.data = bytes(range(256)) * 16 + b"\x00" * 65   # (4161 bytes of something else)
        nd._integration(20)
        dark = nd.scan()
        self.assertLess(float(np.max(dark)), 200)            # a dark scan, not the junk
        self.assertEqual(fake.data, b"")                     # its sync byte read with it

    def test_a_read_always_asks_for_whole_packets(self):
        sizes = []
        fake = FakeND()
        inner = fake.read

        def read(ep, size, timeout_ms=1000):
            sizes.append((ep, size))
            return inner(ep, size, timeout_ms)

        fake.read = read
        nd = ND1000(fake)
        nd.setup()
        nd.blank()
        self.assertTrue(all(size % 64 == 0 for ep, size in sizes if ep == EP_DATA), sizes)

    def test_a_midiprep_at_the_magnets_path_reads_right_and_isnt_too_strong(self):
        """A concentrated midiprep, ~1000 ng/µL, read at the 0.2 mm the magnet sets."""
        r = self._measure(FakeND(ng_ul=1000.0), magnet=True)
        self.assertAlmostEqual(r.ng_ul, 1000.0, delta=30.0)
        self.assertFalse(r.too_strong)

    def _measure(self, fake, kind="dsdna", magnet=False):
        nd = ND1000(fake)
        nd.setup()
        blank = nd.blank(magnet=magnet)
        fake.on_sample = True
        dark, lit = nd.sample(blank)
        path = fake.path_m if magnet else fake.path_r
        return nanodrop.analyse(nd.wavelengths(), nanodrop.absorbance(blank, dark, lit), kind, path, lit)

    def test_a_known_sample_reads_back(self):
        r = self._measure(FakeND(ng_ul=100.0))
        self.assertAlmostEqual(r.ng_ul, 100.0, delta=3.0)
        self.assertAlmostEqual(r.r280, 1 / 0.54, delta=0.06)
        self.assertAlmostEqual(r.r230, 2.15, delta=0.15)
        self.assertEqual(len(r.curve), 131)
        self.assertEqual(int(np.argmax(r.curve[20:60])) + 240, 260)
        self.assertEqual(r.notes, [])

    def test_a_flat_offset_is_the_baselines_job(self):
        plain = self._measure(FakeND(ng_ul=100.0))
        lifted = self._measure(FakeND(ng_ul=100.0, offset=0.03))
        self.assertAlmostEqual(lifted.ng_ul, plain.ng_ul, delta=1.5)

    def test_water_on_a_water_blank_says_nothing_measurable_in_words(self):
        """Water on a water blank can read a little under zero, and "-0.4 nanograms per microliter" was said."""
        r = self._measure(FakeND(ng_ul=0.0))
        lines = nanodrop.said(r)
        self.assertTrue(lines[0].startswith("Nothing measurable: under 2 nanograms per microliter"), lines)
        self.assertFalse(any(__import__("re").search(r"-\d", line) for line in lines), lines)
        self.assertEqual(len(lines), 1)

    def test_rna_and_ssdna_factors(self):
        self.assertAlmostEqual(self._measure(FakeND(ng_ul=100.0), "rna").ng_ul, 80.0, delta=3.0)
        self.assertAlmostEqual(self._measure(FakeND(ng_ul=100.0), "ssdna").ng_ul, 66.0, delta=3.0)

    def test_too_strong_says_dilute(self):
        r = self._measure(FakeND(ng_ul=10000.0), magnet=True)
        self.assertTrue(r.too_strong)
        self.assertIn("dilute", r.notes[0])

    def test_a_bright_lamp_gets_a_shorter_integration(self):
        fake = FakeND(lamp_scale=3.0)
        nd = ND1000(fake)
        nd.setup()
        blank = nd.blank()
        self.assertLess(blank.integration_ms, 20)
        nm = nd.wavelengths()
        used = (nm >= 225) & (nm <= 345)
        self.assertLess(np.max(blank.lit[used]), 4095 - 60)

    def test_no_light_at_260_says_look_at_the_arm(self):
        nd = ND1000(FakeND(lamp_scale=0.0))
        nd.setup()
        with self.assertRaisesRegex(NanoDropError, "arm"):
            nd.blank()

    def test_nonsense_calibration_is_refused(self):
        nd = ND1000(FakeND())
        with self.assertRaisesRegex(NanoDropError, "calibration"):
            nd.setup([0.0, 0.0, 0.0, 0.0])


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-nanodrop-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.dict("os.environ", {"PUCK_MACHINES": str(root / "machines.json")}),
                  mock.patch.object(notebook, "NOTEBOOK_DIR", root / "notebook")):
            p.start()
            self.addCleanup(p.stop)
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)


class Acting(Folder, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeND(ng_ul=100.0)
        p = mock.patch.object(nanodrop.NANODROP, "_link", lambda m: self.fake)
        p.start()
        self.addCleanup(p.stop)

    async def test_blank_then_measure_is_said_shown_written_and_kept(self):
        shown = []

        async def show(card):
            shown.append(card)

        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"),
                                                     show=show)]
            self.assertEqual(said[0], "Blanking the NanoDrop.")
            self.assertIn("Blanked", said[1])
            self.assertTrue(nanodrop.NANODROP.blank_file(self.m).exists())
            self.fake.on_sample = True
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="measure"),
                                                     show=show)]
        self.assertEqual(said[0], "Measuring DNA on the NanoDrop.")
        self.assertRegex(said[1], r"^(9[7-9]|10[0-3]) nanograms per microliter of double-stranded DNA\.$")
        self.assertIn("260 over 280 is 1.8", said[2])
        card = shown[-1]
        self.assertEqual(card["unit"], "ng/µL")
        self.assertEqual(card["title"], "NanoDrop · dsDNA · 1 mm")
        self.assertEqual(len(card["curve"]["y"]), 131)
        self.assertEqual(card["curve"]["marks"], [230, 260, 280])
        day = notebook.day_file(__import__("datetime").datetime.now())
        self.assertIn("ng/µL", day.read_text())
        kept = list((machines.machines_file().with_name("instruments") / "nanodrop").rglob("*.csv"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(kept[0].read_text().splitlines()), 2049)
        summary = json.loads(kept[0].with_suffix(".json").read_text())
        self.assertAlmostEqual(summary["ng_ul"], 100.0, delta=3.0)
        self.assertGreaterEqual(self.fake.reset_called, 2)
        self.assertFalse(self.fake.lamp)

    async def test_no_light_on_the_sample_is_no_reading(self):
        """The arm still up, or the lamp not firing, after a good blank: noise over noise was said as a concentration,
        and written in the notebook. The blank had a check for it; the sample hadn't."""
        shown = []

        async def show(card):
            shown.append(card)

        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
            self.assertIn("Blanked", said[1])
            self.fake.on_sample, self.fake.lamp_scale = True, 0.0
            for action in ("measure", "measure_rna", "measure_ssdna", "measure"):
                said = [x async for x in machines.speak(
                    commands.Command("machine_act", label="nanodrop", text=action), show=show)]
                self.assertEqual(said[1:], ["The NanoDrop: there was almost no light. Is the arm down on the sample?"])
            self.assertEqual(shown, [])
            self.assertIsNone(notebook.last_entry())
            folder = machines.machines_file().with_name("instruments") / "nanodrop"
            self.assertEqual([f.name for f in folder.rglob("*.*")], ["blank.npz"])
            self.fake.lamp_scale = 1.0          # the arm down now: the same blank still holds
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="measure"))]
        self.assertRegex(said[1], r"^(9[7-9]|10[0-3]) nanograms per microliter")

    async def test_no_reading_without_a_fresh_blank(self):
        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="measure"))]
            self.assertIn("Blank the NanoDrop first", said[1])
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
            path = nanodrop.NANODROP.blank_file(self.m)
            old = nanodrop.Blanks.load(path)
            old.released.at = old.magnet.at = time.time() - nanodrop.BLANK_FOR_S - 60
            old.save(path)
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="measure"))]
        self.assertIn("Blank the NanoDrop first", said[1])

    async def test_asked_how_it_is_it_says_whether_the_blank_still_counts(self):
        """"It was blanked 45 minutes ago.", and "measure" then asked for a blank: they count for half an hour."""
        machines.save(replace(self.m, address="local"))      # (no stick to look for)

        async def asked(what):
            return " ".join([x async for x in machines.speak(what)])

        measure = commands.Command("machine_act", label="nanodrop", text="measure")
        with mock.patch.object(machines, "ACT_GRACE_S", 0), mock.patch.object(nanodrop, "plugged_in", self.found("")):
            await asked(commands.Command("machine_act", label="nanodrop", text="blank"))
            path = nanodrop.NANODROP.blank_file(self.m)
            for minutes, how in ((0, "It was blanked 0 minutes ago."), (29, "It was blanked 29 minutes ago."),
                                 (31, "too old to measure with"), (45, "too old to measure with"),
                                 (600, "too old to measure with")):
                with self.subTest(minutes=minutes):
                    b = nanodrop.Blanks.load(path)
                    b.released.at = b.magnet.at = time.time() - minutes * 60
                    b.save(path)
                    self.assertIn(how, await asked(commands.Command("machine_status", label="nanodrop")))
                    self.assertEqual("Blank the NanoDrop first" in await asked(measure), minutes > 30)

    async def act(self, what):
        with mock.patch.object(machines, "ACT_GRACE_S", 0), mock.patch.object(nanodrop, "SETTLE_S", 0):
            return [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text=what))][1:]

    async def test_another_instrument_in_its_place_is_read_by_its_own_calibration(self):
        """...once it is blanked, not once Puck restarts: its wavelengths were the first one's until then."""
        await self.act("blank")
        with mock.patch(f"{__name__}.COEFFS", (190.0, *COEFFS[1:])):   # (every pixel 10 nm further along)
            self.fake = FakeND(ng_ul=100.0)
            await self.act("blank")
            self.fake.on_sample = True
            self.assertRegex((await self.act("measure"))[0], r"^(9[7-9]|10[0-3]) nanograms")

    async def test_a_reading_that_isn_t_written_down_says_so(self):
        """A review, 2026-12-22: with a full disk the reading was said as ever, and wasn't in the notebook. After what
        there is to say of the reading itself, not in its place."""
        await self.act("blank")
        self.fake.on_sample, self.fake.absorb = True, lambda nm: 0.3 * np.exp(-((nm - 245) / 30) ** 2)   # (not DNA)
        whole = await self.act("measure")
        self.assertEqual(len(whole), 3)
        self.assertIn("salt or guanidine", whole[2])
        with mock.patch.object(notebook, "add_entry", side_effect=OSError(28, "No space left on device")):
            said = await self.act("measure")
        self.assertEqual(said[2:], [whole[2], "I couldn't write that in your notebook, so note it down yourself."])

    async def test_a_blank_the_disk_won_t_take_is_the_blank_all_the_same(self):
        """...and not the one before it, of another buffer maybe, which is still on the disk. "I couldn't reach the
        NanoDrop, so it didn't happen", Puck said."""
        self.addCleanup(nanodrop.NANODROP._unsaved.clear)
        await self.act("blank")
        before = nanodrop.NANODROP._blank(self.m).at
        with mock.patch.object(nanodrop.Blanks, "save", side_effect=OSError(28, "No space left on device")):
            self.assertIn("Blanked, at both paths", (await self.act("blank"))[0])
        self.assertGreater(nanodrop.NANODROP._blank(self.m).at, before)
        self.fake.on_sample = True
        self.assertIn("nanograms per microliter", (await self.act("measure"))[0])
        await self.act("blank")
        self.assertEqual(nanodrop.NANODROP._unsaved, {}, "the disk takes them again: a restart loses nothing")

    async def test_a_blank_too_old_to_use_isn_t_told_as_one_that_would_do(self):
        """ "It was blanked 45 minutes ago", and then "Blank the NanoDrop first"."""
        from dataclasses import replace
        await self.act("blank")
        path = nanodrop.NANODROP.blank_file(self.m)
        b = nanodrop.Blanks.load(path)
        for ago, said in ((29, "It was blanked 29 minutes ago."), (31, "too old to measure with, so blank it again"),
                          (90, "too old to measure with"), (-90, "too old to measure with")):
            b.released.at = b.magnet.at = time.time() - ago * 60 - 5
            b.save(path)
            with self.subTest(ago=ago), mock.patch.object(nanodrop, "plugged_in", self.found("")):
                self.assertIn(said, " ".join((await machines.status(replace(self.m, address="local"))).lines))
                self.assertEqual(nanodrop.NANODROP._blank(self.m) is not None, ago == 29)

    @staticmethod
    def found(*serials):
        return lambda allowed: [{"dev": f"{v:04x}:{p:04x}", "serial": s, "product": ""}
                                for v, p in allowed for s in serials]

    async def test_one_on_puck_s_own_usb_is_looked_for_there(self):
        """ "How's the NanoDrop?", with its cable lying on the bench: "is plugged in through the box" (a review,
        2026-12-22). One on a stick was asked for all along."""
        from dataclasses import replace
        here = replace(self.m, address="local")
        for m, serials, said in ((here, (), "The NanoDrop isn't plugged into the box."),
                                 (here, ("A1",), "The NanoDrop is plugged in through the box."),
                                 (replace(here, extra={"serial": "B2"}), ("A1", "B2"), "is plugged in through the"),
                                 (replace(here, extra={"serial": "B2"}), ("A1",), "isn't plugged into the box.")):
            with self.subTest(serials=serials, its=m.extra), \
                    mock.patch.object(nanodrop, "plugged_in", self.found(*serials)):
                reading = await machines.status(m)
                self.assertIn(said, reading.lines[0])
                self.assertEqual(reading.ok, "isn't" not in said)
        with mock.patch.object(nanodrop, "plugged_in", side_effect=nanodrop.UsbError("pyusb isn't installed here")):
            self.assertEqual((await machines.status(here)).lines,
                             ["I can't look at the NanoDrop: pyusb isn't installed here."])

    async def test_a_damaged_blank_is_no_blank_not_an_unreachable_nanodrop(self):
        """The review, 2026-12-21: a blank file cut short (the box losing power as it was written) raised from its
        loading -- a zip that isn't one -- and Puck said "I couldn't reach the NanoDrop" to every measure and every
        "how is it?", until something blanked it again. It is no blank: "blank it first"."""
        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
            path = nanodrop.NANODROP.blank_file(self.m)
            whole = path.read_bytes()
            for damaged in (whole[:len(whole) // 2], b""):
                with self.subTest(size=len(damaged)):
                    path.write_bytes(damaged)
                    self.assertIsNone(nanodrop.Blanks.load(path))
                    said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop",
                                                                             text="measure"))]
                    self.assertIn("Blank the NanoDrop first", said[1])

    async def test_no_usb_library_is_said_as_that(self):
        """The review, 2026-12-21: pyusb with no backend (libusb) raises a ValueError -- said as "I couldn't reach the
        NanoDrop" on the box, and by a software stick as "a request it couldn't read"."""
        import usb.core
        from puck_server.machines import softstick

        def no_backend(*a, **k):
            raise usb.core.NoBackendError("No backend available")
        machines.save(Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="local",
                              scopes=("read", "act"), extra={"usb": "2457:1002"}))
        with mock.patch.object(nanodrop.NANODROP, "_link", nanodrop._NanoDrop._link.__get__(nanodrop.NANODROP)), \
                mock.patch.object(usb.core, "find", no_backend), mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
            self.assertEqual(said[1], "I couldn't open the NanoDrop: the computer it's plugged into has no USB library "
                                      "(libusb) installed.")
            reply = softstick.Served([(0x2457, 0x1002)]).do({"op": "open", "dev": "2457:1002", "serial": ""})
        self.assertEqual((reply["error"], reply["why"]),
                         ("usb", "the computer it's plugged into has no USB library (libusb) installed"))

    async def test_standing_down_stops_it_and_read_only_stops_it(self):
        machines.stand_down(True)
        self.addCleanup(machines.stand_down, False)
        said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
        self.assertIn("standing down", said[0])
        machines.stand_down(False)
        from dataclasses import replace
        machines.save(replace(self.m, scopes=("read",)))
        said = [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text="blank"))]
        self.assertIn("only look", said[0])
        self.assertEqual(self.fake.reset_called, 0)


class Ranging(Folder, unittest.IsolatedAsyncioTestCase):
    """Read at 1 mm while it can be, at the short path when it can't, and the short path's length measured on the
    instrument's own samples (here 1 mm over 4.4, not over 5)."""

    def setUp(self):
        super().setUp()
        self.fake = FakeND(path_m=1 / 4.4)
        p = mock.patch.object(nanodrop.NANODROP, "_link", lambda m: self.fake)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(machines, "ACT_GRACE_S", 0)
        p.start()
        self.addCleanup(p.stop)

    async def act(self, action):
        return [x async for x in machines.speak(commands.Command("machine_act", label="nanodrop", text=action))]

    async def measure(self, ng):
        self.fake.ng_ul, self.fake.on_sample = ng, True
        said = await self.act("measure")
        self.fake.on_sample = False
        folder = machines.machines_file().with_name("instruments") / "nanodrop"
        return said, json.loads(sorted(folder.rglob("*.json"), key=lambda f: f.stat().st_mtime_ns)[-1].read_text())

    async def test_a_blank_takes_both_paths(self):
        said = await self.act("blank")
        self.assertIn("both paths", said[1])
        b = nanodrop.Blanks.load(nanodrop.NANODROP.blank_file(self.m))
        self.assertEqual((b.released.magnet, b.magnet.magnet), (False, True))

    async def test_a_weak_sample_is_read_at_1mm(self):
        await self.act("blank")
        said, kept = await self.measure(20.0)
        self.assertEqual(kept["read_at"], "1 mm")
        self.assertAlmostEqual(kept["ng_ul"], 20.0, delta=1.5)
        self.assertIsNone(kept["ratio_measured"])              # (A260 0.04 at 1 mm: too weak to measure the ratio)

    async def test_a_strong_one_is_read_at_the_short_path_and_the_ratio_learned_brings_it_right(self):
        await self.act("blank")
        _, before = await self.measure(1500.0)
        self.assertNotEqual(before["read_at"], "1 mm")
        self.assertAlmostEqual(before["ratio_used"], 5.0)
        self.assertGreater(before["ng_ul"], 1600)                # (5 where it is 4.4: 14% high)
        for ng in (350.0, 400.0, 450.0):                         # (in range at both paths: each measures the ratio)
            _, mid = await self.measure(ng)
            self.assertEqual(mid["read_at"], "1 mm")
            self.assertAlmostEqual(mid["ratio_measured"], 4.4, delta=0.1)
        _, after = await self.measure(1500.0)
        self.assertAlmostEqual(after["ratio_used"], 4.4, delta=0.1)
        self.assertAlmostEqual(after["ng_ul"], 1500.0, delta=40.0)
        self.assertEqual(len(nanodrop.NANODROP.ratios(self.m)), 3)

    async def test_a_sample_that_lets_little_light_through_is_still_read(self):
        """Not taken for an arm that is up: 5,000 ng/µL leaves half a percent of the light at 260 nm but all of it at
        340, and a very cloudy one leaves a tenth everywhere."""
        await self.act("blank")
        said, kept = await self.measure(5000.0)
        self.assertIn("dilute it ten times", " ".join(said))
        self.assertGreater(kept["ng_ul"], 3000)
        self.fake.offset = 1.0
        for ng, off_by in ((50.0, 3.0), (300.0, 45.0)):   # (300: at the short path, whose length isn't measured yet)
            said, kept = await self.measure(ng)
            self.assertAlmostEqual(kept["ng_ul"], ng, delta=off_by)

    async def test_a_blank_from_before_both_paths_isnt_used(self):
        path = nanodrop.NANODROP.blank_file(self.m)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez(path.with_suffix(".tmp.npz"), dark=np.zeros(2048), lit=np.ones(2048), integration_ms=40,
                 coeffs=np.array(COEFFS), at=time.time())
        path.with_suffix(".tmp.npz").replace(path)
        said = await self.act("measure")
        self.assertIn("Blank the NanoDrop first", said[1])


class Heard(Folder):
    def test_bare_words_when_one_nanodrop_is_enrolled(self):
        cases = {"blank": "blank", "measure": "measure", "measure RNA": "measure_rna", "measure the sample": "measure",
                 "measure single stranded DNA": "measure_ssdna", "blank the NanoDrop": "blank",
                 "measure on the nano drop": "measure", "take a blank": "blank"}
        for said, action in cases.items():
            cmd = machines.parse(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual((cmd.kind, cmd.label, cmd.text), ("machine_act", "nanodrop", action), said)
        self.assertEqual(machines.parse("how's the NanoDrop").kind, "machine_status")
        self.assertIsNone(machines.parse("measure the room noise"))

    def test_nothing_taken_without_one(self):
        machines.remove("nanodrop")
        self.assertIsNone(machines.parse("measure"))
        self.assertIsNone(machines.parse("blank"))


class Frames(unittest.TestCase):
    def test_sealed_frames_check_out_in_order_only(self):
        key = os.urandom(32)
        frame = sticks.seal(key, b"B", {"type": "usb", "seq": 1, "id": 3})
        self.assertEqual(sticks.unseal(key, b"B", frame, 0)["id"], 3)
        with self.assertRaises(sticks.Broken):
            sticks.unseal(key, b"S", frame, 0)                      # (the other direction's)
        with self.assertRaises(sticks.Broken):
            sticks.unseal(key, b"B", frame, 1)                      # (replayed)
        with self.assertRaises(sticks.Broken):
            sticks.unseal(key, b"B", frame.replace('"id":3', '"id":4'), 0)


class EchoServed:
    allowed = [(0x2457, 0x1002)]

    def __init__(self):
        self.asked = []

    def do(self, req):
        self.asked.append(req["op"])
        if req["op"] == "write":
            return {"ok": True, "n": len(__import__("base64").b64decode(req["data"]))}
        if req["op"] == "read":
            return {"ok": True, "data": __import__("base64").b64encode(b"x" * req["size"]).decode()}
        if req["op"] == "reset":
            return {"ok": False, "error": "gone", "why": "unplugged"}
        return {"ok": True}

    def close(self):
        pass


class Sticks(Folder, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp import web
        self.hub = sticks.Hub()
        app = web.Application()
        app.router.add_get(sticks.PATH, self.hub.handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}{sticks.PATH}"
        self.key = os.urandom(32)
        sticks.set_stick_key("bench", self.key.hex())
        p = mock.patch.object(softstick, "plugged_in", lambda allowed: [{"dev": "2457:1002", "serial": "", "product": ""}])
        p.start()
        self.addCleanup(p.stop)

    async def asyncTearDown(self):
        await self.runner.cleanup()

    async def _connected(self, served, key=None):
        task = asyncio.create_task(softstick.serve_once("bench", key or self.key, self.url, served))
        for _ in range(100):
            if "bench" in self.hub.conns or task.done():
                break
            await asyncio.sleep(0.02)
        return task

    async def test_transfers_go_through_from_a_worker_thread(self):
        served = EchoServed()
        task = await self._connected(served)
        self.assertIn("bench", self.hub.conns)
        self.assertEqual(self.hub.conns["bench"].devices[0]["dev"], "2457:1002")

        def use():
            link = sticks.StickUsb("bench", "2457:1002", hub=self.hub)
            n = link.write(2, b"\x09")
            data = link.read(0x82, 4096)
            try:
                link.reset()
            except Exception as e:  # noqa: BLE001
                gone = type(e).__name__
            link.close()
            return n, data, gone

        n, data, gone = await asyncio.to_thread(use)
        self.assertEqual((n, len(data), gone), (1, 4096, "Gone"))
        self.assertEqual(served.asked, ["open", "write", "read", "reset", "close"])
        task.cancel()

    async def _cut_off(self, link):
        """A device on a stick, in use, as the connection ends: the network, or Puck restarting."""
        fake = FakeND()
        with mock.patch.object(softstick, "LocalUsb", lambda vid, pid, serial="": fake), \
                mock.patch.object(sticks, "HUB", self.hub):
            task = await self._connected(softstick.Served([(0x2457, 0x1002)]))
            nd = ND1000(await asyncio.to_thread(link))
            for data in ((0x03, 0xFF), (0x0F, 0xFF)):
                await asyncio.to_thread(nd._cmd, *data)
            self.assertTrue(fake.lamp and fake.magnet)
            await self.hub.conns["bench"].ws.close()
            await asyncio.wait_for(task, 5)
        return fake

    async def test_a_lost_connection_leaves_the_lamp_off_and_the_arm_up(self):
        """A review, 2026-12-22: the stick only let go of the device, and the lamp burned until somebody measured
        again."""
        fake = await self._cut_off(lambda: nanodrop.NANODROP._link(self.m))
        self.assertEqual((fake.lamp, fake.magnet, fake.reset_called), (False, False, 1))

    async def test_a_device_whose_driver_asks_for_nothing_is_only_let_go(self):
        """...one a reset would harm; and every device, with a Puck from before."""
        fake = await self._cut_off(lambda: sticks.StickUsb("bench", "2457:1002"))
        self.assertEqual((fake.lamp, fake.magnet, fake.reset_called), (True, True, 0))

    async def test_a_stick_from_before_serves_as_it_did(self):
        with mock.patch.object(sticks, "HUB", self.hub):
            task = await self._connected(served := EchoServed())
            await asyncio.to_thread(lambda: nanodrop.NANODROP._link(self.m).write(2, b"\x08"))
        self.assertEqual(served.asked, ["open", "write"])
        task.cancel()

    async def test_a_stick_without_the_key_is_refused(self):
        task = await self._connected(EchoServed(), key=os.urandom(32))
        with self.assertRaises(sticks.Broken):
            await asyncio.wait_for(task, 5)
        self.assertNotIn("bench", self.hub.conns)

    async def test_an_unknown_stick_is_refused(self):
        sticks.set_stick_key("bench", None)
        task = await self._connected(EchoServed())
        with self.assertRaises(sticks.Broken):
            await asyncio.wait_for(task, 5)
        self.assertEqual(self.hub.conns, {})

    async def test_a_stick_forgotten_or_given_a_new_key_is_let_go_at_once(self):
        """The review, 2026-12-21: "stick-remove" says the stick can't connect any more -- and one connected then went
        on serving Puck its devices for as long as its connection lasted; so did one given a new key."""
        from puck_server.machines.usb import Gone
        for change in ("forgotten", "a new key"):
            with self.subTest(change=change):
                sticks.set_stick_key("bench", self.key.hex())
                task = await self._connected(EchoServed())
                self.assertIn("bench", self.hub.conns)
                sticks.set_stick_key("bench", None if change == "forgotten" else os.urandom(32).hex())
                with self.assertRaises(Gone):   # (tools/puck machines stick-remove / stick-key, another process)
                    await asyncio.to_thread(sticks.StickUsb, "bench", "2457:1002", "", self.hub)
                await asyncio.wait_for(task, 5)   # (and its connection is closed)
                self.assertNotIn("bench", self.hub.conns)

    async def test_letting_a_stick_go_is_seen_through(self):
        """Nobody held the task that closes its connection, and Python may drop such a one half way."""
        import gc
        import weakref
        task, closed = await self._connected(EchoServed()), asyncio.Event()

        async def close(**_):   # (waiting for the stick's own goodbye, as the real one does: here nobody else holds it)
            goodbye = asyncio.get_running_loop().create_future()
            theirs = weakref.ref(goodbye)
            asyncio.get_running_loop().call_later(0.05, lambda: (f := theirs()) is not None and f.set_result(None))
            await goodbye
            closed.set()

        with mock.patch.object(self.hub.conns["bench"].ws, "close", close):
            sticks.set_stick_key("bench", None)
            self.assertIsNone(self.hub.live("bench"))
            await asyncio.sleep(0.01)
            gc.collect()
            await asyncio.wait_for(closed.wait(), 2)
        task.cancel()

    async def test_a_hello_that_is_nothing_but_nesting_is_turned_away_like_any_other(self):
        """The review, 2026-12-21: "[[[[..." from anyone on the network raised from the hello's parsing -- an error in
        the log, and a dropped connection -- where a stick that proves nothing is turned away."""
        import aiohttp
        async with aiohttp.ClientSession() as http, http.ws_connect(self.url) as ws:
            self.assertEqual(json.loads((await ws.receive()).data)["type"], "challenge")
            with self.assertNoLogs("aiohttp.server", "ERROR"):
                await ws.send_str("[" * 100_000)
                await ws.receive(timeout=5)
            self.assertEqual(ws.close_code, 4401)

    async def test_nor_does_one_that_is_no_hello_at_all_go_up_as_an_error(self):
        """(an audit, 2026-12-22: a string, a number, a list; and a known stick's name with a proof that isn't text)"""
        import aiohttp
        named = {"type": "hello", "stick": "bench", "cnonce": "ab" * 32}
        async with aiohttp.ClientSession() as http:
            for said in ("hello", 5, True, [1, 2], {**named, "mac": "é" * 64}, {**named, "mac": int("1" * 64)}, named):
                with self.subTest(said=said), self.assertNoLogs("aiohttp.server", "ERROR"):
                    async with http.ws_connect(self.url) as ws:
                        await ws.receive()   # (the challenge)
                        await ws.send_str(json.dumps(said))
                        await ws.receive(timeout=5)
                        self.assertEqual(ws.close_code, 4401)
        self.assertEqual(self.hub.conns, {})

    def test_keys_are_puck_users_only(self):
        self.assertEqual(sticks.keys_file().stat().st_mode & 0o777, 0o600)

    def test_never_on_the_away_listener(self):
        from puck_server import app as app_mod
        away = app_mod.build_away_app(types.SimpleNamespace())
        self.assertNotIn(sticks.PATH, [r.resource.canonical for r in away.router.routes()])


if __name__ == "__main__":
    unittest.main()
