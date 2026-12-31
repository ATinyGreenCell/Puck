"""Computers: one of yours through Puck's agent on it (agent.py), over SSH with Puck's own key; and the machine Puck
runs on, read where it is.

The key (<data>/machine-ssh/id_ed25519, made by `tools/puck machines pubkey`) can run the agent and nothing else on
a computer that enrolled it: the agent is the command its line in ~/.ssh/authorized_keys forces, with `restrict` (no
terminal, no forwarding of any kind). Puck asks for one named action; the computer's own sshd decides what runs. The
computer's host key is pinned the first time (<data>/machine-ssh/known_hosts): a different one later is refused.
"""

from __future__ import annotations

import asyncio
import json

from . import ASK_S, Machine, Reading, ssh_dir
from .agent import status as here_status
from .kinds import Kind


def _gb(kb: float) -> str:
    gb = kb / 1024 / 1024
    return f"{gb:.0f}" if gb >= 10 else f"{gb:.1f}"


def _up(seconds: int) -> str:
    days, rest = divmod(int(seconds), 86400)
    hours = rest // 3600
    if days:
        return f"{days} day{'s' if days != 1 else ''}"
    if hours:
        return f"{hours} hour{'s' if hours != 1 else ''}"
    return f"{max(1, rest // 60)} minutes"


def _failed(d: dict) -> str:
    """The services that failed, as said, or ""."""
    failed = d.get("failed") or []
    return (f"{len(failed)} service{'s' if len(failed) != 1 else ''} failed: "
            f"{', '.join(u.rsplit('.', 1)[0] for u in failed[:3])}.") if failed else ""


def describe(said: str, d: dict) -> list[str]:
    """What the agent reported, in a few sentences: what failed right after the first, or a computer with a graphics
    card and a battery has it in the fifth, and four are said (a review, 2026-12-22). An agent from before then doesn't
    say when it couldn't ask what failed."""
    lines = []
    first = f"{said} has been up {_up(d['uptime_s'])}" if "uptime_s" in d else f"{said} answered"
    load, cpus = (d.get("load") or [0])[0], d.get("cpus") or 1
    busy = load / cpus
    first += ", and is " + ("barely busy" if busy < 0.15 else "fairly busy" if busy < 0.6 else "working hard")
    lines.append(first + ".")
    if d.get("failed"):
        lines.append(_failed(d))
    parts = []
    if d.get("mem_total_kb"):
        used = d["mem_total_kb"] - d.get("mem_available_kb", 0)
        parts.append(f"memory {_gb(used)} of {_gb(d['mem_total_kb'])} gigabytes")
    for disk in (d.get("disks") or [])[:2]:
        if disk.get("total"):
            full = round(100 * (1 - disk.get("free", 0) / disk["total"]))
            parts.append(f"{'its disk' if disk.get('path') == '/' else 'its ' + str(disk.get('path')) + ' disk'} "
                         f"{full} percent full")
    if parts:
        lines.append(f"{parts[0][0].upper()}{parts[0][1:]}" + "".join(f", {p}" for p in parts[1:]) + ".")
    for gpu in (d.get("gpus") or [])[:1]:
        lines.append(f"Its graphics card is at {gpu['temp']} degrees, {gpu['util']} percent busy.")
    if d.get("battery"):
        lines.append(f"Its battery is at {d['battery']['percent']} percent, {d['battery']['status'] or 'not saying'}.")
    if not d.get("failed"):
        lines.append("I can't tell whether a service has failed there." if d.get("failed_unknown") else
                     "Nothing has failed.")
    return lines


class _Computer:
    ACTS: set[str] = set()

    def ssh_args(self, m: Machine, action: str) -> list[str]:
        key, known = ssh_dir() / "id_ed25519", ssh_dir() / "known_hosts"
        host, _, port = m.address.partition("#")   # ("you@labpc#2222": another port)
        # (-F /dev/null: none of this user's own ssh settings -- a shared connection, other keys -- comes along, so
        # Puck's line in authorized_keys is the one and only way in: the review)
        return ["ssh", "-F", "/dev/null", "-i", str(key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "ConnectTimeout=5", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known}", "-o", "LogLevel=ERROR",
                "-T", *(["-p", port] if port else []), "--", host, action]

    async def status(self, m: Machine, secret: dict) -> Reading:
        proc = await asyncio.create_subprocess_exec(*self.ssh_args(m, "status"), stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), ASK_S - 1)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return Reading([f"{m.said} didn't answer in time."], ok=False)
        except BaseException:   # (the answer given up -- "stop", a new question: the ssh goes with it)
            if proc.returncode is None:
                proc.kill()
            raise
        try:
            d = json.loads(out.decode("utf-8", "replace") or "null")
        except ValueError:
            d = None
        if proc.returncode == 3:   # (agent.py: a call it can't write down in its log is refused, and nothing run)
            return Reading([f"{m.said} turned me away: it couldn't write my call down in its log. Its disk may be "
                            "full."], ok=False)
        if not isinstance(d, dict) or not d.get("ok"):
            return Reading([f"I couldn't reach {m.called}: it may be off, or it no longer lets me in."], ok=False)
        lines = describe(m.said, d)
        return Reading(lines, trouble=_failed(d))

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        return Reading([f"I only read {m.called}."], ok=False)


class _Box:
    """The machine Puck runs on, read where it is (no network, no key)."""
    ACTS: set[str] = set()

    async def status(self, m: Machine, secret: dict) -> Reading:
        d = await asyncio.to_thread(here_status)
        lines = describe(m.said, d)
        if d.get("temp_c") is not None:
            lines.insert(2 if d.get("failed") else 1, f"Its hottest part is at {round(d['temp_c'])} degrees.")
        return Reading(lines, trouble=_failed(d))

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        return Reading([f"I only read {m.called}."], ok=False)


COMPUTER = _Computer()
BOX = _Box()

KINDS = (Kind("computer", "a computer of yours", COMPUTER, what="a computer", reads="check how busy it is", address="USER@HOST"),
         Kind("box", "the box I run on", BOX, what="the small computer Puck runs on", reads="check how busy it is"))
