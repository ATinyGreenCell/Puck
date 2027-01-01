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


class PickedFromAList(Pages):
    """What is picked from a list opens beside it, and on a phone below it: out of sight. "Also also", with a recording of
    the notebook on a phone (2026-12-31): a day touched six times, and nothing to be seen of it but the row lighting up,
    while the page began again from its top each time."""

    def three_days(self):
        for day, words in ((22, "Poured forty LB plates."), (23, "Spun the minipreps."), (24, "Pollinated the petunias.")):
            notebook.add_entry(words, datetime(2026, 12, day, 9, 30))

    DAYS = """
      const row = (day) => page.$$('.days .row').find((r) => r.textContent.startsWith(day));
      const lit = () => page.$$('.days .row').filter((r) => r.classList.contains('here')).map((r) => r.textContent.slice(0, 10));
      const list = await page.until(() => row('2026-12-22') && page.text().includes('Pollinated') && page.$('.days'));
      await page.still();
    """

    async def test_a_day_of_the_notebook(self):
        self.three_days()
        seen = await self.page(self.DAYS + """
          const before = page.brought().length;
          row('2026-12-22').click();
          await page.until(() => page.text().includes('Poured forty') && page.brought().length > before);
          return { opened: before, lit: lit(), at: page.at(), same: list.isConnected, brought: page.brought().slice(-1)[0], all: page.text() };
        """, at="#/notebook")
        self.assertEqual(seen["opened"], 0, "opening the notebook itself moves nothing")
        self.assertEqual((seen["lit"], seen["at"]), (["2026-12-22"], "#/notebook/2026-12-22"))
        self.assertTrue(seen["same"], "the page was drawn again, from its top")
        self.assertTrue(seen["brought"].startswith("Tuesday, December 22, 2026"), seen["brought"])
        self.assertNotIn("Pollinated", seen["all"])

    async def test_two_days_one_after_the_other_and_the_first_is_slow(self):
        self.three_days()
        seen = await self.page(self.DAYS + """
          let slow; const held = new Promise((go) => { slow = go; });
          page.net.before = async (_, path) => { if (path.endsWith('/day/2026-12-22')) await held; };
          row('2026-12-22').click(); row('2026-12-23').click();
          await page.until(() => page.text().includes('Spun the'));
          slow(); await page.still();
          return [lit(), page.text().includes('Spun the'), page.text().includes('Poured forty')];
        """, at="#/notebook")
        self.assertEqual(seen, [["2026-12-23"], True, False])

    async def test_a_note_written_beside_an_older_day_is_shown(self):
        self.three_days()
        seen = await self.page(self.DAYS + """
          page.type(page.$('textarea'), 'Labelled the new tubes'); page.button('Note it').click();
          await page.until(() => page.brought().length);
          await page.still();
          return { lit: lit(), same: list.isConnected, brought: page.brought(), box: page.$('textarea').value, days: page.$$('.days .row').length };
        """, at="#/notebook/2026-12-24")
        self.assertEqual((seen["lit"], seen["same"], seen["box"], seen["days"]), ([f"{date.today():%Y-%m-%d}"], True, "", 4))
        self.assertEqual(len(seen["brought"]), 1)
        self.assertIn("Labelled the new tubes", seen["brought"][0])

    async def test_what_was_found_and_the_day_it_leads_to(self):
        """The same fault in the search: what it found stood below the days and the box for a new entry, and the link in it
        opened the page from its top."""
        self.three_days()
        seen = await self.page(self.DAYS + """
          const search = page.$$('input').find((i) => i.getAttribute('placeholder') === 'Find in the notebook');
          page.type(search, 'minipreps');
          const show = await page.until(() => page.button('1 found: show')); await page.still();
          const typing = page.brought().length;   // (the words are still being typed: nothing moves under them)
          show.click(); const shown = page.brought().slice(-1)[0];
          page.type(search, 'petunias'); page.press(search, 'Enter');
          await page.until(() => page.brought().length === 2);
          const entered = page.brought()[1];
          page.type(search, 'nowhere'); await page.until(() => page.text().includes('Nothing has those words')); const none = !page.button('0 found: show');
          page.type(search, 'plates'); const link = await page.until(() => page.$$('.entry a').find((a) => a.textContent.startsWith('2026-12-22')));
          const before = page.brought().length;
          link.click(); await page.until(() => page.brought().length > before && page.text().includes('Poured forty')); await page.still();
          return { typing, shown, entered, none, day: page.brought().slice(-1)[0], at: page.at(), lit: lit(), search: page.$$('input').find((i) => i.getAttribute('placeholder') === 'Find in the notebook').value };
        """, at="#/notebook")
        self.assertEqual((seen["typing"], seen["none"], seen["at"], seen["lit"], seen["search"]), (0, True, "#/notebook/2026-12-22", ["2026-12-22"], ""))
        self.assertTrue(seen["shown"].startswith("Found 1") and "Spun the" in seen["shown"], seen["shown"])
        self.assertTrue(seen["entered"].startswith("Found 1") and "Pollinated" in seen["entered"], seen["entered"])
        self.assertTrue(seen["day"].startswith("Tuesday, December 22, 2026"), seen["day"])

    async def test_a_place_that_is_only_opened_stays_at_its_top(self):
        self.three_days()
        seen = await self.page(self.DAYS + """
          await page.go('#/overview'); await page.until(() => page.text().includes('Connected now'));
          await page.go('#/notebook/2026-12-22'); await page.until(() => page.text().includes('Poured forty')); await page.still();
          return page.brought();
        """, at="#/notebook")
        self.assertEqual(seen, [])

    async def test_on_a_wide_screen_it_stands_beside_the_list_and_nothing_moves(self):
        self.three_days()
        seen = await self.page("page.widen();" + self.DAYS + """
          row('2026-12-22').click(); await page.until(() => page.text().includes('Poured forty')); await page.still();
          page.type(page.$('textarea'), 'Labelled the new tubes'); page.button('Note it').click();
          await page.until(() => page.text().includes('Labelled')); await page.still();
          return page.brought();
        """, at="#/notebook")
        self.assertEqual(seen, [])

    async def test_a_night_s_report(self):
        folder = notebook.NOTEBOOK_DIR / dash.REPORTS
        folder.mkdir(parents=True)
        for day in ("2026-12-22", "2026-12-23"):
            (folder / f"{day}.md").write_text(f"Nothing went wrong on {day}.\n", encoding="utf-8")
        seen = await self.page("""
          const row = (day) => page.$$('.days .row').find((r) => r.textContent.startsWith(day));
          const list = await page.until(() => row('2026-12-22') && page.text().includes('wrong on 2026-12-23') && page.$('.days')); await page.still();
          const before = page.brought().length;
          row('2026-12-22').click(); await page.until(() => page.text().includes('wrong on 2026-12-22') && page.brought().length > before);
          return [before, list.isConnected, row('2026-12-22').classList.contains('here'), row('2026-12-23').classList.contains('here'), page.at(), page.brought().slice(-1)[0]];
        """, at="#/nightly")
        self.assertEqual(seen[:5], [0, True, True, False, "#/nightly/2026-12-22"])
        self.assertIn("Nothing went wrong on 2026-12-22", seen[5])

    async def test_a_reading_and_another_one_before_it_is_there(self):
        await self.post("/api/v1/readings/qubit/import", {"name": "q.csv", "csv": (
            "Name,Date,Time,Assay Conc.,Units,Stock Conc.,Units\n"
            "prep one,12/22/2026,10:01:00,0.5,ug/mL,52.0,ng/uL\nprep two,12/22/2026,10:02:00,0.6,ug/mL,61.0,ng/uL\n")})
        seen = await self.page("""
          const row = (words) => page.$$('.days .row').find((r) => r.textContent.includes(words));
          const list = await page.until(() => row('prep one') && page.$('.days')); await page.still();
          const first = page.$('.days .here').textContent.includes('prep one') ? ['prep two', 'prep one'] : ['prep one', 'prep two'];
          const before = page.brought().length;
          let slow; const held = new Promise((go) => { slow = go; });
          let n = 0; page.net.before = async (_, path) => { if (/readings\\/qubit/.test(path) && !n++) await held; };
          row(first[0]).click(); row(first[1]).click();   // (the one that is open already, and so there at once)
          await page.until(() => page.brought().length > before); slow(); await page.still();
          const shown = page.$('.result').textContent;
          row(first[0]).click(); await page.until(() => page.$('.result').textContent.includes(first[0])); await page.still();
          return { before, list: list.isConnected, first, shown, then: page.brought().slice(-1)[0], here: page.$$('.days .here').length, trouble: page.toast() };
        """, at="#/readings")
        self.assertEqual((seen["before"], seen["list"], seen["here"], seen["trouble"]), (0, True, 1, ""))
        self.assertIn(seen["first"][1], seen["shown"])
        self.assertIn(seen["first"][0], seen["then"])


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
