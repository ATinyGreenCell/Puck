"""Runtime settings for the Puck server, from environment variables with sensible defaults."""

import json
import logging
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[2]
# Where Puck keeps what it hears and learns: PUCK_DATA_DIR (tools/install sets ~/.local/share/puck), or beside the code.
DATA_DIR = Path(os.environ.get("PUCK_DATA_DIR") or SERVER_ROOT / "data").expanduser()
# The speech models, and the one that finds by meaning: PUCK_MODELS_DIR, or beside the code. (The tests are run with an
# empty one: tests/run.py.)
MODELS_DIR = Path(os.environ.get("PUCK_MODELS_DIR") or SERVER_ROOT / "models").expanduser()


def _lan_ip() -> str:
    """IP of the interface that carries the default route (connect() on UDP sends nothing)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _kept_token(name: str) -> str:
    """The token in data/<name>, made the first time: its own user's to read, from the start."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / name
    if path.exists() and (token := path.read_text(errors="replace").strip()):
        return token
    token = secrets.token_hex(16)   # (an empty file, from a full disk, kept everybody out)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(token + "\n")
    os.replace(tmp, path)
    return token


def _device_token() -> str:
    """Shared secret the OTA endpoint hands to the puck; every WebSocket must present it."""
    return _kept_token("device_token")


def own_token(make: bool = False) -> str:
    """What a command on this machine shows the server, to be Puck's own user (app._require_own_user): data/own_token,
    which only that user can read, and which nobody is ever told. (The device token was taken for that until 2026-12-23,
    and any body that asks the server for its settings is told that one, from this machine as well: any program here
    could have had exchanges deleted, or the program of a stick replaced.) The server makes it, as it starts; "" when
    there is none."""
    if make:
        return _kept_token("own_token")
    try:
        return (DATA_DIR / "own_token").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def spoken_model(name: str) -> str:
    """The whole model name, as it can be said: "tiiny/Qwen/Qwen3.6-35B-A3B" -> "Qwen 3.6, the 35B
    A3B model" (the size tells Qwen 3.6's two models apart, and a variant's suffix stays in it)."""
    base = name.split("/")[-1]
    m = re.match(r"([A-Za-z]+)-?(\d[\d.]*)(.*)", base)
    if not m:
        return re.sub(r"[-_]+", " ", base).strip()
    rest = re.sub(r"[-_]+", " ", m[3])
    rest = re.sub(r"\s+", " ", re.sub(r"\b(?:it|instruct)\b", "", rest, flags=re.I)).strip()
    return f"{m[1]} {m[2]}" + (f", the {rest} model" if rest else "")


@dataclass(frozen=True)
class Settings:
    port: int
    public_host: str
    token: str
    model: str
    effort: str
    stt_model: str
    voice: str
    speed: float
    brain: str
    tiiny_url: str
    tiiny_model: str
    lookups: bool
    memory_ring: bool = True  # PUCK_MEMORY_RING: the ring on the puck's screen (memory left)
    away_host: str = ""   # the name Tailscale Funnel serves (default: this machine's tailnet name)
    away_port: int = 0    # the away listener, on 127.0.0.1 only (0: none)
    model_api: str = "ollama"   # how the model server speaks: "ollama" (and the Tiiny box) or "openai" (modelapi.py)
    dash_port: int = 0     # the dashboard's own listener, on 127.0.0.1 only, for `tailscale serve` (0: none)
    dash_lan: bool = False   # the dashboard on the home listener too: plain HTTP, its token readable on the Wi-Fi

    @classmethod
    def load(cls) -> "Settings":
        env = os.environ.get
        return cls(
            port=int(env("PUCK_PORT", "8000")),
            public_host=env("PUCK_PUBLIC_HOST") or _lan_ip(),
            token=_device_token(),
            model=env("PUCK_MODEL", "claude-opus-5-5"),
            effort=env("PUCK_EFFORT", "low"),
            stt_model=env("PUCK_STT_MODEL", "cohere"),  # or "parakeet", or a Whisper model, e.g. small.en
            voice=env("PUCK_VOICE", "af_heart"),
            speed=float(env("PUCK_VOICE_SPEED", "1.05")),
            brain=env("PUCK_BRAIN", "tiiny"),  # "tiiny" (free, local) or "claude" (API credits)
            # The language model's server, any that speaks Ollama's or OpenAI's way (PUCK_MODEL_API): the Tiiny box's
            # bridge by default. PUCK_MODEL_URL and PUCK_LOCAL_MODEL are the names for any machine; the Tiiny ones stay.
            tiiny_url=env("PUCK_MODEL_URL") or env("PUCK_TIINY_URL", "http://127.0.0.1:11435"),
            # Qwen4 since 2026-12-13: no wrong bench facts where Qwen3.6 gave three (bench/20261213-qwen4)
            tiiny_model=env("PUCK_LOCAL_MODEL") or env("PUCK_TIINY_MODEL", "tiiny/Qwen/Qwen4-35B-A3B"),
            model_api=env("PUCK_MODEL_API", "ollama").strip().lower(),
            # looking things up online: sends the search words (only those) to a search service
            lookups=env("PUCK_LOOKUPS", "on").strip().lower() not in ("off", "0", "no", "false"),
            # the ring around the puck's screen: how full its memory of the conversation is
            memory_ring=env("PUCK_MEMORY_RING", "on").strip().lower() not in ("off", "0", "no", "false"),
            # away from home: what Tailscale Funnel forwards (https://<this machine>.<tailnet>.ts.net
            # -> 127.0.0.1:PUCK_AWAY_PORT). Only that listener answers the puck from away.
            away_host=env("PUCK_AWAY_HOST", ""),
            away_port=int(env("PUCK_AWAY_PORT", "8443")),
            # the dashboard (dash/): its own listener, which `tailscale serve --https=8444` puts on the tailnet over
            # HTTPS (Funnel can't take 8444); on the home listener as well only with PUCK_DASH_LAN=on
            dash_port=int(env("PUCK_DASH_PORT", "8445")),
            dash_lan=env("PUCK_DASH_LAN", "off").strip().lower() in ("on", "1", "yes", "true"),
        )

    @property
    def about(self) -> str:
        """What Puck says it is and runs on: built from the settings it runs with, so a model
        swap (PUCK_TIINY_MODEL) changes the answer too. The model's prompt says the same."""
        thinks = spoken_model(self.model) if self.brain == "claude" else \
            f"{spoken_model(self.tiiny_model)} {self.model_place}"
        hears = {"cohere": "Cohere Transcribe", "parakeet": "Parakeet"}.get(self.stt_model, "Whisper")
        # One sentence for every body, since one prompt serves them all (and stays read ahead on the box): it said "an
        # ESP32-S3 with a round screen" to the model on the watch too, after the puck on the bench was put away
        # (2026-12-21). What the body is, bodies.about says when it is asked.
        return (f"I'm Puck: I live on your Tiiny box, and talk to you through your watch or the puck on your bench. "
                f"I think with {thinks}, hear with {hears}, and speak with Kokoro.")

    @property
    def on_tiiny(self) -> bool:
        """The model is the Tiiny box's, through its bridge (port 11435), as Puck was built on. (The address as the brain
        uses it: "http://127.0.0.1:11435/api" is the bridge too.)"""
        from .modelapi import API
        return (self.model_api or "ollama") == "ollama" and API.of("ollama", self.tiiny_url, "").url.endswith(":11435")

    @property
    def model_place(self) -> str:
        return "on your Tiiny box" if self.on_tiiny else "on your own computer"

    @property
    def websocket_url(self) -> str:
        return f"ws://{self.public_host}:{self.port}/xiaozhi/v1/"


# ---- what the dashboard may change, for good: data/settings.json ----
#
# puck.env says how Puck is set up on a machine; settings.json, beside Puck's data, is what its owner tuned from the
# dashboard (dash/). For these keys only it wins over puck.env, in every Puck process that starts after it was
# written: the server and the nightly jobs read it as they import this module. Never a port, an address, a model, a
# path, a key or a token: a wrong one of those leaves Puck deaf, dumb or open, and a web page is no place for them.

SETTINGS_FILE = DATA_DIR / "settings.json"
TAKES = ("now", "restart", "night")
_OFF = ("0", "off", "no", "false")


@dataclass(frozen=True)
class Tunable:
    key: str                 # as in puck.env
    name: str                # as the dashboard shows it
    kind: str                # "switch" or "number"
    default: str             # what it is when neither puck.env nor settings.json says
    takes: str               # "now"; "restart": the next time Puck starts; "night": the nightly jobs' next run
    about: str
    job: str = ""            # "night": the job whose run it is (as in dash/look.NIGHTLY)
    on: str = ""             # a switch: what turning it on does
    off: str = ""            # ...and off
    low: float = 0
    high: float = 0
    unit: str = ""
    off_words: tuple[str, ...] = _OFF   # what its reader takes for off (written as "0": every reader takes that)
    whole: bool = False      # a number its reader takes whole (int(...)): a fraction would be shown and not used
    when: str = ""           # `takes` in words, where the usual ones don't say all

    def value(self, raw: str | None):
        """What its reader makes of this text: True/False for a switch, a number, or the default for what it can't
        read (a "30 days" in puck.env is read as the default by privlog.keep_days too)."""
        raw = self.default if raw is None else raw
        if self.kind == "switch":
            return raw.strip().lower() not in self.off_words
        try:
            number = float(raw)
        except ValueError:
            number = float(self.default)
        return int(number) if number.is_integer() else number

    def encoded(self, value) -> str:
        """As the environment has it. ValueError for a value it can't take."""
        if self.kind == "switch":
            if not isinstance(value, bool):
                raise ValueError(f"{self.key} is on or off: true or false")
            return "1" if value else "0"
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
            raise ValueError(f"{self.key} is a number from {self.low:g} to {self.high:g}")
        if not self.low <= value <= self.high:
            raise ValueError(f"{self.key} is a number from {self.low:g} to {self.high:g}")
        if self.whole and not float(value).is_integer():
            raise ValueError(f"{self.key} is a whole number from {self.low:g} to {self.high:g}")
        return f"{int(value)}" if float(value).is_integer() else f"{value:g}"


TUNABLES: tuple[Tunable, ...] = (
    Tunable("PUCK_PRINTER_ALERTS", "Printer alerts", "switch", "1", "now",
            "When a print stops for you (the printer needs you at its screen, has an error, paused or stopped by "
            "itself, can't be reached) or finishes, Puck says so on your watch at once, over whatever it is doing. "
            "The watch asks every 20 s while something prints, every minute while a print waits for you (paused, or "
            "at the printer's screen) or its printer can't be reached, every 5 minutes otherwise, and every half hour "
            "while this is off.",
            on="Puck tells your watch at once when a printer needs you, or finishes.",
            off="Puck says nothing unasked about the printers.",
            when="at once; your watch learns of it when it next asks, within half an hour or so, or right after you "
                 "talk to Puck on it"),
    Tunable("PUCK_BUILD_ALERTS", "Tell me when a long build is done", "switch", "1", "now",
            "Of a build or a test run that you started with `build` in front, that took two minutes or more and whose end you "
            "may not have seen, Puck tells you when it has ended: in the conversation that is open, or on your watch, which "
            "asks once a minute while one runs. One you asked about (\"tell me when the build is done\") it tells you of either way.",
            on="Puck tells you when a build that ran for minutes has ended.",
            off="Puck tells you only of builds you have asked about."),
    Tunable("PUCK_LOOKUPS", "Look things up online", "switch", "1", "restart",
            "Searching the web when Puck doesn't know something (only the search words are sent), the weather, "
            "where it is from its internet address, and finding papers.",
            on="Puck may send search words to a search service, and look up the weather and papers.",
            off="Nothing goes to a search service: no web lookups, no weather, no finding papers."),
    Tunable("PUCK_RICH_LOG", "Rich log", "switch", "1", "now",
            "Every exchange written down whole, with what the model was shown (data/rich), for debugging and "
            "training. It stays on this box, and forgetting deletes from it.",
            on="Each exchange is written down whole, from the next one on.",
            off="No more exchanges go into the rich log. What is there stays until it is deleted."),
    Tunable("PUCK_LOG_DAYS", "Days of Puck's own log", "number", "30", "now",
            "How many days Puck keeps its own log (data/log): what was heard and said, line by line. Older days "
            "are deleted, at once when you save fewer.", low=1, high=365, unit="days", whole=True),
    Tunable("PUCK_SAVE_AUDIO", "Keep recordings", "switch", "1", "restart",
            "A recording of everything Puck hears (data/audio, up to 2 GB), for training its ear.",
            on="What Puck hears is kept as recordings again.",
            off="Nothing Puck hears is recorded. The recordings already there stay.", off_words=("0",)),
    Tunable("PUCK_ANNOUNCE", "Announce on the home network", "switch", "1", "restart",
            "Telling the home network where Puck is (mDNS), so a watch finds it without its address typed in.",
            on="Watches on the home network can find Puck by themselves.",
            off="Watches find Puck only at the address built into them."),
    Tunable("PUCK_UNIFIED", "One conversation for every body", "switch", "1", "restart",
            "The watch and the puck share one conversation: what you said to one, the other knows.",
            on="One conversation across the watch and the puck.",
            off="Each body keeps a conversation of its own.", off_words=("0",)),
    Tunable("PUCK_MEMORY_RING", "Memory ring on the puck", "switch", "1", "restart",
            "The ring around the puck's screen that fills as its memory of the conversation does.",
            on="The puck shows the ring.", off="The puck's screen has no ring."),
    Tunable("PUCK_REASON_SPOKEN", "Reason when you talk, too", "switch", "0", "now",
            "What you type on the Chat page is always reasoned about: Puck hands itself what only it can look up, however "
            "you word it, and works out what has to be worked out before it answers. This does the same for what you say "
            "to the watch and the bench puck, where every half second is one you wait for.",
            on="What you say is reasoned about too, from the next question on.",
            off="What you say is answered straight away, as it always was."),
    Tunable("PUCK_DRAFT_THINK", "Think before drafting skills", "switch", "1", "night",
            "Whether the box's model thinks first when it drafts a skill from your wish list at night: slower, "
            "and better drafts.",
            on="Tonight's drafts are thought through first.", off="Tonight's drafts are written straight away.",
            job="puck-wishes"),
    Tunable("PUCK_SKILL_MEMORY_GB", "Memory for each of your skills", "number", "4", "restart",
            "The most memory one of your skills may use, in the process of its own it runs in.",
            low=1, high=16, unit="GB"),
)
_TUNABLE = {t.key: t for t in TUNABLES}
log = logging.getLogger(__name__)


def tunable(key: str) -> Tunable | None:
    return _TUNABLE.get(key)


def read_overrides(path: Path | None = None, quiet: bool = False) -> dict:
    """settings.json as saved: {key: value}, only keys that may be tuned, with values they can take. What else is in
    the file (a key since taken off the list, a value out of range) is left out, and said in the log when Puck starts
    (quiet: not, for the dashboard, which reads it again and again)."""
    path = path or SETTINGS_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        if not quiet:
            log.warning("%s can't be read (%s): Puck runs with puck.env alone", path.name, type(e).__name__)
        return {}
    out = {}
    for key, value in (raw.items() if isinstance(raw, dict) else ()):
        t = _TUNABLE.get(key)
        try:
            if t is None:
                raise ValueError(f"{key} can't be tuned here")
            t.encoded(value)
        except ValueError as e:
            if not quiet:
                log.warning("left out of %s: %s", path.name, e)
            continue
        out[key] = value
    return out


_SAVE_LOCK = threading.Lock()


def save_override(key: str, value, path: Path | None = None) -> dict:
    """Keep one setting in settings.json (value None: take it out, so puck.env says again), atomically, readable by
    Puck's user only. Returns everything now kept. ValueError for a key that can't be tuned or a value it can't take."""
    t = _TUNABLE.get(key)
    if t is None:
        raise ValueError(f"{key} can't be tuned here")
    if value is not None:
        t.encoded(value)
    path = path or SETTINGS_FILE
    with _SAVE_LOCK:   # (two saves at once: the second read the file before the first wrote it, and won -- the review)
        kept = read_overrides(path, quiet=True)
        if value is None:
            kept.pop(key, None)
        else:
            kept[key] = value
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(kept, indent=1, sort_keys=True) + "\n")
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
    return kept


def apply_overrides(path: Path | None = None, env=None) -> dict[str, str]:
    """settings.json over the environment, for the keys it may hold: what was put there."""
    env = os.environ if env is None else env
    put = {}
    for key, value in read_overrides(path).items():
        env[key] = put[key] = _TUNABLE[key].encoded(value)
    return put


def _under_unittest() -> bool:
    main = sys.modules.get("__main__")
    return getattr(main, "__package__", None) == "unittest"


# What puck.env (or the shell) said, before settings.json: the dashboard shows both.
FROM_ENV: dict[str, str | None] = {t.key: os.environ.get(t.key) for t in TUNABLES}
# The test suite runs with what puck.env says alone: its results never depend on what was tuned on this machine.
if not _under_unittest():
    apply_overrides()
# ...and what this process runs with: a setting that takes effect at a restart is "waiting" until it matches.
AT_START: dict[str, str | None] = {t.key: os.environ.get(t.key) for t in TUNABLES}
