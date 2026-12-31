"""What is really working, and how good the Wi-Fi really is.

Puck used to answer both of these from the model, which could only guess: it said "I don't have a
Wi-Fi signal meter" (it does) and "everything's running fine on my end" (it had not looked). Both
answers now come from `self.system.health` on the puck, plus what the server knows about itself.

A fault is only reported when something actually says so. "Everything looks fine" is a claim too,
so it is made only when every check that could have failed has been read and passed; a check that
could not be read is said to be unknown, not fine.
"""

from __future__ import annotations

import logging
import time

from . import swap

log = logging.getLogger(__name__)

# Signal strength in dBm, as a word. From the Wi-Fi driver's own thresholds: four bars down to
# "barely there". -67 dBm is the usual working floor for voice.
SIGNAL = ((-55, "excellent"), (-67, "good"), (-75, "weak"), (-200, "very weak"))


def signal_word(rssi: int) -> str:
    for floor, word in SIGNAL:
        if rssi >= floor:
            return word
    return "very weak"


def say_wifi(health: dict, away: bool = False) -> str:
    """"The Wi-Fi is good: minus 55 dBm on Home Net." """
    network = health.get("network") if isinstance(health.get("network"), dict) else {}
    if not network.get("connected"):
        return "I'm not on Wi-Fi at all right now."
    rssi = network.get("rssi")
    ssid = str(network.get("ssid") or "").strip()
    if not isinstance(rssi, int) or not -120 < rssi < 0:
        return f"I'm on {ssid}, but I can't read the signal strength." if ssid else \
            "I'm on Wi-Fi, but I can't read the signal strength."
    said = f"The Wi-Fi is {signal_word(rssi)}: minus {abs(rssi)} dBm"
    if ssid:
        said += f" on {ssid}"
    said += "."
    if rssi < -75:
        said += " That's low enough to drop out; moving me or the router would help."
    if away:
        said += " I'm away from home, so I'm reaching the server over the internet."
    return said


def faults(health: dict, server: dict | None = None) -> list[str]:
    """Everything that is actually wrong, worst first. Empty when every check passed."""
    found: list[str] = []
    unknown: list[str] = []
    server = server or {}

    mic = health.get("microphone") if isinstance(health.get("microphone"), dict) else None
    if mic is None:
        unknown.append("my microphone")
    elif not mic.get("ok"):
        found.append("my microphone chip isn't answering, so I can't hear you at all")
    elif isinstance(mic.get("address"), int) and isinstance(mic.get("expected_address"), int) \
            and mic["address"] != mic["expected_address"]:
        found.append(f"my microphone chip is answering at address {hex(mic['address'])} instead of "
                     f"{hex(mic['expected_address'])}, from the resistor that came off; it works, "
                     "but that's not how it should be")

    wake = health.get("wake_word") if isinstance(health.get("wake_word"), dict) else None
    if wake is None:
        unknown.append("my wake word")
    elif not wake.get("running") and not wake.get("check_running"):
        found.append("my wake word isn't running, so \"Hey Puck\" won't wake me")

    network = health.get("network") if isinstance(health.get("network"), dict) else {}
    rssi = network.get("rssi")
    if isinstance(rssi, int) and -120 < rssi < -75:
        found.append(f"my Wi-Fi is weak, minus {abs(rssi)} dBm")

    power = health.get("power") if isinstance(health.get("power"), dict) else None
    if health.get("power_error"):
        found.append("my power chip isn't answering")
    elif power and power.get("battery_present") and not power.get("usb_power"):
        level = power.get("level")
        if isinstance(level, int) and level <= 15:
            found.append(f"my battery is down to {level} percent")

    if health.get("crashes_at_boot"):
        found.append(f"I restarted after crashing {health['crashes_at_boot']} times in a row")
    elif str(health.get("reset_reason", "")).lower() in ("panic or exception", "task watchdog",
                                                         "interrupt watchdog", "watchdog"):
        found.append(f"my last restart was a crash ({health['reset_reason']})")
    if health.get("firmware_unconfirmed"):
        found.append("I'm running a new build that hasn't confirmed itself yet")

    memory = health.get("memory") if isinstance(health.get("memory"), dict) else {}
    low = memory.get("sram_low_kb")
    if isinstance(low, int) and low < 12:
        found.append(f"my memory got down to {low} kilobytes free, which is tight")

    theirs, unsure = _server_faults(server)
    found += theirs
    unknown += unsure

    return found + _unchecked(unknown)


def _unchecked(unknown: list[str]) -> list[str]:
    """What couldn't be told is said, whatever else is wrong. (With one fault found it wasn't mentioned any more, and
    passed for fine: a review, 2026-12-22.)"""
    return ["I couldn't check " + ", ".join(unknown)] if unknown else []


def _server_faults(server: dict) -> tuple[list[str], list[str]]:
    """The server's own side (the brain, the voice, the ears): what is wrong, what couldn't be told."""
    found: list[str] = []
    unknown: list[str] = []
    # Where the brain runs: the Tiiny box, or "the model server" on any other machine (tiiny_brain.where).
    where = server.get("brain_where") if isinstance(server.get("brain_where"), str) else ""
    lent = str(server.get("brain_lent") or "")
    for what, ok in ((f"my brain on {where or 'the Tiiny box'}", server.get("brain")),
                     ("my speech recognition", server.get("stt")),
                     ("my voice", server.get("tts"))):
        if lent and what.startswith("my brain"):
            found.append(f"my brain is {lent}")
        elif ok is False:
            # Why, where the server knows it: a box whose memory somebody else's model has taken is not the
            # same trouble as a box that is away, and only one of them can be mended from here (boxcheck.py).
            why = str(server.get("brain_why") or "") if what.startswith("my brain") else ""
            found.append(f"{what} isn't working: {why}" if why else f"{what} isn't working")
        elif ok is None:
            unknown.append(what)
    if server.get("hearing"):
        found.append("my better hearing, Cohere, isn't running, so I'm on my backup, Parakeet, and may "
                     "misunderstand you more")
    return found, unknown


def say_server_health(server: dict) -> str:
    """"Is anything not working?" asked on the watch, which has no self.system.health to read: the
    half that is the same for every body, and a word that the watch itself wasn't checked."""
    found, unknown = _server_faults(server)
    found += _unchecked(unknown)
    if not found:
        return "My brain, my hearing and my voice are all working. I can't check the watch itself."
    return _say_problems(found)


def _say_problems(problems: list[str]) -> str:
    if len(problems) == 1:
        return f"One thing: {problems[0]}."
    first = problems[0][0].upper() + problems[0][1:]   # it starts a sentence when spoken
    said = f"{len(problems)} things. {'; '.join([first] + problems[1:3])}."
    if len(problems) > 3:
        said += f" And {len(problems) - 3} more."
    return said


def say_health(health: dict | None, server: dict | None = None) -> str:
    """What to say to "is anything not working?"."""
    if not isinstance(health, dict) or not health:
        return "I couldn't read my own status just now, so I can't honestly say."
    problems = faults(health, server)
    if not problems:
        up = health.get("uptime_s")
        # (faults() has seen the microphone and the wake word; the rest is named only if the puck told of it)
        read = ["microphone", "wake word"] + [name for name, key in (("Wi-Fi", "network"), ("power", "power"),
                                                                     ("memory", "memory")) if health.get(key)]
        said = f"Everything I can check is working: {', '.join(read[:-1])} and {read[-1]}."
        if isinstance(up, (int, float)) and up > 0:
            said += f" I've been up {say_uptime(up)}."
        return said
    return _say_problems(problems)


def say_uptime(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} seconds"
    minutes = seconds // 60
    if minutes < 90:
        return f"{minutes} minutes"
    hours = minutes / 60
    if hours < 48:
        return f"{hours:.0f} hours" if abs(hours - round(hours)) < 0.25 else f"{hours:.1f} hours"
    return f"{hours / 24:.0f} days"


FAILED_S = 120.0   # a failure is said for this long, if nothing has worked since
HUNG_S = 5.0       # a request the brain has let wait this long says nothing of whether it works


def _brain_works(brain) -> bool | None:
    """What the brain last did: answered (True), or failed (False, for FAILED_S). None when nobody can say: it hasn't
    been asked anything yet, or takes what it is asked and says nothing. (A model server that never answered was "My
    brain is working", and one failure as the watch connected was "isn't working" for two minutes, through good answers
    since: a review, 2026-12-22.)"""
    if brain is None:
        return None
    if not hasattr(brain, "last_worked_at"):   # (a brain that keeps no such marks: nothing is known against it)
        return True
    now, worked, failed = time.monotonic(), brain.last_worked_at, getattr(brain, "last_failure_at", None)
    if failed is not None and (worked is None or worked < failed):
        return False if now - failed < FAILED_S else None
    waiting = getattr(brain, "waiting_since", None)
    return None if worked is None or waiting is not None and now - waiting >= HUNG_S else True


def server_checks(ctx) -> dict:
    """What the server knows about its own parts, for faults(): True, False, or None when it
    can't be told from here."""
    checks: dict[str, bool | None] = {}
    brain = getattr(ctx, "brain", None)
    checks["brain"] = _brain_works(brain)
    checks["brain_why"] = getattr(brain, "brain_fault", "") if checks.get("brain") is False else ""
    checks["brain_where"] = getattr(brain, "where", "") if isinstance(getattr(brain, "where", None), str) else ""
    checks["brain_lent"] = swap.trouble() if getattr(brain, "on_box", False) else ""   # (swap.py: no fault, and said as what it is)
    checks["stt"] = checks["tts"] = True if getattr(ctx, "voice_ready", None) else None   # (None: they may be on their way)
    if getattr(ctx, "voice_error", None):
        checks["stt"] = checks["tts"] = False
    checks["hearing"] = bool(getattr(getattr(ctx, "stt", None), "trouble", None))   # cohere.py: on Parakeet alone
    return checks
