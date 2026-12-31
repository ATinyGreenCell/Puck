"""A yes on the watch puts a fix into the Puck that is running (fixes/live.py). On 2026-12-28 each one cost 37 seconds: ten in
which Puck said what it was about to do, and 27 without it, as it restarted for one line. The others that waited were off the
watch for four minutes, until they had passed all the tests again with that line in. And Puck said "back in a few seconds"."""

import ast
import asyncio
import functools
import json
import shutil
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from puck_server import bugs, commands, fixes, machines, session, wishes
from puck_server.fixes import _night, live

import quick
import test_audit_blind_selfchange as selfchange
import test_fixes

SRC, TESTS = Path(commands.__file__).parent, Path(__file__).parent
LIGHT = ("Put the screen back to normal.", "screen_mode", "_BLACKOUT_OFF", "put the screen back(?: to normal)?")
POWER = ("Give me the power level.", "battery", "_BATTERY", "give me (?:the|your) power level")
TRICKS = ("Show off a little.", "abilities", fixes.SAME_AS, "show off a (?:little|bit)", "what can you do")


def kind(said: str) -> str | None:
    return getattr(commands.parse(said), "kind", None)


@functools.lru_cache(maxsize=None)
def needed(*tests: str) -> set[str]:
    """The files of these tests, and those of the others that they import."""
    files, look = set(), [f"{name}.py" for name in tests]
    while look:
        files.add(name := look.pop())
        for x in ast.walk(ast.parse((TESTS / name).read_text(encoding="utf-8"))):
            for module in [a.name for a in x.names] if isinstance(x, ast.Import) else [x.module] if isinstance(x, ast.ImportFrom) else []:
                if module and (TESTS / f"{module}.py").exists() and f"{module}.py" not in files:
                    look.append(f"{module}.py")
    return files


class OneName(unittest.TestCase):
    """A fix changes what one name of commands.py stands for. That is all of it, for the running Puck, only as long as nothing
    was made of what it stood for before."""

    @staticmethod
    def as_it_loads(tree: ast.AST) -> list[ast.expr]:
        """What is looked up while a module is read: not what stands inside its functions, but their defaults are."""
        out = []

        def walk(node):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                for x in (*getattr(node, "decorator_list", ()), *node.args.defaults, *filter(None, node.args.kw_defaults)):
                    walk(x)
                return
            if isinstance(node, (ast.Name, ast.Attribute)):
                out.append(node)
            for x in ast.iter_child_nodes(node):
                walk(x)
        walk(tree)
        return out

    def test_the_names_that_others_are_made_of_are_all_known(self):
        source = (SRC / "commands.py").read_text(encoding="utf-8")
        names, found, own = {*fixes.pattern_names(source), fixes.SAME_AS}, set(), {}
        self.assertGreater(len(names), 200)
        with mock.patch.object(ast, "parse", return_value=ast.parse(source)):    # (once, not for each of them)
            for n in names:
                for made in fixes.made_by(source, n):
                    own.setdefault(made.lineno, set()).add(n)
        for node in ast.parse(source).body:
            found |= {x.id for x in self.as_it_loads(node) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)
                      and x.id in names - own.get(node.lineno, set())}
        self.assertEqual(found, live.MADE_OF, "a yes to one of these takes a restart, and to no other")

    def test_no_other_part_of_puck_keeps_one_for_itself(self):
        names = {*fixes.pattern_names((SRC / "commands.py").read_text(encoding="utf-8")), fixes.SAME_AS}
        for path in SRC.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            kept = {a.name for x in ast.walk(tree) if isinstance(x, ast.ImportFrom) and (x.module or "").split(".")[-1] == "commands"
                    for a in x.names} & names
            if path.name != "commands.py":
                kept |= {x.attr for x in self.as_it_loads(tree) if isinstance(x, ast.Attribute) and ast.unparse(x.value) == "commands"} & names
            self.assertEqual(kept, set(), f"{path.name} would go on with the old one")


class Puck(selfchange.Here):
    """A Puck's own files, and this process as the one that runs with them."""

    def setUp(self):
        super().setUp()
        self.tree = self.root / "server"
        shutil.copytree(selfchange.puck(), self.tree)
        for what in needed(*live.QUICK_TESTS):
            shutil.copy2(selfchange.SERVER_ROOT / "tests" / what, self.tree / "tests")
        for patch in (mock.patch.object(fixes, "SERVER_ROOT", self.tree), mock.patch.object(session, "_SHOWN_IN", set()),
                      mock.patch.object(session, "_GOING_IN", set()), mock.patch.object(session, "_PUTTING_IN", set())):
            patch.start()
            self.addCleanup(patch.stop)
        for name in (LIGHT[2], POWER[2], TRICKS[2]):
            self.addCleanup(setattr, commands, name, getattr(commands, name))
        self.addCleanup(live._forget_what_was_read)
        self.said_in_tests = (self.tree / fixes.LEARNED_TEST).read_text()

    def drafted(self, heard: str, meant: str, pattern: str, wording: str, like: str = "") -> fixes.Fix:
        fix = fixes.Fix(id=fixes.new_id(), made="2026-12-28T04:50:00", heard=heard, meant=meant, does=fixes.does(meant), day="2026-12-27",
                        at="14:02", model="tiiny/Qwen", pattern=pattern, alternative=wording, like=like, code=fixes.code_hash(self.tree),
                        checks={"said": "all 5,500 of my tests pass with it"})
        fixes.keep_files(fix, {p: (self.tree / p).read_bytes() for p in (*fixes.MAY_EDIT, fixes.LEARNED_TEST)}, fixes.beside(fix, self.tree))
        fixes.save(fix)
        return fix

    def lines_of_fixes(self) -> list[str]:
        """The fixes that Puck's files have, of those of this test."""
        code, cases = ((self.tree / p).read_text() for p in (*fixes.MAY_EDIT, fixes.LEARNED_TEST))
        here = {f.id for f in fixes.all_fixes()}
        ids = [[line.rpartition(mark)[2] for line in text.splitlines() if line.rpartition(mark)[2] in here]
               for text, mark in ((code, fixes.LEARNED_MARK), (cases, fixes.CASE_MARK))]
        self.assertEqual(*map(sorted, ids), "each has its line in both files, or in neither")
        return ids[0]

    def states(self, *of: fixes.Fix) -> list[str]:
        return [fixes.get(f.id).state for f in of]


class In(Puck):
    """For real: the copies, the processes in them, and what this one understands afterwards."""

    def test_a_yes_is_understood_a_moment_later_by_the_puck_that_runs_and_taken_out_it_no_longer_is(self):
        fix, was = self.drafted(*LIGHT), commands._BLACKOUT_OFF
        self.assertIsNone(kind(LIGHT[0]))
        self.assertEqual(live.put_in(fix.id), live.Came())
        self.assertEqual((kind(LIGHT[0]), kind("Give me the power level.")), ("screen_mode", None))
        self.assertEqual((self.states(fix), fixes.active(), self.lines_of_fixes()), (["shipped"], None, [fix.id]))
        self.assertEqual([f.id for f in fixes.in_now()], [fix.id])
        self.assertEqual(live.take_out(), live.Came())
        self.assertEqual((kind(LIGHT[0]), commands._BLACKOUT_OFF.pattern), (None, was.pattern))
        self.assertEqual((self.states(fix), fixes.active(), self.lines_of_fixes()), (["undone"], None, []))
        self.assertEqual([p.name for p in fixes.folder().glob(".work-*")], [], "no copy is left")

    def test_two_go_in_one_beside_the_other_and_come_out_again(self):
        """...the second at once: it had to pass every test again first, with the first one's line in."""
        light, tricks = self.drafted(*LIGHT), self.drafted(*TRICKS)
        came = []
        both = [threading.Thread(target=lambda f=f: came.append(live.put_in(f.id))) for f in (light, tricks)]   # (two taps, one behind the other)
        for t in both:
            t.start()
        for t in both:
            t.join(120)
        self.assertEqual(came, [live.Came()] * 2)
        self.assertEqual((kind(LIGHT[0]), kind(TRICKS[0])), ("screen_mode", kind(TRICKS[4])))
        self.assertEqual((self.states(light, tricks), sorted(self.lines_of_fixes())), (["shipped"] * 2, sorted([light.id, tricks.id])))
        self.assertTrue(fixes.outdated(fixes.get(tricks.id)) or fixes.outdated(fixes.get(light.id)))
        last = fixes.last_shipped()
        self.assertEqual(live.take_out(), live.Came())
        self.assertEqual(self.states(last), ["undone"])
        self.assertEqual(live.take_out(), live.Came())
        self.assertEqual((kind(LIGHT[0]), kind(TRICKS[0]), self.lines_of_fixes()), (None, None, []))
        self.assertEqual((self.tree / fixes.LEARNED_TEST).read_text(), self.said_in_tests)

    def test_one_that_doesnt_go_together_with_one_that_is_in_changes_nothing(self):
        first = self.drafted("Put the screen back to normal.", "battery", "_BATTERY", "put the screen back to normal")
        second = self.drafted(*LIGHT)
        self.assertEqual(live.put_in(first.id), live.Came())
        before = self.lines_of_fixes()
        with self.assertNoLogs("puck_server.fixes", "ERROR"):
            self.assertEqual(live.put_in(second.id), live.Came(live.NOT_BESIDE))
        self.assertEqual((self.states(first, second), self.lines_of_fixes(), fixes.active()), (["shipped", "stale"], before, None))
        self.assertEqual(kind(LIGHT[0]), "battery")
        self.assertEqual([f.id for f in fixes.to_check_again()], [second.id], "tonight")

    def test_one_that_puck_doesnt_start_with_is_left_out(self):
        fix = self.drafted("Put the screen back to normal.", "screen_mode", "_BLACKOUT_OFF", "put the screen back (")   # (no such pattern)
        with self.assertLogs("puck_server.fixes.live", "ERROR") as logged:
            self.assertEqual(live.put_in(fix.id), live.Came(live.DOESNT_START))
        self.assertNotIn("put the screen", " ".join(logged.output))
        self.assertEqual((self.states(fix), self.lines_of_fixes(), fixes.active(), kind(LIGHT[0])), (["failed"], [], None, None))


class WhenItCant(Puck):
    """...then Puck restarts for it, as it always did. (Its files are in, and guard.py looks after the start.)"""

    def there(self, fix: fixes.Fix, **other) -> mock._patch:
        """What a copy with the fix in would say of itself, without starting one."""
        made = fixes.made_by(fixes.beside(fix, self.tree)[fixes.MAY_EDIT[0]].decode(), fix.pattern)
        scope = dict(vars(commands))
        exec(compile(ast.Module(body=made, type_ignores=[]), "commands.py", "exec"), scope)
        with mock.patch.object(commands, fix.pattern, scope[fix.pattern]):
            live._forget_what_was_read()
            says = [other.get("pattern", live.stands_for(fix.pattern)), other.get("does", live.does_with(live._said_of(fix)))]
        live._forget_what_was_read()
        return mock.patch.object(live, "_started", lambda *a: says)

    def restarts_for(self, fix: fixes.Fix) -> None:
        was = getattr(commands, fix.pattern)
        self.assertEqual(live.put_in(fix.id), live.Came(restart=True))
        self.assertIs(getattr(commands, fix.pattern), was, "this Puck goes on as it was until then")
        self.assertIsNone(kind(fix.heard))
        self.assertEqual((self.states(fix), fixes.active()["id"]), (["shipping"], fix.id))
        self.assertIn(fix.id, self.lines_of_fixes())
        with test_fixes.next_run():
            self.assertEqual(fixes.confirm_started().id, fix.id)
        self.assertEqual(self.states(fix), ["shipped"])

    def test_one_whose_name_others_are_made_of(self):
        fix = self.drafted(*LIGHT)
        with self.there(fix), mock.patch.object(live, "MADE_OF", frozenset({"_BLACKOUT_OFF"})):
            self.restarts_for(fix)

    def test_one_that_comes_out_otherwise_here_than_in_a_puck_that_starts(self):
        for other in ({"pattern": ["something else", 2]}, {"does": ["None"]}):
            with self.subTest(other):
                fix = self.drafted(*(LIGHT if "pattern" in other else POWER))
                with self.there(fix, **other), self.assertLogs("puck_server.fixes.live", "ERROR"):
                    self.restarts_for(fix)

    def test_and_when_no_copy_can_be_tried(self):
        """A disk without room for one, a box with too much to do: it is no fault of the fix's, which has passed its tests."""
        for error in (OSError(28, "No space left on device"), live.subprocess.TimeoutExpired("python", 60)):
            with self.subTest(type(error).__name__):
                fix = self.drafted(*(LIGHT if isinstance(error, OSError) else POWER))
                with mock.patch.object(live, "_started", side_effect=error), self.assertLogs("puck_server.fixes.live", "ERROR"):
                    self.restarts_for(fix)

    def test_whatever_goes_wrong_once_its_files_are_in(self):
        fix = self.drafted(*LIGHT)
        with self.there(fix), mock.patch.object(fixes, "made_by", side_effect=[fixes.made_by((self.tree / fixes.MAY_EDIT[0]).read_text(), LIGHT[2]),
                                                                               RuntimeError]), self.assertLogs("puck_server.fixes.live", "ERROR"):
            fixes.made_by("", "")   # (the first is for whoever writes the line)
            self.restarts_for(fix)

    def test_out_again_it_restarts_too(self):
        fix = self.drafted(*LIGHT)
        with self.there(fix):
            self.assertEqual(live.put_in(fix.id), live.Came())
        with mock.patch.object(live, "_started", side_effect=OSError), self.assertLogs("puck_server.fixes.live", "ERROR"):
            self.assertEqual(live.take_out(fix.id), live.Came(restart=True))
        self.assertEqual((self.states(fix), self.lines_of_fixes(), kind(LIGHT[0])), (["undoing"], [], "screen_mode"))

    def test_what_ship_turns_down_is_turned_down_and_nothing_is_tried(self):
        fix = self.drafted(*LIGHT)
        with mock.patch.object(live, "_tried", side_effect=AssertionError("tried")):
            with mock.patch.object(machines, "standing_down", lambda: True):
                self.assertTrue(live.put_in(fix.id).why)
            (self.tree / "src/puck_server/session.py").write_text("# (a deploy)\n")
            self.assertIn("My code changed", live.put_in(fix.id).why)
            self.assertTrue(live.put_in("20261228-0000-9").why)
            self.assertIn("no fix of mine to undo", live.take_out().why)
        self.assertEqual((self.lines_of_fixes(), fixes.active()), ([], None))

    def test_one_that_puck_understands_with_another_in_waits_no_longer(self):
        fix, also, other = self.drafted(*LIGHT), self.drafted("Put the screen back.", "screen_mode", "_BLACKOUT_OFF", "put the screen back"), \
            self.drafted(*POWER)
        with self.there(fix):
            self.assertEqual(live.put_in(fix.id), live.Came())
        self.assertEqual(self.states(also, other), ["stale", "drafted"])
        self.assertEqual(([f.id for f in fixes.ready()], fixes.to_check_again()), ([other.id], []))


class Yes(Puck):
    """What the watch shows and Puck says from the tap on."""

    def setUp(self):
        super().setUp()
        self.restarts, self.takes_s, self.came = [], 2.5, live.Came()
        self.done = threading.Event()

        def put_in(fix_id):
            time.sleep(self.takes_s)
            if not self.came.why:
                fix = fixes.get(fix_id)
                fix.state, fix.shipped = "shipping" if self.came.restart else "shipped", fixes._now()
                fixes.save(fix)
            return self.came
        for patch in (mock.patch.object(live, "put_in", put_in), mock.patch.object(fixes, "restart_soon", lambda *a: self.restarts.append(a)),
                      mock.patch.object(session.Session, "_fix_proof_ok", lambda *a: True),
                      mock.patch.object(session.Session, "_may_decide_fixes", lambda s: True)):
            patch.start()
            self.addCleanup(patch.stop)

    def shown(self, s, what: str) -> list[dict]:
        return [o for _, k, o in s.ws.sent if k == "json" and o.get("type") == what]

    async def yes(self, s, fix: fixes.Fix) -> None:
        await s._fix_from_watch({"type": "fix", "id": fix.id, "decision": "approve"})

    async def all_in(self, s) -> None:
        while session._PUTTING_IN:
            await asyncio.wait(session._PUTTING_IN)

    async def test_in_a_few_seconds_it_is_in_and_said_to_be_in_one_line(self):
        fix, other = self.drafted(*LIGHT), self.drafted(*POWER)
        s, began = self.session(), time.monotonic()
        await s._fixes_to_watch()   # (as it connects: without that list there is nothing to tap)
        await self.yes(s, fix)
        await self.all_in(s)
        self.assertLess(time.monotonic() - began, 10)
        done = "Done: I understand “Put the screen back to normal.” now."
        self.assertEqual([(o["id"], o["state"], o["said"]) for o in self.shown(s, "fix")],
                         [(fix.id, "shipping", "Putting it in."), (fix.id, "in", done)])
        self.assertEqual([sorted(f["id"] for f in o["fixes"]) for o in self.shown(s, "fixes")],
                         [sorted([fix.id, other.id]), [other.id], [other.id]], "the other one stays")
        self.assertEqual((self.said(s), self.restarts), ([done], []))
        self.assertEqual(await self.by_itself(s, len(s.ws.sent)), "")
        back = self.session()   # (the next conversation: it has been said, and shown)
        await back._fixes_in_to_watch()
        self.assertEqual((self.shown(back, "fix"), fixes.done_untold()), ([], []))

    async def test_the_next_one_can_be_decided_meanwhile(self):
        first, second = self.drafted(*LIGHT), self.drafted(*POWER)
        s = self.session()
        await self.yes(s, first)
        await asyncio.sleep(0.5)
        self.assertEqual([f["id"] for f in self.shown(s, "fixes")[-1]["fixes"]], [second.id])
        await self.yes(s, second)
        await self.yes(s, second)   # (tapped twice)
        await self.all_in(s)
        self.assertEqual(sorted((o["id"], o["state"]) for o in self.shown(s, "fix")),
                         sorted((f.id, state) for f in (first, second) for state in ("shipping", "in")))
        self.assertEqual([line.split("“")[1].split("”")[0] for line in self.said(s)], [LIGHT[0], POWER[0]])
        self.assertEqual(self.shown(s, "fixes")[-1]["fixes"], [])

    async def test_whatever_is_said_meanwhile_is_answered_first(self):
        fix, s = self.drafted(*LIGHT), self.session()
        await self.yes(s, fix)
        self.assertEqual(await self.say(s, "What's waiting for me?"), "Nothing is waiting for you: no fixes to my code, and no skills "
                         "drafted from your wishes.")
        await self.all_in(s)
        self.assertEqual(self.said(s)[-1], "Done: I understand “Put the screen back to normal.” now.")

    async def test_gone_in_the_middle_of_it_it_goes_in_and_is_news_when_they_are_back(self):
        fix, s = self.drafted(*LIGHT), self.session()
        await self.yes(s, fix)
        await asyncio.sleep(0.5)
        s.ws.closed = True
        await s.close()
        await self.all_in(s)
        self.assertEqual((self.states(fix), self.said(s)), (["shipped"], []))
        back = self.session()
        await back._fixes_in_to_watch()
        self.assertEqual([(o["id"], o["state"]) for o in self.shown(back, "fix")], [(fix.id, "in")])
        with mock.patch.object(session, "MENTION_AFTER_S", 0.01):
            self.assertIn("Put the screen back to normal", (await self.after(back, "How do I store competent cells?"))[1])

    async def test_when_it_takes_a_restart_it_says_so_and_for_how_long(self):
        self.came = live.Came(restart=True)
        for start_s, back in ((None, "in about 30 seconds"), (6.2, "in about 15 seconds"), (17.5, "in about 25 seconds")):
            with self.subTest(start_s), mock.patch.object(fixes, "START_S", start_s):
                fix, s = self.drafted(*LIGHT), self.session()
                await self.yes(s, fix)
                await self.all_in(s)
                if s.task is not None:
                    await asyncio.wait([s.task])
                said = f"That fix is in my files, but I have to restart to use it. I'm back {back}."
                self.assertEqual((self.shown(s, "fix")[-1]["state"], self.shown(s, "fix")[-1]["said"]), ("shipping", said))
                self.assertEqual((" ".join(self.said(s)), self.restarts), (said, [()]))
                self.restarts.clear()
                self.assertEqual(session._SHOWN_IN, set(), "it is in once Puck is back")

    async def test_a_yes_that_isnt_signed_does_nothing_at_all(self):
        """Only the watch's own key decides, and what it signs is good once."""
        fix, other = self.drafted(*LIGHT), self.drafted(*POWER)
        for proof, state in ((False, "refused"), (None, "again")):
            for decision in ("approve", "decline"):
                with self.subTest(proof, decision=decision), mock.patch.object(session.Session, "_fix_proof_ok", lambda *a: proof), \
                        mock.patch.object(live, "put_in", side_effect=AssertionError("put in")):
                    s = self.session()
                    await s._fixes_to_watch()
                    await s._fix_from_watch({"type": "fix", "id": fix.id, "decision": decision})
                    await self.all_in(s)
                    self.assertEqual([o["state"] for o in self.shown(s, "fix")], [state])
                    self.assertEqual(session._GOING_IN, set())
                    self.assertEqual([(f.state, f.told) for f in map(fixes.get, (fix.id, other.id))], [("drafted", False)] * 2)

    async def test_turned_down_it_says_why_and_the_list_is_there_again(self):
        self.came = live.Came(live.NOT_BESIDE)
        fix, s = self.drafted(*LIGHT), self.session()
        await self.yes(s, fix)
        await self.all_in(s)
        self.assertEqual([(o["state"], o["said"]) for o in self.shown(s, "fix")][1:], [("refused", live.NOT_BESIDE)])
        self.assertEqual((" ".join(self.said(s)), self.restarts), (live.NOT_BESIDE, []))
        self.assertEqual([f["id"] for f in self.shown(s, "fixes")[-1]["fixes"]], [fix.id])

    async def test_and_something_that_breaks_leaves_puck_as_it_was(self):
        fix, s = self.drafted(*LIGHT), self.session()
        with mock.patch.object(live, "put_in", side_effect=RuntimeError), self.assertLogs("puck_server.session", "ERROR"):
            await self.yes(s, fix)
            await self.all_in(s)
        self.assertEqual((self.shown(s, "fix")[-1]["state"], session._GOING_IN), ("refused", set()))
        self.assertIn("left my code as it was", " ".join(self.said(s)))

    async def test_a_restart_that_is_coming_begins_nothing_new(self):
        s = self.session()
        self.assertFalse(s._no_time_for_news())
        with mock.patch.object(fixes, "_ending", True):
            self.assertTrue(s._no_time_for_news())


class Asked(Puck):
    """"What's waiting for me?" took 39 seconds to answer, three times the same words around it, and was stopped half way."""

    async def lines(self, s, cmd: commands.Command) -> list[str]:
        return [str(line) async for line in s._fixes(cmd)]

    async def test_three_in_one_breath(self):
        for of in (LIGHT, POWER, TRICKS):
            self.drafted(*of)
        self.assertEqual((await self.lines(self.session(), commands.Command("fix_list")))[-1],
                         "Approve or decline them on your watch's screen: open Puck there.")
        with mock.patch.object(session.Session, "_may_decide_fixes", lambda s: True):
            said = await self.lines(self.session(), commands.Command("fix_list"))
        self.assertEqual(said, ["3 fixes to my own code are waiting for you, tested.",
                                "With them, I'd understand “Put the screen back to normal.” as asking me to change my screen, “Give me the power "
                                "level.” as asking me to tell you my battery and “Show off a little.” as “what can you do”.",
                                "Approve or decline them on this watch's screen."])
        self.assertLess(len(" ".join(said).split()), 60, "some twenty seconds")

    async def test_updates_are_the_fixes_that_wait_or_else_what_there_is_of_puck_itself(self):
        s = self.session()
        cmd = commands.parse("Show me the updates.")
        self.assertEqual((cmd.kind, cmd.text), ("fix_list", "updates"))
        asked = []

        async def about(one):
            asked.append((one.kind, one.text))
            yield "This is the latest."
        with mock.patch.object(s, "run_command", about):
            self.assertEqual(await self.lines(s, cmd), ["This is the latest."])
            self.assertEqual(asked, [("about_firmware", "updates")])
            self.drafted(*LIGHT)
            self.assertIn("Put the screen back to normal", " ".join(await self.lines(s, cmd)))
        self.assertEqual(len(asked), 1)

    def test_what_is_asked_for_and_what_isnt(self):
        for said in ("What else is waiting for me?", "Anything else waiting?", "Is there anything else to approve?", "Show me the fixes.",
                     "Let me see the fixes.", "Are there any more fixes?", "How many fixes are waiting?", "What's left to approve?",
                     # (the first of these got a report of Puck's health, 2026-12-31)
                     "is there anything still waiting for my ok", "Do you have anything for me to approve?", "Is there something I need to okay?",
                     "Is there anything you need me to sign off?", "Anything I still have to sign off on?"):
            self.assertEqual((kind(said), commands.parse(said).text), ("fix_list", ""), said)
        for said in ("Show me the updates.", "Can you show me the updates?", "What updates are there?", "Let me see the updates."):
            self.assertEqual((kind(said), commands.parse(said).text), ("fix_list", "updates"), said)
        for said in ("Tell me about the fixes.", "Give me the update.", "Show me the update on the print.", "Any updates on the paper?",
                     "What fixes the pH of the gel?", "Is there anything else?", "What's waiting on the box?", "Show me the draft of the paper."):
            self.assertNotEqual(kind(said), "fix_list", said)
        self.assertEqual(kind("Any updates?"), "about_firmware")
        for said in ("Is anything not okay?", "Is everything ok?", "Is there anything wrong?", "Are all your sensors working?"):
            self.assertEqual(kind(said), "health", said)


class HeardOf(Puck):
    """What Puck tells by itself, and is cut short in. One line about a wish came three times in a minute and a half: each
    counted only when all of it had been said to its end."""

    LINES = ["The fix is in: I understand “this” now.", "I looked at the bug you reported. It works now.", "I can't make a skill of your wish, tea."]

    async def cut(self, after_s: float, question: bool = False, closed: bool = False) -> tuple[list[str], list[str]]:
        """(what had begun, what counts as told)"""
        told, s = [], self.session()
        w = types.SimpleNamespace(question="How strong?" if question else "", key="tea")
        s.ctx.synthesize = lambda text: asyncio.sleep(0, selfchange.np.zeros(24000 * 5, selfchange.np.int16))   # (five seconds a piece)
        with mock.patch.object(session, "MENTION_AFTER_S", 0.01), mock.patch.object(fixes, "done_untold", lambda: [] if told else [1]), \
                mock.patch.object(fixes, "said_done", lambda done: self.LINES[0]), mock.patch.object(bugs, "untold", lambda: [1]), \
                mock.patch.object(bugs, "said_untold", lambda *a: self.LINES[1]), mock.patch.object(wishes, "untold", lambda: [w]), \
                mock.patch.object(wishes, "said_untold", lambda new: self.LINES[2:]), \
                mock.patch.object(session.Session, "_ask_about", lambda *a: None), \
                mock.patch.object(fixes, "mark_done_told", lambda done: told.append("fix")), \
                mock.patch.object(bugs, "mark_told", lambda b: told.append("bug")), \
                mock.patch.object(wishes, "mark_told", lambda b: told.append("wish")):
            s._last_words, s._mentioned = time.monotonic() - 1, True
            await s._mention_waiting()
            while not self.said(s):
                await asyncio.sleep(0.01)
            if after_s:
                await asyncio.sleep(after_s)
                if closed:
                    s.ws.closed = True
                    s.task.cancel()
                else:
                    await s.handle_text(json.dumps({"type": "abort"}))   # (a tap)
            await asyncio.wait([s.task])
            await asyncio.sleep(0.1)
            await s.close()
        return self.said(s), told

    async def test_to_the_end_all_of_it(self):
        self.assertEqual((await self.cut(0))[1], ["fix", "bug", "wish"])

    async def test_cut_short_what_came_before_and_what_it_was_well_into(self):
        begun, told = await self.cut(0.5)
        self.assertEqual((len(begun), told), (1, []), "a word of it is nothing")
        begun, told = await self.cut(3)
        self.assertEqual((len(begun), told), (1, ["fix"]))
        for after_s in range(6, 5 * len((await self.cut(0))[0]), 2):
            begun, told = await self.cut(after_s)
            whole = [line for line in self.LINES if any(piece in line for piece in begun)]
            self.assertIn(told, (["fix", "bug", "wish"][:len(whole)], ["fix", "bug", "wish"][:len(whole) - 1]), after_s)
            self.assertGreaterEqual(len(told), 1)

    async def test_a_question_only_when_it_was_asked_to_its_end(self):
        pieces = len((await self.cut(0, question=True))[0])
        for before_its_end_s in (4, 1):
            begun, told = await self.cut(5 * pieces - before_its_end_s, question=True)
            self.assertEqual((len(begun), told), (pieces, ["fix", "bug"]))
        self.assertEqual((await self.cut(0, question=True))[1], ["fix", "bug", "wish"])

    async def test_and_nothing_when_the_connection_went(self):
        self.assertEqual((await self.cut(8, closed=True))[1], [], "who knows how much of it they had")


class Reasons(unittest.TestCase):
    """"... With nothing to read," said Puck, and stopped: a reason had been cut at 200 characters, wherever that was."""

    def test_it_ends_where_a_sentence_does(self):
        for text, most, ends in (("It needs the internet. A skill has none, whatever it is for.", 40, "It needs the internet."),
                                 ("a skill has no camera, and none of the pictures Puck took before", 40, "a skill has no camera."),
                                 ("it needs e.g. a stain that nobody here has ever had any of at all", 30, "it needs e.g. a stain that."),
                                 ("It's short", 40, "It's short"), ("x" * 90, 40, "x" * 39 + ".")):
            self.assertEqual(wishes.whole(text, most), ends)
            self.assertLessEqual(len(wishes.whole(text, most)), most)

    def test_one_that_was_written_down_cut_off_is_said_without_its_tail(self):
        long = ("sorting jars that stand on a shelf means seeing that shelf, and a skill has no way to get at a picture taken before: the only "
                "camera command it can call just takes a new one. With nothing to look at,")
        cut_off = long + "x" * (200 - len(long))
        self.assertEqual(len(cut_off), 200)
        w = wishes.Wish("sorting jars", notes=[wishes.Note("Cannot", "2026-12-27", cut_off)])
        self.assertEqual(wishes._state(w), "I can't make that a skill: sorting jars that stand on a shelf means seeing that shelf, and a skill has no way "
                         "to get at a picture taken before")
        for whole in ("it needs a camera.", "it needs a camera"):
            w.notes[-1].rest = whole
            self.assertEqual(wishes._state(w), "I can't make that a skill: it needs a camera")

    def test_the_model_is_asked_for_a_short_one_and_a_long_one_is_cut_where_it_can_be(self):
        from puck_server.skills import _draft
        kind_of, why = _draft.read_answer("CANNOT: " + "It needs a camera, and a skill has none. " * 9)
        self.assertEqual((kind_of, why), ("cannot", " ".join(["It needs a camera, and a skill has none."] * 4)))


if __name__ == "__main__":
    quick.main() if hasattr(quick, "main") else unittest.main()
