"""Instrument readings on the dashboard. The Qubit's come in from its own CSV export (qubit.py: no spectrum, a
concentration from fluorescence). The NanoDrop's, as machines/nanodrop.py keeps each one -- a summary
(data/instruments/<machine>/YYYY/YYYY-MM-DD/HHMMSS-<kind>.json) beside the whole spectrum in raw counts (.csv).
A reading is a record: nothing measured is ever changed here, only what its sample is called, which a reading taken out
loud doesn't know. The spectrum drawn is worked out from the raw file the way the watch's card is (nanodrop.curve_of),
so what the page shows can always be worked out again from what was measured."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from aiohttp import web

from .. import machines, notebook
from ..machines import assays, nanodrop, panel
from . import Refused, _body, _day, look, route

log = logging.getLogger(__name__)

STEM = re.compile(r"(\d{2})(\d{2})(\d{2})-([a-z0-9][a-z0-9-]{0,40})")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MOST = 1000            # readings listed at most (newest first)
WIDE_NM = (220, 750)   # the whole lit range, every 2 nm, for "the whole spectrum"
MARKS = {"protein": [260, 280], "cells": [600]}   # what a spectrum's chart marks, where it isn't a nucleic acid's three
SCANS = ("cells", "uvvis")                        # kinds whose curve is the whole range


def root() -> Path:
    return machines.machines_file().with_name("instruments")


def kept(path: Path):
    """What a reading's file says. NaN in one, as the Qubit's cells came in until 2026-12-22, is no number: JSON has no
    word for it, and with one such reading the page couldn't read the list of any."""
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None)


def _number(v) -> float | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _brief(machine: str, day: str, stem: str, s: dict) -> dict:
    m = STEM.fullmatch(stem)
    # (the moment, beside the day and the time that are shown: a page opened in another time zone took those for its own, and a
    # reading of just now was "in 5 h" there, 2026-12-31)
    measured = look.in_full(f"{day}T{m[1]}:{m[2]}:{m[3]}") if m else ""
    if s.get("instrument") == "qubit":
        flag = str(s.get("flag") or "")
        return {"id": f"{machine}/{day}/{stem}", "machine": machine, "instrument": "qubit", "day": day,
                "time": f"{m[1]}:{m[2]}:{m[3]}" if m else "", "measured": measured, "kind": str(s.get("assay") or "Qubit")[:40],
                "sample": str(s.get("sample") or "")[:40], "ng_ul": s.get("ng_ul"), "r280": None, "r230": None,
                "a260_10mm": None, "read_at": "", "notes": [flag] if flag else [], "corrected": None,
                "tube": s.get("tube") if isinstance(s.get("tube"), dict) else None,
                "stock": s.get("stock") if isinstance(s.get("stock"), dict) else None}
    read_at = s.get("read_at") or (f"{s['path_mm']:g} mm" if isinstance(s.get("path_mm"), (int, float)) else "")
    at = s.get("at_10mm") if isinstance(s.get("at_10mm"), dict) else {}
    return {"id": f"{machine}/{day}/{stem}", "machine": machine, "instrument": "nanodrop", "day": day,
            "time": f"{m[1]}:{m[2]}:{m[3]}" if m else "", "measured": measured, "kind": s.get("kind") or (m[4] if m else ""),
            "sample": str(s.get("sample") or "")[:panel.TEXT_MOST], "buffer": str(s.get("buffer") or "")[:panel.TEXT_MOST],
            # (a protein's, a culture's: its own number and unit. A full spectrum has none, but what it was read at)
            "label": str(s.get("label") or "")[:60], "value": _number(s.get("value")), "unit": str(s.get("unit") or "")[:20],
            "at": {str(w)[:8]: _number(v) for w, v in list(at.items())[:panel.NUMBERS_MOST]},
            "ng_ul": s.get("ng_ul"), "r280": s.get("r280"), "r230": s.get("r230"), "a260_10mm": s.get("a260_10mm"),
            "read_at": read_at, "notes": [str(n) for n in s.get("notes") or []][:3],
            "corrected": s.get("corrected") if isinstance(s.get("corrected"), dict) else None}


def listing(machine: str = "") -> list[dict]:
    """Every reading kept, newest first."""
    out = []
    base = root()
    if not base.is_dir():
        return out
    for mdir in base.iterdir():
        if not mdir.is_dir() or not machines.ID.fullmatch(mdir.name) or (machine and mdir.name != machine):
            continue
        for f in mdir.glob("[0-9][0-9][0-9][0-9]/*/*.json"):
            day = f.parent.name
            if not DAY.fullmatch(day) or f.parent.parent.name != day[:4] or not STEM.fullmatch(f.stem):
                continue
            try:
                s = kept(f)
            except (OSError, ValueError):
                continue
            if isinstance(s, dict):
                out.append(_brief(mdir.name, day, f.stem, s))
    out.sort(key=lambda r: (r["day"], r["time"]), reverse=True)
    return out[:MOST]


def _files(machine: str, day: str, stem: str) -> tuple[Path, Path]:
    if not machines.ID.fullmatch(machine):
        raise Refused(400, "not a machine's id")
    _day(day)
    if not STEM.fullmatch(stem):
        raise Refused(400, "a reading is HHMMSS-kind")
    folder = root() / machine / day[:4] / day
    return folder / f"{stem}.json", folder / f"{stem}.csv"


def spectrum(csv_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(nm, absorbance at the instrument's path) by pixel, from a reading's raw file."""
    nm, a = [], []
    with open(csv_path, encoding="utf-8") as f:
        head = f.readline().strip().split(",")
        try:
            at_nm, at_a = head.index("nm"), head.index("absorbance_instrument_path")
        except ValueError:
            raise Refused(500, "that reading's spectrum file isn't one Puck wrote") from None
        for line in f:
            cells = line.split(",")
            try:
                nm.append(float(cells[at_nm]))
                a.append(float(cells[at_a]))
            except (IndexError, ValueError):
                continue
    if len(nm) != nanodrop.PIXELS:
        raise Refused(500, "that reading's spectrum is incomplete")
    return np.array(nm), np.array(a)


def _curves(s: dict, nm: np.ndarray, a: np.ndarray, path: float) -> dict:
    """What there is to draw of a reading: 220-350 nm for a nucleic acid or a protein, everything for a culture or a full
    spectrum; the baseline each of them takes off; and straight across the pixels the lamp had filled to the top."""
    lit = slice(nanodrop.FIRST_LIT, nanodrop.PIXELS - 1)
    good = np.ones(nm.shape, dtype=bool)
    for run in s.get("too_bright") or []:
        if isinstance(run, list) and len(run) == 2 and all(isinstance(v, int) for v in run):
            good[max(0, run[0]):max(0, run[1] + 1)] = False
    kind = s.get("kind")
    base_nm = _number(s.get("base_nm")) if kind in SCANS else nanodrop.BASELINE_NM
    base = 0.0
    if base_nm is not None:
        base = assays.value_at(nm[lit], a[lit], good[lit], base_nm, nanodrop.WINDOW_NM) or 0.0
    whole = lambda step: {"x0": WIDE_NM[0], "dx": step, "y": assays.curve_of(   # noqa: E731
        nm[lit], a[lit], good[lit], path, base, *WIDE_NM, float(step))}
    marks = [round(float(w)) for w in s.get("at_10mm") or {}] if kind == "uvvis" else MARKS.get(kind, [230, 260, 280])
    if kind in SCANS:
        return {"curve": whole(1), "wide": None, "marks": marks}
    return {"curve": {"x0": nanodrop.CURVE_NM[0], "dx": 1, "y": nanodrop.curve_of(nm, a, path)}, "wide": whole(2),
            "marks": marks}


def reading(machine: str, day: str, stem: str) -> dict:
    jf, cf = _files(machine, day, stem)
    try:
        s = kept(jf)
    except FileNotFoundError:
        raise Refused(404, "no such reading") from None
    except (OSError, ValueError):
        raise Refused(500, "that reading's summary can't be read") from None
    if not isinstance(s, dict):
        raise Refused(500, "that reading's summary can't be read")
    s.update({k: look.in_full(s[k]) for k in ("at", "imported") if k in s})
    out = _brief(machine, day, stem, s)
    if out["instrument"] == "qubit":   # (no spectrum: what the Qubit's row said, every column of it)
        out.update(summary={k: v for k, v in s.items() if k != "instrument"}, curve=None, wide=None, csv=None)
        return out
    path = s.get("path_mm")
    path = float(path) if isinstance(path, (int, float)) and path > 0 else nanodrop.RELEASED_PATH_MM
    try:
        nm, a = spectrum(cf)
    except FileNotFoundError:
        raise Refused(404, "that reading's spectrum wasn't kept") from None
    out.update(path_mm=path, summary={k: v for k, v in s.items() if k != "machine"}, **_curves(s, nm, a, path),
               csv=f"/api/v1/readings/{machine}/{day}/{stem}/csv")
    return out


def name_it(machine: str, day: str, stem: str, sample: str) -> dict:
    """What a reading's sample is called, from now on ("": nothing): in its summary, and in the notebook's entry for it.
    Nothing that was measured is touched."""
    jf, _ = _files(machine, day, stem)
    try:
        s = kept(jf)
    except FileNotFoundError:
        raise Refused(404, "no such reading") from None
    except (OSError, ValueError):
        raise Refused(500, "that reading's summary can't be read") from None
    if not isinstance(s, dict):
        raise Refused(500, "that reading's summary can't be read")
    if s.get("instrument") == "qubit":
        raise Refused(409, "a Qubit's samples are named on the Qubit")
    was = str(s.get("sample") or "")
    s = {k: v for k, v in s.items() if k != "sample"}
    if sample:
        s = {"kind": s.pop("kind", ""), "sample": sample, **s}
    tmp = jf.with_name(f".{jf.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, jf)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise Refused(500, f"it couldn't be written ({type(e).__name__})") from None
    return {"reading": _brief(machine, day, stem, s), "notebook": was != sample and _in_the_notebook(s, machine, day, stem, was,
                                                                                                   sample)}


def _in_the_notebook(s: dict, machine: str, day: str, stem: str, was: str, sample: str) -> bool:
    """The same in the notebook's entry for that reading, the entry as it was kept in its history. False where there is
    none to be found, or it has been rewritten since: then it stays as they have it."""
    here = f"Spectrum: instruments/{machine}/{day[:4]}/{day}/{stem}.csv"
    label = str(s.get("label") or nanodrop.SHORT.get(s.get("kind"), ""))
    old, new = (f", {x}" if x else "" for x in (was, sample))
    for d in (date.fromisoformat(day), date.fromisoformat(day) + timedelta(days=1)):   # (measured just before midnight)
        path = notebook.day_of(d)
        try:
            e = next((e for e in notebook.read_day(path)[1] if here in e.text), None)
            if e is None:
                continue
            if not label or f"{old}, {label}" not in e.text:
                return False
            notebook.change_entry(path, e.index, e.sha, e.text.replace(f"{old}, {label}", f"{new}, {label}", 1))
            return True
        except (OSError, ValueError, notebook.Changed, notebook.Unreadable) as err:
            if not isinstance(err, FileNotFoundError):
                log.warning("dashboard: a reading's name wasn't put in its notebook entry: %s", type(err).__name__)
    return False


@route("GET", "/api/v1/readings", "Instrument readings, newest first (the NanoDrop's): ?machine= for one. Each: id, "
                                  "when, kind, what its sample is called, ng/µL and ratios of a nucleic acid (value and "
                                  "unit of anything else), the path it was read at, notes.")
async def readings_list(request, who):
    machine = request.query.get("machine", "")
    if machine and not machines.ID.fullmatch(machine):
        raise Refused(400, "not a machine's id")
    found = await asyncio.to_thread(listing, machine)
    return {"readings": found, "machines": sorted({r["machine"] for r in found})}


@route("GET", "/api/v1/readings/{machine}/{day}/{stem}", "One reading: its summary, and its spectrum to draw "
                                                         "(absorbance at 10 mm, baseline at 340 nm off; 220-350 nm, "
                                                         "and the whole lit range).")
async def readings_one(request, who):
    i = request.match_info
    return await asyncio.to_thread(reading, i["machine"], i["day"], i["stem"])


@route("POST", "/api/v1/readings/{machine}/{day}/{stem}/sample", "What a reading's sample is called: {sample: \"prep 3\"}, "
                                                                "or \"\" for nothing. In the notebook's entry for it too, "
                                                                "the entry as it was kept in its history. What was "
                                                                "measured is never changed.", writes=True)
async def readings_name(request, who):
    i, given = request.match_info, (await _body(request)).get("sample")
    try:
        sample = panel.settled(panel.Field("sample", "Sample"), given)
    except panel.Bad as e:
        raise Refused(400, str(e)) from None
    return await asyncio.to_thread(name_it, i["machine"], i["day"], i["stem"], sample)


@route("GET", "/api/v1/readings/{machine}/{day}/{stem}/csv", "One reading's whole spectrum as measured: raw counts "
                                                             "of the blank, the sample and their darks, by pixel.")
async def readings_csv(request, who):
    i = request.match_info
    _, cf = _files(i["machine"], i["day"], i["stem"])
    try:
        body = await asyncio.to_thread(cf.read_bytes)
    except FileNotFoundError:
        raise Refused(404, "that reading's spectrum wasn't kept") from None
    name = f"{i['machine']}-{i['day']}-{i['stem']}.csv"
    return web.Response(body=body, content_type="text/csv", charset="utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store",
                                 "X-Content-Type-Options": "nosniff"})


@route("POST", "/api/v1/readings/qubit/import", "Qubit readings from the CSV it saves to its USB drive: {csv: the "
                                                "file's text, name: its file name}. Only the readings not kept "
                                                "already are added (it saves all it holds each time); the import goes "
                                                "in the notebook.", writes=True)
async def readings_qubit_import(request, who):
    from . import qubit
    body = await _body(request)
    text, name = body.get("csv"), body.get("name", "")
    if not isinstance(text, str) or not text.strip() or not isinstance(name, str):
        raise Refused(400, "csv: the file's text, and name: its file name")
    # (a file's name, on one line: it is written into the notebook's entry, which took any length and line breaks --
    # the audit, 2026-12-21)
    name = " ".join(name.split())[:80]
    try:
        records, problems, headers = await asyncio.to_thread(qubit.parse, text)
    except qubit.Unreadable as e:
        raise Refused(422, f"That isn't a Qubit's table that Puck can read: {e}.")
    kept = await asyncio.to_thread(qubit.keep, records, name)
    if kept["added"]:
        try:
            await asyncio.to_thread(notebook.add_entry, qubit.notebook_text(kept["added"], name))
        except (OSError, ValueError) as e:
            problems.append(f"the import wasn't written in the notebook: {type(e).__name__}")
    return {"added": len(kept["added"]), "already": kept["already"], "problems": problems[:20], "headers": headers,
            "readings": [_brief(qubit.MACHINE, r["day"], r["stem"], r) for r in kept["added"]][:200]}
