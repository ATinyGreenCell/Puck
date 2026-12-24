"""The hearing check: measuring the wake word's scores, including the attempts that would miss.

What matters here is that the numbers are read from the puck's own log exactly, that the normal
threshold is never confused with the floor a running check sets, and that the advice is honest
when the scores do not support lowering anything.
"""

import shutil
import tempfile
import time
import unittest
from pathlib import Path

import test_realtime
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401

from puck_server import commands, wakecheck
from puck_server.wakecheck import SCORE_LINE, THRESHOLD_LINE, Check

REAL = ("18:05:56.835 192.168.1.20 I (101208) CustomWakeWord: "
        "Custom wake word detected: command_id=2, string= hd PcK, prob=0.189642")
BOOT = "18:05:40.001 192.168.1.20 I (1208) CustomWakeWord: Wake word threshold 0.15, window 3000 ms"


def check(scores, **kw) -> Check:
    c = Check(device="puck", **kw)
    for s in scores:
        c.saw(f"CustomWakeWord: Custom wake word detected: command_id=2, string= hd PcK, prob={s}")
    return c


class ReadingTheLog(unittest.TestCase):
    def test_a_real_score_line(self):
        m = SCORE_LINE.search(REAL)
        self.assertIsNotNone(m)
        self.assertEqual(float(m["prob"]), 0.189642)
        self.assertEqual(m["word"].strip(), "hd PcK")

    def test_only_a_score_line_counts(self):
        c = Check(device="puck")
        for line in ("I (1) PuckTimers: timer 1 done", BOOT, "", "prob=0.5 somewhere else"):
            self.assertIsNone(c.saw(line))
        self.assertEqual(c.counted, 0)
        self.assertIsNotNone(c.saw(REAL))
        self.assertEqual(c.counted, 1)

    def test_the_boot_threshold_is_taken_but_not_a_check_s_own_floor(self):
        """A check logs the threshold it sets. Reading that back as 'normal' would make the next
        check measure itself against the floor the last one left."""
        m = THRESHOLD_LINE.search(BOOT)
        self.assertEqual(round(float(m["threshold"]) * 100), 15)
        for line in ("CustomWakeWord: wake word threshold now 0.04",
                     "CustomWakeWord: wake word check: time's up, threshold back to 0.15"):
            self.assertIsNone(THRESHOLD_LINE.search(line))


class WhenItIsOver(unittest.TestCase):
    def test_enough_attempts_and_a_pause_finishes_it(self):
        c = check([0.2] * 3, want=3)
        c.heard[-1].at = time.monotonic() - (wakecheck.GRACE_S + 1)
        self.assertTrue(c.finished)

    def test_it_waits_a_moment_for_a_straggler(self):
        c = check([0.2] * 3, want=3)
        self.assertFalse(c.finished)   # the last one only just arrived

    def test_running_out_of_time_finishes_it(self):
        c = check([0.2], want=12, seconds=60)
        self.assertFalse(c.finished)
        c.started = time.monotonic() - 61
        self.assertTrue(c.finished)

    def test_stopping_finishes_it(self):
        c = check([0.2], want=12)
        c.stopped = True
        self.assertTrue(c.finished)


class WhatItConcludes(unittest.TestCase):
    def test_what_a_threshold_would_have_caught(self):
        c = check([0.05, 0.11, 0.16, 0.22, 0.4])
        self.assertEqual(c.caught_at(15), 3)
        self.assertEqual(c.caught_at(10), 4)
        self.assertEqual(c.caught_at(4), 5)
        self.assertEqual(c.caught_at(50), 0)

    def test_the_real_day_s_numbers(self):
        """2026-12-13, threshold 0.15: every score sat just above it, which is what a truncated
        distribution looks like and why misses had to be measured, not inferred."""
        c = check([0.151, 0.165, 0.171, 0.19, 0.207, 0.21, 0.227, 0.23, 0.231, 0.289,
                   0.341, 0.364, 0.393], normal_pct=15)
        s = c.summary()
        self.assertEqual(s["caught_now"], 13)     # all of them: nothing below the threshold
        self.assertEqual(s["lowest"], 0.151)

    def test_too_few_to_advise(self):
        c = check([0.2, 0.3, 0.4])
        self.assertIsNone(c.suggest())
        self.assertIn("isn't enough", " ".join(c.spoken()))

    def test_nothing_heard_changes_nothing(self):
        c = check([])
        self.assertEqual(c.summary()["heard"], 0)
        self.assertIsNone(c.summary()["lowest"])
        self.assertIn("Nothing has changed", " ".join(c.spoken()))

    def test_a_lower_threshold_is_offered_when_it_would_help(self):
        c = check([0.10, 0.11, 0.13, 0.14, 0.16, 0.2, 0.25, 0.3, 0.35, 0.4], normal_pct=15)
        self.assertEqual(c.caught_at(15), 6)
        suggested = c.suggest()
        self.assertIsNotNone(suggested)
        self.assertLess(suggested, 15)
        self.assertGreaterEqual(suggested, wakecheck.MIN_SENSIBLE_PCT)
        self.assertGreater(c.caught_at(suggested), 6)
        self.assertIn(f"use {suggested} percent", " ".join(c.spoken()))

    def test_the_worst_attempt_does_not_drag_the_threshold_down(self):
        """One mumbled "Hey Puck" must not set the threshold where the room wakes it."""
        c = check([0.02, 0.3, 0.31, 0.33, 0.35, 0.36, 0.38, 0.4, 0.42, 0.45], normal_pct=40)
        self.assertGreater(c.suggest(), 20)

    def test_it_says_so_when_a_number_will_not_fix_it(self):
        """Their quiet attempts score so low that catching them would need a threshold the room
        would trip. A number here would trade missed wakes for false ones, so none is offered."""
        c = check([0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.3, 0.33, 0.35, 0.4], normal_pct=15)
        self.assertIsNone(c.suggest())
        said = " ".join(c.spoken())
        self.assertIn("trained on your voice", said)
        self.assertNotIn("Say use", said)

    def test_nothing_missed_says_the_number_is_fine(self):
        c = check([0.4, 0.42, 0.45, 0.5, 0.55, 0.6], normal_pct=15)
        self.assertIn("about right where it is", " ".join(c.spoken()))


class KeepingIt(unittest.TestCase):
    def test_the_numbers_and_the_report_are_written(self):
        c = check([0.06, 0.09, 0.12, 0.14, 0.18, 0.21, 0.3, 0.33], normal_pct=15)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.assertIsNotNone(c.save(root / "checks"))
        path = c.write_report(root / "reports")
        self.assertIsNotNone(path)
        written = path.read_text(encoding="utf-8")
        self.assertIn("Hearing check", written)
        self.assertIn("| threshold | would have woken |", written)
        self.assertIn("0.06", written)

    def test_an_unwritable_folder_is_not_a_crash(self):
        c = check([0.2] * 6)
        missing = Path("/proc/nowhere/at/all")
        self.assertIsNone(c.save(missing))
        self.assertIsNone(c.write_report(missing))


if __name__ == "__main__":
    unittest.main()


class Asking(unittest.TestCase):
    """What starts and stops a check, and the words it must never take for itself."""

    def kind(self, text):
        c = commands.parse(text)
        return c and c.kind

    def test_starting_and_stopping(self):
        for said in ("test your hearing", "check your hearing", "check your wake word",
                     "test the wake word", "how well do you hear me", "do a hearing test",
                     "why can't you hear me", "how well can you hear me", "can you hear me okay"):
            with self.subTest(said=said):
                self.assertEqual(self.kind(said), "hearing_start")
        for said in ("stop the hearing test", "cancel the hearing check", "stop the test"):
            with self.subTest(said=said):
                self.assertEqual(self.kind(said), "hearing_stop")
        self.assertEqual(self.kind("how did the hearing test go"), "hearing_report")

    def test_stop_listening_is_still_how_a_conversation_ends(self):
        """It was briefly taken for "stop the hearing check", because "listening" was one of the
        words this looked for. Ending a conversation matters far more than a check does."""
        for said in ("Stop listening.", "stop listening", "stop", "be quiet", "never mind"):
            with self.subTest(said=said):
                self.assertEqual(self.kind(said), "stop")

    def test_bench_talk_starts_nothing(self):
        for said in ("can you hear me?", "I can't hear you", "test the gel", "check the incubator",
                     "my hearing is going", "stop the centrifuge"):
            with self.subTest(said=said):
                self.assertNotIn(self.kind(said), ("hearing_start", "hearing_stop"))

    def test_a_threshold_is_only_offered_in_its_moment(self):
        """"Use 10 percent" out of the blue is lab talk, not a setting."""
        self.assertIsNone(commands.parse("use 10 percent"))
        self.assertEqual(commands.parse_hearing_apply("use 10 percent").level, 10)
        self.assertIsNone(commands.parse_hearing_apply("use 10 microlitres"))
        self.assertIsNone(commands.parse_hearing_apply("use 200 percent"))


class ThroughTheSession(test_realtime.Realtime):
    """The spoken side. These exist because the module was once used in session.py without being
    imported, which no unit test of wakecheck.py itself could ever have caught: every one of
    these paths would have failed with "something went wrong" the first time it was asked for."""

    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        """A check writes its numbers and a report. Send both to a temporary folder: a test must
        never leave anything in the real notebook."""
        super().setUp()
        self.kept = (wakecheck.TRIALS_DIR, wakecheck.REPORTS_DIR)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        wakecheck.TRIALS_DIR, wakecheck.REPORTS_DIR = root / "checks", root / "reports"

    def tearDown(self):
        wakecheck.TRIALS_DIR, wakecheck.REPORTS_DIR = self.kept
        super().tearDown()

    def puck(self, unknown=()):
        s = self.session(Recorder())
        s.ctx.wake_check = None
        s.ctx.wake_threshold_pct = 15
        self.calls = []

        async def device_tool(name, arguments, wait_s=None):
            self.calls.append((name, arguments))
            if name in unknown:
                return "unknown", "old firmware"
            if name == "self.wakeword.check":
                return "ok", {"normal_pct": 20, "running": bool(arguments.get("seconds"))}
            return "ok", True

        s.device_tool = device_tool
        return s

    async def say(self, s, text):
        return [line async for line in s.run_command(s.command_for(text))]

    async def test_starting_asks_the_puck_and_tells_them_what_to_do(self):
        s = self.puck()
        said = await self.say(s, "Test your hearing")
        self.assertEqual(self.calls[0][0], "self.wakeword.check")
        self.assertEqual(self.calls[0][1]["floor_pct"], wakecheck.DEFAULT_FLOOR_PCT)
        self.assertEqual(self.calls[0][1]["attempts"], wakecheck.DEFAULT_ATTEMPTS)
        self.assertIn(f"Say Hey Puck {wakecheck.DEFAULT_ATTEMPTS} times", said[0])
        self.assertIsNotNone(s.ctx.wake_check)
        self.assertEqual(s.ctx.wake_check.normal_pct, 20, "taken from the puck, not assumed")
        self.assertTrue(s._end_after_reply, "the recognizer only runs with no conversation open")

    async def test_old_firmware_says_so(self):
        s = self.puck(unknown=("self.wakeword.check",))
        self.assertEqual(await self.say(s, "Test your hearing"),
                         ["I can't check my hearing yet. That comes with my next update."])
        self.assertIsNone(s.ctx.wake_check)

    async def test_from_away_it_says_why_not(self):
        s = self.puck()
        s.via = "203.0.113.9"
        said = " ".join(await self.say(s, "Test your hearing"))
        self.assertIn("only check my hearing at home", said)
        self.assertEqual(self.calls, [], "nothing is asked of the puck")

    async def test_asking_while_it_runs(self):
        s = self.puck()
        await self.say(s, "Test your hearing")
        s.ctx.wake_check.saw(REAL)
        said = " ".join(await self.say(s, "How did the hearing test go"))
        self.assertIn("Still going: 1 of", said)

    async def test_the_verdict_puts_the_threshold_back(self):
        s = self.puck()
        await self.say(s, "Test your hearing")
        for score in (0.10, 0.11, 0.13, 0.14, 0.16, 0.2, 0.25, 0.3, 0.35, 0.4):
            s.ctx.wake_check.saw(f"CustomWakeWord: Custom wake word detected: "
                                 f"command_id=2, string= hd PcK, prob={score}")
        s.ctx.wake_check.stopped = True
        said = " ".join(await self.say(s, "How did the hearing test go"))
        self.assertIn("I heard 10.", said)
        self.assertIn("At your threshold of 20 percent", said)
        self.assertIn("self.wakeword.check", [n for n, _ in self.calls])
        self.assertEqual(self.calls[-1],
                         ("self.wakeword.check", {"floor_pct": 0, "seconds": 0, "attempts": 0}))
        self.assertIsNone(s.ctx.wake_check, "it is over")

    async def test_use_ten_percent_only_right_after_a_verdict(self):
        s = self.puck()
        self.assertIsNone(s.command_for("use 10 percent"), "not a command out of the blue")
        await self.say(s, "Test your hearing")
        for score in (0.10, 0.11, 0.13, 0.14, 0.16, 0.2, 0.25, 0.3, 0.35, 0.4):
            s.ctx.wake_check.saw(f"CustomWakeWord: Custom wake word detected: "
                                 f"command_id=2, string= hd PcK, prob={score}")
        s.ctx.wake_check.stopped = True
        await self.say(s, "How did the hearing test go")
        said = await self.say(s, "use 9 percent")
        self.assertIn("Threshold set to 9 percent", said[0])
        self.assertEqual(said[1], "Restarting to pick it up.")
        self.assertIn(("self.wakeword.tune", {"threshold_pct": 9, "duration_ms": 0}), self.calls)
        self.assertEqual(s.ctx.wake_threshold_pct, 9)
        self.assertIn("self.reboot", [n for n, _ in self.calls])

    async def test_nothing_to_report(self):
        s = self.puck()
        self.assertEqual(await self.say(s, "How did the hearing test go"),
                         ["I haven't checked my hearing. Say test your hearing and I will."])


class WhatAnAuditFound(unittest.TestCase):
    """One test per finding from the adversarial review of 2026-12-14. Each of these was real."""

    def check(self, scores, **kw):
        c = Check(device="puck", **kw)
        for s in scores:
            c.saw(f"CustomWakeWord: Custom wake word detected: command_id=2, "
                  f"string= hd PcK, prob={s}")
        return c

    def test_a_hostile_score_is_dropped_not_stored(self):
        """A 400-digit number parses as inf rather than raising, and inf broke the arithmetic
        further down. Anything on the LAN can send to that port."""
        c = Check(device="puck")
        for prob in ("9" * 400 + ".0", "5", "-1", "nan", "inf", "1.5", ""):
            with self.subTest(prob=prob):
                self.assertIsNone(c.saw(f"CustomWakeWord: Custom wake word detected: "
                                        f"command_id=2, string= x, prob={prob}"))
        self.assertEqual(c.counted, 0)
        self.assertIsNotNone(c.saw(REAL))

    def test_the_count_is_capped(self):
        """One datagram can carry a thousand lines."""
        c = Check(device="puck")
        for _ in range(wakecheck.MAX_HEARD + 50):
            c.saw(REAL)
        self.assertEqual(c.counted, wakecheck.MAX_HEARD)

    def test_a_report_of_nothing_can_still_be_written(self):
        """summary() returned a bare {"heard": 0}, so written() raised KeyError on the exact path
        the user is told to use: "wake me when you're done" after a check that heard nothing."""
        c = Check(device="puck")
        self.assertIn("Hearing check", c.written())
        self.assertIn("Nothing was heard", c.written())
        self.assertEqual(c.summary()["caught_now"], 0)

    def test_it_never_offers_a_threshold_that_catches_fewer(self):
        cases = [([0.51, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.88, 0.9, 0.91, 0.92], 15),
                 ([0.09, 0.10, 0.11, 0.40, 0.50], 20),
                 ([0.12, 0.30, 0.33, 0.36, 0.38, 0.40, 0.42, 0.43, 0.44, 0.45], 15),
                 ([0.10, 0.11, 0.13, 0.14, 0.16, 0.2, 0.25, 0.3, 0.35, 0.4], 15),
                 ([0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.3, 0.33, 0.35, 0.4], 15)]
        for scores, normal in cases:
            with self.subTest(scores=scores):
                c = self.check(scores, normal_pct=normal)
                offer = c.offer_pct()
                if offer is not None:
                    self.assertLess(offer, normal, "never a higher threshold than the one in use")
                    self.assertGreater(c.caught_at(offer), c.caught_at(normal))
                    self.assertIn(f"use {offer} percent", " ".join(c.spoken()))

    def test_the_report_never_prints_a_number_the_verdict_refused(self):
        c = self.check([0.51, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.88, 0.9], normal_pct=15)
        self.assertIsNone(c.offer_pct())
        head = c.written().split("| threshold")[0]
        self.assertEqual(head.count("- at "), 1, "only the threshold in use")

    def test_it_does_not_claim_no_number_works_when_one_does(self):
        """The margin alone used to push 8-10% out of reach, so Puck said "no smaller number" with
        its own table showing 8% catching everything."""
        c = self.check([0.09, 0.10, 0.11, 0.40, 0.50], normal_pct=20)
        said = " ".join(c.spoken())
        self.assertNotIn("trained on your voice", said)
        self.assertIn("use 8 percent", said)

    def test_a_score_on_the_boundary_counts(self):
        """0.29 * 100 is 28.999999999999996, so a real attempt was counted out at 29%."""
        for score, pct in ((0.29, 29), (0.57, 57), (0.58, 58), (0.07, 7)):
            with self.subTest(score=score):
                self.assertEqual(self.check([score] * 3).caught_at(pct), 3)

    def test_a_restart_during_a_check_is_said_not_hidden(self):
        """The floor went with the restart, so anything scored after it was judged at the normal
        threshold: reporting it as a measurement would be a claim it did not make."""
        c = self.check([0.2, 0.3], want=12)
        c.interrupted = True
        self.assertTrue(c.finished)
        self.assertIn("cut short", " ".join(c.spoken()))

    def test_no_attempts_wanted_is_not_a_crash(self):
        self.assertFalse(Check(device="puck", want=0).finished)

    def test_a_threshold_the_puck_would_discard_is_refused(self):
        """Below 5 the puck ignores it at boot and falls back to the build default, so accepting
        it would overwrite a good value and claim a change that never happened."""
        self.assertEqual(commands.parse_hearing_apply("use 3 percent").level, 3)
        self.assertEqual(commands.parse_hearing_apply("use 95 percent").level, 95)
