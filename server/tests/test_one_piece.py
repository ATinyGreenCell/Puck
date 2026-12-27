"""tools/in-one-piece: something big gets its memory or doesn't start, and when it ends, however that is, nothing of it is left
(2026-12-26: other work on the same computer kept running out of memory).

With real processes and this computer's own systemd; how much memory is free, a file says that each test writes. Two of the jobs
here want more than their lid on purpose: that is the "Memory cgroup out of memory" of a puck-piece-N.scope with a limit of
204800kB in the kernel's log, and one is ended the way systemd-oomd does it. (Somebody took them for a computer that was running out
of memory, 2026-12-26.)"""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402

TOOL = Path(__file__).resolve().parents[2] / "tools" / "in-one-piece"
SYSTEMD = subprocess.run(["sh", "-c", "systemctl --user show-environment && command -v systemd-run"], capture_output=True).returncode == 0


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except (OSError, IndexError):
        return False


@unittest.skipUnless(TOOL.is_file(), "tools/ isn't here (Puck's box has the server alone)")
@unittest.skipUnless(SYSTEMD, "no systemd of the user's own here")
class InOnePiece(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Path(folder.name)
        self.addCleanup(self.tidy)
        self.free(9000)
        self.env = {**{k: v for k, v in os.environ.items() if k not in ("IN_ONE_PIECE", "ONE_PIECE_HAND")},
                    "MEMINFO": str(self.d / "meminfo"), "XDG_CACHE_HOME": str(self.d / "cache"),
                    "ONE_PIECE_LOCK": str(self.d / "lock"), "PATIENCE_S": "20"}

    def free(self, mb: int, of: int = 15197) -> None:
        new = self.d / "meminfo.new"
        new.write_text(f"MemTotal:       {of * 1024} kB\nMemFree:          100000 kB\nMemAvailable:   {mb * 1024} kB\nBuffers: 1 kB\n")
        new.rename(self.d / "meminfo")

    def start(self, script: str, *how: str, **env: str) -> subprocess.Popen:
        # (Ctrl-C is switched off for whatever a shell has started with "&", and for all that comes of it: these tests, maybe)
        p = subprocess.Popen([str(TOOL), "-m", "200", *how, "bash", "-c", script], cwd=self.d, env={**self.env, **env}, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, start_new_session=True,
                             preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.addCleanup(self.end, p)
        return p

    @staticmethod
    def end(p: subprocess.Popen) -> None:
        if p.poll() is None:
            p.kill()
        p.communicate()

    def tidy(self) -> None:
        """One that was killed outright leaves an empty slice to the next one with its lock: here there is none."""
        if (self.d / "lock.job").exists():
            self.run_it("true")

    @staticmethod
    def shown(unit: str, *what: str) -> dict[str, str]:
        """What systemd says of it."""
        said = subprocess.run(["systemctl", "--user", "show", *(x for w in what for x in ("-p", w)), unit], capture_output=True, text=True)
        return dict(line.split("=", 1) for line in said.stdout.splitlines())

    def run_it(self, script: str, *how: str, **env: str) -> tuple[int, str, str]:
        p = self.start(script, *how, **env)
        out, err = p.communicate(timeout=40)
        return p.returncode, out, err

    def said(self, name: str, within: float = 10) -> str:
        """What a job has written into a file here, once it has."""
        ends = quick.real_clock() + within
        while quick.real_clock() < ends:
            if (f := self.d / name).exists() and (text := f.read_text()).endswith("\n"):
                return text.strip()
            quick.real_sleep(0.02)
        self.fail(f"no {name}")

    def gone(self, *pids: int, within: float = 8) -> float:
        began = quick.real_clock()
        while left := [p for p in pids if alive(p)]:
            if quick.real_clock() - began > within:
                for p in left:
                    os.kill(p, signal.SIGKILL)
                self.fail(f"still running: {left}")
            quick.real_sleep(0.02)
        return quick.real_clock() - began

    def left(self) -> list[Path]:
        """What there still is of the jobs' temporary files, a moment later if need be."""
        ends = quick.real_clock() + 5
        while (left := [*(self.d / "cache/puck-one-piece").glob("*")]) and quick.real_clock() < ends:
            quick.real_sleep(0.02)
        return left

    def programs(self, **what: str) -> str:
        """A PATH where these stand in front of the computer's own."""
        folder = self.d / "programs"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        for name, script in what.items():
            (folder / name.replace("_", "-")).write_text("#!/bin/bash\n" + script)
            (folder / name.replace("_", "-")).chmod(0o755)
        return f"{folder}:{os.environ['PATH']}"

    # A helper that goes its own way, as Gradle's does: a session of its own, and nobody's child.
    HELPER = "(setsid sh -c 'echo $$ > helper.new; mv helper.new helper; exec sleep 300' >/dev/null 2>&1 &); "
    OVER = "python3 -c 'x = bytearray(300 << 20); print(len(x))'; echo went on > on"   # (its lid is 200 MB)

    def test_what_it_says_and_how_it_ended_come_through(self):
        self.assertEqual(self.run_it("echo out; echo err >&2; exit 7"), (7, "out\n", "err\n"))
        self.assertEqual(self.run_it("true"), (0, "", ""))
        # (systemd-run from 254 on reads these as its own, unless it is told not to)
        self.assertEqual(self.run_it("echo '$$ ${HOME} $HOME %n'"), (0, "$$ ${HOME} $HOME %n\n", ""))

    def test_a_helper_left_in_the_background_goes_with_it(self):
        self.assertEqual(self.run_it(self.HELPER + "until [ -s helper ]; do sleep 0.05; done; exit 3")[0], 3)
        self.assertFalse(alive(int(self.said("helper"))), "gone before the command has returned")

    def test_whoever_started_it_is_gone_the_hard_way(self):
        p = self.start(self.HELPER + "echo $$ > main.new; mv main.new main; sleep 300")
        pids = int(self.said("helper")), int(self.said("main"))
        self.assertTrue(all(map(alive, pids)))
        os.kill(p.pid, signal.SIGKILL)
        self.assertLess(self.gone(*pids), 6)

    def test_stopped_by_whoever_started_it(self):
        for how in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(how=how.name):
                (self.d / "helper").unlink(missing_ok=True)
                p = self.start(self.HELPER + "sleep 300")
                helper = int(self.said("helper"))
                os.killpg(p.pid, how)
                self.gone(helper)
                self.assertEqual(self.left(), [])

    def test_whoever_started_it_is_gone_and_it_was_told_nothing(self):
        """An agent's shell has a session of its own: the terminal under it was closed, and Gradle went on. (And that shell too:
        whoever is gone had started the one that started it.)"""
        job = f"{self.HELPER} echo $$ > main.new; mv main.new main; sleep 300"
        for how, ends in (("setsid", True), ("setsid nohup", False)):
            with self.subTest(how):
                for f in ("helper", "main", "shell"):
                    (self.d / f).unlink(missing_ok=True)
                over = subprocess.Popen(["bash", "-c", f'{how} bash -c \'echo $$ > shell.new; mv shell.new shell; "{TOOL}" -m 200 bash -c "$1"; exit\' _ "$1" & wait',
                                         "_", job], cwd=self.d, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
                self.addCleanup(self.end, over)
                pids = int(self.said("helper")), int(self.said("main"))
                self.assertTrue(alive(int(self.said("shell"))))
                over.kill()
                if ends:
                    self.gone(*pids)
                else:
                    quick.real_sleep(2.5)
                    self.assertTrue(all(map(alive, pids)), "asked to go on without them")
                    os.kill(pids[1], signal.SIGTERM)   # (the end of it)
                    self.gone(*pids)
                self.assertEqual(self.left(), [])

    def test_it_has_a_lid_no_swap_and_goes_first(self):
        code, out, _ = self.run_it("g=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup); cat $g/memory.max $g/memory.swap.max "
                                   "$g/memory.oom.group /proc/self/oom_score_adj; echo $TMPDIR; touch $TMPDIR/x; env | grep -c 'watches\\|^room\\|^least'")
        *numbers, tmp, left = out.split()
        self.assertEqual(numbers, [str(200 * 1024 * 1024), "0", "1", "900"])
        self.assertTrue(Path(tmp).is_relative_to(self.d / "cache/puck-one-piece"), tmp)
        self.assertEqual(self.left(), [], "its temporary files went with it")
        self.assertEqual(left, "0", "nothing of this script's own in what the command sees")

    def test_it_still_goes_as_a_whole_after_a_daemon_reload(self):
        """systemd sets that back to 0 then: over its lid, only a part of the job would have ended."""
        self.assertEqual(self.run_it("g=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.oom.group; echo 0 > $g; cat $g; "
                                     "for i in {1..80}; do [ $(cat $g) = 0 ] || break; sleep 0.05; done; cat $g"), (0, "0\n1\n", ""))

    def test_more_than_its_lid_and_all_of_it_ends(self):
        # (what is left of the job in systemd's eyes stays for once, to be looked at)
        path = self.programs(systemctl=f'[ "$2" != reset-failed ] || {{ echo "$3" > {self.d}/away; exit; }}; exec {shutil.which("systemctl")} "$@"')
        code, _, err = self.run_it(self.HELPER + "until [ -s helper ]; do sleep 0.05; done; " + self.OVER, PATH=path)
        self.assertEqual(code, 75, err)
        self.assertIn("it wanted more than its 0.2 GB", err)
        self.assertFalse((self.d / "on").exists(), "the rest of it didn't go on without the part that was stopped")
        self.gone(int(self.said("helper")), within=2)
        # What systemd calls "oom-kill", GNOME shows as "Device memory is nearly full", three times over and until somebody clicks it
        # away: 125 jobs like this one on a single day (2026-12-26).
        job = self.said("away")
        self.addCleanup(subprocess.run, ["systemctl", "--user", "reset-failed", job], capture_output=True)
        self.assertRegex(job, r"^puck-piece-\d+\.scope$")
        self.assertEqual(self.shown(job, "Result", "ActiveState"), {"Result": "success", "ActiveState": "inactive"})

    def test_what_it_leaves_behind_goes_whatever_it_is(self):
        (self.d / "theirs").write_text("x")
        (self.d / "theirs").chmod(0o444)
        self.assertEqual(self.run_it("mkdir -p $TMPDIR/a/b; touch $TMPDIR/a/b/c; ln theirs $TMPDIR/a/b/link; chmod 500 $TMPDIR/a/b; chmod 0 $TMPDIR/a"), (0, "", ""))
        self.assertEqual(self.left(), [])
        self.assertEqual((self.d / "theirs").stat().st_mode & 0o777, 0o444, "the same file, as it was")

    def test_two_that_have_nothing_to_do_with_each_other(self):
        """(another lock: this file's own tests, inside of nobody's job but beside one)"""
        first = self.start("echo here > $TMPDIR/x; echo $TMPDIR > where.new; mv where.new where; until [ -e let-go ]; do sleep 0.05; done; cat $TMPDIR/x")
        theirs = self.said("where")
        code, out, _ = self.run_it("echo $TMPDIR", ONE_PIECE_LOCK=str(self.d / "another"))
        self.assertEqual(code, 0)
        self.assertNotEqual(out.strip(), theirs)
        (self.d / "let-go").touch()
        self.assertEqual((first.communicate(timeout=20)[0], first.returncode), ("here\n", 0))

    def test_an_older_systemd(self):
        """OOMPolicy= for a scope came with 253, and --expand-environment with 254: nothing ran at all (Ubuntu 22.04 has 249)."""
        real = shutil.which("systemctl"), shutil.which("systemd-run")
        says = 'if [ "$1" = --version ]; then echo "systemd %s (a stand-in)"; exit; fi; exec ' + real[0] + ' "$@"'
        # (Nor did one before 253 take any note of a scope that the kernel had ended for its memory.)
        path = self.programs(systemctl=says % "249", systemd_run='for a in "$@"; do case $a in OOMPolicy*|--expand*) '
                             f'echo "Unknown assignment: $a" >&2; exit 1 ;; --) break ;; esac; done; exec {real[1]} -p OOMPolicy=continue "$@"')
        self.assertEqual(self.run_it("cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.oom.group", PATH=path), (0, "1\n", ""))
        code, _, err = self.run_it(self.OVER, PATH=path)
        self.assertEqual((code, (self.d / "on").exists()), (75, False), err)
        self.assertIn("it wanted more than its 0.2 GB", err)
        # From before 2019, or none at all: then as if this script weren't there.
        for none in (says % "237", "exit 1"):
            code, out, err = self.run_it("echo ${IN_ONE_PIECE:-alone}; exit 5", PATH=self.programs(systemctl=none))
            self.assertEqual((code, out, err), (5, "alone\n", ""))

    def test_killed_by_somebody(self):
        """...and not for its memory: that stays what it is."""
        code, _, err = self.run_it("kill -9 $$")
        self.assertEqual((code, "in-one-piece" in err.replace("/in-one-piece", "")), (137, False), err)

    def test_the_computer_itself_had_no_memory_left(self):
        """The kernel ends this first then, and not because of its lid."""
        (self.d / "slice").mkdir()
        (self.d / "slice/memory.events").write_text("low 0\nhigh 0\nmax 7\noom 0\noom_kill 3\noom_group_kill 1\n")
        path = self.programs(systemctl=f'case "$*" in *"-p ControlGroup"*) echo /../../..{self.d}/slice; exit ;; esac; exec {shutil.which("systemctl")} "$@"')
        code, _, err = self.run_it("kill -9 $$", PATH=path)
        self.assertEqual(code, 75, err)
        self.assertIn("stopped: this computer had no memory left", err)

    def test_ended_by_systemd_oomd(self):
        """It ends what has everybody wait for memory for 20 s, as a job does that is stuck at its lid (2026-12-22). Here somebody does
        just what it does: a note on the group, then the end of all of it. What systemd makes of that is real."""
        if not subprocess.run(["journalctl", "--user", "-q", "-n", "1"], capture_output=True).stdout:
            self.skipTest("the journal can't be read here")
        code, _, err = self.run_it("""g=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
            python3 -c 'import os, sys; os.setxattr(sys.argv[1], "user.oomd_ooms", b"1"); os.setxattr(sys.argv[1], "user.oomd_kill", b"3")' $g || exit 9
            echo 1 > $g/cgroup.kill; sleep 9""")
        if code == 9:
            self.skipTest("no notes on a group here")
        self.assertEqual(code, 75, err)
        self.assertIn("stopped by systemd-oomd", err)

    def test_started_by_something_that_says_little_of_itself(self):
        """cron: no word of where one's own systemd is."""
        env = {k: v for k, v in self.env.items() if k in ("HOME", "PATH", "MEMINFO", "XDG_CACHE_HOME", "ONE_PIECE_LOCK", "PATIENCE_S")}
        r = subprocess.run([str(TOOL), "-m", "200", "bash", "-c", "echo ${IN_ONE_PIECE:+in one piece}"], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "in one piece\n", ""))

    def test_nowhere_to_write(self):
        for env, says in ({"ONE_PIECE_LOCK": "/nowhere/at/all"}, "can't be written"), ({"XDG_CACHE_HOME": "/dev/null/x"}, "no place for its temporary files"):
            code, _, err = self.run_it("echo ran > ran", **env)
            self.assertEqual((code, (self.d / "ran").exists()), (1, False))
            self.assertIn(says, err)

    def test_more_than_this_computer_has(self):
        began = quick.real_clock()
        code, _, err = self.run_it("echo ran > ran", "-m", "14G", PATIENCE_S="600")
        self.assertEqual((code, (self.d / "ran").exists()), (75, False))
        self.assertIn("it needs 14.0 GB and leaves 2.0 GB to the others: this computer has 15.1 GB in all", err)
        self.assertLess(quick.real_clock() - began, 5, "nobody waits for that")

    def test_a_smaller_computer(self):
        """...can't leave 2 GB to everybody else: nothing would ever have started on one of 4."""
        self.free(1500, of=3900)
        lid = "cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max"
        self.assertEqual(self.run_it(lid, "-m", "500-3000"), (0, f"{(1500 - 557) << 20}\n", ""))

    def test_it_waits_until_there_is_room_and_says_so_once(self):
        self.free(2100)
        p = self.start("cat meminfo | grep Avail; echo ran > ran")
        quick.real_sleep(2.5)
        self.assertFalse((self.d / "ran").exists())
        self.free(2300)
        out, err = p.communicate(timeout=20)
        self.assertEqual((p.returncode, err.count("waits for memory")), (0, 1), err)
        self.assertIn("2.1 GB are free, it needs 0.2 GB and leaves 2.0 GB to the others", err)
        self.assertIn(str(2300 * 1024), out)

    def test_as_much_as_there_is_room_for(self):
        lid = "cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max"
        for free, gets in ((9000, 700), (2450, 450), (2300, 300)):
            with self.subTest(free=free):
                self.free(free)
                self.assertEqual(self.run_it(lid, "-m", "300-700"), (0, f"{gets << 20}\n", ""))
        self.free(2290)
        self.assertEqual(self.run_it(lid, "-m", "300-700", PATIENCE_S="1")[0], 75)

    def test_no_room_and_it_never_starts(self):
        self.free(1000)
        code, _, err = self.run_it("echo ran > ran", PATIENCE_S="1")
        self.assertEqual(code, 75)
        self.assertIn("not started", err)
        self.assertFalse((self.d / "ran").exists())

    def test_the_others_run_short_and_it_is_given_up_whole(self):
        p = self.start(self.HELPER + "echo $$ > main.new; mv main.new main; sleep 300; echo went on > on")
        pids = int(self.said("helper")), int(self.said("main"))
        self.free(500)
        quick.real_sleep(1.5)
        self.free(5000)   # (a moment only: that isn't it)
        quick.real_sleep(2.5)
        self.assertTrue(all(map(alive, pids)))
        self.free(700)
        _, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 75, err)
        self.assertIn("only 0.7 GB were left for the others", err)
        self.assertFalse(any(map(alive, pids)))
        self.assertFalse((self.d / "on").exists())

    def test_one_at_a_time(self):
        first = self.start("echo $$ > main.new; mv main.new main; until [ -e let-go ]; do sleep 0.05; done; echo first >> order")
        self.said("main")
        second = self.start("echo second >> order")
        quick.real_sleep(1)
        self.assertFalse((self.d / "order").exists())
        (self.d / "let-go").touch()
        self.assertEqual(first.wait(20), 0)
        _, err = second.communicate(timeout=20)
        self.assertEqual((second.returncode, (self.d / "order").read_text()), (0, "first\nsecond\n"))
        self.assertRegex(err, r"waits for another: bash -c .*, since \d\d:\d\d")

    def test_the_one_that_waits_starts_when_the_other_is_cut_off(self):
        first = self.start("echo $$ > main.new; mv main.new main; sleep 300")
        main = int(self.said("main"))
        second = self.start("ls -A $TMPDIR; echo ran")
        quick.real_sleep(0.5)
        first.kill()
        out, _ = second.communicate(timeout=20)
        self.assertEqual((second.returncode, out), (0, "ran\n"))
        self.assertFalse(alive(main), "what was there is gone before the next one begins")
        for p in first, second:
            for unit in (f"puck-piece-{p.pid}.scope", f"app-puckpiece{p.pid}.slice"):
                self.assertEqual(self.shown(unit, "ActiveState"), {"ActiveState": "inactive"}, unit)

    def test_what_was_cut_off_and_takes_its_time_to_go(self):
        first = self.start("trap '' TERM; echo $$ > main.new; mv main.new main; while :; do sleep 0.1; done")
        main = int(self.said("main"))
        second = self.start(f"[ -e /proc/{main} ] && echo beside it; echo ran")
        quick.real_sleep(0.5)
        first.kill()
        out, _ = second.communicate(timeout=20)
        self.assertEqual((second.returncode, out), (0, "ran\n"))

    def test_what_a_job_starts_somewhere_else(self):
        """...in a piece of its own, as a terminal does or a service: it isn't stopped, and nobody waits for it."""
        unit = f"puck-test-elsewhere-{os.getpid()}"
        self.addCleanup(subprocess.run, ["systemctl", "--user", "stop", f"{unit}.scope"], capture_output=True)
        (self.d / "it").write_text("echo $$ > other.new; mv other.new other; exec sleep 60\n")
        self.assertEqual(self.run_it(f"systemd-run --user --scope --quiet --collect --unit={unit} sh it >/dev/null 2>&1 & "
                                     "until [ -s other ]; do sleep 0.05; done")[0], 0)
        other = int(self.said("other"))
        code, out, err = self.run_it("echo ran", PATIENCE_S="1")
        self.assertEqual((code, out, err), (0, "ran\n", ""))
        self.assertTrue(alive(other))

    @unittest.skipUnless(shutil.which("setpriv"), "no setpriv here")
    def test_one_that_was_waiting_is_cut_off(self):
        """...and nothing of it waits on."""
        self.start("echo $$ > main.new; mv main.new main; sleep 300")
        self.said("main")
        second = self.start("echo ran > ran")

        def waiting() -> list[int]:
            its = []
            for p in Path("/proc").glob("[0-9]*"):
                try:
                    name, rest = (p / "stat").read_text().split("(", 1)[1].rsplit(")", 1)
                except (OSError, IndexError):
                    continue
                if name == "flock" and int(rest.split()[1]) == second.pid:
                    its.append(int(p.name))
            return its
        ends = quick.real_clock() + 10
        while not (its := waiting()) and quick.real_clock() < ends:
            quick.real_sleep(0.02)
        self.assertEqual(len(its), 1)
        second.kill()
        self.gone(*its, within=2)

    def test_one_inside_another_is_a_part_of_it(self):
        code, out, err = self.run_it(f"cut -d: -f3 /proc/self/cgroup; {TOOL} -m 100000 -t 5 cut -d: -f3 /proc/self/cgroup; {TOOL} sh -c 'exit 4'")
        self.assertEqual((code, err), (4, ""))
        a, b = out.split()
        self.assertEqual(a, b)

    def test_longer_than_its_time(self):
        # (a minute is the least that can be asked for: this one is asked of systemd, not waited for)
        p = self.start("echo $IN_ONE_PIECE > unit.new; mv unit.new unit; sleep 300", "-t", "7")
        unit = self.said("unit")
        its = self.shown(f"{unit}.scope", "RuntimeMaxUSec", "BindsTo", "Description")
        self.assertEqual(its["RuntimeMaxUSec"], "7min")
        self.assertRegex(its["BindsTo"], re.escape(unit) + r"-hand\.scope")
        # Whoever finds it in a list or in the log sees what it is, and where it comes from.
        self.assertEqual(its["Description"], "bash -c echo $IN_ONE_PIECE > unit.new; mv unit.new unit; sleep 300 (at most 200 MB: tools/in-one-piece)")
        self.end(p)

    def test_asked_for_nothing_or_nonsense(self):
        self.assertEqual(self.run_it("cat /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)/memory.max", "-m", "4G"), (0, f"{4000 << 20}\n", ""))
        for a in ([], ["-m", "4GB", "true"], ["-m", "2.5G", "true"], ["-m", "0", "true"], ["-m", "300-", "true"], ["-t", "soon", "true"], ["-x", "true"]):
            with self.subTest(a=a):
                r = subprocess.run([str(TOOL), *a], env=self.env, capture_output=True, text=True, timeout=20)
                self.assertEqual(r.returncode, 2)

    def test_the_file_changes_while_it_runs(self):
        """bash reads on in a script while it runs: an edit meanwhile, and it goes on in the middle of a line."""
        tool = self.d / "tool"
        tool.write_bytes(TOOL.read_bytes())
        tool.chmod(0o755)
        p = subprocess.Popen([str(tool), "-m", "200", "bash", "-c", "echo $$ > main.new; mv main.new main; until [ -e let-go ]; do sleep 0.05; done; exit 6"],
                             cwd=self.d, env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        self.addCleanup(self.end, p)
        self.said("main")
        with open(tool, "r+b") as f:   # (in place, as an editor does)
            f.write(b"#!/bin/bash\n" + b"exit 9 # x\n" * 900)
        (self.d / "let-go").touch()
        out, err = p.communicate(timeout=20)
        self.assertEqual((p.returncode, out, err), (6, "", ""))

    def test_the_apps_build_goes_through_it(self):
        text = (TOOL.parent / "watch-build").read_text()
        self.assertIn('in-one-piece" -m', text)
        self.assertIn("--no-daemon", text)
        self.assertIn("org.gradle.daemon.idletimeout=600000\n", (TOOL.parents[1] / "watch/gradle.properties").read_text())


if __name__ == "__main__":
    unittest.main()
