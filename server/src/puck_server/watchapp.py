"""The app on your watch, which puts its own updates in: what is published here, and for whom.

tools/watch-publish puts an app (an APK) into data/watch. The watch asks where its Puck is before every conversation, and
every few minutes besides (app.ota); the answer names that app when it is newer than the one that asks. The watch fetches it,
looks it over and has Android put it in (watch/.../Updates.kt). When exactly is the watch's to say, and in the middle of a
conversation this server's (updating.py).

There is no second file that says what the first one is, and could say something else: which app it is, its version and whose
signature it carries are read out of the APK itself.

What it leans on: the offer goes to a paired watch only, over https or in an answer signed with that watch's key, with the
APK's SHA-256 in it; and Android itself takes an update only from whoever signed the app that is there, and never an older one.

Never one that is newer than this server's code goes with (bodies.WATCH_APP): an app that knows more than its server would
ask it for things it hasn't got. So the APK may lie here before the server is updated: it is offered from then on.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import struct
import sys
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from . import bodies, record, times
from .config import DATA_DIR

log = logging.getLogger(__name__)

APK = DATA_DIR / "watch" / "puck-watch.apk"
PACKAGE = "net.puck.watch"
MOST_BYTES = 64 * 1024 * 1024   # (the app is 3.5 MB: anything like this isn't it)
MOST_MANIFEST = 1024 * 1024


class NotAnApp(ValueError):
    """The file isn't a whole, signed Android app."""


class App(NamedTuple):
    package: str
    version: str      # "1.12.0"
    code: int         # the number Android goes by: an update has a higher one
    target: int       # the Android it is made for
    signer: str       # SHA-256 of the certificate it is signed with, in hex
    sha256: str
    data: bytes
    home: str = ""    # where it was built to look for Puck, at home and from away ("": nowhere, as a ready-made one)
    away: str = ""

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def path(self) -> str:
        """Its address: by what is in it, so that the rest of a download never comes from another one."""
        return f"/puck/watch/{self.sha256}.apk"


# ---- what an APK says of itself ----

def read(data: bytes) -> App:
    """What the APK `data` is (NotAnApp when it isn't one, or not all of one)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as apk:
            entry = apk.getinfo("AndroidManifest.xml")
            if entry.file_size > MOST_MANIFEST:
                raise NotAnApp("its manifest is far too long")
            says = _manifest(apk.read(entry))
            if apk.testzip() is not None or "classes.dex" not in apk.namelist():
                raise NotAnApp("it is damaged, or has no code in it")
        package, version, code = says.get("package"), says.get("versionName"), says.get("versionCode")
        if not isinstance(package, str) or not isinstance(version, str) or not re.fullmatch(r"[\w.-]{1,32}", version) \
                or not isinstance(code, int) or not 0 < code < 2 ** 31:
            raise NotAnApp("it doesn't say which app and version it is")
        target = says.get("targetSdkVersion")
        return App(package, version, code, target if isinstance(target, int) else 0, _signer(data),
                   hashlib.sha256(data).hexdigest(), data, *(str(says.get(where) or "")[:300] for where in _PLACES.values()))
    except NotAnApp:
        raise
    except Exception as e:  # noqa: BLE001 -- (a damaged file: every library here has errors of its own for that)
        raise NotAnApp(f"it isn't a whole Android app ({type(e).__name__}: {e})") from e


def _manifest(data: bytes) -> dict:
    """The package, versionCode, versionName, targetSdkVersion and Puck's addresses in an AndroidManifest.xml as it is in an
    APK: Android's binary XML, pieces one after another, each with its kind, the length of its own header, and its length."""
    kind, head, _ = struct.unpack_from("<HHI", data, 0)
    if kind != 0x0003:
        raise NotAnApp("its manifest isn't Android's binary XML")
    out: dict = {}
    strings: list[str] = []
    ids: tuple[int, ...] = ()
    at = head
    while at + 8 <= len(data):
        kind, head, size = struct.unpack_from("<HHI", data, at)
        if size < 8 or at + size > len(data):
            raise NotAnApp("its manifest is cut short")
        if kind == 0x0001:
            strings = _strings(data[at:at + size])
        elif kind == 0x0180:   # the system's numbers for the first of those strings, which are names of attributes
            ids = struct.unpack_from(f"<{(size - head) // 4}I", data, at + head)
        elif kind == 0x0102:   # an element begins
            name, first, each, count = struct.unpack_from("<4xiHHH", data, at + head)
            element = strings[name]
            if element not in ("manifest", "uses-sdk", "meta-data"):
                at += size
                continue
            has: dict = {}
            for i in range(count):
                called, raw, how, value = struct.unpack_from("<4xii3xBI", data, at + head + first + i * each)
                number = ids[called] if called < len(ids) else 0
                word = _ATTRIBUTES.get(number, strings[called] if not number else "")
                has[word] = strings[value] if how == 0x03 else strings[raw] if raw >= 0 else value
            if element == "meta-data":
                has = {_PLACES.get(has.get("name")): has.get("value")}
            for word, value in has.items():
                if (element, word) in _WANTED:
                    out.setdefault(word, value)
        at += size
    return out


# (by number: an app that was made small loses the names)
_ATTRIBUTES = {0x0101021B: "versionCode", 0x0101021C: "versionName", 0x01010270: "targetSdkVersion", 0x01010003: "name", 0x01010024: "value"}
_WANTED = {("manifest", "package"), ("manifest", "versionCode"), ("manifest", "versionName"), ("uses-sdk", "targetSdkVersion"),
           ("meta-data", "home"), ("meta-data", "away")}
_PLACES = {"net.puck.watch.HOME": "home", "net.puck.watch.AWAY": "away"}   # (AndroidManifest.xml)


def _strings(piece: bytes) -> list[str]:
    """The strings of a string pool."""
    head, _, count, _, flags, begin = struct.unpack_from("<2xHIIIII", piece, 0)
    utf8, out = bool(flags & 0x100), []
    for start in struct.unpack_from(f"<{count}I", piece, head):
        at = begin + start
        if utf8:
            for _ in range(2):   # how long: in characters, then in bytes (one byte each, or two when it is longer)
                n = piece[at]
                at += 1
                if n & 0x80:
                    n = (n & 0x7F) << 8 | piece[at]
                    at += 1
            out.append(piece[at:at + n].decode("utf-8", "replace"))
        else:
            n = struct.unpack_from("<H", piece, at)[0]
            at += 2
            if n & 0x8000:
                n = (n & 0x7FFF) << 16 | struct.unpack_from("<H", piece, at)[0]
                at += 2
            out.append(piece[at:at + 2 * n].decode("utf-16-le", "replace"))
    return out


_MAGIC = b"APK Sig Block 42"
_V2, _V3 = 0x7109871A, 0xF05368C0


def _signer(data: bytes) -> str:
    """The SHA-256 of the certificate this APK says it is signed with (Android's signature scheme 2 or 3: a block of its own
    just before the zip's directory). Whether the signature is right is for the watch's Android to check: here it only has to
    be the same as on the app it is to take the place of, or that one would refuse it, every time."""
    end = data.rfind(b"PK\x05\x06")
    if end < 0:
        raise NotAnApp("it is cut short")
    directory = struct.unpack_from("<I", data, end + 16)[0]
    if directory < 32 or data[directory - 16:directory] != _MAGIC:
        raise NotAnApp("it isn't signed")
    size = struct.unpack_from("<Q", data, directory - 24)[0]
    at, stop, blocks = directory - size, directory - 24, {}
    if size > directory or struct.unpack_from("<Q", data, at - 8)[0] != size:
        raise NotAnApp("its signature is damaged")
    while at + 12 <= stop:
        length, which = struct.unpack_from("<QI", data, at)
        blocks[which] = data[at + 12:at + 8 + length]
        at += 8 + length
    block = blocks.get(_V3) or blocks.get(_V2)
    if not block:
        raise NotAnApp("it isn't signed the way Android wants it")

    def piece(of: bytes) -> tuple[bytes, bytes]:   # (each has its length before it)
        n = struct.unpack_from("<I", of, 0)[0]
        if 4 + n > len(of):
            raise NotAnApp("its signature is damaged")
        return of[4:4 + n], of[4 + n:]
    signers, _ = piece(block)
    signer, more = piece(signers)
    if more:
        raise NotAnApp("it is signed by several")   # (never ours, and Android wants all of them again)
    signed, _ = piece(signer)
    _, rest = piece(signed)             # the digests
    certificates, _ = piece(rest)
    certificate, _ = piece(certificates)
    return hashlib.sha256(certificate).hexdigest()


# ---- what is published here ----

_seen: tuple[Path, tuple, App | None, str] | None = None


def published(path: Path | None = None) -> App | None:
    """The app in data/watch, or None: there is none, or it isn't what it should be (which is logged, once). Read when it
    changes, not at every question."""
    return look(path)[0]


def look(path: Path | None = None) -> tuple[App | None, str]:
    """The app in data/watch, and what is wrong with the file there ("": nothing, or there is none)."""
    global _seen
    path = path or APK
    try:
        with open(path, "rb") as f:
            stamp = record.looks(path, os.fstat(f.fileno()))   # (this one's, though another may be there by now)
            if _seen is not None and _seen[:2] == (path, stamp):
                return _seen[2], _seen[3]
            data = f.read(MOST_BYTES + 1)
    except OSError:
        _seen = None
        return None, ""
    app, wrong = None, ""
    try:
        if len(data) > MOST_BYTES:
            raise NotAnApp("it is far too long")
        app = read(data)
        if app.package != PACKAGE:
            app, wrong = None, f"it is {app.package}, not {PACKAGE}"
    except NotAnApp as e:
        wrong = str(e)
    before = _seen
    _seen = (path, stamp, app, wrong)
    if before is None or (before[3], before[2] and before[2].sha256) != (wrong, app and app.sha256):   # (news only)
        if app is None:
            log.warning("not offering the watch app in %s: %s", path, wrong)
        else:
            log.info("the watch app %s (%d) is published here, %.1f MB%s", app.version, app.code, app.size / 1e6,
                     f": not offered before this server is the one it goes with ({bodies.WATCH_APP} does)" if ahead(app) else "")
    return app, wrong


def ahead(app: App) -> bool:
    """Is it newer than the one that goes with this server's code?"""
    return _number(app.version) > _number(bodies.WATCH_APP)


def _number(version: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", version)[:3]]


VIRTUAL = "10.0.2.2"   # the computer that a virtual watch runs on, as that watch sees it
TARGET = 35   # made for an older Android than this one, the watch's (17) asks before it puts it in: on every wrist, every time


def publish(data: bytes, here: str = "") -> App:
    """`data` is the app that is offered from now on. NotAnApp: it isn't one that a watch could put in by itself, or it would
    look for Puck elsewhere than at this one ([here]: its name from away) and never come back; and nothing has changed here."""
    app = read(data)
    if app.package != PACKAGE:
        raise NotAnApp(f"it is {app.package}, not {PACKAGE}")
    if app.target < TARGET:
        raise NotAnApp(f"it is made for Android's API {app.target}: from {TARGET} on, a watch puts it in without asking")
    if here and app.away and (urlsplit(app.away).hostname or "") != here.lower():
        raise NotAnApp(f"it was built for the Puck at {app.away}, and this one is at {here}: a watch wouldn't find its way back from it")
    if not re.fullmatch(r"\d+\.\d+\.\d+", app.version) and here != VIRTUAL:
        raise NotAnApp(f"{app.version} is a version for trying things out with a virtual watch")
    before = published()
    if before is not None and before.signer != app.signer:
        raise NotAnApp(f"it is signed with another key than {before.version}, which is published now: a watch that has an app with that key "
                       "can't take this one. (If that is what you want: --withdraw first, and install it on the watch from your computer.)")
    APK.parent.mkdir(parents=True, exist_ok=True)
    new = APK.with_name(APK.name + ".new")
    with open(new, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, APK)   # (a watch that asks in between gets the old one or this one, whole)
    return app


def _places(app: App) -> str:
    return " and ".join(x for x in (app.home, app.away) if x) or "no address"


def _here() -> str:
    """The name this server is reached by from away ("": it has none, or doesn't know it)."""
    from . import away
    from .config import Settings
    return Settings.load().away_host.strip().rstrip(".") or away.tailscale_name() or ""


def main(argv: list[str]) -> int:
    """tools/watch-publish, where the server is: publish (the APK comes in on stdin), withdraw, or status."""
    what = argv[0] if len(argv) == 1 else ""
    if what == "publish":
        before = published()
        try:
            app = publish(sys.stdin.buffer.read(MOST_BYTES + 1), _here())
        except NotAnApp as e:
            print(f"Not published: {e}", file=sys.stderr)
            return 1
        print(f"The watch app {app.version} ({app.code}) is published, {app.size / 1e6:.1f} MB: " + (
            f"offered as soon as this server is the one it goes with (this one goes with {bodies.WATCH_APP})." if ahead(app)
            else "a watch with an older one gets it when it next asks."))
        print(f"It looks for Puck at {_places(app)}." if app.away or app.home else
              "It has no address of any Puck in it, as a ready-made one hasn't: only a watch that was told its Puck's address itself takes it.")
        if before is not None and before.code > app.code:
            print(f"It is older than {before.version} ({before.code}), which was published until now: a watch that has that one keeps it.")
    elif what == "withdraw":
        APK.unlink(missing_ok=True)
        print("No watch app is published any more. (One that has gone in stays: Android takes no older one back.)")
    elif what == "status":
        app, wrong = look()
        print(f"The watch app {app.version} ({app.code}) is published, made for Android's API {app.target}. It looks for Puck at "
              f"{_places(app)}. SHA-256 {app.sha256}." if app
              else f"The file there isn't offered: {wrong}" if wrong else "No watch app is published.")
    else:
        print("python -m puck_server.watchapp publish|withdraw|status", file=sys.stderr)
        return 2
    return 0


# ---- the watches ----

@dataclass
class Watch:
    """One watch, by what it said of itself when it last asked where its Puck is."""
    version: str = ""
    code: int = 0        # 0: an app from before 1.12.0, which can't update itself
    can: bool = False    # may it put an update in by itself? (Android wants that allowed once, from a computer: tools/watch-install)
    android: int = 0
    signer: str = ""     # SHA-256 of the certificate its app is signed with
    has: int = 0         # the update it has fetched already, by its number
    trouble: str = ""    # why the last one didn't go in, in its own words
    put_off: int = 0     # "Skip the update until Monday": not before then (seconds, by the clock)

    def goes_in(self) -> str:
        """When the one that waits does: "by itself", or "tomorrow at 9 AM, or later,"."""
        at, now = datetime.fromtimestamp(self.put_off), datetime.now()
        return f"{times.aloud(at, now)}, or later," if at > now else "by itself"


class Watches:
    """What each watch said of its app."""

    def __init__(self) -> None:
        self.all: dict[str, Watch] = {}

    def get(self, device: str) -> Watch:
        return self.all.get(device) or Watch()

    def heard(self, device: str, application: dict) -> Watch:
        """A config check: `application` is what the app says of itself there."""
        def number(value) -> int:
            return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2 ** 31 else 0

        def words(value, most: int) -> str:
            return "".join(c for c in value if c.isprintable())[:most] if isinstance(value, str) else ""
        says = application.get("updates") if isinstance(application.get("updates"), dict) else {}
        before, signer = self.get(device), words(says.get("signer"), 64).lower()
        now = Watch(version=words(application.get("version"), 32), code=number(application.get("code")), can=says.get("can") is True,
                    android=number(says.get("android")), signer=signer if re.fullmatch(r"[0-9a-f]{64}", signer) else "",
                    has=number(says.get("has")), trouble=words(says.get("trouble"), 200), put_off=number(says.get("not_before")))
        self.all[device] = now
        if was := words(says.get("from"), 32):   # (the first check after it, once)
            log.info("the app on the watch %s updated itself: %s -> %s, back %.1f s after it began", device, was, now.version,
                     number(says.get("took_ms")) / 1000)
        elif before.version and before.version != now.version:
            log.info("the app on the watch %s is %s now (it was %s)", device, now.version, before.version)
        if now.trouble and now.trouble != before.trouble:
            log.warning("the watch %s didn't get its update in: %s", device, now.trouble)
        if now.has and now.has != before.has:
            log.info("the watch %s has fetched the app %d, and waits for a moment to put it in", device, now.has)
        return now


FROM_BEFORE = "its app is from before it could update itself"
ANOTHER_KEY = "the one here is signed with another key than the app on it"
NOT_ALLOWED = "Android hasn't been told yet that it may put updates in by itself"


def update_for(watch: Watch) -> tuple[App | None, str]:
    """The update there is for this watch, if there is one, and why it can't have it by itself ("": it can)."""
    app = published()
    if app is None or ahead(app) or not watch.version:
        return None, ""
    if app.code <= watch.code or not watch.code and _number(app.version) <= _number(watch.version):
        return None, ""
    if not watch.code:
        return app, FROM_BEFORE
    if watch.signer and watch.signer != app.signer:
        return app, ANOTHER_KEY
    return app, "" if watch.can else NOT_ALLOWED


def offer(watch: Watch) -> App | None:
    """The app to offer this watch in the answer it is about to get: newer than its own, and one that it can put in."""
    app, why = update_for(watch)
    return None if why else app


ARMS = frozenset({"opentrons"})


async def not_now(within_s: float = 2.5) -> str:
    """Why the watch had better not be without its red button for the seconds that an update takes ("": nothing): an arm is
    moving, or something is being frozen. Not a print: it goes on for hours, and would keep every update out. An arm that
    doesn't answer within `within_s` is switched off, as a rule: that is no reason."""
    from .machines import freeze
    if freeze.FREEZER.live:
        return "something is frozen"
    try:
        runs = await freeze.running(within_s, kinds=ARMS)
    except Exception:  # noqa: BLE001 -- (a config check comes through here)
        log.exception("couldn't ask the machines whether they run")
        return ""
    return f"{runs[0]} is running" if runs else ""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
