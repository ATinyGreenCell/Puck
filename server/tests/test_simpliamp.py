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

    def test_a_challenge_made_only_of_digits_is_asked_for_again(self):
        reals = [c for c in ("f" * 32, "0123456789abcdef0123456789abcdef")]
        n = {"i": 0}
        real = self.block._handle

        def handle(text, level, authed):
            # first CHALlenge? gets an all-digit challenge the driver should reject and ask again
            if text.split(" ", 1)[-1].startswith("CHAL") and n["i"] == 0:
                n["i"] = 1
                self.block._challenge = "1" * 32
                return f"OK {text.split()[0]} {'1' * 32}", level, authed
            return real(text, level, authed)
        with mock.patch.object(self.block, "_handle", handle):
            c = self.open()
        self.assertEqual(c.product, "SimpliAmp")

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

    def test_the_driver_never_sends_a_command_outside_its_allow_list(self):
        c = self.open()
        with self.assertRaises(AssertionError):
            c.scpi.ask("SECRets", "whatever")
        with self.assertRaises(AssertionError):
            c.scpi.ask("SYSTem:SERial", "x")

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

    async def test_a_run_needs_a_block_in_it(self):
        self.block.present = False
        job = panel.Job(self.m.id, "run", "Run")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "run",
                               {"title": "t", "stages": "95x1/30s", "cover": 105}, job)
        self.assertFalse(r.ok)
        self.assertIn("block", r.lines[0].lower())

    async def test_a_dropped_connection_mid_act_is_unsure(self):
        self.block.drop_on = "block"     # drop as the preheat's BLOCK command is sent, after COVER got through
        job = panel.Job(self.m.id, "preheat", "Preheat")
        r = simpliamp.PANEL.do(self.m, {"token": SECRET.decode()}, "preheat", {"to": 95, "cover": 105}, job)
        self.assertFalse(r.ok)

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
        self.assertIn("passed", r.lines[0].lower())
        self.assertEqual(len(health.history(self.m.id)), 1)
        self.assertEqual(health.last(self.m.id, "selftest")["kind"], "selftest")

    async def test_the_tab_shows_the_last_health(self):
        await simpliamp.SIMPLIAMP.act(self.m, {"token": SECRET.decode()}, "diagnose")
        live = simpliamp.PANEL.live(self.m)
        self.assertTrue(any(w == "healthy" for w, _ in live.chips))
        self.assertTrue(any(f["title"] == "Maintenance" for f in live.facts))


class Shorthand(unittest.TestCase):
    def test_a_written_protocol_compiles_to_stages(self):
        p = simpliamp._compile("95x1/2m; 95x30/15s,60x30/30s,72x30/1m; 72x1/5m; 4x1/hold", 105)
        self.assertEqual([s.repeat for s in p.stages], [1, 30, 1, 1])
        self.assertEqual(p.stages[0].steps[0].seconds, 120)
        self.assertEqual(p.stages[-1].steps[0].seconds, float("inf"))

    def test_nonsense_is_refused_in_words(self):
        for bad in ("", "boil it", "999x1/30s", "95x1/30q"):
            with self.assertRaises(ValueError):
                simpliamp._compile(bad, 105)

    def test_a_name_is_made_safe(self):
        self.assertEqual(simpliamp._name("colony PCR / 3"), "colony_PCR_3")
        with self.assertRaises(ValueError):
            simpliamp._name("///")


if __name__ == "__main__":
    unittest.main()
