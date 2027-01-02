"""A machine's tab on the dashboard's page (dash/static/app.js, machineView), and the readings it leads to: the page's own
script in Node against a real dashboard, with a NanoDrop behind it that behaves as a real one does (fake_nanodrop.py).

What these hold: the tab is there because the machine has a panel, and the page knows nothing about it; a sample is
measured, shown and named from it; Stop can be touched while it is being drawn again; what can't be done says why; a
machine that is busy for somebody else is shown as that; and what was typed outlives the page drawing itself again. A tab
that was left asks for nothing more, and one come back to, or left open, says what is so by now."""

import asyncio
import json
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np
from fake_nanodrop import FakeND
from pages import Pages

from puck_server import machines, notebook
from puck_server.machines import Machine, Reading, kinds, nanodrop, panel, sticks
import quick
from test_panels import Slow

DO = """
  const ask = async (id) => { const b = page.$(`button[data-do="${id}"]`); await page.until(() => !b.disabled); b.click(); };
  const done = (title) => page.until(() => page.$('.result h2') && page.$('.result h2').textContent.includes(title) && page.$('.result .dots').hidden, 12000);
"""


class Tab(Pages):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        panel._now.clear()
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)
        self.fake, self.reached = FakeND(ng_ul=100.0), ({"lit": 0, "stuck": False}, "")
        for name, value in (("SETTLE_S", 0.0), ("PRESS_S", 0.0), ("DRAW_S", 0.0)):
            self.patch(nanodrop, name, value)
        self.patch(nanodrop.NANODROP, "_link", lambda m: self.fake)
        self.patch(nanodrop.NANODROP, "reached", lambda m: self.reached)

    def patch(self, what, name, value):
        p = mock.patch.object(what, name, value)
        p.start()
        self.addCleanup(p.stop)

    def sample_on(self):
        self.fake.on_sample = True
        return {}

    def keep(self, stem, summary, day="2026-12-23"):
        """A reading of the NanoDrop's, among those that were kept."""
        p = np.arange(2048, dtype=float)
        nm = 180.0 + 0.36 * p - 1.5e-5 * p ** 2 - 1e-9 * p ** 3
        a = 0.2 * np.exp(-((nm - 550) / 18) ** 2) + 0.05
        folder = self.data / "instruments" / "nanodrop" / day[:4] / day
        folder.mkdir(parents=True, exist_ok=True)
        rows = ["pixel,nm,blank_dark,blank,sample_dark,sample,absorbance_instrument_path"]
        rows += [f"{i},{nm[i]:.3f},100,2000,100,2000,{a[i] if not 850 <= i <= 860 else -3.0:.5f}" for i in range(2048)]
        (folder / f"{stem}.csv").write_text("\n".join(rows) + "\n")
        (folder / f"{stem}.json").write_text(json.dumps({"path_mm": 1.0, "read_at": "1 mm", "notes": [], **summary}))


class NanoDropTab(Tab):
    async def test_blanked_measured_and_named_on_the_page(self):
        out = await self.page(DO + """
          await page.until(() => page.$('nav button[data-place="machine/nanodrop"]'));
          page.$('nav button[data-place="machine/nanodrop"]').click();
          await page.until(() => page.$('button[data-do="measure"]'));
          const out = { title: page.$('h1').textContent, chips: page.$$('.chip').map((c) => c.textContent), first: page.text(),
                        measure: page.$('button[data-do="measure"]').disabled };
          page.type(page.$('[data-setting="buffer"] input'), 'TE');
          await ask('blank'); await done('Blank');
          out.blank = page.$('.result').textContent;
          await page.act('sample');
          page.type(page.$('[data-setting="sample"] input'), 'phiX 09');
          await ask('measure'); await done('dsDNA');
          out.result = page.$('.result').textContent; out.value = page.$('.value').textContent;
          out.next = page.$('[data-setting="sample"] input').value;
          await page.until(() => page.$$('.row').some((r) => r.textContent.includes('phiX 09')));
          out.trouble = page.toast(); out.text = page.text();
          return out;
        """, at="#/overview", sample=self.sample_on)
        self.assertEqual((out["title"], out["measure"]), ("NanoDrop", True))
        self.assertIn("not blanked yet", out["chips"])
        self.assertIn("Blank it first.", out["first"])
        self.assertIn("Blank · TE", out["blank"])
        self.assertIn("press Measure", out["blank"])
        self.assertRegex(out["value"], r"^(9[7-9]|10[0-3])\.\dng/µL$")
        self.assertIn("dsDNA · phiX 09", out["result"])
        self.assertIn("260/280", out["result"])
        self.assertEqual(out["next"], "phiX 10")
        self.assertEqual(out["trouble"], "")
        self.assertNotRegex(out["text"], r"undefined|\[object|NaN|null")
        self.assertIn("The NanoDrop, phiX 09, dsDNA", notebook.last_entry()[1])

    async def test_a_reading_taken_out_loud_is_named_afterwards(self):
        await asyncio.to_thread(nanodrop.NANODROP._act, self.m, "blank")
        self.fake.on_sample = True
        await asyncio.to_thread(nanodrop.NANODROP._act, self.m, "measure")
        before = notebook.last_entry()[1]
        self.assertIn("The NanoDrop, dsDNA: ", before)
        out = await self.page("""
          await page.until(() => page.button('Name it'));
          const by = page.$('.result').textContent;
          page.button('Name it').click();
          page.type(page.$('.namer input'), 'midi, lane 4');
          await page.sleep(3300);                                   // (the tab looks again meanwhile)
          const kept = page.$('.namer input').value;
          page.press(page.$('.namer input'), 'Enter');
          await page.until(() => page.button('Rename'));
          return { by, kept, toast: page.toast(), rows: page.$$('.row.dot').map((r) => r.textContent) };
        """, at="#/machine/nanodrop")
        self.assertIn("asked for by voice", out["by"])
        self.assertEqual((out["kept"], out["toast"]), ("midi, lane 4", "Named, in the notebook too."))
        self.assertIn("midi, lane 4", out["rows"][0])
        self.assertEqual(notebook.last_entry()[1], before.replace("The NanoDrop, dsDNA", "The NanoDrop, midi, lane 4, dsDNA"))
        rid = (await self.get("/api/v1/readings"))[1]["readings"][0]["id"]
        status, got = await self.post(f"/api/v1/readings/{rid}/sample", {"sample": ""})       # (and taken off again)
        self.assertEqual((status, got["notebook"], got["reading"]["sample"]), (200, True, ""))
        self.assertEqual(notebook.last_entry()[1], before)

    async def test_a_name_is_used_once_also_by_one_who_went_elsewhere_meanwhile(self):
        """Ten seconds of measuring, spent on another tab: back here the name was still in its box, and the next sample was
        kept under it, in the notebook too."""
        await asyncio.to_thread(nanodrop.NANODROP._act, self.m, "blank")
        self.fake.on_sample = True

        async def done():
            self.assertTrue(await panel.over(panel.last("nanodrop"), 20))
            return {}
        out = await self.page(DO + """
          const box = () => page.$('[data-setting="sample"] input');
          await page.until(() => page.$('button[data-do="measure"]') && !page.$('button[data-do="measure"]').disabled);
          const out = [];
          for (const typed of ['phiX 09', ' T4  lysate ']) {
            page.type(box(), typed);
            const asks = page.net.asked.filter((a) => a.endsWith('/do')).length;
            await ask('measure');
            await page.until(() => page.net.asked.filter((a) => a.endsWith('/do')).length > asks);
            await page.sleep(100);
            await page.go('#/todo'); await page.until(() => page.text().includes('Open ('));
            await page.act('done');
            await page.go('#/machine/nanodrop'); await page.until(box);
            await page.sleep(300);
            out.push(box().value);
            page.type(box(), 'mine'); await page.sleep(3300);       // (used once: it isn't taken away again)
            out.push(box().value);
          }
          return out;
        """, at="#/machine/nanodrop", done=done)
        self.assertEqual(out, ["phiX 10", "mine", "", "mine"])
        self.assertIn("The NanoDrop, T4 lysate, dsDNA", notebook.last_entry()[1])

    async def test_the_first_thing_measured_while_it_is_open_shows_among_the_rest(self):
        """Out loud, and over between two looks: it was in "What it measured last" once something else had been."""
        async def by_voice():
            await asyncio.to_thread(nanodrop.NANODROP._act, self.m, "blank")
            self.fake.on_sample = True
            await asyncio.to_thread(nanodrop.NANODROP._act, self.m, "measure")
            return {}
        out = await self.page("""
          await page.until(() => page.$('.result') && page.$('.result').textContent.includes('Nothing asked of it'));
          await page.act('by_voice');
          await page.until(() => page.button('Name it'), 8000);
          return page.$$('.row.dot').length;
        """, at="#/machine/nanodrop", by_voice=by_voice)
        self.assertEqual(out, 1)

    async def test_copied_as_a_spreadsheet_takes_it(self):
        """"1,250" is two numbers there, or none; and "-0.0" is one nobody measured."""
        self.keep("100000-dsdna", {"kind": "dsdna", "ng_ul": 1250.4, "r280": 1.85, "r230": 2.1, "sample": "midi"})
        self.keep("100100-dsdna", {"kind": "dsdna", "ng_ul": -0.04, "r280": None, "r230": None})
        self.keep("100200-protein", {"kind": "protein", "label": "protein (E1% 200)", "value": 0.014, "unit": "mg/mL"})
        self.keep("100300-cells", {"kind": "cells", "label": "cells", "value": -0.001, "unit": "OD600"})
        self.keep("100400-uvvis", {"kind": "uvvis", "label": "UV-Vis", "value": None, "unit": "", "at_10mm": {"550": 2.0, "700": -0.001}})
        out = await self.page("""
          const b = await page.until(() => page.button('Copy as a table'));
          b.click();
          await page.until(() => page.copied.length && page.toast());
          return { sheet: page.copied[0], shown: page.$$('.row.dot b').map((x) => x.textContent), toast: page.toast() };
        """, at="#/machine/nanodrop")
        lines = [line.split("\t") for line in out["sheet"].splitlines()]
        self.assertEqual(lines[0], ["when", "sample", "as", "value", "unit", "260/280", "260/230", "read at"])
        self.assertEqual([(cells[0], cells[3], cells[4]) for cells in lines[1:]],
                         [("2026-12-23 10:04:00", "A550 2.00 · A700 0.00", ""),
                          ("2026-12-23 10:03:00", "0.00", "OD600"), ("2026-12-23 10:02:00", "0.014", "mg/mL"),
                          ("2026-12-23 10:01:00", "0.0", "ng/µL"), ("2026-12-23 10:00:00", "1250", "ng/µL")])
        self.assertEqual((lines[-1][1], lines[-1][5:]), ("midi", ["1.85", "2.10", "1 mm"]))
        self.assertEqual(out["shown"][1:], ["0.00", "0.014", "0.0", "1,250"])
        self.assertEqual({len(cells) for cells in lines}, {8})
        self.assertIn("5 readings copied", out["toast"])

    async def test_only_what_goes_with_what_it_is_measured_as_is_shown_and_sent(self):
        out = await self.page("""
          await page.until(() => page.$('button[data-do="measure"]'));
          const shown = () => page.$$('[data-setting]').filter((s) => !s.hidden).map((s) => s.dataset.setting);
          const out = { dna: shown() };
          const pick = (x) => page.$(`button[data-choice="${x}"]`).click();
          pick('protein'); out.protein = shown();
          pick('own'); out.own = shown(); out.on = page.$('button[data-choice="own"]').classList.contains('on');
          pick('uvvis'); out.uvvis = shown();
          pick('cells'); out.cells = shown();
          return out;
        """, at="#/machine/nanodrop")
        self.assertEqual(out["dna"], ["buffer", "what", "sample", "path"])
        self.assertEqual(out["protein"], ["buffer", "what", "protein", "sample", "path"])
        self.assertEqual((out["own"], out["on"]), (["buffer", "what", "protein", "e1", "sample", "path"], True))
        self.assertEqual(out["uvvis"], ["buffer", "what", "at", "base", "sample", "path"])
        self.assertEqual(out["cells"], ["buffer", "what", "sample"])

    async def test_a_culture_measured_and_looked_at_with_the_other_readings(self):
        self.fake.shape = lambda nm: 2.5 * (600.0 / nm) ** 2
        out = await self.page(DO + """
          await page.until(() => page.$('button[data-do="blank"]'));
          await ask('blank'); await done('Blank');
          await page.act('sample');
          page.$('button[data-choice="cells"]').click();
          page.type(page.$('[data-setting="sample"] input'), 'E. coli');
          await ask('measure'); await done('cells');
          const out = { value: page.$('.value').textContent, left: page.$('[data-setting="sample"] input').value };
          page.$('.result a').click();
          await page.until(() => page.$('h1').textContent === 'Readings' && page.button('Rename'));
          out.reading = page.text(); out.toast = page.toast();
          return out;
        """, at="#/machine/nanodrop", sample=self.sample_on)
        self.assertRegex(out["value"], r"^2\.\d\dOD600$")
        self.assertEqual((out["left"], out["toast"]), ("", ""))           # (a name without a number has been used)
        self.assertRegex(out["reading"], r"2\.\d\d OD600 cells")
        self.assertIn("E. coli", out["reading"])
        self.assertNotRegex(out["reading"], r"undefined|\[object|NaN|whole spectrum")

    async def test_the_arm_up_is_said_and_can_be_overruled(self):
        self.fake.room = 4000.0
        out = await self.page(DO + """
          await page.until(() => page.$('button[data-do="blank"]'));
          page.type(page.$('[data-setting="buffer"] input'), 'SM');
          await ask('blank');
          const again = await page.until(() => page.button('It is down: flash anyway'), 20000);
          const said = page.$('.result').textContent;
          again.click(); await done('· SM');
          return { said, after: page.$('.result').textContent };
        """, at="#/machine/nanodrop")
        self.assertIn("The arm looks up", out["said"])
        self.assertIn("I haven't flashed anything", out["said"])
        self.assertIn("Blank · SM", out["after"])

    async def test_a_stick_that_isn_t_there_says_so_and_nothing_can_be_asked(self):
        self.reached = (None, "I can't see the NanoDrop: the bench stick isn't connected.")
        out = await self.page("""
          await page.until(() => page.$('.card.warn') && page.$('.card.warn').textContent);
          return { says: page.$('.card.warn').textContent, off: page.$$('button[data-do]').every((b) => b.disabled) };
        """, at="#/machine/nanodrop")
        self.assertEqual(out, {"says": "I can't see the NanoDrop: the bench stick isn't connected.", "off": True})


class AnyTab(Tab):
    """One whose machine only waits: what the page does with whatever a panel says."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.slow = Slow()
        self.patch(kinds, "panel_of", lambda kind: self.slow if kind == "nanodrop" else None)

    async def test_stopped_from_the_page_while_it_is_drawn_again_and_again(self):
        out = await self.page("""
          await page.until(() => page.$('button[data-do="wait"]'));
          page.$('button[data-do="wait"]').click();
          const stop = await page.until(() => { const b = page.button('Stop'); return b && !b.hidden && b; });
          await page.sleep(900);                                    // (drawn a few times over since)
          const same = page.button('Stop') === stop, others = page.$('button[data-do="fall"]').disabled;
          stop.click();
          await page.until(() => page.$('.result').textContent.includes('Stopped.'));
          await page.until(() => !page.$('button[data-do="wait"]').disabled);
          return { same, others, hidden: page.button('Stop').hidden };
        """, at="#/machine/nanodrop")
        self.assertEqual(out, {"same": True, "others": True, "hidden": True})

    async def test_busy_for_somebody_else_is_shown_as_it_goes(self):
        job = panel.begin(panel.Job("nanodrop", "blank", "Blanking", {}, "voice"))
        job.at("Reading at 1 mm: scan 2 of 5", 0.3)

        def over():
            panel.end(job, Reading(["Blanked."]))
            return {}

        out = await self.page("""
          await page.until(() => page.$('.result') && page.$('.result').textContent.includes('scan 2 of 5'));
          const during = page.$('.result').textContent, off = page.$('button[data-do="wait"]').disabled;
          await page.act('over');
          await page.until(() => page.$('.result').textContent.includes('Blanked.') && !page.$('button[data-do="wait"]').disabled);
          return { during, off };
        """, at="#/machine/nanodrop", over=over)
        self.assertIn("asked for by voice", out["during"])
        self.assertTrue(out["off"])

    async def test_one_that_asks_twice(self):
        out = await self.page("""
          const b = await page.until(() => page.$('button[data-do="wipe"]'));
          b.click();
          const asked = b.textContent;
          await page.sure(b);
          await page.until(() => page.$('.result').textContent.includes('Waited.'));
          return { asked };
        """, at="#/machine/nanodrop")
        self.assertEqual(out["asked"], "Yes, wipe it")
        self.assertEqual([d[0] for d in self.slow.did], ["wipe"])

    async def test_puck_gone_and_back_in_the_middle(self):
        def restarted():
            for job in panel._now.values():
                job.stop()
            panel._now.clear()
            return {}

        out = await self.page("""
          await page.until(() => page.$('button[data-do="wait"]'));
          page.$('button[data-do="wait"]').click();
          await page.until(() => page.button('Stop') && !page.button('Stop').hidden);
          page.net.gone = true;
          await page.until(() => page.$('.card.warn') && page.$('.card.warn').textContent.includes("isn't answering"));
          await page.act('restarted'); page.net.gone = false;
          await page.until(() => page.$('.result').textContent.includes('Puck started again in the middle'));
          await page.until(() => !page.$('button[data-do="wait"]').disabled && !page.$('.card.warn').textContent);
          await page.sleep(3200);
          return page.$('.result').textContent;
        """, at="#/machine/nanodrop", restarted=restarted)
        self.assertIn("isn't known", out)                          # (and it still says so once it has looked again)

    async def test_what_was_set_is_there_again_on_coming_back(self):
        out = await self.page("""
          await page.until(() => page.$('[data-setting="s"] input'));
          page.type(page.$('[data-setting="s"] input'), '7');
          await page.go('#/todo'); await page.until(() => page.text().includes('Open ('));
          await page.go('#/machine/nanodrop'); await page.until(() => page.$('[data-setting="s"] input'));
          return page.$('[data-setting="s"] input').value;
        """, at="#/machine/nanodrop")
        self.assertEqual(out, "7")

    async def test_left_it_asks_for_nothing_more(self):
        """An answer that came after it had been left had it follow the job from there on, three times a second, for as long
        as the page was open: one more with every visit."""
        def begins():
            job = panel.begin(panel.Job("nanodrop", "wait", "Wait", {}, "voice"))
            self.addCleanup(panel.end, job, Reading([]))
            return {}
        out = await self.page("""
          await page.until(() => page.$('button[data-do="wait"]'));
          let let_go = null;
          page.net.before = async (method, path) => { if (path.endsWith('/panel')) await new Promise((r) => { let_go = r; }); };
          await page.until(() => let_go, 6000);
          await page.act('begins');
          await page.go('#/todo'); await page.until(() => page.text().includes('Open ('));
          page.net.before = null; let_go();
          await page.sleep(400);
          const before = page.net.asked.length;
          await page.sleep(1500);
          return page.net.asked.slice(before).filter((a) => a.includes('/machines/nanodrop'));
        """, at="#/machine/nanodrop", begins=begins)
        self.assertEqual(out, [])

    async def test_a_reading_of_just_now_is_that_in_any_time_zone(self):
        """On a phone in another time zone than the box it was "in 5 h"."""
        at = time.localtime()
        self.keep(time.strftime("%H%M%S-dsdna", at), {"kind": "dsdna", "ng_ul": 50.0, "r280": 1.8, "r230": 2.0}, day=time.strftime("%Y-%m-%d", at))
        self.patch(self.slow, "live", lambda m: panel.Live(readings=True))
        for tz in ("Asia/Tokyo", "America/Los_Angeles"):   # (one of them, at least, isn't where this runs)
            with self.subTest(tz):
                said = await self.page("return (await page.until(() => page.$('.row.dot'))).textContent;", at="#/machine/nanodrop", tz=tz)
                self.assertIn("just now · 260/280", said)

    async def test_left_open_it_goes_on_saying_how_long_ago(self):
        """"Just now", an hour later."""
        job = panel.begin(panel.Job("nanodrop", "wait", "Wait", {}, "voice"))
        panel.end(job, Reading(["Waited."]))
        job.began = time.time() - 56
        at = time.localtime(time.time() - 56)
        self.keep(time.strftime("%H%M%S-dsdna", at), {"kind": "dsdna", "ng_ul": 50.0, "r280": 1.8, "r230": 2.0},
                  day=time.strftime("%Y-%m-%d", at))
        self.patch(self.slow, "live", lambda m: panel.Live(readings=True))
        out = await self.page("""
          await page.until(() => page.$('.row.dot') && page.$('.result').textContent.includes('Waited.'));
          const row = page.$('.row.dot'), at_first = [page.$('.result').textContent, row.textContent];
          await page.until(() => !page.$('.result').textContent.includes('just now') && !row.textContent.includes('just now'), 12000);
          return { at_first, then: [page.$('.result').textContent, row.textContent], same: page.$('.row.dot') === row };
        """, at="#/machine/nanodrop")
        for words in out["at_first"]:
            self.assertIn("just now", words)
        for words in out["then"]:
            self.assertIn("1 min ago", words)
        self.assertTrue(out["same"], "the list was drawn again for it, from under a finger")

    async def test_a_panel_that_changes_under_an_open_page(self):
        """Puck updated meanwhile: a setting that is new has its own value (it was "undefined", and sent as that), and a card
        may have words alone."""
        def updated():
            wait, *rest = self.slow.controls
            self.slow.controls = (replace(wait, fields=(*wait.fields, panel.Field("n", "Note", value="x"))), *rest)
            self.slow.live = lambda m: panel.Live(chips=[("here", "")], facts=[{"title": "It", "lines": ["Only words."]}])
            return {}
        out = await self.page("""
          await page.until(() => page.$('[data-setting="s"] input'));
          page.type(page.$('[data-setting="s"] input'), '0');
          await page.act('updated');
          await page.until(() => page.$('[data-setting="n"] input'), 6000);
          const out = { n: page.$('[data-setting="n"] input').value, s: page.$('[data-setting="s"] input').value };
          page.$('button[data-do="wait"]').click();
          await page.until(() => page.$('.result').textContent.includes('Waited.'));
          await page.until(() => page.text().includes('Only words.'), 4000);
          return { ...out, trouble: page.toast() + page.$('.card.warn').textContent };
        """, at="#/machine/nanodrop", updated=updated)
        self.assertEqual(out, {"n": "x", "s": "0", "trouble": ""})
        self.assertEqual(self.slow.did[0][1], {"s": 0.0, "n": "x"})

    async def test_one_of_many_is_found_in_a_list_that_can_be_narrowed(self):
        """The protocols an instrument keeps: with thirty pills in a heap nobody finds theirs. What was typed to narrow it, and what
        was chosen, outlive the page drawing itself again (another protocol was kept meanwhile)."""
        many = [panel.Choice(f"P{i}", f"Protocol {i}", "touchdown" if i % 10 == 7 else "") for i in range(30)]
        def with_(choices):
            self.slow.controls = (panel.Control("run", "Run", "Runs one.", (panel.Field("p", "Which", "choice", tuple(choices), value=None),), main=True),)
        with_(many)

        def another():
            with_([panel.Choice("new", "Brand new", "touchdown"), *many])
            return {}
        out = await self.page("""
          const box = () => page.$('[data-setting="p"] input');
          const seen = () => page.$$('.pick').filter((b) => !b.hidden).map((b) => b.dataset.choice), on = () => page.$$('.pick.on').map((b) => b.dataset.choice);
          await page.until(box);
          const out = { all: seen().length, says: box().getAttribute('placeholder'), on: on() };
          page.type(box(), 'proTO touch'); out.narrowed = seen();
          page.$('.pick[data-choice="P17"]').click();
          page.type(box(), 'nothing like it'); out.none = [seen(), page.$('.picks p').hidden];
          box().focus();
          page.type(box(), 'touch');
          await page.act('another');
          await page.until(() => page.$('.pick[data-choice="new"]'), 6000);
          out.after = [box().value, seen(), on(), page.doc.activeElement === box()];
          page.type(box(), 'brand'); page.press(box(), 'Enter'); out.entered = on();
          page.type(box(), ''); page.press(box(), 'ArrowDown'); page.press(page.doc.activeElement, 'ArrowDown'); page.press(page.doc.activeElement, 'ArrowDown');
          out.arrows = [on(), page.$$('.pick').filter((b) => b.getAttribute('tabindex') === '0').length];
          page.$('button[data-do="run"]').click();
          await page.until(() => page.$('.result').textContent.includes('Waited.'));
          return out;
        """, at="#/machine/nanodrop", another=another)
        self.assertEqual((out["all"], out["says"], out["on"]), (30, "Find one of these 30", []))
        self.assertEqual(out["narrowed"], ["P7", "P17", "P27"])
        self.assertEqual(out["none"], [["P17"], False], "the chosen one stays: it is what would be started")
        self.assertEqual(out["after"], ["touch", ["new", "P7", "P17", "P27"], ["P17"], True])
        self.assertEqual((out["entered"], out["arrows"]), (["new"], [["P1"], 1]))
        self.assertEqual(self.slow.did, [("run", {"p": "P1"}, self.slow.did[0][2])])

    async def test_signed_out_on_purpose_nothing_typed_is_left_for_the_next_one(self):
        for way in ("Sign out", "Sign out everywhere"):
            with self.subTest(way=way):
                out = await self.page(f"""
                  await page.until(() => page.$('[data-setting="s"] input'));
                  page.type(page.$('[data-setting="s"] input'), '7');
                  await page.go('#/settings');
                  const b = await page.until(() => page.button({json.dumps(way)}));
                  if (b.textContent === 'Sign out') b.click(); else await page.sure(b);
                  await page.until(() => page.$('.login'));
                  page.type(page.$('.login input'), {json.dumps(self.token)});
                  page.$('.login').dispatchEvent(new page.Ev('submit'));
                  await page.until(() => !page.$('.login'));
                  await page.go('#/machine/nanodrop');
                  const box = await page.until(() => page.$('[data-setting="s"] input'));
                  return box.value;
                """, at="#/machine/nanodrop")
                self.assertEqual(out, "5")

    async def test_where_puck_may_only_look_it_says_how_to_let_it(self):
        machines.save(replace(self.m, scopes=("read",)))
        out = await self.page("""
          await page.until(() => page.$('.card.warn') && page.$('.card.warn').textContent);
          return { says: page.$('.card.warn').textContent, off: page.$('button[data-do="wait"]').disabled, twice: page.text().split('may only look').length };
        """, at="#/machine/nanodrop")
        self.assertIn("may only look at the NanoDrop", out["says"])
        self.assertEqual((out["off"], out["twice"]), (True, 2))

    async def test_the_machines_place_leads_to_it(self):
        out = await self.page("""
          const link = await page.until(() => page.$('main a[href="#/machine/nanodrop"]'));
          link.click();
          await page.until(() => page.$('h1').textContent === 'NanoDrop');
          return page.at();
        """, at="#/machines")
        self.assertEqual(out, "#/machine/nanodrop")


class ThePuckNet(Tab):
    """All the sticks together, on the page of the machines."""
    WIRE = {"link": True, "mbps": 100, "role": "serves", "ip": "192.168.77.1/24", "heard": "", "why": "",
            "peers": [{"ip": "192.168.77.2", "name": "cycler"}]}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.here = []
        self.patch(sticks, "status", lambda hub=None: self.here)
        self.patch(sticks, "stick_keys", lambda: {"bench": b"", "prep": b"", "attic": b""})

    def stick(self, name, devices=(), wire=None):
        self.here.append({"stick": name, "fw": "puck-stick 1.4.0 esp32p4", "since": time.time(), "wire": wire,
                          "devices": [{"dev": d, "serial": "", "product": "USB-Serial"} for d in devices], "others": []})

    async def test_each_stick_with_what_is_on_it_and_those_that_are_away(self):
        machines.save(Machine(id="cycler", called="the cycler", kind="opentrons", address="stick:prep/192.168.77.2:7000"))
        self.stick("bench", ["2457:1002"])
        self.stick("prep", ["067b:2303"], self.WIRE)
        _, got = await self.get("/api/v1/machines")
        self.assertEqual([(s["stick"], s["on_it"], s["ethernet"]) for s in got["sticks"]], [
            ("bench", ["the NanoDrop"], ""),
            ("prep", ["USB-Serial", "the cycler"], "on its Ethernet 192.168.77.2 cycler (a cable of its own)")])
        self.assertEqual(got["sticks_away"], ["attic"])
        rows = """
          await page.until(() => page.$('.switch'));
          return page.$$('.stack .card .row').map((r) => [r.className, r.textContent]).filter((r) => /^(bench|prep|attic) /.test(r[1]));
        """
        self.assertEqual(await self.page(rows, at="#/machines"), [
            ["row dot", "bench · the NanoDroppuck-stick 1.4.0 esp32p4"],
            ["row dot", "prep · USB-Serial, the cyclerpuck-stick 1.4.0 esp32p4 · on its Ethernet 192.168.77.2 cycler (a cable of its own)"],
            ["row dot off", "attic · not connected"]])

    async def test_without_any_stick_there_is_no_net(self):
        self.patch(sticks, "stick_keys", dict)
        text = await self.page("await page.until(() => page.$('.switch')); return page.text();", at="#/machines")
        self.assertNotIn("Puck net", text)


class OtherReadings(Tab):
    """What the readings' own place makes of kinds that aren't nucleic acids."""

    async def test_each_with_its_own_baseline_and_no_spike_where_the_lamp_was_too_bright(self):
        self.keep("100000-uvvis", {"kind": "uvvis", "label": "UV-Vis", "value": None, "unit": "", "base_nm": 700.0,
                                   "at_10mm": {"550": 2.0, "484": None}, "too_bright": [[849, 861]], "rows": [["A550", "2.000"]]})
        self.keep("110000-cells", {"kind": "cells", "label": "cells", "value": 1.234, "unit": "OD600", "base_nm": None,
                                   "at_10mm": {"600": 1.234}, "too_bright": [[849, 861]], "rows": [["A600", "1.234"]]})
        _, uvvis = await self.get("/api/v1/readings/nanodrop/2026-12-23/100000-uvvis")
        y = uvvis["curve"]["y"]
        self.assertEqual((uvvis["curve"]["x0"], len(y), uvvis["wide"], uvvis["marks"]), (220, 531, None, [550, 484]))
        self.assertAlmostEqual(y[550 - 220], 2.0, delta=0.05)
        self.assertAlmostEqual(y[700 - 220], 0.0, delta=0.01)
        self.assertGreater(min(y), -0.05)
        _, cells = await self.get("/api/v1/readings/nanodrop/2026-12-23/110000-cells")
        self.assertAlmostEqual(cells["curve"]["y"][700 - 220], 0.5, delta=0.01)       # (nothing is taken off a culture)
        self.assertEqual(cells["marks"], [600])
        out = await self.page("""
          await page.until(() => page.$$('.readings .row').length === 2 && page.button('Name it'));
          return page.$$('.readings .row').map((r) => r.textContent);
        """, at="#/readings")
        self.assertIn("1.23 OD600 cells", out[0])
        self.assertIn("A550 2.00 UV-Vis", out[1])

    async def test_only_a_name_is_changed_and_only_by_a_name(self):
        self.keep("100000-dsdna", {"kind": "dsdna", "ng_ul": 50.0, "r280": 1.8, "r230": 2.0, "a260_10mm": 1.0, "machine": "nanodrop"})
        f = self.data / "instruments" / "nanodrop" / "2026" / "2026-12-23" / "100000-dsdna.json"
        was, at = json.loads(f.read_text()), "/api/v1/readings/nanodrop/2026-12-23/100000-dsdna/sample"
        for body in ({}, {"sample": 5}, {"sample": "x" * 61}):
            self.assertEqual((await self.post(at, body))[0], 400, body)
        self.assertEqual((await self.post(at.replace("100000", "100001"), {"sample": "x"}))[0], 404)
        self.assertEqual((await self.post(at.replace("nanodrop/2026-12-23", "nanodrop/..%2F.."), {"sample": "x"}))[0], 400)
        status, got = await self.post(at, {"sample": " prep\n 3 "})
        self.assertEqual((status, got["reading"]["sample"], got["notebook"]), (200, "prep 3", False))
        self.assertEqual(json.loads(f.read_text()), {**was, "sample": "prep 3"})
        self.assertEqual([p.name for p in f.parent.iterdir() if p.name.startswith(".")], [])


class NamesThatCount(quick.Case):
    async def test_the_next_name(self):
        import re
        import subprocess
        from pages import NODE, needs_node   # noqa: F401
        if not NODE:
            self.skipTest("Node isn't installed here")
        src = (Path(__file__).resolve().parents[1] / "src/puck_server/dash/static/app.js").read_text()
        fn = re.search(r"const usedUp = .*?\n};", src, re.S)[0]
        names = {"prep 3": "prep 4", "prep 09": "prep 10", "7": "8", "A12": "A13", "T4 lysate": "", "phiX 1:10": "", "pH 7.5": "", "": "",
                 "plate 2/3": "", " well 99 ": "well 100"}
        got = json.loads(subprocess.run([NODE, "-e", f"{fn}\nconsole.log(JSON.stringify({json.dumps(list(names))}.map(usedUp)))"],
                                        capture_output=True, text=True, check=True).stdout)
        self.assertEqual(dict(zip(names, got)), names)


if __name__ == "__main__":
    unittest.main()
