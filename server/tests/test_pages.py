"""The dashboard's page and the voice tuner open at all, every place of them, on a Puck that keeps nothing yet and on one
that keeps something (pages.py runs them)."""

import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pages
from pages import Pages

from puck_server import notebook, todo

# Each place, its heading, and words that only come with what it asked Puck for.
PLACES = {"overview": ("", "Connected now"), "conversations": ("Conversations", "0 of 0 exchanges"), "notebook": ("Notebook", "Days"),
          "readings": ("Readings", "Pick a reading"), "memory": ("Memory", "Nothing has been deleted"),
          "settings": ("Settings", "Who can come inThe token"), "machines": ("Machines", "No machines enrolled"),
          "puck": ("Puck's own", "Skills ("), "todo": ("To-do", "Open ("), "logs": ("Log", "Puck keeps"),
          "nightly": ("Nightly", "Benchmark")}

OPEN_EACH = """
  const out = {};
  for (const [place, [, words]] of Object.entries(%s)) {
    await page.go(`#/${place}`);
    await page.until(() => page.text().includes(words));
    await page.sleep(60);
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
        seen = await self.look()
        self.assertIn("Poured forty LB plates.", seen["notebook"]["text"])
        self.assertIn("Autoclave the tips", seen["todo"]["text"])


@pages.needs_node
class TheTunerOpens(unittest.IsolatedAsyncioTestCase):
    async def test_as_the_public_page_and_says_something(self):
        out = await pages.public_tuner("""
          t.start();
          t.button('Speak').click();
          await t.until(() => t.spoken.length);
          return { words: t.spoken[0].text, recipe: t.json() };
        """)
        self.assertTrue(out["words"])
        self.assertEqual((out["recipe"]["format"], out["recipe"]["mix"]), ("puck-voice", {"af_heart": 1}))


if __name__ == "__main__":
    unittest.main()
