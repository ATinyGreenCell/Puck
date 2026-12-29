"""The Applied Biosystems SimpliAmp thermal cycler (and its ProFlex/ATC relatives), over the SCPI-like language it speaks
on TLS port 7443. PUCKIFY.md's sheet has the facts; what is known was learned from the machine's own built-in help and
from PyLabRobot (MIT) and qslib (EUPL: read, not copied).

What this driver owes the machine (PUCKIFY.md):
- **It is asked what it is first.** The greeting names the product, and TBC:BID? the block; neither is taken on faith.
- **A run goes on without Puck.** The power can go at any moment of a run of hours. So a run, once started, is the
  machine's own: Puck never sends anything it would have to send in the middle, keeps no `last` for its stick to send,
  and reads how a run stands afresh each time rather than trusting what it last saw.
- **Controller is held for one act and no longer.** Reads take Observer; an act takes Controller for that one act, then
  the connection is closed. A Controller connection that hangs blocks the instrument's own software until it restarts,
  so every connection is opened for one thing and closed.
- **Only a fixed set of commands is ever sent** (ALLOWED). Anything that writes its settings, calibration, serial or
  secret, or cuts its power, has no method here and so can't be sent by mistake.
- **A preheat (an indefinite hold) persists, and is never silently left.** The block held hot outside a run is reported
  as holding at every look, on the tab and out loud, so it is never forgotten; Puck does not switch it off by itself.
- **What nobody can know is said as that.** A connection that drops after an act was sent is neither a yes nor a no.

The login secret is never in this code nor in the public repository: it is enrolled once (machines.set_secret) and is
key["token"] here, the key of the challenge HMAC. How it is formed for a given instrument is kept with Puck's private
tools, not here.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from . import Machine, Reading, health, panel
from .kinds import Kind
from .panel import Control, Field, Live
from .wire import Gone, Timeout, Wire, WireError, connect

log = logging.getLogger(__name__)

PORT = 7443
BLOCK = 1                        # the SimpliAmp has one block: its commands are TBC1 (block_id + 1)
PRODUCTS = ("SimpliAmp", "ProFlex", "ATC", "VeritiPro")     # what the greeting may name for a machine this speaks to
COLDEST, HOTTEST = 4.0, 100.0    # the block's range, °C
COVER_COLDEST, COVER_HOTTEST = 30.0, 110.0
COVER_IDLE = 105.0               # a cover left enabled idles here (Thermo's default)
BLOCK_OFF = 25.0                 # where a deactivated block is told to sit
LOGIN_S = 15.0                   # a small machine is slow over TLS and a stick: the handshake and login get this long
ASK_S = 8.0

# Every command head this driver may ever send. Nothing writes settings, calibration, the serial or the secret, cuts
# power, or touches another instrument's files. A command with no method here can't be sent by mistake (PUCKIFY.md).
ALLOWED = frozenset((
    "CHALlenge?", "AUTHentication", "AUTHentication?", "ACCess", "ACCess?", "QUIT",
    "SYSTem:PRODuct?", "SYSTem:VERSion?", "TBC:BID?", "TBC:BlockPresence?",
    f"TBC{BLOCK}:TBC:BlockTemperatures?", f"TBC{BLOCK}:TBC:CoverTemperatures?", f"TBC{BLOCK}:TBC:SampleTemperatures?",
    f"TBC{BLOCK}:RUNTitle?", f"TBC{BLOCK}:RunProgress?", f"TBC{BLOCK}:OPeration?", f"TBC{BLOCK}:RUNMode?",
    f"TBC{BLOCK}:ELApsedTime?", f"TBC{BLOCK}:REMainingTime?", f"TBC{BLOCK}:ESTimatedTime?",
    f"TBC{BLOCK}:STAGe?", f"TBC{BLOCK}:STEP?", f"TBC{BLOCK}:CYCLe?", f"TBC{BLOCK}:PROTocol?", f"TBC{BLOCK}:POWer?",
    f"TBC{BLOCK}:BLOCK?", f"TBC{BLOCK}:COVER?",
    f"TBC{BLOCK}:BLOCK", f"TBC{BLOCK}:COVER", f"TBC{BLOCK}:CoverRAMP",
    f"TBC{BLOCK}:PROTocol", f"TBC{BLOCK}:RunProtocol", f"TBC{BLOCK}:CONTinue", f"TBC{BLOCK}:AbortRun",
    "RUNS:NEW",
    "DOCument:NEW",                                # creates the report the self-tests write into (read back as pass/fail)
    *[f"TBC:{x}" for x in ("TestVoltageMonitor", "TestSensoRs", "TestFaultSensors", "TestNvramKeys", "TestTempSensor")],
))

# Read-only diagnostic queries this driver may send: the system, block-controller, board, driver, sensor and zone trees.
# A query can't change the machine, and every head is built here, never from anyone's words.
_DIAG_QUERY = re.compile(
    r"(SYSTem(:SETTing|:WIrelessFIdelity)?|TBC\d*(:TBC)?(:Board\d+)?(:(Driver|Sensor|Zone)\d+)?):[A-Za-z0-9_+-]+\?")


def _diag_query(head: str) -> bool:
    return bool(_DIAG_QUERY.fullmatch(head))


# The non-heating self-tests the machine runs per board (block stays put; confirmed live 2026-12-28). The heating and
# cycling tests (TestCoverPerformance, TBCDiagnosticsTest, ThermalProtocolTest, CYCTest, HCPerformanceTest, SystemTESt)
# are deliberately not offered.
SAFE_SELF_TESTS = ("TestVoltageMonitor", "TestSensoRs", "TestFaultSensors", "TestNvramKeys", "TestTempSensor")

# What a full snapshot reads. System and whole-block-controller fields, then per board.
_SYSTEM_FIELDS = ("VERSion", "BUILD", "HDD", "MEMory", "OperatingSystem", "DATeTime", "PRODuct", "USeableSPace", "TimeZONe")
_TBC_FIELDS = ("BID", "BlockCount", "BoaRDCount", "BootVersion", "FirmwareVersion", "HardwareVersion", "SerialNumber")
_CONTROLLER_FIELDS = ("BlockTemperatures", "CoverTemperatures", "SampleTemperatures", "HeatSinkTemperatures",
                      "CoverCurrent", "FanCurrent", "EdgeHeaterCurrent", "TECCurrent", "TECVoltage",
                      "Input3VREADing", "Input5VREADing", "Input12VREADing", "Input24VREADing",
                      "OverCurrentFaults", "OverVoltageFaults", "CoverOverTemperatureFaults", "BlockOverTemperatureFaults",
                      "LifeCycleCount", "LifeDegreesClimbed", "SensorCount", "DriverCount", "ZoneCount")
_BOARD_FIELDS = ("TYPe", "ApplicationVERsion", "FirmwareVersion", "HardwareVersion", "BootVersion", "SerialNumber",
                 "NodeAddress", "LifeCycleCount", "LifeDegreesClimbed", "TECCurrent", "TECVoltage",
                 "Input3VREADing", "Input5VREADing", "Input12VREADing", "Input24VREADing",
                 "OverCurrentFaults", "OverVoltageFaults", "BlockOverTemperatureFaults", "SensorCount", "DriverCount")
# The DC rails and the tolerance each should sit within (name -> (nominal, fraction))
RAILS = {"Input3VREADing": (3.3, 0.06), "Input5VREADing": (5.0, 0.06),
         "Input12VREADing": (12.0, 0.08), "Input24VREADing": (24.0, 0.10)}


# ---- its language ----

class Refused(WireError):
    """It heard, and said no (ERRor): what was asked wasn't done, and nothing was lost on the way. `eid` is its code."""

    def __init__(self, eid: str, text: str) -> None:
        super().__init__(text or eid)
        self.eid = eid


class Scpi:
    """One connection's worth of the SCPI language: whole messages in and out (a reply may span lines, wrapped in
    <tag>...</tag>), each command given an index so its reply can be matched, NEXT awaited, ERRor raised. Blocking:
    a driver runs in a worker thread."""

    def __init__(self, wire: Wire) -> None:
        self.wire, self._have, self._n = wire, b"", 0
        self.greeting = self._message(LOGIN_S)

    def _message(self, timeout_s: float) -> str:
        """One whole message: up to a line feed that isn't inside a <tag>...</tag> block."""
        until = time.monotonic() + timeout_s
        while True:
            end = self._whole(self._have)
            if end is not None:
                out, self._have = self._have[:end], self._have[end + 1:]
                return out.decode("latin-1")
            if (left := until - time.monotonic()) <= 0:
                raise Timeout("no answer in time")
            if len(self._have) > (1 << 20):
                raise WireError("it began a message and never ended it")
            some = self.wire.recv(16_384, left)
            if not some:
                raise Gone("it hung up")
            self._have += some

    @staticmethod
    def _whole(buf: bytes) -> int | None:
        """The index of the line feed that ends the first whole message in buf, or None."""
        open_: bytes | None = None
        for m in re.finditer(rb"<(/?)([a-zA-Z][\w.]*)>|\n", buf):
            if m.group() == b"\n":
                if open_ is None:
                    return m.start()
            elif not m[1] and open_ is None:
                open_ = m[2]
            elif m[1] and m[2] == open_:
                open_ = None
        return None

    def ask(self, head: str, *args: str, body: str = "", timeout_s: float = ASK_S, ok_on_next: bool = False) -> str:
        """Send one command, return its reply value (what follows "OK <index>"). Refused on ERRor. Only a head from
        ALLOWED is ever sent."""
        if head not in ALLOWED and not _diag_query(head):
            raise AssertionError(f"{head} is not a command this driver may send")   # (a bug, not the machine)
        self._n += 1
        n = self._n
        line = " ".join([str(n), head, *args])
        if body:
            line += f" <multiline.outer>\n{body}\n</multiline.outer>"
        if "\n" in line[:line.find("<multiline") if "<multiline" in line else len(line)]:
            raise ValueError("a command can't have a line break in it")
        self.wire.send((line + "\r\n").encode())
        until = time.monotonic() + timeout_s
        while True:
            reply = self._message(max(0.01, until - time.monotonic()))
            word, _, rest = reply.partition(" ")
            idx, _, value = rest.partition(" ")
            if word in ("MESSage", "PUBLish", "WARNing") or idx != str(n):
                log.debug("simpliamp: unasked or out of turn: %s", reply[:120])
                continue                                   # (something it says unasked, or a late reply we gave up on)
            if word == "NEXT":
                if ok_on_next:                             # started; its OK/ERRor comes only when the run ends
                    return value.strip()
                until = time.monotonic() + timeout_s       # (it is working: wait for the OK/ERRor)
                continue
            if word == "ERRor":
                m = re.match(r"\[(\w+)\]\s*(?:-->)?\s*(.*)", value)
                eid, text = (m[1], m[2]) if m else ("", value)
                raise Refused(eid, text.strip())
            if word == "OK":
                return value.strip()
            raise WireError(f"it said {reply[:60]!r}, which isn't OK, NEXT or ERRor")

    def login(self, secret: str) -> None:
        """Up to the level the secret allows (Controller, for ours). Guest until then on the wired interface."""
        for _ in range(5):
            challenge = self.ask("CHALlenge?", timeout_s=LOGIN_S).strip()
            if not re.fullmatch(r"[0-9a-fA-F]{32}", challenge):
                continue
            digest = hmac.new(secret.encode(), challenge.encode(), hashlib.md5).hexdigest()
            try:
                self.ask("AUTHentication", digest, timeout_s=LOGIN_S)
                return
            except Refused as e:
                if e.eid not in ("AuthError", "NoChallenge"):
                    raise
        raise Refused("AuthError", "it would not accept the secret: check the serial it was enrolled with")

    def access(self, level: str) -> None:
        self.ask("ACCess", "-stealth", level, timeout_s=LOGIN_S)

    def quit(self) -> None:
        try:
            self.ask("QUIT", timeout_s=2.0)
        except WireError:
            pass


@dataclass(frozen=True)
class Progress:
    title: str = ""
    stage: int = 0
    cycle: int = 0
    step: int = 0
    mode: str = ""            # Idle | Run | ...
    running: bool = False
    elapsed_s: float = 0.0
    remaining_s: float = 0.0

    @property
    def holding(self) -> bool:
        return False          # (the machine doesn't flag an infinite hold directly; inferred from remaining==0 & running)


class Cycler:
    """What Puck asks of the cycler: a method for each thing, every value checked here. Written against wire.Wire, so it
    runs through a stick's Ethernet or from Puck's box. It is logged in to the level its work needs, and no higher."""

    def __init__(self, wire: Wire, secret: str, want: str = "Observer") -> None:
        self.scpi = Scpi(wire)
        self.product = _greeting_product(self.scpi.greeting)
        if self.product is None or self.product not in PRODUCTS:
            raise WireError(f"what answers there isn't a thermal cycler Puck knows: it greets {self.scpi.greeting[:60]!r}")
        if not secret:
            raise WireError("Puck has no secret for it: enrol it with its serial first")
        self.scpi.login(secret)
        self.scpi.access(want)

    # reads (Observer)
    def block_id(self) -> str:
        return self.scpi.ask("TBC:BID?").strip()

    def present(self) -> bool:
        return self.scpi.ask("TBC:BlockPresence?").strip().lower() in ("true", "1", "yes", "present")

    def temperatures(self) -> dict:
        """Each zone's reading. The block (and sample) have three zones; the headline is their mean."""
        block = _nums(self.scpi.ask(f"TBC{BLOCK}:TBC:BlockTemperatures?"))
        cover = _nums(self.scpi.ask(f"TBC{BLOCK}:TBC:CoverTemperatures?"))
        sample = _nums(self.scpi.ask(f"TBC{BLOCK}:TBC:SampleTemperatures?"))
        return {"block": _mean(block), "cover": _mean(cover), "sample": _mean(sample),
                "block_zones": block, "cover_zones": cover, "sample_zones": sample}

    def block_held(self) -> tuple[bool, float]:
        """Whether the block is actively held, and at what target: 'Off 25.0' / 'On 95.0'. The true 'is it preheating'
        signal -- the block can read warm while off."""
        return _on_target(self.scpi.ask(f"TBC{BLOCK}:BLOCK?"))

    def cover_held(self) -> tuple[bool, float]:
        return _on_target(self.scpi.ask(f"TBC{BLOCK}:COVER?"))

    def progress(self) -> Progress:
        op = self.scpi.ask(f"TBC{BLOCK}:OPeration?").strip().lower()
        running = op not in ("idle", "-", "", "stopped", "done", "complete", "ended", "aborted")
        p = {k: _clean(v) for k, v in _params(self.scpi.ask(f"TBC{BLOCK}:RunProgress?")).items()}
        mode = p.get("RunMode", "") or (op if running else "")
        elapsed = self._maybe(f"TBC{BLOCK}:ELApsedTime?") if running else 0.0
        remaining = self._maybe(f"TBC{BLOCK}:REMainingTime?") if running else 0.0
        return Progress(title=p.get("RunTitle", ""), stage=_int(p.get("Stage")), cycle=_int(p.get("Cycle")),
                        step=_int(p.get("Step")), mode=mode, running=running, elapsed_s=elapsed, remaining_s=remaining)

    def _maybe(self, head: str) -> float:
        try:
            return self._num(self.scpi.ask(head))
        except (WireError, ValueError):
            return 0.0

    # acts (Controller)
    def preheat(self, block_c: float, cover_c: float | None = None) -> None:
        """Hold the block at block_c, indefinitely, with the heated cover enabled. The first step of most protocols:
        a soak at a fixed temperature until it is cleared or a protocol is run."""
        block_c = _checked("block temperature", block_c, COLDEST, HOTTEST)
        cover_c = COVER_IDLE if cover_c is None else _checked("cover temperature", cover_c, COVER_COLDEST, COVER_HOTTEST)
        self.scpi.ask(f"TBC{BLOCK}:COVER", "1", f"{cover_c:.1f}")
        self.scpi.ask(f"TBC{BLOCK}:BLOCK", "1", f"{block_c:.1f}")

    def clear(self) -> None:
        """Switch the block and cover off, leaving the instrument idle and safe. Not to be used during a protocol run."""
        self.scpi.ask(f"TBC{BLOCK}:BLOCK", "0", f"{BLOCK_OFF:.1f}")
        self.scpi.ask(f"TBC{BLOCK}:COVER", "0", f"{COVER_IDLE:.1f}")

    def continue_hold(self) -> None:
        """Complete an indefinite HOLD and let the run carry on. Like RunProtocol, its OK only comes when the run ends."""
        self.scpi.ask(f"TBC{BLOCK}:CONTinue", ok_on_next=True)

    def abort(self, title: str = "") -> None:
        self.scpi.ask(f"TBC{BLOCK}:AbortRun", *( [title] if title else [] ))

    def run_protocol(self, protocol: "Protocol", title: str, user: str = "Puck") -> None:
        """Define the protocol on the machine and start it. A run is the machine's own from here (it goes on without
        Puck); nothing more is sent to it in the middle."""
        name = _name(protocol.name)
        title = _name(title)
        cover_c = _checked("cover temperature", protocol.cover_c, COVER_COLDEST, COVER_HOTTEST)
        self.scpi.ask(f"TBC{BLOCK}:PROTocol", f"-Volume={protocol.volume_ul:.0f}", "-RunMode=Standard", name,
                      body=protocol.body(), timeout_s=LOGIN_S)
        try:                                           # (the run folder data is stored under; it may already be there)
            self.scpi.ask("RUNS:NEW", title)
        except Refused as e:
            if "exist" not in f"{e.eid} {e}".lower():
                raise
        self.scpi.ask(f"TBC{BLOCK}:RunProtocol", f"-CoverTemperature={cover_c:.0f}", "-CoverEnabled=On",
                      name, title, user, timeout_s=LOGIN_S, ok_on_next=True)

    # diagnostics and maintenance (reads, plus the non-heating self-tests)

    def _q(self, head: str):
        """A diagnostic read: its value, or 'ERR:<code>' when refused, or None when it times out. One field never stops
        the rest of a snapshot."""
        try:
            return self.scpi.ask(head).strip()
        except Refused as e:
            return f"ERR:{e.eid or 'refused'}"
        except (Timeout, WireError):
            return None

    def diagnostics(self) -> dict:
        """A full read for maintenance: system info, the block controller, and every board's firmware, serial, lifespan,
        voltage rails, TEC and fault counts, with each board's sensors, drivers and zone."""
        snap = {"product": self.product,
                "system": {f: self._q(f"SYSTem:{f}?") for f in _SYSTEM_FIELDS},
                "network": {f: self._q(f"SYSTem:SETTing:{f}?") for f in ("HOSTname", "NICKname")},
                "tbc": {f: self._q(f"TBC:{f}?") for f in _TBC_FIELDS},
                "controller": {f: self._q(f"TBC1:TBC:{f}?") for f in _CONTROLLER_FIELDS},
                "boards": {}}
        boards = _int(re.sub(r"ERR.*", "", snap["tbc"].get("BoaRDCount") or "")) or 1
        for b in range(1, min(boards, 8) + 1):
            p = f"TBC:Board{b}:"
            bd = {f: self._q(f"{p}{f}?") for f in _BOARD_FIELDS}
            ns, nd = min(_int(bd.get("SensorCount")), 16), min(_int(bd.get("DriverCount")), 8)
            bd["sensors"] = {m: {"reading": self._q(f"{p}Sensor{m}:READing?"), "type": self._q(f"{p}Sensor{m}:TYPe?")}
                             for m in range(1, ns + 1)}
            bd["drivers"] = {k: {"output": self._q(f"{p}Driver{k}:OUTput?"), "type": self._q(f"{p}Driver{k}:TYPe?")}
                             for k in range(1, nd + 1)}
            bd["zone1"] = {"setpoint": self._q(f"{p}Zone1:SetPoint?"), "state": self._q(f"{p}Zone1:ControllerState?")}
            snap["boards"][b] = bd
        return snap

    def self_test(self, boards: list[int]) -> dict:
        """Run the non-heating self-tests on each board: the machine's own verdict, pass or fail with its reason. The
        block stays where it is."""
        try:                                                # (the report the tests write into; it may already be there)
            self.scpi.ask("DOCument:NEW", "DetailReport")
        except Refused as e:
            if "exist" not in f"{e.eid} {e}".lower():
                raise
        out: dict = {}
        for b in boards:
            for test in SAFE_SELF_TESTS:
                try:
                    self.scpi.ask(f"TBC:{test}", str(int(b)), timeout_s=30)
                    out[f"board{b}.{test}"] = "pass"
                except Refused as e:
                    out[f"board{b}.{test}"] = f"fail: {e.eid or e}"
                except WireError as e:
                    out[f"board{b}.{test}"] = f"not run: {e}"
        return out

    @staticmethod
    def _num(reply: str) -> float:
        reply = reply.strip().split()[0] if reply.strip() else reply
        try:
            return float(reply)
        except ValueError:
            raise WireError(f"it gave {reply[:30]!r} where a number belongs") from None


# ---- a protocol, compiled to the machine's grammar ----

@dataclass(frozen=True)
class Step:
    temp_c: float
    seconds: float            # float("inf") for an indefinite hold
    rate_percent: float = 100.0


@dataclass(frozen=True)
class Stage:
    steps: tuple[Step, ...]
    repeat: int = 1


@dataclass(frozen=True)
class Protocol:
    name: str
    stages: tuple[Stage, ...]
    cover_c: float = COVER_IDLE
    volume_ul: float = 25.0

    def body(self) -> str:
        """The STAGe/STEP/RAMP/HOLD text the PROTocol command takes."""
        out: list[str] = []
        for si, stage in enumerate(self.stages, 1):
            out.append(f"STAGe -repeat={stage.repeat} {si} stage_{si} <multiline.stage{si}>")
            for ji, step in enumerate(stage.steps, 1):
                out.append(f"  STEP {ji} <multiline.step{si}_{ji}>")
                out.append(f"    RAMP -rate={step.rate_percent:.0f} {step.temp_c:.1f}")
                if step.seconds == float("inf"):
                    out.append("    HOLD")
                elif step.seconds > 0:
                    out.append(f"    HOLD {step.seconds:.0f}")
                out.append("  </multiline.step%d_%d>" % (si, ji))
            out.append(f"</multiline.stage{si}>")
        return "\n".join(out)


def preheat_protocol(temp_c: float, cover_c: float = COVER_IDLE) -> Protocol:
    """A one-step protocol that soaks forever at a temperature: the 'infinite first step' done as a run."""
    return Protocol("Preheat", (Stage((Step(temp_c, float("inf")),)),), cover_c=cover_c)


# ---- helpers ----

def _greeting_product(greeting: str) -> str | None:
    m = re.search(r"-product=(\S+)", greeting or "")
    return m[1] if m else None


def _params(reply: str) -> dict:
    """-key=value pairs, as several of its replies are shaped."""
    return {m[1]: m[2] for m in re.finditer(r'-([A-Za-z]\w*)=("[^"]*"|\S*)', reply)} | {}


def _nums(reply: str) -> list[float]:
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", reply or "")]


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def _on_target(reply: str) -> tuple[bool, float]:
    parts = (reply or "").split()
    on = bool(parts) and parts[0].strip().lower() in ("on", "1", "true", "enabled")
    target = next((float(p) for p in parts[1:] if re.fullmatch(r"-?\d+(?:\.\d+)?", p)), 0.0)
    return on, target


def _clean(v) -> str:
    v = str(v).strip().strip('"')
    return "" if v == "-" else v


def _int(v) -> int:
    try:
        return int(str(v).strip().strip('"') or 0)
    except ValueError:
        return 0


def _checked(what: str, c: float, low: float, high: float) -> float:
    if not low <= c <= high:
        raise ValueError(f"{c:g} °C is out of range for the {what} ({low:g} to {high:g})")
    return float(c)


def _name(text: str) -> str:
    """A protocol or run name the machine will take: letters, digits, a few marks, no spaces or path separators."""
    cleaned = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_.-]", "_", str(text).strip()))[:48].strip("_")
    if not cleaned:
        raise ValueError("a name is needed")
    return cleaned


def _value(v) -> float | None:
    if v is None or (isinstance(v, str) and ("ERR" in v or not v.strip())):
        return None
    try:
        return float(str(v).split()[0])
    except (ValueError, IndexError):
        return None


def _nice(fault: str) -> str:
    return {"OverCurrentFaults": "over-current faults", "OverVoltageFaults": "over-voltage faults",
            "BlockOverTemperatureFaults": "block over-temperature faults",
            "CoverOverTemperatureFaults": "cover over-temperature faults"}.get(fault, fault)


def evaluate(snap: dict) -> dict:
    """Puck's own read of a snapshot: whether the rails sit near nominal, the fault counts are zero, and what the
    lifespan and firmware are. Concerns are things a person should look at; none means it looks healthy."""
    concerns: list[str] = []
    ctrl = snap.get("controller", {}) or {}
    for f in ("OverCurrentFaults", "OverVoltageFaults", "CoverOverTemperatureFaults", "BlockOverTemperatureFaults"):
        if (v := _value(ctrl.get(f))):
            concerns.append(f"{_nice(f)}: {v:g}")
    firmwares, serials = {}, {}
    for b, bd in (snap.get("boards") or {}).items():
        for rail, (nom, tol) in RAILS.items():
            v = _value(bd.get(rail))
            if v is not None and abs(v - nom) > nom * tol:
                concerns.append(f"board {b} {rail.replace('Input', '').replace('READing', '')} rail is {v:g} V (want ~{nom:g})")
        for f in ("OverCurrentFaults", "OverVoltageFaults", "BlockOverTemperatureFaults"):
            if (v := _value(bd.get(f))):
                concerns.append(f"board {b} {_nice(f)}: {v:g}")
        fw = bd.get("FirmwareVersion")
        if fw and "ERR" not in str(fw):
            firmwares[str(b)] = str(fw)
        sn = bd.get("SerialNumber")
        if sn and "ERR" not in str(sn):
            serials[str(b)] = str(sn)
    return {"ok": not concerns, "concerns": concerns, "firmwares": firmwares, "serials": serials,
            "life": {"cycles": _value(ctrl.get("LifeCycleCount")), "degrees": _value(ctrl.get("LifeDegreesClimbed"))},
            "boards": len(snap.get("boards") or {})}


def _health_lines(snap: dict, health_now: dict, m: Machine) -> list[str]:
    life = health_now["life"]
    bits = [f"{health_now['boards']} boards"]
    if health_now["firmwares"]:
        bits.append("firmware " + "/".join(sorted(set(health_now["firmwares"].values()), key=lambda x: -len(x))))
    if life.get("cycles") is not None:
        bits.append(f"{life['cycles']:,.0f} block cycles")
    head = (f"{m.said} looks healthy: " if health_now["ok"] else
            f"{m.said} has {len(health_now['concerns'])} thing{'s' if len(health_now['concerns']) != 1 else ''} to look at: ")
    tail = ", ".join(bits) + "." if health_now["ok"] else "; ".join(health_now["concerns"]) + "."
    return [head + tail]


# ---- what Puck does with it ----

@dataclass(frozen=True)
class Look:
    product: str = ""
    present: bool | None = None
    temps: dict | None = None
    progress: Progress | None = None
    block_on: bool = False
    block_target: float = 0.0
    cover_on: bool = False
    trouble: str = ""

    @property
    def running(self) -> bool:
        return self.progress is not None and self.progress.running

    @property
    def holding(self) -> bool:
        """The block is held hot outside a run: a preheat."""
        return self.block_on and not self.running


@contextmanager
def _open(m: Machine, secret: dict, want: str = "Observer") -> Iterator[Cycler]:
    """Connected, logged in to `want`, and sure it is a cycler. A fresh connection per thing, closed after: a Controller
    connection left hanging blocks the instrument's own software (PUCKIFY.md)."""
    wire = connect(m.address, PORT, timeout_s=LOGIN_S, tls=True)
    try:
        cycler = Cycler(wire, str((secret or {}).get("token", "")), want=want)
        yield cycler
        cycler.scpi.quit()
    finally:
        wire.close()


def _look(m: Machine, secret: dict) -> Look:
    try:
        with _open(m, secret) as c:
            block_on, block_target = c.block_held()
            cover_on, _ = c.cover_held()
            return Look(product=c.product, present=c.present(), temps=c.temperatures(), progress=c.progress(),
                        block_on=block_on, block_target=block_target, cover_on=cover_on)
    except WireError as e:
        return Look(trouble=f"I can't reach {m.called}: {e}.")


def _span(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def _how(look: Look, m: Machine) -> str:
    """How it is, in a sentence to say out loud."""
    if look.trouble:
        return look.trouble
    t = look.temps or {}
    block = f"{t['block']:.0f}" if t.get("block") is not None else "?"
    if look.running and look.progress is not None:
        p = look.progress
        where = f"stage {p.stage}, cycle {p.cycle}, step {p.step}"
        left = f", {_span(p.remaining_s)} left" if p.remaining_s else ""
        return f"{m.said} is running {p.title or 'a protocol'}: {where}{left}. The block is at {block} degrees."
    if look.holding:
        return (f"{m.said} is holding the block at {block} degrees, set to {look.block_target:g}. Nothing is running.")
    return f"{m.said} is idle, the block at {block} degrees." + ("" if look.present is not False else " No block is in it.")


# acts, out loud

def off(m: Machine, secret: dict, job: panel.Job) -> Reading:
    """Switch the block and cover off. Refused while a protocol run is on: that would spoil the plate -- a run is stopped
    on its tab, which asks twice."""
    job.at("Looking at it", 0.1)
    try:
        with _open(m, secret, want="Controller") as c:
            if c.progress().running:
                return Reading([f"A run is going on {m.called}. I won't switch its block off from here -- stop the run "
                                "on its tab if you mean to end it."], ok=False)
            job.at("Switching the block and cover off", 0.5)
            c.clear()
    except WireError as e:
        return Reading([f"I couldn't switch {m.called} off: {e}. Look at it."], ok=False, unsure=not isinstance(e, Refused))
    return Reading([f"{m.said} is off: block and cover both switched off."],
                   detail={"title": "Off", "lines": [f"{m.said} is off."]})


def preheat(m: Machine, secret: dict, to: float, cover: float, job: panel.Job) -> Reading:
    """Hold the block at a temperature, indefinitely. It persists until it is cleared or a protocol is run -- Puck does
    not switch it off by itself, and says it is holding at every look."""
    job.at(f"Preheating to {to:g} °C", 0.3)
    reached = False
    try:
        with _open(m, secret, want="Controller") as c:
            reached = True
            if c.progress().running:
                return Reading([f"A run is already going on {m.called}. I didn't start a preheat."], ok=False)
            c.preheat(to, cover)
    except ValueError as e:
        return Reading([f"I can't do that: {e}."], ok=False)
    except WireError as e:
        if not reached:
            return Reading([f"I can't reach {m.called}: {e}."], ok=False)
        return Reading([f"{m.said} didn't take the preheat: {e}."], ok=False,
                       unsure=not isinstance(e, Refused))
    return Reading([f"{m.said} is heating its block to {to:g} degrees and will hold there. It keeps holding until you "
                    "clear it or start a protocol."],
                   detail={"title": "Preheating", "value": f"{to:g}", "unit": "°C",
                           "rows": [["cover", f"{cover:g} °C"], ["holds", "until cleared"]]})


def _diagnostics(m: Machine, secret: dict, job: panel.Job) -> Reading:
    """Read every sensor, rail, fault, firmware and lifespan, work out whether it looks healthy, and record it for
    maintenance. Reads only."""
    job.at("Reading every sensor and state", 0.2)
    try:
        with _open(m, secret, want="Administrator") as c:
            snap = c.diagnostics()
    except WireError as e:
        return Reading([f"I couldn't read {m.called}'s diagnostics: {e}."], ok=False, unsure=not isinstance(e, Refused))
    h = evaluate(snap)
    try:
        health.record(m.id, "diagnostics", {"snapshot": snap, "health": h})
    except OSError as e:
        log.warning("couldn't store %s diagnostics: %s", m.id, e)
    rows = [["boards", str(h["boards"])]]
    if h["firmwares"]:
        rows.append(["firmware", ", ".join(sorted(set(h["firmwares"].values())))])
    if h["life"]["cycles"] is not None:
        rows.append(["block cycles", f"{h['life']['cycles']:,.0f}"])
    if h["life"]["degrees"] is not None:
        rows.append(["degrees climbed", f"{h['life']['degrees']:,.0f}"])
    rows += [["look at", c] for c in h["concerns"]]
    return Reading(_health_lines(snap, h, m),
                   detail={"title": "Diagnostics", "value": "healthy" if h["ok"] else f"{len(h['concerns'])} to check",
                           "rows": rows})


def _self_test(m: Machine, secret: dict, job: panel.Job) -> Reading:
    """Run the machine's non-heating self-tests (voltage, sensors, fault sensors, NVRAM, temperature) on every board."""
    job.at("Running the self-tests", 0.2)
    try:
        with _open(m, secret, want="Administrator") as c:
            boards = _int(re.sub(r"ERR.*", "", c._q("TBC:BoaRDCount?") or "")) or 1
            job.at(f"Testing {boards} board{'s' if boards != 1 else ''}", 0.4)
            results = c.self_test(list(range(1, min(boards, 8) + 1)))
    except WireError as e:
        return Reading([f"I couldn't run {m.called}'s self-tests: {e}."], ok=False, unsure=not isinstance(e, Refused))
    try:
        health.record(m.id, "selftest", results)
    except OSError:
        pass
    passed = [k for k, v in results.items() if v == "pass"]
    failed = {k: v for k, v in results.items() if v != "pass"}
    rows = [[k, v] for k, v in results.items()]
    if failed:
        return Reading([f"{m.said} self-test: {len(passed)} passed, {len(failed)} did not. "
                        + "; ".join(f"{k} {v}" for k, v in list(failed.items())[:4]) + "."], ok=False,
                       detail={"title": "Self-test", "value": f"{len(failed)} failed", "rows": rows})
    return Reading([f"{m.said} passed all {len(passed)} self-tests across its boards: voltage, sensors, fault sensors, "
                    "NVRAM and temperature. Nothing was heated."],
                   detail={"title": "Self-test", "value": "all passed", "rows": rows[:10]})


# ---- the adapter machines/__init__.py talks to ----

class _SimpliAmp:
    ACTS = {"off", "diagnose", "selftest"}
    ACT_S = 90.0

    async def status(self, m: Machine, secret: dict) -> Reading:
        if (job := panel.current(m.id)) is not None:
            return Reading([f"{m.said} is busy. {job.label}: {job.step or 'it has just begun'}."], busy=True)
        look = await asyncio.to_thread(LOOKS.of, m, True)
        if look is None:
            return Reading([f"{m.said} didn't get round to answering."], ok=False)
        if look.trouble:
            return Reading([look.trouble], ok=False)
        return Reading([_how(look, m)], busy=look.running or look.holding)

    async def act(self, m: Machine, secret: dict, action: str) -> Reading:
        jobs = {"off": ("Switching it off", off), "diagnose": ("Reading diagnostics", _diagnostics),
                "selftest": ("Running self-tests", _self_test)}
        label, fn = jobs[action]

        def do() -> Reading:
            return panel.now(m, panel.Job(m.id, action, label), lambda job: fn(m, secret, job), wait_s=5.0)
        return await asyncio.to_thread(do)


SIMPLIAMP = _SimpliAmp()
LOOKS = panel.Looks(lambda m: _look(m, panel.secret(m.id)))


# ---- its tab on the dashboard ----

class _Panel(panel.Panel):
    controls = (
        Control("preheat", "Preheat", "Hold the block at a temperature, with the heated cover on, until you clear it or "
                "start a protocol. The common 'soak forever' first step.",
                (Field("to", "Block", "number", value=95, low=COLDEST, high=HOTTEST, unit="°C"),
                 Field("cover", "Cover", "number", value=COVER_IDLE, low=COVER_COLDEST, high=COVER_HOTTEST, unit="°C")),
                main=True),
        Control("run", "Run a protocol", "Define a simple protocol and start it. A run goes on by itself, even if Puck "
                "or its power drops.", (
                    Field("title", "Run name", "text", hint="e.g. colony-PCR-3", most=40),
                    Field("stages", "Stages", "text", hint="95x1/30s; 95x30/15s,60x30/30s; 72x1/300s; 4x1/hold",
                          most=240),
                    Field("cover", "Cover", "number", value=COVER_IDLE, low=COVER_COLDEST, high=COVER_HOTTEST, unit="°C")),
                sure="Start the run? It can't be undone from here"),
        Control("continue", "Continue", "Complete an indefinite hold and let the run carry on.", press="Continue"),
        Control("abort", "Stop the run", "Abort the run in progress. This can't be undone and the plate is lost.",
                sure="Abort the run? The plate is lost"),
        Control("off", "Switch heating off", "Switch the block and cover off (not during a run).", press="Off"),
        Control("diagnostics", "Run diagnostics", "Read every sensor, voltage rail, fault count, firmware and lifespan, "
                "check it looks healthy, and record it for maintenance history. Reads only.", press="Read & record"),
        Control("selftest", "Self-test", "Run the built-in voltage, sensor, fault-sensor, NVRAM and temperature "
                "self-tests on every board. Nothing is heated.", press="Self-test"),
    )
    longest_s = 90.0

    def live(self, m: Machine) -> Live:
        look = LOOKS.of(m)
        if look is None:
            job = panel.current(m.id)
            return Live(chips=[(job.step or job.label, "warn") if job is not None else ("asking it", "off")])
        if look.trouble:
            return Live(here=False, trouble=look.trouble, chips=[("not reached", "bad")])
        t = look.temps or {}
        chips: list[tuple[str, str]] = []
        if look.running and look.progress is not None:
            p = look.progress
            chips.append((f"running {p.title}" if p.title else "running", "warn"))
            if p.remaining_s:
                chips.append((f"{_span(p.remaining_s)} left", ""))
        elif look.holding:
            chips.append((f"holding {look.block_target:g} °C", "warn"))
        else:
            chips.append(("idle", "off"))
        if t.get("block") is not None:
            chips.append((f"block {t['block']:.1f} °C", ""))
        if t.get("cover") is not None:
            chips.append((f"cover {t['cover']:.0f} °C", ""))
        if look.present is False:
            chips.append(("no block", "bad"))
        rec = health.last(m.id, "diagnostics")
        hd = (rec or {}).get("data", {}).get("health") or {}
        if hd:
            chips.append(("healthy", "") if hd.get("ok") else (f"{len(hd.get('concerns', []))} to check", "warn"))
        rows = [["it is", look.product], ["at", m.address]]
        if look.running and look.progress is not None:
            p = look.progress
            rows += [["run", p.title or "—"], ["stage", str(p.stage)], ["cycle", str(p.cycle)], ["step", str(p.step)]]
            if p.elapsed_s:
                rows.append(["elapsed", _span(p.elapsed_s)])
        why_not: dict[str, str] = {}
        if look.running:
            why_not["preheat"] = why_not["run"] = why_not["off"] = "a run is going"
        else:
            why_not["continue"] = why_not["abort"] = "nothing is running"
        facts = [{"title": "The cycler", "rows": rows, "lines": []}]
        if hd:
            mrows = [["boards", str(hd.get("boards", "?"))]]
            if hd.get("firmwares"):
                mrows.append(["firmware", ", ".join(sorted(set(hd["firmwares"].values())))])
            if (hd.get("life") or {}).get("cycles") is not None:
                mrows.append(["block cycles", f"{hd['life']['cycles']:,.0f}"])
            mrows.append(["checked", rec.get("at", "")])
            facts.append({"title": "Maintenance", "rows": mrows, "lines": hd.get("concerns", [])[:4]})
        return Live(chips=chips, facts=facts, why_not=why_not)

    def do(self, m: Machine, key: dict, control: str, values: dict, job: panel.Job) -> Reading:
        if control == "preheat":
            return preheat(m, key, values["to"], values["cover"], job)
        if control == "off":
            return off(m, key, job)
        if control == "run":
            return _run_from_tab(m, key, values, job)
        if control in ("continue", "abort"):
            return _hold_or_abort(m, key, control, job)
        if control == "diagnostics":
            return _diagnostics(m, key, job)
        if control == "selftest":
            return _self_test(m, key, job)
        return Reading([f"{m.said} has no {control!r}."], ok=False)


def _hold_or_abort(m: Machine, secret: dict, control: str, job: panel.Job) -> Reading:
    job.at("Continuing" if control == "continue" else "Aborting the run", 0.4)
    try:
        with _open(m, secret, want="Controller") as c:
            p = c.progress()
            if not p.running:
                return Reading([f"Nothing is running on {m.called}."], ok=False)
            if control == "continue":
                c.continue_hold()
                return Reading([f"{m.said} is carrying on from the hold."])
            c.abort(p.title)
            return Reading([f"{m.said}: the run is aborted."], detail={"title": "Aborted", "lines": ["The run is aborted."]})
    except WireError as e:
        return Reading([f"I couldn't do that on {m.called}: {e}."], ok=False, unsure=not isinstance(e, Refused))


def _run_from_tab(m: Machine, secret: dict, values: dict, job: panel.Job) -> Reading:
    try:
        protocol = _compile(values["stages"], values["cover"])
    except ValueError as e:
        return Reading([f"I couldn't read that protocol: {e}."], ok=False)
    job.at("Defining the protocol", 0.3)
    reached = False
    try:
        with _open(m, secret, want="Controller") as c:
            reached = True
            if c.progress().running:
                return Reading([f"A run is already going on {m.called}."], ok=False)
            if c.present() is False:
                return Reading([f"No block is in {m.called}. Put the plate in and close the lid first."], ok=False)
            job.at("Starting the run", 0.7)
            c.run_protocol(protocol, values["title"])
    except WireError as e:
        if not reached:
            return Reading([f"I can't reach {m.called}: {e}."], ok=False)
        return Reading([f"{m.said} didn't start the run: {e}."], ok=False, unsure=not isinstance(e, Refused))
    stages = sum(s.repeat for s in protocol.stages)
    return Reading([f"{m.said} started {values['title']}: {stages} cycles across {len(protocol.stages)} stages. "
                    "I'll keep an eye on it."],
                   detail={"title": "Running", "value": values["title"],
                           "rows": [["stages", str(len(protocol.stages))], ["cover", f"{protocol.cover_c:g} °C"]]})


def _compile(text: str, cover_c: float) -> Protocol:
    """A short written protocol into stages. Stages are separated by ';', steps within a stage by ',', and a stage may
    repeat with 'xN'. A step is TEMPxCYCLES/TIME, where TIME is '30s', '5m', or 'hold'. For example:
        95x1/60s ; 95x30/15s, 60x30/30s, 72x30/30s ; 72x1/300s ; 4x1/hold
    """
    stages: list[Stage] = []
    for chunk in (c.strip() for c in text.split(";") if c.strip()):
        steps: list[Step] = []
        repeat = 1
        for piece in (p.strip() for p in chunk.split(",") if p.strip()):
            m = re.fullmatch(r"(?P<t>-?\d+(?:\.\d+)?)\s*(?:x\s*(?P<c>\d+))?\s*/\s*(?P<d>hold|\d+(?:\.\d+)?\s*[smh]?)",
                             piece, re.I)
            if not m:
                raise ValueError(f"{piece!r} isn't a step like 95x30/15s or 4x1/hold")
            repeat = int(m["c"]) if m["c"] else repeat
            steps.append(Step(_checked("step temperature", float(m["t"]), COLDEST, HOTTEST), _seconds(m["d"])))
        if steps:
            stages.append(Stage(tuple(steps), repeat=repeat))
    if not stages:
        raise ValueError("no stages")
    if sum(s.repeat for s in stages) > 200:
        raise ValueError("that is more than 200 cycles")
    return Protocol("Puck", tuple(stages), cover_c=_checked("cover temperature", cover_c, COVER_COLDEST, COVER_HOTTEST))


def _seconds(d: str) -> float:
    d = d.strip().lower()
    if d == "hold":
        return float("inf")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smh]?)", d)
    if not m:
        raise ValueError(f"{d!r} isn't a time")
    return float(m[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[m[2]]


PANEL = _Panel()


# ---- what the rest of Puck knows of it ----

def _forms(name: str) -> list[tuple[str, str]]:
    n = rf"(?:the |my )?{name}"
    return [(rf"(?:turn|switch|shut) (?:off {n}|{n} off)|{n} off|stop (?:the )?preheat(?:ing)?(?: on {n})?", "off"),
            (rf"(?:run (?:a |full )?)?diagnostics?(?: on {n})?|diagnose {n}|{n}(?:'s)? diagnostics?|"
             rf"check {n}(?:'s)? (?:sensors|health|voltages|rails|state)|how healthy is {n}", "diagnose"),
            (rf"(?:run (?:a )?)?(?:self.?test|self.?check|system check)(?: on {n})?|{n} self.?test", "selftest")]


KINDS = (Kind(
    "simpliamp", "your SimpliAmp", SIMPLIAMP,
    names=("simpliamp", "cycler", "pcr", "pcr machine", "thermal cycler", "thermocycler"),
    reads="check how the run is going, how far it is and how warm the block is",
    acts="preheat it, run a protocol, continue a hold or stop a run from its tab, switch its heating off, run a full "
         "diagnostic and the built-in self-tests, and keep a maintenance record",
    forms=_forms,
    says={"off": ("Switching {} off.", "switch {} off"), "diagnose": ("Running diagnostics on {}.", "run diagnostics on {}"),
          "selftest": ("Running {}'s self-tests.", "run {}'s self-tests")},
    its_words=r"\bpcr\b|\bcycler\b|\bthermo ?cycler\b|\banneal|\bdenatur|\bpreheat|\bprotocol\b",
    address="stick:NAME where its Ethernet cable goes into a Puck stick, or HOST on the home network "
            f"(port {PORT}, TLS, is assumed)",
    port=PORT, secret="its InstrumentServer secret (formed from its serial; enrol with --token-stdin)",
    panel="simpliamp:PANEL"),)
