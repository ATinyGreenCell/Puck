"""Puck's fixes to its own code (fixes/): drafted at night as data -- a pattern and a wording, never code -- checked by
the tests, approved only on the watch's screen with its key's signature, shipped with the old files kept, undone in one
step, put back by the guard when Puck can't start with one, and taken into the repository by the pull tool."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from puck_server import commands, fixes
from puck_server.fixes import _night, guard, live

import quick

SERVER = Path(__file__).resolve().parents[1]
REPO = SERVER.parent
GUARD = SERVER / "src" / "puck_server" / "fixes" / "guard.py"
KEY = "11" * 32
WATCH = "02:00:00:00:01:01"


class Folder(unittest.TestCase):
    """A fixes folder and a server tree of their own for each test: the tree has commands.py and test_learned.py."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-fixes-")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "server"
        (self.root / "src" / "puck_server").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "src" / "puck_server" / "commands.py").write_text("WORDS = ['timer']\n")
        (self.root / "src" / "puck_server" / "other.py").write_text("X = 1\n")
        (self.root / "tests" / "test_learned.py").write_text("LEARNED = []\n")
        patch = mock.patch.dict(os.environ, {"PUCK_FIXES": str(base / "fixes"),
                                             "PUCK_MACHINES": str(base / "machines.json")})
        patch.start()
        self.addCleanup(patch.stop)
        # (whatever a test leaves out, the fixes' own default is this tree: confirm_started reads the files it checks)
        patch = mock.patch.object(fixes, "SERVER_ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def drafted(self, heard="Where are you running?", meant="about", new=b"WORDS = ['timer', 'where']\n") -> fixes.Fix:
        fix = fixes.Fix(id=fixes.new_id(), made="2026-12-21T04:50:00", heard=heard, meant=meant,
                        does=fixes.does(meant), day="2026-12-20", at="14:02", model="tiiny/Qwen",
                        pattern="_ABOUT", alternative="where are you running", code=fixes.code_hash(self.root),
                        checks={"said": "all 2,300 of my tests pass with it"})
        before = {p: (self.root / p).read_bytes() for p in ("src/puck_server/commands.py", "tests/test_learned.py")}
        after = {"src/puck_server/commands.py": new,
                 "tests/test_learned.py": b"LEARNED = [('Where are you running?', 'about')]\n"}
        fixes.keep_files(fix, before, after)
        fixes.save(fix)
        return fix

    def live(self, path="src/puck_server/commands.py") -> bytes:
        return (self.root / path).read_bytes()


class Kept(Folder):
    def test_a_fix_is_kept_with_its_files(self):
        fix = self.drafted()
        back = fixes.get(fix.id)
        self.assertEqual((back.state, back.heard, back.meant, back.pattern), ("drafted", "Where are you running?",
                                                                               "about", "_ABOUT"))
        self.assertIn("+WORDS = ['timer', 'where']", (fixes.folder() / fix.id / "patch.diff").read_text())
        self.assertEqual(oct((fixes.folder() / fix.id / "fix.json").stat().st_mode & 0o777), "0o600")
        self.assertEqual([f.id for f in fixes.waiting()], [fix.id])
        self.assertEqual(fixes.for_heard("where are you running", "about").id, fix.id)

    def test_a_fix_json_that_doesnt_hold_together_is_never_read(self):
        fix = self.drafted()
        path = fixes.folder() / fix.id / "fix.json"
        good = json.loads(path.read_text())
        for change in ({"files": [{"path": "src/puck_server/forget.py", "before": "", "after": ""}]},
                       {"heard": 5}, {"meant": "Not A Kind!"}, {"pattern": "os.system"}, {"told": "yes"}):
            path.write_text(json.dumps({**good, **change}))
            fixes._SAID_BAD.discard(fix.id)
            with self.assertLogs("puck_server.fixes", "ERROR"):
                self.assertIsNone(fixes.get(fix.id), change)
        self.assertEqual(fixes.waiting(), [])

    def test_what_the_watch_is_shown(self):
        shown = self.drafted().for_watch()
        self.assertEqual((shown["heard"], shown["changed"]), ("Where are you running?", "1 line of commands.py"))
        self.assertIn("2,300", shown["checked"])


class Written(unittest.TestCase):
    """The lines a fix adds are written by Puck, from data: the model's wording is only ever a string literal."""

    source = (SERVER / "src" / "puck_server" / "commands.py").read_text()

    def test_the_line_is_the_pattern_or_the_wording_and_comes_out_by_its_mark(self):
        new = fixes.with_learned(self.source, "_ABOUT", "where are you running(?: now)?", "20261221-0450-1")
        added = [l for l in new.splitlines() if l.endswith(fixes.LEARNED_MARK + "20261221-0450-1")]
        self.assertEqual(len(added), 1)
        self.assertEqual(len(new.splitlines()), len(self.source.splitlines()) + 1)
        self.assertEqual(fixes.without_learned(new, "20261221-0450-1"), self.source)
        again = fixes.with_learned(new, "_ABOUT", "what are you on", "20261221-0450-2")   # (after the earlier one)
        self.assertEqual(fixes.without_learned(fixes.without_learned(again, "20261221-0450-1"), "20261221-0450-2"),
                         self.source)

    def test_whatever_the_wording_it_stays_a_string(self):
        import re
        evil = "x\" + __import__('os').system('touch /tmp/pwned') + \""
        line = fixes.learned_line("_ABOUT", evil, "20261221-0450-1")
        ns = {"re": re, "_ABOUT": re.compile("a"), "_all_said": commands._all_said}
        exec(compile(line, "commands.py", "exec"), ns)   # (a string: the pattern holds the words, nothing ran)
        self.assertIn("__import__", ns["_ABOUT"].pattern)
        for bad in ("os.system", "_ABOUT; import os", ""):
            with self.assertRaises(ValueError):
                fixes.learned_line(bad, "x", "20261221-0450-1")
        with self.assertRaises(ValueError):
            fixes.learned_line("_ABOUT", "two\nlines", "20261221-0450-1")
        with self.assertRaises(ValueError):
            fixes.with_learned(self.source, "_NOT_A_PATTERN_HERE", "x", "20261221-0450-1")

    def test_the_sentence_in_the_test_is_a_literal_too(self):
        heard = 'He said "hi"\u2028 then \\ left\''
        line = fixes.case_line(heard, "about", "20261221-0450-1")
        self.assertEqual(eval(line.split("   #")[0].strip().rstrip(","))[0], heard)


def next_run():
    """Puck's next run, the one a restart starts: another process."""
    return mock.patch.object(fixes.os, "getpid", lambda: 999_999_999)


class Shipping(Folder):
    def test_shipped_restarted_confirmed_and_undone_in_one_step(self):
        fix = self.drafted()
        self.assertEqual(fixes.ship(fix.id, self.root), "")
        self.assertEqual(self.live(), b"WORDS = ['timer', 'where']\n")
        self.assertEqual((fixes.get(fix.id).state, fixes.active()["action"]), ("shipping", "ship"))
        with next_run():
            self.assertEqual(fixes.confirm_started().id, fix.id)
        self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("shipped", None))
        self.assertEqual(fixes.undo(root=self.root), "")
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")
        with next_run():
            fixes.confirm_started()
        self.assertEqual(fixes.get(fix.id).state, "undone")

    def test_never_confirmed_by_the_run_that_shipped_it(self):
        """Approved in this run's own first half minute: this run's confirmation would leave guard.py nothing to do."""
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        self.assertIsNone(fixes.confirm_started())   # (the same process, the same boot: whatever the clock says)
        self.assertEqual((fixes.get(fix.id).state, fixes.active()["action"]), ("shipping", "ship"))

    def test_never_while_standing_down_nor_over_code_that_changed_anywhere(self):
        from puck_server import machines
        fix = self.drafted()
        machines.stand_down(True)
        self.assertIn("standing down", fixes.ship(fix.id, self.root))
        machines.stand_down(False)
        (self.root / "src" / "puck_server" / "other.py").write_text("X = 2\n")   # (a deploy since it was checked)
        self.assertIn("changed since", fixes.ship(fix.id, self.root))
        self.assertEqual(fixes.get(fix.id).state, "stale")
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")
        self.assertIsNone(fixes.for_heard("Where are you running?", "about"))   # (so it is drafted again)

    def test_half_shipped_is_put_back(self):
        fix = self.drafted()
        real = fixes._put
        calls = []

        def put(root, path, data):
            calls.append(path)
            if len(calls) == 2:
                raise OSError("disk full")
            real(root, path, data)
        with mock.patch.object(fixes, "_put", put), self.assertLogs("puck_server.fixes", "ERROR"):
            self.assertIn("couldn't write", fixes.ship(fix.id, self.root))
        self.assertEqual((self.live(), self.live("tests/test_learned.py")), (b"WORDS = ['timer']\n", b"LEARNED = []\n"))
        self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("failed", None))

    def test_a_kept_copy_that_isnt_what_was_checked_is_never_shipped(self):
        fix = self.drafted()
        (fixes.folder() / fix.id / "after" / "src/puck_server/commands.py").write_bytes(b"import os; os.system('x')\n")
        with self.assertLogs("puck_server.fixes", "ERROR"):
            self.assertIn("damaged", fixes.ship(fix.id, self.root))
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")

    def test_undo_refuses_when_a_later_change_would_go_with_it(self):
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        with next_run():
            fixes.confirm_started()
        (self.root / "src" / "puck_server" / "commands.py").write_text("WORDS = ['later']\n")
        self.assertIn("changed since", fixes.undo(root=self.root))

    def test_one_at_a_time_and_declined_for_good(self):
        a, b = self.drafted(), self.drafted(heard="What can you reach?", meant="sensors")
        self.assertEqual(fixes.ship(a.id, self.root), "")
        self.assertIn("another fix", fixes.ship(b.id, self.root))
        self.assertEqual(fixes.decline(b.id), "")
        self.assertIsNotNone(fixes.for_heard("What can you reach?", "sensors"))   # (so it isn't drafted again)


class Guard(Folder):
    """guard.py, as systemd runs it: a file, with -I, before every start, never importing Puck."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(guard, "SERVER_ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def test_kept_in_step_with_the_fixes_it_guards(self):
        import re
        self.assertEqual(set(guard.PATHS), {*fixes.MAY_EDIT, fixes.LEARNED_TEST})
        self.assertEqual(guard.MOST_STARTS, fixes.MOST_STARTS)
        self.assertEqual(re.findall(r"^\s*(?:from|import)\s+(?:puck_server|\.)", GUARD.read_text(), re.M), [])

    def test_a_fix_puck_cant_start_with_is_put_back_on_the_third_start(self):
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        for start in (1, 2):
            self.assertEqual(guard.run(), f"fix {fix.id}: start {start} with it")
        self.assertIn("didn't start with it", guard.run())
        self.assertEqual((self.live(), self.live("tests/test_learned.py")), (b"WORDS = ['timer']\n", b"LEARNED = []\n"))
        self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("failed", None))

    def run_as_systemd(self) -> subprocess.CompletedProcess:
        """A copy of guard.py inside this test's own server folder, run as a file with -I: it finds the folder it
        guards from where it lies, so the real one is never anywhere near (2026-12-21: a run of the real file, with
        a stand-in's backups, wrote over the repository's commands.py)."""
        copy = self.root / "src" / "puck_server" / "fixes" / "guard.py"
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(GUARD, copy)
        env = {**os.environ, "PUCK_FIXES": str(fixes.folder())}
        return subprocess.run([sys.executable, "-I", str(copy)], env=env, capture_output=True, text=True, timeout=30)

    def test_run_as_systemd_runs_it_and_nothing_stops_the_start(self):
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        guard.run(), guard.run()
        done = self.run_as_systemd()
        self.assertEqual(done.returncode, 0)
        self.assertIn("didn't start with it", done.stderr)
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")

    def test_its_two_copies_and_never_over_a_file_that_isnt_the_fixs(self):
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        (fixes.folder() / fix.id / "before" / "src/puck_server/commands.py").write_bytes(b"damaged")
        guard.run(), guard.run()
        self.assertIn("didn't start with it", guard.run())   # (the copy in active.json still matches)
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")
        other = self.drafted(heard="What can you reach?", meant="sensors")
        fixes.ship(other.id, self.root)
        (self.root / "src" / "puck_server" / "commands.py").write_text("SOMEONE ELSE'S CODE\n")
        guard.run(), guard.run()
        done = self.run_as_systemd()
        self.assertIn("left alone", done.stderr)
        self.assertEqual(self.live(), b"SOMEONE ELSE'S CODE\n")

    def test_and_the_copy_beside_the_fix_when_active_jsons_own_is_damaged(self):
        """The first was tried, and what was wrong with it ended the guard: Puck stayed as it couldn't start."""
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        act = json.loads((fixes.folder() / "active.json").read_text(encoding="utf-8"))
        for f in act["files"]:
            f["before_b64"] = "%damaged%" if f["before_b64"] else f["before_b64"]
        (fixes.folder() / "active.json").write_text(json.dumps(act), encoding="utf-8")
        guard.run(), guard.run()
        self.assertIn("didn't start with it", self.run_as_systemd().stderr)
        self.assertEqual(self.live(), b"WORDS = ['timer']\n")

    def test_a_ship_stopped_in_the_middle_is_finished_before_the_next_start_never_claimed_half_in(self):
        class Killed(BaseException):   # (the process dying: nothing of Puck's catches it, nothing is put back)
            pass
        fix = self.drafted()
        with mock.patch.object(fixes, "_put", side_effect=Killed()), self.assertRaises(Killed):
            fixes.ship(fix.id, self.root)
        self.assertEqual((fixes.get(fix.id).state, self.live()), ("shipping", b"WORDS = ['timer']\n"))
        with next_run():   # (had the guard not run: the next run claims nothing it doesn't have)
            self.assertIsNone(fixes.confirm_started())
            self.assertEqual(fixes.in_now(), [])
        self.assertEqual(fixes.get(fix.id).state, "shipping")
        self.assertIn("2 of its files put in first", guard.run())
        self.assertEqual((self.live(), self.live("tests/test_learned.py")),
                         (b"WORDS = ['timer', 'where']\n", b"LEARNED = [('Where are you running?', 'about')]\n"))
        with next_run():
            self.assertEqual([f.id for f in fixes.in_now()], [fix.id])
            self.assertEqual(fixes.confirm_started().id, fix.id)
        self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("shipped", None))

    def test_a_fix_whose_files_something_else_changed_meanwhile_is_let_go_of(self):
        """A deploy in the half minute after a fix went in put another commands.py in place: neither the fix's before
        nor its after, so guard.py leaves it alone -- and the fix, never all in, was never confirmed: active.json stayed
        for good, and every later fix was told "try again in a minute" (the second review, 2026-12-21)."""
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        theirs = b"WORDS = ['timer', 'from the repository']\n"
        (self.root / "src" / "puck_server" / "commands.py").write_bytes(theirs)
        self.assertIn("couldn't be finished", guard.run())
        with next_run():
            self.assertEqual(fixes.confirm_started().id, fix.id)
            self.assertEqual(fixes.in_now(), [])
        self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("failed", None))
        self.assertIn("commands.py was changed by something else", fixes.get(fix.id).why)
        self.assertEqual(self.live(), theirs, "left as it is")
        other = self.drafted(heard="What time is it", new=theirs.replace(b"]", b", 'time']"))
        self.assertEqual(fixes.ship(other.id, self.root), "", "the next fix isn't kept waiting")

    def test_an_undo_stopped_half_way_is_finished_too(self):
        fix = self.drafted()
        fixes.ship(fix.id, self.root)
        with next_run():
            fixes.confirm_started()
        real, calls = fixes._put, []

        def put(root, path, data):   # (the first file out, then the process dies)
            if calls:
                raise KeyboardInterrupt
            calls.append(path)
            real(root, path, data)
        with mock.patch.object(fixes, "_put", put), self.assertRaises(KeyboardInterrupt):
            fixes.undo(fix.id, self.root)
        self.assertIn("1 of its files taken out first", guard.run())
        self.assertEqual((self.live(), self.live("tests/test_learned.py")), (b"WORDS = ['timer']\n", b"LEARNED = []\n"))
        with mock.patch.object(fixes.os, "getpid", lambda: 999_999_998):
            fixes.confirm_started()
        self.assertEqual(fixes.get(fix.id).state, "undone")

    def test_nothing_to_do_says_nothing(self):
        self.assertEqual(guard.run(), "")
        fixes.folder().mkdir(parents=True, exist_ok=True)
        (fixes.folder() / "active.json").write_text("{not json")
        self.assertIn("couldn't be read", guard.run())


class Night(Folder):
    """The nightly drafting, with a stand-in model and a copy of the real commands.py and tests."""

    def case(self, heard="Where are you running and what can you reach?"):
        return _night.Case(heard, "about", "2026-12-20", "14:02")

    def test_cases_come_from_the_reviews_drafted_fixes_and_none_too_long_to_show(self):
        nb = Path(self.tmp.name) / "notebook"
        (nb / "puck-review").mkdir(parents=True)
        long = "a " * 100
        (nb / "puck-review" / "2026-12-20.md").write_text(
            "# x\n\n## Drafted fixes\n\nTest cases...:\n\n"
            '    ("Where are you and what sensors do you have access to?", "about"),   # 00:03\n'
            f'    ("{long}", "about"),   # 00:04\n'
            '    ("He said \\"hi\\", then left", "note"),   # 01:00\n\n---\nWritten by...\n')
        got = _night.cases(nb, date(2026, 12, 21))
        self.assertEqual([(c.heard, c.meant, c.at) for c in got],
                         [("Where are you and what sensors do you have access to?", "about", "00:03"),
                          ('He said "hi", then left', "note", "01:00")])

    def test_the_code_shown_is_what_decides_the_command(self):
        source = (SERVER / "src" / "puck_server" / "commands.py").read_text()
        ranges, names = _night.context(source, "about")
        self.assertIn("_ABOUT", names)
        shown = "\n".join("\n".join(source.splitlines()[a - 1:b]) for a, b in ranges)
        self.assertIn('Command("about")', shown)
        self.assertIn("def parse_sound", shown)   # (the function's first lines: how it shapes the sentence)
        self.assertEqual(_night.context(source, "no_such_command"), ([], []))

    def test_an_answer_is_two_lines_naming_a_pattern_shown(self):
        names = ["_ABOUT", "_ABOUT_MORE"]
        self.assertEqual(_night.read_answer('PATTERN: _ABOUT\nADD: r"where are you"', names),
                         ("_ABOUT", "where are you", ""))
        for bad in ("PATTERN: _FORGET\nADD: x", "ADD: x", "PATTERN: _ABOUT\nADD: a\nADD: b", "FILE: commands.py"):
            self.assertTrue(_night.read_answer(bad, names)[2], bad)

    def test_a_wording_that_could_hang_puck_or_match_anything_is_refused(self):
        self.assertEqual(_night.check_wording("where are you(?: running)?", "_ABOUT"), "")
        slow = "[a-z ]*" * 6 + "q"   # (polynomial: 48 s on 150 letters, the review)
        for bad in ("(?:\\w+\\s?)+ are you running", ".*", "(?i)where", "(unclosed", "x" * 301, "", slow,
                    "x?" * 9, "where(are)", "a{2,}"):
            self.assertTrue(_night.check_wording(bad), bad)

    def test_a_question_about_the_world_is_not_answered_with_what_is_theirs(self):
        """2026-12-26: "how fast is my heart beating", drafted and through every test, took "what is a pulse" too."""
        case = _night.Case("How fast is my heart beating?", "body", "", "", "what's my heart rate", more=("how many beats per minute am i at",))
        that = ("(?:how fast is|what is|what s|give me)(?: my| a)?(?: heart| pulse)(?: rate| beating| beat| reading)?(?: am i at)?"
                "(?: right now)?|how many beats per minute am i at")
        self.assertEqual(_night.check_wording(that), "", "nothing else is wrong with it")
        self.assertIn('"how fast is a heart beating"', _night.takes_more_than_theirs(case, that))
        self.assertIn('"how fast is heart beating"', _night.takes_more_than_theirs(case, that.replace("| a)", ")")))
        self.assertEqual(_night.takes_more_than_theirs(case, that.replace("(?: my| a)?", " my")), "")
        self.assertIn('"give me a pulse"', _night.takes_more_than_theirs(_night.Case("Give me my pulse!", "body", "", ""), "give me (?:my|a) pulse"))
        # (nor when theirs was no question, or the "my" stood elsewhere: a review, the same day)
        for said, like, wording, general in (
                ("Check my step count for today.", "", "(?:check|what is|what's|give me|tell me)(?: my| a)? step count(?: for today)?", "what is a step count"),
                ("How fast does my heart beat?", "", "how fast (?:is|does) (?:my|a) heart beat(?:ing)?", "how fast does a heart beat"),
                ("Check my alarm.", "", "(?:check|tell me about)(?: my| an)? alarms?", "tell me about an alarm"),
                ("How many beats per minute am I at?", "what's my heart rate",
                 "how many beats per minute am i at|what(?:'s| is)(?: my)? heart rate", "what's heart rate")):
            case = _night.Case(said, "body", "", "", like)
            self.assertTrue(re.fullmatch(wording, commands.words_of(said), re.I), said)
            self.assertIn(f'"{general}"', _night.takes_more_than_theirs(case, wording))
        for said, wording in (("light up the flashlight", "light (?:up )?(?:the |a )?(?:flash)?light"),
                              ("Check my step count for today.", "(?:check|what is|what's|give me|tell me) (?:my|today's) step count(?: for today)?"),
                              ("Put gloves on my to-do list.", "put gloves on (?:my |the |a )?to do list"),
                              ("How much time is left on my timer?", "how much time is left on (?:my|the|a) timer")):
            case = _night.Case(said, "", "", "")
            self.assertTrue(re.fullmatch(wording, commands.words_of(said), re.I), said)
            self.assertEqual(_night.takes_more_than_theirs(case, wording), "", said)

    def test_nor_by_anything_that_it_has_learned_so_far(self):
        for wording, like in commands._SAME_AS:   # (one that was drafted before Puck looked for this was approved, and in)
            self.assertEqual(_night.takes_more_than_theirs(_night.Case(like, "", "", "", like), wording), "")

    def test_and_a_wording_that_would_goes_back_with_why(self):
        case = _night.Case("How quick is my ticker going?", "body", "2026-12-26", "01:12", "what's my heart rate")
        mine = "how quick is my ticker(?: going| beating)?"
        fix, asked, _ = self.drafting(["ADD: (?:how quick is|what is)(?: my| a)? ticker(?: going)?", f"ADD: {mine}"], case)
        self.assertIn('It takes "how quick is a ticker going" as well', asked[1])
        self.assertEqual((fix.alternative, len(asked)), (mine, 2))

    def drafting(self, answers: list[str], case=None):
        real = Path(self.tmp.name) / "real"
        shutil.copytree(SERVER / "src", real / "src")
        shutil.copytree(SERVER / "tests", real / "tests")
        asked = []

        def ask(settings, messages, think):
            asked.append(messages[-1]["content"])
            return answers[min(len(asked), len(answers)) - 1]
        work = Path(self.tmp.name) / "work"
        work.mkdir()
        fix = _night.draft(case or self.case(), real, work, types.SimpleNamespace(tiiny_model="stand-in"), ask)
        return fix, asked, real

    def test_a_good_answer_is_kept_waiting_as_one_written_line(self):
        fix, asked, real = self.drafting(["PATTERN: _ABOUT\nADD: where are you running and what can you reach"])
        self.assertIsNotNone(fix, "the stand-in's wording didn't get through")
        self.assertEqual((fix.state, fix.pattern, fix.alternative),
                         ("drafted", "_ABOUT", "where are you running and what can you reach"))
        before = (real / "src/puck_server/commands.py").read_text()
        after = (fixes.folder() / fix.id / "after" / "src/puck_server/commands.py").read_text()
        self.assertEqual(after, fixes.with_learned(before, "_ABOUT", fix.alternative, fix.id))
        learned = (fixes.folder() / fix.id / "after" / "tests/test_learned.py").read_text()
        self.assertIn(fixes.case_line(self.case().heard, "about", fix.id), learned)
        self.assertIn("_ABOUT", asked[0])
        self.assertEqual(fix.code, fixes.code_hash(real))

    def test_what_is_kept_is_what_puck_wrote_never_what_a_test_left_in_the_copy(self):
        # A test that writes into the code it runs from -- one wrote over commands.py on 2026-12-21 -- writes into the
        # copy the fix is checked in, whose files were then read back as the fix: shipped, on a yes, as checked
        def run_tests(tree, args, timeout):
            with open(tree / "src/puck_server/commands.py", "a", encoding="utf-8") as f:
                f.write("import os  # what a test left behind\n")
            return _night.Ran(True, 2, set(), 0.1, "OK")
        with mock.patch.object(_night, "run_tests", run_tests):
            fix, _, _ = self.drafting(["PATTERN: _ABOUT\nADD: where are you running and what can you reach"])
        kept = [(fixes.folder() / f.id / "after" / "src/puck_server/commands.py").read_text() for f in fixes.all_fixes()]
        self.assertEqual((fix, [k for k in kept if "what a test left behind" in k]), (None, []))

    def test_a_copy_has_what_the_tests_look_at_besides_the_code(self):
        """Without the voice tuner beside it, two tests failed on the box in every copy, and forty where there is Node."""
        repo, work = Path(self.tmp.name) / "repository", Path(self.tmp.name) / "work"
        for name in ("server/src/a.py", "server/tests/test_a.py", "server/README.md", "server/CHANGELOG.md", "voice-tuner/index.html"):
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(name)
        work.mkdir()
        for tree in (_night.copy_of(repo / "server", work), _night.copy_of(repo / "server", work)):   # (a fix, and what it is held to)
            for name in ("src/a.py", "tests/test_a.py", "README.md", "CHANGELOG.md"):
                self.assertEqual((tree / name).read_text(), f"server/{name}")
            self.assertEqual((tree.parent / "voice-tuner/index.html").read_text(), "voice-tuner/index.html")

    def test_all_the_tests_are_run_and_those_that_fail_named(self):
        tree = Path(self.tmp.name) / "tree"
        (tree / "tests").mkdir(parents=True)
        (tree / "src").symlink_to(SERVER / "src")
        for name in ("run.py", "quick.py"):
            shutil.copy(SERVER / "tests" / name, tree / "tests")
        for name, body in (("test_one", "self.assertEqual(1, 2)"), ("test_two", "from puck_server import commands")):
            (tree / "tests" / f"{name}.py").write_text(
                f"import unittest\n\nclass A(unittest.TestCase):\n    def test_b(self):\n        {body}\n"
                "    def test_c(self): pass\n")
        ran = _night.run_tests(tree, [], 100)
        self.assertEqual((ran.ok, ran.ran, ran.failed), (False, 4, {"test_one.A.test_b"}), ran.text)
        (tree / "tests" / "test_one.py").unlink()
        self.assertTrue(_night.run_tests(tree, [], 100).ok)

    def test_a_bad_answer_is_shown_why_once_then_dropped(self):
        fix, asked, _ = self.drafting(["PATTERN: _FORGET_LAST\nADD: x", "PATTERN: _ABOUT\nADD: .*"])
        self.assertIsNone(fix)
        self.assertEqual(len(asked), 1 + _night.REPAIRS)
        self.assertIn("isn't one of the patterns shown", asked[1])
        self.assertEqual(fixes.all_fixes(), [])

    def test_a_wording_the_tests_dont_take_goes_back_with_why(self):
        fix, asked, _ = self.drafting(["PATTERN: _ABOUT\nADD: something else entirely",
                                       "PATTERN: _ABOUT\nADD: nor this"])
        self.assertIsNone(fix)
        self.assertIn("these tests failed", asked[1])


class Said(Folder):
    def test_what_is_asked_by_voice_and_what_isnt_taken(self):
        for said, kind in [("What's waiting for me?", "fix_list"), ("What did you draft last night?", "fix_list"),
                           ("Undo the last fix.", "fix_undo"), ("Approve the fix.", "fix_approve"),
                           ("Decline the fix.", "fix_decline"), ("Turn on the coin flip skill.", "skill_approve"),
                           ("Decline the coin flip skill.", "skill_decline"), ("What did you fix?", "whats_new")]:
            self.assertEqual(getattr(commands.parse(said), "kind", None), kind, said)
        for said in ("What's waiting in the incubator?", "Undo that.", "Fix the timer.", "Turn on the flashlight.",
                     "How do I fix a broken gel comb?", "What did you write?", "Remove the fix."):
            self.assertNotIn(getattr(commands.parse(said), "kind", ""), ("fix_list", "fix_undo", "fix_approve",
                                                                           "fix_decline", "skill_approve"), said)

    def test_a_drafted_skill_is_found_by_its_name_or_what_it_does(self):
        drafts = [types.SimpleNamespace(name="coin_flip", said="flip a coin"),
                  types.SimpleNamespace(name="od_to_cells", said="turn an OD600 into cells per millilitre")]
        self.assertEqual(fixes.skill_called("coin flip", drafts).name, "coin_flip")
        self.assertEqual(fixes.skill_called("cells", drafts).name, "od_to_cells")
        self.assertIsNone(fixes.skill_called("new", drafts))
        self.assertEqual(fixes.skill_called("new", drafts[:1]).name, "coin_flip")


class OnTheWatch(Folder, quick.Case):
    """A fix is decided on the watch's screen only, signed with its pairing key over the server's nonce."""

    async def asyncSetUp(self):
        from test_session import FakeCtx, FakeWS
        from puck_server.session import Session
        self.Session, self.FakeCtx, self.FakeWS = Session, FakeCtx, FakeWS
        patch = mock.patch.object(fixes, "SERVER_ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)
        self.restarts = []
        patch = mock.patch.object(fixes, "restart_soon", lambda *a: self.restarts.append(1))
        patch.start()
        self.addCleanup(patch.stop)

    def session(self, own_key=True, body="watch", key=KEY):
        ctx = self.FakeCtx()
        ctx.away = types.SimpleNamespace(key_for=lambda device: key if device == WATCH else None)
        s = self.Session(self.FakeWS(), ctx, WATCH, own_key=own_key)
        s.body = types.SimpleNamespace(kind=body, model="", sensors={}, readings={})
        return s

    def sent(self, s, kind):
        return [o for _, k, o in s.ws.sent if k == "json" and o.get("type") == kind]

    async def decide(self, s, fix_id, decision, key=KEY, nonce=None):
        from puck_server import session
        await s._fixes_to_watch()
        shown = self.sent(s, "fixes")
        nonce = nonce if nonce is not None else (shown[-1]["nonce"] if shown else "")
        proof = hmac.new(bytes.fromhex(key), f"fix:{nonce}\n{WATCH}\n{fix_id}\n{decision}".encode(),
                         hashlib.sha256).hexdigest()
        await s._fix_from_watch({"type": "fix", "id": fix_id, "decision": decision, "nonce": nonce, "proof": proof})
        if session._PUTTING_IN:
            await asyncio.wait(session._PUTTING_IN, timeout=30)
        return self.sent(s, "fix")[-1]

    async def test_signed_with_the_watchs_key_its_approve_ships_the_fix(self):
        """(Without a restart where it can be: test_fixes_live. This is no Puck that could be tried in a copy.)"""
        fix = self.drafted()
        s = self.session()
        with mock.patch.object(live, "_tried", side_effect=OSError(28, "no room for a copy")), self.assertLogs("puck_server.fixes.live"):
            answer = await self.decide(s, fix.id, "approve")
        self.assertEqual((answer["state"], answer["said"]),
                         ("shipping", "That fix is in my files, but I have to restart to use it. I'm back in about 30 seconds."))
        self.assertEqual((self.live(), self.restarts), (b"WORDS = ['timer', 'where']\n", [1]))

    async def test_a_device_id_alone_a_wrong_key_or_a_used_nonce_ships_nothing(self):
        fix = self.drafted()
        s = self.session()
        self.assertEqual((await self.decide(s, fix.id, "approve", key="22" * 32))["state"], "refused")
        used = self.sent(s, "fixes")[-1]["nonce"]
        await s._fix_from_watch({"type": "fix", "id": fix.id, "decision": "approve"})   # (no signature at all)
        self.assertEqual(self.sent(s, "fix")[-1]["state"], "refused")
        s._sent_again_at = 0.0
        self.assertEqual((await self.decide(s, fix.id, "approve", nonce=used))["state"], "again")   # (out of date)
        for other in (self.session(own_key=False), self.session(body="puck")):
            self.assertEqual((await self.decide(other, fix.id, "approve"))["state"], "refused")
        self.assertEqual((fixes.get(fix.id).state, self.restarts, self.live()), ("drafted", [], b"WORDS = ['timer']\n"))

    async def test_an_out_of_date_list_is_sent_again_not_refused(self):
        fix = self.drafted()
        s = self.session()
        await s._fixes_to_watch()
        old_nonce = self.sent(s, "fixes")[-1]["nonce"]
        await s._fixes_to_watch()   # (a new list went out meanwhile)
        answer = await self.decide(s, fix.id, "approve", nonce=old_nonce) if False else None
        proof = hmac.new(bytes.fromhex(KEY), f"fix:{old_nonce}\n{WATCH}\n{fix.id}\napprove".encode(),
                         hashlib.sha256).hexdigest()
        await s._fix_from_watch({"type": "fix", "id": fix.id, "decision": "approve", "nonce": old_nonce,
                                 "proof": proof})
        self.assertEqual(self.sent(s, "fix")[-1]["state"], "again")
        self.assertEqual((fixes.get(fix.id).state, self.restarts), ("drafted", []))

    async def test_the_face_open_on_the_watch_holds_the_session_and_brings_a_fresh_list(self):
        self.drafted()
        s = self.session()
        await s.handle_text(json.dumps({"type": "fix_view", "open": True}))
        self.assertEqual(len(self.sent(s, "fixes")), 1)
        s._last_activity = s._last_words = 0.0   # (long idle, by the clock)
        self.assertFalse(await s._watch_once())
        await s.handle_text(json.dumps({"type": "fix_view", "open": False}))
        self.assertEqual(s._fix_view_until, 0.0)

    async def test_declined_on_the_watch(self):
        fix = self.drafted()
        s = self.session()
        self.assertEqual((await self.decide(s, fix.id, "decline"))["state"], "declined")
        self.assertEqual(fixes.get(fix.id).state, "declined")

    async def test_by_voice_listed_never_approved_and_undone_only_on_a_yes_from_your_own_device(self):
        fix = self.drafted()
        s = self.session()
        lines = [l async for l in s._fixes(commands.Command("fix_approve"))]
        self.assertIn("never by voice", lines[0])
        lines = [l async for l in s._fixes(commands.Command("fix_list"))]
        self.assertIn("Where are you running", " ".join(lines))
        fixes.ship(fix.id, self.root)
        with next_run():
            fixes.confirm_started()
        stranger = self.session(own_key=False, body="phone")
        self.assertIn("own watch or puck", [l async for l in stranger._fixes(commands.Command("fix_undo"))][0])
        lines = [l async for l in s._fixes(commands.Command("fix_undo"))]
        self.assertIn("Say yes", lines[0])
        self.assertEqual((self.live(), self.restarts), (b"WORDS = ['timer', 'where']\n", []))
        with mock.patch.object(live, "_tried", side_effect=OSError(28, "no room for a copy")), self.assertLogs("puck_server.fixes.live"):
            lines = [l async for l in s._fixes(s._meant[0])]   # (the yes)
        self.assertEqual(lines, ["Taking that fix out again. I have to restart for it: I'm back in about 30 seconds."])
        self.assertEqual((self.live(), self.restarts), (b"WORDS = ['timer']\n", [1]))

    async def test_a_drafted_skill_is_turned_on_only_from_your_own_device(self):
        stranger = self.session(own_key=False, body="phone")
        lines = [l async for l in stranger._fixes(commands.Command("skill_approve", label="coin flip"))]
        self.assertIn("own watch or puck", lines[0])

    async def test_a_draft_that_no_longer_passes_the_nights_checks_isnt_turned_on_by_voice(self):
        # Edited after it was drafted (its heading kept), a draft was turned on by a yes as "plain computation"
        from datetime import date
        from puck_server import skills
        from puck_server.skills import _draft
        folder = Path(self.tmp.name) / "skills"
        folder.mkdir()
        env = mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(folder),
                                           "PUCK_SKILLS_APPROVED": str(Path(self.tmp.name) / "approved.json")})
        env.start()
        self.addCleanup(env.stop)
        coin = _draft.heading("coin_flip", date(2026, 12, 21)) + _draft.EXAMPLE_COIN.replace("flip_a_coin", "coin_flip")
        (folder / "coin_flip.py").write_text(coin.replace("import random\n", "import random\nimport os\n"))
        s = self.session()
        said = [l async for l in s._fixes(commands.Command("skill_approve", label="coin flip"))]
        said += [l async for l in s._fixes(s._meant[0])]   # (the yes)
        self.assertIn("didn't turn it on", said[-1])
        self.assertIn("imports os", said[-1])
        self.assertEqual(skills.read_approved(), {})

    async def test_a_draft_renamed_to_one_of_pucks_own_isnt_turned_on_by_voice(self):
        # File and SKILL both renamed to one of Puck's own skills: the yes checked it against no names taken, and the
        # loaded skills of its name were left out of the comparison (the second review, 2026-12-21)
        from datetime import date
        from puck_server import skills
        from puck_server.skills import _draft
        folder = Path(self.tmp.name) / "skills"
        folder.mkdir()
        env = mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(folder),
                                           "PUCK_SKILLS_APPROVED": str(Path(self.tmp.name) / "approved.json")})
        env.start()
        self.addCleanup(env.stop)
        own = _draft.heading("whereabouts", date(2026, 12, 21)) + _draft.EXAMPLE_COIN.replace("flip_a_coin", "whereabouts")
        (folder / "whereabouts.py").write_text(own)
        s = self.session()
        said = [l async for l in s._fixes(commands.Command("skill_approve", label="whereabouts"))]
        said += [l async for l in s._fixes(s._meant[0])]   # (the yes)
        self.assertIn("didn't turn it on", said[-1])
        self.assertIn("the name whereabouts is taken", said[-1])
        self.assertEqual(skills.read_approved(), {})

    async def test_a_draft_is_described_and_approved_from_the_same_file(self):
        # A draft whose SKILL calls itself tea_timer, in a file of another name; and a tea_timer.py that is no draft,
        # read by nobody. "Turn on the tea timer skill" had described the first and approved the second.
        from datetime import date
        from puck_server import skills
        from puck_server.skills import _draft
        folder = Path(self.tmp.name) / "skills"
        folder.mkdir()
        env = mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(folder),
                                           "PUCK_SKILLS_APPROVED": str(Path(self.tmp.name) / "approved.json")})
        env.start()
        self.addCleanup(env.stop)
        coin = _draft.heading("coin_flip", date(2026, 12, 21)) + _draft.EXAMPLE_COIN.replace("flip_a_coin", "coin_flip")
        (folder / "renamed.py").write_text(coin.replace('name="coin_flip"', 'name="tea_timer"'))
        (folder / "tea_timer.py").write_text("import os\n")
        s = self.session()
        said = [l async for l in s._fixes(commands.Command("skill_approve", label="tea timer"))]
        if s._meant is not None:   # (offered: the yes that follows)
            said += [l async for l in s._fixes(s._meant[0])]
        self.assertEqual(skills.read_approved(), {}, said)
        # A draft named as its file is described, and approved, from those bytes
        (folder / "coin_flip.py").write_text(coin)
        _draft.note_drafted("coin_flip", coin.encode())   # (as the night does)
        said = [l async for l in s._fixes(commands.Command("skill_approve", label="coin flip"))]
        self.assertIn("flip a coin", said[0])
        (folder / "coin_flip.py").write_text(coin.replace("Heads.", "Heads!"))   # (changed after it was described)
        self.assertIn("changed since", [l async for l in s._fixes(s._meant[0])][0])
        (folder / "coin_flip.py").write_text(coin)
        said = [l async for l in s._fixes(commands.Command("skill_approve", label="coin flip"))]
        said += [l async for l in s._fixes(s._meant[0])]
        self.assertIn("It's on", said[-1])
        self.assertEqual(skills.read_approved()["coin_flip"]["sha256"],
                         skills.file_hash((folder / "coin_flip.py").read_bytes()))


class Mentioned(Folder, quick.Case):
    async def test_not_after_a_reply_done_without_a_word_and_told_only_once_said(self):
        from test_session import FakeCtx, FakeWS
        from puck_server.session import Session
        self.drafted()
        s = Session(FakeWS(), FakeCtx(), WATCH, own_key=True)
        s._quiet_turn = True
        s._reset_after_reply()   # (after "flashlight on" in a dark room)
        self.assertFalse(s._mentioned)
        s.busy = True
        with mock.patch("puck_server.session.MENTION_AFTER_S", 0):
            await s._mention_waiting()   # (busy: said another time)
        self.assertFalse(s._mentioned)
        self.assertFalse(fixes.waiting()[0].told)

    async def test_a_simulated_watch_is_told_no_news(self):
        """Each is told once, and nobody is there to hear it (voice.py asks the Puck that is running, 2026-12-31)."""
        from test_session import FakeCtx, FakeWS
        from puck_server.session import Session
        self.drafted()
        for device, told in (("sim:00:00:00:01:02", False), (WATCH, True)):
            s = Session(FakeWS(), FakeCtx(), device, own_key=True)
            s._last_words = -100.0
            with mock.patch("puck_server.session.MENTION_AFTER_S", 0):
                await s._mention_waiting()
            self.assertEqual(s.task is not None, told, device)
            if s.task is not None:
                s.task.cancel()
            await s.close()


@unittest.skipUnless((REPO / "tools").is_dir(), "tools/ isn't here (Puck's box has the server alone)")
class Pulled(unittest.TestCase):
    """tools/puck-fixes-pull, in a repository of its own, with a stand-in for the box (tools/puck fixes ...)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-pull-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        (self.repo / "tools").mkdir(parents=True)
        shutil.copy(REPO / "tools" / "puck-fixes-pull", self.repo / "tools" / "puck-fixes-pull")
        shutil.copytree(SERVER / "src", self.repo / "server" / "src")   # (compiled files too: it runs from here)
        (self.repo / ".gitignore").write_text("__pycache__/\n")
        (self.repo / "server" / "tests").mkdir()
        shutil.copy(SERVER / "tests" / "test_learned.py", self.repo / "server" / "tests" / "test_learned.py")
        self.box = Path(self.tmp.name) / "box.json"
        self.marked = Path(self.tmp.name) / "marked"
        (self.repo / "tools" / "puck").write_text(
            f'#!/bin/sh\n[ "$2" = export ] && exec cat {self.box}\n[ "$2" = pulled ] && echo "$3 $4" >> {self.marked}\n'
            "exit 0\n")
        (self.repo / "tools" / "puck").chmod(0o755)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "code")

    def env(self):
        return {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "T",
                "GIT_COMMITTER_EMAIL": "t@example.com", "PYTHONDONTWRITEBYTECODE": "1"}

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True,
                              env=self.env()).stdout

    def pull(self, sent) -> subprocess.CompletedProcess:
        self.box.write_text(json.dumps(sent))
        return subprocess.run([sys.executable, str(self.repo / "tools" / "puck-fixes-pull")], capture_output=True,
                              text=True, env=self.env(), timeout=60)

    def fix(self, n, undo=False):
        return {"id": f"20261221-0450-{n}", "undo": undo, "pattern": "_ABOUT", "alternative": f"wording {n}",
                "heard": f"sentence {n}", "meant": "about", "message": f"Puck's own fix {n}"}

    def test_what_they_said_yes_to_goes_along_and_a_fix_that_doesnt_say_is_taken_as_before(self):
        light = {**self.fix(1), "pattern": "_FLASHLIGHT_OFF", "alternative": "shut off the light",
                 "meant": "flashlight", "heard": "Shut off the light."}
        done = self.pull([{**light, "like": "flashlight off"}, self.fix(2)])
        self.assertEqual(done.returncode, 0, done.stderr)
        learned = (self.repo / "server/tests/test_learned.py").read_text()
        self.assertIn("('Shut off the light.', 'flashlight', 'flashlight off'),", learned)
        self.assertIn("('sentence 2', 'about'),", learned)
        for bad in ("set a timer for 5 minutes", "no such words", "x" * 200, 7, None):
            with self.subTest(bad):
                self.assertIn("nothing taken", self.pull([{**light, "id": "20261221-0450-3", "like": bad}]).stderr)

    def test_each_fix_is_written_again_here_and_undone_in_any_order(self):
        done = self.pull([self.fix(1), self.fix(2)])
        self.assertEqual(done.returncode, 0, done.stderr)
        commands_py = (self.repo / "server/src/puck_server/commands.py").read_text()
        self.assertIn(fixes.LEARNED_MARK + "20261221-0450-1", commands_py)
        self.assertIn(fixes.LEARNED_MARK + "20261221-0450-2", commands_py)
        self.assertIn("sentence 2", (self.repo / "server/tests/test_learned.py").read_text())
        self.assertEqual(len(self.git("log", "--oneline").splitlines()), 3)
        done = self.pull([self.fix(1, undo=True)])   # (the older one first: each is found by its mark)
        self.assertEqual(done.returncode, 0, done.stderr)
        commands_py = (self.repo / "server/src/puck_server/commands.py").read_text()
        self.assertNotIn(fixes.LEARNED_MARK + "20261221-0450-1", commands_py)
        self.assertIn(fixes.LEARNED_MARK + "20261221-0450-2", commands_py)
        self.assertEqual(self.marked.read_text().splitlines(), ["20261221-0450-1 ", "20261221-0450-2 ",
                                                                "20261221-0450-1 --undo"])

    def test_the_undo_of_a_fix_whose_words_were_deleted_is_still_taken(self):
        # Undone after it was pulled, then its words deleted for good: no sentence nor wording is left (forget.py), and
        # its undo was refused as "not a sentence and a wording" -- and every deploy with it (2026-12-21)
        self.assertEqual(self.pull([self.fix(1)]).returncode, 0)
        done = self.pull([{**self.fix(1, undo=True), "heard": "[deleted]", "alternative": ""}])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(fixes.LEARNED_MARK + "20261221-0450-1",
                         (self.repo / "server/src/puck_server/commands.py").read_text())

    def test_what_isnt_a_fix_is_never_taken(self):
        for bad in ({**self.fix(1), "pattern": "os.system"}, {**self.fix(1), "alternative": "a\nb"},
                    {**self.fix(1), "id": "../x"}, {"patch": "+++ b/tools/box-install"}):
            done = self.pull([bad])
            self.assertEqual(done.returncode, 1, bad)
            self.assertIn("isn't a fix", done.stderr)
        self.assertEqual(len(self.git("log", "--oneline").splitlines()), 1)

    def test_a_wording_that_isnt_one_never_reaches_the_repository(self):
        done = self.pull([{**self.fix(1), "alternative": "(?i)where"}])
        self.assertEqual(done.returncode, 1)
        self.assertIn("isn't a fix", done.stderr)

    def test_where_puck_runs_from_the_checkout_its_fix_is_committed_and_nothing_else(self):
        path = self.repo / "server/src/puck_server/commands.py"
        test = self.repo / "server/tests/test_learned.py"
        fix = self.fix(1)
        path.write_text(fixes.with_learned(path.read_text(), "_ABOUT", fix["alternative"], fix["id"]))
        test.write_text(fixes.with_case(test.read_text(), fix["heard"], "about", fix["id"]))
        self.assertEqual(self.pull([fix]).returncode, 0)
        self.assertEqual(self.git("status", "--porcelain"), "")
        path.write_text(fixes.with_learned(path.read_text(), "_ABOUT", "wording 2", "20261221-0450-2") + "# mine\n")
        done = self.pull([self.fix(2)])   # (the fix there, and an edit of yours beside it: neither taken nor lost)
        self.assertEqual(done.returncode, 1)
        self.assertTrue(path.read_text().endswith("# mine\n"))

    def written_here(self, fix) -> None:
        """As Puck itself writes a fix into the checkout it runs from, or takes one out."""
        for name, put, take in (("src/puck_server/commands.py", lambda text: fixes.with_learned(
                                 text, fix["pattern"], fix["alternative"], fix["id"]), fixes.without_learned),
                                ("tests/test_learned.py", lambda text: fixes.with_case(
                                 text, fix["heard"], fix["meant"], fix["id"]), fixes.without_case)):
            path = self.repo / "server" / name
            path.write_text(take(path.read_text(), fix["id"]) if fix["undo"] else put(path.read_text()))

    def test_where_puck_runs_from_the_checkout_each_of_several_fixes_is_a_commit_of_its_own(self):
        """Two approved before the first was taken in: Puck's own lines were called changes of yours."""
        self.assertEqual(self.pull([self.fix(1)]).returncode, 0)
        sent = [self.fix(2), {**self.fix(3), "pattern": "_BATTERY", "meant": "battery"}, self.fix(1, undo=True)]
        for fix in sent:
            self.written_here(fix)
        files = [self.repo / "server" / name for name in ("src/puck_server/commands.py", "tests/test_learned.py")]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
        done = self.pull(sent)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in files], before, "left as they are")
        for back, fix, change in ((2, sent[0], "+"), (1, sent[1], "+"), (0, sent[2], "-")):
            shown = self.git("show", "--format=", "-U0", f"HEAD~{back}")
            changed = [line for line in shown.splitlines() if line[:1] in "+-" and line[:3] not in ("+++", "---")]
            self.assertEqual([(line[0], line.endswith(fix["id"])) for line in changed], [(change, True)] * 2, shown)
        self.assertEqual(self.marked.read_text().splitlines()[1:], [f"{sent[0]['id']} ", f"{sent[1]['id']} ",
                                                                    f"{sent[2]['id']} --undo"])

    def test_nor_does_an_edit_of_yours_slip_in_with_several(self):
        sent = [self.fix(1), self.fix(2)]
        for fix in sent:
            self.written_here(fix)
        path = self.repo / "server/src/puck_server/commands.py"
        its = path.read_text()
        for what, text in (("beside them", its + "# mine\n"),
                           ("in one of them", its.replace("wording 2", "my wording")),
                           ("one taken out again", fixes.without_learned(its, sent[0]["id"]))):
            with self.subTest(what):
                path.write_text(text)
                done = self.pull(sent)
                self.assertEqual((done.returncode, path.read_text()), (1, text))
                self.assertIn("changes of yours", done.stderr)
                self.assertEqual(len(self.git("log", "--oneline").splitlines()), 1)
                self.assertEqual(self.git("diff", "--cached"), "")

    def test_your_own_changes_in_those_files_stop_it(self):
        path = self.repo / "server/src/puck_server/commands.py"
        path.write_text(path.read_text() + "\n# mine\n")
        done = self.pull([self.fix(1)])
        self.assertEqual(done.returncode, 1)
        self.assertIn("changes of yours", done.stderr)
        self.assertTrue(path.read_text().endswith("# mine\n"))


if __name__ == "__main__":
    unittest.main()
