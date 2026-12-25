"""The periodic table, against the three tables it was read from and checked on, and against 95 bottles.

The scientist asked for this to be iron clad. So the sources are here word for word, and this fails if
the table in elements.py ever drifts from them:

  CIAAW  -- IUPAC's Commission on Isotopic Abundances and Atomic Weights, "Abridged Standard Atomic
            Weights 2024", https://www.ciaaw.org/abridged-atomic-weights.htm. The authority. 84 elements
            have a standard atomic weight; the other 34 have none, printed as a dash, kept as NONE here.
  PUBCHEM -- the NIH's periodic table, https://pubchem.ncbi.nlm.nih.gov/rest/pug/periodictable/CSV,
            atomic number, symbol, name, atomic weight. Independent of CIAAW, and at its own precision.
  NIST    -- "Atomic Weights and Isotopic Compositions", physics.nist.gov, the unabridged table with
            its intervals and uncertainties, for elements 1 to 66. A third, independent check on every
            element a bench here weighs. Past 66 there are two sources, not three.

The last check is chemistry rather than transcription: every reagent in molar_masses.py whose formula
can be written is weighed from this table and compared with the formula weight on the supplier's bottle.
A wrong atomic weight would show up there as a wrong reagent.
"""

import re
import unittest

from puck_server import elements, molar_masses
from puck_server.elements import FormulaError, weigh

CIAAW = """
1 H 1.0080 | 2 He 4.0026 | 3 Li 6.94 | 4 Be 9.0122 | 5 B 10.81 | 6 C 12.011 | 7 N 14.007 | 8 O 15.999
9 F 18.998 | 10 Ne 20.180 | 11 Na 22.990 | 12 Mg 24.305 | 13 Al 26.982 | 14 Si 28.085 | 15 P 30.974
16 S 32.06 | 17 Cl 35.45 | 18 Ar 39.95 | 19 K 39.098 | 20 Ca 40.078 | 21 Sc 44.956 | 22 Ti 47.867
23 V 50.942 | 24 Cr 51.996 | 25 Mn 54.938 | 26 Fe 55.845 | 27 Co 58.933 | 28 Ni 58.693 | 29 Cu 63.546
30 Zn 65.38 | 31 Ga 69.723 | 32 Ge 72.630 | 33 As 74.922 | 34 Se 78.971 | 35 Br 79.904 | 36 Kr 83.798
37 Rb 85.468 | 38 Sr 87.62 | 39 Y 88.906 | 40 Zr 91.222 | 41 Nb 92.906 | 42 Mo 95.95 | 43 Tc NONE
44 Ru 101.07 | 45 Rh 102.91 | 46 Pd 106.42 | 47 Ag 107.87 | 48 Cd 112.41 | 49 In 114.82 | 50 Sn 118.71
51 Sb 121.76 | 52 Te 127.60 | 53 I 126.90 | 54 Xe 131.29 | 55 Cs 132.91 | 56 Ba 137.33 | 57 La 138.91
58 Ce 140.12 | 59 Pr 140.91 | 60 Nd 144.24 | 61 Pm NONE | 62 Sm 150.36 | 63 Eu 151.96 | 64 Gd 157.25
65 Tb 158.93 | 66 Dy 162.50 | 67 Ho 164.93 | 68 Er 167.26 | 69 Tm 168.93 | 70 Yb 173.05 | 71 Lu 174.97
72 Hf 178.49 | 73 Ta 180.95 | 74 W 183.84 | 75 Re 186.21 | 76 Os 190.23 | 77 Ir 192.22 | 78 Pt 195.08
79 Au 196.97 | 80 Hg 200.59 | 81 Tl 204.38 | 82 Pb 207.2 | 83 Bi 208.98 | 84 Po NONE | 85 At NONE
86 Rn NONE | 87 Fr NONE | 88 Ra NONE | 89 Ac NONE | 90 Th 232.04 | 91 Pa 231.04 | 92 U 238.03
93 Np NONE | 94 Pu NONE | 95 Am NONE | 96 Cm NONE | 97 Bk NONE | 98 Cf NONE | 99 Es NONE | 100 Fm NONE
101 Md NONE | 102 No NONE | 103 Lr NONE | 104 Rf NONE | 105 Db NONE | 106 Sg NONE | 107 Bh NONE
108 Hs NONE | 109 Mt NONE | 110 Ds NONE | 111 Rg NONE | 112 Cn NONE | 113 Nh NONE | 114 Fl NONE
115 Mc NONE | 116 Lv NONE | 117 Ts NONE | 118 Og NONE
"""

PUBCHEM = """
1,H,Hydrogen,1.0080 | 2,He,Helium,4.00260 | 3,Li,Lithium,7.0 | 4,Be,Beryllium,9.012183
5,B,Boron,10.81 | 6,C,Carbon,12.011 | 7,N,Nitrogen,14.007 | 8,O,Oxygen,15.999
9,F,Fluorine,18.99840316 | 10,Ne,Neon,20.180 | 11,Na,Sodium,22.9897693 | 12,Mg,Magnesium,24.305
13,Al,Aluminum,26.981538 | 14,Si,Silicon,28.085 | 15,P,Phosphorus,30.97376200 | 16,S,Sulfur,32.07
17,Cl,Chlorine,35.45 | 18,Ar,Argon,39.9 | 19,K,Potassium,39.0983 | 20,Ca,Calcium,40.08
21,Sc,Scandium,44.95591 | 22,Ti,Titanium,47.867 | 23,V,Vanadium,50.9415 | 24,Cr,Chromium,51.996
25,Mn,Manganese,54.93804 | 26,Fe,Iron,55.84 | 27,Co,Cobalt,58.93319 | 28,Ni,Nickel,58.693
29,Cu,Copper,63.55 | 30,Zn,Zinc,65.4 | 31,Ga,Gallium,69.723 | 32,Ge,Germanium,72.63
33,As,Arsenic,74.92159 | 34,Se,Selenium,78.97 | 35,Br,Bromine,79.90 | 36,Kr,Krypton,83.80
37,Rb,Rubidium,85.468 | 38,Sr,Strontium,87.62 | 39,Y,Yttrium,88.90584 | 40,Zr,Zirconium,91.22
41,Nb,Niobium,92.90637 | 42,Mo,Molybdenum,95.95 | 43,Tc,Technetium,96.90636 | 44,Ru,Ruthenium,101.1
45,Rh,Rhodium,102.9055 | 46,Pd,Palladium,106.42 | 47,Ag,Silver,107.868 | 48,Cd,Cadmium,112.41
49,In,Indium,114.818 | 50,Sn,Tin,118.71 | 51,Sb,Antimony,121.760 | 52,Te,Tellurium,127.6
53,I,Iodine,126.9045 | 54,Xe,Xenon,131.29 | 55,Cs,Cesium,132.9054520 | 56,Ba,Barium,137.33
57,La,Lanthanum,138.9055 | 58,Ce,Cerium,140.116 | 59,Pr,Praseodymium,140.90766 | 60,Nd,Neodymium,144.24
61,Pm,Promethium,144.91276 | 62,Sm,Samarium,150.4 | 63,Eu,Europium,151.964 | 64,Gd,Gadolinium,157.25
65,Tb,Terbium,158.92535 | 66,Dy,Dysprosium,162.500 | 67,Ho,Holmium,164.93033 | 68,Er,Erbium,167.26
69,Tm,Thulium,168.93422 | 70,Yb,Ytterbium,173.05 | 71,Lu,Lutetium,174.9667 | 72,Hf,Hafnium,178.49
73,Ta,Tantalum,180.9479 | 74,W,Tungsten,183.84 | 75,Re,Rhenium,186.207 | 76,Os,Osmium,190.2
77,Ir,Iridium,192.22 | 78,Pt,Platinum,195.08 | 79,Au,Gold,196.96657 | 80,Hg,Mercury,200.59
81,Tl,Thallium,204.383 | 82,Pb,Lead,207 | 83,Bi,Bismuth,208.98040 | 84,Po,Polonium,208.98243
85,At,Astatine,209.98715 | 86,Rn,Radon,222.01758 | 87,Fr,Francium,223.01973 | 88,Ra,Radium,226.02541
89,Ac,Actinium,227.02775 | 90,Th,Thorium,232.038 | 91,Pa,Protactinium,231.03588 | 92,U,Uranium,238.0289
93,Np,Neptunium,237.048172 | 94,Pu,Plutonium,244.06420 | 95,Am,Americium,243.061380
96,Cm,Curium,247.07035 | 97,Bk,Berkelium,247.07031 | 98,Cf,Californium,251.07959
99,Es,Einsteinium,252.0830 | 100,Fm,Fermium,257.09511 | 101,Md,Mendelevium,258.09843
102,No,Nobelium,259.10100 | 103,Lr,Lawrencium,266.120 | 104,Rf,Rutherfordium,267.122
105,Db,Dubnium,268.126 | 106,Sg,Seaborgium,269.128 | 107,Bh,Bohrium,270.133 | 108,Hs,Hassium,269.1336
109,Mt,Meitnerium,277.154 | 110,Ds,Darmstadtium,282.166 | 111,Rg,Roentgenium,282.169
112,Cn,Copernicium,286.179 | 113,Nh,Nihonium,286.182 | 114,Fl,Flerovium,290.192
115,Mc,Moscovium,290.196 | 116,Lv,Livermorium,293.205 | 117,Ts,Tennessine,294.211
118,Og,Oganesson,295.216
"""


NIST = """
1 H [1.00784,1.00811] | 2 He 4.002602(2) | 3 Li [6.938,6.997] | 4 Be 9.0121831(5)
5 B [10.806,10.821] | 6 C [12.0096,12.0116] | 7 N [14.00643,14.00728] | 8 O [15.99903,15.99977]
9 F 18.998403163(6) | 10 Ne 20.1797(6) | 11 Na 22.98976928(2) | 12 Mg [24.304,24.307]
13 Al 26.9815385(7) | 14 Si [28.084,28.086] | 15 P 30.973761998(5) | 16 S [32.059,32.076]
17 Cl [35.446,35.457] | 18 Ar 39.948(1) | 19 K 39.0983(1) | 20 Ca 40.078(4)
21 Sc 44.955908(5) | 22 Ti 47.867(1) | 23 V 50.9415(1) | 24 Cr 51.9961(6)
25 Mn 54.938044(3) | 26 Fe 55.845(2) | 27 Co 58.933194(4) | 28 Ni 58.6934(4)
29 Cu 63.546(3) | 30 Zn 65.38(2) | 31 Ga 69.723(1) | 32 Ge 72.630(8)
33 As 74.921595(6) | 34 Se 78.971(8) | 35 Br [79.901,79.907] | 36 Kr 83.798(2)
37 Rb 85.4678(3) | 38 Sr 87.62(1) | 39 Y 88.90584(2) | 40 Zr 91.224(2)
41 Nb 92.90637(2) | 42 Mo 95.95(1) | 43 Tc [98] | 44 Ru 101.07(2)
45 Rh 102.90550(2) | 46 Pd 106.42(1) | 47 Ag 107.8682(2) | 48 Cd 112.414(4)
49 In 114.818(1) | 50 Sn 118.710(7) | 51 Sb 121.760(1) | 52 Te 127.60(3)
53 I 126.90447(3) | 54 Xe 131.293(6) | 55 Cs 132.90545196(6) | 56 Ba 137.327(7)
57 La 138.90547(7) | 58 Ce 140.116(1) | 59 Pr 140.90766(2) | 60 Nd 144.242(3)
61 Pm [145] | 62 Sm 150.36(2) | 63 Eu 151.964(1) | 64 Gd 157.25(3)
65 Tb 158.92535(2) | 66 Dy 162.500(1)
"""


def _rows(block: str) -> list[list[str]]:
    return [bit.strip() for line in block.strip().splitlines() for bit in line.split("|") if bit.strip()]


def _decimals(printed: str) -> int:
    return len(printed.split(".")[1]) if "." in printed else 0


CIAAW_ROWS = [r.split() for r in _rows(CIAAW)]
PUBCHEM_ROWS = [r.split(",") for r in _rows(PUBCHEM)]


class TheSources(unittest.TestCase):
    def test_both_were_transcribed_whole(self):
        self.assertEqual(len(CIAAW_ROWS), 118)
        self.assertEqual(len(PUBCHEM_ROWS), 118)
        self.assertEqual([int(r[0]) for r in CIAAW_ROWS], list(range(1, 119)))
        self.assertEqual([int(r[0]) for r in PUBCHEM_ROWS], list(range(1, 119)))
        self.assertEqual([r[1] for r in CIAAW_ROWS], [r[1] for r in PUBCHEM_ROWS], "symbols")

    def test_they_agree_on_every_element_that_has_a_standard_weight(self):
        """Each at the coarser of the two precisions: CIAAW prints five significant figures, PubChem
        prints what it has. One unit in the last place is allowed."""
        checked = 0
        for ci, pu in zip(CIAAW_ROWS, PUBCHEM_ROWS):
            if ci[2] == "NONE":
                continue
            checked += 1
            places = min(_decimals(ci[2]), _decimals(pu[3]))
            self.assertAlmostEqual(round(float(ci[2]), places), round(float(pu[3]), places),
                                   delta=10 ** -places + 1e-9, msg=f"{ci[1]} ({ci[0]})")
        self.assertEqual(checked, 84)


class AThirdTable(unittest.TestCase):
    """NIST's "Atomic Weights and Isotopic Compositions", read for elements 1 to 66 -- which is every
    element a bench here weighs, and more. It is the unabridged table, so it gives intervals ("[15.99903,
    15.99977]" for oxygen) and uncertainties ("55.845(2)"); CIAAW's abridged value has to sit inside,
    allowing for its own rounding. Beyond element 66 there is no third source, and the audit of
    2026-12-17 was right to say so: those rest on CIAAW and PubChem alone."""

    @staticmethod
    def _abridgement(value: float) -> float:
        printed = str(value)
        return 0.5 * 10 ** -len(printed.split(".")[1]) if "." in printed else 0.5

    def test_every_one_of_them_agrees(self):
        ours = {e.number: e for e in elements.ELEMENTS}
        checked = 0
        for row in _rows(NIST):
            number, symbol, printed = row.split()
            element = ours[int(number)]
            self.assertEqual(element.symbol, symbol, number)
            if printed.startswith("[") and "," not in printed:      # a mass number: no standard weight
                self.assertFalse(element.stable, symbol)
                continue
            checked += 1
            slack = self._abridgement(element.weight) + 1e-12
            if printed.startswith("["):
                low, high = (float(x) for x in printed.strip("[]").split(","))
                self.assertTrue(low - slack <= element.weight <= high + slack,
                                f"{symbol}: {element.weight} is outside NIST's {printed}")
            else:
                base, uncertainty = re.match(r"([\d.]+)\((\d+)\)", printed).groups()
                places = len(base.split(".")[1]) if "." in base else 0
                self.assertAlmostEqual(float(base), element.weight,
                                       delta=float(uncertainty) * 10 ** -places + slack, msg=symbol)
        self.assertEqual(checked, 64)


class TheTable(unittest.TestCase):
    def test_it_is_ciaaw_to_the_digit(self):
        self.assertEqual(len(elements.ELEMENTS), 118)
        for ci, element in zip(CIAAW_ROWS, elements.ELEMENTS):
            number, symbol, printed = int(ci[0]), ci[1], ci[2]
            self.assertEqual((element.number, element.symbol), (number, symbol))
            if printed == "NONE":
                self.assertFalse(element.stable, f"{symbol} has no standard atomic weight")
            else:
                self.assertTrue(element.stable, symbol)
                self.assertEqual(element.weight, float(printed), f"{symbol} ({number})")

    def test_the_ones_without_a_standard_weight_are_pubchems_isotope(self):
        unstable = 0
        for pu, element in zip(PUBCHEM_ROWS, elements.ELEMENTS):
            if element.stable:
                continue
            unstable += 1
            self.assertEqual(element.weight, float(pu[3]), element.symbol)
        self.assertEqual(unstable, 34)

    def test_names_are_pubchems_and_the_other_spellings_are_known(self):
        for pu, element in zip(PUBCHEM_ROWS, elements.ELEMENTS):
            self.assertEqual(element.name, pu[2].lower(), element.symbol)
        for spelling, symbol in (("aluminium", "Al"), ("aluminum", "Al"), ("cesium", "Cs"),
                                 ("caesium", "Cs"), ("sulphur", "S"), ("sulfur", "S")):
            self.assertEqual(elements.BY_NAME[spelling].symbol, symbol, spelling)

    def test_nothing_is_doubled_or_missing(self):
        self.assertEqual(len({e.symbol for e in elements.ELEMENTS}), 118)
        self.assertEqual(len({e.name for e in elements.ELEMENTS}), 118)
        self.assertEqual([e.number for e in elements.ELEMENTS], list(range(1, 119)))


class Weighing(unittest.TestCase):
    def test_formulas_off_a_bottle(self):
        for formula, mass in (("H2O", 18.015), ("NaCl", 58.44), ("MgSO4.7H2O", 246.47),
                              ("CuSO4·5H2O", 249.69), ("Ca(NO3)2.4H2O", 236.15), ("C6H12O6", 180.16),
                              ("C12H22O11", 342.30), ("(NH4)2SO4", 132.14), ("K2HPO4.3H2O", 228.22)):
            with self.subTest(formula):
                self.assertAlmostEqual(weigh(formula).mass, mass, delta=0.05)

    def test_the_atoms_are_counted_not_just_the_mass(self):
        self.assertEqual(weigh("MgSO4.7H2O").counts, {"Mg": 1, "S": 1, "O": 11, "H": 14})
        self.assertEqual(weigh("Ca(NO3)2").counts, {"Ca": 1, "N": 2, "O": 6})

    def test_what_is_not_a_formula(self):
        for bad in ("", "123", "Xx2O", "Ca(NO3", "H2O)", "hello", "7"):
            with self.subTest(bad):
                self.assertRaises(FormulaError, weigh, bad)

    def test_an_element_with_no_standard_weight_is_refused(self):
        """Technetium pertechnetate would otherwise be weighed off a mass number."""
        for bad in ("Tc2O7", "PuO2", "NaTcO4"):
            with self.subTest(bad):
                self.assertRaisesRegex(FormulaError, "no standard atomic weight", weigh, bad)

    def test_looks_like_formula_is_not_fooled(self):
        for yes in ("NaCl", "MgSO4.7H2O", "Ca(NO3)2", "C6H12O6"):
            self.assertTrue(elements.looks_like_formula(yes), yes)
        for no in ("", "hello there", "the gel", "0.818 grams", "."):
            self.assertFalse(elements.looks_like_formula(no), no)


# Reagent -> the formula on the bottle. Weighed from the table above and checked against the formula
# weight molar_masses.py carries, which came from the suppliers: two different roads to the same number.
BOTTLES = {
    ("sodium chloride", ""): "NaCl", ("potassium chloride", ""): "KCl",
    ("magnesium chloride", "hexahydrate"): "MgCl2.6H2O", ("magnesium chloride", "anhydrous"): "MgCl2",
    ("magnesium sulfate", "heptahydrate"): "MgSO4.7H2O", ("magnesium sulfate", "anhydrous"): "MgSO4",
    ("calcium chloride", "dihydrate"): "CaCl2.2H2O", ("calcium chloride", "anhydrous"): "CaCl2",
    ("sodium hydroxide", ""): "NaOH", ("potassium hydroxide", ""): "KOH",
    ("Tris", "base"): "C4H11NO3", ("Tris", "hydrochloride"): "C4H11NO3.HCl",
    ("Bis-Tris", ""): "C8H19NO5", ("Bis-Tris propane", ""): "C11H26N2O6",
    ("EDTA", "free acid"): "C10H16N2O8", ("EDTA", "disodium dihydrate"): "C10H14N2Na2O8.2H2O",
    ("glucose", "anhydrous"): "C6H12O6", ("glucose", "monohydrate"): "C6H12O6.H2O",
    ("sucrose", ""): "C12H22O11", ("glycerol", ""): "C3H8O3", ("glycine", ""): "C2H5NO2",
    ("HEPES", "free acid"): "C8H18N2O4S", ("HEPES", "sodium salt"): "C8H17N2NaO4S",
    ("MOPS", ""): "C7H15NO4S", ("MES", "monohydrate"): "C6H13NO4S.H2O", ("MES", "anhydrous"): "C6H13NO4S",
    ("PIPES", ""): "C8H18N2O6S2", ("IPTG", ""): "C9H18O5S", ("DTT", ""): "C4H10O2S2",
    ("SDS", ""): "C12H25NaO4S", ("imidazole", ""): "C3H4N2", ("acetosyringone", ""): "C10H12O4",
    ("urea", ""): "CH4N2O", ("sodium acetate", "trihydrate"): "C2H3NaO2.3H2O",
    ("sodium acetate", "anhydrous"): "C2H3NaO2", ("potassium acetate", ""): "C2H3KO2",
    ("ammonium sulfate", ""): "(NH4)2SO4", ("sodium bicarbonate", ""): "NaHCO3",
    ("lithium chloride", ""): "LiCl", ("guanidine hydrochloride", ""): "CH5N3.HCl",
    ("PMSF", ""): "C7H7FO2S", ("sodium phosphate monobasic", "monohydrate"): "NaH2PO4.H2O",
    ("sodium phosphate monobasic", "anhydrous"): "NaH2PO4",
    ("sodium phosphate dibasic", "anhydrous"): "Na2HPO4",
    ("sodium phosphate dibasic", "heptahydrate"): "Na2HPO4.7H2O",
    ("potassium phosphate monobasic", ""): "KH2PO4",
    ("potassium phosphate dibasic", "anhydrous"): "K2HPO4",
    ("potassium phosphate dibasic", "trihydrate"): "K2HPO4.3H2O",
    ("trisodium citrate", "dihydrate"): "C6H5Na3O7.2H2O", ("L-glutamine", ""): "C5H10N2O3",
    ("zinc chloride", ""): "ZnCl2", ("copper sulfate", "pentahydrate"): "CuSO4.5H2O",
    ("copper sulfate", "anhydrous"): "CuSO4", ("sodium azide", ""): "NaN3",
    ("mannitol", ""): "C6H14O6", ("sorbitol", ""): "C6H14O6", ("myo-inositol", ""): "C6H12O6",
    ("fructose", ""): "C6H12O6", ("galactose", ""): "C6H12O6", ("xylose", ""): "C5H10O5",
    ("maltose", "monohydrate"): "C12H22O11.H2O", ("maltose", "anhydrous"): "C12H22O11",
    ("trehalose", "dihydrate"): "C12H22O11.2H2O", ("trehalose", "anhydrous"): "C12H22O11",
    ("betaine", "anhydrous"): "C5H11NO2", ("betaine", "monohydrate"): "C5H11NO2.H2O",
    ("betaine", "hydrochloride"): "C5H11NO2.HCl", ("proline", ""): "C5H9NO2",
    ("spermidine", "free base"): "C7H19N3", ("spermidine", "trihydrochloride"): "C7H19N3.3HCl",
    ("potassium nitrate", ""): "KNO3", ("ammonium nitrate", ""): "NH4NO3",
    ("ammonium chloride", ""): "NH4Cl", ("calcium nitrate", "tetrahydrate"): "Ca(NO3)2.4H2O",
    ("calcium nitrate", "anhydrous"): "Ca(NO3)2", ("potassium sulfate", ""): "K2SO4",
    ("silver nitrate", ""): "AgNO3", ("boric acid", ""): "H3BO3", ("ascorbic acid", ""): "C6H8O6",
    ("citric acid", "monohydrate"): "C6H8O7.H2O", ("citric acid", "anhydrous"): "C6H8O7",
    ("ampicillin", "sodium salt"): "C16H18N3NaO4S", ("ampicillin", "trihydrate"): "C16H19N3O4S.3H2O",
    ("carbenicillin", "disodium salt"): "C17H16N2Na2O6S", ("chloramphenicol", ""): "C11H12Cl2N2O5",
    ("cycloheximide", ""): "C15H23NO4", ("X-gal", ""): "C14H15BrClNO6", ("arabinose", ""): "C5H10O5",
    ("hygromycin B", ""): "C20H37N3O13", ("rifampicin", ""): "C43H58N4O12",
    ("tetracycline", "hydrochloride"): "C22H24N2O8.HCl", ("meropenem", "anhydrous"): "C17H25N3O5S",
    ("meropenem", "trihydrate"): "C17H25N3O5S.3H2O", ("kanamycin", "sulfate"): "C18H36N4O11.H2SO4",
    ("spectinomycin", "dihydrochloride pentahydrate"): "C14H24N2O7.2HCl.5H2O",
    # The growth regulators (2026-12-25). The three with chlorine in them are the bottle's figure, which uses a
    # less rounded atomic weight for chlorine than CIAAW's abridged table: 0.01 apart, well inside the delta here.
    ("2,4-D", ""): "C8H6Cl2O3", ("dicamba", ""): "C8H6Cl2O3", ("picloram", ""): "C6H3Cl3N2O2",
    ("NAA", ""): "C12H10O2", ("IAA", ""): "C10H9NO2", ("IBA", ""): "C12H13NO2",
    ("BAP", ""): "C12H11N5", ("kinetin", ""): "C10H9N5O", ("thidiazuron", ""): "C9H8N4OS",
    ("zeatin", ""): "C10H13N5O", ("zeatin riboside", ""): "C15H21N5O5", ("2iP", ""): "C10H13N5",
    ("gibberellic acid", ""): "C19H22O6", ("abscisic acid", ""): "C15H20O4",
    ("putrescine", "free base"): "C4H12N2", ("putrescine", "dihydrochloride"): "C4H12N2.2HCl",
    ("cefotaxime", "sodium salt"): "C16H16N5NaO7S2", ("glufosinate", "ammonium salt"): "C5H15N2O4P",
}


class TheBottles(unittest.TestCase):
    def test_every_reagent_weighs_what_the_bottle_says(self):
        checked = 0
        for entry in molar_masses._TABLE:
            for form, printed in entry.forms.items():
                formula = BOTTLES.get((entry.name, form))
                self.assertIsNotNone(formula, f"no formula here for {entry.name} {form}".strip())
                checked += 1
                self.assertAlmostEqual(weigh(formula).mass, printed, delta=0.06,
                                       msg=f"{entry.name} {form} ({formula})".replace("  ", " "))
        self.assertGreaterEqual(checked, 95)

    def test_a_wrong_atomic_weight_would_be_caught_here(self):
        """The point of the check above: break one element and the reagents stop matching."""
        carbon = elements.BY_SYMBOL["C"]
        try:
            elements.BY_SYMBOL["C"] = carbon._replace(weight=12.11)
            self.assertRaises(AssertionError, self.test_every_reagent_weighs_what_the_bottle_says)
        finally:
            elements.BY_SYMBOL["C"] = carbon


class Asked(unittest.TestCase):
    def says(self, text, *wanted):
        said = elements.answer(text)
        self.assertIsNotNone(said, text)
        for want in wanted:
            self.assertIn(want, said, text)
        return said

    def test_an_element(self):
        self.assertEqual(elements.answer("What's the atomic weight of magnesium?"),
                         "Magnesium is 24.305 grams per mole.")
        self.assertEqual(elements.answer("What is the atomic mass of Fe?"), "Iron is 55.845 grams per mole.")
        self.assertEqual(elements.answer("What's the atomic number of carbon?"), "Carbon is element number 6.")
        self.assertEqual(elements.answer("What's the atomic weight of sulphur?"), "Sulfur is 32.06 grams per mole.")

    def test_one_with_no_standard_weight_says_so(self):
        self.assertEqual(elements.answer("What's the atomic weight of plutonium?"),
                         elements.NO_STANDARD_WEIGHT.format(name="Plutonium"))

    def test_a_formula_including_its_water(self):
        for said, want in (("What's the molecular weight of Ca(NO3)2.4H2O?", "236.15"),
                           ("What's the molar mass of MgSO4.7H2O?", "246.47"),
                           ("What's the molar mass of C6H14O6?", "182.17"),
                           ("What's the molar mass of (NH4)2SO4?", "132.13")):
            with self.subTest(said):
                self.says(said, want)

    def test_however_the_question_is_worded(self):
        """"What IS the molar mass of..." answered nothing: the first "is" in the sentence was taken for
        the thing being asked about, and the formula after "of" was never looked at."""
        for said in ("What is the molar mass of C6H12O6?", "What's the molar mass of C6H12O6?",
                     "Puck, what is the molecular weight of C6H12O6", "What is the molar mass for C6H12O6?",
                     "Tell me the molar mass of C6H12O6."):
            with self.subTest(said):
                self.says(said, "180.16 grams per mole")
        for said in ("What is the atomic weight of iron?", "What is the atomic mass of Fe"):
            with self.subTest(said):
                self.assertEqual(elements.answer(said), "Iron is 55.845 grams per mole.")

    def test_other_questions_are_left_alone(self):
        for said in ("What's the molar mass of mannitol?",   # molar_masses has the bottle, and answers first
                     "How much mannitol for half a liter?", "What's the weather like?",
                     "What's the atomic weight of unobtainium?", "Set a timer for five minutes.",
                     "How much of NaCl do I need for the gel?", "Is it cold outside?",
                     "What is the best protocol for tomato transformation?",
                     "How much ethanol if the 1 milliliter mark reads 0.818 grams?"):
            with self.subTest(said):
                self.assertIsNone(elements.answer(said))

    def test_the_reagent_table_still_answers_first(self):
        """"The molar mass of MgSO4" should name the hydrate on the bottle, not a bare formula weight."""
        self.assertIn("heptahydrate", molar_masses.describe("What's the molar mass of MgSO4?"))


class WhatTheAuditFound(unittest.TestCase):
    """Every one of these was given a confident molar mass on 2026-12-17."""

    def test_an_abbreviation_is_not_a_compound(self):
        """PBS weighed 73.84 grams per mole, SOC 60.07. A thousand dictionary words parse as formulas."""
        for said in ("What's the molecular weight of PBS?", "What's the molar mass of SOC?",
                     "What's the molar mass of SOB?", "What's the molar mass of BHI?",
                     "What's the molecular weight of FBS?", "What's the molar mass of PFU?"):
            with self.subTest(said):
                self.assertIsNone(elements.answer(said))
        self.assertFalse(elements.looks_like_formula("PBS"))
        self.assertTrue(elements.looks_like_formula("NaCl"), "a real formula is capital then small")

    def test_how_much_is_not_a_molar_mass_question(self):
        """"How much ethanol for 100 mL of H2O?" was answered "H2O is 18.02 grams per mole", and it is a
        dilution question that the calculator after this one has to see."""
        for said in ("How much for PBS?", "How much ethanol for 100 mL of H2O?",
                     "How much KCl is needed for NaCl?"):
            with self.subTest(said):
                self.assertIsNone(elements.answer(said))

    def test_a_word_that_happens_to_be_a_symbol(self):
        """"as", "in", "be" and "no" are words before they are arsenic, indium, beryllium and nobelium."""
        for said in ("What's the atomic weight of as much as you can tell me?",
                     "What's the atomic weight of in case I need it?",
                     "What's the atomic weight of be careful with it?",
                     "What's the atomic weight of no more than that?"):
            with self.subTest(said):
                self.assertIsNone(elements.answer(said))

    def test_but_a_symbol_written_as_one_still_answers(self):
        self.assertEqual(elements.answer("What's the atomic weight of C?"), "Carbon is 12.011 grams per mole.")
        self.assertEqual(elements.answer("What's the atomic weight of the iron?"), "Iron is 55.845 grams per mole.")

    def test_an_isotope_is_not_a_multiplier(self):
        """15NH4Cl is nitrogen-15 ammonium chloride, a real bottle. It weighed 802 instead of 53.5."""
        for bad in ("15NH4Cl", "13CH4"):
            with self.subTest(bad):
                self.assertRaises(FormulaError, weigh, bad)
        self.assertIsNone(elements.answer("What's the molar mass of 15NH4Cl?"))
        self.assertAlmostEqual(weigh("MgSO4.7H2O").mass, 246.47, delta=0.01, msg="after a dot it still is one")

    def test_a_charge_that_lost_its_sign(self):
        """"SO4 2-" heard without the minus made sulfate weigh 704 instead of 96."""
        self.assertRaises(FormulaError, weigh, "SO4 2")
        self.assertIsNone(elements.answer("What's the molar mass of SO4 2?"))

    def test_lost_brackets_and_dots_are_asked_about_with_the_weight_they_would_make(self):
        """2026-12-22: nobody says them. CaOH2 weighed 58.09, with one oxygen, and CuSO45H2O had 46."""
        for lost, whole, has, mass in (
                ("CaOH2", "Ca(OH)2", "two OH groups", "74.09"), ("MgOH2", "Mg(OH)2", "two OH groups", "58.32"),
                ("CaNO32", "Ca(NO3)2", "two NO3 groups", "164.09"),
                ("Ca3PO42", "Ca3(PO4)2", "two PO4 groups", "310.17"),
                ("NH42SO4", "(NH4)2SO4", "two NH4 groups", "132.13"),
                ("Al2SO43", "Al2(SO4)3", "three SO4 groups", "342.13"),
                ("CaH2PO42", "Ca(H2PO4)2", "two H2PO4 groups", "234.05"),
                ("ZnCH3COO2", "Zn(CH3COO)2", "two CH3COO groups", "183.47"),
                ("K3FeCN6", "K3Fe(CN)6", "six CN groups", "329.25"),
                ("CuSO45H2O", "CuSO4.5H2O", "five water", "249.68"),
                ("CuSO4 5H2O", "CuSO4.5H2O", "five water", "249.68"),
                ("MgCl26H2O", "MgCl2.6H2O", "six water", "203.30"),
                ("Na2SO410H2O", "Na2SO4.10H2O", "ten water", "322.19"),
                ("C12H22O112H2O", "C12H22O11.2H2O", "two water", "378.33"),
                ("NaH2PO42H2O", "NaH2PO4.2H2O", "two water", "156.01"),
                ("NaCH3COO3H2O", "NaCH3COO.3H2O", "three water", "136.08"),
                ("CaNO324H2O", "Ca(NO3)2.4H2O", "two NO3 groups and four water", "236.15"),
                ("NH42FeSO426H2O", "(NH4)2Fe(SO4)2.6H2O", "two NH4 groups, two SO4 groups and six water", "392.12")):
            with self.subTest(lost):
                self.assertEqual(elements.answer(f"What's the molar mass of {lost}?"),
                                 f"Is that {whole}, with {has}? Then it's {mass} grams per mole.")

    def test_but_a_formula_that_lost_nothing_is_weighed_as_it_stands(self):
        """With one water the dot changes nothing, and neither a sugar's nor a drug's oxygens are anything's group."""
        for formula in {*BOTTLES.values(), "C6H12O6", "CH2O2", "C17H19NO3", "NH4NO3", "K2Cr2O7", "Ca(OH)2",
                        "KAl(SO4)2.12H2O", "NaH2PO4H2O", "C12H22O11H2O", "C6H8O7H2O", "C2H5OH", "CO2", "H2O2", "OH2"}:
            if elements.looks_like_formula(formula):
                with self.subTest(formula):
                    said = elements.answer(f"What's the molar mass of {formula}?")
                    self.assertTrue(said.startswith(formula), said)
                    self.assertIn(f" is {weigh(formula).mass:.2f} grams per mole.", said)

    def test_a_number_that_is_neither_is_not_weighed(self):
        """A charge with its sign lost, or a hydrate cut off before its water: not 42 oxygen, or 47."""
        for formula in ("SO42", "PO43", "HPO42", "CO32", "CuSO45", "MgSO47"):
            with self.subTest(formula):
                self.assertIsNone(elements.answer(f"What's the molar mass of {formula}?"))

    def test_none_of_something_is_not_a_formula(self):
        for bad in ("C0", "C0H4", "Ca(NO3)0"):
            with self.subTest(bad):
                self.assertRaises(FormulaError, weigh, bad)

    def test_a_formula_cut_off_by_the_length_limit_is_dropped(self):
        """A formula cut at 40 characters was read out as a number of its own."""
        self.assertIsNone(elements.answer(
            "What's the molar mass of Cu(NO3)2.3H2O.Cu(NO3)2.3H2O.Cu(NO3)2.3H2O?"))

    def test_it_says_back_what_it_read(self):
        """H2O with the O typed as a zero weighs 20.16 and is twenty hydrogen: said aloud, that is caught."""
        self.assertIn("two hydrogen and one oxygen", elements.answer("What's the molar mass of H2O?"))
        said = elements.answer("What's the molar mass of H20?")
        self.assertIsNotNone(said)
        self.assertIn("20 hydrogen", said)
        self.assertNotIn("oxygen", said)
