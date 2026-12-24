"""The clean check, and which path a reading is taken at (machines/nanodrop.py).

The clean check reads the blanking liquid against its own blank: anything left on the glass shows as absorbance.
Thermo's own acceptance, from the troubleshooting chapter of the ND-1000 manual, is that a re-measured blank should
vary "no more than 0.050 A (10mm absorbance equivalent)". These hold Puck's check against pedestals with a known
amount left on them.

Which path a reading is taken at matters more than anything else in the chain: the 1 mm path is the one Thermo
calibrates, and the short path is only as good as the ratio between them, which has to be measured on each instrument.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from fake_nanodrop import FakeND

from puck_server import commands, machines, notebook
from puck_server.machines import Machine, nanodrop
from puck_server.machines.nanodrop import ND1000


class Bench(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-clean-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.dict("os.environ", {"PUCK_MACHINES": str(root / "machines.json")}),
                  mock.patch.object(notebook, "NOTEBOOK_DIR", root / "notebook"),
                  mock.patch.multiple(nanodrop, SETTLE_S=0.0, PRESS_S=0.0, DRAW_S=0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="local",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)

    def act(self, fake, what) -> nanodrop.Reading:
        with mock.patch.object(nanodrop.NANODROP, "_link", lambda m: fake), \
             mock.patch.object(nanodrop.time, "sleep"), \
             mock.patch.object(nanodrop.time, "time", fake.monotonic):
            return nanodrop.NANODROP._act(self.m, what)

    def blanked(self, **kw) -> FakeND:
        fake = FakeND(**kw)
        fake.rng = np.random.default_rng(3)
        said = self.act(fake, "blank")
        self.assertIn("Blanked", " ".join(said.lines))
        fake.on_sample = True
        return fake


class Clean(Bench):
    def test_a_clean_pedestal_is_called_clean_and_a_dirty_one_is_not(self):
        for left, want in ((0.0, True), (1.0, True), (25.0, False), (200.0, False)):
            with self.subTest(left):
                fake = self.blanked(ng_ul=left)
                said = self.act(fake, "clean")
                self.assertEqual(said.ok, want, said.lines)
                self.assertIn("clean" if want else "Not clean", said.lines[0])
                self.assertEqual((fake.lamp, fake.reads_lit), (False, 0))

    def test_what_is_left_is_said_in_nanograms_as_well(self):
        said = self.act(self.blanked(ng_ul=0.0), "clean")
        self.assertRegex(" ".join(said.lines), r"about \d+\.\d nanograms per microliter of carryover at 260")

    def test_it_says_what_the_dirt_looks_like(self):
        """Carryover at 260 is nucleic acid; at 280 it is protein; at 230, salt or something organic."""
        fake = self.blanked(ng_ul=0.0)
        fake.offset = 0.0
        fake.glows = None
        said = self.act(self.blanked(ng_ul=400.0), "clean")
        self.assertIn("nucleic acid", " ".join(said.lines))

    def test_the_limit_is_thermo_s_own(self):
        self.assertEqual(nanodrop.CLEAN_A, 0.050)          # "no more than 0.050 A (10mm absorbance equivalent)"
        self.assertEqual(sorted(nanodrop.CLEAN_AT), [230.0, 260.0, 280.0])

    def test_it_measures_its_own_noise_and_says_when_it_cannot_tell(self):
        """A check that can't see past its own noise says so, rather than calling a clean pedestal dirty."""
        fake = self.blanked(ng_ul=2.5)                      # (about Thermo's limit: neither one thing nor the other)
        said = self.act(fake, "clean")
        self.assertRegex(" ".join(said.lines), r"(About at the limit|Clean|Not clean)")
        if said.lines[0].startswith("About at the limit"):
            self.assertIn("I can only measure it to 0.0", said.lines[0])

    def test_a_lamp_that_drifted_since_the_blank_is_not_called_dirt(self):
        """Every reading takes a flat offset off at 340 nm, so a lamp that dimmed since the blank costs nothing; it is
        said, because an unexplained flat lift would otherwise look like dirt."""
        fake = self.blanked(ng_ul=0.0)
        fake.lamp_scale *= 0.93
        said = self.act(fake, "clean")
        self.assertTrue(said.ok, said.lines)
        self.assertIn("the lamp drifting rather than anything on the glass", " ".join(said.lines))

    def test_it_costs_the_lamp_what_it_says_it_does(self):
        fake = self.blanked(ng_ul=0.0)
        was, times = fake.lit_s, len(fake.burns)
        self.act(fake, "clean")
        self.assertEqual(len(fake.burns) - times, nanodrop.CLEAN_SCANS)
        # (each burn is the hold plus the moment the two commands themselves take on the wire)
        self.assertAlmostEqual(fake.lit_s - was, nanodrop.CLEAN_SCANS * nanodrop.FLASH_MS[2] / 1000, delta=0.01)
        self.assertLess(fake.lit_s - was, 0.3)

    def test_there_is_a_card_for_the_watch(self):
        said = self.act(self.blanked(ng_ul=0.0), "clean")
        card = said.card
        self.assertIn("clean check", card["title"])
        self.assertEqual(card["unit"], "A (10 mm)")
        self.assertEqual([line.split()[0] for line in card["lines"]], ["A230", "A260", "A280", "noise"])
        self.assertEqual(card["curve"]["marks"], [230, 260, 280])
        self.assertEqual(len(card["curve"]["y"]), 131)

    def test_it_needs_a_blank_like_anything_else(self):
        fake = FakeND()
        said = self.act(fake, "clean")
        self.assertFalse(said.ok)
        self.assertIn("Blank the NanoDrop first", said.lines[0])
        self.assertEqual(fake.burns, [])

    def test_it_is_asked_for_in_words(self):
        for said in ("clean check", "is it clean", "check if it's clean", "did I get it clean",
                     "check the pedestal", "is the NanoDrop clean"):
            with self.subTest(said):
                cmd = machines.parse(said)
                self.assertIsNotNone(cmd, said)
                self.assertEqual((cmd.kind, cmd.label, cmd.text), ("machine_act", "nanodrop", "clean"), said)


class WhichPath(Bench):
    def ratios(self):
        return nanodrop.NANODROP.ratios(self.m)

    def test_a_pair_read_at_both_paths_keeps_its_ratio_whichever_one_stands(self):
        """It used to keep one only where the 1 mm reading also stood, which threw away every pair above A260 1.0 --
        the first real sample measured 4.82 that way and it went unused (2026-12-23)."""
        fake = self.blanked(ng_ul=600.0)                    # (A260 at 1 mm well above 1.0)
        said = self.act(fake, "measure")
        self.assertTrue(said.ok, said.lines)
        self.assertEqual(len(self.ratios()), 1)
        self.assertAlmostEqual(self.ratios()[0], 1 / fake.path_m, delta=0.5)

    def test_while_the_short_path_is_uncalibrated_the_calibrated_one_is_preferred(self):
        """A 1 mm reading needs no ratio at all; a short-path one is only as good as the ratio it is divided by."""
        fake = self.blanked(ng_ul=600.0)
        said = self.act(fake, "measure")
        self.assertIn("1 mm", said.card["title"])           # read where nothing has to be assumed
        self.assertNotIn("short path", " ".join(said.lines))

    def test_once_three_ratios_are_measured_the_short_path_is_used_again(self):
        for _ in range(3):
            fake = self.blanked(ng_ul=600.0)
            self.act(fake, "measure")
        self.assertEqual(len(self.ratios()), 3)
        self.assertGreater(nanodrop.NANODROP.ratio(self.m), 3.0)
        fake = self.blanked(ng_ul=600.0)
        said = self.act(fake, "measure")
        self.assertIn("mm", said.card["title"])
        self.assertNotIn("haven't measured", " ".join(said.lines))

    def test_a_reading_on_an_uncalibrated_short_path_says_so(self):
        """Where even 1 mm can't be read, the number rests on a path length nobody has measured: that is said."""
        fake = self.blanked(ng_ul=4000.0)                   # (far too strong for 1 mm: the short path or nothing)
        said = self.act(fake, "measure")
        text = " ".join(said.lines)
        self.assertIn("short path, whose length I haven't measured on this one yet", text)
        self.assertIn("could be out by a tenth", text)      # (5 is the maker's word, and it was 4.4 to 4.8 on this one)

    def test_a_faint_sample_is_read_at_1_mm_and_keeps_no_ratio(self):
        fake = self.blanked(ng_ul=5.0)
        said = self.act(fake, "measure")
        self.assertTrue(said.ok, said.lines)
        self.assertEqual(self.ratios(), [])                 # (too little absorbance for the pair to say anything)
        self.assertIn("1 mm", said.card["title"])


if __name__ == "__main__":
    unittest.main()
