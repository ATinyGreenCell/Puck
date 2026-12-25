"""A fix to Puck's own code is offered only while a yes puts it in. On 2026-12-25 at 13:32 Puck said that two were waiting on
the watch and passed all its tests. Four versions of its code had gone in since the night they were checked, so a yes to
each was turned down. And without any of those, only one of the two could have gone in: the first changes the very file the
second was checked against. So one that Puck's code has changed under isn't offered, and is checked again soon after Puck
has started with that code, not in the next night."""

import asyncio
import os
import shutil
import sys
import types
import unittest
from unittest import mock

from puck_server import app, commands, dash, fixes, machines
from puck_server.fixes import _night

import quick
import test_audit_blind_selfchange as selfchange
import test_fixes
from test_session import FakeCtx, FakeWS

OTHER = "src/puck_server/other.py"


def went_in(fix: fixes.Fix) -> str:
    """A yes on the watch, and Puck, restarted, is up with it: '' or why it was turned down."""
    if not (why := fixes.ship(fix.id)):
        with test_fixes.next_run():
            fixes.confirm_started()
    return why


class Offered(test_fixes.Folder, quick.Case):
    def session(self):
        from puck_server.session import Session
        ctx = FakeCtx()
        ctx.away = types.SimpleNamespace(key_for=lambda device: test_fixes.KEY)
        s = Session(FakeWS(), ctx, test_fixes.WATCH, own_key=True)
        s.body = types.SimpleNamespace(kind="watch", model="", sensors={}, readings={})
        return s

    async def on_the_watch(self, s) -> list[str]:
        await s._fixes_to_watch()
        return [f["id"] for f in [o for _, k, o in s.ws.sent if k == "json" and o.get("type") == "fixes"][-1]["fixes"]]

    async def said(self, s, kind: str) -> str:
        return " ".join([line async for line in s._fixes(commands.Command(kind))])

    async def test_one_that_pucks_code_has_changed_under_is_offered_nowhere(self):
        fix, s = self.drafted(), self.session()
        self.assertEqual((await self.on_the_watch(s), [f.id for f in fixes.untold()]), ([fix.id], [fix.id]))
        (self.root / OTHER).write_text("X = 2\n")   # (a deploy)
        self.assertEqual((await self.on_the_watch(s), fixes.untold(), dash._counts()["fixes_waiting"]), ([], [], 0))
        for kind in ("fix_list", "fix_approve"):
            said = await self.said(s, kind)
            self.assertIn("I drafted a fix, but my code has changed since", said)
            for wrong in ("Nothing is waiting", "no fix waiting", "Approve", "this watch"):
                self.assertNotIn(wrong, said, kind)
        self.assertEqual([(f.id, f.told) for f in fixes.waiting()], [(fix.id, False)], "still news, once it can go in")

    async def test_nor_is_the_second_of_two_once_the_first_is_in(self):
        first, second = self.drafted(), self.drafted("Where is it that you run?")
        s = self.session()
        self.assertEqual(await self.on_the_watch(s), [first.id, second.id])
        self.assertEqual(fixes.ship(first.id), "")
        self.assertEqual(await self.on_the_watch(s), [], "nor while the first goes in")
        with test_fixes.next_run():
            fixes.confirm_started()
        self.assertEqual((fixes.get(first.id).state, await self.on_the_watch(s)), ("shipped", []))

    async def test_a_yes_to_one_of_two_says_what_becomes_of_the_other(self):
        """It went from the watch without a word."""
        for beside, words in ((0, []), (1, ["The other one comes back to your watch once it has passed my tests with this one in."]),
                              (2, ["The other 2 come back to your watch once they have passed my tests with this one in."])):
            (self.root / "src/puck_server/commands.py").write_text("WORDS = ['timer']\n")
            (self.root / "tests/test_learned.py").write_text("LEARNED = []\n")
            with self.subTest(beside), mock.patch.dict(os.environ, {"PUCK_FIXES": f"{self.tmp.name}/beside-{beside}"}):
                fix, *others = [self.drafted(f"Where is it that you run, {n}?") for n in range(1 + beside)]
                fixes.mark_told([fix, *others])
                s, said, restarts = self.session(), [], []
                s._speak_up = lambda lines: said.extend(lines) or asyncio.sleep(0)
                await self.on_the_watch(s)
                with mock.patch.object(fixes, "restart_soon", restarts.append), \
                        mock.patch.object(type(s), "_fix_proof_ok", lambda *a: True):
                    await s._fix_from_watch({"type": "fix", "id": fix.id, "decision": "approve"})
                await asyncio.sleep(1)
                self.assertEqual(said, ["Putting the fix in: back in a few seconds.", *words])
                self.assertEqual(restarts, [10.0 if beside else fixes.RESTART_AFTER_S], "time enough to say it")
                self.assertEqual({f.told for f in fixes.waiting()}, {False} if beside else set(), "news, once they are back")
                self.assertEqual({f.id for f in fixes.waiting()}, {f.id for f in others})

    async def test_those_that_still_fit_are_said_beside_it(self):
        old = self.drafted()
        (self.root / OTHER).write_text("X = 2\n")
        new, s = self.drafted("Where is it that you run?"), self.session()
        said = await self.said(s, "fix_list")
        self.assertIn("Where is it that you run", said)
        self.assertIn("tap Approve or Decline", said)
        self.assertIn("I drafted another fix, but my code has changed since", said)
        self.assertEqual({f.id: f.told for f in fixes.waiting()}, {old.id: False, new.id: True})

    async def test_but_it_can_be_declined_all_the_same(self):
        fix, s = self.drafted(), self.session()
        (self.root / OTHER).write_text("X = 2\n")
        self.assertIn("Say yes", await self.said(s, "fix_decline"))
        [line async for line in s._fixes(s._meant[0])]
        self.assertEqual(fixes.get(fix.id).state, "declined")

    async def test_the_dashboard_doesnt_say_it_waits_on_the_watch(self):
        self.drafted()
        self.assertEqual([f["fits"] for f in (await dash.fixes_list(None, None))["fixes"]], [True])
        (self.root / OTHER).write_text("X = 2\n")
        self.assertEqual([f["fits"] for f in (await dash.fixes_list(None, None))["fixes"]], [False])


class CheckedAgain(selfchange.Nights):
    """Soon after Puck has started with other code, with the wording each had."""

    LIGHT, POWER = "Put the screen back to normal.", "Give me the power level."
    WORDING = {LIGHT: "PATTERN: _BLACKOUT_OFF\nADD: put the screen back to normal",
               POWER: "PATTERN: _BATTERY\nADD: give me (?:the|your) power level"}

    def setUp(self):
        super().setUp()
        self.tree = self.root / "server"
        shutil.copytree(selfchange.puck(), self.tree)
        here = mock.patch.object(fixes, "SERVER_ROOT", self.tree)
        here.start()
        self.addCleanup(here.stop)
        # What a sentence is in the copy is asked of a process of its own, which reads all of Puck anew, a second each time:
        # in test_so_both_of_two_can_go_in, and here it is known.
        kinds = {self.LIGHT: "screen_mode", self.POWER: "battery"}
        self.really = _night.parsed_there
        known = mock.patch.object(_night, "parsed_there", lambda tree, said: [
            (kinds[s], fixes.does(kinds[s]), "") if s in kinds else None for s in said])
        known.start()
        self.addCleanup(known.stop)
        self.reported("2026-12-24", f'("{self.LIGHT}", "screen_mode"),   # 17:10', f'("{self.POWER}", "battery"),   # 17:20')
        self.assertEqual(self.tonight("2026-12-25", self.WORDING.get)[1], [self.LIGHT, self.POWER])
        self.light, self.power = fixes.waiting()

    def a_deploy(self, n: int = 1) -> None:
        with open(self.tree / "src" / "puck_server" / "session.py", "a", encoding="utf-8") as f:
            f.write(f"# (another version: {n})\n")

    def again(self, **how) -> list[str]:
        def model(*args):
            raise AssertionError("the model was asked")
        return [f.heard for f in _night.again(self.tree, **{"settings": types.SimpleNamespace(tiiny_model="m"),
                                                            "whole_suite": False, "ask": model, **how})]

    def ready(self) -> list[str]:
        return [f.heard for f in fixes.ready()]

    def test_after_a_deploy_each_is_ready_again_and_goes_in(self):
        self.a_deploy()
        self.assertEqual(self.ready(), [])
        self.assertEqual(self.again(), [self.LIGHT, self.POWER])
        self.assertEqual((self.ready(), len(fixes.waiting())), ([self.LIGHT, self.POWER], 2), "in the place of the old ones")
        self.assertEqual(went_in(fixes.ready()[0]), "")

    def test_so_both_of_two_can_go_in(self):
        """The first one in put the second out of date, always: a yes to it was turned down until the next night."""
        self.assertEqual(went_in(self.light), "")
        with mock.patch.object(_night, "parsed_there", self.really):
            self.assertEqual((self.ready(), self.again()), ([], [self.POWER]))
        self.assertEqual([f.heard for f in fixes.untold()], [self.POWER])
        self.assertEqual(went_in(fixes.ready()[0]), "")
        self.assertEqual((fixes.waiting(), self.again()), ([], []))

    def test_one_you_said_yes_to_too_late_is_news_again(self):
        fixes.mark_told([self.light, self.power])
        self.a_deploy()
        self.assertIn("My code changed", went_in(self.power))
        self.again()
        self.assertEqual([f.heard for f in fixes.untold()], [self.POWER])

    def test_no_other_wording_is_asked_for_and_one_that_no_longer_passes_is_left_for_the_night(self):
        self.a_deploy()
        with mock.patch.object(_night, "run_tests", lambda *a: _night.Ran(False, 1, {"test_x"}, 0.1, "")):
            self.assertEqual(self.again(), [])
        self.assertEqual(([f.state for f in fixes.waiting()], _night._tried()), (["drafted"] * 2, {}), "not one try the less")
        self.assertEqual(self.tonight("2026-12-26"), ([], [self.LIGHT, self.POWER]))

    def test_what_was_said_lately_and_it_takes_too_is_judged_as_in_the_night(self):
        """The most useful wordings are those that take what really was said, and went to the model: whether that asks for the
        same is the model's to say. Not asked again, just these were never ready before the next night."""
        lately, like = "Tell me the power level.", "How's your battery?"
        fixes.decline(self.light.id)
        fix = fixes.get(self.power.id)
        fix.pattern, fix.like, fix.alternative = fixes.SAME_AS, like, "(?:give|tell) me the power level"
        fixes.save(fix)
        self.a_deploy()
        judged, talked_over = [], [True]

        def plainly(of, said, ask):
            if talked_over:
                talked_over.pop()
                raise _night.talking.GaveWay
            judged.append((of, said))
            return said
        there = lambda tree, said: [("battery", fixes.does("battery"), "") if s in (self.POWER, lately, like) else None for s in said]
        with mock.patch.object(_night, "for_the_model", lambda: [lately]), mock.patch.object(_night, "parsed_there", there):
            with mock.patch.object(_night._practice, "plainly", lambda *a: []):
                self.assertEqual(self.again(), [], "it asks for something else")
            with mock.patch.object(_night._practice, "plainly", plainly):
                self.assertEqual(self.again(), [self.POWER])
        self.assertEqual((judged, talked_over), ([(like, [lately])], []), "asked once more after giving way")
        self.assertEqual(fixes.ready()[0].alternative, "(?:give|tell) me the power level")

    def test_checked_twice_at_once_it_is_one_fix_still(self):
        """Puck starting, while the night's run or an earlier check is at the same fix."""
        self.a_deploy()
        within = []

        def tests(*args):
            if not within:
                within.append(True)
                within.extend(self.again())
            return _night.Ran(True, 1, set(), 0.1, "")
        with mock.patch.object(_night, "run_tests", tests):
            self.again()
        self.assertEqual(within[1:], [self.LIGHT, self.POWER])
        self.assertEqual(sorted(f.heard for f in fixes.waiting()), sorted([self.LIGHT, self.POWER]), "one for each")

    def test_what_it_takes_and_what_it_was_drafted_for_are_still_said(self):
        """The other ways to say it are in the wording, not in the case: checked again, they were no longer mentioned."""
        f = fixes.get(self.power.id)
        f.does, f.checks = f"{f.does}, also said in 6 other ways", {**f.checks, "from": "practice", "ways": 7}
        fixes.save(f)
        self.a_deploy()
        self.again()
        new = next(x for x in fixes.waiting() if x.heard == self.POWER)
        self.assertNotEqual(new.id, f.id)
        self.assertEqual((new.does, new.checks["from"], new.checks["ways"]), (f.does, "practice", 7))

    def test_one_puck_understands_by_now_is_over(self):
        self.a_deploy()
        with mock.patch.object(_night, "still_open", lambda case: case.heard != self.POWER):
            self.assertEqual(self.again(), [self.LIGHT])
        self.assertEqual((self.ready(), fixes.get(self.power.id).state), ([self.LIGHT], "stale"))

    def test_nor_is_one_you_said_yes_to_too_late_looked_at_at_every_start_then(self):
        """Two that Puck had learned meanwhile stood on the dashboard as "changed after it was checked", and each start had a
        process of its own look at them."""
        self.a_deploy()
        self.assertIn("My code changed", went_in(self.power))
        with mock.patch.object(_night, "still_open", lambda case: False):
            self.assertEqual(self.again(), [])
        self.assertEqual([(f.state, f.why) for f in fixes.all_fixes()], [("stale", fixes.NO_NEED)] * 2)
        self.assertEqual(fixes.to_check_again(), [])

    def test_one_that_still_fits_is_left_alone_and_nothing_is_done_standing_down_or_without_tests(self):
        self.assertEqual(self.again(), [])
        self.a_deploy()
        with mock.patch.object(machines, "standing_down", lambda: True):
            self.assertEqual(self.again(), [])
        shutil.rmtree(self.tree / "tests")
        self.assertEqual(self.again(), [])
        self.assertEqual({f.id for f in fixes.waiting()}, {self.light.id, self.power.id})

    def test_it_waits_until_nobody_is_talking_and_gives_up_when_somebody_goes_on(self):
        self.a_deploy()
        with mock.patch.object(_night.talking, "wait_until_quiet", lambda *a: False):
            self.assertEqual(self.again(), [])
        self.assertEqual(self.again(), [self.LIGHT, self.POWER])

    def test_the_untouched_copy_is_run_only_when_there_is_a_failure_to_judge(self):
        """All its tests pass with the fix: what an untouched copy fails is no question, and was a minute for nothing."""
        self.a_deploy()
        for failing, runs in ((set(), 2), ({"test_x"}, 3)):
            whole = []

            def tests(tree, files, timeout):
                if files:
                    return _night.Ran(True, 1, set(), 0.1, "")
                whole.append(tree)
                return _night.Ran(not failing, 9, set(failing), 0.1, "")
            with self.subTest(failing), mock.patch.object(_night, "run_tests", tests):
                self.assertEqual(self.again(whole_suite=True), [self.LIGHT, self.POWER])   # (it fails anyway)
                self.assertEqual(len(whole), runs)
                said = fixes.ready()[0].checks
                self.assertEqual((said["failing_anyway"], said["said"].startswith("all 9 of my tests")), (sorted(failing), not failing))
            self.a_deploy(2)


class AtTheStart(quick.Case):
    """app.py, once Puck has been up for a while: a process of its own, only when there is something to check."""

    async def asyncSetUp(self):
        self.started, self.ended = [], asyncio.Event()

        async def start(*args, **kw):
            self.started.append(args)
            return self.child
        self.child = types.SimpleNamespace(returncode=None, terminate=mock.Mock(), wait=self.ended.wait)
        for patch in (mock.patch.object(app.asyncio, "create_subprocess_exec", start),
                      mock.patch.object(fixes, "confirm_started", lambda: None)):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_nothing_is_started_when_there_is_nothing_to_check(self):
        self.ended.set()
        with mock.patch.object(fixes, "to_check_again", lambda: []):
            await app._confirm_fix_later()
        self.assertEqual(self.started, [])

    async def test_what_puck_started_without_is_checked(self):
        self.ended.set()
        self.child.returncode = 0
        with mock.patch.object(fixes, "to_check_again", lambda: ["one"]):
            await app._confirm_fix_later()
        self.assertEqual(self.started, [(sys.executable, "-m", "puck_server.fixes._night", "--again")])
        self.child.terminate.assert_not_called()

    async def test_it_ends_with_puck(self):
        with mock.patch.object(fixes, "to_check_again", lambda: ["one"]):
            task = asyncio.create_task(app._confirm_fix_later())
            for _ in range(int(fixes.CONFIRM_AFTER_S) + 5):
                await asyncio.sleep(1)
            self.assertEqual(len(self.started), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.child.terminate.assert_called_once()

    async def test_a_fix_that_cant_be_confirmed_or_checked_is_no_trouble_for_puck(self):
        with mock.patch.object(fixes, "to_check_again", side_effect=OSError("no")), self.assertLogs("puck", "ERROR"):
            await app._confirm_fix_later()
        self.assertEqual(self.started, [])


class OnItsOwn(unittest.TestCase):
    def test_the_command_puck_starts_does_only_that(self):
        with mock.patch.object(_night, "again", return_value=[]) as again, mock.patch.object(_night, "run") as night, \
                mock.patch("puck_server.privlog.setup"), mock.patch("puck_server.notebook.NOTEBOOK_DIR"):
            self.assertEqual(_night.main(["--again"]), 0)
        again.assert_called_once_with()
        night.assert_not_called()


if __name__ == "__main__":
    unittest.main()
