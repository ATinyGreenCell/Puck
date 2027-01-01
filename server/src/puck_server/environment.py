"""Two environments: Puck's own, for what is typed on the box (box/bin), and theirs, for what that runs.

Puck itself has its settings from systemd, out of puck.env. `build` and `swap` read that file here, and what they run gets the
environment that they were started with, and nothing else. A shell did that for them until 2026-12-31, and changed it: a test run
with PYTHONWARNINGS=error passed under `build`, because Puck's settings have a PYTHONWARNINGS too.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

HOME = Path(__file__).resolve().parents[3]   # (/data/puck on a box)


def ours() -> None:
    """Puck's settings, before anything else of Puck is loaded. Others of such names don't count: a PUCK_DATA_DIR that they have
    set for a test is no other Puck."""
    for name in [n for n in os.environ if n.startswith("PUCK_")]:
        del os.environ[name]
    try:
        text = (HOME / "puck.env").read_text(encoding="utf-8")
        said = {name: " ".join(shlex.split(value)) for name, value in re.findall(r"^\s*(?:export\s+)?(\w+)=(.*)$", text, re.M)}
    except (OSError, ValueError):   # (none, or a quote that has no end)
        return
    os.environ.update(said)


def theirs() -> dict[str, str]:
    """The environment that this was started with. (os.environ has more: LC_CTYPE, which Python sets where no language is, and
    what Puck sets for itself.)"""
    try:
        with open("/proc/self/environ", "rb") as f:
            all_of_it = f.read()
    except OSError:
        return dict(os.environ)
    out: dict[str, str] = {}
    for one in all_of_it.split(b"\0"):
        name, is_one, value = one.partition(b"=")
        if name and is_one:
            out.setdefault(os.fsdecode(name), os.fsdecode(value))
    return out
