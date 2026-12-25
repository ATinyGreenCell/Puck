"""What the night does with the bugs you reported (fixes/_reported.py), and with nothing to fix (fixes/_practice.py)."""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_forget import A_HEARD, World  # noqa: E402

from puck_server import bugs, commands, fixes, forget, meant, notebook, review, trace  # noqa: E402
from puck_server.fixes import _night, _practice, _reported  # noqa: E402

SERVER = Path(__file__).resolve().parents[1]
NIGHT = date(2026, 12, 25)
TURN = "20261224-203012-1f2a3b"
OFF = commands.parse("flashlight off")


class Kept(unittest.TestCase):
    """A notebook, a fixes folder and a rich log of this test's own."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-night-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for p in (mock.patch.object(notebook, "NOTEBOOK_DIR", self.base / "notebook"), mock.patch.object(trace, "RICH_DIR", self.base / "rich"),
                  mock.patch.dict("os.environ", {"PUCK_FIXES": str(self.base / "fixes"), "PUCK_MACHINES": str(self.base / "machines.json")})):
            p.start()
            self.addCleanup(p.stop)
        self.asked = []

    def ask(self, *answers):
        def ask(messages):
            self.asked.append(messages)
            return answers[len(self.asked) - 1]
        return ask

    def spoken(self, day, *what):
        (self.base / "rich").mkdir(exist_ok=True)
        with open(self.base / "rich" / f"{day}.jsonl", "a", encoding="utf-8") as f:
            for asked, kind in what:
                f.write(json.dumps({"id": "x", "events": [{"kind": "heard", "text": asked},
                                    {"kind": "understood", "asked": asked, "command": {"kind": kind} if kind else None}]}) + "\n")


class MeansTheSame(unittest.TestCase):
    """commands._SAME_AS: what a fix teaches where no pattern can be widened."""

    def taught(self, *lines):
        patch = mock.patch.object(commands, "_SAME_AS", list(lines))
        patch.start()
        self.addCleanup(patch.stop)

    def test_any_command_can_be_taught_and_only_what_is_all_of_it(self):
        self.taught((r"(?:anything|something) (?:for me to approve|i should say yes to)", "what's waiting for me"))
        waiting = commands.parse("What's waiting for me?")
        self.assertEqual(waiting.kind, "fix_list")
        for said in ("Anything I should say yes to?", "Hey Puck, anything for me to approve, please?", "Is there anything for me to approve?"):
            self.assertEqual(commands.parse(said), waiting, said)
        for said in ("Is there anything I should say yes to at the thesis committee?", "What are you?"):
            self.assertNotEqual(getattr(commands.parse(said), "kind", ""), "fix_list", said)

    def test_a_wording_takes_nothing_from_a_pattern_but_the_very_words_do(self):
        self.taught(("(?:a )?bit louder", "flashlight on"))
        self.assertEqual(commands.parse("A bit louder.").kind, "volume")
        self.taught(("a bit louder", "flashlight on"))
        self.assertEqual(commands.parse("A bit louder.").kind, "flashlight")
        self.assertEqual(commands.parse("Louder.").kind, "volume")

    def test_the_line_and_the_list_it_goes_into(self):
        source = (SERVER / "src/puck_server/commands.py").read_text()
        a, b = "20261225-0442-1", "20261225-0450-2"
        new = fixes.with_learned(source, fixes.SAME_AS, "anything new", a, "what's new")
        both = fixes.with_learned(new, fixes.SAME_AS, "it's a \\'b", b, "what's new")
        lines = [x for x in both.splitlines() if x.startswith("_SAME_AS")]
        self.assertEqual([x.endswith(i) for x, i in zip(lines[-2:], (a, b))], [True, True])
        space: dict = {"_SAME_AS": []}
        exec("\n".join(lines[-2:]), space)   # noqa: S102 -- (what the line does, and nothing but that)
        self.assertEqual(space["_SAME_AS"], [("anything new", "what's new"), ("it's a \\'b", "what's new")])
        self.assertEqual(fixes.without_learned(fixes.without_learned(both, a), b), source)
        for bad in ("", "two\nlines", "x" * 201):
            with self.assertRaises(ValueError):
                fixes.learned_line(fixes.SAME_AS, "anything new", a, bad)

    def test_the_repository_takes_one(self):
        path = str(SERVER.parent / "tools" / "puck-fixes-pull")
        if not Path(path).exists():
            self.skipTest("no tools folder here")
        spec = importlib.util.spec_from_loader("fixes_pull", importlib.machinery.SourceFileLoader("fixes_pull", path))
        pull = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pull)
        fix = {"id": "20261225-0442-1", "undo": False, "message": "x", "pattern": "_SAME_AS", "meant": "fix_list",
               "heard": "Anything I should say yes to?", "alternative": "anything i should say yes to", "like": "what's waiting for me"}
        self.assertEqual(pull.checked(fix), "")
        source, test = pull.written(fix, *((SERVER / f).read_text() for f in ("src/puck_server/commands.py", "tests/test_learned.py")))
        self.assertIn("_SAME_AS.append(('anything i should say yes to', \"what's waiting for me\"))", source)
        self.assertIn("('Anything I should say yes to?', 'fix_list', \"what's waiting for me\"),", test)
        for change in ({"like": ""}, {"like": "what's new"}, {"like": "blah blah blah"}, {"like": 7}, {"alternative": ".*"}):
            self.assertTrue(pull.checked({**fix, **change}), change)
        # (one of a machine's is understood only where that machine is)
        self.assertEqual(pull.checked({**fix, "meant": "machine_act", "like": "turn on the lights on the robot"}), "")


class LookedAt(Kept):
    """One bug, and what the night makes of it."""

    def happened(self, heard, command="", said=("Okay.",), text="", should="", **more):
        bug, _ = bugs.add(text or "what you did at 20:30", TURN, datetime(2026, 12, 24, 20, 31))
        if should:
            bugs.note(bug, "Should", should, date(2026, 12, 24))
        turn = review.Turn(at=datetime(2026, 12, 24, 20, 30, 12), heard=heard, command=command, brain=not command, said=list(said), turn=TURN)
        for k, v in more.items():
            setattr(turn, k, v)
        patch = mock.patch.object(_reported, "story", lambda b: _reported.Story(b, turn))
        patch.start()
        self.addCleanup(patch.stop)
        return bugs.read()[0]

    def test_the_order_itself_needs_no_model(self):
        bug = self.happened("Douse that beam.", should="Turn off the flashlight.")
        case = _reported.look(bug, self.ask())
        self.assertEqual((case.heard, case.meant, case.like, case.day, case.at, case.bug),
                         ("Douse that beam.", "flashlight", "flashlight off", "2026-12-24", "20:30", bug.key), "in Puck's own words for it")
        self.assertTrue(_night.as_another(case))

    def test_said_again_and_it_worked(self):
        again = review.Turn(at=datetime(2026, 12, 24, 20, 30, 40), heard="Flashlight off.", command="flashlight")
        case = _reported.look(self.happened("Torch away.", again=again), self.ask())
        self.assertEqual((case.heard, case.like), ("Torch away.", "flashlight off"))

    def test_the_model_only_picks_a_sentence_and_is_asked_again_blind(self):
        n = list(_reported.sentences()).index("flashlight off") + 1
        case = _reported.look(self.happened("Make it dark in here.", text="you didn't turn the light off"), self.ask(f"WORDS {n}", "YES"))
        self.assertEqual((case.heard, case.like, commands.parse(case.like)), ("Make it dark in here.", "flashlight off", OFF))
        self.assertIn("you didn't turn the light off", self.asked[0][1]["content"])
        self.assertIn("its language model answered", self.asked[0][1]["content"])
        self.assertNotIn(f"{n}. flashlight off", self.asked[1][1]["content"])

    def test_not_sure_is_no(self):
        n = list(_reported.sentences()).index("flashlight off") + 1
        for answers in ((f"WORDS {n}", "NO, it asks for more."), ("WORDS 0",), ("WORDS 999",), ("I think it is the light.",)):
            self.asked.clear()
            with self.subTest(answers):
                bug = self.happened("Make it dark in here.")
                self.assertEqual(_reported.look(bug, self.ask(*answers))[0], "Needs")
                self.assertEqual(len(self.asked), len(answers))

    def test_a_sentence_it_names_counts_whatever_it_calls_the_trouble(self):
        # (as the box's model really answered, 2026-12-24)
        n = list(_reported.sentences()).index("what's new") + 1
        for answer in (f"WORDS\n{n}", f"ANSWER {n}", f"**SLOW: {n}**"):
            self.asked.clear()
            with self.subTest(answer):
                self.assertEqual(_reported.look(self.happened("Have you got any fresh abilities?"), self.ask(answer, "Yes.")).like, "what's new")

    def test_what_was_understood_and_then_went_wrong_isnt_fixed(self):
        for should in ("Turn off the flashlight.", ""):
            self.asked.clear()
            n = list(_reported.sentences()).index("flashlight off") + 1
            with self.subTest(should):
                bug = self.happened("Flashlight off.", "flashlight", text="the light stayed on", should=should)
                self.assertEqual(_reported.look(bug, self.ask(f"ANSWER {n}", "YES")),
                                 ("Needs", "I understood what you wanted, and what I did about it wasn't right. That needs work on my code by hand"))
                bugs.remove(bugs.read()[0])

    def test_what_is_no_wording_is_written_down_in_numbers_and_not_in_words(self):
        bug = self.happened("What does agarose melt at?", latency=9.2, searches=["agarose melting point"])
        what, why = _reported.look(bug, self.ask("SLOW 0"))
        self.assertEqual((what, why), ("Needs", "It took too long: the answer began after 9 seconds, with a search in it. That needs work on my code by hand"))
        self.assertNotIn("agarose", why)

    def test_a_word_of_theirs_got_wrong_is_nothing_to_learn(self):
        what, why = _reported.look(self.happened("Add melk to my list.", "todo_add", should="Add milk to my list."), self.ask())
        self.assertEqual((what, why.split(",")[0]), ("Needs", "A word was misheard"))

    def test_understood_by_now(self):
        self.assertEqual(_reported.look(self.happened("Turn off the flashlight.", should="Flashlight off."), self.ask()), ("Fixed", bugs.BY_NOW))

    def test_nothing_that_deletes_prints_or_lets_code_in_is_taught(self):
        for should in ("Delete that.", "Take a lab note.", "Remember that the gel is done.", "Yes, print it."):
            with self.subTest(should):
                self.asked.clear()
                got = _reported.look(self.happened("Do away with it.", should=should), self.ask("OTHER 0"))
                self.assertEqual(got[0], "Needs")
        for kind in _night.NOT_TAUGHT:
            self.assertNotIn(kind, {c.kind for c in _reported.sentences().values()})

    def test_one_that_has_its_fix_and_one_that_was_declined(self):
        bug = self.happened("Douse that beam.", should="Turn off the flashlight.")
        for state, want in (("drafted", "Fix"), ("declined", "Needs")):
            with mock.patch.object(_reported, "for_heard", lambda heard, meant: types.SimpleNamespace(id="20261225-0442-1", state=state)):
                self.assertEqual(_reported.look(bug, self.ask())[0], want)

    def test_nothing_is_kept_of_it(self):
        bug, _ = bugs.add("the screen flickers", "", datetime(2026, 12, 24, 20, 31))
        self.assertEqual(_reported.look(bug, self.ask())[0], "Needs")
        bug, _ = bugs.add("what you did at 20:30", TURN, datetime(2026, 12, 24, 20, 31))
        with mock.patch.object(review, "read_journal", lambda day: []):
            self.assertIn("isn't kept any more", _reported.look(bug, self.ask())[1])

    def test_each_sentence_is_understood_as_it_stands(self):
        known = _reported.sentences()
        self.assertEqual([s for s in _reported.MORE_SENTENCES if s not in known], [])
        for said, cmd in known.items():
            self.assertEqual(commands.parse(said), cmd, said)
        self.assertGreater(len(known), 60)

    def test_no_more_are_looked_at_than_can_be_drafted(self):
        for n in range(4):
            bugs.add(f"bug number {n} here", now=datetime(2026, 12, 24, 20, 30 + n))
        with mock.patch.object(_reported, "look", lambda bug, ask: _night.Case("x", "timer", "", "", "stop", bug=bug.key)):
            self.assertEqual(len(_reported.cases(self.ask(), NIGHT)), _night.MOST_A_NIGHT)

    def test_what_is_written_under_them(self):
        fine, slow, late = (bugs.add(t, now=datetime(2026, 12, 24, 20, 30 + n))[0] for n, t in enumerate(("first bug here", "second bug here", "third bug here")))
        case = _night.Case("x", "timer", "", "", "stop", bug=fine.key)

        def look(bug, ask):
            if bug.key == late.key:
                raise fixes.NotTonight
            return case if bug.key == fine.key else ("Needs", "it was slow")
        with mock.patch.object(_reported, "look", look):
            self.assertEqual(_reported.cases(self.ask(), NIGHT), [case])
        self.assertEqual([[n.what for n in b.notes] for b in bugs.read()], [[], ["Needs"], []])
        self.assertEqual([b.to_look_at() for b in bugs.read()], [True, False, True], "the one it had no time for comes again")
        _reported.came_of(case, None, 1, NIGHT)
        self.assertTrue(bugs.read()[0].to_look_at(), "one more night")
        _reported.came_of(case, None, 2, NIGHT)
        self.assertEqual((bugs.read()[0].last().what, bugs.read()[0].to_look_at()), ("Needs", False))
        _reported.came_of(_night.Case("x", "timer", "", ""), None, 2, NIGHT)   # (no bug's)


class FromTheLogs(World):
    def test_the_exchange_a_bug_is_about(self):
        bug, _ = bugs.add("what you did at 02:30", self.b_id, datetime(2026, 12, 20, 2, 31))
        s = _reported.story(bug)
        self.assertEqual((s.turn.turn, s.heard, [t.turn for t in s.before]), (self.b_id, s.turn.heard, [self.a_id]))
        self.assertIn(A_HEARD, _reported.question(s, ["stop"]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(bugs.main([]), 0)
        self.assertIn(f"heard: {s.heard}", out.getvalue())
        self.assertIn("<- this one", out.getvalue())
        forget.delete([e for e in forget.exchanges(date(2026, 12, 20)) if e.turn == self.a_id])
        self.assertEqual(_reported.story(bug).before, [], "what is deleted isn't shown to the model")

    def test_ticked_off_by_whoever_put_it_right(self):
        bugs.add("the screen flickers", now=datetime.now())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bugs.main(["fixed", "2"]), 2)
            self.assertEqual(bugs.main(["fixed", "1", "in", "version", "1.35"]), 0)
        self.assertEqual(bugs.said_untold(bugs.untold()), "The bug you reported, \u201cthe screen flickers\u201d, is fixed: in version 1.35.")

    def test_the_nightly_report_counts_them(self):
        self.assertEqual(review._bugs_listed(), "")
        bugs.add("the screen flickers", now=datetime.now())
        bugs.note(bugs.add("you talk too fast", now=datetime.now())[0], "Needs", "the answer took 9 seconds")
        self.assertEqual(review._bugs_listed(), "2 bugs you reported are open in bugs.md: 1 to be looked at tonight, "
                                                "1 that need work on Puck's code by hand (tools/puck bugs).")


class InTheMorning(Kept):
    def test_told_once_what_was_found(self):
        bug, _ = bugs.add("you talk too fast", now=datetime.now())
        self.assertEqual((bugs.untold(), bugs.said_untold([])), ([], ""))
        bugs.note(bug, "Needs", "It isn't about a wording. That needs work on my code by hand")
        told = bugs.untold()
        self.assertEqual(bugs.said_untold(told), "I looked at the bug you reported, \u201cyou talk too fast\u201d. I can't fix that one myself. "
                                                 "It isn't about a wording. That needs work on my code by hand.")
        bugs.mark_told(told)
        self.assertEqual(bugs.untold(), [])
        self.assertNotIn("fast", (self.base / "fixes" / "bugs-told.json").read_text())
        for text, what, rest in (("a second bug", "Fixed", bugs.BY_NOW), ("a third bug", "Needs", "it was slow"), ("a fourth", "Fixed", bugs.BY_THEM),
                                 ("a fifth one", "Fixed", f"{bugs.BY_A_FIX}20261225-0442-1, which you approved"), ("a sixth one", "Fix", "20261225-0442-1, x")):
            bugs.note(bugs.add(text, now=datetime.now())[0], what, rest)
        self.assertEqual([b.text for b in bugs.untold()], ["a second bug", "a third bug"])
        self.assertEqual(bugs.said_untold(bugs.untold()), "I looked at 2 bugs you reported: 1 is fixed, and 1 I can't fix myself. Ask me what's on the bug list to hear more.")
        self.assertEqual(bugs.untold(date(2027, 2, 1)), [], "no news any more")

    def test_where_a_fix_came_from_is_said(self):
        fix = fixes.Fix("20261225-0442-1", "", "Douse that beam.", "flashlight", "do as for \u201cflashlight off\u201d", checks={"from": "reported", "said": "all my tests pass with it"})
        self.assertTrue(fixes.said_waiting([fix]).startswith("I looked at the bug you reported, and drafted a fix"))
        fix.checks["from"] = "practice"
        self.assertTrue(fixes.said_waiting([fix]).startswith("There was nothing to fix last night, so I practised, and drafted a fix"))
        del fix.checks["from"]
        self.assertTrue(fixes.said_waiting([fix]).startswith("I drafted a fix to my own code: to understand \u201cDouse that beam.\u201d as: do as for"))


WAYS = ["New tricks?", "Got any news for me?", "Learned anything new?", "Any changes with you?", "Picked up any new skills?"]


class Practice(Kept):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(_practice, "next_ones", lambda today: ["what's new", "stop"]), mock.patch.object(meant, "guess", return_value=None),
                  mock.patch("puck_server.meaning.available", return_value=False)):
            p.start()
            self.addCleanup(p.stop)

    def which(self, right=lambda said: True):
        """A model that knows each sentence of Puck's own, and says "what's new" of the others that `right` lets through."""
        orders = list(_reported.sentences())
        new = orders.index("what's new") + 1

        def answer(messages):
            self.asked.append(messages)
            if messages[0]["content"] == _practice.SAY_IT:
                return "\n".join(["1. " + WAYS[0], "- \"" + WAYS[1] + "\"", *WAYS[2:], "What's new?", "Hm", ".*"]) if messages[1]["content"] == "what's new" else ""
            said = re.findall(r"^([A-Z]): (.+)$", messages[1]["content"].split("## What is said")[1], re.M)
            return "\n".join(f"{a}: {orders.index(s) + 1 if s in orders else new if right(s) else 0}" for a, s in said)
        return answer

    def test_what_it_misses_becomes_one_case(self):
        case, = _practice.cases(self.which(), NIGHT)
        self.assertEqual((case.heard, case.more, case.meant, case.like, case.day, case.bug), (WAYS[0], tuple(WAYS[1:]), "whats_new", "what's new", "", ""))
        self.assertEqual(json.loads((self.base / "fixes" / "practised.json").read_text()), {"what's new": "2026-12-25"})
        self.assertFalse(_night.deleted(case))

    def test_only_what_plainly_means_it(self):
        case, = _practice.cases(self.which(lambda s: s not in WAYS[:2]), NIGHT)
        self.assertEqual((case.heard, *case.more), tuple(WAYS[2:]))
        self.assertEqual(_practice.cases(self.which(lambda s: s in WAYS[:2]), NIGHT), [], "too few to be worth a fix")

    def test_a_model_that_gets_the_known_ones_wrong_isnt_believed(self):
        n = list(_reported.sentences()).index("what's new") + 1
        self.assertEqual(_practice.plainly("what's new", WAYS, self.ask("\n".join(f"{chr(65 + k)}: {n}" for k in range(9)))), [])

    def test_what_puck_does_at_once_isnt_missed(self):
        volume = commands.parse("what's your volume")
        self.assertTrue(_practice.takes("How loud are you set?", volume) or commands.parse("How loud are you set?") is None)
        with mock.patch.object(meant, "guess", return_value=("volume_ask", "meaning", 0.9, "")):
            self.assertTrue(_practice.takes("Blah blah blah blah.", volume))
        with mock.patch.object(meant, "guess", return_value=("volume", "meaning", 0.9, "louder")):
            self.assertFalse(_practice.takes("Blah blah blah blah.", commands.parse("louder")), "it would only ask")

    def test_none_while_enough_is_waiting_and_none_when_time_is_up(self):
        with mock.patch.object(_practice, "waiting", lambda: [1, 2, 3]):
            self.assertEqual(_practice.cases(self.which(), NIGHT), [])
        self.assertEqual(self.asked, [])

        def over(messages):
            raise fixes.NotTonight
        self.assertEqual(_practice.cases(over, NIGHT), [])
        self.assertEqual(_practice.practised(), {})


class WhatToPractise(Kept):
    def test_what_is_asked_for_most_first_and_not_all_of_one_kind(self):
        self.spoken("2026-12-24", *[("Talk faster.", "voice_speed")] * 6, *[("What's new?", "whats_new")] * 4, ("Why is the sky blue?", None))
        self.spoken("2026-10-01", *[("Red flashlight.", "flashlight")] * 50)
        self.assertEqual(_practice.used(NIGHT), {"voice_speed": 6, "whats_new": 4})
        order = _practice.next_ones(NIGHT)
        self.assertEqual([_reported.sentences()[s].kind for s in order[:3]], ["voice_speed", "whats_new", "voice_speed"])
        _practice._remember(order[0], NIGHT)
        self.assertNotIn(order[0], _practice.next_ones(NIGHT))
        self.assertIn(order[0], _practice.next_ones(date(2027, 5, 1)))
        self.assertGreater(len(order), 50)
        self.assertEqual([s for s in order if "TARS" in s or "50" in s], [], "another way to say it would have another name, or number")

    def test_what_went_to_the_model_lately_is_never_taken(self):
        self.spoken("2026-12-24", ("Anything new about the gel?", None), ("Turn off the flashlight.", None), ("Louder.", "volume"))
        self.assertEqual(_night.for_the_model(today=NIGHT), ["Anything new about the gel?"])


class TheNight(Kept):
    """Which comes first."""

    def run_with(self, reported=(), found=(), practice=()):
        root, tried = self.base / "server", []
        (root / "tests").mkdir(parents=True, exist_ok=True)

        def draft(case, *args, **more):
            tried.append(case.heard)
            return types.SimpleNamespace(id="20261225-0442-1") if case.heard != "no luck" else None
        with mock.patch.object(_night, "draft", draft), mock.patch.object(_night, "_baseline", return_value=None), \
                mock.patch.object(_reported, "cases", lambda ask, today: list(reported)), mock.patch.object(_practice, "cases", lambda ask, today: list(practice)), \
                mock.patch.object(_night, "cases", lambda notes, today: list(found)), mock.patch.object(_night, "to_check_again", lambda root: []), \
                mock.patch.object(_night, "teachable", return_value=True), mock.patch.object(_night, "work_folder", lambda: self.base / "work"), \
                mock.patch.object(_night, "done_with"):
            _night.run(root=root, notebook=self.base / "notebook", today=NIGHT, wait=False, settings=object(), ask=object())
        return tried

    def test_reported_then_found_then_practice(self):
        bug, _ = bugs.add("what you did at 20:30", TURN, datetime(2026, 12, 24, 20, 31))
        mine = _night.Case("Douse that beam.", "flashlight", "2026-12-24", "20:30", "flashlight off", bug=bug.key)
        found = _night.Case("Torch away.", "flashlight", "2026-12-24", "09:00", "flashlight off")
        ours = _night.Case("New tricks?", "whats_new", "", "", "what's new", more=("Any changes with you?",))
        self.assertEqual(self.run_with([mine], [found], [ours]), ["Douse that beam.", "Torch away."])
        self.assertEqual((bugs.read()[0].fix, bugs.read()[0].to_look_at()), ("20261225-0442-1", False))
        self.assertEqual(self.run_with([], [found], [ours]), ["Torch away."])
        self.assertEqual(self.run_with([], [], [ours]), ["New tricks?"])
        self.assertEqual(self.run_with(), [])

    def test_the_same_from_the_report_is_done_once(self):
        mine = _night.Case("Douse that beam.", "flashlight", "2026-12-24", "20:30", "flashlight off", bug="x/1")
        self.assertEqual(self.run_with([mine], [_night.Case("Douse that beam", "flashlight", "2026-12-24", "20:30")]), ["Douse that beam."])

    def test_two_nights_without_a_fix(self):
        bug, _ = bugs.add("what you did at 20:30", TURN, datetime(2026, 12, 24, 20, 31))
        mine = _night.Case("no luck", "flashlight", "2026-12-24", "20:30", "flashlight off", bug=bug.key)
        self.run_with([mine])
        self.assertTrue(bugs.read()[0].to_look_at())
        self.run_with([mine])
        self.assertEqual([n.what for n in bugs.read()[0].notes], ["Looked", "Needs"])

    def test_a_question_gives_way_and_is_asked_again(self):
        root, answers = self.base / "server", [_night.talking.GaveWay(), "NO"]
        (root / "tests").mkdir(parents=True)

        def ask(settings, messages, think):
            if isinstance(answers[0], Exception):
                raise answers.pop(0)
            return answers.pop(0)
        got = []
        with mock.patch.object(_reported, "cases", lambda ask, today: got.append(ask([{}])) or []), mock.patch.object(_practice, "cases", return_value=[]), \
                mock.patch.object(_night.talking, "wait_until_quiet", return_value=True):
            _night.run(root=root, notebook=self.base / "notebook", today=NIGHT, wait=False, settings=object(), ask=ask)
        self.assertEqual((got, answers), (["NO"], []))


class Drafted(Kept):
    """A fix by "means the same as", checked in a copy of Puck as every fix is."""

    def drafting(self, case, answers):
        real, work, asked = self.base / "real", self.base / "work", []
        for part in ("src", "tests"):
            shutil.copytree(SERVER / part, real / part)
        work.mkdir()

        def ask(settings, messages, think):
            asked.append(messages[-1]["content"])
            answer = answers[len(asked) - 1]
            if not hasattr(answer, "known"):
                return answer
            orders = list(_reported.sentences())
            said = re.findall(r"^([A-Z]): (.+)$", messages[-1]["content"].split("## What is said")[1], re.M)
            told = dict(line.split(": ") for line in answer.splitlines())
            return "\n".join(f"{a}: {orders.index(told.get(a, s)) + 1 if told.get(a, s) in orders else 0}" for a, s in said)
        return _night.draft(case, real, work, types.SimpleNamespace(tiiny_model="stand-in"), ask), asked

    @staticmethod
    def blind(*answers):
        """The model's answer to which orders these are, the sentences mixed in told right."""
        class Told(str):
            pass
        told = Told("\n".join(answers))
        told.known = True
        return told

    def test_the_same_asked_for_before_in_other_words_is_no_reason_against_it(self):
        self.spoken(f"{date.today()}", ("Hey Puck, douse that beam.", None), ("Put that beam out.", None))
        case = _night.Case("Douse that beam.", "flashlight", "2026-12-24", "20:30", "flashlight off", bug="x/1")
        fix, asked = self.drafting(case, ["ADD: (?:douse that beam|put that beam out)", self.blind("A: flashlight off")])
        self.assertEqual((len(asked), fix.alternative), (2, "(?:douse that beam|put that beam out)"))
        self.assertNotIn("Hey Puck", asked[1], "the sentence itself isn't asked about")

    def test_a_reported_one_for_a_command_no_pattern_decides(self):
        self.spoken(f"{date.today()}", ("Is there anything I should say yes to at the committee?", None), ("Anything I should say no to?", None))
        case = _night.Case("Anything I should say yes to?", "fix_list", "2026-12-24", "20:30", "what's waiting for me", bug="x/1")
        # (the first takes something that went to the model, and asked blind, the model says it means something else)
        fix, asked = self.drafting(case, ["ADD: anything i should say (?:yes|no) to", self.blind("A: 0"),
                                          "ADD: (?:is there )?anything (?:i should say yes to|for me to approve)"])
        self.assertIsNotNone(fix, asked)
        self.assertIn("A: Anything I should say no to?", asked[1])
        self.assertIn("It takes 1 thing as well that were really said to Puck", asked[2])
        self.assertEqual((fix.pattern, fix.like, fix.does, fix.checks["from"]),
                         ("_SAME_AS", "what's waiting for me", "do as for \u201cwhat's waiting for me\u201d", "reported"))
        after = (fixes.folder() / fix.id / "after" / "src/puck_server/commands.py").read_text()
        self.assertIn(fixes.learned_line("_SAME_AS", fix.alternative, fix.id, fix.like), after)

    def test_what_the_model_cant_word_is_learned_word_for_word(self):
        case = _night.Case("Douse that beam, would you.", "flashlight", "2026-12-24", "20:30", "flashlight off", bug="x/1")
        fix, asked = self.drafting(case, ["ADD: .*", "ADD: something else entirely"])
        self.assertEqual((len(asked), fix.alternative), (2, commands.words_of(case.heard)))

    def test_what_has_a_number_in_it_or_is_a_machines_is_only_ever_its_very_words(self):
        """"Do it for like ten", taught with a wording of the model's that takes twenty too, set ten minutes both times."""
        ten = _night.Case("Do it for like ten.", "timer_set", "2026-12-24", "20:30", "set a timer for ten minutes", bug="x/1")
        fix, asked = self.drafting(ten, [])
        self.assertEqual((asked, fix.alternative, fix.like), ([], commands.words_of(ten.heard), ten.like))
        for heard, meant, like, only in (("Wake the robot.", "machine_act", "turn on the lights on the robot", True), ("A bit louder.", "flashlight", "flashlight on", True),
                                         ("Make it half.", "volume", "quieter", True), ("Douse that beam.", "flashlight", "flashlight off", False)):
            self.assertEqual(_night.only_its_words(_night.Case(heard, meant, "", "", like)), only, heard)

    def test_practice_has_to_take_most_of_the_ways(self):
        case = _night.Case(WAYS[0], "whats_new", "", "", "what's new", more=tuple(WAYS[1:]))
        fix, asked = self.drafting(case, ["ADD: new tricks", "ADD: (?:new tricks|got any news for me|any changes with you|learned anything new)"])
        self.assertIn("It takes only 0 of those 4 other ways", asked[1])
        self.assertEqual((fix.does, fix.checks["ways"], fix.checks["from"]), ("do as for \u201cwhat's new\u201d, also said in 3 other ways", 4, "practice"))


if __name__ == "__main__":
    unittest.main()
