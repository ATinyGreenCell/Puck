"""What two or three amounts come to by a formula with nothing to choose (formulas.py).   .venv/bin/python tests/run.py test_formulas"""
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from puck_server import formulas  # noqa: E402


class IsThatOneMillimolar(unittest.TestCase):
    def test_what_it_comes_to(self):
        for asked, said in (
                ("if i take 20 microliters of a 50 millimolar stock into one mil is that one millimolar", "Yes, that's 1 millimolar."),
                ("if i take 20 microliters of a 50 millimolar stock into 10 mils is that one millimolar", "No, that's 0.1 millimolar."),   # (the real model said yes)
                ("20 mikes of 50 millimolar in 10 mils does that give me 0.1 millimolar", "Yes, that's 0.1 millimolar."),
                ("is 20 microliters of 50 millimolar in one mil one millimolar", "Yes, that's 1 millimolar."),
                ("my stock is 50 millimolar if i put 20 microliters into 1 mil is that 1 millimolar", "Yes, that's 1 millimolar."),
                ("1 mil of my 50 millimolar stock and i make it up to 50 mils is that 1 millimolar", "Yes, that's 1 millimolar."),
                ("i diluted 1 mil of 100 micromolar stock to 10 mils is this 10 micromolar", "Yes, that's 10 micromolar."),
                ("i diluted 1 mil of 100 micromolar stock to 10 mils is this 1 micromolar", "No, that's 10 micromolar."),
                ("if i put 2 mikes of 50 milligram per mil kan in 2 mils of lb is that 50 micrograms per mil", "Yes, that's 50 micrograms per milliliter."),
                ("if i put 2 mikes of 50 milligram per mil kan in 5 mils of lb is that 50 micrograms per mil", "No, that's 20 micrograms per milliliter."),
                ("2 mikes of 5 millimolar in 20 mils is that 1 micromolar", "No, that's 0.5 micromolar."),
                ("is a one to fifty dilution of a 50 millimolar stock one millimolar", "Yes, that's 1 millimolar."),
                ("is a 1:100 dilution of 50 millimolar 1 millimolar", "No, that's 0.5 millimolar.")):
            self.assertEqual(formulas.is_it_so(asked), said, asked)

    def test_on_top_or_in_all(self):
        for asked, said in (
                ("i put 5 mils of 10x in 45 mils of water is that 1x", "Yes, that's 1X."), ("i put 5 mils of 10x buffer in 50 mils is it 1x now", "Yes, that's 1X."),
                ("i put 5 mils of 10x buffer in 50 mils of water is it 1x now", "No, that's 0.909X."),
                ("i mixed 10 mils of 70 percent ethanol with 10 mils of water is that 35 percent", "Yes, that's 35 percent."),
                ("i mixed 10 mils of 70 percent ethanol with 10 mils of water is that 70 percent", "No, that's 35 percent."),
                ("i put 5 mils of 10x buffer in 40 mils is it 1x now", "No. That's 1.25X if the 40 milliliters are everything together, and 1.11X if they come on top.")):
            self.assertEqual(formulas.is_it_so(asked), said, asked)

    def test_what_is_left_to_others(self):
        for asked in ("how much 50 millimolar stock for 10 mils at 1 millimolar", "can i make 10 mils of 1 millimolar from a 50 millimolar stock",
                      "i took 20 microliters from a 50 millimolar stock into 10 mils and then again 1 mil into 10 is that 10 micromolar",
                      "i put 5 mils of 10 millimolar in 5 mils of 2 millimolar is that 6 millimolar", "i put 20 microliters of 50 millimolar into 10 mils is that 1 milligram per mil",
                      "i put 90 mils of water into 10 mils of 37 percent hcl is that 3.7 percent", "i have 300 mils is that enough for 14 plates of 20 mils", "is that 1 millimolar",
                      "if i put 20 microliters of 50 millimolar stock into a 10 mil tube with 1 mil of water is that 1 millimolar", "is 5 mils of 10x in 50 mils 1x or 2x"):
            self.assertEqual(formulas.is_it_so(asked), "", asked)


class Rotors(unittest.TestCase):
    def test_both_ways(self):
        for asked, said in (
                ("what rpm is 12000 g with an 8.4 centimeter rotor", "About 11,300 rpm."),   # (the real model: "About 11,303,946 rpm.")
                ("how fast do i spin for 12,000 x g in a rotor with 84 millimeter radius", "About 11,300 rpm."), ("convert 12000 g to rpm for an 8.4 cm rotor", "About 11,300 rpm."),
                ("what rpm is 12000 g with a rotor of 16.8 centimeters diameter", "About 11,300 rpm."), ("i need 300 g on my 17 centimeter rotor what rpm", "About 1,260 rpm."),
                ("what g is 13000 rpm with an 8.4 cm rotor", "About 15,900 times g."), ("how many gs is thirteen thousand rpm in an 8.4 centimeter rotor", "About 15,900 times g."),
                ("what's the rcf at 14k rpm with 7 cm radius", "About 15,300 times g.")):
            self.assertEqual(formulas.a_rotor(asked), said, asked)

    def test_nothing_else(self):
        for asked in ("what rpm for 12000 g", "spin 2 mils at 4000 rpm for 10 minutes", "how many g of agar in a 9 centimeter plate", "what speed is the fan at 12 cm",
                      "spin at 4000 rpm in the 15 centimeter rotor", "what rpm is 12000 g or 300 g with an 8.4 cm rotor", "is the 8.4 cm rotor good for 12000 g",
                      "i spun the 9 centimeter dish at 300 rpm how many grams did it lose"):
            self.assertEqual(formulas.a_rotor(asked), "", asked)


class Growth(unittest.TestCase):
    def test_when_it_will_be_at_so_much(self):
        """"And at 1.6?" was one o'clock once more, one time out of two: the model went on from its own "One o'clock.", and its right "half past two" was thrown out."""
        before, when = "od was 0.2 at 10 and 0.4 at 11 30 whats my doubling time", "when will it be at 0.8"
        for text, asked, said in (
                (when, [before], "At about 1:00, if it goes on like that."), ("And at 1.6?", [before, when], "At about 2:30, if it goes on like that."),
                ("and for 1.2", [before, when, "and at 1.6"], "At about 1:53, if it goes on like that."), ("what time will the culture be at OD 0.8?", [before], "At about 1:00, if it goes on like that."),
                ("how long until it's at 1.6", ["it went from 0.1 to 0.8 in 3 hours how fast does it double"], "About 1 hour after the last one, if it goes on like that."),
                (when, ["I had OD600 0.2 at 10 and 0.4 at 11:30. What's my doubling time?"], "At about 1:00, if it goes on like that."),
                # asked of nothing that grows, or of what is over, or of something else
                (when, ["hello"], ""), ("and at 1.6", [before], ""), ("and at 1.6", ["what's 2 times 3", when], ""), ("when will it be at 0.3", [before], ""), ("when will it be done", [before], ""),
                ("and at 37 degrees", [before, when], ""), ("and at 60 minutes", [before, when], ""), (when, [before, "what's the weather at 5", "what's 2 times 3"], "")):
            self.assertEqual(formulas.will_be_at(text, asked), said, (text, asked))

    def test_a_doubling_time(self):
        """Without the ln 2 in it the model had 1.44 hours for the first, and 2 h 50 for the second."""
        for asked, said in (
                ("the od went from 0.1 to 0.8 in 3 hours whats the doubling time", "1 hour. It doubled 3 times in 3 hours."),
                ("od 0.35 at noon and 0.7 at 2 how long is the doubling time", "2 hours."),
                ("od was 0.2 at 10 and 0.4 at 11 30 whats my doubling time", "1 hour 30 minutes."),
                ("od600 was 0.1 at half past nine and is 0.9 now at a quarter to one whats the generation time", "About 1 hour 2 minutes. It doubled 3.2 times in 3 hours 15 minutes."),
                ("1 million cells on monday and 8 million on thursday how long is the doubling time", "24 hours. It doubled 3 times in 3 days."),
                ("the count went from 5 to 40 in 6 hours whats the doubling time", "2 hours. It doubled 3 times in 6 hours."),
                ("it went from 0.1 to 0.7 in an hour and a half how fast does it double", "About 32 minutes. It doubled 2.8 times in 1 hour 30 minutes."),
                ("what's the doubling time if the od goes from 0.2 to 0.3 in 40 minutes", "About 1 hour 8 minutes. It doubled 0.58 times in 40 minutes.")):
            self.assertEqual(formulas.doubling(asked), said, asked)
        for asked in ("the od went from 0.8 to 0.1 in 3 hours whats the doubling time", "the doubling time is 40 minutes how long from 0.1 to 0.8",
                      "they double every 20 minutes how long until od 0.6 from 0.1", "od was 0.1 yesterday at 5 and 3.2 at 9 this morning whats the doubling time",
                      "od was 0.1 at 9 in 50 mils and 0.8 at 12 whats the doubling time", "what's the doubling time of e coli", "od was 0.1 at 9 and 0.8 whats the doubling time",
                      "od was 0.1 at 9 and 0.8 at 12 and 1.5 at 2 whats the doubling time", "the od went from 0.1 to 0.8 in 3 hours"):
            self.assertEqual(formulas.doubling(asked), "", asked)

    def test_a_culture_at_an_od(self):
        for asked, said in (
                ("my overnight is at od 4 and i want 50 mils at 0.1 how much do i put in", "Use 1.25 milliliters of the culture, plus 48.8 milliliters of medium."),
                ("my agro is at od 1.8 and i need 10 mils at 0.5 how much culture do i take", "Use 2.78 milliliters of the culture, plus 7.22 milliliters of medium."),
                ("how much overnight for 500 mils at od 0.05 the overnight is at 5", "Use 5 milliliters of the culture, plus 495 milliliters of medium."),
                ("agro is at od 1.5 i need 30 mils at 0.5", "Use 10 milliliters of the culture, plus 20 milliliters of medium."), ("my culture is at od 2 and i need 50 mils at od 0.1", "Use 2.5 milliliters of the culture, plus 47.5 milliliters of medium."),
                ("dilute od 3 to od 0.2 in 25 mils how much do i need", "Use 1.67 milliliters of the culture, plus 23.3 milliliters of medium."),
                ("i have 20 mils at od 1.5 and want 0.5 how much medium do i add", "Add 40 milliliters of medium, for 60 milliliters in all."),
                ("how much agro do i spin down for 10 mils at od 0.5 if it's at 1.8 now", "Spin down 2.78 milliliters, and take the cells up in 10 milliliters.")):
            self.assertEqual(formulas.to_an_od(asked), said, asked)
        for asked in ("how much iptg do i add for 500 mils at od 0.6 it's 0.3 now", "how many od units are in 5 mils at od 0.8", "the od is 0.6 in 50 mils how much will it be at 0.8",
                      "i have 20 mils and 50 mils at od 0.5 and want 0.1 how much", "is the od 0.5 already", "od 0.1 to 0.8 in 3 hours in 50 mils how much culture do i need", "i need 30 mils at 0.5", "od is 1.5 i need 30 mils at 37"):
            self.assertEqual(formulas.to_an_od(asked), "", asked)


class Plates(unittest.TestCase):
    def test_per_milliliter(self):
        for asked, said in (
                ("i count 120 colonies from 100 mikes of a one to a thousand dilution whats that per mil", "1.2 million per milliliter, undiluted."),   # (the real model: 1200)
                ("i count 45 colonies on the ten to the minus five plate and i plated 100 mikes whats the titer", "45 million per milliliter, undiluted."),
                ("i plated 200 mikes of a one to ten thousand and got 60 colonies how many per mil is that", "3 million per milliliter, undiluted."),
                ("31 plaques on the 10^-6 plate with 0.1 mL what's the phage titer", "310 million per milliliter, undiluted."),
                ("80 colonies from 50 mikes undiluted how many per mil", "1,600 per milliliter.")):
            self.assertEqual(formulas.colonies(asked), said, asked)
        for asked in ("i resuspended 5 colonies in 1 mil how many cells per mil", "45 colonies on a 25 mil agar plate what was the titer", "i picked 3 colonies into 5 mils how many per mil",
                      "45 colonies from 100 mikes of the 1 to 1000 and 4 from the 1 to 10000 what is that per mil", "45 colonies from 100 mikes of the diluted one what's the titer",
                      "i plated 100 mikes of a 1 to 10 of the 1 to 100 and got 45 colonies what's the titer", "45 colonies from 100 mikes on 3 plates what's the titer"):
            self.assertEqual(formulas.colonies(asked), "", asked)

    def test_how_well_it_took(self):
        for asked, said in (
                ("i used 1 nanogram of plasmid and plated a tenth of it and counted 150 what is the transformation efficiency", "1.5 million per microgram."),   # (a million times that)
                ("i transformed with 10 picograms and got 200 colonies whats the efficiency per microgram", "20 million per microgram."),
                ("i plated 100 mikes of 1 mil and got 80 colonies from 1 nanogram of plasmid whats the transformation efficiency", "800,000 per microgram."),
                ("i transformed 100 nanograms into agro and got 40 colonies whats the efficiency", "400 per microgram.")):
            self.assertEqual(formulas.efficiency(asked), said, asked)
        for asked in ("i transformed 200 explants with 5 micrograms of plasmid and got 9 colonies whats the efficiency", "i transformed 50 microliters of cells with 1 nanogram and got 200 colonies what's the efficiency",
                      "i plated a part of it and got 200 colonies from 1 nanogram what's the efficiency", "200 colonies from 1 nanogram diluted what's the efficiency"):
            self.assertEqual(formulas.efficiency(asked), "", asked)


class Dna(unittest.TestCase):
    def test_by_its_a260(self):
        for asked, said in (
                ("i diluted the dna one to fifty and the a260 is 0.2 whats the concentration", "500 nanograms per microliter, as double-stranded DNA."),
                ("a260 is 0.5 in a 1 centimeter cuvette how much dna is that", "25 nanograms per microliter, as double-stranded DNA."),
                ("rna a260 is 0.25 after a 1 to 100 what's the concentration", "1,000 nanograms per microliter, as RNA.")):
            self.assertEqual(formulas.by_its_light(asked), said, asked)
        for asked in ("a260 is 0.5 and a280 is 0.25 whats the ratio", "what a260 should i get for 500 nanograms per microliter dna", "the a260 of my oligo is 0.5 whats the concentration",
                      "a260 is 0.5 whats the concentration", "my dna has an a260 of 0.5 how much is in 50 mikes", "the a260 of my diluted dna is 0.5 whats the concentration"):
            self.assertEqual(formulas.by_its_light(asked), "", asked)

    def test_a_protein_by_its_a280(self):
        for asked, said in (
                ("a280 is 1.2 and my protein has an extinction of 0.6 per mg per mil whats the concentration", "2 milligrams per milliliter."),
                ("i diluted it 1 to 20 the a280 is 0.5 extinction coefficient 1.4 what concentration is the protein", "7.14 milligrams per milliliter."),
                ("a280 is 0.9 the extinction coefficient is 45000 whats the concentration", "20 micromolar.")):
            self.assertEqual(formulas.protein(asked), said, asked)
        for asked in ("a280 is 1.2 whats the concentration", "what is the extinction coefficient of bsa at a280", "the extinction coefficient is 0.66 i have 2 mils a280 is 0.5 how much",
                      "a280 is 0.9 the extinction coefficient is 45 whats the concentration"):   # (of what?)
            self.assertEqual(formulas.protein(asked), "", asked)

    def test_how_many_copies(self):
        for asked, said in (
                ("i have 2 micrograms of a 5 kb plasmid how many copies", "About 370 billion copies."), ("how many picomoles of ends in 1 microgram of a 3 kb plasmid", "About 1.03 picomoles of ends."),
                ("what is 100 nanograms of a 750 bp fragment in picomoles", "About 0.205 picomoles."), ("how many femtomoles is 50 nanograms of a 5 kb vector", "About 15.4 femtomoles."),
                ("how many molecules are in 10 picograms of a 4000 base pair plasmid", "About 2.3 million molecules.")):
            self.assertEqual(formulas.copies(asked), said, asked)
        for asked in ("how many picomoles is 100 nanograms of a 20 base oligo", "how many copies of a 5 kb plasmid do i need", "how many nanograms is 1 picomole of a 3 kb plasmid",
                      "how many copies are in 1 nanogram of a 3 kb rna", "how many copies in 2 micrograms of 5 kb in 50 mikes at 3 to 1"):
            self.assertEqual(formulas.copies(asked), "", asked)


class AgainAndAgain(unittest.TestCase):
    def test_what_is_left(self):
        for asked, said in (
                ("3 serial one to tens from 1 molar where am i", "1 millimolar."), ("i do four one to two dilutions from 100 micromolar whats the last one", "6.25 micromolar."),
                ("five one to ten steps from 10 to the 8 cells per mil what do i have", "1,000 per milliliter."), ("i take 100 mikes into 900 three times in a row what dilution is that", "1 to 1,000."),
                ("i diluted it one to ten four times in a row from 10 millimolar what do i have", "1 micromolar."),
                ("what do i get after six serial one to fives from 1 milligram per mil", "64 nanograms per milliliter.")):
            self.assertEqual(formulas.again_and_again(asked), said, asked)
        for asked in ("i need 3 one to a thousand dilutions of a 5 millimolar stock what strength are they",   # (three tubes, each of them so thin)
                      "i make serial one to two dilutions in 8 tubes from 100 micromolar what's in the last tube", "i diluted one to ten and then one to five what is that in total",
                      "what's a serial dilution", "i need two one to tens", "what do i need for 3 one to ten steps of 50 mils from 1 molar"):
            self.assertEqual(formulas.again_and_again(asked), "", asked)

    def test_a_cycler(self):
        for asked, said in (
                ("25 cycles at 95 for 20 seconds 58 for 20 and 72 for 50 how long without ramps", "37 minutes 30 seconds, without the ramps."),   # (95 + 58 + 72 = 225 seconds)
                ("30 cycles of 95 degrees for 15 seconds 60 for 30 seconds and 72 for a minute how long does that take", "52 minutes 30 seconds, without the ramps.")):
            self.assertEqual(formulas.cycles(asked), said, asked)
        for asked in ("95 for 3 minutes then 30 cycles of 95 for 15 seconds 60 for 30 and 72 for 1 minute then 72 for 5 minutes how long is that",
                      "30 cycles of 95 for 15 seconds 60 for 30 and 72 for a minute per kb how long is that", "30 cycles of 90 seconds how long is that", "25 cycles at 95 for 20 58 for 20 and 72 for 50 how long"):
            self.assertEqual(formulas.cycles(asked), "", asked)

    def test_nothing_in_what_isnt_a_sum(self):
        for said in ("set a timer for 10 minutes", "how do i make a one to ten dilution", "how long do i centrifuge at 4000 rpm", "what did i say about the colonies on monday",
                     "write down that the od was 0.5 at noon and 0.9 at 2", "", "i plated 100 mikes", "how long until the pcr is done", "x" * 5000 + " 1 to 10 how much"):
            self.assertEqual(formulas.answer(said), "", said[:80])


class Mixtures(unittest.TestCase):
    """What the brain got wrong, or went online for, in fifty more questions, three times each (2027-01-01)."""

    def said(self, *pairs):
        for asked, said in pairs:
            self.assertEqual(formulas.answer(asked), said, asked)

    def test_the_ratio_for_a_dilution(self):
        """"One part water to five parts acid.", one time in three, of a one in five."""
        self.said(("what ratio of water to sulfuric acid for a one in five", "4 parts water to 1 part sulfuric acid, 5 in all."), ("what's the ratio of acid to water for a 1 to 10 dilution", "1 part acid to 9 parts water, 10 in all."),
                  ("how many parts water to one part acid for a one in five", "4 parts water to 1 part acid, 5 in all."), ("what ratio of bleach to water for a one in ten", "1 part bleach to 9 parts water, 10 in all."),
                  ("what's the ratio of methanol to water for a one in four", "1 part methanol to 3 parts water, 4 in all."), ("what ratio of water to glycerol for a 1 in 2", "1 part water to 1 part glycerol, 2 in all."))
        self.said(*((asked, "") for asked in ("what's the ratio of 260 to 280", "what ratio of insert to vector for a 3 to 1", "what ratio of water to sulfuric acid for 5 liters of one in five", "what ratio of water to sulfuric acid",
                                              "what ratio of shoots to roots for a 1 to 10")))

    def test_two_strengths_together(self):
        """"What final concentration do you need?", to somebody who asks for just that."""
        self.said(("mix 30 mils of 20 percent with 70 mils of 5 percent what do i get", "9.5 percent."),
                  ("i mixed 10 mils of 2 molar and 30 mils of 1 molar what is it now", "1.25 molar."),
                  ("i add 100 microliters of 50 millimolar to 900 microliters of 2 millimolar whats the concentration", "6.8 millimolar."),
                  ("mix 30 mils of 20 percent with 70 mils of 5 millimolar what do i get", ""),
                  ("i need 20 mils of 5 percent from 30 mils of 20 percent what do i do", ""),
                  ("i have 30 mils of 20 percent and need 70 mils of 5 percent how much water", ""))

    def test_in_parts(self):
        """Eight liters over four parts, and it said "I can't work that one out exactly"."""
        self.said(("one part perlite to three parts soil for 8 liters how much perlite", "2 liters of perlite and 6 liters of soil."),
                  ("3 parts soil to 1 part perlite, 8 liters in all, how much of each", "6 liters of soil and 2 liters of perlite."),
                  ("2 parts peat, 1 part perlite and 1 part vermiculite. i need 12 liters of mix", "6 liters of peat, 3 liters of perlite and 3 liters of vermiculite."),
                  ("25 to 24 to 1 phenol chloroform isoamyl for 50 mils how much isoamyl", "25 milliliters of phenol, 24 milliliters of chloroform and 1 milliliter of isoamyl."),
                  ("soil perlite and vermiculite at 2 to 1 to 1 for 12 liters how much soil", "6 liters of soil, 3 liters of perlite and 3 liters of vermiculite."),
                  ("sample and loading dye 5 to 1 for 30 mikes how much dye", "25 microliters of sample and 5 microliters of loading dye."),
                  ("i want 3 kilos of peat and sand at 2 to 1", "2 kilograms of peat and 1 kilogram of sand."))

    def test_not_in_parts(self):
        for asked in ("insert to vector 3 to 1 for 50 ng", "dilute the antibody 1 to 1000 in milk for 10 mils", "bleach and water 1 to 10 for 500 mils",   # (one in ten, or in eleven?)
                      "one part perlite to three parts soil for 8 liters of soil", "one part sulfuric acid to three parts water for 200 mils", "hydrochloric and nitric acid 3 to 1 for 40 mils",
                      "the ratio went from 3 to 1 in 20 mils", "i have 2 parts soil and 1 part sand, 3 liters each, how much is that", "3 to 1 glucose to nitrogen for 2 liters how much glucose",
                      "pour 3 to 4 mils in each plate", "take 1 part enzyme from the 10 x and 3 parts buffer for 8 mils", "we won 3 to 1 and i drank 2 liters"):
            self.assertEqual(formulas.in_parts(asked), "", asked)

    def test_light(self):
        """800 micromoles, it said once; twice it looked it up."""
        self.said(("light is 50 micromoles for 16 hours whats the dli", "2.88 moles per square meter a day."),
                  ("whats the daily light integral at 120 micromoles per square meter per second with a 16/8 photoperiod", "6.91 moles per square meter a day."),
                  ("what light do i need for a dli of 10 in 16 hours", ""))

    def test_protons(self):
        self.said(("ph 3 how much h plus is that", "1 millimolar."), ("what's the proton concentration at ph 5.8", "1.58 micromolar."),
                  ("what does ph 3 do to protons and 5 cells", ""), ("is ph 3 too low", ""))

    def test_numbers_in_a_row(self):
        """Of three weighed tubes it gave the spread there would be if they were all there are (1.63, not 2)."""
        self.said(("whats the standard deviation of 4 6 8", "2, with n minus 1. The mean is 6."), ("standard deviation of 1.02 0.98 and 1.06 grams", "0.04, with n minus 1. The mean is 1.02."),
                  ("standard error of 12, 15, 11 and 14", "0.913, with n minus 1. The mean is 13."), ("coefficient of variation for 10 12 14", "16.7 percent, with n minus 1. The mean is 12."),
                  ("standard deviation of 4 and 6", ""), ("is a standard deviation of 4 in 3 samples of 50 a lot", ""))

    def test_two_counts_together(self):
        self.said(("12 of 40 and 18 of 50 whats the combined percentage", "33.3 percent, 30 of 90."), ("plate one had 18 of 20 and plate two 14 of 20 what's the overall germination rate", "80 percent, 32 of 40."),
                  ("12 of 40 whats the percentage", "30 percent."), ("12 of 40 and 18 of 50 which is better", ""))

    def test_which_day(self):
        """It went online for what weekday January 20 is."""
        now = datetime(2027, 1, 1, 14, 30)
        for asked, said in (("what weekday is january 20", "January 20th is a Wednesday."), ("what day of the week is march 3rd", "March 3rd is a Wednesday."),
                            ("what day was december 10", "December 10th, 2026, was a Thursday."), ("which day is february 29 2028", "February 29th, 2028, is a Tuesday."),
                            ("what day is it", ""), ("what day is the gel", ""), ("what day is it tomorrow", ""), ("what weekday was it when i planted the 20 seeds", ""), ("can you remind me on january 20", ""),
                            ("what day is good for you in january", "")):
            self.assertEqual(formulas.which_day(asked, now), said, asked)

    def test_in_so_much_is_said_both_ways(self):
        """Is that fifty of everything, or fifty and five? Of "0.2 molar, 10 mikes in 90" and its like the model said one of the two (2027-01-01)."""
        self.said(("5 mils of 10 millimolar in 50 mils what's that", "1 millimolar if the 50 milliliters are everything together, and 0.909 millimolar if they come on top."),
                  ("imidazole is 0.2 molar 10 mikes in 90 whats that", "22.2 millimolar if the 90 microliters are everything together, and 20 millimolar if they come on top."),
                  ("2 molar nacl 50 mikes in 200 total whats the final", "0.5 molar."), ("10 mikes of 0.2 molar imidazole in 100 total what is it", "20 millimolar."),
                  ("10 mikes of 0.2 molar in 3 tubes of 90 what is it", ""), ("i have 10 mikes of 0.2 molar in box 90 what is it", ""))

    def test_the_second_of_two_volumes(self):
        """"33 percent", said the model of this, one time out of three (2027-01-01)."""
        self.said(("i mix 1 mil of culture with half a mil of 50 percent glycerol what percent glycerol is that", "16.7 percent."), ("i have 500 mikes of culture and add 500 mikes of 50 percent glycerol whats the final", "25 percent."),
                  ("add 20 mikes to 1 mil of 5 percent tween what's the final", "4.9 percent."),
                  # what has some already; and what it is brought up to
                  ("1 mil of glycerol stock with half a mil of 50 percent glycerol what is it", ""), ("i mix 1 mil of culture up to 2 mils with 50 percent glycerol what is it", ""))

    def test_how_strong_it_is_now(self):
        """Right, and "I can't work that one out exactly": the model's own arithmetic (2027-01-01)."""
        for asked, want in (
                ("i have 40 nanomoles in 200 microliters what strength is that", "0.2 millimolar."), ("i've 22.5 nanomoles of oligo in 100 microliters how concentrated is that", "0.225 millimolar."),
                ("i add 5 microliters of 10 millimolar to 1 milliliter what's the final", "49.8 micromolar."), ("i take 5 mils of 10 millimolar and bring it up to 50 mils what's that now", "1 millimolar."),
                ("i diluted 5 mils of 10 millimolar to 50 mils what is it now", "1 millimolar."), ("i diluted 5 mils of 10 millimolar with 45 mils of water what's the concentration now", "1 millimolar."),
                ("i put 10 mils of 50 x tae in and filled up to 500 mils what x is it", "1X."), ("i mixed 100 mils of 95 percent ethanol with 35 mils of water what percent is it now", "70.4 percent."),
                ("i add 2 mikes of 10 millimolar dntps to 50 mikes what's the final", "0.385 millimolar."), ("i add 2 mikes of 10 millimolar dntps to a 50 microliter reaction what's the final", "0.4 millimolar."),
                # is that fifty of everything? what has some already? what is that for each? and grams are no moles
                ("my stock is 10 millimolar i have 5 mils and need 50 mils what strength is that", ""), ("i add 5 mikes of 10 millimolar to 1 mil of my stock what's the final", ""),
                ("what's the final if i add 5 mikes of 10 millimolar to 1 mil that already has some", ""), ("i add 5 mikes of 10 millimolar to each of 6 wells with 1 mil what's the final", ""), ("i took 5 mils of 10 millimolar out of 50 mils what's left", ""),
                ("i dilute 5 mils of 10 millimolar to 50 and then again to 100 mils what's the final", ""), ("if i add 5 grams of nacl to 100 mils what's the concentration", ""), ("i have 3 tubes with 5 nanomoles in 100 microliters what strength is that", "")):
            self.assertEqual(formulas.answer(asked), want, asked)


class Moles(unittest.TestCase):
    def test_those_in_a_volume_of_a_strength(self):
        for said, asked, right in (((1, "mmol"), "how many millimoles are in 5 mils of 200 millimolar", True), ((1000, "mmol"), "how many millimoles are in 5 mils of 200 millimolar", False),
                                   ((30, "pmol"), "how many picomoles are in 3 mikes of 10 micromolar", True), ((30, "nmol"), "how many picomoles are in 3 mikes of 10 micromolar", False),
                                   ((1, "umol"), "how many moles is 250 microliters of 4 millimolar", True), ((2, "mL"), "how many moles is 250 microliters of 4 millimolar", False),
                                   ((2, "nmol"), "how many nanomoles is 40 micrograms at 20000 grams per mole", True), ((5, "mmol"), "how many millimoles is 5 grams of salt", False)):
            self.assertIs(formulas.so_many_moles(said, asked), right, (said, asked))


if __name__ == "__main__":
    unittest.main()
