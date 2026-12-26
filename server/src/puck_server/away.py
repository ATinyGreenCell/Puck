"""Puck away from home: the way in through Tailscale Funnel, the puck's key and pairing, and the
Wi-Fi networks it should know.

The LAN listener (0.0.0.0:PUCK_PORT) is unchanged. The away listener is bound to 127.0.0.1 only
(PUCK_AWAY_PORT, 8443): it sees nothing but what Tailscale Funnel forwards from
https://<this machine>.<tailnet>.ts.net, and it never serves the debug endpoints (Funnel's traffic
arrives from localhost, which the debug endpoints trust on the LAN listener). Everything on it must
come from a paired puck:
  - the config check carries X-Puck-Key, the puck's own random 256-bit key;
  - the voice channel carries a token that only an authenticated config check hands out;
  - downloads use signed, expiring links that only an authenticated config check hands out.
A key the server hasn't seen is kept as pending, with a 6-character code derived from it that the
puck shows on its screen, until someone approves it here (tools/puck-net pair).

Wi-Fi networks (data/wifi.json) go to the puck sealed with its key (AES-256-GCM) in the config
check's reply, on either listener: only that puck can open them, so no password crosses a network in
the clear, and a fake server on someone else's network can't hand it networks or a new way home."""

import base64
import bisect
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

log = logging.getLogger("puck.away")

KEY = re.compile(r"[0-9a-f]{64}")
NONCE = re.compile(r"[0-9a-f]{32}")
# A watch's voice token at home is made for one config check (token_for_check). It opens the voice channel for this long
# after it: the watch does so at once, and by its own time limits within 20 s of asking, however slow the link. One
# question asks at the address set up, at the one last found and at each one announced, side by side: this many tokens
# may be out for one device, and past that the oldest goes.
CHECK_TOKEN_S = 120
CHECK_TOKENS_KEPT = 8
# What a paired body has shown of itself, written beside its key and true until it is paired again (Away.show):
#   proves         it can prove its key at home: what a check without a proof says of it isn't kept any more
#   token_a_check  it asks before it opens a voice channel, every time (a watch): it gets a token for each check
#   sealed         it can work that token out itself: it is never sent one again (sealed_token)
SHOWN = ("proves", "token_a_check", "sealed")
# A watch says that it can by beginning its X-Puck-Nonce with these digits, and 20 random ones after them. Its proof is
# made over that number, so nobody on the way can take the wish out of it; and a server that doesn't know the wish takes
# it for a number like any other. (An older app's begins so by chance once in 2**48.)
SEALED_NONCE = "5ea1ed5ea1ed"
TOKEN = re.compile(r"[0-9a-f]{32}")
EXPIRES = re.compile(r"[0-9]{1,12}")
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
CODE = re.compile(r"[0-9A-F]{6}")
_HOSTNAME = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
_PSK_HEX = re.compile(r"[0-9a-fA-F]{64}")

# Pending requests are never pushed out by newer ones (a stranger who knows the puck's MAC, which is
# on the air, could otherwise crowd out its real request): when full, new keys are turned away and the
# device is marked contested, and a contested device can't be approved until the requests expire.
# A pairing code is a keyed hash (the server's secret), never a plain hash of the key: anyone could
# make a key whose plain hash shows the code on the owner's puck in seconds (audit, 2026-12-13). A
# code is only handed out for a request that is kept, and one address may keep only a few.
PENDING_PER_DEVICE = 4
PENDING_PER_SOURCE = 4
PENDING_TOTAL = 32
WARN_EVERY_S = 60        # the same kind of warning about strangers, at most this often
PENDING_TTL_S = 24 * 3600
PENDING_AT_MOST_S = 7 * 24 * 3600   # however often it is repeated
MAX_CONTESTED = 64
# A signed download link works this long. Asset links are saved by the puck and retried at later
# boots (5 tries), so not an hour: a week.
DOWNLOAD_TTL_S = 7 * 24 * 3600
MAX_NETWORKS = 10        # what the puck can store (esp-wifi-connect's SsidManager)
MAX_REMOVED = 32
DETECT_EVERY_S = 600     # this machine's tailnet name
DETECT_RETRY_S = 60
HOME_EVERY_S = 60        # the Wi-Fi network this machine is on
BOX_INFO = b"puck-net box v1"


# ---- the puck's key and what is sealed with it ------------------------------------------------

def same(given: str, expected: str) -> bool:
    """Two secrets compared in constant time, whatever text they are (compare_digest refuses non-ASCII str)."""
    return hmac.compare_digest(given.encode("utf-8", "surrogateescape"), expected.encode("utf-8", "surrogateescape"))


def _box_key(key: str) -> bytes:
    return hashlib.sha256(BOX_INFO + bytes.fromhex(key)).digest()


def seal(key: str, device: str, payload: dict) -> str:
    """AES-256-GCM under a key derived from the puck's own, bound to its device id: base64 of
    nonce (12) + ciphertext + tag (16). The puck opens it with the same derivation."""
    nonce = secrets.token_bytes(12)
    data = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.b64encode(nonce + AESGCM(_box_key(key)).encrypt(nonce, data, device.encode())).decode()


def unseal(key: str, device: str, box: str) -> dict:
    """The other half of seal() (the puck does this; here for tests and checks)."""
    raw = base64.b64decode(box)
    return json.loads(AESGCM(_box_key(key)).decrypt(raw[:12], raw[12:], device.encode()))


def network_problem(ssid, password) -> str | None:
    """Why a network can't be stored on the puck, or None. password None = keep whatever the
    puck has (only the home flag changes); "" = an open network."""
    if not isinstance(ssid, str) or not ssid or "\0" in ssid or len(ssid.encode()) > 32:
        return "the network name must be 1 to 32 bytes"
    if password is None or password == "":
        return None
    if not isinstance(password, str):
        return "the password must be text"
    if _PSK_HEX.fullmatch(password) or (8 <= len(password) <= 63 and password.isascii()
                                        and password.isprintable()):
        return None
    return "a Wi-Fi password is 8 to 63 printable ASCII characters (or 64 hex digits)"


# ---- files ----------------------------------------------------------------------------------

def _write_private(path: Path, text: str) -> None:
    """Atomic, 0600, never through a leftover file or a symlink."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with open(fd, "w", closefd=True) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read_json(path: Path, default):
    """A JSON file, or `default` if there is none. A damaged one is set aside (never overwritten
    in place) and logged loudly."""
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError) as e:
        aside = path.with_name(f"{path.name}.bad-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            os.replace(path, aside)
            log.error("%s is unusable (%s): set aside as %s, starting empty", path.name, e, aside.name)
        except OSError as e2:
            log.error("%s is unusable (%s) and couldn't be set aside (%s)", path.name, e, e2)
        return default


class UsedOnce:
    """The numbers (X-Puck-Nonce) proofs of a key came with, each taken once and never again: a line each in the file,
    and 8 bytes each in memory (a puck on its charger asks every two minutes: a quarter of a million a year). They were
    kept in memory alone, 256 a device, so a proof overheard on the home Wi-Fi was good again after 256 more, or once
    Puck had restarted (2026-12-22)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._unwritten: list[int] = []
        try:
            text = path.read_text(encoding="ascii", errors="replace")
        except FileNotFoundError:
            text = ""
        except OSError as e:
            log.error("can't read %s (%s): a proof used before this start could be played back", path.name, e)
            text = ""
        self._used = array("Q", sorted(int(x, 16) for x in text.split() if re.fullmatch(r"[0-9a-f]{16}", x)))

    def first_time(self, nonce: str) -> bool:
        number = int(nonce[-16:], 16)   # (half of it tells them apart: one in 2**64 is taken for another)
        at = bisect.bisect_left(self._used, number)
        if at < len(self._used) and self._used[at] == number:
            return False
        self._used.insert(at, number)
        self._unwritten.append(number)
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            with open(fd, "w", encoding="ascii") as f:   # (a new line first: one cut short spoils no other)
                f.write("".join(f"\n{n:016x}" for n in self._unwritten))
            self._unwritten.clear()
        except OSError as e:
            if len(self._unwritten) == 1:   # (said once, until it works again: they are all written then)
                log.warning("couldn't write to %s (%s): a proof used now could be played back after a restart",
                            self.path.name, e)
        return True


def _secret(path: Path) -> bytes:
    try:
        text = path.read_text().strip()
        if KEY.fullmatch(text):
            return bytes.fromhex(text)
        log.error("%s is malformed: making a new one (the puck gets new links at its next check-in)",
                  path.name)
    except FileNotFoundError:
        pass
    secret = secrets.token_bytes(32)
    _write_private(path, secret.hex() + "\n")
    return secret


# ---- what this machine is: its tailnet name, its Wi-Fi --------------------------------------

def _source(remote: str) -> str:
    """Who is asking, for counting: an IPv6 connection has 2**64 addresses of its own to ask from."""
    try:
        address = ipaddress.ip_address(remote)
    except ValueError:
        return remote
    return str(ipaddress.ip_network((address, 64), strict=False)) if address.version == 6 else remote


def tailscale_name() -> str | None:
    """This machine's MagicDNS name (your-server.your-tailnet.ts.net), or None."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=5,
                             check=True).stdout
        name = str(json.loads(out)["Self"]["DNSName"]).rstrip(".").lower()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    return name if _HOSTNAME.fullmatch(name) and name.endswith(".ts.net") else None


def _targets(config) -> Iterator[str]:
    """Where a serve configuration leads, however deep in it that is said ("Proxy": "http://127.0.0.1:8443"): every
    string but the keys, which are what it is asked at."""
    if isinstance(config, str):
        yield config
    for value in config.values() if isinstance(config, dict) else config if isinstance(config, list) else ():
        yield from _targets(value)


def tailscale_leads_to(port: int) -> bool | None:
    """Whether Tailscale leads anybody to this port of this machine: the internet (Funnel), or only one's own devices
    (Serve). None when it can't say."""
    try:
        out = subprocess.run(["tailscale", "serve", "status", "--json"], capture_output=True, timeout=5,
                             check=True).stdout
        return any(re.search(rf"(?:^|:){port}(?:/|$)", to) for to in _targets(json.loads(out)))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def wifi_ssid() -> str | None:
    """The Wi-Fi network this machine is on, from NetworkManager (cached scan, no rescan)."""
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list",
                              "--rescan", "no"], capture_output=True, text=True, timeout=5,
                             check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if line.startswith("yes:"):
            ssid = re.sub(r"\\(.)", r"\1", line[4:])  # nmcli -t escapes ':' and '\'
            return ssid if network_problem(ssid, None) is None else None
    return None


@dataclass(frozen=True)
class Links:
    """Where the puck reaches this server, for the URLs handed back to it."""
    base: str                    # "http://192.168.1.10:8000" or "https://your-server.your-tailnet.ts.net"
    away: "Away | None" = None   # set: downloads are signed for `device`
    device: str = ""

    @property
    def voice(self) -> str:
        scheme, rest = self.base.split("://", 1)
        return f"{'wss' if scheme == 'https' else 'ws'}://{rest}/xiaozhi/v1/"

    def download(self, path: str) -> str:
        if self.away is None:
            return self.base + path
        return self.base + self.away.sign(path, self.device)


class Away:
    def __init__(self, data_dir: Path, host: str = "", detect: bool = True) -> None:
        self.dir = data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        host = (host or "").strip().lower().rstrip(".")
        if host and not _HOSTNAME.fullmatch(host):
            log.error("PUCK_AWAY_HOST=%r isn't a host name: ignoring it", host)
            host = ""
        self.configured_host = host
        self._detect = detect
        self._detected: str | None = None
        self.port = 0                         # its listener's (app.start_away_listener)
        self._led_to: bool | None = None      # whether Tailscale leads anybody to it (None: it can't say)
        self.came_in = False                  # whether somebody came to it through a proxy, whichever that was
        self.secret = _secret(data_dir / "away_secret")
        self.keys_file = data_dir / "puck_keys.json"
        self.wifi_file = data_dir / "wifi.json"
        self.home_file = data_dir / "home_wifi.json"
        self.keys: dict[str, dict] = self._load_keys()
        self._still_in_file: set[str] = set()   # unpaired, but the file couldn't be written: a restart would undo it
        self.pending: dict[str, list[dict]] = {}
        self.contested: dict[str, float] = {}  # device -> when a key for it was turned away
        self._warned: dict[str, tuple[float, int]] = {}  # kind -> (last logged, how many not)
        home = _read_json(self.home_file, {})
        self._home_wifi: str | None = home.get("ssid") if isinstance(home, dict) else None
        self._wifi_cache: tuple[tuple, dict] | None = None
        self._thread: threading.Thread | None = None
        self._proofs = UsedOnce(data_dir / "proofs_used")   # the nonces proofs came with (proof_ok)
        # device -> the voice tokens out for its config checks at home: the address each was given to, and until when
        self._check_tokens: dict[str, dict[str, tuple[str, float]]] = {}

    # -- this machine

    def start(self) -> None:
        """Learn this machine's tailnet name and Wi-Fi in the background (never on the event loop:
        each is a subprocess)."""
        if not self._detect or self._thread is not None:
            return

        def loop() -> None:
            next_name = next_home = next_led = 0.0
            while True:
                now = time.monotonic()
                if not self.configured_host and now >= next_name:
                    name = tailscale_name()
                    if name and name != self._detected:
                        log.info("away from home, the puck reaches this server at https://%s/", name)
                    self._detected = name or self._detected
                    next_name = now + (DETECT_EVERY_S if name else DETECT_RETRY_S)
                if self._detected and now >= next_led:
                    led, self._led_to = self._led_to, tailscale_leads_to(self.port)
                    if led and self._led_to is False:
                        self.came_in = False   # (by the way in that has just been shut)
                    next_led = now + DETECT_RETRY_S
                if now >= next_home:
                    ssid = wifi_ssid()
                    if ssid and ssid != self._home_wifi:
                        self._set_home_wifi(ssid)
                    next_home = now + HOME_EVERY_S
                time.sleep(5)

        self._thread = threading.Thread(target=loop, name="away-detect", daemon=True)
        self._thread.start()

    def _set_home_wifi(self, ssid: str) -> None:
        """Only shown (puck-net), never acted on: a network is home when marked so by hand."""
        log.info("this machine is on Wi-Fi %r (if that's home: puck-net wifi home %r)", ssid, ssid)
        self._home_wifi = ssid
        try:
            _write_private(self.home_file, json.dumps({"ssid": ssid}) + "\n")
        except OSError as e:
            log.warning("couldn't save %s (%s)", self.home_file.name, e)

    def host(self) -> str | None:
        return self.configured_host or self._detected

    def reached(self) -> bool:
        """Whether anybody can come in from outside, for all this machine knows: it was told the way in, somebody came by
        one, or Tailscale leads here. (The listener is up on every install, and a tailnet name says nothing either: the
        dashboard is served by it where Puck itself stays at home.)"""
        return bool(self.configured_host or self.came_in or self._detected and self._led_to is not False)

    def ota_url(self) -> str:
        host = self.host()
        return f"https://{host}/xiaozhi/ota/" if host else ""

    def links(self, device: str, request_host: str = "") -> Links | None:
        """The away URLs for this puck: the configured or detected name, else the Host it used."""
        host = self.host()
        if not host:
            request_host = request_host.split(":", 1)[0].strip().lower().rstrip(".")
            host = request_host if _HOSTNAME.fullmatch(request_host) else ""
        return Links(f"https://{host}", self, device) if host else None

    # -- keys and pairing

    def _load_keys(self) -> dict[str, dict]:
        raw = _read_json(self.keys_file, {})
        keys = {}
        for device, info in (raw.items() if isinstance(raw, dict) else ()):
            if MAC.fullmatch(str(device)) and isinstance(info, dict) and KEY.fullmatch(str(info.get("key"))):
                keys[device] = {"key": info["key"], "paired": str(info.get("paired", "")),
                                **{what: True for what in SHOWN if info.get(what) is True}}
        return keys

    def _save_keys(self) -> None:
        _write_private(self.keys_file, json.dumps(self.keys, indent=2) + "\n")
        self._still_in_file.clear()

    def shown(self, device: str, what: str) -> bool:
        return (self.keys.get(device) or {}).get(what) is True

    def show(self, device: str, *what: str) -> None:
        """A paired body has shown this of itself (SHOWN), in a config check that proved its key. From then on it is
        held to it, after a restart too: what is less safe is no longer taken for it, whoever asks."""
        if device not in self.keys or all(self.shown(device, w) for w in what):
            return
        self.keys[device].update({w: True for w in what})
        try:
            self._save_keys()
        except OSError as e:
            log.warning("couldn't write down what %s has shown (%s, %s): it holds until a restart", device,
                        ", ".join(what), e)

    def key_for(self, device: str) -> str | None:
        info = self.keys.get(device)
        return info["key"] if info else None

    def code_for(self, device: str, key: str) -> str:
        """The pairing code for this puck's key: what the server tells the puck to show. Keyed with
        the server's secret, so nobody can make a key that shows the same code."""
        return self._mac("pair", device, key)[:6].upper()

    def check_key(self, device: str, key: str, remote: str = "") -> bool:
        """True if `key` is this puck's paired key. Any other key is kept as pending, for
        approval: a stranger's attempts are bounded and expire."""
        known = self.key_for(device)
        if known is not None and same(key, known):
            return True
        self._note_pending(device, key, remote)
        return False

    def pending_code(self, device: str, key: str) -> str | None:
        """The code to show for a key that is waiting to be paired, or None if it isn't kept (then
        no code: a code for a request nobody can approve would only help someone guess)."""
        return next((e["code"] for e in self.pending.get(device, []) if same(key, e["key"])), None)

    def _note_pending(self, device: str, key: str, remote: str) -> None:
        now = time.time()
        self._expire_pending(now)
        entries = self.pending.get(device, [])
        for entry in entries:
            if same(key, entry["key"]):   # (a waiting key becomes the puck's own once approved)
                entry["last"] = now
                return
        from_there = sum(_source(e["from"]) == _source(remote) for es in self.pending.values() for e in es) \
            if remote else 0
        if len(entries) >= PENDING_PER_DEVICE or sum(map(len, self.pending.values())) >= PENDING_TOTAL \
                or from_there >= PENDING_PER_SOURCE:
            self._warn("turned away", "turned away pairing requests (%s, via %s): too many waiting",
                       device, remote or "?")
            # Fresh marks are never pushed out (that would make a contested puck approvable again);
            # past the cap, the codes alone keep a stranger's key from being mistaken for the puck's.
            if device in self.contested or len(self.contested) < MAX_CONTESTED:
                self.contested[device] = now
            return
        self._warn("pairing", "pairing request from %s (via %s): approve the code on its screen with "
                   "tools/puck-net pair", device, remote or "?")
        self.pending.setdefault(device, []).append(
            {"key": key, "code": self.code_for(device, key), "first": now, "last": now, "from": remote})

    def _warn(self, kind: str, message: str, *args) -> None:
        """A warning about strangers' requests, at most once a minute per kind: anyone can send
        them, and a flood must not wash the real log away (journald drops what's over its rate)."""
        now = time.monotonic()
        last, quiet = self._warned.get(kind, (0.0, 0))
        if now - last < WARN_EVERY_S and last:
            self._warned[kind] = (last, quiet + 1)
            return
        self._warned[kind] = (now, 0)
        log.warning(message + (f" ({quiet} more like it in the last minute)" if quiet else ""), *args)

    def _expire_pending(self, now: float) -> None:
        self.pending = {d: kept for d, es in self.pending.items()
                        if (kept := [e for e in es if now - e["last"] < PENDING_TTL_S
                                     and now - e["first"] < PENDING_AT_MOST_S])}
        self.contested = {d: t for d, t in self.contested.items() if now - t < PENDING_TTL_S}

    def pending_list(self) -> list[dict]:
        self._expire_pending(time.time())
        return [{"device": d, "code": e["code"], "first": int(e["first"]), "last": int(e["last"]),
                 "from": e["from"]} for d, es in self.pending.items() for e in es]

    def approve(self, code: str, device: str = "", replace: bool = False) -> str:
        """Pair the pending key with this code (and device, if given). Returns the device paired.
        A puck that is paired already keeps its key unless replace=True. Raises ValueError saying
        why not, and OSError when it can't be written down: then nothing has changed."""
        code = code.strip().upper().replace(" ", "").replace("-", "")
        if not CODE.fullmatch(code):
            raise ValueError("the code is the 6 characters the puck shows, e.g. 4F2A91")
        self._expire_pending(time.time())
        found = [(d, e) for d, es in self.pending.items() for e in es
                 if e["code"] == code and (not device or d == device)]
        if not found:
            raise ValueError(f"no pending pairing with code {code}: is the puck showing it right now?")
        if len({d for d, _ in found}) > 1:
            raise ValueError(f"several pucks are waiting with code {code}: say which (--device)")
        device, entry = found[0]
        if device in self.keys and not replace:
            raise ValueError(f"{device} is already paired with another key. If the puck itself lost its "
                             "key (it was erased), pair it again with --replace.")
        # Only one key may have asked as this puck: a second one (even with the same code: 6 hex
        # digits can be matched by trying keys) means someone else is trying to pair as it.
        if len(self.pending.get(device, [])) > 1 or device in self.contested:
            raise ValueError(f"more than one key has asked to pair as {device} in the last day, so "
                             "someone else may be trying to pair as your puck. Run puck-net unpair "
                             f"{device}, wait for the puck to ask again, and compare its code.")
        before = dict(self.keys)
        self.keys[device] = {"key": entry["key"], "paired": time.strftime("%Y-%m-%d %H:%M:%S")}
        try:
            self._save_keys()
        except OSError:
            self.keys = before   # (or a restart would undo it, and take the key it replaced again)
            raise
        self._check_tokens.pop(device, None)
        self.pending.pop(device, None)
        log.info("paired %s (code %s)", device, code)
        return device

    def forget_pending(self) -> int:
        """Everyone waiting to pair, gone: what to do when strangers fill the list. A real puck or watch asks
        again by itself."""
        n = sum(map(len, self.pending.values()))
        self.pending, self.contested = {}, {}
        return n

    def unpair(self, device: str) -> bool:
        """Its key opens nothing from here on, whatever becomes of the file. Raises OSError when that couldn't be
        written: a restart would pair it again, so it is there to be unpaired until it is."""
        self.pending.pop(device, None)
        self.contested.pop(device, None)
        self._check_tokens.pop(device, None)
        if self.keys.pop(device, None) is None and device not in self._still_in_file:
            return False
        self._still_in_file.add(device)
        self._save_keys()
        log.info("unpaired %s: it can't come in from away until it is paired again", device)
        return True

    # -- tokens and signed links (each tied to the paired key: re-pairing or unpairing voids them)

    def _mac(self, *parts: str) -> str:
        return hmac.new(self.secret, "|".join(parts).encode(), hashlib.sha256).hexdigest()[:32]

    def voice_token(self, device: str) -> str:
        key = self.key_for(device)
        return self._mac("voice", device, key) if key else ""

    def voice_token_ok(self, device: str, token: str) -> bool:
        expected = self.voice_token(device)  # (compare_digest raises on non-ASCII text: check first)
        return bool(expected) and TOKEN.fullmatch(token) is not None and hmac.compare_digest(expected, token)

    def lan_token(self, device: str, proved: bool = True) -> str:
        """A paired body's voice token at home. Its own, like voice_token, and void the same way, but not that
        one: the reply that hands it over travels the LAN in plain HTTP, and what is overheard there must
        not also open the way in through Funnel. `proved=False`: the one a config check without a proof of the key
        gets (an older watch app's, at home): it opens the channel, but nothing only the key may do (fixes/).

        Both stay the same for as long as the pairing lasts. The bench puck needs that: it keeps the one it got as it
        started. A watch that proves its key gets token_for_check instead."""
        key = self.key_for(device)
        return self._mac("lan voice" if proved else "lan voice unproven", device, key) if key else ""

    def lan_token_ok(self, device: str, token: str, proved: bool = True) -> bool:
        if proved and self.shown(device, "token_a_check"):
            return False
        expected = self.lan_token(device, proved)
        return bool(expected) and TOKEN.fullmatch(token) is not None and hmac.compare_digest(expected, token)

    def token_for_check(self, device: str, address: str) -> str:
        """A paired watch's voice token at home, for the config check being answered and no other. The lasting one goes
        over the Wi-Fi in plain HTTP twice a conversation, and whoever overheard one conversation was that watch from
        then on: at home, off it and after a restart (2026-12-22). This one is random, and opens the channel for
        CHECK_TOKEN_S, from the address that asked, until a channel it opened has said hello (spend). Until then it
        may do so again: when a connection breaks as it opens, the watch's HTTP client sends the same request twice."""
        token = secrets.token_hex(16)
        self._give_out(device, token, address)
        return token

    def sealed_token(self, device: str, address: str, nonce: str) -> str:
        """The same for a watch that works its token out itself (SEALED_NONCE): it is sent only a salt, returned here,
        and its token is the hex of HMAC-SHA256(key, "voice:<nonce>\\n<Device-Id>\\n<salt>"). A proof is as good from
        whoever passes it on, and on a strange Wi-Fi the watch sends its own to whatever has the address it was set up
        with: a stand-in there handed it to the real Puck, and got the watch's token (2026-12-22)."""
        salt = secrets.token_hex(16)
        token = hmac.new(bytes.fromhex(self.keys[device]["key"]), f"voice:{nonce}\n{device}\n{salt}".encode(),
                         hashlib.sha256).hexdigest()
        self._give_out(device, token, address)
        return salt

    def _give_out(self, device: str, token: str, address: str) -> None:
        now = time.monotonic()
        out = {t: w for t, w in self._check_tokens.get(device, {}).items() if now < w[1]}
        while len(out) >= CHECK_TOKENS_KEPT:
            del out[next(iter(out))]
        out[token] = (address, now + CHECK_TOKEN_S)
        self._check_tokens[device] = out

    def check_token_ok(self, device: str, token: str, address: str) -> bool:
        return any(same(token, t) and address == to and time.monotonic() < until
                   for t, (to, until) in self._check_tokens.get(device, {}).items())

    def spend(self, device: str, token: str) -> None:
        """A channel opened with this token has said hello: it opens no other."""
        self._check_tokens.get(device, {}).pop(token, None)

    def sign(self, path: str, device: str, now: float | None = None) -> str:
        expires = str(int((time.time() if now is None else now) + DOWNLOAD_TTL_S))
        mac = self._mac("get", path, device, expires, self.key_for(device) or "")
        return f"{path}?d={quote(device, safe='')}&e={expires}&t={mac}"

    def signed_device(self, path: str, query) -> str | None:
        """The paired puck a signed download link was made for, or None if it isn't valid."""
        device, expires, mac = query.get("d", ""), query.get("e", ""), query.get("t", "")
        key = self.key_for(device)
        if key is None or not EXPIRES.fullmatch(expires) or not TOKEN.fullmatch(mac) or int(expires) < time.time():
            return None
        expected = self._mac("get", path, device, expires, key)
        return device if hmac.compare_digest(expected, mac) else None

    # -- Wi-Fi networks

    def wifi(self) -> dict:
        """data/wifi.json: {"networks": [{"ssid", "password" (None = the puck keeps its own),
        "home"}], "removed": [ssid, ...]}. Cached until the file changes."""
        try:
            st = self.wifi_file.stat()
            stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
        except FileNotFoundError:
            stamp = None
        if self._wifi_cache is not None and self._wifi_cache[0] == stamp:
            return self._wifi_cache[1]
        raw = _read_json(self.wifi_file, {}) if stamp else {}
        networks, seen = [], set()
        for n in (raw.get("networks") if isinstance(raw, dict) and isinstance(raw.get("networks"), list) else []):
            if not isinstance(n, dict) or network_problem(n.get("ssid"), n.get("password")) or n["ssid"] in seen:
                continue
            seen.add(n["ssid"])
            networks.append({"ssid": n["ssid"], "password": n.get("password"),
                             "home": n.get("home") if isinstance(n.get("home"), bool) else None})
        removed = [s for s in (raw.get("removed") if isinstance(raw, dict) and isinstance(raw.get("removed"), list) else [])
                   if isinstance(s, str) and network_problem(s, None) is None and s not in seen]
        state = {"networks": networks, "removed": removed[-MAX_REMOVED:]}
        self._wifi_cache = (stamp, state)
        return state

    def _save_wifi(self, state: dict) -> None:
        _write_private(self.wifi_file, json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        self._wifi_cache = None

    def set_network(self, ssid: str, password: str | None = None, home: bool | None = None) -> None:
        """Add or change a network (raises ValueError if it can't be stored on the puck)."""
        problem = network_problem(ssid, password)
        if problem:
            raise ValueError(problem)
        state = self.wifi()
        networks = [dict(n) for n in state["networks"]]
        existing = next((n for n in networks if n["ssid"] == ssid), None)
        if existing is None:
            if len(networks) >= MAX_NETWORKS:
                raise ValueError(f"the puck holds at most {MAX_NETWORKS} networks: remove one first")
            networks.append({"ssid": ssid, "password": password, "home": home})
        else:
            if password is not None:
                existing["password"] = password
            if home is not None:
                existing["home"] = home
        self._save_wifi({"networks": networks, "removed": [s for s in state["removed"] if s != ssid]})

    def remove_network(self, ssid: str) -> None:
        """Forget a network here and on the puck (even one it was given on its own hotspot page)."""
        problem = network_problem(ssid, None)
        if problem:
            raise ValueError(problem)
        state = self.wifi()
        removed = [s for s in state["removed"] if s != ssid] + [ssid]
        self._save_wifi({"networks": [n for n in state["networks"] if n["ssid"] != ssid],
                         "removed": removed[-MAX_REMOVED:]})

    def home_ssids(self) -> list[str]:
        """Networks where the puck looks for this server on the LAN first (in plain HTTP, trusting
        whoever answers): only those marked home by hand. Never automatically the one this machine
        is on: a laptop on a cafe's Wi-Fi would make the puck trust that network too."""
        return sorted(n["ssid"] for n in self.wifi()["networks"] if n["home"] is True)[:MAX_NETWORKS]

    def payload(self) -> dict:
        """What the puck should hold, with "sync": a MAC of it (never a plain hash: the puck reports
        it back, in the clear on the LAN, and a hash of passwords could be guessed offline)."""
        state = self.wifi()
        body = {"v": 1,
                "networks": [{"s": n["ssid"], "p": n["password"]}
                             for n in state["networks"] if n["password"] is not None],
                "remove": list(state["removed"]),
                "home": self.home_ssids(),
                "away": self.ota_url()}
        body["sync"] = self._mac("sync", json.dumps(body, sort_keys=True, ensure_ascii=False))[:16]
        # Newer than any box sealed before it (the list's last change; a puck refuses an older box,
        # which anyone who once saw a check-in on a LAN could otherwise play back to it).
        body["seq"] = self._wifi_seq()
        return body

    def _wifi_seq(self) -> int:
        try:
            return int(self.wifi_file.stat().st_mtime)
        except OSError:
            return 0

    def sign_lan(self, device: str, body: bytes, nonce: str = "") -> str | None:
        """For a paired puck's config check on a LAN (plain HTTP, whoever answers): an HMAC of the
        whole reply with its own key, which it checks before believing any of it (an evil-twin
        network or a fake your-server.local could otherwise hand it firmware). None if not paired.
        With the nonce a body sent (the watch), the signature is for this one answer: an old one,
        overheard at home, can't be played back to it on another network."""
        key = self.key_for(device)
        if key is None:
            return None
        signed = b"nonce:" + nonce.encode() + b"\n" + body if nonce else body
        return hmac.new(bytes.fromhex(key), signed, hashlib.sha256).hexdigest()

    def proof_ok(self, device: str, nonce: str, proof: str) -> bool:
        """A paired body proving, in a config check on a LAN, that it holds its key (X-Puck-Proof): the hex of
        HMAC-SHA256(key, "proof:<nonce>\\n<Device-Id>"), with the nonce it sent beside it (X-Puck-Nonce, 32 hex digits).
        A nonce that was used before is refused, so a proof overheard once can't be played back, on this network or
        another, before a restart or after it (UsedOnce)."""
        key = self.key_for(device)
        if key is None or not NONCE.fullmatch(nonce or "") or not isinstance(proof, str):
            return False
        expected = hmac.new(bytes.fromhex(key), b"proof:" + nonce.encode() + b"\n" + device.encode("utf-8", "surrogateescape"),
                            hashlib.sha256).hexdigest()
        return same(proof.strip().lower(), expected) and self._proofs.first_time(nonce)

    def red_ok(self, device: str, body: bytes, proof: str) -> bool:
        """Does what the red button sent (app.freeze_from_device) come from the paired device itself: HMAC-SHA256 with its
        key of "red:" + its Device-Id + a newline + the whole body? One that was overheard can be sent again; so what lets
        a machine go on has a ticket in it, which counts once (red_button.Tickets)."""
        key = self.key_for(device)
        if key is None or not isinstance(proof, str):
            return False
        signed = b"red:" + device.encode("utf-8", "surrogateescape") + b"\n" + body
        return same(proof.strip().lower(), hmac.new(bytes.fromhex(key), signed, hashlib.sha256).hexdigest())

    def reply(self, device: str, reported) -> dict:
        """The "puck_net" part of a config check's reply: whether this puck is paired, and when what
        it holds is out of date, the sealed update."""
        key = self.key_for(device)
        if key is None:
            return {"paired": False}
        out: dict = {"paired": True}
        payload = self.payload()
        have = reported.get("sync") if isinstance(reported, dict) else None
        if have != payload["sync"] or (isinstance(reported, dict) and reported.get("box_error")):
            out["box"] = seal(key, device, payload)
        return out

    def status(self) -> dict:
        """For tools/puck-net: never a password or a key."""
        return {"host": self.host(), "url": self.ota_url(), "home_wifi": self._home_wifi,
                "contested": sorted(self.contested),
                "home": self.home_ssids(), "sync": self.payload()["sync"],
                "paired": [{"device": d, "code": self.code_for(d, i["key"]), "paired": i["paired"]}
                           for d, i in self.keys.items()],
                "pending": self.pending_list(),
                "networks": [{"ssid": n["ssid"], "home": n["home"],
                              "password": None if n["password"] is None else bool(n["password"])}
                             for n in self.wifi()["networks"]],
                "removed": self.wifi()["removed"]}
