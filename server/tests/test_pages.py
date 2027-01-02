"""The dashboard's page and the voice tuner open at all, every place of them, on a Puck that keeps nothing yet and on one
that keeps something (pages.py runs them)."""

import json
import re
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pages
from pages import Pages
import quick

from puck_server import cultures, dash, notebook, recipes, todo
from puck_server.machines import nanodrop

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
        opened the page from its top; then the day from its top, however far down in it the entry was (2027-01-01)."""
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
        self.assertEqual((seen["typing"], seen["none"], seen["at"], seen["lit"], seen["search"]), (0, True, "#/notebook/2026-12-22/0", ["2026-12-22"], ""))
        self.assertTrue(seen["shown"].startswith("Found 1") and "Spun the" in seen["shown"], seen["shown"])
        self.assertTrue(seen["entered"].startswith("Found 1") and "Pollinated" in seen["entered"], seen["entered"])
        self.assertIn("Poured forty", seen["day"])
        self.assertNotIn("December 22", seen["day"], "the day's top, and not the entry")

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


class Lists(Pages):
    """Days, reports and readings to pick from, and what the scenarios use to do so."""
    HELPERS = """
      const row = (words) => page.$$('.days .row').find((r) => r.textContent.includes(words));
      const lit = () => page.$$('.days .row').filter((r) => r.classList.contains('here')).map((r) => r.textContent.slice(0, 10));
      const box = (name) => page.$$('input').concat(page.$$('textarea')).find((b) => (b.getAttribute('placeholder') || '').startsWith(name));
      const asked = (end) => page.net.asked.filter((a) => a.endsWith(end)).length;
      const hold = (end) => {   // (this answer stays on its way until it is let go)
        let go; const held = new Promise((r) => { go = r; });
        page.net.after = async (_, path) => { if (path.endsWith(end)) await held; };
        return () => { page.net.after = null; go(); };
      };
      const lose = (end, n = 1) => { page.net.before = async (_, path) => { if (path.endsWith(end) && n-- > 0) throw new TypeError('Failed to fetch'); }; };
    """

    def days(self, *days, entries=("Poured forty LB plates.",)):
        for day in days:
            for k, words in enumerate(entries):
                notebook.add_entry(f"{words} ({day})", datetime(2026, 12, day, 9 + k, 30))

    def reading(self, day: str, at: str, ng: float, sample: str, spectrum: bool = True) -> str:
        """One of the NanoDrop's; without its spectrum, as when that file is gone."""
        folder = self.data / "instruments" / "nanodrop" / day[:4] / day
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{at}-dsdna.json").write_text(json.dumps({"kind": "dsdna", "ng_ul": ng, "r280": 1.85, "r230": 2.1, "sample": sample,
                                                             "a260_10mm": ng / 50, "path_mm": 1.0, "read_at": "1 mm", "notes": []}))
        if spectrum:
            (folder / f"{at}-dsdna.csv").write_text("nm,absorbance_instrument_path\n" + "".join(
                f"{190 + i * 0.3:.2f},{ng / 5000:.4f}\n" for i in range(nanodrop.PIXELS)))
        return f"nanodrop/{day}/{at}-dsdna"

    async def at_the_page(self, scenario: str, at: str, **acts):
        return await self.page(self.HELPERS + scenario, at=at, **acts)


class AQuestionIsReadFirst(Lists):
    """What can't be undone asks first. Until 2027-01-01 the second click of a double click answered: an entry was out, a fact
    deleted for good, and nobody had seen what was asked."""

    async def test_two_touches_in_a_row_answer_nothing(self):
        todo.add("autoclave the tips")
        seen = await self.at_the_page("""
          const b = page.button('×', await page.until(() => page.$$('.row').find((r) => /utoclave the tips/.test(r.textContent))));
          const removed = () => asked('/todo/remove');
          b.click(); b.click();
          const out = { says: b.textContent, at_once: removed(), dim: b.classList.contains('new') };
          (await page.ready(b)).click();
          await page.until(() => /Taken off/.test(page.toast()));
          return { ...out, read: removed() };
        """, at="#/todo")
        self.assertEqual(seen, {"says": "Take it off?", "at_once": 0, "dim": True, "read": 1})
        self.assertEqual(todo.open_items(), [])

    X = """
          const b = page.button('×', await page.until(() => page.$$('.row').find((r) => /utoclave the tips/.test(r.textContent))));
          const removed = () => asked('/todo/remove');
    """

    async def test_nor_does_one_a_moment_later(self):
        """(Nobody has read it after a third of a second.)"""
        todo.add("autoclave the tips")
        seen = await self.at_the_page(self.X + """
          b.click(); await page.sleep(300); b.click(); await page.still();
          return [removed(), b.textContent];
        """, at="#/todo")
        self.assertEqual(seen, [0, "Take it off?"])

    async def test_a_finger_that_came_down_before_it_could_be_read_answers_nothing(self):
        """...and went up after: a quick second touch that lasted a little longer took it off (a second review, 2027-01-01)."""
        todo.add("autoclave the tips")
        seen = await self.at_the_page(self.X + """
          b.click(); page.touch(b); await page.ready(b); page.letGo(b); await page.still();
          const out = [removed(), b.textContent];
          await page.hold(b, 1); await page.until(() => /Taken off/.test(page.toast()));
          return [...out, removed()];
        """, at="#/todo")
        self.assertEqual(seen, [0, "Take it off?", 1])

    async def test_it_goes_away_by_itself(self):
        """Left alone it is no question any more, and the next touch, an hour later perhaps, only asks again."""
        todo.add("autoclave the tips")
        seen = await self.at_the_page(self.X + """
          page.hurry(5); b.click(); const asks = b.textContent;
          await page.until(() => b.textContent === '×'); b.click(); await page.still();
          return [asks, b.textContent, removed()];
        """, at="#/todo")
        self.assertEqual(seen, ["Take it off?", "Take it off?", 0])

    async def test_nor_does_enter_held_down(self):
        todo.add("autoclave the tips")
        seen = await self.at_the_page("""
          const b = page.button('×', await page.until(() => page.$$('.row').find((r) => /utoclave the tips/.test(r.textContent))));
          const enter = (repeat) => { const e = new page.Ev('keydown', { key: 'Enter', repeat }); b.dispatchEvent(e); return !!e.defaultPrevented; };
          return [enter(false), enter(true)];   // (stopped, a browser makes no click of it)
        """, at="#/todo")
        self.assertEqual(seen, [False, True])


class WhereThePageGoes(Lists):
    """One rule for every tab and every screen: what was just opened is brought into view if it isn't, once, and never under
    somebody who has gone on meanwhile."""

    async def test_on_a_wide_screen_too_when_it_opened_out_of_sight(self):
        """A day far down the list, its words at the top of the page: nothing was to be seen of it (1280 by 800, and a phone
        held sideways)."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          page.widen(); await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          page.lies((el) => (el.classList.contains('result') ? [-900, 300] : undefined));
          row('2026-12-22').click(); await page.until(() => page.text().includes('(22)')); await page.still();
          return page.brought();
        """, at="#/notebook")
        self.assertEqual(len(seen), 1, seen)
        self.assertTrue(seen[0].startswith("Tuesday, December 22, 2026"), seen)

    async def test_nobody_is_pulled_away_who_has_gone_on(self):
        """A day that took two seconds came up under whoever was writing a new entry by then, or had scrolled on."""
        self.days(22, 24)
        for what, how in {"writes": "page.type(page.$('textarea'), 'Gel 3: lane 2 is empty');", "scrolls": "page.scroll();",
                          "touches something": "page.touch(page.$('textarea'));", "goes on with the keys": "page.press(page.$('textarea'), 'Tab');"}.items():
            with self.subTest(what):
                seen = await self.at_the_page("""
                  await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
                  const go = hold('/day/2026-12-22');
                  row('2026-12-22').click(); await page.until(() => asked('/day/2026-12-22'));
                  %s
                  go(); await page.until(() => page.text().includes('(22)')); await page.still();
                  return page.brought();
                """ % how, at="#/notebook")
                self.assertEqual(seen, [])

    async def test_touched_three_times_it_is_asked_for_and_brought_once(self):
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          const go = hold('/day/2026-12-22');
          for (let n = 0; n < 3; n++) { row('2026-12-22').click(); await page.sleep(20); }
          go(); await page.until(() => page.text().includes('(22)')); await page.still();
          return [asked('/day/2026-12-22'), page.brought().length];
        """, at="#/notebook")
        self.assertEqual(seen, [1, 1])

    async def test_the_one_that_is_there_already_stays_as_it_is(self):
        """It was drawn again, and words picked out in it to be copied were let go."""
        self.days(22)
        seen = await self.at_the_page("""
          const entry = await page.until(() => row('2026-12-22') && page.$('.entry')); await page.still();
          row('2026-12-22').click(); await page.until(() => page.brought().length); await page.still();
          return [entry.isConnected, asked('/day/2026-12-22')];
        """, at="#/notebook")
        self.assertEqual(seen, [True, 2])

    async def test_an_entry_that_was_found_and_not_only_its_day(self):
        """The link led to the top of its day: thirty entries further up, on a day at the bench."""
        self.days(22, entries=("Poured forty LB plates.", "Spun the minipreps.", "Eluted the minipreps in 30."))
        self.days(24)
        for here in ("2026-12-24", "2026-12-22"):   # (from another day, and on the very one)
            with self.subTest(here):
                seen = await self.at_the_page("""
                  await page.until(() => row('2026-12-22') && page.$('.entry')); await page.still();
                  page.type(box('Find in'), 'eluted'); const link = await page.until(() => page.$('.entry a'));
                  link.click(); await page.until(() => page.brought().length && page.$$('.entry').length === 3); await page.still();
                  return [page.at(), page.brought()];
                """, at=f"#/notebook/{here}")
                self.assertEqual((seen[0], len(seen[1])), ("#/notebook/2026-12-22/2", 1))
                self.assertIn("Eluted the minipreps in 30. (22)", seen[1][0])
                self.assertNotIn("plates", seen[1][0])

    async def test_the_first_entry_of_a_day_has_the_day_s_name_over_it(self):
        """It stood right under the tabs, and the day it was from behind them (2027-01-01, before it was ever out). Here the
        link was opened in a tab of its own.
        """
        self.days(22, entries=("Poured forty LB plates.", "Spun the minipreps."))
        seen = {}
        for nth in (0, 1):
            seen[nth] = await self.at_the_page("""
              const top = (el) => (el.classList.contains('card') ? 230 : el.dataset.nth === '0' ? 290 : el.dataset.nth === '1' ? 390 : 230);
              page.lies((el) => (el.closest && el.closest('.result') ? [top(el), 90] : undefined));
              await page.until(() => page.brought().length); return page.doc.brought[0].style.scrollMarginTop;
            """, at=f"#/notebook/2026-12-22/{nth}")
        self.assertEqual(seen, {0: f"{66 + 45 + 12 + 60}px", 1: f"{66 + 45 + 12}px"})

    async def test_back_to_the_list_stays_with_the_list(self):
        """They came to it by its tab, and the newest day stood below it unasked: nobody had opened that one."""
        self.days(22, 23, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.$('.entry')); await page.still(); const came = page.brought().length;
          row('2026-12-22').click(); await page.until(() => page.brought().length > came); await page.still(); const opened = page.brought().length - came;
          page.back(); await page.until(() => page.$('.result h2').textContent.startsWith('Thursday, December 24')); await page.still();
          return [came, opened, page.brought().length - came - opened, page.at()];
        """, at="#/notebook")
        self.assertEqual(seen, [0, 1, 0, "#/notebook/2026-12-24"])

    async def test_back_to_what_was_looked_for(self):
        """The words were gone, and what they had found; the page was at its top."""
        self.days(22, 23, 24)
        for there, way in {"from the day": "page.back();",
                           "from another tab": "await page.go('#/todo'); await page.until(() => page.text().includes('Open (')); page.back(); page.back();"}.items():
            with self.subTest(there):
                seen = await self.at_the_page("""
                  await page.until(() => row('2026-12-22') && page.$('.entry')); await page.still();
                  page.type(box('Find in'), 'plates');
                  const link = await page.until(() => page.$$('.entry a').find((a) => a.textContent.startsWith('2026-12-22')));
                  link.click(); await page.until(() => page.$('.result h2').textContent.startsWith('Tuesday, December 22')); await page.still();
                  const before = page.brought().length;
                  %s
                  await page.until(() => page.brought().length > before); await page.still();
                  return { looks_for: box('Find in').value, found: page.$('.result h2').textContent, at: page.brought().slice(-1)[0], address: page.at() };
                """ % way, at="#/notebook/2026-12-24")
                self.assertEqual((seen["looks_for"], seen["found"], seen["address"]), ("plates", "Found 3", "#/notebook/2026-12-24"))
                self.assertIn("(22)", seen["at"], "the one they had gone on to")

    async def test_and_never_to_what_another_page_looked_for(self):
        """Loaded anew it counted its searches from 0 again, and the way back from before led to another one (a second review, 2027-01-01)."""
        self.days(22, 24)
        ids = [await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.$('.entry')); await page.still();
          page.type(box('Find in'), 'plates');
          const link = await page.until(() => page.$$('.entry a').find((a) => a.textContent.startsWith('2026-12-22')));
          link.click(); await page.until(() => page.$('.result h2').textContent.startsWith('Tuesday, December 22')); await page.still();
          page.back(); await page.until(() => page.$('.result h2').textContent.startsWith('Found'));
          return page.history.state.find;
        """, at="#/notebook/2026-12-24") for _ in range(2)]
        self.assertTrue(all(i is not None for i in ids), ids)
        self.assertNotEqual(*ids)

    async def test_back_to_the_day_before(self):
        self.days(22, 23, 24)
        seen = await self.at_the_page("""
          const list = await page.until(() => row('2026-12-22') && page.text().includes('(24)') && page.$('.days')); await page.still();
          for (const d of [22, 23]) { row(`2026-12-${d}`).click(); await page.until(() => page.text().includes(`(${d})`)); await page.still(); }
          const before = page.brought().length;
          page.back(); await page.until(() => page.text().includes('(22)') && page.brought().length > before); await page.still();
          return [list.isConnected, lit(), page.at(), page.brought().length - before];
        """, at="#/notebook")
        self.assertEqual(seen, [True, ["2026-12-22"], "#/notebook/2026-12-22", 1])

    async def test_readings_just_taken_in(self):
        """They were on the page under the address of the one before, and on a phone out of sight; and when the list
        couldn't be had, nothing said so."""
        self.reading("2026-12-22", "101500", 125.0, "prep one")
        csv = ("Name,Date,Time,Assay Conc.,Units,Stock Conc.,Units\nprep two,12/23/2026,10:01:00,0.5,ug/mL,52.0,ng/uL\n")
        seen = await self.at_the_page(f"""
          await page.until(() => row('prep one') && page.$('.result h2')); await page.still();
          const before = page.brought().length;
          page.$('input').files = [page.file('QubitData.csv', new page.TextEncoder().encode({json.dumps(csv)}))];
          page.button('Take them in').click();
          await page.until(() => page.brought().length > before); await page.still();
          return {{ at: page.at(), shown: page.$('.result').textContent, here: lit().length, brought: page.brought().length - before }};
        """, at="#/readings")
        self.assertTrue(seen["at"].startswith("#/readings/qubit/2026-12-23/"), seen["at"])
        self.assertIn("prep two", seen["shown"])
        self.assertEqual((seen["here"], seen["brought"]), (1, 1))

    async def test_who_wants_no_moving_things_gets_none(self):
        """(The stand-in asks for less motion.) What came of an order at a machine's own tab slid into view all the same."""
        css = (dash.STATIC / "app.css").read_text(encoding="utf-8")
        js = (dash.STATIC / "app.js").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"behavior: 'smooth'", js), [], "one place says how it goes there: calmly()")
        self.assertIn("prefers-reduced-motion", css)
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          row('2026-12-22').click(); await page.until(() => page.brought().length);
          return page.doc.how.behavior;
        """, at="#/notebook")
        self.assertEqual(seen, "auto")


class WhatCantBeHad(Lists):
    """Whatever failed says so where they are looking, leaves nothing of something else under its name, and can be asked for
    again by touching it again."""

    async def test_every_place_by_its_own_button_once_puck_is_back(self):
        """After a restart of Puck the tabs that had been opened meanwhile stood empty, and their own button asked for
        nothing: they were there already."""
        todo.add("autoclave the tips")
        self.days(22)
        places = {k: v for k, v in PLACES.items() if k not in ("overview", "chat", "conversations", "logs")}   # (these look again by themselves, or say so in the next ones)
        seen = await self.at_the_page("""
          const out = {}, tab = (place) => page.$(`nav button[data-place="${place}"]`);
          await page.until(() => tab('todo'));
          for (const [place, [, words]] of Object.entries(%s)) {
            page.net.gone = true; await page.go(`#/${place}`);
            await page.until(() => page.button('Try again')); await page.still();
            out[place] = page.text().includes("Puck isn't answering"); page.net.gone = false;
            tab(place).click();
            await page.until(() => page.text().includes(words) && !page.button('Try again')); await page.still();
          }
          page.net.gone = true; await page.go('#/memory'); const again = await page.until(() => page.button('Try again')); await page.still();
          page.net.gone = false; again.click(); await page.until(() => page.text().includes('Nothing has been deleted') && !page.button('Try again'));
          return out;
        """ % json.dumps(places), at="#/todo")
        self.assertEqual(seen, {place: True for place in places})

    async def test_a_list_that_was_there_stays(self):
        """One look at the days that failed, after a note, took them all off the page."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          lose('/notebook/days');
          page.type(page.$('textarea'), 'Labelled the tubes'); page.button('Note it').click();
          await page.until(() => /isn't answering/.test(page.toast())); await page.still();
          return [!!row('2026-12-22'), !!row('2026-12-24'), !!page.button('Try again')];
        """, at="#/notebook")
        self.assertEqual(seen, [True, True, False])

    async def test_a_reading_leaves_no_other_sample_s_numbers_under_its_name(self):
        """The one before stood there still, its ng/µL, its ratios and the link to its spectrum, under a line that only said
        "Puck isn't answering"."""
        one, two = self.reading("2026-12-22", "101500", 125.0, "prep one"), self.reading("2026-12-23", "091500", 310.0, "prep two")
        seen = await self.at_the_page("""
          await page.until(() => row('prep two') && page.text().includes('The raw spectrum')); await page.still();
          lose('101500-dsdna');
          row('prep one').click(); await page.until(() => page.$('.result .amber')); await page.still();
          const failed = { card: page.$('.result').textContent, two: /310/.test(page.$('.result').parentNode.textContent), csv: !!page.$('a[download]'), at: page.at() };
          row('prep one').click(); await page.until(() => page.$('a[download]')); await page.still();
          return { ...failed, then: page.$('.result').textContent, link: page.$('a[download]').getAttribute('href') };
        """, at=f"#/readings/{two}")
        self.assertIn("prep one", seen["card"])
        self.assertIn("isn't answering", seen["card"])
        self.assertEqual((seen["two"], seen["csv"], seen["at"]), (False, False, f"#/readings/{one}"))
        self.assertIn("125", seen["then"])
        self.assertIn("101500-dsdna", seen["link"])

    async def test_one_that_fails_late_leaves_the_one_that_is_shown(self):
        self.reading("2026-12-22", "101500", 125.0, "prep one")
        two, three = self.reading("2026-12-23", "091500", 310.0, "prep two"), self.reading("2026-12-24", "091500", 42.0, "prep three")
        seen = await self.at_the_page("""
          await page.until(() => row('prep two') && page.text().includes('The raw spectrum')); await page.still();
          let fail; const held = new Promise((_, no) => { fail = () => no(new TypeError('Failed to fetch')); });
          page.net.before = async (_, path) => { if (path.endsWith('101500-dsdna')) await held; };
          row('prep one').click(); await page.sleep(20); row('prep two').click();
          await page.until(() => /310/.test(page.$('.result').textContent)); fail(); await page.still();
          return [page.$('.result').textContent, !!page.$('a[download]'), page.toast()];
        """, at=f"#/readings/{three}")
        self.assertIn("310", seen[0])
        self.assertEqual(seen[1:], [True, ""])

    async def test_an_entry_being_changed_does_not_stand_under_another_day(self):
        """That day failed once, and the box stayed open beneath its address; kept there, it changed the other one."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          page.button('Change').click(); page.type(page.$('.entry textarea'), 'Poured fifty.');
          lose('/day/2026-12-22');
          row('2026-12-22').click(); await page.until(() => page.$('.result .amber')); await page.still();
          const there = { box: !!page.$('.entry textarea'), says: page.$('.result').textContent };
          row('2026-12-24').click(); await page.until(() => page.$('.entry textarea'));
          return { ...there, kept: page.$('.entry textarea').value };
        """, at="#/notebook/2026-12-24")
        self.assertFalse(seen["box"])
        self.assertTrue(seen["says"].startswith("Tuesday, December 22, 2026") and "isn't answering" in seen["says"], seen["says"])
        self.assertEqual(seen["kept"], "Poured fifty.")

    async def test_a_search_says_beside_its_box_how_it_goes(self):
        """On a phone what it found, or that it couldn't look, stands a screen and a half further down."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          const beside = () => page.$('.hits').textContent, out = {};
          const go = hold('q=plates'); page.type(box('Find in'), 'plates');
          await page.until(() => beside() === 'Looking…'); go(); await page.until(() => page.button('2 found: show')); await page.still();
          lose('q=plate'); page.type(box('Find in'), 'plate');
          await page.until(() => /isn't answering/.test(beside())); await page.still();
          out.pane = page.$('.result').textContent;
          page.button('Look again').click(); await page.until(() => page.button('2 found: show'));
          return { ...out, beside: beside() };
        """, at="#/notebook")
        self.assertIn("isn't answering", seen["pane"])
        self.assertNotIn("Found 2", seen["pane"], "what the words before had found, under these")
        self.assertEqual(seen["beside"], "2 found: show")

    async def test_a_note_written_while_something_is_looked_for(self):
        """The box kept its words, with "2 found: show" beside it, and showed the note instead."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          page.type(box('Find in'), 'plates'); await page.until(() => page.button('2 found: show')); await page.still();
          page.type(page.$('textarea'), 'Labelled the tubes'); page.button('Note it').click();
          await page.until(() => page.$('.result').textContent.includes('Labelled the tubes')); await page.still();
          return [box('Find in').value, page.$('.hits').textContent, lit().length];
        """, at="#/notebook")
        self.assertEqual(seen, ["", "", 1])

    async def test_what_is_found_late_takes_nothing_s_place(self):
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          const go = hold('q=plates'); page.type(box('Find in'), 'plates'); await page.until(() => asked('q=plates'));
          page.type(page.$('textarea'), 'Labelled the tubes'); page.button('Note it').click();
          await page.until(() => page.$('.result').textContent.includes('Labelled the tubes'));
          go(); await page.still();
          return [page.$('.result').textContent.includes('Labelled the tubes'), page.$('.hits').textContent, lit().length];
        """, at="#/notebook")
        self.assertEqual(seen, [True, "", 1])

    async def test_what_never_comes_is_given_up_and_said(self):
        """A page that had asked into nothing (a box that hangs, a phone between two networks) stood there empty for as
        long as one cared to look."""
        seen = await self.at_the_page("""
          page.hurry(20); page.net.before = async (_, path) => { if (path.endsWith('/todo')) await new Promise(() => {}); };
          await page.go('#/todo'); await page.until(() => page.button('Try again'));
          const said = page.text(); page.net.before = null; page.button('Try again').click();
          await page.until(() => page.text().includes('Open (0)'));
          return said;
        """, at="#/nightly")
        self.assertIn("Puck isn't answering", seen)

    async def test_what_takes_a_moment_has_its_name_there_already(self):
        """The day before stood there meanwhile, and nothing but the lit row said that another one had been touched."""
        self.days(22, 24)
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          const go = hold('/day/2026-12-22'); row('2026-12-22').click();
          const breathes = row('2026-12-22').classList.contains('coming');
          await page.until(() => page.$('.result').textContent.includes('Opening…')); const there = page.$('.result').textContent;
          go(); await page.until(() => page.text().includes('(22)')); await page.still();
          return [breathes, there, row('2026-12-22').classList.contains('coming'), page.$('.result').style.minHeight || ''];
        """, at="#/notebook")
        self.assertEqual(seen, [True, "Tuesday, December 22, 2026Opening…", False, ""])


class TheSmallOnes(Lists):
    async def test_a_reading_without_its_spectrum_is_not_put_beside_another(self):
        """Its "+" took the curve away that was there."""
        self.reading("2026-12-22", "101500", 125.0, "prep one", spectrum=False)
        two = self.reading("2026-12-23", "091500", 310.0, "prep two")
        seen = await self.at_the_page("""
          await page.until(() => row('prep one') && page.text().includes('The raw spectrum')); await page.still();
          page.button('+', row('prep one')).click(); await page.until(() => page.toast()); await page.still();
          return [page.toast(), /310/.test(page.$('.result').textContent), page.$$('.legend .chip').length, !!page.button('+', row('prep one'))];
        """, at=f"#/readings/{two}")
        self.assertEqual(seen, ["that reading's spectrum wasn't kept", True, 1, True])

    async def test_enter_twice_puts_it_on_the_list_once(self):
        await self.at_the_page("""
          const words = await page.until(() => page.$('input')); await page.still();
          page.type(words, 'autoclave the tips'); page.press(words, 'Enter'); page.press(words, 'Enter');
          await page.until(() => page.text().includes('Open (1)') || page.text().includes('Open (2)')); await page.still();
        """, at="#/todo")
        self.assertEqual(len(todo.open_items()), 1)

    async def test_touched_again_after_a_lost_answer_it_is_added_once(self):
        """Puck had it, and the page said that Puck isn't answering: the second touch put it there twice."""
        for place, box, button, there in (("notebook", "textarea", "Note it", lambda: [e.text for e in notebook.read_day(notebook.day_of(date.today()))[1]]),
                                          ("todo", "input", "Add", todo.open_items)):
            with self.subTest(place):
                seen = await self.at_the_page(f"""
                  const words = await page.until(() => page.$('{box}')), touch = () => page.button('{button}').click(); await page.still();
                  let lost = 1; page.net.after = async (method) => {{ if (method === 'POST' && lost-- > 0) throw new TypeError('network error'); }};
                  page.type(words, 'Gel one is done'); touch(); await page.until(() => page.toast()); await page.still();
                  const then = [page.toast(), words.value];
                  touch(); await page.until(() => !words.value); await page.still();
                  page.type(words, 'Gel one is done'); touch(); await page.until(() => !words.value); await page.still();
                  return then;
                """, at=f"#/{place}")
                self.assertEqual(seen, ["Puck isn't answering: is the box on?", "Gel one is done"])
                self.assertEqual(there(), ["Gel one is done"] * 2, "once for the first two touches, and once for the one that meant it anew")

    async def test_noted_is_said_still_when_the_look_behind_it_fails(self):
        """"Noted." was gone within a millisecond, and "Puck isn't answering" read as if the note was lost (a second review, 2027-01-01)."""
        self.days(24)
        seen = await self.at_the_page("""
          await page.until(() => page.text().includes('(24)')); await page.still();
          page.net.before = async (method) => { if (method === 'GET') throw new TypeError('Failed to fetch'); };
          page.type(box('A new entry'), 'Gel one is done'); page.button('Note it').click();
          await page.until(() => /isn't answering/.test(page.toast())); await page.still();
          return page.toast();
        """, at="#/notebook")
        self.assertEqual(seen, "Noted. Puck isn't answering: is the box on?")

    async def test_a_no_that_comes_late_leaves_the_token_that_is_being_typed(self):
        """Every look that was on its way drew the sign-in anew, with an empty box."""
        seen = await self.at_the_page("""
          let late; const held = new Promise((go) => { late = go; });
          await page.until(() => page.$('nav button')); await page.still();
          page.net.before = async (method, path) => { if (!path.endsWith('/reports')) await held; return new Response('{"error": "sign in"}', { status: 401 }); };
          await page.go('#/overview'); await page.go('#/bench'); await page.go('#/nightly');
          const token = await page.until(() => page.$('input[type="password"]')); const were = page.net.open;
          page.type(token, 'half a tok'); late(); await page.still();
          return [were > 0, page.$('input[type="password"]').value, token.isConnected];
        """, at="#/todo")
        self.assertEqual(seen, [True, "half a tok", True])

    async def test_a_late_no_from_before_the_last_sign_in_signs_nobody_out(self):
        seen = await self.at_the_page(f"""
          await page.until(() => page.$('nav button'));
          let late; const held = new Promise((go) => {{ late = go; }});
          let n = 0; page.net.before = async (_, path) => {{ if (path.endsWith('/reports') && !n++) {{ await held; return new Response('{{"error": "sign in"}}', {{ status: 401 }}); }} }};
          await page.go('#/nightly'); await page.until(() => asked('/reports'));
          page.button('Sign out').click(); const token = await page.until(() => page.$('input[type="password"]'));
          page.type(token, {json.dumps(self.token)}); page.$('form').dispatchEvent(new page.Ev('submit'));
          await page.until(() => page.$('nav button'));
          late(); await page.sleep(60); await page.until(() => page.$('.login') || page.$('nav button'));
          return !!page.$('.login');
        """, at="#/todo")
        self.assertFalse(seen)

    async def test_the_keyboard_goes_along(self):
        """The space bar scrolled the page instead of opening a row; after a change of tab, and after a reading was picked,
        the keyboard was back at the top of the page."""
        self.days(22, 24)
        self.reading("2026-12-22", "101500", 125.0, "prep one")
        self.reading("2026-12-23", "091500", 310.0, "prep two")
        seen = await self.at_the_page("""
          await page.until(() => row('2026-12-22') && page.text().includes('(24)')); await page.still();
          const space = new page.Ev('keydown', { key: ' ' }); row('2026-12-22').dispatchEvent(space);
          await page.until(() => page.text().includes('(22)'));
          const out = { stopped: !!space.defaultPrevented };
          const tab = page.$('nav button[data-place="readings"]'); tab.focus(); tab.click();
          await page.until(() => row('prep one') && page.text().includes('The raw spectrum')); await page.still();
          out.on_the_tab = page.doc.activeElement.textContent;
          row('prep one').focus(); page.press(row('prep one'), 'Enter'); await page.until(() => /125/.test(page.$('.result').textContent)); await page.still();
          return { ...out, on_the_row: page.doc.activeElement === row('prep one') };
        """, at="#/notebook")
        self.assertEqual(seen, {"stopped": True, "on_the_tab": "Readings", "on_the_row": True})

    async def test_every_switch_says_what_it_switches(self):
        seen = await self.at_the_page("""
          const out = {};
          for (const [place, words] of [['settings', 'Who can come inThe token'], ['machines', 'No machines enrolled'], ['logs', 'Puck keeps']]) {
            await page.go(`#/${place}`); await page.until(() => page.text().includes(words)); await page.still();
            out[place] = page.$$('button[role="switch"]').map((s) => s.getAttribute('aria-label'));
          }
          return out;
        """, at="#/todo")
        for place, names in seen.items():
            with self.subTest(place):
                self.assertTrue(names and all(names), names)

    def test_not_all_of_the_page_is_read_out_at_every_change(self):
        """(Only Chat is: what comes there is an answer.)"""
        self.assertNotIn("aria-live", (dash.STATIC / "index.html").read_text(encoding="utf-8"))

    async def test_an_address_that_is_no_place(self):
        """"#/constructor" left the page empty: a word that any object of JavaScript's has."""
        seen = await self.at_the_page("await page.until(() => page.text().includes('Connected now')); return page.$$('nav button').length;", at="#/constructor")
        self.assertGreater(seen, 5)

    async def test_a_night_s_report_as_it_was_written(self):
        """"Reports" stood there twice, and the tests Puck had drafted, four spaces in front of each line, ran into one."""
        folder = notebook.NOTEBOOK_DIR / dash.REPORTS
        folder.mkdir(parents=True)
        (folder / "2026-12-23.md").write_text("# Night\n\nA test for it:\n\n    def test_it(self):\n        self.assertTrue(heard)\n\nThat was all.\n")
        seen = await self.at_the_page("""
          await page.until(() => page.text().includes('That was all')); await page.still();
          return [page.$$('h2').filter((h) => h.textContent === 'Reports').length, page.$$('pre').map((p) => p.textContent), page.$$('p').map((p) => p.textContent)];
        """, at="#/nightly")
        self.assertEqual(seen[0], 1)
        self.assertEqual(seen[1], ["def test_it(self):\n    self.assertTrue(heard)"])
        self.assertIn("That was all.", seen[2])

    async def test_all_of_the_days_stay_unfolded_and_the_open_one_is_among_them(self):
        """Older than two weeks the open day wasn't in the list at all, and after a note "All 20 days" was folded again."""
        for ago in range(20):
            notebook.add_entry("Poured plates.", datetime(2026, 12, 24, 9, 30) - timedelta(days=ago))
        seen = await self.at_the_page("""
          await page.until(() => page.button('All 20 days') && page.$('.entry')); await page.still();
          const out = [lit(), page.$$('.days .row').length];
          page.button('All 20 days').click(); out.push(page.$$('.days .row').length);
          page.type(page.$('textarea'), 'Labelled the tubes'); page.button('Note it').click();
          await page.until(() => page.text().includes('Labelled')); await page.still();
          return [...out, page.$$('.days .row').length];
        """, at="#/notebook/2026-12-05")
        self.assertEqual(seen, [["2026-12-05"], 15, 20, 21])

    async def test_words_picked_out_stay_picked_out(self):
        """The log is drawn again every four seconds, the overview every eight, and they were let go before they were copied."""
        for place, what in {"logs": ".log", "overview": ".grid .card"}.items():
            with self.subTest(place):
                seen = await self.at_the_page("""
                  const again = async () => { page.doc.dispatchEvent(new page.Ev('visibilitychange')); await page.still(); };   // (it looks at once when the window comes back)
                  const there = await page.until(() => page.$('%s') && page.$('%s').firstChild && page.$('%s')); await page.still();
                  const first = there.firstChild; page.pickOut('a few words', first); await again(); const held = there.firstChild === first;
                  page.pickOut(''); await again();
                  return [held, there.firstChild === first];
                """ % (what, what, what), at=f"#/{place}")
                self.assertEqual(seen, [True, False])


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
              await page.sure(page.button('Restart Puck'));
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
