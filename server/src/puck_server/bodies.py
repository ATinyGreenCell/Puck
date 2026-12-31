"""Which body Puck is in right now, and what that body can sense.

One Puck, several bodies: the puck on the bench and the watch on the wrist talk to the same server
and share one conversation (Context.conversation_for). Each body says what it is in its hello
({"body": {...}}); anything that doesn't is the puck, as it always was. Puck's prompt gets a line
saying where it is and what that body can do, so it answers for the body it is in ("you're on
their wrist: keep it short"), and "who are you?" answers for it too.

The watch reports body readings (heart rate, steps, moving, on the wrist) when it connects and
when asked. Every reading is kept (BodyLog): the user chose continuous logging, on the server only.
"""
from __future__ import annotations

import logging
import re
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

KINDS = ("puck", "watch", "phone")   # phone: a typed question, from a Siri Shortcut or on the Chat page (ask.py)
CHAT_PAGE = "Chat page"              # ...the `model` of a "phone" that is that page (dash/chat.py)
WATCH_APP = "1.13.0"   # the watch app that goes with this server (watch/app/build.gradle.kts; a test compares the two)
# What a body may say it has. The first five are reported by themselves as they change; the rest are
# read once, when asked (ASKED_FOR -> self.sensor.read on the watch).
SENSORS = ("heart_rate", "steps", "moving", "on_wrist", "activity",
           "pressure", "light", "skin_temperature", "cadence", "heading")
# Read on demand rather than reported: the sensor is registered, one value is taken, and it is let go
# of again. Measured on the Pixel Watch 4 (dumpsys sensorservice, 2026-12-18): pressure and light need
# no permission at all; skin temperature needs health.READ_SKIN_TEMPERATURE.
ASKED_FOR = ("pressure", "light", "skin_temperature", "on_wrist", "cadence", "heading")
# What the watch has and no reading can be made of on its own: the accelerometer, the gyroscope, the
# magnetometer and the vectors derived from them. They are not spoken as numbers -- "0.04 metres per
# second squared" tells nobody anything -- they are what the shaker and stir-plate gauges are built on
# and what a flick of the wrist is read from. Asked for one, Puck says what it does with it instead.
RAW_ONLY = {
    "accelerometer": "the shaker gauge and a flick of your wrist",
    "gyroscope": "a flick of your wrist",
    "magnetometer": "the stir-plate gauge and the compass",
    "gravity": "which way is down, for the gauges",
    "rotation": "the compass",
}
RAW_IS_FOR = ("I have {what}, but there's no reading in it worth saying on its own. I use it for {use}.")
# What no app of ours can ever read on this watch, with what it would have been. Every one of these
# sits behind com.google.pixelwatch.permission.READ_PRIVATE_SENSORS, which is Google's own and is not
# grantable: the PPG (so blood oxygen), the ECG, galvanic skin response, and the battery monitor.
# Asked for one of them, Puck says so rather than hedging -- people assume a watch means SpO2.
# Phrases, not words: a bare "oxygen" or "stress" is a lab question ("what's the oxygen level in the
# incubator") and must not be answered with a sentence about the watch.
NEVER_OURS = (
    (re.compile(r"\b(?:my|your)\s+(?:blood\s+)?oxygen\b|\bspo\s?2\b|\boxygen\s+saturation\b"
                r"|\bblood\s+oxygen\b", re.I), "blood oxygen"),
    (re.compile(r"\b(?:my|an|the)\s+e\.?c\.?g\b|\belectrocardiogram\b|\bheart\s+rhythm\b", re.I), "an ECG"),
    (re.compile(r"\bskin\s+conductance\b|\bgalvanic\s+skin\b|\bg\.?s\.?r\b"
                r"|\bmy\s+stress\s+level\b", re.I), "skin conductance"),
)
#: sensor -> the reading it produces, and how each is spoken.
READING_OF = {"pressure": "pressure_hpa", "light": "light_lux", "skin_temperature": "skin_temp_c",
              "on_wrist": "on_wrist", "cadence": "cadence_spm", "heading": "heading_deg"}
SENSOR_NAMES = {"pressure": "a barometer", "light": "a light sensor",
                "skin_temperature": "a skin temperature sensor", "heart_rate": "a heart rate sensor",
                "on_wrist": "an off-body sensor", "cadence": "a step cadence sensor",
                "heading": "a compass"}
NOT_GRANTABLE = ("Your watch has the sensor, but only Google's own apps may read it: the permission "
                 "for it isn't one I can be given. I can't read {what} here.")
ACTIVITIES = ("still", "walking", "exercising", "asleep")
METRICS = ("heart_rate", "steps_today", "activity")   # what a batch from the watch may log
READING_FRESH_S = 30 * 60   # a reading older than this is history, not "now"
MEASURED_S = 90             # a heart rate older than this isn't the one just asked for
BATCH_MAX = 50_000          # entries in one batch from the watch (a message holds fewer)
CLOCKS_APART_S = 3600       # a reading this far in the future is the watch's clock or ours being off
BATCH_DAYS = 30             # how far back a batch may reach: a trip without the server in range



def older_app(version: str) -> bool:
    """Whether a watch app of this version is older than the one that goes with this server."""
    return [int(n) for n in re.findall(r"\d+", version)[:3]] < [int(n) for n in WATCH_APP.split(".")]


@dataclass
class Body:
    kind: str = "puck"
    model: str = ""
    haptics: bool = False
    sensors: tuple[str, ...] = ()
    readings: dict = field(default_factory=dict)
    at: float = 0.0   # time.time() of the readings

    def can(self, sensor: str) -> bool:
        return sensor in self.sensors


def _text(value, limit: int = 40) -> str:
    return "".join(ch for ch in str(value) if ch.isprintable())[:limit] if isinstance(value, str) else ""


def clean_readings(raw) -> dict:
    """Only the readings a body may report, each in a sane range: this arrives over the network."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    hr = raw.get("heart_rate")
    if isinstance(hr, (int, float)) and not isinstance(hr, bool) and 25 <= hr <= 250:
        out["heart_rate"] = int(round(hr))
    steps = raw.get("steps_today")
    if isinstance(steps, int) and not isinstance(steps, bool) and 0 <= steps <= 200_000:
        out["steps_today"] = steps
    for flag in ("moving", "on_wrist"):
        if isinstance(raw.get(flag), bool):
            out[flag] = raw[flag]
    if raw.get("activity") in ACTIVITIES:
        out["activity"] = raw["activity"]
    # Read when asked, each in a range a real sensor gives: 300 to 1100 hPa covers a sealed cabin to a
    # deep mine, 0 to 200,000 lux covers a dark room to direct sun, and skin is not ice or an autoclave.
    for metric, low, high in (("pressure_hpa", 300.0, 1100.0), ("light_lux", 0.0, 200_000.0),
                              ("skin_temp_c", 5.0, 50.0), ("cadence_spm", 0.0, 300.0),
                              ("heading_deg", 0.0, 360.0)):
        value = raw.get(metric)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high:
            out[metric] = round(float(value), 1)
    for metric in METRICS:   # how long ago each was taken, for the ones that are there
        age = raw.get(f"{metric}_age_s")
        if metric in out and isinstance(age, (int, float)) and not isinstance(age, bool) and 0 <= age <= 7 * 86400:
            out[f"{metric}_age_s"] = int(age)
    return out


def clean_batch(raw, now: float | None = None) -> list[tuple[float, str, object]]:
    """A batch of readings the watch kept while nobody was talking to Puck (Health Services hands
    it heart rate and steps in the background): (when, metric, value), checked one by one. At most
    BATCH_MAX a batch, none from the future or older than BATCH_DAYS. (A clock that is two minutes slow
    isn't the future: those readings were dropped, and the watch was told they were safe.)"""
    now = time.time() if now is None else now
    out = []
    if not isinstance(raw, list):
        return out
    for entry in raw[:BATCH_MAX]:
        if not isinstance(entry, dict):
            continue
        t, metric = entry.get("t"), entry.get("metric")
        if not isinstance(t, (int, float)) or isinstance(t, bool) or metric not in METRICS:
            continue
        try:
            when = t / 1000.0
        except OverflowError:   # a 400-digit integer is valid JSON
            continue
        if not now - BATCH_DAYS * 86400 <= when <= now + CLOCKS_APART_S:
            continue
        value = clean_readings({metric: entry.get("value")}).get(metric)
        if value is not None:
            out.append((when, metric, value))
    return out


def from_hello(msg: dict) -> Body:
    """The body a hello describes. No "body" (the puck's firmware sends none): the puck."""
    raw = msg.get("body") if isinstance(msg, dict) else None
    if not isinstance(raw, dict):
        return Body()
    kind = raw.get("kind") if raw.get("kind") in KINDS else "puck"
    sensors = raw.get("sensors") if isinstance(raw.get("sensors"), list) else []
    return Body(kind=kind, model=_text(raw.get("model")), haptics=raw.get("haptics") is True,
                sensors=tuple(s for s in sensors if s in SENSORS),
                readings=clean_readings(raw.get("readings")), at=time.time())


# Why the way that was got ready for a tap wasn't the one it took, in the watch's words for it (Way.kt, Start.notTaken)
NOT_TAKEN = {"old": "it was over a minute old", "none": "it had found nothing", "new": "Puck hadn't answered on that Wi-Fi yet",
             "gone": "its network had gone", "wifi": "it wasn't given that Wi-Fi", "failed": "its connection was no good",
             "slow": "it didn't answer in time"}


def start_line(msg: dict) -> str:
    """How long the watch took from the tap to this connection and over which way, as its hello says (app 1.10.0 on), for
    the log and the nightly report (review._THROUGH). From 1.13.0 on also how long before the tap the way had begun to be got
    ready, or why it wasn't that one, and how many were begun since the tap before it, which is what that costs. "" for a hello that
    says nothing of it, or nonsense."""
    raw = msg.get("body") if isinstance(msg, dict) else None
    raw = raw.get("start") if isinstance(raw, dict) else None
    if not isinstance(raw, dict) or raw.get("over") not in ("wifi", "phone"):
        return ""
    ms = [raw.get(k) for k in ("found_ms", "open_ms", "app_ms")]
    if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 120_000 for x in ms[:2]) or ms[0] > ms[1]:
        return ""
    found, opened, app = ms
    by_the_tap = f", the app itself up {app / 1000:.1f} s before" if isinstance(app, int) and not isinstance(app, bool) \
        and 0 <= app <= 120_000 else ""
    before, times = (x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 120_000 else None
                     for x in (raw.get("ready_ms"), raw.get("ready_times")))
    ready = f", got ready {before / 1000:.1f} s before the tap" if before is not None else ""
    why = NOT_TAKEN.get(raw["ready_not"]) if before is None and isinstance(raw.get("ready_not"), str) else None
    made = f"; {times or 'none'} begun since the tap before" + (f", the last not taken: {why}" if why and times else "") if times is not None else ""
    return (f"the watch was through {opened / 1000:.1f} s after the tap: "
            f"over {'Wi-Fi' if raw['over'] == 'wifi' else 'the phone'}, Wi-Fi {'up' if raw.get('wifi_up') is True else 'asleep'} "
            f"({found / 1000:.1f} s to find the way{ready}, {(opened - found) / 1000:.1f} s to open it{by_the_tap}{made})")


def _ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60)} minutes ago"
    hours = round(seconds / 3600)
    return f"{hours} hour{'s' if hours != 1 else ''} ago"


def prompt_line(body: Body) -> str:
    """For the model: which body it speaks through and what it can do. The same for every question from that
    body: it stands at the top of the prompt, which the box has then already read (TiinyBrain.warm). How they
    seem right now changes by the minute and goes with the question (describe_state)."""
    if body.kind == "phone" and body.model == CHAT_PAGE:
        return ("Right now you are answering a question they typed on your Chat page, in a browser: they read your answer "
                "there. You can't use the watch's screen, light or sensors from there.")
    if body.kind == "phone":
        return ("Right now you are answering a typed question, from a Shortcut on their phone or Apple Watch; Siri "
                "reads your answer out. Keep it especially short, with no lists or symbols. You can't use the watch's "
                "screen, light or sensors from there.")
    if body.kind == "watch":
        return (f"Right now you are speaking through their {body.model or 'watch'}, on their wrist: a small "
                "round screen, a small speaker and vibration. Keep answers especially short. The microphone is "
                "off once you have answered, and others may be listening: don't end with a question unless "
                "you can't help without the answer. There is no wake word on the watch: saying \"Hey Puck\" to it does "
                "nothing until they tap you, on its screen or on its tile. Asked why that doesn't work, say so." + _reads(body))
    return ("Right now you are speaking through the puck on their lab bench: a 1.75-inch round "
            "screen with a speaker.")


def _reads(body: Body) -> str:
    """What this watch measures, for the model: it said "I don't have a barometric sensor" to someone wearing one
    (2026-12-21), having never been told. Only what this watch said it has."""
    named = [name for sensor, name in (("heart_rate", "heart rate"), ("steps", "steps"), ("pressure", "air pressure"),
                                       ("skin_temperature", "skin temperature"), ("light", "light"),
                                       ("cadence", "steps a minute"), ("heading", "compass heading")) if body.can(sensor)]
    if not named:
        return ""
    return (f" The watch measures {', '.join(named)}. A value you aren't given here is read when they ask for it by "
            "name: never say you have no such sensor, tell them to ask for it, like \"what's my heart rate?\".")


def describe_state(readings: dict) -> str:
    """What the wrist says about them, as a sentence (only what is known and recent)."""
    bits = []
    if readings.get("on_wrist") is False:
        return "The watch is off their wrist."
    # Never "asleep": someone asleep isn't asking Puck anything. Nor "still": that is the watch's word for
    # neither exercising nor asleep, whatever else they are doing. An age is the time since it changed.
    activity = readings.get("activity") if readings.get("activity_age_s", 0) <= READING_FRESH_S else None
    if activity == "exercising":
        bits.append("they are exercising")
    elif readings.get("moving") is True or activity == "walking":
        bits.append("they are walking")
    elif readings.get("moving") is False:
        bits.append("they are still")
    if isinstance(readings.get("steps_today"), int):
        old = readings.get("steps_today_age_s", 0)
        bits.append(f"{readings['steps_today']:,} steps today"
                    + (f" (counted {_ago(old)})" if old > READING_FRESH_S else ""))
    hr, age = readings.get("heart_rate"), readings.get("heart_rate_age_s")
    if isinstance(hr, int) and (age is None or age < READING_FRESH_S):
        bits.append(f"heart rate {hr}" + (f" ({_ago(age)})" if isinstance(age, int) and age >= 90 else ""))
    return ("From their watch: " + ", ".join(bits) + ".") if bits else ""


# The watch's voice-recognition input has a level Android sets for every device: 90 dB of sound is 2500
# of 32768, -22 dBFS. The app adds 10 dB (PuckClient.MIC_GAIN). Speech at arm's length came in at -40,
# which this makes 62 dB, as it should be; but no meter has checked it, so it is "roughly".
WATCH_DB_AT_FULL_SCALE = 102


def say_room(dbfs: float) -> str:
    """How loud it is around the watch, in the decibels people know."""
    db = max(25, round(dbfs + WATCH_DB_AT_FULL_SCALE))
    like = ("very quiet" if db < 35 else "quiet" if db < 50 else "about as loud as people talking" if db < 65 else
            "noisy" if db < 80 else "very loud")
    return f"Roughly {db} decibels: {like}."


def say_voice(dbfs: float) -> str:
    """How loud *they* were at the watch, in the decibels people know: the level while they were
    speaking (miccheck.speech_levels), on the same rough scale as the room (say_room)."""
    db = max(25, round(dbfs + WATCH_DB_AT_FULL_SCALE))
    like = ("close to a whisper" if db < 48 else "on the quiet side" if db < 58 else
            "an ordinary speaking voice" if db < 72 else "loud" if db < 82 else "very loud")
    return f"Roughly {db} decibels where I am: {like}."


def say_pressure(hpa: float) -> str:
    """The air pressure where the watch is. A watch barometer is good to a couple of hPa and is not a
    weather station, so it is given to the nearest whole one. ~1013 is average at sea level; it reads
    lower the higher you are, which is why the altitude is not guessed at from it."""
    return f"{hpa:.0f} hectopascals, about {hpa * 0.02953:.2f} inches of mercury."


def say_skin_temp(celsius: float) -> str:
    """Skin temperature, which is not body temperature: a wrist runs several degrees cooler than a
    core, and colder still in a cold room. Said as what it is, so it isn't read as a fever."""
    return (f"Your skin is {celsius:.1f} degrees Celsius at the wrist. That's skin, not your core "
            f"temperature, and it follows the room as much as you.")


_POINTS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")


def say_heading(degrees: float) -> str:
    """Which way the watch is pointing. A wrist compass is swung about by the arm it is on and sits
    next to a magnet-rich bench, so the point of it is given before the number."""
    point = _POINTS[int((degrees + 22.5) % 360 // 45)]
    return (f"Facing about {point}, {degrees:.0f} degrees. On a wrist, next to this much metal, "
            f"take that as roughly.")


def say_cadence(spm: float) -> str:
    """Steps a minute, now. Zero is standing still and is worth saying as that."""
    if spm < 1:
        return "You're not walking just now: no steps a minute."
    return f"About {spm:.0f} steps a minute."


def say_on_wrist(on: float) -> str:
    """The off-body sensor, which answers 1 on a wrist and 0 off it."""
    return "I'm on your wrist." if on >= 0.5 else "I'm off your wrist right now."


def say_light(lux: int) -> str:
    """The light where the watch is. Its sensor sits under the glass and nothing has checked it against a
    meter: good for comparing one shelf with another, so "about"."""
    n = lux if lux < 100 else int(round(lux, -1 if lux < 1000 else -2))
    like = ("dark" if lux < 20 else "a dim room" if lux < 150 else "a living room" if lux < 400 else
            "a well-lit bench" if lux < 1000 else "next to a window" if lux < 5000 else
            "shade outdoors" if lux < 20_000 else "sunlight")
    return f"About {n:,} lux: {like if like == 'dark' else 'like ' + like}."


#: How each asked-for reading is said. Filled here, below the wordings it names.
SAY_READING = {"pressure": say_pressure, "skin_temperature": say_skin_temp,
               "light": lambda lux: say_light(int(round(lux))),
               "heading": say_heading, "cadence": say_cadence, "on_wrist": say_on_wrist}


def raw_only(asked: str) -> str:
    """Asked for a sensor whose numbers mean nothing spoken (RAW_ONLY): say what it is used for."""
    for what, use in RAW_ONLY.items():
        # Named as Puck's own: "your accelerometer", "the gyroscope". Without that, "what does an
        # accelerometer measure" -- a question about the world -- became a sentence about the watch.
        if re.search(rf"\b(?:your|the)\s+{what}\b", asked, re.I):
            return RAW_IS_FOR.format(what="an " + what if what[0] in "aeiou" else "a " + what, use=use)
    return ""


def about(body: Body, settings) -> str:
    """"Who are you / what are you running on?" for the body Puck is in."""
    brain = settings.about.split(". ", 1)[1] if ". " in settings.about else ""
    if body.kind == "watch":
        return f"I'm Puck. Right now I'm on your wrist, in your {body.model or 'watch'}. {brain}".strip()
    if body.kind == "phone":
        return f"I'm Puck, answering {'you on my Chat page' if body.model == CHAT_PAGE else 'a Shortcut on your phone'}. {brain}".strip()
    return f"I'm Puck, in the puck on your bench: Puck OS on an ESP32-S3 with a round screen. {brain}".strip()


def say_sensors(body: Body) -> str:
    """What this body can measure: what it reports by itself, what it reads when asked, and the
    instruments it opens. Only what this body actually said it has -- a watch that never reported a
    barometer is not offered one."""
    if body.kind != "watch":
        return "Here I only have microphones. Your watch has the sensors."
    named = {"heart_rate": "heart rate", "steps": "steps", "activity": "whether you're active",
             "on_wrist": "whether I'm on your wrist", "pressure": "air pressure",
             "skin_temperature": "your skin temperature", "cadence": "your steps a minute",
             "heading": "which way you're facing"}
    mine = [name for sensor, name in named.items() if body.can(sensor)]
    mine += ["light in lux", "how loud it is", "the speed of a shaker or a stir plate"]
    return f"I can read {', '.join(mine[:-1])}, and {mine[-1]}. Ask me for any of them."


def never_ours(asked: str) -> str:
    """What they asked for that no app of ours may ever read on this watch ("blood oxygen"), or ""."""
    return next((what for pattern, what in NEVER_OURS if pattern.search(asked)), "")


def say_reading(metric: str, readings: dict, age_s: float | None = None, where: str = "") -> str:
    """A reading, spoken. `where`: from another body ("Your watch read..."), with its age."""
    if metric == "heart_rate" and isinstance(readings.get("heart_rate"), int):
        hr = readings["heart_rate"]
        if where:
            return f"Your watch read {hr} beats a minute, {_ago(age_s or 0)}."
        return f"Your heart rate is {hr} beats a minute."
    if metric == "steps" and isinstance(readings.get("steps_today"), int):
        n = readings["steps_today"]
        if where:
            return f"Your watch counted {n:,} steps today, as of {_ago(age_s or 0)}."
        return f"You've taken {n:,} steps today."
    return ""


class BodyLog:
    """Every reading the bodies report, kept on the server: the latest of each in memory, and a line
    per reading in data/body/YYYY-MM-DD.tsv (the user's choice: continuous logging, local only).

    Two ways in, for two jobs. `record` is what a body says about now (its hello, an answer to
    "what's my heart rate?"): memory only. `record_batch` is the watch's own log, which holds every
    reading including those, each at its own time: that is what goes on disk. They used to share
    one path that skipped anything older than the latest reading, and since the hello comes first,
    nearly every batch was older: of 382 readings sent on the first night, 44 rows were kept and
    not one background heart rate."""

    def __init__(self, folder: Path | None) -> None:
        self.folder = folder
        self.latest: dict[str, tuple[float, object, str]] = {}   # metric -> (when, value, device)
        self._writing = threading.Lock()   # batches are written off the event loop

    def record(self, device: str, readings: dict, when: float | None = None) -> None:
        """What a body reports about now: the latest of each, unless a newer one is known."""
        when = time.time() if when is None else when
        for metric, value in readings.items():
            if not metric.endswith("_age_s"):
                self._seen(device, metric, value, when - readings.get(f"{metric}_age_s", 0))

    def _seen(self, device: str, metric: str, value, taken: float) -> None:
        taken = min(taken, time.time())
        previous = self.latest.get(metric)
        if previous is None or taken > previous[0]:
            self.latest[metric] = (taken, value, device)

    def record_batch(self, device: str, entries: list[tuple[float, str, object]]) -> None:
        """The newest of a batch (clean_batch), for "now". On the event loop; `save` does the disk."""
        for when, metric, value in entries:
            self._seen(device, metric, value, when)

    def save(self, device: str, entries: list[tuple[float, str, object]]) -> bool:
        """Every reading of a batch on disk, in the file of the day it was taken. True once they
        all are: only then may the watch forget them. Safe to repeat (a batch sent again because
        the answer got lost adds nothing). Blocking: run it off the event loop."""
        if self.folder is None:
            return True
        days: dict[str, list[str]] = {}
        for when, metric, value in sorted(entries, key=lambda e: e[0]):
            at = datetime.fromtimestamp(when).astimezone()   # with its offset: one hour a year comes twice
            days.setdefault(f"{at:%Y-%m-%d}", []).append(f"{at:%Y-%m-%d %H:%M:%S%z}\t{device}\t{metric}\t{value}\n")
        try:
            with self._writing:
                self.folder.mkdir(parents=True, exist_ok=True)
                self.folder.chmod(0o700)   # somebody's heart rate: nobody else's business on this machine
                for day, rows in days.items():
                    self._append(self.folder / f"{day}.tsv", rows)
            return True
        except (OSError, UnicodeError) as e:
            log.warning("couldn't log body readings: %s", e)
            return False

    @staticmethod
    def _append(path: Path, rows: list[str]) -> None:
        # (a damaged byte in it must not stop the watch's readings for good)
        kept = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        have = set(kept.splitlines(keepends=True))
        new = [row for row in dict.fromkeys(rows) if row not in have]
        if not new:
            return
        lead = "" if kept else "time\tdevice\tmetric\tvalue\n"
        if kept and not kept.endswith("\n"):
            lead = "\n"   # a write cut short (power, a full disk): don't join onto half a line
        with open(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as f:
            f.write(lead + "".join(new))
            f.flush()
            os.fsync(f.fileno())   # the watch deletes its own copy once it hears they are saved

    def recent(self, now: float | None = None) -> dict:
        """The latest readings still worth saying, in a body's readings format (with ages)."""
        now = time.time() if now is None else now
        out: dict = {}
        for metric, (when, value, _) in self.latest.items():
            age = now - when
            if age > READING_FRESH_S and metric != "steps_today":
                continue
            if metric == "steps_today" and datetime.fromtimestamp(when).date() != datetime.fromtimestamp(now).date():
                continue
            out[metric] = value
            out[f"{metric}_age_s"] = max(0, int(age))
        return out

    def age(self, metric: str, now: float | None = None) -> float | None:
        kept = self.latest.get(metric)
        return None if kept is None else (time.time() if now is None else now) - kept[0]
