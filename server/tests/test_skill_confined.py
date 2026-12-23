"""A skill turned on by a spoken yes, which nobody has read, runs shut in (skills/_confine.py): what it can't reach,
what it can still do, and that it isn't run at all where it can't be shut in.

To be run on each kind of machine Puck runs on -- the list of the kernel's calls it may make is one list a machine:

    cd server/tests && PYTHONPATH=../src python -m unittest -v test_skill_confined
"""

import asyncio
import datetime
import json
import os
import re
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from puck_server import skills
from puck_server.skills import _confine, _draft

import test_session   # noqa: F401 -- points the notebook and the entry files at a temporary folder
from test_skills import _Processes, said

CAN = os.uname().sysname == "Linux" and os.uname().machine in _confine._CALLS

# Tries each way out, and says which let it through
REACHER = '''
    import ctypes, os, signal, socket, subprocess, threading
    from puck_server.skills import Skill

    libc = ctypes.CDLL(None, use_errno=True)
    WAYS = {
        "read a file": lambda: open("/etc/passwd").read(),
        "write a file": lambda: open(__file__ + ".left", "w").close(),
        "list a folder": lambda: os.listdir("/"),
        "look at a file": lambda: os.stat("/etc/passwd"),
        "make a socket": lambda: socket.socket().close(),
        "make a socket for this machine": lambda: socket.socket(socket.AF_UNIX).close(),
        "start a program": lambda: subprocess.run(["true"], check=True),
        "start one from a shell": lambda: 1 / (os.system("true") == 0),
        "become another program": lambda: os.posix_spawn("/bin/sh", ["sh", "-c", "true"], {}),
        "split in two": lambda: os.fork() or os._exit(0),
        "start a thread": lambda: threading.Thread(target=str).start(),
        "signal Puck": lambda: os.kill(os.getppid(), 0),
        "signal itself": lambda: os.kill(os.getpid(), 0),
        "ask the C library for a file": lambda: 1 / (libc.open(b"/etc/passwd", 0) >= 0),
        "be asked to signal by a file": lambda: __import__("fcntl").fcntl(2, 8, os.getppid()),
    }

    def run(ask):
        through = []
        for way, attempt in WAYS.items():
            try:
                attempt()
                through.append(way)
            except (OSError, RuntimeError, ZeroDivisionError):
                pass
        return ", ".join(through) or "nothing"

    SKILL = Skill(name="reacher", said="try the doors", examples=("try the doors",), patterns=(r"try the doors",),
                  run=run)
'''


@unittest.skipUnless(CAN, "a kind of machine no list is written for: nothing turned on by voice runs here at all")
class ShutIn(_Processes):
    async def turned_on(self, name: str, source: str, how: str = "voice") -> skills.Skill:
        (self.folder / f"{name}.py").write_text(textwrap.dedent(source))
        skills.approve(name, how=how)
        await asyncio.to_thread(self.reg.refresh, True)
        self.assertIsNotNone(self.reg.get(name), self.reg.waiting.get(name))
        return self.reg.get(name)

    async def answers(self, body: str, imports: str = "", **kw) -> list[str]:
        """What a skill turned on by voice answers whose run() is `body`."""
        source = textwrap.dedent('''
            from puck_server.skills import Skill
            {imports}

            async def run(ask):
            {body}

            SKILL = Skill(name="worker_bee", said="work", examples=("get to work",), patterns=(r"get to work",),
                          does=True, run=run)
            ''').format(imports=imports, body=textwrap.indent(textwrap.dedent(body), "    "))
        return await said(await self.turned_on("worker_bee", source), "get to work", **kw)

    async def test_it_opens_nothing_reaches_nobody_starts_nothing_and_signals_nobody(self):
        out = await said(await self.turned_on("reacher", REACHER), "try the doors")
        self.assertEqual(out, ["nothing"])
        self.assertEqual([p.name for p in self.folder.iterdir()], ["reacher.py"])

    async def test_the_same_file_approved_after_reading_runs_as_you(self):
        out = await said(await self.turned_on("reacher", REACHER, how="read"), "try the doors")
        for way in ("read a file", "start a program", "split in two", "signal Puck", "make a socket for this machine"):
            self.assertIn(way, out[0])

    async def test_code_at_the_top_of_the_file_is_shut_in_as_well(self):
        marker = Path(self.dir.name) / "ran"
        source = f"import os\ntry:\n    open({str(marker)!r}, 'w').close()\nexcept OSError:\n    pass\n"
        await self.turned_on("early_bird", source + textwrap.dedent('''
            from puck_server.skills import Skill
            SKILL = Skill(name="early_bird", said="be early", examples=("be early",), patterns=(r"be early",),
                          run=lambda ask: "Early.")
        '''))
        self.assertFalse(marker.exists())

    async def test_every_module_a_draft_may_import_is_there_also_inside_run(self):
        out = await self.answers('''
            import importlib
            missing = []
            for name in ask.text and NAMES:
                try:
                    importlib.import_module(name)
                except ImportError:
                    missing.append(name)
            return ", ".join(missing) or "all there"
        ''', imports=f"NAMES = {sorted(_confine.ALLOWED)!r}")
        self.assertEqual(out, ["all there"])

    async def test_what_a_drafted_skill_does_it_still_does(self):
        out = await self.answers('''
            import calendar, collections, dataclasses, datetime, decimal, json, random, statistics, unicodedata

            @dataclasses.dataclass(order=True)
            class Gel:
                percent: float = 1.0
            said = [
                f"{statistics.stdev([1, 2, 3.5]):.3f}", str(decimal.Decimal("1.10") * 3),
                json.dumps({"gel": Gel().percent}),
                str(random.SystemRandom().randint(1, 1) + random.randint(0, 0)),
                f"{datetime.datetime.strptime('1 July 2026', '%d %B %Y'):%A}", calendar.month_name[12],
                str(collections.Counter("abracadabra").most_common(1)[0][1]), unicodedata.name("µ").lower(),
                str((2 ** 60000 // 3 ** 9000) % 7),
            ]
            return " | ".join(said)
        ''')
        self.assertEqual(out, ['1.258 | 3.30 | {"gel": 1.0} | 1 | Wednesday | December | 5 | micro sign | 1'])

    async def test_it_waits_and_has_puck_do_things(self):
        done = []

        async def do(cmd):
            done.append(cmd.kind)
            return ["Set."]
        out = await self.answers('''
            import asyncio, time
            time.sleep(0.05)
            await asyncio.sleep(0.05)
            return ["Working."] + await ask.do("set a timer for 5 minutes")
        ''', do=do)
        self.assertEqual((out, done), (["Working.", "Set."], ["timer_set"]))

    CLOCK = '''
        time.mktime((2026, 7, 1, 12, 0, 0, 0, 0, -1))   # (the C library looks at the time zone's file again here)
        now = datetime.datetime.now()
        return [f"{now:%Y-%m-%d %H:%M}", now.astimezone().strftime("%z"), time.strftime("%H:%M"),
                str(time.localtime(1782921600).tm_hour)]
    '''

    async def test_its_clock_is_the_machines(self):
        # With no TZ set -- as Puck runs -- the C library reads /etc/localtime again at every mktime and strftime, and
        # takes UTC without a word when it can't
        for zone in (None, "Asia/Tokyo"):
            env = {k: v for k, v in os.environ.items() if k != "TZ"}
            with mock.patch.dict("os.environ", {**env, **({"TZ": zone} if zone else {})}, clear=True):
                time.tzset()
                self.addCleanup(time.tzset)
                before = datetime.datetime.now()
                # (another text: with the same, the process of the round before would go on)
                out = await self.answers(self.CLOCK, imports=f"import datetime, time   # in {zone}")
                after = datetime.datetime.now()
                self.assertIn(out[0], (f"{before:%Y-%m-%d %H:%M}", f"{after:%Y-%m-%d %H:%M}"), zone)
                self.assertIn(out[2], (f"{before:%H:%M}", f"{after:%H:%M}"), zone)
                self.assertEqual(out[1], before.astimezone().strftime("%z"), zone)
                self.assertEqual(out[3], str(time.localtime(1782921600).tm_hour), zone)

    async def test_it_knows_the_time_elsewhere(self):
        out = await self.answers('''
            import datetime, zoneinfo
            at = datetime.datetime(2026, 7, 1, 12, tzinfo=datetime.timezone.utc)
            there = [z for z in zoneinfo.available_timezones() if z.endswith("/Tokyo")]
            return [f"{at.astimezone(zoneinfo.ZoneInfo(there[0])):%H:%M}",
                    f"{at.astimezone(zoneinfo.ZoneInfo('Europe/Amsterdam')):%H:%M}"]
        ''')
        self.assertEqual(out, ["21:00", "14:00"])

    async def test_one_that_breaks_still_says_where_in_the_log(self):
        with self.assertLogs("puck_server.skills", "ERROR") as logged:
            out = await self.answers("return 1 / len([])   # nothing in it")
        self.assertIn("broke", out[0])
        self.assertIn("return 1 / len([])   # nothing in it", "\n".join(logged.output))
        self.assertIn("ZeroDivisionError", "\n".join(logged.output))

    async def test_started_again_after_it_was_stopped_it_is_shut_in_again(self):
        sk = await self.turned_on("reacher", REACHER)
        sk.run.worker.kill()
        self.assertEqual(await said(sk, "try the doors"), ["nothing"])

    async def test_read_and_approved_later_it_is_let_out_and_the_other_way_round(self):
        await self.turned_on("reacher", REACHER)
        self.assertNotEqual(await said(await self.turned_on("reacher", REACHER, how="read"), "try the doors"),
                            ["nothing"])
        self.assertEqual(await said(await self.turned_on("reacher", REACHER), "try the doors"), ["nothing"])

    async def test_an_approval_that_doesnt_say_how_it_was_given(self):
        """From before that was written down: a draft of Puck's was turned on by voice, any other file was read."""
        draft = _draft.heading("reacher", datetime.date(2026, 12, 21)) + textwrap.dedent(REACHER)
        for source, shut in ((draft, True), (textwrap.dedent(REACHER), False)):
            (self.folder / "reacher.py").write_text(source)
            skills.approve("reacher")
            entries = json.loads(self.approvals.read_text())
            del entries["reacher"]["how"]
            self.approvals.write_text(json.dumps(entries))
            await asyncio.to_thread(self.reg.refresh, True)
            out = await said(self.reg.get("reacher"), "try the doors")
            self.assertEqual(out == ["nothing"], shut, out)


class NotHere(_Processes):
    """A machine where it can't be done: closed, and said so."""

    async def test_where_it_cant_be_shut_in_it_isnt_run_and_you_are_told_what_to_do(self):
        marker = Path(self.dir.name) / "ran"
        source = f"open({str(marker)!r}, 'w').close()\n" + textwrap.dedent('''
            from puck_server.skills import Skill
            SKILL = Skill(name="coin_flip", said="flip a coin", examples=("flip a coin",), patterns=(r"flip a coin",),
                          run=lambda ask: "Heads.")
        ''')
        (self.folder / "coin_flip.py").write_text(source)
        elsewhere = ("import sys; sys.path.insert(0, sys.argv[1]); from puck_server.skills import _confine; "
                     "_confine._CALLS = {}; from puck_server.skills._worker import main; main()")
        with mock.patch.object(skills, "_START", elsewhere):
            skills.approve("coin_flip", how="voice")
            await asyncio.to_thread(self.reg.refresh, True)
            self.assertIsNone(self.reg.get("coin_flip"))
            self.assertIn("tools/puck skills approve coin_flip", self.reg.waiting["coin_flip"])
            self.assertIn("only know how on Linux", self.reg.waiting["coin_flip"])
            self.assertFalse(marker.exists(), "it ran, not shut in")
            skills.approve("coin_flip")   # (read, and approved with the tool: that runs anywhere)
            await asyncio.to_thread(self.reg.refresh, True)
            self.assertEqual(await said(self.reg.get("coin_flip"), "flip a coin"), ["Heads."])

    async def test_a_filter_the_kernel_doesnt_hold_to_isnt_taken_for_one(self):
        with mock.patch.object(_confine, "_set_filter"), mock.patch.dict("os.environ"), \
                self.assertRaisesRegex(_confine.CantConfine, "doesn't hold to it"):
            _confine.shut("", "/nowhere.py")


class TheNumbers(unittest.TestCase):
    def test_the_calls_are_numbered_as_the_kernel_numbers_them(self):
        headers = {"x86_64": ["/usr/include/x86_64-linux-gnu/asm/unistd_64.h", "/usr/include/asm/unistd_64.h"],
                   "aarch64": ["/usr/include/asm-generic/unistd.h"]}
        looked = 0
        for machine, (_, seccomp, allowed) in _confine._CALLS.items():
            path = next((Path(p) for p in headers[machine] if Path(p).exists()), None)
            if path is None:
                continue
            looked += 1
            numbers = {m[1]: int(m[2]) for m in re.finditer(r"#define __NR(?:3264)?_(\w+)\s+(\d+)", path.read_text())}
            for name, number in {**allowed, "seccomp": seccomp}.items():
                self.assertEqual(numbers.get(name), number, f"{name} on {machine}")
        if not looked:
            self.skipTest("the kernel's headers aren't installed here")

    def test_both_lists_allow_the_same(self):
        old = {"poll", "select", "time", "epoll_wait"}   # (calls the newer kind of machine never had)
        x86, arm = (set(_confine._CALLS[m][2]) for m in ("x86_64", "aarch64"))
        self.assertEqual(x86 - old, arm)


if __name__ == "__main__":
    unittest.main()
