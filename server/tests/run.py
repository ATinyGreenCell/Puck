"""Runs Puck's tests, all of them, in about a minute:

    server/.venv/bin/python server/tests/run.py             every test
    ... run.py test_own test_todo                           two files
    ... run.py test_own.Sums test_todo.Lists.test_a_thing   a class, a test
    ... run.py --models                                     also those that need a speech or meaning model, at the end
    ... run.py -j 4 --slowest 20                            four at a time, and which ones took longest

Until 2026-12-24 they ran one after another in one process: 40 minutes on GitHub. Now each file runs in a process of its
own, as many at once as there are processors and memory for (some is left for whatever else this computer does), and
whoever has nothing left to do helps with the file that has most to go.
Such a process is a copy of one that has loaded everything Puck needs from others, so it is ready in a tenth of a second.

It has folders of its own too, for what Puck keeps, for what is temporary, and for its home: no test sees what another
file's did, nor this machine's own Puck. When all are done, a look at the real data and notebook makes sure of that.

A test that failed is run once more at the end, with nothing beside it: on a computer with too much to do, one can miss
the moment it waits for. When it passes then, that is said, with what went wrong, and doesn't count as a failure.

What it prints at the end is what `python -m unittest` prints, which still runs a file by itself just as well. (Puck reads
it at night, to know whether a fix it drafted breaks anything: fixes/_night.py.)"""

import argparse
import atexit
import collections
import contextlib
import ctypes
import faulthandler
import fcntl
import gc
import io
import json
import os
import re
import selectors
import shutil
import signal
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

__package__ = "unittest"   # (what Puck asks __main__ to know that it is being tested: config.py, trace.py, talking.py)

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent
LIMIT_S = 120.0        # one test may take this long, by a real clock; then it is stopped, and said to hang
MODEL_JOBS = 2         # that many at once with a model (the one that finds by meaning takes 1.7 GB)
MOST_PARTS = 5000      # of one file
EACH_MB = 150          # of memory, for one of these processes (all of them, 16 at once: 1.4 GB, 2026-12-26)
OTHERS_MB = 2000       # stays free for everybody else's work (2026-12-26: a run beside others cost one of them its life)
HELP_S = 0.5           # a file with more than this to go for each process at it gets another, once there is one to spare
MOST_AGAIN = 20        # with more failures than this, it isn't the computer that was busy
_SHOWN = 4000          # characters of what a failed test printed
_NO_MODEL = re.compile(r"(?:model|voices file)\b.* here$")   # how a test says that it was skipped for want of one
_MADE_AT_START = {"device_token", "away_secret"}             # importing the server makes these in a new data folder


# ---- the process of one file ----


def _goes_with_its_parent() -> None:
    """Killed from outside (a night's time is up), the parent can't stop the others any more, and one may hang."""
    with contextlib.suppress(AttributeError, OSError):
        ctypes.CDLL(None).prctl(1, signal.SIGKILL)   # (PR_SET_PDEATHSIG, Linux)


class _Result(unittest.TestResult):
    """Tells the parent about each test as it begins and ends."""

    def __init__(self, tell, clock) -> None:
        super().__init__()
        self.tell, self.clock, self.at = tell, clock, 0.0

    def startTest(self, test) -> None:
        super().startTest(test)
        self.at = self.clock()
        self.tell(began=test.id())

    def stopTest(self, test) -> None:
        super().stopTest(test)
        self.tell(ended=test.id(), took=self.clock() - self.at)

    def _bad(self, how: str, test, err, whose=None) -> None:
        about = str(test)
        if getattr(test, "_testMethodDoc", None):
            about += "\n" + test._testMethodDoc.strip().split("\n")[0].strip()
        self.tell(how=how, test=(whose or test).id(), about=about, text=self._exc_info_to_string(err, test))

    def addError(self, test, err) -> None:
        self._bad("ERROR", test, err)

    def addFailure(self, test, err) -> None:
        self._bad("FAIL", test, err)

    def addSubTest(self, test, subtest, err) -> None:
        if err is not None:
            self._bad("FAIL" if issubclass(err[0], test.failureException) else "ERROR", subtest, err, test)

    def addUnexpectedSuccess(self, test) -> None:
        self.tell(how="UNEXPECTED SUCCESS", test=test.id(), about=str(test), text="It was expected to fail.\n")

    def addSkip(self, test, reason) -> None:
        self.tell(skipped=test.id(), why=reason)


class _Shared(unittest.TestSuite):
    """The tests of one file, each run by whichever process takes it first: `turns` is a pipe with their numbers. (A
    class that sets something up for all of its tests is taken as a whole.)"""

    def __init__(self, tests: list[unittest.TestCase], turns: int, tell) -> None:
        super().__init__()
        self.parts: list[list[unittest.TestCase]] = []
        for test in tests:
            if self.parts and type(self.parts[-1][0]) is type(test) and self._as_one(type(test)):
                self.parts[-1].append(test)
            else:
                self.parts.append([test])
        self.turns, self.tell = turns, tell

    @staticmethod
    def _as_one(case: type) -> bool:
        return any(getattr(case, name).__func__ is not getattr(unittest.TestCase, name).__func__
                   for name in ("setUpClass", "tearDownClass"))

    def __iter__(self):
        while len(turn := os.read(self.turns, 2)) == 2 and (n := int.from_bytes(turn, "big")) < len(self.parts):
            tests, self.parts[n] = self.parts[n], []
            self.tell(took=[t.id() for t in tests])
            while tests:
                yield tests.pop(0)   # (and let go of, with all it holds)

    def _removeTestAtIndex(self, index) -> None:
        pass


def _each(suite) -> list[unittest.TestCase]:
    return [t for part in suite for t in _each(part)] if isinstance(suite, unittest.TestSuite) else [suite]


def _in_a_process_of_its_own(names: list[str], turns: int, to: int, folder: Path, models: Path, tests_in: Path) -> None:
    out = os.open(folder / "out", os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(out, 1)
    os.dup2(out, 2)
    sys.stdout = io.TextIOWrapper(io.FileIO(1, "w", closefd=False), encoding="utf-8", errors="replace", write_through=True)
    sys.stderr = io.TextIOWrapper(io.FileIO(2, "w", closefd=False), encoding="utf-8", errors="replace", write_through=True)
    sys.__stdout__, sys.__stderr__ = sys.stdout, sys.stderr
    faulthandler.enable(out)
    faulthandler.register(signal.SIGUSR1, file=out, all_threads=True)
    for name in ("data", "home", "notebook", "tmp"):
        (folder / name).mkdir()
    os.environ.update(HOME=str(folder / "home"), TMPDIR=str(folder / "tmp"), PUCK_DATA_DIR=str(folder / "data"),
                      PUCK_NOTEBOOK_DIR=str(folder / "notebook"), PUCK_MODELS_DIR=str(models))
    tempfile.tempdir = None
    os.chdir(tests_in)

    pipe = os.fdopen(to, "w", encoding="utf-8")

    def tell(**what) -> None:
        if what.get("how"):
            what["printed"] = printed()
        elif "began" in what:
            begins[0] = os.fstat(out).st_size
        pipe.write(json.dumps(what) + "\n")
        pipe.flush()

    def printed() -> str:
        size = os.fstat(out).st_size
        return os.pread(out, _SHOWN, max(begins[0], size - _SHOWN)).decode("utf-8", "replace")

    begins = [0]
    import quick   # (before anything of Puck's: whatever keeps a clock of its own gets the tests')
    tests = _Shared(_each(unittest.TestLoader().loadTestsFromNames(names)), turns, tell)
    tell(parts=len(tests.parts))
    tests.run(_Result(tell, quick.real_clock))
    with contextlib.suppress(Exception):
        atexit._run_exitfuncs()   # (as if it ended by itself: a TemporaryDirectory goes then)
    left = sorted(p.name for p in (folder / "tmp").iterdir())
    kept = sorted(str(p.relative_to(folder)) for name in ("data", "home", "notebook") for p in (folder / name).rglob("*")
                  if not p.is_dir() and p.name not in _MADE_AT_START)
    tell(done=True, left=left[:20], kept=kept[:20])


# ---- all of them ----


class _File:
    def __init__(self, name: str, names: list[str]) -> None:
        self.name, self.names = name, names
        self.turns, to = os.pipe()
        os.write(to, b"".join(n.to_bytes(2, "big") for n in range(MOST_PARTS)))
        os.close(to)
        self.parts: int | None = None     # how many it has, once somebody has looked
        self.taken = 0                    # how many of them somebody has taken
        self.at_it = 0                    # the processes at work on it
        self.tests, self.seconds, self.bad = 0, 0.0, 0

    @property
    def to_go(self) -> int:
        return (self.parts or 0) - self.taken

    def would_take(self) -> float:
        """How long those at it still have to go, in seconds, if the rest is as quick as what is done."""
        return self.to_go * (self.seconds / self.tests if self.tests else 1.0) / (self.at_it + 1)


class _Process:
    def __init__(self, file: _File, folder: Path, models: Path, tests_in: Path, others) -> None:
        self.file, self.folder = file, folder
        folder.mkdir()
        self.pipe, to = os.pipe()
        self.pid = os.fork()
        if not self.pid:
            try:
                os.setsid()   # (all that it starts goes when it goes; and Ctrl-C is for the parent alone)
                _goes_with_its_parent()
                others.close()
                os.close(self.pipe)
                _in_a_process_of_its_own(file.names, file.turns, to, folder, models, tests_in)
            except BaseException:   # noqa: BLE001 -- said, and seen by the parent as a process that ended
                traceback.print_exc()
                os._exit(1)
            finally:
                os._exit(0)
        os.close(to)
        self.rest, self.at, self.test = b"", time.monotonic(), ""
        self.owes: list[str] = []   # what it has taken and not finished
        self.done = self.stopped = False
        file.at_it += 1

    def stop(self) -> None:
        with contextlib.suppress(OSError):
            os.killpg(self.pid, signal.SIGKILL)

    def hangs(self) -> None:
        """Where it stands goes into what it printed; then it is stopped."""
        self.stopped = True
        with contextlib.suppress(OSError):
            os.kill(self.pid, signal.SIGUSR1)
            time.sleep(0.5)
        self.stop()


class Run:
    def __init__(self, jobs: int, limit: float, verbose: bool, base: Path, tests: Path) -> None:
        self.jobs, self.limit, self.verbose, self.base, self.tests = jobs, limit, verbose, base, tests
        self.took: dict[str, float] = {}                 # each test, in seconds
        self.bad: list[tuple[str, str, str]] = []        # FAIL or ERROR, which test, and all about it
        self.shaky: list[tuple[str, str]] = []           # which passed alone after that, and all about it
        self.skipped: dict[str, str] = {}                # which, and why
        self.notes: dict[str, set[str]] = collections.defaultdict(set)
        self._n = 0

    def run(self, files: list[_File], models: Path) -> None:
        waiting = collections.deque(files)
        at_work: dict[int, _Process] = {}
        with selectors.DefaultSelector() as said:
            try:
                while True:
                    while len(at_work) < self.jobs and (file := self._next(waiting, files)):
                        self._n += 1
                        p = _Process(file, self.base / str(self._n), models, self.tests, said)
                        at_work[p.pid] = p
                        said.register(p.pipe, selectors.EVENT_READ, p)
                    if not at_work:
                        break
                    for key, _ in said.select(1.0):
                        p = key.data
                        if data := os.read(p.pipe, 1 << 16):
                            p.at = time.monotonic()
                            *lines, p.rest = (p.rest + data).split(b"\n")
                            for line in lines:
                                self._heard(p, json.loads(line))
                        else:
                            said.unregister(p.pipe)
                            del at_work[p.pid]
                            self._over(p)
                    for p in at_work.values():
                        if not p.stopped and time.monotonic() - p.at > self.limit:
                            p.hangs()
            finally:
                for p in at_work.values():
                    p.stop()
        for file in files:
            os.close(file.turns)

    def again(self, models: Path) -> None:
        """What failed, each once more and alone."""
        failed = dict.fromkeys(test for _, test, _ in self.bad if test in self.took and not test.startswith("unittest."))
        if not failed or len(failed) > MOST_AGAIN:
            return
        print(f"\n{len(failed)} that failed, once more and alone:", flush=True)
        first, self.bad, jobs, self.jobs = self.bad, [], self.jobs, 1
        self.run([_File(test, [test]) for test in failed], models)
        still = {test for _, test, _ in self.bad}
        self.bad, self.jobs = [b for b in first if b[1] in still or b[1] not in failed], jobs
        self.shaky += [(test, text) for _, test, text in first if test in failed and test not in still]

    @staticmethod
    def _next(waiting: collections.deque, files: list[_File]) -> _File | None:
        """A file nobody has begun, one whose process has ended before its time, or the one that would take longest."""
        if waiting:
            return waiting.popleft()
        if left := [f for f in files if f.to_go > 0 and not f.at_it]:
            return left[0]
        longest = max(files, key=_File.would_take, default=None)
        return longest if longest is not None and longest.would_take() > HELP_S else None

    def _heard(self, p: _Process, what: dict) -> None:
        file = p.file
        if "parts" in what:
            file.parts = what["parts"]
        elif "ended" in what:
            self.took[what["ended"]] = what["took"]
            file.tests, file.seconds, p.test = file.tests + 1, file.seconds + what["took"], ""
            if what["ended"] in p.owes:
                p.owes.remove(what["ended"])
            if self.verbose:
                print(f"    {what['took']:6.2f} s  {what['ended']}", flush=True)
        elif "took" in what:
            p.owes = what["took"]
            file.taken += 1
        elif "began" in what:
            p.test = what["began"]
        elif "skipped" in what:
            self.skipped[what["skipped"]] = what["why"]
            if what["skipped"] in p.owes:   # (a class that is skipped as a whole: its tests don't begin)
                p.owes.remove(what["skipped"])
                if p.test != what["skipped"]:
                    self.took[what["skipped"]] = 0.0
                    file.tests += 1
        elif "how" in what:
            self._failed(file, what["how"], what["test"], what["about"], what["text"], what["printed"])
        elif "done" in what:
            p.done = True
            if what["left"]:
                self.notes[f"{file.name} left in the temporary folder"].update(what["left"])
            if what["kept"]:   # (run by itself, it would have written that into the real ones)
                self.notes[f"{file.name} wrote into the data, notebook or home folder it was given"].update(what["kept"])

    def _failed(self, file: _File, how: str, test: str, about: str, text: str, printed: str) -> None:
        file.bad += 1
        if printed.strip():
            text += f"\nWhat it printed:\n{printed.rstrip()}\n"
        self.bad.append((how, test, f"{how}: {about}\n{'-' * 70}\n{text}"))
        print(f"  {how}: {about.splitlines()[0]}", flush=True)

    def _over(self, p: _Process) -> None:
        file, status = p.file, os.waitstatus_to_exitcode(os.waitpid(p.pid, 0)[1])
        os.close(p.pipe)
        p.stop()   # (what it has left running)
        file.at_it -= 1
        if not p.done:
            out = p.folder / "out"
            printed = out.read_text("utf-8", "replace")[-_SHOWN:] if out.exists() else ""
            why = (f"stopped: nothing more came of it in {self.limit:g} s" if p.stopped else
                   f"its process was ended by signal {-status}" if status < 0 else f"its process ended by itself ({status})")
            name = p.test or (p.owes[0] if p.owes else f"{file.name}.{'loading' if file.parts is None else 'process'}")
            self._failed(file, "ERROR", name, f"{name.rsplit('.', 1)[-1]} ({name})", why + "\n", printed)
            never = [t for t in p.owes if t != name]
            if never:
                self.notes[f"not run, as they come after {name}"].update(never)
            for t in p.owes:
                self.took.setdefault(t, 0.0)
        if file.at_it == 0 and file.to_go <= 0:
            print(f"{file.name:42} {file.tests:4} tests {file.seconds:7.1f} s{'   ' + str(file.bad) + ' bad' if file.bad else ''}",
                  flush=True)
        shutil.rmtree(p.folder, ignore_errors=True)


def _room_for(processors: int, meminfo: Path = Path("/proc/meminfo"), group: Path | None = None) -> int:
    """As many at once as there is memory for: what is free, or what this may take at most (tools/in-one-piece -m)."""
    try:
        free = next(int(line.split()[1]) >> 10 for line in meminfo.read_text().splitlines() if line.startswith("MemAvailable:")) - OTHERS_MB
    except (OSError, ValueError, IndexError, StopIteration):
        return processors   # (a computer that doesn't say)
    with contextlib.suppress(OSError, ValueError):   # ("max": no such limit)
        group = group or Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().split("::", 1)[-1].strip())
        free = min(free, int((group / "memory.max").read_text()) >> 20)
    return max(1, min(processors, max(2, free // EACH_MB)))


def _folder(where: Path) -> tuple[Path, io.TextIOWrapper]:
    """One for this run, and the file in it that is locked for as long as anything of this run is left (the copies of this process
    hold it too): by that others see that it is still at work (_of_runs_cut_off)."""
    folder = Path(tempfile.mkdtemp(prefix=f"puck-tests-{os.getpid()}-", dir=where))
    mine = open(folder / ".run.new", "w")
    fcntl.flock(mine, fcntl.LOCK_EX)
    os.rename(folder / ".run.new", folder / ".run")
    return folder, mine


def _of_runs_cut_off(where: Path) -> None:
    """Folders of runs that were killed, as with the terminal they were in: /tmp is memory on many computers, and three of
    these held 350 MB of it for two days. (Not by the number in the name: a run in a container has another one there.)"""
    for p in where.glob("puck-tests-*-*"):
        with contextlib.suppress(OSError), open(p / ".run") as its:   # (locked: at work, or not ours to look at)
            fcntl.flock(its, fcntl.LOCK_EX | fcntl.LOCK_NB)
            shutil.rmtree(p, ignore_errors=True)


def wrote_there(since: float, folders: list[Path]) -> list[str]:
    """What was written into these folders since then: the real ones, which no test may touch. (Two did on every run,
    unnoticed for days: a lab entry, and a sample of a flick of the wrist, 2026-12-20.)"""
    wrote = []
    for p in (p for folder in folders if folder.is_dir() for p in folder.rglob("*")):
        with contextlib.suppress(OSError):
            if p.is_file() and not p.is_symlink() and p.stat().st_mtime > since and p.name not in _MADE_AT_START:
                wrote.append(str(p))
    return sorted(wrote)


def _files(names: list[str], folder: Path) -> list[_File]:
    """The files asked for, or all of them, the biggest first."""
    asked: dict[str, list[str]] = {}
    for name in names:
        name = name.removeprefix("tests/").removesuffix(".py").strip("/").replace("/", ".")
        asked.setdefault(name.split(".")[0], []).append(name)
    there = {p.stem: p.stat().st_size for p in folder.glob("test_*.py")}
    return [_File(name, asked.get(name) or [name]) for name in sorted(asked or there, key=lambda n: -there.get(n, 0))]


def _load_what_puck_needs() -> None:
    """Everything a copy of this process needn't load again: what Puck imports from others, and its patterns. What is
    Puck's own is forgotten again: each copy loads that, with its own folders."""
    if hasattr(re, "_MAXCACHE"):
        re._MAXCACHE = 1 << 20
    with tempfile.TemporaryDirectory(prefix="puck-tests-") as nowhere:
        os.environ.update(PUCK_DATA_DIR=nowhere, PUCK_NOTEBOOK_DIR=nowhere, PUCK_MODELS_DIR=nowhere)
        import aiohttp.test_utils  # noqa: F401
        import puck_server.app
        import puck_server.session  # noqa: F401
    for name in [n for n in sys.modules if n == "puck_server" or n.startswith("puck_server.")]:
        del sys.modules[name]
    gc.collect()
    gc.freeze()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Runs Puck's tests, several at once.")
    ap.add_argument("names", nargs="*", metavar="test_file[.Class[.test]]", help="which ones (all of them)")
    ap.add_argument("-j", type=int, default=0, metavar="N", help="how many at once (as many as there are processors, and memory for)")
    ap.add_argument("--models", action="store_true", help="then also the tests that need a speech or meaning model")
    ap.add_argument("--slowest", type=int, default=0, metavar="N", help="say which N took longest")
    ap.add_argument("--limit", type=float, default=LIMIT_S, metavar="S", help=f"stop a test after this long ({LIMIT_S:g})")
    ap.add_argument("-v", "--verbose", action="store_true", help="each test as it ends")
    ap.add_argument("--in", dest="folder", type=Path, default=HERE, metavar="FOLDER", help="where the tests are (here)")
    a = ap.parse_args(argv)
    began, since = time.monotonic(), time.time()
    real = [SERVER / "data", Path(os.environ.get("PUCK_NOTEBOOK_DIR") or "~/puck/notebook").expanduser()]
    if os.environ.get("PUCK_DATA_DIR"):
        real.append(Path(os.environ["PUCK_DATA_DIR"]).expanduser())
    models = Path(os.environ.get("PUCK_MODELS_DIR") or SERVER / "models").expanduser()
    for name in [n for n in os.environ if n.startswith("PUCK_")]:   # (how this machine's Puck is set up is not for them)
        del os.environ[name]
    os.environ.setdefault("REAL_HOME", str(Path.home()))   # (where a test finds what was built for it)
    os.environ.update(PUCK_ANNOUNCE="off", ORT_DISABLE_TELEMETRY="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    a.folder = a.folder.resolve()
    sys.path[:0] = list(dict.fromkeys([str(SERVER / "src"), str(a.folder), str(HERE)]))
    os.environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(sys.path[:3]))
    processors = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    jobs = a.j or _room_for(processors)
    if jobs < min(processors, a.j or processors):
        print(f"{jobs} at once instead of {processors}: that is what there is memory for", flush=True)
    _of_runs_cut_off(Path(tempfile.gettempdir()))
    base, _mine = _folder(Path(tempfile.gettempdir()))
    run = Run(jobs, a.limit, a.verbose, base, a.folder)
    try:
        nowhere = base / "no-models"
        nowhere.mkdir()
        _load_what_puck_needs()
        run.run(_files(a.names, a.folder), nowhere)
        run.again(nowhere)
        for_models = sorted(t for t, why in run.skipped.items() if _NO_MODEL.search(why))
        if a.models and for_models:
            print(f"\nwith the models, {MODEL_JOBS} at a time:", flush=True)
            for test in for_models:
                del run.skipped[test], run.took[test]
            run.jobs = min(run.jobs, MODEL_JOBS)
            run.run(_files(for_models, a.folder), models)
            run.again(models)
    except KeyboardInterrupt:
        print("\nstopped")
        return 130
    finally:
        shutil.rmtree(base, ignore_errors=True)
    if wrote := wrote_there(since, real):
        run.bad.append(("ERROR", "real", f"ERROR: wrote_nothing_real (run.wrote_nothing_real)\n{'-' * 70}\nA test wrote "
                                         "into the real data folder or notebook, or this machine's Puck did meanwhile:\n"
                                         + "\n".join(wrote) + "\n"))
    if a.slowest:
        print(f"\nthe slowest of {len(run.took)}, {sum(run.took.values()):.0f} s one after another:")
        for test, took in sorted(run.took.items(), key=lambda x: -x[1])[:a.slowest]:
            print(f"  {took:6.2f} s  {test}")
    for test, text in run.shaky:
        print(f"{'=' * 70}\nfailed beside others, and passed alone: {test}\n" + "\n".join(f"  {x}" for x in text.splitlines()))
    for _, _, text in run.bad:
        print(f"{'=' * 70}\n{text}")
    for note, what in sorted(run.notes.items()):
        print(f"{note}: {', '.join(sorted(what))}")
    for why, n in collections.Counter(run.skipped.values()).most_common():
        print(f"skipped {n}: {why}")
    how = collections.Counter(how for how, _, _ in run.bad)
    print(f"{'-' * 70}\nRan {len(run.took)} test{'s' * (len(run.took) != 1)} in {time.monotonic() - began:.3f}s\n")
    about = [f"failures={how['FAIL']}"] * bool(how["FAIL"]) + [f"errors={how['ERROR']}"] * bool(how["ERROR"]) + \
            [f"unexpected successes={how['UNEXPECTED SUCCESS']}"] * bool(how["UNEXPECTED SUCCESS"]) + \
            [f"skipped={len(run.skipped)}"] * bool(run.skipped) + \
            [f"passed only alone={len(set(t for t, _ in run.shaky))}"] * bool(run.shaky)
    ok = not run.bad and bool(run.took)
    print(("OK" if ok else "FAILED" if run.bad else "NO TESTS RAN") + (f" ({', '.join(about)})" if about else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
