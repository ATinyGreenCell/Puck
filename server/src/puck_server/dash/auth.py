"""Who may open the dashboard: whoever holds its token (data/dashboard_token, readable by Puck's user only).

An agent sends it on every request (Authorization: Bearer ...). A browser sends it once, to /api/v1/login, and gets a
session cookie for 30 days instead (HttpOnly, SameSite=Strict); the sessions are kept here, by the cookie's hash only,
and can be ended one at a time or all at once. Nothing is trusted for where it comes from: Tailscale's serve and
Funnel both hand requests on from this machine itself, so "from localhost" says nothing about who sent them.

A request must also name Puck by an address or a name of its own (Host): a web page elsewhere can't then reach Puck
through a name of its own that it points at this box (DNS rebinding). And every request that changes something
carries X-Puck: 1, which no other site's page can add without asking first (cross-site request forgery).
"""

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import tempfile
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

TOKEN_NAME = "dashboard_token"
SESSIONS_NAME = "dashboard_sessions.json"
COOKIE = "puck_dash"
# The name a session cookie is given whenever it is Secure (over HTTPS: tailscale serve). The prefix has the browser
# take it only from this very host over HTTPS, for every path and no other name: a page on another machine of the
# tailnet's domain (a sibling host) can't set one in its place (the audit, 2026-12-21). One under the old name is still
# read until it runs out, so nobody was signed out by the change; signing out clears both.
COOKIE_SECURE = "__Host-puck_dash"
SESSION_S = 30 * 24 * 3600
SEEN_EVERY_S = 15 * 60          # how often a session's last use is written down
MOST_SESSIONS = 50              # the oldest go past this
FAILS_FREE = 5                  # wrong tokens from one address before it has to wait
FAIL_WINDOW_S = 600.0
LONGEST_WAIT_S = 300.0


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _hash(cookie: str) -> str:
    return hashlib.sha256(cookie.encode("utf-8", "replace")).hexdigest()


def _made_with(token: str) -> str:
    """Which token a session was made with, as it is kept beside the session: a hash of it, never the token. A session
    opens only while that is still the token, so a new token ends every session made with the old one whenever it was
    made: a sign-in that had checked the old token just before it was replaced used to get a session after "every
    session ended", for 30 days (the audit, 2026-12-21)."""
    return hashlib.sha256(b"puck dashboard session of " + token.encode("utf-8", "replace")).hexdigest()[:16]


class Keys:
    """The token and the sessions of one data folder."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._token: tuple[tuple, str] | None = None     # ((mtime, size, inode), token)
        self._sessions: dict[str, dict] | None = None
        self._sessions_key: tuple | None = None   # the file as it was read: another process may write it (__main__)
        self._written = 0.0

    @property
    def token_file(self) -> Path:
        return self.folder / TOKEN_NAME

    @property
    def sessions_file(self) -> Path:
        return self.folder / SESSIONS_NAME

    def token(self) -> str:
        """Made the first time it is needed (64 hex digits: 256 bits); read again when the file changes (a new one
        made with python -m puck_server.dash new-token)."""
        with self._lock:
            return self._token_now()

    def _token_now(self) -> str:
        """token(), with the lock held."""
        path = self.token_file
        try:
            st = path.stat()
            key = (st.st_mtime_ns, st.st_size, st.st_ino)
            if self._token is not None and self._token[0] == key:
                return self._token[1]
            token = path.read_text(encoding="utf-8", errors="replace").strip()
            if len(token) >= 32:
                self._token = key, token
                return token
        except FileNotFoundError:
            pass
        token = secrets.token_hex(32)   # (an empty or cut-short file, from a full disk, is replaced: never kept)
        _write_private(path, token + "\n")
        st = path.stat()
        self._token = (st.st_mtime_ns, st.st_size, st.st_ino), token
        return token

    def is_token(self, given: str) -> bool:
        return hmac.compare_digest(given.encode("utf-8", "replace"), self.token().encode("utf-8"))

    def new_token(self) -> None:
        """A new token; every session ends with the old one. Agents fetch it again (tools/puck dash)."""
        with self._lock:
            _write_private(self.token_file, secrets.token_hex(32) + "\n")
            self._token = None
        self.end_all()

    # -- sessions

    def _file_key(self) -> tuple | None:
        try:
            st = self.sessions_file.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size, st.st_ino

    def _load(self) -> dict[str, dict]:
        key = self._file_key()
        if self._sessions is None or key != self._sessions_key:
            try:
                raw = json.loads(self.sessions_file.read_text(encoding="utf-8"))
                found = raw.get("sessions") if isinstance(raw, dict) else None
                self._sessions = {k: v for k, v in (found or {}).items()
                                  if isinstance(v, dict) and isinstance(v.get("until"), (int, float))}
            except (OSError, ValueError, AttributeError):
                self._sessions = {}
            self._sessions_key = key
        return self._sessions

    def _save(self) -> None:
        sessions = self._load() if self._sessions is None else self._sessions
        _write_private(self.sessions_file, json.dumps({"sessions": sessions}, indent=1, sort_keys=True) + "\n")
        self._sessions_key = self._file_key()
        self._written = time.time()

    def _keep(self) -> None:
        """_save, where it isn't what was asked for. On a full disk every page and every sign-in was a 500, and this is
        where one looks for what is wrong (2026-12-22): the sessions then hold until Puck restarts, and are written
        with whatever is written next. Ending one is what was asked for, and says when it couldn't be (_save)."""
        self._written = time.time()   # (tried again in SEEN_EVERY_S, not at every request)
        try:
            self._save()
        except OSError as e:
            log.warning("dashboard: couldn't write down who is signed in (%s): it holds until a restart", e)

    def new_session(self, agent: str = "", now: float | None = None, made_with: str | None = None) -> str:
        """A session for a browser that signed in with the token made_with (the token now if not said)."""
        now = time.time() if now is None else now
        cookie = secrets.token_urlsafe(32)
        with self._lock:
            sessions = self._load()
            for k in [k for k, v in sessions.items() if v["until"] <= now]:
                del sessions[k]
            while len(sessions) >= MOST_SESSIONS:
                del sessions[min(sessions, key=lambda k: sessions[k].get("made", 0))]
            sessions[_hash(cookie)] = {"made": now, "until": now + SESSION_S, "seen": now, "agent": agent[:80],
                                       "of": _made_with(self._token_now() if made_with is None else made_with)}
            self._keep()
        return cookie

    def _open(self, s: dict, now: float) -> bool:
        """In date, and made with the token there is now (one kept before sessions said which token made them says
        nothing: it was made with this one, or a new token since ended it)."""
        return s["until"] > now and s.get("of") in (None, _made_with(self._token_now()))

    def session(self, cookie: str, now: float | None = None) -> dict | None:
        """The session this cookie opens, or None (none such, or ended, or out of date, or made with another token)."""
        if not cookie or len(cookie) > 200:
            return None
        now = time.time() if now is None else now
        with self._lock:
            found = self._load().get(_hash(cookie))
            if found is None or not self._open(found, now):
                return None
            found["seen"] = now
            if now - self._written > SEEN_EVERY_S:
                self._keep()
            return {"id": _hash(cookie)[:12], **{k: v for k, v in found.items() if k != "of"}}

    def end(self, cookie: str) -> bool:
        with self._lock:
            gone = self._load().pop(_hash(cookie), None) is not None
            if gone:
                self._save()
            return gone

    def end_all(self) -> int:
        with self._lock:
            n = len(self._load())
            self._sessions = {}
            self._save()
            return n

    def listing(self, now: float | None = None) -> list[dict]:
        """The sessions that still open, last seen first (one out of date, or of an old token, signs nobody in)."""
        now = time.time() if now is None else now
        with self._lock:
            return [{"id": k[:12], "made": v.get("made"), "until": v["until"], "seen": v.get("seen"),
                     "agent": v.get("agent", "")} for k, v in sorted(self._load().items(), key=lambda kv: -kv[1].get("seen", 0))
                    if self._open(v, now)]


class Doorman:
    """Wrong tokens, by the address they came from: after FAILS_FREE in FAIL_WINDOW_S, that address waits, longer each
    time (a 256-bit token can't be guessed anyway: this keeps the log and the box quiet). Every other address goes on
    as before, and the right token never waits, from anywhere: behind `tailscale serve` every request comes from this
    machine itself, so the address is everyone's (an agent still sending an old token kept the owner out, until
    2026-12-21)."""

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def wait(self, remote: str, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        with self._lock:
            fails = [t for t in self._fails.get(remote, []) if now - t < FAIL_WINDOW_S]
            if fails:
                self._fails[remote] = fails
            else:
                self._fails.pop(remote, None)
            over = len(fails) - FAILS_FREE
            if over < 0:
                return 0.0
            return max(0.0, fails[-1] + min(LONGEST_WAIT_S, 2.0 ** (over + 1)) - now)

    def failed(self, remote: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._fails.setdefault(remote, []).append(now)
            if len(self._fails) > 1000:   # (a flood from many addresses: the oldest first)
                for k in sorted(self._fails, key=lambda k: self._fails[k][-1])[:500]:
                    del self._fails[k]

    def passed(self, remote: str) -> None:
        with self._lock:
            self._fails.pop(remote, None)


def host_of(value: str) -> str:
    """The name or address in a Host header or an Origin, lower case, without a port or brackets."""
    value = value.strip().lower()
    if "://" in value:
        value = value.split("://", 1)[1].split("/", 1)[0]
    if value.startswith("["):
        return value[1:].split("]", 1)[0]
    if value.count(":") == 1:
        value = value.split(":", 1)[0]
    return value.rstrip(".")


def same_origin(origin: str, host: str) -> bool:
    """An Origin header from this very page: the same name AND port as the request's Host (a check on the name alone
    let http://localhost:9999 through: any other service on the box's addresses -- the review)."""
    o = origin.strip().lower()
    if "://" not in o:
        return False
    netloc = o.split("://", 1)[1].split("/", 1)[0]
    return bool(netloc) and netloc.rstrip(".") == host.strip().lower().rstrip(".")


def own_names(extra: tuple[str, ...] = ()) -> set[str]:
    """The names Puck answers to here: this machine's, on the network (.local) and on the tailnet, and localhost."""
    names = {"localhost"}
    try:
        me = socket.gethostname().lower().rstrip(".")
    except OSError:
        me = ""
    if me:
        names |= {me, f"{me}.local", me.split(".", 1)[0]}
    for name in extra:
        name = (name or "").strip().lower().rstrip(".")
        if name:
            names |= {name, name.split(".", 1)[0]}
    names |= {n.strip().lower().rstrip(".") for n in os.environ.get("PUCK_DASH_HOSTS", "").split(",") if n.strip()}
    return names


def host_ok(host_header: str, names: set[str]) -> bool:
    """A Host naming Puck: one of its own names, or an address written out (a page can't rebind those: its origin would
    be the address itself, and that origin gets no cookie of ours and no answer it may read)."""
    host = host_of(host_header or "")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return host in names
