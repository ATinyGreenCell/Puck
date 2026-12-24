"""The NanoDrop ND-1000 (machines/nanodrop.py) and Puck sticks (machines/sticks.py, softstick.py).

What these hold:
- the spectrum is unpacked as the instrument sends it, and the arithmetic gives back a known sample: a DNA-shaped
  spectrum of 100 ng/µL reads 100, its ratios come out right, and an offset over the whole spectrum (the 340 nm
  baseline's job) changes nothing;
- a dark blank says to look at the arm, a sample too strong for the 1 mm path says to dilute, and no reading is taken
  without a fresh blank;
- the lamp is lit only inside a scan, for one flash or two, and never while anything is read; every exposure carries a
  dark scan after it that shows the lamp went out, and a flash that fell outside its scan is thrown away;
- every act presses the arm down on the drop first; an instrument that drops off its USB in the middle (seen on a
  stick, 2026-12-23) is waited for, and the act goes on where it was;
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

from fake_nanodrop import COEFFS, FakeND, pack
import quick
from puck_server import commands, machines, notebook
from puck_server.machines import Machine, nanodrop, sticks, softstick
from puck_server.machines.nanodrop import EP_CMD, EP_DATA, EP_TEXT, ND1000, NanoDropError
from puck_server.machines.usb import Gone, Timeout

LAMP_ON, LAMP_OFF, ARM_DOWN, ARM_UP, SCAN, ASK = (b"\x03\xff", b"\x03\x00", b"\x0f\xff", b"\x0f\x00", b"\x09",
                                                  b"\xfe")


class Spectra(unittest.TestCase):
    def test_bytes_unpacked_as_the_instrument_sends_them(self):
        pixels = (np.arange(2048) * 7) % 4096
        fake = FakeND()
        nd = ND1000(fake)
        fake.data = b"\x69"           # a sync byte left over from a previous scan is drained first
        with mock.patch.object(fake, "write", lambda ep, data, timeout_ms=1000: setattr(
                fake, "data", pack(pixels) + b"\x69")):
            got = nd.scan()
        np.testing.assert_array_equal(got, pixels.astype(float))

    def test_whatever_was_left_queued_is_drained_first(self):
        """Seen on the real ND-1000: a scan that went wrong left 4161 bytes queued, and the next read took them for its
        spectrum (then asked for 4031 bytes, which a 64-byte packet overflows)."""
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        fake.data = bytes(range(256)) * 16 + b"\x00" * 65   # (4161 bytes of something else)
        dark = nd.scan()
        self.assertLess(float(np.max(dark)), 300)            # a dark scan, not the junk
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
        self.assertEqual(fake.reads_lit, 0)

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
        got = nd.sample(blank)
        path = fake.path_m if magnet else fake.path_r
        self.assertEqual((fake.reads_lit, nd.leaks, got.flashes), (0, 0, blank.flashes))
        return nanodrop.analyse(nd.wavelengths(), nanodrop.absorbance(blank, got.dark, got.lit), kind, path, got.full)

    def test_a_known_sample_reads_back(self):
        r = self._measure(FakeND(ng_ul=100.0))
        self.assertAlmostEqual(r.ng_ul, 100.0, delta=3.0)
        self.assertAlmostEqual(r.r280, 1 / 0.54, delta=0.08)   # (two flashes' light, and the ratio is of two smalls)
        self.assertAlmostEqual(r.r230, 2.15, delta=0.15)
        self.assertEqual(len(r.curve), 131)
        self.assertAlmostEqual(int(np.argmax(r.curve[20:60])) + 240, 260, delta=1)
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

    def test_a_lamp_too_bright_to_read_everywhere_still_reads_where_it_matters(self):
        """The counts a scan gets are set by how many times the lamp flashes in it, not by the integration time, and the
        fewest it can be given is two (FLASH_MS). Where even two saturate some pixels, those pixels are marked and left
        out of the reading, and the rest is read as it is."""
        for scale in (1.0, 6.0):
            with self.subTest(scale):
                fake = FakeND(lamp_scale=scale)
                nd = ND1000(fake)
                nd.setup()
                blank = nd.blank()
                self.assertEqual((blank.flashes, blank.integration_ms), (2, nanodrop.EXPOSE_MS))
                self.assertGreater(nd.lamp_s, 0.0)
                self.assertLess(nd.lamp_s, 0.5)         # (a blank: five scans of two flashes)
        fake.on_sample = True
        got = nd.sample(blank)
        nm = nd.wavelengths()
        self.assertTrue(bool(np.any(got.full)))         # (at six times the light, something is at the top)
        r = nanodrop.analyse(nm, nanodrop.absorbance(blank, got.dark, got.lit), "dsdna", 1.0, got.full)
        self.assertIn("saturated", " ".join(r.notes))

    def test_an_exposure_is_the_mean_of_five_pairs_and_says_how_they_differed(self):
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        got = nd.expose()
        self.assertEqual((got.scans, got.flashes, fake.flashed), (5, 2, 10))
        self.assertGreater(got.spread, 0.0)             # (a flash is not the same twice)
        self.assertLess(got.spread, 0.1)
        self.assertAlmostEqual(got.lamp_s, 5 * nanodrop.FLASH_MS[2] / 1000, places=6)
        self.assertAlmostEqual(fake.lit_s, got.lamp_s, delta=0.004)

    def test_the_lamp_is_lit_only_inside_a_scan_and_only_for_the_flash(self):
        """What it costs the lamp: a whole act, against the seconds the NanoDrop's own software flashes for."""
        fake = FakeND(ng_ul=100.0)
        nd = ND1000(fake)
        nd.setup()
        nd.press()
        blank = nanodrop.Blanks(released=nd.blank(magnet=False), magnet=nd.blank(magnet=True))
        fake.on_sample = True
        nd.sample(blank.released)
        self.assertTrue(nd.close())
        self.assertEqual((fake.reads_lit, fake.lamp, nd.flashes), (0, False, 30))
        self.assertLess(fake.lit_s, 0.5)
        self.assertEqual([round((off - on) * 1000) for on, off, _ in fake.burns], [nanodrop.FLASH_MS[2]] * 15)

    def test_a_flash_that_falls_outside_its_scan_is_thrown_away(self):
        """The dark scan after each exposure shows the lamp's light if any of it landed there."""
        fake = FakeND()
        fake.afterglow_s = 0.4          # (as a lamp that went on glowing would look)
        nd = ND1000(fake)
        nd.setup()
        with self.assertRaisesRegex(NanoDropError, "fell outside the scan it was for"):
            nd.expose(scans=1)
        self.assertEqual((nd.leaks, fake.lamp), (nanodrop.SCAN_TRIES, False))

    def test_an_integration_too_short_for_the_flash_is_refused(self):
        """An exposure asks for one long enough by itself; nothing else may put a flash where it wouldn't fit."""
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        nd._integration(40)
        with self.assertRaisesRegex(NanoDropError, "too short an integration"):
            nd._pair(nanodrop.FLASH_MS[2])
        self.assertEqual((fake.flashed, fake.lamp), (0, False))
        self.assertEqual(nd.expose(scans=1).integration_ms, nanodrop.EXPOSE_MS)

    def test_what_it_says_of_itself(self):
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        self.assertEqual(nd.status(), {"pixels": 2048, "integration_ms": 20, "lamp": False, "scan_asked": False})
        self.assertEqual(nd.information()["grating_filter_slit"], "01 000 025")
        self.assertTrue(nd.lamp_is_out())
        fake.mum = True
        self.assertIsNone(nd.status())
        self.assertIsNone(nd.lamp_is_out())

    def test_an_answer_nobody_fetched_is_not_taken_for_this_ones(self):
        """It holds one reply until that is read, however old: asked whether its lamp is out, it would say what it said
        the time before (2026-12-23)."""
        fake = FakeND()
        nd = ND1000(fake)
        nd.setup()
        fake.write(EP_CMD, ASK)         # (an answer left lying: the lamp was out then)
        fake.lamp_on_now()
        self.assertFalse(nd.lamp_is_out())

    def test_one_whose_lamp_is_lit_as_it_is_opened_is_not_measured_on(self):
        fake = FakeND()
        fake.off_ignored = 99
        fake.lamp_on_now()
        nd = ND1000(fake)
        with self.assertRaisesRegex(NanoDropError, "lamp is lit and won.t go out"):
            nd.setup()

    def test_light_without_the_lamp_is_measured_too(self):
        """The arm up, the lamp never lit: what the room, or something that glows, puts on the detector."""
        fake = FakeND()
        fake.room = 900.0
        nd = ND1000(fake)
        nd.setup()
        got = nd.look(ms=1000, scans=2)
        nm = nd.wavelengths()
        self.assertEqual((got.flashes, fake.flashed, fake.lamp), (0, 0, False))
        self.assertGreater(float(np.max(got.lit[(nm >= 520) & (nm <= 600)])), 500)
        self.assertEqual(nd.integration_ms, 1000)

    def test_no_light_at_260_says_look_at_the_arm(self):
        nd = ND1000(FakeND(lamp_scale=0.0))
        nd.setup()
        with self.assertRaisesRegex(NanoDropError, "arm"):
            nd.blank()

    def test_nonsense_calibration_is_refused(self):
        nd = ND1000(FakeND())
        with self.assertRaisesRegex(NanoDropError, "calibration"):
            nd.setup([0.0, 0.0, 0.0, 0.0])


class Cloudy(unittest.TestCase):
    """A sample that scatters light reads high, and the more so the shorter the wavelength. The strategy for taking a
    fitted Rayleigh curve off instead of a flat line is Isaac Yonemoto's (THIRD-PARTY.md); these hold Puck's own fit of
    it against samples whose answer is known."""

    @staticmethod
    def nm() -> np.ndarray:
        """The instrument's wavelengths, as its calibration gives them."""
        nd = ND1000(FakeND())
        nd.coeffs = list(COEFFS)
        return nd.wavelengths()

    def read(self, ng, turbid, seed=1, kind="dsdna"):
        fake = FakeND(ng_ul=ng)
        fake.turbid, fake.rng = turbid, np.random.default_rng(seed)
        with mock.patch.object(nanodrop.time, "time", fake.monotonic):
            nd = ND1000(fake)
            nd.setup()
            blank = nd.blank(magnet=False)
            fake.on_sample = True
            got = nd.sample(blank)
        a = nanodrop.absorbance(blank, got.dark, got.lit)
        return nanodrop.analyse(nd.wavelengths(), a, kind, 1.0, got.full)

    def test_a_clean_sample_reads_the_same_either_way(self):
        r = self.read(100.0, 0.0)
        self.assertAlmostEqual(r.ng_ul, 100.0, delta=3.0)
        self.assertAlmostEqual(r.ng_ul_scatter, 100.0, delta=3.0)
        self.assertLess(abs(10 * r.scatter["at340"]), 0.03)      # (no scattering found where there is none)
        self.assertEqual(r.notes, [])

    def test_a_cloudy_one_reads_high_flat_and_right_with_the_curve(self):
        for turbid, flat in ((0.1, 110), (0.4, 140), (1.0, 198)):
            with self.subTest(turbid):
                r = self.read(100.0, turbid)
                self.assertAlmostEqual(r.ng_ul, flat, delta=6.0)           # (what the instrument's own software gives)
                self.assertAlmostEqual(r.ng_ul_scatter, 100.0, delta=4.0)  # (and what it really is)
                self.assertAlmostEqual(10 * r.scatter["at340"], turbid, delta=0.02)

    def test_the_cloudiness_is_said_first_because_it_explains_the_rest(self):
        r = self.read(100.0, 0.4)
        self.assertTrue(r.notes[0].startswith("It's cloudy: it scatters 0.39 absorbance at 340 nanometers."), r.notes)
        self.assertIn("it reads 10", r.notes[0])
        self.assertEqual(nanodrop.said(r)[-1], r.notes[0])
        self.assertEqual(self.read(100.0, 0.0).notes, [])

    def test_both_numbers_are_kept_in_the_reading_s_own_file(self):
        r = self.read(100.0, 0.4)
        self.assertGreater(r.a260_scatter, 0)
        self.assertEqual(sorted(r.scatter), ["at340", "b", "fitted", "rms", "s", "se340"])
        self.assertGreaterEqual(r.scatter["fitted"], nanodrop.SCATTER_LEAST)

    def test_it_is_fitted_where_a_nucleic_acid_takes_nothing(self):
        nm = self.nm()
        a = np.zeros_like(nm)
        base, got = nanodrop.scatter_baseline(nm, a)
        used = np.zeros_like(nm, dtype=bool)
        for lo, hi in nanodrop.SCATTER_WINDOWS:
            used |= (nm >= lo) & (nm <= hi)
        self.assertEqual(got["fitted"], int(np.count_nonzero(used)))
        self.assertTrue(all(nm[used] >= 320) and all(nm[used] <= 400))
        np.testing.assert_allclose(base, 0, atol=1e-9)

    def test_a_known_curve_is_recovered(self):
        """s is the scattering's own absorbance at 340 nm, so the fit's two columns are of a size with each other."""
        nm = self.nm()
        for s, b in ((0.15, 0.0), (0.0, 0.05), (0.04, -0.01)):
            with self.subTest(s=s, b=b):
                want = s * (nanodrop.BASELINE_NM / nm) ** 4 + b
                base, got = nanodrop.scatter_baseline(nm, want)
                self.assertAlmostEqual(got["s"], s, places=6)
                self.assertAlmostEqual(got["b"], b, places=6)
                self.assertAlmostEqual(got["at340"], s + b, places=6)
                self.assertLess(got["rms"], 1e-9)
                self.assertLess(got["se340"], 1e-9)
                np.testing.assert_allclose(base, want, atol=1e-9)

    def test_saturated_pixels_and_their_neighbours_are_left_out(self):
        nm = self.nm()
        a = 0.15 * (nanodrop.BASELINE_NM / nm) ** 4
        full = np.zeros_like(nm, dtype=bool)
        spoilt = (nm >= 350) & (nm <= 360)
        full[spoilt] = True
        a[spoilt] = 9.9                                           # (what a saturated pixel reads: nonsense)
        a[np.roll(spoilt, 1) | np.roll(spoilt, -1)] = 9.9
        base, got = nanodrop.scatter_baseline(nm, a, full)
        self.assertAlmostEqual(got["s"], 0.15, places=6)
        self.assertLess(got["rms"], 1e-6)

    def test_too_little_to_fit_is_no_fit_and_no_baseline(self):
        nm = self.nm()
        for a, full in ((np.zeros_like(nm), np.ones_like(nm, dtype=bool)),
                        (np.full_like(nm, np.nan), None)):
            base, got = nanodrop.scatter_baseline(nm, a, full)
            self.assertEqual(got["fitted"], 0)
            np.testing.assert_array_equal(base, np.zeros_like(nm))
        base, got = nanodrop.scatter_baseline(nm, np.zeros_like(nm), None, ((360.0, 361.0),))
        self.assertEqual(got["fitted"], 0)                        # (a window with too few pixels in it)

    def test_a_cloudy_sample_is_still_read_at_the_right_path(self):
        """Scattering is absorbance too: a cloudy one may have to be read at the short path, and still comes out."""
        r = self.read(400.0, 1.0)
        self.assertGreater(r.ng_ul, 400.0)
        self.assertAlmostEqual(r.ng_ul_scatter, 400.0, delta=20.0)


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-nanodrop-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.dict("os.environ", {"PUCK_MACHINES": str(root / "machines.json")}),
                  mock.patch.object(notebook, "NOTEBOOK_DIR", root / "notebook")):
            p.start()
            self.addCleanup(p.stop)
        for pause in ("SETTLE_S", "PRESS_S", "DRAW_S"):
            p = mock.patch.object(nanodrop, pause, 0.0)
            p.start()
            self.addCleanup(p.stop)
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)


class Acting(Folder, quick.Case):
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
        self.assertRegex(said[2], r"260 over 280 is 1\.[789]\d, and 260 over 230 is [12]\.\d\d\.")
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
        # Nothing is reset any more: the lamp is out because every scan puts it out, and the instrument says so.
        self.assertEqual((self.fake.reset_called, self.fake.lamp, self.fake.reads_lit), (0, False, 0))

    async def test_a_sample_said_with_its_number_is_kept_under_it(self):
        with mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = [x async for x in machines.speak(commands.parse("Blank."))]
            self.fake.on_sample = True
            said = [x async for x in machines.speak(commands.parse("Measure sample two."))]
        self.assertEqual(said[0], "Sample 2. Measuring DNA on the NanoDrop.")
        self.assertIn("The NanoDrop, sample 2, dsDNA: ", notebook.last_entry()[1])
        kept, = (machines.machines_file().with_name("instruments") / "nanodrop").rglob("*-dsdna.json")
        self.assertEqual(json.loads(kept.read_text())["sample"], "sample 2")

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
            self.assertEqual(sorted(f.name for f in folder.rglob("*.*")), ["blank.npz", "blanks.jsonl", "lamp.json"])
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


class Ranging(Folder, quick.Case):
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
        for ng, off_by in ((50.0, 5.0), (300.0, 45.0)):   # (300: at the short path, whose length isn't measured yet)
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


class InTheMiddle(Folder, quick.Case):
    """The first blank through a stick on a wall charger (2026-12-23): the instrument dropped off its USB as its lamp came
    on, the blank was given up at once, the lamp went on flashing until the cable was pulled, and the arm hadn't pressed
    the drop."""

    def setUp(self):
        super().setUp()
        self.fake = FakeND(ng_ul=100.0)
        for p in (mock.patch.object(nanodrop.NANODROP, "_link", lambda m: self.fake),
                  mock.patch.object(machines, "ACT_GRACE_S", 0), mock.patch.object(nanodrop, "BACK_S", 1.0)):
            p.start()
            self.addCleanup(p.stop)

    async def act(self, action) -> str:
        self.fake.told.clear()
        return " ".join([x async for x in machines.speak(
            commands.Command("machine_act", label="nanodrop", text=action))][1:])

    async def test_the_arm_presses_the_drop_before_anything_is_read(self):
        for action in ("blank", "measure"):
            await self.act(action)
            before = self.fake.told[:self.fake.told.index(SCAN)]
            self.assertEqual([c for c in before if c[0] == 0x0F], [ARM_UP, ARM_DOWN, ARM_UP], action)
            self.fake.on_sample = True

    async def test_the_lamp_is_lit_once_a_scan_for_a_flash_and_nothing_is_read_while_it_is(self):
        await self.act("blank")
        lit = [round((off - on) * 1000) for on, off, _ in self.fake.burns]
        self.assertEqual(lit, [nanodrop.FLASH_MS[2]] * 10)       # (two paths, five scans each)
        self.assertEqual((self.fake.reads_lit, self.fake.lamp), (0, False))
        self.fake.on_sample, self.fake.ng_ul = True, 400.0       # (in range at both paths: read at both)
        self.fake.burns.clear()
        await self.act("measure")
        self.assertEqual([round((off - on) * 1000) for on, off, _ in self.fake.burns], [nanodrop.FLASH_MS[2]] * 10)
        self.assertEqual((self.fake.reads_lit, self.fake.lamp), (0, False))
        self.assertLess(self.fake.lit_s, 0.3)
        # Every lit scan has a dark scan of its own before it, and another after it to show the lamp went out
        self.assertGreaterEqual(self.fake.told.count(SCAN), 3 * len(self.fake.burns))

    async def test_a_dim_lamp_is_flashed_more_often(self):
        """A lamp can't be made brighter by integrating longer: an old one, or a dirty pedestal, is flashed more."""
        self.fake.lamp_scale = 0.2
        self.assertIn("Blanked", await self.act("blank"))
        b = nanodrop.Blanks.load(nanodrop.NANODROP.blank_file(self.m))
        self.assertGreater(b.released.flashes, 2)
        self.assertLessEqual(b.released.flashes, max(nanodrop.FLASH_MS))
        self.fake.on_sample = True
        self.assertRegex(await self.act("measure"), r"^(9[0-9]|10[0-9]) nanograms")

    async def test_one_too_dim_to_read_at_all_says_to_look_at_the_arm(self):
        self.fake.lamp_scale = 0.01
        said = await self.act("blank")
        self.assertIn("almost no light at 260 nanometers", said)
        self.assertEqual(max(n for _, n in [(0, 0)] + [(0, len(nanodrop.FLASH_MS))]), len(nanodrop.FLASH_MS))
        self.assertFalse(self.fake.lamp)

    async def test_each_scan_carries_its_own_dark_so_a_drifting_detector_is_no_matter(self):
        """The dark is taken in the same run as the light it belongs to, a tenth of a second apart, not once for the
        act: a detector that warms up through a measurement takes nothing with it."""
        drift = {"by": 0.0}
        inner = self.fake._spectrum

        def spectrum(begins, ends):
            drift["by"] += 4.0                                   # (four counts more in every pixel, every scan)
            return pack(np.clip(np.frombuffer(bytearray(inner(begins, ends)[:4096]), np.uint8).reshape(32, 128)[:, :64]
                                .reshape(-1).astype(float) + 0, 0, 4095)) + b"\x69" if False else inner(begins, ends)
        self.fake.glows = lambda nm: np.full_like(nm, drift["by"])
        self.fake._spectrum = spectrum
        self.assertIn("Blanked", await self.act("blank"))
        self.fake.on_sample = True
        self.assertRegex(await self.act("measure"), r"^(9[0-9]|10[0-9]) nanograms")

    async def test_one_that_drops_off_as_its_lamp_or_its_arm_starts_is_waited_for_and_goes_on(self):
        for command in (LAMP_ON, ARM_DOWN):
            with self.subTest(command):
                self.fake.on_sample = False
                self.fake.drops_on = {command: 2}
                self.assertEqual(await self.act("blank"),
                                 "Blanked, at both paths. Now the sample: lower the arm on it and say measure.")
                self.assertEqual((self.fake.lamp, self.fake.magnet, self.fake.away), (False, False, 0))
                self.fake.on_sample = True
                self.fake.drops_on = {command: 1}
                self.assertRegex(await self.act("measure"), r"^(9[0-9]|10[0-9]) nanograms")
                self.assertEqual((self.fake.lamp, self.fake.magnet, self.fake.away), (False, False, 0))
                self.assertEqual(self.fake.drops_on, {command: 0})

    async def test_one_that_lost_its_power_meanwhile_is_told_everything_again(self):
        self.fake.forgets, self.fake.ng_ul = True, 400.0         # (400: read at both paths, the arm down for one)
        for command in (LAMP_ON, ARM_DOWN, b"\x02\x14\x00"):
            with self.subTest(command):
                self.fake.on_sample = False
                self.fake.drops_on = {command: 2}
                self.assertIn("Blanked", await self.act("blank"))
                self.fake.on_sample = True
                self.fake.drops_on = {command: 2}
                self.assertRegex(await self.act("measure"), r"^(39[0-9]|40[0-9]|410) nanograms")
                self.assertEqual((self.fake.lamp, self.fake.magnet), (False, False))
        ratios = nanodrop.NANODROP.ratios(self.m)
        self.assertEqual(len(ratios), 3)
        for r in ratios:                                         # (the short path's reading was one, too)
            self.assertAlmostEqual(r, 5.0, delta=0.2)

    async def test_one_that_drops_off_every_time_is_given_up_with_its_lamp_put_out(self):
        self.fake.drops_on = {LAMP_ON: 99}
        self.assertEqual(await self.act("blank"),
                         "The NanoDrop came off its USB in the middle of it, which it does when something disturbs the "
                         "bus. Its lamp is out. Try again.")
        self.assertEqual((self.fake.lamp, self.fake.magnet, self.fake.away), (False, False, 0))
        self.assertLessEqual(99 - self.fake.drops_on[LAMP_ON], 1 + nanodrop.MISHAPS)

    async def test_one_that_stays_away_is_said(self):
        self.fake.drops_on, self.fake.away_for = {LAMP_ON: 1}, 10 ** 9
        started = time.monotonic()
        said = await self.act("blank")
        self.assertIn("came off its USB in the middle of it", said)
        self.assertLess(time.monotonic() - started, 4)           # (waited for once, not again and again)

    async def test_one_unplugged_before_a_scan_isn_t_waited_for_long(self):
        self.fake.drops_on, self.fake.away_for = {b"\x01": 1}, 10 ** 9
        started = time.monotonic()
        said = await self.act("blank")
        self.assertIn("came off its USB", said)
        self.assertLess(time.monotonic() - started, 2.0)

    async def test_a_lamp_that_stays_lit_is_told_again_and_a_reading_is_refused_while_it_is(self):
        """Nothing may be read from an instrument whose lamp is flashing: that is what takes it off its USB. So an act
        doesn't begin until it says the lamp is out."""
        self.fake.off_ignored = 1                                # (one order ignored, the next taken)
        self.fake.lamp_on_now()
        said = await self.act("blank")
        self.assertTrue(said.startswith("Blanked"), said)
        self.assertEqual((self.fake.lamp, self.fake.reads_lit), (False, 0))
        self.fake.off_ignored = 10 ** 9
        self.fake.lamp_on_now()
        said = await self.act("blank")
        self.assertEqual(said, "The NanoDrop: its lamp is lit and won't go out, so I won't measure. Unplug its power "
                               "for a moment. Its lamp is still lit, and it won't go out: unplug its power for a moment.")
        self.assertEqual(self.fake.reads_lit, 0)

    async def test_a_lamp_that_goes_out_only_after_a_reset_gets_one(self):
        """What the published drivers say of it, and why they end with one. (A stick does this itself, before Puck is
        let near the instrument; plugged into the box, the driver does it.)"""
        self.fake.off_needs_reset = True
        self.fake.lamp_on_now()
        said = await self.act("blank")
        # One like that can't be measured on: every flash would leave it lit, and nothing may be read from an
        # instrument whose lamp is flashing. So it is said so, and left with its lamp out.
        self.assertIn("lamp", said)
        self.assertEqual((self.fake.lamp, self.fake.reset_called > 0), (False, True))

    async def test_a_spectrum_that_goes_wrong_once_is_asked_for_again(self):
        self.fake.spoils = [lambda raw: raw[:640]]               # (one that comes back short)
        self.assertIn("Blanked", await self.act("blank"))
        self.assertEqual(self.fake.spoils, [])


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

    def test_however_a_sample_is_called(self):
        """"Measure sample." went to the language model, which measures nothing: only "the sample" was known (2026-12-23)."""
        for said, action, called in (
                ("Measure sample.", "measure", ""), ("Measure a sample.", "measure", ""), ("Measure the next sample.", "measure", ""),
                ("Measure this one.", "measure", ""), ("Measure the next one, please.", "measure", ""),
                ("Measure it again.", "measure", ""), ("Measure my DNA.", "measure", ""), ("Measure the RNA.", "measure_rna", ""),
                ("Measure the concentration.", "measure", ""), ("Measure it as RNA.", "measure_rna", ""),
                ("Measure sample two.", "measure", "sample 2"), ("Measure sample to.", "measure", "sample 2"),
                ("Measure sample number 12, please.", "measure", "sample 12"), ("Measure sample B 3.", "measure", "sample B3"),
                ("Measure sample 2b on the NanoDrop.", "measure", "sample 2B"), ("Measure RNA sample four.", "measure_rna", "sample 4"),
                ("Can you measure the next RNA sample on the nano drop?", "measure_rna", ""),
                ("Measure single-stranded DNA sample 7.", "measure_ssdna", "sample 7"),
                ("Measure sample ten as RNA.", "measure_rna", "sample 10"),
                ("Measure sample 3 as single-stranded DNA on the NanoDrop.", "measure_ssdna", "sample 3"),
                ("Measure the first sample.", "measure", "sample 1"), ("Measure the third one again.", "measure", "sample 3"),
                ("Measure the 12th sample.", "measure", "sample 12"), ("Measure the second RNA sample.", "measure_rna", "sample 2"),
                ("Measure a second sample.", "measure", ""), ("Measure the last sample.", "measure", ""),
                ("Measure the DNA in sample two.", "measure", "sample 2"), ("Measure the RNA in the fourth sample.", "measure_rna", "sample 4"),
                ("Measure the concentration of sample two on the NanoDrop.", "measure", "sample 2"),
                ("Take a reading.", "measure", ""), ("Take another measurement of sample 5.", "measure", "sample 5"),
                ("Take an RNA reading.", "measure_rna", ""), ("Take a measurement of the RNA.", "measure_rna", ""),
                ("Quantify my DNA.", "measure", ""), ("Quantify sample to.", "measure", "sample 2"),
                ("Can you nanodrop this one?", "measure", ""), ("Nano drop RNA sample 6.", "measure_rna", "sample 6")):
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.label.lower(), cmd.text, cmd.called), ("machine_act", "nanodrop", action, called))
        for said in ("Measure 50 mL of water.", "Measure one microliter.", "Measure the OD of sample 2.", "Measure sample 2 and 3.",
                     "Measure the sample at 600.", "How do I measure a sample?", "Measure sample from Friday.", "Measure twice.",
                     "NanoDrop.", "NanoDrop One.", "Quantify.", "Measure the second hand.", "Measure for a second.",
                     "Take a temperature reading.", "Take a reading of my heart rate.", "Take the second sample.",
                     "Take a reading of the incubator.", "Read the sample.", "How do I take a measurement?"):
            with self.subTest(said):
                self.assertIsNone(commands.parse(said))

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


class Sticks(Folder, quick.Case):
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
        # No reset is asked for: the stick looks after the lamp itself, and resets it only if that is what it takes.
        self.assertEqual((fake.lamp, fake.magnet, fake.reset_called), (False, False, 0))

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
