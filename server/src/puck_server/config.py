"""Runtime settings for the Puck server, from environment variables with sensible defaults."""

import os
import re
import secrets
import socket
from dataclasses import dataclass
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[2]
# Where Puck keeps what it hears and learns: PUCK_DATA_DIR (tools/install sets ~/.local/share/puck), or beside the code.
DATA_DIR = Path(os.environ.get("PUCK_DATA_DIR") or SERVER_ROOT / "data").expanduser()
MODELS_DIR = SERVER_ROOT / "models"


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


def _device_token() -> str:
    """Shared secret the OTA endpoint hands to the puck; every WebSocket must present it."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / "device_token"
    if path.exists() and (token := path.read_text(errors="replace").strip()):
        return token
    token = secrets.token_hex(16)   # (an empty file, from a full disk, kept everybody out)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(token + "\n")
    tmp.chmod(0o600)
    os.replace(tmp, path)
    return token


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
        )

    @property
    def about(self) -> str:
        """What Puck says it is and runs on: built from the settings it runs with, so a model
        swap (PUCK_TIINY_MODEL) changes the answer too. The model's prompt says the same."""
        thinks = spoken_model(self.model) if self.brain == "claude" else \
            f"{spoken_model(self.tiiny_model)} {self.model_place}"
        hears = {"cohere": "Cohere Transcribe", "parakeet": "Parakeet"}.get(self.stt_model, "Whisper")
        return (f"I'm Puck, running Puck OS on an ESP32-S3 with a round screen. "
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
