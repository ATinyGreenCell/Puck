"""entrycheck.py: what in a lab entry doesn't fit together, what comes later, and the short version. The logic alone: what
the box's model lists is given, as it came from it (entries-listed.jsonl: 48 made-up entries, 2026-12-24)."""

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from puck_server import entrycheck as ec, notebook, quickparse  # noqa: E402

LISTED = [json.loads(line) for line in Path(__file__).with_name("entries-listed.jsonl").read_text().splitlines()]
SALTS = "MS salts at 3.26 grams per liter in 1 liter, and I weighed 4.26 grams. Sucrose is 30 grams per liter, 30.02 grams."
KAN = "The stock is 50 mg/mL and I want 50 micrograms per mL in 500 mL, so I added 5 mL of the stock."


def the(said: str) -> ec.Amount:
    (place,) = ec.places(said)
    return place.amount


def weighed(what: str, strength: str, volume: str, weight: str) -> ec.Doubt:
    return ec.Doubt("weighed", what, {"strength": the(strength), "volume": the(volume), "weighed": the(weight)})


def diluted(what: str, stock: str, added: str, volume: str, final: str) -> ec.Doubt:
    return ec.Doubt("diluted", what, {"stock": the(stock), "added": the(added), "volume": the(volume), "final": the(final)})


def listed(*rows, name="weighed") -> dict:
    keys = {"weighed": ("what", "strength", "volume", "weighed"), "diluted": ("what", "stock", "added", "volume", "final")}[name]
    return {"weighed": [], "diluted": [], name: [dict(zip(keys, r)) for r in rows]}


class WhatDoesntFit(unittest.TestCase):
    def test_48_entries_as_the_model_listed_them(self):
        for i, e in enumerate(LISTED):
            with self.subTest(i, text=e["text"][:60]):
                found = ec.doubts(e["text"], e["listed"])
                self.assertEqual(bool(found), bool(e["ask"]), [d.question() for d in found])
                self.assertLessEqual(len(found), 1, "one wrong number, one question")

    def test_an_amount_that_isn_t_in_the_entry_is_not_taken(self):
        for wrong in ("3.62 grams per liter", "3.26", "", None, "3.26 grams per liter, 30 grams per liter"):
            self.assertEqual(ec.doubts(SALTS, listed(("MS salts", wrong, "1 liter", "4.26 grams"))), [], wrong)

    def test_the_likely_slip(self):
        for d, off, rather in (
                (weighed("MS salts", "3.26 grams per liter", "1 liter", "4.26 grams"), "strength", "4.26 grams per liter"),
                (weighed("agar", "8 grams per liter", "1 liter", "4 grams"), "strength", "4 grams per liter"),
                (weighed("agar", "7 grams per liter", "800 mL", "6.5 grams"), "weighed", "5.6 grams"),   # (8 per liter is 6.4)
                (weighed("gelrite", "3 grams per liter", "250 mL", "0.57 grams"), "weighed", "0.75 grams"),
                (weighed("MS salts", "3.62 grams per liter", "1 liter", "3.265 grams"), "strength", "3.26 grams per liter"),
                (weighed("agar", "12 grams per liter", "1 liter", "21 grams"), "strength", "21 grams per liter"),   # (either)
                (weighed("MS salts", "3.26 grams per liter", "1 liter", "1.63 grams"), "volume", "500 milliliters")):
            with self.subTest(d.states()):
                text = f"{d.amounts['strength'].aloud()}, {d.amounts['volume'].aloud()}, {d.amounts['weighed'].aloud()}"
                got = ec._likely(d, ec.places(text))
                self.assertEqual(got.is_off, off)
                self.assertTrue(ec.same(got.rather, the(rather)), got.question())

    def test_the_question(self):
        d = ec.doubts(SALTS, listed(("MS salts", "3.26 grams per liter", "1 liter", "4.26 grams")))[0]
        self.assertEqual(d.question(), "3.26 grams per liter in 1 liter is 3.26 grams, but you weighed 4.26. Did you mean 4.26 grams per liter?")
        self.assertEqual(d.to_check(), "3.26 grams per liter in 1 liter is 3.26 grams, but 4.26 grams were weighed.")
        d = diluted("kanamycin", "50 mg/mL", "5 mL", "500 mL", "50 micrograms per mL")
        self.assertRegex(d.question(), r"^5 milliliters of a 50 milligram per milliliter stock in 500 milliliters makes 500 micrograms per milliliter, "
                                       r"not 50\. Which number is off\?$")

    def test_a_ph(self):
        for text, asks in (("pH came to 74.", "A pH of 74 can't be. Did you mean 7.4?"), ("The pH is 5.7.", None), ("Set the pH to 14.5.", "A pH of 14.5 can't be. "
                           "Which number is off?"), ("The pH meter, a pH 1450, is broken.", None), ("We tested pH 40 percent buffer.", None)):
            with self.subTest(text):
                self.assertEqual([d.question() for d in ec.doubts(text, None)], [asks] if asks else [])

    def test_amounts_of_two_things_aren_t_held_against_each_other(self):
        self.assertFalse(weighed("leaf", "120 nanograms per microliter", "50 microliters", "100 milligrams").belongs())
        self.assertTrue(weighed("agarose", "1 percent", "100 mL", "10 grams").belongs(), "a decimal point")
        self.assertTrue(diluted("IPTG", "1 molar", "500 microliters", "100 mL", "0.5 millimolar").belongs())
        self.assertTrue(diluted("kanamycin", "50 mg/mL", "500 microliters", "500 mL", "50 mg/mL").belongs(), "a unit, a thousand times off")

    def test_one_volume_for_all_of_it(self):
        text = "MS plates. 1 liter, sucrose 20 grams per liter, weighed 20.02 grams. Agar 8 grams per liter, and I weighed 6.0 grams."
        sucrose, agar = ("sucrose", "20 grams per liter", "1 liter", "20.02 grams"), ("agar", "8 grams per liter", "", "6.0 grams")
        self.assertEqual([d.what for d in ec.doubts(text, listed(sucrose, agar))], ["agar"])
        self.assertEqual(ec.doubts(text, listed(agar)), [], "nothing says what it went into")
        two = text + " Tryptone 10 grams per liter in 500 mL, 5 grams."
        self.assertEqual(ec.doubts(two, listed(sucrose, agar, ("tryptone", "10 grams per liter", "500 mL", "5 grams"))), [], "into which?")

    def test_what_they_have_always_made(self):
        class Known:
            """(usual.Known, as far as this goes)"""
            def __init__(self, *was, right=()):
                self.was, self.right = was, right

            def of(self, what):
                return [(the(a), usual) for name, a, usual in self.was if ec.which.words(name) == ec.which.words(what)]

            def usually(self):
                return [(name, the(a)) for name, a, usual in self.was if usual]

            def is_right(self, what, strength, came_to):
                return (what, came_to) in self.right
        salts = listed(("MS salts", "3.26 grams per liter", "1 liter", "5.6 grams"))
        text = SALTS.replace("weighed 4.26", "weighed 5.6")
        self.assertIsNone(ec.doubts(text, salts)[0].rather)
        for usual, because in ((True, "as usual"), (False, "like last time")):
            (d,) = ec.doubts(text, salts, Known(("MS salts", "5.6 grams per liter", usual)))
            self.assertIn(f"Did you mean 5.6 grams per liter, {because}?", d.question())
        self.assertEqual(ec.doubts(text, salts, Known(right=[("MS salts", 5.6)])), [])
        alone = "The rooting medium has MS salts at 3.26 grams per liter."
        (d,) = ec.doubts(alone, None, Known(("MS salts", "4.26 grams per liter", True)))
        self.assertEqual(d.question(), "You said 3.26 grams per liter of MS salts, and usually it's 4.26. Did you mean 4.26 grams per liter?")
        for other in (Known(("MS salts", "4.26 grams per liter", False)), Known(("MS salts", "1.63 grams per liter", True)), Known(("sucrose", "4.26 grams per liter", True))):
            self.assertEqual(ec.doubts(alone, None, other), [])
        self.assertEqual(ec.doubts("Sucrose at 20 grams per liter.", None, Known(("sucrose", "30 grams per liter", True))), [], "two recipes")


class TheSecondLook(unittest.TestCase):
    """The model leaves out amounts that were said, and never made one up: so it is asked for those once more, with the
    entry's own amounts to choose from."""

    def test_what_was_left_out(self):
        first = listed(("kanamycin", "50 mg/mL", "5 mL", "", "50 micrograms per mL"), name="diluted")
        more = ec.left_out(KAN, first)
        self.assertEqual(more.of, [("diluted", 0, "volume")])
        self.assertEqual(more.schema["properties"]["1"]["enum"], ["500 mL", "none"], "(5 mL is what was added)")
        self.assertEqual(ec.doubts(KAN, first), [])
        whole = ec.put_in(first, more, {"1": "500 mL"})
        self.assertEqual(len(ec.doubts(KAN, whole)), 1)
        self.assertEqual(first["diluted"][0]["volume"], "", "the first list is as it was")

    def test_it_stands_in_the_other_list(self):
        """"The bottle is 400 mL.": in two of four lists the model had that beside the strength alone, on the box."""
        text = "Plates today. The bottle is 400 mL. Rifampicin is 25 micrograms per mL from a 25 mg per mL stock, so I put in 1 mL."
        def got(strength="25 micrograms per mL", of="Rifampicin"):
            return {"weighed": listed((of, strength, "400 mL", ""))["weighed"],
                    "diluted": listed(("rifampicin stock", "25 mg per mL", "1 mL", "", "25 micrograms per mL"), name="diluted")["diluted"]}
        (d,) = ec.doubts(text, got())
        self.assertTrue(d.question().startswith("1 milliliter of a 25 milligram per milliliter stock in 400 milliliters makes 62.5"), d.question())
        self.assertIsNone(ec.left_out(text, got()), "nothing to ask it a second time")
        for other in (got(of="Kanamycin"), got(strength="25 mg per mL")):
            self.assertEqual(ec.doubts(text, other), [])
            self.assertIsNotNone(ec.left_out(text, other))

    def test_nothing_to_ask(self):
        for of in (None, {}, listed(("MS salts", "3.26 grams per liter", "1 liter", "4.26 grams")), listed(("water", "", "", "")),
                   {"weighed": "no list"}, {"weighed": [7, None]}):
            self.assertIsNone(ec.left_out(SALTS, of), of)
        self.assertIsNone(ec.left_out("Salts at 3.26 grams per liter in 1 liter.", listed(("salts", "3.26 grams per liter", "1 liter", ""))), "no weight in it")

    def test_an_answer_that_is_none(self):
        first = listed(("kanamycin", "50 mg/mL", "5 mL", "", "50 micrograms per mL"), name="diluted")
        more = ec.left_out(KAN, first)
        for got in (None, {}, {"1": "none"}, {"1": 500}, {"2": "500 mL"}):
            self.assertEqual(ec.doubts(KAN, ec.put_in(first, more, got)), [], got)


class Their(unittest.TestCase):
    """What they say to the question."""
    D = weighed("MS salts", "3.26 grams per liter", "1 liter", "4.26 grams")

    def check(self, d: ec.Doubt, said: str, how: str, name: str = "", to: str = "", asked: str = "") -> None:
        with self.subTest(said):
            got = ec.answered(d, said, asked)
            self.assertEqual(got[:2], (how, name))
            self.assertTrue(got[2] is None if not to else ec.same(got[2], the(to)), got[2])

    def test_a_number(self):
        for said, name, to in (("4.26 grams per liter.", "strength", "4.26 grams per liter"), ("It was 1.2 liters.", "volume", "1.2 liters"),
                               ("No, I weighed 3.26 grams.", "weighed", "3.26 grams"), ("I weighed 3.3.", "weighed", "3.3 grams"),
                               ("Three point three.", "weighed", "3.3 grams"), ("The strength is 4.3.", "strength", "4.3 grams per liter")):
            self.check(self.D, said, "change", name, to)

    def test_right_as_it_stands(self):
        for said in ("No, that's right.", "It's fine.", "Leave it.", "Never mind.", "Neither.", "That's what I weighed."):
            self.check(self.D, said, "right")

    def test_only_which_one(self):
        for said, name in (("The volume.", "volume"), ("It's the weight, I think.", ""), ("What I weighed is wrong.", "weighed"), ("The concentration.", "strength")):
            self.check(self.D, said, "which" if name else ec.answered(self.D, said)[0], name or ec.answered(self.D, said)[1])
        self.check(self.D, "5.5", "change", "weighed", "5.5 grams", asked="weighed")

    def test_something_else(self):
        for said in ("What time is it?", "How much is 3.26 times 2?", "Set a timer for ten minutes.", "I weighed 3 grams and then 4 grams of it."):
            self.check(self.D, said, "")

    def test_of_a_dilution(self):
        d = diluted("kanamycin", "50 mg/mL", "5 mL", "500 mL", "50 micrograms per mL")
        for said, name, to in (("500 microliters.", "added", "500 microliters"), ("I added half a milliliter.", "added", "0.5 mL"),
                               ("The final is 500 micrograms per milliliter.", "final", "500 micrograms per mL"), ("The total was 5 liters.", "volume", "5 liters")):
            self.check(d, said, "change", name, to)


class PutRight(unittest.TestCase):
    def test_only_that_number(self):
        (d,) = ec.doubts(SALTS, listed(("MS salts", "3.26 grams per liter", "1 liter", "4.26 grams"), ("sucrose", "30 grams per liter", "1 liter", "30.02 grams")))
        self.assertEqual(ec.put_right(SALTS, d, "strength", d.rather), SALTS.replace("3.26", "4.26"))

    def test_there_too(self):
        old, new = the("3.26 grams per liter"), the("4.26 grams per liter")
        for text, right in (("Makes MS at 3.26 g/L.", "Makes MS at 4.26 g/L."), ("3260 milligrams per liter of it.", "4.26 grams per liter of it."),
                            ("Weighed 3.26 grams.", None), ("MS at 13.26 g/L.", None), ("", None)):
            with self.subTest(text):
                self.assertEqual(ec.put_right_there_too(text, old, new), right)


class WhatComesLater(unittest.TestCase):
    NOW = datetime(2026, 12, 24, 17, 40)   # (a Thursday)

    def later(self, text: str, *these) -> list[str]:
        return [f"{x.what} {x.at:%a}" for x in ec.later(text, {"later": [{"what": what, "when": when} for what, when in these]}, self.NOW)]

    def test_theirs_to_do(self):
        for text, what, when, offered in (
                ("Tomorrow I'll miniprep it.", "miniprep it", "tomorrow", "Fri"), ("I will check the plates on Friday.", "check the plates", "on Friday", "Fri"),
                ("The plates have to be moved on Friday, I have to pour the plates then.", "pour the plates", "on Friday", "Fri"),
                ("They rest until Monday, then I have to move them to selection.", "move them to selection", "until Monday", "Mon"),
                ("Tell Dave we will clean the hood on Tuesday.", "clean the hood", "on Tuesday", "Tue")):
            with self.subTest(text):
                self.assertEqual(self.later(text, (what, when)), [f"{what} {offered}"])

    def test_not_theirs_or_says_nothing(self):
        for text, what, when in (("Dave said he will come by on Friday to look at the centrifuge.", "look at the centrifuge", "on Friday"),
                                 ("Kim will pour the plates on Friday.", "pour the plates", "on Friday"), ("Tomorrow I'll check it.", "check it", "tomorrow"),
                                 ("I will check the plates on Friday.", "check the seedlings", "on Friday"), ("I will check the plates on Friday.", "check the plates", "on Monday"),
                                 ("I will check the plates.", "check the plates", ""), ("I checked the plates on Friday.", "check the plates", "yesterday")):
            with self.subTest(text, what=what):
                self.assertEqual(self.later(text, (what, when)), [])
        for got in (None, {}, {"later": "x"}, {"later": [None, 3, {}]}):
            self.assertEqual(ec.later("I will check the plates on Friday.", got, self.NOW), [])


class InShort(unittest.TestCase):
    LONG = ("Um, okay, so today I made the washing medium for the leaf discs and it took a while. It has 0.35 molar glucose, "
            "and raffinose at 0.35 molar as well. Sucrose is 20 grams per liter in there. And then the gelrite, that's 3.5 grams per liter. "
            "I set the pH to 5.6 and autoclaved it for 15 minutes, and, uh, then I poured 18 plates of it.")

    def short(self, *lines, title="Washing medium") -> list[str] | None:
        return ec.short(self.LONG, {"title": title, "lines": [*lines]})

    def test_as_the_model_wrote_it(self):
        lines = ["0.35 molar glucose, 0.35 molar raffinose", "Sucrose 20 grams per liter", "pH 5.6, autoclaved 15 minutes, poured 18 plates"]
        self.assertEqual(self.short(*lines), ["Washing medium", *lines])
        self.assertEqual(self.short(*(f"- {x}" for x in lines), title="Washing medium."), ["Washing medium", *lines])

    def test_their_own_words_where_a_line_doesn_t_hold(self):
        gelrite = "And then the gelrite, that's 3.5 grams per liter."
        for wrong, theirs in (("Gelrite 35 grams per liter", gelrite), ("Gelrite 20 grams per liter", f"Sucrose is 20 grams per liter in there. {gelrite}"),
                              ("pH 5.6, autoclaved 40 minutes", "I set the pH to 5.6 and autoclaved it for 15 minutes, and then I poured 18 plates of it.")):
            with self.subTest(wrong):
                self.assertEqual(self.short("Glucose 0.35 molar", wrong, "Raffinose 0.35 molar")[1:], ["Glucose 0.35 molar", theirs, "Raffinose 0.35 molar"])

    def test_none(self):
        for lines in ((), ("Added 7 percent glycerol to the tubes",), (self.LONG,)):
            self.assertIsNone(self.short(*lines), lines)
        self.assertIsNone(self.short("Poured 18 plates", title="Medium for 40 plates"))
        for got in (None, {}, {"title": "x"}, {"title": "x", "lines": "y"}):
            self.assertIsNone(ec.short(self.LONG, got))


class OnTheWay(unittest.TestCase):
    """What entries need of the parser and the notebook."""

    def test_so_much_per_liter_and_then_so_much_of_it(self):
        for said, two in (("10 grams per liter, 5 grams of it", ["10 g/L", "5 g"]), ("5 grams, 10 grams per liter", ["5 g", "10 g/L"]),
                          ("2.5 grams per liter for 800 mL", ["2.5 g/L", "800 mL"])):
            self.assertEqual([f"{p.amount.value:g} {p.amount.code}" for p in ec.places(said)], two, said)
            self.assertEqual({f"{v:g} {c}" for v, c in quickparse.written_quantities(said)}, {*two}, said)

    def test_puck_s_lines_and_theirs(self):
        block = f"> {notebook.IN_SHORT} Medium\n> - pH 5.8"
        self.assertEqual(notebook.parted(f"{block}\n\nToday I made it.\n\n> quoted"), (block, "Today I made it.\n\n> quoted"))
        self.assertEqual(notebook.parted("> quoted by them\n\nToday."), ("", "> quoted by them\n\nToday."))
        self.assertEqual(notebook.parted(""), ("", ""))

    def test_on_top_and_off_again(self):
        for end in ("\n", "\r\n"):
            with self.subTest(repr(end)), tempfile.TemporaryDirectory() as tmp:
                page = Path(tmp) / "2026" / "2026-12-24.md"
                page.parent.mkdir()
                was = f"# Thursday{end}{end}## 14:17{end}{end}I made it.{end}With care.{end}{end}## 15:00{end}{end}Second.{end}".encode()
                page.write_bytes(was)
                for block in (f"> {notebook.IN_SHORT} Medium\n> - pH 5.8", f"> {notebook.BY_PUCK} 74 is no pH.", ""):
                    e = notebook.read_day(page)[1][0]
                    notebook.put_on_top(page, 0, e.sha, block)
                    now = notebook.read_day(page)[1]
                    self.assertEqual(notebook.parted(now[0].text), (block, "I made it.\nWith care."))
                    self.assertEqual(now[1].text, "Second.")
                self.assertEqual(page.read_bytes(), was, "their words, to the letter")
                with self.assertRaises(notebook.Changed):
                    notebook.put_on_top(page, 1, e.sha, "> x")
                with self.assertRaises(ValueError):
                    notebook.put_on_top(page, 0, notebook.read_day(page)[1][0].sha, "> x\nI never said this.")

    def test_the_last_one_in_short(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(notebook.last_in_short(root))
            page = notebook.add_entry("I made it.", datetime(2026, 12, 24, 14, 17), root)
            self.assertEqual(notebook.last_in_short(root), ("2026-12-24 14:17", []))
            for block, lines in ((f"> {notebook.IN_SHORT} Medium\n> - pH 5.8\n> - **To check:** a pH of 74 can't be.", ["Medium", "pH 5.8", "To check: a pH of 74 can't be."]),
                                 (f"> {notebook.IN_SHORT}\n> - pH 5.8", ["pH 5.8"]),
                                 (f"> {notebook.BY_PUCK}\n> - **To check:** a pH of 74 can't be.\n> - **Later:** check the plates, Friday 25 December", [])):
                notebook.put_on_top(page, 0, notebook.read_day(page)[1][0].sha, block)
                self.assertEqual(notebook.last_in_short(root), ("2026-12-24 14:17", lines))
            self.assertEqual(notebook.last_entry(root), ("2026-12-24 14:17", "I made it."))


class TheMicroSign(unittest.TestCase):
    """A quote carrying a micro sign. The model writes "50 uL" where they said "50 µL", and before the sign was folded
    onto that "u" it was thrown away with the punctuation instead: the true quote matched nothing, and "50 L" -- a
    millionfold out -- matched everything (2026-12-25)."""

    ENTRY = "Plated the marjoram callus onto RM2 with 50 µL of nystatin stock and 2 µM BAP."

    def test_the_sign_and_the_u_are_the_same_quote(self):
        """And what is kept is the sign as they wrote it, whichever of the three the model sent."""
        for wrote in ("50 µL of nystatin stock", "50 uL of nystatin stock", "50 μL of nystatin stock"):
            with self.subTest(wrote):
                self.assertEqual(ec.quoted(self.ENTRY, wrote), "50 µL of nystatin stock")

    def test_the_same_number_of_litres_is_not(self):
        """The one that mattered: without the sign, "50 µL" and "50 L" read alike."""
        self.assertEqual(ec.quoted(self.ENTRY, "50 L of nystatin stock"), "")
        self.assertEqual(ec.quoted(self.ENTRY, "50 mL of nystatin stock"), "")

    def test_a_strength_keeps_its_prefix(self):
        self.assertEqual(ec.quoted(self.ENTRY, "2 uM BAP"), "2 µM BAP")
        for wrote in ("2 mM BAP", "2 M BAP", "2 nM BAP"):
            with self.subTest(wrote):
                self.assertEqual(ec.quoted(self.ENTRY, wrote), "")

    def test_flat_folds_it(self):
        self.assertEqual(ec.flat("50 µL"), ec.flat("50 uL"))
        self.assertNotEqual(ec.flat("50 µL"), ec.flat("50 L"))


class InTheirCharacters(unittest.TestCase):
    """What is kept is the run as it stands in the entry, not the model's rendering of it. The comparison ignores case
    and the micro sign, as it must; storing the model's spelling then put "5 mm" in a register where they had written
    5 mM, and millimetres are not millimolar (2026-12-25)."""

    ENTRY = ("Made the wash buffer up with 5 mM MgCl2 and 50 µL of nystatin. Sodium citrate at 2.94 grams per liter, "
             "and MS salts at 4.4 grams per liter.")

    def test_their_case_is_kept_where_a_unit_turns_on_it(self):
        self.assertEqual(ec.quoted(self.ENTRY, "5 mm MgCl2"), "5 mM MgCl2")
        self.assertEqual(ec.quoted(self.ENTRY, "50 uL of nystatin"), "50 µL of nystatin")

    def test_a_capital_only_from_starting_a_sentence_is_not_kept(self):
        """Or a list of components would be capitalised by where in the sentence each one fell."""
        self.assertEqual(ec.quoted(self.ENTRY, "sodium citrate at 2.94 grams per liter"),
                         "sodium citrate at 2.94 grams per liter")

    def test_a_name_that_is_capitals_keeps_them(self):
        self.assertEqual(ec.quoted(self.ENTRY, "ms salts at 4.4 grams per liter"), "MS salts at 4.4 grams per liter")

    def test_a_run_whose_numbers_were_rewritten_keeps_the_models_words(self):
        """quickparse.normalize turns "1,500" into "1500", and a rewritten run cannot be pointed back at: rather than
        guess at a span, the model's own words stand, as they did before."""
        spun = "I spun it at 1,500 g for ten minutes."
        self.assertEqual(ec.quoted(spun, "1500 g for ten minutes"), "1500 g for ten minutes")
        self.assertEqual(ec.quoted(spun, "1,500 g for ten minutes"), "1,500 g for ten minutes")

    def test_a_run_written_two_ways_is_left_to_the_model(self):
        """Both stand in the entry and they are not spelled alike: there is no telling which was meant."""
        twice = "Added 50 µL to the first and 50 uL to the second."
        self.assertEqual(ec.quoted(twice, "50 uL"), "50 uL")

    def test_a_quote_that_never_stood_there_is_still_refused(self):
        for wrote in ("50 L of nystatin", "5 nM MgCl2", "sodium citrate at 29.4 grams per liter"):
            with self.subTest(wrote):
                self.assertEqual(ec.quoted(self.ENTRY, wrote), "")


if __name__ == "__main__":
    unittest.main()
