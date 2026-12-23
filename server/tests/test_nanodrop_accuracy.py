"""How right the number is (machines/nanodrop.py).

Concentration is the one thing this instrument is for, so these hold the whole chain -- counts, dark, blank,
absorbance, baseline, path, factor -- against samples whose answer is known, and pin the places the audit of
2026-12-23 found it could go wrong:

- it reads the same fraction of the truth at 20 ng/µL as at 3,500, at both paths;
- a lamp that dims between the blank and the sample changes nothing, because the 340 nm baseline takes a flat shift
  off;
- the 1 mm path is the one Thermo calibrates, so while the ratio between the paths is unmeasured a reading is taken
  there wherever it can be, and an uncalibrated short-path reading says so. Reading at the short path on Thermo's
  nominal 5 where the instrument's own is 4.4 is a 12% error, which dwarfs everything else here;
- a sample that scatters light is found and corrected, and a clean one is not called cloudy.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from fake_nanodrop import FakeND

from puck_server import machines, notebook
from puck_server.machines import Machine, nanodrop
from puck_server.machines.nanodrop import ND1000

THEIR_SHORT_PATH = 1 / 4.4       # one ND-1000's, measured: not Thermo's nominal 1/5


class Known(unittest.TestCase):
    """A sample whose concentration is known, measured the way an act measures it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-accuracy-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.dict("os.environ", {"PUCK_MACHINES": str(root / "machines.json")}),
                  mock.patch.object(notebook, "NOTEBOOK_DIR", root / "notebook"),
                  mock.patch.multiple(nanodrop, SETTLE_S=0.0, PRESS_S=0.0, DRAW_S=0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="local",
                         scopes=("read", "act"))
        machines.save(self.m)

    def read(self, ng, seed=0, turbid=0.0, drift=1.0, ratio_known=True):
        fake = FakeND(ng_ul=ng, path_m=THEIR_SHORT_PATH)
        fake.rng, fake.turbid = np.random.default_rng(seed), turbid
        if ratio_known:
            nanodrop.NANODROP._keep_ratio(self.m, 4.4)
            nanodrop.NANODROP._keep_ratio(self.m, 4.4)
            nanodrop.NANODROP._keep_ratio(self.m, 4.4)
        with mock.patch.object(nanodrop.NANODROP, "_link", lambda m: fake), \
             mock.patch.object(nanodrop.time, "sleep"), \
             mock.patch.object(nanodrop.time, "time", fake.monotonic):
            said = nanodrop.NANODROP._act(self.m, "blank")
            self.assertIn("Blanked", " ".join(said.lines), said.lines)
            fake.on_sample = True
            fake.lamp_scale *= drift
            return nanodrop.NANODROP._act(self.m, "measure"), fake

    @staticmethod
    def ng_of(said) -> float:
        return float(said.card["value"])

    # -- the arithmetic itself, on a spectrum with no instrument in the way --

    def test_a_known_absorbance_comes_back_as_itself(self):
        """The chain from absorbance to ng/µL, with nothing to measure: a smooth peak of known height."""
        nd = ND1000(FakeND())
        nd.coeffs = [179.089, 0.376608, -1.1e-05, -1e-09]
        nm = nd.wavelengths()
        for height, path, factor in ((0.2, 1.0, 50.0), (1.0, 1.0, 50.0), (0.5, THEIR_SHORT_PATH, 40.0)):
            with self.subTest(height=height, path=path):
                a = height * np.exp(-((nm - 260.0) / 20.0) ** 2 / 2)
                kind = "dsdna" if factor == 50.0 else "rna"
                r = nanodrop.analyse(nm, a, kind, path)
                self.assertAlmostEqual(r.a260, height * 10.0 / path, delta=0.005 * height * 10.0 / path)
                self.assertAlmostEqual(r.ng_ul, height * 10.0 / path * factor,
                                       delta=0.005 * height * 10.0 / path * factor)

    def test_the_window_it_averages_over_costs_almost_nothing(self):
        """A reading is the mean over ±1 nm, which on a curved peak reads a shade under its top. A nucleic acid's is
        about 20 nm wide at half its height, which is a sigma of 8.5."""
        nd = ND1000(FakeND())
        nd.coeffs = [179.089, 0.376608, -1.1e-05, -1e-09]
        nm = nd.wavelengths()
        for width in (8.5, 12.0):
            a = 0.2 * np.exp(-((nm - 260.0) / width) ** 2 / 2)
            self.assertAlmostEqual(nanodrop.analyse(nm, a, "dsdna", 1.0).a260, 2.0, delta=0.005, msg=width)
        # A peak broad enough to still be absorbing at 340 nm loses what is taken off there. Nothing in the chain can
        # help that: the 340 nm baseline is the instrument's own convention, and it assumes nothing absorbs there.
        wide = 0.2 * np.exp(-((nm - 260.0) / 30.0) ** 2 / 2)
        self.assertAlmostEqual(nanodrop.analyse(nm, wide, "dsdna", 1.0).a260, 2.0 - 10 * 0.2 * np.exp(-(80 / 30) ** 2 / 2),
                               delta=0.005)

    # -- end to end, through the instrument --

    def test_it_reads_the_same_fraction_of_the_truth_all_the_way_up(self):
        """Any bias should be the same at 20 ng/µL as at 3,500, and at both paths: one that grew with the reading
        would be a path or a saturation fault."""
        off_by = {}
        for ng in (20, 100, 400, 1000, 3000):
            said, _ = self.read(ng)
            off_by[ng] = self.ng_of(said) / ng
            self.assertTrue(said.ok, said.lines)
        spread = max(off_by.values()) - min(off_by.values())
        self.assertLess(spread, 0.04, off_by)              # (within four percent of each other, end to end)
        for ng, got in off_by.items():
            self.assertAlmostEqual(got, 1.0, delta=0.05, msg=f"{ng} ng/uL read {got:.3f} of itself")

    def test_a_lamp_that_dims_between_the_blank_and_the_sample_changes_nothing(self):
        """The 340 nm baseline takes a flat shift off, and a lamp that drifts is a flat shift."""
        for ng in (100, 600):
            steady, _ = self.read(ng, drift=1.0)
            dimmer, _ = self.read(ng, drift=0.95)
            self.assertAlmostEqual(self.ng_of(dimmer), self.ng_of(steady), delta=0.01 * self.ng_of(steady))

    def test_while_the_short_path_is_unmeasured_the_calibrated_one_is_used(self):
        """Thermo's nominal 5 against this instrument's 4.4 is 12% of the answer, so a 1 mm reading -- which needs no
        ratio at all -- is preferred while nothing better is known."""
        said, _ = self.read(600, ratio_known=False)
        self.assertIn("1 mm", said.card["title"])
        self.assertAlmostEqual(self.ng_of(said), 600, delta=30)
        said, _ = self.read(600, ratio_known=True)         # ...and once it is known, the short path is used again
        self.assertIn(f"{THEIR_SHORT_PATH:.2f} mm", said.card["title"])
        self.assertAlmostEqual(self.ng_of(said), 600, delta=30)

    def test_the_nominal_ratio_would_have_been_twelve_percent_out(self):
        """Why the above matters, in the number itself."""
        self.assertAlmostEqual(nanodrop.NOMINAL_RATIO / 4.4, 1.136, places=3)

    # -- cloudy samples --

    def test_a_sample_that_scatters_is_found_and_put_right(self):
        for ng, turbid in ((100, 0.1), (100, 0.4), (600, 0.4)):
            with self.subTest(ng=ng, turbid=turbid):
                said, _ = self.read(ng, turbid=turbid)
                text = " ".join(said.lines)
                self.assertIn("It's cloudy", text, text)
                self.assertRegex(text, r"it reads \d+ nanograms per microliter")
                self.assertGreater(self.ng_of(said), ng)       # (the flat baseline reads a cloudy sample high...)
                import json
                kept = json.loads(sorted((machines.machines_file().with_name("instruments") / "nanodrop")
                                         .rglob("*-dsdna.json"))[-1].read_text(encoding="utf-8"))
                self.assertAlmostEqual(kept["ng_ul_scatter_corrected"], ng, delta=0.08 * ng)   # ...and this one right

    def test_a_clean_sample_is_not_called_cloudy(self):
        for ng in (50, 200, 600, 2000):
            with self.subTest(ng):
                said, _ = self.read(ng, seed=ng)
                self.assertNotIn("cloudy", " ".join(said.lines), said.lines)

    def test_the_test_for_cloudiness_is_what_it_changes_not_how_big_the_curve_is(self):
        """At the short path an absorbance is multiplied by about 44 on its way to 10 mm, so a fit that found nothing
        but noise there once crossed any threshold written in absorbance at 10 mm."""
        self.assertEqual((nanodrop.SCATTER_SHOWS, nanodrop.SCATTER_LEAST_NG), (0.015, 3.0))
        self.assertNotIn("se340", nanodrop.analyse.__doc__ or "")

    def test_the_scattering_fit_is_well_conditioned(self):
        """Its amplitude is the scattering's own absorbance at 340 nm, so both columns fitted are of a size."""
        nd = ND1000(FakeND())
        nd.coeffs = [179.089, 0.376608, -1.1e-05, -1e-09]
        nm = nd.wavelengths()
        _, got = nanodrop.scatter_baseline(nm, 0.2 * (nanodrop.BASELINE_NM / nm) ** 4 + 0.01)
        self.assertAlmostEqual(got["s"], 0.2, places=6)
        self.assertAlmostEqual(got["at340"], 0.21, places=6)
        self.assertLess(got["se340"], 1e-6)


if __name__ == "__main__":
    unittest.main()
