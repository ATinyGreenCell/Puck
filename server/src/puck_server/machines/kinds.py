"""What kinds of machine Puck knows: one record for each, declared by the module that drives it.

A new kind of machine is a module beside this one with a KINDS of its own, and its name in DRIVERS below. Nothing else
in Puck has to hear of it: what it answers to, what can be asked of it out loud and what is said before it is done, what
Puck says it can do there, how it is enrolled and what the dashboard's tab for it offers all come from its record.
PUCKIFY.md (at the top of the repository) goes through it step by step, and skeleton.py is one to copy.

(Until 2026-12-23 all this was in a dozen tables of machines/__init__.py, one line for each kind in every one of them.)
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

log = logging.getLogger(__name__)

DRIVERS = ("instruments", "nanodrop", "simpliamp", "puckos", "computers")   # the modules here that drive machines

# "The second sample" (the group (?P<nth>...) in a form: machines._sample).
NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth")


def _none(name: str) -> list[tuple[str, str]]:
    return []


@dataclass(frozen=True)
class Kind:
    id: str                               # "nanodrop": in machines.json, and after --kind
    said: str                             # "Nanny is your NanoDrop": what it is, to its owner
    adapter: object                       # drives it: status(m, secret), and act(m, secret, action) where it can act
    #                                       (and act(..., sample="sample 2") where a form of its own has a `called`)
    names: tuple[str, ...] = ()           # it answers to these too, as the only one of its kind ("the spectrophotometer")
    parts: tuple[str, ...] = ()           # what of it can be warm: "how hot is the lid?" is about the one machine that has one
    what: str = ""                        # what it is in plain words, for the model, which hears of "the pcr" (handback.py)
    # What Puck says it can do with one (machines.can_say), after "I can"; and what it says it never does
    reads: str = "check how it is"
    acts: str = ""
    starts: str = ""                      # (a printer's prints: prints.py. The protocols kept on an instrument: runs.py)
    never: str = ""
    more: str = ""                        # ...and a sentence or two when it is asked about by itself: how it is used, what else
    # Its acts out loud. forms(name): (pattern, act) pairs, the name in the pattern as it is heard, lower case. bare: the
    # same without any name, for when it is the only one of its kind. A group (?P<called>...) in one is the number or the
    # letter of the sample, and (?P<nth>...) which one it is (NTH, "12th"). says: what is said before an act is done, and how it
    # is offered when the machine's name was heard wrong ("Did you want me to ..."): {"blank": ("Blanking {}.", "blank {}")}.
    forms: Callable[[str], list[tuple[str, str]]] = _none
    bare: tuple[tuple[str, str], ...] = ()
    says: dict[str, tuple[str, str]] = field(default_factory=dict)
    its_words: str = "(?!)"               # a sentence with one of these words is about an act it does have, so that Puck
    #                                       doesn't say it can't ("Home the OT-2": it can't)
    # Enrolling one (tools/puck machines add)
    address: str = ""                     # what its address looks like, for the one enrolling it; "" for one without
    usb: str = ""                         # "2457:1002": what it is on USB, plugged into a Puck stick or into Puck's box
    port: int = 0                         # the TCP port it answers at, over Ethernet or the home network (wire.py)
    secret: str = ""                      # what lets Puck in, in words, where it wants something for that: "its access
    #                                       code". It is asked for once, and is key["token"] in a driver's act and panel
    # The dashboard's tab for it, if it has one: "module:NAME" of a panel.Panel, looked up when it is first wanted
    panel: str = ""
    # How the emergency stop has it stand still, if it moves: "module:NAME" of a halts.Line, looked up the same way.
    # A kind without one is left alone by a freeze, and isn't spoken of in one.
    halts: str = ""

    @property
    def has_panel(self) -> bool:
        return bool(self.panel)


@lru_cache(maxsize=1)
def known_kinds() -> dict[str, Kind]:
    """Every kind, by its id. Loaded when it is first asked for: a driver's module needs machines/__init__.py whole."""
    found: dict[str, Kind] = {}
    for name in DRIVERS:
        try:
            its = importlib.import_module(f"{__package__}.{name}").KINDS
        except Exception:  # noqa: BLE001 -- (one that doesn't load is its own machines' trouble: with it Puck couldn't
            log.exception("the driver %s can't be used", name)   # say what time it is any more)
            continue
        for kind in its:
            if kind.id in found:
                raise ValueError(f"two kinds of machine are called {kind.id!r}")
            found[kind.id] = kind
    return found


def kind_of(kind: str) -> Kind | None:
    return known_kinds().get(kind)


def panel_of(kind: str):
    """The panel of this kind (panel.Panel), or None."""
    k = kind_of(kind)
    return _named(k.panel) if k is not None else None


def halts_of(kind: str):
    """How this kind is held in an emergency (a halts.Line), or None: nothing on it moves."""
    k = kind_of(kind)
    return _named(k.halts) if k is not None else None


def _named(what: str):
    """"module:NAME" of the modules here."""
    if not what:
        return None
    module, _, name = what.partition(":")
    return getattr(importlib.import_module(f"{__package__}.{module}"), name)
