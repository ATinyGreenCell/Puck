"""The bug list (bugs.py): what goes wrong with Puck, as it is told by voice, and what becomes of it."""

import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_audit_blind_asks import FastTalk  # noqa: E402
from test_forget import A_HEARD, World  # noqa: E402

from puck_server import bugs, commands, fixes, forget, notebook, session  # noqa: E402
from puck_server.commands import Command  # noqa: E402

THAT = Command("bug_add", called="that")


def add(text, **more):
    return Command("bug_add", text=text, **more)


class Sentences(unittest.TestCase):
    def check(self, cases):
        for said, want in cases.items():
            self.assertEqual(commands.parse(said), want, said)

    def test_reporting_one(self):
        self.check({
            # (put as one was on 2026-12-22, which went to the language model)
            "Could you file a bug report which says that the red light won't go off?": add("the red light won't go off"),
            "Report a bug: you read the wrong step.": add("you read the wrong step"),
            "Report a bug you read the wrong step": add("you read the wrong step"),   # (the recognizer drops colons)
            "Hey Puck, log a bug that the timer doesn't ring.": add("the timer doesn't ring"),
            "I'd like to report a bug. When I say next, it skips two steps.": add("When I say next, it skips two steps"),
            "Make a bug report that says the watch goes dark too early.": add("the watch goes dark too early"),
            "Bug: you cut me off.": add("you cut me off"),
            "New bug, you cut me off in the middle of a note.": add("you cut me off in the middle of a note"),
            "There's a bug in the app, the text runs off the screen.": add("the text runs off the screen"),
            "I found a bug: volume up turns the light on.": add("volume up turns the light on"),
            "You've got a bug in your timers.": add("a bug in your timers"),
            "Can you fix the bug where you read the wrong step?": add("you read the wrong step"),
            "Add the timer reads out the wrong name to the bug list.": add("the timer reads out the wrong name")})

    def test_that_was_one(self):
        self.check({"That was a bug.": THAT, "Okay, that's definitely a bug.": THAT, "Report that as a bug.": THAT,
                    "Can you log that as a bug?": THAT, "Flag that.": THAT, "Put that on the bug list.": THAT,
                    "That was a bug, please.": THAT,
                    "That was a bug, you read the wrong step.": add("you read the wrong step", called="that"),
                    "That was a bug, you should have turned off the light.":
                        add("turned off the light", called="that", label="should"),
                    "That's a bug. I asked for the weather.": add("I asked for the weather", called="that", label="should"),
                    # (and it is done now)
                    "That was a bug. Turn off the flashlight.":
                        add("Turn off the flashlight", called="that", label="should", then=Command("flashlight", label="off"))})

    def test_without_what_it_was_it_is_asked(self):
        for said in ("Report a bug.", "I have a bug to report.", "I found a bug.", "Bug report.", "There's a bug.",
                     "I want to report a bug in the app.", "Can you take a bug report?", "I'm reporting a bug.", "Report a bug: volume."):
            self.assertEqual(commands.parse(said), Command("bug_ask"), said)

    def test_reading_the_list_and_ending_one(self):
        for said in ("What's on the bug list?", "What bugs are on your list?", "Read me the bug list.", "Did you fix the bug I reported?",
                     "Any news on the bugs?", "Show me the bugs.", "Have you looked at the bugs yet?", "Fix that bug.", "Can you fix my bugs?"):
            self.assertEqual(commands.parse(said), Command("bug_list"), said)
        self.check({"Take the first bug off the list.": Command("bug_gone", text="first"),
                    "Remove the timer bug.": Command("bug_gone", text="timer"),
                    # (it cancelled a timer)
                    "Remove the bug report about the timer.": Command("bug_gone", text="timer"),
                    "Forget that bug.": Command("bug_gone"),
                    "The timer bug is fixed.": Command("bug_gone", text="timer", called="fixed"),
                    "That bug is fixed now.": Command("bug_gone", called="fixed")})

    def test_what_isn_t_one(self):
        """Bugs at a bench may as well be bacteria, or on the leaves; and a report is not always one of a bug."""
        for said in ("There's a bug on my tobacco leaves.", "What bugs eat tobacco leaves?", "How are my bugs doing?", "There is a bug in the tube.",
                     "Is that a bug?", "That's a bug?", "That's not a bug.", "What's a bug report?", "Note that there's a bug in the incubator.", "What kind of bug is that?",
                     "Add bug spray to my to-do list.", "Remind me to buy bug spray.", "Give me a status report.", "Flag the third colony.",
                     "Are there separate kinds of notes, say lab notes and bug reports and shopping?",
                     "Did you look at the bugs under the microscope?", "Fix the bug in my script.", "That's a bug, never mind.", "Report the results to Dave.",
                     "Add fix the bug to my to-do list.", "Remind me tomorrow to report a bug to the vendor.", "I found a bug in my petri dish."):
            kinds = {c.kind for c in commands.parts(commands.parse(said))}
            self.assertFalse(any(k.startswith("bug_") for k in kinds), said)

    def test_no_sentence_holds_anything_up(self):
        for text in ("report a bug " * 40, "a " * 300 + "bug", "that is " + "a bug " * 80, "report " + "a " * 250 + "bug x", "bug" + " " * 500 + "x",
                     "report a bug" + ". " * 200, "forget " + "the " * 100 + "bug", "fix the " + "a " * 200 + "bug"):
            with quick.at_most(0.1, text[:30]):
                bugs.parse(text)


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(tmp.name) / "notebook")
        patch.start()
        self.addCleanup(patch.stop)


NOW = datetime(2026, 12, 24, 20, 31)


class TheList(Folder):
    def test_written_read_and_noted(self):
        bug, new = bugs.add("the timer read out the wrong name.", "20261224-203012-1f2a3b", NOW)
        self.assertTrue(new)
        self.assertIn("- [ ] the timer read out the wrong name (reported 2026-12-24 20:31; about 20261224-203012-1f2a3b)", bugs.path().read_text())
        self.assertEqual(bugs.read(), [bug])
        self.assertFalse(bugs.add("The timer read out the wrong name!", "", NOW)[1], "the same words")
        self.assertTrue(bugs.note(bug, "Should", "read out the gel", date(2026, 12, 24)))
        self.assertTrue(bug.to_look_at())
        self.assertTrue(bugs.note(bug, "Needs", "the wording is right, the name was misheard", date(2026, 12, 25)))
        got = bugs.read()[0]
        self.assertEqual((got.should, got.to_look_at(), got.done), ("read out the gel", False, False))
        bugs.note(got, "Should", "said gel", date(2026, 12, 26))
        self.assertTrue(bugs.read()[0].to_look_at(), "something was added since: it is looked at again")
        bugs.note(got, "Fixed", "you said so")
        self.assertEqual(([b.done for b in bugs.read()], bugs.waiting()), ([True], []))

    def test_two_of_what_just_happened_are_two(self):
        one, _ = bugs.add("what you did at 20:29", "20261224-202912-aaaaaa", NOW)
        two, new = bugs.add("what you did at 20:30", "20261224-203044-bbbbbb", NOW)
        self.assertTrue(new)
        self.assertTrue(one.pointed and two.pointed)
        self.assertFalse(bugs.add("what you did at 20:30", "20261224-203044-bbbbbb", NOW)[1])
        tomorrow, new = bugs.add("what you did at 20:30", "20261225-203044-cccccc", NOW + timedelta(days=1))
        self.assertTrue(new, "another day's")
        self.assertEqual(len({one.key, two.key, tomorrow.key}), 3)

    def test_the_one_meant(self):
        for text in ("the timer read out the wrong name", "volume up turns the light on", "you cut me off"):
            bugs.add(text, now=NOW)
        every = bugs.waiting()
        for which, n in (("first", 0), ("the first 1", 0), ("number 2", 1), ("the last one", 2), ("third", 2), ("timer", 0), ("the light", 1), ("cutting me off", 2),
                         ("cut off", 2), ("number 9", None), ("the", None), ("autoclave", None)):
            self.assertEqual(bugs.find(which, every), every[n] if n is not None else None, which)

    def test_the_file_is_theirs(self):
        bugs.path().parent.mkdir(parents=True)
        bugs.path().write_text("# Bug list\n\nMy own thoughts.\n- [x] an old one (reported 2026-12-01)\n- [ ] one written by hand\n" + "- [ ] a" + " " * 40000 + "x\n")
        with quick.at_most(0.5):
            bugs.add("you cut me off", now=NOW)
        self.assertIn("My own thoughts.\n- [x] an old one", bugs.path().read_text())
        self.assertEqual([b.text for b in bugs.waiting()], ["one written by hand", "you cut me off"])
        self.assertTrue(forget._yours(bugs.path()))

    def test_read_out_with_what_became_of_each(self):
        self.assertIn("nothing on my bug list", bugs.say_list()[0])
        bugs.add("volume up turns the light on", now=NOW)
        self.assertEqual(bugs.say_list(), ["1 bug on my list.", "\u201cvolume up turns the light on\u201d. I'll look at it tonight."])
        bugs.note(bugs.read()[0], "Fix", "20261225-0442-1, to understand it as louder")
        bug, _ = bugs.add("what you did at 20:30", "20261224-203012-aaaaaa", NOW)
        bugs.note(bug, "Needs", "the answer took 9 seconds")
        with mock.patch.object(commands, "say_when", return_value="today at 8:30 PM") as when:
            said = bugs.say_list(lambda b: "Louder." if b.about else "")
        when.assert_called_with("2026-12-24 20:30")
        self.assertEqual(said, ["2 bugs on my list.",
                                "1: \u201cvolume up turns the light on\u201d. I drafted a fix for it, which is waiting on your watch's screen.",
                                "2: what I did today at 8:30 PM, when you said \u201cLouder.\u201d. I can't fix that one myself. The answer took 9 seconds."])

    def test_a_fix_that_was_decided_is_written_under_it(self):
        for n, text in enumerate(("one bug here", "another bug here", "a third bug here", "a fourth")):
            bugs.add(text, now=NOW)
            bugs.note(bugs.read()[n], "Fix", f"fix-{n}, to understand it")
        states = {"fix-0": "shipped", "fix-1": "declined", "fix-2": "drafted"}
        with mock.patch.object(fixes, "get", lambda i: types.SimpleNamespace(id=i, state=states[i]) if i in states else None):
            bugs.refresh()
            bugs.refresh()
        self.assertEqual([(b.done, b.fix, len(b.notes)) for b in bugs.read()],
                         [(True, "fix-0", 2), (False, "", 2), (False, "fix-2", 1), (False, "fix-3", 1)])
        self.assertIn("still open", bugs.state(bugs.read()[1]))

    def test_a_fix_that_was_checked_anew_is_the_bugs_then(self):
        for n, text in enumerate(("one bug here", "another bug here", "a third bug here")):
            bugs.add(text, now=NOW)
            bugs.note(bugs.read()[n], "Fix", f"fix-{n}, to understand it")
        said = {"fix-0": ("Douse that beam.", "flashlight off"), "fix-1": ("Flashlight off.", "flashlight off"), "fix-2": ("Lose the beam.", "flashlight off")}
        old = {i: types.SimpleNamespace(id=i, state="stale", heard=heard, meant="flashlight", like=like) for i, (heard, like) in said.items()}
        new = types.SimpleNamespace(id="fix-9", state="drafted")
        with mock.patch.object(fixes, "get", {**old, "fix-9": new}.get), \
                mock.patch.object(fixes, "for_heard", lambda heard, meant: new if heard == "Douse that beam." else None):
            bugs.refresh()
            bugs.refresh()
        self.assertEqual([(b.done, b.fix, len(b.notes)) for b in bugs.read()], [(False, "fix-9", 2), (True, "fix-1", 2), (False, "fix-2", 1)])


class Deleted(World):
    """An exchange deleted for good, and the bug list."""

    def test_a_report_that_only_pointed_at_it_goes_with_it(self):
        bugs.add("what you did at 02:27", self.a_id, datetime(2026, 12, 20, 2, 28))
        kept, _ = bugs.add("what you did at 02:30", self.b_id, datetime(2026, 12, 20, 2, 31))
        own, _ = bugs.add("you talk too fast", self.a_id, datetime(2026, 12, 20, 2, 32))
        gone = [e for e in forget.exchanges(date(2026, 12, 20)) if e.turn == self.a_id]
        self.assertEqual(bugs.exchange(kept).turn, self.b_id)
        forget.delete(gone)
        text = bugs.path().read_text()
        self.assertNotIn(self.a_id, text)
        self.assertIn(self.b_id, text)
        self.assertEqual([b.text for b in bugs.read()], ["what you did at 02:30", "you talk too fast"])

    def test_no_word_of_what_was_said_is_ever_copied(self):
        bug, _ = bugs.add("what you did at 02:27", self.a_id, datetime(2026, 12, 20, 2, 28))
        self.assertNotIn("Rivera", bugs.path().read_text())
        self.assertIn(A_HEARD[:30], bugs.aloud(bug, bugs.AboutBugs._heard_then(bug)))
        forget.delete([e for e in forget.exchanges(date(2026, 12, 20)) if e.turn == self.a_id])
        self.assertEqual(bugs.AboutBugs._heard_then(bug), "")

    def test_the_report_itself_stays_and_is_named(self):
        e = forget.Exchange(date(2026, 12, 20), datetime(2026, 12, 20, 2, 27, 10), "Report a bug: you talk too fast.", did={"bug_add"})
        bugs.add("you talk too fast", "", datetime(2026, 12, 20, 2, 27))
        self.assertEqual([x["as"] for x in forget._still_yours([e])], ["bug"])
        bugs.note(bugs.read()[0], "Should", "talk at half the speed", date(2026, 12, 20))
        e = forget.Exchange(date(2026, 12, 20), datetime(2026, 12, 20, 2, 28, 10), "Talk at half the speed.")
        self.assertEqual([x["as"] for x in forget._still_yours([e])], ["bug"])
        self.assertIn("bug list", forget._STAYS["bug"])


class InAConversation(FastTalk):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.before = []
        for patch in (mock.patch.object(forget, "newest_first", lambda device, asking="": iter(self.before)),
                      mock.patch.object(bugs, "exchange", lambda bug: next((e for e in self.before if e.turn == bug.about), None))):
            patch.start()
            self.addCleanup(patch.stop)

    def happened(self, heard, ago_s=20, turn="20261224-203012-1f2a3b"):
        at = datetime.now() - timedelta(seconds=ago_s)
        self.before.insert(0, forget.Exchange(at.date(), at, heard, turn=turn))
        return at

    def listed(self):
        return [(b.text, b.about, b.should) for b in bugs.read()]

    async def test_reported_in_words(self):
        said = await self.say("Report a bug: you read the wrong step.")
        self.assertEqual(said, "On my bug list: you read the wrong step. I'll look at it tonight.")
        self.assertEqual(self.listed(), [("you read the wrong step", "", "")])
        self.assertEqual(self.ctx.asked, [], "no model")
        self.assertIn("already", await self.say("Report a bug: you read the wrong step."))

    async def test_what_just_happened(self):
        at = self.happened("Turn it up a bit.")
        self.assertEqual(await self.say("That was a bug."), "On my bug list. What should I have done?")
        self.assertEqual(await self.say("Raised the volume a little."), "Got it. I'll look at it tonight.")
        self.assertEqual(self.listed(), [(f"what you did at {at:%H:%M}", "20261224-203012-1f2a3b", "Raised the volume a little")])
        self.assertNotIn("Turn it up", bugs.path().read_text())
        self.assertIn("when you said \u201cTurn it up a bit.\u201d", await self.say("What's on the bug list?"))

    async def test_the_order_itself_is_carried_out_and_written_down(self):
        self.happened("Set a time of five minutes.")
        await self.say("That was a bug.")
        self.assertIn("Timer set for 5 minutes", await self.say("Set a timer for five minutes."))
        self.assertEqual([s for s, _ in self.running()], [300])
        self.assertEqual(self.listed()[0][2], "Set a timer for five minutes.")
        await self.say("Set a timer for ten minutes.")
        self.assertEqual(len(bugs.read()[0].notes), 1, "only what answers the question")

    async def test_a_question_is_answered_and_written_down_only_if_it_is_the_one_that_went_wrong(self):
        self.happened("What does a begonia melt at?")
        await self.say("That was a bug.")
        await self.say("Why is the sky blue?")
        self.assertEqual((self.ctx.asked[-1], self.listed()[0][2]), ("Why is the sky blue?", ""))
        await self.say("That was a bug.")
        await self.say("What does agarose melt at?")
        self.assertEqual((self.ctx.asked[-1], self.listed()[0][2]), ("What does agarose melt at?", "What does agarose melt at?"))

    async def test_nothing_to_add(self):
        self.happened("Louder.")
        for answer in ("Never mind.", "I don't know.", "Nothing."):
            await self.say("That was a bug.")
            self.assertEqual(await self.say(answer), "Okay. I'll look at it tonight.")
        self.assertEqual(len(self.listed()), 1)

    async def test_asked_what_it_was(self):
        self.assertEqual(await self.say("Report a bug."), "What went wrong?")
        self.assertEqual(await self.say("When I say next, it goes back two steps."),
                         "On my bug list: When I say next, it goes back two steps. I'll look at it tonight.")
        self.assertEqual(await self.say("I have a bug to report."), "What went wrong?")
        self.assertEqual(await self.say("Never mind."), "Okay, no bug report.")
        self.assertEqual(await self.say("I have a bug to report."), "What went wrong?")
        self.assertIn("Timer set", await self.say("Set a timer for five minutes."))
        self.assertEqual(len(self.listed()), 1)

    async def test_with_nothing_just_before_it_asks(self):
        self.happened("Louder.", ago_s=3600)
        self.assertEqual(await self.say("That was a bug."), "I can't tell what that was about. What went wrong?")
        self.assertEqual(self.listed(), [])

    async def test_not_the_stop_that_ended_it_nor_a_report_before(self):
        at = self.happened("What's the weather?", 60, "20261224-203000-aaaaaa")
        self.happened("Stop.", 50, "20261224-203010-bbbbbb")
        self.happened("Report a bug: too slow.", 30, "20261224-203030-cccccc")
        self.assertEqual(self.s._exchange_before().turn, "20261224-203000-aaaaaa")
        self.assertIn("with what I should have done", await self.say("That was a bug, you should have told me about tomorrow."))
        self.assertEqual(self.listed(), [(f"what you did at {at:%H:%M}", "20261224-203000-aaaaaa", "told me about tomorrow")])

    async def test_something_puck_said_by_itself(self):
        self.happened("Louder.")
        self.s.conversation.unasked, self.s.conversation.spoke_at = "The printer has run out of filament.", session.time.monotonic()
        self.assertEqual(await self.say("That's a bug."), "On my bug list. I'll look at it tonight.")
        text, about, _ = self.listed()[0]
        self.assertTrue(text.startswith("what you said by yourself at ") and not about, text)

    async def test_taken_off_and_ticked_off(self):
        await self.say("Report a bug: you talk too fast.")
        await self.say("Report a bug: the light stays on.")
        self.assertEqual(await self.say("Forget that bug."), "Taken off my bug list: \u201cthe light stays on\u201d.")
        self.assertEqual(await self.say("The bug about talking too fast is fixed."), "Good. Ticked off: \u201cyou talk too fast\u201d.")
        self.assertEqual([(b.text, b.done) for b in bugs.read()], [("you talk too fast", True)])
        self.assertIn("nothing on my bug list", await self.say("Take the first bug off the list."))

    async def test_which_one_when_it_can_t_tell(self):
        await self.say("Report a bug: you talk too fast.")
        await self.say("Report a bug: the light stays on.")
        await self.say("What time is it?")
        await self.say("What's the date?")
        self.assertIn("Which bug?", await self.say("Forget that bug."))
        self.assertIn("couldn't tell", await self.say("Remove the autoclave bug."))
        self.assertEqual(len(self.listed()), 2)

    async def test_a_list_that_cannot_be_written_is_said(self):
        with mock.patch.object(bugs, "add", side_effect=OSError("full")), self.assertLogs("puck_server.bugs", "ERROR"):
            self.assertEqual(await self.say("Report a bug: you talk too fast."), "I couldn't get at my bug list.")

    def test_known_wherever_a_new_command_has_to_be(self):
        kinds = {"bug_add", "bug_should", "bug_gone", "bug_list"}
        self.assertTrue(kinds <= session.READS_THEIRS)
        self.assertTrue({"bug_add", "bug_ask", "bug_should", "bug_gone"} <= session.SIDE_EFFECTS)
        self.assertIn("_bug_ask", session.OPEN_QUESTIONS)


if __name__ == "__main__":
    unittest.main()
