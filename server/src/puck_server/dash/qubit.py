"""Qubit readings, from the .CSV a Qubit saves to its USB drive (Data, then the USB icon: the whole table unless lines
are picked). The Qubit 2.0 has no network, so its readings come to Puck the way you already take them off it: the
file, uploaded on the dashboard's Readings page (or POST /api/v1/readings/qubit/import).

Each reading becomes data/instruments/qubit/YYYY/YYYY-MM-DD/HHMMSS-<assay>-<key>.json, beside the NanoDrop's: what
the row said, every column of it kept as it was, and its concentration in ng/µL where the units allow. A Qubit saves
everything it still holds each time, so a reading already kept is never kept twice (the key is its own words).

The columns are found by name, as different Qubits and firmware write them ("Test Name" or "Name", "Qubit tube conc."
or "Concentration", "Original sample conc." or "Stock Conc."...): the manual shows the table, not its headers. A file
none of the names fit is refused, saying which headers it had.
"""

from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path

from .. import machines

MACHINE = "qubit"
MOST_ROWS = 2000
# (a column, by the words its header has): first match wins, header lower-cased, spaces squeezed, ® gone
COLUMNS = {
    "sample": (r"^(?:test |sample )?name$", r"^sample(?: id| name)?$", r"^id$"),
    "when": (r"^(?:test )?date ?(?:/|&|and)? ?time$", r"^date ?time$", r"^time ?stamp$", r"^test date$", r"^date$"),
    "time": (r"^(?:test )?time$",),
    "assay": (r"^assay(?: type| name)?$", r"^test(?: type)?$", r"^kit$"),
    "tube": (r"^qubit tube conc\.?$", r"^qubit conc\.?$", r"^concentration$", r"^conc\.?$", r"^tube conc\.?$",
             r"^qf value$"),
    "tube_units": (r"^qubit tube conc\.? units$", r"^units$"),
    "stock": (r"^original sample conc\.?$", r"^stock conc\.?$", r"^sample conc\.?$", r"^original conc\.?$"),
    "stock_units": (r"^original sample conc\.? units$", r"^stock conc\.? units$"),
    "volume": (r"^sample volume ?\(?(?:ul|µl|μl)\)?$", r"^sample volume$", r"^volume ?\(?(?:ul|µl|μl)\)?$"),
    "dilution": (r"^dilution factor$", r"^dilution$"),
}
# units -> how many ng/µL one is
TO_NG_UL = {"ng/µl": 1.0, "ng/ul": 1.0, "ug/ml": 1.0, "µg/ml": 1.0, "ng/ml": 0.001, "pg/µl": 0.001, "pg/ul": 0.001,
            "ug/ul": 1000.0, "µg/µl": 1000.0, "mg/ml": 1000.0}
FLAG = re.compile(r"out of range|too (?:low|high)|^[<>]|error|n/?a", re.I)
DATE_FORMATS = ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %I:%M %p",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y/%m/%d %H:%M:%S",
                "%m/%d/%y %H:%M:%S", "%m/%d/%y %H:%M", "%m/%d/%y %I:%M:%S %p", "%m/%d/%y %I:%M %p")
# "3/12/2026", "03-12-26": which of the first two is the month, the file's other lines have to show (_day_first).
_EITHER_WAY = re.compile(r"(\d{1,2})([/-])(\d{1,2})\2(\d{4}|\d{2})(?!\d)")


class Unreadable(ValueError):
    """The file isn't a Qubit's table: what it had instead, in a sentence."""


def root() -> Path:
    return machines.machines_file().with_name("instruments") / MACHINE


def _norm(header: str) -> str:
    return " ".join(header.replace("®", "").replace("\ufeff", "").strip().lower().split())


def _find(headers: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    normed = [_norm(h) for h in headers]
    for key, patterns in COLUMNS.items():
        for pattern in patterns:
            hit = next((i for i, h in enumerate(normed) if re.fullmatch(pattern, h) and i not in found.values()), None)
            if hit is not None:
                found[key] = hit
                break
    # Units that only say "Units", once after each concentration: the first after the tube's, the next after stock's.
    units = [i for i, h in enumerate(normed) if h == "units"]
    if units:
        if "tube" in found and found.get("tube_units") in (None, *units):
            after = [i for i in units if i > found["tube"]]
            if after:
                found["tube_units"] = after[0]
        if "stock" in found and "stock_units" not in found:
            after = [i for i in units if i > found["stock"]]
            if after:
                found["stock_units"] = after[0]
    return found


# A number only a decimal comma writes so ("0,523", "12,5", "1,2345": no thousands are), and one only a decimal point
# does ("0.523", "12.5", "1,234.5": no dotted thousands are).
_DECIMAL_COMMA = re.compile(r"-?(?:0,\d+|\d+,(?:\d{1,2}|\d{4,}))")
_DECIMAL_POINT = re.compile(r"-?(?:0\.\d+|\d+\.(?:\d{1,2}|\d{4,})|\d{1,3}(?:,\d{3})+\.\d+)")


def _comma_decimal(numbers: list[str], semicolons: bool) -> bool:
    """Whether a file's numbers have a decimal comma: in one whose columns are split by ";" (a spreadsheet's, where
    the comma is the decimal point), and in any other whose numbers include one only a decimal comma writes and none
    only a decimal point does. A spreadsheet in such a language saves "0,523" quoted in a file split by commas, or
    splits it by tabs: taken for thousands, 0,105 ng/µL was kept as 105, and "12,5" as nothing at all (the audit,
    2026-12-21)."""
    if semicolons:
        return True
    cells = [c.strip() for c in numbers]
    return any(_DECIMAL_COMMA.fullmatch(c) for c in cells) and not any(_DECIMAL_POINT.fullmatch(c) for c in cells)


def _number(cell: str, comma_decimal: bool = False) -> float | None:
    """A number as a spreadsheet wrote it: "1,234.5"; "12,5" in a file whose numbers have a decimal comma
    (_comma_decimal)."""
    t = cell.strip()
    if comma_decimal and "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", t):   # (thousands never begin "0,")
        t = t.replace(",", "")
    try:
        number = float(t)
    except ValueError:
        return None
    # ("NaN" and "1e999" are no amounts, and what isn't JSON to a browser: one of them, and no reading was listed)
    return number if math.isfinite(number) else None


def _units(text: str) -> str:
    return text.strip().lower().replace("\u03bc", "\u00b5").replace(" ", "")   # (Greek mu as the micro sign)


def _date(cells: list[str], cols: dict[str, int]) -> str:
    """A line's date and time, as it writes them."""
    text = cells[cols["when"]].strip() if "when" in cols and cols["when"] < len(cells) else ""
    if "time" in cols and cols["time"] < len(cells) and cells[cols["time"]].strip():
        text = f"{text} {cells[cols['time']].strip()}".strip()
    return re.sub(r"\s+", " ", text)


def _two_ways(text: str) -> re.Match | None:
    """A date whose first two numbers are the month and the day, or the day and the month. Not "26/12/13" in 2026: with
    two figures for the year, that is sooner the year first than the 26th of December 2013, and neither is guessed."""
    m, year = _EITHER_WAY.match(text), datetime.now().year % 100
    return m if m and (len(m[4]) == 4 or abs(int(m[4]) - year) <= abs(int(m[1]) - year)) else None


def _day_first(dates: dict[int, str]) -> tuple[bool, str]:
    """Whether a file's dates (by line) have the day before the month, settled once for all of them by the lines that
    show it, where one of the two is over 12. Line by line, a file's 13th of December was read right and its 3rd filed
    under March 12, and nothing said so (2026-12-22). When nothing shows it, or some lines show one and some the other,
    what could be either is read month first, and the sentence that comes with it says that."""
    written = {n: (m[0], int(m[1]), int(m[3])) for n, text in dates.items() if (m := _two_ways(text))}
    day_first = any(a > 12 >= b for _, a, b in written.values())
    month_first = any(b > 12 >= a for _, a, b in written.values())
    either = {n: w for n, w in written.items() if 1 <= w[1] <= 12 and 1 <= w[2] <= 12 and w[1] != w[2]}
    if day_first != month_first or not either:
        return day_first and not month_first, ""
    text, month, day = next(iter(either.values()))
    read = f"read month first, {text} as {calendar.month_name[month]} {day}"
    if not day_first:
        return False, f"Nothing in the file shows whether its dates have the month or the day first: {read}."
    lines = ", ".join(str(n) for n in list(either)[:8]) + (" and more" if len(either) > 8 else "")
    return False, f"Its dates are written both ways, so these could be either: {read} (lines: {lines})."


def _when(text: str, day_first: bool) -> datetime | None:
    if m := _two_ways(text):   # (month first from here on, unless only the other can be)
        month, day = (m[3], m[1]) if day_first or int(m[1]) > 12 else (m[1], m[3])
        text = f"{month}/{day}/{m[4]}{text[m.end():]}"
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:24] or "reading"


def parse(text: str) -> tuple[list[dict], list[str], list[str]]:
    """(readings, problems, headers) from a Qubit's CSV. Unreadable when nothing in it is a Qubit's table."""
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise Unreadable("the file is empty")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    except csv.Error as e:   # (a cell over 128 KB, say: it was a 500, "that went wrong")
        raise Unreadable(f"it isn't a table Puck can read ({e})") from None
    if not rows:
        raise Unreadable("the file has no rows")
    # (the header is the first row naming a concentration: a title line may come before it)
    head_at = next((i for i, r in enumerate(rows[:10]) if "tube" in _find(r) or "stock" in _find(r)), None)
    if head_at is None:
        raise Unreadable(f"no column of it names a concentration; its first row was: {', '.join(rows[0][:12])[:300]}")
    headers = [h.strip() for h in rows[head_at]]
    cols = _find(headers)
    if "when" not in cols:
        raise Unreadable(f"no column of it names a date; its headers: {', '.join(headers)[:300]}")
    body = rows[head_at + 1:MOST_ROWS + head_at + 1]
    comma = _comma_decimal([cells[cols[k]] for cells in body for k in ("tube", "stock", "volume", "dilution")
                            if k in cols and cols[k] < len(cells)], getattr(dialect, "delimiter", ",") == ";")
    columns: list[str] = []   # (each by a name of its own: of two that only say "Units", the second took the first's place)
    for i, h in enumerate(headers, start=1):
        columns.append(f"column {i}" if not h else f"{h} (column {i})" if h in columns else h)
    day_first, order = _day_first({n: _date(cells, cols) for n, cells in enumerate(body, start=head_at + 2)})
    out, problems = [], []
    for n, cells in enumerate(body, start=head_at + 2):
        cells = cells + [""] * (len(headers) - len(cells))
        when = _when(_date(cells, cols), day_first)
        if when is None:
            problems.append(f"line {n}: its date isn't one Puck can read ({cells[cols['when']][:40]!r})")
            continue
        get = lambda key: cells[cols[key]].strip() if key in cols else ""   # noqa: E731
        num = lambda key: _number(get(key), comma)   # noqa: E731
        tube, stock, volume = num("tube"), num("stock"), num("volume")
        flag = next((c for c in (get("tube"), get("stock")) if c and _number(c, comma) is None and FLAG.search(c)), "")
        unread = [c for c in (get("tube"), get("stock")) if re.search(r"\d", c) and _number(c, comma) is None
                  and not FLAG.search(c)]
        if unread:   # (kept, with no concentration: what the row said is in it)
            problems.append(f"line {n}: {unread[0][:40]!r} isn't a number Puck can read")
        # (a stock of 0 is one the Qubit didn't work out, as a blank one is: the tube's 200 µL over the sample's volume then,
        # as its calculator does)
        amount, units = stock or tube, get("stock_units" if stock else "tube_units")
        ng_ul, why = None, ""
        if amount is None:
            pass   # (nothing to work out: what the Qubit said instead is its flag, or a problem above)
        elif _units(units) not in TO_NG_UL:   # (kept without a word, it was "—" on the page and nobody knew why)
            why = f"{units[:20]!r} isn't a unit Puck knows" if units else "its concentration has no units"
        elif stock:
            ng_ul = stock * TO_NG_UL[_units(units)]
        elif volume:
            ng_ul = tube * TO_NG_UL[_units(units)] * 200.0 / volume
        else:
            why = "it has no sample volume, only what was in the Qubit's tube"
        if why and not unread:   # (one reason is enough)
            problems.append(f"line {n}: {why}, so it is kept without its ng/µL")
        assay = get("assay") or "Qubit"
        record = {"instrument": MACHINE, "sample": get("sample")[:40], "assay": assay[:40], "at": when.isoformat(),
                  "tube": {"value": tube, "units": get("tube_units")}, "stock": {"value": stock, "units": get("stock_units")},
                  "ng_ul": round(ng_ul, 4) if ng_ul is not None else None, "volume_ul": volume,
                  "dilution": num("dilution"), "flag": flag[:40],
                  "row": {h: cells[i][:80] for i, h in enumerate(columns)}}
        key = hashlib.sha256(json.dumps([record["at"], record["sample"], record["assay"], get("tube"), get("stock")],
                                        ensure_ascii=False).encode()).hexdigest()[:6]
        record["stem"] = f"{when:%H%M%S}-{_slug(assay)}-{key}"
        record["day"] = f"{when:%Y-%m-%d}"
        out.append(record)
    if not out and problems:
        raise Unreadable(problems[0])
    return out, [order, *problems] if order else problems, headers


def _without_its_amount(path: Path) -> bool:
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda _: None).get("ng_ul") is None
    except (OSError, ValueError, AttributeError):
        return True


def keep(records: list[dict], file_name: str = "") -> dict:
    """Keep what isn't kept yet: {added: [...], already: n}. One kept without its ng/µL (its units weren't read: the
    file was saved again by a spreadsheet) counts as not kept yet for the same reading with it: the right file was
    "already here" (2026-12-22)."""
    added, already = [], 0
    for r in records:
        folder = root() / r["day"][:4] / r["day"]
        path = folder / f"{r['stem']}.json"
        if path.exists() and not (r["ng_ul"] is not None and _without_its_amount(path)):
            already += 1
            continue
        folder.mkdir(parents=True, exist_ok=True)
        body = {k: v for k, v in r.items() if k not in ("stem", "day")}
        body.update(imported=datetime.now().isoformat(timespec="seconds"), file=file_name[:80])
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(body, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, path)
        added.append(r)
    return {"added": added, "already": already}


def _digits(x: float) -> str:
    """Three figures, or a whole number, never "1.08e+03": Puck read that back from the notebook as 3 (2026-12-22)."""
    return f"{x:.0f}" if abs(x) >= 100 else f"{x:.3g}"


def _strength(r: dict) -> str:
    """The sample's, as well as the row tells it. What was in the assay tube is said to be that: written down as the
    sample's, it was a hundred times too weak or more (2026-12-22)."""
    tube, stock = r["tube"], r["stock"]
    if r["ng_ul"] is not None:
        return f"{_digits(r['ng_ul'])} ng/µL"
    if r["flag"]:
        return r["flag"]
    if stock["value"]:   # (units Puck doesn't know: as the Qubit wrote them)
        return f"{_digits(stock['value'])} {stock['units'] or 'with no units'}"
    if tube["value"] is not None:
        return f"{_digits(tube['value'])} {tube['units'] or 'with no units'} in the assay tube"
    return "no concentration Puck can read"


def notebook_text(added: list[dict], file_name: str) -> str:
    def one(r: dict) -> str:
        value = _strength(r)
        name = f"{r['sample']}, " if r["sample"] else ""
        return f"{name}{r['assay']}: {value} ({r['at'][:16].replace('T', ' at ')})"   # (without "at", said "14 to 03")
    shown = "; ".join(one(r) for r in added[:10])
    more = f"; and {len(added) - 10} more" if len(added) > 10 else ""
    return (f"Qubit readings taken off its USB drive{f' ({file_name})' if file_name else ''}, {len(added)} new: "
            f"{shown}{more}.")
