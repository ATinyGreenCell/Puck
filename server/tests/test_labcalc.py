import unittest

from puck_server import labcalc
from puck_server.labcalc import CalcError, dilution, ligation_insert, mass_for_solution, primer_tm, run_tool


class Dilution(unittest.TestCase):
    def test_primer_working_stock(self):
        r = dilution(10, "uM", 200, "nM", 50, "uL")
        self.assertAlmostEqual(r["stock_volume"], 1.0)
        self.assertAlmostEqual(r["diluent_volume"], 49.0)
        self.assertEqual(r["say"], "use 1 microliter of stock, plus 49 microliters of diluent")

    def test_fold_buffer(self):
        r = dilution(10, "X", 1, "X", 500, "mL")
        self.assertAlmostEqual(r["stock_volume"], 50)
        self.assertAlmostEqual(r["diluent_volume"], 450)

    def test_mass_per_volume_units_mix(self):
        r = dilution(1, "mg/mL", 50, "ug/mL", 1, "mL")
        self.assertAlmostEqual(r["stock_volume"], 0.05)

    def test_aliases(self):
        r = dilution(10, "µM", 1, "uM", 100, "µL")
        self.assertAlmostEqual(r["stock_volume"], 10)

    def test_tiny_volume_warns(self):
        r = dilution(100, "uM", 10, "nM", 10, "uL")
        self.assertAlmostEqual(r["stock_volume"], 0.001)
        self.assertIn("intermediate dilution", r["say"])

    def test_incompatible_units(self):
        with self.assertRaises(CalcError):
            dilution(1, "M", 1, "mg/mL", 1, "mL")

    def test_cannot_concentrate(self):
        with self.assertRaises(CalcError):
            dilution(1, "uM", 2, "uM", 1, "mL")


class Mass(unittest.TestCase):
    def test_nacl(self):
        r = mass_for_solution(58.44, 1, "M", 500, "mL")
        self.assertAlmostEqual(r["grams"], 29.22)
        self.assertEqual(r["say"], "weigh out 29.2 grams")

    def test_milligrams(self):
        r = mass_for_solution(238.3, 1, "mM", 10, "mL")  # HEPES, 1 mM in 10 mL
        self.assertAlmostEqual(r["grams"], 0.002383)
        self.assertEqual(r["unit"], "mg")

    def test_needs_molar_unit(self):
        with self.assertRaises(CalcError):
            mass_for_solution(58.44, 1, "mg/mL", 1, "mL")


class Ligation(unittest.TestCase):
    def test_three_to_one(self):
        r = ligation_insert(50, 3000, 1000, 3)
        self.assertAlmostEqual(r["insert_ng"], 50)


class Tm(unittest.TestCase):
    def test_typical_primer(self):
        r = primer_tm("ATGCGTACGTTAGCATGCAA")
        self.assertEqual(r["length"], 20)
        self.assertEqual(r["gc_percent"], 45.0)
        self.assertTrue(45 < r["tm_c"] < 70, r)

    def test_more_gc_raises_tm(self):
        low = primer_tm("ATATATTAATATTATAAATA")["tm_c"]
        high = primer_tm("GCGCGGCCGCGGCGCCGGCG")["tm_c"]
        self.assertGreater(high, low + 20)

    def test_rejects_rna_and_junk(self):
        with self.assertRaises(CalcError):
            primer_tm("AUGCUAGCUAGCUAGCUAGC")


class ToolDispatch(unittest.TestCase):
    def test_errors_are_data(self):
        self.assertIn("error", run_tool("dilution", {"stock": 1}))
        self.assertIn("error", run_tool("nope", {}))
        self.assertIn("error", run_tool("dilution", dict(stock=1, stock_unit="M", final=2,
                                                          final_unit="M", volume=1, volume_unit="mL")))

    def test_schemas_match_functions(self):
        names = [s["function"]["name"] for s in labcalc.SCHEMAS]
        self.assertEqual(sorted(names), sorted(labcalc.TOOLS))


if __name__ == "__main__":
    unittest.main()
