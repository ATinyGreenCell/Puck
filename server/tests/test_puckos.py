"""An instrument that runs PuckOS, seen from Puck (machines/puckos.py, runs.py): on the dashboard, out loud, and watched over.

What these hold:
- Puck and the instrument prove to each other that they have the key; a line that anybody changed on its way isn't taken, in either
  direction, and Puck says what is wrong in words;
- what can be asked of it is what it says itself, at that moment: Puck knows no instrument. What Puck can't draw is left out;
- a protocol is started by voice only after the instrument's own question and a clear yes, only as it was described, only where
  Puck may ("start"), and from your own watch or puck;
- a run that was stopped is never said to have finished.

Most of it is tried on PuckOS itself, built here from puckos/ with its simulated block, not on a stand-in: that would only say
what whoever wrote it thought of. (So these take real time: another program's.)"""

import asyncio
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_machines import Folder  # noqa: E402
from test_panels import are_as_they_should  # noqa: E402

from puck_server import commands, machines  # noqa: E402
from puck_server.machines import Machine, Reading, alerts, kinds, panel, puckos, runs  # noqa: E402

HERE = Path(__file__).resolve().parents[2] / "puckos"
COMPILER = shutil.which(os.environ.get("CC", "gcc"))
KEY = "K7QF-2M9T-XW4B-H8DR-6NCP"


def program() -> Path:
    """PuckOS, built for this computer: by whoever comes first (some of these run at the same time)."""
    out = HERE / "build"
    out.mkdir(exist_ok=True)
    with open(out / "being-built", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        made = subprocess.run(["./build.sh", "linux"], cwd=HERE, env={**os.environ, "PUCKOS_BUILD": str(out)}, capture_output=True,
                              text=True, timeout=100)
    if made.returncode:
        raise RuntimeError(f"PuckOS doesn't build:\n{made.stderr[-3000:]}")
    return out / "puckos"


def free_port() -> int:
    """One that nothing has, below those the system hands out by itself: let go of here, such a one could be somebody else's before
    PuckOS opens it."""
    while True:
        with contextlib.suppress(OSError), socket.create_server(("127.0.0.1", random.randrange(20000, 32000))) as s:
            return s.getsockname()[1]


class Instrument:
    """PuckOS at work, with a block that is reckoned instead of heated."""

    def __init__(self, keep: str, port: int = 0, speed: float = 1, puck: str = "yes", **more) -> None:
        self.port, self.key, self.keep = port or free_port(), "", keep
        self.p = subprocess.Popen([str(program()), f"keep={keep}", "block=sim", "screen=none", f"port={self.port}", f"speed={speed:g}",
                                   *([f"puck={puck}"] if puck else []), *(f"{k}={v}" for k, v in more.items())],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        if puck == "yes":
            for line in self.p.stdout:
                if line.startswith("key "):
                    self.key = line.split()[1]
                    break
        until = time.monotonic() + 10
        while time.monotonic() < until:   # (it answers, and has felt its block once)
            with contextlib.suppress(OSError):
                if puck != "yes":
                    socket.create_connection(("127.0.0.1", self.port), 1).close()
                    return
                w = puckos.connect("127.0.0.1", self.port)
                with contextlib.closing(w):
                    if puckos.Line(w, puckos.key_of(self.key)).ask("how")["heard"]:
                        return
            time.sleep(0.02)
        raise RuntimeError("it doesn't answer")

    def close(self) -> None:
        self.p.terminate()
        self.p.wait(10)
        self.p.stdout.close()


SHORT = "PuckOS protocol 1\nname: Short one\nvolume: 20\nlid: 0\n\nstage x2\n  40 for 4s\n  30 for 4s\n"
WAITS = "PuckOS protocol 1\nname: Add the enzyme\nvolume: 20\nlid: 0\n\nstage x1\n  40 for 5s\n  30 forever\n  40 for 5s\n"


@unittest.skipUnless(COMPILER and HERE.is_dir(), "no C compiler here")
class AtTheBench(Folder, unittest.IsolatedAsyncioTestCase):
    """Puck and an instrument. (In real time: it is another program that keeps it. quick.py can't put that one's clock forward.)"""

    def setUp(self):
        super().setUp()
        panel._now.clear()
        puckos._KNOWN.clear()
        puckos.LOOKS._last.clear()
        for patch in (mock.patch.object(machines, "ACT_GRACE_S", 0.0), mock.patch.object(alerts, "WATCHER", alerts.Watcher())):
            patch.start()
            self.addCleanup(patch.stop)

    def there(self, scopes=("read", "act", "start"), key: str | None = None, **more) -> Machine:
        keep = tempfile.mkdtemp(dir=self.tmp.name)
        self.it = Instrument(keep, **more)
        self.addCleanup(lambda: self.it.close())
        machines.set_secret("seymour", {"token": self.it.key if key is None else key})
        return self.enrol(id="seymour", called="Seymour", kind="puckos", address=f"127.0.0.1:{self.it.port}", scopes=scopes, aliases=())

    def line(self, m: Machine):
        return puckos._open(m, machines.secret(m.id))

    async def until(self, m: Machine, state: str, longest_s: float = 15.0) -> Reading:
        end = time.monotonic() + longest_s
        while (r := await machines.status(m)).state != state and time.monotonic() < end:
            await asyncio.sleep(0.05)
        self.assertEqual(r.state, state, r.lines)
        return r

    async def say(self, text: str, m: Machine | None = None) -> list[str]:
        """What Puck says to this, and `offered`: what a yes would do then."""
        self.offered = None
        cmd = commands.parse(text) if isinstance(text, str) else text
        self.assertIsNotNone(cmd, text)

        def offer(it, what):
            self.offered = (it, what)
        return [line async for line in machines.speak(cmd, offer=offer, doing=lambda act: None)]

    def seen(self, m: Machine, r: Reading) -> list[str]:
        """What its owner is told after such a look (alerts.py)."""
        return [a.text for a in alerts.WATCHER.look({m.id: (m, r)}, time.monotonic())]

    # -- how it is --

    async def test_how_it_is(self):
        m = self.there()
        r = await machines.status(m)
        self.assertRegex(r.lines[0], r"^Seymour is idle, with the block at 2\d degrees\.$")
        self.assertEqual((r.ok, r.busy, r.state, r.job), (True, False, "idle", ""))
        self.assertEqual((await self.say("How is Seymour?"))[0], r.lines[0])

    async def test_with_the_wrong_key_none_or_nobody_let_in_it_says_so(self):
        m = self.there(key="K7QF-2M9T-XW4B-H8DR-6NCP")
        r = await machines.status(m)
        self.assertEqual((r.ok, r.lines), (False, ["Seymour didn't let me in: that isn't the key on its screen."]))
        for none in ("", "my dog's name", "K7QF-2M9T"):
            machines.set_secret(m.id, {"token": none})
            self.assertIn("Its page about Puck shows it", (await machines.status(m)).lines[0])
        # typed as people type it
        machines.set_secret(m.id, {"token": self.it.key.lower().replace("-", " ").replace("0", "o").replace("1", "l")})
        self.assertTrue((await machines.status(m)).ok)
        self.it.close()
        self.assertRegex((await machines.status(m)).lines[0], r"^I can't reach Seymour: 127\.0\.0\.1 is there, but nothing in it answers at port \d+\.$")
        self.it = Instrument(tempfile.mkdtemp(dir=self.tmp.name), port=self.it.port, puck="")
        self.assertIn("Its page about Puck says whether it lets me in", (await machines.status(m)).lines[0])

    # -- its tab --

    async def asked(self, m: Machine, control: str, sure: bool = False, **given) -> panel.Job:
        job = panel.start(m, puckos.PANEL, control, given, sure=sure)
        self.assertTrue(await panel.over(job, 10))
        json.dumps(job.told(), allow_nan=False)
        return job

    async def test_its_tab_shows_what_can_be_asked_of_it_now_and_does_it(self):
        m = self.there(speed=20)
        self.assertEqual(panel.described(m, puckos.PANEL)["controls"], [], "it hasn't been asked yet")
        live = await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertEqual((live.here, live.trouble, live.why_not), (True, "", {}))
        self.assertEqual(live.chips[0], ("idle", "off"))
        self.assertIn("The instrument", [f["title"] for f in live.facts])
        json.dumps(panel.shown(live), allow_nan=False)
        self.assertEqual([c.id for c in puckos.PANEL.asks(m)], ["run", "hold"])
        are_as_they_should(self, puckos.PANEL.asks(m), protocol="Colony PCR")
        run = puckos.PANEL.control(m, "run")
        self.assertTrue(run.main and run.sure)
        kept = [c.id for c in run.fields[0].choices]
        self.assertIn("Colony PCR", kept)
        self.assertEqual(len(kept), 8)
        self.assertRegex(next(c.about for c in run.fields[0].choices if c.id == "Colony PCR"), r"^3\d cycles · 1 h \d\d · 25 µL · Everyday$")
        with self.assertRaisesRegex(panel.Bad, "Protocol: it needs one"):
            panel.start(m, puckos.PANEL, "run", {})
        with self.assertRaisesRegex(panel.Bad, "Protocol: one of"):
            panel.start(m, puckos.PANEL, "run", {"protocol": "Nothing"})
        with self.assertRaisesRegex(panel.Refused, "Start it\\?"):
            panel.start(m, puckos.PANEL, "run", {"protocol": "Colony PCR"})
        job = await self.asked(m, "run", sure=True, protocol="Colony PCR", called="plate 3", volume="50")
        self.assertTrue(job.ok, job.told()["lines"])
        self.assertRegex(job.reading.lines[0], r"^Seymour has begun plate 3, with Colony PCR, and takes about 1 hour \d+ minutes\.$")
        r = await self.until(m, "printing")
        self.assertEqual((r.job, r.busy, r.percent is not None), ("plate 3", True, True))
        live = await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertEqual([(c.id, c.main) for c in puckos.PANEL.asks(m) if c.id != "skip"], [("pause", True), ("stop", True)], "what can be done now, on top")
        self.assertEqual(live.why_not, {"run": "It is at work already.", "hold": "It is at work already."})
        self.assertIn(["volume", "50 µL"], live.facts[0]["rows"])
        # (one that isn't on the tab just now is asked for all the same, and it says why not)
        job = await self.asked(m, "resume")
        self.assertEqual((job.ok, job.reading.lines), (False, ["Not at this moment."]))
        self.assertTrue((await self.asked(m, "pause")).ok)
        self.assertEqual((await self.until(m, "paused")).job, "plate 3")
        self.assertTrue((await self.asked(m, "resume")).ok)
        await self.until(m, "printing")
        self.assertTrue((await self.asked(m, "stop", sure=True)).ok)
        r = await self.until(m, "stopped")
        self.assertEqual((r.job, r.busy), ("plate 3", False))
        live = await asyncio.to_thread(puckos.PANEL.live, m)
        ran = next(f for f in live.facts if f["title"] == "What ran on it last")
        self.assertEqual(ran["rows"][0][0], "plate 3")
        self.assertRegex(ran["rows"][0][1], r"^\d\d:\d\d, stopped by Puck, at ")

    async def test_a_temperature_without_a_protocol(self):
        m = self.there(speed=30)
        await asyncio.to_thread(puckos.PANEL.live, m)
        with self.assertRaisesRegex(panel.Bad, "Block: from"):
            panel.start(m, puckos.PANEL, "hold", {"temp": 300})
        job = await self.asked(m, "hold", temp=37, lid=0, minutes=1)
        self.assertEqual(job.reading.lines, ["Seymour goes to 37 degrees, for 1 minute."])
        r = await machines.status(m)
        self.assertEqual((r.state, r.job), ("printing", "the hold at 37 degrees"), "it comes to an end, which is news")
        self.assertEqual((await self.until(m, "finished")).job, "the hold at 37 degrees")

    async def test_a_protocol_changed_since_the_page_was_drawn_isn_t_started(self):
        m = self.there()
        with self.line(m) as line:
            self.assertTrue(line.ask("keep", text=SHORT)["ok"])
        await asyncio.to_thread(puckos.PANEL.live, m)
        with self.line(m) as line:
            self.assertTrue(line.ask("keep", text=SHORT.replace("40 for 4s", "95 for 4s"), instead=True)["ok"])
        job = await self.asked(m, "run", sure=True, protocol="Short one")
        self.assertEqual((job.ok, job.reading.lines), (False, ["Short one was changed a moment ago."]))
        await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertTrue((await self.asked(m, "run", sure=True, protocol="Short one")).ok)

    # -- out loud --

    async def test_a_protocol_is_started_after_its_question_and_a_yes_and_its_end_is_told(self):
        m = self.there(speed=20)
        with self.line(m) as line:
            self.assertTrue(line.ask("keep", text=SHORT)["ok"])
        out = await self.say("Run short one on Seymour, called plate 7.")
        self.assertRegex(out[0], r"^Short one, on Seymour: 2 cycles, about .*, 20 microliters\.$")
        self.assertEqual(out[1:], ["Is the plate in, and the lid closed? Say yes to start it."])
        self.assertEqual((await machines.status(m)).state, "idle", "nothing yet")
        go, what = self.offered
        self.assertEqual((go.kind, go.label, go.called, what), ("machine_run_go", "seymour", "plate 7", "start Short one on Seymour"))
        out = await self.say(go)
        self.assertEqual(out[0], "Starting Short one on Seymour.")
        self.assertRegex(out[1], r"^Seymour has begun plate 7, with Short one, and takes about ")
        self.assertEqual(out[2], "I'll tell you when it's done.")
        self.assertEqual(alerts.WATCHER.seen["seymour"].state, "printing")
        self.assertIn("I've started Short one on Seymour already.", machines.said_yes_before("Short one"))
        r = await self.until(m, "finished")
        self.assertEqual(self.seen(m, r), ["Seymour finished plate 7."])
        with self.line(m) as line:
            line.ask("do", what="seen")
        self.assertEqual(self.seen(m, await machines.status(m)), [], "once")

    async def test_what_was_described_is_what_is_started(self):
        m = self.there()
        with self.line(m) as line:
            line.ask("keep", text=SHORT)
        await self.say("Run the short one protocol on Seymour.")
        go, _ = self.offered
        with self.line(m) as line:
            line.ask("keep", text=SHORT.replace("x2", "x40"), instead=True)
        self.assertEqual((await self.say(go))[1:], ["Short one was changed a moment ago."])
        self.assertEqual((await machines.status(m)).state, "idle")

    async def test_which_one_is_asked_never_guessed(self):
        m = self.there()
        out = await self.say("Start PCR on Seymour.")
        self.assertRegex(out[0], r"^Which one\? .*, or \d more\.$")
        self.assertIsNone(self.offered)
        out = await self.say("Run gibson on Seymour.")
        self.assertRegex(out[0], r"^Nothing called gibson is kept on Seymour\. There is ")
        for said, name in (("Run golden gate on Seymour.", "Golden Gate, BsaI"), ("Start Seymour with touchdown.", "Touchdown PCR"),
                           ("Seymour, run annealing oligos.", "Annealing oligos"), ("Begin the high fidelity PCR protocol on Seymour.", "High fidelity PCR")):
            await self.say(said)
            self.assertIsNotNone(self.offered, said)
            self.assertEqual(self.offered[1], f"start {name} on Seymour")
        self.assertRegex((await self.say("What protocols are on Seymour?"))[0], r"^8 protocols are kept on Seymour: ")
        self.assertEqual(m.id, "seymour")

    async def test_where_puck_may_not_or_the_instrument_can_t_nothing_is_offered(self):
        m = self.there(scopes=("read", "act"))
        self.assertIn("I may not start anything on Seymour", (await self.say("Run colony PCR on Seymour."))[0])
        m = self.enrol(id="seymour", called="Seymour", kind="puckos", address=m.address, scopes=("read", "act", "start"), aliases=())
        machines.stand_down(True)
        self.assertIn("I'm standing down", (await self.say("Run colony PCR on Seymour."))[0])
        machines.stand_down(False)
        await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertTrue((await self.asked(m, "run", sure=True, protocol="Colony PCR")).ok)
        self.assertEqual(await self.say("Run touchdown on Seymour."), ["I can't start anything on Seymour now. It is at work already."])
        self.assertIsNone(self.offered)

    async def test_pause_go_on_and_a_stop_that_asks_first(self):
        m = self.there(speed=5)
        self.assertRegex((await self.say("Stop Seymour."))[0], r"^There's nothing to stop: Seymour is idle")
        self.assertRegex((await self.say("Seymour, go on."))[1], r"^Seymour isn't waiting for me: it is idle")
        await asyncio.to_thread(puckos.PANEL.live, m)
        await self.asked(m, "run", sure=True, protocol="Colony PCR")
        await self.until(m, "printing")
        out = await self.say("Pause the run on Seymour.")
        self.assertEqual(out, ["Pausing Seymour.", "Seymour is paused, and stays at the temperature it is at."])
        r = await self.until(m, "paused")
        self.assertEqual(self.seen(m, r), [], "Puck's own pause is no news")
        out = await self.say("Let Seymour go on.")
        self.assertEqual(out, ["Letting Seymour go on.", "Seymour goes on."])
        r = await self.until(m, "printing")
        self.assertEqual(self.seen(m, r), [])
        for said in ("Stop Seymour.", "Stop the run on Seymour.", "Switch Seymour off."):
            out = await self.say(said)
            self.assertRegex(out[0], r"^Seymour .*Colony PCR, .*\. Stop it for good\? It can't go on after that\. Say yes, and I will\.$")
            self.assertEqual((self.offered[0].text, self.offered[1]), ("stop_now", "stop Seymour"))
        self.assertEqual((await machines.status(m)).state, "printing")
        out = await self.say(self.offered[0])
        self.assertEqual(out, ["Stopping Seymour.", "Seymour has stopped, and everything goes off."])
        r = await self.until(m, "stopped")
        self.assertEqual(self.seen(m, r), [], "they asked for it")

    async def test_stopped_at_its_screen_it_hasn_t_finished_and_a_wait_is_told(self):
        m = self.there(speed=20)
        with self.line(m) as line:
            line.ask("keep", text=WAITS)
        await self.say("Run add the enzyme on Seymour.")
        await self.say(self.offered[0])
        r = await self.until(m, "attention")
        self.assertRegex(" ".join(self.seen(m, r)), r"^Seymour needs you: it stopped Add the enzyme")
        self.assertIn("waits for you in the middle of Add the enzyme", r.lines[0])
        with self.line(m) as line:   # (whoever stands there)
            self.assertTrue(line.ask("do", what="stop")["ok"])
        r = await self.until(m, "stopped")
        self.assertEqual(self.seen(m, r), ["Seymour's run, Add the enzyme, was stopped."])

    async def test_after_a_power_cut_it_goes_on_only_once_somebody_says_so(self):
        m = self.there(speed=20)
        await asyncio.to_thread(puckos.PANEL.live, m)
        with self.line(m) as line:   # (whatever the settings are to begin with)
            line.ask("do", what="run", **{"with": {"protocol": "Colony PCR"}})
        await asyncio.sleep(1.5)
        self.it.p.kill()
        self.it.p.wait(5)
        self.it.p.stdout.close()
        old = self.it.key
        self.it = Instrument(self.it.keep, port=self.it.port, speed=20)
        self.assertEqual(self.it.key, old)
        end = time.monotonic() + 10
        while (r := await machines.status(m)).acting and time.monotonic() < end:
            await asyncio.sleep(0.1)
        self.assertIn(r.state, ("attention", "printing"), r.lines)
        if r.state == "attention":   # (cut short enough, it may go on by itself: its own setting)
            out = await self.say("Seymour, go on.")
            self.assertIn("only you can say. Shall I let it go on?", out[0])
            out = await self.say(self.offered[0])
            self.assertEqual(out[0], "Letting Seymour go on.")
        await self.until(m, "printing")


# ---- what comes over the line ----

class Stranger:
    """Something at that address that isn't quite what it should be. tricks: what it does wrong."""

    def __init__(self, **tricks) -> None:
        self.t, self.asked, self.key = tricks, [], KEY.replace("-", "").encode()
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                c, _ = self.s.accept()
                with c, contextlib.suppress(OSError, ValueError, KeyError):
                    self._one(c)

    def _one(self, c: socket.socket) -> None:
        t, f = self.t, c.makefile("rb")
        mac = lambda what, a, b: hmac.new(self.key, f"puckos v1 {what}|{a}|{b}".encode(), hashlib.sha256)   # noqa: E731
        if "first" in t:
            c.sendall(t["first"])
            return
        n = "ab" * 16
        c.sendall(json.dumps({"type": "challenge", "v": t.get("v", 1), "nonce": n}).encode() + b"\n")
        hello = json.loads(f.readline())
        self.asked.append(hello)
        whose = "00" * 32 if t.get("impostor") else mac("welcome", hello["cnonce"], n).hexdigest()
        c.sendall(json.dumps({"type": "welcome", "v": 1, "mac": whose}).encode() + b"\n")
        session, seq = mac("session", n, hello["cnonce"]).digest(), 0
        while line := f.readline():
            asked, seq = json.loads(line[65:]), seq + 1
            self.asked.append(asked)
            text = json.dumps({"ok": True, "re": t.get("re", asked["seq"]), "seq": seq, **t.get(asked["ask"], {})}, ensure_ascii=False).encode()
            seal = hmac.new(session, t.get("way", b"I") + text, hashlib.sha256).hexdigest().encode()
            c.sendall(seal + b" " + (text.replace(b"idle", b"runs") if t.get("changed") else text) + b"\n")

    def close(self) -> None:
        self.s.close()


class WhatComesOverTheLine(Folder, quick.Case):
    def setUp(self):
        super().setUp()
        panel._now.clear()
        puckos._KNOWN.clear()
        puckos.LOOKS._last.clear()

    def there(self, **tricks) -> Machine:
        self.it = Stranger(**tricks)
        self.addCleanup(self.it.close)
        machines.set_secret("seymour", {"token": KEY})
        return self.enrol(id="seymour", called="Seymour", kind="puckos", address=f"127.0.0.1:{self.it.port}", aliases=())

    HOW = {"how": {"state": "idle", "says": "is idle, with the block at 23 degrees", "can": ["run"]}}

    async def test_a_changed_line_another_s_or_one_said_again_isn_t_taken(self):
        for trick, said in (({"changed": True}, "sent an answer that isn't its own"), ({"way": b"P"}, "sent an answer that isn't its own"),
                            ({"re": 7}, "answered something else than I had asked"), ({"v": 2}, "speaks a newer PuckOS than I know"),
                            ({"first": b"HTTP/1.1 400 Bad Request\r\n\r\n"}, "doesn't answer as PuckOS does"), ({"first": b""}, "hung up on me"),
                            ({"first": b"x" * (1 << 18)}, "I can't reach Seymour"), ({"first": b"[" * 5000 + b"\n"}, "doesn't answer as PuckOS does")):
            with self.subTest(said):
                m = self.there(**self.HOW, **trick)
                r = await machines.status(m)
                self.assertFalse(r.ok)
                self.assertIn(said, r.lines[0])
        m = self.there(**self.HOW)
        self.assertEqual((await machines.status(m)).lines, ["Seymour is idle, with the block at 23 degrees."])

    async def test_one_that_can_t_show_that_it_has_the_key_is_asked_nothing(self):
        m = self.there(**self.HOW, impostor=True)
        self.assertIn("couldn't show that it has my key, so I asked it nothing", (await machines.status(m)).lines[0])
        self.assertEqual([a.get("type") for a in self.it.asked], ["hello"])
        self.assertNotIn(KEY.replace("-", ""), json.dumps(self.it.asked), "the key itself never goes over the line")

    async def test_rubbish_costs_what_it_is_in_and_no_more(self):
        rubbish = [None, 7, "x", [], {}, [[]], {"id": 5}, {"id": "a b", "label": "x"}, float("inf"), "\x1b[2J" * 30]
        for v in rubbish:
            with self.subTest(repr(v)[:20]):
                m = self.there(how={"state": v, "says": v, "can": v, "cannot": v, "chips": v, "facts": v, "also": v, "job": v, "percent": v,
                                    "last": v, "kept": "1", "trouble": v},
                               about={"controls": v}, protocols={"protocols": v, "next": v}, runs={"runs": v, "next": v})
                r = await machines.status(m)
                self.assertTrue(r.ok, r.lines)
                self.assertTrue(all(isinstance(x, str) and x.isprintable() and len(x) < 400 for x in r.lines), r.lines)
                live = await asyncio.to_thread(puckos.PANEL.live, m)
                json.dumps(panel.shown(live))
                self.assertEqual(puckos.PANEL.asks(m), ())
                self.assertTrue(puckos.PUCKOS.runs(m, {}).why_not)

    async def test_a_setting_puck_can_t_draw_leaves_its_control_out_and_nothing_else(self):
        m = self.there(how={"state": "idle", "says": "is idle", "can": ["spin", "shake", "tilt"], "cannot": {"glow": "Its lamp is out."}},
                       about={"controls": [{"id": "spin", "label": "Spin", "about": "It spins.", "main": True, "sure": "Spin it?",
                                            "fields": [{"id": "rpm", "label": "Speed", "type": "number", "value": 300, "low": 60, "high": 900, "unit": "rpm"},
                                                       {"id": "way", "label": "Way", "type": "choice", "value": "left",
                                                        "choices": [{"id": "left", "label": "Left"}, {"id": "right", "label": "Right"}]},
                                                       {"id": "soft", "label": "Softly", "type": "switch", "value": True}]},
                                           {"id": "shake", "label": "Shake", "about": "It shakes.", "fields": [{"id": "how", "label": "How", "type": "hologram"}]},
                                           {"id": "glow", "label": "Glow", "about": "It glows.", "fields": []},
                                           {"id": "hum", "label": "Hum", "about": "It hums.", "fields": []}]})
        live = await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertEqual(live.why_not, {"glow": "Its lamp is out."})
        told = panel.described(m, puckos.PANEL)["controls"]
        self.assertEqual([(c["id"], c["main"]) for c in told], [("spin", True), ("glow", False)])
        self.assertEqual([(f["type"], f["value"]) for f in told[0]["fields"]], [("number", 300), ("choice", "left"), ("switch", True)])
        self.assertEqual(panel.settle(puckos.PANEL.control(m, "spin"), {"rpm": "450"}), {"rpm": 450.0, "way": "left", "soft": True})
        self.assertIsNone(puckos.PANEL.control(m, "shake"))
        self.assertIsNotNone(puckos.PANEL.control(m, "hum"), "asked for all the same: it may have begun a second ago")

    async def test_its_heating_that_can_t_be_switched_off_is_said_first_of_all(self):
        m = self.there(how={"state": "fault", "says": "has a fault. The block doesn't warm up", "trouble": "The block doesn't warm up.", "not_off": True, "can": []})
        r = await machines.status(m)
        self.assertEqual((r.state, r.trouble), ("error", "Seymour can't switch its heating off. Pull its plug."))
        live = await asyncio.to_thread(puckos.PANEL.live, m)
        self.assertEqual(live.facts[0]["title"], "Look at this")
        self.assertIn("Pull its plug.", live.facts[0]["lines"][0])

    async def test_while_it_looks_what_became_of_a_run_nothing_is_news(self):
        m = self.there(how={"state": "looks", "says": "has just come back, and looks whether plate 3 went on", "job": "plate 3"})
        self.assertTrue((await machines.status(m)).acting)

    async def test_after_a_power_cut_a_stop_sends_end_not_stop(self):
        # In a power cut the waiting run takes `end`, not `stop`; the driver reads its `can` and sends what it wants.
        m = self.there(how={"state": "cut", "says": "waited out a power cut", "can": ["carry_on", "end"]},
                       do={"said": "is stopped, and everything goes off"})
        job = panel.Job(m.id, "stop", "Stopping it")
        r = await asyncio.to_thread(puckos._do, m, machines.secret(m.id), "stop", {}, job)
        self.assertTrue(r.ok, r.lines)
        self.assertEqual([a.get("what") for a in self.it.asked if a.get("ask") == "do"], ["end"])


# ---- what is said ----

class Sentences(Folder):
    def kind(self, text: str) -> tuple:
        cmd = commands.parse(text)
        return (cmd.kind, cmd.label.lower(), cmd.text, cmd.called) if cmd is not None else ("",)   # (a label comes back as it was said)

    def test_what_is_understood(self):
        self.enrol(id="seymour", called="Seymour", kind="puckos", aliases=("the PCR machine",))
        for said, want in {
            "Run colony PCR on Seymour.": ("machine_run", "seymour", "colony pcr", ""),
            "Hey Puck, can you start the colony PCR protocol on the PCR machine please?": ("machine_run", "seymour", "colony pcr", ""),
            "Start Seymour with colony PCR, called plate 3.": ("machine_run", "seymour", "colony pcr", "plate 3"),
            "Start a run on Seymour.": ("machine_run", "seymour", "run", ""),
            "Start Seymour.": ("machine_run", "seymour", "", ""),
            "What protocols are on Seymour?": ("machine_runs", "seymour", "", ""),
            "What can the PCR machine run?": ("machine_runs", "seymour", "", ""),
            "Pause Seymour.": ("machine_act", "seymour", "pause", ""),
            "Seymour, go on.": ("machine_act", "seymour", "go_on", ""),
            "Resume the run on Seymour.": ("machine_act", "seymour", "go_on", ""),
            "Skip this step on Seymour.": ("machine_act", "seymour", "skip", ""),
            "Stop Seymour.": ("machine_act", "seymour", "cancel", ""),
            "Stop the run on Seymour.": ("machine_act", "seymour", "cancel", ""),
            "Turn off Seymour.": ("machine_act", "seymour", "stop", ""),
            "How is Seymour?": ("machine_status", "seymour", "", ""),
            "How's the cycler doing?": ("machine_status", "seymour", "", ""),
            "What can you do with Seymour?": ("machine_can", "seymour", "", ""),
        }.items():
            with self.subTest(said):
                self.assertEqual(self.kind(said), want)
        # (Puck's own steps for a protocol by hand, and what is said of something else, stay what they were)
        for said in ("Run the colony PCR protocol.", "Start a timer for ten minutes.", "I ran colony PCR on Tuesday.", "Note that the run on Seymour failed."):
            with self.subTest(said):
                self.assertNotIn(self.kind(said)[0], ("machine_run", "machine_act", "machine_runs"))

    def test_it_says_what_it_can_do_and_no_more_than_it_may(self):
        m = self.enrol(id="seymour", called="Seymour", kind="puckos", scopes=("read",))
        self.assertEqual(machines.can_say(m), "Seymour is an instrument of yours that runs PuckOS: I can check what it is doing, how far a run is, and how warm it is.")
        m = self.enrol(id="seymour", called="Seymour", kind="puckos", scopes=("read", "act", "start"))
        self.assertIn("start one of the protocols kept on it, once you say that all is in place", machines.can_say(m))

    def test_a_name_is_found_as_it_is_heard(self):
        kept = [runs.Run(n) for n in ("Colony PCR", "Colony PCR 2", "High fidelity PCR", "Golden Gate, BsaI", "Phusion 3kb", "Test")]
        for said, want in {"colony pcr": ["Colony PCR"], "colony pcr 2": ["Colony PCR 2"], "colony": ["Colony PCR", "Colony PCR 2"], "golden gate": ["Golden Gate, BsaI"],
                           "high fidelity": ["High fidelity PCR"], "coloni pcr": ["Colony PCR"], "gibson": [], "": [], "phusion 3 kb": ["Phusion 3kb"]}.items():
            with self.subTest(said):
                self.assertEqual([r.name for r in runs.fits(said, kept)], want)

    def test_the_key_as_people_type_it(self):
        for typed in (KEY, KEY.lower(), KEY.replace("-", ""), f"  {KEY.replace('-', ' ')}\n"):
            self.assertEqual(puckos.key_of(typed), "K7QF2M9TXW4BH8DR6NCP")
        self.assertEqual(puckos.key_of("OIL0-1111-2222-3333-4444"), "01101111222233334444")
        for none in ("", "K7QF", KEY + "A", "U" * 20, "password"):
            self.assertEqual(puckos.key_of(none), "")

    def test_what_is_said_to_its_question(self):
        def read(text):
            return commands.answer_to_offer(text, "machine_run_go", "start Colony PCR on Seymour")
        for want, those in {
            "yes": ("Yes.", "It's in.", "The plate's in, and the lid's closed.", "They're in.", "Yes, it's in, go ahead.", "Start it.", "I've put it in and closed the lid.",
                    "The lid is down.", "The samples are in there.", "It is."),
            "no": ("No.", "Not now.", "Cancel the run.", "Never mind.", "No, don't."),
            "later": ("Not yet.", "The plate isn't in yet.", "The lid is still open.", "Let me close the lid.", "One second."),
            "unsure": ("Okay.", "Is it in?", "Yes, but wait.", "The plate is in, but the lid is open.", "All set.", "Yes, the plate is in the freezer."),
            "": ("What's the weather?", "Set a timer for ten minutes.", "It's in the freezer."),
        }.items():
            for text in those:
                with self.subTest(text):
                    self.assertEqual(read(text), want)
        # (to a print's question they are none: "It's in." says nothing of the bed)
        self.assertNotEqual(commands.answer_to_offer("It's in.", "machine_print_go", "start the P4 case on the Prusa"), "yes")

    def test_a_sentence_to_a_colleague_does_not_start_the_run(self):
        """After "Say yes to start it", a plate going in or a lid shutting that is said to the person at the bench
        ("Put it in.", "Shut the lid.", "The plate's sealed.") is no yes. "The plate's in." alone still answers it."""
        def read(text):
            return commands.answer_to_offer(text, "machine_run_go", "start Colony PCR on Seymour")
        for colleague in ("Put it in.", "Can you put it in?", "Shut the lid.", "Seal the plate.", "The plate's sealed."):
            with self.subTest(colleague):
                self.assertNotEqual(read(colleague), "yes", colleague)
        for answer in ("The plate's in.", "It's in.", "I've put it in.", "The lid is closed.", "They're in there."):
            with self.subTest(answer):
                self.assertEqual(read(answer), "yes", answer)

    def test_behind_the_stop_question_a_bare_verb_counts(self):
        """"Yes, stop!" / "Stop the run." stop; a lone "Stop." stays Puck's own (it is "" here, no yes)."""
        stop = lambda t: commands.answer_to_offer(t, "machine_act", "stop Seymour")
        for yes in ("Yes, stop!", "Stop the run.", "End it.", "Abort it for good.", "Stop it for good."):
            self.assertEqual(stop(yes), "yes", yes)
        self.assertEqual(stop("Stop."), "", "a lone 'Stop.' is Puck's own, not a yes here")
        for no in ("No.", "Don't stop it."):
            self.assertEqual(stop(no), "no", no)
        self.assertEqual(commands.answer_to_offer("Yes, go on!", "machine_act", "let Seymour go on"), "yes")
        self.assertEqual(commands.answer_to_offer("Skip it.", "machine_act", "skip that step on Seymour"), "yes")

    def test_how_a_run_ended_is_read_from_its_record_never_a_false_finish(self):
        """Switched off before it says how a run ended, Puck reads its record; with nothing to read, idle is honest,
        never a false "finished"; an unknown state with a job is still "busy", not idle."""
        Look = puckos.Look
        self.assertEqual(puckos._state_of(Look(how={"state": "idle"})), "idle", "nothing to go on")
        self.assertEqual(puckos._state_of(Look(how={"state": "idle", "last": {"well": True}})), "finished")
        self.assertEqual(puckos._state_of(Look(how={"state": "idle", "last": {"well": False}})), "stopped")
        # switched off since: no "last" in `how`, but its written-down runs still say how the latest ended
        self.assertEqual(puckos._state_of(Look(how={"state": "idle"}, ran=[{"end": "finished the run", "called": "p3"}])), "finished")
        self.assertEqual(puckos._state_of(Look(how={"state": "idle"}, ran=[{"end": "stopped by Puck", "called": "p3"}])), "stopped")
        self.assertEqual(puckos._state_of(Look(how={"state": "mystery", "job": "p3"})), "busy", "unknown, but a job is on")
        self.assertEqual(puckos._state_of(Look(how={"state": "holds", "job": "p3"})), "printing")
        self.assertEqual(puckos._state_of(Look(how={"state": "holds"})), "idle", "an open hold, nothing running")

    def test_the_tabs_run_control_is_a_start_held_to_the_start_scope(self):
        """A protocol run from the tab is a start, so panel.start holds it to the start scope (panel.py), as by voice."""
        controls = puckos._controls(puckos.Look(about={"controls": [
            {"id": "run", "label": "Run a protocol", "fields": []},
            {"id": "pause", "label": "Pause", "fields": []}]}))
        self.assertEqual([(c.id, c.starts) for c in controls], [("run", True), ("pause", False)])


class FakeAdapter:
    """An instrument that keeps two protocols, for a conversation."""
    ACTS: dict = {}

    def __init__(self) -> None:
        self.begun = []

    def runs(self, m, secret):
        return runs.Kept([runs.Run("Colony PCR", "34 cycles, about 1 hour", "aa11"), runs.Run("Touchdown PCR", "40 cycles", "bb22")], "",
                         "Is the plate in, and the lid closed?")

    def begin(self, m, secret, run, called):
        self.begun.append((m.id, run.name, run.sha, called))
        return Reading([f"{m.said} has begun {run.name}."])


class OnYourOwnWatch(Folder, quick.Case):
    """The whole conversation: asked, the instrument's question, the yes in its own words, started."""

    async def asyncSetUp(self):
        import numpy as np
        from test_session import FakeCtx, FakeWS
        from puck_server import session as session_mod
        from puck_server.session import Session
        self.np = np
        self.enrol(id="seymour", called="Seymour", kind="puckos", scopes=("read", "act", "start"), aliases=())
        self.it = FakeAdapter()
        for patch in (mock.patch.object(machines, "ACT_GRACE_S", 0.0), mock.patch.object(machines, "_adapter", lambda kind: self.it),
                      mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0), mock.patch.dict(session_mod._PRINT_OFFERS, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.session_mod = session_mod
        self.new = lambda own=True: Session(FakeWS(), FakeCtx(replies=("Okay, starting it now.",)), "watch" if own else "shortcut", own_key=own)

    async def turn(self, s, text: str) -> str:
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(self.np.zeros(16000, self.np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return " ".join(o["text"] for _, kind, o in s.ws.sent[before:]
                        if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start")

    QUESTION = "Is the plate in, and the lid closed? Say yes to start it."

    async def test_asked_answered_and_started(self):
        s = self.new()
        out = await self.turn(s, "Run colony PCR on Seymour, called plate 3.")
        self.assertIn("Colony PCR, on Seymour: 34 cycles, about 1 hour.", out)
        self.assertTrue(out.endswith(self.QUESTION), out)
        self.assertEqual(self.it.begun, [])
        self.assertIn("Starting Colony PCR on Seymour.", await self.turn(s, "The plate's in, and the lid's closed."))
        self.assertEqual(self.it.begun, [("seymour", "Colony PCR", "aa11", "plate 3")])

    async def test_no_not_yet_and_not_clearly(self):
        for answer, said, then in (("No.", "Okay, I haven't started it.", 0), ("The lid is still open.", "Okay. Say yes to start it, once it's in.", 1),
                                   ("Okay.", self.QUESTION, 1), ("Is it in?", self.QUESTION, 1)):
            with self.subTest(answer):
                self.it.begun.clear()
                s = self.new()
                await self.turn(s, "Run colony PCR on Seymour.")
                self.assertEqual(await self.turn(s, answer), said)
                self.assertEqual(self.it.begun, [])
                await self.turn(s, "Yes.")
                self.assertEqual(len(self.it.begun), then)

    async def test_anything_else_said_lets_it_lapse(self):
        s = self.new()
        await self.turn(s, "Run colony PCR on Seymour.")
        await self.turn(s, "What time is it?")
        await self.turn(s, "Yes.")
        self.assertEqual(self.it.begun, [])

    async def test_a_late_yes_is_told_so_and_never_answered_by_the_model(self):
        s = self.new()
        await self.turn(s, "Run colony PCR on Seymour.")
        offer, at, what = s._meant
        s._meant = (offer, at - self.session_mod.PRINT_OFFER_S - 5, what)
        self.assertEqual(await self.turn(s, "Yes."), self.session_mod.RUN_LAPSED)
        self.assertEqual(self.it.begun, [])

    async def test_what_did_you_say_keeps_it(self):
        s = self.new()
        await self.turn(s, "Run colony PCR on Seymour.")
        self.assertIn("Say yes to start it.", await self.turn(s, "What did you say?"))
        await self.turn(s, "Yes.")
        self.assertEqual(len(self.it.begun), 1)

    async def test_which_one_is_answered_with_its_name(self):
        s = self.new()
        self.assertIn("Which one? Colony PCR or Touchdown PCR.", await self.turn(s, "Start a run on Seymour."))
        self.assertIn(self.QUESTION, await self.turn(s, "The touchdown PCR."))
        await self.turn(s, "Yes.")
        self.assertEqual(self.it.begun, [("seymour", "Touchdown PCR", "bb22", "")])

    async def test_only_your_own_watch_starts_one(self):
        s = self.new(own=False)
        self.assertEqual(await self.turn(s, "Run colony PCR on Seymour."), self.session_mod.RUN_ONLY_YOURS)
        await self.turn(s, "Yes.")
        self.assertEqual(self.it.begun, [])


class ItsRecord(unittest.TestCase):
    def test_it_is_a_kind_like_the_others_and_is_watched_over(self):
        k = kinds.kind_of("puckos")
        self.assertTrue(k.has_panel and k.secret and k.port == 7825)
        self.assertIn("puckos", machines.WATCHED)
        for act in k.says:
            self.assertIn(act, puckos.PUCKOS.ACTS)
        self.assertEqual({a for _, a in k.forms("x")} - set(puckos.PUCKOS.ACTS), set())


if __name__ == "__main__":
    unittest.main()
