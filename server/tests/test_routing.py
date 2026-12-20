import unittest

from puck_server.labcalc import dilution, ligation_insert, mass_for_solution, sentence
from puck_server.tiiny_brain import tool_hint


class ToolHint(unittest.TestCase):
    def test_routes_numeric_lab_math(self):
        cases = {
            "How many microliters of a 10-micromolar primer stock do I need for 50 microliters at 200 nanomolar?": "dilution",
            "How do I make 2 liters of 1X TAE from 10X?": "dilution",
            "How much NaCl do I weigh for 500 milliliters of 1 molar? The molecular weight is 58.44.": "mass_for_solution",
            "I have 50 nanograms of a 3000 base pair vector and a 1000 base pair insert. How much insert?": "ligation_insert",
        }
        for text, tool in cases.items():
            self.assertEqual(tool_hint(text), tool, text)

    def test_tm_only_from_a_sequence_in_the_question(self):
        from puck_server.quickparse import detect
        self.assertEqual(detect("What's the Tm of ATGCGTACGTTAGCATGCAA? It's 20 bases."),
                         ("primer_tm", {"sequence": "ATGCGTACGTTAGCATGCAA"}))
        self.assertIsNone(detect("What's the Tm of my primer?"))  # the model asks for the sequence
        from puck_server.quickparse import has_ingredients
        text = "What's the Tm of my primer at 50 nanomolar?"  # never extracted: chat asks for it
        tool = tool_hint(text)
        self.assertFalse(tool and has_ingredients(tool, text))

    def test_numbers_alone_dont_cost_an_extraction(self):
        from puck_server.quickparse import has_ingredients
        for text in ["How long do I spin at 13,000 x g?", "My PCR isn't working with 35 cycles",
                     "Can I insert 2 tips at once?"]:
            tool = tool_hint(text)
            self.assertFalse(tool and has_ingredients(tool, text), text)

    def test_leaves_chat_alone(self):
        for text in ["How should I store competent cells?",
                     "What is a stock solution?",           # no number
                     "Remind me what ligase does."]:
            self.assertIsNone(tool_hint(text), text)


class Sentences(unittest.TestCase):
    def test_dilution(self):
        self.assertEqual(sentence("dilution", dilution(10, "uM", 200, "nM", 50, "uL")),
                         "Use 1 microliter of stock, plus 49 microliters of diluent.")

    def test_mass(self):
        self.assertEqual(sentence("mass_for_solution", mass_for_solution(58.44, 1, "M", 500, "mL")),
                         "Weigh out 29.2 grams.")

    def test_ligation(self):
        self.assertEqual(sentence("ligation_insert", ligation_insert(50, 3000, 1000, 3)),
                         "Use 50 nanograms of insert for 50 nanograms of vector at 3 to 1.")

    def test_error_is_spoken(self):
        self.assertEqual(sentence("dilution", {"error": "Nope."}), "Nope.")


if __name__ == "__main__":
    unittest.main()
