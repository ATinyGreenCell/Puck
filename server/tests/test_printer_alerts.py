"""Printer alerts (machines/alerts.py): a print that stops for you, or ends, said on your watch at once.

What these hold:
- what changed since the last look makes an alert, said as a person would want it: the printer needs you (a print
  waiting at the printer's screen while Puck said nothing), an error, paused or stopped by itself,
  finished, can't be reached while printing; never Puck's own pause, never on the first look, and an alert nobody
  heard yet is dropped when the print carries on;
- your own paired watch's background check is given each alert once, with when to ask again (20 s while a print is
  on, 5 minutes otherwise, never with alerts off); a conversation's own check never uses them up;
- a conversation open on your own watch is interrupted with it; one the watch opens for an alert says it first;
- each printer says its state in the words the alerts go by.
"""

import asyncio
import json
import os
import socket
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from test_away import HOST, OTHER_KEY, away_ctx  # noqa: E402
from test_updates import ReleaseDir  # noqa: E402
from test_machines import Folder, Server  # noqa: E402

from puck_server import machines  # noqa: E402
from puck_server.machines import Machine, Reading, alerts, instruments, prints  # noqa: E402

PRUSA = Machine(id="prusa", called="the Prusa", kind="prusalink", address="192.0.2.9")


def at(state, percent=None, job="the P4 case", ok=True):
    return Reading([f"the Prusa is {state}"], ok=ok, state=state, job=job if state != "idle" else "", percent=percent)


class Rules(unittest.TestCase):
    def setUp(self):
        self.w = alerts.Watcher()

    def look(self, reading):
        return [(a.kind, a.text) for a in self.w.look({"prusa": (PRUSA, reading)})]

    def test_the_pause_nobody_heard_about(self):
        self.assertEqual(self.look(at("printing", 70)), [])   # (the first look: what came before isn't known)
        self.assertEqual(self.look(at("printing", 72)), [])
        self.assertEqual(self.look(at("attention", 73)),
                         [("attention", "The Prusa needs you: it stopped the P4 case at 73 percent and is waiting at "
                                        "its screen.")])
        self.assertEqual(self.look(at("attention", 73)), [], "said once")

    def test_each_way_a_print_ends(self):
        for state, said in (("error", "The Prusa has an error: the P4 case stopped at 50 percent."),
                            ("paused", "The Prusa paused the P4 case at 50 percent."),
                            ("stopped", "The Prusa's print, the P4 case, was stopped at 50 percent."),
                            ("finished", "The Prusa finished the P4 case."),
                            ("idle", "The Prusa isn't printing the P4 case any more.")):
            with self.subTest(state=state):
                self.w = alerts.Watcher()
                self.look(at("printing", 50))
                self.assertEqual([t for _, t in self.look(at(state, 100 if state == "finished" else 50))], [said])

    def test_not_puck_s_own_pause(self):
        self.look(at("printing", 40))
        self.w.expect("prusa", "paused")
        self.assertEqual(self.look(at("paused", 41)), [])
        self.assertEqual(self.look(at("attention", 41)), [], "paused is no print of ours being stopped any more... ")

    def test_once_puck_s_own_pause_is_resumed_the_next_stop_is_news(self):
        """The review, 2026-12-21: Puck's own pause was "not news" for two minutes whatever came after it -- resumed at
        the printer, and out of filament a minute later, it said nothing."""
        self.look(at("printing", 40))
        self.w.expect("prusa", "paused")
        self.assertEqual(self.look(at("printing", 40)), [], "(not paused yet)")
        self.assertEqual(self.look(at("paused", 41)), [])
        self.assertEqual(self.look(at("printing", 41)), [])   # (resumed at the printer)
        self.assertEqual([k for k, _ in self.look(at("attention", 42))], ["attention"])

    def test_lost_after_two_looks_and_only_while_printing(self):
        self.look(at("printing", 60))
        self.assertEqual(self.look(None), [])
        self.assertEqual(self.look(None), [("lost", "I can't reach the Prusa any more, and it was printing the "
                                                    "P4 case.")])
        self.assertEqual(self.look(None), [], "once")
        w = alerts.Watcher()
        w.look({"prusa": (PRUSA, at("idle"))})
        self.assertEqual(w.look({"prusa": (PRUSA, None)}) + w.look({"prusa": (PRUSA, None)}), [])

    def test_reached_again_drops_the_can_t_reach_nobody_heard_yet(self):
        """The review, 2026-12-21: a printer back on the network kept its "I can't reach the Prusa any more" waiting for
        the watch's next check, which buzzed with it over a print going on as before."""
        self.look(at("printing", 60))
        self.look(None)
        self.assertEqual([k for k, _ in self.look(None)], ["lost"])
        self.assertEqual(self.look(at("printing", 61)), [])
        self.assertEqual(self.w.pending("watch"), [])
        self.look(None)
        self.look(None)
        self.assertEqual(len(self.w.give("watch")), 1, "lost again: said")
        self.look(at("printing", 62))
        self.assertEqual(len(self.w.alerts), 1, "one that was heard is kept: given once, by id")
        self.look(None)
        self.look(None)
        self.assertEqual([k for k, _ in self.look(at("attention", 63))], ["attention"],
                         "back, and needing you: that is news")
        self.assertEqual([a.kind for a in self.w.pending("watch")], ["attention"])

    def test_one_that_can_t_be_reached_doesn_t_keep_the_watch_asking_every_20_s(self):
        """The review, 2026-12-21: a Prusa switched off at the wall once its print was done stayed "printing" to the
        watcher, and the watch was told to ask every 20 s, all night."""
        self.look(at("printing", 99))
        self.look(None)
        self.assertEqual(self.w.every(), 20, "one look missed: still as often")
        self.look(None)
        self.assertEqual(self.w.every(), 300, "lost (and said so): as when nothing prints")
        self.assertEqual(self.look(at("finished", 100)), [("done", "The Prusa finished the P4 case.")])

    def test_a_printer_no_longer_enrolled_doesn_t_keep_the_watch_asking_every_20_s(self):
        """The second review, 2026-12-21: a printer taken out of machines.json (or enrolled again under another name)
        while it printed stayed "printing" in what was seen: the watch asked every 20 s, and Puck looked every 20 s,
        for as long as Puck ran. Enrolled again, its first look was compared with that."""
        elegoo = Machine(id="elegoo", called="the Elegoo", kind="elegoo", address="192.0.2.10")
        with mock.patch.dict("os.environ", {"PUCK_PRINTER_ALERTS": "1"}):
            self.w.look({"prusa": (PRUSA, at("printing", 40)), "elegoo": (elegoo, at("idle"))})
            self.assertEqual(self.w.every("watch"), 20)
            self.w.look({"elegoo": (elegoo, at("idle"))})   # (the Prusa taken out)
            self.assertEqual((self.w.every("watch"), self.w.busy), (300, False))
            self.assertEqual(self.look(at("idle")), [], "enrolled again: a first look")

    def test_carrying_on_drops_what_nobody_heard_yet(self):
        self.look(at("printing", 73))
        self.look(at("attention", 73))
        self.assertEqual(len(self.w.pending("watch")), 1)
        self.look(at("printing", 74))
        self.assertEqual(self.w.pending("watch"), [])

    def test_no_longer_true_for_a_device_that_hasn_t_had_it_whoever_else_heard_it(self):
        """The decision, 2026-12-21: the puck heard "the Prusa needs you", the print carried on -- and the watch was still
        given it at its next check, buzzing with news no longer true. "I can't reach it" the same, once it answers."""
        self.look(at("printing", 73))
        self.look(at("attention", 73))
        heard, = self.w.give("puck")
        self.look(at("printing", 74))   # (carried on)
        self.assertEqual(self.w.give("watch"), [])
        self.assertEqual(self.w.by_ids("puck", [heard.id]), [heard], "the one that had it can still ask to hear it")
        self.look(None)
        self.assertEqual([k for k, _ in self.look(None)], ["lost"])
        self.w.give("puck")
        self.look(at("printing", 75))   # (it answers again)
        self.assertEqual(self.w.give("watch"), [])

    def test_a_print_puck_started_fails_before_any_look_saw_it_printing(self):
        self.look(at("idle"))
        self.w.started("prusa", "the lid")
        self.assertEqual(self.w.every(), 20, "the watch is told to ask often at once")
        self.assertEqual(self.look(at("attention", 1, job="the lid")),
                         [("attention", "The Prusa needs you: it stopped the lid at 1 percent and is waiting at its "
                                        "screen.")])

    def test_no_print_of_ours_no_alert(self):
        self.look(at("idle"))
        self.assertEqual(self.look(at("attention")), [])   # (someone at its screen: loading filament)
        self.assertEqual(self.look(at("busy")), [])

    def test_heard_minutes_late_it_says_how_long_ago(self):
        """The decision, 2026-12-21: an alert heard more than 2 minutes after it was made (a watch off the wrist, a
        conversation opened later) says how long ago; asked for by id after KEEP_S, it isn't said at all."""
        late = 6 * 60 + 10
        for state, said in (("attention", "Six minutes ago, the Prusa needed you: it stopped the P4 case at 50 percent "
                                          "and was waiting at its screen."),
                            ("error", "Six minutes ago, the Prusa had an error: the P4 case stopped at 50 percent."),
                            ("paused", "Six minutes ago, the Prusa paused the P4 case at 50 percent."),
                            ("stopped", "Six minutes ago, the Prusa's print, the P4 case, was stopped at 50 percent."),
                            ("finished", "Six minutes ago, the Prusa finished the P4 case."),
                            ("idle", "Six minutes ago, the Prusa stopped printing the P4 case."),
                            (None, "Six minutes ago, I couldn't reach the Prusa any more, and it was printing the P4 "
                                   "case.")):
            with self.subTest(state=state):
                self.w = alerts.Watcher()
                self.look(at("printing", 50))
                if state is None:
                    self.look(None)
                a, = self.w.look({"prusa": (PRUSA, at(state, 100 if state == "finished" else 50) if state else None)})
                self.assertEqual(a.said(a.at + 90), a.text, "as news, for two minutes")
                self.assertEqual(a.said(a.at + late), said)
        test = self.w.add("test", "test", "This is a test.")
        self.assertEqual(test.said(test.at + late), "Six minutes ago: This is a test.")
        self.w = alerts.Watcher()
        self.look(at("printing", 10, job="case{v2}"))   # (a name from the printer: never taken for a format)
        a, = self.w.look({"prusa": (PRUSA, at("paused", 11, job="case{v2}"))})
        self.assertEqual(a.said(a.at + late), "Six minutes ago, the Prusa paused case{v2} at 11 percent.")
        self.w.give("watch")
        self.assertEqual(self.w.by_ids("watch", [a.id]), [a])
        a.at -= alerts.KEEP_S + 1
        self.assertEqual(self.w.by_ids("watch", [a.id]), [], "an hour-old notification opened: not said")

    def test_given_once_by_id_and_for_a_while(self):
        self.look(at("printing", 10))
        self.look(at("paused", 11))
        first = self.w.give("watch")
        self.assertEqual(len(first), 1)
        self.assertEqual(self.w.give("watch"), [])
        self.assertEqual(len(self.w.give("other watch")), 1, "each device its own")
        self.assertEqual(self.w.by_ids("watch", [first[0].id]), first)
        self.assertEqual(self.w.by_ids("stranger", [first[0].id]), [], "only one given to it")
        self.assertEqual(self.w.by_ids("watch", "1"), [])
        first[0].at -= alerts.KEEP_S + 1
        self.assertEqual(self.w.pending("a third"), [])

    def test_when_to_ask_again(self):
        self.look(at("idle"))
        self.assertEqual(self.w.every(), 300)
        self.look(at("printing", 5))
        self.assertEqual(self.w.every(), 20)
        # (the decision, 2026-12-21: waiting at its screen, and said, is a minute -- not 20 s for as long as it waits)
        self.look(at("attention", 6))
        self.assertEqual(self.w.every("watch"), 20, "one still to give it: soon")
        self.w.give("watch")
        self.assertEqual((self.w.every("watch"), self.w.every()), (60, 60))
        self.look(at("printing", 7))
        self.assertEqual(self.w.every("watch"), 20)
        with mock.patch.dict("os.environ", {"PUCK_PRINTER_ALERTS": "0"}):
            self.assertEqual(self.w.every(), 0)


class Ids(unittest.TestCase):
    def test_an_alert_made_after_a_restart_never_takes_an_earlier_one_s_id(self):
        before = alerts.Watcher()
        made = [before.add("prusa", "done", "one").id for _ in range(3)]
        with mock.patch.object(alerts.time, "time", return_value=time.time() + 5):
            after = alerts.Watcher()   # (Puck restarted: a deploy)
        self.assertGreater(after.add("prusa", "done", "two").id, max(made))
        self.assertLess(after._next, 2 ** 31, "an Int on the watch")


class FromThePrinters(Folder, unittest.IsolatedAsyncioTestCase):
    async def test_the_prusa_s_states_and_its_print_by_the_name_it_had_in_the_queue(self):
        st = {"state": "ATTENTION"}

        def handle(h):
            if not h.headers.get("Authorization", "").startswith("Digest "):
                return 401, None, {"WWW-Authenticate": 'Digest realm="Printer API", nonce="n"'}
            if h.path == "/api/v1/status":
                return 200, {"printer": {"state": st["state"]}, "job": {"id": 42, "progress": 73.0}}, {}
            if h.path == "/api/v1/job":
                return 200, {"id": 42, "file": {"display_name": "case_base.bgcode"}}, {}
            return 404, None, {}
        server = Server(handle)
        self.addCleanup(server.close)
        m = self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{server.port}")
        r = await instruments.PRUSA.status(m, {"password": "pw"})
        self.assertEqual((r.state, r.job, r.percent), ("attention", "case_base", 73))
        st["state"] = "READY"
        self.assertEqual((await instruments.PRUSA.status(m, {"password": "pw"})).state, "idle")
        done = prints.folder() / "started"
        done.mkdir(parents=True)
        (done / "20260101-120000-case_base.json").write_text(json.dumps({"called": "the P4 case"}))
        self.assertEqual(alerts.spoken("case_base"), "the P4 case")
        self.assertEqual(alerts.spoken("someone[else]_s_part"), "someone[else] s part")
        # (only its own name: a print called "lid" isn't the one called "case_base-lid" -- the review)
        (done / "20260101-120001-case_base-lid.json").write_text(json.dumps({"called": "the case's lid"}))
        self.assertEqual(alerts.spoken("lid"), "lid")
        self.assertEqual(alerts.spoken("case_base-lid"), "the case's lid")

    async def test_a_printer_switched_off_is_no_warning_a_minute(self):
        """The review, 2026-12-21: each look at a printer that was off wrote a warning in Puck's log -- every minute,
        all night. Asked by someone, it still is one."""
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()   # (nothing listens there)
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{port}", aliases=())
        with mock.patch.object(alerts, "WATCHER", alerts.Watcher()), \
                self.assertNoLogs("puck_server.machines", "INFO"):
            for _ in range(3):
                self.assertEqual(await alerts.look_once(), [])
        with self.assertLogs("puck_server.machines", "WARNING"):
            await machines.status(machines.read()[0])

    async def test_what_ended_while_nothing_was_watched_is_not_news_when_watching_starts_again(self):
        """The review, 2026-12-21: alerts turned off during a print, and on again once it had ended (or Puck back on its
        home network): the first look compared with the one from before, and buzzed "the Prusa isn't printing the P4
        case any more" -- hours late, about a print long taken off the bed. Like Puck's first look, it knows nothing
        of what came in between."""
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address="192.0.2.9", aliases=())
        state = {"now": "printing"}

        class Printer:
            async def status(self, m, secret):
                return at(state["now"], 40)
        w = alerts.Watcher()
        with mock.patch.object(machines, "_adapter", lambda kind: Printer()), mock.patch.object(alerts, "WATCHER", w), \
                mock.patch.multiple(alerts, WATCH_BUSY_S=0.01, SERVER_IDLE_S=0.01), \
                mock.patch("puck_server.homenet.always", return_value=True), \
                mock.patch.dict("os.environ", {"PUCK_PRINTER_ALERTS": "1"}):
            watching = asyncio.ensure_future(alerts.watch_forever(None))
            try:
                await asyncio.sleep(0.1)
                self.assertEqual(w.seen["prusa"].state, "printing")
                os.environ["PUCK_PRINTER_ALERTS"] = "0"
                await asyncio.sleep(0.1)
                state["now"] = "idle"   # (it ended, and was taken off the bed, while nothing was watched)
                await asyncio.sleep(0.1)
                os.environ["PUCK_PRINTER_ALERTS"] = "1"
                await asyncio.sleep(0.1)
                self.assertEqual(w.seen["prusa"].state, "idle")
                self.assertEqual(list(w.alerts), [])
                state["now"] = "printing"
                await asyncio.sleep(0.1)
                state["now"] = "attention"
                await asyncio.sleep(0.1)
                self.assertEqual([a.kind for a in w.alerts], ["attention"], "watched as before from then on")
            finally:
                watching.cancel()

    async def test_puck_s_own_pause_is_expected(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", scopes=("read", "act"), aliases=())

        class Pauses:
            ACTS = {"pause"}

            async def status(self, m, secret):
                return Reading(["printing"], busy=True, printing=True)

            async def act(self, m, secret, action):
                return Reading(["Paused."])
        with mock.patch.object(machines, "_adapter", lambda kind: Pauses()), mock.patch.object(machines, "ACT_GRACE_S", 0), \
                mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
            said = [x async for x in machines.speak(machines.commands.parse("Pause the Prusa."))]
            self.assertIn("Paused.", said)
            self.assertTrue(alerts.WATCHER._was_expected("prusa", "paused"))


class ToTheWatch(unittest.IsolatedAsyncioTestCase):
    """Through the away listener (Funnel), as the watch's background check comes in."""
    WATCH = "02:00:00:00:01:01"
    BODY = {"application": {"version": "1.7.0", "name": "puck-watch"}, "board": {"type": "puck-watch", "name": "puck-watch"}}

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        from puck_server import app as app_mod
        self.release = ReleaseDir()
        self.addCleanup(self.release.close)
        self.ctx = away_ctx(self.release.root / "away")
        self.away = self.ctx.away
        self.client = TestClient(TestServer(app_mod.build_away_app(self.ctx)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        p = mock.patch.object(alerts, "WATCHER", alerts.Watcher())
        p.start()
        self.addCleanup(p.stop)
        self.headers = {"Device-Id": self.WATCH, "X-Puck-Key": OTHER_KEY, "Host": HOST}
        refusal = await (await self.client.post("/xiaozhi/ota/", json=self.BODY, headers=self.headers)).json()
        self.away.approve(refusal["pair_code"])

    async def check(self, **more):
        resp = await self.client.post("/xiaozhi/ota/", json={**self.BODY, **more}, headers=self.headers)
        return await resp.json()

    async def test_its_background_check_is_given_each_alert_once(self):
        w = alerts.WATCHER
        w.look({"prusa": (PRUSA, at("printing", 72))})
        w.look({"prusa": (PRUSA, at("attention", 73))})
        reply = await self.check()
        self.assertNotIn("alerts", reply, "a conversation's own check: not used up")
        reply = await self.check(alerts=True)
        self.assertEqual([a["kind"] for a in reply["alerts"]], ["attention"])
        self.assertEqual(reply["alerts_every"], 60)   # (the print is still on, waiting at the screen: said)
        again = await self.check(alerts=True)
        self.assertEqual(again["alerts"], [])
        with mock.patch.dict("os.environ", {"PUCK_PRINTER_ALERTS": "0"}):
            off = await self.check(alerts=True)
        self.assertEqual((off["alerts"], off["alerts_every"]), ([], 0))

    async def test_no_more_at_once_than_the_watch_keeps(self):
        """The review, 2026-12-21: the watch keeps five alerts of one answer (Way.kt); the server marked every one it
        sent as had, so a sixth was never heard. The rest come at the next check, asked for soon."""
        for n in range(7):
            alerts.WATCHER.add("prusa", "paused", f"Alert {n}.")
        first = await self.check(alerts=True)
        self.assertEqual([a["text"] for a in first["alerts"]], [f"Alert {n}." for n in range(5)])
        self.assertEqual(first["alerts_every"], 20, "two more to get: soon")
        second = await self.check(alerts=True)
        self.assertEqual([a["text"] for a in second["alerts"]], ["Alert 5.", "Alert 6."])
        self.assertEqual(second["alerts_every"], 300)

    async def test_a_stranger_s_check_gets_none(self):
        alerts.WATCHER.add("prusa", "attention", "The Prusa needs you.")
        resp = await self.client.post("/xiaozhi/ota/", json={**self.BODY, "alerts": True},
                                      headers={**self.headers, "Device-Id": "02:00:00:00:01:09"})
        self.assertNotEqual(resp.status, 200)
        self.assertEqual(alerts.WATCHER.pending(self.WATCH)[0].text, "The Prusa needs you.")


class InTheConversation(Folder, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import numpy as np
        from test_session import FakeCtx, FakeWS
        from puck_server import session as session_mod
        from puck_server.session import Session
        self.np = np
        p = mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(alerts, "WATCHER", alerts.Watcher())
        p.start()
        self.addCleanup(p.stop)
        # (no lab entry cut off by another test's conversation: its "Shall we pick up...?" isn't what these listen for)
        from puck_server import dictation
        p = mock.patch.object(dictation, "STATE_FILE", Path(self.tmp.name) / "no-entry.json")
        p.start()
        self.addCleanup(p.stop)
        self.mine = Session(FakeWS(), FakeCtx(), "02:00:00:00:01:01", own_key=True)
        self.other = Session(FakeWS(), FakeCtx(), "02:00:00:00:00:0c", own_key=False)

    def said(self, s, since=0):
        return [o["text"] for _, kind, o in s.ws.sent[since:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def settle(self, s):
        for _ in range(200):
            await asyncio.sleep(0.01)
            if not s._background and (s.task is None or s.task.done()):
                break

    async def test_an_open_conversation_is_interrupted_with_it(self):
        s = self.mine
        s.ctx.live_sessions = {"02:00:00:00:01:01": s, "02:00:00:00:00:0c": self.other}
        alerts.WATCHER.look({"prusa": (PRUSA, at("printing", 72))})
        alerts.WATCHER.look({"prusa": (PRUSA, at("attention", 73))})
        await alerts.tell_open(s.ctx)
        await self.settle(s)
        self.assertEqual(" ".join(self.said(s)), "The Prusa needs you: it stopped the P4 case at 73 percent and is "
                                                 "waiting at its screen.")   # (spoken in two, at the colon)
        self.assertEqual(self.said(self.other), [], "not a conversation that isn't yours")
        await alerts.tell_open(s.ctx)
        await self.settle(s)
        self.assertEqual(len(self.said(s)), 2, "said once (in its two pieces)")

    async def test_a_tap_stops_it_and_a_later_one_takes_its_place(self):
        """The review, 2026-12-21: said beside the conversation, a tap only sent "tts stop" and the alert went on being
        said after it; and a second alert was said over the first."""
        s = self.mine
        await s.alert(["One.", "Two.", "Three.", "Four.", "Five.", "Six."])
        await asyncio.sleep(0.05)
        await s.handle_text(json.dumps({"type": "abort", "reason": "tap"}))
        tapped = len(self.said(s))
        await self.settle(s)
        self.assertEqual(self.said(s), ["One."][:tapped], "nothing more after the tap")
        since = len(s.ws.sent)
        await s.alert(["Uno.", "Dos.", "Tres.", "Cuatro.", "Cinco.", "Seis."])
        await asyncio.sleep(0.05)
        await s.alert(["The Prusa finished the P4 case."])
        await self.settle(s)
        said = self.said(s, since)
        self.assertEqual(said[-1], "The Prusa finished the P4 case.")
        self.assertIn(said[:-1], ([], ["Uno."]), "the first one cut off where the second came")

    async def test_said_or_handed_back_never_marked_as_heard_and_unsaid(self):
        """The decision, 2026-12-21: a turn that began while the last one was stopped for an alert was stopped too -- but
        a third, begun as the second was stopped, kept the conversation busy, and the alert, marked as given to the
        watch, was never said. Turns that keep beginning: it is handed back, and said at the next look."""
        s, watch = self.mine, "02:00:00:00:01:01"
        s.ctx.live_sessions = {watch: s}
        stop = s.cancel

        async def turn():   # (a turn under way, as handle_audio starts one)
            await asyncio.sleep(30)
        for begun, said in ((2, True), (99, False)):
            with self.subTest(turns_begun=begun), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                left = [begun]

                async def stop_and_one_begins():   # (each turn stopped, another begins meanwhile)
                    await stop()
                    if left[0] > 0:
                        left[0] -= 1
                        s.start(turn())
                s.cancel = stop_and_one_begins
                s.start(turn())
                alerts.WATCHER.look({"prusa": (PRUSA, at("printing", 72))})
                alerts.WATCHER.look({"prusa": (PRUSA, at("attention", 73))})
                since = len(s.ws.sent)
                await alerts.tell_open(s.ctx)
                del s.cancel
                if not said:
                    self.assertEqual([a.kind for a in alerts.WATCHER.pending(watch)], ["attention"], "handed back")
                    await s.cancel()   # (the turns over)
                    await alerts.tell_open(s.ctx)   # (the next look's)
                await self.settle(s)
                self.assertIn("The Prusa needs you", " ".join(self.said(s, since)))
                self.assertEqual(alerts.WATCHER.pending(watch), [])

    async def turn(self, s, text: str) -> list[str]:
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(self.np.zeros(16000, self.np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return self.said(s, before)

    async def test_what_was_asked_before_it_is_not_what_is_answered_after_it(self):
        """The decision, 2026-12-21: "What should I add?", then an alert, then "is it out of filament?" -- went on the
        to-do list. An alert is over what was asked before it, as a tap is (_todo_ask, _timer_ask, _go_on_offer)."""
        from puck_server import todo
        s = self.mine
        self.assertEqual(await self.turn(s, "Add something to my to-do list."), ["What should I add?"])
        await s.alert(["The Prusa needs you."])
        await self.settle(s)
        await self.turn(s, "Is it out of filament?")
        self.assertNotIn("out of filament", " ".join(todo.open_items()).lower())
        s._timer_ask, s._go_on_offer = ("", time.monotonic()), time.monotonic()   # ("For how long?", "Shall we...?")
        await s.alert(["The Prusa finished the P4 case."])
        await self.settle(s)
        self.assertEqual((s._todo_ask, s._timer_ask, s._go_on_offer), (None, None, None))

    async def test_one_the_watch_found_while_talking_is_said_there(self):
        a = alerts.WATCHER.add("prusa", "done", "The Prusa finished the P4 case.")
        alerts.WATCHER.give("02:00:00:00:01:01")
        await self.mine.handle_text(json.dumps({"type": "alert", "ids": [a.id]}))
        await self.settle(self.mine)
        self.assertEqual(self.said(self.mine), ["The Prusa finished the P4 case."])
        await self.other.handle_text(json.dumps({"type": "alert", "ids": [a.id]}))
        await self.settle(self.other)
        self.assertEqual(self.said(self.other), [])

    async def test_one_opened_minutes_late_says_how_long_ago(self):
        self.look_printing_then("paused")
        a = alerts.WATCHER.alerts[-1]
        a.at -= 6 * 60
        alerts.WATCHER.give("02:00:00:00:01:01")
        await self.mine.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto", "alert": [a.id]}))
        await self.settle(self.mine)
        self.assertEqual(" ".join(self.said(self.mine)), "Six minutes ago, the Prusa paused the P4 case at 41 percent.")

    def look_printing_then(self, state):
        alerts.WATCHER.look({"prusa": (PRUSA, at("printing", 40))})
        alerts.WATCHER.look({"prusa": (PRUSA, at(state, 41))})

    async def test_over_the_lock_screen_only_the_printers(self):
        """A printer alert's conversation over the watch's lock screen: whoever holds the watch may ask about the
        printers and pause one, and nothing else (the watch's second review, 2026-12-21)."""
        from puck_server import session as session_mod
        s = self.mine
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: "")
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto", "locked": True}))
        self.assertTrue(s._locked)
        out = []
        for said in ("Note that the plates are in the incubator.", "What's the melting point of agarose?",
                     "Say that again."):
            s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, said=said: said)
            before = len(s.ws.sent)
            s.start(s.reply_to_audio(self.np.zeros(16000, self.np.float32), endpoint_s=0.55))
            await asyncio.wait_for(s.task, 20)
            out.append(self.said(s, before))
        self.assertEqual(out, [[session_mod.LOCKED_SAY]] * 3)
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertFalse(s._locked, "unlocked: the next listen start says so")

    async def test_a_conversation_opened_for_it_says_it_first(self):
        a = alerts.WATCHER.add("prusa", "paused", "The Prusa paused the P4 case at 41 percent.")
        alerts.WATCHER.give("02:00:00:00:01:01")
        await self.mine.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto", "alert": [a.id]}))
        await self.settle(self.mine)
        self.assertEqual(self.said(self.mine), ["The Prusa paused the P4 case at 41 percent."])
        await self.other.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto", "alert": [a.id]}))
        await self.settle(self.other)
        self.assertEqual(self.said(self.other), [], "only your own watch, and only what it was given")


if __name__ == "__main__":
    unittest.main()
