"""`build` (build.py): the command runs as it would without it, in a terminal and out of one, and Puck's file says how it
went (builds.py), whatever became of the terminal, the connection or Puck.

The commands here are real ones, each in a made-up folder, with a pretend terminal where one is needed. So the clock is the
real one too (quick.real_clock: the tests' own skips ahead while nothing happens in this process).

Many of these came out of a review that ran everything with and without `build` in front and looked for a difference
(2026-12-31): some forty, from a Ctrl-C after which the next command ran to a server that ended with the script that started it.
"""

import contextlib
import fcntl
import json
import os
import pty
import resource
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402

from puck_server import build, builds, environment, scribe  # noqa: E402
from puck_server.builds import CUT, DONE, FAILED, RUNS, STOPPED  # noqa: E402

SRC = Path(builds.__file__).resolve().parents[1]
BUILD = (sys.executable, "-P", "-m", "puck_server.build")
WAITS_S = 20.0


def hears_ctrl_c() -> None:
    """(Whoever runs the tests may have that switched off for all that they start: a shell does for what it runs behind.)"""
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class Terminal:
    """A pretend one, with `build` in it, or a shell."""

    def __init__(self, case, *args, size=(33, 101), shell=False, env=None):
        self.said = b""
        self.pid, self.line = pty.fork()
        if self.pid == 0:
            try:
                os.chdir(case.folder)
                hears_ctrl_c()
                command = args if shell else (*BUILD, *args)
                os.execvpe(command[0], command, {**case.env, **(env or {})})
            finally:
                os._exit(99)
        fcntl.ioctl(self.line, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
        case.addCleanup(self.over)

    def read(self, until: bytes = b"\0nothing", s: float = WAITS_S) -> str:
        end = quick.real_clock() + s
        while until not in self.said and quick.real_clock() < end:
            if select.select([self.line], [], [], 0.05)[0]:
                try:
                    data = os.read(self.line, 65536)
                except OSError:
                    break
                if not data:
                    break
                self.said += data
        return self.said.decode()

    def type(self, text: bytes, then: bytes = b"") -> str:
        """(What is written to it meanwhile is read, as by any terminal: else each waits for the other.) then: ...and waits for that."""
        if then:
            self.said = b""
        os.set_blocking(self.line, False)
        end = quick.real_clock() + WAITS_S
        while text and quick.real_clock() < end:
            reads, writes, _ = select.select([self.line], [self.line], [], 0.05)
            if reads:
                self.said += os.read(self.line, 65536)
            if writes:
                with contextlib.suppress(BlockingIOError):
                    text = text[os.write(self.line, text[:1024]):]
        os.set_blocking(self.line, True)
        return self.read(until=then) if then else ""

    def hang_up(self) -> None:
        os.close(self.line)
        self.line = -1

    def ended(self, s: float = WAITS_S) -> int | None:
        end = quick.real_clock() + s
        while quick.real_clock() < end:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                self.pid = 0
                return os.waitstatus_to_exitcode(status)
            quick.real_sleep(0.01)
        return None

    def over(self) -> None:
        if self.line >= 0:
            os.close(self.line)
        if self.pid:
            with contextlib.suppress(OSError):
                os.kill(self.pid, signal.SIGKILL)
                os.waitpid(self.pid, 0)


class Case(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(self.away_with, made)
        self.top = Path(made.name).resolve()
        self.projects = self.top / "projects"
        self.folder = self.projects / "scale-driver"
        self.folder.mkdir(parents=True)
        self.bin = self.top / "bin"
        self.bin.mkdir()
        self.script(self.bin / "build", f'#!/bin/sh\nexec {" ".join(BUILD)} "$@"\n')
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("PUCK_")}, "PUCK_DATA_DIR": str(self.top / "data"),
                    "PUCK_PROJECTS": str(self.projects), "PYTHONPATH": str(SRC), "TERM": "xterm", "SHELL": "/bin/sh", "HOME": str(self.top),
                    "PATH": f"{self.bin}:/usr/bin:/bin", "PS1": "$ "}
        for what in (mock.patch.object(builds, "FOLDER", self.top / "data" / "builds"),
                     mock.patch.dict(os.environ, {"PUCK_PROJECTS": str(self.projects)})):
            what.start()
            self.addCleanup(what.stop)

    @staticmethod
    def away_with(made: tempfile.TemporaryDirectory) -> None:
        """(Of one that was killed here, the Scribe may still write down the last.)"""
        for _ in range(100):
            with contextlib.suppress(OSError):
                made.cleanup()
                return
            quick.real_sleep(0.02)
        made.cleanup()

    @staticmethod
    def script(path: Path, text: str) -> str:
        path.write_text(text)
        path.chmod(0o755)
        return str(path)

    def build(self, *args, **kw):
        """Out of a terminal, as a coding tool runs it."""
        return subprocess.run([*BUILD, *args], cwd=kw.pop("cwd", self.folder), env=kw.pop("env", self.env), text=kw.pop("text", True),
                              timeout=WAITS_S, start_new_session=True, preexec_fn=hears_ctrl_c, **({"capture_output": True} | kw if "stdout" not in kw else kw))

    def start(self, *args, **kw):
        p = subprocess.Popen([*BUILD, *args], cwd=self.folder, env=self.env, start_new_session=True, preexec_fn=hears_ctrl_c,
                             **{"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **kw})
        self.addCleanup(lambda: (p.kill(), p.wait()) if p.poll() is None else None)
        return p

    def last(self) -> builds.Build:
        return builds.read()[0]

    def until(self, what, s: float = WAITS_S):
        end = quick.real_clock() + s
        while quick.real_clock() < end:
            if (got := what()):
                return got
            quick.real_sleep(0.02)
        self.fail("it never came to that")

    @staticmethod
    def a_moment() -> None:
        """...as between two keys of anybody's: as fast as this types, one comes before the shell has put the command back in front."""
        quick.real_sleep(0.05)

    def pid_in(self, file: str) -> int:
        return int(self.until(lambda: (self.folder / file).exists() and (self.folder / file).read_text().strip()))

    @staticmethod
    def alive(pid: int) -> bool:
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False

    def at_the_prompt(self) -> Terminal:
        t = Terminal(self, "bash", "--norc", "--noprofile", "-i", shell=True)
        t.read(until=b"$ ")
        return t


class AsEver(Case):
    """What is run can't tell the difference."""

    def test_through_pipes(self):
        r = self.build("sh", "-c", "echo out; echo err >&2; exit 7")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (7, "out\n", "err\n"))
        b = self.last()
        self.assertEqual((b.how, b.code, b.project, b.folder, b.at), (FAILED, 7, "scale-driver", str(self.folder), str(self.folder)))
        self.assertEqual(sorted(b.lines), ["err", "out"])
        self.assertEqual(b.tell, "no", "nobody is told unasked of what a coding tool runs")
        self.assertEqual((self.build("true").returncode, self.last().how), (0, DONE))

    def test_both_in_one_stay_in_their_order(self):
        """(`2>&1`: from two pipes the errors came at any place among the rest.)"""
        r = self.build("sh", "-c", "for i in 1 2 3 4 5 6 7 8 9; do echo $i; echo e$i >&2; done", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.stdout.split(), [w for i in range(1, 10) for w in (f"{i}", f"e{i}")])

    def test_through_a_socket(self):
        """(Which node gives what it starts for each of its outputs, and which can't be opened once more.)"""
        ours, its = socket.socketpair()
        with ours, its:
            p = self.start("seq 100000", stdout=its)
            its.close()
            got = b""
            while (more := ours.recv(65536)):
                got += more
            self.assertEqual((p.wait(WAITS_S), got.count(b"\n"), got[-7:]), (0, 100000, b"100000\n"))

    def test_what_isnt_there(self):
        r = self.build("nosuchprogram")
        self.assertEqual((r.returncode, r.stderr), (127, "build: couldn't run nosuchprogram: No such file or directory\n"))
        self.assertEqual(self.last().how, FAILED)
        (self.folder / "notexec").write_text("echo no\n")
        self.assertEqual(self.build("./notexec").returncode, 126)

    def test_what_a_shell_runs_all_the_same(self):
        """A script that doesn't say what it is for; a name that is no file's; a folder that is gone."""
        self.script(self.folder / "bare.sh", "echo $0 $1; exit 4\n")
        r = self.build("./bare.sh", "x")
        self.assertEqual((r.returncode, r.stdout), (4, "./bare.sh x\n"))
        long = "echo " + "x" * 300 + " && true"
        self.assertEqual(self.build(long).stdout, "x" * 300 + "\n")
        r = subprocess.run(["bash", "-c", "mkdir gone && cd gone && rmdir ../gone && build echo still here"], cwd=self.folder, env=self.env,
                           capture_output=True, text=True, timeout=WAITS_S)
        self.assertEqual(r.stdout, "still here\n", r.stderr)

    def test_what_the_shell_would_take_apart(self):
        (self.folder / "in.txt").write_text("fed\n")
        self.assertEqual(self.build("cat in.txt && echo $((6*7))").stdout, "fed\n42\n")
        self.assertEqual(self.last().command, "cat in.txt && echo $((6*7))")
        self.assertEqual(self.build("WHAT=set for it", "sh", "-c", "echo $WHAT").stdout, "set for it\n")
        self.assertEqual(self.build("cat", input="piped in").stdout, "piped in")

    def test_its_environment(self):
        """The one that `build` was started with, in every byte, and a mark. (Not what Python adds where no language is set, nor
        what Puck sets for itself, nor without what a shell can't have.)"""
        env = {**self.env, "BASH_FUNC_there%%": "() {  echo from there\n}", "ODD": b"\xff\xfe".decode("utf-8", "surrogateescape"), "PYTHONWARNINGS": "error"}
        env.pop("LANG", None), env.pop("LC_ALL", None), env.pop("LC_CTYPE", None), env.pop("ORT_DISABLE_TELEMETRY", None)
        without = subprocess.run(["env", "-0"], env=env, capture_output=True).stdout
        with_it = self.build("env", "-0", env=env, text=False).stdout
        extra = set(with_it.split(b"\0")) ^ set(without.split(b"\0"))
        self.assertEqual({e.partition(b"=")[0] for e in extra}, {build.INSIDE.encode()})
        self.assertEqual(self.build("bash", "-c", "there", env=env).stdout, "from there\n")

    def test_its_signals(self):
        """As they were given to `build`: Python has two of them off, and `build` itself listens to some."""
        ask = "import signal; print(*(signal.getsignal(s) == signal.SIG_IGN for s in (1, 2, 3, 10, 15, 20, 21, 22, 28)))"
        see = f"grep SigIgn /proc/self/status; {sys.executable} -c '{ask}'"
        said = self.build(see).stdout
        self.assertEqual(said, subprocess.run(["sh", "-c", see], capture_output=True, text=True, start_new_session=True, preexec_fn=hears_ctrl_c).stdout)
        self.assertEqual(self.build(f"{' '.join(BUILD)} grep SigIgn /proc/self/status").stdout, said.splitlines()[0] + "\n", "one in another")
        t = Terminal(self, see)
        self.assertIn(said.replace("\n", "\r\n"), t.read(until=b"Puck knows."))

    def test_it_gives_way_to_puck(self):
        r = self.build("sh", "-c", "nice; cat /proc/self/oom_score_adj")
        nice, first = map(int, r.stdout.split())
        self.assertEqual((nice, first), (min(19, os.nice(0) + build.NICE), build.GOES_FIRST))   # (19 is the most: the night's tests begin at 15)

    def test_in_a_terminal(self):
        t = Terminal(self, 'test -t 0 && test -t 1 && echo a tty; stty size; printf "\\033[31mred\\033[0m\\n"; '
                           'for i in 1 2 3; do printf "\\r%s of 3" $i; done; echo; exit 3')
        said = t.read(until=b"Puck knows.")
        self.assertIn("a tty\r\n33 101\r\n\x1b[31mred\x1b[0m\r\n\r1 of 3\r2 of 3\r3 of 3\r\n", said)
        self.assertIn("build: failed (exit code 3) after", said)
        self.assertEqual(t.ended(), 3)
        self.assertEqual(self.last().lines, ("a tty", "33 101", "red", "3 of 3"))
        self.assertEqual(self.last().tell, "", "it was short, and they were there")

    def test_its_terminal_is_set_as_theirs(self):
        """Which key takes a letter back, whether a letter may be two bytes, whether Ctrl-S stops it."""
        t = Terminal(self, "/bin/sh", "-c", "stty erase ^H -ixon iutf8; stty -a > theirs; build stty -a > /dev/null; build 'stty -a; stty -a > its'; echo over",
                     shell=True)
        t.read(until=b"over\r\n")
        self.assertEqual((self.folder / "its").read_text(), (self.folder / "theirs").read_text())

    def test_what_is_typed_is_for_it(self):
        t = Terminal(self, "echo ready; read x; echo got $x")
        t.read(until=b"ready")
        self.assertIn("got hallo", t.type(b"hallo\n", then=b"Puck knows."))
        self.assertEqual(t.ended(), 0)

    def test_what_was_typed_too_early(self):
        t = Terminal(self, "/bin/sh", "-c", "echo go; sleep 0.2; build 'read x; echo got $x'", shell=True)
        t.read(until=b"go\r\n")
        self.assertIn("got hallo", t.type(b"hallo\n", then=b"Puck knows."))

    def test_what_goes_elsewhere_still_does(self):
        t = Terminal(self, "/bin/sh", "-c", 'echo fed | build "cat; echo wrong >&2" 2> err.txt; echo over', shell=True)
        said = t.read(until=b"over")
        self.assertTrue(said.startswith("fed\r\n"), said)
        self.assertNotIn("wrong", said)
        self.assertEqual((self.folder / "err.txt").read_text(), "wrong\n")

    def test_errors_on_the_screen_and_the_rest_elsewhere(self):
        """`build make > log` has its errors in colour, as without."""
        t = Terminal(self, "/bin/sh", "-c", "build 'test -t 1 || echo no screen; test -t 2 && stty size <&2 >&2; echo x >&2' > log; echo over", shell=True)
        said = t.read(until=b"over")
        self.assertIn("33 101\r\nx\r\n", said)
        self.assertEqual((self.folder / "log").read_text(), "no screen\n")
        self.assertEqual(self.last().lines, ("no screen", "33 101", "x"))

    def test_a_password_is_asked_for_at_the_terminal(self):
        """...though its input comes from elsewhere, as sudo and ssh do it. It stood there for good, and what was typed was to be read
        on the screen."""
        asks = f"import getpass, sys; p = getpass.getpass('Password: '); print('got', len(p), 'and', sys.stdin.read())"
        t = Terminal(self, "/bin/sh", "-c", f'printf fed | build {sys.executable} -c "{asks}"', shell=True)
        t.read(until=b"Password: ")
        self.assertFalse(termios.tcgetattr(t.line)[3] & termios.ECHO, "whoever is quick had it on the screen")
        said = t.type(b"hunter2\n", then=b"Puck knows.")
        self.assertIn("got 7 and fed", said)
        self.assertNotIn("hunter2", said)

    def test_a_question_at_the_terminal(self):
        """...of what comes through a pipe (`curl ... | build sh`): what was typed never got there."""
        t = Terminal(self, "/bin/sh", "-c", "echo 'echo ready; read x < /dev/tty; echo got $x' | build sh", shell=True)
        t.read(until=b"ready\r\n")
        self.assertIn("got yes", t.type(b"yes\n", then=b"Puck knows."))

    def test_who_looks_for_the_keyboard_where_it_writes(self):
        """`less` does, when it is fed by another, and git and journalctl feed it: nobody types there. It takes /dev/tty when it can't
        have that; and the next best thing to its keys is to learn at once that there are none."""
        look = ("import os; from pathlib import Path\nprint(os.isatty(2), os.isatty(1), flush=True)\nPath(os.ttyname(1)).write_text('by its name\\n')\n"
                "try: os.open(os.ttyname(2), os.O_RDONLY)\nexcept PermissionError: print('not to be read', flush=True)\n"
                "try: os.read(2, 1)\nexcept OSError: print('nor this one', flush=True)\n")
        (self.folder / "look.py").write_text(look)
        said = Terminal(self, sys.executable, "look.py").read(until=b"Puck knows.")
        self.assertTrue(said.startswith("True True\r\nby its name\r\n" + ("not to be read\r\n" if os.getuid() else "") + "nor this one\r\n"), said)

    def test_typed_before_it_was_there(self):
        """A Ctrl-D, that is: it was lost, and `build cat` waited for good."""
        for _ in range(3):
            t = Terminal(self, "cat")
            t.type(b"hello\n\x04")
            self.assertIn("hello\r\nhello\r\n", t.read(until=b"Puck knows."))
            self.assertEqual(t.ended(), 0)

    def test_a_menu(self):
        """What fills the screen sets the terminal where it writes: each key at once, and none is shown. That is so on the real one as
        well then, and no longer when it has ended."""
        menu = ("import curses\ndef it(s):\n    s.addstr(0, 0, '%d by %d, ready' % s.getmaxyx())\n    s.refresh()\n    k = s.getkey()\n"
                "    s.addstr(1, 0, 'key ' + k)\n    s.refresh()\n    return s.getkey()\nprint('chosen', curses.wrapper(it))\n")
        (self.folder / "menu.py").write_text(menu)
        t = self.at_the_prompt()
        t.type(f"stty -a > before; build {sys.executable} menu.py; stty -a > after\n".encode(), then=b"33 by 101, ready")
        is_now = termios.tcgetattr(t.line)
        self.assertFalse(is_now[3] & (termios.ECHO | termios.ICANON) or is_now[1] & termios.ONLCR)
        t.type(b"q", then=b"key q")
        self.assertIn("chosen y\r\n", t.type(b"y", then=b"Puck knows."))
        t.type(b"echo th''en\n", then=b"then\r\n")
        self.assertEqual((self.folder / "after").read_text(), (self.folder / "before").read_text())

    def test_the_window_gets_another_size(self):
        # (os.write, for print can't be begun again in the middle of one: the signal came then, beside many other tests, 2026-12-31)
        t = Terminal(self, f"exec {sys.executable} -c \"import os, signal; size = lambda *_: os.write(1, '{{}} {{}} {{}} {{}}\\n'.format(*os.get_terminal_size(1), *os.get_terminal_size(0)).encode()); "
                           "signal.signal(signal.SIGWINCH, size); size(); [signal.pause() for _ in range(9)]\"")
        t.read(until=b"101 33 101 33")
        fcntl.ioctl(t.line, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 132, 0, 0))
        self.assertIn("132 50 132 50", t.read(until=b"132 50 132 50"))

    def test_two_side_by_side(self):
        """...in one terminal: each other's settings were put back, a key held one of them up, and their lines came in stairs."""
        (self.folder / "two.py").write_text("import subprocess\nps = [subprocess.Popen(['build', 'sh', '-c', f'for i in $(seq 2000); do echo {n} $i of the lines; done']) for n in 'abcd']\n"
                                            "print([p.wait() for p in ps])\n")
        t = Terminal(self, "/bin/sh", "-c", f"stty -a > before; {sys.executable} two.py; stty -a > after; echo over", shell=True)
        said = t.type(b"x", then=b"over\r\n")
        self.assertIn("[0, 0, 0, 0]", said)
        self.assertEqual(said.replace("\r\n", "").count("\n"), 0, "no stairs")
        want = {f"{n} {i} of the lines" for n in "abcd" for i in range(1, 2001)}
        self.assertTrue(all(line in said for line in want), "and every line")
        self.assertLess(len(want - set(said.split("\r\n"))), 5, "in one piece (but for the one with the x before it)")
        self.assertEqual((self.folder / "after").read_text(), (self.folder / "before").read_text())

    def test_others_who_write_there(self):
        """A server of theirs behind it: its lines came in stairs, for the terminal was set as `build` had it."""
        t = Terminal(self, "/bin/sh", "-c", "(for i in 1 2 3 4 5 6; do echo server $i; sleep 0.05; done) & build 'sleep 0.2'; wait; echo over", shell=True)
        self.assertEqual(t.read(until=b"over\r\n").replace("\r\n", "").count("\n"), 0)

    def test_keys_for_whoever_runs_it(self):
        """A watcher that starts the command, and listens for its `q` itself: `build` had eaten it."""
        (self.folder / "watcher.py").write_text("import subprocess, sys\np = subprocess.Popen(['build', 'sleep', '60'])\nprint('ready', flush=True)\n"
                                                "print('heard', sys.stdin.readline())\np.terminate()\np.wait()\n")
        t = Terminal(self, sys.executable, "watcher.py", shell=True)
        t.read(until=b"ready\r\n")
        self.until(lambda: builds.read())
        self.assertIn("heard q", t.type(b"q\n", then=b"heard q"))
        self.assertEqual(t.ended(), 0)

    def test_a_question_and_then_each_key_by_itself(self):
        """Python's own prompt does so since 3.13: what it printed just before stood in stairs, for the terminal had been set by then."""
        (self.folder / "asks.py").write_text("import termios, time, tty\nfor n in range(40):\n    print('first'); print('second')\n    was = termios.tcgetattr(0)\n    tty.setraw(0, termios.TCSANOW)\n"
                                             "    time.sleep(0.003)\n    print('mine', end='\\r\\n', flush=True)\n    time.sleep(0.003)\n    termios.tcsetattr(0, termios.TCSANOW, was)\n")
        said = Terminal(self, sys.executable, "asks.py").read(until=b"Puck knows.")
        self.assertGreater(said.count("first\r\nsecond\r\n"), 30)   # (0 or 1 before. It may still be set between a look and the next write)
        self.assertEqual(said.count("mine\r"), 40)

    def test_dots(self):
        """...and other progress without a line's end is seen as it comes, however quick it comes."""
        t = Terminal(self, sys.executable, "-c", "import sys, time\nfor n in range(300):\n    sys.stdout.write('.'); sys.stdout.flush(); time.sleep(0.002)")
        t.read(until=b".")
        quick.real_sleep(0.15)
        t.read(until=b"." * 40, s=0.1)
        self.assertGreaterEqual(t.said.count(b"."), 20)
        t.read(until=b"Puck knows.")
        self.assertEqual(t.said.count(b"." * 300 + b"\r\nbuild: done"), 1)

    def test_who_feeds_it_learns_that_it_reads_no_more(self):
        r = subprocess.run(["bash", "-c", "yes | build 'head -1; exec < /dev/null; touch here; sleep 60 & echo $! > child; wait' & "
                            "until [ -e here ]; do sleep 0.01; done; sleep 0.1; pgrep -x yes -P $$; kill $(cat child)"],
                           cwd=self.folder, env=self.env, capture_output=True, text=True, timeout=WAITS_S, start_new_session=True)
        self.assertEqual(r.stdout, "y\n", "`yes` had gone on, and waited for good")

    def test_with_its_input_shut(self):
        """...or an output. (Nor does `build` keep a processor busy while it waits for one of those.)"""
        see = "sh -c 'echo said; ls /proc/self/fd >&2; sleep 0.4'"
        for shut in ("<&-", ">&-", "2>&-", "<&- >&-", "<&- >&- 2>&-"):
            with self.subTest(shut):
                was = resource.getrusage(resource.RUSAGE_CHILDREN)
                got = [subprocess.run(["bash", "-c", f"{b}{see} {shut}; echo $?"], cwd=self.folder, env=self.env, capture_output=True, text=True, timeout=WAITS_S)
                       for b in ("", "build ")]
                self.assertEqual((got[1].stdout, got[1].stderr), (got[0].stdout, got[0].stderr))
                now = resource.getrusage(resource.RUSAGE_CHILDREN)
                self.assertLess(now.ru_utime + now.ru_stime - was.ru_utime - was.ru_stime, 0.35)

    def test_one_in_another_is_part_of_it(self):
        self.build("build echo inner; build WHAT=ever sh -c 'echo $WHAT'; echo outer")
        self.assertEqual([(b.lines, b.how) for b in builds.read()], [(("inner", "ever", "outer"), DONE)])
        self.build("echo on its own", env={**self.env, build.INSIDE: self.last().id})   # (a tmux, say, that a build once started)
        self.assertEqual(self.last().lines, ("on its own",))

    def test_when_puck_cant_be_told(self):
        """A full disk, a folder that isn't Puck's: the command runs all the same."""
        (self.top / "data").mkdir()
        (self.top / "data" / "builds").write_text("in the way")
        t = Terminal(self, "echo", "hello")
        said = t.read(until=b"told: ")
        self.assertIn("hello\r\n", said)
        self.assertIn("Puck couldn't be told: ", said)
        self.assertEqual(t.ended(), 0)

    def test_when_there_is_no_room_for_it(self):
        """One more process may be started, and not two: then it is run without, once, and the book has nothing of it."""
        (self.top / "soon.py").write_text("import errno, os\nfrom puck_server import build\nfork, n = os.fork, [0]\ndef it():\n    n[0] += 1\n    if n[0] == 2: raise OSError(errno.EAGAIN, 'No room')\n"
                                          "    return fork()\nos.fork = it\nbuild.typed()\n")
        r = subprocess.run([sys.executable, "-P", "-m", "soon", "echo x >> ran; exit 3"], cwd=self.folder, env={**self.env, "PYTHONPATH": f"{self.top}:{SRC}"},
                           capture_output=True, text=True, timeout=WAITS_S)
        self.assertEqual((r.returncode, r.stderr, (self.folder / "ran").read_text()), (3, "build: Puck can't follow it: No room\n", "x\n"))
        self.assertEqual(builds.read(), [])

    def test_when_the_scribe_is_ended(self):
        """(Somebody kills what they don't know.) The command goes on, its exit code is right, and Puck knows how it ended."""
        for command, code in (("echo $PPID > parent; until [ -e on ]; do sleep 0.01; done; exit 4", 4), ("trap '' PIPE; echo $PPID > parent; until [ -e on ]; do sleep 0.01; done; echo x 2> err; exit 5", 5)):
            with self.subTest(command):
                p = self.start(command)
                parent = self.pid_in("parent")
                helper = next(int(pid) for pid in os.listdir("/proc") if pid.isdigit() and (its := builds._stat(pid)) and int(its[1]) == parent and int(its[3]) == int(pid))
                os.kill(helper, signal.SIGKILL)
                (self.folder / "on").touch()
                self.assertEqual((p.wait(WAITS_S), self.last().how, self.last().code), (code, FAILED, code))
                (self.folder / "on").unlink(), (self.folder / "parent").unlink()

    def test_when_it_can_t_be_followed(self):
        """No terminal to be had for it: it runs in theirs, and there is nothing in the book that would run for ever."""
        with mock.patch.object(scribe.pty, "openpty", side_effect=OSError(28, "No space left on device")), mock.patch.object(build.os, "isatty", return_value=True), \
                mock.patch.object(build, "_exec", return_value=5) as became, mock.patch("sys.stderr"):
            self.assertEqual(build.run(["make", "it"], {"A": "b"}), 5)
        self.assertEqual(became.call_args.args[0], ["make", "it"])
        self.assertEqual(builds.read(), [])


class HowItEnds(Case):
    def test_ctrl_c(self):
        t = Terminal(self, "sleep 60 & echo $! > child; echo ready; wait")
        t.read(until=b"ready")
        self.assertIn("^C\r\nbuild: stopped after", t.type(b"\x03", then=b"Puck knows."))
        self.assertEqual((t.ended(), self.last().how), (-signal.SIGINT, STOPPED))
        t = Terminal(self, "trap 'echo; echo saved; exit 1' INT; echo ready; while :; do sleep 0.02; done")
        t.read(until=b"ready")
        self.assertRegex(t.type(b"\x03", then=b"Puck knows."), r"\^C\r\nsaved\r\n(\r\n)?build: stopped after")   # (on a busy computer it may hear of the ^C last)

    def test_ctrl_c_ends_what_comes_after_it_too(self):
        """`build make test; ./flash`: the tests had ended, and the board was flashed."""
        self.script(self.folder / "all.sh", "#!/bin/sh\nbuild 'sleep 60 & echo ready; wait'\necho FLASHED\n")
        t = self.at_the_prompt()
        for line in ("build 'sleep 60 & echo ready; wait'; echo FLASH''ED", "for i in 1 2; do build 'sleep 60 & echo ready; wait'; echo FLASH''ED; done", "./all.sh"):
            with self.subTest(line):
                t.type(line.encode() + b"\n", then=b"ready\r\n")
                t.type(b"\x03", then=b"Puck knows.")
                said = t.type(b"echo th''en\n", then=b"then\r\n")
                self.assertNotIn("FLASHED", said)

    def test_ctrl_z_after_its_end(self):
        """What it has left running had stopped, and nobody had it go on. And with a reader who takes their time the prompt didn't come back."""
        t = self.at_the_prompt()
        t.type(b"build sh -c '(sleep 0.1; echo x > late) & echo re''ady'\n", then=b"ready\r\n")
        t.type(b"\x1a", then=b"Stopped")
        quick.real_sleep(0.3)
        self.assertFalse((self.folder / "late").exists())
        t.type(b"fg\n", then=b"Puck knows.")
        self.until((self.folder / "late").exists)
        self.assertEqual((self.last().how, self.last().lines), (DONE, ("ready",)))
        for n in (20_000, 300_000):   # (the command has ended, and waits to be read)
            with self.subTest(n):
                t.type(f"build sh -c 'seq {n}; echo re''ady >&2' | {sys.executable} -c \"import sys, time; print('reads', flush=True); time.sleep(0.5); print(len(sys.stdin.read()))\"\n".encode(), then=b"reads\r\n")
                quick.real_sleep(0.1)
                t.type(b"\x1a", then=b"Stopped")
                t.type(b"fg\n", then=str(sum(len(str(i)) + 1 for i in range(1, n + 1))).encode() + b"\r\n")
                self.until(lambda: self.last().how == DONE)

    def test_ended_while_it_rests(self):
        """Ctrl-Z, `kill %1`: the command had ended, and `build` lay there stopped once more. And what had ended the command was taken for
        somebody's wish not to wait any more: the book had nothing of what it wrote."""
        t = self.at_the_prompt()
        for front in ("", "echo x | ", "", "echo x | ", ""):
            t.type(f"{front}build sh -c 'echo re''ady; exec sleep 60'\n".encode(), then=b"ready\r\n")
            t.type(b"\x1a", then=b"Stopped")
            t.type(b"kill %1\n", then=b"$ ")
            self.until(lambda: self.last().how == FAILED)
            self.assertEqual((self.last().code, self.last().lines), (-signal.SIGTERM, ("ready",)))
            quick.real_sleep(0.1)
            t.type(b"\n", then=b"Terminated")   # (bash says so before its next prompt)
            t.type(b"echo no''w\n", then=b"now\r\n")
            self.assertNotIn("[1]", t.type(b"jobs; echo th''en\n", then=b"then\r\n"))

    def test_one_with_a_group_of_its_own(self):
        """`build timeout 60 make`: what the terminal sends, a Ctrl-C or a Ctrl-Z, goes to others then."""
        t = self.at_the_prompt()
        t.type(f"build timeout 60 {sys.executable} -c \"import time; print('ready', flush=True); time.sleep(60)\"; echo co''de $?\n".encode(), then=b"ready\r\n")
        self.assertIn("Stopped", t.type(b"\x1a", then=b"Stopped"))
        self.assertEqual(self.last().how, RUNS)
        t.type(b"fg\n", then=b"60)\"\r\n")
        self.a_moment()
        t.type(b"\x03", then=b"Puck knows.")
        self.assertEqual(self.last().how, STOPPED)

    def test_one_that_takes_a_ctrl_c_for_something_else(self):
        """...and the next command runs, as after any other."""
        t = self.at_the_prompt()
        t.type(b"build \"trap 'echo no; exit 0' INT; sleep 60 & echo ready; wait\"; echo ne''xt\n", then=b"ready\r\n")
        self.assertIn("next", t.type(b"\x03", then=b"next\r\n"))

    def test_ended_by_a_signal(self):
        for sig in (signal.SIGTERM, signal.SIGKILL, signal.SIGSEGV, 35):
            with self.subTest(sig):
                self.assertEqual(self.build("sh", "-c", f"ulimit -c 0; kill -{int(sig)} $$").returncode, -sig)
                self.assertEqual((self.last().how, self.last().code), (FAILED, -sig))

    def test_a_ctrl_c_ends_whoever_runs_them_too(self):
        """A script in Python, `make -k`, `find -exec`: had all gone on with the next one."""
        self.script(self.folder / "all.py", f"#!{sys.executable}\nimport subprocess\nfor n in 'abc':\n    subprocess.run(['build', 'sh', '-c', "
                    "f'trap \"exit 2\" INT; echo {n} ready; while :; do sleep 0.02; done'])\n    print('after', n)\n")
        t = Terminal(self, "./all.py", shell=True)
        t.read(until=b"a ready\r\n")
        t.type(b"\x03")
        self.assertEqual(t.ended(), -signal.SIGINT)
        self.assertNotIn(b"after", t.said)
        self.assertEqual([(b.how, b.code) for b in builds.read()], [(STOPPED, 2)])

    def test_what_is_sent_to_it(self):
        """...is for the command: `kill -USR1 $!` has dd say how far it is, and a server reads its settings anew. (USR1 had ended it.)"""
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGUSR1, signal.SIGUSR2, signal.SIGWINCH, signal.SIGALRM, signal.SIGRTMIN + 3):
            with self.subTest(sig), subprocess.Popen(
                    [*BUILD, sys.executable, "-c", f"import signal, sys\nsignal.signal({int(sig)}, lambda *_: sys.exit(9))\nprint('ready', flush=True)\nsignal.pause()"],
                    cwd=self.folder, env=self.env, stdout=subprocess.PIPE, start_new_session=True, preexec_fn=hears_ctrl_c) as p:
                self.assertEqual(p.stdout.readline(), b"ready\n")
                p.send_signal(sig)
                self.assertEqual(p.wait(WAITS_S), 9)

    def test_asked_to_end_in_its_first_moment(self):
        """(It ran on: the command wasn't there yet, and nobody told it later.)"""
        for sig in (signal.SIGTERM, signal.SIGINT, None):
            for n in range(3):
                with self.subTest(sig=sig, n=n):
                    had = len(builds.read())
                    p = self.start("sleep", "60")
                    self.until(lambda: len(os.listdir(builds.FOLDER)) > had if builds.FOLDER.exists() else False)
                    p.send_signal(sig) if sig else self.build("--stop")
                    self.assertEqual(p.wait(WAITS_S), -(sig or signal.SIGTERM))

    def test_run_by_one_who_is_deaf_to_what_has_ended(self):
        """SIGCHLD ignored, as by some that start a lot: `build` never learned how it ended, and ran the command once more."""
        for deaf in (True, False):
            with self.subTest(deaf=deaf):
                r = subprocess.run([sys.executable, "-c", f"import os, signal, sys; {deaf} and signal.signal(signal.SIGCHLD, signal.SIG_IGN); os.execvp('build', ['build', *sys.argv[1:]])",
                                    "echo x >> ran; exit 3"], cwd=self.folder, env=self.env, capture_output=True, timeout=WAITS_S, start_new_session=True)
                self.assertEqual((r.returncode, (self.folder / "ran").read_text()), (3, "x\n"))
                (self.folder / "ran").unlink()

    def test_ctrl_z(self):
        """It rests, and `fg` or `bg` has it go on; as without. (Nothing happened at all.)"""
        t = self.at_the_prompt()
        t.type(b"build 'echo ready; read x; echo got $x; read y; echo and $y'\n", then=b"ready\r\n")
        self.assertIn("Stopped", t.type(b"\x1a", then=b"$ "))
        self.assertIn("still here", t.type(b"echo still he''re\n", then=b"still here\r\n"))
        self.assertEqual(self.last().how, RUNS)
        t.type(b"fg\n", then=b"and $y'\r\n")
        t.type(b"one\n", then=b"got one\r\n")
        self.a_moment()
        t.type(b"\x1a", then=b"$ ")
        self.a_moment()
        t.type(b"bg\n", then=b"$ ")
        self.a_moment()
        t.type(b"fg\n", then=b"and $y'\r\n")
        self.assertIn("and two", t.type(b"two\n", then=b"Puck knows."))
        self.assertEqual(self.last().how, DONE)

    def test_ctrl_z_whatever_it_reads(self):
        """With its input from a file or a pipe too: "Stopped" stood there, and it ran on."""
        (self.folder / "in").write_text("")
        t = self.at_the_prompt()
        (self.folder / "count.py").write_text("import time\nwhile True:\n    with open('count', 'a') as f: f.write('x')\n    time.sleep(0.01)\n")
        count = f"{sys.executable} count.py"
        for line in (f"build {count} < in", f"echo | build {count}", f"build {count} > /dev/null"):
            with self.subTest(line):
                (self.folder / "count").unlink(missing_ok=True)
                t.type(line.encode() + b"\n")
                self.until((self.folder / "count").exists)
                self.assertIn("Stopped", t.type(b"\x1a", then=b"Stopped"))
                quick.real_sleep(0.03)
                had = (self.folder / "count").stat().st_size
                quick.real_sleep(0.08)
                self.assertEqual((self.folder / "count").stat().st_size, had)
                t.type(b"fg\n")
                self.until(lambda: (self.folder / "count").stat().st_size > had)
                t.type(b"\x03", then=b"Puck knows.")
                t.type(b"echo th''en\n", then=b"then\r\n")

    def test_one_that_puts_itself_to_rest(self):
        """...with a signal that can't be heard: nano, `top` and bash's `suspend` do. The terminal had been stuck."""
        t = self.at_the_prompt()
        t.type(b"build 'echo ready; kill -STOP $$; echo and on'\n", then=b"ready\r\n")
        self.assertIn("Stopped", t.read(until=b"Stopped"))
        self.assertIn("still here", t.type(b"echo still he''re\n", then=b"still here\r\n"))
        self.assertIn("and on", t.type(b"fg\n", then=b"Puck knows."))

    def test_stopped_while_it_rests(self):
        t = self.at_the_prompt()
        t.type(b"build 'sleep 60 & echo ready; wait'\n", then=b"ready\r\n")
        t.type(b"\x1a", then=b"$ ")
        self.assertEqual(self.build("--stop").stdout, "stopped: scale-driver\n")

    def test_started_behind_and_fetched(self):
        """(It never heard what was typed.)"""
        t = self.at_the_prompt()
        t.type(b"build 'read x; echo got $x' &\n", then=b"$ ")
        t.type(b"fg\n", then=b"got $x'\r\n")
        self.assertIn("got it", t.type(b"it\n", then=b"Puck knows."))

    def test_a_connection_that_is_gone(self):
        """What runs ends with it, as without `build`, whatever it waits for; and Puck tells them of that, short as it was. (It went
        on, and what waited for a key stayed for good: `top` had a processor to itself.)"""
        for waits in ("echo ready; sleep 60", f"exec {sys.executable} -c \"import getpass; print('ready', flush=True); getpass.getpass()\"",
                      f"exec {sys.executable} -c \"import select, time; print('ready', flush=True); select.select([0], [], []); time.sleep(60)\"",
                      "trap 'echo saved > saved; exit 3' HUP; echo ready; while :; do sleep 0.05; done"):
            with self.subTest(waits):
                t = Terminal(self, waits)
                t.read(until=b"ready")
                t.hang_up()
                self.assertEqual(t.ended(), 3 if "trap" in waits else -signal.SIGHUP)
                b = self.last()
                self.assertEqual((b.how, b.gone, b.tell, b.wrong), (CUT, True, "long", ()))
        self.assertEqual((self.folder / "saved").read_text(), "saved\n")

    def test_one_that_is_to_go_on_without_it(self):
        """`build --stay`, and `nohup build`: to its end. What it asks then gets no answer. And what goes wrong in the night isn't the
        connection's doing."""
        for stays in ("build --stay", "nohup build"):
            with self.subTest(stays):
                (self.folder / "went").unlink(missing_ok=True)
                t = self.at_the_prompt()
                t.type(f"{stays} 'echo ready; touch is-there; until [ -e went ]; do sleep 0.01; done; read x; echo got nothing: $x; echo the end; exit 4'\n".encode())
                self.until((self.folder / "is-there").exists)
                (self.folder / "is-there").unlink()
                t.hang_up()
                quick.real_sleep(0.05)
                self.assertEqual(self.last().how, RUNS)
                (self.folder / "went").touch()
                self.until(lambda: self.last().how != RUNS)
                b = self.last()
                said = tuple(line for line in b.lines if "read error" not in line)   # (a word more from some shells: the box's sh is bash)
                self.assertEqual((b.how, b.code, b.gone, said, b.tell), (FAILED, 4, False, ("ready", "got nothing:", "the end"), "long"))

    def test_at_rest_when_the_connection_goes(self):
        t = self.at_the_prompt()
        t.type(b"build 'echo $$ > child; echo ready; exec sleep 60'\n", then=b"ready\r\n")   # (exec: a shell can't be put to rest while it starts one)
        self.assertIn("Stopped", t.type(b"\x1a", then=b"Stopped"))
        t.hang_up()
        self.until(lambda: not self.alive(self.pid_in("child")) and self.last().how != RUNS)
        self.assertEqual((self.last().how, self.last().gone), (CUT, True))

    def test_a_log_goes_on_without_the_connection(self):
        """`nohup build make > log &`, for the night: the log had ended with the connection."""
        t = self.at_the_prompt()
        t.type(b"nohup build 'echo ready; touch ready; sleep 0.4; echo the end' > log 2>&1 &\n", then=b"$ ")
        self.until((self.folder / "ready").exists)
        t.hang_up()
        self.until(lambda: self.last().how != RUNS)
        self.assertEqual(((self.folder / "log").read_text().split("\n")[-3:-1], self.last().how), (["ready", "the end"], DONE))

    def test_who_reads_it_has_had_enough(self):
        """`build yes | head -1`: it never ended. By hand, by a coding tool, and where the reader takes nothing and is there."""
        self.assertEqual(subprocess.run(["bash", "-c", "build yes | head -1; echo ${PIPESTATUS[*]}"], cwd=self.folder, env=self.env, capture_output=True,
                                        text=True, timeout=WAITS_S, start_new_session=True).stdout, "y\n141 0\n")
        t = Terminal(self, "bash", "-c", "build yes | head -1; echo ${PIPESTATUS[*]}", shell=True)
        self.assertIn("y\r\n", t.read(until=b"141 0"))
        p = self.start("yes", stdout=subprocess.PIPE)
        self.until(lambda: self.last().how == RUNS and self.last().pid == p.pid)
        self.assertEqual(self.build("--stop").stdout, "stopped: scale-driver\n")
        self.assertIsNone(p.poll(), "what was written is still there to be read")
        with p.stdout:
            self.assertEqual(p.stdout.read(10), b"y\n" * 5)
        self.assertEqual(p.wait(WAITS_S), -signal.SIGTERM)

    @unittest.skipUnless(Path("/dev/full").exists(), "no /dev/full here")
    def test_a_full_disk(self):
        """(It had gone through.)"""
        with open("/dev/full", "wb") as full:
            r = self.build("sh", "-c", "echo one; sleep 0.1; echo two; true", stdout=full, stderr=subprocess.PIPE)
        self.assertEqual((r.returncode, r.stderr), (1, "build: what it wrote couldn't be written: No space left on device\n"))

    def test_what_it_leaves_running(self):
        """`./start.sh`, which starts a server: that ended with it. And what the server says is still seen, as ever."""
        leaves = "(for i in 1 2 3; do sleep 0.2; echo server $i; done; touch served) & echo started"
        t = self.at_the_prompt()
        t.type(f"build '{leaves}'\n".encode(), then=b"Puck knows.")
        self.assertRegex(t.read(until=b"server 3\r\n"), r"(?s)server 1\r\n.*server 2\r\n.*server 3\r\n")
        self.until((self.folder / "served").exists)
        self.assertEqual((self.last().how, self.last().lines[0]), (DONE, "started"))
        self.assertNotIn("server 3", self.last().lines)
        (self.folder / "served").unlink()
        self.assertEqual(self.build(leaves).stdout, "started\nserver 1\nserver 2\nserver 3\n")
        self.assertTrue((self.folder / "served").exists())
        with open(self.folder / "log", "wb") as f:
            self.build(leaves, stdout=f)
        self.until(lambda: (self.folder / "log").read_text() == "started\nserver 1\nserver 2\nserver 3\n")

    def test_what_else_was_open(self):
        """A lock that the command lets go of for the server that it leaves (`flock 9`, and `9>&-` for that): it stayed locked for as long as
        the server ran. And a pipe that somebody reads to its end."""
        (self.folder / "lock").touch()
        read, written = os.pipe()
        with open(self.folder / "lock") as lock, open(read, "rb") as read:
            fcntl.flock(lock, fcntl.LOCK_EX)
            its = lock.fileno()
            t = self.start("bash", "-c", f"echo done >&{written}; sleep 60 {written}>&- {its}>&- & echo $! > child", pass_fds=(its, written), stdout=subprocess.PIPE)
            os.close(written)
            self.addCleanup(lambda: os.kill(self.pid_in("child"), signal.SIGKILL))
            self.assertEqual((t.wait(WAITS_S), read.read()), (0, b"done\n"))
            t.stdout.close()
        with open(self.folder / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_one_that_never_falls_silent(self):
        """(A server that says something every now and then: `build` waited for it to end.)"""
        began = quick.real_clock()
        t = Terminal(self, "(for i in $(seq 60); do sleep 0.05; echo tick; done) & echo $! > child; echo started")
        self.assertEqual((t.ended(), self.last().how), (0, DONE))
        self.assertLess(quick.real_clock() - began, 2.5)
        with contextlib.suppress(ProcessLookupError):   # (it goes with its terminal)
            os.kill(self.pid_in("child"), signal.SIGKILL)

    def test_the_last_lines_of_a_log_beside_it(self):
        """`exec > >(tee log)`: what tee hadn't passed on yet was gone. (It comes after `build`'s own line when tee is slow.)"""
        self.script(self.folder / "it.sh", "#!/bin/bash\nexec > >(sleep 0.05; tee log) 2>&1\nseq 200\n")
        t = Terminal(self, "./it.sh")
        self.assertIn("\r\n199\r\n200\r\n", t.read(until=b"\r\n200\r\n"))
        self.until(lambda: (self.folder / "log").read_text().endswith("\n200\n"))

    def test_a_connection_that_hangs(self):
        """(A laptop asleep, or a Ctrl-S to read what went by: the terminal takes nothing, and nobody hangs up.) The command goes on after
        a while, and what it writes is kept for later: however little room was left, which may be for half a line's end."""
        for text in (b"x", b"line\n", b"\n") * 2:
            with self.subTest(text), mock.patch.multiple(scribe, HANGS_S=0.02, KEEPS=200_000, A_WAIT_S=0.002):
                line, there = pty.openpty()
                out = scribe.Out(-1, there)

                def comes(until: bytes) -> bytes:
                    got, end = b"", quick.real_clock() + WAITS_S
                    while until not in got and quick.real_clock() < end:
                        out.give()
                        while select.select([line], [], [], 0)[0]:
                            got += os.read(line, 65536)
                    return got
                try:
                    began = quick.real_clock()
                    sent = text * (100_000 // len(text))
                    out.take(sent)
                    while not out.hangs:
                        out.give()
                    out.take(b"more\n" * 1000)
                    self.assertLess(quick.real_clock() - began, 2)
                    self.assertFalse(out.gone or out.lost)
                    self.assertTrue(os.get_blocking(there), "what the shell has is as it was")
                    self.assertEqual(comes(b"more\r\n" * 1000), (sent + b"more\n" * 1000).replace(b"\n", b"\r\n"))
                    self.assertFalse(out.hangs or out.left)
                    out.take(sent)
                    while not out.hangs:
                        out.give()
                    for _ in range(3):   # (more than is kept)
                        out.take(b"y" * 90_000)
                    self.assertTrue(out.lost)
                    self.assertLess(len(out.left), 300_000)
                    comes(b"something is missing here")
                    out.take(b"back again\n")
                    self.assertTrue(comes(b"back again\r\n").endswith(b"back again\r\n"))
                finally:
                    out.close()
                    os.close(there), os.close(line)

    def test_a_pause(self):
        """Ctrl-S to read what went by, longer than anything is waited for: nothing of it is lost, and `build`'s own line comes last."""
        env = {**self.env, "PYTHONPATH": f"{self.top}:{SRC}"}
        (self.top / "soon.py").write_text("from puck_server import build, scribe\nscribe.HANGS_S = 0.2\nbuild.typed()\n")
        t = Terminal(self, sys.executable, "-P", "-m", "soon", "echo ready; sleep 0.2; seq 30000; touch written", shell=True, env=env)
        t.read(until=b"ready\r\n")
        t.type(b"\x13")
        self.until((self.folder / "written").exists)
        quick.real_sleep(0.1)
        t.said = b""
        said = t.type(b"\x11", then=b"Puck knows.").split()
        self.assertEqual(said[:30000], [str(n) for n in range(1, 30001)])
        self.assertEqual(said[30000:30002], ["build:", "done"])

    def test_a_page_pasted_to_one_that_does_not_read(self):
        """(It stood still for good: what it said wasn't read any more while its input was waited for.)"""
        t = Terminal(self, "stty -echo; echo ready; sleep 0.3; seq 20000; echo reads now; cat > got; wc -c got")
        t.read(until=b"ready")
        t.type(b"0123456\n" * 12_500)   # (100,000 characters)
        t.read(until=b"reads now")
        t.type(b"\x04")
        self.assertIn("100000 got", t.read(until=b"Puck knows."))
        self.assertEqual(t.ended(), 0)

    def test_ctrl_c_goes_before_what_was_pasted(self):
        """(As in any terminal: up to the 4,096 characters that one holds for a command that reads none.)"""
        t = Terminal(self, "sleep 60 & echo ready; wait")   # (in this order: a shell that is just starting one swallows a Ctrl-C)
        t.read(until=b"ready")
        t.type(b"0123456\n" * 400)
        self.assertIn("build: stopped after", t.type(b"\x03", then=b"Puck knows."))
        self.assertEqual((t.ended(), self.last().how), (-signal.SIGINT, STOPPED))

    def test_typed_while_it_ran(self):
        """The next command: that is for the shell."""
        t = self.at_the_prompt()
        t.type(b"build 'echo ready; sleep 0.3'\n", then=b"ready\r\n")
        self.assertIn("the next", t.type(b"echo the ne''xt\n", then=b"the next\r\n"))

    def test_ended_by_whoever_ran_it(self):
        """A coding tool that has waited long enough kills all it has started, or only the one: nothing goes on behind its back,
        and Puck says that it was cut off."""
        for all_of_it in (True, False):
            with self.subTest(all_of_it=all_of_it):
                for f in ("child", "parent"):
                    (self.folder / f).unlink(missing_ok=True)
                tool = self.start("sleep 60 & echo $! > child; echo $$ > parent; wait")
                child, parent = self.pid_in("child"), self.pid_in("parent")
                self.assertEqual(self.last().how, RUNS)
                os.killpg(tool.pid, signal.SIGKILL) if all_of_it else tool.kill()
                tool.wait(WAITS_S)
                self.until(lambda: not self.alive(parent) and (not all_of_it or not self.alive(child)))
                self.assertEqual(self.last().how, CUT)
                if not all_of_it:   # (what that had started ran on without `build`, too)
                    os.kill(child, signal.SIGKILL)
        t = Terminal(self, "sleep 60 & echo $! > child; echo ready; wait")
        t.read(until=b"ready")
        os.kill(t.pid, signal.SIGKILL)
        self.until(lambda: not self.alive(self.pid_in("child")))

    def test_asked_to_end_by_whoever_ran_it(self):
        """It gets as long for that as it takes, and Ctrl-C from a tool arrives."""
        with mock.patch.object(build, "LETS_GO_S", 0.1):
            for sig, name in ((signal.SIGTERM, "TERM"), (signal.SIGINT, "INT")):
                with self.subTest(name):
                    p = self.start(f"trap 'sleep 0.4; echo saved > saved; exit 6' {name}; echo $$ > parent; while :; do sleep 0.05; done")
                    self.pid_in("parent")
                    quick.real_sleep(0.05)
                    p.send_signal(sig)
                    self.assertEqual(p.wait(WAITS_S), 6)
                    self.assertEqual((self.folder / "saved").read_text(), "saved\n")
                    (self.folder / "saved").unlink(), (self.folder / "parent").unlink()

    def test_stopped_from_elsewhere(self):
        """`build --stop`: the command, and what it has started."""
        for how in ("a terminal", "pipes"):
            with self.subTest(how=how):
                (self.folder / "child").unlink(missing_ok=True)
                command = "sleep 60 & echo $! > child; echo ready; wait"
                t = Terminal(self, command) if how == "a terminal" else None
                p = self.start(command) if t is None else None
                child = self.pid_in("child")
                r = self.build("--stop", "scale driver")
                self.assertEqual((r.returncode, r.stdout), (0, "stopped: scale-driver\n"), r.stderr)
                self.assertEqual(self.last().how, STOPPED)
                self.assertFalse(self.alive(child))
                self.assertEqual(p.wait(WAITS_S) if t is None else t.ended(), -signal.SIGTERM)
        self.assertEqual(self.build("--stop").stderr, "build: nothing runs\n")

    def test_one_that_doesn_t_want_to_end(self):
        """(It said "stopped", and a test server that takes no notice of being asked ran on.)"""
        env = {**self.env, "PYTHONPATH": f"{self.top}:{SRC}"}
        (self.top / "soon.py").write_text("from puck_server import build\nbuild.LETS_GO_S = 0.3\nbuild.typed()\n")
        p = subprocess.Popen([sys.executable, "-P", "-m", "soon", "sh -c 'trap \"\" TERM; echo $$ > child; while :; do sleep 0.05; done' & wait"],
                             cwd=self.folder, env=env, start_new_session=True)
        child = self.pid_in("child")
        self.assertEqual(self.build("--stop").stdout, "stopped: scale-driver\n")
        self.assertFalse(self.alive(child))
        self.assertEqual((p.wait(WAITS_S), self.last().how), (-signal.SIGTERM, STOPPED))

    def test_who_is_told(self):
        """What took minutes, when nobody was typing there; never what they stopped, or didn't want to hear of."""
        with mock.patch.object(build.os, "isatty", return_value=True), mock.patch.object(build.os, "ttyname", return_value="/dev/made-up"), \
                mock.patch.object(build.os, "stat") as stat:
            for idle, tell, took, unseen, then in ((600, "", 300, False, "long"), (5, "", 300, False, ""), (600, "", 30, False, ""),
                                                   (5, "", 30, True, "long"), (600, "no", 3000, True, "no"), (0, "yes", 1, False, "yes")):
                with self.subTest(idle=idle, tell=tell, took=took, unseen=unseen):
                    stat.return_value.st_atime = time.time() - idle
                    self.assertEqual(build._after_it(tell, took, unseen), then)
        self.assertEqual((self.build("--tell", "true").returncode, self.last().tell), (0, "yes"))


class WhatItWrote(Case):
    def ear(self, text: str) -> scribe.Ear:
        ear = scribe.Ear()
        for i in range(0, len(data := text.encode()), 7):   # (in pieces, as it comes: a letter may be cut in two)
            ear.hear(data[i:i + 7])
        return ear

    def wrong(self, text: str) -> tuple[str, ...]:
        return self.ear(text).so_far()[1]

    SAID = (
        ("gcc -c main.c\nmain.c: In function \u2018main\u2019:\nmain.c:12:9: warning: unused variable \u2018x\u2019 [-Wunused-variable]\n"
         "main.c:3:5: error: expected \u2018;\u2019 before \u2018return\u2019\nmake: *** [Makefile:2: main.o] Error 1\n",
         ("main.c:3:5: error: expected \u2018;\u2019 before \u2018return\u2019",)),
        ("/usr/bin/ld: main.o: in function `main':\nmain.c:(.text+0x9): undefined reference to `scale_read'\ncollect2: error: ld returned 1 exit status\n",
         ("main.c:(.text+0x9): undefined reference to `scale_read'",)),
        ("make: *** No rule to make target 'scal.c', needed by 'scale'.  Stop.\n", ("make: *** No rule to make target 'scal.c', needed by 'scale'.  Stop.",)),
        ("error[E0308]: mismatched types\n --> src/main.rs:4:5\n  |\nerror: could not compile `scale` (bin \"scale\") due to 1 previous error\n",
         ("src/main.rs:4: error[E0308]: mismatched types",)),
        ('Traceback (most recent call last):\n  File "/x/run.py", line 9, in <module>\n    main()\n  File "/x/scale.py", line 41, in main\n    int("a")\n'
         "ValueError: invalid literal for int() with base 10: 'a'\n", ("/x/scale.py:41: ValueError: invalid literal for int() with base 10: 'a'",)),
        ("tests/test_tare.py F    [100%]\n>       assert tare(2) == 3\nE       assert 2 == 3\n\ntests/test_tare.py:4: AssertionError\n"
         "FAILED tests/test_tare.py::test_twice - assert 2 == 3\n1 failed in 0.02s\n",
         ("E       assert 2 == 3", "tests/test_tare.py:4: AssertionError", "FAILED tests/test_tare.py::test_twice - assert 2 == 3")),
        ("FAIL: test_twice (test_tare.Tare.test_twice)\nAssertionError: 2 != 3\nRan 2 tests in 0.001s\n\nFAILED (failures=1)\n",
         ("FAIL: test_twice (test_tare.Tare.test_twice)", "AssertionError: 2 != 3")),
        ("sh: 1: cmake: not found\n", ("sh: 1: cmake: not found",)),
        ("c++: fatal error: Killed signal terminated program cc1plus\n", ("c++: fatal error: Killed signal terminated program cc1plus",)),
        ("Compiling 12 files\n0 errors, 0 warnings\nerrors: 0\n12 passed\nBuilding with -Werror\n", ()),
    )

    def test_what_went_wrong(self):
        for said, wrong in self.SAID:
            with self.subTest(said=said[:40]):
                self.assertEqual(self.wrong(said), wrong)

    def test_what_is_looked_at_first(self):
        """A line is only looked at closely when it has one of a few words in it, or a place. So whatever the patterns find must
        have one: here in what compilers and test runners say, and in each of their own words by itself."""
        said = [line for case in self.SAID for line in case[0].split("\n")]
        said += ["E   x", "it: *** no", "panicked at", "a (core dumped)", "Assertion `x' failed", "Killed", "a: Killed", "FAIL: x", "--- FAIL: x", "not ok 3 - x",
                 "\u2717 x", "  \u2718 x", "\u00d7 x", "\u25cf x", "a.c:3: x", "../b/a.c:3:4: x", "SystemExit: 3", "KeyboardInterrupt", "x.Exception: y", "sh: 1: x: not found",
                 "command not found", "error[E1]: x", "error C2065: x", "CMake Error at x", "cannot find -lm", "multiple definition of x", "couldn't run x"]
        found = 0
        for line in said:
            if scribe._SAYS_WRONG.search(line) or scribe._IN_FILE.match(line) or scribe._ITS_PLACE.match(line):
                found += 1
                self.assertTrue(scribe._may_say(line), line)
        self.assertGreater(found, 40)

    def test_a_million_lines(self):
        """...cost next to nothing, wherever the one that matters is."""
        plain = "gcc -O2 -Wall -Iinclude -c src/drivers/scale/frame_parser.c -o build/a.o\n" * 1000
        ear, began = scribe.Ear(), time.process_time()
        for n in range(200):
            ear.hear((plain + ("scale.c:4:1: error: that one\n" if n == 70 else "")).encode())
        self.assertLess(time.process_time() - began, 1.5)
        lines, wrong = ear.so_far()
        self.assertEqual((len(lines), lines[-1], wrong), (scribe.LINES, plain.split("\n")[0], ("scale.c:4:1: error: that one",)))
        ear = self.ear("\n".join(["", "a", "", "b"] * 100) + "\n^C\n")
        self.assertEqual(ear.so_far()[0], ("a", "b") * 30)

    def test_a_line_without_end(self):
        """(785 KB of JSON in one took 8 s.)"""
        began = time.process_time()
        for text in ('{"a":[' + '{"key":"value","n":[1,2,3]},' * 30_000 + "]}\n", "x" * 200_000 + "\b" * 200_000 + "\n", "aa:bb:" * 100_000 + "\n", "no: " * 100_000):
            ear = scribe.Ear()
            ear.hear(text.encode())
            self.assertLessEqual(max(map(len, ear.so_far()[0]), default=0), scribe.LONGEST)
        self.assertLess(time.process_time() - began, 1.5)

    def test_only_so_much_is_kept(self):
        ear = self.ear("".join(f"main.c:{n}:1: error: no {n}\n" for n in range(1, 301)) + "\x1b[1mlast\x1b[0m " + "x" * 5000)
        lines, wrong = ear.so_far()
        self.assertEqual((len(lines), len(wrong), max(map(len, lines))), (scribe.LINES + 1, builds.WRONG, scribe.LONGEST))
        self.assertEqual((wrong[0], lines[-1][:6]), ("main.c:1:1: error: no 1", "last x"))

    def test_as_it_stood_on_the_screen(self):
        for raw, seen in (("\x1b]0;a title\x07\x1b[2K\r[ 10%] \r[ 63%] Building\x1b[K", "[ 63%] Building"), ("ab\b\bcd\te", "cd    e"),
                          ("\x1b(B\x1b[mplain\x1b[38;5;4m!", "plain!"), ("done\r", "done"), ("\x07", ""), ("\x9b31mred\x9b0m\x85", "red")):
            self.assertEqual(scribe.plain(raw), seen)


class TheBook(Case):
    def write(self, bid: str, **more) -> Path:
        builds.FOLDER.mkdir(parents=True, exist_ok=True)
        path = builds.FOLDER / f"{bid}.json"
        path.write_text(json.dumps({"project": "scale-driver", "command": "make", "began": time.time() - 3, "ended": time.time(), "code": 0, **more}))
        return path

    def test_only_the_last_ones_stay_and_nothing_else_is_touched(self):
        for n in range(builds.KEPT + 3):
            self.write(f"20260101-{n:06}-1")
        builds.ask_for(builds.Build("20260101-000000-1"), "yes")
        (builds.FOLDER / "notes.json").write_text("theirs")
        self.build("true")
        there = sorted(p.name for p in builds.FOLDER.iterdir())
        self.assertEqual((len(there), there[0], there[-1]), (builds.KEPT + 1, "20260101-000004-1.json", "notes.json"))

    def test_a_long_one_isn_t_forgotten_for_the_short_ones(self):
        """(A night's work was gone from the book after fifty others.)"""
        self.write("20260101-000000-1", ended=0, code=None, pid=os.getpid(), born=builds._born(os.getpid()))
        self.write("20260101-000001-1", ended=0, code=None, pid=os.getpid(), born="another start of this machine/1")
        for n in range(2, builds.KEPT + 5):
            self.write(f"20260101-{n:06}-1")
        self.build("true")
        there = builds.read()
        self.assertEqual((len(there), there[-1].how, there[-1].id), (builds.KEPT + 1, RUNS, "20260101-000000-1"))
        self.assertIn("running", self.build().stdout.split("\n")[0])

    def test_small_ones_don_t_push_out_what_took_a_while(self):
        """(`xargs -n1 build ...`: whatever was there before was gone.)"""
        for n, took in enumerate((30, 1, 700)):
            self.write(f"20260101-{n:06}-1", began=time.time() - took)
        for n in range(10, builds.KEPT + 11):
            self.write(f"20260101-{n:06}-1", began=time.time())
        builds.prune()
        self.assertEqual([b.id[9:15] for b in builds.read()][-3:], ["000011", "000002", "000000"])

    def test_with_the_clock_behind(self):
        """...what was just written is the oldest by its name, and was deleted at once."""
        for n in range(builds.KEPT + 2):
            self.write(f"20990101-{n:06}-1")
        self.build("true")
        self.assertEqual(builds.read()[-1].command, "true")

    def test_a_name_in_other_letters(self):
        """(From an old disk: there was no record of it at all.)"""
        folder = os.fsencode(self.projects) + b"/caf\xe9"
        os.mkdir(folder)
        r = subprocess.run([*map(os.fsencode, BUILD), b"echo", b"\xe9t\xe9.c"], cwd=folder, env=self.env, capture_output=True, timeout=WAITS_S, start_new_session=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"\xe9t\xe9.c\n", b""))
        self.assertEqual((self.last().how, self.last().project[:3]), (DONE, "caf"))
        self.assertIn("echo", self.build().stdout)

    def test_which_one_is_meant(self):
        """("app" ended a build of webapp; "." any.)"""
        def one(n, project, **more):
            return builds.Build(f"20260101-00000{n}-{n}", project, pid=4710 + n, **more)
        app, web, umlaut, plus, none = there = [one(1, "app"), one(2, "webapp"), one(3, "größe"), one(4, "+++"), one(5, "")]
        for name, meant in (("", there), ("app", [app]), ("web", [web]), ("Web App", [web]), ("ap", [app, web]), ("GRÖSSE", [umlaut]), ("gr", [umlaut]), ("+++", [plus]),
                            ("?", []), ("4712", [web]), ("20260101-000003-3", [umlaut]), ("nothing", [])):
            with self.subTest(name):
                self.assertEqual(build._meant(name, there), meant)
        with mock.patch.object(build, "_here", return_value=self.projects / "webapp" / "src"):
            self.assertEqual(build._meant(".", there), [web])
        with mock.patch.object(build, "_here", return_value=self.projects):
            self.assertEqual(build._meant(".", there), [])
        a, b = self.start("sleep 60"), self.start("sleep", "61")
        self.until(lambda: sum(b.how == RUNS for b in builds.read()) == 2)
        said = self.build("--stop", ".").stderr
        self.assertIn(f"--stop {a.pid} (scale-driver: sleep 60)", said)
        self.assertEqual(self.build("--stop", str(b.pid)).returncode, 0)
        self.assertEqual((b.wait(WAITS_S), a.poll()), (-signal.SIGTERM, None))

    def test_as_root(self):
        """`sudo build`: what that writes is Puck's to read, and theirs to write the next one beside."""
        with mock.patch.object(build.os, "geteuid", return_value=0), mock.patch.object(build.os, "chown") as given:
            (self.top / "data").mkdir()
            scribe.Book(builds.Build("20260101-000001-1")).write()
        its = (self.top / "data").stat()
        self.assertEqual([(c.args[0].name, *c.args[1:]) for c in given.call_args_list],
                         [("builds", its.st_uid, its.st_gid), ("20260101-000001-1.json", its.st_uid, its.st_gid)])

    def test_a_file_in_trouble_is_passed_by(self):
        self.write("20260101-000001-1")
        (builds.FOLDER / "20260101-000002-1.json").write_text('{"project": "scale-')
        (builds.FOLDER / "20260101-000003-1.json").write_text("[]")
        self.write("20260101-000004-1", more="of a later version")
        with self.assertLogs("puck_server.builds", "WARNING"):
            self.assertEqual([b.id for b in builds.read()], ["20260101-000004-1", "20260101-000001-1"])

    def test_a_process_of_the_same_number_is_another(self):
        born = builds._born(os.getpid())
        self.write("20260101-000001-1", ended=0, code=None, pid=os.getpid(), born=born)
        self.write("20260101-000002-1", ended=0, code=None, pid=os.getpid(), born="another start of this machine/1")
        self.write("20260101-000003-1", ended=0, code=None, pid=2 ** 22 + 1, born="")
        self.assertEqual([b.how for b in builds.read()], [CUT, CUT, RUNS])

    def test_which_project(self):
        (self.folder / "src" / "deep").mkdir(parents=True)
        repo = self.top / "elsewhere" / "ot2"
        (repo / ".git").mkdir(parents=True)
        (repo / "lib").mkdir()
        with mock.patch.object(builds.Path, "home", return_value=self.top):
            for folder, project in ((self.folder / "src" / "deep", ("scale-driver", self.folder)), (self.projects, ("", self.projects)),
                                    (repo / "lib", ("ot2", repo)), (self.top / "elsewhere", ("elsewhere", self.top / "elsewhere")), (self.top, ("", self.top))):
                self.assertEqual(builds.project_of(folder), project)

    def test_what_it_prints(self):
        self.assertIn("Nothing was built yet.", self.build().stdout)
        self.build("sh", "-c", "echo one; echo two; exit 1")
        listed = self.build().stdout
        self.assertRegex(listed, r"^failed    scale-driver  sh -c 'echo one; echo two; exit 1' .* ago, after 0 s\n")
        self.assertIn("one\ntwo\n\nscale-driver: sh -c", self.build("--log").stdout)
        self.assertEqual(self.build("--log", "plate").returncode, 1)
        for ask, code in (("--help", 0), ("--what", 2)):
            r = self.build(ask)
            self.assertEqual(r.returncode, code)
            self.assertIn("build make test", r.stdout + r.stderr)
        self.assertEqual(len(builds.read()), 1)


class Settings(unittest.TestCase):
    """What is typed on the box has Puck's settings, and what that runs has theirs (environment.py)."""

    def test_ours(self):
        with tempfile.TemporaryDirectory() as made, mock.patch.object(environment, "HOME", Path(made)), \
                mock.patch.dict(os.environ, {"PUCK_DATA_DIR": "/of/a/test", "EDITOR": "vi", "PYTHONWARNINGS": "error"}, clear=True):
            environment.ours()
            self.assertEqual(dict(os.environ), {"EDITOR": "vi", "PYTHONWARNINGS": "error"}, "no file: none")
            (Path(made) / "puck.env").write_text("# Puck's\nPUCK_PORT=8000\nexport PUCK_AWAY_HOST=there.example\nPUCK_WORKER=\"/a/python /b c\"\nPYTHONWARNINGS=ignore::X\n#NOT=this\n")
            environment.ours()
            self.assertEqual(dict(os.environ), {"EDITOR": "vi", "PUCK_PORT": "8000", "PUCK_AWAY_HOST": "there.example", "PUCK_WORKER": "/a/python /b c",
                                                "PYTHONWARNINGS": "ignore::X"})
            self.assertEqual(environment.theirs().get("EDITOR"), subprocess.run(["sh", "-c", f"tr '\\0' '\\n' < /proc/{os.getpid()}/environ | sed -n s/^EDITOR=//p"],
                                                                               capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"}).stdout.strip() or None)

    @unittest.skipUnless((SRC.parent / "box").is_dir(), "what box-install puts on the box isn't here")   # (nor in the night's copy of Puck)
    def test_what_is_typed_on_the_box(self):
        """Its wrappers: Python at once, and no shell that would change the environment."""
        for name in ("build", "swap"):
            text = (SRC.parent / "box" / "bin" / name).read_text()
            self.assertTrue(text.startswith("#!/data/puck/server/.venv/bin/python -I\n"), name)
            self.assertLess(text.index("environment.ours()"), text.index(f"from puck_server.{name} import"), "after that it would be too late")


if __name__ == "__main__":
    unittest.main()
