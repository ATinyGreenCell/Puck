"""HTTP + WebSocket entry point: the OTA/config endpoint and the puck's voice channel."""

import asyncio
import atexit
import contextlib
import hashlib
import io
import itertools
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import numpy as np
from aiohttp import WSMsgType, web

from . import announce
from . import ask as ask_mod
from . import away as away_mod
from . import forget as forget_mod
from . import swap, talking
from . import bodies, changelog, commands, devicelog, dictation, entries, handback, lab, location, meaning, meant, memory, notebook, own, papers, personality, power, privlog, projects, protocols, record, reminders, trace, voiceprint, voices, wakecheck, weather
from . import dash, fixes, machines, red_button, skills, watchapp
from .machines import freeze, stop_words
from .machines import panel as machine_panel
from .machines import sticks as stick_hub
from .machines import sticknet, stickware, wire
from .away import Away, Links
from .brain import CONVERSATION_TTL_S, Brain, Conversation, text_of
from .config import DATA_DIR, Settings, own_token
from .lookup import Web
from .session import ENTRY_REMEMBERED, GREETINGS, Session  # noqa: F401 (GREETINGS: the ones tests check are cached)
from .session import drop_print_offer, keep_note, voice_text, write_unsaved
from .speech import TextToSpeech, make_stt
from .tiiny_brain import LOOKING, LOOKING_HERE, TiinyBrain

log = logging.getLogger("puck")

# Only a release published here is offered (tools/flash-puck.sh does it): building is not releasing.
# flash-puck.sh copies both files, checks their sha256 on this machine, renames them into place and
# writes manifest.json last. A release is offered only while both files match the manifest byte for
# byte, so a half-copied, mixed or damaged release is never offered.
RELEASE_DIR = DATA_DIR / "release"
FIRMWARE_BIN = RELEASE_DIR / "xiaozhi.bin"
ASSETS_BIN = RELEASE_DIR / "generated_assets.bin"
MANIFEST = RELEASE_DIR / "manifest.json"
BOARD = "puck-os"
ASSETS_OFFSET, FLASH_MAP_LIMIT = 0xA00000, 0x1000000  # assets past 16 MB can't be memory-mapped
DEVICES_FILE = DATA_DIR / "devices.json"
CONVERSATIONS_FILE = DATA_DIR / "conversations.json"  # what was said lately, so a restart isn't the end of it
# What a message is marked as, kept with it through a restart. Each decides something:
#   own       it read out their notes, list or memory (their words never word a web search);
#   from_theirs  it was answered with their notes still in view, so its answer may say something out of them;
#   dictated  it is a lab entry they spoke into the notebook, which is not a question they asked and
#             must not word a search either (Conversation.their_words). Only `own` used to be kept, so
#             every restart of the server took the mark off an entry made that day and gave its words
#             back to the search: eleven restarts on 2026-12-18 alone;
#   quiet     it was done and not said (session.Quietly), so "repeat that" passes over it;
#   untold    it was done as the connection went, or an alert came, before they were answered: said when they are
#             back, or behind the alert (Session._tell_of_unsaved).
KEPT_MARKS = ("own", "from_theirs", "dictated", "quiet", "untold")
# One Puck across its bodies (the puck, the watch): one conversation. PUCK_UNIFIED=0: one each.
UNIFIED = os.environ.get("PUCK_UNIFIED", "1") != "0"
UNIFIED_KEY = "puck"
# How every prompt of a conversation begins besides the instructions (TiinyBrain._begin): where the puck is and
# which body speaks. Kept on disk with it, so the first prompt after a restart begins as the last one did.
PROMPT_LINES = ("where", "body")
MAX_PROMPT_LINE = 1000
MAX_CONVERSATIONS = 16    # as many as devices.json keeps: a device id comes from the client
# Simulators' own conversations, counted apart: a "sim:" id is anyone's to make up, and the room it takes must
# never be the real one's (sixteen of them pushed the day's conversation out, and the next save took it off disk).
MAX_SIM_CONVERSATIONS = 4
FORGET_CHECK_S = 60       # how often an ended conversation is dropped from memory and from the file
KEEP_READ_EVERY_S = 20.0  # between conversations: does the box still have the beginning of the next one read (_keep_read)
# Voice channels. A body says hello the moment its channel opens (and gives up on ours after 10 s): one that
# hasn't by then is closed, since a session's idle watchdog starts at its hello and nothing else would end it.
HELLO_WITHIN_S = 10.0
MAX_VOICE_CHANNELS = 64        # open at once, whatever opened them
MAX_SHARED_CHANNELS = 16       # opened with the token every LAN client is handed (about 400 KB each)...
MAX_CHANNELS_PER_ADDRESS = 4   # ...and of those, from one address
MAX_CHANNELS_PER_DEVICE = 8    # a paired body's own: one in use, the rest still closing after reconnects (a tap may open two)
# A build the puck has downloaded in full this many times without coming back on it (it crashed and
# the bootloader rolled it back, or it couldn't reach this server and rolled itself back) is not
# offered again: offering it forever would be a boot loop.
MAX_UPDATE_TRIES = 2
# A build whose download the puck begins this many times without finishing (Wi-Fi too poor) stops being
# offered too, and so does one it was rebooted for this many times without fetching it, or it would reboot
# after every answer. Being told of it costs nothing: plugged in and idle the puck asks every two minutes,
# and puts it off while a timer runs. Counted as offers, eight minutes of that lost it the update (audit).
MAX_UNFINISHED_OFFERS = 4   # downloads it began and never finished; or reboots for nothing but this
# Both ways in. auto_decompress: aiohttp unpacks a compressed body on the event loop, whatever the request
# and even after it was refused. A megabyte of packed zeros is a gigabyte, so a trickle of them to the public
# address, with no key at all, froze Puck for everybody, at home too (audit, 2026-12-17). Nothing that talks
# to Puck compresses what it sends.
LISTENER = {"access_log": None, "shutdown_timeout": 3, "auto_decompress": False}
VOICE_RETRY_S = 60  # how often to retry speech models that failed to load
VOICE_WAIT_S = 4.0  # ...and how long a conversation waits for them as Puck starts (the watch gives a connection five seconds)
CALLS_FIRST_S = 1.2  # ...and how long they wait for whoever tried meanwhile: the door is open within 0.4 s, and a watch with a
#                      freeze to tell asks again every 0.6 s. One of the models holds everything else up for two seconds
FREEZE_FIRST_S = 2.0  # ...and for a freeze or a kill, that one or one Puck went down in the middle of, to be done
VOICE_LOADER = "voice-loader"   # the thread that loads them
_BEGAN = time.monotonic()       # when this run did
WIRE_LOOK_S = 2.0   # so soon a line to a machine that says nothing ends when they are frozen (nothing is sent from that moment)

TTS_CACHE_SIZE = 128
MAX_DEVICES = 16          # devices.json entries: a LAN client can't grow it without bound
MAX_DEVICE_ID = 64        # characters
MAX_SNAPSHOTS = 20        # screenshots kept in data/snapshots

_SHA256 = re.compile(r"[0-9a-f]{64}")
_MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")


def _count(value) -> int:
    """A counter read from devices.json: a non-negative int, anything else counts as 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


# ---- the published release ------------------------------------------------------------------

SIGNATURE_SECTOR = 4096  # a Secure Boot V2 signature sector, after data padded to 4 KB


def _signed_length(data: bytes) -> int:
    """How much of a release file its signature covers. Every build is signed (tools/flash-puck.sh:
    the app by the build, the assets by espsecure sign-data --version 2), and a puck running a
    signed build refuses anything else: an unsigned app would only use up its install attempts,
    unsigned assets would replace its wake word with nothing. The puck checks the signature itself;
    this only looks for one (an RSA-PSS block, 0xE7 0x02, in the last 4 KB). Raises ValueError."""
    if (len(data) < 2 * SIGNATURE_SECTOR or len(data) % SIGNATURE_SECTOR
            or data[-SIGNATURE_SECTOR:-SIGNATURE_SECTOR + 2] != b"\xe7\x02"):
        raise ValueError("it isn't signed (tools/flash-puck.sh signs every build), so a puck would refuse it")
    return len(data) - SIGNATURE_SECTOR


def _app_facts(data: bytes) -> dict:
    """Identity of a Puck OS app image (raises ValueError if it isn't one). The puck reports the
    same app_elf_sha256 for the build it runs, so equal means up to date."""
    if len(data) < 0x200 or data[0] != 0xE9:
        raise ValueError("not an ESP app image")
    _signed_length(data)
    desc = data[0x20:0x20 + 256]
    if int.from_bytes(desc[:4], "little") != 0xABCD5432:
        raise ValueError("no app descriptor")
    if BOARD.encode() not in data:
        raise ValueError(f"not a {BOARD} build")
    return {"version": desc[16:48].split(b"\0")[0].decode(errors="replace"),
            "elf_sha256": desc[144:176].hex()}


def _assets_facts(data: bytes) -> dict:
    """Checks an assets image the way the puck will (signed, header length and 16-bit byte sum),
    and that it ends below 16 MB where the puck can still map it. Raises ValueError otherwise."""
    if len(data) < 12:
        raise ValueError("too small for an assets image")
    if ASSETS_OFFSET + len(data) > FLASH_MAP_LIMIT:
        raise ValueError(f"{len(data) // 1024} KiB would cross 16 MB and break the wake word")
    signed = _signed_length(data)
    stored_sum = int.from_bytes(data[4:8], "little")
    stored_len = int.from_bytes(data[8:12], "little")
    body = stored_len + 12
    if -(-body // SIGNATURE_SECTOR) * SIGNATURE_SECTOR != signed:  # padded to 4 KB, then signed
        raise ValueError(f"its header says {stored_len} + 12 bytes but its signature covers {signed}")
    if int(np.frombuffer(data, np.uint8, body - 12, 12).sum(dtype=np.uint64)) & 0xFFFF != stored_sum:
        raise ValueError("its checksum doesn't match its header")
    return {}


_inspected: dict[Path, tuple[tuple, dict]] = {}


def _inspect(path: Path, facts) -> dict | None:
    """Size, sha256 and facts (or an 'error') about a release file; None if it can't be read.
    Cached until the file changes (inode, size, mtime, ctime): read once per publish, not at
    every check-in."""
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            key = (*record.looks(path, st), st.st_ctime_ns)
            cached = _inspected.get(path)
            if cached is not None and cached[0] == key:
                return cached[1]
            data = f.read()
    except OSError:
        return None
    info = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    try:
        info.update(facts(data))
    except ValueError as e:
        info["error"] = str(e)
    _inspected[path] = (key, info)
    return info


_release_problem: str | None = None


def _release_trouble(problem: str | None) -> None:
    """Log what's wrong with the published release when it changes, not at every check-in."""
    global _release_problem
    if problem != _release_problem:
        if problem:
            log.warning("not offering the published release: %s", problem)
        elif _release_problem:
            log.info("the published release is complete again")
    _release_problem = problem


def _read_manifest() -> dict | None:
    try:
        manifest = json.loads(MANIFEST.read_text())
    except FileNotFoundError:
        if FIRMWARE_BIN.exists() or ASSETS_BIN.exists():
            _release_trouble("no manifest.json next to the files (published by an older "
                             "flash-puck.sh, or a publish in progress): publish again")
        else:
            _release_trouble(None)  # nothing published
        return None
    except (OSError, ValueError, RecursionError) as e:
        _release_trouble(f"manifest.json can't be read ({e})")
        return None
    try:
        app, assets = manifest["app"], manifest["assets"]
        ok = (manifest.get("board") == BOARD
              and all(_count(part.get("size")) > 0 and _SHA256.fullmatch(str(part.get("sha256")))
                      for part in (app, assets))
              and _SHA256.fullmatch(str(app.get("elf_sha256"))) is not None)
    except (KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        _release_trouble("manifest.json isn't a puck-os release manifest")
        return None
    return manifest


def current_release() -> dict | None:
    """The published release, or None unless it is complete and consistent: manifest.json is
    there, both files match it (size and sha256, and the app's own elf_sha256), the app is a
    puck-os image and the assets image is intact and ends below 16 MB."""
    manifest = _read_manifest()
    if manifest is None:
        return None
    app = _inspect(FIRMWARE_BIN, _app_facts)
    assets = _inspect(ASSETS_BIN, _assets_facts)
    want_app, want_assets = manifest["app"], manifest["assets"]
    if app is None or assets is None:
        problem = "xiaozhi.bin or generated_assets.bin is missing"
    elif "error" in app:
        problem = f"xiaozhi.bin: {app['error']}"
    elif "error" in assets:
        problem = f"generated_assets.bin: {assets['error']}"
    elif (app["size"], app["sha256"], app["elf_sha256"]) != (
            want_app["size"], want_app["sha256"], want_app["elf_sha256"]):
        problem = "xiaozhi.bin doesn't match manifest.json (a publish in progress?)"
    elif (assets["size"], assets["sha256"]) != (want_assets["size"], want_assets["sha256"]):
        problem = "generated_assets.bin doesn't match manifest.json (a publish in progress?)"
    else:
        problem = None
    _release_trouble(problem)
    if problem:
        return None
    return {"build_id": str(manifest.get("build_id", "")), "version": app["version"],
            "app": {"elf_sha256": app["elf_sha256"], "sha256": app["sha256"], "size": app["size"]},
            "assets": {"sha256": assets["sha256"], "size": assets["size"]}}


# ---- device records (data/devices.json) ------------------------------------------------------

def _clean_record(info) -> dict | None:
    """A device record with only well-typed fields, or None if it isn't one."""
    if not isinstance(info, dict) or not isinstance(info.get("board"), str) or not info["board"]:
        return None
    clean = {"board": info["board"]}
    for key in ("elf_sha256", "assets_sha256", "ip", "version"):
        if isinstance(info.get(key), str):
            clean[key] = info[key][:64]
    offer = info.get("offer")
    if isinstance(offer, dict) and isinstance(offer.get("elf"), str):
        clean["offer"] = {"elf": offer["elf"], "tries": _count(offer.get("tries")),
                          "offers": _count(offer.get("offers")),
                          **({"reboots": n} if (n := _count(offer.get("reboots"))) else {}),
                          **({"again": True} if offer.get("again") is True else {})}
    assets_offer = info.get("assets_offer")
    if isinstance(assets_offer, dict) and isinstance(assets_offer.get("sha"), str):
        clean["assets_offer"] = {"sha": assets_offer["sha"], "tries": _count(assets_offer.get("tries"))}
    net = _clean_net(info.get("net"))
    if net:
        clean["net"] = net
    return clean


def _clean_net(net) -> dict | None:
    """What a puck said about its Wi-Fi at its last check-in (never a password), or None."""
    if not isinstance(net, dict):
        return None
    clean = {}
    for key in ("via", "ssid", "sync", "sent"):
        if isinstance(net.get(key), str):
            clean[key] = "".join(ch for ch in net[key][:64] if ch.isprintable())
    if isinstance(net.get("ssids"), list):
        clean["ssids"] = ["".join(ch for ch in s[:32] if ch.isprintable()) for s in net["ssids"] if isinstance(s, str)][:16]
    if isinstance(net.get("at"), int) and not isinstance(net.get("at"), bool):
        clean["at"] = net["at"]
    return clean or None


_SAVES = itertools.count(1)   # each save of devices.json has a number, and none goes over one asked for after it
_SAVING = threading.Lock()
_saved = 0


def _write_devices(number: int, text: str) -> bool:
    """Context.save_devices, from any thread."""
    global _saved
    tmp = DEVICES_FILE.with_suffix(".json.tmp")
    with _SAVING:
        if number < _saved:
            return True
        _saved = number
        try:
            with open(tmp, "w") as f:
                f.write(text + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, DEVICES_FILE)
            return True
        except OSError as e:
            log.error("couldn't save %s (%s): update bookkeeping is in memory only", DEVICES_FILE, e)
            try:
                tmp.unlink()
            except OSError:
                pass
            return False


async def _devices_saved(ctx) -> None:
    """ctx.save_devices for a config check, which anybody at home can make as often as they like: off the event loop,
    and one write for all that come while another goes on. Every conversation waited for each one's (2026-12-22)."""
    if (turn := getattr(ctx, "_devices_turn", None)) is None:
        turn = ctx._devices_turn = asyncio.Lock()
    number = next(_SAVES)
    async with turn:
        if _saved < number:   # (else one that began after this was asked for has it already)
            await asyncio.to_thread(_write_devices, next(_SAVES), json.dumps(ctx.devices, indent=2))


def _set_aside(text: str | None, why: str) -> None:
    """Keep a copy of a devices.json we couldn't use, next to it, instead of crash-looping on it."""
    aside = DEVICES_FILE.with_name(f"devices.json.bad-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        if text is None:
            os.replace(DEVICES_FILE, aside)
        else:
            aside.write_text(text)
        log.error("%s %s: kept a copy as %s", DEVICES_FILE.name, why, aside.name)
    except OSError as e:
        log.error("%s %s, and it couldn't be set aside (%s)", DEVICES_FILE.name, why, e)


def _battery_holds_update(ctx) -> bool:
    """The puck's last battery line (UDP log, once a minute) says it is on battery and low. The
    puck's own installer checks nothing at boot: an offer here is installed whatever the charge."""
    history = getattr(ctx, "battery", None)
    reading = history.latest() if history is not None else None
    if reading is None or time.monotonic() - reading.at > power.READING_FRESH_S:
        return False
    return power.update_waits_for_power(reading.level, reading.on_battery)


def update_allowed(info: dict, elf: str) -> bool:
    """Whether build `elf` may still be offered to the puck described by `info`."""
    offer = info.get("offer") if isinstance(info.get("offer"), dict) else {}
    if offer.get("elf") != elf:
        return True
    return (_count(offer.get("tries")) < MAX_UPDATE_TRIES
            and _count(offer.get("offers")) < MAX_UNFINISHED_OFFERS)


def make_brain(settings: Settings):
    """PUCK_BRAIN=claude selects the Claude brain (API credits); anything else the Tiiny box."""
    if text := lab.read():  # a missing bench file is easy not to notice; both brains use it
        log.info("bench notes: %d characters from %s", len(text), lab.path())
    else:
        log.info("no bench notes at %s: Puck answers like a textbook", lab.path())
    choice = (settings.brain or "").strip().lower()
    if choice == "claude":
        return Brain(settings)
    if choice != "tiiny":
        log.warning("PUCK_BRAIN=%r is neither 'tiiny' nor 'claude': using the Tiiny brain", settings.brain)
    box = (getattr(settings, "tiiny_url", "") or "").rstrip("/")
    # The vault is the Tiiny box's own (its bridge's /tiiny/vault): any other model server has none, and asking it
    # cost every search of their notes a failed request.
    on_box = box and getattr(settings, "on_tiiny", False)
    return TiinyBrain(settings, Web() if settings.lookups else None,
                      own.Own(vault_url=f"{box}/tiiny/vault" if on_box else None))


# How the watch app's update gets on, said (Context.describe_updates).
WHEN_IT_GOES_IN = "when you aren't using me. Or say update now."
SIGNED_OTHERWISE = "but it's signed with another key than the app on it, and Android doesn't take that"
HAS_TO_BE_PUT_ON = ("it has to be installed from your computer this once, with Wireless debugging on. After that I put them in "
                    "myself.")


class Context:
    """Models and state shared by all sessions."""

    def __init__(self, settings: Settings, load_voice: bool = True) -> None:
        self.settings = settings
        # Separate pools so a long synthesis never delays the next transcription, or vice versa.
        self.stt_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stt")
        self.tts_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
        self.stt = None
        self.tts = None
        self.voices: voices.VoiceBook | None = None  # which voice Puck speaks with (voices.py)
        self.voice_ready = False   # speech models loaded and greetings cached
        self.voice_error: str | None = None
        self.brain = make_brain(settings)
        # Humor and honesty (personality.py): in both brains' instructions, the greetings and the
        # confirmations, from the next reply on. Kept across restarts.
        try:  # whatever is in the file, the server starts (a 400-digit number once stopped it)
            self.personality = personality.Personality.load(DATA_DIR / "personality.json")
        except Exception:
            log.exception("personality.json unusable: the default personality")
            self.personality = personality.Personality(DATA_DIR / "personality.json")
        self.brain.personality = self.personality
        # Where the puck is, from its internet address (location.py): off with PUCK_LOOKUPS=off.
        self.locator = location.Locator(enabled=bool(getattr(settings, "lookups", True)))
        # The weather, from a forecast service rather than a web search (weather.py): same switch.
        self.weather = weather.Weather(enabled=bool(getattr(settings, "lookups", True)))
        # The user's own voice, if it has been learned (voiceprint.py). Answering only them is off
        # until they ask for it; until then a voice Puck doesn't know is only written in the log.
        self.voiceprint = voiceprint.VoicePrint()
        # Which protocol is open and at which step (protocols.py). Kept on disk: a protocol runs
        # for hours or days, so where you are must survive the session and a restart.
        self.protocols = protocols.Runs()
        # A hearing check under way (wakecheck.py), if any: one at a time, because it holds the
        # puck's wake-word threshold down and there is one puck. It runs while nobody is talking
        # to Puck, so it lives here rather than in a session.
        self.wake_check: wakecheck.Check | None = None
        # The wake-word threshold the puck said it was using when it last booted, which is what a
        # check compares against. 0 until it says so, and then the default stands in.
        self.wake_threshold_pct = 0
        # Its battery readings, logged once a minute (power.py): how fast it is going, for "what's
        # your power draw?" and "how long will your battery last?".
        self.battery = power.BatteryHistory()
        # What the bodies report about the person wearing them (heart rate, steps...): bodies.py.
        self.body_log = bodies.BodyLog(DATA_DIR / "body")
        # Training mode as it stood when a session ended by accident (session._remember_training).
        self.training_paused: dict | None = None
        # Finding papers and getting them to the user (papers.py). Off with the web lookups: it
        # is the same kind of reaching out, and the same switch should cover it.
        self.papers = papers.Papers(notebook.NOTEBOOK_DIR / "papers") \
            if bool(getattr(settings, "lookups", True)) else None
        self._conversations: dict[str, Conversation] = self._load_conversations()
        self._saving: asyncio.Future | None = None
        self._save_again = False
        self._tts_cache: dict[str, object] = {}  # least recently used first
        self._tts_pinned: set[str] = set()        # greetings etc.: never evicted
        self.snapshot_keys: set[str] = set()      # one-time keys for screenshot uploads
        self.snapshots_wanted = 0  # screenshots to take after the next replies (debug)
        self.devices: dict[str, dict] = self._load_devices()  # what each puck runs / has
        self.watch_apps: dict[str, str] = {}  # the app version each watch gave; it says so before every connection
        self.watches = watchapp.Watches()     # ...and the rest of what it says of its app: what an update for it goes by
        # The way in from away (Funnel), pairing and the Wi-Fi list. A failure here must never stop
        # the LAN side (config checks and updates at home keep working without it).
        try:
            self.away: Away | None = Away(DATA_DIR, settings.away_host)
        except Exception:
            log.exception("away-from-home support failed to start: LAN only")
            self.away = None
        self.away_listening = False         # whether the listener Funnel forwards to is up (start_away_listener)
        self.reboot_to_update = False       # ask the puck to reboot (and so update) when it connects
        # Debug: puck settings to apply when it next connects (tool name, arguments), then reboot.
        self.pending_tools: list[tuple[str, dict]] = []
        self.reboot_after_tools = False
        if load_voice:
            self.load_voice()

    def load_voice(self) -> bool:
        """Load the speech models and cache the greetings. On failure (logged) the server still
        answers config checks and serves updates, so a fix can reach the puck; voice connections
        are refused until a retry succeeds."""
        try:
            if self.stt is None:
                self.stt = make_stt(self.settings.stt_model)
            if self.tts is None:
                self.tts = TextToSpeech(self.settings.voice, self.settings.speed)
                if hasattr(self.tts, "use_card"):   # (hearing has first call on it)
                    self.tts.use_card(after=lambda: getattr(self.stt, "trouble", None) != "still starting")
            book = self.voices
            if book is None:
                try:  # a voices problem must never cost Puck its speech: it keeps PUCK_VOICE then
                    book = voices.VoiceBook(DATA_DIR / "voices.json", self._default_voice(),
                                            kokoro_ids=getattr(self.tts, "kokoro_ids", None))
                    if hasattr(self.tts, "use"):
                        self.tts.use(book.now())  # the voice chosen last time, across restarts
                except Exception:
                    log.exception("voices couldn't be set up: speaking with PUCK_VOICE only")
                    book = None
            self.tts.synthesize("Ready.")   # (a voice that doesn't work is found out here)
            # Only now can another voice be chosen or tried: that speaks on tts_pool, and two threads at once in the one
            # synthesizer left it at the wrong pitch until the next restart, or without the NPU (a review, 2026-12-26).
            self.voices = book
        except Exception as e:  # any failure: keep serving updates, retry later
            self.voice_error = f"{type(e).__name__}: {e}"
            log.exception("speech models failed to load; config checks and updates keep working")
            return False
        self.voice_error = None
        self.voice_ready = True
        return True

    async def pin_lines(self) -> None:
        """What is said all the time plays straight from the cache: made once the door is open (seven seconds
        of every restart went into it first), and again for another voice."""
        self._voice_gen = getattr(self, "_voice_gen", 0)
        await self._pin_again([*personality.ALL_GREETINGS, LOOKING, *LOOKING_HERE.values()], self._voice_gen, wait_s=0)
        await self._voice_ahead()

    async def _voice_ahead(self) -> None:
        """What Puck has begun its answers with on two days or more is voiced after a start, while nobody talks. A restart
        forgot them all, and one answer in six waited 0.3 s for a first sentence that had been voiced before (measured
        2026-12-24). Kept in memory only, and let go of like any other sentence."""
        gen, loop, n = self._voice_gen, asyncio.get_running_loop(), 0
        try:
            lines = await asyncio.to_thread(trace.begun_with)
            for line in lines:
                while talking.now():
                    await asyncio.sleep(talking.TOUCH_S)
                if gen != self._voice_gen:
                    return   # (another voice by now)
                if (text := voice_text(line)) in self._tts_cache:
                    continue
                pcm = await loop.run_in_executor(self.tts_pool, self.tts.synthesize, text)
                if gen == self._voice_gen and len(self._tts_cache) < TTS_CACHE_SIZE:
                    self._tts_cache.setdefault(text, pcm)
                    n += 1
        except Exception:  # noqa: BLE001 -- (it only saves time)
            log.exception("couldn't voice ahead what I often begin with")
        if n:
            log.info("voiced ahead: %d sentences I often begin an answer with", n)

    def let_go_of_voiced(self) -> None:
        """Something was deleted for good (forget.AFTER_DELETING): the answers voiced so far are in memory, by their words."""
        self._tts_cache = {text: pcm for text, pcm in self._tts_cache.copy().items() if text in self._tts_pinned}

    def _default_voice(self) -> "voices.Voice":
        try:
            return voices.make(voices.DEFAULT, self.settings.voice, self.settings.speed,
                               known=getattr(self.tts, "kokoro_ids", None) or None, builtin=True)
        except ValueError as e:
            log.error("PUCK_VOICE=%r: %s; speaking as af_heart", self.settings.voice, e)
            return voices.make(voices.DEFAULT, "af_heart", 1.0, builtin=True)

    async def set_voice(self, name: str) -> "voices.Voice":
        """Speak as another voice from now on, and after a restart. ValueError if there's none by
        that name."""
        if self.voices is None or self.tts is None:
            raise RuntimeError("speech isn't loaded")
        before = self.voices.current
        voice = self.voices.choose(name)
        try:
            await self._speak_as(voice)
        except asyncio.CancelledError:
            raise  # (the switch itself carries on, shielded: it ends consistent either way)
        except Exception:
            self.voices.choose(before)  # it couldn't be spoken: say so, and keep the old one chosen
            raise
        return voice

    async def set_voice_speed(self, factor: float = 1.0, percent: float | None = None) -> tuple["voices.Voice", bool]:
        """The voice in use, faster or slower: by a factor of where it is ("speak slower", "double
        your speed"), or to a percentage of its own pace ("speed 150 percent", "normal speed").
        Kept in data/voices.json. (voice, whether it changed)."""
        if self.voices is None or self.tts is None:
            raise RuntimeError("speech isn't loaded")
        before = self.voices.now()
        target = self.voices.base_speed(before.name) * percent / 100 if percent is not None else before.speed * factor
        self.voices.set_speed(before.name, target)
        voice = self.voices.now()
        if voice.speed != before.speed:
            try:
                await self._speak_as(voice)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.voices.set_speed(before.name, before.speed)  # not spoken: not kept either
                raise
        return voice, voice.speed != before.speed

    async def _speak_as(self, voice: "voices.Voice") -> None:
        """Switch the synthesizer (on the TTS thread: between sentences, never during one). Done
        whole even if whoever asked goes away meanwhile (a tap, a dropped connection): cut short,
        the voice book, the synthesizer and the cached greetings disagreed (audit, 2026-12-13)."""
        task = asyncio.ensure_future(self._switch_voice(voice))
        self._switching = task  # held: a task nobody holds can be collected mid-way
        await asyncio.shield(task)

    async def _switch_voice(self, voice: "voices.Voice") -> None:
        """The greetings, which play straight from the cache, are made again in the new voice a
        moment later in the background: the reply to "change your voice" waited 5 s for them
        otherwise. Until then a greeting is synthesized when it's needed, in the new voice too."""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self.tts_pool, self.tts.use, voice)
        pinned, self._tts_pinned = sorted(self._tts_pinned | set(getattr(self, "_repin", ()))), set()
        self._tts_cache.clear()
        self._voice_gen = getattr(self, "_voice_gen", 0) + 1
        self._repin = pinned
        task = asyncio.create_task(self._pin_again(pinned, self._voice_gen))
        self._repinning = task  # kept: a task nobody holds can be collected mid-way
        log.info("voice now %s: %s", voice.name, voice.recipe())

    async def _pin_again(self, lines: list[str], gen: int, wait_s: float = 3) -> None:
        self._repin = lines
        await asyncio.sleep(wait_s)  # after the reply that announced the voice
        loop = asyncio.get_running_loop()
        for line in lines:
            if gen != self._voice_gen:
                return  # changed again meanwhile: that change makes its own
            try:
                pcm = await loop.run_in_executor(self.tts_pool, self.tts.synthesize, line)
            except Exception:
                log.exception("couldn't make the greeting again: %r", line)
                continue
            if gen == self._voice_gen:
                self._tts_cache[line] = pcm
                self._tts_pinned.add(line)
        if gen == self._voice_gen:
            self._repin = []

    async def preview_voice(self, voice: "voices.Voice", text: str) -> bytes:
        """A WAV of `text` in `voice`, without changing the voice in use (tools/puck-voice try)."""
        if self.tts is None:
            raise RuntimeError("speech isn't loaded")
        pcm = await asyncio.get_running_loop().run_in_executor(
            self.tts_pool, lambda: self.tts.render(text, self.tts.prepare(voice)))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(TextToSpeech.RATE)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    @staticmethod
    def _load_devices() -> dict[str, dict]:
        try:
            text = DEVICES_FILE.read_text()
        except FileNotFoundError:
            return {}
        except UnicodeDecodeError as e:
            _set_aside(None, f"is unusable ({e})")
            return {}
        except OSError as e:
            log.error("can't read %s (%s): starting with no device records", DEVICES_FILE, e)
            return {}
        try:
            raw = json.loads(text)
            if not isinstance(raw, dict):
                raise ValueError("not a JSON object")
        except (ValueError, RecursionError) as e:
            _set_aside(None, f"is unusable ({e})")
            return {}
        devices, problems = {}, []
        for device, info in raw.items():
            clean = _clean_record(info)
            if clean is None:
                problems.append(f"{device!r} isn't a device record")
                continue
            lost = sorted(set(info) - set(clean))
            if lost:
                problems.append(f"{device!r}: dropped {', '.join(lost)}")
            devices[device] = clean
        if problems:
            _set_aside(text, "had malformed entries (" + "; ".join(problems)[:300] + ")")
        return devices

    def save_devices(self) -> bool:
        """Atomic, so a crash mid-write can't lose the update bookkeeping. A failure (disk full,
        read-only) is logged and the bookkeeping stays in memory: it must never stop a config
        check from being answered (a fresh build that can't check in rolls itself back)."""
        return _write_devices(next(_SAVES), json.dumps(self.devices, indent=2))

    def describe_firmware(self, device: str) -> str:
        """For "what version are you running?": Puck's own version (its newest release notes, which go out with its code),
        and the watch app's, or the puck's build and whether it is the newest. "What's your current version?" got the
        watch app's alone, which says little of what Puck can do (2026-12-20)."""
        release = changelog.latest()
        mine = f"I'm Puck {release.version}" if release is not None else "I'm Puck"
        if device.startswith("shortcut:"):   # (typed, on the dashboard say: "I can't tell which build this puck runs", 2026-12-31)
            return f"{mine}."
        if device in self.watch_apps:
            app = self.watch_apps[device]
            newer, why = watchapp.update_for(self.watches.get(device))
            more = "" if newer is None and not bodies.older_app(app) else f" A newer one, {bodies.WATCH_APP}, is out." if newer is None else \
                f" A newer one, {newer.version}, is out, {SIGNED_OTHERWISE}." if why == watchapp.ANOTHER_KEY else \
                f" A newer one, {newer.version}, is out: {HAS_TO_BE_PUT_ON}" if why else f" A newer one, {newer.version}, goes in {self.watches.get(device).goes_in()} {WHEN_IT_GOES_IN}"
            return f"{mine}, and your watch app is version {app}.{more}"
        info = self.devices.get(device) or {}
        running = info.get("elf_sha256") or ""
        if not running:
            return f"{mine}. I can't tell which build this puck runs: it hasn't checked in with me yet."
        # The build id ends with the start of the app's own hash: say six of its characters.
        ident = f"version {info['version']}, build {running[:6]}" if info.get("version") else f"build {running[:6]}"
        build = current_release()
        if build is None:
            return f"{mine}. This puck runs Puck OS, {ident}. My server has no build published to compare it with."
        if running != build["app"]["elf_sha256"]:
            return (f"{mine}. This puck runs an older build of Puck OS, {ident}. A newer one is waiting on my "
                    "server; I install it after a question when no timer is running.")
        m = re.fullmatch(r"(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d-[0-9a-f]+", build.get("build_id", ""))
        when = commands.say_when(f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}") if m else ""
        return f"{mine}. This puck runs the newest Puck OS build{', made ' + when if when else ''}: {ident}."

    def describe_updates(self, device: str) -> str:
        """For "any new updates for you to download?": what is newer than what runs, as far as it is known here, and how it
        gets on. (It went to the web, and read the release notes of other assistants, 2026-12-24.)"""
        if (app := self.watch_apps.get(device)) is None:
            return f"{self.describe_firmware(device)} My own updates come from your computer."
        release = changelog.latest()
        mine = f"I'm Puck {release.version}" if release is not None else "I'm Puck"
        if release is not None and release.when():
            mine += f", from {release.when().removeprefix('on ')}"
        newer, why = watchapp.update_for(self.watches.get(device))
        if newer is None and bodies.older_app(app):
            return (f"There's one for your watch: its app is {app}, and {bodies.WATCH_APP} is out. But I haven't got it here to "
                    f"put in: it has to be published from your computer first. {mine}.")
        if newer is None:
            return f"None that I know of. {mine}, and your watch app is {app}, the newest. I look for one each time you wake me."
        if why == watchapp.ANOTHER_KEY:
            return f"There's one for your watch, {newer.version}, {SIGNED_OTHERWISE}. {mine}."
        if why:
            return (f"There's one for your watch: its app is {app}, and {newer.version} is out. {HAS_TO_BE_PUT_ON[0].upper()}{HAS_TO_BE_PUT_ON[1:]} "
                    f"{mine}.")
        trouble = f" It didn't go in last time: {its}." if (its := self.watches.get(device).trouble.rstrip(".")) else ""
        return (f"There's one for your watch: its app is {app}, and {newer.version} goes in {self.watches.get(device).goes_in()} {WHEN_IT_GOES_IN}{trouble} {mine}.")

    def pucks_at(self, ip: str | None) -> list[str]:
        """The pucks whose last config check came from `ip`."""
        return [d for d, info in self.devices.items() if info.get("board") == BOARD and info.get("ip") == ip]

    def new_snapshot_key(self) -> str:
        key = secrets.token_hex(8)
        self.snapshot_keys.add(key)
        return key

    def note_app_sent(self, ip: str | None, elf: str, device: str | None = None) -> None:
        """The whole firmware image went out to the puck at `ip` (or, from away, where every
        request comes from localhost, to `device`, whose signed link it was): one install attempt."""
        pucks = [device] if device in self.devices else ([] if device else self.pucks_at(ip))
        for device in pucks:
            info = self.devices[device]
            offer = info.get("offer") if isinstance(info.get("offer"), dict) else {}
            same = offer.get("elf") == elf
            if same and _count(offer.get("tries")) > 0 and offer.get("again") is not True:
                # Not offered again since the last counted download: the same link fetched again (by
                # anyone who has it), not another install. A real retry checks in first (audit).
                continue
            tries = _count(offer.get("tries")) + 1 if same else 1
            info["offer"] = {"elf": elf, "tries": tries, "offers": 0}
            log.info("%s downloaded firmware %s (install attempt %d of %d)", device, elf[:12], tries,
                     MAX_UPDATE_TRIES)
        if pucks:
            self.save_devices()
        else:
            log.info("firmware downloaded by %s, which isn't a puck that checked in", ip)

    def note_download_begun(self, ip: str | None, elf: str, device: str | None = None) -> None:
        """The puck asked for the firmware image: one of its few goes at getting all of it (a whole one is
        note_app_sent's, and starts the count over)."""
        for d in ([device] if device in self.devices else []) if device else self.pucks_at(ip):
            offer = self.devices[d].get("offer")
            if isinstance(offer, dict) and offer.get("elf") == elf:
                offer["offers"] = _count(offer.get("offers")) + 1

    def note_update_reboot(self, device: str) -> None:
        """We are about to reboot this puck for the published build."""
        release, info = current_release(), self.devices.get(device)
        if release is None or info is None:
            return
        elf = release["app"]["elf_sha256"]
        offer = info.get("offer") if isinstance(info.get("offer"), dict) else {}
        if offer.get("elf") != elf:
            offer = {"elf": elf, "tries": 0, "offers": 0}
        info["offer"] = {**offer, "reboots": _count(offer.get("reboots")) + 1}
        self.save_devices()

    def _ignores_updates(self, device: str, info: dict) -> bool:
        """Firmware only comes from a reply it can trust, and an unpaired puck can't check a LAN one
        (puck_net in its check-in: a build that does check). Offering it one used the offer up."""
        away = getattr(self, "away", None)
        return away is not None and bool((info.get("net") or {}).get("sync") is not None or
                                         (info.get("net") or {}).get("ssids")) and away.key_for(device) is None

    def note_assets_push(self, device: str) -> None:
        """We just told this puck to fetch the published assets (one try of its budget)."""
        release = current_release()
        info = self.devices.get(device)
        if not release or info is None:
            return
        sha = release["assets"]["sha256"]
        offer = info.get("assets_offer") if isinstance(info.get("assets_offer"), dict) else {}
        tries = _count(offer.get("tries")) + 1 if offer.get("sha") == sha else 1
        info["assets_offer"] = {"sha": sha, "tries": tries}
        self.save_devices()

    @staticmethod
    def _assets_wanted(info: dict, sha: str) -> bool:
        have = info.get("assets_sha256")
        if have == sha:
            return False
        offer = info.get("assets_offer") if isinstance(info.get("assets_offer"), dict) else {}
        budget = MAX_UPDATE_TRIES if have else 1  # unknown assets (never seen it flashed): push once
        return offer.get("sha") != sha or _count(offer.get("tries")) < budget

    def pending_update(self, device: str, host: str | None = None, links: Links | None = None) -> dict:
        """What this puck is missing: {'app': bool, 'assets': url-or-None}. The app comes first;
        the assets only once it runs the published app, so it never runs an old app on assets
        made for a newer one. `host`: our address as the puck sees it (for the download URL);
        `links`, if given, says how instead (from away: a signed link)."""
        none = {"app": False, "assets": None}
        info = self.devices.get(device) or {}
        if info.get("board") != BOARD or not info.get("elf_sha256"):
            return none
        release = current_release()
        if release is None:
            return none
        elf = release["app"]["elf_sha256"]
        if self._ignores_updates(device, info):
            return none
        if info["elf_sha256"] != elf:
            offer = info.get("offer") if isinstance(info.get("offer"), dict) else {}
            in_vain = offer.get("elf") == elf and _count(offer.get("reboots")) >= MAX_UNFINISHED_OFFERS
            return {"app": update_allowed(info, elf) and not in_vain, "assets": None}
        if not self._assets_wanted(info, release["assets"]["sha256"]):
            return none
        if links is None:
            links = Links(f"http://{host or self.settings.public_host}:{self.settings.port}")
        return {"app": False, "assets": links.download("/puck/assets.bin")}

    async def run_blocking(self, fn, *args):
        pool = self.tts_pool if self.tts is not None and fn == self.tts.synthesize else self.stt_pool
        return await asyncio.get_running_loop().run_in_executor(pool, privlog.carried(fn), *args)

    async def synthesize(self, text: str):
        """TTS with a small cache: greetings and repeated phrases come back instantly."""
        pcm = self._tts_cache.pop(text, None)
        if pcm is not None:
            self._tts_cache[text] = pcm  # most recently used goes last
        else:
            t = time.monotonic()
            pcm = await asyncio.get_running_loop().run_in_executor(self.tts_pool, self.tts.synthesize, text)
            log.info("tts %.2fs for %.1fs of speech: %s", time.monotonic() - t, len(pcm) / 24000, text[:40])
            if len(self._tts_cache) >= TTS_CACHE_SIZE:
                oldest = next((t for t in self._tts_cache if t not in self._tts_pinned), None)
                if oldest is not None:
                    self._tts_cache.pop(oldest)
            self._tts_cache[text] = pcm
        return pcm

    def likely_next(self) -> Conversation | None:
        """The conversation the next real question will most likely come in: the one every body shares, or else
        the newest that isn't a simulator's. The box reads it ahead when the server starts, so the first answer
        after a restart doesn't wait for it to read the whole conversation again (2026-12-19)."""
        mine = {d: c for d, c in self._conversations.items()
                if not d.startswith("sim:") and c.idle_seconds() < CONVERSATION_TTL_S}
        if not mine:
            return None
        convo = mine[UNIFIED_KEY] if UNIFIED and UNIFIED_KEY in mine else min(mine.values(), key=lambda c: c.idle_seconds())
        convo.briefing = handback.briefing() if handback.when_spoken() else ""   # (as for what is spoken: Session._tell_brain_the_body)
        return convo

    def warm_brain(self, convo: Conversation | None = None) -> None:
        """Fire-and-forget: the brain reads what their next question's prompt will begin with, before it comes."""
        get_ready = getattr(self.brain, "get_ready", None)
        if get_ready is not None:
            get_ready(convo)

    @staticmethod
    def _load_conversations() -> dict[str, Conversation]:
        """The conversations still running when the server stopped. A device whose entry is damaged
        (or dated under a clock that has since moved) starts fresh; the others are kept."""
        try:
            saved = json.loads(CONVERSATIONS_FILE.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError) as e:
            log.warning("couldn't read %s (%s): starting without the last conversation",
                        CONVERSATIONS_FILE.name, e)
            return {}
        if not isinstance(saved, dict):
            log.warning("%s isn't a conversation file: starting without the last conversation",
                        CONVERSATIONS_FILE.name)
            return {}
        now, out = time.time(), {}
        for device, c in list(saved.items())[:MAX_CONVERSATIONS]:
            try:
                idle = now - float(c["at"])
                messages = [{"role": str(m["role"]), "content": text_of(m["content"]),
                             **({"query": str(m["query"])} if m.get("query") else {}),
                             **{mark: True for mark in KEPT_MARKS if m.get(mark)},
                             # (an entry written down before its mark was kept: it is known by how the
                             # session words it, and gets the mark back rather than wait a day to age out)
                             **({"dictated": True} if m.get("role") == "user"
                                and text_of(m["content"]).startswith(ENTRY_REMEMBERED) else {}),
                             "at": min(now, float(m.get("at") or c["at"]))}
                            for m in c["messages"] if isinstance(m, dict)]
            except (TypeError, ValueError, KeyError, AttributeError, OverflowError) as e:
                log.warning("%s: dropping %s's conversation (%s)", CONVERSATIONS_FILE.name, device, e)
                continue
            # A negative age means the clock went back since (suspend, NTP, a restored copy): that
            # conversation is over, not fresh.
            if not 0 <= idle < CONVERSATION_TTL_S or not isinstance(device, str):
                continue
            out[device] = Conversation(messages, idle_s=idle)
            out[device].forget_old()
            for line in PROMPT_LINES:
                if isinstance(value := c.get(line), str) and len(value) <= MAX_PROMPT_LINE:
                    setattr(out[device], line, value)
        return out

    def save_conversation(self, device_id: str) -> None:
        """In the background, after each reply: what this puck and its people have said so far.
        Page text is left out (it is only useful while it is in front of the model, and it is the
        bulk of a day), so is anything a simulator said."""
        if device_id.startswith("sim:"):
            return
        self._write_conversations()

    def _write_conversations(self) -> None:
        """Every conversation still running but a simulator's, written whole, in the background. Not through
        a device's id: forget_expired once passed the first one in memory, a simulator's, which writes
        nothing, and a conversation that had ended stayed on disk."""
        if self._saving is not None and not self._saving.done():
            self._save_again = True  # ...so the last turn of the day is never the one that is lost
            return
        self._save_again = False
        for convo in self._conversations.values():
            convo.stamp()
            convo.forget_old_pages()  # most of what a day weighs, and no use once it is out of view
        try:
            text = json.dumps({d: {"at": time.time() - c.idle_seconds(),
                                   **{line: getattr(c, line) for line in PROMPT_LINES if getattr(c, line, "")},
                                   "messages": [{"role": m.get("role", "user"), "content": text_of(m.get("content")),
                                                 **({"query": m["query"]} if m.get("query") else {}),
                                                 **{mark: True for mark in KEPT_MARKS if m.get(mark)},
                                                 "at": round(m["at"], 1)}
                                                for m in c.messages]}
                               for d, c in self._conversations.items()
                               if not d.startswith("sim:") and c.idle_seconds() < CONVERSATION_TTL_S})
        except (TypeError, ValueError) as e:  # never let bookkeeping cost an answer
            log.warning("couldn't write down the conversation (%s): it stays in memory", e)
            return

        def write() -> None:
            tmp = CONVERSATIONS_FILE.with_suffix(".json.tmp")
            try:
                tmp.unlink(missing_ok=True)  # never write through a leftover file or a symlink
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with open(fd, "w", closefd=True) as f:
                    os.fchmod(fd, 0o600)  # what is said at the bench is nobody else's business
                    f.write(text)
                    f.flush()
                    os.fsync(fd)
                os.replace(tmp, CONVERSATIONS_FILE)
            except OSError as e:
                log.warning("couldn't save the conversation (%s): it's in memory only", e)

        loop = asyncio.get_running_loop()
        self._saving = loop.run_in_executor(None, write)
        self._saving.add_done_callback(
            lambda _: self._save_again and loop.call_soon(self._write_conversations))

    def write_conversations_now(self) -> None:
        """At once, on this thread, and waited for: something was deleted (forget.py), and the next check reads the
        file. The usual write (_write_conversations) happens in the background, whenever."""
        text = json.dumps({d: {"at": time.time() - c.idle_seconds(),
                               **{line: getattr(c, line) for line in PROMPT_LINES if getattr(c, line, "")},
                               "messages": [{"role": m.get("role", "user"), "content": text_of(m.get("content")),
                                             **({"query": m["query"]} if m.get("query") else {}),
                                             **{mark: True for mark in KEPT_MARKS if m.get(mark)},
                                             "at": round(m.get("at", time.time()), 1)}
                                            for m in c.messages]}
                           for d, c in self._conversations.items()
                           if not d.startswith("sim:") and c.idle_seconds() < CONVERSATION_TTL_S})
        tmp = CONVERSATIONS_FILE.with_suffix(".json.tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with open(fd, "w", closefd=True) as f:
            f.write(text)
            f.flush()
            os.fsync(fd)
        os.replace(tmp, CONVERSATIONS_FILE)

    def forget_expired(self) -> None:
        """Let go of what was said more than a day ago (CONVERSATION_TTL_S), in memory and in the file:
        what was said at the bench isn't kept lying around."""
        before = sum(len(c.messages) for c in self._conversations.values())
        for c in self._conversations.values():
            c.forget_old()
        fewer = sum(len(c.messages) for c in self._conversations.values()) < before
        over = [d for d, c in self._conversations.items() if c.idle_seconds() > CONVERSATION_TTL_S]
        for device in over:
            del self._conversations[device]
        if not self._conversations:
            if CONVERSATIONS_FILE.exists():
                try:
                    CONVERSATIONS_FILE.unlink()
                    log.info("every conversation has ended; %s removed", CONVERSATIONS_FILE.name)
                except OSError as e:
                    log.warning("couldn't remove %s (%s)", CONVERSATIONS_FILE.name, e)
        elif over or fewer:
            self._write_conversations()

    def network_looked_at(self) -> None:
        """After each look at which network this is (announce.Keeper): who was let in for being at home, and isn't any
        more, goes. For up to a minute Puck answers in a cafe as at home, and a stranger who got in then would have gone
        on being read the notebook when it had noticed (an audit, 2026-12-22)."""
        for ws, request in list(_guests(self).items()):
            if not _home_or_here(request):
                log.warning("not at home there now: ending the conversation of %s, which hasn't shown that it is a "
                            "paired device", request.remote)
                _spawn(self, ws.close(code=4003, message=b"not a home network"))

    def device_log_line(self, address: str, line: str) -> None:
        """Every line the puck logs over UDP. A hearing check reads the wake word's scores from
        here: they are reported nowhere else, and a miss is reported nowhere at all.

        Anything on the LAN can send to that port, so nothing here may raise on what it is given:
        one 400-digit number once turned `round(inf)` into an OverflowError, which devicelog took
        for a broken watcher and dropped for the life of the process, leaving every later check
        reporting that it heard nothing.
        """
        if not self._from_a_puck(address):
            return
        try:
            self.battery.saw(line)
        except Exception:
            log.exception("unreadable battery line from the puck's log, ignoring it: %.200r", line)
        try:
            self._device_log_line(address, line)
        except Exception:
            log.exception("unreadable line from the puck's log, ignoring it: %.200r", line)

    def _from_a_puck(self, address: str) -> bool:
        """Whether a log line came from where a puck last checked in from. Battery lines decide
        whether an update waits for the charger, and threshold lines what a hearing check compares
        against, so a stranger on the LAN mustn't be able to write either. Until a puck has
        checked in from the LAN there is nothing to compare with: everything is taken, as before."""
        known = {info.get("ip") for info in self.devices.values() if isinstance(info, dict)}
        known.discard(None)
        return not known or not address or address in known

    def _device_log_line(self, address: str, line: str) -> None:
        # The puck says its threshold at boot. Taking it from there rather than remembering what
        # we last set means a check compares against the number really in force, including one
        # set over USB or left behind by an older build.
        m = wakecheck.THRESHOLD_LINE.search(line)
        if m is not None and len(m["threshold"]) <= 12:
            try:
                pct = round(float(m["threshold"]) * 100)
            except (ValueError, ArithmeticError):
                pct = 0
            if 1 <= pct <= 100:
                self.wake_threshold_pct = pct
            # A boot line during a check means the puck restarted, which took the floor with it:
            # anything scored from here on was judged at the normal threshold, so the check is
            # over and must not be reported as if it had measured what it set out to.
            if self.wake_check is not None and not self.wake_check.stopped:
                log.info("the puck restarted during a hearing check: ending it")
                self.wake_check.interrupted = True
        check = self.wake_check
        if check is None or check.stopped or check.interrupted:
            return
        # Scores count only from the puck the check belongs to. The device id is a MAC and the log
        # carries an address, so this is the best tie available: the address it was last seen at.
        # (Stored as "ip" by the config check: this read "address", which nothing ever stored,
        # so the filter never filtered.)
        known = (self.devices.get(check.device) or {}).get("ip")
        if known and address and address != known:
            return
        heard = check.saw(line)
        if heard is not None:
            log.info("hearing check: %d of %d, scored %.3f", check.counted, check.want,
                     heard.score)

    def conversation_key(self, device_id: str) -> str:
        """One Puck, several bodies (the puck, the watch): one conversation for all of them (the
        user's choice, 2026-12-14). Simulators keep their own, so a test never joins the real one."""
        return device_id if device_id.startswith("sim:") or not UNIFIED else UNIFIED_KEY

    def conversation_for(self, device_id: str) -> Conversation:
        key = self.conversation_key(device_id)
        if key == UNIFIED_KEY and key not in self._conversations:
            # Saved before there was one Puck: carry on the most recent body's conversation.
            mine = [d for d in self._conversations if not d.startswith("sim:")]
            if mine:
                newest = min(mine, key=lambda d: self._conversations[d].idle_seconds())
                self._conversations[key] = self._conversations.pop(newest)
                for d in mine:
                    if d != newest:
                        self._conversations.pop(d, None)
        device_id = key
        convo = self._conversations.get(device_id)
        if convo is None or convo.idle_seconds() > CONVERSATION_TTL_S:
            if convo is None:
                self._room_for_conversation(device_id)
            convo = self._conversations[device_id] = Conversation()
        convo.stamp()
        convo.forget_old()
        return convo

    def _room_for_conversation(self, key: str) -> None:
        """Room for one more, made among its own kind: a simulator only ever takes another simulator's
        place, and the one conversation every body shares (UNIFIED_KEY) is never the one to go."""
        sim = key.startswith("sim:")
        kind = [d for d in self._conversations if d.startswith("sim:") == sim]
        if len(kind) >= (MAX_SIM_CONVERSATIONS if sim else MAX_CONVERSATIONS):
            if going := [d for d in kind if d != UNIFIED_KEY]:
                del self._conversations[max(going, key=lambda d: self._conversations[d].idle_seconds())]


def server_host(request: web.Request, settings: Settings) -> str:
    """The address the puck reached this server on, for the URLs handed back to it. Right even if
    the laptop's IP changed since startup, or the service started before Wi-Fi was up (then the
    startup guess is 127.0.0.1 and the puck would be sent to itself). PUCK_PUBLIC_HOST wins."""
    if os.environ.get("PUCK_PUBLIC_HOST"):
        return settings.public_host
    transport = request.transport
    sockname = transport.get_extra_info("sockname") if transport is not None else None
    host = sockname[0] if sockname else ""
    if host.startswith("::ffff:"):
        host = host[len("::ffff:"):]
    if not host or host in ("127.0.0.1", "::1", "0.0.0.0", "::"):
        return settings.public_host  # a local client (devsim): the LAN guess is what it expects
    return f"[{host}]" if ":" in host else host


_WARNED: dict[str, tuple[float, int]] = {}


def _warn_rarely(kind: str, message: str, *args) -> None:
    """A warning anyone on the network can cause, at most once a minute per kind (with how many
    were left out): a flood must not wash the real log away (journald drops past its rate)."""
    now = time.monotonic()
    last, quiet = _WARNED.get(kind, (0.0, 0))
    if last and now - last < 60:
        _WARNED[kind] = (last, quiet + 1)
        return
    _WARNED[kind] = (now, 0)
    log.warning(message + (f" ({quiet} more in the last minute)" if quiet else ""), *args)


@web.middleware
async def _strangers(request: web.Request, handler) -> web.StreamResponse:
    """What anybody but this machine has Puck write down is a stranger's, so much a minute (privlog.STRANGER), until
    they prove to be a paired device."""
    here = request.remote in ("127.0.0.1", "::1") and not _proxied(request)
    privlog.STRANGER.set(None if here else request.remote or "?")
    return await handler(request)


def _device_id(request: web.Request) -> str:
    """What a request says it is from: anything at all, and it goes into the log and the records."""
    return request.headers.get("Device-Id", request.remote or "unknown")[:MAX_DEVICE_ID]


def _not_a_web_page(request: web.Request) -> None:
    """Browsers say which page a request comes from; the puck and the watch never do. Without this, any page
    open on a computer at home could check in as a puck."""
    if "Origin" in request.headers:
        raise web.HTTPForbidden()


def _paired_as(ctx, device: str) -> str | None:
    """The paired body a Device-Id names (also when written another way, "02:00:00:00:00:0A"), or None."""
    away = getattr(ctx, "away", None)
    canon = device.strip().lower()
    if away is None or not away_mod.MAC.fullmatch(canon) or away.key_for(canon) is None:
        return None
    return canon


def _bearer(request: web.Request) -> str:
    auth = request.headers.get("Authorization", "")
    return auth[len("Bearer "):] if auth.startswith("Bearer ") else ""


NOT_HOME = ("Puck is on a network it doesn't know as home: only paired devices get a token here "
            "(tools/puck homenet, on Puck's machine, says which it is and how to make it home)")
THROUGH_A_PROXY = "This came through a proxy, so from anywhere: only paired devices get a token that way"
_SAID_UNPROVEN: set[str] = set()


def _unproven(request: web.Request, away: Away, device: str) -> web.Response | None:
    """None when a paired body's config check may have its own token. It proves it holds its key (X-Puck-Proof, an HMAC
    with it of its nonce and Device-Id: Away.proof_ok), and off home it must: anyone can say its Device-Id, which is on
    the air. At home a watch app that doesn't send one yet is let in, as before (said once a device); a wrong one
    never is."""
    proof, nonce = request.headers.get("X-Puck-Proof", ""), request.headers.get("X-Puck-Nonce", "")
    request["puck_proved"] = False
    # (A nonce that asks for no token to be sent never comes without its proof: somebody on the way took that out, to
    # hand the watch the answer anyone at home gets, signed for its own nonce.)
    if proof or nonce.startswith(away_mod.SEALED_NONCE):
        if away.proof_ok(device, nonce, proof):
            request["puck_proved"] = True   # (its own token, then: the one a fix may be decided over)
            privlog.STRANGER.set(None)
            return None
        _warn_rarely("proof", "refused a config check from %s as %s: its proof of the key is wrong", request.remote, device)
        return web.json_response({"error": "wrong proof"}, status=403)
    if not _home_or_here(request):
        _warn_rarely("no-proof", "refused a config check from %s as %s off home: no proof of its key", request.remote,
                     device)
        return web.json_response({"error": "not a home network",
                                  "message": "off home a paired device proves it is itself (a newer watch app)"},
                                 status=403)
    if device not in _SAID_UNPROVEN and len(_SAID_UNPROVEN) < MAX_DEVICES:
        _SAID_UNPROVEN.add(device)
        log.info("%s is paired and sent no proof of its key (an older watch app): taken at home, refused off it", device)
    return None


def _proxied(request: web.Request) -> bool:
    """Through a proxy: a Funnel or Serve pointed at the home port by mistake. Its requests come from this machine, and
    whoever sent them may be anywhere."""
    return any(h in request.headers for h in ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded")) \
        or any(h.lower().startswith("tailscale-") for h in request.headers)


def _home_or_here(request: web.Request) -> bool:
    """On a home network (homenet.py, announce.Keeper sets ctx.at_home and ctx.strange), or asked from this machine
    itself (devsim), not through a proxy: where the shared token may be handed out and used."""
    if _proxied(request):   # (at home this wasn't asked: the token for anybody at all, an audit, 2026-12-22)
        _warn_rarely("proxied", "somebody came to the home port through a proxy: only paired devices get in that way. "
                     "Is Tailscale Funnel or Serve pointed at it, instead of at the away port?")
        return False
    ctx = request.app["ctx"]
    if getattr(ctx, "at_home", True):
        strange = getattr(ctx, "strange", None)
        if strange is None:
            return True
        here = request.transport.get_extra_info("sockname") if request.transport is not None else None
        if not strange.brought(here[0] if here else "", request.remote or ""):
            return True
    return request.remote in ("127.0.0.1", "::1")


def _forwarded_for(request: web.Request) -> str:
    """Who is on the other end of a Funnel request (for the log and the pairing list only: it is
    whatever the proxy says, never a reason to trust anyone)."""
    return request.headers.get("X-Forwarded-For", "").split(",")[0].strip()[:64] or (request.remote or "")


def _away_refusal(request: web.Request, away: Away | None, device: str) -> web.Response | None:
    """None if this config check comes from a paired puck; otherwise the answer to send instead.
    A puck whose key isn't paired yet gets its pairing code back (it shows its own on screen)."""
    if away is None:
        return web.json_response({"error": "unavailable"}, status=503)
    key = request.headers.get("X-Puck-Key", "")
    if not away_mod.MAC.fullmatch(device) or not away_mod.KEY.fullmatch(key):
        return web.json_response({"error": "unauthorized"}, status=401)
    if away.check_key(device, key, _forwarded_for(request)):
        return None
    code = away.pending_code(device, key)
    if code is None:  # not kept (too many waiting): no code, which would only help someone guess
        return web.json_response({"error": "pairing busy"}, status=429)
    return web.json_response({"error": "not paired", "pair_code": code}, status=403)


def _make_room(ctx) -> None:
    """Anyone at home can make up devices: the unpaired one that checked in longest ago goes, so that they
    can't keep a real puck from ever being known."""
    away = getattr(ctx, "away", None)
    strangers = [d for d in ctx.devices if away is None or away.key_for(d) is None]
    if strangers:
        oldest = min(strangers, key=lambda d: _count((ctx.devices[d].get("net") or {}).get("at")))
        log.info("forgetting %s, not paired and not seen for longest, to make room", oldest)
        del ctx.devices[oldest]


async def ota(request: web.Request) -> web.Response:
    """The puck asks here (on every boot) where its voice server is and whether to update. On the
    away listener, only a paired puck gets an answer, and every URL in it leads back through Funnel."""
    ctx: Context = request.app["ctx"]
    settings: Settings = ctx.settings
    away: Away | None = getattr(ctx, "away", None)
    from_away = bool(request.app.get("away"))
    _not_a_web_page(request)
    device = _device_id(request)
    if from_away:
        refused = _away_refusal(request, away, device)
        if refused is not None:
            return refused
    elif _paired_as(ctx, device) == device:
        # A paired body gets its own token below. Its Device-Id is on the air, so off home it proves it holds its key.
        if (refused := _unproven(request, away, device)) is not None:
            return refused
    elif not _home_or_here(request):
        # Off home (homenet.py) the shared token isn't handed out: it opens a conversation with Puck, and a cafe's
        # network is everybody's.
        _warn_rarely("not-home", "refused a config check from %s (%s): not a home network, and it isn't paired",
                     request.remote, device)
        return web.json_response({"error": "not a home network",
                                  "message": THROUGH_A_PROXY if _proxied(request) else NOT_HOME}, status=403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    body = body if isinstance(body, dict) else {}
    application = body.get("application") if isinstance(body.get("application"), dict) else {}
    board = body.get("board") if isinstance(body.get("board"), dict) else {}
    reported = body.get("puck_net") if isinstance(body.get("puck_net"), dict) else {}
    # (a watch asking for alerts asks every 20 s while something prints, and one that gets the way ready for a tap asks
    # as the wrist comes up: not a line each time. The tap that takes it says how often that was: bodies.start_line)
    (log.debug if body.get("alerts") is True or body.get("ahead") is True else log.info)(
        "config check from %s%s (%.60s, firmware %.60s, ip %.60s, wifi %.60s dBm)",
        device,
        f" away from home, on {_forwarded_for(request)}" if from_away else "",
        board.get("name") or board.get("type"),
        application.get("version"),
        board.get("ip"),
        board.get("rssi"),
    )
    running = application.get("elf_sha256", "")
    running = running if isinstance(running, str) and _SHA256.fullmatch(running) else ""
    board_type = board.get("type") or board.get("name")
    paired = from_away or _paired_as(ctx, device) == device
    proved = paired and not from_away and request.get("puck_proved", False)
    seals = request.headers.get("X-Puck-Nonce", "").startswith(away_mod.SEALED_NONCE)
    if proved:
        away.show(device, "proves", *(("token_a_check", "sealed") if seals else ()))
    if board_type == "puck-watch" and (from_away or proved):
        away.show(device, "token_a_check")
    # What a paired body says of itself is kept when this check proved that it is itself; without that only while it
    # has never sent a proof (an older firmware or app). Anyone at home can say its Device-Id: the puck was then at
    # the stranger's address, and downloads begun from there used up its goes at an update (2026-12-22).
    believed = from_away or not paired or proved or not away.shown(device, "proves")
    if from_away:
        links = away.links(device, request.headers.get("Host", ""))
        if links is None:  # Funnel always says which name it was reached on
            return web.json_response({"error": "this server doesn't know its public name"}, status=503)
        voice = {"token": away.voice_token(device)}
    else:
        links = Links(f"http://{server_host(request, settings)}:{settings.port}")
        # A paired body gets a token of its own at home too, in a reply signed with its key (below), and it
        # is the only one that opens its channel here: the shared token is for bodies with no key here yet.
        if not paired:
            voice = {"token": settings.token}
        elif proved and away.shown(device, "sealed"):
            if not seals:
                _warn_rarely("not-sealed", "%s works out its own voice token, and now asked to be sent one, as an "
                             "older app does: it isn't. If its app was put back to an older one, pair it again", device)
            voice = {"salt": away.sealed_token(device, request.remote or "", request.headers["X-Puck-Nonce"])}
        elif proved and away.shown(device, "token_a_check"):
            voice = {"token": away.token_for_check(device, request.remote or "")}
        else:
            voice = {"token": away.lan_token(device, proved=proved)}
    firmware = {"version": application.get("version", "0.0.0"), "url": ""}
    version = application.get("version")
    if board_type == "puck-watch" and believed and isinstance(version, str) and re.fullmatch(
            r"[\w.-]{1,32}", version) and (paired or device in ctx.watch_apps or len(ctx.watch_apps) < MAX_DEVICES):
        ctx.watch_apps[device] = version
        if paired:
            ctx.watches.heard(device, application)
    if board_type == BOARD and believed and device not in ctx.devices and len(ctx.devices) >= MAX_DEVICES:
        _make_room(ctx)
    known = device in ctx.devices or len(ctx.devices) < MAX_DEVICES
    if board_type == BOARD and believed and known:  # a puck (simulators send no board): remember what it runs
        info = ctx.devices.setdefault(device, {})
        info.update({"elf_sha256": running, "board": board_type})
        if isinstance(application.get("version"), str):
            info["version"] = application["version"][:32]
        if not from_away:  # from away every request comes from localhost: that's not where it is
            info["ip"] = request.remote
        net = _clean_net({"via": "away" if from_away else "lan",
                          "ssid": reported.get("ssid") or board.get("ssid"),
                          "ssids": reported.get("ssids"), "sync": reported.get("sync"),
                          "at": int(time.time())})
        if net:
            info["net"] = net
        release = current_release()
        if release and running:
            elf = release["app"]["elf_sha256"]
            offer = info.get("offer") if isinstance(info.get("offer"), dict) else {}
            if running == elf:
                if info.pop("offer", None):
                    log.info("%s installed the update: now running %s", device, elf[:12])
            elif _battery_holds_update(ctx):
                log.info("update for %s waits for the charger: on battery and low", device)
            elif not from_away and ctx._ignores_updates(device, info):
                pass   # (pairing comes first)
            elif update_allowed(info, elf):
                offer = offer if offer.get("elf") == elf else {"elf": elf, "tries": 0, "offers": 0}
                tries = _count(offer.get("tries"))
                info["offer"] = {**offer, "again": True}
                firmware = {"version": release["version"], "force": 1,
                            "url": links.download("/puck/firmware.bin"),
                            "sha256": release["app"]["sha256"]}  # the puck checks what it gets
                log.info("offering firmware update to %s: %s -> %s (%d of %d install attempts used)",
                         device, running[:12], elf[:12], tries, MAX_UPDATE_TRIES)
                ctx.reboot_to_update = False
            else:
                tries = _count(offer.get("tries"))
                why = (f"it installed it {tries} times and came back on {running[:12]} (it probably crashes "
                       "or can't reach this server; flash it over USB to see the log)"
                       if tries >= MAX_UPDATE_TRIES else
                       f"it began to download it {_count(offer.get('offers'))} times and was rebooted for it "
                       f"{_count(offer.get('reboots'))} times without getting all of it")
                log.warning("not offering %s to %s again: %s. POST /puck/debug/reset-offer to let it try again",
                            elf[:12], device, why)
        await _devices_saved(ctx)
    offset = datetime.now().astimezone().utcoffset()
    reply = {
        "websocket": {"url": links.voice, **voice},
        "server_time": {
            "timestamp": int(time.time() * 1000),
            "timezone_offset": int(offset.total_seconds() // 60) if offset else 0,
        },
        "firmware": firmware,
    }
    if away is not None and board_type == BOARD and away_mod.MAC.fullmatch(device):
        try:  # whether it is paired, and (sealed with its key) the Wi-Fi networks it should know
            reply["puck_net"] = away.reply(device, reported)
            if believed and "box" in reply["puck_net"] and isinstance((ctx.devices.get(device) or {}).get("net"),
                                                                      dict):
                ctx.devices[device]["net"]["sent"] = away.payload()["sync"]  # applied as it arrives
                await _devices_saved(ctx)
        except Exception:  # never let this cost the puck its config check
            log.exception("couldn't prepare the Wi-Fi update for %s", device)
    # Printer alerts and reminders (machines/alerts.py), for your own paired watch's background check, which asks for
    # them: the ones it hasn't had, and when to ask again. Not in the check before a conversation, which would use
    # them up unsaid: a conversation open is told them itself (alerts.tell_open). "alerts_had" in the check is the ids
    # of those that have reached it: an app that says so (from 2026-12-22 on) is given one until it does, in case an
    # answer is lost, and is told which of the ones it names are still so.
    if body.get("alerts") is True and (from_away or (_paired_as(ctx, device) == device and request.get("puck_proved"))):
        from .machines import alerts as alerts_mod
        on, had = alerts_mod.enabled(), body.get("alerts_had")
        if names := isinstance(had, list):
            still = alerts_mod.WATCHER.has(device, had)
            reply["alerts_still"] = still if on else [a.id for a in alerts_mod.WATCHER.alerts
                                                      if a.id in still and a.kind in alerts_mod.IN_A_GAP]
        # (no more than the watch keeps of one answer: the rest were marked as had, and never heard -- the review)
        talking = (getattr(ctx, "live_sessions", None) or {}).get(device)
        talking = talking is not None and not talking.closed and getattr(talking, "own_key", False)
        reply["alerts"] = [a.public() for a in alerts_mod.WATCHER.give(device, alerts_mod.MOST_GIVEN, names, talking, on)]
        reply["alerts_every"] = alerts_mod.WATCHER.every(device)
    # The app's own update (watchapp.py), for a paired watch that has shown it is that watch, in an answer it can trust: the
    # first thing it hears of at every wake. Whether now is a moment to be without the red button is asked of the machines
    # only in the background check and in one for the update alone ("update"), after which the watch decides by itself; in a
    # conversation the session says (session._update_from_watch), and nobody waits for the machines before it.
    if board_type == "puck-watch" and (from_away or proved) and (
            app := watchapp.offer(ctx.watches.get(device))) is not None:
        # (the link is signed at home too: the app has the addresses of this Puck in it, and is nobody else's business)
        reply["app"] = {"version": app.version, "code": app.code, "size": app.size, "sha256": app.sha256,
                        "url": links.base + away.sign(app.path, device)}
        if (body.get("alerts") is True or body.get("update") is True) and (why := await watchapp.not_now()):
            reply["app"]["hold"] = why
    if not from_away and away is not None and away_mod.MAC.fullmatch(device):
        body = json.dumps(reply).encode()
        nonce = request.headers.get("X-Puck-Nonce", "")
        signature = away.sign_lan(device, body, nonce if away_mod.NONCE.fullmatch(nonce) else "")
        if signature is not None:  # a paired puck believes a LAN reply only with this
            return web.Response(body=body, content_type="application/json", headers={"X-Puck-Sig": signature})
    return web.json_response(reply)


_VERIFIED: dict[Path, tuple[tuple, str, bytes]] = {}  # path -> (file stamp, sha256, its bytes)


def _release_bytes(path: Path) -> tuple[tuple, str, bytes]:
    """A release file's bytes and sha256, read and hashed once per publish (by its stamp): each
    request re-reading 6 MiB and hashing it on the event loop stalled everything else."""
    st = path.stat()
    stamp = record.looks(path, st)
    hit = _VERIFIED.get(path)
    if hit and hit[0] == stamp:
        return hit
    data = path.read_bytes()
    hit = (stamp, hashlib.sha256(data).hexdigest(), data)
    _VERIFIED[path] = hit
    return hit


async def _send_release_file(request: web.Request, path: Path,
                             sha256: str) -> tuple[web.StreamResponse, bool]:
    """Stream a release file if it still matches the release (checked by its sha256: a publish may
    have replaced it since the check). Returns the response and whether every byte went out
    (False for HEAD)."""
    try:
        _, have, data = await asyncio.get_running_loop().run_in_executor(None, _release_bytes, path)
    except OSError:
        raise web.HTTPNotFound()
    if have != sha256:
        raise web.HTTPServiceUnavailable(text="the release is being replaced: try again\n")
    resp = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
    resp.content_length = len(data)
    await resp.prepare(request)
    if request.method != "GET":
        return resp, False
    for i in range(0, len(data), 64 * 1024):
        await resp.write(data[i:i + 64 * 1024])  # raises if the puck goes away mid-transfer
    await resp.write_eof()
    return resp, True


def _signed_device(request: web.Request) -> str | None:
    """From away, a download must be a signed link a paired puck was given (403 otherwise); it
    names that puck. On the LAN there is none (None)."""
    if not request.app.get("away"):
        return None
    away: Away | None = getattr(request.app["ctx"], "away", None)
    device = away.signed_device(request.path, request.query) if away is not None else None
    if device is None:
        raise web.HTTPForbidden()
    return device


async def assets_download(request: web.Request) -> web.StreamResponse:
    ctx: Context = request.app["ctx"]
    signed = _signed_device(request)
    release = current_release()
    if release is None:
        raise web.HTTPNotFound()
    sha = release["assets"]["sha256"]
    if request.method == "GET":
        log.info("puck %s is downloading the assets (%d KiB)", signed or request.remote,
                 release["assets"]["size"] // 1024)
    resp, complete = await _send_release_file(request, ASSETS_BIN, sha)
    if complete:
        # Only now: the puck that asked has every byte (it verifies and applies them at boot).
        pucks = ([signed] if signed in ctx.devices else []) if signed else ctx.pucks_at(request.remote)
        for device in pucks:
            info = ctx.devices[device]
            info["assets_sha256"] = sha
            info.pop("assets_offer", None)
            log.info("%s has the new assets %s", device, sha[:12])
        ctx.save_devices()
    return resp


async def firmware_download(request: web.Request) -> web.StreamResponse:
    ctx: Context = request.app["ctx"]
    signed = _signed_device(request)
    release = current_release()
    if release is None:
        raise web.HTTPNotFound()
    elf = release["app"]["elf_sha256"]
    if request.method == "GET":
        log.info("puck %s is downloading firmware %s", signed or request.remote, elf[:12])
        ctx.note_download_begun(request.remote, elf, signed)
    resp, complete = await _send_release_file(request, FIRMWARE_BIN, release["app"]["sha256"])
    if complete:  # one install attempt: counted here, not per offer (an offer may be put off)
        ctx.note_app_sent(request.remote, elf, signed)
    return resp


_REST_OF_IT = re.compile(r"bytes=(\d{1,12})-")


async def watch_app_download(request: web.Request) -> web.StreamResponse:
    """GET /puck/watch/<its SHA-256>.apk: the app published for the watch (watchapp.py), or the rest of it: a watch that
    lost its connection half way goes on from there ("Range: bytes=1200000-"). By what is in it, so that the rest is
    never another app's. Only by the signed link that a paired watch was given in its config check, at home as from away."""
    away: Away | None = getattr(request.app["ctx"], "away", None)
    signed = away.signed_device(request.path, request.query) if away is not None else None
    if signed is None:
        raise web.HTTPForbidden()
    app = watchapp.published()
    if app is None or request.match_info["sha256"] != app.sha256:
        raise web.HTTPNotFound()
    asked = request.headers.get("Range")
    start, status = 0, 200
    headers = {"Content-Type": "application/vnd.android.package-archive", "Accept-Ranges": "bytes", "ETag": f'"{app.sha256}"'}
    if asked is not None and (m := _REST_OF_IT.fullmatch(asked)) is not None:   # (any other kind of range: all of it, as is allowed)
        start, status = int(m[1]), 206
        if start >= app.size:
            raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{app.size}"})
        headers["Content-Range"] = f"bytes {start}-{app.size - 1}/{app.size}"
    if request.method == "GET":
        log.info("the watch %s is fetching its app %s%s", signed, app.version, f", from {start / 1e6:.1f} MB on" if start else "")
    resp = web.StreamResponse(status=status, headers=headers)
    resp.content_length = app.size - start
    await resp.prepare(request)
    if request.method == "GET":
        whole = memoryview(app.data)
        try:
            for i in range(start, app.size, 64 * 1024):
                await resp.write(bytes(whole[i:i + 64 * 1024]))
            await resp.write_eof()
        except ConnectionError:   # (somebody talks, or left the house: no error of Puck's, and the night's report counts those)
            log.info("the watch %s broke off fetching its app: it comes back for the rest", signed)
    return resp


# ---- debug endpoints (this machine only) ---------------------------------------------------

_LOCAL_HOST = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?", re.IGNORECASE)


def _require_local_debug(request: web.Request) -> None:
    """Debug endpoints: this machine only (both the connection and the Host header must say so,
    which also stops DNS rebinding), and with a header a web page can't send without asking."""
    if (request.remote not in ("127.0.0.1", "::1") or _proxied(request)
            or request.headers.get("X-Puck-Debug") != "1"
            or not _LOCAL_HOST.fullmatch(request.headers.get("Host", ""))):
        raise web.HTTPForbidden(
            text="local debug only: POST to http://127.0.0.1:<port>/... with the header X-Puck-Debug: 1\n")


def _require_own_user(request: web.Request) -> None:
    """The same, and Puck's own user: only it can read data/own_token (config.own_token)."""
    _require_local_debug(request)
    mine = own_token()
    if not mine or not away_mod.same(request.headers.get("Authorization", ""), f"Bearer {mine}"):
        raise web.HTTPForbidden(text="Puck's own user only: the Authorization header carries data/own_token\n")


_ASKS: dict[str, list[float]] = {}


async def ask_by_text(request: web.Request) -> web.Response:
    """POST /puck/ask {"text": "..."} with "Authorization: Bearer <a Shortcut's token>" (ask.py): a typed question,
    answered as the watch is, as JSON. From away where Tailscale reaches the away listener, or at home on this one;
    only a token made on this machine for this door gets in (one overheard on the home Wi-Fi opens nothing from away),
    and no more than 20 questions a minute for each. 503 "busy" while another answer goes on for too long."""
    away = bool(request.app.get("away"))
    name = ask_mod.who(request.headers.get("Authorization", ""), "away" if away else "home")
    if name is None:
        raise web.HTTPUnauthorized(text="a Shortcut's token for this address: tools/puck ask add NAME"
                                        f"{'' if away else ' --home'}, on Puck's machine\n")
    if not away and not _home_or_here(request):   # (a --home token travels in plain http: home only, as it says)
        _warn_rarely("ask-not-home", "refused a Shortcut's question from %s off home", request.remote)
        return web.json_response({"say": "That token only works on my home network itself. "
                                         "Through Tailscale I need the other kind.",
                                  "error": "not a home network"}, status=403)
    now = time.monotonic()
    recent = [t for t in _ASKS.get(name, []) if now - t < 60]
    if len(recent) >= 20:
        raise web.HTTPTooManyRequests(text="twenty a minute at most\n")
    _ASKS[name] = recent + [now]
    body = await _body(request)
    text = body.get("text") if isinstance(body.get("text"), str) else ""
    if not text.strip():
        raise web.HTTPBadRequest(text='{"text": "what to ask"}\n')
    def still_there() -> bool:   # (a Shortcut that gave up waiting is answered no more: aiohttp goes on otherwise)
        return (t := request.transport) is not None and not t.is_closing()
    try:
        return web.json_response(await ask_mod.answer(request.app["ctx"], text, name, still_there))
    except ask_mod.Busy as e:
        return web.json_response({"say": str(e), "sentences": [str(e)], "busy": True}, status=503)
    except ask_mod.Gone:
        return web.Response(status=499, text="gone\n")   # (nobody is there to read it)


async def forget_local(request: web.Request) -> web.Response:
    """POST /puck/local/forget {"turns": [{"day": "2026-12-20", "at": "...", "heard": "...", "turn": "..."}],
    "journal": true}: delete these exchanges for good (forget.py) here, where Puck's memory of the conversation is,
    check every file, and answer with the receipt. This machine, and Puck's own user (data/own_token, which only it can
    read), only. All of them, however many: one that isn't found is counted in the receipt ("not_found")."""
    _require_own_user(request)
    body = await _body(request)
    wanted = body.get("turns") if isinstance(body.get("turns"), list) else []
    ctx: Context = request.app["ctx"]

    def find() -> list:
        gone, days = {}, {}
        for t in wanted:
            try:
                day, at = date.fromisoformat(str(t["day"])), datetime.fromisoformat(str(t["at"]))
                heard, turn = str(t["heard"]), str(t.get("turn") or "")
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if at.tzinfo is not None:
                at = at.astimezone().replace(tzinfo=None)
            if day not in days:
                days[day] = forget_mod.exchanges(day)   # (each day read once)
            for e in days[day]:
                if (e.turn == turn) if (turn and e.turn) else (e.heard.strip() == heard.strip() and e.near(at, 1)):
                    gone[id(e)] = e
        return list(gone.values())

    gone = await asyncio.to_thread(find)
    stripped = forget_mod.strip_conversations(gone, ctx)   # here, on the server's own thread
    receipt = await asyncio.to_thread(forget_mod.forget, gone, body.get("journal") is not False, stripped, len(wanted))
    return web.json_response(receipt)


async def sticks_local(request: web.Request) -> web.Response:
    """POST /puck/local/sticks: the Puck sticks connected now, and what each runs. This machine only."""
    _require_local_debug(request)
    try:
        sticknet.of(stick_hub.HUB).look()      # (one may have been taken off the net just now: machines stick-remove)
    except OSError as e:
        log.warning("what the sticks are to run can't be looked at now: %s", e)
    return web.json_response({"sticks": stick_hub.status()})


async def stick_program(request: web.Request) -> web.StreamResponse:
    """POST /puck/local/sticks/program?stick=NAME, the program as the body: the stick runs it from now on, if it works
    there (machines/stickware.py)."""
    _require_own_user(request)
    data = bytearray()
    async for some in request.content.iter_any():
        data += some
        if len(data) > stickware.MAX_IMAGE:
            raise web.HTTPRequestEntityTooLarge(stickware.MAX_IMAGE, len(data))
    return await _stick_job(request, stickware.update_with(bytes(data)))


async def stick_back(request: web.Request) -> web.StreamResponse:
    """POST /puck/local/sticks/back?stick=NAME: the stick runs the program it had before this one."""
    _require_own_user(request)
    return await _stick_job(request, stickware.back)


async def stick_allow(request: web.Request) -> web.StreamResponse:
    """POST /puck/local/sticks/allow?stick=NAME&devices=2457:1002,...: the USB devices the stick serves from now on."""
    _require_own_user(request)
    return await _stick_job(request, stickware.allow_with(request.query.get("devices", "").split(",")))


async def stick_ethernet(request: web.Request) -> web.StreamResponse:
    """POST /puck/local/sticks/ethernet?stick=NAME&to=on|off|192.168.0.1/24: whether the stick's Ethernet socket is used."""
    _require_own_user(request)
    return await _stick_job(request, stickware.ethernet_to(request.query.get("to", "")))


async def machine_try(request: web.Request) -> web.Response:
    """POST /puck/local/try?id=nanodrop: how that machine is now, as Puck would say it. Here, because only this process
    has the sticks."""
    _require_own_user(request)
    m = next((k for k in machines.read() if k.id == request.query.get("id")), None)
    if m is None:
        raise web.HTTPNotFound(text="no machine by that id is enrolled\n")
    reading = await machines.status(m)
    return web.json_response({"lines": reading.lines, "ok": reading.ok})


async def machine_knock(request: web.Request) -> web.Response:
    """POST /puck/local/knock?address=stick:bench&port=7000&port=...: which of these ports of a machine answer, and what
    each says before it is asked anything (machines/wire.py). With &ask=...&ask=..., one port, and what it says to each of
    these lines; with &tls=1, encrypted. Here, because only this process has the sticks."""
    _require_own_user(request)
    try:
        ports, ask = [int(p) for p in request.query.getall("port", [])], request.query.getall("ask", [])
        if not 0 < len(ports) <= 32:
            raise ValueError("which ports? One to 32 of them")
        if ask and (len(ports) > 1 or len(ask) > 8 or any(not 0 < len(line) <= 200 for line in ask)):
            raise ValueError("to be asked something: one port, and up to 8 lines")
        if ask:                            # (nobody but whoever types it knows what a line does there)
            _may_speak_to_machines()
        found = await asyncio.to_thread(wire.knock, request.query.get("address", ""), ports, ask=ask,
                                        tls=request.query.get("tls") == "1")
    except ValueError as e:
        raise web.HTTPBadRequest(text=f"{e}\n") from None
    except wire.WireError as e:
        raise web.HTTPConflict(text=f"{e}\n") from None
    return web.json_response({"ports": [{"port": k.port, "answers": k.answers, "words": k.words, "said": k.said, "how": k.how}
                                        for k in found]})


def _may_speak_to_machines() -> None:
    """For what somebody has them told by hand. WireError: not now."""
    if machines.frozen() or machines.standing_down():
        raise wire.WireError(f"{'Your machines are frozen' if machines.frozen() else 'Puck is standing down'}: "
                             "it says nothing to any of them")


async def machine_wire(request: web.Request) -> web.StreamResponse:
    """GET /puck/local/wire?address=stick:bench&port=7000, a WebSocket: a connection to that machine, passed on byte for
    byte, for a program of your own that gets to know it (tools/puck machines tunnel). What is said in text is Puck's own:
    where it leads, and why it ended. Nothing goes through once the machines are frozen, and it ends then."""
    _require_own_user(request)
    ws = web.WebSocketResponse(max_msg_size=1 << 20, heartbeat=20)
    await ws.prepare(request)
    line, why = None, "it was closed"

    async def theirs() -> None:
        while True:
            try:
                some = await asyncio.to_thread(line.recv, 16_384, WIRE_LOOK_S)
            except wire.Timeout:
                _may_speak_to_machines()
                continue
            if not some:
                raise wire.Gone("the machine hung up")
            await ws.send_bytes(some)

    async def ours() -> None:
        async for msg in ws:
            if msg.type is WSMsgType.BINARY:
                _may_speak_to_machines()
                await asyncio.to_thread(line.send, msg.data)
    try:
        at = wire.address(request.query.get("address", ""), int(request.query.get("port") or 0))
        _may_speak_to_machines()
        line = await asyncio.to_thread(wire.connect, str(at))
        await ws.send_str(f"through to {line.peer}, port {at.port}")
        both = [asyncio.create_task(theirs()), asyncio.create_task(ours())]
        try:
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in both:
                task.cancel()
            ended = await asyncio.gather(*both, return_exceptions=True)
        for one in ended:
            if isinstance(one, Exception):
                raise one
    except (ValueError, wire.WireError, ConnectionError) as e:
        why = str(e)
    finally:
        if line is not None:
            await asyncio.to_thread(line.close)
    if not ws.closed:
        with contextlib.suppress(ConnectionError):
            await ws.send_str(why)
        await ws.close()
    return ws


async def freeze_from_device(request: web.Request) -> web.Response:
    """POST /puck/freeze: the red button on the watch (red_button.py), at home and from away, without a conversation.

    A stop is taken from anybody at home, as it is by voice; off it, and to let anything go on, from a paired device
    alone: by its key, which from away it shows (https), and at home proves it has (X-Puck-Proof: HMAC-SHA256 with it of
    "red:" + Device-Id + newline + the body). The answer is signed for the number asked with (X-Puck-Nonce), so that
    nobody else on the Wi-Fi can say "Frozen" in Puck's place."""
    ctx: Context = request.app["ctx"]
    _not_a_web_page(request)
    if (request.content_length or 0) > red_button.LONGEST_BODY:
        raise web.HTTPRequestEntityTooLarge(red_button.LONGEST_BODY, request.content_length)
    raw = await request.read()
    asked = await _body(request)
    device = _device_id(request)
    away: Away | None = getattr(ctx, "away", None)
    if request.app.get("away"):
        if (refused := _away_refusal(request, away, device)) is not None:
            return refused
        own = True
    else:
        paired = _paired_as(ctx, device)
        own = paired == device and away.red_ok(device, raw, request.headers.get("X-Puck-Proof", ""))
        if not own and not _home_or_here(request):
            _warn_rarely("freeze", "refused the red button from %s as %s, off home: no proof of its key", request.remote, device)
            return web.json_response({"error": "not a home network"}, status=403)
    if own:
        privlog.STRANGER.set(None)
    try:
        told, status = await red_button.carried_out(asked, "the watch" if own else "somebody at home", device, own), 200
    except red_button.Refused as e:
        told, status = {"error": e.words, **freeze.FREEZER.told()}, e.status
    body, headers = json.dumps(told).encode(), {}
    nonce = request.headers.get("X-Puck-Nonce", "")
    if away is not None and away_mod.NONCE.fullmatch(nonce) and (sig := away.sign_lan(device, body, f"red:{nonce}")):
        headers["X-Puck-Sig"] = sig
    return web.Response(body=body, status=status, content_type="application/json", headers=headers)


async def _stick_job(request: web.Request, job) -> web.StreamResponse:
    """Done in a task of its own, which goes on when whoever asked is cut off. The answer is a line of JSON for each
    step, as it happens: {"say": "..."}, and "ok" in the last."""
    lines: asyncio.Queue[dict] = asyncio.Queue()
    task = asyncio.create_task(stickware.run(request.query.get("stick", ""), job, lines.put_nowait))
    _STICK_JOBS.add(task)
    task.add_done_callback(_STICK_JOBS.discard)
    resp = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await resp.prepare(request)
    while True:
        line = await lines.get()
        try:
            await resp.write(json.dumps(line).encode() + b"\n")
        except ConnectionError:       # (whoever asked is gone)
            return resp
        if "ok" in line:
            return resp


_STICK_JOBS: set[asyncio.Task] = set()


async def mark_flashed(request: web.Request) -> web.Response:
    """Local only: flash-puck.sh put these assets on this puck over USB (it can't report which
    assets it has), so they aren't sent again over Wi-Fi.
    POST /puck/debug/flashed?device=<mac>&assets=<sha256>"""
    _require_local_debug(request)
    ctx: Context = request.app["ctx"]
    device = request.query.get("device", "").strip().lower()
    sha = request.query.get("assets", "").strip().lower()
    if not _MAC.fullmatch(device) or not _SHA256.fullmatch(sha):
        raise web.HTTPBadRequest(text="POST /puck/debug/flashed?device=<mac>&assets=<sha256>\n")
    info = ctx.devices.get(device)
    if info is None:
        if len(ctx.devices) >= MAX_DEVICES:
            raise web.HTTPConflict(text="too many device records\n")
        info = ctx.devices[device] = {"board": BOARD}
    info["assets_sha256"] = sha
    info.pop("assets_offer", None)
    ctx.save_devices()
    release = current_release()
    if release is None:
        note = ""
    elif release["assets"]["sha256"] == sha:
        note = " (the published assets)"
    else:
        note = " (not the published ones: the server sends those once it runs the published app)"
    return web.Response(text=f"{device} has assets {sha[:12]}{note}\n")


async def reset_offer(request: web.Request) -> web.Response:
    """Local only: forget the given-up updates for one puck (?device=<id>) or all, so the
    published build and assets are offered again with fresh tries."""
    _require_local_debug(request)
    ctx: Context = request.app["ctx"]
    device = request.query.get("device", "").strip().lower()
    pucks = [d for d, info in ctx.devices.items() if info.get("board") == BOARD]
    if device:
        if device not in pucks:
            raise web.HTTPNotFound(text=f"no puck {device!r} (known: {pucks or 'none'})\n")
        pucks = [device]
    for d in pucks:
        ctx.devices[d].pop("offer", None)
        ctx.devices[d].pop("assets_offer", None)
    ctx.save_devices()
    return web.Response(text=f"update tries reset for {pucks or 'no known puck'}\n")


async def request_update(request: web.Request) -> web.Response:
    """Local only: reboot the puck the next time it connects, so it picks up the new build."""
    _require_local_debug(request)
    ctx: Context = request.app["ctx"]
    release = current_release()
    if release is None:
        return web.Response(text="no complete puck-os release published\n", status=404)
    elf = release["app"]["elf_sha256"]
    behind = [d for d, info in ctx.devices.items() if info.get("board") == BOARD and info.get("elf_sha256") != elf]
    if not behind:
        return web.Response(text=f"build {elf[:12]}: every known puck runs it already\n")
    stuck = [d for d in behind if not update_allowed(ctx.devices[d], elf)]
    todo = [d for d in behind if d not in stuck]
    lines = [f"build {elf[:12]}"]
    if todo:
        ctx.reboot_to_update = True
        lines.append(f"will ask {todo} to reboot and update when it next connects")
    if stuck:
        lines.append(f"{stuck} gave up on this build after failed installs; "
                     "POST /puck/debug/reset-offer?device=<id> to let it try again")
    return web.Response(text="; ".join(lines) + "\n")


async def health(request: web.Request) -> web.Response:
    return web.Response(text="Puck server is running.\n")


async def snapshot_upload(request: web.Request) -> web.Response:
    """The puck POSTs a JPEG of its screen here (its self.screen.snapshot tool, multipart 'file'),
    to a URL carrying a one-time key that the session handed it."""
    ctx: Context = request.app["ctx"]
    given = request.query.get("key", "")
    key = next((k for k in ctx.snapshot_keys if away_mod.same(given, k)), None)
    if key is None:
        raise web.HTTPForbidden()
    ctx.snapshot_keys.discard(key)
    out_dir = DATA_DIR / "snapshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    async for part in await request.multipart():
        if part.name == "file":
            path = out_dir / time.strftime("snap-%Y%m%d-%H%M%S.jpg")
            path.write_bytes(await part.read(decode=False))
            log.info("screen snapshot saved: %s", path)
            for old in sorted(out_dir.glob("snap-*.jpg"))[:-MAX_SNAPSHOTS]:
                old.unlink(missing_ok=True)
            return web.json_response({"ok": True})
    return web.json_response({"ok": False}, status=400)


async def request_snapshot(request: web.Request) -> web.Response:
    """Local only: take a screenshot after each of the next N replies (?count=N, default 1)."""
    _require_local_debug(request)
    ctx: Context = request.app["ctx"]
    try:
        ctx.snapshots_wanted = max(0, min(10, int(request.query.get("count", "1"))))
    except ValueError:
        raise web.HTTPBadRequest(text="count must be a number\n")
    return web.Response(text=f"will snapshot after the next {ctx.snapshots_wanted} replies\n")


# Puck tools that may be queued for its next connection, with their arguments: (bool,),
# (int, low, high) or (str, allowed values), as the firmware declares them. Nothing that
# installs, reboots or erases.
DEBUG_TOOLS: dict[str, dict[str, tuple]] = {
    "self.wakeword.tune": {"threshold_pct": (int, 0, 90), "duration_ms": (int, 0, 10000)},
    # When the wake word recognizer runs only around speech (saves battery): to compare the two.
    "self.wakeword.gate": {"mode": (str, ("battery", "always", "never"))},
    "self.audio.set_mic_gain": {"gain_x10": (int, 240, 375)},
    "self.audio.set_processing": {"noise_suppression": (bool,), "auto_gain": (bool,)},
    # Power down the mic chip's unused inputs (MIC2, MIC4): off by default, try with a hearing check.
    "self.audio.rest_unused_inputs": {"on": (bool,)},
    "self.power.status": {},
    "self.timer.list": {},
    "self.get_device_status": {},
    # The way back from a build that boots but doesn't work, with no cable: the puck switches to
    # the firmware in its other slot and restarts. It refuses while a timer is pending.
    "self.firmware.rollback": {},
    # Check in now (picks up the Wi-Fi list); never reboots. The server also asks this on its own.
    "self.network.check_in": {},
}


def _tool_call_problem(name, arguments) -> str | None:
    """Why this debug tool call can't be queued, or None if it can."""
    if not isinstance(name, str) or name not in DEBUG_TOOLS:
        return f"name must be one of {', '.join(sorted(DEBUG_TOOLS))}"
    if not isinstance(arguments, dict):
        return "arguments must be an object"
    schema = DEBUG_TOOLS[name]
    for key, value in arguments.items():
        spec = schema.get(key)
        if spec is None:
            return f"{name} takes {', '.join(sorted(schema)) or 'no arguments'}, not {key!r}"
        if spec[0] is bool:
            if not isinstance(value, bool):
                return f"{key} must be true or false"
        elif spec[0] is str:
            if not isinstance(value, str) or value not in spec[1]:
                return f"{key} must be one of {', '.join(spec[1])}"
        elif isinstance(value, bool) or not isinstance(value, int) or not spec[1] <= value <= spec[2]:
            return f"{key} must be a whole number from {spec[1]} to {spec[2]}"
    return None


async def queue_tool(request: web.Request) -> web.Response:
    """Local only: call one of the puck's tools when it next connects, e.g. to switch noise
    suppression for a comparison. Body: {"name": ..., "arguments": {...}, "reboot": true}."""
    _require_local_debug(request)
    ctx: Context = request.app["ctx"]
    usage = 'body: {"name": "self....", "arguments": {...}, "reboot": true|false}\n'
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text=usage)
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=usage)
    name, arguments, reboot = body.get("name"), body.get("arguments") or {}, body.get("reboot", False)
    problem = _tool_call_problem(name, arguments)
    if problem is None and not isinstance(reboot, bool):
        problem = "reboot must be true or false"
    if problem:
        raise web.HTTPBadRequest(text=f"{problem}\n{usage}")
    ctx.pending_tools.append((name, dict(arguments)))
    ctx.reboot_after_tools = ctx.reboot_after_tools or reboot
    return web.Response(text=f"queued {name} for the next connection ({len(ctx.pending_tools)} queued)\n")


# ---- away from home and Wi-Fi networks (tools/puck-net; this machine only) ----------------------

def _away_sessions(ctx) -> dict[str, set]:
    sessions = getattr(ctx, "away_sessions", None)
    if sessions is None:
        sessions = ctx.away_sessions = {}
    return sessions


async def _end_away_sessions(ctx, device: str) -> None:
    """Its key changed or was revoked: a voice channel opened with the old one ends now, from away or at home
    (where a paired body opens its channel with a token from its key too) -- and a print offer it heard is over."""
    try:
        for ws in list(_away_sessions(ctx).pop(device, set())):
            await ws.close(code=4001, message=b"pairing changed")
    finally:
        # (once they are closing: one of them can't make an offer heard after this -- Session.play)
        drop_print_offer(device)


def _local_away(request: web.Request) -> Away:
    _require_local_debug(request)
    away = getattr(request.app["ctx"], "away", None)
    if away is None:
        raise web.HTTPServiceUnavailable(text="away-from-home support isn't running: see the server log\n")
    return away


async def _body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except (ValueError, LookupError, RecursionError):   # (not JSON, not in its charset, a charset nobody has, too deep)
        raise web.HTTPBadRequest(text="the body must be a JSON object\n")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="the body must be a JSON object\n")
    return body


def _net_status(ctx: Context, away: Away) -> dict:
    pucks = {d: {"net": info.get("net"), "paired": away.key_for(d) is not None}
             for d, info in ctx.devices.items() if info.get("board") == BOARD}
    return {**away.status(), "away_port": ctx.settings.away_port, "pucks": pucks}


def _voice_book(request: web.Request) -> "voices.VoiceBook":
    _require_local_debug(request)
    book = request.app["ctx"].voices
    if book is None:
        raise web.HTTPServiceUnavailable(text="speech isn't loaded yet\n")
    return book


def _voice_from(body: dict, book: "voices.VoiceBook", name: str = "preview") -> "voices.Voice":
    """A voice from a request: by name ({"voice": "tars"}), or a recipe to try or keep."""
    if isinstance(body.get("voice"), str):
        voice = book.find(body["voice"])
        if voice is None:
            raise web.HTTPNotFound(text=f"no voice called {body['voice']!r}: {', '.join(book.names())}\n")
        return voice
    try:
        return voices.from_recipe(body.get("name", name), body, known=book.kokoro_ids)
    except ValueError as e:
        raise web.HTTPBadRequest(text=f"{e}\n")


async def alert_test(request: web.Request) -> web.Response:
    """POST /puck/debug/alert {"text"?}: a test printer alert (machines/alerts.py), said in a conversation open on your
    watch at once, or given to it when it next asks -- the whole way a real one goes, without a print to spoil."""
    _require_local_debug(request)
    from .machines import alerts
    body = await _body(request)
    text = " ".join(str(body.get("text") or "This is a test of the printer alert. Nothing is wrong.").split())[:300]
    alert = alerts.WATCHER.add("test", "test", text)
    await alerts.tell_open(request.app["ctx"])
    return web.json_response({**alert.public(), "given_to": sorted(alert.given | alert.telling)})


async def voices_list(request: web.Request) -> web.Response:
    """POST /puck/debug/voices: the voices, which one is in use, and Kokoro's English ones."""
    return web.json_response(_voice_book(request).listing())


async def voices_try(request: web.Request) -> web.Response:
    """POST /puck/debug/voices/try {"voice": name | "mix": {...}, "speed", "pitch", "inflection", "formant",
    "highpass", "eq", "text"}: a WAV of the text in that voice. Nothing changes on the puck."""
    book = _voice_book(request)
    body = await _body(request)
    voice = _voice_from(body, book)
    text = " ".join(str(body.get("text") or "").split())[:400] or \
        "Everything's fine here. The gel is running and the timer has twelve minutes left."  # (blank: Kokoro raised)
    wav = await request.app["ctx"].preview_voice(voice, text)
    return web.Response(body=wav, content_type="audio/wav")


async def voices_save(request: web.Request) -> web.Response:
    """POST /puck/debug/voices/save {"name", "mix", "speed", "pitch", "inflection", "formant", "highpass", "eq",
    "about"}: keep a custom voice (it isn't used until chosen). What the voice tuner saves is such a body."""
    book = _voice_book(request)
    body = await _body(request)
    voice = _voice_from({k: v for k, v in body.items() if k != "voice"}, book, name=str(body.get("name", "")))
    try:
        book.put(voice)
    except ValueError as e:
        raise web.HTTPBadRequest(text=f"{e}\n")
    if book.current == voice.name:  # changed while in use: speak the new version now
        await request.app["ctx"].set_voice(voice.name)
    return web.json_response(voice.recipe())


async def voices_use(request: web.Request) -> web.Response:
    """POST /puck/debug/voices/use {"name"}: speak as this voice from now on."""
    book = _voice_book(request)
    body = await _body(request)
    voice = book.find(str(body.get("name", "")))
    if voice is None:
        raise web.HTTPNotFound(text=f"no voice called {body.get('name')!r}: {', '.join(book.names())}\n")
    await request.app["ctx"].set_voice(voice.name)
    return web.json_response({"current": voice.name})


async def voices_speed(request: web.Request) -> web.Response:
    """POST /puck/debug/voices/speed {"percent": 50-400}: the voice in use, at this percentage of
    its own pace (100: its normal), as "set your speaking speed to 150 percent" does. Kept."""
    book = _voice_book(request)
    body = await _body(request)
    percent = body.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 10 <= percent <= 400:
        raise web.HTTPBadRequest(text="percent is a number from 10 to 400 (100: the voice's own pace)\n")
    voice, _ = await request.app["ctx"].set_voice_speed(percent=float(percent))
    return web.json_response({"voice": voice.name, "speed": voice.speed, "percent": book.speed_percent(voice.name)})


async def voices_remove(request: web.Request) -> web.Response:
    """POST /puck/debug/voices/remove {"name"}: forget a custom voice (the default if it was in use)."""
    book = _voice_book(request)
    body = await _body(request)
    name = str(body.get("name", "")).lower()
    was_current = book.current == name
    if not book.remove(name):
        raise web.HTTPNotFound(text=f"no custom voice called {name!r}\n")
    if was_current:
        await request.app["ctx"].set_voice(voices.DEFAULT)
    return web.json_response({"removed": name, "current": book.current})


async def personality_settings(request: web.Request) -> web.Response:
    """POST /puck/debug/personality {"humor": 0-100, "honesty": 0-100} (either, or neither to
    read them): the same settings as "set humor to 75 percent"."""
    _require_local_debug(request)
    body = await _body(request)
    persona = request.app["ctx"].personality
    for key in ("humor", "honesty"):
        value = body.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100):
            raise web.HTTPBadRequest(text=f"{key} is a number from 0 to 100\n")
    humor, honesty = persona.set(body.get("humor"), body.get("honesty")) if body else (persona.humor, persona.honesty)
    return web.json_response({"humor": humor, "honesty": honesty})


async def net_status(request: web.Request) -> web.Response:
    """POST /puck/debug/net: pairing, the Wi-Fi list, what each puck holds. Never a password."""
    away = _local_away(request)
    return web.json_response(_net_status(request.app["ctx"], away))


async def net_pair(request: web.Request) -> web.Response:
    """POST /puck/debug/net/pair {"code": "4F2A91", "device": optional}: approve the pending key
    the puck shows that code for."""
    away = _local_away(request)
    body = await _body(request)
    try:
        device = away.approve(str(body.get("code", "")), str(body.get("device", "") or "").strip().lower(),
                              replace=body.get("replace") is True)
    except ValueError as e:
        raise web.HTTPBadRequest(text=f"{e}\n")
    except OSError as e:
        log.error("couldn't pair: %s can't be written (%s)", away.keys_file.name, e)
        raise web.HTTPInternalServerError(text=f"it couldn't be written down ({e}), so nothing has changed. Make room "
                                               "on the disk, then pair it again.\n")
    await _end_away_sessions(request.app["ctx"], device)
    return web.json_response({"paired": device})


async def net_unpair(request: web.Request) -> web.Response:
    """POST /puck/debug/net/unpair {"device": mac}: it can't come in from away until paired again.
    {"pending": true}: everyone who is waiting to pair, forgotten."""
    away = _local_away(request)
    body = await _body(request)
    device = str(body.get("device", "")).strip().lower()
    if body.get("pending") is True:
        return web.json_response({"forgotten": away.forget_pending()})
    waiting, trouble = device in away.pending or device in away.contested, None
    try:
        if not away.unpair(device) and not waiting:  # (it also clears requests waiting to pair)
            raise web.HTTPNotFound(text=f"{device!r} isn't paired or waiting to pair\n")
    except OSError as e:
        trouble = e
    await _end_away_sessions(request.app["ctx"], device)
    if trouble is not None:
        log.error("%s is unpaired until a restart only: %s can't be written (%s)", device, away.keys_file.name, trouble)
        raise web.HTTPInternalServerError(
            text=f"{device} is shut out now, but only until Puck restarts: its key couldn't be taken out of "
                 f"{away.keys_file.name} ({trouble}). Make room on the disk, then unpair it again.\n")
    return web.json_response({"unpaired": device})


async def net_wifi(request: web.Request) -> web.Response:
    """POST /puck/debug/net/wifi: {"op": "add", "ssid", "password" (or null to keep the puck's own),
    "home": true/false/null} | {"op": "home", "ssid", "home": bool} | {"op": "remove", "ssid"}.
    The puck gets the change, sealed with its key, at its next config check."""
    away = _local_away(request)
    body = await _body(request)
    op, ssid, password, home = body.get("op"), body.get("ssid"), body.get("password"), body.get("home")
    if home is not None and not isinstance(home, bool):
        raise web.HTTPBadRequest(text="home must be true, false or null\n")
    try:
        if op == "add":
            away.set_network(ssid, password, home)
        elif op == "home" and isinstance(home, bool):
            away.set_network(ssid, None, home)
        elif op == "remove":
            away.remove_network(ssid)
        else:
            raise ValueError('op must be "add", "home" (with home: true/false) or "remove"')
    except ValueError as e:
        raise web.HTTPBadRequest(text=f"{e}\n")
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"couldn't save the Wi-Fi list: {e}\n")
    return web.json_response(_net_status(request.app["ctx"], away))


def _live_sessions(ctx) -> dict[str, Session]:
    live = getattr(ctx, "live_sessions", None)
    if live is None:
        live = ctx.live_sessions = {}
    return live


def _spawn(ctx, coro) -> None:
    tasks = getattr(ctx, "loose_tasks", None)
    if tasks is None:
        tasks = ctx.loose_tasks = set()
    task = asyncio.ensure_future(coro)   # held: a task nobody holds can be collected mid-way
    tasks.add(task)
    task.add_done_callback(tasks.discard)


def _open_channels(ctx) -> set:
    channels = getattr(ctx, "voice_channels", None)
    if channels is None:
        channels = ctx.voice_channels = set()
    return channels


def _channel_info(ctx) -> dict:
    """Each open voice channel: (the address it came from, its Device-Id, whether a token from its own key opened it,
    and whether that was one only a proof of the key gets)."""
    info = getattr(ctx, "channel_info", None)
    if info is None:
        info = ctx.channel_info = {}
    return info


def _guests(ctx) -> dict:
    """The open voice channels let in only for being at home, no key proved: each with the request it came by."""
    guests = getattr(ctx, "guests", None)
    if guests is None:
        guests = ctx.guests = {}
    return guests


def _no_room(ctx, device: str, address: str, own_key: bool, proved: bool = False) -> str:
    """Why another voice channel can't open now, or "". The one this device has open already is about to end
    (a body that connects again ends its older connection), so it doesn't count. Channels a body's own key
    opened are counted per body, apart from the shared token's: strangers filling those can't keep it out. Nor can
    they with channels that only say its Device-Id: those don't count against one that proved its key."""
    going = getattr(_live_sessions(ctx).get(device), "ws", None)
    others = [what for ws, what in _channel_info(ctx).items() if ws is not going]
    if len(others) >= MAX_VOICE_CHANNELS:
        return f"{len(others)} open"
    if own_key:
        mine = sum(1 for _, d, own, sure in others if own and d == device and (sure or not proved))
        return f"{mine} open for {device}" if mine >= MAX_CHANNELS_PER_DEVICE else ""
    shared = [a for a, _, own, _ in others if not own]
    if len(shared) >= MAX_SHARED_CHANNELS:
        return f"{len(shared)} open on the shared token"
    if (n := shared.count(address)) >= MAX_CHANNELS_PER_ADDRESS:
        return f"{n} open from there"
    return ""


def _own_is_open(ctx, device: str) -> bool:
    """Whether the body itself has a channel open under this Device-Id: one that proved its key."""
    return getattr(_live_sessions(ctx).get(device), "own_key", False)


TRIED = re.compile(r"([0-9a-f]{8})\.([0-9]{1,9})")   # X-Puck-Try: this run of the app, and the number of the channel it asks for


def _tried(request: web.Request) -> tuple[str, int] | None:
    it = TRIED.fullmatch(request.headers.get("X-Puck-Try", ""))
    return (it[1], int(it[2])) if it else None


def _given_up(ctx, device: str, tried: tuple[str, int] | None) -> bool:
    """Whether the watch had given this channel up already, for the one it has open. From app 1.13.0 on a tap opens its
    channel over the way that was got ready for it, and if that doesn't answer soon, another one over a way of its own
    (PuckClient.reach). What was sent for the first can still come in after the second: it ended the conversation that had
    begun by then, as if the watch were back once more (an audit, 2026-12-27). So the app numbers what it asks for, and one
    that comes in behind a later one is none."""
    talks = _live_sessions(ctx).get(device)
    later = getattr(talks, "tried", None) if getattr(talks, "own_key", False) else None   # (a stranger's number says nothing)
    return tried is not None and later is not None and tried[0] == later[0] and tried[1] < later[1]


def _is_hello(text: str) -> bool:
    """Whether a message is a hello (looked at here only until one has come, and only one the size of a hello)."""
    if len(text) > 64 * 1024:
        return False
    try:
        msg = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return isinstance(msg, dict) and msg.get("type") == "hello"


async def _hello_or_close(ws: web.WebSocketResponse, said_hello: asyncio.Event, address: str, device: str) -> None:
    """A body says hello the moment its channel opens. Without one, nothing would ever end the session (its idle
    watchdog starts at the hello), and a heartbeat answered keeps it open: a stranger's could pile up."""
    try:
        await asyncio.wait_for(said_hello.wait(), HELLO_WITHIN_S)
    except asyncio.TimeoutError:
        _warn_rarely("no-hello", "closed a voice connection from %s (%s): no hello", address, device)
        await ws.close(code=4002, message=b"no hello")


async def voice_channel(request: web.Request) -> web.WebSocketResponse:
    ctx: Context = request.app["ctx"]
    _not_a_web_page(request)
    links, bearer = None, _bearer(request)
    if request.app.get("away"):
        # From away: the token only a paired puck's authenticated config check was given.
        away: Away | None = getattr(ctx, "away", None)
        device = request.headers.get("Device-Id", "")
        if away is None or not away_mod.MAC.fullmatch(device) or not away.voice_token_ok(device, bearer):
            _warn_rarely("voice-away", "rejected voice connections from away (%s): not a paired puck's token",
                         _forwarded_for(request))
            raise web.HTTPUnauthorized()
        links = away.links(device, request.headers.get("Host", ""))
        if links is None:  # as the config check says: without its public name it can't be ended by unpairing
            raise web.HTTPServiceUnavailable(text="this server doesn't know its public name yet\n")
        own_key, address = True, _forwarded_for(request)
        proved = True   # (from away, its config check showed the key itself, over https: _away_refusal)
    else:
        device = _device_id(request)
        address = request.remote or ""
        if (paired := _paired_as(ctx, device)) is not None:
            # A paired body: only the token from its own key (its signed config check hands it over) opens
            # its channel at home. The one every LAN client is handed opened it, and so ended its
            # connection from away, and wrote readings under its name (audit, 2026-12-19).
            own_key = True
            # (proved: its config check proved it holds its key. Without that -- an older watch app, or anyone at
            # home who says its Device-Id -- it talks, but decides nothing only its key may: session.own_key)
            proved = ctx.away.check_token_ok(device, bearer, address) or ctx.away.lan_token_ok(device, bearer)
            if paired != device or not (proved or ctx.away.lan_token_ok(device, bearer, proved=False)):
                _warn_rarely("voice-lan", "rejected voice connections from %s: wrong token", request.remote)
                raise web.HTTPUnauthorized()
            if not proved:
                # Good at home only, as the config check that hands it out is (_unproven). It stays the same for as long
                # as the pairing lasts, so a visitor who was given it at home once could open Puck in any cafe, and be
                # read the notebook (an audit, 2026-12-22).
                if not _home_or_here(request):
                    _warn_rarely("voice-not-home", "rejected voice connections from %s: no proof of its key, off home",
                                 request.remote)
                    raise web.HTTPForbidden(text="not a home network: a paired device proves it is itself here\n")
                # And never in the place of the body itself: anyone at home can say the watch's Device-Id, and doing so
                # would end the lab entry being dictated into it, as often as it came back (an audit, 2026-12-22).
                if _own_is_open(ctx, device):
                    _warn_rarely("voice-taken", "refused a voice connection from %s as %s, without a proof of its key: "
                                 "it has one open that proved it", request.remote, device)
                    raise web.HTTPConflict(text="that device is talking to Puck already\n")
        elif away_mod.same(request.headers.get("Authorization", ""), f"Bearer {ctx.settings.token}"):
            if not _home_or_here(request):   # (off home the shared token isn't handed out, nor taken: homenet.py)
                _warn_rarely("voice-not-home", "rejected voice connections from %s: the shared token, off home",
                             request.remote)
                raise web.HTTPForbidden(text="not a home network: only paired devices connect here\n")
            own_key = proved = False
        else:
            _warn_rarely("voice-lan", "rejected voice connections from %s: wrong token", request.remote)
            raise web.HTTPUnauthorized()
    if proved:
        privlog.STRANGER.set(None)
    if not await _voice_comes(ctx):
        why = getattr(ctx, "voice_error", None)
        log.log(logging.WARNING if why else logging.INFO, "refused a voice connection from %s: speech models not loaded (%s)",
                request.remote, why or "still loading")
        raise web.HTTPServiceUnavailable(text="voice not ready\n")
    if full := _no_room(ctx, device, address, own_key, proved):
        _warn_rarely("voice-full", "refused a voice connection from %s (%s): %s", address, device, full)
        raise web.HTTPServiceUnavailable(text="too many voice connections open\n")
    # Heartbeat: a puck that lost power or Wi-Fi is noticed in ~30 s instead of when TCP gives
    # up (~15 min), so its session (and anything it was doing on the box) ends.
    ws = web.WebSocketResponse(max_msg_size=1 << 20, heartbeat=20)
    await ws.prepare(request)
    if own_key and not proved and _own_is_open(ctx, device):   # (it came in while this one was being opened)
        await ws.close(code=4003, message=b"that device is talking to Puck already")
        return ws
    if getattr(ctx, "going_down", False):   # (on its way in as the doors closed: on_shutdown knows nothing of it)
        await ws.close(code=1001, message=b"restarting")
        return ws
    tried = _tried(request) if own_key and proved else None
    if _given_up(ctx, device, tried):
        log.info("%s had given this connection up for the one it has: closed", device)
        await ws.close(code=4004, message=b"given up")
        return ws
    _open_channels(ctx).add(ws)
    _channel_info(ctx)[ws] = (address, device, own_key, proved)
    if not proved:
        _guests(ctx)[ws] = request
    live = _live_sessions(ctx)
    if (before := live.get(device)) is not None:
        # The same device again: its other connection is dead, whether TCP knows it yet or not. Left alone
        # for the half minute that takes, it went on listening, and answering, in the same conversation.
        log.info("%s is back: ending its older connection", device)
        _spawn(ctx, before.close())
        _spawn(ctx, before.ws.close())
    try:
        talking.touch()   # (now: a night job asking the box stops before the first word is said)
        live[device] = session = Session(ws, ctx, device, host=server_host(request, ctx.settings), links=links,
                                         via=_forwarded_for(request) if links is not None else "",
                                         own_key=own_key and proved)
        session.tried = tried
        if device.startswith("sim:") and (reason := request.headers.get("Puck-Reason")) in ("0", "1"):
            session.reasons = reason == "1"   # (devsim.py: both ways timed, whatever the watch is set to)
    except BaseException:   # (or the room it was counted in would stay taken)
        _open_channels(ctx).discard(ws)
        _channel_info(ctx).pop(ws, None)
        _guests(ctx).pop(ws, None)
        raise
    if own_key:  # opened with its own key's token: closed if it is unpaired or paired with a new key
        _away_sessions(ctx).setdefault(device, set()).add(ws)
    log.info("puck %s connected%s (protocol v%.20s)", device, " from away" if links else "",
             request.headers.get("Protocol-Version"))
    said_hello = asyncio.Event()
    _spawn(ctx, _hello_or_close(ws, said_hello, address, device))
    try:
        async for msg in ws:
            try:
                if msg.type == WSMsgType.TEXT:
                    if not said_hello.is_set() and _is_hello(msg.data):
                        said_hello.set()
                        if proved and links is None:   # (at home its token is for this one conversation)
                            ctx.away.spend(device, bearer)
                    await session.handle_text(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await session.handle_audio(msg.data)
                elif msg.type == WSMsgType.ERROR:
                    log.warning("voice channel error: %s", ws.exception())
                    break
            except asyncio.CancelledError:
                raise
            except ConnectionResetError:   # (it went while Puck was still answering: that is no error of Puck's)
                break
            except Exception:  # one bad message must not end the conversation
                log.exception("error handling a message from %s", device)
    finally:
        said_hello.set()   # (over either way: nothing left to wait for)
        _open_channels(ctx).discard(ws)
        _channel_info(ctx).pop(ws, None)
        _guests(ctx).pop(ws, None)
        if live.get(device) is session:
            del live[device]
        await session.close()
        if own_key:
            _away_sessions(ctx).get(device, set()).discard(ws)
        log.info("puck %s disconnected", device)
    return ws


async def _load_voice_until_ready(ctx: Context) -> None:
    """The speech models, loaded behind the open door, and tried again if they can't be. They take a quarter of a minute on
    the box, and until 1.39.0 Puck took no call before that: a Freeze pressed as it restarted waited for its voice."""
    loop = asyncio.get_running_loop()
    await asyncio.sleep(CALLS_FIRST_S)
    await freeze.FREEZER.settled(FREEZE_FIRST_S)

    async def loaded() -> bool:
        """load_voice's answer, from a thread that nobody waits for when Puck ends (_without_the_voice)."""
        answer = loop.create_future()

        def work() -> None:
            it_is = False
            try:
                it_is = ctx.load_voice()
            finally:
                with contextlib.suppress(RuntimeError):   # (Puck has ended meanwhile)
                    loop.call_soon_threadsafe(lambda: answer.done() or answer.set_result(it_is))
        threading.Thread(target=work, name=VOICE_LOADER, daemon=True).start()
        return await answer
    while not await loaded():
        log.error("voice is unavailable (%s): everything else works, and the speech models are tried again every %d s",
                  ctx.voice_error, VOICE_RETRY_S)
        await asyncio.sleep(VOICE_RETRY_S)
    log.info("speech models loaded: voice connections are accepted")
    fixes.START_S = time.monotonic() - _BEGAN   # (and so the next one will take, which Puck says before it restarts)
    await ctx.pin_lines()


def _without_the_voice() -> None:
    """Puck ends, and its voice is still being loaded: nobody waits for that. A thread of asyncio's is waited for, a quarter of
    a minute here; and a model that loads while Python ends brings it down (meaning.finish). All that had to be done is done
    by now, and what was being written in other threads is written."""
    if any(t.name == VOICE_LOADER for t in threading.enumerate()):
        meaning.finish()
        logging.shutdown()
        os._exit(0)


async def _voice_comes(ctx: Context) -> bool:
    """Is the voice there, or here in a moment? Whoever comes to talk as Puck starts waits that long for it."""
    until = time.monotonic() + VOICE_WAIT_S
    while not getattr(ctx, "voice_ready", True):
        if getattr(ctx, "voice_error", None) or getattr(ctx, "going_down", False) or time.monotonic() >= until:
            return False
        await asyncio.sleep(0.05)
    return True


async def _say_when_talking(ctx) -> None:
    """While a conversation is open, data/talking says so, for the night's jobs, which stop asking the box then
    (talking.py): every TOUCH_S, and cleared once none is. A typed question (ask.py) touches it itself."""
    talking.clear()
    was = False
    while True:
        await asyncio.sleep(talking.TOUCH_S)
        now = bool(_live_sessions(ctx))
        if now:
            await asyncio.to_thread(talking.touch)
        elif was:
            await asyncio.to_thread(talking.clear)
        was = now


async def _keep_read(ctx) -> None:
    """While nobody is talking, the box keeps the beginning of the next conversation read (TiinyBrain.keep_read). And a
    loan of Puck's brain that nobody uses any more ends (swap.tend)."""
    keep = getattr(getattr(ctx, "brain", None), "keep_read", None)
    while keep is not None:
        await asyncio.sleep(KEEP_READ_EVERY_S)
        try:
            await swap.tend()
            if (loan := swap.now()) is not None and loan.quiet:
                ctx.brain.nothing_read()
                continue
        except Exception:  # noqa: BLE001 -- (it is ended by hand, then)
            log.exception("couldn't see whether my brain is still needed elsewhere")
        if _live_sessions(ctx) or talking.now(talking.PATH):   # (a conversation: a model beside Puck's own is none)
            continue
        try:
            keep(ctx.likely_next())
        except Exception:  # noqa: BLE001 -- (it only saves time)
            log.exception("couldn't see to the box's reading")


async def _printer_alerts_later(ctx, taken_up: asyncio.Event | None = None) -> None:
    """The printer alerts' watch, a little after the start (a server up for a test's few seconds never looks)."""
    from .machines import alerts
    try:
        await alerts.take_up()
    finally:
        if taken_up is not None:
            taken_up.set()
    await asyncio.sleep(30)
    await alerts.watch_forever(ctx)


forget_mod.AFTER_DELETING.append(reminders.CHANGED.set)   # (a factory reset takes the list along, and what was due on it)


async def _reminders_later(ctx, taken_up: asyncio.Event) -> None:
    """The reminders (reminders.tend), once it is known which of them a watch has had already."""
    await taken_up.wait()
    await asyncio.gather(reminders.tend(ctx), projects.tend(ctx))   # (and what has ended of their builds)


async def _confirm_fix_later() -> None:
    await asyncio.sleep(fixes.CONFIRM_AFTER_S)
    try:
        await asyncio.to_thread(fixes.confirm_started)
    except Exception:  # noqa: BLE001 -- the guard decides at the next start, as if Puck hadn't come up
        log.exception("couldn't confirm the fix being shipped")
    try:
        await _fixes_again()
    except Exception:  # noqa: BLE001 -- they wait for the night then
        log.exception("couldn't have the fixes checked again")


async def _fixes_again() -> None:
    """Fixes that Puck's code has changed under -- this is the first start with another version -- go through its tests
    again and are offered once they pass (fixes/_night.again). In a process of its own, which waits until nobody is talking,
    and ends with Puck."""
    if not await asyncio.to_thread(fixes.to_check_again):
        return
    child = await asyncio.create_subprocess_exec(sys.executable, "-m", "puck_server.fixes._night", "--again")
    try:
        await child.wait()
    finally:
        if child.returncode is None:
            child.terminate()


async def _papers_again_later(folder: Path) -> None:
    """The papers here that aren't read yet, or not well (papers.read_again), once Puck is well up."""
    papers.can_read()   # (what is missing is said at once)
    await asyncio.sleep(90)
    try:
        await papers.read_again(folder)
    except Exception:  # noqa: BLE001 -- the old copies do, without the numbers that may be wrong
        log.exception("couldn't read the papers here again")


def build_app(ctx: Context, warm_up: bool = True) -> web.Application:
    app = web.Application(middlewares=[_strangers])
    app["ctx"] = ctx
    app.router.add_post("/xiaozhi/ota/", ota)
    app.router.add_get("/xiaozhi/ota/", health)
    app.router.add_get("/xiaozhi/v1/", voice_channel)
    app.router.add_post("/puck/snapshot", snapshot_upload)
    app.router.add_get("/puck/firmware.bin", firmware_download)
    app.router.add_get("/puck/assets.bin", assets_download)
    app.router.add_get("/puck/watch/{sha256:[0-9a-f]{64}}.apk", watch_app_download)
    app.router.add_post("/puck/debug/update", request_update)
    app.router.add_post("/puck/debug/flashed", mark_flashed)
    app.router.add_post("/puck/local/forget", forget_local)
    app.router.add_post("/puck/local/sticks", sticks_local)
    app.router.add_post("/puck/local/sticks/program", stick_program)
    app.router.add_post("/puck/local/sticks/back", stick_back)
    app.router.add_post("/puck/local/sticks/allow", stick_allow)
    app.router.add_post("/puck/local/sticks/ethernet", stick_ethernet)
    app.router.add_post("/puck/local/try", machine_try)
    app.router.add_post("/puck/local/knock", machine_knock)
    app.router.add_get("/puck/local/wire", machine_wire)
    app.router.add_post("/puck/freeze", freeze_from_device)
    app.router.add_post("/puck/ask", ask_by_text)
    app.router.add_post("/puck/debug/reset-offer", reset_offer)
    app.router.add_post("/puck/debug/snapshot", request_snapshot)
    app.router.add_post("/puck/debug/tool", queue_tool)
    app.router.add_post("/puck/debug/net", net_status)
    app.router.add_post("/puck/debug/net/pair", net_pair)
    app.router.add_post("/puck/debug/net/unpair", net_unpair)
    app.router.add_post("/puck/debug/net/wifi", net_wifi)
    app.router.add_post("/puck/debug/personality", personality_settings)
    app.router.add_post("/puck/debug/voices", voices_list)
    app.router.add_post("/puck/debug/alert", alert_test)
    app.router.add_post("/puck/debug/voices/try", voices_try)
    app.router.add_post("/puck/debug/voices/save", voices_save)
    app.router.add_post("/puck/debug/voices/use", voices_use)
    app.router.add_post("/puck/debug/voices/speed", voices_speed)
    app.router.add_post("/puck/debug/voices/remove", voices_remove)
    # Puck sticks, beside machines that only speak USB (machines/sticks.py): home only, never on the away listener.
    app.router.add_get(stick_hub.PATH, stick_hub.HUB.handle)
    # The dashboard (dash/): one API for agents and the page built on it, with its own token. On a listener of its own
    # (start_dash_listener), which `tailscale serve` puts on https://<box>.<tailnet>.ts.net:8444 for the tailnet only;
    # on this one as well only with PUCK_DASH_LAN=on: plain HTTP, so its token could be read off the home Wi-Fi.
    # build_away_app never has it.
    if getattr(getattr(ctx, "settings", None), "dash_lan", True):
        dash.add_routes(app)

    async def forget_ended_conversations() -> None:
        while True:
            await asyncio.sleep(FORGET_CHECK_S)
            ctx.forget_expired()

    async def on_startup(_app: web.Application) -> None:
        # What was frozen before this start still is, and a machine that wasn't reached yet is told on (freeze.py)
        freeze.FREEZER.ctx = ctx
        try:
            freeze.FREEZER.take_up()
        except Exception:  # noqa: BLE001 -- never a reason not to start
            log.exception("couldn't take up what was frozen")
        app["stop_words"] = asyncio.create_task(asyncio.to_thread(stop_words.warm))
        write_unsaved()   # the notes that couldn't be written when they were made
        dictation.recover(keep_note)   # a lab entry the server went down in the middle of
        ctx.note_untold = bool(write_unsaved())
        # The conversation that goes on next, as its prompts will begin (the place and the body included): its
        # first answer then finds the box has read it. An empty one, as before, began like no real prompt at all.
        ctx.warm_brain(ctx.likely_next() if hasattr(ctx, "likely_next") else None)
        # The box's embedding model, so the first "search my notes" isn't the one that pays for
        # loading it (cold that took longer than Puck waits; warm it is about six seconds).
        if (mine := getattr(getattr(ctx, "brain", None), "own", None)) is not None:
            app["vault_warm"] = asyncio.create_task(mine.warm())
            app["meaning"] = asyncio.create_task(asyncio.to_thread(memory.take_in_later))
            app["papers_again"] = asyncio.create_task(_papers_again_later(mine.papers_folder()))
        # The ways of asking that meant.py matches against, taken in behind the scenes: without this
        # the first guess of the day waits for a hundred of them.
        app["meant"] = asyncio.create_task(asyncio.to_thread(meant.prepare))
        # Skills (skills/): Puck's own now, and yours -- approved ones only -- from a thread that keeps looking.
        try:
            skills.start()
        except Exception:  # noqa: BLE001 -- never a reason not to start
            log.exception("couldn't start the skills")
        # The meaning model itself. What it knows is read from disk without it, so it used to load only when a
        # new sentence came: the first command guess or notes search after a start waited for it (1.8 s, box).
        app["meaning_model"] = asyncio.create_task(asyncio.to_thread(meaning.load))
        app["forgetting"] = asyncio.create_task(forget_ended_conversations())
        app["keep_read"] = asyncio.create_task(_keep_read(ctx))
        # Your machines that need a look now and then to stay well (machines.tend: an OT-2 left alone ten days).
        app["tending"] = asyncio.create_task(machines.tend_forever())
        # A print that stops for you, or ends, said on your watch at once (machines/alerts.py)
        taken_up = asyncio.Event()
        app["printer_alerts"] = asyncio.create_task(_printer_alerts_later(ctx, taken_up))
        app["reminders"] = asyncio.create_task(_reminders_later(ctx, taken_up))   # ...and a reminder whose time has come
        # Lab entries, looked over once they are saved: amounts that don't fit, what comes later, a short version
        ctx.entry_checks = entries.Checker(ctx)
        forget_mod.AFTER_DELETING.append(ctx.entry_checks.let_go)
        if hasattr(ctx, "let_go_of_voiced"):
            forget_mod.AFTER_DELETING.append(ctx.let_go_of_voiced)
        app["entry_checks"] = asyncio.create_task(ctx.entry_checks.run())
        # A fix to Puck's own code that it was restarted to take in: up this long, and it stays (fixes/guard.py undoes
        # one Puck can't start with).
        app["fix_confirmed"] = asyncio.create_task(_confirm_fix_later())
        # Whether someone is talking to Puck, for the night's jobs (talking.py): they give the box way.
        app["talking"] = asyncio.create_task(_say_when_talking(ctx))
        # The ordinary words that tell a name heard wrong from a word heard right (machines.ordinary_words): read
        # now, so the first sentence that needs them doesn't wait for them.
        app["machine_words"] = asyncio.create_task(asyncio.to_thread(machines.known_words))
        # Where it is, for watches on the home network to find (mDNS; announce.py, PUCK_ANNOUNCE=off: not), and whether
        # this network is home at all (homenet.py: off home, no announcement and no shared token), every minute.
        settings = getattr(ctx, "settings", None)
        if settings is not None and isinstance(getattr(settings, "public_host", None), str):
            app["announcer"] = announce.Keeper(ctx, settings.port, settings.token,
                                               fixed=settings.public_host if os.environ.get("PUCK_PUBLIC_HOST") else "")
            try:
                await app["announcer"].start()
            except Exception:  # noqa: BLE001 -- never a reason not to start
                log.exception("couldn't look at the network")
        if not getattr(ctx, "voice_ready", True):
            app["voice_loader"] = asyncio.create_task(_load_voice_until_ready(ctx))
        elif getattr(ctx, "pin_lines", None) is not None:
            app["pinning"] = asyncio.create_task(ctx.pin_lines())
        try:  # what the battery was doing before this restart (power.py)
            if (battery := getattr(ctx, "battery", None)) is not None:
                taken = battery.load_tail(DATA_DIR / "logs" / "puck.log", accept=ctx._from_a_puck)
                if taken:
                    log.info("battery: %d recent readings from the puck's log", taken)
        except Exception:
            log.exception("couldn't read the battery readings back from the puck's log")
        try:  # the puck's own log, over UDP (no USB cable needed)
            app["devicelog"] = await devicelog.start(DATA_DIR / "logs" / "puck.log",
                                                     watch=ctx.device_log_line)
        except OSError as e:
            log.warning("puck log not received (UDP port %d): %s", devicelog.PORT, e)
        await start_away_listener(app, ctx)
        await start_dash_listener(app, ctx)

    async def sticks_come_here(_app: web.Application) -> None:
        stick_hub.HUB.here()

    app.on_startup.append(sticks_come_here)
    if warm_up:  # tests build the routes alone
        app.on_startup.append(on_startup)

    async def on_shutdown(_app: web.Application) -> None:
        """Every conversation, on both listeners, ended now and properly (a lab entry being dictated is
        saved): left to aiohttp, they were waited for one listener after the other, longer than systemd
        waits before it kills the server. What is being done on a machine is stopped meanwhile, and left safe.

        Whatever else stays open is ended here too: aiohttp gives each such connection its shutdown_timeout twice, so the
        sticks alone cost six seconds of every restart. And nobody is let in again. The listener at home is closed by now,
        but the one from away went on taking calls: a watch that had just been told "restarting" was back within a second,
        listened, was cut off, and cost another six (2026-12-26, a fix that you had approved)."""
        ctx.going_down = True
        if "voice_loader" in app:   # (told to end in its first seconds, it would begin to load now)
            app["voice_loader"].cancel()
        for name in ("away_runner", "dash_runner"):
            if name in app:
                await _let_nobody_in(app[name])
        dash.exchanges.let_go()
        machines_let_go = asyncio.gather(machine_panel.let_go(), freeze.FREEZER.let_go(), return_exceptions=True)
        channels = list(_open_channels(ctx))
        if channels:
            await asyncio.wait([asyncio.ensure_future(ws.close(code=1001, message=b"restarting")) for ws in channels],
                               timeout=2)
        await machines_let_go
        # Last: what a machine on a stick is told now goes out over that. What it answers isn't heard any more (aiohttp has
        # stopped reading by now), so the stick sees to it by itself that it is left safe (its "lost" and "last").
        await stick_hub.HUB.let_go()

    app.on_shutdown.append(on_shutdown)

    async def on_cleanup(_app: web.Application) -> None:
        if "announcer" in app:
            await app["announcer"].stop()
        if "away_runner" in app:
            await app["away_runner"].cleanup()
        if "dash_runner" in app:
            await app["dash_runner"].cleanup()
        if getattr(ctx, "locator", None) is not None:
            await ctx.locator.close()
        if getattr(ctx, "weather", None) is not None:
            await ctx.weather.close()
        if getattr(ctx, "papers", None) is not None:
            await ctx.papers.close()
        for name in ("forgetting", "keep_read", "pinning", "tending", "printer_alerts", "reminders", "entry_checks", "fix_confirmed", "talking", "papers_again"):
            if name in app:
                app[name].cancel()
        if "printer_alerts" in app:   # (who has had which since the last look: not given again after a restart)
            from .machines import alerts
            await alerts.keep()
        if "vault_warm" in app:
            app["vault_warm"].cancel()
        if (checker := getattr(ctx, "entry_checks", None)) is not None and checker.let_go in forget_mod.AFTER_DELETING:
            forget_mod.AFTER_DELETING.remove(checker.let_go)
        if (voiced := getattr(ctx, "let_go_of_voiced", None)) in forget_mod.AFTER_DELETING:
            forget_mod.AFTER_DELETING.remove(voiced)
        saving = getattr(ctx, "_saving", None)
        if saving is not None and not saving.done():
            await saving  # the last thing said is written down too
        close = getattr(getattr(ctx, "brain", None), "close", None)
        if close:
            await close()
        if hasattr(getattr(ctx, "stt", None), "close"):   # cohere.py: its process on the graphics card
            await asyncio.to_thread(ctx.stt.close)
        if hasattr(getattr(ctx, "tts", None), "close"):
            await asyncio.to_thread(ctx.tts.close)
        if "devicelog" in app:
            transport, protocol = app["devicelog"]
            transport.close()
            protocol.close()

    app.on_cleanup.append(on_cleanup)
    return app


@web.middleware
async def _by_a_way_in(request: web.Request, handler) -> web.StreamResponse:
    """Whoever comes to the away listener through a proxy shows that there is one, if Puck couldn't tell (Away.reached)."""
    if _proxied(request):
        request.app["ctx"].away.came_in = True
    return await handler(request)


def build_away_app(ctx: Context) -> web.Application:
    """What Tailscale Funnel reaches (127.0.0.1:PUCK_AWAY_PORT): the puck's own routes and nothing
    else, each checking that it is a paired puck. No debug endpoint is ever added here: Funnel's
    requests come from localhost, which the debug endpoints trust on the LAN listener."""
    app = web.Application(middlewares=[_by_a_way_in])
    app["ctx"] = ctx
    app["away"] = True
    app.router.add_post("/xiaozhi/ota/", ota)
    app.router.add_get("/xiaozhi/v1/", voice_channel)
    app.router.add_get("/puck/firmware.bin", firmware_download)
    app.router.add_get("/puck/assets.bin", assets_download)
    app.router.add_get("/puck/watch/{sha256:[0-9a-f]{64}}.apk", watch_app_download)
    app.router.add_post("/puck/snapshot", snapshot_upload)  # one-time key, as on the LAN
    app.router.add_post("/puck/ask", ask_by_text)            # a Shortcut's token, as on the LAN (ask.py)
    app.router.add_post("/puck/freeze", freeze_from_device)  # the red button on the watch, with its key (red_button.py)
    return app


async def _let_nobody_in(runner: web.AppRunner) -> None:
    """Puck is about to end: this listener takes no more calls, and answers none over the connections that were kept for more."""
    for site in list(runner.sites):
        await site.stop()
    if runner.server is not None:
        runner.server.pre_shutdown()


async def start_away_listener(app: web.Application, ctx: Context) -> None:
    """Loopback only: nothing but Funnel (or this machine) can reach it. But anyone can reach Funnel."""
    away = getattr(ctx, "away", None)
    port = getattr(ctx.settings, "away_port", 0)
    if away is None or not port:
        return
    away.port = port   # (what it asks Tailscale about: Away.reached)
    away.start()
    runner = web.AppRunner(build_away_app(ctx), **LISTENER)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
    except OSError as e:
        log.warning("the away listener couldn't start on 127.0.0.1:%d (%s): LAN only", port, e)
        await runner.cleanup()
        return
    app["away_runner"] = runner
    ctx.away_listening = True   # (said on the dashboard, which has another app: its listener is its own)
    log.info("away listener on 127.0.0.1:%d, for Tailscale Funnel (sudo tailscale funnel --bg %d)",
             port, port)


def build_dash_app(ctx: Context) -> web.Application:
    """What `tailscale serve` reaches: https://<this machine>.<tailnet>.ts.net:8444 -> 127.0.0.1:PUCK_DASH_PORT, for
    the tailnet only (Funnel can't take 8444: only 443, 8443 and 10000). The dashboard and nothing else, every route
    behind its token: its requests come from localhost, and nothing is trusted for that (the debug endpoints are on the
    home listener, which serve must never be pointed at)."""
    app = web.Application()
    app["ctx"] = ctx
    dash.add_routes(app)
    return app


async def start_dash_listener(app: web.Application, ctx: Context) -> None:
    """Loopback only: nothing but `tailscale serve` (or this machine) reaches it."""
    port = getattr(ctx.settings, "dash_port", 0)
    if not port:
        return
    runner = web.AppRunner(build_dash_app(ctx), **LISTENER)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
    except OSError as e:
        log.warning("the dashboard's listener couldn't start on 127.0.0.1:%d (%s)", port, e)
        await runner.cleanup()
        return
    app["dash_runner"] = runner
    log.info("dashboard on 127.0.0.1:%d, for tailscale serve (--https=8444)", port)


class OneLine(logging.Formatter):
    """A message is one line, whatever is in it. The nightly record and what Puck learns are read back from
    this log: a line break in something a device sent could have begun a line of its own there, "heard" and
    all (audit, 2026-12-17). Only a traceback takes several."""

    def formatMessage(self, record: logging.LogRecord) -> str:
        record.message = re.sub(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]",
                                lambda m: repr(m[0])[1:-1], record.message)
        return super().formatMessage(record)


class NotTooOften(logging.Filter):
    """aiohttp writes an error, with its traceback, for every malformed request, and anyone can send those to
    the public address: five a minute are enough to see what is going on."""

    def __init__(self, most: int = 5, per_s: float = 60.0) -> None:
        super().__init__()
        self.most, self.per_s, self.since, self.n = most, per_s, float("-inf"), 0

    def filter(self, record: logging.LogRecord) -> bool:
        now = time.monotonic()
        if now - self.since > self.per_s:
            self.since, self.n = now, 0
        self.n += 1
        if self.n == self.most:
            record.msg, record.args = f"{record.getMessage()} (no more like it for a minute)", ()
        return self.n <= self.most


def main() -> None:
    # Everything to Puck's own log (data/log, privlog.py), and to the system journal each line without the words that
    # were filled into it, unless PUCK_JOURNAL_DETAIL=full: a line can't be taken out of the journal, and what was
    # said to Puck can be deleted for good (forget.py).
    privlog.setup(OneLine("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    logging.getLogger().addHandler(trace.WarningsToTrace())   # what went wrong in a turn is part of it
    log.info("Puck's own log: %s (kept %d days); the journal gets %s lines", privlog.LOG_DIR, privlog.keep_days(),
             privlog.journal_detail())
    try:   # receipts from before 1.15 carried the salt of their own hashes: those hashes go (forget.py)
        if upgraded := forget_mod.upgrade_receipts():
            log.info("%d receipts of deletions had their hashes taken out: they can't be checked again", upgraded)
    except OSError as e:
        log.warning("couldn't look at the receipts of deletions: %s", type(e).__name__)
    logging.getLogger("aiohttp.server").addFilter(NotTooOften())
    for noisy in ("httpx2", "httpx", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Kokoro's phonemizer warns "words count mismatch on 100.0% of the lines (1/1)" for nearly every
    # sentence it is given, at WARNING: hundreds a day between the lines that say what was heard and
    # said, and the one warning that mattered had to be found among them. It means nothing here (one
    # line in, one line out); if it ever fails outright the synthesizer raises, and that is logged.
    logging.getLogger("phonemizer").setLevel(logging.ERROR)
    settings = Settings.load()
    own_token(make=True)
    ctx = Context(settings, load_voice=False)   # (the speech models come once the door is open: _load_voice_until_ready)
    current_release()  # log now if the published release is incomplete
    log.info("config URL  http://%s.local:%d/xiaozhi/ota/ (this laptop, now %s; the firmware has it built in)",
             socket.gethostname(), settings.port, settings.public_host)
    log.info("voice URL   %s", settings.websocket_url)
    web.run_app(build_app(ctx), host="0.0.0.0", port=settings.port, print=None, **LISTENER)
    atexit.register(_without_the_voice)   # (Python calls it once the threads that are waited for are done)
