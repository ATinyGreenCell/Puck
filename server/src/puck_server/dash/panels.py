"""A tab for each machine that has a panel (machines/panel.py): how it is, what can be asked of it, and asking it.

What is done here is done on the machine itself, so it is held to what holds everywhere else: only where you let Puck act
("act" in its scopes), never while Puck stands down, one thing at a time whoever asks, and stopped when asked to be. What
is never here, whatever a panel says: starting a print (by voice only, after "Is the bed clear?") or a robot's run."""

from __future__ import annotations

import asyncio
import logging

from .. import machines
from ..machines import kinds, panel
from . import Refused, _body, route

log = logging.getLogger(__name__)


def _title(m: machines.Machine) -> str:
    """What its tab is called: "the NanoDrop" is "NanoDrop"."""
    name = m.called.strip()
    name = name[4:].strip() if name.lower().startswith("the ") else name
    return name[:1].upper() + name[1:]


def _of(request) -> tuple[machines.Machine, panel.Panel]:
    mid = request.match_info["machine"]
    m = next((k for k in machines.read() if k.id == mid), None)
    if m is None:
        raise Refused(404, "no machine by that id is enrolled")
    found = kinds.panel_of(m.kind)
    if found is None:
        raise Refused(404, f"there is nothing to ask of {m.called} from here")
    return m, found


@route("GET", "/api/v1/panels", "The machines with a tab of their own: what can be asked of each is in its panel.")
async def panels_list(request, who):
    known = await asyncio.to_thread(machines.read)
    return {"panels": [{"id": m.id, "title": _title(m), "kind": m.kind} for m in known
                       if (k := kinds.kind_of(m.kind)) is not None and k.has_panel]}


@route("GET", "/api/v1/machines/{machine}/panel", "One machine: how it is now, what can be asked of it (controls, each "
                                                  "with its settings), what it is doing or did last (job), and why "
                                                  "nothing can be asked of it just now (why_not).")
async def panel_one(request, who):
    m, p = await asyncio.to_thread(_of, request)
    live = await asyncio.to_thread(p.live, m)
    job = panel.last(m.id)
    return {"id": m.id, "called": m.called, "title": _title(m), "kind": m.kind, "why_not": panel.why_not(m),
            **panel.described(m, p), "now": panel.shown(live), "job": job.told() if job is not None else None}


@route("GET", "/api/v1/machines/{machine}/job", "What that machine is doing, or did last: how far it is (share, 0 to 1), "
                                                "and once it is over, what came of it.")
async def panel_job(request, who):
    m, _ = await asyncio.to_thread(_of, request)
    job = panel.last(m.id)
    return {"job": job.told() if job is not None else None}


@route("POST", "/api/v1/machines/{machine}/do", "Has one of its controls done: {do: the control's id, with: {setting: "
                                                "value}, sure: true for one that asks twice, wait: true to be answered "
                                                "when it is over instead of at once}. It really happens, on the real "
                                                "instrument: a NanoDrop's lamp has only so many flashes in it.",
       writes=True)
async def panel_do(request, who):
    m, p = await asyncio.to_thread(_of, request)
    if not p.asks(m):   # (one that says itself what can be asked of it, and hasn't been looked at since Puck started)
        await asyncio.to_thread(p.live, m)
    body = await _body(request)
    cid, given = body.get("do"), body.get("with", {})
    if not isinstance(cid, str) or not isinstance(given, dict):
        raise Refused(400, "do: a control's id, and with: its settings by name")
    for flag in ("sure", "wait"):
        if not isinstance(body.get(flag, False), bool):
            raise Refused(400, f"{flag}: true or false")
    try:
        job = panel.start(m, p, cid, given, sure=body.get("sure", False),
                          by="an agent" if (who or {}).get("via") == "token" else "the dashboard")
    except panel.Bad as e:
        raise Refused(400, str(e)) from None
    except panel.Refused as e:
        raise Refused(409, e.words, **({"sure": True} if e.again else {}), **({"busy": True} if e.busy else {})) from None
    log.info("dashboard: %s on %s, asked for by %s", job.do, m.id, job.by)
    request.app["dash_readings"].pop("kept", None)   # (how the machines are is asked again after it)
    if body.get("wait", False):
        await panel.over(job, p.longest_s + 5)
    return {"job": job.told()}


@route("POST", "/api/v1/machines/{machine}/stop", "Stops what that machine is doing, between two of its steps: {job: its "
                                                  "id}, or none for whatever it is doing.", writes=True)
async def panel_stop(request, who):
    m, _ = await asyncio.to_thread(_of, request)
    wanted = (await _body(request)).get("job")
    job = panel.current(m.id)
    if job is None or wanted not in (None, job.id):
        raise Refused(409, f"{m.said} isn't doing that any more.")
    job.stop()
    log.info("dashboard: %s on %s is to stop", job.do, m.id)
    return {"stopping": True, "job": job.told()}
