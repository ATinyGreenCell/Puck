"""The lab machines and printers, as a review of 2026-12-22 found them (one made without a look at those before it).

What these hold:
- what was sent to a printer, what it did and what is said of it are three things: a connection that breaks is never
  "it didn't start" of a print that runs, nor "it didn't happen" of one that stands still;
- what Puck says it is doing is done, or it is said that it wasn't: an alert, or a watch out of range, is no stop, and
  a tap is one, and is told what it came to;
- of two slices of a part, the newer one is printed, and Puck says that there was another;
- a print on its way to a printer is known for one: it is sent once, never "nothing is printing", and can be stopped
  for as long as its file is going up; Puck restarted in the middle of that, they are told;
- a printer that waits for somebody is told of, and Puck's own pause isn't news -- once it has paused it;
- an alert is had by a watch that was there to hear it, or says so, and until then it is given again: for as long as it
  is so, for an hour if it is over, and across a restart; and one stop is one alarm.
"""

import asyncio
import contextlib
import io
import json
import re
import shutil
import socket
import sys
import threading
import time
import types
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_machines import Folder  # noqa: E402
from test_prints import META  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402

from puck_server import bodies, commands, dash, machines  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.machines import __main__ as cli  # noqa: E402
from puck_server.machines import agent, alerts, instruments, prints  # noqa: E402


class Printer:
    """A Prusa as PrusaLink speaks: its state and job, a file taken in and printed, a pause -- and what a network, or a
    full stick, does in the middle of either."""

    def __init__(self, test, state="IDLE", job=None):
        self.state, self.job, self.material, self.nozzle = state, job, "PETG", 0.4
        self.printed: list[str] = []            # the files it started
        self.took = 0                           # bytes of files that came in
        self.pauses = 0
        self.lose_answer_to = ""                # "upload", "pause": done, and hung up on without a word
        self.hang_up_after = 0                  # ...or hung up on after this much of a file
        self.refuses = 0                        # a status it answers a file with from its headers alone
        self.refuses_a_pause = 0
        self.unreachable = False
        self.after_upload = None                # called instead of starting it
        self.bytes_per_s = 0
        self.receiving = threading.Event()      # a file has begun to come in
        printer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, status, obj=None, **headers):
                data = json.dumps(obj).encode() if obj is not None else b""
                self.send_response(status)
                for k, v in {**headers, "Content-Length": str(len(data))}.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(data)

            def hang_up(self):
                self.close_connection = True
                with contextlib.suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)

            def let_in(self) -> bool:
                if printer.unreachable:
                    self.hang_up()
                elif not self.headers.get("Authorization", "").startswith("Digest "):
                    self.answer(401, WWW_Authenticate='Digest realm="Printer API", nonce="n0"')
                else:
                    return True
                return False

            def do_GET(self):
                if not self.let_in():
                    return
                job = printer.job
                self.answer(200, {"/api/v1/status": {"printer": {"state": printer.state},
                                                     **({"job": {"id": 7, "progress": 41}} if job else {})},
                                  "/api/v1/job": {"id": 7, "file": {"display_name": job}} if job else None,
                                  "/api/v1/info": {"nozzle_diameter": printer.nozzle},
                                  "/api/printer": {"telemetry": {"material": printer.material}}}.get(self.path))

            def do_PUT(self):
                if not self.let_in():
                    return
                if self.path.endswith("/pause"):
                    if printer.refuses_a_pause:
                        return self.answer(printer.refuses_a_pause)
                    printer.pauses += 1
                    printer.state = "PAUSED"
                    return self.hang_up() if printer.lose_answer_to == "pause" else self.answer(204)
                if printer.refuses:
                    self.answer(printer.refuses)
                    return self.hang_up()
                size, body = int(self.headers["Content-Length"]), b""
                printer.receiving.set()
                while len(body) < size:
                    more = self.rfile.read1(65536)
                    body += more
                    printer.took += len(more)
                    if not more or printer.hang_up_after and len(body) >= printer.hang_up_after:
                        return self.hang_up()   # (never all there: nothing to print)
                    if printer.bytes_per_s:
                        time.sleep(len(more) / printer.bytes_per_s)
                if printer.state in ("PRINTING", "BUSY", "PAUSED", "ATTENTION"):
                    return self.answer(409)
                name = urllib.parse.unquote(self.path.rsplit("/", 1)[-1])
                if printer.after_upload is not None:
                    printer.after_upload(name)
                else:
                    printer.start(name)
                return self.hang_up() if printer.lose_answer_to == "upload" else self.answer(201)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)   # (it holds little not taken in)
        self.httpd.handle_error = lambda *a: None   # (a connection it, or Puck, gave up)
        self.address = f"127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True).start()
        test.addCleanup(self.httpd.server_close)
        test.addCleanup(self.httpd.shutdown)

    def start(self, name):
        self.printed.append(name)
        self.state, self.job = "PRINTING", name


class Lab(Folder, quick.Case):
    """A Prusa that may print, by its own interface, and what Puck says of it; quick where Puck would wait."""

    def setUp(self):
        super().setUp()
        self.prusa = self.printer("prusa", "the Prusa")
        for patch in (mock.patch.object(machines, "ACT_GRACE_S", 0.0),
                      mock.patch.multiple(instruments._Prusa, WATCH_S=1.0, WATCH_EVERY_S=0.05, PAUSE_SEEN_S=0.5,
                                          create=True),
                      mock.patch.object(alerts, "WATCHER", alerts.Watcher())):
            patch.start()
            self.addCleanup(patch.stop)

    async def asyncTearDown(self):
        machines.stand_down(True)   # (what a test left on its way to a printer is dropped)
        if left := getattr(machines, "_going", ()):
            await asyncio.wait(left, timeout=5)

    def printer(self, id, called, **kw) -> Printer:
        p = Printer(self, **kw)
        self.enrol(id=id, called=called, kind="prusalink", address=p.address, scopes=("read", "act", "start"),
                   aliases=())
        machines.set_secret(id, {"password": "pw"})
        return p

    def stage(self, called="the P4 case", name="p4_case.gcode", extra=b"", **kw) -> prints.Staged:
        path = Path(self.tmp.name) / name
        path.write_bytes(b"; generated by PrusaSlicer\n" + META + extra)
        return prints.stage(path, called, **kw)

    async def say(self, words: str) -> list[str]:
        """What Puck answers to this, with a conversation to keep an offer in (self.offered: the last one made)."""
        self.offered = None

        def offer(cmd, what):
            self.offered = cmd
        cmd = words if isinstance(words, commands.Command) else commands.parse(words)
        return [line async for line in machines.speak(cmd, offer=offer)]

    async def print_it(self, words="Print the P4 case on the Prusa.") -> list[str]:
        await self.say(words)
        return await self.say(self.offered)


class WhatWasSentAndWhatWasDone(Lab):
    async def test_a_lost_answer_isnt_told_as_not_started_and_the_print_is_never_sent_again(self):
        """The whole file arrived, the printer started it, and the connection broke before its answer: "I couldn't reach
        the Prusa, so it didn't start", and the file waited on, to be printed again."""
        self.stage()
        self.prusa.lose_answer_to = "upload"
        out = await self.print_it()
        self.assertEqual(self.prusa.printed, ["p4_case.gcode"])
        self.assertIn("It's under way: the Prusa is heating up for the P4 case.", out)
        self.assertEqual(prints.waiting(), [])
        self.assertIsNone(prints.get("p4_case"), "nor in doubt")

    async def test_a_connection_that_broke_part_way_is_a_print_that_didn_t_start_and_waits_on(self):
        self.stage(extra=bytes(8_000_000))
        self.prusa.hang_up_after = 200_000
        out = await self.print_it()
        self.assertEqual(out[-1], "The connection to the Prusa broke while the P4 case went up, and it didn't start. "
                                  "Ask me again.")
        self.assertEqual([j.called for j in prints.waiting()], ["the P4 case"])
        self.prusa.hang_up_after = 0
        self.assertIn("under way", " ".join(await self.print_it()))

    async def test_a_printer_that_was_sent_all_of_it_and_does_nothing_yet_may_still_start_it(self):
        """It has the whole file, and was told to print it: half a minute later it may still be checking it, or asking
        something at its screen. With an answer that was "has the file, but hasn't started it"; with the answer lost,
        "it didn't start", and the print waited on to be sent again."""
        for state in ("READY", "FINISHED"):
            with self.subTest(state=state):
                self.stage()
                self.prusa.state, self.prusa.lose_answer_to = state, "upload"
                self.prusa.after_upload = lambda name: None
                self.assertEqual((await self.print_it())[-1],
                                 "The connection to the Prusa broke while the P4 case went up, so I can't say whether "
                                 f"it started (it says {state.lower()}). Look at its screen.")
                self.assertEqual(prints.waiting(), [])
                self.assertTrue(prints.get("p4_case").sent, "nor lost")

    async def test_what_nobody_can_say_is_said_so_and_the_print_neither_waits_nor_is_lost(self):
        self.stage()

        def gone(name):   # (it has the file, and then nobody can reach it)
            self.prusa.unreachable = True
        self.prusa.after_upload, self.prusa.lose_answer_to = gone, "upload"
        out = await self.print_it()
        self.assertIn("I can't say whether it started", out[-1])
        self.assertEqual(prints.waiting(), [])
        self.assertIn("I sent the P4 case today at ", (await self.say("What's waiting to print?"))[-1])
        self.prusa.unreachable, self.prusa.after_upload, self.prusa.lose_answer_to = False, None, ""
        out = await self.say("Print it on the Prusa.")
        self.assertIsNone(self.offered, "not as the print that waits")
        self.assertIn("ask for it by name", out[0])
        out = await self.say("Print the P4 case.")   # (asked for by name, no printer named)
        self.assertIn("can't say whether it was printed", out[0])
        self.assertEqual(out[-1], "Is the bed clear? Say yes to start it.")
        await self.say(self.offered)
        self.assertEqual(self.prusa.printed, ["p4_case.gcode"])
        self.assertEqual(prints.kept(), [])

    async def test_a_print_in_doubt_that_the_printer_names_as_its_own_was_started(self):
        prints.doubt(self.stage())
        self.prusa.start("p4_case.gcode")
        await alerts.look_once()
        self.assertEqual(prints.kept(), [])
        self.assertEqual(alerts.spoken("p4_case"), "the P4 case")

    async def test_the_last_one_of_its_name_still_shown_as_finished_isn_t_it(self):
        """The same file again: the printer's screen still shows the one before it."""
        self.prusa.start("p4_case.gcode")
        self.prusa.state = "FINISHED"
        prints.doubt(self.stage())
        await alerts.look_once()
        self.assertTrue(prints.get("p4_case").sent, "not lost")

    async def test_staged_again_it_waits_again(self):
        prints.doubt(self.stage())
        self.assertEqual(prints.waiting(), [])
        self.stage()
        self.assertEqual([j.called for j in prints.waiting()], ["the P4 case"])

    async def test_a_printer_never_reached_was_sent_nothing(self):
        self.stage()
        await self.say("Print the P4 case on the Prusa.")
        self.prusa.unreachable = True
        with self.assertLogs("puck_server.machines", "WARNING"):
            self.assertEqual((await self.say(self.offered))[-1], "I couldn't reach the Prusa, so it didn't start.")
        self.assertEqual(len(prints.waiting()), 1)

    async def test_what_a_printer_says_before_it_has_all_of_the_file_is_heard(self):
        """Its stick is full: it says so from the size alone and hangs up, with the file still going up."""
        self.stage(extra=bytes(8_000_000))
        for status, said in ((507, "The Prusa has no room for the P4 case"), (409, "it's busy with something else"),
                             (415, "it answered 415")):
            with self.subTest(status=status):
                self.prusa.refuses = status
                self.assertIn(said, (await self.print_it())[-1])
        self.assertEqual(len(prints.waiting()), 1)

    async def test_a_pause_whose_answer_was_lost_is_looked_at_again(self):
        """"I couldn't reach the Prusa, so it didn't happen", and the print stood still from then on."""
        self.prusa.start("rack.gcode")
        self.prusa.lose_answer_to = "pause"
        self.assertEqual((await self.say("Pause the Prusa."))[-1],
                         "Paused. Resume it on the printer, or with prusalink resume.")

        def unseen(m, secret, for_s, until=()):
            return after
        for after, said in (("", "I can't say whether it did"), ("PRINTING", "it's still printing")):
            with self.subTest(after=after), mock.patch.object(instruments.PRUSA, "_see", unseen):
                self.prusa.state = "PRINTING"
                self.assertIn(said, (await self.say("Pause the Prusa."))[-1])

    async def test_a_resin_printer_s_pause_too(self):
        m = self.enrol(id="elegoo", called="the Elegoo", kind="elegoo", address="192.0.2.7", aliases=())
        doing = {"now": 3}

        async def ask(m, cmd, want):
            if cmd == 129:
                doing["now"] = doing["then"]
                raise TimeoutError("no response from the printer")
            if doing["now"] is None:
                raise OSError("no route to host")
            return {"Status": {"CurrentStatus": [1], "PrintInfo": {"Status": doing["now"], "Filename": "tray.ctb"}}}
        with mock.patch.object(instruments.ELEGOO, "_ask", ask), \
                mock.patch.object(instruments.asyncio, "sleep", mock.AsyncMock()):
            for then, said in ((6, "Paused. Resume it on the printer's screen."), (3, "it's still printing"),
                               (None, "I can't say whether it did")):
                with self.subTest(then=then):
                    doing.update(now=3, then=then)
                    self.assertIn(said, (await instruments.ELEGOO.act(m, {}, "pause")).lines[0])


class SlicedAgain(Lab):
    """A part is corrected and sliced again: another file (PrusaSlicer puts the time in its name), called the same."""

    def stage(self, called="the P4 case", name="p4_case_28m.gcode", time="27m 57s", **kw):
        path = Path(self.tmp.name) / name
        path.write_bytes(META.replace(b"27m 57s", time.encode()))
        return prints.stage(path, called, **kw)

    def put_away(self) -> list[str]:
        return sorted(re.sub(r"^[\d-]+", "", p.name) for p in (prints.folder() / "started").glob("*.*code"))

    async def test_the_new_slice_takes_the_old_one_s_place_and_puck_says_so(self):
        """The older of the two was described, and printed: neither the command nor Puck said that there were two."""
        self.stage()
        self.stage(name="p4_case_41m.gcode", time="40m 40s")
        self.assertEqual([j.name for j in prints.waiting()], ["p4_case_41m"])
        out = await self.print_it()
        self.assertRegex((await self.say("Print the P4 case on the Prusa."))[0], "Nothing is waiting")
        self.assertEqual(self.prusa.printed, ["p4_case_41m.gcode"])
        self.assertIn("41 minutes", " ".join(out))
        self.assertEqual(self.put_away(), ["p4_case_28m.gcode", "p4_case_41m.gcode"], "nothing is deleted")

    async def test_the_offer_and_the_command_say_what_it_replaces(self):
        self.stage()
        out = io.StringIO()
        path = Path(self.tmp.name) / "p4_case_41m.gcode"
        path.write_bytes(META)
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["stage", str(path), "--called", "The P4 case"]), 0)
        self.assertIn("takes the place of p4_case_28m", out.getvalue())
        self.assertRegex((await self.say("Print the P4 case on the Prusa."))[0],
                         "It takes the place of the one from today at ")

    async def test_the_same_file_name_again_keeps_the_old_file_too(self):
        self.stage()
        self.stage(time="40m 40s")
        self.assertEqual([j.minutes for j in prints.waiting()], [41])
        self.stage(time="50m 0s")   # (within the second)
        self.assertEqual([j.minutes for j in prints.waiting()], [50])
        self.assertEqual(self.put_away(), ["p4_case_28m.gcode"] * 2)

    async def test_the_very_same_file_staged_again_replaces_nothing(self):
        """To correct what it is called, or because nobody can say whether it was printed."""
        self.stage("the P for case")
        job = self.stage("the P4 case")
        self.assertEqual((job.called, job.replaced, self.put_away()), ("the P4 case", ("", ""), []))

    async def test_a_slice_for_another_printer_is_another_print(self):
        self.printer("mini", "the Mini")
        self.stage(printer="prusa")
        self.stage(name="p4_case_mini.gcode", time="50m 0s", printer="mini")
        self.assertEqual(len(prints.waiting()), 2)
        self.assertRegex((await self.say("Print the P4 case on the Mini."))[0], "50 minutes")
        self.assertRegex((await self.say("Print the P4 case on the Prusa."))[0], "28 minutes")

    async def test_a_name_that_could_be_two_prints_is_asked_about(self):
        """Neither is called so: both have it as an alias."""
        self.stage("the small lid", "lid.gcode", aliases=("the lid",))   # (in the queue's order, within a millisecond)
        self.stage("the big lid", "lid_big.gcode", time="50m 0s", aliases=("the lid",))
        for words in ("Print the lid on the Prusa.", "Print the lid."):
            self.assertEqual(await self.say(words), ["More than one goes by that name: the small lid or the big lid. "
                                                     "Which one? Say print, then its name."])
            self.assertIsNone(self.offered)
        self.assertRegex((await self.say("Print the big lid."))[0], "50 minutes")

    async def test_the_one_called_so_is_offered_and_the_other_is_mentioned(self):
        self.stage()
        self.stage("the P4 case with feet", "feet.gcode", time="50m 0s", aliases=("the P4 case",))
        self.assertRegex((await self.say("Print the P4 case."))[0],
                         r"28 minutes and 11 grams of PETG, on the Prusa\. "
                         r"The P4 case with feet goes by that name too\.")

    async def test_two_that_were_staged_so_before_are_told_apart_by_their_time(self):
        self.stage("the old case")
        self.stage(name="p4_case_41m.gcode", time="40m 40s")
        side = prints.folder() / "p4_case_28m.json"
        side.write_text(json.dumps({**json.loads(side.read_text()), "called": "the P4 case"}))
        out = await self.say("Print the P4 case.")
        self.assertRegex(out[0], "^2 prints are waiting by that name: 28 minutes .*, from today at .*, and 41 minutes")
        self.assertIsNone(self.offered)

    async def test_a_file_too_big_to_send_replaces_nothing(self):
        self.stage()
        with mock.patch.object(prints, "MOST_BYTES", 1000), self.assertRaises(ValueError):
            self.stage(name="p4_case_41m.gcode", time="40m 40s" + " " * 1000)
        self.assertEqual([j.name for j in prints.waiting()], ["p4_case_28m"])


class Watch(session_mod.Session):
    """A conversation on somebody's own watch: spoken to in words, and what Puck said in it."""

    def __init__(self, ctx, device="02:00:00:00:01:01", own_key=True):
        super().__init__(FakeWS(), ctx, device, own_key=own_key)
        ctx.live_sessions[device] = self
        self.body = bodies.from_hello({"body": {"kind": "watch", "model": "Pixel Watch 4"}})
        self.ws.close = self.leave   # ("stop" ends the conversation, once it is answered)
        self.ringing: list[dict] = []
        self.there = True            # False: out of range, or put away, and the connection still looks open

    async def device_tool(self, name, arguments, **kw):
        """What the watch says of itself: its timers, asked for by "stop" -- also from a conversation it has left."""
        if name.startswith("self.timer."):
            return "ok", {"timers": self.ringing, "cancelled": len(self.ringing)}
        return ("ok", {}) if self.there else ("none", None)

    @property
    def said(self) -> str:
        """Every word Puck said here (a sentence is spoken in pieces)."""
        return " ".join(o["text"] for _, kind, o in self.ws.sent
                        if kind == "json" and o.get("state") == "sentence_start")

    def hears(self, words: str) -> None:
        self.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: words)
        self.start(self.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))

    async def ask(self, words: str) -> str:
        before = self.said
        self.hears(words)
        await asyncio.wait_for(self.task, 30)
        return self.said.removeprefix(before).strip()

    async def until(self, done, for_s: float = 10.0) -> None:
        """Waits for words to be said here, or for whatever done() says."""
        there = (lambda: done in self.said) if isinstance(done, str) else done
        end = time.monotonic() + for_s
        while not there():
            if time.monotonic() > end:
                raise AssertionError(f"not {done!r} in {for_s:g} s, only {self.said!r}")
            await asyncio.sleep(0.01)

    async def tap(self, reason: str | None = "user") -> None:
        await self.handle_text(json.dumps({"type": "abort", **({"reason": reason} if reason else {})}))

    async def leave(self) -> None:
        """Out of range: the connection is gone."""
        self.ws.closed = True
        self.ctx.live_sessions.pop(self.device_id, None)
        await self.close()


class OnAWatch(Lab):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.multiple(session_mod, TAIL_MARGIN_S=0.0, MIN_START_GAP=0.0, COMMAND_SETTLE_S=0.05),
                      mock.patch.dict(session_mod._PRINT_OFFERS, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    async def asyncSetUp(self):
        self.ctx = FakeCtx()
        self.ctx.live_sessions = {}
        self.watch = Watch(self.ctx)

    async def finishes(self, printer: Printer) -> None:
        """Another printer's print is done, and Puck looks: an alert, to the conversation open."""
        printer.state = "PRINTING"
        await alerts.look_once()
        printer.state, printer.job = "FINISHED", None
        await alerts.look_once(self.ctx)


class SaidToBeDoing(OnAWatch):
    """A second and a half pass between "Pausing the print on the Prusa" and the pause: time for a tap, but also for
    another printer's alert, or for the watch to go out of range."""

    def setUp(self):
        super().setUp()
        self.mini = self.printer("mini", "the Mini", job="gear.gcode")
        patch = mock.patch.object(machines, "ACT_GRACE_S", 0.5)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_the_moment_to_stop_it_begins_when_it_has_been_said(self):
        """A reply is made ahead of its playing: the second and a half ran from when the sentence was made, and with a
        long name the printer stood still while Puck was still saying that it would."""
        self.enrol(id="prusa", called="the big Prusa in the back room", kind="prusalink", address=self.prusa.address,
                   scopes=("read", "act", "start"), aliases=("Prusa",))
        self.ctx.synthesize = mock.AsyncMock(return_value=np.zeros(24000, np.int16))   # (a second of speech)
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the big Prusa in the back room.")
        began = time.monotonic()
        await self.watch.until(lambda: self.prusa.pauses)
        self.assertGreater(time.monotonic() - began, 0.9)
        await self.watch.until("Paused.")

    async def test_and_so_it_does_for_a_print_s_start(self):
        self.stage()
        await self.watch.ask("Print the P4 case on the Prusa.")
        self.ctx.synthesize = mock.AsyncMock(return_value=np.zeros(24000, np.int16))
        self.watch.hears("Yes.")
        await self.watch.until("Starting the P4 case on the Prusa.")
        await asyncio.sleep(0.5)
        self.assertEqual(self.prusa.printed, [], "still being said")
        await self.watch.tap()
        await self.watch.until("Okay, I didn't.")
        self.assertEqual(self.prusa.printed, [])

    async def test_an_alert_waits_for_a_pause_that_was_just_announced(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the Prusa.")
        pause = self.watch._act
        await self.finishes(self.mini)
        await self.watch.until("The Mini finished gear.")
        self.assertTrue(pause.begun.is_set())
        await self.watch.until(lambda: self.prusa.pauses == 1)   # (on its way to the printer until then)

    async def test_out_of_range_the_pause_is_made_all_the_same(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the Prusa.")
        await self.watch.leave()
        await self.watch.until(lambda: self.prusa.pauses == 1)
        await asyncio.sleep(0.1)
        self.assertEqual(alerts.WATCHER.pending(self.watch.device_id), [], "done as asked: nothing to tell")

    async def test_and_told_later_if_it_couldn_t_be(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the Prusa.")
        self.prusa.state = "ATTENTION"
        await self.watch.leave()
        await self.watch.until(lambda: alerts.WATCHER.pending(self.watch.device_id))
        (alert,) = alerts.WATCHER.pending(self.watch.device_id)
        self.assertEqual(alert.said(), "You asked me to pause the print on the Prusa. The Prusa isn't printing, so "
                                       "there was nothing to pause.")
        self.assertEqual(alert.said(alert.at + 600), "Ten minutes ago, you asked me to pause the print on the Prusa. "
                                                     "The Prusa isn't printing, so there was nothing to pause.")

    async def test_a_tap_in_that_moment_stops_it_and_is_told_so(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the Prusa.")
        await self.watch.tap()
        await self.watch.until("Okay, I didn't.")
        await asyncio.sleep(0.6)
        self.assertEqual(self.prusa.pauses, 0)
        self.assertEqual(alerts.WATCHER.pending(self.watch.device_id), [])

    async def test_a_stand_down_from_elsewhere_in_that_moment_stops_it_too(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Pausing the print on the Prusa.")
        machines.stand_down(True)   # (the dashboard, or tools/puck)
        await self.watch.until("I'm standing down now, so I didn't.")
        self.assertEqual(self.prusa.pauses, 0)

    async def test_a_tap_just_after_it_is_told_that_it_was_done(self):
        self.prusa.start("rack.gcode")
        took, pause = threading.Event(), instruments.PRUSA._pause

        def slowly(m, secret):
            took.wait(5)
            return pause(m, secret)
        with mock.patch.object(instruments.PRUSA, "_pause", slowly):
            self.watch.hears("Pause the Prusa.")
            await self.watch.until(lambda: self.watch._act is not None and self.watch._act.begun.is_set())
            await self.watch.tap()
            took.set()
            await self.watch.until("Paused. Resume it on the printer")
        self.assertEqual(self.prusa.pauses, 1)

    async def test_a_pause_nobody_can_say_was_made_is_told_after_a_tap_too(self):
        """They tap just after it, and are out of range before Puck can say that it doesn't know."""
        self.prusa.start("rack.gcode")
        never = threading.Event()
        self.addCleanup(never.set)
        with mock.patch.multiple(instruments.PRUSA, ACT_S=0.3, _pause=lambda m, secret: never.wait(5)):
            self.watch.hears("Pause the Prusa.")
            await self.watch.until(lambda: self.watch._act is not None and self.watch._act.begun.is_set())
            await self.watch.tap()
            await self.watch.leave()
            await self.watch.until(lambda: alerts.WATCHER.pending(self.watch.device_id))
        (alert,) = alerts.WATCHER.pending(self.watch.device_id)
        self.assertEqual(alert.said(), "You asked me not to pause the print on the Prusa. The Prusa didn't answer in "
                                       "time, so I can't say whether it happened.")

    async def test_a_tap_once_it_is_said_to_be_paused_is_only_a_tap(self):
        self.prusa.start("rack.gcode")
        self.watch.hears("Pause the Prusa.")
        await self.watch.until("Paused.")
        await self.watch.tap()
        said = self.watch.said
        await asyncio.sleep(0.3)
        self.assertEqual(self.watch.said, said)

    async def test_a_watch_that_only_looks_away_stops_nothing(self):
        for reason in ("left", "behind the watch face", "out of sight"):
            with self.subTest(reason=reason):
                self.prusa.start("rack.gcode")
                self.prusa.pauses = 0
                self.watch.hears("Pause the Prusa.")
                await self.watch.until(lambda: self.watch._act is not None)
                await self.watch.tap(reason)
                await self.watch.until(lambda: self.prusa.pauses == 1)

    async def test_what_a_printer_made_of_a_print_is_told_when_nobody_was_there_to_hear_it(self):
        """The watch out of range as the file goes up; the printer then asks something at its screen, or refuses the
        print: it had left the queue, and nobody was told. One that began well needs no word."""
        def asks(name):
            self.prusa.state = "ATTENTION"

        def refuses(name):
            self.prusa.state = "ERROR"
        for then, told in ((asks, "The Prusa has the P4 case, but wants you at its screen before it starts."),
                           (refuses, "The Prusa took the file, then showed an error."), (None, "")):
            with self.subTest(told=told), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.stage(extra=bytes(400_000))
                self.prusa.state, self.prusa.job, self.prusa.after_upload = "IDLE", None, then
                self.prusa.bytes_per_s = 1_000_000
                self.prusa.receiving.clear()
                watch = Watch(self.ctx)
                await watch.ask("Print the P4 case on the Prusa.")
                watch.hears("Yes.")
                await watch.until(self.prusa.receiving.is_set)
                await watch.leave()
                await watch.until(lambda: self.prusa.state not in ("IDLE", "") and prints.waiting() == [])
                await asyncio.sleep(0.2)
                due = [f"You asked me to print the P4 case on the Prusa. {told}"] if told else []
                self.assertEqual([a.text for a in alerts.WATCHER.pending(watch.device_id)], due)
                for job, left in (("rack.gcode", due), ("p4_case.gcode", [])):   # (seen to print after all: old news)
                    self.prusa.start(job)
                    await alerts.look_once()
                    self.assertEqual([a.text for a in alerts.WATCHER.pending(watch.device_id)], left)

    async def test_it_is_told_in_the_conversation_the_alert_was_said_in(self):
        self.stage(extra=bytes(1_500_000))
        self.prusa.bytes_per_s = 1_000_000
        await self.watch.ask("Print the P4 case on the Prusa.")
        self.watch.hears("Yes.")
        await self.watch.until(self.prusa.receiving.is_set)
        self.prusa.state = "BUSY"   # (somebody has begun something at its screen: it answers 409)
        await self.finishes(self.mini)
        await self.watch.until("You asked me to print the P4 case on the Prusa. The Prusa wouldn't take it")
        self.assertIn("The Mini finished gear.", self.watch.said)
        self.assertEqual(self.prusa.printed, [])


class OnItsWayToThePrinter(OnAWatch):
    """An ordinary print takes a minute or two to go up. They have said yes, and see the last one still on the plate."""

    def setUp(self):
        super().setUp()
        self.stage(extra=bytes(6_000_000))
        self.prusa.bytes_per_s = 3_000_000

    async def on_its_way(self, watch=None) -> None:
        """"Print the P4 case", "Yes", and the file is going up."""
        watch = watch or self.watch
        self.prusa.receiving.clear()
        await watch.ask("Print the P4 case on the Prusa.")
        watch.hears("Yes.")
        await watch.until(self.prusa.receiving.is_set)

    async def nothing_prints(self) -> None:
        await asyncio.sleep(2.5)   # (longer than all of the file would take)
        self.assertLess(self.prusa.took, 6_000_000)
        self.assertEqual(self.prusa.printed, [])
        self.assertEqual([j.called for j in prints.waiting()], ["the P4 case"], "it waits, to be asked for again")

    async def test_a_tap_stops_it_and_is_told_so(self):
        """A tap made Puck quiet, "stand down" was answered "I won't act on any machine", and the file went on up: the
        printer started it, on top of the last part."""
        await self.on_its_way()
        await self.watch.tap()
        await self.watch.until("Stopping it. I stopped sending it: the P4 case won't print.")
        await self.nothing_prints()
        self.assertEqual(alerts.WATCHER.pending(self.watch.device_id), [], "stopped as they asked: nothing to tell")

    async def test_so_does_every_other_way_to_say_so_in_the_watch_s_next_conversation(self):
        for words in ("Stop.", "Cancel.", "Cancel the print.", "Stop printing the P4 case.", "Don't print it!",
                      "Stop the Prusa.", "Stand down."):
            with self.subTest(words=words):
                watch = Watch(self.ctx)
                await self.on_its_way(watch)
                await watch.leave()
                back = Watch(self.ctx)
                self.assertIn("I stopped sending it: the P4 case won't print.", await back.ask(words))
                machines.stand_down(False)
                self.assertEqual(self.prusa.printed, [])

    async def test_what_means_stop_then_and_what_never_does(self):
        self.prusa.bytes_per_s = 400_000
        await self.on_its_way()
        for words in ("No, stop!", "Oh no! Stop the print.", "Wait!", "No, don't.", "Actually, cancel that.",
                      "Stop sending it.", "Don't print the P4 case.", "Kill the print on the Prusa."):
            with self.subTest(words=words):
                cmd = commands.parse(words)
                self.assertEqual((cmd.kind, cmd.text), ("machine_act", "cancel"))
        for words, kind in (("Cancel the print timer.", "timer_cancel"), ("Stop the timer.", "timer_cancel"),
                            ("Wait, what's the time?", "time"), ("Don't forget the plates.", None),
                            ("Don't print the lid.", None), ("Do not start a timer.", None),
                            ("Stop the shaker.", None)):
            with self.subTest(words=words):
                self.assertEqual(getattr(commands.parse(words), "kind", None), kind)
        for words in ("Stop.", "Stop it.", "Stop, stop!", "Cancel."):
            self.assertRegex(words, session_mod.STOPS_A_START)
        for words in ("Bye.", "Never mind.", "Stop talking.", "Stop listening.", "That's all."):
            self.assertNotRegex(words, session_mod.STOPS_A_START)

    async def test_a_locked_watch_stops_it_too(self):
        """(It may: "stop" was never refused there. But nothing is started from a locked one.)"""
        await self.on_its_way()
        await self.watch.leave()
        back = Watch(self.ctx)
        back._locked = True
        self.assertIn("I stopped sending it", await back.ask("Cancel the print."))
        self.assertEqual(await back.ask("Print the P4 case on the Prusa."), session_mod.LOCKED_SAY)

    async def test_and_a_stand_down_from_the_dashboard(self):
        await self.on_its_way()
        machines.stand_down(True)
        await self.watch.until("I stopped sending it: the P4 case won't print.")
        await self.nothing_prints()

    async def test_out_of_range_or_told_goodbye_it_goes_on(self):
        for words in ("Never mind.", "Bye.", "Stop the timer."):
            with self.subTest(words=words):
                self.stage(extra=bytes(1_000_000))
                self.prusa.printed, self.prusa.state = [], "IDLE"
                watch = Watch(self.ctx)
                await self.on_its_way(watch)
                await watch.leave()
                self.assertNotIn("stopped sending", await Watch(self.ctx).ask(words))
                await watch.until(lambda: self.prusa.printed == ["p4_case.gcode"])
                await watch.until(lambda: not machines._going)   # (Puck looks whether it runs: at this print, not the next)

    async def test_a_ringing_timer_is_what_stop_stops_first(self):
        await self.on_its_way()
        await self.watch.leave()
        back = Watch(self.ctx)
        back.ringing = [{"label": "gel", "remaining_seconds": 0, "ringing": True}]
        self.assertEqual("Timer stopped.", await back.ask("Stop."))
        await back.until(lambda: self.prusa.printed == ["p4_case.gcode"])

    async def test_too_late_it_says_so(self):
        """The printer has all of the file, and starts it, as they tap."""
        def takes_it(name):
            taken.set()
            told.wait(5)
            self.prusa.start(name)
        taken, told = threading.Event(), threading.Event()
        self.prusa.after_upload = takes_it
        self.prusa.bytes_per_s = 0
        await self.on_its_way()
        await self.watch.until(taken.is_set)
        await self.watch.tap()
        await self.watch.until("Stopping it.")
        told.set()
        await self.watch.until("It's too late: the Prusa has the P4 case, and is heating up for it. "
                               "Stop it at its screen.")
        self.assertEqual(prints.kept(), [])

    async def test_stopped_and_then_out_of_reach_nobody_can_say(self):
        await self.on_its_way()
        self.prusa.unreachable = True
        await self.watch.tap()
        await self.watch.until("I stopped sending the P4 case to the Prusa, but I can't say whether it started. Look "
                               "at its screen.")
        self.assertEqual(prints.waiting(), [])
        self.assertTrue(prints.get("p4_case").sent)

    async def test_asked_about_meanwhile_it_is_on_its_way(self):
        """The connection gone and back: "Nothing is printing right now", "One print is waiting: the P4 case" -- and
        then it started."""
        self.printer("mini", "the Mini")
        self.stage("the lid", "lid.gcode", printer="mini")
        self.prusa.bytes_per_s = 400_000
        await self.on_its_way()
        await self.watch.leave()
        back = Watch(self.ctx)
        on_its_way = "I'm starting the P4 case on the Prusa: its file has to go up first."
        for words, said in (("How's the print?", on_its_way), ("How's the Prusa?", on_its_way),
                            ("Print the P4 case on the Prusa.", on_its_way),
                            ("Print the P4 case on the Mini.", on_its_way),
                            ("What's waiting to print?", f"{on_its_way} One print is waiting: The lid"),
                            ("Pause the print.", f"{on_its_way} Say cancel the print, and it won't.")):
            with self.subTest(words=words):
                self.assertTrue((await back.ask(words)).startswith(said), back.said)
                self.assertNotIn("can't say", back.said)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["staged"])
        self.assertIn("its file has been going up to prusa since", out.getvalue())
        listed = await dash.machines_list(None, None)
        self.assertEqual([p["called"] for p in listed["prints_waiting"]], ["the P4 case", "the lid"])
        self.assertEqual(listed["prints_in_doubt"], [])
        self.assertFalse(self.prusa.printed, "(all of it asked while the file goes up)")

    async def test_two_yeses_send_it_once(self):
        """The same print offered on the watch and on the bench puck, and a yes said to each."""
        puck = Watch(self.ctx, device="02:00:00:00:01:02")
        await puck.ask("Print the P4 case on the Prusa.")
        await self.on_its_way()
        self.assertEqual(await puck.ask("Yes."), "I'm starting the P4 case on the Prusa: its file has to go up first.")
        await self.watch.until("It's under way")
        self.assertEqual(self.prusa.printed, ["p4_case.gcode"])
        self.assertLess(self.prusa.took, 7_000_000)

    async def test_a_print_that_runs_can_only_be_paused_and_puck_says_so(self):
        """"Stop the print" went to the model, which said it had."""
        self.prusa.start("rack.gcode")
        self.assertEqual(await self.watch.ask("Stop the print."),
                         "I can only pause a print, not stop it. "
                         "Say pause the print, or stop it at the printer's screen.")
        self.assertEqual(await self.watch.ask("Cancel the print on the Prusa."),
                         "I can only pause a print, not stop it. Say pause the Prusa, or stop it at its screen.")
        self.assertEqual(self.prusa.pauses, 0)


class Looks(Lab):
    """The alerts (machines/alerts.py), from what a printer says at each look, by a clock that can be put on."""
    WATCH = "02:00:00:00:01:01"

    def setUp(self):
        super().setUp()
        self.ahead = 0.0
        ahead = types.SimpleNamespace(time=lambda: time.time() + self.ahead,
                                      monotonic=lambda: time.monotonic() + self.ahead)
        patch = mock.patch.object(alerts, "time", ahead)
        patch.start()
        self.addCleanup(patch.stop)

    async def looks(self, *states: str) -> list[str]:
        """The kinds of alert these states, one after another, make."""
        made = []
        for state in states:
            self.prusa.state = state
            made += [a.kind for a in await alerts.look_once()]
        return made

    async def told(self, *states: str, device=WATCH) -> list[str]:
        """The kinds a watch is given, asking after each look."""
        got = []
        for state in states:
            await self.looks(state)
            got += [a.kind for a in alerts.WATCHER.give(device)]
        return got


class WhatIsNews(Looks):
    async def test_a_pause_that_never_happened_hides_no_stop(self):
        """"Pause the Prusa", tapped away before it was sent -- or refused, or with nobody answering: for two minutes a
        printer out of filament was taken for Puck's own pause, and no alert was ever made."""
        async def tapped_away():
            with mock.patch.object(machines, "ACT_GRACE_S", 30):
                saying = machines.speak(commands.parse("Pause the Prusa."))
                self.assertEqual(await anext(saying), "Pausing the print on the Prusa.")
                acting = asyncio.ensure_future(anext(saying))
                await asyncio.sleep(0.05)
                acting.cancel()
                await asyncio.gather(acting, return_exceptions=True)

        async def refused():
            with mock.patch.object(instruments.PRUSA, "_pause", lambda m, secret: machines.Reading(["No."], ok=False)):
                await self.say("Pause the Prusa.")

        async def nobody_answers():
            self.prusa.unreachable = True
            with self.assertLogs("puck_server.machines", "WARNING"):
                await self.say("Pause the Prusa.")
            self.prusa.unreachable = False
        for way in (tapped_away, refused, nobody_answers):
            with self.subTest(way=way.__name__), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.prusa.start("rack.gcode")
                self.assertEqual(await self.looks("PRINTING"), [])
                await way()
                self.assertEqual(await self.looks("PRINTING", "ATTENTION"), ["attention"])
        self.assertEqual(self.prusa.pauses, 0)

    async def test_puck_s_own_pause_still_isn_t(self):
        self.prusa.start("rack.gcode")
        await self.looks("PRINTING")
        await self.say("Pause the Prusa.")
        self.assertEqual(await self.looks("PAUSED", "ATTENTION"), [], "nor the filament changed while it waits")

    async def test_somebody_changing_the_filament_is_no_print_that_stopped(self):
        """Once a print is done, PrusaLink says BUSY and ATTENTION with no job while the filament is changed at its
        screen: "The Prusa needs you: it stopped its print", at each thing it asked."""
        self.prusa.start("rack.gcode")
        self.assertEqual(await self.looks("PRINTING", "FINISHED"), ["done"])
        self.prusa.job = None
        self.assertEqual(await self.looks("BUSY", "ATTENTION", "BUSY", "ATTENTION", "IDLE"), [])
        self.assertEqual(alerts.WATCHER.every(), 300, "nothing prints")

    async def test_a_print_whose_job_isn_t_named_is_one_all_the_same(self):
        for before in ("sent by Puck", "seen printing"):
            with self.subTest(before=before), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.prusa.start("rack.gcode")
                if before == "sent by Puck":
                    alerts.WATCHER.started("prusa", "the rack")
                else:
                    await self.looks("PRINTING")
                self.prusa.job = None
                self.assertEqual(await self.looks("BUSY", "ATTENTION"), ["attention"])

    async def test_a_print_just_begun_isn_t_held_against_an_answer_from_before_it(self):
        """All printers are judged when the slowest has answered: a resin printer that hung for ten seconds, a print
        started on the Prusa meanwhile, and "the Prusa isn't printing the P4 case any more", as it began."""
        self.enrol(id="saturn", called="the Saturn", kind="elegoo", address="192.0.2.7", aliases=())
        asked, answers, status = asyncio.Event(), asyncio.Event(), alerts.status

        async def slowly(m, quiet=False):
            if m.id != "saturn":
                return await status(m, quiet)
            asked.set()
            await answers.wait()
            return machines.Reading([], state="idle")
        with mock.patch.object(alerts, "status", slowly):
            answers.set()
            self.assertEqual(await self.looks("IDLE"), [])
            asked.clear(), answers.clear()
            looking = asyncio.ensure_future(alerts.look_once())
            await asked.wait()
            await asyncio.sleep(0.2)   # (the Prusa has answered)
            self.prusa.start("p4_case.gcode")
            alerts.WATCHER.started("prusa", "the P4 case")
            answers.set()
            self.assertEqual(await looking, [])
            self.assertEqual(await self.looks("PRINTING", "ATTENTION"), ["attention"], "and is watched from then on")


class HowLongItIsNews(Looks):
    def setUp(self):
        super().setUp()
        self.prusa.start("rack.gcode")

    async def test_one_stop_is_one_alarm_however_often_the_printer_asks(self):
        """One runout, and three alarms on the wrist of whoever was seeing to it: it asks for the filament out, the new
        one in, and whether the colour is right, busy in between."""
        self.assertEqual(await self.told("PRINTING", "ATTENTION", "BUSY", "ATTENTION", "BUSY", "ATTENTION", "BUSY",
                                         "PRINTING"), ["attention"])
        self.ahead += alerts.SAME_S
        self.assertEqual(await self.told("PRINTING", "ATTENTION"), ["attention"], "another one, later")

    async def test_a_second_stop_soon_after_is_told_if_nobody_sees_to_it(self):
        self.assertEqual(await self.told("PRINTING", "ATTENTION", "PRINTING", "ATTENTION"), ["attention"])
        self.ahead += alerts.SAME_S / 2
        self.assertEqual(await self.told("ATTENTION"), [])
        self.ahead += alerts.SAME_S / 2
        self.assertEqual(await self.told("ATTENTION", "ATTENTION"), ["attention"])
        self.ahead += alerts.SAME_S
        self.assertEqual(await self.told("ATTENTION"), [], "and once")

    async def test_another_print_s_stop_is_another_one(self):
        self.assertEqual(await self.told("PRINTING", "ATTENTION", "STOPPED"), ["attention", "stopped"])
        self.prusa.start("lid.gcode")
        self.assertEqual(await self.told("PRINTING", "ATTENTION"), ["attention"])

    async def test_a_bad_wi_fi_is_told_once(self):
        """"I can't reach the Prusa any more", every minute, of a print that went on."""
        got = await self.told("PRINTING")
        for _ in range(4):
            for self.prusa.unreachable in (True, True, False):
                got += await self.told("PRINTING")
        self.assertEqual(got, ["lost"])
        self.ahead += alerts.SAME_S
        self.prusa.unreachable = True
        self.assertEqual(await self.told("PRINTING", "PRINTING"), ["lost"], "gone again, later")

    async def test_what_is_still_so_is_told_however_late(self):
        """The watch without a network for a quarter of an hour, and the printer waited at its screen: it was told that
        there was nothing, then and ever after."""
        await self.looks("PRINTING", "ATTENTION")
        for minutes, ago in ((25, "25 minutes"), (75, "An hour"), (180, "Three hours"), (36 * 60, "Two days")):
            self.ahead = minutes * 60.0
            await self.looks("ATTENTION")
            (alert,) = alerts.WATCHER.pending(self.WATCH)
            self.assertEqual(alert.said(), f"{ago} ago, the Prusa needed you: it stopped rack at 41 percent and was "
                                           "waiting at its screen.")
        self.assertEqual(await self.told("ATTENTION", "ATTENTION"), ["attention"])
        self.assertEqual(await self.told("PRINTING", device="another"), [], "it carried on")

    async def test_what_is_over_is_news_for_an_hour(self):
        for state, kind in (("FINISHED", "done"), ("STOPPED", "stopped"), ("IDLE", "ended")):
            for minutes, due in ((50, [kind]), (61, [])):
                with self.subTest(state=state, minutes=minutes), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                    await self.looks("PRINTING", state)
                    self.ahead += minutes * 60
                    self.assertEqual(await self.told(state), due)

    async def test_what_a_printer_does_now_takes_the_place_of_what_it_did(self):
        for states, due in ((("ATTENTION", "STOPPED"), ["stopped"]), (("PAUSED", "ATTENTION"), ["attention"]),
                            (("FINISHED", "PRINTING"), []),
                            (("ERROR", "IDLE"), ["error"])):   # (put away at its screen)
            with self.subTest(states=states), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                await self.looks("PRINTING", *states)
                self.assertEqual([a.kind for a in alerts.WATCHER.pending(self.WATCH)], due)


class WhoHasHeardIt(OnAWatch):
    """The filament runs out while a conversation is open on the watch, and Puck says so there."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.prusa.start("rack.gcode")
        await alerts.look_once()

    def due(self) -> list[str]:
        return [a.kind for a in alerts.WATCHER.pending(self.watch.device_id)]

    async def runs_out(self):
        self.prusa.state = "ATTENTION"
        await alerts.look_once(self.ctx)

    async def test_a_watch_that_was_there_to_the_end_has_it(self):
        await self.runs_out()
        self.assertEqual(self.due(), [], "it is being said")
        self.assertEqual(alerts.WATCHER.every(self.watch.device_id), 20, "...and may yet be for its next check")
        await self.watch.until("is waiting at its screen.")
        await self.watch.until(lambda: alerts.WATCHER.every(self.watch.device_id) == 60)
        await alerts.look_once(self.ctx)
        self.assertEqual((self.due(), self.watch.said.count("needs you")), ([], 1))

    async def test_one_that_wasn_t_is_given_it_again(self):
        """Out of range, the connection looks open for half a minute; put away, it stays for ten seconds, and plays
        nothing. The alert was said into it, and to nobody."""
        self.watch.there = False
        await self.runs_out()
        await self.watch.until(self.due)
        self.assertIn("is waiting at its screen.", self.watch.said)
        self.assertEqual([a.kind for a in alerts.WATCHER.give(self.watch.device_id)], ["attention"])

    async def test_nor_is_it_heard_when_something_cuts_it_short(self):
        self.ctx.synthesize = mock.AsyncMock(return_value=np.zeros(24000, np.int16))   # (a second a piece)
        for how in (*session_mod.LOOKED_AWAY, "another alert", "out of range"):
            with self.subTest(how=how), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.prusa.state = "PRINTING"
                await alerts.look_once()
                self.watch = Watch(self.ctx)
                await self.runs_out()
                await self.watch.until("The Prusa needs you:")
                await (self.watch.leave() if how == "out of range" else self.watch.alert(["The Mini finished gear."])
                       if how == "another alert" else self.watch.tap(how))
                await self.watch.until(self.due)

    async def test_a_tap_is_i_ve_got_it(self):
        self.ctx.synthesize = mock.AsyncMock(return_value=np.zeros(24000, np.int16))
        for began, due in ((0.2, []), (30.0, ["attention"])):   # (the tap was on its way: for what Puck said before)
            with self.subTest(began=began), mock.patch.object(session_mod, "ALERT_BEGUN_S", began), \
                    mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                self.prusa.state = "PRINTING"
                await alerts.look_once()
                self.watch = Watch(self.ctx)
                await self.runs_out()
                await self.watch.until("The Prusa needs you:")
                await asyncio.sleep(0.3)
                await self.watch.tap()
                await self.watch.until(lambda: not self.watch.busy)
                self.assertEqual(self.due(), due)

    async def test_a_watch_that_never_says_it_was_there_isn_t_told_for_ever(self):
        self.watch.there = False
        await self.runs_out()
        for _ in range(5):
            await self.watch.until(self.due)
            await alerts.look_once(self.ctx)
        self.assertEqual(self.watch.said.count("needs you"), alerts.TELL_TRIES)
        self.assertEqual(self.due(), ["attention"], "its check's, from then on")

    async def test_the_ids_a_conversation_is_opened_with_have_reached_the_watch(self):
        """The app that names what it has: given in an answer, and not yet named in a check."""
        await self.watch.leave()
        await self.runs_out()
        (given,) = alerts.WATCHER.give(self.watch.device_id, names=True)
        self.assertEqual(self.due(), ["attention"])
        self.watch = Watch(self.ctx)
        await self.watch.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto",
                                                 "alert": [given.id]}))
        self.assertEqual(self.due(), [])
        await self.watch.until("is waiting at its screen.")


class AcrossARestart(Looks):
    """Puck restarts for a deploy, or a fix to its own code, while a print is on. A new process knows what the last one
    kept; its first look comes half a minute after the start."""

    def setUp(self):
        super().setUp()
        self.prusa.start("rack.gcode")

    async def restart(self) -> None:
        alerts.WATCHER = alerts.Watcher()   # (put back by setUp's patch)
        await alerts.take_up()

    async def test_a_print_that_stops_meanwhile_is_told(self):
        await self.looks("PRINTING")
        await self.restart()
        self.assertEqual(alerts.WATCHER.every(self.WATCH), 20, "nobody knows yet: not away for five minutes")
        self.assertEqual(await self.told("ATTENTION"), ["attention"])

    async def test_so_is_one_that_ended(self):
        await self.looks("PRINTING")
        await self.restart()
        self.assertEqual(await self.told("FINISHED"), ["done"])

    async def test_what_was_told_before_isn_t_told_again_and_what_wasn_t_is(self):
        self.assertEqual(await self.told("PRINTING", "ATTENTION"), ["attention"])
        await alerts.keep()
        await self.restart()
        self.assertEqual(alerts.WATCHER.pending("another"), [], "not before a look has said that it is still so")
        self.assertEqual(await self.told("ATTENTION"), [])
        self.assertEqual(await self.told("ATTENTION", device="another"), ["attention"])

    async def test_what_went_on_meanwhile_isn_t_news(self):
        await self.looks("PRINTING", "ATTENTION")
        await self.restart()
        self.assertEqual(await self.told("PRINTING"), [])

    async def test_after_a_long_time_off_only_what_is_still_so_is_told(self):
        """An hour without power: that a print ended in it is no news, as at Puck's first start."""
        await self.looks("PRINTING")
        self.ahead += 3600
        await self.restart()
        self.assertEqual(await self.told("IDLE"), [])
        await self.looks("PRINTING", "ATTENTION")
        self.ahead += 3 * 3600
        await self.restart()
        self.assertEqual(await self.told("ATTENTION"), ["attention"])

    async def test_an_alert_s_id_is_never_used_twice(self):
        await self.looks("PRINTING", "ATTENTION")
        first = alerts.WATCHER.alerts[-1].id
        with mock.patch.object(alerts.time, "time", lambda: time.time() - 60):   # (the clock set right meanwhile)
            await self.restart()
        await self.looks("STOPPED")
        self.assertGreater(alerts.WATCHER.alerts[-1].id, first)

    async def test_what_can_t_be_read_costs_only_that(self):
        await self.looks("PRINTING")
        file = alerts._kept_file()
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        for damaged in ("{", "[]", '{"alerts": [{"id": 1}], "seen": {}, "looked": 0}', '{"alerts": 3}',
                        '{"alerts": [], "seen": [], "looked": 0}'):
            with self.subTest(damaged=damaged), self.assertLogs("puck_server.machines.alerts", "WARNING"):
                file.write_text(damaged)
                await self.restart()
            self.assertEqual(await self.told("PRINTING", "ATTENTION"), ["attention"])

    async def test_a_full_disk_costs_only_the_keeping(self):
        with mock.patch.object(alerts, "_write_json", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs("puck_server.machines.alerts", "WARNING"):
            self.assertEqual(await self.told("PRINTING", "ATTENTION"), ["attention"])

    async def killed_as_a_file_goes_up(self) -> None:
        """Yes to a print, and Puck is killed with its file on the way: the queue as that leaves it, and a new start."""
        self.prusa.state, self.prusa.job, self.prusa.bytes_per_s = "IDLE", None, 1_000_000
        self.prusa.receiving.clear()
        self.stage(extra=bytes(1_500_000))
        await self.looks("IDLE")
        await self.say("Print the P4 case on the Prusa.")
        saying = asyncio.ensure_future(self.say(self.offered))
        await asyncio.to_thread(self.prusa.receiving.wait, 5)
        left = Path(self.tmp.name) / "left"
        shutil.copytree(prints.folder(), left)
        machines.stand_down(True)
        await saying
        machines.stand_down(False)
        shutil.rmtree(prints.folder())
        shutil.move(left, prints.folder())
        await self.restart()

    async def test_a_print_whose_file_was_going_up_isn_t_waiting_as_if_nothing_had_been_and_is_told_of(self):
        """A deploy, or a crash, in the minute or two that a file takes: "Starting the P4 case on the Prusa", and then
        it waited on as before, with nobody told -- or printed, and waited to be printed again."""
        await self.killed_as_a_file_goes_up()
        self.assertEqual(prints.waiting(), [])
        self.assertEqual(await self.told("IDLE"), ["asked"])
        self.assertEqual(alerts.WATCHER.alerts[-1].text,
                         "You asked me to print the P4 case on the Prusa. I was restarted while its file went up, so I "
                         "can't say whether it started. Look at its screen.")
        self.assertIn("can't say whether it was printed", (await self.say("Print the P4 case."))[0])
        await self.restart()
        self.assertEqual(await self.told("IDLE", device="another"), ["asked"], "the same one, not a second")
        self.assertEqual(len(alerts.WATCHER.alerts), 1)

    async def test_one_that_the_printer_did_start_needs_no_word(self):
        for state in ("BUSY", "PRINTING"):
            with self.subTest(state=state), mock.patch.object(alerts, "WATCHER", alerts.Watcher()):
                await self.killed_as_a_file_goes_up()
                self.prusa.job = "p4_case.gcode"
                self.assertEqual(await self.told(state), [])
                self.assertEqual(prints.kept(), [])

    async def test_the_server_takes_up_what_it_kept_and_keeps_who_has_had_what_as_it_stops(self):
        from aiohttp.test_utils import TestServer
        from puck_server import app as app_mod
        ctx = FakeCtx()
        app = app_mod.build_app(ctx, warm_up=False)
        await self.looks("PRINTING", "ATTENTION")
        alerts.WATCHER = alerts.Watcher()
        app["printer_alerts"] = asyncio.ensure_future(app_mod._printer_alerts_later(ctx))   # (what its start starts)
        server = TestServer(app)
        await server.start_server()
        async with asyncio.timeout(10):
            while not alerts.WATCHER.alerts:
                await asyncio.sleep(0.01)
        self.assertEqual(await self.told("ATTENTION"), ["attention"])
        await server.close()
        await self.restart()
        self.assertEqual(await self.told("ATTENTION"), [])


class ThePrint(Lab):
    """"The print", "the printer": said without a name, and answered from what the printers say."""

    async def test_one_that_is_getting_under_way_is_paused(self):
        """It heats and levels for minutes (PrusaLink: BUSY, with the job), and that was "nothing is printing"."""
        for said, name in (("Pause the print.", "p4_case.gcode"), ("Pause the Prusa.", "rack.gcode")):
            self.prusa.start(name)
            self.prusa.state = "BUSY"
            self.assertEqual(await self.say(said), ["Pausing the print on the Prusa.",
                                                    "Paused. Resume it on the printer, or with prusalink resume."])
            self.assertEqual(self.prusa.state, "PAUSED")

    async def test_one_that_won_t_pause_yet_is_said_so(self):
        self.prusa.start("rack.gcode")
        self.prusa.state, self.prusa.refuses_a_pause = "BUSY", 409
        self.assertEqual((await self.say("Pause the print."))[1:],
                         ["The Prusa is still getting ready, and wouldn't pause. Stop it at its screen, or ask me "
                          "again once it prints."])

    async def test_busy_without_a_print_is_nothing_to_pause(self):
        self.prusa.state = "BUSY"
        self.assertEqual(await self.say("Pause the print."), ["Nothing is printing, so there's nothing to pause."])
        self.assertEqual((await self.say("Pause the Prusa."))[1:],
                         ["The Prusa isn't printing, so there was nothing to pause."])
        self.assertEqual(self.prusa.pauses, 0)

    async def two_printing(self) -> Printer:
        """The Prusa's print, and one on the Mini: which then can't be reached."""
        mini = self.printer("mini", "the Mini", job="gear.gcode")
        self.prusa.start("rack.gcode")
        mini.state = "PRINTING"
        await alerts.look_once()
        mini.unreachable = True
        return mini

    async def test_one_whose_printer_is_out_of_reach_isn_t_left_out(self):
        """It had gone wrong, off the Wi-Fi -- and "pause the print" paused the good one on the other printer, with not
        a word of the one Puck hadn't heard from."""
        mini = await self.two_printing()
        self.assertEqual((await self.say("How's the print going?"))[1:],
                         ["I can't reach the Mini just now. At my last look it was printing gear."])
        self.assertEqual(await self.say("Pause the print."),
                         ["The Prusa is printing. The Mini was too, and I can't reach it just now. Which one? Say "
                          "pause, then its name."])
        self.assertEqual((self.prusa.pauses, mini.pauses), (0, 0))
        await self.say("Pause the Prusa.")
        self.assertEqual(self.prusa.pauses, 1)

    async def test_a_printer_that_is_only_switched_off_makes_no_question_of_it(self):
        mini = await self.two_printing()
        for off in ("idle at the last look", "for hours", "never seen"):
            with self.subTest(off=off):
                self.prusa.start("rack.gcode")
                self.prusa.pauses = 0
                if off == "for hours":
                    alerts.WATCHER.seen["mini"] = alerts._Seen("printing", "gear", misses=alerts.LOST_AFTER,
                                                               lost=time.time() - alerts.LOST_PACE_S)
                else:
                    alerts.WATCHER.seen["mini"] = alerts._Seen("idle")
                    if off == "never seen":
                        alerts.WATCHER.seen.pop("mini")
                self.assertEqual(len(await self.say("How's the print going?")), 1)
                self.assertEqual((await self.say("Pause the print."))[0], "Pausing the print on the Prusa.")
                self.assertEqual((self.prusa.pauses, mini.pauses), (1, 0))

    async def test_asked_how_it_is_going_what_went_wrong_is_said(self):
        """The printer had stopped it with an error, or held it at its screen before it began: "Nothing is printing
        right now", and not a word more."""
        self.printer("mini", "the Mini")
        for state, wrong in (("ERROR", ["The Prusa has an error."]), ("ATTENTION", ["The Prusa needs your attention."]),
                             ("IDLE", []), ("FINISHED", [])):
            with self.subTest(state=state):
                self.prusa.state = state
                self.assertEqual(await self.say("How's the print going?"), [*wrong, "Nothing is printing right now."])
        stopped = machines.Reading(["Branzino is idle; its last print, tube_rack, was stopped."],
                                   trouble="It reports error number 2.")
        with mock.patch.object(instruments._Prusa, "status", mock.AsyncMock(return_value=stopped)):
            self.assertEqual((await self.say("How's the print going?"))[0],
                             "Branzino is idle; its last print, tube_rack, was stopped. It reports error number 2.")

    async def test_the_printer_is_the_one_that_is_printing(self):
        """"Pause the printer." was no command: the model was asked, which can't, and said that it had."""
        self.printer("mini", "the Mini")
        for said in ("Pause the printer.", "Pause my 3D printer.", "Pause this print.", "Pause the print job.",
                     "Pause printing."):
            with self.subTest(said=said):
                self.prusa.start("rack.gcode")
                self.assertEqual((await self.say(said))[0], "Pausing the print on the Prusa.")
                self.assertEqual(self.prusa.state, "PAUSED")
        self.prusa.start("rack.gcode")
        self.assertEqual(await self.say("Stop the printer."),
                         ["I can only pause a print, not stop it. Say pause the print, or stop it at the printer's "
                          "screen."])
        self.assertEqual(self.prusa.state, "PRINTING")

    async def test_not_every_word_of_a_printer_is_about_its_print(self):
        for said in ("Stop the printer alerts.", "Pause the printer timer.", "Pause the timer for the printer.",
                     "What does the printer cost?", "Pause.", "Stop."):
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and cmd.kind.startswith("machine"), said)
        machines.remove("prusa")
        self.assertIsNone(commands.parse("Pause the printer."), "with none enrolled")


class WhatTheFileSays(Lab):
    """What a print takes, from its file: PrusaSlicer writes a value for each filament the printer can hold."""

    def sliced(self, grams="10.72", material="PETG", nozzle="0.4", called="the rack", model="MK4IS") -> prints.Staged:
        prints.unstage("rack")
        path = Path(self.tmp.name) / "rack.gcode"
        path.write_text(f"; printer_model={model}\n; filament_type={material}\n; nozzle_diameter={nozzle}\n"
                        f"; filament used [g]={grams}\n; estimated printing time (normal mode)=27m 57s\n")
        return prints.stage(path, called)

    def test_every_filament_it_uses_counts_and_only_those(self):
        """The first of each was said for the whole print: "1 gram of PLA", for eleven of PETG."""
        for grams, material, nozzle, said, mm in (
                ("10.72", "PETG", "0.4", "28 minutes and 11 grams of PETG", 0.4),
                ("0.00, 11.20", "PLA;PETG", "0.4,0.6", "28 minutes and 11 grams of PETG", 0.6),
                ("38.41, 52.96", "PETG;PETG", "0.4,0.4", "28 minutes and 91 grams of PETG", 0.4),
                ("30.1, 0, 5.2", "PLA;PETG;TPU", "0.4,0.4,0.4", "28 minutes and 35 grams of PLA and TPU", 0.4),
                ("1, 2, 3", '"PLA";"PETG";"TPU"', "0.4,0.6,0.4", "28 minutes and 6 grams of PLA, PETG and TPU", None),
                ("12.5", "PLA;PLA;PLA;PLA;PLA", "0.4,0.4,0.4,0.4,0.4", "28 minutes and 12 grams of PLA", 0.4)):
            with self.subTest(grams=grams, material=material):
                job = self.sliced(grams, material, nozzle)
                self.assertEqual((job.how_much(), job.nozzle), (said, mm))

    async def test_the_filament_in_the_printer_is_held_against_the_one_it_uses(self):
        """"The Prusa has PETG loaded. Load PLA, then ask me again", of a print that is all PETG."""
        self.sliced("0.00, 11.20", "PLA;PETG", "0.4,0.4")
        self.assertIn("Is the bed clear?", " ".join(await self.say("Print the rack on the Prusa.")))
        self.prusa.material = "PLA"
        self.assertIn("The Prusa has PLA loaded, and the rack was sliced for PETG. Load PETG, then ask me again.",
                      await self.say("Print the rack on the Prusa."))

    async def test_with_several_nobody_can_say_what_is_loaded_and_puck_doesn_t(self):
        self.sliced("30.1, 5.2", "PLA;TPU", "0.4,0.4")
        said = " ".join(await self.say("Print the rack on the Prusa."))
        self.assertIn("It takes 2 filaments, PLA and TPU: I can't check that they are loaded.", said)
        self.assertIn("Is the bed clear?", said)

    async def notes(self) -> str:
        """What is said between what the print is and the question."""
        first, question = await self.say("Print the rack on the Prusa.")
        self.assertEqual(question, "Is the bed clear? Say yes to start it.")
        return first.partition(", on the Prusa.")[2].strip()

    async def test_what_can_t_be_checked_is_said_before_the_question(self):
        """The filament a printer didn't tell of was; its nozzle wasn't, nor a file that says nothing of itself, nor one
        for another printer: "Is the bed clear?" came as if all of that had been seen to."""
        self.sliced()
        self.assertEqual(await self.notes(), "", "all is checked: nothing more is said")
        self.prusa.nozzle = None
        self.assertEqual(await self.notes(), "I can't tell what nozzle it has: this one wants 0.4 millimetres.")
        self.prusa.nozzle = 0.4
        for material, nozzle, said in (("", "0.4", "The file doesn't say what filament it was sliced for."),
                                       ("PETG", "", "The file doesn't say what nozzle it was sliced for."),
                                       ("", "", "The file doesn't say what filament or nozzle it was sliced for.")):
            self.sliced(material=material, nozzle=nozzle)
            self.assertEqual(await self.notes(), said)
        self.sliced("3, 4", "PLA;PETG", "0.4,0.6")
        self.assertEqual(await self.notes(),
                         "It takes 2 filaments, PLA and PETG: I can't check that they are loaded, nor the nozzles.")

    async def test_a_file_for_another_model_of_printer_is_said_to_be_one(self):
        other = "It was sliced for another model, {}, as far as I can tell."
        for name, model, note in ((None, "MK4", ""), (None, "MK4SMMU3", ""), (None, "MINI", other.format("MINI")),
                                  ("the MK4S", "MK4IS", ""), ("the XL", "XL5IS", ""), ("the CORE One", "COREONE", ""),
                                  ("the MK3.5", "MK3.5", ""), ("the MK3", "MK3.5", other.format("MK3.5")),
                                  ("the XL", "MK4IS", other.format("MK4IS")), ("the XL", "", "")):
            with self.subTest(name=name, model=model):
                self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=self.prusa.address,
                           scopes=("read", "act", "start"), aliases=(name,) if name else ())
                self.sliced(model=model)
                self.assertEqual(await self.notes(), note)


class AComputer(Folder, quick.Case):
    """How one of your computers is, from what its agent sends -- the agent of today, and one from before."""
    SENT = {"ok": True, "uptime_s": 90000, "load": [0.1], "cpus": 8, "mem_total_kb": 8 << 20,
            "mem_available_kb": 4 << 20, "disks": [{"path": "/", "total": 100, "free": 40}],
            "gpus": [{"temp": 51, "util": 3}], "battery": {"percent": 81, "status": "discharging"}, "failed": []}

    async def told(self, words="How's the laptop?", **sent) -> list[str]:
        self.enrol(id="laptop", called="the laptop", kind="computer", address="maker@laptop", scopes=("read",),
                   aliases=())
        answer = json.dumps({**self.SENT, **sent}).encode()
        ssh = mock.Mock(returncode=0, communicate=mock.AsyncMock(return_value=(answer, b"")))
        with mock.patch.object(asyncio, "create_subprocess_exec", mock.AsyncMock(return_value=ssh)):
            return [line async for line in machines.speak(commands.parse(words))]

    async def test_a_service_that_failed_is_heard_however_much_else_there_is_to_tell(self):
        """Of a laptop with a graphics card it was the fifth thing told, and four are said."""
        said = await self.told(failed=["backup.service"])
        self.assertEqual((len(said), said[1]), (4, "1 service failed: backup."))
        said = await self.told("How are my computers?", failed=["backup.service"])
        self.assertEqual(said, ["The laptop has been up 1 day, and is barely busy. 1 service failed: backup."])

    async def test_what_couldn_t_be_asked_isn_t_called_fine(self):
        for sent, last in (({}, "Nothing has failed."),   # (and so it is of an agent from before, which can't say)
                           ({"failed_unknown": True}, "I can't tell whether a service has failed there.")):
            self.assertEqual((await self.told(battery=None, **sent))[-1], last)

    def test_the_agent_says_when_it_couldn_t_ask(self):
        """A stalled disk, a bus that isn't there, no systemd at all: an empty list, and "Nothing has failed."."""
        bin_ = Path(self.tmp.name) / "bin"
        bin_.mkdir()
        ctl = bin_ / "systemctl"
        for how, script, failed, unknown in (
                ("well", "true", [], False),
                ("one failed", '[ "$1" = --user ] || echo "backup.service loaded failed failed"', ["backup.service"],
                 False),
                ("no user manager", '[ "$1" != --user ]', [], False),
                ("no bus", "echo 'Failed to connect to bus' >&2; exit 1", [], True),
                ("too slow", "exec sleep 5", [], True), ("no systemd", None, [], True)):
            with self.subTest(how=how):
                ctl.unlink(missing_ok=True)
                if script is not None:
                    ctl.write_text(f"#!/bin/sh\n{script}\n")
                    ctl.chmod(0o755)
                run = mock.patch.object(agent._run, "__defaults__", (0.5,))
                with mock.patch.dict("os.environ", {"PATH": f"{bin_}:/usr/bin:/bin" if script else str(bin_)}), run:
                    out = agent.status()
                self.assertEqual((out["failed"], out.get("failed_unknown", False)), (failed, unknown))


if __name__ == "__main__":
    unittest.main()
