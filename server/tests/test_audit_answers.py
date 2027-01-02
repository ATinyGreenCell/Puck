"""What the audit of what Puck says found (2026-12-19), pinned so it stays fixed: wrong numbers said aloud, a lab
entry's words on their way to a search engine, a number the weaker recognizer brought in with a lab word. One test
class per finding, named for what must hold. The box and the web are faked; nothing here writes outside a
temporary folder."""

import json
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from puck_server import lab, labwords, molar_masses, notebook, quickparse, record, review, roomnoise, speech, sums
from puck_server.brain import Conversation
from puck_server.lookup import Page
from puck_server.text import speakable
from puck_server.tiiny_brain import CANT_GUESS, LOOKING, NOT_SURE, TiinyBrain

import quick


def _line(text: str, done: bool = False) -> bytes:
    obj = {"message": {"role": "assistant", "content": text}, "done": done}
    if done:
        obj["done_reason"] = "stop"
    return json.dumps(obj).encode() + b"\n"


class _Box:
    """The Tiiny bridge, scripted: each chat request gets the next script (a list of pieces of text). A request
    for a calculator's inputs is told the calculator doesn't apply, and uses no script."""

    def __init__(self, *scripts):
        self.scripts, self.requests = list(scripts), []

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        self.requests.append(body)
        if "format" in body:
            return web.json_response({"message": {"role": "assistant", "content": json.dumps({"applies": False})},
                                      "done": True})
        resp = web.StreamResponse()
        await resp.prepare(request)
        for piece in self.scripts.pop(0) if self.scripts else []:
            await resp.write(_line(piece))
        await resp.write(_line("", done=True))
        await resp.write_eof()
        return resp


class _Web:
    def __init__(self, pages=()):
        self.pages, self.asked = list(pages), []

    async def search(self, query):
        self.asked.append(query)
        return list(self.pages)

    async def close(self):
        pass


class _Answers(quick.Case):
    """The brain against a scripted box, with no bench file, no memory and a notebook of its own."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name)),
                      mock.patch.object(lab, "read", return_value="")):
            patch.start()
            self.addCleanup(patch.stop)

    async def answer(self, question, *scripts, pages=(), lookups=True, convo=None, look_up=None):
        """What Puck says to `question`, and what was sent to the search engine."""
        box = _Box(*scripts)
        app = web.Application()
        app.router.add_post("/api/chat", box.chat)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        searches = _Web(pages) if lookups else None
        brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(server.make_url("")), tiiny_model="m"), searches)
        self.addAsyncCleanup(brain.close)
        convo = convo if convo is not None else Conversation()
        said = [s async for s in (brain.look_up(convo, question, look_up) if look_up is not None
                                  else brain.reply(convo, question))]
        return said, (searches.asked if searches else [])


# ---- 1. lab maths set up with a number nobody gave --------------------------------------------------------

class LabMathsIsMadeOfWhatTheyGave(_Answers):
    """"Two flasks of 250 mL of 10 mM magnesium chloride": the calculators declined it for the count, the model
    weighed it with the anhydrous salt's molar mass out of its own memory, and Puck said "Weigh 0.476 grams" --
    the hexahydrate needs 1.017. The table would have asked which form is on the bottle."""

    async def test_a_molar_mass_out_of_the_models_memory_is_not_said(self):
        said, _ = await self.answer("I need two flasks of 250 mL of 10 mM magnesium chloride. How many grams in total?",
                                    ["Weigh [= 2 * 0.25 * 0.010 * 95.21] grams in total."])
        self.assertEqual(said, [CANT_GUESS])

    async def test_their_own_numbers_still_make_a_sum(self):
        said, _ = await self.answer("240 seeds, and 15 percent of them go in the cold. How many is that?", ["That's [= 15% of 240]."])   # ("What's 15 percent of 240?" is Puck's own by now)
        self.assertEqual(said, ["That's 36."])
        said, _ = await self.answer("I'm pouring twelve plates of 2% agar at 25 mL each. How much medium do I make?",
                                    ["Make [= 12 * 25] milliliters."])
        self.assertEqual(said, ["Make 300 milliliters."])

    def test_what_counts_as_given(self):
        self.assertTrue(sums.is_given(0.25, {250.0}))       # 250 mL in litres
        self.assertTrue(sums.is_given(0.010, {10.0}))       # 10 mM as molar
        self.assertTrue(sums.is_given(3600, set()))         # an hour
        self.assertTrue(sums.is_given(1000, set()))         # a unit's size
        self.assertFalse(sums.is_given(95.21, {2.0, 250.0, 10.0}))
        self.assertEqual(sums.made_of("2 * 0.25 * 0.010 * 95.21"), [2.0, 0.25, 0.01, 95.21])
        self.assertEqual(sums.made_of("round(4.5 ^ 2, 1) + 10^9"), [4.5, 10.0])   # not exponents, not places


# ---- 2. a number said in words inside a sum -----------------------------------------------------------------

class NumberWordsInASumAreRefused(unittest.TestCase):
    """The words between the numbers were dropped as what they count, "half", "million" and "squared" with them:
    "[= half of 250] milliliters" was said as 250, "[= 1.5 million / 3] cells" as 0.5."""

    def test_refused_rather_than_dropped(self):
        for inside in ("half of 250", "1.5 million / 3", "pi * 4.5 squared", "2 thousand / 4", "twice 40",
                       "3 dozen * 2", "2 and a half * 4", "one point five * 2"):
            self.assertIsNone(sums.work_out(inside), inside)
        self.assertIn(sums.FAILED, sums.work_out_in("Pour [= half of 250] milliliters into each flask."))

    def test_what_they_count_is_still_left_out(self):
        self.assertEqual(sums.work_out("3 people * 90 days"), "270")
        self.assertEqual(sums.work_out("2 liters per day * 3 * 90"), "540")

    def test_round_goes_half_up(self):
        for inside, said in (("round(2.5)", "3"), ("round(0.125, 2)", "0.13"), ("round(2.675, 2)", "2.68"),
                             ("round(-2.5)", "-3"), ("round(1234, -1)", "1,230"), ("round(2.567, 1)", "2.6")):
            self.assertEqual(sums.work_out(inside), said, inside)
        self.assertIsNone(sums.work_out("round(2.5, 100)"))


# ---- 3. both ends of a range -----------------------------------------------------------------------------

class EveryNumberOfARangeIsChecked(_Answers):
    """Only the number with the unit beside it was checked: off a page that says 50 µg/mL, "use 5 to 50" was said."""

    PAGE = [Page("protocols.io", "Agrobacterium selection", "Select transformants on kanamycin at 50 µg/mL.")]

    async def test_the_low_end_off_a_page(self):
        for answer in ("Use 5 to 50 micrograms per milliliter of kanamycin, according to protocols.io.",
                       "Use between 5 and 50 micrograms per milliliter of kanamycin, according to protocols.io.",
                       "Use 5, 25 or 50 micrograms per milliliter of kanamycin, according to protocols.io."):
            said, _ = await self.answer("Look up kanamycin for Agrobacterium selection", [answer], pages=self.PAGE,
                                        look_up="kanamycin Agrobacterium selection")
            self.assertEqual(said, [LOOKING, NOT_SURE], answer)

    async def test_the_low_end_beside_their_own_number(self):
        said, _ = await self.answer("Is 50 micrograms per milliliter of kanamycin right for Agrobacterium?",
                                    ["Yes, 5 to 50 micrograms per milliliter is the usual range for Agrobacterium."])
        self.assertNotIn("5 to 50", " ".join(said))

    async def test_a_range_that_is_on_the_page_is_said(self):
        page = [Page("protocols.io", "Agrobacterium selection", "Select on kanamycin at 25 to 50 µg/mL.")]
        said, _ = await self.answer("Look up kanamycin for Agrobacterium selection",
                                    ["Use 25 to 50 micrograms per milliliter, according to protocols.io."], pages=page,
                                    look_up="kanamycin Agrobacterium selection")
        self.assertEqual(said, [LOOKING, "Use 25 to 50 micrograms per milliliter, according to protocols.io."])

    def test_a_pages_between_says_both_ends(self):
        self.assertEqual(quickparse.written_quantities("between 5 and 50 µg/mL"), {(5.0, "ug/mL"), (50.0, "ug/mL")})


# ---- 4. lookups off ---------------------------------------------------------------------------------------

class WithLookupsOffAStrengthIsStillChecked(_Answers):
    """With PUCK_LOOKUPS=off the strength guard was off too: "500 micrograms per milliliter of rifampicin" was said
    plainly, where 10 to 50 is right. With lookups on it comes with a warning; off, it now does too."""

    async def test_said_with_its_warning(self):
        said, searched = await self.answer("How much rifampicin for Agrobacterium?",
                                           ["Use 500 micrograms per milliliter of rifampicin."], lookups=False)
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith("I couldn't check this, so don't trust it:"), said)

    async def test_a_volume_from_memory_is_still_said(self):
        said, _ = await self.answer("How do I store competent cells?", ["Freeze 50 microliter aliquots at minus 80."],
                                    lookups=False)
        self.assertEqual(said, ["Freeze 50 microliter aliquots at minus 80."])


# ---- 5. a lab entry and a note never word a web search ------------------------------------------------------

class TheirRecordsStayHome(_Answers):
    """Their words leave the house only where they said them aloud. A dictated entry was kept out of their_words(),
    but that only mattered while a page was in view: "how dry is that ethanol supposed to be?" after an entry
    sent its supplier, lot and sample name to the search engine."""

    ENTRY = "My lab entry: Northwind Chemical anhydrous ethanol, lot 4471, patient sample Doe-17 on three angstrom sieves."

    def convo(self, text):
        c = Conversation()
        c.messages += [{"role": "user", "content": text, "dictated": True},
                       {"role": "assistant", "content": "It's in your notebook."}]
        return c

    async def test_a_follow_up_question_searches_without_the_entry(self):
        _, searched = await self.answer(
            "How dry is that ethanol supposed to be?",
            ["SEARCH: Northwind Chemical anhydrous ethanol lot 4471 Doe-17 water content"], ["It is very dry. "],
            convo=self.convo(self.ENTRY), pages=[Page("example.org", "Ethanol", "Under 0.1 percent water.")])
        self.assertEqual(len(searched), 1, searched)
        for private in ("Northwind", "4471", "Doe", "angstrom"):
            self.assertNotIn(private, searched[0])
        self.assertIn("ethanol", searched[0])   # what they asked aloud still goes

    async def test_look_that_up_after_a_note(self):
        _, searched = await self.answer("Look that up", ["Rivera isolate JX117 lysis"], ["Lysis is fast. "],
                                        convo=self.convo("Note that the Rivera patient isolate JX117 lysed at an MOI of 5"),
                                        pages=[Page("example.org", "Lysis", "Phage lysis.")], look_up="")
        self.assertFalse(any("JX117" in q or "Rivera" in q for q in searched), searched)

    def test_keep_notes_home(self):
        c = self.convo(self.ENTRY)
        c.messages.append({"role": "user", "content": "Is anhydrous ethanol hygroscopic?"})
        self.assertEqual(c.keep_notes_home("anhydrous ethanol Doe-17 lot 4471"), "anhydrous ethanol")


# ---- 7. the two recognizers ---------------------------------------------------------------------------------

class OnlyTheLabWordsComeFromParakeet(unittest.TestCase):
    """A number beside a lab word came in with it from the weaker recognizer: "1000X kanomycin" (Cohere) beside
    "100X kanamycin" (Parakeet) became "100X", a stock read as ten times weaker than it is."""

    LAB = {labwords.flat(w) for w in speech.lab_words()} - {"puck"}

    def test_coheres_numbers_stay(self):
        for heard, parakeet, right in (
                ("Pour fifty kanomycin plates", "Pour fifteen kanamycin plates", "Pour fifty kanamycin plates"),
                ("How much 1000X kanomycin stock for 250 mL?", "How much 100X kanamycin stock for 250 mL?",
                 "How much 1000X kanamycin stock for 250 mL?"),
                ("I need sixty spectinomicin plates", "I need sixteen spectinomycin plates", "I need sixty spectinomycin plates"),
                ("Make 200 mL with 100 ampacillin", "Make 200 mL with 1000 ampicillin", "Make 200 mL with 100 ampicillin")):
            self.assertEqual(labwords.with_lab_words(heard, parakeet, self.LAB), right)

    def test_the_lab_word_still_comes(self):
        self.assertEqual(labwords.with_lab_words("Is canna mycin light sensitive?", "Is kanamycin light sensitive?", self.LAB),
                         "Is kanamycin light sensitive?")


# ---- 8. the model's own conversions ------------------------------------------------------------------------

class ConversionsAreCheckedHoweverJoined(unittest.TestCase):
    """Only "which is", "that's", "i.e." and "=" were read as saying an amount again: "540 liters (about 47.55
    gallons)" and "a 25 kilogram sack is about 25 pounds" were said."""

    def test_wrong_ones(self):
        for said in ("That's 540 liters (about 47.55 gallons).", "That's 540 liters, roughly 47.55 gallons.",
                     "That's 540 liters, so about 47.55 gallons.", "That's 540 liters so about 47.55 gallons.",
                     "A 25 kilogram sack is about 25 pounds.", "That's 540 L (47.55 gal)."):
            self.assertFalse(sums.conversion_checks_out(said), said)

    def test_right_ones_and_two_amounts(self):
        for said in ("That's 540 liters (about 142.7 gallons).", "That's 540 liters, roughly 142.7 gallons.",
                     "A 25 kilogram sack is about 55 pounds.", "Use 200 mL of stock, 1.8 L of diluent.",
                     "Make 1 L (500 mL per flask).", "Use 200 mL of stock, about 1.8 L of diluent.",
                     "Use 200 milliliters of stock, or 1.8 liters of diluent."):
            self.assertTrue(sums.conversion_checks_out(said), said)


# ---- 9. sodium citrate ------------------------------------------------------------------------------------

class SodiumCitrateMonobasicIsNotTrisodium(unittest.TestCase):
    """"Sodium citrate monobasic" (214.11) and "dibasic" (263.11) were weighed as trisodium citrate dihydrate."""

    def test_asked_for_rather_than_swapped(self):
        for name in ("sodium citrate monobasic", "sodium citrate dibasic", "dibasic sodium citrate"):
            self.assertIsNone(molar_masses.lookup(name).mw, name)
        question = "How many grams of sodium citrate monobasic do I need for 100 mL of 0.1 M?"
        self.assertIsNone(quickparse.detect(question))
        ask = quickparse.form_question(question)
        self.assertIn("monobasic", ask)
        self.assertNotIn("294", ask)
        self.assertNotIn("trisodium", ask)
        described = molar_masses.describe("What's the molar mass of sodium citrate monobasic?")
        self.assertNotIn("294", described)

    def test_tribasic_is_still_trisodium(self):
        self.assertEqual(molar_masses.lookup("sodium citrate tribasic").mw, 294.10)
        self.assertEqual(molar_masses.lookup("sodium citrate").mw, 294.10)
        # ...and "monobasic" said again of the one that is monobasic by name is still that one
        self.assertEqual(molar_masses.with_form("sodium phosphate monobasic", "the monobasic monohydrate").mw, 137.99)
        self.assertEqual(molar_masses.lookup("sodium phosphate monobasic monohydrate").mw, 137.99)

    def test_a_form_it_does_not_have_reads_properly(self):
        said = molar_masses.describe("What's the molar mass of potassium acetate trihydrate?")
        self.assertNotIn(", and .", said)


# ---- smaller ones -------------------------------------------------------------------------------------------

class TheReportHidesCodesInTracebacks(unittest.TestCase):
    """The exception's own line went into the notebook's report whole, token and all."""

    def test_hidden(self):
        at = datetime(2026, 12, 16, 9, 0, 0)
        lines = [review.Line(at, "1", "INFO", "puck_server.session", "heard 1.0s of speech at -30.0 dBFS: 'What time is it?'"),
                 review.Line(at, "1", "ERROR", "puck_server.session", "it failed with key=abcdef123456"),
                 review.Line(at, "1", "ERROR", "puck_server.app", "boom"),
                 review.Line(at, "1", "", "", "Traceback (most recent call last):"),
                 review.Line(at, "1", "", "", "ValueError: the pairing token=deadbeefcafe0 was refused")]
        report = review.render(review.assemble(lines, date(2026, 12, 16)))
        self.assertNotIn("deadbeefcafe0", report)
        self.assertNotIn("abcdef123456", report)
        self.assertIn("token=[hidden]", report)


class SideBySideOverALongBlank(unittest.TestCase):
    def test_quick(self):
        with quick.at_most(0.5):   # was 4 s for the first
            quickparse.side_by_side("1" + " " * 40000 + "mg")
            quickparse.side_by_side("1" + " \n" * 20000 + "mg")

    def test_the_same_sentences(self):
        page = "When drying 250 mL of 95% ethanol,   try about 65 g of sieves.\n\n\n  Keep it   sealed."
        self.assertIn((260.0, "g/L"), {(round(v, 2), u) for v, u in quickparse.side_by_side(page)})


class RoomNoiseIsKeptWhole(unittest.TestCase):
    def test_written_in_one_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            room = roomnoise.Room(60.0, -60.0, -55.0, -50.0, -20.0, "2026-12-19T10:00:00")
            with mock.patch.object(roomnoise, "write_private", wraps=record.write_private) as written:
                roomnoise.save(room, Path(tmp))
                roomnoise.save(room, Path(tmp))
            self.assertEqual(written.call_count, 2)
            self.assertEqual(len(json.loads((Path(tmp) / "room-noise.json").read_text())), 2)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["room-noise.json"])


class ACentrifugesGIsNotGrams(unittest.TestCase):
    def test_said(self):
        self.assertEqual(speakable("At 14,000 g for 5 minutes."), "At 14,000 times g for 5 minutes.")
        self.assertEqual(speakable("Then 4000 g for 10 min."), "Then 4000 times g for 10 minutes.")
        self.assertEqual(speakable("Weigh 1,000 g of agar."), "Weigh 1,000 grams of agar.")
        self.assertEqual(speakable("Add 100 g for 5 minutes."), "Add 100 grams for 5 minutes.")


if __name__ == "__main__":
    unittest.main()


class TheResultSaidTwice(unittest.TestCase):
    def test_a_restatement_in_digits_at_the_end_goes(self):
        from puck_server import sums
        self.assertEqual(sums.work_out_in("That's [= 0.15 * 240] 36."), "That's 36.")
        self.assertEqual(sums.work_out_in("Use [= 100 / 50] 2 mL tubes."), "Use 2 2 mL tubes.")
        self.assertEqual(sums.work_out_in("That's [= 0.15 * 240] 37."), "That's 36 37.")
        # A decimal said again is not cut in two at its point (37.5.5 µL, an audit of this fix):
        self.assertEqual(sums.work_out_in("Add [= 0.15 * 250] 37.5 µL."), "Add 37.5 37.5 µL.")
        self.assertEqual(sums.work_out_in("Use [= 49 / 4] 12.25 mL"), "Use 12.25 12.25 mL")
        self.assertEqual(sums.work_out_in("It's [= 3 * 0.4] 1.2."), "It's 1.2.")
        self.assertEqual(sums.work_out_in("Step [= 4 * 2] 8. Then stir."), "Step 8. Then stir.")
        self.assertEqual(sums.work_out_in("[= 0.15 * 240] is 36."), "36.")            # "36 is 36." (2026-12-19)
        self.assertEqual(sums.work_out_in("[= 0.15 * 240] is 37."), "36 is 37.")     # (only the same number)
