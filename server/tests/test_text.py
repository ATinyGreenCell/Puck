import unittest

from puck_server.brain import pop_sentences
from puck_server.text import speakable


class Speakable(unittest.TestCase):
    def test_units_after_numbers(self):
        self.assertEqual(speakable("Add 5 µL to 50 mL at 37 °C."),
                         "Add 5 microliters to 50 milliliters at 37 degrees Celsius.")
        self.assertEqual(speakable("Use 1 uL of 10 uM primer."), "Use 1 microliter of 10 micromolar primer.")
        self.assertEqual(speakable("Spin at 13,000 x g for 1 min."), "Spin at 13,000 times g for 1 minute.")
        self.assertEqual(speakable("About 45% GC."), "About 45 percent GC.")

    def test_unit_letters_inside_words_untouched(self):
        self.assertEqual(speakable("Use the ng tube for mM buffers."), "Use the ng tube for mM buffers.")

    def test_markdown_and_emoji(self):
        self.assertEqual(speakable("**Yes!** 🎉 Store at -80."), "Yes! Store at -80.")
        self.assertEqual(speakable("- first\n- second"), "first second")
        self.assertEqual(speakable("See [the docs](https://x.y) or https://a.b/c"), "See the docs or a link")
        self.assertEqual(speakable("## Tip\nUse `TAE`."), "Tip Use TAE.")

    def test_plain_text_unchanged(self):
        s = "Store them at minus eighty degrees Celsius."
        self.assertEqual(speakable(s), s)


class Sentences(unittest.TestCase):
    def test_decimals_dont_split(self):
        out, rest = pop_sentences("Tm is 58.4 degrees. Anneal at 55. ")
        self.assertEqual(out, ["Tm is 58.4 degrees.", "Anneal at 55."])
        self.assertEqual(rest, "")

    def test_waits_for_whitespace(self):
        out, rest = pop_sentences("Done.")
        self.assertEqual(out, [])
        self.assertEqual(rest, "Done.")

    def test_newlines_split(self):
        out, rest = pop_sentences("Line one\nLine two\n")
        self.assertEqual(out, ["Line one", "Line two"])


if __name__ == "__main__":
    unittest.main()


class LabTerms(unittest.TestCase):
    def test_known_mishearings(self):
        from puck_server.speech import fix_lab_terms
        self.assertEqual(fix_lab_terms("What does Ipti do?"), "What does IPTG do?")
        self.assertEqual(fix_lab_terms("canamycin and ampicillin"), "kanamycin and ampicillin")
        self.assertEqual(fix_lab_terms("a 2 kilobase amplican"), "a 2 kilobase amplicon")
        self.assertEqual(fix_lab_terms("MS with gel right at 2.5 grams"), "MS with gelrite at 2.5 grams")
        self.assertEqual(fix_lab_terms("run the gel right now"), "run the gel right now")
        self.assertEqual(fix_lab_terms("50 micro leaders at 200 nano molar"), "50 microliters at 200 nanomolar")
        self.assertEqual(fix_lab_terms("What legation ratio"), "What ligation ratio")

    def test_a_liter_heard_as_a_leader_is_a_liter_where_an_amount_belongs(self):
        """What Parakeet wrote for "And for a liter?" in four voices of four (2026-12-22): the sum wasn't done again."""
        from puck_server.speech import fix_lab_terms
        for heard, meant in (("And for a leader.", "And for a liter."),
                             ("How do I make a leader of one X TAE?", "How do I make a liter of one X TAE?"),
                             ("How much sucrose for half a leader?", "How much sucrose for half a liter?"),
                             ("25 mg per leader", "25 mg per liter"), ("I need 1.5 leaders.", "I need 1.5 liters."),
                             ("a 2 leader flask", "a 2 liter flask"), ("50 milli leaders", "50 milliliters")):
            self.assertEqual(fix_lab_terms(heard), meant)
        for said in ("She is a leader.", "Who is the group leader?", "Anna is one of the two leaders.",
                     "For a leader of the group it was brave.", "Note that the team needs a leader."):
            self.assertEqual(fix_lab_terms(said), said)

    def test_leaves_normal_words(self):
        from puck_server.speech import fix_lab_terms
        s = "Spin the miniprep columns for one minute at full speed."
        self.assertEqual(fix_lab_terms(s), s)


class SpokenForms(unittest.TestCase):
    """What the voice would otherwise mangle (checked against the speech engine's phonemes)."""

    def test_cases(self):
        from puck_server.text import speakable, voice_text
        for text, want in [
            ("Use 2-3 µL.", "Use 2 to 3 microliters."),
            ("Anneal at 55–60 °C.", "Anneal at 55 to 60 degrees Celsius."),
            ("A 1:10 dilution.", "A 1 to 10 dilution."),
            ("Meet at 10:30 tomorrow.", "Meet at 10:30 tomorrow."),
            ("1.5e-3 M", "1.5 times ten to the minus 3 molar"),
            ("10^6 cells", "10 to the 6 cells"),
            ("10⁶ cells", "10 to the 6 cells"),
            ("100 ng/µL plasmid", "100 nanograms per microliter plasmid"),
            ("5 ml and 5 ul", "5 millilitres and 5 microliters"),
            # A hyphen inside a name is not a range: "Qwen4 to 35B", "pBI121 to 35S" (2026-12-17).
            ("Qwen4-35B-A3B is out", "Qwen4 35B-A3B is out"),
            ("the pBI121-35S promoter", "the pBI121 35S promoter"),
            ("pCAMBIA1301-35S", "pCAMBIA1301 35S"),
            ("Llama-3-70B", "Llama 3 70B"),
            ("Qwen3.6-35B", "Qwen3.6 35B"),
            ("a 1-2 day culture of 20-200 µg/mL", "a 1 to 2 day culture of 20 to 200 micrograms per millilitre"),
            ("a 0.22 µm filter", "a 0.22 micrometers filter"),
            ("OD at 600 nm", "OD at 600 nanometers"),
            ("Add 0.5 g", "Add 0.5 grams"),
            ("Use 1 M Tris", "Use 1 molar Tris"),
            ("Incubate 2 h at 37°C", "Incubate 2 hours at 37 degrees Celsius"),
            ("Add IPTG to 1 mM.", "Add I P T G to 1 millimolar."),
            ("≥ 5 µL", "at least 5 microliters"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(voice_text(speakable(text)), want)

    def test_caption_keeps_the_written_names(self):
        from puck_server.text import speakable
        self.assertEqual(speakable("Add IPTG to 1 mM."), "Add IPTG to 1 millimolar.")


class LabWordList(unittest.TestCase):
    """The recognizer's lab word list: loaded from lab_words.txt, written for sherpa-onnx."""

    def test_list_and_files(self):
        import tempfile
        from pathlib import Path
        from puck_server import speech
        words = speech.lab_words()
        self.assertIn("meropenem", words)
        self.assertNotIn("plaque", words, "everyday words make it hear lab words that weren't said")
        self.assertTrue(all(not w.startswith("#") for w in words))
        with tempfile.TemporaryDirectory() as tmp:
            tokens = Path(tmp) / "tokens.txt"
            tokens.write_text("<unk> 0\n▁mer 1\no 2\n")
            hot, vocab = speech.write_hotwords(["meropenem", "cscA"], tokens, Path(tmp) / "out")
            self.assertEqual(hot, "meropenem/Meropenem/cscA/CscA")
            self.assertEqual(vocab.read_text(), "<unk>\t0\n▁mer\t-1\no\t-2\n")
            self.assertIsNone(speech.write_hotwords([], tokens, Path(tmp) / "out"))

    def test_near_misses_are_fixed(self):
        from puck_server.speech import fix_lab_terms
        self.assertEqual(fix_lab_terms("is spectanomycin stable"), "is spectinomycin stable")
        self.assertEqual(fix_lab_terms("how much carbonicillin"), "how much carbenicillin")
        self.assertEqual(fix_lab_terms("the carbon cycle"), "the carbon cycle")
