"""openscad_cli.py: find OpenSCAD and run it the way the other scripts need it.

    from openscad_cli import openscad, run_scad

OpenSCAD is taken from $OPENSCAD, else `openscad` on PATH. A build that can use the Manifold backend (any nightly
from 2023 on; the 2021.01 release cannot) gets it: it is often 10-100x faster on CSG-heavy parts.
"""
import functools
import os
import re
import shutil
import subprocess


@functools.lru_cache(maxsize=None)
def openscad():
    exe = os.environ.get("OPENSCAD") or shutil.which("openscad")
    if not exe:
        raise FileNotFoundError("OpenSCAD not found: install a recent nightly (https://openscad.org/downloads.html, "
                                "'Development Snapshots') or set $OPENSCAD to its path")
    return exe


@functools.lru_cache(maxsize=None)
def has_manifold():
    try:
        out = subprocess.run([openscad(), "--help"], capture_output=True, text=True, timeout=60)
        return "manifold" in (out.stdout + out.stderr).lower()
    except Exception:
        return False


def run_scad(model, out_path, defines=(), extra=(), cwd=None, timeout=900):
    """Render `model` to `out_path`. defines: list of 'name=value' strings (as for -D). Returns (rc, log text).

    The model is run from its own folder, so its include/use/import paths resolve as they do for its author.
    """
    model = os.path.abspath(model)
    cmd = [openscad()]
    if has_manifold():
        cmd.append("--backend=manifold")
    for d in defines:
        cmd += ["-D", d]
    cmd += list(extra) + ["-o", os.path.abspath(out_path), os.path.basename(model)]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd or os.path.dirname(model), timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def problems(log):
    """Lines that make a build untrustworthy: any WARNING or ERROR (a misspelt variable is only a WARNING, and the
    model then quietly uses undef)."""
    return [l for l in log.splitlines() if re.match(r"^(WARNING|ERROR)", l)]


def is_empty(log):
    return "top level object is empty" in log.lower() or "current top level object is empty" in log.lower()


def echoes(log):
    return re.findall(r'ECHO: "(.*)"', log)
