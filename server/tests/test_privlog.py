"""Puck's own log and the rich log (privlog.py, trace.py): the words go to Puck's own files, never to the system
journal; a file rewritten by forget.py is followed, not written past; and each exchange lands whole in the rich log,
or not at all when it is turned off."""

import ast
import asyncio
import io
import json
import logging
import os
import tempfile
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import privlog, review, trace

import quick

SRC = Path(__file__).resolve().parent.parent / "src" / "puck_server"


def record(msg, *args, exc=None, name="puck_server.session") -> logging.LogRecord:
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, exc)


LEVELS = ("debug", "info", "warning", "error", "exception", "critical")


def formatted_log_calls(source: str) -> list[tuple[int, str, str]]:
    """Every call of a logging method -- on any logger, whatever it is called -- whose message is not a plain string:
    (line, the call, the message as written)."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr in LEVELS:
            msg = node.args[0] if node.args else None
        elif node.func.attr == "log":
            msg = node.args[1] if len(node.args) > 1 else None
        else:
            continue
        if msg is not None and not (isinstance(msg, ast.Constant) and isinstance(msg.value, str)):
            out.append((node.lineno, f"{ast.unparse(node.func.value)}.{node.func.attr}", ast.unparse(msg)))
    return sorted(out)


class TheJournalGetsNoWords(unittest.TestCase):
    def test_what_was_filled_in_is_left_out(self):
        f = privlog.WordsFree()
        line = f.format(record("heard %.1fs of speech at %.0f dBFS: %r", 2.1, -30.0, "my PIN is 4471"))
        self.assertIn("heard …s of speech at … dBFS: …", line)
        self.assertNotIn("4471", line)
        self.assertNotIn("2.1", line)
        self.assertIn("say: …", f.format(record("say: %s", "the plasmid is pUC19-Rivera")))
        self.assertIn("100%", f.format(record("battery at 100%%")) .replace("%%", "%"))

    def test_a_message_made_before_it_came_loses_what_is_quoted(self):
        msg = ("Task exception was never retrieved\nfuture: <Task finished name='Task-2' coro=<vault_pages() done> "
               "exception=ValueError(\"invalid literal for int() with base 10: 'the Rivera isolate died'\")>")
        line = privlog.WordsFree().format(record(msg, name="asyncio"))
        self.assertNotIn("Rivera", line)
        self.assertIn("Task exception was never retrieved", line)
        line = privlog.WordsFree().format(record("GET https://api.openalex.org/works?search=rivera+isolate failed",
                                                 name="aiohttp.client"))
        self.assertNotIn("rivera", line)
        self.assertIn("https://api.openalex.org/works?…", line)
        self.assertIn("can't answer and won't wait", privlog.WordsFree().format(record("the box can't answer and won't wait")))
        line = privlog.WordsFree().format(record(
            "exception=UnicodeDecodeError('utf-8', b'the door code is 4471 \\xff', 41, 42, 'invalid start byte') "
            "and r'a raw one' and u'4471 again'", name="asyncio"))
        self.assertNotIn("4471", line)
        self.assertNotIn("raw one", line)

    def test_a_traceback_is_only_its_name(self):
        try:
            raise ValueError("couldn't parse 'the patient record of Jane Doe'")
        except ValueError:
            import sys
            line = privlog.WordsFree().format(record("reply failed", exc=sys.exc_info()))
        self.assertIn("ValueError", line)
        self.assertNotIn("Jane", line)

    def test_every_log_call_in_the_server_passes_its_words_as_arguments(self):
        """The journal is words-free only because what was said is always an argument ("%r", text), never made into
        the message first. An f-string, a %, a + or a .format() in front of a log call would put it in the journal."""
        allowed = {("app.py", "log.warning", "message"), ("away.py", "log.warning", "message"),   # no words in these
                   ("session.py", "log.info", "turn.summary"),
                   ("review.py", "p.error", "str(e)")}   # (argparse's, about a --date that isn't one)
        found = []
        for path in sorted(SRC.glob("*.py")):
            for line, call, what in formatted_log_calls(path.read_text()):
                if not any(path.name == f and call == c and what.startswith(w) for f, c, w in allowed):
                    found.append(f"{path.name}:{line}: {call}({what[:80]})")
        self.assertEqual(found, [], "these would put words into the system journal")

    def test_the_check_sees_a_log_call_whatever_it_is_called_on(self):
        source = "\n".join([
            '_SESSION_LOG.info(f"say: {line}")',                       # a logger by another name (ask.py's)
            'logging.getLogger(__name__).warning(f"heard {text}")',   # one made on the spot
            'log.log(logging.INFO, f"heard {text}")',                 # the level as an argument
            'self.log.info("heard " + text)',                         # an attribute
            'log.info("heard %s" % text)',                            # % before logging sees it
            'log.info("heard {}".format(text))',
            'log.info("heard %r", text)',                             # (this one is right: never flagged)
        ])
        self.assertEqual([line for line, _, _ in formatted_log_calls(source)], [1, 2, 3, 4, 5, 6])


class OwnLog(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.h = privlog.PrivateLog(self.folder)
        self.h.setFormatter(logging.Formatter("%(message)s"))

    def tearDown(self):
        self.h.close()
        self._tmp.cleanup()

    def lines(self) -> list[dict]:
        return privlog.read_lines(date.today(), self.folder)

    def test_whole_lines_with_the_turn_they_belong_to(self):
        token = privlog.TURN.set("20261220-022705-abcdef")
        try:
            self.h.emit(record("heard: %r", "where are the tips"))
        finally:
            privlog.TURN.reset(token)
        self.h.emit(record("idle"))
        got = self.lines()
        self.assertEqual([g["MESSAGE"] for g in got], ["heard: 'where are the tips'", "idle"])
        self.assertEqual(got[0]["turn"], "20261220-022705-abcdef")
        self.assertNotIn("turn", got[1])
        self.assertEqual(oct(os.stat(privlog.path(date.today(), self.folder)).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(self.folder).st_mode & 0o777), "0o700")

    def test_what_is_written_on_another_thread_says_whose_it_is_too(self):
        """The recognizers' lines have words in them ("lab words from Parakeet: ..."). Written on a thread of their own they
        belonged to no turn, so a deletion had only their words to go by (2026-12-22)."""
        from puck_server.app import Context
        ctx = types.SimpleNamespace(tts=None, stt_pool=ThreadPoolExecutor(1))
        self.addCleanup(ctx.stt_pool.shutdown)
        log = logging.getLogger("puck_server.test_threads")
        log.addHandler(self.h)
        self.addCleanup(log.removeHandler, self.h)
        log.propagate, log.level = False, logging.INFO

        async def hear(turn, words):
            privlog.TURN.set(turn)
            privlog.DEVICE.set("puck-1")
            await Context.run_blocking(ctx, log.info, "heard %r", words)

        async def two():   # (each in a task of its own, as two devices are)
            await asyncio.gather(hear("turn-a", "Sure."), hear("turn-b", "Skip."))
        quick.run(two())
        self.assertEqual([(e["MESSAGE"].split()[-1], e.get("turn"), e.get("device")) for e in self.lines()],
                         [("'Sure.'", "turn-a", "puck-1"), ("'Skip.'", "turn-b", "puck-1")])

    def test_closed_it_lets_go_of_its_file(self):
        self.h.emit(record("heard %r", "my bank PIN is 4471"))
        fd = self.h._out[1]
        self.h.close()
        self.assertIsNone(self.h._out)
        with self.assertRaises(OSError):   # (else forget.py's replaced copy stays readable through it)
            os.fstat(fd)

    def test_when_its_file_cant_be_written_no_words_go_to_stderr(self):
        os.symlink("/dev/full", privlog.path(date.today(), self.folder))   # (a full disk: ENOSPC)
        err = io.StringIO()
        with redirect_stderr(err):
            self.h.emit(record("heard %.1fs of speech at %.0f dBFS: %r", 2.1, -30.0, "my bank PIN is 4471"))
        self.assertIn("couldn't be written", err.getvalue())
        self.assertNotIn("4471", err.getvalue())
        self.assertNotIn("heard", err.getvalue())

    def test_an_exception_nothing_caught_goes_to_the_journal_without_its_words(self):
        # A Puck program as systemd runs it, whose stderr is the journal: a plain thread, the main thread and a __del__
        # each raise with what was said in the message. Python's own hooks printed it all there (2026-12-21).
        import subprocess
        import sys
        import textwrap
        code = textwrap.dedent(f"""
            import logging, threading
            from pathlib import Path
            from puck_server import privlog
            privlog.LOG_DIR = Path({str(self.folder)!r})
            privlog.setup(logging.Formatter("%(message)s"))
            def boom():
                raise ValueError("couldn't read 'my bank PIN is 4471'")
            t = threading.Thread(target=boom, name="reader")
            t.start()
            t.join()
            class Late:
                def __del__(self):
                    raise ValueError("couldn't read 'my bank PIN is 4471'")
            Late()
            raise ValueError("couldn't read 'my bank PIN is 4471'")
            """)
        env = {**os.environ, "PYTHONPATH": str(SRC.parent), "PUCK_DATA_DIR": str(self.folder)}
        env.pop("PUCK_JOURNAL_DETAIL", None)
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
        self.assertNotIn("4471", done.stderr)
        self.assertEqual(done.stderr.count("[ValueError: see Puck's own log]"), 3, done.stderr)
        self.assertEqual(privlog.path(date.today(), self.folder).read_text().count("4471"), 3,
                         "whole in Puck's own log, which forget.py can delete from")

    def test_a_line_cut_short_before_it_is_not_glued_to_the_next(self):
        p = privlog.path(date.today(), self.folder)
        p.write_bytes(b'{"__REALTIME_TIMESTAMP": "1", "MESSAGE": "cut sho')   # (a crash, or a disk that filled up)
        self.h.emit(record("whole"))
        self.assertEqual([g["MESSAGE"] for g in self.lines()], ["whole"])

    def test_a_line_written_in_pieces_is_written_whole(self):
        real = os.write
        with mock.patch.object(privlog.os, "write", side_effect=lambda fd, data: real(fd, bytes(data[:3]))):
            self.h.emit(record("a line longer than three bytes"))
        self.assertEqual([g["MESSAGE"] for g in self.lines()], ["a line longer than three bytes"])

    def test_a_file_rewritten_under_it_is_followed_not_written_past(self):
        self.h.emit(record("one"))
        p = privlog.path(date.today(), self.folder)
        tmp = p.with_suffix(".tmp")
        tmp.write_text("")          # forget.py: the day's file again, without "one"
        os.replace(tmp, p)
        self.h.emit(record("two"))
        self.assertEqual([g["MESSAGE"] for g in self.lines()], ["two"])

    def test_following_it_goes_on_past_midnight(self):
        """tools/puck-log -f: yesterday's file stays as it is, and was watched for ever (2026-12-22)."""
        day, shown = [date(2026, 12, 21)], []

        def write(text, mode="a"):
            with open(privlog.path(day[0], self.folder), mode) as f:
                f.write(json.dumps({"__REALTIME_TIMESTAMP": str(int(time.time() * 1e6)), "MESSAGE": text}) + "\n")

        class Clock(date):
            @classmethod
            def today(cls):
                return day[0]

        def midnight():
            write("the last one")
            day[0] = date(2026, 12, 22)
            write("the first one")

        steps = iter((lambda: write("late in the evening"), midnight, lambda: write("in the morning"),
                      lambda: write("after a rewrite", "w"), lambda: write("and on")))

        def sleep(_):
            try:
                next(steps)()
            except StopIteration:
                raise KeyboardInterrupt from None

        write("before")
        with mock.patch.object(privlog, "LOG_DIR", self.folder), mock.patch.object(privlog, "date", Clock), \
                mock.patch.object(privlog.time, "sleep", sleep), mock.patch("builtins.print", lambda text, **kw: shown.append(text)), \
                self.assertRaises(KeyboardInterrupt):
            privlog.main(["--follow"])
        self.assertEqual(shown, ["before", "late in the evening", "the last one", "the first one", "in the morning", "and on"])

    def test_old_days_go(self):
        old = privlog.path(date.today() - timedelta(days=40), self.folder)
        nightly = self.folder / f"nightly-{date.today() - timedelta(days=40):%Y-%m-%d}.jsonl"
        recent = privlog.path(date.today() - timedelta(days=3), self.folder)
        for p in (old, nightly, recent):
            p.write_text("{}\n")
        with mock.patch.dict(os.environ, {"PUCK_LOG_DAYS": "30"}):
            gone = privlog.prune(self.folder)
        self.assertEqual(sorted(gone), sorted([old, nightly]))
        self.assertTrue(recent.exists())

    def test_the_review_reads_it_and_the_journal_only_for_what_came_before(self):
        day = date(2026, 12, 20)
        own_at = datetime(2026, 12, 20, 3, 0)
        p = privlog.path(day, self.folder)
        p.write_text(json.dumps({"__REALTIME_TIMESTAMP": str(int(own_at.timestamp() * 1e6)), "_PID": "9",
                                 "MESSAGE": "03:00:00 INFO    puck_server.session: listening (mode auto)"}) + "\n")
        before = review.Line(datetime(2026, 12, 20, 1, 0), "8", "INFO", "puck_server.session", "listening (mode auto)")
        after = review.Line(datetime(2026, 12, 20, 4, 0), "9", "INFO", "puck_server.session", "heard …")
        with mock.patch.object(privlog, "LOG_DIR", self.folder), \
                mock.patch.object(review, "_read_system_journal", return_value=[before, after]), \
                mock.patch.object(review, "_journal_readable", return_value=True):
            lines = review.read_journal(day)
        self.assertEqual([(line.at.hour, line.pid) for line in lines], [(1, "8"), (3, "9")])
        with mock.patch.object(privlog, "LOG_DIR", self.folder), \
                mock.patch.object(review, "_journal_readable", return_value=False):
            self.assertEqual(len(review.read_journal(day)), 1, "no systemd here: Puck's own log is all there is")

    def test_a_reset_mark_from_the_future_is_said_and_not_obeyed(self):
        marker = self.folder / "reset.json"
        marker.write_text(json.dumps({"at": (datetime.now() + timedelta(days=60)).isoformat(), "level": "brain"}))
        with mock.patch.object(privlog, "RESET_FILE", marker):
            with self.assertLogs("puck_server.privlog", "WARNING"):
                self.assertIsNone(privlog.reset_at())
            marker.write_text(json.dumps({"at": "2026-12-20T08:00:00", "level": "brain"}))
            self.assertEqual(privlog.reset_at(), datetime(2026, 12, 20, 8, 0))

    def test_a_nightly_job_says_it_is_running(self):
        import fcntl
        lock = self.folder / ".nightly-running"
        import sys
        import threading
        with mock.patch.object(privlog, "NIGHTLY_LOCK", lock), mock.patch.object(privlog, "_nightly", None), \
                mock.patch.object(privlog, "LOG_DIR", self.folder), mock.patch.object(logging, "basicConfig"), \
                mock.patch.object(threading, "excepthook", threading.excepthook), \
                mock.patch.object(sys, "excepthook", sys.excepthook), \
                mock.patch.object(sys, "unraisablehook", sys.unraisablehook):   # (setup sets them: put back after)
            privlog.setup(logging.Formatter("%(message)s"), stream="nightly")
            fd = os.open(lock, os.O_RDWR)
            with self.assertRaises(OSError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # (what forget.reset tries)
            os.close(fd)
            os.close(privlog._nightly)

    def test_nothing_from_before_a_reset_is_read_again(self):
        day = date(2026, 12, 20)
        old_journal = [review.Line(datetime(2026, 12, 19, 21, 0), "8", "INFO", "puck_server.session",
                                   "heard 2.1s of speech at -30 dBFS: 'my new door code is 4491'"),
                       review.Line(datetime(2026, 12, 20, 1, 0), "8", "INFO", "puck_server.session",
                                   "heard 2.1s of speech at -30 dBFS: 'the morning one'"),
                       review.Line(datetime(2026, 12, 20, 9, 0), "8", "INFO", "puck_server.session",
                                   "heard 2.1s of speech at -30 dBFS: 'after it'")]
        marker = self.folder / "reset.json"
        marker.write_text(json.dumps({"at": "2026-12-20T08:00:00", "level": "brain"}))
        with mock.patch.object(privlog, "LOG_DIR", self.folder), mock.patch.object(privlog, "RESET_FILE", marker), \
                mock.patch.object(review, "_journal_readable", return_value=True), \
                mock.patch.object(review, "_read_system_journal",
                                  side_effect=lambda d: [x for x in old_journal if x.at.date() == d]):
            self.assertEqual(review.read_journal(date(2026, 12, 19)), [], "a day before the reset: nothing")
            self.assertEqual([x.text[-10:] for x in review.read_journal(day)], ["'after it'"])


class RichLog(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.addCleanup(privlog.TURN.set, None)   # (trace.begin sets them: no later test may find a turn going)
        self.addCleanup(trace.CURRENT.set, None)
        p = mock.patch.object(trace, "RICH_DIR", self.folder)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def run_turn(self, **env) -> list[dict]:
        with mock.patch.dict(os.environ, env):
            t = trace.begin("02:00:00", "s1")
            trace.add("heard", text="what is the Tm of my primer", seconds=np.float32(1.5), dbfs=np.float64(-31.2))
            trace.add("model", messages=trace.messages([{"role": "system", "content": "You are Puck."},
                                                        {"role": "user", "content": "what is the Tm"}]),
                      output="About 58 degrees.")
            trace.add("say", text="About 58 degrees.")
            t.finish()
        p = self.folder / f"{datetime.fromtimestamp(t.started):%Y-%m-%d}.jsonl"
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    def test_an_exchange_whole_and_the_prompt_once(self):
        got = self.run_turn(PUCK_RICH_LOG="on")
        self.assertEqual(len(got), 1)
        kinds = [e["kind"] for e in got[0]["events"]]
        self.assertEqual(kinds, ["heard", "model", "say"])
        heard = got[0]["events"][0]
        self.assertEqual(heard["seconds"], 1.5)    # (numpy's numbers as Python's)
        system = got[0]["events"][1]["messages"][0]
        self.assertEqual(set(system), {"role", "prompt"})
        self.assertEqual((self.folder / "prompts" / f"{system['prompt']}.txt").read_text(), "You are Puck.")
        self.assertTrue(got[0]["id"].startswith(datetime.now().strftime("%Y%m%d")))

    def test_turned_off_it_keeps_nothing(self):
        self.assertEqual(self.run_turn(PUCK_RICH_LOG="off"), [])
        self.assertFalse((self.folder / "prompts").exists())

    def test_a_turn_with_nothing_heard_is_no_exchange(self):
        with mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"}):
            t = trace.begin("w", "s")
            trace.add("listen", mode="auto")
            t.finish()
        self.assertEqual(list(self.folder.glob("*.jsonl")), [])

    def test_the_simulator_is_not_anyone(self):
        with mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"}):
            t = trace.begin("sim:devsim", "s")
            trace.add("heard", text="what time is it")
            t.finish()
        self.assertEqual(list(self.folder.glob("*.jsonl")), [])

    def test_it_never_costs_an_answer(self):
        t = trace.Trace("w", "s")
        t.add("heard", weird=object(), arr=np.zeros(3))   # (not JSON, and ambiguous to compare)
        t.add("say", text="still here")
        self.assertEqual([e["kind"] for e in t.events][-1], "say")

    def test_a_private_turn_keeps_only_its_own_words(self):
        with mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"}):
            t = trace.begin("02:00:00", "s1")
            trace.add("heard", text="Delete it for good.")
            trace.add("model", messages=trace.messages([{"role": "user", "content": "my bank PIN is 4471"},
                                                        {"role": "user", "content": "Delete"}]), output="")
            t.private()   # (session.py's forget_last)
            trace.add("model", messages=[{"role": "user", "content": "my bank PIN is 4471"}])
            trace.add("log", level="WARNING", message="about my bank PIN is 4471")
            trace.add("say", text="Deleted from 7 places.")
            t.finish()
        line = next(self.folder.glob("*.jsonl")).read_text()
        self.assertNotIn("4471", line)
        self.assertEqual([e["kind"] for e in json.loads(line)["events"]], ["heard", "say"])

    def test_its_lines_carry_the_turn_and_a_new_turn_finishes_the_last(self):
        with mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"}):
            first = trace.begin("w", "s")
            trace.add("heard", text="one")
            self.assertEqual(privlog.TURN.get(), first.id)
            second = trace.begin("w", "s")
            self.assertTrue(first.done)
            self.assertEqual(privlog.TURN.get(), second.id)
        self.assertEqual(len(list(self.folder.glob("*.jsonl"))), 1)


if __name__ == "__main__":
    unittest.main()
