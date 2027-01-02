"""Instruments, through the interface each already has: what Puck reads from each, and the few things it may do.

- **Opentrons OT-2** (robot server, http://ADDRESS:31950, no login on the local network): its runs, what each
  protocol is called, the deck lights, and its own health check. May: switch the deck lights.
- **Prusa** (PrusaLink, http://ADDRESS, HTTP Digest as "maker" with the printer's PrusaLink password -- the same
  credentials the `prusalink` tool keeps): state, the job, time left, temperatures.
  May: pause the print; with the "start" scope, start a print waiting for it (prints.py), once you said the bed is
  clear -- uploaded to its USB drive and started in one request, then watched until it is under way.
- **Elegoo resin printer** (SDCP 3, ws://ADDRESS:3030/websocket, no login): what it is doing, the layer, time left,
  its own error number. May: pause the print.
- **reShape incubator** (reShape's cloud API, https://api.reshapebiotech.com/v2, `Authorization: Bearer TOKEN`):
  its latest imaging jobs and whether their analyses are done. The one machine reached through the internet; it
  never acts, and a read-only key is all it needs.

Nothing here starts a run, and a print only on a printer you gave the "start" scope, with a file you put in its
queue. What is sent is fixed here: no part of what was said is ever passed on to a machine.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import http.client
import json
import logging
import re
import selectors
import socket
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

from . import _CANCEL, Machine, Reading, called_off
from .kinds import Kind, known_kinds

log = logging.getLogger(__name__)

HTTP_S = 5.0


def _ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} minutes ago"
    if seconds < 2 * 86400:
        h = seconds // 3600
        return f"{h} hour{'s' if h != 1 else ''} ago"
    return f"{seconds // 86400} days ago"


def _left(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m = rest // 60
    if h and m:
        return f"{h} hour{'s' if h != 1 else ''} {m} minute{'s' if m != 1 else ''}"
    if h:
        return f"{h} hour{'s' if h != 1 else ''}"
    return f"{max(1, m)} minute{'s' if m != 1 else ''}"


def _when(stamp: str) -> float | None:
    """Seconds since an ISO time ("2026-01-01T12:00:00.00Z"), or None."""
    try:
        at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - at).total_seconds()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is answered, never followed: urllib would carry every header -- reShape's key included -- to wherever
    an answer points (the review), and an instrument on the local network has no business sending Puck elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def opener(*handlers):
    return urllib.request.build_opener(*handlers, _NoRedirect)


def digest_header(method: str, uri: str, user: str, password: str, challenge: str) -> str:
    """An HTTP Digest Authorization header (RFC 7616 with MD5, and RFC 2069's without qop, which PrusaLink asks for)
    for one request, from the server's WWW-Authenticate challenge."""
    f = urllib.request.parse_keqv_list(urllib.request.parse_http_list(challenge[len("Digest "):]))
    realm, nonce = f.get("realm", ""), f.get("nonce", "")
    algorithm = f.get("algorithm", "MD5")
    if algorithm.upper() not in ("MD5", ""):
        raise ConnectionError(f"the printer asked for Digest with {algorithm}, which Puck doesn't speak")

    def md5(text: str) -> str:
        return hashlib.md5(text.encode()).hexdigest()

    ha1, ha2 = md5(f"{user}:{realm}:{password}"), md5(f"{method}:{uri}")
    parts = [f'username="{user}"', f'realm="{realm}"', f'nonce="{nonce}"', f'uri="{uri}"']
    qops = [q.strip() for q in f.get("qop", "").split(",") if q.strip()]
    if "auth" in qops:
        cnonce, nc = uuid.uuid4().hex[:16], "00000001"
        parts += [f'response="{md5(f"{ha1}:{nonce}:{nc}:{cnonce}:auth:{ha2}")}"', "qop=auth", f"nc={nc}",
                  f'cnonce="{cnonce}"']
    elif qops:
        raise ConnectionError(f"the printer asked for Digest with qop {f.get('qop')}, which Puck doesn't speak")
    else:
        parts.append(f'response="{md5(f"{ha1}:{nonce}:{ha2}")}"')
    if "opaque" in f:
        parts.append(f'opaque="{f["opaque"]}"')
    if "algorithm" in f:
        parts.append(f"algorithm={algorithm}")
    return "Digest " + ", ".join(parts)


def _stale(challenge: str) -> bool:
    """Does this Digest challenge say the nonce sent was stale (RFC 7616: stale=true), the password right?"""
    try:
        f = urllib.request.parse_keqv_list(urllib.request.parse_http_list(challenge[len("Digest "):]))
    except ValueError:
        return False
    return str(f.get("stale", "")).strip().lower() == "true"


def _get_json(url: str, headers: dict | None = None, opener=None, method: str = "GET", body: dict | None = None):
    """(status, decoded JSON or None) for one request; raises only for the network. Never follows a redirect: its
    status (3xx) is the answer."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={**(headers or {}),
                                                                          **({"Content-Type": "application/json"}
                                                                             if data is not None else {})})
    try:
        with (opener or _PLAIN).open(req, timeout=HTTP_S) as r:
            raw = r.read(2_000_000)
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(200_000), e.code
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, None


# ---- Opentrons OT-2 ----

class _OT2:
    ACTS = {"lights_on", "lights_off"}
    HEADERS = {"Opentrons-Version": "3"}
    _RUN = {"idle": "is set up and waiting to start", "running": "is running", "paused": "is paused",
            "stop-requested": "is stopping", "stopped": "was stopped", "failed": "failed",
            "finishing": "is finishing", "succeeded": "finished", "blocked-by-open-door": "is waiting for its door",
            "awaiting-recovery": "is waiting for you to recover from an error"}

    def _base(self, m: Machine) -> str:
        address = m.address if ":" in m.address else f"{m.address}:31950"
        return f"http://{address}"

    def _read(self, m: Machine) -> Reading:
        base = self._base(m)
        status, health = _get_json(f"{base}/health", self.HEADERS)
        runs_status, runs = _get_json(f"{base}/runs?pageLength=1", self.HEADERS)
        if runs_status != 200 or not isinstance(runs, dict):
            return Reading([f"{m.said} answered with an error ({runs_status}), so I can't say what it's doing."], ok=False)
        _, lights = _get_json(f"{base}/robot/lights", self.HEADERS)
        run = (runs or {}).get("data") or []
        run = run[-1] if isinstance(run, list) and run else None
        lines, busy = [], False
        if run is None:
            lines.append(f"{m.said} hasn't run anything since it started.")
        else:
            name = ""
            if run.get("protocolId"):
                _, protocol = _get_json(f"{base}/protocols/{run['protocolId']}", self.HEADERS)
                meta = ((protocol or {}).get("data") or {}).get("metadata") or {}
                files = ((protocol or {}).get("data") or {}).get("files") or [{}]
                name = str(meta.get("protocolName") or files[0].get("name") or "")[:80]
            state = str(run.get("status", ""))
            busy = state in ("running", "paused", "finishing", "blocked-by-open-door", "awaiting-recovery")
            what = f"{m.said}'s last run" + (f", {name}," if name else "")
            if busy or (run.get("current") and state == "idle"):
                what = f"{m.said}" + (f" is on {name}: it" if name else "")
            said = self._RUN.get(state, f"is {state}")
            ago = _when(run.get("completedAt") or run.get("startedAt") or run.get("createdAt") or "")
            lines.append(f"{what} {said}" + (f", {_ago(ago)}" if ago is not None and not busy else "") + ".")
        trouble = ""
        if status != 200:   # (seen on Jacques after 15 idle days: the folder its server reads was gone -- see
            #                 machines.tend -- and a restart makes a new one)
            trouble = f"{m.said}'s own health check is failing right now. Restarting it usually clears that."
            lines.append(trouble)
        if isinstance(lights, dict) and "on" in lights:
            lines.append(f"Its deck lights are {'on' if lights['on'] else 'off'}.")
        return Reading(lines, busy=busy, printing=busy, trouble=trouble)

    async def status(self, m: Machine, secret: dict) -> Reading:
        return await asyncio.to_thread(self._read, m)

    def _lights(self, m: Machine, on: bool) -> Reading:
        status, _ = _get_json(f"{self._base(m)}/robot/lights", self.HEADERS, method="POST", body={"on": on})
        if status == 200:
            return Reading([f"{m.said}'s lights are {'on' if on else 'off'}."])
        return Reading([f"{m.said} didn't take it: it answered {status}."], ok=False)

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        return await asyncio.to_thread(self._lights, m, action == "lights_on")

    def tend(self, m: Machine) -> bool:
        """Its health read, and nothing asked of it (machines.tend): True if it answered well. Raises only for the
        network."""
        status, _ = _get_json(f"{self._base(m)}/health", self.HEADERS)
        return status == 200


# ---- Prusa (PrusaLink) ----

class _Prusa:
    ACTS = {"pause"}
    # PrusaLink's states in the words every printer shares (Reading.state)
    _SHARED = {"PRINTING": "printing", "PAUSED": "paused", "ATTENTION": "attention", "ERROR": "error",
               "FINISHED": "finished", "STOPPED": "stopped", "BUSY": "busy", "IDLE": "idle", "READY": "idle"}
    _STATE = {"IDLE": "is idle", "READY": "is ready", "BUSY": "is busy", "PRINTING": "is printing",
              "PAUSED": "is paused", "FINISHED": "has finished its print", "STOPPED": "had its print stopped",
              "ERROR": "has an error", "ATTENTION": "needs your attention"}

    def _opener(self, m: Machine, secret: dict):
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, f"http://{m.address}/", secret.get("user", "maker"), secret.get("password", ""))
        return opener(urllib.request.HTTPDigestAuthHandler(mgr))

    def _read(self, m: Machine, secret: dict) -> Reading:
        opener = self._opener(m, secret)
        status, st = _get_json(f"http://{m.address}/api/v1/status", opener=opener)
        if status == 401:
            return Reading([f"{m.said} turned my password away: PrusaLink's password may have changed."], ok=False)
        if status != 200 or not isinstance(st, dict) or not (st.get("printer") or {}).get("state"):
            return Reading([f"{m.said} answered with an error ({status}), so I can't say what it's doing."], ok=False)
        printer, job = st.get("printer") or {}, st.get("job") or {}
        state = str(printer.get("state", ""))
        busy = state in ("PRINTING", "PAUSED", "BUSY", "ATTENTION") and bool(job)
        name, done = "", ""
        if job.get("id"):
            _, info = _get_json(f"http://{m.address}/api/v1/job", opener=opener)
            file = (info or {}).get("file") if isinstance(info, dict) else None
            name = str((file or {}).get("display_name") or (file or {}).get("name") or "").rsplit(".", 1)[0][:60]
            done = f"{int(job['progress'])} percent" if isinstance(job.get("progress"), (int, float)) else ""
        if state == "PRINTING" and job.get("id"):
            first = f"{m.said} is printing{' ' + name if name else ''}" + (f": {done}" if done else "")
            if job.get("time_remaining"):
                first += f", {_left(job['time_remaining'])} left"
        elif state == "PAUSED" and job.get("id"):
            first = f"{m.said}'s print{', ' + name + ',' if name else ''} is paused" + (f" at {done}" if done else "")
        elif state == "ATTENTION":
            first = f"{m.said} needs your attention" + (f", {done} into {name}" if name and done else "")
        else:
            first = f"{m.said} {self._STATE.get(state, f'is {state.lower()}')}"
        lines = [first + "."]
        if printer.get("temp_nozzle") is not None:
            lines.append(f"Nozzle {round(printer['temp_nozzle'])} degrees, bed {round(printer.get('temp_bed') or 0)}.")
        trouble = lines[0] if state in ("ERROR", "ATTENTION") else ""
        # (BUSY with a job: it heats and levels for the print it has begun, for minutes. "Nothing is printing, so
        # there's nothing to pause", said of the one Puck had just started: a review, 2026-12-22)
        printing = state in ("PRINTING", "BUSY") and bool(job.get("id"))
        return Reading(lines, busy=busy, printing=printing, trouble=trouble,
                       state=self._SHARED.get(state, state.lower()), job=name,
                       percent=int(job["progress"]) if isinstance(job.get("progress"), (int, float)) else None)

    async def status(self, m: Machine, secret: dict) -> Reading:
        return await asyncio.to_thread(self._read, m, secret)

    def _pause(self, m: Machine, secret: dict) -> Reading:
        opener = self._opener(m, secret)   # (asked again here: what it was doing when the pause was decided may be over)
        _, st = _get_json(f"http://{m.address}/api/v1/status", opener=opener)
        job, doing = (st or {}).get("job") or {}, ((st or {}).get("printer") or {}).get("state")
        if doing not in ("PRINTING", "BUSY") or not job.get("id"):
            return Reading([f"{m.said} isn't printing, so there was nothing to pause."], ok=False)
        paused = _paused(str(job["id"]))
        try:
            status, _ = _get_json(f"http://{m.address}/api/v1/job/{int(job['id'])}/pause", opener=opener, method="PUT")
        except (OSError, http.client.HTTPException):
            # Sent, perhaps, and the answer lost: what the printer does now says whether it paused. ("I couldn't reach
            # the Prusa, so it didn't happen", said of a print that stood still from then on: a review, 2026-12-22.)
            state = self._see(m, secret, self.PAUSE_SEEN_S, until=("PAUSED",))
            return paused if state == "PAUSED" else _pause_unanswered(m, still_printing=state == "PRINTING")
        if status == 204:
            return paused
        if doing == "BUSY":
            return Reading([f"{m.said} is still getting ready, and wouldn't pause. Stop it at its screen, or ask me "
                            "again once it prints."], ok=False)
        return Reading([f"{m.said} didn't pause: it answered {status}."], ok=False)

    ACT_S = 30.0          # (its answer lost, it is asked what it is doing: PAUSE_SEEN_S)
    PAUSE_SEEN_S = 8.0

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        return await asyncio.to_thread(self._pause, m, secret)

    def _see(self, m: Machine, secret: dict, for_s: float, until: tuple[str, ...] = ()) -> str:
        """What the printer says it is doing after it was sent something, asked every WATCH_EVERY_S for up to for_s: its
        state as soon as that is one of `until` ("started": a print is on), else the last one it gave; "" if its last
        answer didn't come, or can't be read (busy taking in the file and starting it: asked again)."""
        opener = self._opener(m, secret)
        deadline = time.monotonic() + for_s
        state = ""
        while time.monotonic() < deadline:
            time.sleep(self.WATCH_EVERY_S)
            try:
                _, st = _get_json(f"http://{m.address}/api/v1/status", opener=opener)
            except Exception:  # noqa: BLE001
                state = ""
                continue
            printer = st.get("printer") if isinstance(st, dict) else None
            job = st.get("job") if isinstance(st, dict) else None
            state = str(printer.get("state") or "") if isinstance(printer, dict) else ""
            if state in until:
                break
            if "started" in until and state in ("PRINTING", "BUSY") and isinstance(job, dict) and job.get("id"):
                return "started"
        return state

    # ---- starting a print (the "start" scope; machines._start says it, asks, and calls these) ----

    START_S = 240.0     # the upload (the MK4 takes a few hundred kB a second) and seeing it under way, at least
    UPLOAD_S = 180.0
    UPLOAD_BPS = 150_000         # ...and for a big file, its upload at a conservative 150 kB/s (start_s)
    AROUND_UPLOAD_S = 60.0       # asking first, signing in, and watching it get under way (WATCH_S)
    WATCH_S, WATCH_EVERY_S = 30.0, 1.0   # after the upload, how long it is watched to see the print under way
    STARTABLE = ("IDLE", "READY", "FINISHED", "STOPPED")
    UNKNOWN_MATERIAL = ("", "---", "NONE", "UNKNOWN")

    def start_s(self, job) -> float:
        """How long a start may take, from the file: START_S, or more for a big one -- 128 MB at a few hundred kB/s is
        minutes, and with START_S alone Puck said "I can't say whether it started" for every big print, while it
        went up (the decision, 2026-12-21)."""
        try:
            size = job.path.stat().st_size
        except OSError:
            size = 0
        return max(self.START_S, size / self.UPLOAD_BPS + self.AROUND_UPLOAD_S)

    def ready(self, m: Machine, secret: dict, job) -> tuple[bool, str, str]:
        """Whether this printer can take this print now: (ok, what to say if not, a note to say if so). Asked before
        it is offered, and again on the yes: what it was doing then may have changed."""
        opener = self._opener(m, secret)
        status, st = _get_json(f"http://{m.address}/api/v1/status", opener=opener)
        if status == 401:
            return False, f"{m.said} turned my password away: PrusaLink's password may have changed.", ""
        printer = (st or {}).get("printer") if isinstance(st, dict) else None
        if status != 200 or not isinstance(printer, dict) or not printer.get("state"):
            return False, f"{m.said} answered with an error ({status}), so I won't start anything on it.", ""
        state = str(printer["state"])
        if state not in self.STARTABLE:
            doing = {"PRINTING": "is printing", "PAUSED": "has a print paused", "BUSY": "is busy",
                     "ATTENTION": "needs your attention", "ERROR": "has an error"}.get(state, f"is {state.lower()}")
            return False, f"{m.said} {doing}, so I won't start another print on it.", ""
        _, legacy = _get_json(f"http://{m.address}/api/printer", opener=opener)
        loaded = str(((legacy or {}).get("telemetry") or {}).get("material") or "").strip() \
            if isinstance(legacy, dict) else ""
        one = job.material if job.filaments == 1 else ""   # (the printer tells of one: which of several, nobody knows)
        if one and loaded.upper() not in self.UNKNOWN_MATERIAL and loaded.upper() != one.upper():
            return False, (f"{m.said} has {loaded} loaded, and {job.called} was sliced for {job.material}. Load "
                           f"{job.material}, then ask me again."), ""
        _, info = _get_json(f"http://{m.address}/api/v1/info", opener=opener)
        info = info if isinstance(info, dict) else {}
        nozzle = info.get("nozzle_diameter")
        if job.nozzle and isinstance(nozzle, (int, float)) and abs(float(nozzle) - job.nozzle) > 0.01:
            return False, (f"{m.said} has a {nozzle:g} millimetre nozzle, and {job.called} was sliced for "
                           f"{job.nozzle:g}."), ""
        notes = []
        if state in ("FINISHED", "STOPPED"):
            notes.append("Its last print may still be on the bed.")
        # (What can't be checked is said, before "Is the bed clear?". For the filament it was; for a printer that
        # doesn't tell its nozzle, a file that says nothing of itself, or one for another printer, the question came as
        # if all had been: a review, 2026-12-22.)
        missing = " or ".join(what for what, given in (("filament", job.material), ("nozzle", job.nozzle)) if not given)
        if job.filaments > 1:
            notes.append(f"It takes {job.filaments} filaments, {job.material}: I can't check that they are loaded"
                         + ("." if job.nozzle else ", nor the nozzles."))
        elif missing:
            notes.append(f"The file doesn't say what {missing} it was sliced for.")
        if one and loaded.upper() in self.UNKNOWN_MATERIAL:
            notes.append(f"I can't tell what filament it has loaded: this one wants {one}.")
        if job.nozzle and not isinstance(nozzle, (int, float)):
            notes.append(f"I can't tell what nozzle it has: this one wants {job.nozzle:g} millimetres.")
        names = " ".join((m.called, *m.aliases, str(info.get("hostname") or "")))
        its = self._models(names) or self._models(" ".join(known_kinds()[m.kind].names))   # (an MK4, if they don't say)
        if (wants := self._models(job.model)) and not wants & its:
            notes.append(f"It was sliced for another model, {job.model}, as far as I can tell.")
        return True, "", " ".join(notes)

    def _models(self, text: str) -> set[str]:
        """The Prusa models named in a text. PrusaSlicer's names say more than the model: "MK4IS" and "MK4SMMU3" are for
        an MK4, "XL5" is for an XL."""
        return {re.sub(r"\W", "", hit) for hit in re.findall(r"(?<![a-z])(?:mk ?\d(?:\.\d)?|mini|xl|core[ -]?one)",
                                                             text.lower())}

    def _challenge(self, m: Machine) -> str:
        """The printer's Digest challenge, from a request with no credentials (it answers 401 with it)."""
        req = urllib.request.Request(f"http://{m.address}/api/v1/status", method="GET")
        try:
            with _PLAIN.open(req, timeout=HTTP_S) as r:
                r.read(1000)
        except urllib.error.HTTPError as e:
            e.read(1000)
            return str(e.headers.get("WWW-Authenticate") or "")
        return ""

    def _put(self, m: Machine, secret: dict, path: str, data: bytes, headers: dict) -> int:
        """One PUT of a whole file, signed in by Digest with the challenge asked for first: urllib's handler sends the
        body, takes the 401, and sends it all again -- twice the upload, if the printer even reads the first one
        to its end before it answers."""
        challenge = self._challenge(m)
        for tried in range(2):
            if not challenge.lower().startswith("digest "):
                raise ConnectionError("the printer asked for no Digest sign-in")
            auth = digest_header("PUT", path, secret.get("user", "maker"), secret.get("password", ""), challenge)
            status, challenge = self._send(m, path, data, {**headers, "Authorization": auth,
                                                           "Content-Type": "application/octet-stream"})
            # Sent again only for a nonce that went stale on the way, and only once: any other 401 is the password,
            # and the whole file went up a second time for it (the decision, 2026-12-21).
            if status != 401 or tried or not _stale(challenge):
                return status
        return 401

    BLOCK = 64 * 1024   # of a file going up: between two of them Puck looks whether the printer has answered already

    def _send(self, m: Machine, path: str, data: bytes, headers: dict) -> tuple[int, str]:
        """One PUT, its body block by block: (the status, a 401's challenge). A printer may answer before it has all of
        it, and hang up: no room for the file, a password it won't have. What it said is read then, not the broken
        connection that comes with it: "507, no room" was "I couldn't reach the Prusa" (a review, 2026-12-22). And they
        may want it stopped (called_off).

        Raises what the network raised while nothing of the file had gone, and _Cut once some of it had, or if it was
        stopped."""
        conn = http.client.HTTPConnection(m.address, timeout=HTTP_S)
        sent = 0
        try:
            conn.connect()
            # (what has gone is what the printer has, nearly: not megabytes still waiting in here to be sent)
            conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * self.BLOCK)
            conn.putrequest("PUT", path, skip_accept_encoding=True)
            for k, v in {**headers, "Content-Length": str(len(data)), "Connection": "close"}.items():
                conn.putheader(k, v)
            conn.endheaders()
            body, moved = memoryview(data), time.monotonic()
            with selectors.DefaultSelector() as ready:
                ready.register(conn.sock, selectors.EVENT_READ | selectors.EVENT_WRITE)
                while True:
                    if called_off(m.id):   # (closed with a reset: what is still on its way is dropped, not delivered)
                        conn.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                        raise _Cut(sent == len(data), "stopped")
                    can = next((events for _, events in ready.select(0.25)), 0)
                    if can & selectors.EVENT_READ:   # (it has answered, or hung up: getresponse says which)
                        break
                    if can:
                        try:
                            sent += conn.sock.send(body[sent:sent + self.BLOCK])
                        except OSError:   # (hung up as this block went: its answer may have come just before)
                            break
                        moved = time.monotonic()
                        if sent == len(data):
                            ready.modify(conn.sock, selectors.EVENT_READ)
                    elif time.monotonic() - moved > self.UPLOAD_S:
                        raise TimeoutError(f"nothing went, or came, for {self.UPLOAD_S:g} s")
            answer = conn.getresponse()
            answer.read(10_000)
            return answer.status, str(answer.getheader("WWW-Authenticate") or "")
        except _Cut:
            raise
        except (OSError, http.client.HTTPException) as e:
            if not sent:
                raise
            raise _Cut(sent == len(data), f"{type(e).__name__}: {e}") from e
        finally:
            conn.close()

    def start(self, m: Machine, secret: dict, job) -> Reading:
        """Send the waiting print to the printer's USB drive and start it, in one request, then watch until it is under
        way. Asked again first whether it can (ready): the yes may have come a while after the question."""
        ok, why, _ = self.ready(m, secret, job)
        if not ok:
            return Reading([why], ok=False)
        data = job.path.read_bytes()
        if hashlib.sha256(data).hexdigest()[:16] != job.sha:
            return Reading([f"{job.said} changed since I described it, so I didn't start it. Ask me again."], ok=False)
        path = "/api/v1/files/usb/" + urllib.parse.quote(job.path.name)
        if called_off(m.id):
            return Reading(["Okay, I didn't."], ok=False)
        try:
            status = self._put(m, secret, path, data, {"Overwrite": "?1", "Print-After-Upload": "?1"})
        except _Cut as e:
            log.warning("the connection to %s broke with %s of %s sent: %s", m.id, "all" if e.whole else "part",
                        job.name, e)
            return self._came_of_it(m, secret, job, cut=e)
        if status == 401:
            return Reading([f"{m.said} turned my password away, so nothing was sent."], ok=False)
        if status == 409:
            return Reading([f"{m.said} wouldn't take it: it's busy with something else."], ok=False)
        if status in (413, 507):
            return Reading([f"{m.said} has no room for {job.called}: make some on its USB drive, then ask me again."],
                           ok=False)
        if status not in (200, 201, 204):
            return Reading([f"{m.said} didn't take the file: it answered {status}."], ok=False)
        return self._came_of_it(m, secret, job)

    def _came_of_it(self, m: Machine, secret: dict, job, cut: "_Cut | None" = None) -> Reading:
        """What the printer did with the file it was sent. cut: it never said that it has it.

        From here the file is on the printer, or may be, to be printed: whatever the watching meets, it never says "it
        didn't start" without having seen so -- a status that timed out, or answered garbage, once the file was up had
        it said "I couldn't reach the Prusa, so it didn't start" while it heated up for the print, which stayed in the
        queue (the review, 2026-12-21); so did an answer lost on the way (another, 2026-12-22). What can't be told is
        said so (Reading.unsure), and the print is neither waiting nor lost (prints.doubt)."""
        until = ("started", "ATTENTION", "ERROR")
        if cut is not None and not cut.whole:   # (it can't have all of it: seen once to be doing nothing, that is that)
            time.sleep(2 * self.WATCH_EVERY_S)
            until += self.STARTABLE
        state = self._see(m, secret, self.WATCH_S, until=until)
        stopped = called_off(m.id)
        if state == "started":
            return Reading([f"It's too late: {m.called} has {job.called}, and is heating up for it. Stop it at its "
                            "screen." if stopped else f"It's under way: {m.called} is heating up for {job.called}."],
                           printing=True, busy=True)
        if state == "ATTENTION":
            return Reading([f"{m.said} has {job.called}, but wants you at its screen before it starts."],
                           ok=False, trouble=f"{m.said} needs your attention.")
        if cut is None:
            said = ("took the file, then showed an error" if state == "ERROR" else
                    f"has the file, but hasn't started it (it says {state.lower()}): look at its screen" if state else
                    "has the file, but didn't tell me whether it started it: look at its screen")
            return Reading([f"{m.said} {said}."], ok=False, unsure=True)
        # (as it was before it was sent anything -- but one that has all of the file, and was told to print it, may
        # still be checking it, or asking something at its screen: only a file it can't have whole is known not to have
        # started)
        if state in self.STARTABLE and not cut.whole:
            return Reading([f"I stopped sending it: {job.called} won't print." if stopped else
                            f"The connection to {m.called} broke while {job.called} went up, and it didn't start. "
                            "Ask me again."], ok=False)
        now = f" (it says {state.lower()})" if state else ""
        return Reading([(f"I stopped sending {job.called} to {m.called}, but I" if stopped else
                         f"The connection to {m.called} broke while {job.called} went up, so I") +
                        f" can't say whether it started{now}. Look at its screen."], ok=False, unsure=True)


class _Cut(ConnectionError):
    """The connection ended with a file on its way, and the printer said nothing: it broke, or was closed because they
    wanted it stopped. whole: all of the file had gone."""

    def __init__(self, whole: bool, why: str) -> None:
        super().__init__(why)
        self.whole = whole


def _paused(job_id: str) -> Reading:
    return Reading(["Paused. Say resume when you want it to go on." if job_id else "Paused. Resume it on the printer's screen."],
                   job_id=job_id)


def _pause_unanswered(m: Machine, still_printing: bool) -> Reading:
    """The answer to a pause was lost, and the printer wasn't seen to be paused since."""
    if still_printing:
        return Reading([f"The connection to {m.called} broke as I paused it, and it's still printing."], ok=False)
    return Reading([f"The connection to {m.called} broke as I paused it, so I can't say whether it did. Look at its "
                    "screen."], ok=False, unsure=True)


# ---- Elegoo resin printer (SDCP 3) ----

class _Elegoo:
    ACTS = {"pause"}
    ACT_S = 30.0       # (its answer to a pause lost, it is asked what it is doing, PAUSE_LOOKS times)
    PAUSE_LOOKS = 5
    _PRINT = {1: "homing", 2: "going down", 3: "exposing", 4: "lifting", 5: "pausing", 6: "paused", 7: "stopping",
              8: "stopped", 9: "finished", 10: "checking its file"}
    _MACHINE = {0: "is idle", 1: "is printing", 2: "is receiving a file", 3: "is running an exposure test",
                4: "is testing itself"}

    async def _ask(self, m: Machine, cmd: int, want: str) -> dict:
        """Send one request and return the first message on `want` ("status" or "response")."""
        import aiohttp
        board = str(m.extra.get("mainboard", ""))
        host, _, port = m.address.partition(":")
        request = {"Id": str(m.extra.get("brand_id", "")),
                   "Data": {"Cmd": cmd, "Data": {}, "RequestID": uuid.uuid4().hex, "MainboardID": board,
                            "TimeStamp": int(time.time()), "From": 0},
                   "Topic": f"sdcp/request/{board}"}
        timeout = aiohttp.ClientTimeout(total=HTTP_S * 2, connect=HTTP_S)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.ws_connect(f"ws://{host}:{port or 3030}/websocket", heartbeat=None,
                                          max_msg_size=1_000_000) as ws:
                await ws.send_str(json.dumps(request))
                deadline = time.monotonic() + HTTP_S
                while time.monotonic() < deadline:
                    msg = await ws.receive(timeout=max(0.1, deadline - time.monotonic()))
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        continue
                    try:
                        data = json.loads(msg.data)
                    except ValueError:
                        continue
                    if isinstance(data, dict) and str(data.get("Topic", "")).startswith(f"sdcp/{want}/"):
                        return data
        raise TimeoutError(f"no {want} from the printer")

    async def status(self, m: Machine, secret: dict) -> Reading:
        data = await self._ask(m, 0, "status")
        st = data.get("Status") or (data.get("Data") or {}).get("Status") or {}
        current = st.get("CurrentStatus")
        current = current[0] if isinstance(current, list) and current else current
        info = st.get("PrintInfo") or {}
        sub = info.get("Status")
        busy = current == 1 or sub in (1, 2, 3, 4, 5, 6, 7)
        printing = sub in (1, 2, 3, 4) or (current == 1 and sub not in (5, 6, 7, 8, 9))   # (paused isn't)
        name = str(info.get("Filename") or "").rsplit(".", 1)[0][:60]
        if busy:
            first = f"{m.said} is {self._PRINT.get(sub, 'printing')}" + (f" {name}" if name else "")
            if info.get("TotalLayer"):
                first += f": layer {info.get('CurrentLayer', 0)} of {info['TotalLayer']}"
            if info.get("TotalTicks") and info.get("CurrentTicks") is not None:
                first += f", about {_left((info['TotalTicks'] - info['CurrentTicks']) / 1000)} left"
            lines = [first + "."]
        else:
            lines = [f"{m.said} {self._MACHINE.get(current, 'is idle')}" +
                     (f"; its last print, {name}, {'finished' if sub == 9 else 'was stopped' if sub == 8 else 'ended'}"
                      if name and sub in (8, 9) else "") + "."]
        trouble = ""
        if info.get("ErrorNumber"):
            trouble = f"It reports error number {info['ErrorNumber']}."
            lines.append(trouble)
        # (its print's own states, in the words every printer shares: alerts.py)
        state = ("error" if trouble else "paused" if sub in (5, 6) else "stopped" if sub in (7, 8) else
                 "finished" if sub == 9 else "printing" if printing else "busy" if busy else "idle")
        layers, layer = info.get("TotalLayer"), info.get("CurrentLayer")
        percent = int(100 * layer / layers) if isinstance(layers, int) and layers > 0 and isinstance(layer, int) else None
        return Reading(lines, busy=busy, printing=printing, trouble=trouble, state=state, job=name if busy or sub in (8, 9)
                       else "", job_id=str(info.get("TaskId") or "") if busy else "", percent=percent)

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        reading = await self.status(m, secret)
        if not reading.printing:
            return Reading([f"{m.said} isn't printing, so there was nothing to pause."], ok=False)
        paused = _paused(reading.job_id)
        try:
            data = await self._ask(m, 129, "response")
        except Exception:  # noqa: BLE001 -- sent, perhaps, and the answer lost: what it does now says whether it paused
            seen = None
            for _ in range(self.PAUSE_LOOKS):
                await asyncio.sleep(1.0)
                seen = None
                with contextlib.suppress(Exception):
                    seen = await self.status(m, secret)
                    if seen.state == "paused":
                        return paused
            return _pause_unanswered(m, still_printing=seen is not None and seen.printing)
        ack = ((data.get("Data") or {}).get("Data") or {}).get("Ack")
        if ack == 0:
            return paused
        return Reading([f"{m.said} didn't pause: it answered {ack}."], ok=False)


# ---- reShape incubator (cloud) ----

class _Reshape:
    ACTS: set[str] = set()
    BASE = "https://api.reshapebiotech.com/v2"
    _JOB = {"Pending": "waiting to start", "Started": "imaging", "Running": "imaging", "Finished": "finished",
            "Stopped": "stopped", "Failed": "failed"}

    def _read(self, m: Machine, secret: dict) -> Reading:
        token = secret.get("token", "")
        if not token:
            return Reading([f"I don't have a key for {m.called} yet: reShape gives one through your customer "
                            "consultant."], ok=False)
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        base = str(m.extra.get("base") or self.BASE)
        if not (base.startswith("https://") or base.startswith(("http://127.0.0.1:", "http://localhost:"))):
            return Reading([f"I only send {m.called}'s key over an encrypted connection."], ok=False)
        group = m.extra.get("group")
        if not group:
            status, groups = _get_json(f"{base}/groups", headers)
            if status in (401, 403):
                return Reading([f"reShape turned my key away."], ok=False)
            if status != 200:
                return Reading([f"reShape answered with an error ({status})."], ok=False)
            items = groups.get("data") if isinstance(groups, dict) else groups if isinstance(groups, list) else []
            items = items if isinstance(items, list) else []
            group = items[0].get("id") if items and isinstance(items[0], dict) else None
            if not group:
                return Reading([f"reShape didn't tell me which group your plates are in."], ok=False)
        status, jobs = _get_json(f"{base}/groups/{urllib.request.quote(str(group), safe='')}/jobs?page=1&size=3",
                                 headers)
        if status in (401, 403):
            return Reading([f"reShape turned my key away."], ok=False)
        if status != 200 or not isinstance(jobs, dict):
            return Reading([f"reShape answered with an error ({status})."], ok=False)
        items = jobs.get("data") if isinstance(jobs.get("data"), list) else []
        if not items:
            return Reading([f"{m.said} has no imaging jobs yet."])
        job = items[0]
        name = str(job.get("name") or "its latest job")[:60]
        state = self._JOB.get(str(job.get("status")), str(job.get("status", "")).lower())
        busy = state in ("imaging", "waiting to start")
        lines = [f"{m.said}'s latest job, {name}, is {state}" +
                 (f", {_ago(a)}" if not busy and (a := _when(job.get("ended_at") or "")) is not None else "") + "."]
        if job.get("analysis_status") == "Finished":
            lines.append("Its analysis is done.")
        elif job.get("analysis_status") == "Processing":
            lines.append("Its analysis is still running.")
        return Reading(lines, busy=busy)

    async def status(self, m: Machine, secret: dict) -> Reading:
        return await asyncio.to_thread(self._read, m, secret)

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        return Reading([f"I only read {m.called}."], ok=False)


_PLAIN = opener()
OT2 = _OT2()
PRUSA = _Prusa()
ELEGOO = _Elegoo()
RESHAPE = _Reshape()


# ---- what each kind is to Puck (kinds.py) ----

def _lights_forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}(?:'?s|s|')?"
    the, on = "(?:the )?(?:deck )?lights?", f"(?:on|of|in|at|for) {n}"
    return [(rf"(?:turn|switch|put) {way} {n} (?:deck )?lights?|(?:turn|switch) {n} (?:deck )?lights? {way}|"
             rf"{n} (?:deck )?lights? {way}|lights? {way} (?:on|for) (?:the )?{name}|"
             rf"(?:turn|switch|put) {way} {the} {on}|(?:turn|switch) {the} (?:{way} {on}|{on} {way})",
             f"lights_{way}") for way in ("on", "off")]


def _print_forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}(?:'?s|s|')?"
    return [(rf"pause (?:(?:the (?:print|job)|printing) on )?{n}(?: print)?", "pause"),
            (rf"{_CANCEL} (?:(?:the print|printing) on )?{n}(?: print)?", "cancel")]


_PAUSE = {"pause": ("Pausing the print on {}.", "pause the print on {}")}
_PRINTER = dict(forms=_print_forms, says=_PAUSE, its_words=r"\bpause\b", acts="pause or stop a print",
                never="I don't start prints.")
# (the names: what a scientist calls them by, and as a recognizer may write them)
KINDS = (
    Kind("opentrons", "your OT-2", OT2, what="an Opentrons OT-2, the pipetting robot",
         names=("opentrons", "open trons", "open tron", "ot-2", "ot 2", "ot2", "ot two", "o t 2", "o t two", "oh tee 2", "robot",
                "liquid handler", "pipetting robot"),
         reads="check how it is and what it ran last", acts="stop a run or switch its deck lights",
         never="I don't start runs on it.", forms=_lights_forms, its_words=r"\blights?\b",
         says={"lights_on": ("Turning on {}'s lights.", "turn on {}'s lights"),
               "lights_off": ("Turning off {}'s lights.", "turn off {}'s lights")},
         address="its IP address (port 31950 is assumed)", halts="halts:OT2"),
    Kind("prusalink", "your Prusa printer", PRUSA, what="a filament 3D printer",
         names=("prusa", "prusa printer", "mk4", "mk 4", "mark 4", "filament printer", "fdm printer"),
         parts=("bed", "heat bed", "heatbed", "nozzle", "hotend", "hot end", "extruder"),
         reads="check how it is and how far along a print is",
         starts="start a print you put in its queue, once you tell me the bed is clear", halts="halts:Prusa",
         **_PRINTER),
    Kind("elegoo", "your resin printer", ELEGOO, what="an Elegoo resin 3D printer", names=("elegoo", "resin printer", "saturn", "mars"),
         reads="check how it is and how far along a print is", address="its IP address", halts="halts:Elegoo",
         **_PRINTER),
    Kind("reshape", "your incubator", RESHAPE, what="an incubator", names=("reshape", "incubator"), secret="its API key"),
)


def discover_elegoo(address: str, wait_s: float = 2.0) -> dict:
    """What an Elegoo printer at this address says it is (SDCP discovery, "M99999" to UDP 3000): its Data, with the
    brand Id. {} when it doesn't answer."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.3)
    try:
        s.sendto(b"M99999", (address.split(":")[0], 3000))
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            try:
                data, _ = s.recvfrom(8192)
            except socket.timeout:
                continue
            try:
                reply = json.loads(data)
            except ValueError:
                continue
            if isinstance(reply, dict) and isinstance(reply.get("Data"), dict):
                return {**reply["Data"], "Id": reply.get("Id", "")}
    finally:
        s.close()
    return {}
