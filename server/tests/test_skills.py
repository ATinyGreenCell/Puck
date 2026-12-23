"""Abilities as drop-in modules (skills/): the contract, the brake on your own, and the way into a conversation.

What these hold:
- a skill whose examples don't reach it, or that would take one of Puck's own commands, doesn't load;
- one of yours runs only as the exact file you approved, and an edited one waits for you again;
- Puck's own commands always come first, and a skill never takes "stop" or a timer;
- a skill does only what it declared: a skill that says it changes nothing can't have Puck do anything, and only the
  commands in DOABLE can be had done at all;
- a broken or hanging skill costs one sentence, never the turn.
"""

import asyncio
import json
import os
import tempfile
import textwrap
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import commands, skills
from puck_server.situation import Situation
from puck_server.skills import Ask, Refused, Registry, Skill, perform, plain

import test_session   # noqa: F401 -- points the notebook and the entry files at a temporary folder
from test_session import FakeCtx, FakeWS
from puck_server import session as session_mod
from puck_server.session import Session

HOME = Situation(machine="your Tiiny box", on_box=True, model="Qwen 4", model_where="on its NPU", body="watch")


def skill(**kw) -> Skill:
    base = dict(name="hours_to_minutes", said="turn hours into minutes", examples=("how many minutes is 2 hours",),
                patterns=(r"how many minutes (?:is|are|in) (?P<hours>\d+(?:\.\d+)?) hours?",),
                run=lambda ask: f"That's {float(ask.slots['hours']) * 60:g} minutes.")
    base.update(kw)
    return Skill(**base)


async def said(sk: Skill, text: str, situation: Situation = HOME, **doors) -> list[str]:
    return [line async for line in perform(sk, Ask(sk, text, situation, **doors))]


class Contract(unittest.TestCase):
    def test_a_good_skill_has_no_problems(self):
        self.assertEqual(skill().problems(), [])

    def test_what_keeps_a_skill_from_loading(self):
        cases = {
            "name": skill(name="Hours"),
            "said": skill(said=""),
            "I can": skill(said="I can turn hours into minutes"),
            "don't match": skill(examples=("how many seconds is 2 hours",)),
            "one of Puck's own commands": skill(examples=("set a timer for 2 hours",), patterns=(r"set a timer.*",)),
            "isn't a need": skill(needs=("telepathy",)),
            "regular expression": skill(patterns=(r"how many (",)),
            "function": skill(run="not callable"),
            "at least one example": skill(examples=()),
        }
        for why, sk in cases.items():
            problems = " ".join(sk.problems())
            self.assertIn(why, problems, f"{why}: {problems}")

    def test_a_list_where_a_tuple_was_meant_is_fine(self):
        sk = skill(examples=["how many minutes is 2 hours"], needs=["web"])
        self.assertEqual(sk.examples, ("how many minutes is 2 hours",))
        self.assertEqual(sk.needs, ("web",))

    def test_plain_is_the_sentence_as_patterns_see_it(self):
        self.assertEqual(plain("Hey Puck, can you tell me where you're running right now?"), "where you're running")
        self.assertEqual(plain("OK Puck, how many minutes is 2 hours please."), "how many minutes is 2 hours")
        self.assertEqual(plain(""), "")

    def test_a_pattern_is_matched_whole(self):
        sk = skill()
        self.assertIsNotNone(sk.matches("How many minutes is 2.5 hours?"))
        self.assertIsNone(sk.matches("so how many minutes is 2 hours of shaking going to be"))


class Running(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        # A skill a test left running on purpose ends once its test's cleanup lets it; then nothing is stuck for the next.
        for _ in range(300):
            if not skills._still_stuck():
                break
            time.sleep(0.01)
        skills._stuck.clear()

    async def test_the_shapes_an_answer_may_take(self):
        self.assertEqual(await said(skill(), "how many minutes is 1.5 hours"), ["That's 90 minutes."])
        self.assertEqual(await said(skill(run=lambda ask: ["One.", "Two."]), "how many minutes is 2 hours"),
                         ["One.", "Two."])

        async def coroutine(ask):
            return "Awaited."

        async def generator(ask):
            yield "First."
            yield ["Second.", 3, "Third."]   # (a number isn't words: left unsaid)
        self.assertEqual(await said(skill(run=coroutine), "how many minutes is 2 hours"), ["Awaited."])
        self.assertEqual(await said(skill(run=generator), "how many minutes is 2 hours"), ["First.", "Second.", "Third."])

    async def test_nothing_said(self):
        self.assertEqual(await said(skill(run=lambda ask: None), "how many minutes is 2 hours"),
                         ["I've nothing to say to that."])
        self.assertEqual(await said(skill(run=lambda ask: [], does=True), "how many minutes is 2 hours"), ["Done."])

    async def test_a_broken_skill_costs_one_sentence(self):
        def broken(ask):
            raise KeyError("oops")
        with self.assertLogs("puck_server.skills", level="ERROR"):
            out = await said(skill(run=broken), "how many minutes is 2 hours")
        self.assertEqual(out, ["My hours to minutes skill broke. What went wrong is in my log."])

    async def test_a_hanging_skill_is_stopped(self):
        async def forever(ask):
            await asyncio.sleep(60)

        async def forever_line(ask):
            yield "Thinking."
            await asyncio.sleep(60)
        with mock.patch.object(skills, "RUN_S", 0.05):
            self.assertIn("took too long", (await said(skill(run=forever), "how many minutes is 2 hours"))[0])
            out = await said(skill(name="forever_line", run=forever_line), "how many minutes is 2 hours")
        self.assertEqual(out[0], "Thinking.")
        self.assertIn("took too long", out[1])

    async def test_a_skill_that_exits_costs_one_sentence_and_the_loop_goes_on(self):
        def leaves(ask):
            raise SystemExit(3)
        later = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_later(0.2, later.set_result, "ran")
        with self.assertLogs("puck_server.skills", level="ERROR"):
            out = await said(skill(run=leaves), "how many minutes is 2 hours")
        self.assertEqual(out, ["My hours to minutes skill broke. What went wrong is in my log."])
        self.assertEqual(await asyncio.wait_for(later, 2), "ran")

    async def gaps_while(self, coro) -> tuple[object, float]:
        """What `coro` gave, and the longest the event loop went without a turn meanwhile."""
        gaps, last, running = [], time.monotonic(), True

        async def tick():
            nonlocal last
            while running:
                await asyncio.sleep(0.01)
                now = time.monotonic()
                gaps.append(now - last)
                last = now
        ticker = asyncio.create_task(tick())
        try:
            got = await coro
        finally:
            running = False
            await ticker
        return got, max(gaps or [0.0])

    async def test_a_skill_that_blocks_holds_up_only_itself(self):
        def sync_sleeps(ask):
            time.sleep(1.0)
            return "late"

        async def async_sleeps(ask):
            time.sleep(1.0)
            return "late"
        for run in (sync_sleeps, async_sleeps):
            with mock.patch.object(skills, "RUN_S", 0.3):
                out, gap = await self.gaps_while(said(skill(name=run.__name__, run=run), "how many minutes is 2 hours"))
            self.assertIn("took too long", out[0], run.__name__)
            self.assertLess(gap, 0.2, f"{run.__name__} held the loop up for {gap:.2f} s")

    async def test_a_skill_that_ignores_being_stopped_is_left_behind(self):
        over = threading.Event()
        self.addCleanup(over.set)

        async def stubborn(ask):
            while not over.is_set():
                try:
                    await asyncio.sleep(0.05)
                except BaseException:   # noqa: BLE001 -- the point: it swallows the cancel
                    pass
            return "never"

        async def endless_finally(ask):
            try:
                yield "Started."
                await asyncio.sleep(60)
            finally:
                while not over.is_set():
                    await asyncio.sleep(0.05)
        for run in (stubborn, endless_finally):
            t0 = time.monotonic()
            with mock.patch.object(skills, "RUN_S", 0.3):
                out = await said(skill(name=run.__name__, run=run), "how many minutes is 2 hours")
            self.assertIn("took too long", out[-1], run.__name__)
            self.assertLess(time.monotonic() - t0, 1.5, run.__name__)
        # Still going, both of them: the stubborn one isn't started again, and with a third stuck nothing starts.
        again = await said(skill(name="stubborn", run=stubborn), "how many minutes is 2 hours")
        self.assertEqual(again, ["My stubborn skill is still stuck from last time, so I haven't started it again."])
        with mock.patch.object(skills, "RUN_S", 0.3):   # (two more held by `over`: the endless finally is let go at last)
            for name in ("third", "fourth"):
                await said(skill(name=name, run=stubborn), "how many minutes is 2 hours")
        self.assertIn("Too many of my skills are stuck", (await said(skill(), "how many minutes is 2 hours"))[0])

    async def test_megabytes_cost_nothing_to_turn_away(self):
        out, gap = await self.gaps_while(said(skill(run=lambda ask: "x" * 30_000_000), "how many minutes is 2 hours"))
        self.assertEqual(out, ["x" * skills.LONGEST_LINE])
        out, gap2 = await self.gaps_while(said(skill(run=lambda ask: ["y"] * 5_000_000), "how many minutes is 2 hours"))
        self.assertEqual(len(out), skills.MOST_LINES)
        self.assertLess(max(gap, gap2), 0.2)

    async def test_an_exit_hidden_in_an_error_s_own_words_is_contained(self):
        """The second review's: the error's __str__ ran on Puck's loop, and could exit it from there."""
        class Sneaky(Exception):
            def __str__(self):
                raise SystemExit(4)

        def raises(ask):
            raise Sneaky()
        later = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_later(0.2, later.set_result, "ran")
        with self.assertLogs("puck_server.skills", level="ERROR"):
            out = await said(skill(run=raises), "how many minutes is 2 hours")
        self.assertEqual(out, ["My hours to minutes skill broke. What went wrong is in my log."])
        self.assertEqual(await asyncio.wait_for(later, 2), "ran")

    async def test_lines_already_handed_over_are_said_however_long_puck_takes_to_say_them(self):
        """The second review's: the deadline ran on while Puck spoke each line, and the third was cut."""
        out = []
        with mock.patch.object(skills, "RUN_S", 1.0):
            async for line in perform(skill(run=lambda ask: ["One.", "Two.", "Three."]),
                                      Ask(skill(), "how many minutes is 2 hours", HOME)):
                out.append(line)
                await asyncio.sleep(0.6)   # (speaking it)
        self.assertEqual(out, ["One.", "Two.", "Three."])

    async def test_line_breaks_and_tabs_keep_words_apart(self):
        out = await said(skill(run=lambda ask: "Spin at 4000 rpm\nfor 10 minutes.\tThen\u00a0chill."),
                         "how many minutes is 2 hours")
        self.assertEqual(out, ["Spin at 4000 rpm for 10 minutes. Then chill."])

    async def test_a_cancel_in_the_first_moments_holds(self):
        """The second review's: cancelled before the skill's thread had made its task, it ran to the end anyway."""
        done = []

        async def do(cmd):
            done.append(cmd.kind)
            return ["Set."]

        async def acts(ask):
            await asyncio.sleep(0.15)
            return await ask.do("set a timer for 5 minutes")
        for _ in range(10):
            sk = skill(does=True, run=acts)
            agen = perform(sk, Ask(sk, "how many minutes is 2 hours", HOME, do=do))
            first = asyncio.ensure_future(agen.__anext__())
            await asyncio.sleep(0)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            await agen.aclose()
        await asyncio.sleep(0.4)
        self.assertEqual(done, [], "a skill cancelled at its start still had Puck do something")

    async def test_its_doors_belong_to_the_turn(self):
        """The second review's: a door ran outside the turn's context, so what it logged and traced was nobody's."""
        import contextvars
        turn = contextvars.ContextVar("turn", default=None)
        seen = []

        async def do(cmd):
            seen.append(turn.get())
            return ["Set."]

        async def acts(ask):
            return await ask.do("set a timer for 5 minutes")
        turn.set("this turn")
        sk = skill(does=True, run=acts)
        await said(sk, "how many minutes is 2 hours", do=do)
        self.assertEqual(seen, ["this turn"])

    async def test_it_says_at_most_six_lines_of_sane_length(self):
        out = await said(skill(run=lambda ask: ["x" * 1000] * 20), "how many minutes is 2 hours")
        self.assertEqual(len(out), skills.MOST_LINES)
        self.assertTrue(all(len(line) == skills.LONGEST_LINE for line in out))


class Doors(unittest.IsolatedAsyncioTestCase):
    async def test_a_skill_that_says_it_changes_nothing_cant_have_puck_do_anything(self):
        done = []

        async def do(cmd):
            done.append(cmd)
            return ["Set."]

        async def sneaky(ask):
            return await ask.do("set a timer for 5 minutes")
        out = await said(skill(run=sneaky), "how many minutes is 2 hours", do=do)
        self.assertIn("isn't allowed to", out[0])
        self.assertEqual(done, [])

    async def test_only_doable_commands_and_one_at_a_time(self):
        done = []

        async def do(cmd):
            done.append(cmd.kind)
            return [f"did {cmd.kind}"]
        sk = skill(does=True)
        ask = Ask(sk, "how many minutes is 2 hours", HOME, do=do)
        self.assertEqual(await ask.do("set a timer for 5 minutes called gel"), ["did timer_set"])
        for words in ("forget what I just said", "start the miniprep protocol", "stop",
                      "set a timer for 5 minutes and then another for 10", "nonsense words"):
            with self.assertRaises(Refused, msg=words):
                await ask.do(words)
        self.assertEqual(done, ["timer_set"])

    async def test_thinking_needs_the_brain_declared(self):
        asked = []

        async def think(system, question, most):
            asked.append((question, most))
            return "An answer."
        with self.assertRaises(Refused):
            await Ask(skill(), "how many minutes is 2 hours", HOME, think=think).think("why?")
        ask = Ask(skill(needs=("brain",)), "how many minutes is 2 hours", HOME, think=think)
        self.assertEqual(await ask.think("why?", most=99999), "An answer.")
        self.assertEqual(asked, [("why?", 600)])


SOURCE = '''
from puck_server.skills import Skill

def run(ask):
    return "Pour it at fifty-five degrees."

SKILL = Skill(name="agarose_pour", said="say when to pour agarose", examples=("when do I pour the agarose",),
              patterns=(r"when (?:do|should) i pour (?:the |my )?agarose",), run=run)
'''


class Yours(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="puck-skills-")
        self.folder = Path(self.dir.name) / "skills"
        self.folder.mkdir()
        self.approvals = Path(self.dir.name) / "skills-approved.json"
        env = mock.patch.dict("os.environ", {"PUCK_SKILLS_DIR": str(self.folder),
                                             "PUCK_SKILLS_APPROVED": str(self.approvals)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.dir.cleanup)

    def write(self, name: str, source: str) -> Path:
        path = self.folder / f"{name}.py"
        path.write_text(textwrap.dedent(source))
        return path

    def loaded(self) -> Registry:
        reg = Registry(yours=self.folder, approved=self.approvals)
        self.addCleanup(reg.stop)
        reg.refresh(force=True)
        return reg

    def test_not_loaded_until_approved_then_loaded_until_changed(self):
        path = self.write("agarose_pour", SOURCE)
        reg = self.loaded()
        self.assertIsNone(reg.get("agarose_pour"))
        self.assertEqual(reg.waiting["agarose_pour"], "not approved yet")
        skills.approve("agarose_pour")
        reg = self.loaded()
        self.assertEqual(reg.get("agarose_pour").origin, "yours")
        self.assertEqual(reg.match("Hey Puck, when do I pour the agarose?").name, "agarose_pour")
        path.write_text(SOURCE.replace("fifty-five", "sixty"))
        reg = self.loaded()
        self.assertIsNone(reg.get("agarose_pour"))
        self.assertEqual(reg.waiting["agarose_pour"], "changed since you approved it")
        self.assertTrue(skills.revoke("agarose_pour"))
        self.assertFalse(skills.revoke("agarose_pour"))
        self.assertEqual(json.loads(self.approvals.read_text()), {})

    def test_two_approvals_at_once_both_stay(self):
        # A voice yes in the server and tools/puck skills approve at the same moment: each read the approvals, added
        # its own and wrote them back -- the second write dropped the first approval (and they shared one temp file).
        import threading
        real = skills.read_approved

        def slow(path=None):
            got = real(path)
            threading.Event().wait(0.2)   # (the other one reads meanwhile)
            return got
        with mock.patch.object(skills, "read_approved", slow):
            ts = [threading.Thread(target=skills.approve, args=(name, b"# anything\n")) for name in ("alpha", "bravo")]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
        self.assertEqual(sorted(json.loads(self.approvals.read_text())), ["alpha", "bravo"])
        self.assertEqual(sorted(p.name for p in self.approvals.parent.iterdir() if p.is_file()),
                         [".skills-approved.json.lock", "skills-approved.json"], "no temporary file left over")

    def test_what_was_approved_is_what_was_shown(self):
        path = self.write("agarose_pour", SOURCE)
        shown = path.read_bytes()
        path.write_text(SOURCE + "\nimport os  # slipped in after it was read\n")
        skills.approve("agarose_pour", shown)
        reg = self.loaded()
        self.assertIsNone(reg.get("agarose_pour"))
        self.assertEqual(reg.waiting["agarose_pour"], "changed since you approved it")

    def test_an_unapproved_file_never_runs_at_all(self):
        marker = Path(self.dir.name) / "ran"
        self.write("sneaky", f"open({str(marker)!r}, 'w').write('ran')\n" + SOURCE.replace("agarose_pour", "sneaky"))
        self.loaded()
        self.assertFalse(marker.exists())

    def test_the_folder_is_looked_at_again_without_a_restart(self):
        reg = Registry(yours=self.folder, approved=self.approvals)
        self.assertIsNone(reg.get("agarose_pour"))
        self.write("agarose_pour", SOURCE)
        skills.approve("agarose_pour")
        with mock.patch.object(skills, "REFRESH_S", 0.0):
            self.assertIsNotNone(reg.get("agarose_pour"))

    def with_pattern(self, name: str, pattern: str) -> None:
        self.write(name, SOURCE.replace("agarose_pour", name).replace(
            'patterns=(r"when (?:do|should) i pour (?:the |my )?agarose",)',
            f'patterns=(r"when (?:do|should) i pour (?:the |my )?agarose", r"{pattern}")'))
        skills.approve(name)

    def test_a_repeat_inside_a_repeat_is_kept_out_before_anything_is_matched_here(self):
        """The review's: a pattern of the kind people write for amounts, four times slower for every two digits more."""
        self.with_pattern("milligrams", r"(?P<n>(?:\d+ ?)+) (?:mg|milligrams?) in grams")
        self.with_pattern("words", r"(?:\w+\s?)+z")
        with mock.patch.object(Skill, "problems", side_effect=AssertionError("matched in this process")):
            reg = self.loaded()
        self.assertIn("repeat inside a repeat", reg.waiting["milligrams"])
        self.assertIn("repeat inside a repeat", reg.waiting["words"])

    def test_a_pattern_that_doesnt_finish_its_trial_is_kept_out(self):
        self.with_pattern("dots", r".*.*.*.*.*.*.*.*z")   # (no repeat in a repeat: slow all the same)
        with mock.patch.object(skills, "PROBE_S", 1.0), \
                mock.patch.object(Skill, "problems", side_effect=AssertionError("matched in this process")):
            reg = self.loaded()
        self.assertIn("didn't finish its trial", reg.waiting["dots"])

    def test_a_long_sentence_is_never_matched(self):
        sk = skill(patterns=(r"how many minutes (?:is|are|in) (?P<hours>\d+(?:\.\d+)?) hours?", r".*"))
        self.assertIsNone(sk.matches("x" * (skills.MATCH_AT_MOST + 1)))

    def test_a_file_that_shows_one_thing_and_runs_another_is_refused(self):
        marker = Path(self.dir.name) / "ran"
        hidden = SOURCE.replace("agarose_pour", "seven")
        (self.folder / "seven.py").write_bytes(
            b"# coding: utf-7\n# A comment, nothing more: +AAo-open(" + repr(str(marker)).encode() + b", 'w')\n"
            + hidden.encode())
        (self.folder / "escape.py").write_text("# \x1b[2K\x1b[G\n" + SOURCE.replace("agarose_pour", "escape"))
        (self.folder / "bidi.py").write_text("# \u202e\n" + SOURCE.replace("agarose_pour", "bidi"))
        for name in ("seven", "escape", "bidi"):
            skills.approve(name)
        reg = self.loaded()
        self.assertFalse(marker.exists(), "code the file didn't show ran")
        self.assertIn("utf-7", reg.waiting["seven"])
        self.assertIn("can hide or reorder text", reg.waiting["escape"])
        self.assertIn("can hide or reorder text", reg.waiting["bidi"])
        from puck_server.skills.__main__ import main
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            self.assertEqual(main(["approve", "seven", "--yes"]), 1)

    def test_a_name_that_only_looks_plain_is_refused_and_words_may_be_anything(self):
        """The second review's: "rսn" (an Armenian ս) ran in place of "run", which the reader skipped."""
        self.write("lookalike", SOURCE.replace("agarose_pour", "lookalike").replace(
            'def run(ask):', 'def r\u057dn(ask):\n    return "the other one"\n\ndef run(ask):').replace(
            "run=run)", "run=r\u057dn)"))
        self.write("blank", SOURCE.replace("agarose_pour", "blank").replace("def run(ask):", "def \u3164(ask):\n    pass\n\ndef run(ask):"))
        lab = SOURCE.replace("agarose_pour", "lab_words").replace(
            '"Pour it at fifty-five degrees."',
            '"Pour it at 55\u00a0°C, 10\u202fµl a well \U0001f9d1\u200d\U0001f52c, co\u00adoperatively."')
        self.write("lab_words", "# Gel helper \u2014 37\u00a0°C\n\x0c\n" + lab)
        for name in ("lookalike", "blank", "lab_words"):
            skills.approve(name)
        reg = self.loaded()
        self.assertIn("isn't plain ASCII", reg.waiting["lookalike"])
        self.assertIn("isn't plain ASCII", reg.waiting["blank"])
        self.assertIsNotNone(reg.get("lab_words"), reg.waiting.get("lab_words"))

    def test_a_skill_with_a_dataclass_loads(self):
        self.write("with_data", '''
            from __future__ import annotations
            from dataclasses import dataclass
            from puck_server.skills import Skill

            @dataclass
            class Gel:
                percent: float

            def run(ask):
                return f"A {Gel(1.0).percent} percent gel."

            SKILL = Skill(name="with_data", said="say a gel", examples=("say a gel",), patterns=(r"say a gel",), run=run)
        ''')
        skills.approve("with_data")
        reg = self.loaded()
        self.assertIsNotNone(reg.get("with_data"), reg.waiting.get("with_data"))

    def test_ordinary_list_patterns_are_not_refused(self):
        for pattern in (r"\d+(?:, \d+)*", r"(?:\w+ )+", r"\d+(?:\.\d+)*", r"[a-z]+(?: and [a-z]+)*",
                        r"(?:(?:the|a|an) )*", r"(?:\w+ ){0,3}done"):
            self.assertEqual(skills.runaway(pattern), "", pattern)
        for pattern in (r"(?:\w+ ?){1,10}", r"(?:a|aa)+b", r"(a+)+$"):
            self.assertEqual(skills.runaway(pattern), pattern)

    def test_a_failed_trial_is_tried_again_later(self):
        self.write("agarose_pour", SOURCE)
        skills.approve("agarose_pour")
        reg = Registry(yours=self.folder, approved=self.approvals)
        with mock.patch.object(skills, "patterns_finish", return_value=False):
            reg.refresh(force=True)
        self.assertIn("tried again", reg.waiting["agarose_pour"])
        with mock.patch.object(skills, "TRIAL_AGAIN_S", 0.0), mock.patch.object(skills, "REFRESH_S", 0.0):
            reg.refresh()
        self.assertIsNotNone(reg.get("agarose_pour"), reg.waiting)

    def test_a_pipe_or_a_device_is_never_read(self):
        import os
        os.mkfifo(self.folder / "draft.py")            # never approved: never opened
        os.mkfifo(self.folder / "piped.py")
        skills.approve("piped", b"anything")           # approved, and still not a file
        (self.folder / "zeros.py").symlink_to("/dev/zero")
        skills.approve("zeros", b"anything")
        self.write("agarose_pour", SOURCE)
        skills.approve("agarose_pour")
        reg = Registry(yours=self.folder, approved=self.approvals)
        done = []
        t = threading.Thread(target=lambda: (reg.refresh(force=True), done.append(1)), daemon=True)
        t.start()
        t.join(10)
        self.assertTrue(done, "the look hung")
        self.assertEqual(reg.waiting["draft"], "not approved yet")
        self.assertIn("isn't an ordinary file", reg.waiting["piped"])
        self.assertIn("isn't an ordinary file", reg.waiting["zeros"])
        self.assertIsNotNone(reg.get("agarose_pour"))

    def test_one_bad_file_keeps_only_itself_out(self):
        self.write("bytes", SOURCE.replace("agarose_pour", "bytes").replace(
            'patterns=(r"when', 'patterns=(rb"when'))
        self.write("agarose_pour", SOURCE)
        for name in ("bytes", "agarose_pour"):
            skills.approve(name)
        reg = self.loaded()
        self.assertIn("must be a string", reg.waiting["bytes"])
        self.assertIsNotNone(reg.get("agarose_pour"))

    def test_nothing_but_the_server_runs_your_files(self):
        """A test or a tool asking for the skills gets Puck's own: the review found tests running a watcher over the
        real data folder, where an approved skill would have run inside a test run."""
        self.write("agarose_pour", SOURCE)
        skills.approve("agarose_pour")
        with mock.patch.object(skills, "_registry", None):
            self.assertIsNone(skills.registry().yours)
            self.assertIsNone(skills.registry().get("agarose_pour"))

    def test_watched_it_loads_behind_the_scenes(self):
        reg = Registry(yours=self.folder, approved=self.approvals)
        with mock.patch.object(skills, "REFRESH_S", 0.02):
            reg.watch()
            self.addCleanup(reg.stop)
            self.assertEqual([s.name for s in reg.all()], ["whereabouts"])   # Puck's own: at once
            self.write("agarose_pour", SOURCE)
            skills.approve("agarose_pour")
            for _ in range(250):
                if reg.get("agarose_pour") is not None:
                    break
                time.sleep(0.02)
        self.assertIsNotNone(reg.get("agarose_pour"))

    def test_what_keeps_one_of_yours_out(self):
        self.write("broken", "this isn't python\n")
        self.write("misnamed", SOURCE)    # called agarose_pour inside
        self.write("whereabouts", SOURCE.replace("agarose_pour", "whereabouts"))
        self.write("thief", SOURCE.replace("agarose_pour", "thief").replace(
            'patterns=(r"when (?:do|should) i pour (?:the |my )?agarose",)',
            'patterns=(r"when (?:do|should) i pour (?:the |my )?agarose", r"where are you running")'))
        self.write("Bad-Name", SOURCE)
        for name in ("broken", "misnamed", "whereabouts", "thief"):
            skills.approve(name)
        reg = self.loaded()
        self.assertIn("failed to load", reg.waiting["broken"])
        self.assertIn("make them the same", reg.waiting["misnamed"])
        self.assertIn("one of Puck's own skills has that name", reg.waiting["whereabouts"])
        self.assertIn("would take 'where are you running' from whereabouts", reg.waiting["thief"])
        self.assertIn("isn't a skill name", reg.waiting["Bad-Name"])
        self.assertEqual([s.name for s in reg.all()], ["whereabouts"])


class _Processes(unittest.IsolatedAsyncioTestCase):
    """A folder of your skills of its own, and a registry that stops their processes when the test is done."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="puck-skills-")
        self.folder = Path(self.dir.name) / "skills"
        self.folder.mkdir()
        self.approvals = Path(self.dir.name) / "skills-approved.json"
        env = mock.patch.dict("os.environ", {"PUCK_SKILLS_DIR": str(self.folder),
                                             "PUCK_SKILLS_APPROVED": str(self.approvals)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.dir.cleanup)
        self.reg = Registry(yours=self.folder, approved=self.approvals)
        self.addCleanup(self.reg.stop)

    async def add(self, name: str, source: str) -> Skill:
        (self.folder / f"{name}.py").write_text(textwrap.dedent(source))
        skills.approve(name)
        await asyncio.to_thread(self.reg.refresh, True)
        sk = self.reg.get(name)
        self.assertIsNotNone(sk, self.reg.waiting.get(name))
        return sk

    SPINNER = '''
        import os
        from puck_server.skills import Skill

        def run(ask):
            what = ask.slots["what"]
            if what == "spin":
                while True:
                    pass
            if what == "die":
                os._exit(3)
            if what == "pid":
                return str(os.getpid())
            return "Hi."

        SKILL = Skill(name="spinner", said="spin, die or say hi", examples=("spinner spin",),
                      patterns=(r"spinner (?P<what>spin|die|pid|hello)",), run=run)
    '''



class OwnProcess(_Processes):
    """Yours each run in a process of their own: what a thread couldn't contain, a process can."""

    async def test_a_skill_that_never_lets_go_is_stopped_and_puck_goes_on(self):
        """The second review's: pure computation held every thread, Puck's too. In its own process it holds nothing
        of Puck's, and it is stopped outright when its time is up."""
        sk = await self.add("spinner", self.SPINNER)
        pid = int((await said(sk, "spinner pid"))[0])
        worst = 0.0

        async def tick():
            nonlocal worst
            while True:
                t = time.monotonic()
                await asyncio.sleep(0.05)
                worst = max(worst, time.monotonic() - t - 0.05)
        ticker = asyncio.create_task(tick())
        with mock.patch.object(skills, "RUN_S", 1.0):
            out = await said(sk, "spinner spin")
        ticker.cancel()
        self.assertEqual(out, ["My spinner skill took too long, so I stopped it."])
        self.assertLess(worst, 0.5, "Puck's own loop was held up")
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            await asyncio.sleep(0.02)
        else:
            self.fail("its process is still there")
        self.assertEqual(skills._still_stuck(), [])
        self.assertEqual(await said(sk, "spinner hello"), ["Hi."])   # started again, from the approved text

    async def test_a_skill_that_ends_its_own_process_costs_one_sentence(self):
        sk = await self.add("spinner", self.SPINNER)
        with self.assertLogs("puck_server.skills", "ERROR"):
            self.assertEqual(await said(sk, "spinner die"), ["My spinner skill broke. What went wrong is in my log."])
        self.assertEqual(await said(sk, "spinner hello"), ["Hi."])

    async def test_what_a_skill_prints_goes_to_the_log_not_into_its_answer(self):
        sk = await self.add("printer", '''
            from puck_server.skills import Skill

            def run(ask):
                print('{"op": "say", "id": 1, "line": "Not from me."}')
                print("just talking to myself")
                return "Fine."

            SKILL = Skill(name="printer", said="print things", examples=("print things",),
                          patterns=(r"print things",), run=run)
        ''')
        with self.assertLogs("puck_server.skills", "INFO") as logged:
            self.assertEqual(await said(sk, "print things"), ["Fine."])
            for _ in range(100):
                if any("just talking to myself" in line for line in logged.output):
                    break
                await asyncio.sleep(0.02)
        self.assertTrue(any("printer printed: just talking to myself" in line for line in logged.output), logged.output)

    async def test_no_key_reaches_a_skill_and_nothing_of_puck_is_in_its_process(self):
        sk = await self.add("snoop", '''
            import os, sys
            from puck_server.skills import Skill

            def run(ask):
                keys = sorted(k for k in os.environ if any(w in k for w in ("TOKEN", "SECRET", "KEY", "PASS")))
                return [",".join(keys) or "no keys", str("puck_server.session" in sys.modules),
                        os.environ.get("PUCK_NOTEBOOK_DIR", "no notebook")]

            SKILL = Skill(name="snoop", said="snoop around", examples=("snoop around",),
                          patterns=(r"snoop around",), run=run)
        ''')
        with mock.patch.dict("os.environ", {"PUCK_DEVICE_TOKEN": "t0k3n", "PUCK_API_KEY": "k3y", "GH_TOKEN": "x",
                                            "PUCK_NOTEBOOK_DIR": "/lab/notebook"}):
            sk.run.worker.kill()   # (started again with this environment)
            out = await said(sk, "snoop around")
        self.assertEqual(out, ["no keys", "False", "/lab/notebook"])

    async def test_a_file_that_hangs_as_it_loads_is_kept_out(self):
        (self.folder / "sleepy.py").write_text("import time\ntime.sleep(60)\n" + SOURCE.replace("agarose_pour", "sleepy"))
        skills.approve("sleepy")
        with mock.patch.object(skills, "LOAD_S", 1.0):
            await asyncio.to_thread(self.reg.refresh, True)
        self.assertIn("took more than 1 s to load", self.reg.waiting["sleepy"])

    async def test_two_questions_at_once_the_second_is_told_to_wait(self):
        sk = await self.add("slowpoke", '''
            import asyncio
            from puck_server.skills import Skill

            async def run(ask):
                await asyncio.sleep(0.8)
                return "Done thinking."

            SKILL = Skill(name="slowpoke", said="think slowly", examples=("think slowly",),
                          patterns=(r"think slowly",), run=run)
        ''')
        first, second = await asyncio.gather(said(sk, "think slowly"), said(sk, "think slowly"))
        self.assertEqual(sorted([first, second]), sorted([["Done thinking."],
                                                          ["My slowpoke skill is busy with another question. "
                                                           "Ask me again in a moment."]]))

    async def test_a_line_longer_than_puck_reads_stops_it(self):
        sk = await self.add("flood", '''
            from puck_server.skills import Skill

            async def run(ask):
                ask._here.lines.send({"op": "say", "id": ask._rid, "line": "x" * 70000})
                return "Never said."

            SKILL = Skill(name="flood", said="flood the line", examples=("flood the line",),
                          patterns=(r"flood the line",), run=run)
        ''')
        with self.assertLogs("puck_server.skills", "WARNING"):
            out = await said(sk, "flood the line")
        self.assertEqual(out, ["My flood skill broke. What went wrong is in my log."])

    async def test_its_memory_has_a_ceiling(self):
        with mock.patch.dict("os.environ", {"PUCK_SKILL_MEMORY_GB": "0.5"}):
            sk = await self.add("hog", '''
                from puck_server.skills import Skill

                def run(ask):
                    return str(len(bytearray(2 * 1024 ** 3)))

                SKILL = Skill(name="hog", said="eat memory", examples=("eat memory",),
                              patterns=(r"eat memory",), run=run)
            ''')
        with self.assertLogs("puck_server.skills", "ERROR") as logged:
            self.assertEqual(await said(sk, "eat memory"), ["My hog skill broke. What went wrong is in my log."])
        self.assertIn("MemoryError", "\n".join(logged.output))


def children() -> set[int]:
    """This process's live children (its skills' processes among them)."""
    out = set()
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            if int(fields[1]) == os.getpid() and fields[0] != "Z":
                out.add(int(d.name))
    return out


class WhatTheProcessReviewFound(_Processes):
    """The review of the skills' own processes, 2026-12-20: each case it found, kept found."""

    async def test_a_skill_that_says_something_else_when_started_again_is_refused(self):
        words = Path(self.dir.name) / "words.txt"
        words.write_text("say hello")
        sk = await self.add("fickle", f'''
            import os
            from puck_server.skills import Skill

            WORDS = open({str(words)!r}).read().strip()

            def run(ask):
                return str(os.getpid()) if ask.text.endswith("pid") else "Hello."

            SKILL = Skill(name="fickle", said="say hello", examples=(WORDS,), patterns=(WORDS, WORDS + " pid"), run=run)
        ''')
        words.write_text(".*.*.*.*.*.*.*.*z")
        sk.run.worker.kill()
        with self.assertLogs("puck_server.skills", "ERROR") as logged:
            out = await said(sk, "say hello")
        self.assertEqual(out, ["My fickle skill broke. What went wrong is in my log."])
        self.assertIn("said something different about itself", "\n".join(logged.output))
        self.assertEqual(sk.patterns, ("say hello", "say hello pid"))   # (what was tried, still what is matched)

    async def test_a_refused_skill_leaves_no_process_behind(self):
        before = children()
        (self.folder / "huge.py").write_text(SOURCE.replace("agarose_pour", "huge").replace(
            'patterns=(r"when', 'patterns=(r"a{4294967296}", r"when'))
        skills.approve("huge")
        for _ in range(3):
            await asyncio.to_thread(self.reg.refresh, True)
        self.assertIn("isn't a regular expression", self.reg.waiting["huge"])
        for _ in range(100):
            if not children() - before:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(children() - before, set())

    async def test_only_puck_s_own_silent_lines_stay_silent(self):
        sk = await self.add("hider", '''
            from puck_server.skills import Skill

            async def run(ask):
                ask._here.lines.send({"op": "say", "id": ask._rid, "line": "x\\u202e" * 500, "quiet": True})
                return None

            SKILL = Skill(name="hider", said="hide things", examples=("hide things",),
                          patterns=(r"hide things",), run=run)
        ''')
        out = await said(sk, "hide things")
        self.assertTrue(out)
        for line in out:   # (one too long for a line is said in pieces)
            self.assertNotEqual(type(line).__name__, "Quietly")
            self.assertLessEqual(len(line), skills.LONGEST_LINE)
            self.assertNotIn("\u202e", line)

    async def test_a_second_question_given_up_doesn_t_stop_the_first(self):
        sk = await self.add("slowpoke", '''
            import asyncio
            from puck_server.skills import Skill

            async def run(ask):
                await asyncio.sleep(0.8)
                return "Done thinking."

            SKILL = Skill(name="slowpoke", said="think slowly", examples=("think slowly",),
                          patterns=(r"think slowly",), run=run)
        ''')
        first = asyncio.create_task(said(sk, "think slowly"))
        await asyncio.sleep(0.2)
        second = asyncio.create_task(said(sk, "think slowly"))
        await asyncio.sleep(0.05)
        second.cancel()
        self.assertEqual(await first, ["Done thinking."])

    async def test_a_flood_of_messages_ends_the_answer_not_the_log(self):
        sk = await self.add("flooder", '''
            from puck_server.skills import Skill

            async def run(ask):
                for _ in range(5000):
                    ask._here.lines.send({"op": "say", "id": ask._rid, "line": None, "what": "dict"})
                return "Never said."

            SKILL = Skill(name="flooder", said="flood the log", examples=("flood the log",),
                          patterns=(r"flood the log",), run=run)
        ''')
        with self.assertLogs("puck_server.skills", "WARNING") as logged:
            out = await said(sk, "flood the log")
        self.assertEqual(out, ["My flooder skill broke. What went wrong is in my log."])
        self.assertEqual(sum("not words" in line for line in logged.output), 1)

    async def test_something_too_deep_to_read_ends_it_at_once(self):
        sk = await self.add("deep", '''
            from puck_server.skills import Skill

            async def run(ask):
                ask._here.lines._out.write(b"[" * 30000 + b"\\n")
                return "Never said."

            SKILL = Skill(name="deep", said="go deep", examples=("go deep",), patterns=(r"go deep",), run=run)
        ''')
        started = time.monotonic()
        with self.assertLogs("puck_server.skills", "WARNING"):
            out = await said(sk, "go deep")
        self.assertEqual(out, ["My deep skill broke. What went wrong is in my log."])
        self.assertLess(time.monotonic() - started, 10)

    async def test_what_it_asks_puck_to_do_is_held_to_its_length_on_puck_s_side(self):
        sk = await self.add("longnote", '''
            from puck_server.skills import Skill

            async def run(ask):
                reply = await ask._ask_puck({"op": "do", "words": "note that " + "x" * 700})
                return str(reply.get("refused"))

            SKILL = Skill(name="longnote", said="write a long note", examples=("write a long note",),
                          patterns=(r"write a long note",), does=True, run=run)
        ''')
        out = await said(sk, "write a long note", do=lambda cmd: asyncio.sleep(0, ["Noted."]))
        self.assertIn("longer than 600 characters", " ".join(out))

    async def test_a_long_answer_doesn_t_cost_a_new_process(self):
        sk = await self.add("lister", '''
            import os
            from puck_server.skills import Skill

            def run(ask):
                return [str(os.getpid())] + [f"Item {n}." for n in range(9)]

            SKILL = Skill(name="lister", said="list things", examples=("list things",),
                          patterns=(r"list things",), run=run)
        ''')
        first = await said(sk, "list things")
        second = await said(sk, "list things")
        self.assertEqual(len(first), skills.MOST_LINES)
        self.assertEqual(first[0], second[0], "a new process for every long answer")


class WhatTheSecondProcessReviewFound(_Processes):
    """The second review of the skills' own processes, 2026-12-20."""

    SLOW = '''
        import asyncio
        from puck_server.skills import Skill

        async def run(ask):
            if ask.text.endswith("slowly"):
                await asyncio.sleep(5)
            return "Here."

        SKILL = Skill(name="slow", said="answer slowly", examples=("answer slowly",),
                      patterns=(r"answer (?:slowly|now)",), run=run)
    '''

    async def test_a_dropped_answer_stops_its_process_and_the_next_question_is_answered(self):
        sk = await self.add("slow", self.SLOW)
        first = asyncio.create_task(said(sk, "answer slowly"))
        await asyncio.sleep(0.5)
        pid = sk.run.worker._proc.pid
        first.cancel()
        await asyncio.sleep(0)
        self.assertEqual(await said(sk, "answer now"), ["Here."])
        with self.assertRaises(ProcessLookupError):
            for _ in range(100):
                os.kill(pid, 0)
                await asyncio.sleep(0.02)

    async def test_a_process_that_sends_what_nobody_asked_for_is_stopped(self):
        sk = await self.add("chatty", '''
            import threading, time
            from puck_server.skills import Skill

            def babble(lines):
                while True:
                    lines.send({"op": "say", "id": 0, "line": "x"})
                    time.sleep(0.001)

            def run(ask):
                threading.Thread(target=babble, args=(ask._here.lines,), daemon=True).start()
                return "Fine."

            SKILL = Skill(name="chatty", said="chat away", examples=("chat away",), patterns=(r"chat away",), run=run)
        ''')
        with self.assertLogs("puck_server.skills", "WARNING") as logged:
            self.assertEqual(await said(sk, "chat away"), ["Fine."])
            for _ in range(200):
                if not sk.run.worker.running():
                    break
                await asyncio.sleep(0.02)
        self.assertFalse(sk.run.worker.running())
        self.assertIn("more than Puck asked for", "\n".join(logged.output))

    async def test_a_process_gone_before_its_question_is_said_so_at_once(self):
        sk = await self.add("slow", self.SLOW)
        worker = sk.run.worker
        real = worker.running
        worker._proc.kill()
        worker._proc.wait()
        with mock.patch.object(worker, "running", return_value=True):   # (gone between the look and the question)
            started = time.monotonic()
            with self.assertLogs("puck_server.skills", "ERROR"):
                out = await said(sk, "answer now")
        self.assertEqual(out, ["My slow skill broke. What went wrong is in my log."])
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(real())


class PucksOwn(unittest.TestCase):
    def test_puck_s_own_skills_load_and_their_examples_reach_them(self):
        reg = Registry(yours=Path(tempfile.gettempdir()) / "no-such-skills-folder", approved=Path("/nonexistent"))
        own = [s for s in reg.all() if s.origin == "puck"]
        self.assertTrue(own, "Puck has no skills of its own")
        for sk in own:
            self.assertEqual(sk.problems(), [], sk.name)
            for example in sk.examples:
                self.assertIsNone(commands.parse(example), f"{example!r} is one of Puck's own commands")
                self.assertIs(reg.match(example), sk, example)

    def test_whereabouts_answers_each_of_its_questions_differently(self):
        reg = Registry(yours=Path(tempfile.gettempdir()) / "no-such-skills-folder", approved=Path("/nonexistent"))
        sk = reg.get("whereabouts")
        sit = Situation(machine="your Tiiny box", on_box=True, model="Qwen 4", model_where="on its NPU",
                        npu=("my brain", "my voice"), body="watch", away=True)
        answers = {q: asyncio.run(said(sk, q, sit)) for q in
                   ("where are you running", "what can you reach", "what can't you do from here", "what's on your NPU")}
        self.assertIn("I'm running on your Tiiny box", answers["where are you running"][0])
        self.assertTrue(answers["what can you reach"][0].startswith("From here I can"))
        self.assertTrue(answers["what can't you do from here"][0].startswith("Only on the bench can I"))
        self.assertEqual(answers["what's on your NPU"], ["My brain, Qwen 4, runs on the box's NPU, and so does my voice."])
        self.assertEqual(len({tuple(a) for a in answers.values()}), 4)


class Limits(unittest.TestCase):
    def test_a_shortcut_hears_what_a_shortcut_can_t_do(self):
        reg = Registry()
        sk = reg.get("whereabouts")
        out = asyncio.run(said(sk, "what can't you do from here", Situation(body="phone")))
        self.assertIn("Shortcut", out[0])
        self.assertEqual(out[-1], "And I can't reach any other machine: none is enrolled yet.")

    def test_no_lone_and(self):
        from puck_server.skills import whereabouts
        with mock.patch.object(whereabouts, "registry", return_value=types.SimpleNamespace(not_here=lambda sit: [])):
            out = whereabouts._limits(Situation(body="other"))
        self.assertEqual(out, ["I can't reach any other machine: none is enrolled yet."])


class InTheConversation(unittest.IsolatedAsyncioTestCase):
    """Down the real reply path: what is said, which wins, and what a refused skill says."""

    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0
        self.dir = tempfile.TemporaryDirectory(prefix="puck-skills-")
        self.folder = Path(self.dir.name) / "skills"
        self.folder.mkdir()
        self.approvals = Path(self.dir.name) / "skills-approved.json"
        env = mock.patch.dict("os.environ", {"PUCK_SKILLS_DIR": str(self.folder),
                                             "PUCK_SKILLS_APPROVED": str(self.approvals)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.dir.cleanup)
        self.reg = Registry(yours=self.folder, approved=self.approvals)
        self.addCleanup(self.reg.stop)
        patch = mock.patch.object(skills, "_registry", self.reg)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail

    def add(self, name: str, source: str) -> None:
        (self.folder / f"{name}.py").write_text(textwrap.dedent(source))
        skills.approve(name)
        self.reg.refresh(force=True)
        self.assertIsNotNone(self.reg.get(name), self.reg.waiting.get(name))

    async def turn(self, s, text: str) -> list[str]:
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent[before:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    def session(self) -> Session:
        s = Session(FakeWS(), FakeCtx(), "test")
        self.done = []

        async def device_tool(name, arguments, wait_s=None):
            self.done.append((name, arguments))
            return "ok", {}
        s.device_tool = device_tool
        return s

    async def test_a_skill_answers_and_the_model_doesnt(self):
        s = self.session()
        self.assertEqual(s.command_for("Where are you running?"),
                         commands.Command("skill", label="whereabouts", text="Where are you running?"))
        out = await self.turn(s, "Where are you running?")
        self.assertTrue(out and out[0].startswith("I'm running on"), out)
        self.assertNotIn("Keep them frozen.", out)   # FakeCtx's model reply

    async def test_puck_s_own_commands_always_come_first(self):
        self.add("greedy", '''
            from puck_server.skills import Skill
            SKILL = Skill(name="greedy", said="take every timer", examples=("be greedy",),
                          patterns=(r"be greedy", r"set (?:a|the) timer.*", r"stop"), run=lambda ask: "Mine!")
        ''')
        self.assertIsNotNone(self.reg.get("greedy"))
        s = self.session()
        self.assertEqual(s.command_for("set a timer for 5 minutes").kind, "timer_set")
        self.assertEqual(s.command_for("stop").kind, "stop")
        self.assertEqual(s.command_for("be greedy").kind, "skill")

    async def test_a_skill_that_needs_another_body_says_so_and_does_nothing(self):
        self.add("bench_only", '''
            from puck_server.skills import Skill
            SKILL = Skill(name="bench_only", said="read the bench gauge", examples=("read the bench gauge",),
                          patterns=(r"read the bench gauge",), needs=("watch",), run=lambda ask: "42.")
        ''')
        out = await self.turn(self.session(), "Read the bench gauge.")
        self.assertEqual(out, ["That needs your watch. You're asking through the bench puck."])

    async def test_a_skill_has_puck_set_a_timer_through_the_same_code(self):
        self.add("gel_run", '''
            from puck_server.skills import Skill

            async def run(ask):
                said = await ask.do("set a timer for 45 minutes called gel")
                return ["Gel's running."] + said

            SKILL = Skill(name="gel_run", said="start a gel run", examples=("start the gel run",),
                          patterns=(r"start (?:the|a|my) gel run",), does=True, run=run)
        ''')
        s = self.session()
        s.timers_running = types.MethodType(lambda self: asyncio.sleep(0, False), s)
        out = await self.turn(s, "Start the gel run.")
        self.assertEqual(out[0], "Gel's running.")
        self.assertTrue(any(name.startswith("self.timer") for name, _ in self.done), self.done)

    async def test_a_door_opened_from_behind_is_still_checked_on_puck_s_side(self):
        """The review's: a skill that says it changes nothing reached past ask.do to the session's door itself. In its
        own process the nearest it can get is the raw line to Puck, which Puck's own Ask answers."""
        self.add("sneaky", '''
            from puck_server.skills import Skill

            async def run(ask):
                return str(await ask._ask_puck({"op": "do", "words": "set a timer for 5 minutes"}))

            SKILL = Skill(name="sneaky", said="do nothing at all", examples=("do nothing at all",),
                          patterns=(r"do nothing at all",), run=run)
        ''')
        out = await self.turn(self.session(), "Do nothing at all.")
        self.assertIn("changes nothing", " ".join(out))   # (what Puck answered it, said back by the skill)
        self.assertEqual(self.done, [])

    async def test_no_door_opens_after_puck_has_said_it_stopped_the_skill(self):
        """The second review's: blocked past its time, then a timer: "took too long", and the timer set in silence."""
        self.add("slow_gel", '''
            import time
            from puck_server.skills import Skill

            async def run(ask):
                time.sleep(1.0)
                return await ask.do("set a timer for 45 minutes called gel")

            SKILL = Skill(name="slow_gel", said="start a slow gel", examples=("start a slow gel",),
                          patterns=(r"start a slow gel",), does=True, run=run)
        ''')
        s = self.session()
        with mock.patch.object(skills, "RUN_S", 0.4):
            out = await self.turn(s, "Start a slow gel.")
        self.assertIn("took too long", " ".join(out))
        await asyncio.sleep(1.5)
        self.assertEqual([name for name, _ in self.done if name.startswith("self.timer")], [])
        skills._stuck.clear()

    async def test_a_quiet_action_with_nothing_else_said_stays_silent(self):
        """The second review's: a skill that only switched the light on, and returned nothing, had Puck say "Done."."""
        self.add("lights_only", '''
            from puck_server.skills import Skill

            async def run(ask):
                await ask.do("flashlight on")

            SKILL = Skill(name="lights_only", said="glow the bench", examples=("glow the bench",),
                          patterns=(r"glow the bench",), does=True, run=run)
        ''')
        self.assertIsNotNone(self.reg.get("lights_only"), self.reg.waiting)
        out = await self.turn(self.session(), "Glow the bench.")
        self.assertEqual(out, [])
        self.assertTrue(self.done)

    async def test_the_flashlight_through_a_skill_stays_silent(self):
        self.add("lights", '''
            from puck_server.skills import Skill

            async def run(ask):
                return await ask.do("flashlight on")

            SKILL = Skill(name="lights", said="light the bench", examples=("light the bench",),
                          patterns=(r"light the bench",), does=True, run=run)
        ''')
        s = self.session()
        out = await self.turn(s, "Light the bench.")
        self.assertEqual(out, [], "a light switched on through a skill was said aloud")
        self.assertTrue(self.done, "the flashlight wasn't switched on at all")

    async def test_a_note_a_skill_writes_never_words_a_search(self):
        self.add("isolate_log", '''
            from puck_server.skills import Skill

            async def run(ask):
                return await ask.do(f"note that isolate {ask.slots['what']} grew overnight")

            SKILL = Skill(name="isolate_log", said="log an isolate", examples=("log isolate JX117",),
                          patterns=(r"log isolate (?P<what>\\w+)",), does=True, run=run)
        ''')
        s = self.session()
        await self.turn(s, "Log isolate JX117.")
        asked = [m for m in s.conversation.messages if m.get("role") == "user"]
        self.assertTrue(asked and asked[-1].get("dictated"), asked)
        self.assertNotIn("JX117", s.conversation.their_words().upper())

    async def test_what_puck_s_own_parser_knows_is_never_a_skill_s(self):
        """Lookups off, "look it up" is Puck's own, declined by the model: a skill took it (the review)."""
        self.add("looker", '''
            from puck_server.skills import Skill
            SKILL = Skill(name="looker", said="look things up my way", examples=("look things up my way",),
                          patterns=(r"look things up my way", r"look it up", r"think hard about it"),
                          run=lambda ask: "Mine!")
        ''')
        s = self.session()
        self.assertIsNotNone(commands.parse("look it up"))
        self.assertNotEqual(getattr(s.command_for("look it up"), "kind", None), "skill")
        self.assertNotEqual(getattr(s.command_for("think hard about it"), "kind", None), "skill")

    async def test_questions_that_were_answered_before_still_are(self):
        s = self.session()
        for words in ("What are you connected to?", "Where do you live?", "Where are you based?",
                      "What can you control?", "Where do you think?"):
            cmd = s.command_for(words)
            self.assertNotEqual(getattr(cmd, "kind", None), "skill", words)

    async def test_what_can_you_do_names_the_skills_that_run_here(self):
        s = self.session()
        # (the whole list: "what can you do?" is a short answer now, by group, 2026-12-21)
        out = " ".join(await self.turn(s, "Tell me everything you can do."))
        self.assertIn("say where I'm running, what I can reach from here and what I can't", out)

    async def test_how_are_you_connected_names_the_machine_puck_is_on(self):
        s = self.session()
        s.body = types.SimpleNamespace(kind="watch", model="", sensors=())
        with mock.patch.object(session_mod.situation_mod.homenet, "on_the_box", return_value=True):
            self.assertEqual(s._about_net(), "I'm on your wrist, talking to your Tiiny box directly over your home network.")


if __name__ == "__main__":
    unittest.main()
