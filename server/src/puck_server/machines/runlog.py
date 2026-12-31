"""A health record of each thermal-cycler run: the block, sample and cover temperatures and where the run is up to,
written down as the run goes, so a run can be looked back on and drift, a slow zone or a cold lid be seen across runs.

Puck already keeps occasional diagnostics snapshots (machines/health.py); this is the continuous record *during* a run.
It is written by the alert watcher, which already looks at each cycler every WATCH_BUSY_S while a run is on (alerts.look):
nobody asks for it, it just records as part of Puck's normal watching. One set of files per run, under
<data>/machine-health/runs/<machine>/:

    <YYYYMMDD-HHMMSS>-<title>.csv    one row per look: the time, how far the run is, and every temperature
    <YYYYMMDD-HHMMSS>-<title>.json   written when the run ends: when it ran, how it ended, and the run's extremes

The CSV is opened when a run is first seen going, a row is appended and flushed at every look, and the JSON summary is
written when the run is next seen no longer going (or at shutdown, finalize_all). Because every row is flushed as it is
written, an abrupt stop loses at most the JSON summary -- which is only ever a digest of the CSV.

A run of ten or more digits in any stored string is masked (health._redact -- the same mask the diagnostics log uses):
an instrument's full serial number is nobody else's business, and it can ride along in a run title or an OS string.
Nothing here ever raises into the watcher: a value it could not read is left blank, and any file trouble is logged and
swallowed -- a health record is never worth a missed alert.

Off with PUCK_RUN_LOG=0 (on by default for cyclers, like the printer alerts' PUCK_PRINTER_ALERTS).
"""

from __future__ import annotations

import csv
import json
import logging
import os
import re
import time
from pathlib import Path

from .. import config
from .health import _redact   # the same 10+-digit serial mask the diagnostics log uses: never store an unredacted one

log = logging.getLogger(__name__)

ON_KEY = "PUCK_RUN_LOG"

# The CSV's columns, in order. block_z1..z3 and sample_z1..z3 are the block's and the sample probe's three zones each;
# cover_c is the single cover reading. on/set are whether the block and cover are actively held, and at what target.
COLUMNS = ("at", "elapsed_s", "state", "mode", "stage", "cycle", "step", "title",
           "block_z1", "block_z2", "block_z3", "sample_z1", "sample_z2", "sample_z3",
           "cover_c", "block_on", "block_set", "cover_on", "cover_set", "remaining_s")

_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")


def on() -> bool:
    """Whether the run log is kept. On unless PUCK_RUN_LOG says otherwise (the dashboard's settings, like the alerts)."""
    return os.environ.get(ON_KEY, "1").strip().lower() not in ("0", "off", "false", "no")


def _safe(text: str, fallback: str) -> str:
    """A machine id or run title made into a filename piece: the serial masked first, then anything but letters, digits
    and _.- turned to '-'. Never empty, never longer than 48."""
    cleaned = _UNSAFE.sub("-", _redact(str(text or "")).strip()).strip("-._")
    return (cleaned or fallback)[:48]


def _at(now: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))


def _f(value):
    """A number for the CSV/summary, rounded, or "" where there is none -- a value it could not read is left blank."""
    try:
        return "" if value is None else round(float(value), 3)
    except (TypeError, ValueError):
        return ""


def _i(value):
    try:
        return "" if value is None else int(value)
    except (TypeError, ValueError):
        return ""


def _flag(value):
    """A yes/no telemetry flag for the CSV: 1, 0, or "" when it is not known."""
    return "" if value is None else (1 if value else 0)


def _zones(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


class _Open:
    """One run being recorded: its two files, when it began, the last run position seen, and the extremes so far (kept
    as rows come, so the summary needs no re-read of the CSV)."""

    def __init__(self, csv_path: Path, json_path: Path, mid: str, machine: str, title: str, started: float) -> None:
        self.csv_path, self.json_path = csv_path, json_path
        self.mid, self.machine, self.title, self.started = mid, machine, title, started
        self.rows = 0
        self.block_min = self.block_max = self.cover_max = None
        self.worst_spread = 0.0
        self.last = {"stage": "", "cycle": "", "step": "", "remaining_s": ""}


class Runs:
    """Keeps a file set open per machine while a run is on: it is started on the first look that is running and finished
    on the first look that is no longer running (or at shutdown, finalize_all). Pure of the watcher -- it is told a
    telemetry dict, whether a run is on, and the run's title, and it writes; it never reaches back for a reading, and it
    never raises into the caller."""

    def __init__(self) -> None:
        self._open: dict[str, _Open] = {}

    def observe(self, mid: str, machine: str, running: bool, title: str, telemetry: dict | None,
                *, now: float | None = None) -> None:
        """One look at a cycler, from the watcher. running: a run is on. title: its run title, said (spaces, not the
        underscores the machine stores). telemetry: the temperatures and run position (simpliamp.status attaches it
        while a run is on), or None when the driver surfaced none. Starts the files on the first running look that has
        telemetry, appends a row each running look, and finishes the files on the first look that is not running."""
        now = time.time() if now is None else now
        try:
            if running:
                if telemetry:
                    self._row(mid, machine, title or "", telemetry, now)
            else:
                self._finish(mid, now, "ended")
        except Exception:  # noqa: BLE001 -- a health record is never worth a missed alert
            log.exception("run log: couldn't record %s", mid)

    def finalize_all(self, *, now: float | None = None) -> None:
        """Write the summary for every run still open: at shutdown, so a run going when Puck stops is not left without
        one. The CSV is whole regardless (every row was flushed); only the summary would otherwise be missing."""
        now = time.time() if now is None else now
        for mid in list(self._open):
            try:
                self._finish(mid, now, "unfinished (Puck stopped)")
            except Exception:  # noqa: BLE001
                log.exception("run log: couldn't finalize %s", mid)

    def open_runs(self) -> dict[str, Path]:
        """The CSV path of each run being recorded now (for the dashboard/tests). A copy: the caller can't disturb it."""
        return {mid: run.csv_path for mid, run in self._open.items()}

    # ---- the writing ----

    def _row(self, mid: str, machine: str, title: str, telemetry: dict, now: float) -> None:
        run = self._open.get(mid) or self._start(mid, machine, title, now)
        if run is None:
            return
        bz, sz = _zones(telemetry.get("block_zones")), _zones(telemetry.get("sample_zones"))
        row = {
            "at": _at(now),
            "elapsed_s": _f(telemetry.get("elapsed_s")),
            "state": _redact(str(telemetry.get("state") or "")),
            "mode": _redact(str(telemetry.get("mode") or "")),
            "stage": _i(telemetry.get("stage")),
            "cycle": _i(telemetry.get("cycle")),
            "step": _i(telemetry.get("step")),
            "title": _redact(title),
            "block_z1": _f(bz[0] if len(bz) > 0 else None),
            "block_z2": _f(bz[1] if len(bz) > 1 else None),
            "block_z3": _f(bz[2] if len(bz) > 2 else None),
            "sample_z1": _f(sz[0] if len(sz) > 0 else None),
            "sample_z2": _f(sz[1] if len(sz) > 1 else None),
            "sample_z3": _f(sz[2] if len(sz) > 2 else None),
            "cover_c": _f(telemetry.get("cover_c")),
            "block_on": _flag(telemetry.get("block_on")),
            "block_set": _f(telemetry.get("block_set")),
            "cover_on": _flag(telemetry.get("cover_on")),
            "cover_set": _f(telemetry.get("cover_set")),
            "remaining_s": _f(telemetry.get("remaining_s")),
        }
        with run.csv_path.open("a", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow([row[c] for c in COLUMNS])
            f.flush()
        run.rows += 1
        self._track(run, row)

    @staticmethod
    def _track(run: _Open, row: dict) -> None:
        """Carry the run's extremes and last position forward from this row, so the summary is ready without a re-read."""
        block = [v for v in (row["block_z1"], row["block_z2"], row["block_z3"]) if isinstance(v, (int, float))]
        if block:
            mean = sum(block) / len(block)
            run.block_min = mean if run.block_min is None else min(run.block_min, mean)
            run.block_max = mean if run.block_max is None else max(run.block_max, mean)
            run.worst_spread = max(run.worst_spread, max(block) - min(block))
        if isinstance(row["cover_c"], (int, float)):
            run.cover_max = row["cover_c"] if run.cover_max is None else max(run.cover_max, row["cover_c"])
        run.last = {k: row[k] for k in ("stage", "cycle", "step", "remaining_s")}

    def _start(self, mid: str, machine: str, title: str, now: float) -> _Open | None:
        folder = config.DATA_DIR / "machine-health" / "runs" / _safe(mid, "machine")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        base = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{_safe(title, 'run')}"
        csv_path = _free(folder, base, ".csv")
        with csv_path.open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(COLUMNS)
            f.flush()
        run = _Open(csv_path, csv_path.with_suffix(".json"), mid, _redact(str(machine or "")), title, now)
        self._open[mid] = run
        log.info("run log: recording %s to %s", mid, csv_path.name)
        return run

    def _finish(self, mid: str, now: float, how: str) -> None:
        run = self._open.pop(mid, None)
        if run is None:
            return
        summary = {
            "machine": run.machine,
            "mid": mid,
            "title": _redact(run.title),
            "started": _at(run.started),
            "ended": _at(now),
            "how_it_ended": how,
            "samples": run.rows,                          # how many looks were recorded through the run
            "duration_s": round(max(0.0, now - run.started), 1),
            "block_c": {"min": _none(run.block_min), "max": _none(run.block_max)},
            "worst_zone_spread_c": round(run.worst_spread, 3),
            "cover_c_max": _none(run.cover_max),
            "ended_at": run.last,                         # the last run position seen (stage/cycle/step/remaining_s)
            "csv": run.csv_path.name,
        }
        _write_json(run.json_path, summary)
        log.info("run log: finished %s (%s, %d rows)", mid, how, run.rows)


def _none(value):
    """A tracked extreme for the summary: its rounded value, or None where nothing was ever read."""
    return None if value is None else round(float(value), 3)


def _free(folder: Path, base: str, ext: str) -> Path:
    """A path that is not taken: two runs starting in the same second under the same name don't share one file."""
    path = folder / f"{base}{ext}"
    n = 2
    while path.exists():
        path, n = folder / f"{base}-{n}{ext}", n + 1
    return path


def _write_json(path: Path, data: dict) -> None:
    """Write the summary through a temporary file and an atomic rename, so a crash mid-write can't leave half a one."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


RUNS = Runs()   # the watcher's one recorder (alerts.look); tests patch this with a fresh Runs()
