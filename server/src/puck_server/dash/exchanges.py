"""Puck's conversations, as they happen: every exchange of a day the way the nightly review sees it (review.py: the
same turns, the same verdicts, nothing that was deleted for good), from Puck's own log, with its recording. Live over
Server-Sent Events: an exchange is sent when it is heard, and again each time more of it is written down (what was
said, how long the first word took). Read only, but for one thing: a flag puts an exchange in that night's review,
under "Flagged by you".

A day is read again only when its log, its recordings' index or its flags have changed: about 25 ms for a busy day.
Nothing here asks the box's model anything.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from aiohttp import web

from .. import bugs, forget, privlog, review
from . import Refused, _body, _cookies, _day, _keys, look, route

log = logging.getLogger(__name__)

LOOK_S = 1.0          # how often the live stream looks at the log
BEAT_S = 15.0         # a comment line this often, so nothing between here and the page closes a quiet stream
MOST_STREAMS = 6      # live streams open at once, every listener's together: never more
ENDING_S = 2.0        # a stream that made way has this long to say so, before its connection is let go
KEEP_DAYS = 4         # days kept worked out (today, and a few being looked back at)
TURN = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
CLIP = re.compile(r"\d{6}-[\d.]+s(?:-\d+)?\.wav")   # ("-1": a second one of the same second, audio_archive.create_new)
_BODY = re.compile(r"this body: (\w+)")
TITLES = {key: title for key, title, _ in review.SECTIONS}
_cache: dict[date, tuple[tuple, list[dict]]] = {}
# (day_turns runs in several threads at once -- a page's request, each live stream's look -- and two putting a day
# away together each took days out, one too many, while going through them: the audit, 2026-12-21)
_cache_lock = threading.Lock()
_generation = 0   # one more at each deletion for good (forget_cache): a day worked out before one is never kept after it


@dataclass(eq=False)
class _Stream:
    """A live stream that is open: whose sign-in it is (a session's id, or "token"), since when, and its connection."""
    who: str
    since: float
    transport: object
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    done: bool = False
    restarts: bool = False   # it ends because Puck does: the page is to come back by itself


_open: list[_Stream] = []


def _make_way(me: _Stream) -> None:
    """Room for a new stream. When every one is taken, the same sign-in's oldest ends: most likely a page that went away
    without closing (a phone that slept, its connection held until TCP gives up on it), which had its own pages turned
    away ("too many live pages open") for as long (the audit, 2026-12-21). Another sign-in's stream never ends for it:
    with none of its own to end, the new one is refused."""
    if len(_open) < MOST_STREAMS:
        return
    mine = [s for s in _open if s.who == me.who]
    if not mine:
        raise Refused(429, "too many live pages open")
    oldest = min(mine, key=lambda s: s.since)
    _open.remove(oldest)
    oldest.ended.set()

    def let_go() -> None:   # (one stuck writing to a page that is gone: its connection dropped)
        if not oldest.done and oldest.transport is not None:
            oldest.transport.abort()
    asyncio.get_running_loop().call_later(ENDING_S, let_go)


def let_go() -> None:
    """Puck is about to end: so does every live stream, without a word, and its page comes back once Puck is up. (Each one left
    open kept Puck from ending for six seconds.)"""
    for s in _open:
        s.restarts = True
        s.ended.set()


def _signature(day: date) -> tuple:
    out = []
    for p in (privlog.path(day), review.AUDIO_DIR / f"{day:%Y-%m-%d}" / "index.tsv",
              review.FLAGS_DIR / f"{day:%Y-%m-%d}.jsonl"):
        try:
            st = p.stat()
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return tuple(out)


def _body_of(device: str, bodies: dict[str, str]) -> str:
    if device in bodies:
        return bodies[device]
    if device.startswith("sim"):
        return "simulator"
    return "puck" if device else ""


def _ids(turns: list[review.Turn]) -> list[str]:
    """An id for each exchange: its turn's, and a number behind it for any but the turn's first. Every piece of a lab
    entry being dictated is of one turn, and with one id between them they took one another's place on the page, live:
    of four said, only the last was there (2026-12-22). (Its flag still goes by the turn.)"""
    out, seen = [], {}
    for t in turns:
        turn = t.turn or f"{t.at:%H%M%S}"
        seen[turn] = n = seen.get(turn, 0) + 1
        out.append(turn if n == 1 else f"{turn}-{n}")
    return out


def _shown(t: review.Turn, eid: str, day: date, section: str, note: str, bodies: dict[str, str],
           flagged: dict[str, dict]) -> dict:
    flag = flagged.get(t.turn)
    # (its day is the log's it came from, where its recording and its flag are: a page reckoning the day by its own
    # clock sent them to the wrong one past midnight, or from another time zone -- the audit, 2026-12-21)
    return {"id": eid, "turn": t.turn, "day": f"{day:%Y-%m-%d}",
            "at": look.in_full(t.at.isoformat(timespec="seconds")),
            "time": f"{t.at:%H:%M:%S}", "body": _body_of(t.device, bodies), "heard": t.heard,
            "speech_s": round(t.speech_s, 1), "level_db": round(t.level_db), "route": t.route, "command": t.command,
            "searches": t.searches[:5], "notes_searched": t.own, "said": t.said,
            "latency": round(t.latency, 2) if t.latency is not None else None,
            "slow": t.latency is not None and t.latency >= review.SLOW_S.get(t.route, 6.0),
            "interrupted": t.interrupted, "cut": t.cut, "again": t.again is not None, "objected": t.objected,
            "stranger": t.voice is not None,
            "warnings": [review._hidden(w)[:200] for w in t.warnings][:5],
            "errors": [review._hidden(e)[:200] for e in t.errors][:5],
            "audio": Path(t.audio).name if t.audio else "",
            "trouble": section, "trouble_title": TITLES.get(section, ""), "trouble_note": note,
            "flag": {**flag, "at": look.in_full(flag["at"])} if flag else None}


def day_turns(day: date) -> list[dict]:
    """The day's exchanges, newest first."""
    sig = _signature(day)
    with _cache_lock:
        hit, generation = _cache.get(day), _generation
    if hit is not None and hit[0] == sig:
        return hit[1]
    cut = privlog.reset_at()
    lines = [line for e in privlog.read_lines(day) if (line := review.parse_entry(e)) is not None
             and (cut is None or line.at >= cut)]
    d = review.without_forgotten(review.assemble(lines, day), day)
    review.attach_audio(d, review.AUDIO_DIR / f"{day:%Y-%m-%d}" / "index.tsv")
    review.mark_again(d.turns)
    # Which device each body is: "this body: watch Pixel Watch 4 ..." is written as a connection opens, before the
    # session has its device, so it goes to the next line from that process that names one, within a few seconds.
    bodies, waiting = {}, {}
    for line in lines:
        if m := _BODY.search(line.text):
            if line.device:
                bodies[line.device] = m[1]
            else:
                waiting[line.pid] = (m[1], line.at)
        elif line.device and line.pid in waiting:
            kind, at = waiting.pop(line.pid)
            if 0 <= (line.at - at).total_seconds() <= 10:
                bodies.setdefault(line.device, kind)
    flagged = review.flags(day)
    out = [_shown(t, eid, day, *review.classify(t), bodies, flagged) for t, eid in zip(d.turns, _ids(d.turns), strict=True)]
    out.reverse()
    with _cache_lock:
        # (read before a deletion let go of every day kept, and put away after it, a day held the deleted words in
        # the server's memory again -- the second review, 2026-12-21: what was read is given, never kept)
        if generation == _generation:
            _cache[day] = (sig, out)
            while len(_cache) > KEEP_DAYS:
                _cache.pop(min(_cache))
    return out


def _as_of(day: date) -> tuple[tuple, list[dict]]:
    """The day's exchanges, and its signature from before they were read: what is written down meanwhile makes it another
    one. Taken after, an exchange heard in between was never sent to a page, live, until something else was said
    (2026-12-22)."""
    sig = _signature(day)
    return sig, day_turns(day)


def _mark(sig: tuple) -> str:
    """A signature as a page is given it, to say how far it has got."""
    return hashlib.sha256(repr(sig).encode()).hexdigest()[:16]


def forget_cache() -> None:
    """Every day worked out, let go of: exchanges were deleted for good (forget.AFTER_DELETING), and their words would
    otherwise stay in the server's memory here until their day was read again."""
    global _generation
    with _cache_lock:
        _cache.clear()
        _generation += 1


forget.AFTER_DELETING.append(forget_cache)


def _signed_in(request: web.Request) -> bool:
    """Whether what a live stream was opened with still signs it in: its token is still the token, or its session still
    opens. Looked at only as it opened, a stream went on sending every exchange heard, words and all, to a page whose
    session had ended -- signed out everywhere, a new token made against a stranger's browser (the second review,
    2026-12-21)."""
    keys = _keys(request.app)
    header = request.headers.get("Authorization", "")
    if header:   # (as _who reads it, without counting a token that is no longer right as a wrong one sent)
        given = header[7:].strip() if header[:7].lower() == "bearer " else ""
        return bool(given) and keys.is_token(given)
    return any(keys.session(cookie) is not None for cookie in _cookies(request))


def days() -> list[str]:
    found = [p.stem for p in privlog.LOG_DIR.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].jsonl")] \
        if privlog.LOG_DIR.exists() else []
    return sorted(found, reverse=True)


@route("GET", "/api/v1/conversations/turns", "A day's exchanges, newest first (?day=YYYY-MM-DD, today if not said): "
                                             "what was heard, the way it took (command, model, search), what was said, "
                                             "the wait for the first word, the night review's verdict, the recording.")
async def conversations_turns(request, who):
    day = _day(request.query["day"]) if request.query.get("day") else date.today()
    (sig, turns), kept = await asyncio.gather(asyncio.to_thread(_as_of, day), asyncio.to_thread(days))
    return {"day": f"{day:%Y-%m-%d}", "today": f"{date.today():%Y-%m-%d}", "turns": turns, "days": kept,
            "as_of": _mark(sig)}


@route("GET", "/api/v1/conversations/live", "Today's exchanges as they happen (Server-Sent Events): an event \"turn\" "
                                            "each time one is heard or more of it is written down, and \"gone\" with "
                                            "the ids of any deleted for good. ?since=AS_OF, as the day's exchanges gave "
                                            "it: anything from after that comes too, and \"ready\" (again at midnight) "
                                            "has the day and the ids of all that is there.", stream=True)
async def conversations_live(request, who):
    me = _Stream(who=str((who or {}).get("session") or "token"), since=time.monotonic(), transport=request.transport)
    _make_way(me)
    resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                       "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})
    _open.append(me)
    sent: dict[str, str] = {}
    try:
        await resp.prepare(request)
        day = date.today()
        # A page that comes back has none of what was heard while it was away: its EventSource connects again by
        # itself (Puck restarted, the laptop slept), and was sent only what changed after that, so it never showed
        # what was heard in between, while it said "live" (the audit, 2026-12-21). The ready event has an id, so a
        # page that comes back says so (Last-Event-ID; ?back=1 from a page that had to make its EventSource again): it
        # is sent the whole day. A page that has just asked for the day's exchanges has them already.
        back = request.headers.get("Last-Event-ID") is not None or request.query.get("back") == "1"
        # What was deleted for good while it was away never came either: it stayed on the page, words and all, once that
        # was "live" again (2026-12-22). A page that says since when it has them is told what there is, and takes off
        # what isn't among it; and it is sent the day when more was written down before this stream was open.
        since = request.query.get("since")

        def ready(turns: list[dict]) -> bytes:
            there = json.dumps({"day": f"{day:%Y-%m-%d}", "ids": [t["id"] for t in turns]}) if since is not None else "{}"
            return f"id: {day:%Y-%m-%d}\nevent: ready\ndata: {there}\n\n".encode()
        last, turns = await asyncio.to_thread(_as_of, day)
        if back or (since is not None and since != _mark(last)):
            last, sent = None, {t["id"]: "" for t in turns}
        else:   # (the page has it already)
            sent = {t["id"]: json.dumps(t, sort_keys=True) for t in turns}
        await resp.write(ready(turns))
        quiet = 0.0
        while True:
            try:
                await asyncio.wait_for(me.ended.wait(), LOOK_S)
            except asyncio.TimeoutError:
                pass
            if me.ended.is_set():
                # (a newer page of the same sign-in took its place, _make_way: said, so that the page doesn't come back)
                if not me.restarts:
                    await resp.write(b"event: ended\ndata: {}\n\n")
                break
            # (aiohttp doesn't cancel a handler whose page went away, and writing into a half-closed connection can
            # still succeed: the stream looks at its own connection each time instead)
            if request.transport is None or request.transport.is_closing():
                break
            quiet += LOOK_S
            midnight = date.today() != day
            if midnight:   # (a new day's log)
                day = date.today()
                _, turns = await asyncio.to_thread(_as_of, day)
                last, sent = None, {t["id"]: "" for t in turns}
            sig, still = await asyncio.to_thread(lambda: (_signature(day), _signed_in(request)))
            if not still:   # (said, so that the page doesn't come back: it would be turned away)
                await resp.write(b'event: ended\ndata: {"signed_out": true}\n\n')
                break
            if midnight and since is not None:   # (or yesterday's stay on the page, among today's)
                await resp.write(ready(turns))
            if sig != last:
                last = sig
                turns = await asyncio.to_thread(day_turns, day)
                # (one deleted for good meanwhile -- by voice, from the dashboard -- is let go of here as well, and the
                # page told to drop it: kept, its words stayed in this stream's memory, and on the page, for as long as
                # it was open after "nothing of it is left" -- the second review, 2026-12-21)
                if gone := sorted(set(sent) - {t["id"] for t in turns}):
                    for k in gone:
                        del sent[k]
                    await resp.write(f"event: gone\ndata: {json.dumps({'ids': gone})}\n\n".encode())
                    quiet = 0.0
                for t in reversed(turns):
                    body = json.dumps(t, sort_keys=True)
                    if sent.get(t["id"]) != body:
                        sent[t["id"]] = body
                        await resp.write(f"event: turn\ndata: {body}\n\n".encode())
                        quiet = 0.0
            if quiet >= BEAT_S:
                await resp.write(b": still here\n\n")
                quiet = 0.0
    except (ConnectionError, RuntimeError):   # (the page went away; a shutdown's cancel goes on up)
        pass
    finally:
        me.done = True
        if me in _open:
            _open.remove(me)
    return resp


@route("GET", "/api/v1/conversations/audio/{day}/{name}", "An exchange's recording (WAV), as its \"audio\" names it.")
async def conversations_audio(request, who):
    day = _day(request.match_info["day"])
    name = request.match_info["name"]
    if not CLIP.fullmatch(name):
        raise Refused(400, "not a recording's name")
    path = review.AUDIO_DIR / f"{day:%Y-%m-%d}" / name
    if not await asyncio.to_thread(path.is_file):
        raise Refused(404, "that recording isn't kept (deleted, or past the archive's 2 GB)")
    # (in parts, when a part is asked for: an iPhone asks for the first two bytes, and plays nothing when it gets it all)
    return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "no-store",
                                           "X-Content-Type-Options": "nosniff"})


def _flag_args(body: dict) -> tuple[date, str]:
    day, turn = _day(body.get("day")), body.get("turn")
    if not isinstance(turn, str) or not TURN.fullmatch(turn):
        raise Refused(400, "turn: an exchange's id, as the day's exchanges give it")
    return day, turn


@route("POST", "/api/v1/conversations/flag", "Flag an exchange for tonight's review, and put it on the bug list: {day, turn, note} (note: why, may "
                                             "be empty). It is listed under \"Flagged by you\", one of an earlier day "
                                             "under \"Flagged by you, of earlier days\".", writes=True)
async def conversations_flag(request, who):
    body = await _body(request)
    day, turn = _flag_args(body)
    note = body.get("note", "")
    if not isinstance(note, str):
        raise Refused(400, "note: words, or nothing")
    if not any(t["turn"] == turn for t in await asyncio.to_thread(day_turns, day)):
        raise Refused(404, "no such exchange that day")
    note = " ".join(note.split())[:300]
    await asyncio.to_thread(review.set_flag, day, turn, note)
    try:   # (and on the bug list, which the night goes through: bugs.py)
        await asyncio.to_thread(bugs.flagged, turn, datetime.strptime(turn[:15], "%Y%m%d-%H%M%S"), note)
    except (OSError, ValueError):
        log.exception("couldn't put a flagged exchange on the bug list")
    return {"flagged": True}


@route("POST", "/api/v1/conversations/unflag", "Take a flag off: {day, turn}.", writes=True)
async def conversations_unflag(request, who):
    day, turn = _flag_args(await _body(request))
    await asyncio.to_thread(review.set_flag, day, turn, None)
    try:
        await asyncio.to_thread(bugs.unflagged, turn)
    except OSError:
        log.exception("couldn't take an exchange off the bug list")
    return {"flagged": False}
