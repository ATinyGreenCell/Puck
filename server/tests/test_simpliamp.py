"""machines/simpliamp.py against a pretend SimpliAmp (fake_simpliamp.py): it logs in by the real HMAC-MD5 challenge over
TLS, reads how a run stands and how warm the block is, preheats and clears, defines and runs a protocol, continues a
hold and aborts, and says plainly what it can't know. Also what it must never do: send anything outside its allow-list,
act without its secret, switch a block off during a run, or hold Controller past one act.
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fake_simpliamp import FakeSimpliAmp

import quick
from puck_server import config
from puck_server.machines import Machine, health, panel, simpliamp
from puck_server.machines.simpliamp import Cycler, Protocol, Stage, Step
from puck_server.machines.wire import WireError

SECRET = b"a-pretend-shared-secret"


def _machine(block, mid="pcr", scopes=("read", "act")):
    return Machine(id=mid, called="the cycler", kind="simpliamp", address=block.address, scopes=scopes)


class Connected(unittest.TestCase):
    """Straight at the driver's Cycler, over TLS, in this thread (a driver runs in a worker thread)."""

    def setUp(self):
        self.block = FakeSimpliAmp(secret=SECRET)
        self.addCleanup(self.block.close)

    def open(self, want="Observer", secret=SECRET):
        from puck_server.machines.wire import connect
        wire = connect(self.block.address, simpliamp.PORT, timeout_s=10, tls=True)
        self.addCleanup(wire.close)
        return Cycler(wire, secret.decode(), want=want)

    def test_it_logs_in_and_says_what_it_is(self):
        c = self.open()
        self.assertEqual(c.product, "SimpliAmp")
        self.assertEqual(c.block_id(), "17")
        self.assertTrue(c.present())

    def test_the_wrong_secret_is_refused_and_said_as_that(self):
        with self.assertRaisesRegex(WireError, "would not accept the secret"):
            self.open(secret=b"not-it")

    def test_a_malformed_challenge_is_rejected_and_asked_for_again(self):
        # the first CHALlenge? yields a non-hex string the driver must reject, then ask again for -- exercising the
        # retry loop the old test (which fed valid hex, "1"*32) never reached
        state = {"first": True}
        real = self.block._handle

        def handle(text, level, authed):
            if text.split(" ", 1)[-1].startswith("CHAL") and state["first"]:
                state["first"] = False
                return f"OK {text.split()[0]} {'g' * 32}", level, authed   # not hex -> driver asks again
            return real(text, level, authed)
        with mock.patch.object(self.block, "_handle", handle):
            c = self.open()
        self.assertEqual(c.product, "SimpliAmp")      # it recovered on the retry and logged in

    def test_what_is_not_a_cycler_is_turned_away(self):
        self.block.greeting_product = "QuantStudio7"   # not one of PRODUCTS
        with self.assertRaisesRegex(WireError, "isn't a thermal cycler"):
            self.open()

    def test_it_reads_the_temperatures(self):
        self.block.block.update(on=True, target=62.5, t=62.5)
        self.block.cover.update(on=True, target=104.0, t=104.0)
        temps = self.open().temperatures()
        self.assertEqual((round(temps["block"], 1), round(temps["cover"])), (62.5, 104))
        self.assertEqual(len(temps["block_zones"]), 3)

    def test_preheat_holds_the_block_and_turns_the_cover_on(self):
        c = self.open(want="Controller")
        c.preheat(95, 105)
        self.assertEqual((self.block.block["on"], self.block.block["target"]), (True, 95.0))
        self.assertEqual((self.block.cover["on"], self.block.cover["target"]), (True, 105.0))
        c.clear()
        self.assertEqual((self.block.block["on"], self.block.cover["on"]), (False, False))

    def test_preheat_checks_the_range(self):
        c = self.open(want="Controller")
        for bad in (3, 105):
            with self.assertRaisesRegex(ValueError, "out of range"):
                c.preheat(bad)

    def test_a_run_goes_to_the_end_and_its_progress_can_be_read(self):
        c = self.open(want="Controller")
        protocol = Protocol("P", (Stage((Step(95, 1),), repeat=1), Stage((Step(95, 1), Step(60, 1)), repeat=3)))
        c.run_protocol(protocol, "colony-3")
        p = c.progress()
        self.assertTrue(p.running)
        self.assertEqual(p.title, "colony-3")
        # the model runs fast; wait for it to finish
        for _ in range(200):
            if not c.progress().running:
                break
            time.sleep(0.02)
        self.assertFalse(c.progress().running)

    def test_an_indefinite_hold_waits_for_continue(self):
        c = self.open(want="Controller")
        c.run_protocol(simpliamp.preheat_protocol(95), "soak")
        import time
        time.sleep(0.2)
        self.assertTrue(c.progress().running)      # it sits in the HOLD, doesn't end
        self.assertTrue(self.block.run["holding"])
        c.abort("soak")
        self.assertIsNone(self.block.run)

    def test_continue_resumes_a_hold_over_the_next_reply(self):
        c = self.open(want="Controller")
        c.run_protocol(simpliamp.preheat_protocol(95), "soak")
        time.sleep(0.05)
        self.assertTrue(c.progress().running)      # a command ticks the model into the infinite hold
        self.assertTrue(self.block.run["holding"])
        c.continue_hold()                          # the fake replies NEXT (resumed); continue_hold returns on NEXT
        self.assertFalse(self.block.run is not None and self.block.run["holding"])

    def test_a_preheat_that_half_fails_is_rolled_back_off(self):
        c = self.open(want="Controller")
        self.block.refuse = {"COVER": "DeviceBusy"}   # block-on lands, cover-on is refused
        with self.assertRaises(WireError):
            c.preheat(95, 105)
        self.assertFalse(self.block.block["on"])       # rolled back: neither is left on
        self.assertFalse(self.block.cover["on"])

    def test_the_driver_never_sends_a_command_outside_its_allow_list(self):
        c = self.open()
        with self.assertRaises(AssertionError):
            c.scpi.ask("SECRets", "whatever")
        with self.assertRaises(AssertionError):
            c.scpi.ask("SYSTem:SERial", "x")

    def test_the_driver_cannot_send_a_firmware_or_filesystem_write(self):
        """The machine really does expose, at Controller/Full, ways to flash a board, write its filesystem, reboot it
        and run its firmware upgrade (its built-in help lists them). Puck's gate must refuse every one of them: a flash
        is never something Puck does from here, and the allow-list is what keeps it so. (Confirmed from help.json,
        2026-12-29.)"""
        c = self.open()
        for head in ("TBC:Board1:DOWNLOAD", "TBC1:TBC:DOWNLOAD", "LLAC:DOWNLOAD", "TBC:Board1:BootCONtrol",
                     "TBC:Board1:REBoot", "REBoot", "UPGRade", "FILe:WRITe", "FILe:ZipWRITe", "FILe:REMove",
                     "FILe:READ?", "FILe:ZipREAD?", "SYSTem:SETTing:DUMP?"):
            with self.subTest(head=head), self.assertRaises(AssertionError):
                c.scpi.ask(head, "x")

    def test_an_argument_cannot_smuggle_a_second_command(self):
        """The head is gated, but an argument carrying a line break or a tag would let the machine re-read what follows
        as a fresh, un-gated command. The one argument not already name-safe is a run title the machine reflects back:
        ask refuses any arg with a break or tag, and abort() scrubs the title before sending it."""
        c = self.open(want="Controller")
        for bad in ("x\nREBoot", "a<multiline.y></multiline.y>\nREBoot", "t>u", "<x"):
            with self.subTest(arg=bad), self.assertRaises(ValueError):
                c.scpi.ask(f"TBC{simpliamp.BLOCK}:AbortRun", bad)
        self.block.fake_run("r")
        c.abort("r<multiline.y></multiline.y>\nREBoot")     # a hostile reflected title: scrubbed to a bare label
        self.assertIsNone(self.block.run)                   # it still aborted
        self.assertNotIn("reboot", self.block.asked)        # ...and REBoot was never processed as a command

    def test_terminal_operation_words_read_as_not_running(self):
        """The real instrument's idle/terminal word for OPeration? is unconfirmed (its greeting says "READy"), so the
        driver treats a broad set as not-running and anything else as a run going. An idle or finished word must never
        read as running (which would be a false mid-run guard, and a watch never told the run finished)."""
        c = self.open()
        for word in ("idle", "-", "Ready", "Standby", "Finished", "Completed", "Done", "Halted", "Cancelled"):
            self.block.op_word = word
            self.assertFalse(c.progress().running, f"{word!r} should read as not running")
        for word in ("Running", "Holding", "Heating"):     # an active word, even with no run fields, reads running
            self.block.op_word = word
            self.assertTrue(c.progress().running, f"{word!r} should read as a run going")

    def test_idle_parks_step_at_one_and_that_alone_is_not_a_run(self):
        """The real instrument leaves RunProgress Step at 1 when nothing is running -- every other field '-',
        OPeration? idle, no time left -- seen on the machine itself, 2026-12-29. Step alone must never read as a run,
        or an idle machine looks forever busy: off/preheat refused ("a run is already going"), the self-tests blocked,
        and the watch never told a run finished (the printing->idle it buzzes on could never happen). A real run
        carries RunMode/Stage/Cycle/RunTitle, so dropping Step as a signal loses no true run."""
        c = self.open()
        self.assertEqual(c.scpi.ask(f"TBC{simpliamp.BLOCK}:RunProgress?").strip(),
                         "-RunMode=- -Step=1 -RunTitle=- -Cycle=- -Stage=-")   # the idle shape, Step parked at 1
        self.assertFalse(c.progress().running, "idle with only Step=1 set must not read as a run going")

    def test_reads_only_take_observer_and_an_act_needs_controller(self):
        self.block.grants = "Observer"             # a secret that only reaches Observer
        c = self.open(want="Observer")
        self.assertTrue(c.present())                # reads work
        with self.assertRaises(WireError):          # ...but Controller is refused
            self.open(want="Controller")
        self.block.grants = "Controller"           # a secret that reaches Controller but not Administrator
        self.assertTrue(self.open(want="Controller").present())
        with self.assertRaises(WireError):
            self.open(want="Administrator")


class FromPuck(quick.Case):
    """Through the adapter and the panel, as a conversation and the dashboard reach it."""

    async def asyncSetUp(self):
        self.block = FakeSimpliAmp(secret=SECRET)
        self.addCleanup(self.block.close)
        self.m = _machine(self.block)
        self.enterContext(mock.patch.object(simpliamp, "LOOKS", panel.Looks(lambda m: simpliamp._look(m, {"token": SECRET.decode()}))))
        self.enterContext(mock.patch.object(panel, "secret", lambda mid: {"token": SECRET.decode()}))
        from puck_server.machines import alerts
        self.enterContext(mock.patch.object(alerts, "WATCHER", alerts.Watcher()))   # a run/abort hook lands here, not the global

    async def status(self):
        return await simpliamp.SIMPLIAMP.status(self.m, {"token": SECRET.decode()})

    async def test_check_on_it_when_idle(self):
        self.block.block["t"] = 23.2
        r = await self.status()
        self.assertTrue(r.ok)
        self.assertIn("idle", r.lines[0].lower())

    async def test_check_on_it_while_a_run_is_going(self):
        self.block.fake_run("soak-watch", holding=True)
        r = await self.status()
        self.assertTrue(r.busy)
        self.assertRegex(r.lines[0].lower(), r"running|holding")

    async def test_preheat_from_the_tab_then_off(self):
        job = panel.Job(self.m.id, "preheat", "Preheat", {"to": 95, "cover": 105})
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "preheat", {"to": 95, "cover": 105}, job)
        self.assertTrue(r.ok, r.lines)
        self.assertEqual(self.block.block["target"], 95.0)
        self.assertIn("hold", r.lines[0].lower())
        job2 = panel.Job(self.m.id, "off", "Off")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "off", {}, job2)
        self.assertTrue(r.ok)
        self.assertFalse(self.block.block["on"])

    async def test_off_is_refused_while_a_run_is_going(self):
        self.block.fake_run("run-1")
        job = panel.Job(self.m.id, "off", "Off")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "off", {}, job)
        self.assertFalse(r.ok)
        self.assertIn("run", r.lines[0].lower())
        self.assertTrue(self.block.block["on"])     # it did NOT switch the block off mid-run

    async def test_run_a_protocol_from_the_tab(self):
        self.block.present = True
        job = panel.Job(self.m.id, "run", "Run")
        values = {"title": "colony PCR 3", "stages": "95x1/60s; 95x25/15s,60x25/30s,72x25/30s; 4x1/hold", "cover": 105}
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "run", values, job)
        self.assertTrue(r.ok, r.lines)
        self.assertIsNotNone(self.block.run)
        self.assertEqual(self.block.run["title"], "colony_PCR_3")

    async def test_starting_a_run_hooks_it_into_the_alert_watcher(self):
        from puck_server.machines import alerts
        self.block.present = True
        job = panel.Job(self.m.id, "run", "Run")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "run",
                               {"title": "colony PCR 3", "stages": "95x1/30s", "cover": 105}, job)
        self.assertTrue(r.ok, r.lines)
        self.assertIn("done", r.lines[0].lower())     # it says it will buzz the watch when the run is done
        self.assertIsNotNone(alerts.WATCHER.last(self.m.id), "the run is watched, so its finish reaches the watch")

    async def test_aborting_a_run_is_marked_not_a_finish(self):
        from puck_server.machines import alerts
        self.block.fake_run("colony-3")
        job = panel.Job(self.m.id, "abort", "Abort")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "abort", {}, job)
        self.assertTrue(r.ok, r.lines)
        want, _ = alerts.WATCHER.expected.get(self.m.id, ("", 0.0))
        self.assertEqual(want, "idle", "a stop you asked for isn't told to the watch as a finish")

    async def test_a_run_needs_a_block_in_it(self):
        self.block.present = False
        job = panel.Job(self.m.id, "run", "Run")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "run",
                               {"title": "t", "stages": "95x1/30s", "cover": 105}, job)
        self.assertFalse(r.ok)
        self.assertIn("block", r.lines[0].lower())

    async def test_a_dropped_connection_mid_act_is_unsure(self):
        self.block.drop_on = "block"     # drop as the preheat's first (BLOCK) command is sent
        job = panel.Job(self.m.id, "preheat", "Preheat")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "preheat", {"to": 95, "cover": 105}, job)
        self.assertFalse(r.ok)
        self.assertTrue(r.unsure)        # a drop mid-act is neither a yes nor a no

    async def test_without_a_secret_it_says_so(self):
        self.enterContext(mock.patch.object(simpliamp, "LOOKS", panel.Looks(lambda m: simpliamp._look(m, {}))))
        r = await simpliamp.SIMPLIAMP.status(self.m, {})
        self.assertFalse(r.ok)
        self.assertIn("secret", r.lines[0].lower())

    async def test_it_cannot_be_reached(self):
        self.block.close()
        r = await self.status()
        self.assertFalse(r.ok)
        self.assertIn("reach", r.lines[0].lower())

    async def test_a_lone_hot_lid_is_reported_not_called_idle(self):
        self.block.block.update(on=False, target=25.0)
        self.block.cover.update(on=True, target=105.0, t=90.0)   # lid on, block off, nothing running
        r = await self.status()
        self.assertTrue(r.ok)
        self.assertIn("lid", r.lines[0].lower())
        self.assertTrue(any("lid" in w.lower() for w, _ in simpliamp.PANEL.live(self.m).chips))

    async def test_how_warm_the_lid_is(self):
        """For somebody who asks about the lid: how it is only says it of the block."""
        self.block.cover.update(on=True, target=105.0, t=90.0)
        self.assertRegex((await self.status()).parts["lid"], r"^The cycler's lid is at \d\d+ degrees, set to 105\.$")   # (it warms as it would)
        self.block.cover.update(on=False, target=25.0, t=31.0)
        r = await self.status()
        self.assertRegex(r.parts["lid"], r"^The cycler's lid is at [23]\d degrees, and its heating is off\.$")
        self.assertEqual(len(r.lines), 1, "and nobody else is told")

    async def test_status_reports_run_state_for_the_alert_watcher(self):
        r = await self.status()                       # idle
        self.assertEqual((r.state, r.printing, r.job, r.acting), ("idle", False, "", False))
        self.block.fake_run("colony-3")               # a run going -> "printing" (the watcher's word) with its title
        r = await self.status()
        self.assertEqual(r.state, "printing")
        self.assertTrue(r.printing)
        self.assertEqual(r.job, "colony-3")
        self.assertFalse(r.acting)

    async def test_a_run_title_reads_without_underscores_for_the_watch(self):
        self.block.fake_run("colony_PCR_3")           # the machine stores the run name with underscores (what _name makes)
        r = await self.status()
        self.assertEqual(r.state, "printing")
        self.assertEqual(r.job, "colony PCR 3", "the title rides to the watch said as spaces, not underscores")

    async def test_a_preheat_hold_is_idle_to_the_watcher_not_a_run(self):
        self.block.block.update(on=True, target=95.0, t=95.0)   # the block held outside a run: a preheat
        r = await self.status()
        self.assertTrue(r.busy)                       # "how's it going" still says it is busy (holding)
        self.assertEqual(r.state, "idle")             # ...but the watcher sees no run to finish
        self.assertEqual(r.job, "")

    async def test_status_while_an_act_runs_tells_the_watcher_to_wait(self):
        job = panel.Job(self.m.id, "diagnose", "Diagnostics")
        self.enterContext(mock.patch.object(panel, "current", lambda mid: job))
        r = await self.status()
        self.assertTrue(r.acting)                     # Puck holds the one connection; a look mustn't read a false finish
        self.assertTrue(r.busy)

    async def test_off_refuses_during_the_operation_lag_after_a_run_starts(self):
        self.block.fake_run("colony-3")          # a run is genuinely on
        self.block.op_lag = True                 # but OPeration? still says idle (the documented lag)
        job = panel.Job(self.m.id, "off", "Off")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "off", {}, job)
        self.assertFalse(r.ok)
        self.assertIn("run", r.lines[0].lower())
        self.assertTrue(self.block.block["on"])  # NOT switched off mid-run, though OPeration? lagged to "idle"

    async def test_a_run_title_of_only_symbols_is_refused_gracefully(self):
        job = panel.Job(self.m.id, "run", "Run")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "run",
                               {"title": "///", "stages": "95x1/30s", "cover": 105}, job)
        self.assertFalse(r.ok)
        self.assertFalse(r.unsure)               # a bad name, not a wire problem
        self.assertIsNone(self.block.run)        # nothing was started


class Diagnostics(Connected):
    def test_a_full_snapshot_of_every_board(self):
        snap = self.open(want="Administrator").diagnostics()
        self.assertEqual(snap["tbc"]["BID"], "17")
        self.assertEqual(snap["tbc"]["BoaRDCount"], "4")
        self.assertEqual(len(snap["boards"]), 4)
        self.assertEqual(snap["boards"][4]["FirmwareVersion"], "6")        # the cover board
        self.assertEqual(snap["boards"][1]["FirmwareVersion"], "11")       # a zone board
        self.assertEqual(len(snap["boards"][1]["sensors"]), 13)
        self.assertEqual(snap["boards"][1]["sensors"][1]["reading"], "36.8")
        h = simpliamp.evaluate(snap)
        self.assertTrue(h["ok"], h["concerns"])
        self.assertEqual(h["life"]["cycles"], 1764)

    def test_health_flags_a_sagging_rail_and_faults(self):
        self.block.rail_bad, self.block.faults = "20.1", 3
        h = simpliamp.evaluate(self.open(want="Administrator").diagnostics())
        self.assertFalse(h["ok"])
        self.assertTrue(any("24V" in c for c in h["concerns"]), h["concerns"])
        self.assertTrue(any("fault" in c for c in h["concerns"]), h["concerns"])

    def test_self_tests_pass_and_can_fail(self):
        self.block.docs.add("DetailReport")                # it is already there from a previous run
        res = self.open(want="Administrator").self_test([1, 2, 3, 4])
        self.assertEqual(len(res), 20)
        self.assertTrue(all(v == "pass" for v in res.values()), res)
        self.block.selftest_fail = {"TestNvramKeys"}
        res = self.open(want="Administrator").self_test([1])
        self.assertEqual(res["board1.TestNvramKeys"][:4], "fail")
        self.assertEqual(res["board1.TestVoltageMonitor"], "pass")

    def test_diagnostics_sends_only_queries_and_safe_tests(self):
        c = self.open(want="Administrator")
        for forbidden in ("TBC:CONFiguration=", "SECRets", "SYSTem:SERial", "SYSTem:PRODuct"):
            with self.assertRaises(AssertionError):
                c.scpi.ask(forbidden, "x")
        # the credential / Wi-Fi read surface the pinned allow-list now closes (query forms the old test missed)
        for blocked in ("SYSTem:WIrelessFIdelity:PASSword?", "SYSTem:SETTing:WIFIPASSword?", "SYSTem:SERial?"):
            with self.assertRaises(AssertionError):
                c.scpi.ask(blocked)

    def test_an_alphanumeric_instrument_serial_is_masked_in_the_snapshot(self):
        self.block.serial = "27PRETEND01"              # a serial with letters: health.py's digit mask alone would miss it
        snap = self.open(want="Administrator").diagnostics()
        self.assertNotIn("27PRETEND01", json.dumps(snap), "the serial is masked out of the stored snapshot")
        self.assertIn("[serial]", json.dumps(snap))
        self.assertIn("Linux", json.dumps(snap))       # the useful part of the OS-build string is kept

    def test_health_flags_a_bad_controller_rail(self):
        self.block.ctrl_rail_bad = "10.5"       # the controller's 12 V rail sags
        h = simpliamp.evaluate(self.open(want="Administrator").diagnostics())
        self.assertFalse(h["ok"])
        self.assertTrue(any("12V" in c for c in h["concerns"]), h["concerns"])


class Maintenance(quick.Case):
    async def asyncSetUp(self):
        self.block = FakeSimpliAmp(secret=SECRET, serial="1234567890123")   # a 13-digit serial, to test masking
        self.addCleanup(self.block.close)
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.enterContext(mock.patch.object(config, "DATA_DIR", Path(self.dir.name)))
        self.m = _machine(self.block)
        self.enterContext(mock.patch.object(simpliamp, "LOOKS",
                          panel.Looks(lambda m: simpliamp._look(m, {"token": SECRET.decode()}))))

    async def test_diagnose_records_and_masks_the_serial(self):
        r = await simpliamp.SIMPLIAMP.act(self.m, {"token": SECRET.decode()}, "diagnose")
        self.assertTrue(r.ok, r.lines)
        self.assertIn("healthy", r.lines[0].lower())
        rec = health.last(self.m.id, "diagnostics")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["data"]["health"]["life"]["cycles"], 1764)
        self.assertNotIn("1234567890123", json.dumps(rec))                  # the instrument serial is masked
        self.assertIn("7000001", json.dumps(rec))                           # a board (part) serial is kept

    async def test_selftest_act_and_history(self):
        r = await simpliamp.SIMPLIAMP.act(self.m, {"token": SECRET.decode()}, "selftest")
        self.assertTrue(r.ok, r.lines)
        self.assertIn("no fault", r.lines[0].lower())
        self.assertEqual(len(health.history(self.m.id)), 1)
        self.assertEqual(health.last(self.m.id, "selftest")["kind"], "selftest")

    async def test_the_tab_shows_the_last_health(self):
        await simpliamp.SIMPLIAMP.act(self.m, {"token": SECRET.decode()}, "diagnose")
        live = simpliamp.PANEL.live(self.m)
        self.assertTrue(any(w == "healthy" for w, _ in live.chips))
        self.assertTrue(any(f["title"] == "Maintenance" for f in live.facts))

    async def test_diagnostics_reads_at_observer_level(self):
        self.block.grants = "Observer"          # diagnostics are pure reads; Observer must be enough
        r = await simpliamp.SIMPLIAMP.act(self.m, {"token": SECRET.decode()}, "diagnose")
        self.assertTrue(r.ok, r.lines)
        self.assertIn("healthy", r.lines[0].lower())


class Shorthand(unittest.TestCase):
    def test_a_written_protocol_compiles_to_stages(self):
        p = simpliamp._compile("95x1/2m; 95x30/15s,60x30/30s,72x30/1m; 72x1/5m; 4x1/hold", 105)
        self.assertEqual([s.repeat for s in p.stages], [1, 30, 1, 1])
        self.assertEqual(p.stages[0].steps[0].seconds, 120)
        self.assertEqual(p.stages[-1].steps[0].seconds, float("inf"))

    def test_nonsense_is_refused_in_words(self):
        for bad in ("", "boil it", "999x1/30s", "95x1/30q", "95x0/30s"):   # x0: a stage that would run zero times
            with self.assertRaises(ValueError):
                simpliamp._compile(bad, 105)

    def test_a_giant_protocol_is_refused_rather_than_sent(self):
        with self.assertRaises(ValueError):                                # 101 steps in one stage: over the step cap
            simpliamp._compile(",".join("95/1s" for _ in range(101)), 105)
        with self.assertRaises(ValueError):                                # 201 one-cycle stages: over the cycle cap
            simpliamp._compile(";".join("95x1/1s" for _ in range(201)), 105)

    def test_a_name_is_made_safe(self):
        self.assertEqual(simpliamp._name("colony PCR / 3"), "colony_PCR_3")
        self.assertEqual(simpliamp._name("-RunMode"), "RunMode")   # a leading '-' (a flag to the machine) is dropped
        self.assertEqual(simpliamp._name("a..b"), "a_b")           # a bare '..' is collapsed
        with self.assertRaises(ValueError):
            simpliamp._name("///")

    def test_a_finite_step_always_emits_an_explicit_hold(self):
        body = Protocol("P", (Stage((Step(95, 0),)),)).body()
        self.assertIn("HOLD 0", body)                 # a 0-second step is an explicit touch-and-go
        self.assertNotIn("    HOLD\n", body)          # never a bare HOLD for a finite step (that would soak forever)
        inf_body = Protocol("P", (Stage((Step(95, float("inf")),)),)).body()
        self.assertIn("    HOLD\n", inf_body)         # only an infinite soak is a bare HOLD

    def test_conflicting_cycle_counts_in_one_stage_are_refused(self):
        with self.assertRaises(ValueError):
            simpliamp._compile("95x30/15s, 60x10/30s", 105)   # two different counts in one stage


class StartScope(unittest.TestCase):
    """Starting a protocol run from the tab is held to the start scope, as it is by voice -- read+act alone (an
    agent's token, or a person Puck may act for but not start runs) can't start one."""

    def test_the_run_control_is_marked_as_a_start(self):
        self.assertTrue(next(c for c in simpliamp.PANEL.controls if c.id == "run").starts)
        for cid in ("preheat", "off", "abort", "continue", "diagnostics", "selftest"):
            self.assertFalse(next(c for c in simpliamp.PANEL.controls if c.id == cid).starts, cid)

    def test_starting_a_run_from_the_tab_without_the_start_scope_is_refused(self):
        m = Machine(id="pcr", called="the cycler", kind="simpliamp", address="192.0.2.50", scopes=("read", "act"))
        with self.assertRaisesRegex(panel.Refused, "may not start a run"):
            panel.start(m, simpliamp.PANEL, "run", {"title": "p", "stages": "95x1/30s"})


if __name__ == "__main__":
    unittest.main()
