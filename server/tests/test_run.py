"""run.py, which runs all the others: what fails is said to, whatever way it fails, and nothing is left out."""

import fcntl
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

RUN = Path(__file__).resolve().parent / "run.py"

TESTS = {
    "test_good": """
        class Good(unittest.TestCase):
            def test_one(self): pass
            def test_two(self):
                for n in range(3):
                    with self.subTest(n): pass
            @unittest.skip("the meaning model isn't installed here")
            def test_three(self): pass

        @unittest.skip("not on this machine")
        class NotHere(unittest.TestCase):
            def test_one(self): pass
            def test_two(self): pass
        """,
    "test_bad": """
        class Bad(unittest.TestCase):
            def test_fails(self):
                \"\"\"What it is about.\"\"\"
                print("said on the way")
                self.assertEqual(1, 2)
            def test_breaks(self): raise KeyError("x")
            def test_in_part(self):
                for n in range(3):
                    with self.subTest(n=n): self.assertNotEqual(n, 1)
            def test_passes(self): pass
        """,
    "test_dies": """
        class Dies(unittest.TestCase):
            def test_a(self): pass
            def test_b(self): os._exit(3)
            def test_c(self): pass
        class AsAWhole(unittest.TestCase):
            @classmethod
            def setUpClass(cls): pass
            def test_a(self): os.kill(os.getpid(), 9)
            def test_b(self): pass
        """,
    "test_hangs": """
        class Hangs(unittest.TestCase):
            def test_for_ever(self):
                while True: quick.real_sleep(0.05)
        """,
    "test_loads_not": "import no_such_thing\n",
    "test_busy": """
        class Busy(unittest.TestCase):
            def test_the_second_time(self):
                there = Path(os.environ["NOTED"]) / "once"
                if not there.exists():
                    there.touch()
                    self.fail("too late")
        """,
    "test_leaves": """
        class Leaves(unittest.TestCase):
            def test_a_folder(self): tempfile.mkdtemp(prefix="left-")
            def test_a_note(self): (Path(os.environ["PUCK_DATA_DIR"]) / "mine.txt").write_text("x")
            def test_in_the_real_one(self): (Path(os.environ["REAL"]) / "entry.md").write_text("x")
            def test_on_its_own(self):
                self.assertNotEqual(os.environ["PUCK_DATA_DIR"], os.environ["REAL"])
                self.assertNotIn("PUCK_TOKEN", os.environ)
                self.assertTrue(os.environ["HOME"].startswith(os.path.dirname(os.environ["PUCK_DATA_DIR"])))
        """,
}
ABOVE = "import os, quick, tempfile, unittest\nfrom pathlib import Path\n"


class WhatIsSaidOfARun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(folder.name)
        for name in ("tests", "real", "noted", "notebook"):
            (root / name).mkdir()
        for name, text in TESTS.items():
            (root / "tests" / f"{name}.py").write_text(ABOVE + textwrap.dedent(text))
        env = {"PATH": "/usr/bin:/bin", "HOME": folder.name, "PUCK_DATA_DIR": str(root / "real"), "REAL": str(root / "real"),
               "NOTED": str(root / "noted"), "PUCK_TOKEN": "x", "PUCK_NOTEBOOK_DIR": str(root / "notebook")}
        r = subprocess.run([sys.executable, str(RUN), "--in", str(root / "tests"), "-j", "4", "--limit", "1"], env=env,
                           capture_output=True, text=True, timeout=100)
        cls.code, cls.said = r.returncode, r.stdout + r.stderr
        cls.failed = set(re.findall(r"^(?:FAIL|ERROR): \S+ \(([\w.]+)\)", cls.said, re.M))

    def test_what_fails_is_said_and_why(self):
        self.assertEqual(self.code, 1, self.said)
        self.assertEqual(self.failed, {
            "test_bad.Bad.test_fails", "test_bad.Bad.test_breaks", "test_bad.Bad.test_in_part", "test_dies.Dies.test_b",
            "test_dies.AsAWhole.test_a", "test_hangs.Hangs.test_for_ever", "unittest.loader._FailedTest.test_loads_not",
            "run.wrote_nothing_real"}, self.said)
        for words in ("What it is about.", "AssertionError: 1 != 2", "said on the way", "KeyError: 'x'", "(n=1)",
                      "its process ended by itself (3)", "its process was ended by signal 9", "No module named 'no_such_thing'",
                      "stopped: nothing more came of it in 1 s", "in test_for_ever"):
            self.assertIn(words, self.said)

    def test_one_that_dies_takes_no_other_with_it(self):
        self.assertIn("\nRan 21 tests in ", self.said)   # (all there are, whether they passed, failed or were skipped)
        self.assertIn("not run, as they come after test_dies.AsAWhole.test_a: test_dies.AsAWhole.test_b", self.said)

    def test_one_that_passes_alone_is_told_and_doesnt_count(self):
        self.assertIn("failed beside others, and passed alone: test_busy.Busy.test_the_second_time", self.said)
        self.assertIn("  AssertionError: too late", self.said)
        self.assertRegex(self.said, r"\nFAILED \(failures=2, errors=6, skipped=3, passed only alone=1\)\n")

    def test_what_a_test_leaves_behind_is_found(self):
        self.assertRegex(self.said, r"test_leaves left in the temporary folder: left-\w+\n")
        self.assertIn("test_leaves wrote into the data, notebook or home folder it was given: data/mine.txt\n", self.said)
        self.assertRegex(self.said, r"A test wrote into the real data folder or notebook, .*:\n.*/real/entry\.md\n")

    def test_and_why_some_were_skipped(self):
        self.assertIn("skipped 1: the meaning model isn't installed here\n", self.said)
        self.assertIn("skipped 2: not on this machine\n", self.said)


class StoppedFromOutside(unittest.TestCase):
    def test_leaves_nothing_running(self):
        """At night it is killed when its time is up (fixes/_night.py), and can't tell the others itself any more."""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "test_on.py").write_text(ABOVE + textwrap.dedent("""
                class On(unittest.TestCase):
                    def test_and_on(self):
                        (Path(__file__).parent / "pid").write_text(f"{os.getpid()} ")
                        while True: quick.real_sleep(0.05)
                """))
            env = {"PATH": "/usr/bin:/bin", "HOME": folder, "PUCK_DATA_DIR": folder, "PUCK_NOTEBOOK_DIR": folder, "TMPDIR": folder}
            run = subprocess.Popen([sys.executable, str(RUN), "--in", folder], env=env, stdout=subprocess.DEVNULL)
            self.addCleanup(run.wait)
            self.addCleanup(run.kill)
            pid, until = Path(folder) / "pid", time.monotonic() + 60
            while not (pid.exists() and pid.read_text().endswith(" ")):
                self.assertLess(time.monotonic(), until)
                time.sleep(0.02)
            # (one that is still at work is left alone)
            again = [sys.executable, str(RUN), "--in", folder, "no_such_test"]
            its = [p.name for p in Path(folder).glob("puck-tests-*")]
            subprocess.run(again, env=env, stdout=subprocess.DEVNULL)
            self.assertEqual([p.name for p in Path(folder).glob("puck-tests-*")], its)
            run.kill()
            run.wait()
            while os.path.exists(f"/proc/{int(pid.read_text())}"):
                self.assertLess(time.monotonic(), until)
                time.sleep(0.02)
            # Nobody was left to clear its folder away: the next run does, and leaves one that is still at work alone, also
            # where that has a number nobody here knows (in a container), and one that it knows nothing of.
            left = [p.name for p in Path(folder).glob("puck-tests-*")]
            self.assertEqual([x.split("-")[2] for x in left], [str(run.pid)])
            others = [Path(folder) / f"puck-tests-{4 << 20}-{x}" for x in "xy"]
            for other in others:
                other.mkdir()
            with open(others[0] / ".run", "w") as at_work:
                fcntl.flock(at_work, fcntl.LOCK_EX)
                subprocess.run(again, env=env, stdout=subprocess.DEVNULL)
            self.assertEqual(sorted(p.name for p in Path(folder).glob("puck-tests-*")), [p.name for p in others])


class HowManyAtOnce(unittest.TestCase):
    def test_as_many_as_there_is_memory_for(self):
        sys.path.insert(0, str(RUN.parent))
        self.addCleanup(sys.path.remove, str(RUN.parent))
        import run
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)

            def fits(free_mb, lid="max", processors=16):
                (d / "meminfo").write_text(f"MemTotal: 16000000 kB\nMemAvailable: {free_mb << 10} kB\n")
                (d / "memory.max").write_text(f"{lid}\n")
                return run._room_for(processors, d / "meminfo", d)
            each, others = run.EACH_MB, run.OTHERS_MB
            self.assertEqual(fits(60_000), 16)
            self.assertEqual(fits(others + 5 * each + 10), 5)
            self.assertEqual(fits(500), 2, "it goes on, if slowly")
            self.assertEqual(fits(60_000, lid=(6 * each + 1) << 20), 6, "no more than it may take")
            self.assertEqual(fits(others + 3 * each, lid=8_000 << 20), 3)
            self.assertEqual(run._room_for(16, d / "no such file", d), 16)
            self.assertEqual(run._room_for(4, d / "meminfo", d / "nor this"), 3)
            self.assertEqual(fits(60_000, processors=1), 1)
