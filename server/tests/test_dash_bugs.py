"""The bug list on the dashboard: read, added to, ticked off, taken from; and an exchange that is flagged goes on it."""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import pages  # noqa: E402,F401  (finds node)
import test_audit_blind_dashboard as blind  # noqa: E402
from test_dash import Dash  # noqa: E402

from puck_server import bugs  # noqa: E402


class OnTheDashboard(Dash):
    async def listed(self):
        return (await self.get("/api/v1/bugs"))[1]["bugs"]

    async def test_reported_read_ticked_off_and_taken_off(self):
        self.assertEqual(await self.listed(), [])
        status, r = await self.post("/api/v1/bugs", {"text": "the screen flickers", "should": "stay on"})
        self.assertEqual((status, r["new"]), (200, True))
        self.assertFalse((await self.post("/api/v1/bugs", {"text": "The screen flickers."}))[1]["new"])
        await self.post("/api/v1/bugs", {"text": "you talk too fast"})
        first, second = await self.listed()
        self.assertEqual((first["text"], first["state"], [n["rest"] for n in first["notes"]]), ("the screen flickers", "I'll look at it tonight.", ["stay on"]))
        self.assertIn('"bugs_open": 2', json.dumps((await self.get("/api/v1/status"))[1]))
        self.assertEqual((await self.post("/api/v1/bugs/fixed", {"key": first["key"]}))[0], 200)
        self.assertEqual([(b["text"], b["done"]) for b in await self.listed()], [("you talk too fast", False), ("the screen flickers", True)])
        self.assertEqual((await self.post("/api/v1/bugs/remove", {"key": second["key"]}))[0], 200)
        self.assertEqual((await self.post("/api/v1/bugs/remove", {"key": second["key"]}))[0], 404)
        self.assertEqual(len(await self.listed()), 1)

    async def test_what_isnt_a_report_is_refused(self):
        for body in ({}, {"text": "  "}, {"text": "x" * 301}, {"text": "it hangs", "should": 7}):
            self.assertEqual((await self.post("/api/v1/bugs", body))[0], 400, body)
        for body in ({}, {"key": None}, {"key": "nothing"}):
            self.assertEqual((await self.post("/api/v1/bugs/fixed", body))[0], 404, body)
        self.assertEqual(await self.listed(), [])


class Flagged(Dash):
    def test_a_flag_is_a_report_and_taking_it_off_ends_it(self):
        turn, at = "20261224-203012-1f2a3b", datetime(2026, 12, 24, 20, 30, 12)
        bugs.flagged(turn, at)
        bugs.flagged(turn, at, "too long an answer")
        self.assertEqual([(b.text, b.about, b.pointed) for b in bugs.read()], [("what you did at 20:30", turn, True)], "once")
        bugs.unflagged(turn)
        self.assertEqual(bugs.read(), [])
        bugs.flagged(turn, at, "too long an answer")
        bugs.flagged("20261224-203040-aaaaaa", at)
        bugs.note(bugs.read()[0], "Needs", "it was slow")
        bugs.unflagged(turn)
        bugs.unflagged("20261224-203040-aaaaaa")
        self.assertEqual([b.text for b in bugs.read()], ["too long an answer"], "something came of that one")


class OnThePage(blind.TalkedTo):
    HELPERS, note, texts = blind.WordsBeingWritten.HELPERS, blind.WordsBeingWritten.note, blind.WordsBeingWritten.texts
    at_the_page = blind.WordsBeingWritten.at_the_page

    async def test_reported_and_ticked_off(self):
        await self.at_the_page("""
          await page.until(() => page.text().includes('say "that was a bug"'));
          page.type(page.$$('input').find((i) => i.getAttribute('aria-label') === 'what went wrong'), 'the screen flickers');
          page.button('Report').click();
          await page.until(() => /^On the list/.test(page.toast()) && page.$$('.row').some((r) => r.textContent.startsWith('the screen flickers')));
        """, at="#/puck")
        self.assertEqual([b.text for b in bugs.read()], ["the screen flickers"])
        bugs.note(bugs.read()[0], "Needs", "It took too long")
        seen = await self.at_the_page("""
          const row = await page.until(() => page.$$('.row').find((r) => r.textContent.startsWith('the screen flickers')));
          const said = row.textContent;
          page.$('button.switch', row).click();
          await page.until(() => /^Ticked off/.test(page.toast()) && page.text().includes('Fixed (1)'));
          return said;
        """, at="#/puck")
        self.assertIn("I can't fix that one myself. It took too long.", seen)
        self.assertTrue(bugs.read()[0].done)


class TheBenchmark(blind.TalkedTo):
    """How many of its own old bugs a model mends (bench/20261220-puckcoder), on the Nightly tab."""
    HELPERS, note, texts = blind.WordsBeingWritten.HELPERS, blind.WordsBeingWritten.note, blind.WordsBeingWritten.texts
    at_the_page = blind.WordsBeingWritten.at_the_page

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.results = Path(folder.name)
        here = mock.patch.dict(os.environ, {"PUCK_BENCH_DIR": folder.name})
        here.start()
        self.addCleanup(here.stop)

    def run_of(self, name, rows, about=None):
        (self.results / name).mkdir()
        for i, row in enumerate(rows):
            (self.results / name / f"t{i:03d}.json").write_text(row if isinstance(row, str) else json.dumps({"id": f"t{i:03d}", "shape": "lab maths", **row}))
        if about is not None:
            (self.results / name / "ABOUT").write_text(about)

    async def test_who_it_was_and_what_counts(self):
        fixed, not_yet = {"outcome": "fixed"}, {"outcome": "not fixed"}
        self.run_of("tiiny_old", [fixed, not_yet, {"outcome": "void: its test doesn't fail as it is"}, {}, "[1]", "{"])
        self.run_of("tiiny_new-2tries", [{**fixed, "tries": [not_yet, fixed]}, {**fixed, "tries": [fixed]}, {**not_yet, "tries": []}], json.dumps({"label": "Coder, 2 tries"}))
        self.run_of("work", [fixed])
        self.run_of("odd", [{**fixed, "tries": {"0": 1}}], "[]")
        runs = {r["run"]: r for r in (await self.get("/api/v1/bench"))[1]["runs"]}
        self.assertEqual({k: (r["called"], r["fixed"], r["tasks"], r["first"]) for k, r in runs.items()},
                         {"tiiny_old": ("tiiny_old", 1, 2, 1), "tiiny_new-2tries": ("Coder, 2 tries", 2, 3, 1), "odd": ("odd", 1, 1, 1)})
        said = await self.at_the_page("""
          await page.until(() => page.text().includes('Coder, 2 tries: 2 of 3 fixed, 1 of them at the first try'));
          return page.text();
        """, at="#/nightly")
        self.assertIn("tiiny_old: 1 of 2 fixed", said)


if __name__ == "__main__":
    unittest.main()
