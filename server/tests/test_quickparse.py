import unittest
import quick

from puck_server.quickparse import parse_dilution, parse_ligation, parse_mass, words_to_digits


class Numbers(unittest.TestCase):
    def test_words(self):
        self.assertEqual(words_to_digits("two hundred nanomolar"), "200 nanomolar")
        self.assertEqual(words_to_digits("fifty eight degrees"), "58 degrees")
        self.assertEqual(words_to_digits("one point five molar"), "1.5 molar")
        self.assertEqual(words_to_digits("twenty four well plate"), "24 well plate")
        self.assertEqual(words_to_digits("a 10 micromolar stock"), "a 10 micromolar stock")
        self.assertEqual(words_to_digits("three thousand base pairs"), "3000 base pairs")


class Dilution(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(parse_dilution(text), expected, text)

    def test_parakeet_and_whisper_styles(self):
        want = {"stock": 10.0, "stock_unit": "uM", "final": 200.0, "final_unit": "nM",
                "volume": 50.0, "volume_unit": "uL"}
        self.check("How many microliters of a 10-micromolar primer stock do I need for 50 microliters at 200 nanomolar?", want)
        self.check("How many microliters of a ten micromolar primer stock do I need for fifty microliters at two hundred nanomolar?", want)
        self.check("I need 50 µL at 200 nM from a 10 µM stock", want)

    def test_fold_buffers(self):
        self.check("How do I make 2 liters of 1X TAE from 10X?",
                   {"stock": 10.0, "stock_unit": "X", "final": 1.0, "final_unit": "X", "volume": 2.0, "volume_unit": "L"})
        self.check("How do I make two liters of one X TAE from ten X?",
                   {"stock": 10.0, "stock_unit": "X", "final": 1.0, "final_unit": "X", "volume": 2.0, "volume_unit": "L"})

    def test_ambiguous_returns_none(self):
        self.assertIsNone(parse_dilution("I have 100 microliters of 10 micromolar, how much for 50 microliters at 1 micromolar?"))
        self.assertIsNone(parse_dilution("Dilute 10 micromolar into 50 microliters"))  # one concentration
        self.assertIsNone(parse_dilution("10 micromolar to 5 milligrams per milliliter in 1 milliliter"))  # mixed units


class Mass(unittest.TestCase):
    def test_nacl(self):
        self.assertEqual(parse_mass("How much NaCl do I weigh for 500 milliliters of 1 molar? The molecular weight is 58.44."),
                         {"molecular_weight": 58.44, "concentration": 1.0, "concentration_unit": "M",
                          "volume": 500.0, "volume_unit": "mL"})

    def test_needs_molecular_weight(self):
        self.assertIsNone(parse_mass("How much unobtainium for 500 milliliters of 1 molar?"))
        # one common form: from the table, and the answer says which molar mass it used
        self.assertEqual(parse_mass("How much NaCl for 500 milliliters of 1 molar?")["molecular_weight"], 58.44)


class Ligation(unittest.TestCase):
    def test_standard(self):
        self.assertEqual(parse_ligation("I have 50 nanograms of a 3000 base pair vector and a 1000 base pair insert. How much insert for a 3 to 1 ligation?"),
                         {"vector_ng": 50.0, "vector_bp": 3000.0, "insert_bp": 1000.0, "ratio": 3.0})

    def test_kilobases_and_default_ratio(self):
        self.assertEqual(parse_ligation("50 ng of a 5 kb vector, 1.2 kb insert, how much insert?"),
                         {"vector_ng": 50.0, "vector_bp": 5000.0, "insert_bp": 1200.0, "ratio": 3.0})


class HowManyAndWhatEachIs(unittest.TestCase):
    """"Three six-well plates" are a 3 and a 6. Read as one number they were none, and a right sum of them counted as made
    of nothing they had said (2026-12-31)."""

    def test_each_is_a_number_of_its_own(self):
        for text, numbers in (("three six-well plates", {3, 6}), ("2 ml in every well of three six-well plates", {2, 3, 6}),
                              ("two ninety-six well plates", {2, 96}), ("four ten-minute spins", {4, 10}), ("two one-liter bottles", {2, 1})):
            self.assertEqual(quickparse.numbers_in(text), numbers, text)

    def test_half_a_percent(self):
        """"Bleach is 5% and I need 200 mls of half a percent" was no dilution, and the model said 1 milliliter."""
        for text, percent in (("half a percent", 0.5), ("half percent", 0.5), ("half of one percent", 0.5), ("a quarter of a percent", 0.25),
                              ("a tenth of a percent", 0.1), ("three and a half percent", 3.5), ("two and a half percent", 2.5), ("half of 5% bleach", 5.0)):
            self.assertEqual({v for v, _ in quickparse.lab_quantities(text)}, {percent}, text)
        self.assertEqual(quickparse.parse_dilution("bleach is 5% and i need 200 mls of half a percent for surface sterilising. how much bleach"),
                         {"stock": 5.0, "stock_unit": "%", "final": 0.5, "final_unit": "%", "volume": 200.0, "volume_unit": "mL"})

    def test_mils(self):
        """"Two and a half mils" was 2, and half a mil nothing (2027-01-01)."""
        for said, ml in (("two and a half mils", 2.5), ("half a mil", 0.5), ("a mil and a half", 1.5), ("a quarter mil", 0.25), ("one and a half mls", 1.5), ("a mil", 1.0), ("2 mils", 2.0)):
            self.assertEqual(quickparse.lab_quantities(f"add {said} of LB"), {(ml, "mL")}, said)
        for said in ("half liter", "a half liter", "half a liter", "half of a liter", "one half liter"):
            self.assertEqual(quickparse.lab_quantities(f"add {said} of LB"), {(0.5, "L")}, said)
        self.assertEqual(quickparse.lab_quantities("one and a half liters, two and a half liter"), {(1.5, "L"), (2.5, "L")})
        self.assertEqual(quickparse.detect("How much agar for two and a half mils at 0.8 percent?")[1]["volume"], 2.5)
        self.assertEqual(quickparse.lab_quantities("seed half a mil cells per well"), set())   # (a million)

    def test_as_it_is_said_at_a_bench(self):
        """"50 milligrams per mil" was fifty milligrams, so the calculators left every such question to the model (2027-01-01)."""
        for said, amounts in (("50 milligrams per mil", {(50, "mg/mL")}), ("fifty migs per mil", {(50, "mg/mL")}), ("10 milligrams a mil", {(10, "mg/mL")}),
                              ("half a milligram per mil", {(0.5, "mg/mL")}), ("300 nanograms per mike", {(300, "ng/uL")}), ("5 mikes of enzyme", {(5, "uL")}),
                              ("50 milligrams a liter", {(50, "mg/L")}), ("10 mgs of it", {(10, "mg")}), ("2 mils of 10 milligrams per mil", {(2, "mL"), (10, "mg/mL")}),
                              ("2 mil cells per well", set()), ("ask Mike for 2 tubes", set()), ("the watch has 2 mics", set()), ("a mil spec connector", set())):
            self.assertEqual(quickparse.lab_quantities(said), amounts, said)
        for said in ("i have a 50 milligram per mil stock and need 50 micrograms per mil in 200 mils how much do i add",
                     "i have a 50 milligram a mil stock and need 50 micrograms per mil in 200 mils how much do i add"):
            self.assertEqual(quickparse.detect(said), ("dilution", D(50, "mg/mL", 50, "ug/mL", 200, "mL")), said)

    def test_so_many_and_a_half(self):
        """"Two and a half ml" was 2, an eight and a half centimeter rotor 8, a two and a quarter percent gel 2; and, for a day, "twenty-two and a half milligrams" 20 and 2.5 (2027-01-01)."""
        for said, want in (("two and a half ml", "2.5 ml"), ("2 and a half ml", "2.5 ml"), ("an eight and a half centimeter rotor", "an 8.5 centimeter rotor"), ("a two and a quarter percent gel", "a 2.25 percent gel"),
                           ("twenty-two and a half milligrams", "22.5 milligrams"), ("Four hundred twelve and a half milliliters", "412.5 milliliters"), ("three hundred and sixty-two and three quarters mikes", "362.75 microliters"),
                           ("one hundred and three quarters liters", "100.75 liters"), ("two and a half million cells", "2.5 million cells"), ("half a million cells", "0.5 million cells"), ("one and a half thousand plants", "1500 plants"),
                           ("a five and a half kb plasmid", "a 5.5 kb plasmid"), ("between one and a half and two grams", "between 1.5 and 2 grams"), ("three quarters of a percent", "0.75 percent"), ("a mike and a half", "1.5 microliter"),
                           ("two-and-a-half-fold", "2.5-fold"), ("ph seven and a half", "ph 7.5"), ("two and a half volumes of ethanol", "2.5 volumes of ethanol")):
            self.assertEqual(quickparse.normalize(said), want)
        for said in ("2 and a half hours", "at 2 and a half past 3", "2 plates and a half liter of agar", "two fifty and a half", "1.5 and a half"):   # (lengths of time are read elsewhere; and what is no number stays none)
            self.assertEqual(quickparse.normalize(said), said)

    def test_a_part_of_one_gram(self):
        """"Quarter of a gram of agarose in 50 mils": its half a percent wasn't said (2027-01-01)."""
        for said, grams in (("half a gram", 0.5), ("half of a gram", 0.5), ("half gram", 0.5), ("quarter of a gram", 0.25), ("a quarter gram", 0.25), ("three quarters of a gram", 0.75),
                            ("a tenth of a gram", 0.1), ("a gram and a half", 1.5), ("one and a quarter grams", 1.25), ("two and a half grams", 2.5)):
            self.assertEqual(quickparse.lab_quantities(f"add {said} of agarose"), {(grams, "g")}, said)
            self.assertIn(grams, quickparse.numbers_in(f"add {said} of agarose"), said)
        for said, amounts in (("the third gram of it", set()), ("a gram and a half liter of water", set()), ("half of the 50 grams", {(50, "g")})):
            self.assertEqual(quickparse.lab_quantities(said), amounts, said)

    def test_what_it_is_an_amount_of_has_none_of_its_own(self):
        """"2 micrograms of plasmid at 250 nanograms per microliter" was 2 micrograms per microliter, and a right "eight microliters" wasn't
        said (2027-01-01; the real model had it right)."""
        for said, amounts in (("2 micrograms of plasmid at 250 nanograms per microliter", {(2, "ug"), (250, "ng/uL")}),
                              ("two micrograms of plasmid at fifty nanograms per microliter", {(2, "ug"), (50, "ng/uL")}),
                              ("10 grams of agar and 5 grams per liter", {(10, "g"), (5, "g/L")}),
                              ("50 milligrams of kanamycin per liter", {(50, "mg/L")}), ("1 milligram of 6-BA per liter", {(1, "mg/L")}),
                              ("25 milligrams of spectinomycin in a liter", {(25, "mg/L")})):
            self.assertEqual(quickparse.lab_quantities(said), amounts, said)

    def test_whether_it_comes_to_that(self):
        """"...into 10 mils, is that one millimolar?" was asked back: "What final concentration do you need?" (the real model, 2027-01-01)."""
        for said in ("if i take 20 microliters of a 50 millimolar stock into 10 mils is that one millimolar", "i put 5 mils of 10x in 45 mils of water is that 1x",
                     "i put 5 mils of 10x buffer in 50 mils is it 1x now", "20 mikes of 50 millimolar in 10 mils does that give me 0.1 millimolar",
                     "is 20 microliters of 50 millimolar stock in one mil one millimolar", "will 100 microliters of 1 molar stock in 100 mils make 1 millimolar"):
            self.assertTrue(quickparse.asks_if_so(said), said)
        for said in ("is there a way to make 10 mils of 1 millimolar from a 50 millimolar stock", "can i make 10 mils of 1 millimolar from a 50 millimolar stock",
                     "i have a 50 millimolar stock and want 10 mils of 1 millimolar how much is that", "how much 50 millimolar stock is that for 10 mils of 1 millimolar",
                     "dilute my 50 millimolar stock to 1 millimolar in 10 mils is that possible", "is it 20 microliters of stock for 1 mil at 1 millimolar from 50"):
            self.assertFalse(quickparse.asks_if_so(said), said)

    def test_a_part_of_something(self):
        for said, parts in (("I need a tenth of that", {0.1, 10}), ("two thirds of the bottle", {2, 3, 2 / 3}), ("half strength", {0.5, 2}), ("at quarter strength", {0.25, 4}), ("2 thirds of it", {2, 3, 2 / 3}),
                            ("one to one with water", {2}), ("1:1", {2}), ("one part stock to nine parts water", {10}),
                            ("the third tube", set()), ("on the tenth of May", set()), ("a fifth plate", set()), ("half a liter", set()), ("the third of it", set())):
            self.assertEqual(quickparse.parts_in(said), parts, said)

    def test_what_they_make_together(self):
        for said, made in (("ten mils of 50 percent glycerol and ten mils of water", {20}), ("10 mL and 500 uL", {10.5, 10500}), ("2 mL, 3 mL and 5 mL", {5, 7, 8, 10}), ("5 g in 10 mL", set()), ("10 mL", set())):
            self.assertEqual(quickparse.together(said), made, said)

    def test_what_is_one_number_stays_one(self):
        for text, number in (("twenty four tubes", 24), ("a ninety-six well plate", 96), ("thirty five minutes", 35), ("two hundred gram bags", 200)):
            self.assertIn(number, quickparse.numbers_in(text), text)

    def test_the_count_is_no_amount(self):
        self.assertIn(3, quickparse.bare_numbers("three six-well plates"))
        self.assertIn(6, quickparse.bare_numbers("6 flasks of 300 milliliters"))


class ALigation(unittest.TestCase):
    def test_in_equal_moles(self):
        """It got three times as much insert, at a ratio nobody had named (the calculator itself, 2027-01-01)."""
        for asked, ratio in (("equal moles of a 1 kb insert and a 4 kb vector i use 100 nanograms vector how much insert", 1.0),
                             ("equimolar ligation 50 ng of a 5 kb vector with a 1 kb insert how much insert", 1.0),
                             ("ligation 50 ng of a 5 kb vector with a 1 kb insert how much insert", 3.0),
                             ("three to one insert to vector 50 nanograms of a 5 kb vector and the insert is 1 kb", 3.0)):   # (an insert's mass, it thought)
            self.assertEqual((quickparse.parse_ligation(asked) or {}).get("ratio"), ratio, asked)
        self.assertIsNone(quickparse.parse_ligation("equimolar at 3 to 1, 50 ng of a 5 kb vector with a 1 kb insert how much insert"))
        self.assertIsNone(quickparse.parse_ligation("insert, 30 ng, with a 5 kb vector and a 1 kb insert"))

    def test_by_its_light_no_mass_is_missing(self):
        """"I can work that out exactly if you tell me the mass, the volume, and what it is", to somebody with an absorbance (2027-01-01)."""
        for asked in ("i diluted the dna one to fifty and the a260 is 0.2 whats the concentration", "the absorbance is 0.4 whats the concentration", "od is 0.3 how concentrated is it"):
            self.assertFalse(quickparse.wants_molarity(asked), asked)
        self.assertTrue(quickparse.wants_molarity("i dissolved 5 grams whats the concentration"))


if __name__ == "__main__":
    unittest.main()


def D(stock, su, final, fu, vol, vu, volume_is=None):
    d = {"stock": float(stock), "stock_unit": su, "final": float(final), "final_unit": fu,
         "volume": float(vol), "volume_unit": vu}
    if volume_is:
        d["volume_is"] = volume_is
    return d


class SpokenQuestions(unittest.TestCase):
    """Real questions, each checked by hand. None = must decline (ask, or let the model fill in
    inputs that are then checked): a confident wrong parse is the one thing that must not happen."""

    CASES = [
        # number styles speech recognition produces
        ("Make 1,500 microliters of 1X PBS from 10X stock", "dilution", D(10, "X", 1, "X", 1500, "uL")),
        ("Make 100 mL of .5 M EDTA from a 2 M stock", "dilution", D(2, "M", 0.5, "M", 100, "mL")),
        ("500 mL of point five X TBE from 10X", "dilution", D(10, "X", 0.5, "X", 500, "mL")),
        ("1 mL of zero point two five micromolar from a 10 micromolar stock", "dilution",
         D(10, "uM", 0.25, "uM", 1, "mL")),
        ("a hundred and fifty microliters of 1X from 10X stock", "dilution", D(10, "X", 1, "X", 150, "uL")),
        ("Make two hundred and fifty milliliters of 1X TAE from a 50X stock", "dilution",
         D(50, "X", 1, "X", 250, "mL")),
        ("two fifty microliters of 1X from 10X", None, None),       # 250? 2 and 50? ask
        ("ten fifty mL tubes of 1X from 10X", None, None),
        # who is the stock: from the wording, not the bigger number
        ("I have a 1 micromolar stock and need 10 micromolar in 50 microliters", "dilution",
         D(1, "uM", 10, "uM", 50, "uL")),  # the calculator then says it can't be done
        ("How much 50x TAE do I need for 500 milliliters of 1x?", "dilution", D(50, "X", 1, "X", 500, "mL")),
        ("Dilute my 100 µM primer to 10 µM in 100 µL before annealing", "dilution",
         D(100, "uM", 10, "uM", 100, "uL")),
        ("How many µL of 100 µM primer for a 50 µL PCR at 0.5 µM?", "dilution",
         D(100, "uM", 0.5, "uM", 50, "uL")),
        ("Make 10 mL of 100 mM from 1 M", "dilution", D(1, "M", 100, "mM", 10, "mL")),
        ("How do I make 50 mL of 70% ethanol from 95%?", "dilution", D(95, "%", 70, "%", 50, "mL")),
        # the volume they have, not the volume to make
        ("I have 20 microliters of 100 ng/µL plasmid, how much water to dilute it to 10 ng/µL?", "dilution",
         D(100, "ng/uL", 10, "ng/uL", 20, "uL", "stock")),
        ("Dilute 10 µL of 10X loading dye to 1X", "dilution", D(10, "X", 1, "X", 10, "uL", "stock")),
        # moles are an amount, not a concentration
        ("5 millimoles in 100 mL, molecular weight 58.44", None, None),
        # mass for a solution
        ("1 molar in 1,500 mL, MW 58.44", "mass_for_solution",
         {"molecular_weight": 58.44, "concentration": 1.0, "concentration_unit": "M", "volume": 1500.0, "volume_unit": "mL"}),
        ("How much BSA do I weigh for 10 mL of 1 µM? Molecular weight 66.5 kDa", "mass_for_solution",
         {"molecular_weight": 66500.0, "concentration": 1.0, "concentration_unit": "uM", "volume": 10.0, "volume_unit": "mL"}),
        ("How much do I weigh for 10 mL of 10 mM? The molecular weight is 8,000", "mass_for_solution",
         {"molecular_weight": 8000.0, "concentration": 10.0, "concentration_unit": "mM", "volume": 10.0, "volume_unit": "mL"}),
        # ligation: roles bound to their numbers
        ("My vector is 5 kb and my insert is 1 kb, I have 100 ng of vector. How much insert for 3 to 1?",
         "ligation_insert", {"vector_ng": 100.0, "vector_bp": 5000.0, "insert_bp": 1000.0, "ratio": 3.0}),
        ("The insert is 1 kb and the vector is 3 kb. I have 50 ng of vector, how much insert?",
         "ligation_insert", {"vector_ng": 50.0, "vector_bp": 3000.0, "insert_bp": 1000.0, "ratio": 3.0}),
        ("I want a 1 to 5 vector to insert ratio with 50 ng of a 3 kb vector and a 1 kb insert", None, None),
        # Tm: the sequence comes from the question, never from a model
        ("What's the Tm of ATGCGTACGTTAGCATGCAA?", "primer_tm", {"sequence": "ATGCGTACGTTAGCATGCAA"}),
        ("What's the annealing temp for A T G C G T A C G T T A?", "primer_tm", {"sequence": "ATGCGTACGTTA"}),
        # not calculations
        ("How long do I spin at 13,000 x g?", None, None),
        ("Can I insert 2 tips at once?", None, None),
    ]

    def test_cases(self):
        from puck_server.quickparse import detect
        for text, tool, args in self.CASES:
            with self.subTest(text=text):
                got = detect(text)
                self.assertEqual(got, (tool, args) if tool else None)

    def test_words_that_are_not_clean_numbers_stay_words(self):
        self.assertEqual(words_to_digits("two fifty microliters"), "two fifty microliters")
        self.assertEqual(words_to_digits("point five X"), "0.5 X")
        self.assertEqual(words_to_digits("fifteen hundred"), "1500")
        self.assertEqual(words_to_digits("2 hundred microliters"), "200 microliters")
        self.assertEqual(words_to_digits("13,000 x g"), "13000 x g")


class SpokenAnswers(unittest.TestCase):
    def test_answers(self):
        from puck_server import labcalc
        from puck_server.quickparse import detect
        for text, want in [
            ("I have 20 microliters of 100 ng/µL plasmid, how much water to dilute it to 10 ng/µL?",
             "Add 180 microliters of diluent to your 20 microliters of stock, for 200 microliters in total."),
            ("Make 1 mL of 0.1 mM from 100 mM", "Use 1 microliter of stock, plus 999 microliters of diluent."),
            ("Make 1 L of 1X PBS from 10X", "Use 100 milliliters of stock, plus 900 milliliters of diluent."),
            ("I have a 1 micromolar stock and need 10 micromolar in 50 microliters",
             "The final concentration is higher than the stock, so it can't be made by diluting."),
            ("How do I make 50 mL of 70% ethanol from 95%?",
             "Use 36.8 milliliters of stock, plus 13.2 milliliters of diluent."),
        ]:
            with self.subTest(text=text):
                tool, args = detect(text)
                self.assertEqual(labcalc.sentence(tool, labcalc.run_tool(tool, args)), want)


class Weighing(unittest.TestCase):
    def test_weight_per_volume_and_percent(self):
        from puck_server import labcalc
        from puck_server.quickparse import detect
        for text, want in [
            ("How many grams of agarose for 50 mL of a 1% gel?",
             "Weigh out 500 milligrams, taking percent as weight per volume."),
            ("How many milligrams of ampicillin for 100 mL at 100 µg/mL?", "Weigh out 10 milligrams."),
            ("I have 20 microliters of plasmid at 100 ng per microliter. How much water to get 10 ng per microliter?",
             "Add 180 microliters of diluent to your 20 microliters of stock, for 200 microliters in total."),
        ]:
            with self.subTest(text=text):
                tool, args = detect(text)
                self.assertEqual(labcalc.sentence(tool, labcalc.run_tool(tool, args)), want)


from puck_server import labcalc, quickparse  # noqa: E402


class Molarity(unittest.TestCase):
    """Molar concentration from a mass and a volume, and molar masses from the built-in table:
    the numbers always come from the calculator (the model once said 0.102 M for 0.1027)."""

    CASES = [
        ("What's the molarity of six grams of sodium chloride per liter?", "molarity",
         "That's 103 millimolar, using 58.44 grams per mole for sodium chloride."),
        ("What's the molarity of 6 g/L NaCl?", "molarity",
         "That's 103 millimolar, using 58.44 grams per mole for sodium chloride."),
        ("What is the molarity of 10 mg/mL IPTG?", "molarity",
         "That's 42 millimolar, using 238.3 grams per mole for IPTG."),
        ("What's the concentration of 2 grams of anhydrous glucose in 500 milliliters?", "molarity",
         "That's 22.2 millimolar, using 180.16 grams per mole for glucose anhydrous."),
        ("What's the molarity of 5 grams of magnesium chloride hexahydrate in 250 mL?", "molarity",
         "That's 98.4 millimolar, using 203.3 grams per mole for magnesium chloride hexahydrate."),
        ("What's the molarity of 5 grams of anhydrous magnesium chloride in 250 mL?", "molarity",
         "That's 210 millimolar, using 95.21 grams per mole for magnesium chloride anhydrous."),
        ("What's the molarity of 6 grams per liter of something with molecular weight 250?", "molarity",
         "That's 24 millimolar."),
        ("How many grams of NaCl do I need for 500 mL of 1 M?", "mass_for_solution",
         "Weigh out 29.2 grams, using 58.44 grams per mole for sodium chloride."),
        ("How many grams of disodium EDTA for 100 mL of 0.5 M?", "mass_for_solution",
         "Weigh out 18.6 grams, using 372.24 grams per mole for EDTA disodium dihydrate."),
    ]

    def test_answers(self):
        for said, tool, answer in self.CASES:
            with self.subTest(said):
                found = quickparse.detect(said)
                self.assertIsNotNone(found)
                self.assertEqual(found[0], tool)
                self.assertEqual(labcalc.sentence(tool, labcalc.run_tool(*found)), answer)

    def test_not_calculations(self):
        for said in ("I have 500 mL of 1 M NaCl.", "What's the molarity of sodium chloride?"):
            with self.subTest(said):
                self.assertIsNone(quickparse.detect(said))

    def test_which_hydrate_is_asked_never_assumed(self):
        said = "What's the molarity of 5 grams of magnesium chloride in 250 mL?"
        self.assertIsNone(quickparse.detect(said))
        asked = quickparse.form_question(said)
        self.assertEqual(asked, "Which magnesium chloride is it: hexahydrate or anhydrous? It's on the bottle.")
        tool, args = quickparse.followup(said, [(asked, "Anhydrous.")])  # the answer picks the form
        self.assertEqual((tool, args["molecular_weight"]), ("molarity", 95.21))
        # glucose is sold anhydrous and as the monohydrate (198.17): asked too
        self.assertIsNone(quickparse.detect("What's the concentration of 2 grams of glucose in 500 milliliters?"))

    def test_unknown_reagent_is_asked_about(self):
        said = "What's the molarity of 6 grams of unobtainium per liter?"
        self.assertIsNone(quickparse.detect(said))
        self.assertTrue(quickparse.wants_molarity(said))
        self.assertEqual(quickparse.detect(said + " Its molecular weight is 250.")[0], "molarity")


class WhereTheQuantitiesStand(unittest.TestCase):
    """`_located`: one of the extra units (psi, percent, degrees...) counts only where no quantity already
    stands. Every quantity used to be asked about every extra unit, which is the square of the length of the
    text: 0.8 s for 150,000 characters of recipe on the thread that also carries the voice. It is looked up
    now, and these hold the lookup to the definition it replaced."""

    RECIPE = ("We weighed 12.5 mg of kanamycin into 250 mL and then 0.5 g per liter of agar at 37 degrees for 20 "
              "minutes, with 50 ug/mL carbenicillin, 1100 psi, 6 cm, 0.6 micron filter and 30 percent ethanol. ")

    def texts(self):
        from pathlib import Path
        here = Path(__file__).parent
        yield self.RECIPE * 40
        yield "Stock (mg/mL) | Working (ug/mL)\n50 | 100\n25 mg in 500 mL, then 5 mg/ml20 ul at 1350 psi and 28 inHg."
        yield "5 percent, 10%, 37 degrees, 650 psi, 0.2 molar in 500 ml, 1.005 grams in 1 milliliter, 3 angstrom, 400 f"
        for name in ("test_lookup.py", "test_maths_audit.py", "test_beside.py", "test_labcalc.py"):
            if (here / name).exists():       # full of numbers and units, in every way they get written down
                yield (here / name).read_text(encoding="utf-8")

    @staticmethod
    def by_the_definition(t: str) -> list:
        qs = quickparse._quantities(t)
        return [(round(float(m.group(1)), 9), next(k for k, v in m.groupdict().items() if v), m.start())
                for m in quickparse._EXTRA_UNITS.finditer(t)
                if not any(q.start < m.end() and m.start() < q.end for q in qs)]

    def test_the_lookup_finds_what_asking_every_one_found(self):
        seen = 0
        for text in self.texts():
            t = quickparse.normalize(quickparse.as_units(text)).lower()
            qs = quickparse._quantities(t)
            # what the lookup rests on: they come in order and never overlap
            self.assertTrue(all(a.end <= b.start for a, b in zip(qs, qs[1:])), "two quantities overlap, or are out of order")
            mine = quickparse._located(t)
            own = [(round(q.value, 9), q.code, q.start) for q in qs]
            self.assertEqual(mine[:len(own)], own)
            extra = [x for x in mine[len(own):] if x[2] >= 0]
            self.assertEqual(extra, self.by_the_definition(t))
            seen += len(extra)
        self.assertGreater(seen, 50, "these texts have too few of the extra units in them to show anything")

    def test_twice_the_text_is_twice_the_time_not_four_times(self):
        t = quickparse.normalize(quickparse.as_units(self.RECIPE * 1600)).lower()     # 300,000 characters
        with quick.at_most(1.0, "it was 3.4 s when every quantity was asked about every unit"):
            found = quickparse._located(t)
        self.assertGreater(len(found), 9000)
