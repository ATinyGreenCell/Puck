"""The dashboard on what Puck puts on top of a lab entry, on reminders and on what it has learned: told apart from their own
words, changed and taken off without losing any of them, and read by nothing else as theirs."""

import unittest
from datetime import datetime, timedelta

import pages  # noqa: F401  (finds node)
from puck_server import bigread, notebook, own, reminders, usual
import test_audit_blind_dashboard as blind
from test_dash import Dash

THEIRS = "Today I made the medium, and I weighed 4.26 grams of MS salts for one liter of it."
BLOCK = (f"> {notebook.IN_SHORT} Plant medium\n> - MS salts, 4.26 grams in 1 liter\n> - **To check:** 5 grams per liter in 1 liter is 5 grams, "
         "but 4.26 grams were weighed.\n> - **Later:** check the plates, Sunday 27 December (I'll remind you at 9 AM)")


def on_top(day: str, index: int = 0, block: str = BLOCK) -> None:
    path = notebook.day_of(datetime.strptime(day, "%Y-%m-%d").date())
    notebook.put_on_top(path, index, notebook.read_day(path)[1][index].sha, block)


class TheirWordsAndPucks(Dash):
    def note(self, text: str = THEIRS) -> str:
        return notebook.add_entry(text, datetime.now()).stem

    async def test_apart(self):
        day = self.note()
        on_top(day)
        (e,) = (await self.get(f"/api/v1/notebook/day/{day}"))[1]["entries"]
        self.assertEqual((e["words"], e["text"]), (THEIRS, f"{BLOCK}\n\n{THEIRS}"))
        self.assertEqual((e["puck"]["title"], e["puck"]["lines"]), ("Plant medium", ["MS salts, 4.26 grams in 1 liter"]))
        self.assertEqual([what for what, _ in e["puck"]["notes"]], ["To check", "Later"])
        (found,) = (await self.get("/api/v1/notebook/search?q=weighed"))[1]["found"]
        self.assertEqual(found["words"], THEIRS)
        self.note("Another one.")
        self.assertNotIn("puck", (await self.get(f"/api/v1/notebook/day/{day}"))[1]["entries"][1])

    async def test_a_change_with_them_and_without(self):
        day = self.note()
        on_top(day)
        for text, left in ((f"{BLOCK}\n\nNew words.", (BLOCK, "New words.")), ("New words.", ("", "New words."))):
            (e,) = (await self.get(f"/api/v1/notebook/day/{day}"))[1]["entries"]
            status, _ = await self.post(f"/api/v1/notebook/day/{day}/entry", {"index": 0, "sha": e["sha"], "text": text})
            self.assertEqual(status, 200)
            self.assertEqual(notebook.parted(notebook.read_day(notebook.day_of(datetime.now().date()))[1][0].text), left)

    async def test_nothing_else_takes_puck_s_lines_for_theirs(self):
        day = self.note()
        on_top(day)
        at = datetime.strptime(day, "%Y-%m-%d").date()
        self.assertEqual([e["heard"] for e in bigread.everything(at) if e["note"]], [THEIRS])
        pages_ = own.Own._those_days([notebook.day_of(at)], {"medium"})
        self.assertEqual(pages_[0].text.count("4.26 grams of MS salts"), 1)
        self.assertNotIn("In short", pages_[0].text, "there is room for all of it")
        self.assertIn("(Puck's remark, to check: 5 grams per liter in 1 liter is 5 grams", pages_[0].text)

    async def test_a_long_day_in_short(self):
        """"What did I do last week?": a long entry was cut off after its first words; what stands on top has all of it."""
        for i in range(12):
            day = self.note(f"Entry {i}. " + "I went on about the weather for a while and then about the gels. " * 12)
            on_top(day, i, f"> {notebook.IN_SHORT} Title {i}\n> - The last thing of entry {i}")
        text = own.Own._those_days([notebook.day_of(datetime.now().date())], {"nothing"})[0].text
        for i in range(12):
            self.assertIn(f"In short: Title {i}; The last thing of entry {i}", text)


class Reminders(Dash):
    async def test_set_seen_and_cancelled(self):
        status, r = await self.post("/api/v1/reminders", {"text": "check the plates", "when": "in three days at ten"})
        self.assertEqual((status, r["new"]), (200, True))
        at = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%dT10:00")
        self.assertEqual([(x["text"], x["at"]) for x in (await self.get("/api/v1/reminders"))[1]["waiting"]], [("check the plates", at)])
        self.assertEqual((await self.post("/api/v1/reminders", {"text": "check the plates", "when": "in three days at ten"}))[1]["new"], False)
        self.assertEqual((await self.post("/api/v1/reminders/cancel", {"key": r["key"]}))[0], 200)
        self.assertEqual((await self.post("/api/v1/reminders/cancel", {"key": r["key"]}))[0], 404)
        said = (await self.get("/api/v1/reminders"))[1]
        self.assertEqual((said["waiting"], [x["text"] for x in said["done"]]), ([], ["check the plates"]))
        self.assertRegex(said["done"][0]["done"], r"^cancelled \d{4}-")

    async def test_no_time_is_no_reminder(self):
        for body in ({"text": "x"}, {"text": "check it", "when": "soon"}, {"text": "check it", "when": "yesterday"}, {"text": "", "when": "tomorrow"},
                     {"text": "check it", "when": 7}):
            with self.subTest(body):
                self.assertEqual((await self.post("/api/v1/reminders", body))[0], 400)
        self.assertEqual((await self.post("/api/v1/reminders/cancel", {"key": None}))[0], 404)
        self.assertEqual(reminders.items(), [])


class Learned(Dash):
    async def test_seen_and_forgotten(self):
        self.assertEqual((await self.get("/api/v1/usual"))[1], {"lines": [], "asks": True, "writes": True})
        usual.learn("MS salts", "4.26 grams per liter", datetime(2026, 12, 23).date())
        usual.learn("MS salts", "3.26 grams per liter", datetime(2026, 12, 24).date())
        lines = (await self.get("/api/v1/usual"))[1]["lines"]
        self.assertEqual([(x["what"], x["value"], x["days"]) for x in lines],
                         [("MS salts", "4.26 grams per liter", ["2026-12-23"]), ("MS salts", "3.26 grams per liter", ["2026-12-24"])])
        self.assertEqual((await self.post("/api/v1/usual/remove", {"what": "MS salts", "value": "3.26 grams per liter"}))[0], 200)
        self.assertEqual((await self.post("/api/v1/usual/remove", {"what": "MS salts", "value": "3.26 grams per liter"}))[0], 404)
        self.assertEqual([x.value for x in usual.known().lines], ["4.26 grams per liter"])


class OnThePage(blind.TalkedTo):
    HELPERS, note, texts = blind.WordsBeingWritten.HELPERS, blind.WordsBeingWritten.note, blind.WordsBeingWritten.texts
    at_the_page = blind.WordsBeingWritten.at_the_page

    async def test_puck_s_lines_stand_apart_and_a_change_is_of_their_words(self):
        day = self.note(THEIRS, 2)
        on_top(day)
        seen = await self.at_the_page("""
          const e = await page.until(() => entry('In short, by Puck'));
          const out = [page.$('.bypuck', e).textContent, page.$('.pre', e).textContent, (await change('Today I made', 'I made it.')).value];
          page.button('Keep this').click();
          await page.until(() => /^Changed/.test(page.toast()) && entry('I made it.') && !page.button('Keep this'));
          return [...out, !!page.$('.bypuck', entry('I made it.'))];
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen[1:], [THEIRS, "I made it.", True])
        self.assertTrue(seen[0].startswith("In short, by PuckPlant medium"), seen[0])
        self.assertNotIn("*", seen[0])
        self.assertEqual(self.texts(day), [f"{BLOCK}\n\nI made it."])

    async def test_puck_s_lines_come_while_the_words_are_being_changed(self):
        day = self.note(THEIRS, 2)
        seen = await self.at_the_page("""
          await change('Today I made', 'I made it.');
          await page.act('looked_over');
          page.button('Keep this').click();
          await page.until(() => /^Changed/.test(page.toast()) && entry('I made it.'));
          return [page.text().includes('It says now'), !!page.$('.bypuck')];
        """, at=f"#/notebook/{day}", looked_over=lambda: on_top(day))
        self.assertEqual(seen, [False, True])
        self.assertEqual(self.texts(day), [f"{BLOCK}\n\nI made it."])

    async def test_puck_s_lines_taken_off(self):
        day = self.note(THEIRS, 2)
        on_top(day)
        await self.at_the_page("""
          const off = page.button("Take off Puck's lines", await page.until(() => entry('In short, by Puck'))); off.click(); off.click();
          await page.until(() => /^Taken off/.test(page.toast()) && !page.$('.bypuck') && entry('Today I made'));
        """, at=f"#/notebook/{day}")
        self.assertEqual(self.texts(day), [THEIRS])

    async def test_a_reminder(self):
        await self.at_the_page("""
          await page.until(() => page.text().includes('None waiting'));
          page.type(page.$$('input')[1], 'check the plates');
          page.button('Remind me').click();
          await page.sleep(50);
          page.type(page.$$('input')[2], 'soon');
          page.button('Remind me').click();
          await page.until(() => /as you would say it/.test(page.toast()));
          page.type(page.$$('input')[2], 'tomorrow at ten');
          page.button('Remind me').click();
          await page.until(() => /^I'll remind you/.test(page.toast()) && page.$$('.row').some((r) => r.textContent.startsWith('check the plates')));
        """, at="#/todo")
        self.assertEqual([r.text for r in reminders.waiting()], ["check the plates"])
        self.assertEqual(reminders.waiting()[0].at.hour, 10)
        await self.at_the_page("""
          const x = page.button('×', await page.until(() => page.$$('.row').find((r) => r.textContent.startsWith('check the plates')))); x.click(); x.click();
          await page.until(() => /Cancelled/.test(page.toast()) && page.text().includes('None waiting'));
        """, at="#/todo")
        self.assertEqual(reminders.waiting(), [])

    async def test_what_it_has_learned(self):
        usual.learn("MS salts", "4.26 grams per liter", blind.TODAY.date())
        await self.at_the_page("""
          const x = page.button('Forget', await page.until(() => page.$$('.row').find((r) => r.textContent.startsWith('MS salts: 4.26 grams per liter')))); x.click(); x.click();
          await page.until(() => /Forgotten/.test(page.toast()) && page.text().includes('Nothing yet: how strong'));
        """, at="#/memory")
        self.assertEqual(usual.known().lines, [])


if __name__ == "__main__":
    unittest.main()
