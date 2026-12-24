"""What else a NanoDrop's spectrum says: how much protein (280 nm), how dense a culture (600 nm), any wavelengths at all.

The nucleic acids are in nanodrop.py (analyse). These are the ND-1000's other modules that need no standard curve, as its
own user manual has them ("Protein A280", "Cell Cultures", "UV-Vis"):

    protein     mg/mL = A280 x 10 / E1%, the baseline at 340 nm off. E1% is the absorbance of a 1% (10 mg/mL) solution
                over 10 mm: 6.7 for BSA, 13.7 for IgG, 26.4 for lysozyme, 10 for "1 Abs = 1 mg/mL", or your protein's own
    cells       the light a culture scatters away at 600 nm: no baseline is taken off, there is nowhere it doesn't
                scatter. The manual shows it over 1 mm as it is; here it is over 10 mm, as a cuvette would have it, and
                "values may not be exactly 10 fold different, as readings are dependent on both the optics of a specific
                spectrophotometer as well as the cell type in suspension"
    uvvis       220 to 750 nm, read at the wavelengths asked for, with no baseline, the one at 340 nm, or the lowest
                point between 400 and 700 nm (the manual's "Normalize")

Everything is at 10 mm, like the rest of what Puck says. The lamp's brightest line, at 484 nm, fills the detector even at
the fewest flashes there are, so the pixels around it can't be read: a curve is drawn across them, and a wavelength asked
for in there gets no number.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

A280, A600 = 280.0, 600.0
# (id, as it is called, E1% at 280 nm: the ND-1000's user manual, section 8)
PROTEINS = {"1abs": ("1 Abs = 1 mg/mL", 10.0), "bsa": ("BSA", 6.7), "igg": ("IgG", 13.7), "lysozyme": ("lysozyme", 26.4)}
E1_RANGE = (0.5, 200.0)        # what an E1% typed in may be
SCAN_NM = (220, 750)           # the manual's range for UV-Vis
LOWEST_NM = (400.0, 700.0)     # where its "Normalize" looks for the lowest point
LEAST_PROTEIN = 0.067          # A280 over 10 mm: 0.10 mg/mL of BSA, the least the manual gives the ND-1000 for protein
MUCH_260 = 1.0                 # 260 over 280 of a protein above this: there is nucleic acid in it (a pure one has 0.6)
PEAKS_MOST = 5
PEAK_LEAST = 0.05              # a bump lower than this over 10 mm is noise...
PEAK_SHARE = 0.03              # ...or lower than this share of the whole curve's height...
PEAK_STANDS = 3.0              # ...or than so many times what the curve scatters by around it
PEAK_OVER, SCATTER_OVER = 9, 41   # nm: what a peak is looked for in the mean of, and how far around it that scatter is taken
# The mean range of n readings over their standard deviation: how much single flashes differ, out of the widest two
D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847, 9: 2.970, 10: 3.078}


@dataclass
class Spectral:
    """A reading of one of these kinds, as nanodrop.Result is of a nucleic acid."""
    kind: str                                    # protein, cells, uvvis
    label: str                                   # "protein (BSA)", "cells", "UV-Vis"
    value: float | None                          # what it comes to, where it comes to one number
    unit: str
    at: dict[float, float | None]                # the absorbance over 10 mm at each wavelength read (None: not to be had)
    curve: list[float]
    curve_nm: tuple[int, int]                    # from x0, every dx
    marks: list[float]
    base_nm: float | None = None                 # the baseline that was taken off, if one was
    path_mm: float = 1.0
    short: bool = False
    r280: float | None = None                    # 260 over 280
    give: float | None = None                    # give or take this much, in its own unit
    least: float | None = None                   # less than this is nothing that can be measured
    peaks: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def readable(nm: np.ndarray, *full: np.ndarray | None) -> np.ndarray:
    """The pixels that can be read: those that no scan filled to the top, nor the ones beside them."""
    bad = np.zeros(nm.shape, dtype=bool)
    for f in full:
        if f is not None and f.shape == nm.shape:
            bad |= f
    return ~(bad | np.roll(bad, 1) | np.roll(bad, -1))


def value_at(nm: np.ndarray, a: np.ndarray, good: np.ndarray, where: float, window: float) -> float | None:
    """The absorbance at this wavelength, averaged over the window: None where most of that can't be read."""
    near = np.abs(nm - where) <= window
    use = near & good & np.isfinite(a)
    if not np.any(near) or np.count_nonzero(use) * 2 <= np.count_nonzero(near):
        return None
    return float(np.mean(a[use]))


def give_or_take(*spreads: tuple[float, int]) -> float:
    """How far off an absorbance may be from the flashes alone, two standard errors, at the instrument's own path. A
    flash is brighter or dimmer than the one before by a percent or two at every wavelength at once: a baseline takes
    that off, and where there is none, as with cells, it stays in. (spread, scans) of the blank and of the sample."""
    total = 0.0
    for spread, scans in spreads:
        if scans > 1:
            total += (spread / D2.get(scans, 3.1)) ** 2 / scans
    return 2 * 0.4343 * float(np.sqrt(total))


def _mean_over(y: np.ndarray, n: int) -> np.ndarray:
    ones = np.ones(n)
    return np.convolve(y, ones, "same") / np.convolve(np.ones(len(y)), ones, "same")


def peaks_of(x: np.ndarray, y: np.ndarray) -> list[float]:
    """Where a curve, a point for every nm, has its peaks: each higher than its surroundings by more than noise, the
    highest few, in order. Looked for in the mean over a few nm, and held against how much the curve scatters just there:
    where the lamp is dim, single points of plain water are 0.04 apart, and it had four "peaks" (the review of
    2026-12-23)."""
    if len(y) < SCATTER_OVER:
        return []
    raw, y = y, _mean_over(y, PEAK_OVER)
    scatter = np.sqrt(_mean_over((raw - y) ** 2, SCATTER_OVER))
    height = float(np.max(y) - np.min(y))
    found = []
    for i in range(1, len(y) - 1):
        if not (y[i] > y[i - 1] and y[i] >= y[i + 1]):
            continue
        sides = []
        for step in (-1, 1):   # (down to the lowest point before the curve is higher than here, each way)
            j, low = i, float(y[i])
            while 0 <= j + step < len(y) and y[j + step] <= y[i]:
                j += step
                low = min(low, float(y[j]))
            sides.append(low)
        rise = float(y[i]) - max(sides)
        if rise >= max(PEAK_LEAST, PEAK_SHARE * height, PEAK_STANDS * float(scatter[i])):
            found.append((rise, float(x[i])))
    return sorted(x for _, x in sorted(found, reverse=True)[:PEAKS_MOST])


def curve_of(nm: np.ndarray, a: np.ndarray, good: np.ndarray, path_mm: float, base: float, lo: float, hi: float,
             step: float = 1.0) -> list[float]:
    """The curve to draw, over 10 mm, from lo to hi: across the pixels that can't be read it goes straight."""
    use = good & np.isfinite(a)
    if int(np.count_nonzero(use)) < 10:
        return []
    smooth = np.convolve(a[use], np.ones(5) / 5, mode="same")   # (for the picture only)
    grid = np.arange(lo, hi + step / 2, step, dtype=float)
    return [round(float(v), 4) for v in (10.0 / path_mm) * (np.interp(grid, nm[use], smooth) - base)]


SATURATED = "The detector was saturated where I read it, so I don't trust that reading."
TOO_STRONG = "That's more than the NanoDrop reads well: dilute it ten times and measure again."
LIGHTER = "It read lighter than the blank: blank again with the same buffer."


def protein(nm: np.ndarray, a: np.ndarray, good: np.ndarray, which: str, e1: float, path_mm: float, *, window: float,
            too_strong: float, base_nm: float = 340.0) -> Spectral:
    """nm and a: the lit pixels, the absorbance at the instrument's own path. e1: the protein's own E1% for "own"."""
    called, its = PROTEINS.get(which, (f"E1% {e1:g}", e1))
    scale, base = 10.0 / path_mm, value_at(nm, a, good, base_nm, window) or 0.0
    raw = {w: value_at(nm, a, good, w, window) for w in (260.0, A280)}
    over = {w: None if v is None else scale * (v - base) for w, v in raw.items()}
    a280, a260, notes = over[A280], over[260.0], []
    ratio = a260 / a280 if a280 is not None and a260 is not None and a280 > 0.005 * scale else None
    if a280 is None:
        notes.append(SATURATED)
    elif raw[A280] - base > too_strong:
        notes.append(TOO_STRONG)
    elif a280 < -0.02 * scale:
        notes.append(LIGHTER)
    elif a280 < LEAST_PROTEIN:
        notes.append("That's at the bottom of what the NanoDrop can measure.")
    elif ratio is not None and ratio > MUCH_260:
        notes.append("260 over 280 is high for a protein: is there nucleic acid in it?")
    # ("1 Abs = 1 mg/mL" is no protein's name)
    label = "protein" if which == "1abs" else f"protein ({called})"
    return Spectral("protein", label, None if a280 is None else a280 * 10.0 / its, "mg/mL", {A280: a280, 260.0: a260},
                    curve_of(nm, a, good, path_mm, base, 220, 350), (220, 1), [260, 280], base_nm=base_nm,
                    path_mm=path_mm, r280=ratio, least=LEAST_PROTEIN * 10.0 / its, notes=notes)


def cells(nm: np.ndarray, a: np.ndarray, good: np.ndarray, path_mm: float, *, window: float, too_strong: float,
          spreads: tuple[tuple[float, int], ...]) -> Spectral:
    """A culture's density, as the light it scatters away at 600 nm."""
    scale, raw, notes = 10.0 / path_mm, value_at(nm, a, good, A600, window), []
    od = None if raw is None else scale * raw
    give = scale * give_or_take(*spreads)
    least = max(0.05, give)
    if od is None:
        notes.append(SATURATED)
    elif raw > too_strong:
        notes.append(TOO_STRONG)
    elif od < -max(0.1, give):
        notes.append(LIGHTER)
    elif od < least:
        notes.append("That's at the bottom of what a millimeter of culture can show: a cuvette would say more.")
    return Spectral("cells", "cells", od, "OD600", {A600: od}, curve_of(nm, a, good, path_mm, 0.0, 250, 700), (250, 1),
                    [600], path_mm=path_mm, give=give, least=least, notes=notes)


def uvvis(nm: np.ndarray, a: np.ndarray, good: np.ndarray, at: tuple[float, ...], base: str, path_mm: float, *,
          window: float, too_strong: float, lit: np.ndarray) -> Spectral:
    """Any wavelengths. base: "none", "340" or "lowest". lit: the pixels where the blank had light enough for a peak to
    be one."""
    scale, base_nm, off, notes = 10.0 / path_mm, None, 0.0, []
    if base == "340":
        base_nm, off = 340.0, value_at(nm, a, good, 340.0, window) or 0.0
    elif base == "lowest":
        where = np.arange(LOWEST_NM[0], LOWEST_NM[1] + 0.5)
        seen = [(v, float(w)) for w in where if (v := value_at(nm, a, good, float(w), window)) is not None]
        if seen:
            off, base_nm = min(seen)
    raw = {w: value_at(nm, a, good, w, window) for w in at}
    # (its baseline too: taken where a sample lets nothing through, it moves every number there is)
    if off > too_strong or any(v is not None and v - off > too_strong for v in raw.values()):
        notes.append(TOO_STRONG)
    if dim := [w for w in at if float(np.interp(w, nm, lit.astype(float))) < 0.5]:
        notes.append(f"There is little of its lamp's light at {', '.join(f'{w:g}' for w in dim)} nanometers, so that is "
                     "a rough number.")
    curve = curve_of(nm, a, good, path_mm, off, *SCAN_NM)
    grid = np.arange(SCAN_NM[0], SCAN_NM[1] + 1, dtype=float)
    enough = np.interp(grid, nm, lit.astype(float)) > 0.99
    found = peaks_of(grid[enough], np.array(curve)[enough]) if curve and np.count_nonzero(enough) > 10 else []
    return Spectral("uvvis", "UV-Vis", None, "", {w: None if v is None else scale * (v - off) for w, v in raw.items()},
                    curve, (SCAN_NM[0], 1), list(at), base_nm=base_nm, path_mm=path_mm, peaks=found, notes=notes)


def said(r: Spectral) -> list[str]:
    """In sentences, as the nucleic acids are said (nanodrop.said)."""
    lines = []
    if r.value is not None and r.least is not None and r.value < r.least:   # (never "-0.02 milligrams")
        what = "milligrams per milliliter" if r.kind == "protein" else "OD at 600 nanometers"
        least = f"{r.least:.2f}" if r.least >= 0.1 or r.kind == "cells" else f"{float(f'{r.least:.1g}'):g}"
        return [f"Nothing measurable: under {least} {what}."] + [n for n in r.notes if "bottom of what" not in n][:1]
    if r.kind == "protein" and r.value is not None:
        lines.append(f"{amount(r)} milligrams per milliliter of {r.label}.")
        if r.r280 is not None:
            lines.append(f"260 over 280 is {r.r280:.2f}.")
    elif r.kind == "cells" and r.value is not None:
        lines.append(f"OD {amount(r)} at 600 nanometers" + (f", give or take {r.give:.2f}." if r.give else "."))
    else:
        for w, v in r.at.items():
            lines.append(f"{w:g} nanometers: " + (f"{v:.3f}." if v is not None else "too bright for the detector, so I "
                                                                                    "can't read it there."))
        if r.peaks:
            lines.append("Highest at " + ", ".join(f"{p:.0f}" for p in r.peaks) + " nanometers.")
    return lines + r.notes[:2]


def amount(r: Spectral) -> str:
    v = r.value or 0.0
    # (a protein that takes several times the light most do can be measured far below 0.1 mg/mL)
    fine = abs(v) < 0.1 and r.least is not None and r.least < 0.02
    places = 0 if abs(v) >= 100 else 1 if abs(v) >= 20 else 3 if fine else 2
    return f"{round(v, places) + 0.0:.{places}f}"   # (+ 0.0: never "-0.00")


def rows(r: Spectral) -> list[list[str]]:
    """Beside the number: every wavelength that was read, and what is worked out from them."""
    out = [["260/280", f"{r.r280:.2f}"]] if r.r280 is not None else []
    if r.give:
        out.append(["give or take", f"{r.give:.2f}"])
    out += [[f"A{w:g}", f"{v:.3f}" if v is not None else "too bright"] for w, v in r.at.items()]
    if r.peaks:
        out.append(["peaks", ", ".join(f"{p:.0f} nm" for p in r.peaks)])
    return out


def notebook_text(r: Spectral, read_at: str) -> str:
    """What stands in the notebook after the machine's name and the sample's."""
    more = "; ".join(f"{name} {value}" for name, value in rows(r))
    what = f"{r.label}: {amount(r)} {r.unit}" if r.value is not None else r.label
    text = f"{what} ({more})" if more and r.value is not None else f"{what}: {more}" if more else what
    base = f", baseline at {r.base_nm:g} nm off" if r.base_nm else ""
    return f"{text}. Absorbances at 10 mm{base}, read at {read_at}" + ("" if not r.notes else f". {r.notes[0]}")
