"""The dashboard's page and the voice tuner open at all, every place of them, on a Puck that keeps nothing yet and on one
that keeps something (pages.py runs them)."""

import json
import sys
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pages
from pages import Pages
import quick

from puck_server import cultures, dash, notebook, recipes, todo

# Each place, its heading, and words that only come with what it asked Puck for.
PLACES = {"overview": ("", "Connected now"), "chat": ("Chat", "Say hello"), "conversations": ("Conversations", "0 of 0 exchanges"), "notebook": ("Notebook", "Days"),
          "bench": ("Bench", "In culture ("),
          "readings": ("Readings", "Pick a reading"), "memory": ("Memory", "Nothing has been deleted"),
          "settings": ("Settings", "Who can come inThe token"), "machines": ("Machines", "No machines enrolled"),
          "puck": ("Puck's own", "Skills ("), "todo": ("To-do", "Open ("), "logs": ("Log", "Puck keeps"),
          "nightly": ("Nightly", "Benchmark")}

OPEN_EACH = """
  const out = {};
  for (const [place, [, words]] of Object.entries(%s)) {
    await page.go(`#/${place}`);
    await page.until(() => page.text().includes(words));
    await page.still();   // (a day's words are asked for after the list of days)
    const h1 = page.$('h1');
    out[place] = { h1: h1 ? h1.textContent : '', trouble: page.toast(), text: page.text() };
  }
  return out;
""" % json.dumps(PLACES)


class EveryPlaceOpens(Pages):
    async def look(self):
        seen = await self.page(OPEN_EACH)
        for place, (h1, _) in PLACES.items():
            with self.subTest(place):
                self.assertEqual((seen[place]["h1"], seen[place]["trouble"]), (h1, ""))
                self.assertNotRegex(seen[place]["text"], r"undefined|\[object|NaN")
        return seen

    async def test_on_a_puck_that_keeps_nothing_yet(self):
        seen = await self.look()
        self.assertIn("No notes yet", seen["notebook"]["text"])

    async def test_and_on_one_that_keeps_something(self):
        notebook.add_entry("Poured forty LB plates.", datetime(2026, 12, 22, 9, 30))
        todo.add("autoclave the tips")
        cultures.note([cultures.Culture(name="marjoram callus", what="marjoram", medium="RM2 with 2 µM BAP",
                                        moved="2026-12-22", seen=[cultures.Seen("2026-12-22", "two clean shoots at the base")])],
                      date(2026, 12, 22))
        recipes.note(("wash buffer", recipes.Batch(
            day="2026-12-22", volume="1 liter", parts=["5 mM MgCl2", "sodium citrate at 2.94 grams per liter"])))
        seen = await self.look()
        self.assertIn("Poured forty LB plates.", seen["notebook"]["text"])
        self.assertIn("Autoclave the tips", seen["todo"]["text"])
        self.assertIn("marjoram callus", seen["bench"]["text"])
        self.assertIn("RM2 with 2 µM BAP", seen["bench"]["text"])
        self.assertIn("wash buffer", seen["bench"]["text"])
        self.assertIn("5 mM MgCl2", seen["bench"]["text"])


@pages.needs_node
class TheTunerOpens(quick.Case):
    async def test_as_the_public_page_and_says_something(self):
        out = await pages.public_tuner("""
          t.start();
          t.button('Speak').click();
          await t.until(() => t.spoken.length);
          return { words: t.spoken[0].text, recipe: t.json() };
        """)
        self.assertTrue(out["words"])
        self.assertEqual((out["recipe"]["format"], out["recipe"]["mix"]), ("puck-voice", {"af_heart": 1}))



class RestartedFromTheSettings(Pages):
    async def test_the_page_sees_puck_come_back_and_then_its_voice(self):
        """It looked once, nine seconds later: too early, it said that Puck didn't answer; between Puck and its voice, that
        speech isn't loaded. Both stayed there."""
        book = types.SimpleNamespace(current="tars", names=lambda: ["tars", "case"], speed_percent=lambda name: 100)
        self.ctx.voices = book
        with mock.patch.object(dash.look, "restarts", lambda: {"possible": True, "unit": "puck"}), \
                mock.patch.object(dash.fixes, "restart_soon") as restarted:
            seen = await self.page("""
              page.hurry(20);
              await page.go('#/settings');
              await page.until(() => page.text().includes('speaking pace') || page.text().includes('Pace'));
              await page.act('ends');
              const looks = () => page.net.asked.filter((a) => a === 'GET /api/v1/settings').length, before = looks();
              page.net.after = (method, path) => { if (path === '/api/v1/restart') page.net.down = true; };
              page.button('Restart Puck').click();
              page.button('Sure? A conversation going on ends').click();
              await page.until(() => looks() >= before + 3);
              const away = page.text();
              page.net.down = false;
              await page.until(() => page.text().includes("Speech isn't loaded yet"));
              const tuning = page.$$('h2').find((h) => h.textContent === 'Tuning'), first = looks();
              await page.until(() => looks() >= first + 2);
              const mute = page.text();
              await page.act('speaks');
              await page.until(() => page.button('tars'));
              const done = looks();
              await page.sleep(500);
              return { away, mute, voices: page.text(), same: tuning.isConnected, more: looks() - done };
            """, ends=lambda: setattr(self.ctx, "voices", None) or {}, speaks=lambda: setattr(self.ctx, "voices", book) or {})
        restarted.assert_called_once()
        self.assertNotIn("Failed to fetch", seen["away"])
        self.assertIn("Speech isn't loaded yet", seen["mute"])
        self.assertNotIn("Speech isn't loaded yet", seen["voices"])
        self.assertTrue(seen["same"], "the other cards were drawn again, under a finger perhaps")
        self.assertEqual(seen["more"], 0, "and then it stops looking")


if __name__ == "__main__":
    unittest.main()
