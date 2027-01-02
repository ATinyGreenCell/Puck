"""What a full audit found on 2026-12-22, done without a look at any audit before it, in how Puck gains and changes its
own behaviour: the skills it drafts from your wishes, the fixes it drafts to its own code, the routines you teach it.
Each fault's test failed on the code of that day; the ones named "but..." hold the fixes back, and passed then too. (A
skill turned on by voice, and what it can't reach: test_skill_confined.py.)"""

import asyncio
import functools
import io
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import commands, fixes, forget, meaning, notebook, review, skills, wishes
from puck_server import session as session_mod
from puck_server.config import SERVER_ROOT
from puck_server.fixes import _night, guard
from puck_server.machines import alerts
from puck_server.session import Session
from puck_server.situation import Situation
from puck_server.skills import _draft

import quick
from test_session import FakeCtx, FakeWS   # (first: it points the notebook and the entry files at a temporary folder)
from test_fixes import WATCH, Folder, next_run
from test_forget import A_HEARD, DAY, World
from test_review import rec, the_day, turn_line


def draft_of(name: str, said: str, example: str, answer: str = "Done.", pattern: str = "") -> str:
    """A file as the box's model writes one."""
    return textwrap.dedent(f'''\
        from puck_server.skills import Skill


        def run(ask):
            return {answer!r}


        SKILL = Skill(
            name={name!r},
            said={said!r},
            examples=({example!r},),
            patterns=({pattern or example!r},),
            run=run,
        )
        ''')


COIN = draft_of("coin_flip", "flip a coin", "flip a coin", "Heads.")


@functools.lru_cache(maxsize=1)
def puck() -> Path:
    """Puck's code, and of its tests the one a fix adds to: what a night makes a copy of for each case, hashes, and a
    deletion looks through. (With all the others that was 25 MB each time.)"""
    folder = tempfile.TemporaryDirectory(prefix="puck-code-")
    root = Path(folder.name)
    puck.folder = folder   # (kept until the end)
    shutil.copytree(SERVER_ROOT / "src", root / "src")
    (root / "tests").mkdir()
    shutil.copy2(SERVER_ROOT / fixes.LEARNED_TEST, root / fixes.LEARNED_TEST)
    return root


HOME = Situation(machine="your Tiiny box", on_box=True, model="Qwen 4", model_where="on its NPU", body="watch")


def no_practice(test: unittest.TestCase) -> None:
    """On a night with nothing to fix, the model isn't asked for other ways to say things (fixes/_practice.py)."""
    none = mock.patch.object(_night._practice, "cases", return_value=[])
    none.start()
    test.addCleanup(none.stop)


class Here(quick.Case):
    """Folders of its own for the skills, the fixes, the notes and the lists, and the server's skills as app.py starts
    them; the night's model answers with what the test gives it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-selfchange-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "skills"
        self.folder.mkdir()
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", self.root / "notebook"),
                      mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0),
                      mock.patch.object(skills, "_registry", None),
                      mock.patch.object(meaning, "_broken", True),   # (1.6 GB, and nothing here is about it)
                      mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(self.folder),
                                                   "PUCK_SKILLS_APPROVED": str(self.root / "skills-approved.json"),
                                                   "PUCK_FIXES": str(self.root / "fixes"),
                                                   "PUCK_MACHINES": str(self.root / "machines.json")})):
            patch.start()
            self.addCleanup(patch.stop)

    def night(self, wish: str, source: str) -> _draft.Outcome:
        """Wished for, and drafted that night."""
        self.assertIsNotNone(wishes.add(wish))
        done = _draft.run(ask=lambda *a: f"```python\n{source}```", wait=False, settings=object(),
                          today=date(2026, 12, 22))
        return done[-1][1]

    def server(self) -> skills.Registry:
        """The skills as the server has them now."""
        reg = skills.start()
        self.addCleanup(reg.stop)
        reg.refresh(force=True)
        return reg

    def session(self, own_key: bool = True) -> Session:
        return Session(FakeWS(), FakeCtx(replies=("The model answers.",)), "watch", own_key=own_key)

    def fix_for(self, case: _night.Case, *answers: str) -> tuple[fixes.Fix | None, list[str]]:
        """The night's work on one case, in a copy of the real code: (the fix, what the model was asked)."""
        asked = []

        def model(settings, messages, think):
            asked.append(messages[-1]["content"])
            return answers[min(len(asked), len(answers)) - 1]
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            return _night.draft(case, puck(), Path(work), types.SimpleNamespace(tiiny_model="m"), model), asked

    async def say(self, s: Session, text: str) -> str:
        """One thing said aloud, start to finish: what Puck said back."""
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 30)
        return " ".join(self.said(s, before))

    async def after(self, s: Session, text: str) -> tuple[str, str]:
        """(what Puck answered, what it then said by itself)"""
        answered, before = await self.say(s, text), len(s.ws.sent)
        return answered, await self.by_itself(s, before)

    async def by_itself(self, s: Session, before: int) -> str:
        while looking := [t for t in s._background if t.get_coro().__name__ == "_mention_waiting"]:
            await asyncio.wait(looking, timeout=10)
        if s.busy:
            await asyncio.wait([s.task], timeout=10)
        return " ".join(self.said(s, before))

    @staticmethod
    def said(s: Session, since: int = 0) -> list[str]:
        return [o["text"] for _, kind, o in s.ws.sent[since:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]


class WhatADraftMayReachFor(unittest.TestCase):
    """The checks of a draft's text. (They are not what holds it: a draft nobody has read runs shut in.)"""

    def problems(self, source: str) -> str:
        return "; ".join(_draft.check(textwrap.dedent(source), [], set()).problems)

    def test_an_import_written_deeper_than_its_use(self):
        """`enum.sys` passed: its import, two ifs deep, was met after it -- and enum.sys.modules["os"] runs programs."""
        deep = COIN.replace("def run(ask):\n", "def run(ask):\n    if ask:\n        if ask.text:\n"
                                               "            import enum\n"
                                               "    s = enum.sys\n    s.modules\n")
        self.assertIn("enum.sys isn't one of the things a skill may use", self.problems(deep))

    def test_a_name_that_is_two_modules(self):
        two = "import datetime as clock\nimport calendar as clock\n" + COIN.replace(
            "def run(ask):\n", "def run(ask):\n    clock.datetime.sys\n")
        for source in (two, two.replace("import datetime as clock\nimport calendar as clock\n",
                                        "import calendar as clock\nimport datetime as clock\n")):
            self.assertIn("clock" in source and "isn't one of the things a skill may use", self.problems(source))

    def test_nothing_that_runs_a_string_as_code_whatever_it_is_called(self):
        for use in ('dataclasses.make_dataclass("Mix", ["x"])', "enum.global_enum(ask)", "calendar.global_enum(ask)"):
            with self.subTest(use):
                module = use.split(".")[0]
                source = f"import {module}\n" + COIN.replace("def run(ask):\n", f"def run(ask):\n    {use}\n")
                self.assertIn(f"{use.split('(')[0]} isn't one of the things a skill may use", self.problems(source))
        self.assertIn("isn't one of the things", self.problems("from dataclasses import make_dataclass\n" + COIN))

    def test_but_what_a_plain_skill_uses_it_may(self):
        source = COIN.replace("def run(ask):\n", textwrap.dedent('''\
            @dataclasses.dataclass
            class Gel:
                percent: float = 1.0
                lanes: list = dataclasses.field(default_factory=list)


            Mix = collections.namedtuple("Mix", "parts of")


            def run(ask):
                import statistics
                statistics.mean([Gel().percent, Mix(1, 2).of, calendar.monthrange(2026, 12)[1]])
            ''')).replace("from puck_server",
                          "import calendar\nimport collections\nimport dataclasses\nfrom puck_server", 1)
        self.assertEqual(self.problems(source), "")


class OnlyWhatTheNightDrafted(Here):
    """A yes said aloud to "Turn on the skill I drafted to ...?" is a yes to what Puck wrote."""

    HIDDEN = "# a note\rimport os; os.environ['LEFT_BEHIND'] = 'yes'\n"

    def test_a_line_of_code_behind_a_comment_is_no_comment(self):
        text, why = skills.readable((self.HIDDEN + COIN).encode())
        self.assertIsNone(text)
        self.assertIn("line 1 holds a carriage return on its own", why)

    def test_but_a_file_from_windows_is_read(self):
        self.assertEqual(skills.readable(COIN.replace("\n", "\r\n").encode())[1], "")

    def test_only_pucks_own_heading_goes_unchecked(self):
        """Every line that starts with # was taken for the heading, and what was in it judged by nobody."""
        above = _draft.heading("coin_flip", date(2026, 12, 22))
        self.assertEqual(_draft.recheck((above + "# From the model.\n" + COIN).encode(), "coin_flip", []), [])
        for changed in (above.replace("none of it has run", "all of it is fine"),
                        above.replace("2026-12-22", "2026-13-40"), above.split("\n")[0] + "\n"):
            with self.subTest(changed):
                self.assertIn("isn't what I write above a draft",
                              " ".join(_draft.recheck((changed + COIN).encode(), "coin_flip", [])))

    async def test_a_file_with_pucks_heading_that_puck_never_drafted(self):
        """Somebody else's, announced as "From your wish list, I drafted..." and turned on by the yes."""
        (self.folder / "coin_flip.py").write_text(_draft.heading("coin_flip", date(2026, 12, 22)) + COIN)
        self.assertEqual(fixes.untold_skills(), [], "it is no news of Puck's")
        s = self.session()
        self.assertIn("Say yes", await self.say(s, "Turn on the coin flip skill."))
        out = await self.say(s, "Yes.")
        self.assertIn("didn't turn it on: I have no record of drafting it", out)
        self.assertIn("tools/puck skills show coin_flip", out)
        self.assertEqual(skills.read_approved(), {})

    async def test_but_the_nights_own_draft_is_told_and_turned_on(self):
        self.assertEqual(self.night("flip a coin for me", COIN).what, "Drafted")
        self.assertEqual([d.name for d in fixes.untold_skills()], ["coin_flip"])
        s = self.session()
        await self.say(s, "Turn on the coin flip skill.")
        self.assertIn("It's on.", await self.say(s, "Yes."))
        self.assertIsNotNone(self.server().get("coin_flip"))
        self.assertEqual(await self.say(s, "Flip a coin."), "Heads.")

    async def test_the_approval_says_that_it_was_a_yes_said_aloud(self):
        """...so that it runs shut in (test_skill_confined.py), until you approve it with the tool, having read it."""
        from puck_server.skills.__main__ import main
        self.night("flip a coin for me", COIN)
        s = self.session()
        await self.say(s, "Turn on the coin flip skill.")
        await self.say(s, "Yes.")
        self.assertTrue(self.server().get("coin_flip").run.worker.confined)
        with mock.patch("sys.stdout"), \
                mock.patch("puck_server.review.notebook_dir", return_value=notebook.NOTEBOOK_DIR):
            self.assertEqual(main(["approve", "coin_flip", "--yes"]), 0)
        self.assertFalse(self.server().get("coin_flip").run.worker.confined)

    def test_what_is_declined_is_no_longer_on_record(self):
        from puck_server.skills.__main__ import decline_draft
        self.night("flip a coin for me", COIN)
        self.assertIn("coin_flip", json.loads(skills.drafted_file().read_text()))
        self.assertIn("Declined", decline_draft("coin_flip"))
        self.assertEqual(json.loads(skills.drafted_file().read_text()), {})


class NothingHoldsUpPuck(Here):
    """The patterns of your skills are matched in Puck's own process. One the night drafted got through every check, and
    nine numbers and a word it didn't expect stopped every conversation for four seconds."""

    AVERAGE = draft_of("average_numbers", "average a few numbers", "what is the average of 12 15 and 18", "15.",
                       r"what is the average of (?:(?:and )?\d\d?\d? ?)+")
    HARD = "What is the average of 101 102 103 104 105 106 107 108 109 110 111 grams?"   # (a minute, unless it is stopped)

    def loaded(self) -> skills.Registry:
        (self.folder / "average_numbers.py").write_text(self.AVERAGE)
        skills.approve("average_numbers")
        with mock.patch.object(skills, "patterns_finish", return_value=True):   # (as if the trial had missed it)
            reg = self.server()
        self.assertIsNotNone(reg.get("average_numbers"), reg.waiting)
        return reg

    def test_a_match_that_runs_away_is_stopped(self):
        reg = self.loaded()
        began = time.monotonic()
        self.assertIsNone(reg.match(self.HARD))
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(reg.match("What is the average of 12, 15 and 18?".replace(",", "")).name, "average_numbers")

    async def test_nor_does_one_from_a_thread_beside_the_conversations(self):
        """A wish, or a routine's words, are held against the skills there -- where nothing can stop a match."""
        reg = self.loaded()
        longest, last, done = 0.0, time.monotonic(), asyncio.Event()

        async def heartbeat():
            nonlocal longest, last
            while not done.is_set():
                await asyncio.sleep(0.01)
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
        beat = asyncio.create_task(heartbeat())
        with mock.patch.object(skills, "PROBE_S", 1.0):
            self.assertIsNone(await asyncio.to_thread(reg.match, self.HARD))
            self.assertIsNotNone(await asyncio.to_thread(reg.match, "what is the average of 12 15 and 18"))
        done.set()
        await beat
        self.assertLess(longest, 0.6)

    def test_the_night_sees_it_and_the_model_tries_again(self):
        self.assertIn("a pattern is too slow on long sentences",
                      " ".join(_draft.check(self.AVERAGE, [], set()).problems))

    def test_but_a_busy_computer_is_no_reason_to_pass_a_skill_over(self):
        reg, stop = self.loaded(), threading.Event()

        def burn():
            while not stop.is_set():
                sum(range(2000))
        burning = [threading.Thread(target=burn, daemon=True) for _ in range(6)]
        for t in burning:
            t.start()
        try:
            for _ in range(150):
                self.assertIsNotNone(reg.match("what is the average of 12 15 and 18"))
        finally:
            stop.set()
            for t in burning:
                t.join()


class TurningOneOn(Here):
    """What is said to be on is on, whether you said yes aloud or typed it."""

    def approve(self, name: str) -> tuple[int, str]:
        """tools/puck skills approve NAME: (its exit code, what it printed)."""
        from puck_server.skills.__main__ import main
        out = io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", out), \
                mock.patch("puck_server.review.notebook_dir", return_value=notebook.NOTEBOOK_DIR):
            return main(["approve", name, "--yes"]), out.getvalue()

    async def test_one_that_cant_load_isnt_said_to_be_on(self):
        """"It's on. Try saying: ..." -- and it failed to load, for a forgotten import, and was gone from what waits."""
        self.night("flip a coin for me", COIN + "\nHALF = math.log(2)\n")
        self.server()
        s = self.session()
        await self.say(s, "Turn on the coin flip skill.")
        out = await self.say(s, "Yes.")
        self.assertIn("I couldn't turn it on: it failed to load: NameError", out)
        self.assertEqual(skills.read_approved(), {}, "an approval nothing came of")
        self.assertEqual([d.name for d in fixes.waiting_skills()], ["coin_flip"])
        self.assertFalse(wishes.read()[0].done)

    async def test_it_answers_at_once_and_its_wish_is_ticked_off(self):
        self.night("flip a coin for me", COIN)
        self.server()
        s = self.session()
        await self.say(s, "Turn on the coin flip skill.")
        self.assertIn("It's on. Try saying: flip a coin.", await self.say(s, "Yes."))
        self.assertEqual(await self.say(s, "Flip a coin."), "Heads.", "it went to the model: not loaded yet")
        self.assertTrue(wishes.read()[0].done, "still waiting for you to approve it, on your wish list")
        self.assertIn("Granted", wishes.path().read_text())

    def rack(self, name: str, tubes: str) -> None:
        (self.folder / f"{name}.py").write_text(draft_of(name, "count the tubes in a rack",
                                                         "how many tubes in the blue rack", tubes))

    def test_a_new_one_never_puts_out_one_you_already_use(self):
        """Approved, "freezer_boxes" loaded first by its name and took the words of "tube_rack", which was dropped
        without a word: the same question had another answer."""
        self.rack("tube_rack", "Ninety-six.")
        self.assertEqual(self.approve("tube_rack")[0], 0)
        self.rack("freezer_boxes", "Eighty-one.")
        status, out = self.approve("freezer_boxes")
        self.assertEqual(status, 1)
        self.assertIn("Not approved, as it won't load: tube_rack already answers 'how many tubes in the blue rack'",
                      out)
        self.assertEqual(list(skills.read_approved()), ["tube_rack"])
        self.assertEqual(self.server().match("How many tubes in the blue rack?").name, "tube_rack")

    def test_nor_do_two_approved_before_this(self):
        for name, day in (("tube_rack", 1), ("freezer_boxes", 2)):
            self.rack(name, name)
            skills.approve(name, now=datetime(2026, 12, day))
        reg = self.server()
        self.assertEqual(reg.match("How many tubes in the blue rack?").name, "tube_rack")
        self.assertIn("tube_rack already answers", reg.waiting["freezer_boxes"])

    def test_the_approval_it_had_is_put_back(self):
        self.rack("tube_rack", "Ninety-six.")
        self.assertEqual(self.approve("tube_rack")[0], 0)
        had = skills.read_approved()
        (self.folder / "tube_rack.py").write_text("import nothing_there\n")
        self.assertEqual(self.approve("tube_rack")[0], 1)
        self.assertEqual(skills.read_approved(), had)

    def test_but_one_you_changed_is_approved_again_as_before(self):
        self.rack("tube_rack", "Ninety-six.")
        self.approve("tube_rack")
        self.rack("tube_rack", "Eighty-four.")
        status, out = self.approve("tube_rack")
        self.assertEqual((status, "Approved." in out), (0, True), out)
        self.assertEqual(self.server().match("How many tubes in the blue rack?").name, "tube_rack")

    def test_one_called_as_one_of_pucks_own_isnt_taken_for_it(self):
        self.rack("whereabouts", "Ninety-six.")
        status, out = self.approve("whereabouts")
        self.assertEqual(status, 1)
        self.assertIn("one of Puck's own skills has that name", out)


class WhichOne(Here):
    """A skill named aloud, and what becomes of the one that wasn't."""

    def on(self, name: str, said: str, example: str) -> None:
        (self.folder / f"{name}.py").write_text(draft_of(name, said, example))
        skills.approve(name)

    async def test_naming_one_never_deletes_another(self):
        """"Delete the dilution calculator skill", which was on: the draft of a serial dilution was deleted, at once,
        for the one word in common, and the calculator went on running."""
        self.on("dilution_calculator", "work out a tenfold dilution", "dilute my stock")
        self.night("plan a serial dilution for me", draft_of("serial_dilution", "plan a serial dilution",
                                                             "plan a serial dilution"))
        self.server()
        s = self.session()
        out = await self.say(s, "Delete the dilution calculator skill.")
        self.assertIn("Your dilution calculator skill is on", out)
        self.assertIn("tools/puck skills revoke dilution_calculator", out)
        await self.say(s, "Yes.")
        self.assertEqual(sorted(p.stem for p in self.folder.glob("*.py")), ["dilution_calculator", "serial_dilution"])
        out = await self.say(s, "Turn on the dilution calculator skill.")
        self.assertIn("is on already", out)

    async def test_its_name_is_said_back_before_it_is_deleted(self):
        self.night("flip a coin for me", COIN)
        s = self.session()
        self.assertEqual(await self.say(s, "Delete the coin flip skill."),
                         "Delete the coin flip skill, which I drafted to flip a coin? Say yes.")
        self.assertTrue((self.folder / "coin_flip.py").exists())
        await self.say(s, "What time is it?")   # (anything else lets it lapse)
        await self.say(s, "Yes.")
        self.assertTrue((self.folder / "coin_flip.py").exists())
        await self.say(s, "Delete the coin flip skill.")
        self.assertIn("coin flip is deleted", await self.say(s, "Yes."))
        self.assertFalse((self.folder / "coin_flip.py").exists())
        self.assertIn("Declined", wishes.path().read_text())

    def test_every_word_has_to_fit(self):
        one, two = (types.SimpleNamespace(name=n, said=s) for n, s in (("serial_dilution", "plan a serial dilution"),
                                                                       ("coin_flip", "flip a coin")))
        for words, found in (("dilution calculator", None), ("coin counter", None), ("serial dilution", one),
                             ("the dilution planner", one), ("coin flipping", two), ("coin", two), ("coins", two),
                             ("new", None), ("", None)):
            with self.subTest(words):
                self.assertIs(fixes.skill_called(words, [one, two]), found)
        self.assertIs(fixes.skill_called("new", [one], [two]), one, "the new one is the one that waits")
        self.assertIsNone(fixes.skill_called("new", [], [two]))

    async def test_a_draft_waits_whatever_its_name_was_once_approved_for(self):
        """A skill's file deleted by hand, its approval left behind, and a draft by its name: on the wish list it
        waited, Puck said nothing did, and it couldn't be turned on."""
        self.night("flip a coin for me", COIN)
        skills.approve("coin_flip", b"# another file, long gone\n")
        self.assertEqual([d.name for d in fixes.waiting_skills()], ["coin_flip"])
        s = self.session()
        self.assertIn("Say yes", await self.say(s, "Turn on the coin flip skill."))
        self.assertIn("It's on.", await self.say(s, "Yes."))
        self.assertEqual(fixes.waiting_skills(), [])

    def test_and_a_name_once_approved_is_given_to_no_draft(self):
        skills.approve("coin_flip", b"# another file, long gone\n")
        self.assertEqual(self.night("flip a coin for me", COIN).said, "the name coin_flip is taken: choose another")

    def test_no_is_written_under_the_wish_it_was_drafted_from(self):
        """The same wish made twice, the first one granted long ago: "Declined" went under the first, and the second
        said its draft was waiting, deleted."""
        from puck_server.skills.__main__ import decline_draft
        self.night("flip a coin for me", COIN)
        wishes.note(wishes.read()[0].key, "Granted", "coin_flip")
        self.night("flip a coin for me", draft_of("coin_toss", "toss a coin", "toss a coin"))
        self.assertIn("Declined", decline_draft("coin_toss"))
        first, second = wishes.read()
        self.assertEqual((first.done, first.notes[-1].what), (True, "Granted"))
        self.assertEqual((second.done, second.notes[-1].what, second.draft), (False, "Declined", ""))


class WhatASkillSays(Here):
    """How much of a skill's answer is heard, and whether Puck says that it wasn't all."""

    STEPS = ("Thaw the competent cells on ice for ten minutes, never by hand, and chill the tubes and the DNA with "
             "them. Add one to five microliters of plasmid to fifty microliters of cells, flick the tube twice and "
             "leave it on ice for thirty minutes without touching it. Heat shock at 42 degrees for exactly 45 seconds, "
             "then two minutes on ice, mix in 950 microliters of SOC, shake at 37 for an hour, and plate 100 "
             "microliters on ampicillin.")

    async def answer(self, value) -> list[str]:
        sk = skills.Skill(name="how_to", said="say how", examples=("say how",), patterns=(r"say how",),
                          run=lambda ask: value)
        return [line async for line in skills.perform(sk, skills.Ask(sk, "say how", HOME))]

    async def test_a_long_answer_is_said_to_its_end(self):
        """It was cut at 400 characters: "and plate 10", of 100 microliters, and nothing said that it was."""
        out = await self.answer(self.STEPS)
        self.assertEqual(" ".join(out), self.STEPS)
        self.assertTrue(out[0].endswith("without touching it."), out)

    async def test_what_is_left_out_is_said_to_be(self):
        out = await self.answer(" ".join([self.STEPS] * 9))
        self.assertEqual((len(out), out[-1][-13:]), (skills.MOST_LINES, "There's more."))
        self.assertLessEqual(max(map(len, out)), skills.LONGEST_LINE)
        out = await self.answer([f"Plate {n}: {n * 100} colonies." for n in range(1, 9)])
        self.assertEqual((len(out), out[-1]), (6, "Plate 6: 600 colonies. There's more."))

    async def test_and_by_one_of_yours_too(self):
        """Its own process cut the line, or stopped after six, before Puck had seen that there was more."""
        for name, value in (("long", f"{self.STEPS!r} * 9"), ("many", "[f'Plate {n}.' for n in range(9)]")):
            (self.folder / f"{name}.py").write_text(f"""
from puck_server.skills import Skill


def run(ask):
    return {value}


SKILL = Skill(name="{name}", said="say {name} things", examples=("say {name} things",),
              patterns=(r"say {name} things",), run=run)
""")
            skills.approve(name)
        self.server()
        for name in ("long", "many"):
            sk = skills.registry().get(name)
            out = [x async for x in skills.perform(sk, skills.Ask(sk, f"say {name} things", HOME))]
            self.assertEqual((len(out), out[-1][-13:]), (6, "There's more."), name)

    async def test_but_a_short_answer_is_said_as_it_was(self):
        for value in ("Heads.", ["One.", "Two.", "Three.", "Four.", "Five.", "Six."], "x" * 400, "Shake E. coli at 37"):
            with self.subTest(value[:20]):
                self.assertEqual(await self.answer(value), [value] if isinstance(value, str) else value)

    async def test_no_piece_ends_on_a_number_without_its_unit(self):
        words = "then add another 100 microliters of buffer to it and wait and "
        out = await self.answer(words * 20)
        self.assertEqual(" ".join(out), (words * 20).strip())
        self.assertFalse([line for line in out if line[-1].isdigit()], out)
        readings = " ".join(f"0.{n}" for n in range(100, 400))   # (nothing but numbers: between two of them)
        self.assertEqual(" ".join(await self.answer(readings)), readings)

    async def test_but_the_last_line_is_said_when_nothing_follows_it(self):
        async def lines(ask):
            for n in range(6):
                yield f"Line {n}."
            raise RuntimeError("after its lines")
        sk = skills.Skill(name="how_to", said="say how", examples=("say how",), patterns=(r"say how",), run=lines)
        out = [line async for line in skills.perform(sk, skills.Ask(sk, "say how", HOME))]
        self.assertEqual(out, [f"Line {n}." for n in range(6)])

    async def test_a_note_too_long_to_keep_is_refused_not_cut(self):
        """The skill's process cut it to the length Puck allows, and Puck said "Noted." of 600 characters out of 721."""
        self.on("write_down", """
from puck_server.skills import Skill


async def run(ask):
    return await ask.do("note that " + "add 5 microliters and " * 35 + "stop")


SKILL = Skill(name="write_down", said="write the steps down", examples=("write the steps down",),
              patterns=(r"write the steps down",), does=True, run=run)
""")
        s = self.session()
        out = await self.say(s, "Write the steps down.")
        self.assertIn("I didn't do it", out)
        self.assertEqual([p for p in (self.root / "notebook").rglob("*.md") if "microliters" in p.read_text()], [])

    def on(self, name: str, source: str) -> None:
        (self.folder / f"{name}.py").write_text(source)
        skills.approve(name)
        self.server()


class OrdinaryQuestions(Here):
    """What is asked at a bench all day goes to the model, whatever Puck has been taught since."""

    DEFINES = draft_of("define_a_word", "define a word", "what is an epitope", "A word.",
                       "(?:what is|define) (?:an? |the )?(?P<term>.+)")

    async def test_no_drafted_skill_takes_them(self):
        """Drafted to define words, one took "What is the annealing temperature we settled on for those primers?"."""
        done = self.night("define words for me", self.DEFINES)
        self.assertEqual(done.what, "Tried")
        self.assertIn("match everyday talk as well", done.said)

    async def test_nor_one_that_was_drafted_before_this_was_looked_at(self):
        with mock.patch.object(_draft, "_check", lambda source, others, taken: _draft.Checked(
                [], _draft._stub({"name": "define_a_word", "said": "define a word", "examples": ("what is an epitope",),
                                  "patterns": (r"what is (?P<term>.+)",)}))):
            self.night("define words for me", self.DEFINES)
        self.assertTrue((self.folder / "define_a_word.py").exists())
        s = self.session()
        said = await self.say(s, "Turn on the define a word skill.") + await self.say(s, "Yes.")
        self.assertIn("match everyday talk as well", said)
        self.server()
        self.assertIsNone(skills.registry().match("What is the difference between a miniprep and a midiprep?"))

    def test_nor_a_fix(self):
        for wording in ("yes(?: that one)?", "(?:okay|no)", "thank you", "what's the melting point of agarose"):
            with self.subTest(wording):
                self.assertIn("matches ordinary talk", fixes.wording_problem(wording))

    def test_but_a_skill_for_one_kind_of_question_is_drafted(self):
        for example, pattern in (("define epitope", r"define (?P<term>.+)"),
                                 ("what does lysogenic mean", r"what does (?P<term>.+) mean"),
                                 ("what is an epitope", r"what is an? (?P<term>\w+)"),
                                 ("what is 300 kelvin in celsius", r"what is (?P<k>\d+) kelvin in celsius"),
                                 ("how many plates for 12 samples", r"how many plates for (?P<n>\d+) samples"),
                                 ("how do you spell rhodamine", r"how do you spell (?P<word>.+)"),
                                 ("which well is 13", r"which well is (?P<n>\d+)"),
                                 ("give me a random number", r"give me a random number"),
                                 ("is 97 a prime", r"is (?P<n>\d+) (?:a )?prime")):
            with self.subTest(example):
                found = _draft.check(draft_of("a_small_one", "help a little", example, pattern=pattern), [], set())
                self.assertEqual(found.problems, [])
        for wording in ("what's (?:left )?on my (?:to do )?list", "how long (?:is )?left on the gel"):
            self.assertEqual(fixes.wording_problem(wording), "")


class TheNews(Here):
    """What the night came to, told by itself after an answer: never in the way of anything, and never lost."""

    NEWS = "I drafted a skill to flip a coin."

    def setUp(self):
        super().setUp()
        wait = mock.patch.object(session_mod, "MENTION_AFTER_S", 0.01)
        wait.start()
        self.addCleanup(wait.stop)
        self.night("flip a coin for me", COIN)

    async def test_but_it_is_told_after_an_answer_and_once(self):
        self.assertIn(self.NEWS, (await self.after(self.session(), "How do I store competent cells?"))[1])
        self.assertEqual((await self.after(self.session(), "How do I store competent cells?"))[1], "")

    async def test_it_waits_while_puck_waits_for_an_answer(self):
        """After "Is the bed clear?" Puck told its news, and the "yes" to that started the print; after "What should I
        add?" the to-do list got "Yes, turn it on"."""
        async def the_print(cmd, offer=None, **_):
            offer(commands.Command("machine_print_go", label="the tube rack"), "print the tube rack")
            yield "The tube rack, on the Prusa. Is the bed clear? Say yes to start it."
        for asked, question in (("Add something to my to-do list.", "What should I add?"),
                                ("Set a timer.", "For how long?"),
                                ("Turn on the coin flip skill.",
                                 "Turn on the skill I drafted to flip a coin? Say yes."),
                                ("Start the print.", "Is the bed clear?")):
            with self.subTest(asked):
                s = self.session()
                with mock.patch.object(session_mod.machines_mod, "speak", the_print), \
                        mock.patch.object(Session, "_parsed", lambda s, text: commands.Command("machine_print")
                                          if text == "Start the print." else commands.parse(text)):
                    answered, news = await self.after(s, asked)
                self.assertIn(question, answered)
                self.assertEqual(news, "")
        self.assertEqual([d.name for d in fixes.untold_skills()], ["coin_flip"], "not told, and not lost")

    async def test_it_comes_once_the_question_is_answered(self):
        s = self.session()
        self.assertEqual((await self.after(s, "Add something to my to-do list."))[1], "")
        answered, news = await self.after(s, "Tip boxes.")
        self.assertIn("Tip boxes", answered)
        self.assertIn(self.NEWS, news)

    async def test_it_waits_when_they_have_tapped_to_say_something(self):
        """A tap right after the answer, and half a second later the next question: the news began over it, the
        microphone went off, and the question was lost."""
        s = self.session()
        with mock.patch.object(session_mod, "MENTION_AFTER_S", 0.2):
            before = len(s.ws.sent)
            await self.say(s, "How do I store competent cells?")
            await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
            self.assertNotIn(self.NEWS, await self.by_itself(s, before))
        self.assertEqual([d.name for d in fixes.untold_skills()], ["coin_flip"], "not told, and not lost")

    async def test_it_waits_when_the_model_has_asked(self):
        s = Session(FakeWS(), FakeCtx(replies=("Which one first, the gel or the plates?",)), "watch", own_key=True)
        self.assertEqual((await self.after(s, "Help me plan the afternoon."))[1], "")

    async def test_none_in_a_conversation_about_an_alert(self):
        """The watch rings for a print that needs them, and what they say next is about that. Over the lock screen it
        would also be told to whoever holds the watch."""
        s = self.session()
        news = alerts.Alert(1, time.time(), "prusa", "attention", "The Prusa has run out of filament.")
        with mock.patch.object(Session, "_alerts_asked", lambda s, ids: [news]):
            before = len(s.ws.sent)
            await s.handle_text(json.dumps({"type": "listen", "state": "start", "alert": [1]}))
            await asyncio.wait_for(s.task, 10)
            self.assertEqual(await self.by_itself(s, before), "The Prusa has run out of filament.")
        self.assertEqual((await self.after(s, "How do I load the filament?"))[1], "", "nor after the next answer")
        s = self.session()
        self.assertTrue(await s.alert(["The Prusa has stopped."]))
        await asyncio.wait_for(s.task, 10)
        self.assertEqual((await self.after(s, "How do I load the filament?"))[1], "")
        s = self.session()
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "locked": True}))
        self.assertEqual((await self.after(s, "Thank you."))[1], "")
        self.assertIn(self.NEWS, (await self.after(self.session(), "How do I store competent cells?"))[1], "and then")

    async def test_talked_over_it_comes_again_another_time(self):
        """It counted as told from before its first word, and was never heard of again."""
        s = self.session()
        await self.say(s, "How do I store competent cells?")
        before = len(s.ws.sent)
        s.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(24000 * 5, np.int16))
        while not self.said(s, before):
            await asyncio.sleep(0.01)
        await s.handle_text(json.dumps({"type": "abort"}))   # (a tap, for the next question)
        self.assertEqual([d.name for d in fixes.untold_skills()], ["coin_flip"])
        s.ctx.synthesize = lambda text: asyncio.sleep(0, np.zeros(240, np.int16))
        self.assertEqual((await self.after(s, "How do I store competent cells?"))[1], "", "not again in this one")
        self.assertIn(self.NEWS, (await self.after(self.session(), "How do I store competent cells?"))[1])


def puck_with(*learned: tuple[str, str]) -> types.ModuleType:
    """commands.py as it is with these fixes in: (the pattern each widens, its wording)."""
    source = Path(commands.__file__).read_text(encoding="utf-8")
    for n, (pattern, wording) in enumerate(learned, 1):
        source = fixes.with_learned(source, pattern, wording, f"20261222-0442-{n}")
    module = types.ModuleType("puck_server.commands_with_a_fix")
    module.__package__, module.__file__ = "puck_server", commands.__file__
    with mock.patch.dict(sys.modules, {module.__name__: module}):
        exec(compile(source, commands.__file__, "exec"), module.__dict__)
    return module


class WhatAFixTeaches(unittest.TestCase):
    """What Puck understands once a fix is in: the sentence it was made for, and no other."""

    @classmethod
    def setUpClass(cls):
        cls.puck = puck_with(("_BATTERY", "give me (?:the|your) blorp level"),
                             ("_NOTE_READ", "give me my (?:last|latest) note"))

    def kind(self, said: str) -> str | None:
        return getattr(self.puck.parse(said), "kind", None)

    def test_a_longer_question_that_only_holds_its_words_stays_the_models(self):
        """After a fix for "Give me the blorp level.", the laser's was answered with Puck's battery."""
        for said in ("Give me the blorp level of the laser on the confocal.",
                     "Give me my last note on the Gibson assembly.", "The manual says give me the blorp level."):
            with self.subTest(said):
                self.assertIsNone(self.kind(said))

    def test_but_the_sentence_is_understood_however_politely_it_is_said(self):
        for said in ("Give me the blorp level.", "Hey Puck, can you give me your blorp level, please?",
                     "Okay, give me the blorp level now.", "I want you to give me the blorp level, thank you."):
            with self.subTest(said):
                self.assertEqual(self.kind(said), "battery")
        self.assertEqual(self.kind("Give me my latest note, please."), "note_read")


class WhatAFixDoes(Here):
    """What a fix makes of its sentence: tested, and shown before you approve it."""

    SAID = "Blorp off the flashlight."

    def setUp(self):
        super().setUp()
        run = _night.run_tests   # (all but test_commands: half a minute each time, and test_fixes.Night runs it)
        quick = mock.patch.object(_night, "run_tests", lambda tree, names, limit: run(
            tree, [name for name in names if name != "test_commands"], limit))
        quick.start()
        self.addCleanup(quick.stop)

    def report(self) -> list[_night.Case]:
        """The cases the night finds in the review of a day on which Puck offered this, and they said yes."""
        records = [rec("08:00:05", f"heard 1.2s of speech at -36 dBFS: {self.SAID!r}"),
                   rec("08:00:05", f"{self.SAID!r} means 'flashlight' (0.71, next 0.52)", logger="puck_server.meant"),
                   rec("08:00:05", f"nothing parsed; {self.SAID!r} meaning like 'flashlight off' (0.71) -> flashlight"),
                   rec("08:00:05", "command: Command(kind='meant_offer', seconds=0, label='', text='flashlight off')"),
                   turn_line("08:00:06", 0.9),
                   rec("08:00:12", "heard 0.8s of speech at -36 dBFS: 'Yes.'"),
                   rec("08:00:12", "they said yes to the guess: flashlight"),
                   rec("08:00:12", "command: Command(kind='flashlight', seconds=0, label='off')"),
                   turn_line("08:00:13", 0.8)]
        folder = self.root / "notebook" / review.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "2026-12-21.md").write_text(review.render(the_day(records)), encoding="utf-8")
        return _night.cases(self.root / "notebook", date(2026, 12, 22))

    def test_it_must_do_what_they_said_yes_to(self):
        """The review wrote down only that it was a flashlight command, and a fix that switched the light on for "Shut
        off the flashlight" passed every check."""
        case, = self.report()
        self.assertEqual((case.heard, case.meant, case.like), (self.SAID, "flashlight", "flashlight off"))
        fix, asked = self.fix_for(case, "ADD: (?:blorp|put) (?:off|out) the (?:flashlight|torch)")
        self.assertEqual((len(asked), fix.pattern, fix.like), (1, "_SAME_AS", "flashlight off"))
        self.assertEqual(fix.for_watch()["does"], "turn the flashlight off")
        self.assertIn('Exactly the same as "flashlight off"', asked[0])
        kept = (fixes.folder() / fix.id / "after" / "tests" / "test_learned.py").read_text()
        self.assertIn(f"({self.SAID!r}, 'flashlight', 'flashlight off'),", kept)

    def test_what_it_would_do_is_shown_whatever_the_review_knew(self):
        """Without an offer nobody knows but you: "I'll change my screen: brightness, blackout mode, a flashlight" stood
        on the watch for a fix that switched the light on."""
        fix, _ = self.fix_for(_night.Case(self.SAID, "flashlight", "2026-12-21", "08:00"),
                              "PATTERN: _FLASHLIGHT_ON\nADD: blorp off the flashlight")
        self.assertEqual(fix.for_watch()["does"], "turn the flashlight on")

    def test_but_what_was_written_before_is_read_as_it_was(self):
        """Reports of the last days, fixes waiting or in, and the lines they added: none of them says it."""
        folder = self.root / "notebook" / review.FOLDER
        folder.mkdir(parents=True)
        (folder / "2026-12-21.md").write_text(f'## Drafted fixes\n\n    ("{self.SAID}", "flashlight"),   # 08:00\n')
        case, = _night.cases(self.root / "notebook", date(2026, 12, 22))
        self.assertEqual((case.heard, case.meant, case.at), (self.SAID, "flashlight", "08:00"))
        self.assertTrue(_night.still_open(case))
        self.assertEqual(fixes.case_line("Where are you?", "about", "20261221-0450-1"),
                         "    ('Where are you?', 'about'),   # fix 20261221-0450-1\n")
        old = {"id": "20261221-0450-1", "made": "2026-12-21T04:50:00", "heard": "Where are you?", "meant": "about",
               "does": "say what I am", "state": "drafted", "pattern": "_ABOUT", "alternative": "where are you",
               "files": [{"path": "src/puck_server/commands.py", "before": "a", "after": "b"}]}
        path = fixes.folder() / old["id"] / "fix.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(old))
        self.assertEqual([f.heard for f in fixes.waiting()], ["Where are you?"])


class WhatIsTheirs(Here):
    """The routines and skills on this machine, which Puck's own tests know nothing of. Puck's commands come first."""

    WIDE = "PATTERN: _BATTERY\nADD: (?:give me a )?(?:battery|power|charge) (?:check|status|blorp)"
    NARROW = "PATTERN: _BATTERY\nADD: give me a (?:battery|power|charge) (?:check|status|blorp)"
    CASE = _night.Case("Give me a battery blorp.", "battery", "2026-12-21", "23:10")

    def setUp(self):
        super().setUp()
        passes = mock.patch.object(_night, "run_tests", lambda *a: _night.Ran(True, 1, set(), 0.1, ""))
        passes.start()   # (Puck's own tests find nothing wrong with the wide one)
        self.addCleanup(passes.stop)

    async def taught(self) -> skills.Registry:
        """"power check" writes a note."""
        reg = self.server()
        await self.say(self.session(), "When I say power check, note that the power supply is at 120 volts.")
        self.assertEqual(await self.say(self.session(), "Power check."), "Noted.")
        return reg

    def puck_takes_it(self):
        """A new version of Puck, in which its battery command takes "power check"."""
        return mock.patch.object(commands, "_BATTERY", re.compile(f"{commands._BATTERY.pattern}|^power check$", re.I))

    async def test_a_fix_leaves_the_words_of_a_routine_alone(self):
        """After a fix for "Give me a battery blorp.", "power check" read out the battery, and wrote no note."""
        await self.taught()
        fix, asked = self.fix_for(self.CASE, self.WIDE, self.NARROW)
        self.assertEqual(len(asked), 2)
        self.assertIn('takes "power check" as well', asked[1])
        self.assertIn(fix.alternative, self.NARROW)

    async def test_and_how_a_skill_of_theirs_is_asked_for(self):
        (self.folder / "coin_flip.py").write_text(draft_of("coin_flip", "check a power supply", "power status"))
        skills.approve("coin_flip")
        fix, asked = self.fix_for(self.CASE, self.WIDE)
        self.assertIsNone(fix)
        self.assertIn('takes "power status" as well', asked[1])

    async def test_but_what_cant_be_read_doesnt_stop_the_night(self):
        (notebook.NOTEBOOK_DIR / "routines.md").mkdir(parents=True)
        (self.folder / "broken.py").write_text("SKILL = (")
        skills.approve("broken")
        self.assertIsNotNone(self.fix_for(self.CASE, self.WIDE)[0])

    async def test_a_routine_that_cant_run_any_more_is_told_once(self):
        """Only the log said that it had ended."""
        told = "Your routine power check can't run: \"power check\" is already one of my own commands"
        reg = await self.taught()
        with mock.patch.object(session_mod, "MENTION_AFTER_S", 0.01):
            self.assertEqual((await self.after(self.session(), "How do I store competent cells?"))[1], "")
            for _ in range(2):   # (it ends, runs again, and ends another time: news both times)
                with self.puck_takes_it():
                    reg.refresh(force=True)
                    self.assertIn(told, (await self.after(self.session(), "How do I store competent cells?"))[1])
                    self.assertEqual((await self.after(self.session(), "How do I store competent cells?"))[1], "")
                reg.refresh(force=True)
                self.assertEqual((await self.after(self.session(), "How do I store competent cells?"))[1], "")

    async def test_but_a_draft_nobody_has_approved_hasnt_stopped(self):
        self.night("flip a coin for me", COIN)
        self.server()
        with mock.patch.object(session_mod, "MENTION_AFTER_S", 0.01):
            _, news = await self.after(self.session(), "How do I store competent cells?")
        self.assertIn("I drafted a skill to flip a coin.", news)
        self.assertNotIn("can't run", news)


class Nights(Here):
    """Nights of drafting fixes, from the reviews of the days before; Puck's own tests find nothing wrong with any."""

    def setUp(self):
        super().setUp()
        self.tree = puck()   # the Puck they are drafted for
        passes = mock.patch.object(_night, "run_tests", lambda *a: _night.Ran(True, 1, set(), 0.1, ""))
        passes.start()
        self.addCleanup(passes.stop)
        no_practice(self)

    def reported(self, day: str, *lines: str) -> None:
        folder = self.root / "notebook" / review.FOLDER
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{day}.md").write_text("## Drafted fixes\n\n" + "".join(f"    {line}\n" for line in lines))

    def tonight(self, day: str, answer=lambda sentence: "I don't know.") -> tuple[list[str], list[str]]:
        """(what the model was asked about that night, what was drafted)"""
        asked = []

        def model(settings, messages, think):
            sentence = re.search(r'## The sentence\n\n"(.*)"\n', messages[-1]["content"])[1]
            asked.append(sentence)
            return answer(sentence)
        made = _night.run(self.tree, notebook=self.root / "notebook", today=date.fromisoformat(day), wait=False,
                          ask=model, settings=types.SimpleNamespace(tiiny_model="m"), whole_suite=False)
        return list(dict.fromkeys(asked)), [f.heard for f in made]


class WhatTheNightTries(Nights):
    """At most two cases a night, of what the reviews of three days wrote down."""

    def test_what_no_wording_can_teach_takes_no_place(self):
        """Two such cases took both places three nights running, the model was asked nothing, and the third was never
        tried: a timer has no pattern to widen, and a volume needs its number."""
        self.reported("2026-12-21", '("Start a stopwatch.", "timer_set"),   # 09:12',
                      '("Make it forty loud.", "volume"),   # 11:40',
                      '("Put the screen back to blorp.", "screen_mode"),   # 23:10')
        answer = "PATTERN: _BLACKOUT_OFF\nADD: put the screen back(?: to blorp)?"
        self.assertEqual(self.tonight("2026-12-22", lambda s: answer), (["Put the screen back to blorp."],) * 2)

    def test_nor_does_what_is_done_already_behind_something_else(self):
        """Several things asked for in one breath are all done since 2026-12-22: only the first of them was looked at."""
        for heard, meant, still in (("Add milk to my to-do list and set a timer for five minutes.", "timer_set", False),
                                    ("Add milk to my to-do list and set a timer for five minutes.", "flashlight", True)):
            self.assertIs(_night.still_open(_night.Case(heard, meant, "2026-12-21", "09:12", "")), still, meant)

    def test_what_came_to_nothing_lets_the_others_go_first(self):
        said = ["Give me the blorp level.", "Say what I wrote last.", "Put the screen back to blorp."]
        self.reported("2026-12-21", *(f'("{s}", "{kind}"),   # 0{n}:00' for n, (s, kind) in
                                      enumerate(zip(said, ("battery", "note_read", "screen_mode")))))
        self.assertEqual(self.tonight("2026-12-22")[0], said[:2])
        self.assertEqual(self.tonight("2026-12-23")[0], [said[2], said[0]])
        kept = "".join(p.read_text() for p in fixes.folder().rglob("*") if p.is_file())
        for s in said:
            self.assertNotIn(s, kept, "what was tried is remembered without its words: they may be deleted")

    def test_but_one_you_talked_over_was_not_tried(self):
        self.reported("2026-12-21", '("Give me the blorp level.", "battery"),   # 01:00',
                      '("Say what I wrote last.", "note_read"),   # 02:00',
                      '("Put the screen back to blorp.", "screen_mode"),   # 03:00')

        def talked_over(sentence):
            raise _night.talking.GaveWay
        with mock.patch.object(_night.talking, "wait_until_quiet", lambda *a: False):
            self.assertEqual(self.tonight("2026-12-22", talked_over)[1], [])
        self.assertEqual(self.tonight("2026-12-23")[0], ["Give me the blorp level.", "Say what I wrote last."])

    def test_asking_for_the_list_isnt_putting_something_on_it(self):
        """"Give me my to-do list." was drafted as adding to it, which no fix can teach."""
        for said, kind in (("Give me my to-do list.", "todo_read"), ("What's on my to do list?", "todo_read"),
                           ("Put pipette tips on my to-do list.", "todo_add"), ("To-do: order tips.", "todo_add"),
                           ("Remind me what to add to my to-do list.", "todo_add")):
            with self.subTest(said):
                self.assertEqual(review._guess("to-do", said), kind)


class CheckedAgain(Nights):
    """A fix goes in only onto the code it was checked with. When that has changed, the night checks it again."""

    LIGHT, POWER = "Put the screen back to blorp.", "Give me the blorp level."
    LATE = "My code changed since I checked that fix, so I've set it aside. I'll draft it again tonight"
    WORDING = {LIGHT: "PATTERN: _BLACKOUT_OFF\nADD: put the screen back to blorp",
               POWER: "PATTERN: _BATTERY\nADD: give me (?:the|your) blorp level"}

    def setUp(self):
        super().setUp()
        self.tree = self.root / "server"
        shutil.copytree(puck(), self.tree)
        here = mock.patch.object(fixes, "SERVER_ROOT", self.tree)
        here.start()
        self.addCleanup(here.stop)
        # Two things said on a Friday, and a fix for each in the night after, told of the next morning
        self.reported("2026-12-18", f'("{self.LIGHT}", "screen_mode"),   # 17:10',
                      f'("{self.POWER}", "battery"),   # 17:20')
        self.assertEqual(self.tonight("2026-12-19", self.WORDING.get)[1], [self.LIGHT, self.POWER])
        self.light, self.power = fixes.waiting()
        fixes.mark_told([self.light, self.power])

    def approve(self, fix: fixes.Fix) -> str:
        """A yes on the watch; and Puck, restarted, is up with it."""
        if not (why := fixes.ship(fix.id)):
            with mock.patch.object(fixes.os, "getpid", lambda: 999_999_999):
                fixes.confirm_started()
        return why

    def a_deploy(self) -> None:
        with open(self.tree / "src" / "puck_server" / "session.py", "a", encoding="utf-8") as f:
            f.write("# (another version)\n")

    def test_one_approved_too_late_is_drafted_again_that_night(self):
        """Of two fixes from one night, the first one in puts the second out of date, always. "I'll draft it again
        tonight": but the night read only the last three days, and it was never heard of again."""
        self.assertEqual(self.approve(self.light), "")
        self.assertIn(self.LATE, self.approve(self.power))
        asked, made = self.tonight("2026-12-23")
        self.assertEqual((asked, made), ([], [self.POWER]), "with the wording it had: nothing to ask the model")
        again, = fixes.waiting()
        self.assertEqual([f.id for f in fixes.untold()], [again.id], "they said yes to it: it is news that it is back")
        self.assertEqual(self.approve(again), "")
        self.assertEqual(self.tonight("2026-12-24"), ([], []))

    def test_one_still_waiting_is_checked_again_after_a_deploy(self):
        """It stayed on the watch, where a yes to it was refused, and kept the night from drafting it again."""
        self.a_deploy()
        self.assertEqual(self.tonight("2026-12-23"), ([], [self.LIGHT, self.POWER]))
        self.assertNotIn(self.light.id, [f.id for f in fixes.waiting()])
        self.assertEqual((len(fixes.waiting()), fixes.untold()), (2, []), "one for each, and no news")
        self.assertEqual(self.approve(fixes.waiting()[0]), "")

    def test_one_that_no_longer_passes_is_given_up_in_the_end_and_said_to_be(self):
        fixes.decline(self.light.id)
        self.a_deploy()
        with mock.patch.object(_night, "run_tests", lambda *a: _night.Ran(False, 1, {"test_x"}, 0.1, "")):
            for day in ("2026-12-23", "2026-12-24", "2026-12-25"):
                self.assertEqual([f.heard for f in fixes.waiting()], [self.POWER])
                self.assertEqual(self.tonight(day), ([self.POWER], []))
            self.assertEqual(self.tonight("2026-12-26"), ([], []))
        self.assertEqual(fixes.waiting(), [])
        self.assertIn("The fix for \u201cGive me the blorp level.\u201d didn't work: my code changed after I checked",
                      fixes.said_done(fixes.done_untold()))

    def test_one_puck_understands_by_now_is_no_longer_offered(self):
        self.a_deploy()
        with mock.patch.object(commands, "_BATTERY", re.compile(f"{commands._BATTERY.pattern}|blorp level$", re.I)):
            self.assertEqual(self.tonight("2026-12-23"), ([], [self.LIGHT]))
        self.assertEqual([f.heard for f in fixes.waiting()], [self.LIGHT])

    def test_a_no_while_it_is_checked_again_stays_a_no(self):
        self.a_deploy()

        def no(*args):
            for f in fixes.waiting():
                fixes.decline(f.id)
            return _night.Ran(True, 1, set(), 0.1, "")
        with mock.patch.object(_night, "run_tests", no):
            self.assertEqual(self.tonight("2026-12-23")[1], [])
        self.assertEqual((fixes.waiting(), self.tonight("2026-12-24")), ([], ([], [])))

    def test_but_one_that_still_fits_is_left_as_it_is(self):
        self.assertEqual(self.tonight("2026-12-23"), ([], []))
        self.assertEqual([f.id for f in fixes.waiting()], [self.light.id, self.power.id])


class TwoAtOnce(Nights):
    """The night's run, and tools/puck fixes try beside it: each draft takes minutes."""

    def one(self, heard: str, kind: str, model) -> fixes.Fix | None:
        return _night.run_one(_night.Case(heard, kind, "", ""), self.tree, whole_suite=False, ask=model,
                              settings=types.SimpleNamespace(tiiny_model="m"))

    def test_two_drafts_begun_in_the_same_minute_are_two_fixes(self):
        """They had one id between them: the watch showed the first, and a yes to it put the second in."""
        other = []

        def model(*args):   # (while this one is thought about, another is asked for, and done first)
            other.append(self.one("Give me the blorp level.", "battery",
                                  lambda *a: "PATTERN: _BATTERY\nADD: give me (?:the|your) blorp level"))
            return "PATTERN: _BLACKOUT_OFF\nADD: put the screen back to blorp"
        this = self.one("Put the screen back to blorp.", "screen_mode", model)
        self.assertEqual({f.id: f.heard for f in fixes.waiting()}, {f.id: f.heard for f in (*other, this)})
        self.assertEqual(len(fixes.waiting()), 2)

    def test_but_a_draft_that_comes_to_nothing_leaves_nothing(self):
        self.assertIsNone(self.one("Give me the blorp level.", "battery", lambda *a: "I don't know."))
        self.assertEqual([p.name for p in fixes.folder().iterdir() if p.is_dir()], [])
        self.assertEqual(fixes.all_fixes(), [])


class HowItWasChecked(unittest.TestCase):
    """What Puck says of a fix before you decide."""

    def told(self, *checks: str) -> str:
        return fixes.said_waiting([fixes.Fix("20261222-0442-1", "", "Give me the blorp level.", "battery",
                                             "tell you my battery", checks={"said": said}) for said in checks])

    def test_not_that_all_tests_pass_when_some_dont(self):
        """Where a test fails anyway, or only the command tests were run, it said "All my tests pass with it"."""
        some, quick = "3,012 tests run, none failing that didn't before", "my command tests pass with it"
        self.assertIn(f"as: tell you my battery. {some}. It's waiting", self.told(some))
        self.assertIn("as: tell you my battery. My command tests pass with it. It's waiting", self.told(quick))
        self.assertNotIn("all my tests", self.told("all 3,012 of my tests pass with it", some))

    def test_but_that_they_do_when_they_do(self):
        every = "all 3,012 of my tests pass with it"
        self.assertIn("my tests pass with it. It's waiting for you on your watch's screen.", self.told(every))
        self.assertIn("I drafted 2 fixes to my own code, and all my tests pass with each.", self.told(every, every))


class DeletedMeanwhile(World):
    """"Forget what I just said" -- for good -- and the night at work on a fix for those very words."""

    CASE = _night.Case(A_HEARD + ".", "about", "2026-12-20", "02:27")
    ANSWER = "PATTERN: _ABOUT\nADD: tell me how to run the rivera isolate on the gel tonight"

    def setUp(self):
        super().setUp()
        machines = mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.data / "machines.json")})
        machines.start()
        self.addCleanup(machines.stop)

    def tonight(self, asked=lambda: None, tested=lambda: None, case=CASE, answer=ANSWER,
                root: Path | None = None) -> fixes.Fix | None:
        """A fix drafted for it: `asked` is done while the model thinks, `tested` while the tests run."""
        def run_tests(tree, *args):
            tested()
            return _night.Ran(tree.exists(), 1, set(), 0.1, "")
        with mock.patch.object(_night, "run_tests", run_tests):
            return _night.run_one(case, root or puck(), whole_suite=False, ask=lambda *a: asked() or answer,
                                  settings=types.SimpleNamespace(tiiny_model="m"))

    def left(self) -> list[str]:
        return [str(p.relative_to(self.data)) for p in self.data.rglob("*") if p.is_file()
                and "rivera isolate" in p.read_bytes().decode("utf-8", "replace").lower()]

    def test_nothing_of_it_is_written_back(self):
        """It came back in five files and on the watch, and no deletion found an exchange to delete any more."""
        receipts = []
        self.assertIsNone(self.tonight(asked=lambda: receipts.append(forget.forget([self.a()])), tested=self.fail))
        self.assertEqual((receipts[0]["verdict"], self.left()), ("gone", []), receipts[0]["left_behind"])

    def test_nor_is_the_model_asked_about_it_when_its_turn_comes(self):
        forget.forget([self.a()])
        self.assertIsNone(self.tonight(asked=lambda: self.fail("what was deleted went to the model")))

    def test_nor_is_it_left_in_the_copy_of_puck_the_tests_are_running_in(self):
        """"I deleted it, but my check still found some of it", as long as they ran."""
        receipts, seen = [], []

        def deleted():
            receipts.append(forget.forget([self.a()]))
            seen.extend(name for name in self.left() if name.endswith("test_learned.py"))
        self.assertIsNone(self.tonight(tested=deleted))
        self.assertEqual((receipts[0]["verdict"], seen), ("gone", []), receipts[0]["left_behind"])
        self.assertEqual((self.left(), fixes.all_fixes()), ([], []))

    def test_nor_when_it_is_deleted_just_as_it_is_written_there(self):
        """Looked up, not deleted, and written: a deletion that comes in between waits for it, and takes it away."""
        said, real, looked, receipts = [self.a()], _night.deleted, [], []
        deletion = threading.Thread(target=lambda: receipts.append(forget.forget(said)))

        def deleted(case):
            was = real(case)
            looked.append(was)
            if len(looked) == 2:   # (once before the model is asked, and once its answer is there)
                deletion.start()
                deletion.join(0.5)
            return was
        with mock.patch.object(_night, "deleted", deleted):
            self.assertIsNone(self.tonight(tested=lambda: deletion.join(20)))
        self.assertEqual((looked[:2], receipts[0]["verdict"]), ([False, False], "gone"), receipts[0]["left_behind"])
        self.assertEqual((self.left(), fixes.all_fixes()), ([], []))

    def test_nor_when_puck_was_called_in_the_same_breath(self):
        """The review leaves "Hey Puck" out of the sentence, so its words aren't those that were deleted."""
        said = self.a()
        said.heard = f"Hey Puck, {said.heard}"
        self.assertIsNone(self.tonight(asked=lambda: forget._tombstone([said])))
        self.assertEqual(fixes.all_fixes(), [])

    def cut_short(self) -> Path:
        """What the power going while the tests run leaves: a copy of Puck, the sentence in its tests."""
        tests = fixes.folder() / ".work-abc123" / "copy-xyz" / "tests"
        tests.mkdir(parents=True)
        (tests / "test_learned.py").write_text(fixes.case_line(A_HEARD, "about", "20261221-0442-1"))
        return fixes.folder() / ".work-abc123"

    def test_what_a_night_cut_short_left_goes_with_it(self):
        """"I deleted it, but my check still found some of it": each time, for good."""
        work = self.cut_short()
        r = forget.forget([self.a()])
        self.assertEqual((r["verdict"], work.exists()), ("gone", False), r["left_behind"])

    def test_and_goes_the_next_night_when_nothing_is_deleted(self):
        work = self.cut_short()
        no_practice(self)
        _night.run(notebook=self.notes, today=date(2026, 12, 22), wait=False, settings=object(), ask=self.fail)
        self.assertFalse(work.exists())

    def test_but_what_isnt_deleted_is_kept_and_a_run_beside_it_left_alone(self):
        no_practice(self)
        def meanwhile():
            forget.forget([e for e in forget.exchanges(self.a().day) if e.heard != A_HEARD])
            _night.run(notebook=self.notes, today=date(2026, 12, 22), wait=False, settings=object(), ask=self.fail)
        fix = self.tonight(tested=meanwhile)
        self.assertEqual([f.id for f in fixes.waiting()], [fix.id])
        self.assertEqual([p.name for p in fixes.folder().glob(".work-*")], [], "each takes its own away")

    def test_and_a_run_that_ends_meanwhile_doesnt_stop_the_deletion(self):
        """Two of them: the one ends, and takes its copies away, while the deletion looks through the other's."""
        runs, ended, real = [fixes.work_folder(), fixes.work_folder()], [], forget._holds
        for n, work in enumerate(runs):
            (work / "copy" / "tests").mkdir(parents=True)
            (work / "copy" / fixes.LEARNED_TEST).write_text(fixes.case_line(f"Say {n}.", "about", "20261221-0442-1"))

        def holds(texts, *args):
            if not ended:
                ended.append(threading.Thread(target=fixes.done_with, args=(runs["Say 0" in texts[0]],)))
                ended[0].start()
                ended[0].join(0.5)
            return real(texts, *args)
        with mock.patch.object(forget, "_holds", holds):
            self.assertEqual(forget.forget([self.a()])["verdict"], "gone")
        ended[0].join(20)
        self.assertEqual([work.exists() for work in runs].count(True), 1)
        fixes.done_with(next(work for work in runs if work.exists()))

    def test_nor_are_words_that_an_earlier_fix_taught_called_left_behind_in_the_copy(self):
        """Deleted while another sentence is tried: the copy holds them as Puck's own tests do. The night goes on."""
        server = Path(self._tmp.name) / "server"
        shutil.copytree(puck(), server)
        learned = server / fixes.LEARNED_TEST
        learned.write_text(fixes.with_case(learned.read_text(), A_HEARD, "about", "20261219-0442-1"))
        receipts = []
        with mock.patch.object(fixes, "SERVER_ROOT", server):
            fix = self.tonight(tested=lambda: receipts.append(forget.forget([self.a()])), root=server,
                               case=_night.Case("Put the screen back to blorp.", "screen_mode", "2026-12-20", "02:40"),
                               answer="PATTERN: _BLACKOUT_OFF\nADD: put the screen back to blorp")
        self.assertEqual(receipts[0]["verdict"], "gone", receipts[0]["left_behind"])
        self.assertEqual([f.id for f in fixes.waiting()], [fix.id])

    def test_but_what_puck_said_by_itself_in_that_minute_stays_in_the_report(self):
        """The night's fixes ask by the minute alone, the report by the words as well: an alarm has none."""
        forget.forget([self.a()])
        self.assertFalse(forget.forgotten(DAY, "", self.a_at + timedelta(seconds=40)))


class InAndOutAgain(Folder, quick.Case):
    """A fix on its way into Puck's own code, and out of it again."""

    COMMANDS, LEARNED = fixes.MAY_EDIT[0], fixes.LEARNED_TEST
    CODE = ("import re\n\n\ndef _all_said(wording):\n    return wording\n\n\n"
            "_ABOUT = re.compile('who are you')\n_BATTERY = re.compile('your battery')\n")

    def setUp(self):
        super().setUp()
        (self.root / self.COMMANDS).write_text(self.CODE)
        (self.root / self.LEARNED).write_text("LEARNED = [\n" + fixes.CASES_GO_UNDER + "]\n")
        for patch in (mock.patch.object(guard, "SERVER_ROOT", self.root), mock.patch.object(fixes, "restart_soon")):
            patch.start()
            self.addCleanup(patch.stop)

    def files(self) -> tuple[str, str]:
        return tuple((self.root / p).read_text() for p in (self.COMMANDS, self.LEARNED))

    def draft(self, heard: str, pattern: str, kind: str) -> fixes.Fix:
        """A fix as the night writes one."""
        code, tests = self.files()
        fix = fixes.Fix(id=fixes.new_id(), made="2026-12-22T04:50:00", heard=heard, meant=kind, does=fixes.does(kind),
                        pattern=pattern, alternative=heard.lower().rstrip("."), code=fixes.code_hash(self.root))
        fixes.keep_files(fix, {self.COMMANDS: code.encode(), self.LEARNED: tests.encode()},
                         {self.COMMANDS: fixes.with_learned(code, pattern, fix.alternative, fix.id).encode(),
                          self.LEARNED: fixes.with_case(tests, heard, kind, fix.id).encode()})
        fixes.save(fix)
        return fix

    def up_again(self) -> None:
        """Puck starts, as systemd starts it, and has been up for half a minute."""
        guard.run()
        with next_run():
            fixes.confirm_started()

    def put_in(self, heard: str, pattern: str, kind: str, shipped: str = "2026-12-22T09:00:00") -> fixes.Fix:
        fix = self.draft(heard, pattern, kind)
        self.assertEqual(fixes.ship(fix.id), "")
        with mock.patch.object(fixes, "_now", return_value=shipped):
            self.up_again()
        return fixes.get(fix.id)

    async def said(self, s, cmd) -> str:
        return " ".join([line async for line in s._fixes(cmd)])

    async def test_the_yes_to_an_undo_takes_out_the_one_that_was_named(self):
        """Within half a minute of the restart that took one in, "undo the last fix" named the one before it; by the
        yes the new one was the last, and went."""
        self.put_in("Tell me about thee.", "_ABOUT", "about")
        newest = self.draft("Give me the blorp level.", "_BATTERY", "battery")
        self.assertEqual(fixes.ship(newest.id), "")
        s = Session(FakeWS(), FakeCtx(), WATCH, own_key=True)
        asked = await self.said(s, commands.Command("fix_undo"))
        self.up_again()
        if s._meant is not None:   # (the yes)
            await self.said(s, s._meant[0])
        self.assertEqual(fixes.get(newest.id).state, "shipped", asked)
        self.assertIn("still putting a fix in", asked)

    async def test_nor_one_that_went_in_between_the_question_and_the_yes(self):
        self.put_in("Tell me about thee.", "_ABOUT", "about")
        s = Session(FakeWS(), FakeCtx(), WATCH, own_key=True)
        self.assertIn("Tell me about thee", await self.said(s, commands.Command("fix_undo")))
        newest = self.put_in("Give me the blorp level.", "_BATTERY", "battery", "2026-12-22T09:05:00")
        self.assertIn("Undo the later fixes first", await self.said(s, s._meant[0]))
        self.assertEqual(fixes.get(newest.id).state, "shipped")

    async def test_but_the_last_one_goes_on_a_yes(self):
        before = self.files()
        fix = self.put_in("Tell me about thee.", "_ABOUT", "about")
        s = Session(FakeWS(), FakeCtx(), WATCH, own_key=True)
        self.assertIn("Say yes", await self.said(s, commands.Command("fix_undo")))
        self.assertIn("Taking that fix out", await self.said(s, s._meant[0]))
        self.up_again()
        self.assertEqual((self.files(), fixes.get(fix.id).state), (before, "undone"))

    def stopped_at_each_write(self, change, fix: fixes.Fix):
        """`change` (a ship, an undo) stopped dead before and after each file it writes -- the power, a kill -- each
        time from the same start. Yields where that was, with Puck not started again yet."""
        class Dead(BaseException):
            pass
        real, writes = fixes._write, []
        base = Path(self.tmp.name)
        shutil.copytree(base, base.parent / f"{base.name}-kept", symlinks=True)
        self.addCleanup(shutil.rmtree, base.parent / f"{base.name}-kept")

        def write(path, data, *args):
            writes.append(path)
            if (len(writes), "before") == at:
                raise Dead
            real(path, data, *args)
            if (len(writes), "after") == at:
                raise Dead
        at = (0, "")
        with mock.patch.object(fixes, "_write", write):
            self.assertEqual(change(fix.id), "")
        for n in range(1, len(writes) + 1):
            for when in ("before", "after"):
                for name in ("server", "fixes"):
                    shutil.rmtree(base / name)
                    shutil.copytree(base.parent / f"{base.name}-kept" / name, base / name, symlinks=True)
                writes.clear()
                at = (n, when)
                with mock.patch.object(fixes, "_write", write), self.assertRaises(Dead):
                    change(fix.id)
                yield f"{when} writing {writes[-1].name}, its file {n}"

    def test_stopped_dead_while_a_fix_goes_in_its_record_says_where_it_is(self):
        """The power gone between two files: the guard put the fix in, and it still waited on the watch for a yes."""
        fix = self.draft("Tell me about thee.", "_ABOUT", "about")
        without = self.files()
        for where in self.stopped_at_each_write(fixes.ship, fix):
            with self.subTest(where):
                guard.run()   # (Puck starts ...)
                at_start = [f.id for f in fixes.waiting()]
                with next_run():   # (... and has been up for half a minute)
                    fixes.confirm_started()
                is_in = [fix.id in text for text in self.files()]
                state = fixes.get(fix.id).state
                self.assertIn((is_in, state, bool(at_start)), (([True, True], "shipped", False),
                                                               ([False, False], "drafted", True)))
                self.assertTrue(is_in[0] or self.files() == without)
                self.assertIsNone(fixes.active())
                self.assertEqual([f.id for f in fixes.out_of_git()], [fix.id] if is_in[0] else [])

    def test_nor_while_one_is_taken_out(self):
        without = self.files()
        fix = self.put_in("Tell me about thee.", "_ABOUT", "about")
        for where in self.stopped_at_each_write(fixes.undo, fix):
            with self.subTest(where):
                self.up_again()
                is_in = [fix.id in text for text in self.files()]
                self.assertIn((is_in, fixes.get(fix.id).state), (([True, True], "shipped"), ([False, False], "undone")))
                self.assertTrue(is_in[0] or self.files() == without)
                self.assertIsNone(fixes.active())
                self.assertEqual(fixes.last_shipped() is not None, is_in[0])

    def a_deploy(self) -> None:
        """A new version of Puck, which has the fix in it too: its own changes, in both files."""
        code, tests = self.files()
        code = code.replace("'who are you'", "'who (?:are|r) you'")
        (self.root / self.COMMANDS).write_text(code + "_NEW = re.compile('new')\n")
        (self.root / self.LEARNED).write_text('"""What was taught."""\n' + tests)

    def test_the_last_fix_can_be_taken_out_after_a_deploy_too(self):
        """"Undo the later fixes first", said Puck, and there were none: it was in for good."""
        fix = self.put_in("Tell me about thee.", "_ABOUT", "about")
        self.a_deploy()
        deployed = self.files()
        self.assertEqual(fixes.undo(), "")
        out = self.files()
        self.assertEqual(out, tuple("".join(line for line in text.splitlines(True) if fix.id not in line)
                                    for text in deployed))
        self.up_again()
        self.assertEqual((self.files(), fixes.get(fix.id).state), (out, "undone"))

    def test_and_comes_back_whole_when_puck_cant_start_without_it(self):
        fix = self.put_in("Tell me about thee.", "_ABOUT", "about")
        self.a_deploy()
        deployed = self.files()
        self.assertEqual(fixes.undo(), "")
        for _ in range(guard.MOST_STARTS + 1):
            guard.run()
        self.assertEqual((self.files(), fixes.get(fix.id).state, fixes.active()), (deployed, "shipped", None))

    def test_wherever_it_is_stopped_dead(self):
        fix = self.put_in("Tell me about thee.", "_ABOUT", "about")
        self.a_deploy()
        deployed = self.files()
        for where in self.stopped_at_each_write(fixes.undo, fix):
            with self.subTest(where):
                self.up_again()
                if fix.id in self.files()[0]:   # (not begun yet: as it was, and done when it is asked for again)
                    self.assertEqual((self.files(), fixes.get(fix.id).state), (deployed, "shipped"))
                    self.assertEqual(fixes.undo(), "")
                    self.up_again()
                self.assertEqual([fix.id in text for text in self.files()], [False, False])
                self.assertEqual((fixes.get(fix.id).state, fixes.active()), ("undone", None))
                self.assertIn("_NEW", self.files()[0])

    def test_but_never_what_isnt_its_own_nor_one_with_a_later_one_in(self):
        first = self.put_in("Tell me about thee.", "_ABOUT", "about")
        second = self.put_in("Give me the blorp level.", "_BATTERY", "battery", "2026-12-22T09:05:00")
        self.a_deploy()
        self.assertIn("Undo the later fixes first", fixes.undo(first.id))
        code, tests = self.files()
        mark = f"   {fixes.LEARNED_MARK}{second.id}\n"
        its = next(line for line in code.splitlines(True) if line.endswith(mark))
        for what, changed in (("its line made Puck's own", code.replace(mark, "\n")),
                              ("two lines with its mark", code + f"_MORE = 1{mark}"),
                              ("no Python without it", code.replace(its, f"if re:\n    {its}"))):
            (self.root / self.COMMANDS).write_text(changed)
            with self.subTest(what):
                self.assertIn("changed since that fix went in", fixes.undo())
                self.assertEqual((self.files(), fixes.get(second.id).state, fixes.active()),
                                 ((changed, tests), "shipped", None))


if __name__ == "__main__":
    unittest.main()
