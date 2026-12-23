"""Instrument readings on the dashboard. The Qubit's come in from its own CSV export (qubit.py: no spectrum, a
concentration from fluorescence). The NanoDrop's, as machines/nanodrop.py keeps each one -- a summary
(data/instruments/<machine>/YYYY/YYYY-MM-DD/HHMMSS-<kind>.json) beside the whole spectrum in raw counts (.csv).
Read only: a reading is a record. The spectrum drawn is worked out from the raw file the way the watch's card is
(nanodrop.curve_of), so what the page shows can always be worked out again from what was measured."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import numpy as np
from aiohttp import web

from .. import machines
from ..machines import nanodrop
from . import Refused, _day, look, route

STEM = re.compile(r"(\d{2})(\d{2})(\d{2})-([a-z0-9][a-z0-9-]{0,40})")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MOST = 1000            # readings listed at most (newest first)
WIDE_NM = (220, 750)   # the whole lit range, every 2 nm, for "the whole spectrum"


def root() -> Path:
    return machines.machines_file().with_name("instruments")


def kept(path: Path):
    """What a reading's file says. NaN in one, as the Qubit's cells came in until 2026-12-22, is no number: JSON has no
    word for it, and with one such reading the page couldn't read the list of any."""
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None)


def _brief(machine: str, day: str, stem: str, s: dict) -> dict:
    m = STEM.fullmatch(stem)
    if s.get("instrument") == "qubit":
        flag = str(s.get("flag") or "")
        return {"id": f"{machine}/{day}/{stem}", "machine": machine, "instrument": "qubit", "day": day,
                "time": f"{m[1]}:{m[2]}:{m[3]}" if m else "", "kind": str(s.get("assay") or "Qubit")[:40],
                "sample": str(s.get("sample") or "")[:40], "ng_ul": s.get("ng_ul"), "r280": None, "r230": None,
                "a260_10mm": None, "read_at": "", "notes": [flag] if flag else [], "corrected": None,
                "tube": s.get("tube") if isinstance(s.get("tube"), dict) else None,
                "stock": s.get("stock") if isinstance(s.get("stock"), dict) else None}
    read_at = s.get("read_at") or (f"{s['path_mm']:g} mm" if isinstance(s.get("path_mm"), (int, float)) else "")
    return {"id": f"{machine}/{day}/{stem}", "machine": machine, "instrument": "nanodrop", "day": day,
            "time": f"{m[1]}:{m[2]}:{m[3]}" if m else "", "kind": s.get("kind") or (m[4] if m else ""),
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
    out.update(path_mm=path, summary={k: v for k, v in s.items() if k != "machine"},
               curve={"x0": nanodrop.CURVE_NM[0], "dx": 1, "y": nanodrop.curve_of(nm, a, path)},
               wide={"x0": WIDE_NM[0], "dx": 2, "y": nanodrop.curve_of(nm, a, path, *WIDE_NM, 2.0)},
               csv=f"/api/v1/readings/{machine}/{day}/{stem}/csv")
    return out


@route("GET", "/api/v1/readings", "Instrument readings, newest first (the NanoDrop's): ?machine= for one. Each: id, "
                                  "when, kind, ng/µL, ratios, the path it was read at, notes.")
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
    from . import _body, qubit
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
        from .. import notebook
        try:
            await asyncio.to_thread(notebook.add_entry, qubit.notebook_text(kept["added"], name))
        except (OSError, ValueError) as e:
            problems.append(f"the import wasn't written in the notebook: {type(e).__name__}")
    return {"added": len(kept["added"]), "already": kept["already"], "problems": problems[:20], "headers": headers,
            "readings": [_brief(qubit.MACHINE, r["day"], r["stem"], r) for r in kept["added"]][:200]}
