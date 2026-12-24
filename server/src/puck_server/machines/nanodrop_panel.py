"""The NanoDrop's tab on the dashboard: everything it can do (nanodrop.py), and how it is. What holds for every machine's
tab -- who may, one at a time, stopping -- is in panel.py."""

from __future__ import annotations

import time
from datetime import datetime

from . import Machine, Reading, assays, nanodrop, panel
from .nanodrop import NANODROP, Ask
from .panel import Choice, Control, Field, Live

WHAT = (Choice("dsdna", "dsDNA", "50 ng/µL for an A260 of 1"), Choice("rna", "RNA", "40 ng/µL for an A260 of 1"),
        Choice("ssdna", "ssDNA", "33 ng/µL for an A260 of 1"),
        Choice("other", "Other nucleic acid", "with a factor of your own"),
        Choice("protein", "Protein", "from its absorbance at 280 nm"),
        Choice("cells", "Cells", "a culture's OD600, as a cuvette would have it"),
        Choice("uvvis", "UV-Vis", "220 to 750 nm, read at any wavelengths"))
PROTEIN = (*(Choice(k, called, f"E1% {e1:g}") for k, (called, e1) in assays.PROTEINS.items()),
           Choice("own", "Its own E1%", "the absorbance of a 1% solution over 10 mm"))
PATHS = (Choice("auto", "By itself", "1 mm, and the short path where that is too strong for it"),
         Choice("1mm", "1 mm", "for the faint: half the flashes"),
         Choice("short", "Short path", "for the strong: half the flashes"))
BASES = (Choice("none", "None"), Choice("340", "At 340 nm"), Choice("lowest", "Lowest from 400 to 700 nm"))
_ANYWAY = Field("anyway", "Although the arm looks up", "switch", value=False, hidden=True)

CONTROLS = (
    Control("blank", "Blank", "The buffer alone, the arm down on it. It is read at both paths, with 20 flashes of the lamp "
                              "(up to 50 as it grows dim), and is good for half an hour.",
            (Field("buffer", "Buffer", hint="water, TE, SM…"), _ANYWAY), main=True),
    Control("measure", "Measure", "The sample, the arm down on it: 10 flashes of the lamp (15 once it is dim), and as many "
                                  "again where the short path is read as well.",
            (Field("what", "As", "choice", WHAT, "dsdna"),
             Field("factor", "ng/µL for an A260 of 1", "number", value=50, low=nanodrop.FACTOR_RANGE[0],
                   high=nanodrop.FACTOR_RANGE[1], when=("what", ("other",))),
             Field("protein", "Which protein", "choice", PROTEIN, "1abs", when=("what", ("protein",))),
             Field("e1", "E1% at 280 nm", "number", value=10, low=assays.E1_RANGE[0], high=assays.E1_RANGE[1],
                   when=("protein", ("own",))),
             Field("at", "Wavelengths", "numbers", value=nanodrop.SCAN_AT, low=assays.SCAN_NM[0], high=assays.SCAN_NM[1],
                   unit="nm", when=("what", ("uvvis",))),
             Field("base", "Baseline", "choice", BASES, "none", when=("what", ("uvvis",))),
             Field("sample", "Sample", hint="prep 1", counts_up=True),
             Field("path", "Path", "choice", PATHS, "auto",
                   when=("what", tuple(c.id for c in WHAT if c.id != "cells"))),
             _ANYWAY), main=True),
    Control("clean", "Is it clean?", "The same buffer again, the arm down on it: whatever is left on the pedestals shows. "
                                     "20 flashes (30 once the lamp is dim).", (_ANYWAY,), press="Check"),
    Control("look", "Look, with its lamp out", "What light reaches the detector by itself (the room's, when the arm is up), "
                                               "and what the instrument says of itself. No flashes.", press="Look"),
    Control("press", "Press the arm", "Its magnet pulls the arm down on the drop, and lets it up again. No flashes.",
            press="Press"),
)


def _span(s: float) -> str:
    return f"{s * 1000:.0f} ms" if s < 1 else f"{s:.1f} s" if s < 120 else f"{s / 60:.0f} min"


def _day(at: float) -> str:
    return f"{datetime.fromtimestamp(at):%-d %b %Y}"


class _Panel(panel.Panel):
    controls = CONTROLS
    longest_s = NANODROP.ACT_S

    # -- how it is --

    def live(self, m: Machine) -> Live:
        lamp, trouble = NANODROP.reached(m)
        b = NANODROP._last_blank(m)
        out = Live(here=not trouble, trouble=trouble, readings=True)
        out.chips.append(("not reached" if trouble else f"on {NANODROP._where(m)}", "bad" if trouble else ""))
        left = 0.0
        if b is None:
            out.chips.append(("not blanked yet", "warn"))
        else:
            on = f" on {b.buffer}" if b.buffer else ""
            left = nanodrop.BLANK_FOR_S - (time.time() - b.at)
            if b.fresh:
                out.chips.append((f"blanked{on}, good for {max(1, round(left / 60))} min", "" if left > 300 else "warn"))
            else:
                out.chips.append(("the last blank is too old", "warn"))
        if lamp is not None and lamp.get("stuck"):
            out.chips.append(("lamp lit, and it won't go out", "bad"))
            out.trouble = nanodrop.LAMP_ALERT
        elif lamp is not None:
            words, how = {1: ("lamp lit", "warn"), 0: ("lamp out", "")}.get(lamp.get("lit"), ("lamp: it doesn't say", "warn"))
            out.chips.append((words, how))
        ratios = NANODROP.ratios(m)
        if len(ratios) < nanodrop.RATIOS_TRUSTED:
            out.chips.append((f"short path measured on {len(ratios)} of {nanodrop.RATIOS_TRUSTED} samples", "off"))
        if b is None or not b.fresh:
            out.why_not = {c: "Blank it first." for c in ("measure", "clean")}
        out.facts = [self._lamp(m, lamp), self._paths(m, ratios), self._instrument(m)]
        return out

    def _lamp(self, m: Machine, lamp: dict | None) -> dict:
        record, blanks = nanodrop.lamp_record(m), [b for b in NANODROP.blank_history(m) if _bright(b)]
        rows = []
        if record["total_s"] > 0:
            n = nanodrop.flashes_for(record["total_s"], record["times"])
            rows += [["flashes so far", f"about {n:,}"], ["lit in all", _span(record["total_s"])]]
            if record["since"]:
                rows.append(["counted since", _day(record["since"])])
            if record["found_lit"]:
                rows.append(["found lit by something else", f"{record['found_lit']} times"])
        if record["last_out"]:
            ago = time.time() - record["last_out"]
            rows.append(["last seen out", "just now" if ago < 90 else f"{datetime.fromtimestamp(record['last_out']):%-d %b %H:%M}"])
        out = {"title": "Its lamp", "rows": rows,
               "lines": ["It is next to impossible to replace, so it is lit only inside a measurement, for hundredths of a "
                         "second" + (", and the stick puts it out whatever happens to Puck." if m.address.startswith("stick:")
                                     else ".")]}
        if blanks:
            seen = [_bright(b) for b in blanks]
            rows.append(["brightness", f"{seen[-1]:.0f} counts at the last blank"])
            if len(seen) > 1:
                rows.append(["beside the first blank kept", f"{100 * seen[-1] / seen[0]:.0f}%"])
                out["dots"] = {"y": [round(v) for v in seen], "label": "its light at each blank, 260 nm", "unit": "counts"}
        return out

    def _paths(self, m: Machine, ratios: list[float]) -> dict:
        need = nanodrop.RATIOS_TRUSTED - len(ratios)
        ratio = NANODROP.ratio(m)
        rows = [["long", "1 mm: what the rest is held against"],
                ["short", f"{nanodrop.RELEASED_PATH_MM / ratio:.3f} mm" + (", as Thermo gives it" if need > 0 else
                                                                         f", measured on {len(ratios)} samples")]]
        if ratios:
            rows.append(["long over short", ", ".join(f"{r:.2f}" for r in ratios[-6:])])
        lines = [f"{need} more sample{'s' if need > 1 else ''} of about 150 to 500 ng/µL will measure the short path on "
                 "this instrument. Until then a strong sample's number could be out by a tenth."] if need > 0 else []
        return {"title": "Its two paths", "rows": rows, "lines": lines}

    def _instrument(self, m: Machine) -> dict:
        about, rows = NANODROP.about(m), []
        if m.address.startswith("stick:"):
            from .sticks import HUB
            conn = HUB.live(m.address.split(":", 1)[1])
            rows.append(["on", NANODROP._where(m) + (f", {conn.fw}" if conn is not None and conn.fw else "")])
        else:
            rows.append(["on", "Puck's own USB"])
        rows.append(["USB", str(m.extra.get("usb") or f"{nanodrop.VID:04x}:{nanodrop.PID:04x}")])
        nm = about.get("nm")
        if isinstance(nm, list) and len(nm) == 2:
            rows.append(["sees", f"{nm[0]:.0f} to {nm[1]:.0f} nm, in {nanodrop.PIXELS} steps"])
        for key, name in (("grating_filter_slit", "grating, filter, slit"), ("detector", "detector"),
                          ("order", "order of its calibration"), ("stray_light", "stray light")):
            if about.get(key):
                rows.append([name, str(about[key])[:60]])
        return {"title": "The instrument", "rows": rows,
                "lines": [] if about else ["Look once with its lamp out, and it says what it is."]}

    # -- what is asked of it --

    def do(self, m: Machine, key: dict, control: str, values: dict, job: panel.Job) -> Reading:
        v = dict(values)
        careful = not v.pop("anyway", False)
        if control == "measure":
            job.label = f"Measuring {next(c.label for c in WHAT if c.id == v['what'])}"
        return NANODROP.do(m, Ask(control, careful=careful, **v), job)


def _bright(blank: dict) -> float:
    """How much light a blank had at 260 nm over 1 mm, with the fewest flashes: the same way every time."""
    first = blank.get("first")
    return float(first[0]) if isinstance(first, list) and first and isinstance(first[0], (int, float)) else 0.0


PANEL = _Panel()
