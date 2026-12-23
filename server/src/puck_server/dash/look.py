"""What the dashboard reads about the machine Puck runs on: the processor, memory and disk, how much each of Puck's
folders holds, its nightly jobs, and which code it runs. Plain reading, off the event loop (dash/__init__ calls these
through asyncio.to_thread); what costs anything (walking the folders, asking systemd) is kept for a minute."""

import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

KEEP_S = 60.0
NIGHTLY = (("puck-review", "the nightly review"), ("puck-memory", "the long-term memory"),
           ("puck-voice", "the voice check"), ("puck-wishes", "drafting skills from wishes"),
           ("puck-fixes", "drafting fixes"))
_kept: dict[str, tuple[float, object]] = {}
_kept_lock = threading.Lock()


def _remembered(key: str, make, fresh: bool = False):
    now = time.monotonic()
    with _kept_lock:
        hit = _kept.get(key)
        if hit and not fresh and now - hit[0] < KEEP_S:
            return hit[1]
    value = make()
    with _kept_lock:
        _kept[key] = (time.monotonic(), value)
    return value


def forget_kept() -> None:
    with _kept_lock:
        _kept.clear()


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def in_full(at):
    """A time as Puck's files have it ("2026-12-22T09:00:00", by this machine's own clock), with its offset from UTC: a
    page opened in another time zone took it for its own, and was hours out in what was and what will be (2026-12-22).
    What has an offset, and what is no time (a date, nothing yet), stays as it is."""
    try:
        t = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return at
    return at if t.tzinfo or len(at) <= len("2026-12-22") else t.astimezone().isoformat()


def system() -> dict:
    """Load, memory, how long the machine has been up, how warm it is, and how much memory Puck itself holds."""
    meminfo = {m[1]: int(m[2]) * 1024 for m in re.finditer(r"(?m)^(\w+):\s+(\d+) kB", _read("/proc/meminfo"))}
    rss = re.search(r"(?m)^VmRSS:\s+(\d+) kB", _read("/proc/self/status"))
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = []
    up = _read("/proc/uptime").split()
    temps = []
    for zone in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
        try:
            c = int(zone.read_text().strip()) / 1000
        except (OSError, ValueError):
            continue
        if 0 < c < 150:
            temps.append(c)
    return {"load": load, "cpus": os.cpu_count() or 0,
            "memory": {"total": meminfo.get("MemTotal"), "available": meminfo.get("MemAvailable"),
                       "swap_used": (meminfo.get("SwapTotal", 0) - meminfo.get("SwapFree", 0)) or 0},
            "puck_memory": int(rss[1]) * 1024 if rss else None,
            "up_s": float(up[0]) if up else None, "warmest_c": round(max(temps), 1) if temps else None}


def disk(path: Path) -> dict:
    try:
        st = os.statvfs(path)
    except OSError:
        return {}
    return {"free": st.f_bavail * st.f_frsize, "total": st.f_blocks * st.f_frsize}


def _size(path: Path) -> tuple[int, int]:
    """(bytes, files) under a path, links not followed."""
    try:
        st = path.lstat()
    except OSError:
        return 0, 0
    if not path.is_dir() or path.is_symlink():
        return st.st_size, 1
    total, files = 0, 0
    stack = [str(path)]
    while stack:
        top = stack.pop()
        try:
            with os.scandir(top) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def sizes(data: Path, notebook: Path, fresh: bool = False) -> dict:
    """What each of the data folder's parts holds, biggest first, and the notebook's whole."""
    def make() -> dict:
        parts = []
        try:
            names = sorted(os.listdir(data))
        except OSError:
            names = []
        for name in names:
            n, files = _size(data / name)
            parts.append({"name": name, "bytes": n, "files": files, "folder": (data / name).is_dir()})
        parts.sort(key=lambda p: -p["bytes"])
        nb, nb_files = _size(notebook)
        return {"data": parts, "data_bytes": sum(p["bytes"] for p in parts), "notebook_bytes": nb,
                "notebook_files": nb_files, "at": datetime.now().astimezone().isoformat(timespec="seconds")}
    return _remembered(f"sizes:{data}:{notebook}", make, fresh)


def _systemctl(*args: str, user: bool) -> str:
    try:
        done = subprocess.run(["systemctl", *(["--user"] if user else []), *args], capture_output=True, text=True,
                              timeout=4, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout


def _when(value: str) -> str | None:
    """systemd's time ("@1766300000", or written out), as ISO, or None for "n/a" or nothing."""
    value = (value or "").strip()
    if value.startswith("@"):
        try:
            return datetime.fromtimestamp(int(value[1:])).astimezone().isoformat(timespec="seconds")
        except (ValueError, OverflowError, OSError):
            return None
    return value if value and value not in ("n/a", "0") else None


def nightly(fresh: bool = False) -> list[dict]:
    """Each nightly job: when it last ran and how that went, and when it runs next. [] where systemd doesn't run them
    (a laptop without Puck's timers)."""
    def make() -> list[dict]:
        out = []
        for user in (False, True):
            props = "LoadState,LastTriggerUSec,NextElapseUSecRealtime"
            for unit, about in NIGHTLY:
                timer = dict(line.split("=", 1) for line in
                             _systemctl("show", f"{unit}.timer", f"--property={props}", "--timestamp=unix",
                                        user=user).splitlines() if "=" in line)
                if timer.get("LoadState") != "loaded":
                    continue
                service = dict(line.split("=", 1) for line in
                               _systemctl("show", f"{unit}.service", "--property=Result,ActiveState,ExecMainStatus",
                                          user=user).splitlines() if "=" in line)
                out.append({"unit": unit, "about": about, "last": _when(timer.get("LastTriggerUSec", "")),
                            "next": _when(timer.get("NextElapseUSecRealtime", "")),
                            "running": service.get("ActiveState") in ("active", "activating"),
                            "result": service.get("Result", ""), "status": service.get("ExecMainStatus", "")})
            if out:
                return out
        return out
    return _remembered("nightly", make, fresh)


def code(server_root: Path) -> dict:
    """Which code this is: the commit tools/box-install wrote beside it (COMMIT), else the repository's, else not
    known."""
    def make() -> dict:
        written = _read(str(server_root / "COMMIT")).split()
        if written:
            return {"commit": written[0][:40], "dirty": "dirty" in written[1:], "from": "installed"}
        try:
            done = subprocess.run(["git", "-C", str(server_root), "rev-parse", "--short=10", "HEAD"],
                                  capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
            if done.returncode == 0 and done.stdout.strip():
                return {"commit": done.stdout.strip(), "dirty": None, "from": "repository"}
        except (OSError, subprocess.SubprocessError):
            pass
        return {"commit": None, "dirty": None, "from": "unknown"}
    return _remembered(f"code:{server_root}", make)


def restarts() -> dict:
    """Whether systemd starts Puck again when it ends itself: its own unit (from /proc/self/cgroup), a service with
    Restart=always. A scope, or a service that restarts only on failure, would leave Puck off."""
    def make() -> dict:
        unit, user = "", False
        for line in _read("/proc/self/cgroup").splitlines():
            path = line.rpartition(":")[2]
            if path.endswith(".service"):
                unit, user = path.rsplit("/", 1)[-1], "/user@" in path
                break
        if not unit:
            return {"unit": "", "restart": "", "possible": False}
        restart = _systemctl("show", unit, "--property=Restart", "--value", user=user).strip()
        return {"unit": unit, "restart": restart, "possible": restart == "always"}
    return _remembered("restarts", make)
