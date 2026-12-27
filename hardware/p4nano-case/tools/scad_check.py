#!/usr/bin/env python3
"""scad_check.py: prove an OpenSCAD model does what it claims - builds, refuses bad sizes, fits, and the checks can see.

One case:
    scad_check.py MODEL.scad --expect EXPECT [-D 'part="hub"' -D wall=2 ...]
A table of cases (run in parallel; this is the regression suite):
    scad_check.py --cases cases.tsv [-j 8]

EXPECT is one of
    ok               builds a non-empty solid with no WARNING or ERROR       (ok:pieces=3  - and exactly 3 solids)
    fail:TEXT        stops with an ERROR or failed assert whose text contains TEXT  (prove each guard fires)
    warn:TEXT        builds, and the log (echo or warning) contains TEXT    (pin an echoed number: warn:sleeve 23.1)
    empty            builds to nothing or to zero volume                     (a fit check: these two must not touch)
    solid            builds to more than 0.01 mm3                            (its control: pushed past the slack, they
                                                                              must touch - or the check is blind)

cases.tsv: one case per line, TAB-separated: EXPECT, MODEL (relative to the .tsv), OpenSCAD arguments (shell-quoted,
exactly as on a command line; strings need both quote levels: -D 'part="hub"'). Lines starting with # are comments.

    ok              hub.scad        -D 'part="hub"'
    ok:pieces=4     hub.scad        -D 'part="plate"'
    fail:bore       hub.scad        -D 'part="hub"' -D bore=3
    empty           hub.scad        -D 'part="chk_seated"'
    solid           hub.scad        -D 'part="chk_pushed"'

Why every "empty" needs a "solid" partner: a check that cuts the wrong thing, or reads a crashed build as nothing,
reports 0 mm3 forever. A control that must come out non-empty is the only proof the check can see at all.
Any WARNING fails ok/empty/solid: OpenSCAD only warns about a misspelt variable, and then quietly uses undef.
Exit status 1 if any case fails.
"""
import argparse
import concurrent.futures as cf
import os
import shlex
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshlib import load, shells, volume  # noqa: E402
from openscad_cli import is_empty, problems, run_scad  # noqa: E402

SOLID = 0.01   # mm3: more than this is "touching"


def parse_args(argstr):
    """OpenSCAD arguments from a shell-quoted string: -D pairs become defines, anything else passes through."""
    toks, defines, extra = shlex.split(argstr or ""), [], []
    i = 0
    while i < len(toks):
        if toks[i] == "-D" and i + 1 < len(toks):
            defines.append(toks[i + 1])
            i += 2
        elif toks[i].startswith("-D") and len(toks[i]) > 2:
            defines.append(toks[i][2:])
            i += 1
        else:
            extra.append(toks[i])
            i += 1
    return defines, extra


def run_case(expect, model, defines, extra=()):
    """Returns (passed, detail)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out.stl")
        try:
            rc, log = run_scad(model, out, defines, list(extra) + ["--export-format", "binstl"])
        except Exception as e:
            return False, f"could not run OpenSCAD: {e}"
        bad = problems(log)
        empty = is_empty(log)
        T = load(out) if os.path.exists(out) and os.path.getsize(out) > 84 else None
        vol = abs(volume(T)) if T is not None and len(T) else 0.0
        kind, _, arg = expect.partition(":")
        if kind == "fail":
            hit = (rc != 0 or any(l.startswith("ERROR") for l in bad)) and arg.lower() in log.lower()
            first = next((l for l in bad if l.startswith("ERROR")), "built without an error")
            return hit, ("refused: " if hit else "") + first[:160]
        if kind == "warn":
            ok = rc == 0 and arg.lower() in log.lower()
            return ok, ("found" if ok else f"no '{arg}' in the log") + (f"; {bad[0][:120]}" if bad and not ok else "")
        real_bad = [l for l in bad if "top level object is empty" not in l.lower()]
        if real_bad:
            return False, real_bad[0][:160]
        if kind == "ok":
            if T is None or len(T) == 0:
                return False, "built nothing" if not empty else "the result is empty"
            n = len(shells(T))
            if arg.startswith("pieces="):
                want = int(arg.split("=", 1)[1])
                return n == want, f"{n} solid(s), {vol:.1f} mm3" + ("" if n == want else f", wanted {want}")
            return True, f"{n} solid(s), {vol:.1f} mm3"
        if kind == "empty":
            if rc != 0 and not empty:
                return False, "the build failed, which is not the same as empty"
            return vol < 1e-6, f"{vol:.4g} mm3"
        if kind == "solid":
            if rc != 0 and not empty:
                return False, "the build failed"
            return vol > SOLID, f"{vol:.4g} mm3" + ("" if vol > SOLID else ": the check is blind")
        return False, f"unknown expectation '{expect}'"


def run_table(path, jobs):
    base = os.path.dirname(os.path.abspath(path))
    rows = []
    for n, line in enumerate(open(path), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 2:
            print(f"FAIL  {path}:{n}: needs EXPECT<TAB>MODEL[<TAB>ARGS]")
            rows.append(None)
            continue
        rows.append((cols[0].strip(), cols[1].strip(), cols[2] if len(cols) > 2 else ""))
    todo = [r for r in rows if r]
    with cf.ThreadPoolExecutor(max_workers=jobs) as ex:
        futs = [ex.submit(run_case, e, os.path.join(base, m), *parse_args(a)) for e, m, a in todo]
        results = [f.result() for f in futs]
    fails = sum(1 for r in rows if r is None)
    for (e, m, a), (ok, detail) in zip(todo, results):
        fails += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {e:<28} {m} {a}".rstrip() + f"   [{detail}]")
    print(f"== {len(todo) - fails + sum(1 for r in rows if r is None)} passed, {fails} failed")
    return fails == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], add_help=True)
    ap.add_argument("model", nargs="?")
    ap.add_argument("--expect")
    ap.add_argument("--cases")
    ap.add_argument("-D", action="append", default=[], dest="defines", metavar="NAME=VALUE")
    ap.add_argument("-j", type=int, default=os.cpu_count() or 4)
    a = ap.parse_args()
    if a.cases:
        sys.exit(0 if run_table(a.cases, a.j) else 1)
    if not (a.model and a.expect):
        print(__doc__)
        sys.exit(2)
    ok, detail = run_case(a.expect, a.model, a.defines)
    print(f"{'PASS' if ok else 'FAIL'}  {a.expect}  {a.model} {' '.join('-D ' + d for d in a.defines)}   [{detail}]")
    sys.exit(0 if ok else 1)
