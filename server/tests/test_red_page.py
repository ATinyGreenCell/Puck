"""The red button on the dashboard (dash/static/app.js, and its routes): the page's own script in Node against a real
dashboard, with machines behind it that are nowhere but here (fake_machines.py).

What these hold: it acts as the finger comes down, on every page, and once; it goes on trying while Puck can't be reached,
and says so; nothing goes on or ends by a touch, only by holding down, however often the page is drawn meanwhile; and what
was frozen elsewhere is shown too."""

import asyncio
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402,F401
from pages import Pages, needs_node  # noqa: E402
from test_dash import Dash  # noqa: E402
from test_freeze import Bench  # noqa: E402

from puck_server import machines, notebook, red_button  # noqa: E402
from puck_server.machines import halts  # noqa: E402

RED = """
  const stop = () => page.$('button.stop'), bar = () => page.$('.redbar');
  const says = (words) => page.until(() => bar() && !bar().hidden && bar().textContent.includes(words), 15000);
  const frozen = async () => { page.touch(stop()); page.letGo(stop()); await says('Frozen'); };
  const presses = () => page.net.sent.filter(([path]) => path.endsWith('/freeze'));
  const sent = (what) => page.net.sent.filter(([path]) => path.endsWith(what)).map(([, body]) => body);
  // This order gets lost, and nothing else: were a look lost before it, the button would be gone from under the finger.
  const lose = (what) => { page.net.before = (method, path) => { if (path.endsWith(what)) throw new TypeError('Failed to fetch'); }; };
"""


class Both(Bench, Dash):
    """The dashboard, and the machines."""

    async def asyncSetUp(self):
        await Dash.asyncSetUp(self)

    async def asyncTearDown(self):
        await Bench.asyncTearDown(self)
        await Dash.asyncTearDown(self)


class Routes(Both):
    async def test_frozen_looked_at_let_go_and_ended(self):
        robot, prusa, _ = await self.all_three()
        status, told = await self.post("/api/v1/machines/freeze", {"press": "p"})
        self.assertEqual((status, told["on"], told["by"], told["own"]), (200, True, "the dashboard", True))
        await self.until(lambda: set(self.how().values()) == {"paused"}, 20)
        self.assertTrue((await self.get("/api/v1/status"))[1]["frozen"])
        self.assertEqual(self.f.title(), "Freezing", "the Prusa says that it is paused, and still ends its move")
        await asyncio.sleep(9)
        status, told = await self.get(f"/api/v1/machines/freeze?seen={self.f.n}")
        self.assertEqual((status, told["title"]), (200, "Frozen"))
        status, _ = await self.post("/api/v1/machines/resume", {"ticket": told["ticket"], "machines": ["prusa"]})
        self.assertEqual(status, 200)
        await self.until(lambda: prusa.moving, 60)
        self.assertEqual((await self.post("/api/v1/machines/kill", {"ticket": told["ticket"]}))[0], 409, "that one is used up")
        told = (await self.get("/api/v1/machines/freeze"))[1]
        self.assertEqual((await self.post("/api/v1/machines/kill", {"ticket": told["ticket"], "machines": ["jacques"]}))[0], 200)
        await self.until(lambda: self.how()["jacques"] == "ended", 30)
        self.no_stop(prusa)
        self.assertTrue(robot.said("stop"))
        told = (await self.get("/api/v1/machines/freeze"))[1]
        self.assertEqual((await self.post("/api/v1/machines/release", {"ticket": told["ticket"]}))[1]["on"], False)

    async def test_without_its_token_the_header_or_a_ticket_nothing_happens(self):
        robot = await self.robot()
        for path in ("freeze", "resume", "kill", "release"):
            self.assertEqual((await self.client.post(f"/api/v1/machines/{path}", json={}, headers={"X-Puck": "1"})).status, 401)
            self.assertEqual((await self.client.post(f"/api/v1/machines/{path}", json={}, headers={"Authorization": f"Bearer {self.token}"})).status, 403)
        self.assertEqual((robot.said(), self.f.on), ([], False))
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"}, 20)
        for path in ("resume", "kill", "release"):
            for body in ({}, {"ticket": "x"}, {"ticket": None, "own": True}):
                self.assertEqual((await self.post(f"/api/v1/machines/{path}", body))[0], 409)
        self.assertEqual(robot.said(), ["pause"])

    async def test_a_stop_whose_body_makes_no_sense_is_one_all_the_same(self):
        robot = await self.robot()
        r = await self.client.post("/api/v1/machines/freeze", data=b"{", headers=self.agent(writes=True))
        self.assertEqual(r.status, 200)
        await self.until(lambda: robot.said() == ["pause"], 5)

    async def test_while_frozen_the_other_routes_do_nothing_there(self):
        await self.prusa(job="")
        self.f.freeze("the watch")
        self.assertEqual((await self.get("/api/v1/machines"))[1]["frozen"], True)
        self.assertTrue(machines.frozen("prusa"))


@needs_node
class OnThePage(Pages, Both):
    async def asyncSetUp(self):
        await Dash.asyncSetUp(self)
        for what, name, value in ((red_button, "TICKET_S", 600.0),   # (Puck's clock runs ahead while nothing happens: quick.py)
                                  (halts.OT2, "ENDS_ITS_MOVE_S", 0.5),   # (a page waits by the real clock)
                                  (halts.Prusa, "ENDS_ITS_MOVE_S", 0.5)):
            patch = mock.patch.object(what, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    async def asyncTearDown(self):
        await Both.asyncTearDown(self)

    async def test_looks_that_hang_do_not_keep_it_waiting(self):
        """A browser has six connections to one address at most, over plain http: with six looks that got no answer the stop waited for
        19 seconds behind them (a second review, 2027-01-01)."""
        await self.robot()
        seen = await self.page(RED + """
          await page.until(() => stop() && page.text().includes('Connected now')); await page.still();
          page.net.before = async (method, path) => { if (method === 'GET' && !path.includes('/freeze')) await new Promise(() => {}); };
          for (let i = 0; page.net.busy < 6 && i < 40; i++) await page.go(['#/bench', '#/todo', '#/notebook', '#/nightly', '#/readings', '#/overview'][i % 6]);
          const hung = page.net.busy, since = Date.now();
          page.touch(stop()); page.letGo(stop());
          await page.until(() => page.net.asked.some((a) => a.endsWith('/freeze') && a.startsWith('POST')));
          return [hung, Date.now() - since];
        """, at="#/overview")
        self.assertEqual(seen[0], 6, seen)
        self.assertLess(seen[1], 3000)
        await self.until(lambda: self.f.on, 20)

    async def test_a_look_that_it_let_go_of_is_no_silence(self):
        """The stop lets go of every look that is on its way, to have a line for itself. The overview took its own for silence: "Puck isn't answering: is
        the box on?" for eight seconds, for somebody who had just pressed Freeze (2027-01-01)."""
        await self.robot()
        seen = await self.page(RED + """
          await page.until(() => stop()); await page.still();
          const big = () => (page.$$('.big')[0] || { textContent: '' }).textContent;
          let held = 0, lost = 0;
          page.net.before = async (method, path) => {
            if (method === 'GET' && path.endsWith('/status') && !held++) await new Promise(() => {});   // (no answer to the first look,
            if (method === 'POST' && !lost++) await new Promise(() => {});   // nor to the first press: the second has every look make room)
          };
          await page.go('#/overview'); await page.until(() => held === 1);
          page.touch(stop()); page.letGo(stop());
          let silence = '';
          await page.until(() => { if (page.text().includes("isn't answering")) silence = page.text().slice(0, 120); return silence || big() === 'Your machines are frozen'; }, 15000);
          return [silence, held, big()];
        """, at="#/bench")
        self.assertEqual([seen[0], seen[2]], ["", "Your machines are frozen"], seen)
        self.assertGreater(seen[1], 1, "it was asked again")

    async def test_it_lets_go_of_no_more_looks_than_it_needs(self):
        """It needs one line of the six. The overview, opened a moment before, came up two seconds later for it: its look was asked from the start again."""
        await self.robot()
        seen = await self.page(RED + """
          await page.until(() => stop()); await page.still();
          let wait = true, held = 0;
          page.net.before = async (method, path) => { if (method === 'GET' && path.endsWith('/status')) { held++; while (wait) await new Promise((r) => setTimeout(r, 10)); } };
          await page.go('#/overview'); await page.until(() => held === 1);
          await frozen(); wait = false;
          await page.until(() => page.$$('.big')[0] && page.$$('.big')[0].textContent === 'Your machines are frozen', 15000);
          return held;
        """, at="#/bench")
        self.assertEqual(seen, 1, "one look, and it went on")

    async def test_what_is_opened_begins_below_it(self):
        """The bar stays at the top with the tabs, and the heading of a day that was picked went behind it (2027-01-01). Here it
        is as high as with three machines on a phone: more than half of the screen.
        """
        await self.robot()
        for day in (22, 24):
            notebook.add_entry("Poured forty LB plates.", datetime(2026, 12, day, 9, 30))
        seen = await self.page(RED + """
          const row = await page.until(() => page.$$('.days .row').find((r) => r.textContent.startsWith('2026-12-22')) && page.$('.entry') && page.$$('.days .row')[1]);
          await frozen(); page.lies((el) => el === bar() ? [116, 420] : undefined); row.click();
          await page.until(() => page.doc.brought.some((el) => el.textContent.startsWith('Tuesday, December 22')));
          return [page.doc.brought.slice(-1)[0].style.scrollMarginTop || '0px', bar().getBoundingClientRect().bottom];
        """, at="#/notebook")
        self.assertGreaterEqual(float(seen[0].removesuffix("px")), seen[1])

    async def test_one_touch_stops_them_and_holding_down_lets_them_go_on(self):
        robot, prusa, resin = await self.all_three()
        out = await self.page(RED + """
          await page.until(() => stop());
          page.touch(stop());                       // the finger is down, and hasn't gone up again
          const at_once = bar().textContent;
          await says('Frozen');
          page.letGo(stop());
          const rows = page.$$('.redbar .row').map((r) => r.textContent);
          page.touch(page.button('Resume all')); await page.sleep(150); page.letGo(page.button('Resume all'));   // a touch by accident
          await page.sleep(900);
          const early = [sent('/resume').length, page.toast()];
          await page.hold(page.button('Resume all'));
          await page.until(() => sent('/resume').length);
          await says('running again');
          return { at_once, rows, early, presses: presses().length, resumes: sent('/resume').length };
        """)
        self.assertIn("Freezing", out["at_once"])
        self.assertEqual(len(out["rows"]), 3)
        self.assertEqual(out["early"], [0, "Hold it down for a moment."])
        self.assertEqual((out["presses"], out["resumes"]), (1, 1))
        for sim in (robot, prusa, resin):
            self.assertEqual(sim.said(), ["pause", "go on"], type(sim).__name__)

    async def test_it_is_on_every_page(self):
        await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          const without = [];
          for (const place of page.$$('nav button').map((b) => b.getAttribute('data-place'))) {
            await page.go(`#/${place}`); await page.sleep(20);
            if (!stop() || !bar()) without.push(place);
          }
          await frozen();
          await page.go('#/todo'); await says('Frozen');
          return without;
        """)
        self.assertEqual(out, [])

    async def test_the_machines_page_doesn_t_say_that_puck_may_act_on_them_meanwhile(self):
        await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          await page.go('#/machines');
          const heads = (words) => page.until(() => page.$$('main h2').some((x) => x.textContent === words));
          await heads('Puck may act on them');
          await frozen(); await heads('Puck starts nothing on them');
          await page.hold(page.button('Resume')); await heads('Puck may act on them');
          await page.go('#/todo'); await frozen();
          await page.go('#/machines'); await heads('Puck starts nothing on them');
          return true;
        """)
        self.assertTrue(out)

    async def test_the_overview_says_within_a_second_whether_they_are_frozen(self):
        """(Its own look is every eight: "Your machines are frozen" stood in large letters over two that were running again,
        and "by the dashboard" beside a print that a voice had paused.)"""
        prusa = await self.prusa()
        await self.robot()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        out = await self.page(RED + """
          const big = () => page.$$('.big')[0].textContent, all = () => page.$$('.chips')[0].textContent;
          const calm = () => page.$$('.redbar')[0].className.includes('calm');
          await says('paused at 41%');
          const paused = [bar().textContent.includes('by a voice'), calm()];
          await frozen();
          const by = bar().textContent.includes('by the dashboard'), red = calm();
          let since = Date.now(); await page.until(() => big() === 'Your machines are frozen' && all().includes('machines frozen'));
          const froze = Date.now() - since;
          await page.hold(page.$$('.redbar button').filter((b) => b.textContent === 'Resume' && !b.hidden).pop()); await says('running again');
          since = Date.now(); await page.until(() => big() !== 'Your machines are frozen' && !all().includes('machines frozen'));
          return { paused, by, red, froze, over: Date.now() - since, after: [bar().textContent.includes('by '), calm()] };
        """)
        self.assertEqual((out["paused"], out["by"], out["red"], out["after"]), ([False, True], True, False, [False, True]))
        self.assertLess(max(out["froze"], out["over"]), 1500, out)
        self.assertEqual(prusa.said(), [])

    async def test_nor_does_it_say_that_they_are_frozen_while_one_may_be_moving(self):
        """("Your machines are frozen", in large letters, and a printer in the red bar above it that didn't answer.)"""
        await self.robot()
        prusa = await self.prusa()
        prusa.switch_off()
        out = await self.page(RED + """
          const big = () => page.$$('.big')[0].textContent, all = () => page.$$('.chips')[0].textContent, seen = [];
          await page.until(() => stop() && page.$$('.big').length && big() === 'Puck is well');   // (it has been told how Puck is)
          const note = (t) => { for (const x of [big(), all().includes('machines frozen') ? 'chip: frozen' : '']) if (x && !seen.includes(x)) seen.push(x); };
          page.touch(stop()); page.letGo(stop());
          await page.until(() => { note(); return bar() && bar().textContent.includes('Not all stopped'); });
          for (let i = 0; i < 10; i++) { note(); await page.sleep(50); }
          return { seen, last: big(), chip: all().includes('freeze is on') };
        """)
        self.assertEqual((out["last"], out["chip"]), ("Your machines: not all stopped", True), out)
        self.assertFalse([x for x in out["seen"] if "are frozen" in x or "chip" in x], out)
        self.assertIn("Freezing your machines", out["seen"])

    async def test_by_the_keyboard(self):
        robot = await self.robot()
        await self.page(RED + """
          await page.until(() => stop());
          stop().dispatchEvent(new page.Ev('click', { detail: 0 }));
          await says('Frozen');
          const b = await page.ready(page.button('Resume'));
          page.press(b, 'Enter'); await page.sleep(200); b.dispatchEvent(new page.Ev('keyup', { key: 'Enter' }));
          if (sent('/resume').length) throw new Error('a short press was enough');
          page.press(b, ' '); await page.sleep(900); b.dispatchEvent(new page.Ev('keyup', { key: ' ' }));
          await says('running again');
        """)
        self.assertEqual(robot.said(), ["pause", "go on"])

    async def test_while_puck_can_t_be_reached_it_says_so_and_tries_on(self):
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          page.net.down = true;
          page.touch(stop()); page.letGo(stop());
          await says("I can't reach Puck! Stop them by hand.");
          await page.sleep(1500);
          page.net.down = false;
          await says('Frozen');
          await page.sleep(1500);
          return presses().map(([, body]) => body.press);
        """)
        self.assertGreater(len(out), 2)
        self.assertEqual(len(set(out)), 1, "all of one press")
        self.assertEqual(robot.said(), ["pause"])

    async def test_an_answer_that_never_comes_costs_no_time(self):
        """The first request hangs. A second goes out beside it, and whichever gets there counts."""
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          let first = true;
          page.net.before = (method, path) => { if (method === 'POST' && first) { first = false; return new Promise(() => {}); } };
          const since = Date.now(); page.touch(stop()); page.letGo(stop());
          await page.until(() => bar().textContent.includes('pausing') || bar().textContent.includes('paused'), 5000);
          return Date.now() - since;
        """)
        self.assertLess(out, 1500)
        self.assertEqual(robot.said(), ["pause"])

    async def test_signed_out_it_says_that_it_wasn_t_sent(self):
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          page.net.out = true;
          page.touch(stop());
          return page.until(() => page.toast());
        """)
        self.assertIn("NOT sent", out)
        self.assertEqual(robot.said(), [])

    async def test_a_hold_outlives_the_page_drawing_itself_again(self):
        robot = await self.robot()
        await self.page(RED + """
          await page.until(() => stop()); await frozen();
          const b = await page.ready(page.button('Resume'));
          page.touch(b);
          for (let i = 0; i < 9; i++) { await page.sleep(80); await page.act('something'); }   // (each is news, and drawn)
          await page.sleep(300);
          if (page.button('Resume') && page.button('Resume') !== b) throw new Error('another button in its place');
          await says('running again');
        """, something=self.something)
        self.assertEqual(robot.said(), ["pause", "go on"])

    def something(self):
        self.f._change()
        return {}

    async def test_one_is_ended_and_the_others_go_on(self):
        robot, prusa, resin = await self.robot(home_s=2.0), await self.prusa(warm_s=1.0), await self.resin()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          await says('homes itself');
          const row = (name) => page.$$('.redbar .row').find((r) => r.textContent.startsWith(name));
          await page.hold(page.button('Kill', row('Jacques')));
          await says('stopped for good');
          await page.hold(page.button('Resume all'));
          await says('running again');
          return sent('/kill');
        """)
        self.assertEqual([o["machines"] for o in out], [["jacques"]])
        await self.until(lambda: prusa.moving and resin.moving, 60)
        self.no_stop(prusa, resin)
        self.assertTrue(robot.said("stop"))

    async def test_what_was_frozen_on_the_watch_is_shown_and_can_be_left(self):
        robot = await self.robot()
        self.f.freeze("the watch")
        out = await self.page(RED + """
          await says('Frozen');
          const shown = bar().textContent;
          await page.until(() => !page.button('Leave them as they are').hidden);
          page.button('Leave them as they are').click();
          await page.until(() => sent('/release').length);
          return shown;
        """)
        self.assertIn("by the watch", out)
        await self.until(lambda: not self.f.on, 5)
        self.assertEqual(robot.said(), ["pause"])

    async def test_held_down_once_more_it_is_not_for_whatever_is_left(self):
        """A print that was paused on purpose before they were frozen: Resume is for Jacques, and says so. Then the button
        under the finger is that print's; and whoever isn't sure that it worked holds it down again."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          const all = () => page.$$('.redbar button').filter((b) => b.textContent.startsWith('Resume') && !b.hidden).pop();
          const b = all(), words = [b.textContent];
          await page.hold(b); await page.until(() => sent('/resume').length);
          const faint = bar().className.includes('rests');
          await page.hold(b, 800);
          const again = sent('/resume').length;
          await says('running again'); await page.until(() => !bar().className.includes('rests'));
          words.push(all().textContent);
          await page.hold(all()); await page.until(() => sent('/resume').length === 2);
          return { words, faint, again };
        """)
        self.assertEqual(out, {"words": ["Resume Jacques", "Resume the Prusa"], "faint": True, "again": 1})
        await self.until(lambda: prusa.moving, 90, "and once it says so, it is")
        self.assertEqual(robot.said(), ["pause", "go on"])

    async def test_the_button_is_for_whom_it_names_and_nobody_else(self):
        """"Resume Jacques", with the Prusa out of reach: it was sent for everything, and Puck stopped telling the Prusa to
        pause. Back on the network, that one printed on."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        out = await self.page(RED + """
          await page.until(() => stop());
          page.touch(stop()); page.letGo(stop());
          const b = await page.until(() => page.button('Resume Jacques'), 15000);
          await says('no answer: stop it by hand');
          await page.hold(b);
          await page.until(() => sent('/resume').length); await says('running again');
          await page.act('back'); await says('paused at');
          return sent('/resume');
        """, back=lambda: prusa.switch_on() or {})
        self.assertEqual([o["machines"] for o in out], [["jacques"]])
        self.assertEqual((robot.said(), prusa.said()), (["pause", "go on"], ["pause"]))
        await self.until(lambda: not prusa.moving and self.f.holds("prusa"), 10)

    async def test_kill_goes_out_for_those_it_names_too(self):
        robot, prusa, _ = await self.robot(), await self.prusa(), await self.resin(job="")
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          await page.hold(await page.until(() => page.button('Kill all'), 5000));
          await page.until(() => sent('/kill').length);
          return sent('/kill');
        """)
        self.assertEqual([sorted(o["machines"]) for o in out], [["jacques", "prusa"]])
        await self.until(lambda: robot.said("stop") and prusa.said("stop"), 10)

    async def test_one_that_has_only_just_come_up_takes_nothing_yet(self):
        """A finger on its way to Done, and Resume is there."""
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop());
          page.touch(stop()); page.letGo(stop());
          const b = await page.until(() => page.button('Resume Jacques'), 15000);
          page.touch(b); await page.sleep(1000); page.letGo(b);
          const early = sent('/resume').length;
          await page.hold(b); await page.until(() => sent('/resume').length);
          return early;
        """)
        self.assertEqual(out, 0)
        await self.until(lambda: robot.said() == ["pause", "go on"], 10)

    async def test_nothing_can_be_let_go_on_while_puck_isn_t_answering(self):
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          const there = () => page.$$('.redbar button').filter((b) => /^(Resume|Kill)/.test(b.textContent) && !b.hidden).length;
          const before = there();
          page.net.down = true; await says("Puck isn't answering");
          const silent = there();
          page.net.down = false; await page.until(() => there() === before);
          return { before, silent };
        """)
        self.assertEqual((out["before"], out["silent"]), (4, 0))
        self.assertEqual(robot.said(), ["pause"])

    async def test_a_button_that_goes_away_under_the_finger_does_nothing(self):
        """Let go on from the watch, while the dashboard's Kill is being held down: that was for one that stood."""
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          const b = await page.ready(page.button('Kill'));
          page.touch(b); await page.sleep(100); await page.act('elsewhere'); await page.until(() => b.hidden, 500);
          await page.sleep(900); page.letGo(b);
          return sent('/kill').length;
        """, elsewhere=lambda: self.f.resume("the watch") and {} or {})
        self.assertEqual(out, 0)
        await self.until(lambda: robot.said() == ["pause", "go on"], 10)

    async def test_somebody_freezes_something_while_resume_is_being_held_down(self):
        """They hold down what they saw. The hand that is in the robot since then isn't on that."""
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          page.touch(await page.ready(page.button('Resume'))); await page.sleep(200);
          await page.act('something'); await page.sleep(300);      // (the page has seen it, and has a new ticket)
          await page.sleep(400);
          return page.until(() => page.toast());
        """, something=lambda: self.f.freeze("the watch") and {} or {})
        self.assertIn("nothing was done", out)
        self.assertEqual(robot.said(), ["pause"])

    async def test_it_is_for_whom_it_was_for_as_the_finger_came_down(self):
        """The print is over while "Resume all" is being held down, and that says "Resume Jacques" by then."""
        robot, prusa = await self.robot(), await self.prusa()

        def over():   # (what a look finds a second later)
            prusa.goes("stopped")
            it = self.f.items["prusa"]
            it.ours, it.asked = False, ""
            self.f._show(it, "over")
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          const b = await page.ready(page.button('Resume all'));
          page.touch(b); await page.sleep(150); await page.act('over'); await page.until(() => b.textContent === 'Resume Jacques', 450);
          await page.until(() => sent('/resume').length);
          return sent('/resume');
        """, over=lambda: over() or {})
        self.assertEqual([sorted(o["machines"]) for o in out], [["jacques", "prusa"]])
        await self.until(lambda: robot.said() == ["pause", "go on"], 10)
        self.assertEqual(prusa.said(), ["pause"])

    async def test_no_answer_to_a_kill_warns_of_an_arm_that_goes_home_and_of_no_other(self):
        await self.robot(), await self.prusa()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen(); await says('homes itself');
          const row = (name) => page.$$('.redbar .row').find((r) => r.textContent.startsWith(name));
          const words = [];
          lose('/kill');
          for (const name of ['the Prusa', 'Jacques']) {
            page.touch(await page.ready(page.button('Kill', row(name))));
            words.push(await page.until(() => /No answer/.test(page.toast()) && page.toast() !== words[0] && page.toast(), 6000));
            await page.until(() => !bar().className.includes('rests'), 9000);
          }
          return words;
        """)
        self.assertIn("Look at the machines.", out[0])
        self.assertNotIn("hands", out[0])
        self.assertIn("It may move by itself: keep your hands out!", out[1])

    async def test_no_answer_to_a_resume_says_to_keep_clear(self):
        robot = await self.robot()
        out = await self.page(RED + """
          await page.until(() => stop()); await frozen();
          lose('/resume'); page.touch(await page.ready(page.button('Resume')));
          return page.until(() => page.toast());
        """)
        self.assertIn("Keep clear of them", out)
        self.assertEqual(robot.said(), ["pause"])

    async def test_nothing_can_be_stopped_here(self):
        out = await self.page(RED + """
          await page.until(() => stop()); page.touch(stop());
          return page.until(() => page.toast());
        """)
        self.assertIn("None of your machines can be stopped from here", out)


if __name__ == "__main__":
    unittest.main()
