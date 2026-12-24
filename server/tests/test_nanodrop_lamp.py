"""The NanoDrop's lamp, and that Puck can always say whether it is lit (machines/nanodrop.py).

A NanoDrop's xenon lamp is next to impossible to replace, so: it is lit only for the flash a scan needs; a stick
reports how it found it, whoever is connected; Puck keeps a running count of how long it has been lit and how many
times it was found lit with nobody having asked; "how's the NanoDrop" says so; and one that is lit and won't go out is
an alert, spoken and on the watch, that goes away by itself when it is out again.
"""

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fake_nanodrop import FakeND

from puck_server import machines, notebook
from puck_server.machines import Machine, alerts, nanodrop, sticks


class Lamp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-lamp-")
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for p in (mock.patch.dict("os.environ", {"PUCK_MACHINES": str(root / "machines.json")}),
                  mock.patch.object(notebook, "NOTEBOOK_DIR", root / "notebook")):
            p.start()
            self.addCleanup(p.stop)
        self.m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench",
                         scopes=("read", "act"), extra={"usb": "2457:1002"})
        machines.save(self.m)
        alerts.WATCHER.alerts.clear()
        self.addCleanup(alerts.WATCHER.alerts.clear)

    def record(self) -> dict:
        return nanodrop.lamp_record(self.m)

    async def said(self, lit=0, stuck=False, on_s=0.0, times=0, found=0, boot="aa11bb22", at=None):
        await nanodrop.lamp_news("bench", {"lit": lit, "stuck": stuck, "on_s": on_s, "times": times, "found": found,
                                           "at": time.time() if at is None else at}, boot)

    # -- the count --

    async def test_what_a_stick_says_adds_up_across_its_restarts(self):
        await self.said(on_s=0.42, times=15)
        self.assertAlmostEqual(self.record()["total_s"], 0.42, places=6)
        self.assertEqual(self.record()["times"], 15)
        await self.said(on_s=0.70, times=25)                    # (the same stick, counting on)
        self.assertAlmostEqual(self.record()["total_s"], 0.70, places=6)
        self.assertEqual(self.record()["times"], 25)
        await self.said(on_s=0.14, times=5, boot="cc33dd44")    # (it started again: its own count begins at nothing)
        self.assertAlmostEqual(self.record()["total_s"], 0.84, places=6)
        self.assertEqual(self.record()["times"], 30)
        self.assertGreater(self.record()["since"], 0)

    async def test_a_count_that_goes_backwards_without_a_restart_is_not_believed(self):
        await self.said(on_s=5.0, times=20)
        await self.said(on_s=1.0, times=2)                      # (nothing a stick could honestly say)
        self.assertEqual((self.record()["total_s"], self.record()["times"]), (5.0, 20))

    async def test_one_found_lit_with_nobody_measuring_is_counted_apart(self):
        await self.said(lit=1, on_s=3.0, times=1, found=1)
        self.assertEqual(self.record()["found_lit"], 1)
        said = nanodrop.lamp_lines(self.m, {"lit": 1, "stuck": False}, self.record())
        self.assertIn("Its lamp is lit just now.", said)
        self.assertIn("1 of those were it left lit by something other than a measurement.", " ".join(said))

    async def test_the_count_is_in_flashes_as_well_because_that_is_what_wears_it_out(self):
        await self.said(on_s=0.42, times=15)                    # (fifteen scans, two flashes each)
        said = " ".join(nanodrop.lamp_lines(self.m, {"lit": 0, "stuck": False}, self.record()))
        self.assertIn("420 milliseconds in all", said)
        self.assertIn("about 30 flashes", said)
        await self.said(on_s=26.42, times=16, boot="cc33dd44")  # (and the 26 seconds it was stuck on, 2026-12-23)
        said = " ".join(nanodrop.lamp_lines(self.m, {"lit": 0, "stuck": False}, self.record()))
        self.assertIn("27 seconds in all", said)
        self.assertRegex(said, r"about 2,8\d\d flashes")

    async def test_it_is_written_down_so_a_restart_of_puck_keeps_counting(self):
        await self.said(on_s=1.0, times=4)
        kept = json.loads(nanodrop.lamp_file(self.m).read_text(encoding="utf-8"))
        self.assertEqual((kept["total_s"], kept["times"], kept["boot"]), (1.0, 4, "aa11bb22"))
        self.assertAlmostEqual(kept["last_out"], time.time(), delta=5)

    async def test_nothing_is_written_again_and_again_while_nothing_changes(self):
        await self.said(on_s=1.0, times=4)
        written = nanodrop.lamp_file(self.m).stat().st_mtime_ns
        for _ in range(5):
            await self.said(on_s=1.0, times=4)
        self.assertEqual(nanodrop.lamp_file(self.m).stat().st_mtime_ns, written)

    async def test_a_spoiled_record_is_no_reason_to_refuse_anything(self):
        nanodrop.lamp_file(self.m).parent.mkdir(parents=True, exist_ok=True)
        for junk in ("{", "[]", '{"total_s": "lots"}', '{"total_s": true}'):
            nanodrop.lamp_file(self.m).write_text(junk, encoding="utf-8")
            self.assertEqual(self.record()["total_s"], 0.0)
            await self.said(on_s=2.0, times=8)
            self.assertEqual(self.record()["total_s"], 2.0)

    async def test_a_stick_with_no_nanodrop_on_it_is_let_be(self):
        await nanodrop.lamp_news("somewhere-else", {"lit": 1, "stuck": True, "on_s": 9.0, "times": 1, "found": 1,
                                                    "at": time.time()}, "aa11bb22")
        self.assertEqual(self.record()["total_s"], 0.0)
        self.assertEqual(list(alerts.WATCHER.alerts), [])

    async def test_a_record_that_cannot_be_written_is_said_and_nothing_else(self):
        with mock.patch.object(nanodrop, "_write_lamp", side_effect=OSError("full")), self.assertLogs(nanodrop.log):
            await self.said(lit=1, stuck=True, on_s=9.0, times=1, found=1)
        self.assertEqual([a.kind for a in alerts.WATCHER.alerts], [])    # (it didn't get as far as the alert)

    # -- the alert --

    async def test_a_lamp_that_sticks_is_an_alert_that_goes_when_it_is_out(self):
        await self.said(lit=0, on_s=0.1, times=2)
        self.assertEqual(list(alerts.WATCHER.alerts), [])
        with self.assertLogs(nanodrop.log, "WARNING"):
            await self.said(lit=1, stuck=True, on_s=3.0, times=3, found=1)
        self.assertEqual([(a.machine, a.kind) for a in alerts.WATCHER.alerts], [("nanodrop", "lamp")])
        said = alerts.WATCHER.alerts[0].said()
        self.assertIn("Unplug its power for a moment", said)
        self.assertIn("next to impossible to replace", said)
        self.assertGreater(self.record()["stuck_since"], 0)
        await self.said(lit=1, stuck=True, on_s=6.0, times=3, found=1)   # (still stuck: not said twice)
        self.assertEqual(len(alerts.WATCHER.alerts), 1)
        with self.assertLogs(nanodrop.log, "INFO"):
            await self.said(lit=0, on_s=8.0, times=3, found=1)
        self.assertEqual([a for a in alerts.WATCHER.alerts if not a.over], [])
        self.assertEqual(self.record()["stuck_since"], 0.0)

    async def test_it_reaches_a_watch_that_is_only_checking_in(self):
        await self.said(lit=1, stuck=True, on_s=3.0, times=1, found=1)
        got = alerts.WATCHER.give("watch-1", 5)
        self.assertEqual([a.kind for a in got], ["lamp"])
        self.assertIn("NanoDrop", got[0].public()["text"])
        self.assertEqual(alerts.WATCHER.give("watch-1", 5), [])          # (not again)

    async def test_it_is_said_in_a_conversation_that_is_open_with_no_printer_enrolled(self):
        """A printer's alerts are said by the look at the printers; with none enrolled that look used to stop before
        saying anything at all."""
        await self.said(lit=1, stuck=True, on_s=3.0, times=1, found=1)
        told = []

        class Session:
            own_key, closed = True, False

            async def alert(self, lines, done):
                told.extend(lines)
                done(True)
                return True
        ctx = mock.Mock(live_sessions={"watch-1": Session()})
        with mock.patch.object(alerts, "enabled", lambda: True):
            await alerts.look_once(ctx)
        self.assertEqual(len(told), 1)
        self.assertIn("lamp is lit and won't go out", told[0])

    async def test_an_alert_still_stands_while_a_printer_is_looked_at(self):
        """What is wrong with a NanoDrop is none of the printers' business, and their look mustn't drop it."""
        await self.said(lit=1, stuck=True, on_s=3.0, times=1, found=1)
        machines.save(Machine(id="prusa", called="the Prusa", kind="prusalink", address="http://printer",
                              scopes=("read", "act")))
        with mock.patch.object(alerts, "status", mock.AsyncMock(return_value=None)):
            await alerts.look_once(None)
            await alerts.look_once(None)
        self.assertEqual([(a.machine, a.kind, a.over) for a in alerts.WATCHER.alerts], [("nanodrop", "lamp", False)])

    # -- what Puck says of it --

    async def test_how_is_it_says_the_lamp_and_refuses_to_look_well_while_it_sticks(self):
        hub = sticks.Hub()
        conn = mock.Mock(devices=[{"dev": "2457:1002"}], lamp={"lit": 1, "stuck": True, "at": time.time(),
                                                               "on_s": 9.0, "times": 1, "found": 1}, key_hex="")
        hub.conns["bench"] = conn
        await self.said(lit=1, stuck=True, on_s=9.0, times=1, found=1)
        with mock.patch.object(sticks, "HUB", hub), mock.patch.object(hub, "live", lambda s: conn):
            got = await asyncio.to_thread(nanodrop.NANODROP._status, self.m)
        said = " ".join(got.lines)
        self.assertIn("unplug its power for a moment", said)
        self.assertIn("about", said)
        self.assertFalse(got.ok)
        conn.lamp = {"lit": 0, "stuck": False, "at": time.time(), "on_s": 9.0, "times": 1, "found": 1}
        with mock.patch.object(sticks, "HUB", hub), mock.patch.object(hub, "live", lambda s: conn):
            got = await asyncio.to_thread(nanodrop.NANODROP._status, self.m)
        self.assertIn("Its lamp is out.", " ".join(got.lines))
        self.assertTrue(got.ok)

    async def test_an_instrument_on_the_box_s_own_usb_has_its_flashes_counted_by_the_driver(self):
        """A stick counts every flash itself, Puck's or not. Plugged into the box there is nothing but the driver."""
        fake = FakeND(ng_ul=100.0)
        machines.save(mock.ANY) if False else None
        m = Machine(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="local", scopes=("read", "act"),
                    extra={"usb": "2457:1002"})
        machines.save(m)
        with mock.patch.object(nanodrop.NANODROP, "_link", lambda _m: fake), \
             mock.patch.object(nanodrop.time, "sleep"), mock.patch.object(machines, "ACT_GRACE_S", 0):
            said = await asyncio.to_thread(nanodrop.NANODROP._act, m, "blank")
        self.assertIn("Blanked", " ".join(said.lines))
        kept = nanodrop.lamp_record(m)
        # In goes, as a stick counts them: two paths, five scans. It was kept in flashes, and each of those told as two.
        self.assertEqual(kept["times"], 10)
        self.assertEqual(nanodrop.flashes_for(kept["total_s"], kept["times"]), 20)
        self.assertAlmostEqual(kept["total_s"], fake.lit_s, delta=0.01)
        self.assertGreater(kept["last_out"], 0)


if __name__ == "__main__":
    unittest.main()
