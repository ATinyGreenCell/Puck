"""Where Puck is, what it runs on and what it can reach, as one record: what it says about itself and what it lets
itself do are read from the same facts, so the two can't drift apart.

They had. Two days after Puck moved to the Tiiny box, "how are you connected?" still answered that it reached
the old server (found 2026-12-20): the sentence was written by hand when that server was the only machine, and nothing tied it
to where Puck really ran. Here every fact is read when it is needed, from what the server already knows: its
settings, what the box last said about Puck's brain, the home-network check, and the body that is asking and how it
came in. Nothing here goes on the network to find out.

Said aloud by the whereabouts skill (skills/whereabouts.py):

    where are you running?          the machine, the brain, the network, the body asking
    what can you reach?             the web, the notebook, the body's sensors, the NPU, other machines
    what can't you do from here?    what this body can't, and every skill whose needs fail here

And the same record gates every skill (skills: Skill.needs): one that needs the web, the watch or the box's model is
refused here with the reason `Situation.lacks` gives, never tried and failed.
"""

from __future__ import annotations

import logging
import re
import socket
from dataclasses import dataclass

from . import homenet, swap
from .bodies import CHAT_PAGE
from .config import spoken_model

log = logging.getLogger(__name__)

# What a skill may say it needs (Skill.needs). A need not listed here is refused: an ability whose need Puck can't
# check is not one it can promise.
NEEDS = {
    "brain": "the box's model answering",
    "web": "web lookups switched on",
    "watch": "your watch",
    "puck": "the bench puck",
    "home": "being at home, not reaching me from away",
}
PREFIXED = {   # needs with a name after the colon
    "sensor": "a sensor the asking body has: sensor:light",
    "machine": "an enrolled machine, by name: machine:laptop",
}
BODY_SAID = {"watch": "your watch", "puck": "the bench puck", "phone": "a Siri Shortcut"}
SENSOR_SAID = {"heart_rate": "your heart rate", "steps": "your steps", "pressure": "the air pressure",
               "light": "the light level", "skin_temperature": "your skin temperature", "cadence": "your step cadence",
               "heading": "which way you're facing"}


def need_ok(need: str) -> bool:
    """Is this a need Puck knows how to check?"""
    kind, _, name = need.partition(":")
    if not name:
        return need in NEEDS
    return kind in PREFIXED and re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", name) is not None


def _short_model(name: str) -> str:
    """"Qwen 4, the 35B A3B model" -> "Qwen 4": the full name is for "what model are you running", not every answer."""
    return spoken_model(name).split(", the ", 1)[0] if name else ""


def _host() -> str:
    """This machine's own name, as it can be said ("labpc"), or ''."""
    try:
        name = socket.gethostname().split(".")[0]
    except OSError:
        return ""
    return name if re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,30}", name or "") else ""


@dataclass(frozen=True)
class Situation:
    machine: str = "this computer"   # where the server runs, as said
    on_box: bool = False             # the server runs on the Tiiny box itself
    model: str = ""                  # the brain, as said: "Qwen 4"
    model_where: str = ""            # "on its NPU", "on your Tiiny box", "on your own computer", "over the internet"
    brain_trouble: str = ""          # what is wrong with the brain right now, in Puck's words ("" = nothing known)
    brain_asks: bool = True          # the brain can be asked a question on a skill's behalf (TiinyBrain.one_off)
    npu: tuple[str, ...] = ()        # what of Puck runs on the box's NPU: "my brain", "my voice", "my ear's encoder"
    home: bool = True                # the server is on a home network (homenet.py)
    web: bool = True                 # web lookups are on
    body: str = "puck"               # the body asking: "puck", "watch", "phone"
    body_model: str = ""             # "Pixel Watch 4"
    away: bool = False               # that body came in from away, through Tailscale Funnel (never known for a Shortcut)
    paired: bool = False             # that body is paired: it opened with its own key
    sensors: tuple[str, ...] = ()    # what that body says it has
    machines: tuple[str, ...] = ()   # other machines Puck may reach, as said: "Jacques", "the Prusa" (machines/)
    machine_ids: tuple[str, ...] = ()   # the same, as a skill's needs name them: machine:jacques

    # ---- gating ----

    def lacks(self, needs) -> str:
        """'' when every need holds here, otherwise why not, as Puck says it."""
        for need in needs:
            kind, _, name = need.partition(":")
            if not need_ok(need):
                return "I can't tell whether I can do that from here, so I won't try."
            if need == "brain" and self.brain_trouble:
                return f"I can't do that right now: {self.brain_trouble}."
            if need == "brain" and not self.brain_asks:
                return "That needs a brain I can ask on its behalf, and the one I'm thinking with here can't be."
            if need == "web" and not self.web:
                return "That needs the web, and my web lookups are switched off."
            if need in ("watch", "puck") and self.body != need:
                return f"That needs {BODY_SAID[need]}. You're asking through {self.body_said('this')}."
            if need == "home" and self.body == "phone":
                return f"That only works at home, and from {'here' if self.on_a_page else 'a Shortcut'} I can't tell where you are."
            if need == "home" and (self.away or not self.home):
                return "That only works at home, and you're reaching me from away." if self.away else \
                    "That only works on a home network, and this isn't one."
            if kind == "sensor" and name not in self.sensors:
                return f"That needs a {name.replace('_', ' ')} sensor, and {BODY_SAID.get(self.body, 'this body')} " \
                       "hasn't told me it has one."
            if kind == "machine" and name not in self.machine_ids:
                return f"That needs {name}, and I can't reach it: it isn't enrolled."
        return ""

    # ---- what Puck says ----

    @property
    def on_a_page(self) -> bool:
        """Typed on the dashboard's Chat page, not into a Shortcut."""
        return self.body == "phone" and self.body_model == CHAT_PAGE

    def body_said(self, otherwise: str) -> str:
        return "my Chat page" if self.on_a_page else BODY_SAID.get(self.body, otherwise)

    def where(self) -> list[str]:
        """"Where are you running?": the machine and the brain, then the body asking and how it reaches Puck."""
        thinking = f"thinking with {self.model}" + (f" {self.model_where}" if self.model_where else "") \
            if self.model else ""
        at = "" if self.home else ", on a network I don't know as home, so I'm keeping quiet on it"
        first = f"I'm running on {self.machine}{at}" + (f", {thinking}" if thinking else "") + "."
        lines = [first[0].upper() + first[1:]]
        if self.brain_trouble:
            lines.append(f"My brain isn't answering right now: {self.brain_trouble}.")
        lines.append(self.how_you_reach_me())
        return lines

    def how_you_reach_me(self) -> str:
        body = self.body_said("this device")
        if self.body == "phone":   # (which door a Shortcut came in by isn't known here: nothing is claimed about it)
            return f"You're asking through {body}."
        if self.away:
            return f"You're talking to me through {body}, over the internet, through Tailscale Funnel."
        if not self.home:
            return f"You're talking to me through {body}, over this network."
        return f"You're talking to me through {body}, over your home network."

    def connection(self, ssid: str = "") -> str:
        """"How are you connected?", for the body asking: which network it is on, and how it reaches the machine Puck
        runs on. (This sentence named the old server for two days after Puck had left it.)"""
        machine = self.machine
        lan = "your home network" if self.home else "this network, which I don't know as home"
        if self.body == "phone":
            return f"You're asking through {self.body_said('this')}, and I'm on {machine}."
        if self.body == "watch":
            if self.away:
                return (f"I'm on your wrist, and I reach {machine} over the internet, through Tailscale Funnel: "
                        "encrypted, and only with my own key.")
            return f"I'm on your wrist, talking to {machine} directly over {lan}."
        on = f"on the Wi-Fi network {ssid}" if ssid else "on Wi-Fi"
        if self.away:
            return (f"I'm {on}, away from home, so I reach {machine} over the internet, through Tailscale Funnel: "
                    "encrypted, and only with my own key.")
        return f"I'm {on}, talking to {machine} directly over {lan}."

    def reach(self, notebook: bool = True) -> list[str]:
        """"What can you reach?": what Puck can get at from here, then what it can't."""
        can = []
        if self.web:
            can.append("search the web")
        if notebook:
            can.append("read and write your lab notebook")
        lines = [f"From here I can {listed(can)}." if can else "From here I can only talk."]
        sensors = [SENSOR_SAID[s] for s in self.sensors if s in SENSOR_SAID]
        if self.body == "watch" and sensors:
            lines.append(f"On your wrist I can read {listed(sensors[:5])}.")
        if self.machines:
            lines.append(f"I can also reach {listed(list(self.machines))}.")
        else:
            lines.append("I can't reach any other machine: none is enrolled yet.")
        if not self.web:
            lines.append("My web lookups are switched off.")
        return lines


def listed(items: list[str]) -> str:
    """["a", "b", "c"] -> "a, b and c", as it is said."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return items[0] if items else ""
    return ", ".join(items[:-1]) + " and " + items[-1]


# ---- reading it off the running server ----

def _npu_parts(ctx) -> tuple[str, ...]:
    """What of Puck runs on the Tiiny box's NPU right now, as far as the server can tell for certain."""
    settings = getattr(ctx, "settings", None)
    parts = []
    if settings is not None and getattr(settings, "brain", "tiiny") != "claude" and getattr(settings, "on_tiiny", False):
        parts.append("my brain")
    stt = getattr(ctx, "stt", None)
    command = " ".join(getattr(stt, "command", None) or [])
    if type(stt).__name__ == "CohereSTT" and getattr(stt, "worker", None) is not None and "cohere_box_worker" in command:
        parts.append("my ear's encoder")
    voice = getattr(getattr(getattr(ctx, "tts", None), "kokoro", None), "sess", None)
    if type(voice).__name__ == "NpuVoice" and getattr(voice, "worker", None) is not None:
        parts.append("my voice")   # (its worker gone, the processor speaks: not the NPU)
    return tuple(parts)


def _brain(ctx) -> tuple[str, str, str]:
    """(model said, where it runs said, what is wrong with it now)."""
    settings = getattr(ctx, "settings", None)
    brain = getattr(ctx, "brain", None)
    trouble = str(getattr(brain, "brain_fault", "") or "")
    if getattr(brain, "on_box", False) and (lent := swap.trouble()):
        trouble = f"my brain is {lent}"
    if settings is None:
        return "", "", trouble
    if getattr(settings, "brain", "tiiny") == "claude":
        return _short_model(getattr(settings, "model", "")) or "Claude", "over the internet", trouble
    model = _short_model(getattr(settings, "tiiny_model", ""))
    if getattr(settings, "on_tiiny", False):
        where = "on its NPU" if homenet.on_the_box() else "on your Tiiny box"
    else:
        where = "on your own computer"
    return model, where, trouble


def of(session) -> Situation:
    """The situation of the body this session talks to, now. Never raises: a fact that can't be read is left at its
    plainest (no NPU, no sensors, not paired), so Puck says less, never more."""
    ctx = getattr(session, "ctx", None)
    settings = getattr(ctx, "settings", None)
    try:
        model, model_where, trouble = _brain(ctx)
    except Exception:  # noqa: BLE001
        log.exception("couldn't read what the brain is")
        model, model_where, trouble = "", "", ""
    asks = callable(getattr(getattr(ctx, "brain", None), "one_off", None))
    try:
        npu = _npu_parts(ctx)
    except Exception:  # noqa: BLE001
        log.exception("couldn't read what runs on the NPU")
        npu = ()
    body = getattr(session, "body", None)
    kind = getattr(body, "kind", "puck") or "puck"
    device = str(getattr(session, "device_id", "") or "")
    away_keys = getattr(ctx, "away", None)
    try:
        paired = bool(device) and away_keys is not None and away_keys.key_for(device.strip().lower()) is not None
    except Exception:  # noqa: BLE001
        paired = False
    on_box = homenet.on_the_box()
    return Situation(
        machine="your Tiiny box" if on_box else (_host() or "this computer"),
        on_box=on_box,
        model=model, model_where=model_where, brain_trouble=trouble, brain_asks=asks, npu=npu,
        home=bool(getattr(ctx, "at_home", True)),
        web=(settings is None or bool(getattr(settings, "lookups", True)))
        and getattr(getattr(ctx, "brain", None), "web", None) is not None,
        body=kind if kind in BODY_SAID else "puck",
        body_model=str(getattr(body, "model", "") or ""),
        away=kind != "phone" and (getattr(session, "links", None) is not None or bool(getattr(session, "via", ""))),
        paired=paired,
        sensors=tuple(getattr(body, "sensors", ()) or ()),
        **_machines(),
    )


def _machines() -> dict:
    """The machines enrolled (machines/), as said and by id; none when they can't be read."""
    try:
        from . import machines
        known = machines.read()
    except Exception:  # noqa: BLE001 -- a machines file in trouble is no reason to fail a sentence about Puck
        log.exception("couldn't read the enrolled machines")
        known = []
    return {"machines": tuple(m.called for m in known), "machine_ids": tuple(m.id for m in known)}


def kinds_of_need() -> list[str]:
    """Every need, for `tools/puck skills needs` and the skill authors' docs."""
    return [*NEEDS, *(f"{k}:NAME" for k in PREFIXED)]

