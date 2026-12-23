"""Puck's voices: Kokoro's own, and custom ones made from them. "Change your voice to TARS",
"what voices do you have", "speak slower"; tools/puck-voice designs new ones.

A custom voice is a recipe, not a recording: a blend of Kokoro voices (their style vectors,
weighted), a pace, and a tone (a highpass and peaking EQ bands). Kokoro
gives the same pitch every time for the same voice, so a recipe is measured once when it's made,
never per sentence: a voice costs Puck no time while it talks. Every voice is brought to the same
loudness, so changing voice never makes Puck louder or quieter.

A recipe can also move the voice itself (since 1.16): its pitch, in semitones, with the formants
left where they are; its inflection, how far the melody moves around the phrase's middle (0 is a
monotone, 1 the voice's own, 2 twice as lively); and its formants, in semitones, the size of the
speaker with the pitch left where it is. The first two are the model's own doing (pitchgraph.py),
the third is speech.resample. The voice tuner (voice-tuner/, a web page that runs the same model)
is where a recipe is made by ear; what it saves is what from_recipe() reads.

TARS and CASE here are styles, not copies: blends picked to land on a target pitch, pace and EQ,
with no film audio anywhere in them.

    data/voices.json   {"current": "tars", "voices": {name: recipe}, "speed": {name: pace}}
"""

import json
import logging
import math
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT = "default"                 # the voice from the settings (PUCK_VOICE, PUCK_VOICE_SPEED)
ENGINE = "kokoro-v1.0"              # the model these recipes are for (the voice tuner's name for it)
MAX_CUSTOM = 40
SPEED_RANGE = (0.5, 2.0)            # Kokoro's pace multiplier: half to double
PITCH_RANGE = (-12.0, 12.0)         # semitones from the voice's own: an octave either way
FORMANT_RANGE = (-4.0, 4.0)         # semitones: past a major third it is no longer a person
INFLECTION_RANGE = (0.0, 2.5)       # 0: one note; 1: as the voice is; more: the melody moves that much further
_NAME = re.compile(r"[a-z][a-z0-9 -]{0,22}[a-z0-9]|[a-z]")
_KOKORO_ID = re.compile(r"[a-z]{2}_[a-z]+")


@dataclass(frozen=True)
class Voice:
    """mix: Kokoro voice id -> weight (normalized to sum to 1); eq: (Hz, dB, width in octaves); pitch and
    formant: semitones from the voice's own; inflection: how far its melody moves (1: as it does)."""
    name: str
    mix: tuple[tuple[str, float], ...]
    speed: float = 1.0
    highpass: float = 0.0
    eq: tuple[tuple[float, float, float], ...] = ()
    about: str = ""
    builtin: bool = field(default=False, compare=False)
    pitch: float = 0.0
    formant: float = 0.0
    inflection: float = 1.0

    @property
    def single(self) -> str | None:
        """The one Kokoro voice this is, unblended, or None."""
        return self.mix[0][0] if len(self.mix) == 1 else None

    def recipe(self) -> dict:
        d = asdict(self)
        d.pop("builtin")
        d["mix"] = {k: w for k, w in self.mix}
        d["eq"] = [{"f": f, "g": g, "w": w} for f, g, w in self.eq]
        return d


def make(name: str, mix, speed=1.0, highpass=0.0, eq=(), about="", known: set[str] | None = None,
         builtin=False, pitch=0.0, formant=0.0, inflection=1.0) -> Voice:
    """A validated voice. ValueError says what's wrong, in words for the CLI."""
    name = " ".join(str(name).lower().split())
    if not (_NAME.fullmatch(name) or (builtin and _KOKORO_ID.fullmatch(name))):
        raise ValueError("a voice name is 1-24 letters, digits, spaces or dashes, starting with a letter")
    if isinstance(mix, str):
        mix = {mix: 1.0}
    if isinstance(mix, dict):
        mix = list(mix.items())
    try:
        parts = [(str(k).strip().lower(), float(w)) for k, w in mix]
    except (TypeError, ValueError, OverflowError):
        raise ValueError("mix is Kokoro voice ids with weights, like am_onyx:0.6,bm_george:0.4") from None
    if not all(math.isfinite(w) for _, w in parts):
        raise ValueError("weights are positive numbers")
    parts = [(k, w) for k, w in parts if w > 0]
    if not parts or len(parts) > 4:
        raise ValueError("mix one to four Kokoro voices")
    for k, w in parts:
        if not _KOKORO_ID.fullmatch(k) or (known is not None and k not in known):
            raise ValueError(f"{k!r} isn't one of Kokoro's English voices")
        if not 0 < w <= 10:
            raise ValueError("weights are positive numbers")
    total = sum(w for _, w in parts)
    parts = tuple(sorted(((k, round(w / total, 3)) for k, w in parts), key=lambda p: -p[1]))
    try:
        if any(isinstance(x, bool) for x in (speed, highpass, pitch, formant, inflection)):
            raise TypeError
        speed, highpass = float(speed), float(highpass or 0)
        pitch, formant = float(pitch or 0), float(formant or 0)
        inflection = 1.0 if inflection is None else float(inflection)
        bands = tuple((float(b["f"]), float(b["g"]), float(b.get("w", 1.0))) if isinstance(b, dict)
                      else tuple(float(x) for x in b) for b in (eq or ()))
    except (TypeError, ValueError, KeyError, OverflowError, AttributeError):
        raise ValueError("speed, pitch, formant, inflection, highpass and eq are numbers (eq: Hz:dB:width,...)") from None
    if not all(math.isfinite(x) for x in (speed, highpass, pitch, formant, inflection, *(v for b in bands for v in b))):
        raise ValueError("speed, pitch, formant, inflection, highpass and eq are finite numbers")
    if not SPEED_RANGE[0] <= speed <= SPEED_RANGE[1]:
        raise ValueError(f"speed is {SPEED_RANGE[0]} to {SPEED_RANGE[1]}")
    if not PITCH_RANGE[0] <= pitch <= PITCH_RANGE[1]:
        raise ValueError(f"pitch is {PITCH_RANGE[0]:g} to {PITCH_RANGE[1]:g} semitones (0: the voice's own)")
    if not FORMANT_RANGE[0] <= formant <= FORMANT_RANGE[1]:
        raise ValueError(f"formant is {FORMANT_RANGE[0]:g} to {FORMANT_RANGE[1]:g} semitones (0: the voice's own)")
    if not INFLECTION_RANGE[0] <= inflection <= INFLECTION_RANGE[1]:
        raise ValueError(f"inflection is {INFLECTION_RANGE[0]:g} (one note) to {INFLECTION_RANGE[1]:g} "
                         "(1: the voice's own)")
    if not 0 <= highpass <= 400:
        raise ValueError("highpass is 0 (off) to 400 Hz")
    if len(bands) > 6 or any(len(b) != 3 or not (20 <= b[0] <= 11000 and -12 <= b[1] <= 12 and 0.1 <= b[2] <= 4)
                             for b in bands):
        raise ValueError("up to 6 eq bands, each 20-11000 Hz, -12 to 12 dB, 0.1-4 octaves wide")
    return Voice(name=name, mix=parts, speed=round(speed, 3), highpass=round(highpass, 1), eq=bands,
                 about=" ".join(str(about or "").split())[:160], builtin=builtin, pitch=round(pitch, 2),
                 formant=round(formant, 2), inflection=round(inflection, 2))


def from_recipe(name: str, recipe, known: set[str] | None = None, builtin=False) -> Voice:
    """A voice from a recipe as it is written down: in data/voices.json, in a request to the design tool, or in
    what the voice tuner saves (voice-tuner/README.md: the same keys, and a few more that say what made it and
    how to apply it, which nothing here needs). ValueError says what's wrong."""
    if not isinstance(recipe, dict):
        raise ValueError("a voice's recipe is a JSON object")
    engine = recipe.get("engine", ENGINE)
    if engine != ENGINE:
        raise ValueError(f"this recipe is for the model {str(engine)[:40]!r}: Puck speaks with {ENGINE}")
    return make(name, recipe.get("mix"), recipe.get("speed", 1.0), recipe.get("highpass", 0), recipe.get("eq", ()),
                recipe.get("about", ""), known=known, builtin=builtin, pitch=recipe.get("pitch", 0),
                formant=recipe.get("formant", 0), inflection=recipe.get("inflection", 1))


# Measured 2026-12-13 through Puck's own synthesis, against target profiles, with a voicelab
# (tools/puck-voice measure): TARS 99.6 Hz and 2.36 words/s (targets 100, 2.33), spread 15 Hz, as
# level as Kokoro gets; CASE 111 Hz and 2.38 words/s (114, 2.36). Kokoro alone speaks ~3.3 words a
# second, hence the slower paces. CASE's EQ takes the edge off.
PRESETS = {
    "tars": make("tars", {"am_onyx": 0.75, "bm_george": 0.25}, speed=0.72, highpass=65,
                 eq=[{"f": 200, "g": 2, "w": 1.0}, {"f": 2600, "g": 3, "w": 1.2}],
                 about="deep, dry and deadpan", builtin=True),
    "case": make("case", {"am_michael": 0.8, "am_onyx": 0.2}, speed=0.77, highpass=70,
                 eq=[{"f": 2600, "g": -2, "w": 1.2}, {"f": 5200, "g": -3, "w": 1.0}],
                 about="soft-spoken and level", builtin=True),
}
# What the recogniser makes of the names, and what people call them.
ALIASES = {"t a r s": "tars", "tar s": "tars", "tarts": "tars", "cars": "tars", "tires": "tars", "tarz": "tars", "guitars": "tars", "chase": "case", "k a s e": "case",
           "kase": "case", "casey": "case", "normal": DEFAULT, "usual": DEFAULT, "regular": DEFAULT,
           "original": DEFAULT, "old": DEFAULT, "own": DEFAULT}  # not "puck": that's Kokoro's am_puck


_NUMBER_WORDS = {str(i): w for i, w in enumerate("zero one two three four five six seven eight nine ten".split())}
_TRAILING = {"from", "in", "like", "of", "on", "at", "please", "now", "voice"}  # what may follow a name


def _heard(name: str) -> str:
    """A name as it can be told apart by ear, where "gravel 2" is "gravel two", and "low-fi" "low fi" or "lowfi"."""
    return re.sub(r"\d+", lambda m: _NUMBER_WORDS.get(m[0], m[0]), re.sub(r"[\s_-]+", "", name.lower()))


class VoiceBook:
    """Which voice Puck uses, and the custom ones: one small JSON file, written atomically. A
    broken file is set aside (never lost) and Puck carries on with its default voice."""

    def __init__(self, path: Path, default: Voice, kokoro_ids: set[str] | None = None) -> None:
        self.path = path
        self.default = replace(default, name=DEFAULT, builtin=True)
        self.kokoro_ids = set(kokoro_ids or ())
        self._lock = threading.Lock()
        self.current = DEFAULT
        self.custom: dict[str, Voice] = {}
        self.speed: dict[str, float] = {}   # a pace chosen by voice ("speak slower"), per voice
        self._load()

    def _set_aside(self, why) -> None:
        aside = self.path.with_suffix(".broken.json")
        try:
            self.path.replace(aside)
        except OSError:
            pass
        log.error("%s unreadable (%s): set aside as %s, using the default voice", self.path.name, why, aside.name)

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, RecursionError) as e:
            self._set_aside(e)
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("voices", {}), dict) \
                or not isinstance(raw.get("speed", {}), dict):
            self._set_aside("not the shape it should be")  # (it disabled voices until fixed by hand)
            return
        for name, r in (raw.get("voices") or {}).items():
            try:
                v = from_recipe(name, r, known=self.kokoro_ids or None)
            except (ValueError, AttributeError, TypeError) as e:
                log.warning("voice %r in %s dropped: %s", name, self.path.name, e)
                continue
            if v.name not in PRESETS and v.name != DEFAULT:
                self.custom[v.name] = v
        for name, s in (raw.get("speed") or {}).items():
            if isinstance(s, (int, float)) and not isinstance(s, bool) and SPEED_RANGE[0] <= s <= SPEED_RANGE[1]:
                self.speed[str(name)] = float(s)
        current = str(raw.get("current") or DEFAULT)
        self.current = current if self.get(current) is not None else DEFAULT

    def _save(self) -> None:
        data = {"current": self.current, "voices": {n: v.recipe() for n, v in sorted(self.custom.items())},
                "speed": dict(sorted(self.speed.items()))}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".voices.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def names(self) -> list[str]:
        return [DEFAULT, *PRESETS, *sorted(self.custom)]

    def get(self, name: str) -> Voice | None:
        """A voice by name: the default, a preset, a custom one, or one of Kokoro's ("onyx",
        "am_onyx"). With the pace chosen for it, if one was."""
        key = ALIASES.get(name, name)
        v = (self.default if key == DEFAULT else PRESETS.get(key) or self.custom.get(key)
             or self._kokoro(key))
        if v is not None and v.name in self.speed:
            v = replace(v, speed=self.speed[v.name])
        return v

    def _kokoro(self, key: str) -> Voice | None:
        ids = sorted(self.kokoro_ids)
        hit = key if key in self.kokoro_ids else next((i for i in ids if i.split("_", 1)[1] == key), None)
        return make(hit, hit, speed=self.default.speed, known=None, builtin=True) if hit else None

    def find(self, said: str) -> Voice | None:
        """What someone said a voice is called ("the TARS voice", "Michael's"): forgiving."""
        # Its name as it is kept, first of all: "gravel 2" was made "gravel two" below, which no voice was called, so it
        # was on the list and couldn't be chosen, by its button or by asking (2026-12-22).
        if (v := self.get(" ".join(said.lower()[:80].split()))) is not None:
            return v
        heard = {_heard(n): n for n in list(self.custom)}
        s = re.sub(r"['’]s\b", "", said.lower()[:80])     # "Michael's voice" (and a bounded search)
        s = re.sub(r"[^a-z0-9 _-]", " ", s)
        s = " ".join(_NUMBER_WORDS.get(w, w) for w in s.split())  # "tars 2" is the voice "tars two"
        plain = re.sub(r"\b(?:the|a|an|your|my|voice|one|please)\b", " ", s).split()
        for words in (s.split(), plain):  # as said first: "t a r s" has an "a" in it
            for k in range(len(words), 0, -1):
                rest = words[k:]
                if rest and rest[0] not in _TRAILING:  # "chase from interstellar" -> "chase"; "tars two" stays
                    continue
                part = " ".join(words[:k])
                for candidate in (part, part.replace(" ", ""), part.replace(" ", "_"), heard.get(_heard(part), part)):
                    if (v := self.get(candidate)) is not None:
                        return v
        return None

    def choose(self, name: str) -> Voice:
        with self._lock:
            v = self.get(name)
            if v is None:
                raise ValueError(f"no voice called {name!r}")
            self.current = v.name
            self._save()
            return v

    def now(self) -> Voice:
        return self.get(self.current) or self.default

    def put(self, voice: Voice) -> None:
        with self._lock:
            if voice.name in PRESETS or voice.name == DEFAULT or voice.name in self.kokoro_ids or voice.name in ALIASES \
                    or any(voice.name == i.split("_", 1)[1] for i in self.kokoro_ids):
                raise ValueError(f"{voice.name!r} is taken by a built-in voice: pick another name")
            alike = next((n for n in self.custom if _heard(n) == _heard(voice.name)), None)
            if alike and voice.name not in self.custom:
                raise ValueError(f"{voice.name!r} sounds the same as {alike!r}, a voice you have: pick another name")
            if voice.name not in self.custom and len(self.custom) >= MAX_CUSTOM:
                raise ValueError(f"at most {MAX_CUSTOM} custom voices: remove one first")
            self.custom[voice.name] = voice
            self.speed.pop(voice.name, None)  # its own pace, as made
            self._save()

    def remove(self, name: str) -> bool:
        with self._lock:
            if self.custom.pop(name, None) is None:
                return False
            self.speed.pop(name, None)
            if self.current == name:
                self.current = DEFAULT
            self._save()
            return True

    def set_speed(self, name: str, speed: float) -> float:
        """This voice's pace from now on (kept), within Kokoro's range. Its own pace: forgotten."""
        with self._lock:
            speed = round(min(SPEED_RANGE[1], max(SPEED_RANGE[0], speed)), 3)  # 3: "150 percent" says 150
            if abs(speed - self.base_speed(name)) < 0.0005:
                self.speed.pop(name, None)
            else:
                self.speed[name] = speed
            self._save()
            return speed

    def base_speed(self, name: str) -> float:
        """A voice's own pace, as made (what "normal speed" goes back to)."""
        v = self.default if name == DEFAULT else PRESETS.get(name) or self.custom.get(name) or self._kokoro(name)
        return v.speed if v is not None else 1.0

    def speed_percent(self, name: str) -> int:
        """Its pace now, as a percentage of its own: what Puck says ("speed 150 percent")."""
        v = self.get(name)
        return round(100 * (v.speed if v is not None else 1.0) / self.base_speed(name))

    def listing(self) -> dict:
        return {"current": self.current,
                "voices": [{**self.get(n).recipe(), "name": n, "about": self.get(n).about,
                            "builtin": n not in self.custom} for n in self.names()],
                "kokoro": sorted(self.kokoro_ids)}
