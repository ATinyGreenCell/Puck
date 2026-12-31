"""A pretend Applied Biosystems SimpliAmp thermal cycler, enough of one to test machines/simpliamp.py against: it speaks
the real SCPI-like language over TLS (port 7443 only), logs in by the real HMAC-MD5 challenge, holds a block and a cover
that warm and cool toward their targets, and runs a protocol of stages and steps with an indefinite HOLD that CONTinue
completes.

It answers only the commands the driver uses, and ERRor [UnknownCommand] to the rest. The fixed strings (the greeting,
HELP?) are the real machine's, word for word (server/tests fixtures). The formats of the Observer-gated replies (progress,
temperatures) are modelled from the machine's own built-in help and from PyLabRobot, and are to be confirmed byte for byte
once Puck can read them on the real one; the driver parses them defensively.

Access works as the real one's wired interface does: Guest until a client authenticates (CHAL?/AUTH), then up to the level
the secret allows; each command needs its RequiredAccess or it is refused [InsufficientAccess]. The login secret is passed
in as plain bytes: how the real machine's secret is formed is not Puck's to write down (PUCKIFY.md), so neither the driver
nor these tests know it -- the driver only ever keys its HMAC with whatever secret was enrolled.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import socket
import ssl
import threading
import time

from fake_block import speaks

LEVELS = ("Guest", "Observer", "Controller", "Administrator", "Full")
GREETING = "READy -session={session} -product=SimpliAmp -version=1.6.2.RC2 -build=001 -capabilities=Index"


class FakeSimpliAmp:
    """A TCP server in a thread of its own. secret: the bytes a client must key its challenge HMAC with to get in."""

    def __init__(self, serial: str = "27PRETEND01", secret: bytes = b"a-pretend-shared-secret",
                 grants: str = "Administrator", rate: float = 8.0, block_count: int = 1, plain: bool = False) -> None:
        """plain: without TLS, as it is asked from within the instrument itself (puckos/tests/on_linux.py)."""
        self.serial, self.secret, self.grants, self.rate, self.block_count = serial, secret, grants, rate, block_count
        self.boards = 4                       # diagnostics: 3 zone boards (fw 11) + 1 cover board (fw 6)
        self.faults = 0                       # inject a nonzero fault count to test health
        self.rail_bad = None                  # e.g. "20.1" to make board 2's 24 V rail sag
        self.ctrl_rail_bad = None             # e.g. "10.5" to sag the controller-level 12 V rail
        self.selftest_fail: set = set()       # names of self-tests that should fail
        self.docs: set = set()                # report documents created (DOCument:NEW)
        self.refuse: dict = {}                # control leaf (e.g. "COVER") -> error id, to make a write fail for a test
        self.op_lag = False                   # OPeration? still says idle though a run is on (models the real one's lag)
        self.op_word = None                   # ...or a pinned exact word, to exercise the driver's idle/terminal set
        self.room = 23.0
        self.block = {"on": False, "target": 25.0, "t": self.room}
        self.cover = {"on": False, "target": 105.0, "t": self.room}
        self.at = time.monotonic()
        self.present = True                   # a plate/block in the instrument
        self.protocols: dict[str, str] = {}   # name -> body, as defined by PROTocol
        self.runs: set[str] = set()           # run folders (RUNS:NEW)
        self.files: dict[str, str] = {}
        self.run: dict | None = None          # a run in progress (see _start_run)
        self.asked: list[str] = []            # the commands it was asked (for tests), lower-cased leaf
        self.sessions = 0
        self.greeting_product = "SimpliAmp"   # can be changed to pretend to be another instrument
        self.answers_product = "Amp"          # what SYSTem:PRODuct? says as Guest (the real one did)
        self.mute = False                     # say nothing at all
        self.hang_up_after: int | None = None  # drop the connection after this many commands
        self.drop_on: str | None = None        # ...or the moment a given command (leaf, lower case) is asked
        self.lock = threading.RLock()
        self.step_s = 0.03                    # how long it takes for each step that has a time
        self._tls = None if plain else speaks()
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.server.settimeout(0.05)
        self.open = True
        self.connections: list[socket.socket] = []
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    # ---- the thermal model ----

    def _advance(self) -> None:
        now = time.monotonic()
        dt = now - self.at
        self.at = now
        for zone in (self.block, self.cover):
            to = zone["target"] if zone["on"] else self.room
            most = self.rate * dt
            zone["t"] += max(-most, min(most, to - zone["t"]))
        run = self.run
        if run and not run["paused"]:
            if not run["holding"]:
                run["elapsed"] += dt
                run["in_step"] += dt
            self._run_tick()

    def _run_tick(self) -> None:
        """Walk the stages/steps of a running protocol in model time: each finite step takes step_s of wall time; an
        infinite hold waits for CONTinue."""
        run = self.run
        while self.run is run and run is not None:
            if not run["stages"]:
                self._finish_run()
                return
            stage = run["stages"][run["stage"]]
            step = stage["steps"][run["step"]]
            self.block["on"], self.block["target"] = True, step["temp"]
            self.cover["on"] = True
            if step["hold"] == float("inf"):
                run["holding"] = True
                return
            if run["in_step"] < run["step_s"]:
                return
            run["in_step"] -= run["step_s"]
            run["step"] += 1
            if run["step"] >= len(stage["steps"]):
                run["step"] = 0
                run["cycle"] += 1
                if run["cycle"] >= stage["repeat"]:
                    run["cycle"] = 0
                    run["stage"] += 1
                    if run["stage"] >= len(run["stages"]):
                        self._finish_run()
                        return

    def _finish_run(self) -> None:
        self.run = None
        self.block["on"] = False
        self.cover["on"] = False

    # ---- the server ----

    def _accept(self) -> None:
        while self.open:
            try:
                conn, _ = self.server.accept()
            except (TimeoutError, OSError):
                if not self.open:
                    return
                continue
            threading.Thread(target=self._begin, args=(conn,), daemon=True).start()

    def _begin(self, raw: socket.socket) -> None:
        try:
            conn = self._tls.wrap_socket(raw, server_side=True) if self._tls else raw
        except OSError:
            return
        self.connections.append(conn)
        with self.lock:
            self.sessions += 1
            session = 4000000 + self.sessions
        level = "Guest"
        authed = "Guest"
        asked = 0
        try:
            conn.sendall((GREETING.format(session=session).replace("-product=SimpliAmp",
                          f"-product={self.greeting_product}") + "\n").encode())
            have = b""
            while True:
                end = self._end(have)
                while end is None:
                    data = conn.recv(4096)
                    if not data:
                        return
                    have += data
                    end = self._end(have)
                line, have = have[:end], have[end + 1:]
                asked += 1
                if self.hang_up_after is not None and asked > self.hang_up_after:
                    return
                text = line.decode("latin-1").rstrip("\r")
                toks = text.split()
                head = toks[1] if len(toks) > 1 and toks[0].isdigit() else (toks[0] if toks else "")
                if self.drop_on and head.split(":")[-1].rstrip("?").lower() == self.drop_on:
                    return
                reply, level, authed = self._handle(text, level, authed)
                if reply is not None and not self.mute:
                    for one in ([reply] if isinstance(reply, str) else reply):
                        conn.sendall((one + "\n").encode())
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _end(buf: bytes):
        """The index of the line feed that ends the first whole command in buf (one not inside a <tag>...</tag>), or None."""
        import re
        open_ = None
        for m in re.finditer(rb"<(/?)([a-zA-Z][\w.]*)>|\n", buf):
            if m.group() == b"\n":
                if open_ is None:
                    return m.start()
            elif not m[1] and open_ is None:
                open_ = m[2]
            elif m[1] and m[2] == open_:
                open_ = None
        return None

    # ---- the language ----

    def _handle(self, text: str, level: str, authed: str):
        text = text.strip()
        if not text:
            return None, level, authed
        idx, cmd = self._split_index(text)
        head = cmd.split(" ", 1)[0] if cmd else ""
        tag = idx if idx is not None else cmd
        with self.lock:
            self._advance()
            leaf = head.split(":")[-1].rstrip("?").lower()
            self.asked.append(leaf)
            # authentication is handled apart, because it changes the session
            if head == "CHALlenge?" or head == "CHAL?":
                self._challenge = f"{int.from_bytes(hashlib.sha256(str(time.time_ns()).encode()).digest()[:16]):032x}"
                return f"OK {tag} {self._challenge}", level, authed
            if head in ("AUTHentication", "AUTH"):
                want = hmac.new(self.secret, getattr(self, "_challenge", "").encode(), hashlib.md5).hexdigest()
                got = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
                if got and got == want:
                    return f"OK {tag}", level, self.grants
                return f"ERRor {tag} [AuthError] --> Authentication failed", level, authed
            if head in ("ACCess", "ACC"):
                return self._access(tag, cmd, level, authed)
            if head in ("ACCess?", "ACC?"):
                return f"OK {tag} -stealth=False -exclusive=False {level}", level, authed
            if head in ("AUTHentication?", "AUTH?"):
                return f"OK {tag} {authed}", level, authed
            need = self._needs(head)
            if LEVELS.index(level) < LEVELS.index(need):
                return (f"ERRor {tag} [InsufficientAccess] -requiredAccess={need} -currentAccess={level} "
                        f"--> This operation requires {need} access or higher; current level is {level}"), level, authed
            reply = self._do(tag, head, cmd)
            return reply, level, authed

    @staticmethod
    def _split_index(text: str):
        head = text.split(" ", 1)[0]
        if head.isdigit():
            return head, text[len(head):].strip()
        return None, text

    def _access(self, tag, cmd, level, authed):
        args = [a for a in cmd.split()[1:] if not a.startswith("-")]
        want = args[-1].capitalize() if args else "Observer"
        if want not in LEVELS:
            return f"ERRor {tag} [InvalidValue] --> no such level", level, authed
        if LEVELS.index(want) > LEVELS.index(authed):
            return (f"ERRor {tag} [AccessLevelExceeded] -accessLimit=\"{authed}\" --> This level exceeds your access "
                    f"limit ({authed})"), level, authed
        return f"OK {tag}", want, authed

    # What each command needs (only the ones the driver uses; the rest default to Observer for reads, Controller else)
    _READS = {"bid", "product", "version", "blockpresence", "blocktemperatures", "covertemperatures",
              "sampletemperatures", "runtitle", "runprogress", "operation", "runmode", "elapsedtime", "remainingtime",
              "estimatedtime", "stage", "step", "cycle", "protocol", "power", "list", "exists", "read", "serial", "help"}

    def _needs(self, head: str) -> str:
        leaf = head.split(":")[-1].rstrip("?").lower()
        if leaf == "help" or head.startswith("HELP"):
            return "Guest"
        if head.endswith("?") or leaf in self._READS:
            return "Observer"
        if head.rstrip("?").split(":")[-1].lower() in ("write", "new", "delete"):
            return "Observer"
        return "Controller"

    def _do(self, tag, head, cmd):
        def ok(value=""):
            return f"OK {tag}{(' ' + value) if value != '' else ''}"

        def err(eid, msg=""):
            return f"ERRor {tag} [{eid}]{(' --> ' + msg) if msg else ''}"

        parts = cmd.split()
        leaf = head.split(":")[-1]
        low = leaf.rstrip("?").lower()
        if not head.endswith("?") and leaf in self.refuse:   # a test asked this write/act to fail
            return err(self.refuse[leaf], "refused for a test")
        if head in ("HELP?", "HELP"):
            return ok("<quote.reply>\n(help)\n</quote.reply>")
        if low == "bid":
            return ok("17")                                # this SimpliAmp's block id (read live, 2026-12-28)
        if low == "product":
            return ok(self.answers_product)
        if low == "version":
            return ok("1.6.2.RC2")
        if low == "blockpresence":
            return ok("1" if self.present else "0")
        if low in ("block", "cover") and head.endswith("?"):
            zone = self.block if low == "block" else self.cover
            return ok(f"{'On' if zone['on'] else 'Off'} {zone['target']:.1f}")
        if low == "blocktemperatures":
            return ok(f"{self.block['t']:.4f} {self.block['t']:.4f} {self.block['t']:.4f}")
        if low == "covertemperatures":
            return ok(f"{self.cover['t']:.4f}")
        if low == "sampletemperatures":
            return ok(f"{self.block['t']:.4f} {self.block['t']:.4f} {self.block['t']:.4f}")
        if low == "power":
            return ok("On")
        if low in ("runtitle",):
            return ok(self.run["title"] if self.run else "")
        if low in ("runmode",):
            return ok(self.run["mode"] if self.run else "Idle")
        if low == "operation":
            if self.op_word is not None:               # a test pins the exact word, to exercise the idle/terminal set
                return ok(self.op_word)
            if self.run and self.op_lag:
                return ok("idle")                      # the real one lags: OPeration? can still say idle after a start
            return ok("Running" if self.run and not self.run["paused"] else "Paused" if self.run else "idle")
        if low == "runprogress":
            if not self.run:
                # idle: every field "-" EXCEPT Step, which the real instrument parks at 1 when nothing is running
                # (observed on the machine, 2026-12-29). So Step alone must never read as a run going.
                return ok("-RunMode=- -Step=1 -RunTitle=- -Cycle=- -Stage=-")
            r = self.run
            return ok(f"-RunMode=Fast -Step={r['step'] + 1} -RunTitle={r['title']} -Cycle={r['cycle'] + 1} "
                      f"-Stage={r['stage'] + 1}")
        if low == "stage":
            return ok(str(self.run["stage"] + 1) if self.run else "0")
        if low == "step":
            return ok(str(self.run["step"] + 1) if self.run else "0")
        if low == "cycle":
            return ok(str(self.run["cycle"] + 1) if self.run else "0")
        if low == "elapsedtime":
            return ok(f"{self.run['elapsed']:.0f}" if self.run else "0")
        if low == "remainingtime":
            return ok(f"{max(0.0, self.run['estimate'] - self.run['elapsed']):.0f}" if self.run else "0")
        if low == "estimatedtime":
            return ok(f"{self.run['estimate']:.0f}" if self.run else "0")
        if low == "protocol" and head.endswith("?"):
            if len(parts) > 1:
                return ok(self.protocols.get(parts[1], "")) if parts[1] in self.protocols else err("NoSuchProtocol")
            return ok(self.run["protocol"] if self.run else "")
        # ---- control ----
        if leaf in ("BLOCK", "COVER"):
            zone = self.block if leaf == "BLOCK" else self.cover
            on = parts[1].lower() in ("1", "on", "true", "yes") if len(parts) > 1 else False
            zone["on"] = on
            if len(parts) > 2:
                zone["target"] = float(parts[2])
            return ok()
        if leaf in ("CoverRAMP", "CRAMP"):
            self.cover["on"], self.cover["target"] = True, float(parts[1])
            return ok()
        if leaf in ("BlockRAMP", "BRAMP", "RAMP"):
            temps = [float(p) for p in parts[1:] if not p.startswith("-")]
            if temps:
                self.block["on"], self.block["target"] = True, temps[0]
            return ok()
        if leaf in ("STARt", "STAR", "STOP"):
            return ok()
        if leaf in ("PROTocol", "PROT"):                   # define: PROTocol [-Volume=] [-RunMode=] <name> <body>
            names = [p for p in parts[1:] if not p.startswith("-")]
            if not names:
                return err("InvalidValue", "no protocol name")
            name = names[0]
            body = cmd.split(name, 1)[1].strip()
            self.protocols[name] = body
            return ok()
        if leaf in ("RunProtocol", "RProtocol", "RP"):
            names = [p for p in parts[1:] if not p.startswith("-")]
            if not names:
                return err("InvalidValue", "no protocol")
            name = names[0]
            if name not in self.protocols:
                return err("NoSuchProtocol", f"no protocol {name}")
            title = names[1] if len(names) > 1 else name
            self._start_run(name, title)
            return f"NEXT {tag}"                            # NEXT = started; the OK would come only when the run ends
        if leaf in ("CONTinue", "CONT"):
            if self.run and self.run["holding"]:
                self.run["holding"] = False
                self.run["step"] += 1                       # leave the hold step
                return f"NEXT {tag}"                         # resumed; OK would come only at run end (like RunProtocol)
            return err("NotHolding", "not in a hold")
        if leaf in ("AbortRun", "ARun", "AR", "ABORt"):
            self._finish_run()
            return ok()
        if leaf in ("PAUSe", "PAUS"):
            if self.run:
                self.run["paused"] = True
            return [f"NEXT {tag}", ok()]
        if leaf in ("RESume", "RES"):
            if self.run:
                self.run["paused"] = False
            return [f"NEXT {tag}", ok()]
        if head == "RUNS:NEW":
            self.runs.add(parts[1] if len(parts) > 1 else "")
            return ok()
        if leaf in ("EXISTS?", "EXISTS"):
            return ok("True" if (parts[1] if len(parts) > 1 else "") in self.runs else "False")
        if leaf in ("LIST?", "LIST"):
            return ok("<multiline.reply>\n" + "\n".join(sorted(self.runs)) + "\n</multiline.reply>")
        if leaf in ("WRITe", "WRIT"):
            return ok()
        if leaf in ("READ?", "READ"):
            return ok("")
        if leaf in ("DELete", "DEL"):
            self.runs.discard(parts[1] if len(parts) > 1 else "")
            return ok()
        if leaf == "QUIT":
            return ok()
        if head == "DOCument:NEW":
            name = parts[1] if len(parts) > 1 else ""
            if name in self.docs:
                return err("DocumentExists", f"Document instance exists: '{name}'")
            self.docs.add(name)
            return ok()
        mt = re.fullmatch(r"TBC:(TestVoltageMonitor|TestSensoRs|TestFaultSensors|TestNvramKeys|TestTempSensor)", head)
        if mt:
            if len(parts) < 2 or not parts[1].isdigit():
                return err("InvocationError", "The required argument 'boardnumber' is missing")
            if mt[1] != "TestTempSensor" and "DetailReport" not in self.docs:
                return err("NoSuchDocument", '-name="DetailReport"')
            if mt[1] in self.selftest_fail:
                return err("TestFailed", f"{mt[1]} reported a failure")
            return ok()
        diag = self._diagnostic(head)
        if diag is not None:
            return ok(diag)
        return err("UnknownCommand", f"-command={head}")

    # ---- the diagnostic tree ----

    def _diagnostic(self, head):
        m = re.fullmatch(r"SYSTem:(\w+)\?", head)
        if m:
            return {"VERSion": "1.6.2.RC2", "BUILD": "001", "HDD": "6134", "MEMory": '"347800 kB"',
                    "OperatingSystem": f'"Linux/armv7l 2.6.35 simpliamp-{self.serial}"', "DATeTime": '"2026-12-28 23:40"',
                    "PRODuct": "SimpliAmp", "USeableSPace": "5600", "TimeZONe": "UTC"}.get(m[1])
        m = re.fullmatch(r"SYSTem:SETTing:(\w+)\?", head)
        if m:
            return {"HOSTname": f"simpliamp-{self.serial}", "NICKname": "bench cycler"}.get(m[1], "")
        m = re.fullmatch(r"TBC:(\w+)\?", head)
        if m:
            return {"BID": "17", "BlockCount": "1", "BoaRDCount": str(self.boards), "BootVersion": "1",
                    "FirmwareVersion": "11", "HardwareVersion": "1", "SerialNumber": "7000000"}.get(m[1])
        m = re.fullmatch(r"TBC1:TBC:(\w+)\?", head)
        if m:
            return self._ctrl_field(m[1])
        m = re.fullmatch(r"TBC:Board(\d+):(\w+)\?", head)
        if m:
            return self._board_field(int(m[1]), m[2])
        m = re.fullmatch(r"TBC:Board(\d+):Sensor(\d+):(\w+)\?", head)
        if m:
            return {"READing": "36.8", "TYPe": "Thermal"}.get(m[3], "0") if int(m[1]) <= self.boards else None
        m = re.fullmatch(r"TBC:Board(\d+):Driver(\d+):(\w+)\?", head)
        if m:
            return {"OUTput": "0.5", "TYPe": "TEC"}.get(m[3], "0") if int(m[1]) <= self.boards else None
        m = re.fullmatch(r"TBC:Board(\d+):Zone1:(\w+)\?", head)
        if m:
            return {"SetPoint": "25.0", "ControllerState": "Idle"}.get(m[2], "0") if int(m[1]) <= self.boards else None
        return None

    def _ctrl_field(self, f):
        rails = {"Input3VREADing": "3.30", "Input5VREADing": "4.98",
                 "Input12VREADing": self.ctrl_rail_bad if self.ctrl_rail_bad else "11.98", "Input24VREADing": "23.85"}
        if f in rails:
            return rails[f]
        if f in ("OverCurrentFaults", "OverVoltageFaults", "CoverOverTemperatureFaults", "BlockOverTemperatureFaults"):
            return str(self.faults)
        return {"BlockTemperatures": "36.7 36.8 36.9", "CoverTemperatures": "47.2",
                "SampleTemperatures": "36.7 36.8 36.9", "HeatSinkTemperatures": "36.8", "CoverCurrent": "0.046",
                "FanCurrent": "0.015", "EdgeHeaterCurrent": "0.01", "TECCurrent": "0.3", "TECVoltage": "0",
                "LifeCycleCount": "1764", "LifeDegreesClimbed": "20456", "SensorCount": "13", "DriverCount": "3",
                "ZoneCount": "1"}.get(f, "0")

    def _board_field(self, b, f):
        if b > self.boards:
            return None
        cover = b == 4
        rails = {"Input3VREADing": "3.30", "Input5VREADing": "4.98", "Input12VREADing": "11.98",
                 "Input24VREADing": self.rail_bad if (self.rail_bad and b == 2) else "23.85"}
        if f in rails:
            return rails[f]
        if f in ("OverCurrentFaults", "OverVoltageFaults", "BlockOverTemperatureFaults"):
            return str(self.faults) if not cover else "ERR"   # (the cover board has no such counter)
        return {"TYPe": "CoverBoard" if cover else "ZoneBoard", "ApplicationVERsion": "11",
                "FirmwareVersion": "6" if cover else "11", "HardwareVersion": "1", "BootVersion": "1",
                "SerialNumber": str(7000009 if cover else 7000000 + b), "NodeAddress": str(b),
                "LifeCycleCount": "0" if cover else "1764", "LifeDegreesClimbed": "0" if cover else "20456",
                "TECCurrent": "0.3", "TECVoltage": "0", "SensorCount": "14" if cover else "13",
                "DriverCount": "4" if cover else "3"}.get(f, "0")

    def _start_run(self, name: str, title: str) -> None:
        stages = _parse_protocol(self.protocols[name])
        estimate = sum(st["repeat"] * sum((0 if s["hold"] == float("inf") else max(s["hold"], 0)) for s in st["steps"])
                       for st in stages) or 1.0
        self.run = {"protocol": name, "title": title, "mode": "Run", "stages": stages, "stage": 0, "cycle": 0, "step": 0,
                    "in_step": 0.0, "elapsed": 0.0, "estimate": estimate, "paused": False, "holding": False,
                    "step_s": self.step_s}

    # ---- for tests ----

    def fake_run(self, title: str = "t", holding: bool = False, remaining: float = 100.0) -> None:
        """Put a run in progress without compiling a protocol: for the driver's status/act tests."""
        with self.lock:
            self.run = {"protocol": title, "title": title, "mode": "Run",
                        "stages": [{"repeat": 1, "steps": [{"temp": 95.0, "hold": float("inf") if holding else 30.0}]}],
                        "stage": 0, "cycle": 0, "step": 0, "in_step": 0.0, "elapsed": 0.0, "estimate": remaining,
                        "paused": False, "holding": holding, "step_s": 1e9}
            self.block["on"], self.block["target"], self.cover["on"] = True, 95.0, True

    def finish_now(self) -> None:
        with self.lock:
            self._finish_run()

    def close(self) -> None:
        self.open = False
        for conn in list(self.connections):
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
        self.thread.join(2)
        try:
            self.server.close()
        except OSError:
            pass


def _parse_protocol(body: str) -> list[dict]:
    """A protocol body (STAGe/STEP/RAMP/HOLD) into stages, as the model needs: enough of the real grammar for tests."""
    import re
    stages: list[dict] = []
    stage = None
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("<") or line.startswith("</"):
            continue
        head = line.split(" ", 1)[0].upper()
        if head.startswith("STAG"):
            repeat = 1
            m = re.search(r"-repeat=(\d+)", line)
            if m:
                repeat = int(m[1])
            stage = {"repeat": repeat, "steps": []}
            stages.append(stage)
        elif head.startswith("STEP"):
            if stage is not None:
                stage["steps"].append({"temp": 25.0, "hold": 0.0})
        elif head.startswith("RAMP") or head.startswith("BLOCKRAMP") or head.startswith("BRAMP"):
            temps = [float(p) for p in line.split()[1:] if not p.startswith("-")]
            if stage and stage["steps"] and temps:
                stage["steps"][-1]["temp"] = temps[0]
        elif head.startswith("HOLD"):
            args = [p for p in line.split()[1:] if not p.startswith("-")]
            if stage and stage["steps"]:
                stage["steps"][-1]["hold"] = float(args[0]) if args else float("inf")
    return [st for st in stages if st["steps"]]
