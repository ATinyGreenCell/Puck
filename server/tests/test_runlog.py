"""machines/runlog.py: a health record of each thermal-cycler run, written as the run goes.

Puck's alert watcher already looks at each cycler every 20 s while a run is on; this feature turns those looks into a
per-run CSV time-series and a JSON summary, with nobody asking -- "a health record of everything per run". These hold:
- the pure recorder (Runs.observe): idle -> running for several looks -> idle writes one CSV with a row per running
  look and one JSON summary when the run ends; a value it couldn't read is left blank, not raised; a serial-shaped
  number is masked out of both files; two runs make two file sets; and an open run is finished at shutdown;
- the watcher hook (alerts.look): a run going is logged and the files are finished when it is no longer going; an
  unreachable look never finishes a run (no false finish); and only Puck's own background look records -- a voice
  "how's the cycler?" (a reading straight from the adapter, never fed to the watcher) writes nothing.

Without runlog.py and the alerts/simpliamp wiring these are RED (import error / no files); with them, GREEN.
"""

from __future__ import annotations

import csv
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from fake_simpliamp import FakeSimpliAmp  # noqa: E402

from puck_server import config  # noqa: E402
from puck_server.machines import Machine, alerts, panel, runlog, simpliamp  # noqa: E402

SECRET = b"a-pretend-shared-secret"


def telemetry(**over):
    """A telemetry dict shaped as simpliamp.status attaches it while a run is on."""
    t = {"state": "running", "mode": "Fast", "stage": 1, "cycle": 2, "step": 3, "title": "colony_PCR_3",
         "block_zones": [95.1, 95.0, 94.8], "sample_zones": [94.6, 94.7, 94.5], "cover_c": 104.7,
         "block_on": True, "block_set": 95.0, "cover_on": True, "cover_set": 105.0,
         "elapsed_s": 42.0, "remaining_s": 1200.0}
    t.update(over)
    return t


class Recorder(unittest.TestCase):
    """The pure recorder, fed telemetry dicts directly (no machine, no watcher)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.enterContext(mock.patch.object(config, "DATA_DIR", Path(self.dir.name)))
        self.runs = runlog.Runs()

    def run_dir(self, mid="pcr"):
        return Path(self.dir.name) / "machine-health" / "runs" / mid

    def files(self, ext, mid="pcr"):
        return sorted(self.run_dir(mid).glob(f"*{ext}"))

    def rows(self, path):
        with path.open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def test_idle_before_a_run_writes_nothing(self):
        self.runs.observe("pcr", "your SimpliAmp", running=False, title="", telemetry=None, now=1000.0)
        self.assertFalse(self.run_dir().exists())

    def test_a_row_per_look_and_a_summary_at_the_end(self):
        self.runs.observe("pcr", "your SimpliAmp", False, "", None, now=1000.0)          # idle, before the run
        for i, when in enumerate((1010.0, 1030.0, 1050.0)):                              # three running looks
            self.runs.observe("pcr", "your SimpliAmp", True, "colony PCR 3",
                              telemetry(elapsed_s=10 + i * 20, block_zones=[95.0 + i * 0.1, 95.0, 94.9]), now=when)
        self.assertEqual((len(self.files(".csv")), len(self.files(".json"))), (1, 0))   # a CSV, no summary while on
        self.runs.observe("pcr", "your SimpliAmp", False, "", None, now=1070.0)         # idle again: the run ended

        csvs, jsons = self.files(".csv"), self.files(".json")
        self.assertEqual((len(csvs), len(jsons)), (1, 1))
        rows = self.rows(csvs[0])
        self.assertEqual(len(rows), 3)                                                  # a row per running look only
        self.assertEqual(list(rows[0].keys()), list(runlog.COLUMNS))                    # every column, in order
        self.assertEqual(rows[0]["title"], "colony PCR 3")
        self.assertEqual((rows[0]["stage"], rows[0]["cycle"], rows[0]["step"]), ("1", "2", "3"))
        self.assertEqual(rows[0]["block_on"], "1")
        self.assertEqual(float(rows[0]["cover_c"]), 104.7)
        self.assertEqual(float(rows[0]["cover_set"]), 105.0)

        summary = json.loads(jsons[0].read_text(encoding="utf-8"))
        self.assertEqual(summary["samples"], 3)
        self.assertEqual(summary["how_it_ended"], "ended")
        self.assertEqual(summary["title"], "colony PCR 3")
        self.assertEqual(summary["csv"], csvs[0].name)
        self.assertAlmostEqual(summary["cover_c_max"], 104.7)
        self.assertIsNotNone(summary["block_c"]["max"])
        self.assertGreaterEqual(summary["worst_zone_spread_c"], 0.0)
        self.assertEqual(summary["ended_at"]["remaining_s"], 1200.0)

    def test_a_missing_variable_is_blank_not_a_crash(self):
        self.runs.observe("pcr", "your SimpliAmp", True, "t",
                          {"state": "running", "block_zones": [95.0], "cover_c": None}, now=10.0)
        self.runs.observe("pcr", "your SimpliAmp", False, "", None, now=20.0)
        row = self.rows(self.files(".csv")[0])[0]
        self.assertEqual(float(row["block_z1"]), 95.0)
        self.assertEqual(row["block_z2"], "")        # only one zone was given
        self.assertEqual(row["cover_c"], "")         # a value it couldn't read is left blank
        self.assertEqual(row["elapsed_s"], "")

    def test_a_serial_shaped_number_is_masked_in_both_files(self):
        self.runs.observe("pcr", "simpliamp-1234567890123", True, "run-1234567890123",
                          telemetry(mode="1234567890123"), now=5.0)
        self.runs.observe("pcr", "simpliamp-1234567890123", False, "", None, now=25.0)
        text = self.files(".csv")[0].read_text(encoding="utf-8") + self.files(".json")[0].read_text(encoding="utf-8")
        self.assertNotIn("1234567890123", text)      # a number shaped like a serial is never stored
        self.assertIn("[serial]", text)

    def test_two_runs_make_two_file_sets(self):
        for title, start, end in (("run-a", 100.0, 120.0), ("run-b", 200.0, 220.0)):
            self.runs.observe("pcr", "your SimpliAmp", True, title, telemetry(), now=start)
            self.runs.observe("pcr", "your SimpliAmp", False, "", None, now=end)
        self.assertEqual((len(self.files(".csv")), len(self.files(".json"))), (2, 2))

    def test_finalize_all_closes_an_open_run_at_shutdown(self):
        self.runs.observe("pcr", "your SimpliAmp", True, "run-x", telemetry(), now=1.0)
        self.assertEqual(len(self.files(".json")), 0)
        self.runs.finalize_all(now=50.0)
        jsons = self.files(".json")
        self.assertEqual(len(jsons), 1)
        self.assertEqual(json.loads(jsons[0].read_text(encoding="utf-8"))["how_it_ended"], "unfinished (Puck stopped)")

    def test_the_run_folder_is_private(self):
        self.runs.observe("pcr", "your SimpliAmp", True, "run", telemetry(), now=1.0)
        self.assertEqual(stat.S_IMODE(self.run_dir().stat().st_mode), 0o700)

    def test_nonsense_telemetry_is_swallowed_not_raised(self):
        self.runs.observe("pcr", "your SimpliAmp", True, "t", {"block_zones": "nonsense", "cover_c": "x"}, now=1.0)
        self.runs.observe("pcr", "your SimpliAmp", False, "", None, now=2.0)
        self.assertEqual(len(self.files(".json")), 1)        # it still produced a file set, with blanks

    def test_a_file_failure_is_logged_and_swallowed(self):
        bad = Path(self.dir.name) / "a-plain-file"          # DATA_DIR at a file: the run folder can't be made
        bad.write_text("x", encoding="utf-8")
        with mock.patch.object(config, "DATA_DIR", bad), self.assertLogs(runlog.log, level="ERROR"):
            self.runs.observe("pcr", "your SimpliAmp", True, "t", telemetry(), now=1.0)   # must not raise
        self.assertEqual(self.runs.open_runs(), {})          # nothing left open, the watcher was never troubled

    def test_the_off_switch(self):
        with mock.patch.dict("os.environ", {"PUCK_RUN_LOG": "0"}):
            self.assertFalse(runlog.on())
        for yes in ("1", "on", "true", "yes", "anything-else"):
            with mock.patch.dict("os.environ", {"PUCK_RUN_LOG": yes}):
                self.assertTrue(runlog.on())


class Hooked(quick.Case):
    """End to end: a real SimpliAmp adapter reading (telemetry on Reading.detail) through the real alert watcher's
    look(), against the pretend instrument. Proves simpliamp.status attaches telemetry and alerts.look records it."""

    async def asyncSetUp(self):
        self.block = FakeSimpliAmp(secret=SECRET)
        self.addCleanup(self.block.close)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.enterContext(mock.patch.object(config, "DATA_DIR", Path(self.dir.name)))
        self.enterContext(mock.patch.object(simpliamp, "LOOKS",
                          panel.Looks(lambda m: simpliamp._look(m, {"token": SECRET.decode()}))))
        self.enterContext(mock.patch.object(runlog, "RUNS", runlog.Runs()))   # the hook's recorder, fresh per test
        self.m = Machine(id="pcr", called="the cycler", kind="simpliamp", address=self.block.address,
                         scopes=("read", "act"))
        self.w = alerts.Watcher()

    async def status(self):
        return await simpliamp.SIMPLIAMP.status(self.m, {"token": SECRET.decode()})

    def run_dir(self):
        return Path(self.dir.name) / "machine-health" / "runs" / "pcr"

    def sets(self, ext):
        return sorted(self.run_dir().glob(f"*{ext}")) if self.run_dir().exists() else []

    async def test_the_watcher_logs_a_run_and_finishes_it_when_it_ends(self):
        self.block.fake_run("colony-3")
        r = await self.status()
        self.assertIsNotNone((r.detail or {}).get("telemetry"), "status attaches telemetry while a run is on")
        self.w.look({"pcr": (self.m, r)})
        self.w.look({"pcr": (self.m, await self.status())})      # a second look -> a second row
        csvs = self.sets(".csv")
        self.assertEqual(len(csvs), 1)
        with csvs[0].open(encoding="utf-8", newline="") as f:
            self.assertEqual(len(list(csv.DictReader(f))), 2)
        self.assertEqual(len(self.sets(".json")), 0, "no summary while the run is on")

        self.block.finish_now()                                  # the run ends; the machine is idle
        self.w.look({"pcr": (self.m, await self.status())})
        self.assertEqual(len(self.sets(".json")), 1, "the summary is written when the run ends")

    async def test_a_voice_look_does_not_record(self):
        # A reading taken straight from the adapter (as voice "how's the cycler?" does) is never given to the watcher,
        # so nothing is logged -- only the background watch (look) records.
        self.block.fake_run("colony-3")
        await self.status()
        await self.status()
        self.assertFalse(self.run_dir().exists(), "a voice look writes no run log")

    async def test_an_unreachable_look_mid_run_does_not_finish_the_run(self):
        self.block.fake_run("colony-3")
        self.w.look({"pcr": (self.m, await self.status())})      # a row logged
        self.w.look({"pcr": (self.m, None)})                     # now it can't be reached
        self.assertEqual(len(self.sets(".json")), 0, "an unreachable look never finishes a run")
        self.assertIn("pcr", runlog.RUNS.open_runs(), "the run stays open until it is seen idle, or shutdown")

    async def test_off_switch_records_nothing(self):
        self.enterContext(mock.patch.dict("os.environ", {"PUCK_RUN_LOG": "0"}))
        self.block.fake_run("colony-3")
        self.w.look({"pcr": (self.m, await self.status())})
        self.assertFalse(self.run_dir().exists(), "with PUCK_RUN_LOG=0 the watcher records nothing")


if __name__ == "__main__":
    unittest.main()
