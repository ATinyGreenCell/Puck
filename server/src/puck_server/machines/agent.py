#!/usr/bin/env python3
"""Puck's agent on one of your computers: the named things Puck may ask here, and nothing else -- never a shell.

    ~/.local/share/puck-agent/puck-agent      this file, copied there by tools/puck-enroll-computer
    ~/.ssh/authorized_keys                    restrict,command="python3 -I .../puck-agent --name NAME --scopes read"
                                              ssh-ed25519 ... puck (the one line that lets Puck in, and only to this)
    ~/.local/share/puck-agent/calls.log       every call: when, what was asked, whether it was allowed

sshd runs this as the only command Puck's key may run, whatever Puck asks for. What it asked comes in
$SSH_ORIGINAL_COMMAND, and must be one word, the name of an action its scopes allow:

    status     (read)  up for how long, how busy, memory, disks, the graphics card, temperatures, failed services

Anything else -- a shell, a file, an argument, an action outside its scopes -- is refused and written down. A call
that can't be written down in calls.log (a full disk, a log that isn't a file any more) is refused too. Nothing
of what is on the computer's disks is read: numbers, and the names of services that failed. To let Puck in no more,
delete its line from ~/.ssh/authorized_keys.

The machine Puck runs on reads itself with status() too (machines/computers.py). Standard library only, and no
import of Puck's: this file has to run alone, on any computer with Python 3.8 or newer.
"""

import argparse
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

ACTIONS = {"status": "read"}
LOG = os.path.expanduser("~/.local/share/puck-agent/calls.log")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(65536)
    except OSError:
        return ""


def _run(args: list, timeout: float = 3.0):
    """What a command says; None if it couldn't be asked, or didn't answer in time."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def status() -> dict:
    """How this computer is: numbers, and the names of services that failed."""
    out = {"hostname": socket.gethostname().split(".")[0]}
    up = _read("/proc/uptime").split()
    if up:
        out["uptime_s"] = int(float(up[0]))
    try:
        out["load"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        pass
    out["cpus"] = os.cpu_count() or 1
    mem = dict(re.findall(r"^(\w+):\s+(\d+) kB", _read("/proc/meminfo"), re.M))
    if "MemTotal" in mem:
        out["mem_total_kb"] = int(mem["MemTotal"])
        out["mem_available_kb"] = int(mem.get("MemAvailable", mem.get("MemFree", 0)))
    disks, seen = [], set()
    for path in ("/", os.path.expanduser("~"), "/data"):
        try:
            st = os.stat(path)
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        if st.st_dev in seen:
            continue
        seen.add(st.st_dev)
        disks.append({"path": path if path != os.path.expanduser("~") else "home", "total": usage.total,
                      "free": usage.free})
    out["disks"] = disks
    temps = []
    for zone in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        value = _read(zone).strip()
        if value.lstrip("-").isdigit() and 0 < int(value) < 150000:
            temps.append(int(value) / 1000)
    if temps:
        out["temp_c"] = round(max(temps), 1)
    gpus = []
    if shutil.which("nvidia-smi"):
        said = _run(["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                     "--format=csv,noheader,nounits"]) or ""
        for line in said.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 5:
                try:
                    gpus.append({"name": parts[0][:40], "temp": int(parts[1]), "util": int(parts[2]),
                                 "mem_used": int(parts[3]), "mem_total": int(parts[4])})
                except ValueError:
                    continue
    out["gpus"] = gpus
    for bat in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        capacity = _read(f"{bat}/capacity").strip()
        if capacity.isdigit():
            out["battery"] = {"percent": int(capacity), "status": _read(f"{bat}/status").strip().lower()[:20]}
            break
    failed, asked = [], False
    if shutil.which("systemctl"):
        for scope in ([], ["--user"]):
            said = _run(["systemctl", *scope, "--failed", "--no-legend", "--plain"])
            if not scope:
                asked = said is not None
            for line in (said or "").splitlines():
                unit = line.split()[0] if line.split() else ""
                # (a service, not the leftovers of one-off commands: systemd-run's run-p123-i456 units, and scopes)
                if re.fullmatch(r"[\w@.:-]{1,80}", unit) and not unit.startswith("run-") \
                        and not unit.endswith(".scope"):
                    failed.append(unit)
    out["failed"] = failed[:10]
    if not asked:   # (no list is not "none": a stalled disk, no systemd, and Puck said that nothing had failed)
        out["failed_unknown"] = True
    return out


def _log(asked: str, allowed: bool) -> bool:
    """The call, written down: True once it is in calls.log. (Closing the file is part of writing it: a full disk
    says so there.)"""
    try:
        os.makedirs(os.path.dirname(LOG), mode=0o700, exist_ok=True)
        what = asked if allowed else f"refused ({len(asked)} characters)"
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what}\n")
    except OSError:
        return False
    return True


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="puck-agent")
    p.add_argument("--name", default="")
    p.add_argument("--scopes", default="read")
    args = p.parse_args(argv)
    scopes = set(args.scopes.split(","))
    asked = os.environ.get("SSH_ORIGINAL_COMMAND", "").strip()
    allowed = re.fullmatch(r"[a-z]{1,20}", asked) is not None and ACTIONS.get(asked) in scopes
    # (refused: only how long it was is written down, never what.) A call that can't be written down is refused, and
    # nothing is run: "every call written down" is what this file promises -- a full disk, or a calls.log taken away,
    # had it answer unlogged (the decision, 2026-12-21).
    if not _log(asked, allowed):
        print(json.dumps({"ok": False, "why": "this computer couldn't write the call down in its calls.log"}))
        return 3
    if not allowed:
        print(json.dumps({"ok": False, "why": "that isn't something Puck may ask here"}))
        return 2
    print(json.dumps({"ok": True, "name": args.name, **status()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
