"""Where Puck runs, what it can reach from here, what it can't, and what of it is on the box's NPU: Puck describing
itself from the same facts that decide what it does (situation.py), never from a sentence written once and left to
go stale. The first of Puck's skills, and an example of one: a file of patterns, a few examples and a run().

"Where are you?", "where do you live?" and "where are you based?" stay the place on the map (commands: location, and
meant.py's guess), and "what are you connected to?" the network (about_net): these are about the machine. (The review
of 2026-12-20 found the first draft taking all four.)
"""

from puck_server import abilities
from puck_server.situation import listed
from puck_server.skills import Skill, registry

_YOU = r"(?:you|puck)"
_ARE_YOU = r"(?:are you|you are|you'?re|is puck)"
_NPU = r"(?:npu|n\.? ?p\.? ?u\.?|neural (?:processing unit|processor|engine))"
_HERE = r"(?: from here| here| from (?:my |the |your )?(?:watch|wrist|phone|puck))?"

WHERE = (
    rf"where {_ARE_YOU} (?:running|hosted|running from|running on)(?: from| on)?",
    rf"where (?:do|does) {_YOU} run(?: from)?",
    r"where(?:'?s| is) (?:your|puck'?s) (?:brain|mind|server|computer)",
    rf"(?:what|which) (?:machine|computer|box|server|device) {_ARE_YOU} (?:running |living )?on",
    rf"(?:are you|is puck) (?:running |living )?on (?:the |my |your )?(?:tiiny|tiny|tinny)(?: box)?",
)
REACH = (
    rf"what (?:can|could) {_YOU} (?:reach|access|get to){_HERE}",
    rf"what you can (?:reach|access|get to){_HERE}",
    rf"what (?:do|does) {_YOU} have access to{_HERE}",
    r"what (?:have you got|you have|you've got) access to",
    rf"what (?:machines|computers|devices|systems) (?:can|could) {_YOU} (?:reach|access|get to)",
    r"(?:(?:can|could) you )?reach (?:any )?other (?:machines|computers)",   # ("can you" is gone by the time: plain)
)
LIMITS = (
    rf"what (?:can'?t|cannot|can not) {_YOU} do{_HERE}",
    rf"what can {_YOU} not do{_HERE}",
    rf"what (?:you can'?t|you cannot) do{_HERE}",
    r"what(?: are|'re) your (?:limits|limitations)(?: here)?",
    rf"what (?:can'?t|cannot) {_YOU} (?:reach|access){_HERE}",
    r"what (?:don'?t|do not) you have access to",
    r"what(?:'?s| is) out of (?:your )?reach",
)
NPU = (
    rf"what(?:'?s| is| are) (?:running |loaded )?(?:on|in) (?:your|the|my) (?:box'?s |tiiny'?s |tiny'?s )?{_NPU}",
    rf"what (?:are you|is puck|do you) (?:running|run|using|use) on (?:your|the|my) (?:box'?s )?{_NPU}",
    rf"what of you (?:runs|is) on (?:your|the) (?:box'?s )?{_NPU}",
    r"what(?:'?s| is) (?:loaded|running) on (?:the|your|my) (?:tiiny |tiny )?box",
    rf"(?:do|does) {_YOU} (?:run|use) (?:the|your) {_NPU}",
)


def _named(name: str, patterns: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(f"(?P<{name}>{p})" for p in patterns)


PHONE_CANT = ("Typed through a Shortcut, I can't use a screen, a light, a speaker, a microphone or a sensor: those need "
              "your watch or the bench puck in front of you.")


def _limits(sit) -> list[str]:
    lines = []
    if sit.body in ("watch", "puck"):
        lines.append(abilities.differences(sit.body == "watch")[1])   # "Only on the bench can I ..."
    elif sit.body == "phone":
        lines.append(PHONE_CANT)
    for skill, why in registry().not_here(sit)[:2]:
        lines.append(f"I can't {skill.said} from here. {why}")
    if not sit.web:
        lines.append("My web lookups are switched off.")
    if not sit.machines:
        lines.append(("And I" if lines else "I") + " can't reach any other machine: none is enrolled yet.")
    return lines


def _npu(sit) -> list[str]:
    parts = list(sit.npu)
    brain = "my brain" in parts
    others = [p for p in parts if p != "my brain"]
    if not parts:
        return ["Nothing of mine runs on the Tiiny box's NPU right now." if sit.on_box else
                f"Nothing of mine runs on the Tiiny box's NPU here: I'm on {sit.machine}."]
    if brain:
        line = (f"My brain, {sit.model}, runs on" if sit.model else "My brain runs on") + \
            (" the box's NPU" if sit.on_box else " your Tiiny box's NPU")
        line += f", and so {'does' if len(others) == 1 else 'do'} {listed(others)}." if others else "."
    else:
        said = listed(others)
        line = f"{said[0].upper()}{said[1:]} {'runs' if len(others) == 1 else 'run'} on the box's NPU."
    lines = [line]
    if sit.brain_trouble:
        lines.append(f"My brain isn't answering right now: {sit.brain_trouble}.")
    return lines


async def run(ask):
    sit = ask.situation
    which = next(iter(ask.slots), "where")
    if which == "reach":
        return sit.reach()
    if which == "limits":
        return _limits(sit)
    if which == "npu":
        return _npu(sit)
    return sit.where()


SKILL = Skill(
    name="whereabouts",
    said="say where I'm running, what I can reach from here and what I can't",
    examples=("where are you running", "which machine are you on", "what can you reach", "can you reach other machines",
              "what can't you do from here", "what are your limits", "what's on your NPU"),
    patterns=(*_named("where", WHERE), *_named("reach", REACH), *_named("limits", LIMITS), *_named("npu", NPU)),
    run=run,
)
