"""Routines taught by voice (routines.py) and the wish list (wishes.py).

What these hold:
- a routine is only ever Puck's own commands, each carried out as if it had been said, so teaching one gives nobody a
  way to do anything they couldn't have said; what can't be a step is refused, and nothing is kept;
- its words can't be one of Puck's commands, a skill's, or a word that means something in a conversation;
- both are kept in the notebook, read again when edited by hand, with what can't be read left alone;
- a wish Puck can already grant is answered with how to ask, not kept.
"""

import asyncio
import tempfile
import time
import types
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import bodies, commands, forget, notebook, routines, skills, wishes
from puck_server.skills import Registry

import test_session   # noqa: F401 -- points the notebook and the entry files at a temporary folder
from test_session import FakeCtx, FakeWS
from puck_server import session as session_mod
from puck_server.session import Session

TAUGHT = "When I say gel time, set a 45-minute gel timer and note that the gel started."


class Notebook(unittest.TestCase):
    """A notebook of its own, and the server's skills with routines, for each test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-routines-")
        self.addCleanup(self.tmp.cleanup)
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name)),):
            patch.start()
            self.addCleanup(patch.stop)
        self.reg = Registry(yours=None, routines=True)
        patch = mock.patch.object(skills, "_registry", self.reg)
        patch.start()
        self.addCleanup(patch.stop)


class Teaching(Notebook):
    def test_what_is_taught_by_voice(self):
        cases = {
            TAUGHT: ("gel time", ["set a 45-minute gel timer", "note that the gel started"]),
            "when i say gel time set a 45 minute gel timer and note that the gel started":
                ("gel time", ["set a 45 minute gel timer", "note that the gel started"]),
            "Hey Puck, whenever I say 'lights out', turn off the flashlight and dim the screen.":
                ("lights out", ["turn off the flashlight", "dim the screen"]),
            "When I say plates, start a 10 minute timer for the plates, then add pour more plates to my to-do list.":
                ("plates", ["start a 10 minute timer for the plates", "add pour more plates to my to-do list"]),
            "From now on, when I say spin down, I want you to set a timer for 2 minutes called spin.":
                ("spin down", ["set a timer for 2 minutes called spin"]),
        }
        for said, (trigger, steps) in cases.items():
            cmd = commands.parse(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual((cmd.kind, cmd.label, cmd.text.split("\n")), ("routine_teach", trigger, steps), said)

    def test_a_note_with_and_in_it_is_one_step(self):
        cmd = commands.parse("When I say buffer, note that the gel started and the buffer is fresh.")
        self.assertEqual(cmd.text.split("\n"), ["note that the gel started and the buffer is fresh"])

    def test_what_isnt_teaching(self):
        for said in ("When I say the gel is done I mean the bands have separated.",
                     "Note that when I say stop the gel is done.", "When I say so.", "When I say jump, you ask how high."):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "routine_teach", said)

    def test_taught_it_is_kept_and_its_words_run_it(self):
        said = routines.teach("gel time", ["set a 45-minute gel timer", "note that the gel started"], self.reg,
                              date(2026, 12, 20))
        self.assertEqual(said, "Got it. When you say gel time, I'll set a timer for 45 minutes called gel, then note "
                               "down: The gel started.")
        self.assertIn("- gel time: set a 45-minute gel timer; note that the gel started (taught 2026-12-20)",
                      routines.path().read_text())
        for words in ("gel time", "Gel time!", "Hey Puck, it's gel time.", "Run the gel time routine."):
            found = self.reg.match(words)
            self.assertIsNotNone(found, words)
            self.assertEqual((found.origin, found.called), ("routine", "gel time routine"), words)
        self.assertIsNone(self.reg.match("gel timer"))

    def test_taught_again_it_changes(self):
        routines.teach("gel time", ["flashlight on"], self.reg)
        self.assertEqual(routines.teach("gel time", ["flashlight off"], self.reg),
                         "Changed. When you say gel time, I'll turn the flashlight off instead.")
        self.assertEqual([r.steps for r in routines.read()], [("flashlight off",)])

    def test_what_can_t_start_a_routine(self):
        cases = {"stop": "already means something", "yes": "already means something", "next": "already means something",
                 "set a timer for 5 minutes": "already", "look up the weather": "already one of my own commands",
                 "where are you running": "whereabouts skill already answers",
                 "one two three four five six seven": "a lot to say"}
        for trigger, why in cases.items():
            self.assertIn(why, routines.teach(trigger, ["flashlight on"], self.reg), trigger)
        self.assertEqual(routines.read(), [])

    def test_an_answer_to_an_offer_can_t_start_a_new_one_but_one_taught_before_still_runs(self):
        """"All clear" answers "Is the bed clear?" since 2026-12-22. A routine of theirs that starts with it stays."""
        for trigger in ("all clear", "print it", "not yet", "give me a second"):
            self.assertIn("already means something", routines.teach(trigger, ["flashlight on"], self.reg), trigger)
        self.assertEqual(routines.read(), [])
        with mock.patch.object(routines.commands, "answers_some_offer", lambda text: False):   # (as it was then)
            routines.teach("all clear", ["flashlight on"], self.reg)
        self.reg.routines_changed()
        self.assertEqual(self.reg.routine_trouble, {})
        self.assertEqual(self.reg.match("all clear").examples[0], "all clear")

    def test_what_can_t_be_a_step_keeps_nothing(self):
        for step in ("look up the weather", "set a timer", "start a lab entry", "forget that for good",
                     "remember that my tips are in drawer two", "what time is it"):
            said = routines.teach("bedtime", ["flashlight on", step], self.reg)
            self.assertIn(f'"{step}"', said, step)
        self.assertIn("isn't something I know how to do", routines.teach("bedtime", ["sing me a song"], self.reg))
        self.assertIn("at most 5 steps", routines.teach("bedtime", ["flashlight on"] * 6, self.reg))
        self.assertEqual(routines.read(), [])

    def test_edited_by_hand_it_is_read_again_and_a_bad_line_is_left_alone(self):
        routines.path().write_text("# Routines\n\nMy own words.\n- lights out: flashlight off (taught 2026-12-01)\n"
                                   "- a line with no colon\n- bedtime: look up the weather\n")
        self.reg.routines_changed()
        self.assertEqual(self.reg.match("lights out").origin, "routine")
        self.assertIsNone(self.reg.match("bedtime"))
        self.assertIn("isn't something a routine can do", self.reg.routine_trouble["bedtime"])
        routines.teach("gel time", ["flashlight on"], self.reg)
        text = routines.path().read_text()
        self.assertIn("My own words.", text)
        self.assertIn("- a line with no colon", text)

    def test_forgotten_it_runs_no_more(self):
        routines.teach("gel time", ["flashlight on"], self.reg)
        self.assertEqual(routines.forget("gel time", self.reg), "Forgotten. Gel time doesn't do anything any more.")
        self.assertIsNone(self.reg.match("gel time"))
        self.assertEqual(routines.forget("plates", self.reg), "I don't have a routine called plates.")

    def test_listed_and_forgotten_by_voice_parse(self):
        self.assertEqual(commands.parse("What routines do you know?"), commands.Command("routine_list"))
        self.assertIsNone(commands.parse("Forget the gel time routine."))   # (there is none: not taken from memory)
        routines.teach("gel time", ["flashlight on"], self.reg)
        routines.teach("lights out", ["flashlight off"], self.reg)
        self.assertEqual(commands.parse("Forget the gel time routine."), commands.Command("routine_forget", label="gel time"))
        self.assertEqual(commands.parse("Forget about the gel time routine."),
                         commands.Command("routine_forget", label="gel time"))
        self.assertEqual(commands.parse("Delete my routine called lights out"),
                         commands.Command("routine_forget", label="lights out"))
        self.assertEqual(commands.parse("Forget that routine."), commands.Command("routine_forget"))   # (the session's)
        self.assertEqual(routines.forget("", self.reg), "Which routine? Say forget, then its words, then routine.")
        self.assertEqual(routines.say_list(self.reg), ["You've taught me 2 routines.", "Gel time: turn the flashlight on.",
                                                       "Lights out: turn the flashlight off."])

    def test_a_skill_of_yours_can_t_take_a_routine_s_words(self):
        routines.teach("gel time", ["flashlight on"], self.reg)
        sk = skills.Skill(name="gelly", said="say gel things", examples=("gel time",), patterns=(r"gel time",),
                          run=lambda ask: "Mine!", origin="yours")
        self.assertIn("the gel time routine already answers 'gel time'", " ".join(self.reg._clashes(sk, self.reg.all())))


class Wishes(Notebook):
    def test_what_is_a_wish(self):
        cases = {"I wish you could read the plate reader.": "read the plate reader",
                 "I'd love it if you could flip a coin for me": "flip a coin for me",
                 "It would be great if you knew how to convert OD600 to cells per ml": "convert OD600 to cells per ml",
                 "Hey Puck, I really wish you could tell me when the autoclave is done.":
                     "tell me when the autoclave is done",
                 "Add reading the plate reader to my wish list.": "reading the plate reader",
                 "Make a wish: count the colonies on a plate.": "count the colonies on a plate"}
        for said, what in cases.items():
            self.assertEqual(commands.parse(said), commands.Command("wish_add", text=what), said)

    def test_what_isnt_a_wish(self):
        for said in ("I wish you a merry Christmas.", "I wish I could go home.", "I wish.", "Do you wish you could fly?"):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "wish_add", said)

    def test_made_read_and_taken_off(self):
        self.assertEqual(wishes.wish("read the plate reader", self.reg, date(2026, 12, 20)),
                         "On your wish list: read the plate reader. Tonight I'll try to draft a skill for it, for you "
                         "to approve.")
        self.assertIn("- [ ] read the plate reader (wished 2026-12-20)", wishes.path().read_text())
        self.assertEqual(wishes.wish("read the plate reader!", self.reg),
                         "That's on your wish list already: read the plate reader.")
        wishes.wish("flip a coin for me", self.reg)
        self.assertEqual(wishes.say_list(), ["2 wishes on your list.", "1: read the plate reader. Not tried yet.",
                                             "2: flip a coin for me. Not tried yet."])
        self.assertEqual(commands.parse("What's on my wish list?"), commands.Command("wish_list"))
        self.assertEqual(commands.parse("Take the plate reader off my wish list"),
                         commands.Command("wish_forget", text="the plate reader"))
        self.assertEqual(wishes.forget("the plate reader"), "Taken off your wish list: read the plate reader.")
        self.assertEqual(wishes.forget("number 1"), "Taken off your wish list: flip a coin for me.")
        self.assertIn("couldn't tell which wish", wishes.forget("the centrifuge"))

    def test_forget_that_wish_is_the_one_just_made(self):
        wishes.wish("read the plate reader", self.reg)
        wishes.wish("flip a coin for me", self.reg)
        self.assertEqual(commands.parse("Forget that wish."), commands.Command("wish_forget"))   # (the session's)
        self.assertEqual(wishes.forget(""), "Which wish? Say take, then the wish, off my wish list.")
        self.assertEqual(wishes.forget("last"), "Taken off your wish list: flip a coin for me.")

    def test_a_wish_puck_can_already_grant_is_answered_not_kept(self):
        self.assertEqual(wishes.wish("set a timer for 5 minutes", self.reg),
                         "I can already do that. Just say: set a timer for 5 minutes.")
        self.assertIn("whereabouts skill already does that", wishes.wish("tell me where you are running", self.reg))
        self.assertFalse(wishes.path().exists())

    def test_what_came_of_a_wish_is_written_under_it(self):
        wishes.add("flip a coin for me", date(2026, 12, 20))
        key = wishes.read()[0].key
        self.assertTrue(wishes.note(key, "Drafted", "the skill flip_a_coin, waiting for you "
                                                    "(tools/puck skills show flip_a_coin)", date(2026, 12, 21)))
        wish = wishes.read()[0]
        self.assertEqual((wish.draft, wish.open_for_drafting()), ("flip_a_coin", False))
        self.assertIn("    - Drafted 2026-12-21: the skill flip_a_coin", wishes.path().read_text())
        self.assertIn("I drafted a skill for it, flip a coin,", " ".join(wishes.say_list()))
        wishes.add("read the plate reader")
        other = wishes.read()[1]
        for _ in range(wishes.TRIES):
            self.assertTrue(other.open_for_drafting())
            wishes.note(other.key, "Tried", "it didn't read")
            other = wishes.read()[1]
        self.assertFalse(other.open_for_drafting())
        self.assertFalse(wishes.note("no such wish", "Tried", "x"))

    def test_the_file_is_theirs(self):
        wishes.path().write_text("# Wish list\n\nMy own thoughts.\n- [x] an old one (wished 2026-12-01)\n")
        wishes.wish("flip a coin for me", self.reg)
        text = wishes.path().read_text()
        self.assertIn("My own thoughts.", text)
        self.assertIn("- [x] an old one", text)
        self.assertEqual([w.text for w in wishes.read() if not w.done], ["flip a coin for me"])

    def test_deleting_what_was_said_leaves_them_as_the_to_do_list_is_left(self):
        routines.teach("gel time", ["flashlight on"], self.reg)
        wishes.wish("flip a coin for me", self.reg)
        self.assertTrue(forget._yours(routines.path()))
        self.assertTrue(forget._yours(wishes.path()))


class WhatTheReviewFound(Notebook):
    """The review of routines and the wish list, 2026-12-20: each case it found, kept found."""

    def test_memory_and_to_do_sentences_with_routine_or_wish_in_them_stay_theirs(self):
        cases = {"Forget that I have a morning routine.": "unremember",
                 "Forget what I told you about my plating routine.": "unremember",
                 "Delete the routine from my to-do list.": "todo_remove"}
        for said, kind in cases.items():
            self.assertEqual(getattr(commands.parse(said), "kind", None), kind, said)
        self.assertNotEqual(getattr(commands.parse("Forget about the autoclave routine."), "kind", None),
                            "routine_forget")

    def test_steps_after_a_full_stop_are_steps_and_the_read_back_is_what_will_be_done(self):
        cmd = commands.parse("When I say gel time, set a 45 minute timer. Also note that the gel started.")
        self.assertEqual(cmd.text.split("\n"), ["set a 45 minute timer", "note that the gel started"])
        cmd = commands.parse("When I say gel time, note that the gel started. Set a 45 minute timer.")
        self.assertEqual(cmd.text.split("\n"), ["note that the gel started", "Set a 45 minute timer"])

    def test_a_question_that_starts_when_i_say_is_a_question(self):
        for said in ("When I say hey Puck, how well do you hear me?", "If I say stop, will you stop the timer?",
                     "when i say hey puck how well do you hear me", "When I say the wake word quietly, can you hear me okay?"):
            self.assertIsNone(commands.parse(said), said)

    def test_words_that_mean_something_in_a_conversation_never_start_a_routine(self):
        for trigger in ("yes please", "go on", "continue", "not now", "five minutes", "ten", "what's next", "hold on",
                        "never mind that", "where were we", "all done", "end entry", "hey puck gel time", "undo"):
            said = routines.teach(trigger, ["flashlight off"], self.reg)
            self.assertFalse(said.startswith("Got it"), f"{trigger}: {said}")
        self.assertEqual(routines.read(), [])

    def test_a_routine_said_twice_in_the_file_is_forgotten_whole(self):
        routines.path().write_text("# Routines\n- Gel time: flashlight on\n- gel time.: flashlight off\n")
        self.reg.routines_changed()
        self.assertIn("Forgotten", routines.forget("gel time", self.reg))
        self.assertIsNone(self.reg.match("gel time"))

    def test_routines_that_can_t_run_are_listed_as_such(self):
        routines.path().write_text("# Routines\n- bedtime: look up the weather\n"
                                   "- lots: flashlight on; flashlight off; flashlight on; flashlight off; flashlight on; "
                                   "flashlight off\n")
        out = " ".join(routines.say_list(self.reg))
        self.assertIn("Bedtime can't run", out)
        self.assertIn("Lots can't run", out)

    def test_long_triggers_and_lookalikes_are_routines_of_their_own(self):
        for trigger in ("resuspend the pellets in buffer a", "resuspend the pellets in buffer b", "gel-time", "gel time"):
            self.assertTrue(routines.teach(trigger, ["flashlight on"], self.reg).startswith("Got it"), trigger)
        self.assertEqual(len([s for s in self.reg.all() if s.origin == "routine"]), 4)

    def test_teaching_inside_teaching_costs_no_time(self):
        import time
        said = "When I say a, " + ", ".join(f"when I say x{n}, set a timer for {n + 1} minutes" for n in range(12))
        t = time.perf_counter()
        commands.parse(said)
        self.assertLess(time.perf_counter() - t, 0.5)

    def test_a_line_of_spaces_costs_nothing(self):
        import time
        routines.path().write_text("- a:" + " " * 40000 + "x\n")
        wishes.path().write_text("- [ ] a" + " " * 40000 + "x\n")
        t = time.perf_counter()
        routines.read()
        wishes.read()
        self.assertLess(time.perf_counter() - t, 0.5)

    def test_wishes_are_numbered_as_they_are_read_out(self):
        wishes.path().write_text("# Wish list\n- [x] an old one (wished 2026-12-01)\n")
        wishes.wish("read the plate reader", self.reg)
        wishes.wish("flip a coin for me", self.reg)
        self.assertEqual(wishes.say_list()[1], "1: read the plate reader. Not tried yet.")
        self.assertEqual(commands.parse("Take the first one off my wish list.").text, "the first 1")
        self.assertEqual(wishes.forget("the first 1"), "Taken off your wish list: read the plate reader.")
        self.assertEqual(wishes.forget("number 1"), "Taken off your wish list: flip a coin for me.")

    def test_talk_that_isn_t_a_wish_stays_talk_and_a_request_is_done(self):
        for said in ("I wish you'd listen to me.", "I wish you would answer faster.", "I wish you could too.",
                     "I wish you could tell me the melting point of agarose.", "Add a wish to my wish list."):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "wish_add", said)
        self.assertEqual(commands.parse("I'd love it if you could add milk to my to-do list."),
                         commands.Command("todo_add", text="milk"))
        self.assertEqual(commands.parse("I wish you could tell me when the autoclave is done.").kind, "wish_add")

    def test_bare_words_answering_what_should_i_add_are_left_to_it(self):
        for said in ("Routines.", "Wish list."):
            self.assertIsNone(commands.parse(said), said)

    def test_forgetting_reads_back_their_words_so_they_are_marked_theirs(self):
        self.assertTrue({"routine_forget", "wish_forget"} <= session_mod.READS_THEIRS)

    def test_a_wish_taken_off_leaves_its_draft_and_says_so(self):
        from puck_server.skills import _draft
        folder = Path(self.tmp.name) / "skills"
        approvals = Path(self.tmp.name) / "skills-approved.json"
        with mock.patch.dict("os.environ", {"PUCK_SKILLS_DIR": str(folder), "PUCK_SKILLS_APPROVED": str(approvals)}):
            wishes.add("flip a coin for me")
            folder.mkdir()
            (folder / "coin_flip.py").write_text(_draft.heading("coin_flip", date(2026, 12, 21)) + "# the draft\n")
            wishes.note(wishes.read()[0].key, "Drafted", "the skill coin_flip, waiting for you")
            self.assertIn("still in your skills folder", wishes.forget("the coin"))
            self.assertTrue((folder / "coin_flip.py").exists(), "a file in your skills folder is yours to delete")


class WhatTheSecondReviewFound(Notebook):
    """The second review of routines and the wish list, 2026-12-20: each case it found, kept found."""

    def test_more_steps_than_a_routine_may_have_are_said_so(self):
        cmd = commands.parse("When I say gel time, set a 45 minute timer, note that the gel started, turn on the red "
                             "light, dim the screen, add buy agarose to my to-do list and turn the volume down.")
        self.assertEqual(len(cmd.text.split("\n")), 6)
        self.assertIn("at most 5 steps, and that was 6", routines.teach(cmd.label, cmd.text.split("\n"), self.reg))

    def test_a_part_puck_can_t_do_is_named_not_dropped(self):
        cmd = commands.parse("When I say spin, set a 2 minute timer and text Dave that the spin started.")
        said = routines.teach(cmd.label, cmd.text.split("\n"), self.reg)
        self.assertIn('"text Dave that the spin started"', said)
        cmd = commands.parse("When I say gel time, set a 45 minute timer, and when I say plates, set a 10 minute timer.")
        self.assertIn("one routine at a time", routines.teach(cmd.label, cmd.text.split("\n"), self.reg))
        self.assertEqual(routines.read(), [])

    def test_numbers_in_the_words_are_fine_and_what_puck_would_leave_out_is_said_so(self):
        self.assertTrue(routines.teach("round two", ["flashlight on"], self.reg).startswith("Got it. When you say round "
                                                                                         "two"))
        for said in ("round two", "Round 2.", "it's round two"):
            self.assertEqual(getattr(self.reg.match(said), "origin", None), "routine", said)
        self.assertIn('as just "lunch"', routines.teach("lunch for me", ["flashlight on"], self.reg))

    def test_natural_ways_to_list_and_forget_them(self):
        for said in ("What are my routines?", "Do I have any routines?"):
            self.assertEqual(commands.parse(said), commands.Command("routine_list"), said)
        self.assertIsNone(commands.parse("Forget gel time."))
        routines.teach("gel time", ["flashlight on"], self.reg)
        self.assertEqual(commands.parse("Forget gel time."), commands.Command("routine_forget", label="gel time"))
        cmd = commands.parse("When I say pcr prep, can you set a 45 minute timer?")
        self.assertEqual((cmd.kind, cmd.label), ("routine_teach", "pcr prep"))

    def test_its_words_are_said_back_as_they_were_said(self):
        self.assertIn("When you say PCR prep,", routines.teach("PCR prep", ["flashlight on"], self.reg))
        self.assertEqual(routines.say_list(self.reg)[1], "PCR prep: turn the flashlight on.")
        self.assertIn("note down: The gel ran", routines.teach("gel note", ["note that the gel\nran"], self.reg))

    def test_the_model_promising_a_routine_is_put_right(self):
        self.assertIn("I haven't learned that", session_mod._claim_fix(
            "Sure! When you say gel time, I'll set a 45-minute timer and note it."))

    def test_wishes_that_are_requests_questions_or_talk(self):
        cases = {"It would be great if you could check my notes for the centrifuge speed.": "lookup_own",
                 "I'd love it if you could look through my notes.": "lookup_own",
                 "I wish you could find my notes on the glycerol stocks.": "lookup_own"}
        for said, kind in cases.items():
            self.assertEqual(getattr(commands.parse(said), "kind", None), kind, said)
        for said in ("I wish you could have seen the gel.", "I wish you could hear yourself.",
                     "It would be nice if you could keep it down.", "I wish you could stop interrupting me.",
                     "I wish you could just tell me the melting point of agarose.",
                     "I wish you could work out how much NaCl I need for 500 mL of 1 M.", "What did you draft?"):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "wish_add", said)
        for said, what in {"I wish you could look up papers every week.": "look up papers every week",
                           "Can you add flipping coins to my wish list?": "flipping coins",
                           "I wish you could convert OD600 to cells per ml.": "convert OD600 to cells per ml"}.items():
            self.assertEqual(commands.parse(said), commands.Command("wish_add", text=what), said)

    def test_puck_claims_only_what_it_really_can(self):
        for what in ("set a timer whenever I open the incubator", "remind me to check the plates every morning",
                     "remember my samples by their barcode", "write down the weight from the balance"):
            self.assertEqual(wishes.already(what, self.reg), "", what)
        self.assertIn("I can already", wishes.already("set a timer for 5 minutes", self.reg))

    def test_a_wish_made_again_with_the_answer_takes_the_question_s_place(self):
        wishes.add("read the plate reader")
        wishes.note(wishes.read()[0].key, "Asked", "How does the plate reader connect?")
        said = wishes.wish("read the plate reader over USB", self.reg)
        self.assertTrue(said.startswith("Updated your wish: read the plate reader over USB."), said)
        self.assertEqual([(w.text, w.notes) for w in wishes.read()], [("read the plate reader over USB", [])])


class WhatTheThirdReviewFound(Notebook):
    """The third review, 2026-12-20: the second round's fixes, where they reached too far."""

    def test_when_and_if_in_a_search_keep_it_a_search(self):
        for said in ("It would be great if you could search my notes for when I last made agarose.",
                     "I'd love it if you could check my notes for when I poured the plates."):
            self.assertEqual(getattr(commands.parse(said), "kind", None), "lookup_own", said)
        for said in ("I wish you could tell me how much NaCl I need if I make 500 mL of 1 M.",
                     "I wish you could tell me if agarose melts at 90 degrees."):
            self.assertIsNone(commands.parse(said), said)
        self.assertEqual(commands.parse("I wish you could tell me when the autoclave is done.").kind, "wish_add")

    def test_true_promises_of_the_model_are_left_alone(self):
        for said in ("When you say stop, I'll silence the alarm.", "If you say next, I'll read the next step.",
                     "When you say hey Puck, I'll start listening."):
            self.assertIsNone(session_mod._claim_fix(said), said)
        routines.teach("gel time", ["set a timer for 45 minutes called gel"], self.reg)
        self.assertIsNone(session_mod._claim_fix("When you say gel time, I'll set a 45-minute timer called gel."))

    def test_what_puck_can_already_do_is_said_how_to_ask_and_kept_out_of_the_list(self):
        self.assertEqual(wishes.wish("add milk to my to-do list", self.reg),
                         "I can already do that: say add, then the task, to my to-do list.")
        self.assertIn("for two, say and another for", wishes.wish("set two timers at once", self.reg))
        self.assertFalse(wishes.path().exists())
        for said, kind in {"It would be great if you could start a lab entry.": "note_start",
                           "I'd love it if you could set a timer.": "timer_ask"}.items():
            self.assertEqual(commands.parse(said).kind, kind, said)

    def test_an_answer_takes_the_place_only_of_the_wish_it_answers(self):
        wishes.add("read the plate reader")
        wishes.note(wishes.read()[0].key, "Asked", "How does the plate reader connect?")
        self.assertTrue(wishes.wish("read the barcode reader", self.reg).startswith("On your wish list"))
        self.assertEqual([w.text for w in wishes.read()], ["read the plate reader", "read the barcode reader"])

    def test_forgetting_the_very_wish_just_made(self):
        wishes.add("read the plate reader over USB")
        wishes.add("read the plate reader")
        self.assertEqual(wishes.forget("read the plate reader", exact=True),
                         "Taken off your wish list: read the plate reader.")
        self.assertEqual([w.text for w in wishes.read()], ["read the plate reader over USB"])

    def test_a_routine_whose_words_start_with_the_is_forgotten_the_natural_way(self):
        routines.teach("the plates", ["flashlight on"], self.reg)
        for said in ("Forget the plates routine.", "Forget about the plates routine.", "Remove the plates routine."):
            self.assertEqual(commands.parse(said), commands.Command("routine_forget", label="the plates"), said)
        routines.teach("lunch", ["flashlight on"], self.reg)
        self.assertNotEqual(getattr(commands.parse("Forget about lunch today."), "kind", None), "routine_forget")
        self.assertEqual(commands.parse("Forget lunch."), commands.Command("routine_forget", label="lunch"))

    def test_steps_whose_words_run_on_and_steps_said_without_a_comma(self):
        cmd = commands.parse("When I say wash, set a 20 minute timer for the wash and stain.")
        self.assertEqual(cmd.text.split("\n"), ["set a 20 minute timer for the wash and stain"])
        cmd = commands.parse("When I say wash set a 5 minute timer note that the wash started")
        self.assertEqual(cmd.text.split("\n"), ["set a 5 minute timer", "note that the wash started"])

    def test_talk_and_questions_after_when_i_say_are_left_to_the_model(self):
        for said in ("When I say stop you never stop.", "If I say stop, does the timer stop",
                     "Forget what I said about my birthday wish."):
            self.assertNotIn(getattr(commands.parse(said), "kind", ""), ("routine_teach", "wish_forget"), said)


class InTheConversation(unittest.IsolatedAsyncioTestCase):
    """Taught by voice, then run by voice, down the real reply path."""

    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0
        self.addCleanup(setattr, session_mod, "TAIL_MARGIN_S", self._tail)
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-routines-")
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.reg = Registry(yours=None, routines=True)
        patch = mock.patch.object(skills, "_registry", self.reg)
        patch.start()
        self.addCleanup(patch.stop)

    async def turn(self, s, text: str) -> list[str]:
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent[before:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    def session(self) -> Session:
        s = Session(FakeWS(), FakeCtx(), "test")
        s.timers_running = types.MethodType(lambda self: asyncio.sleep(0, False), s)
        self.done = []

        async def device_tool(name, arguments, wait_s=None):
            self.done.append((name, arguments))
            return "ok", {}
        s.device_tool = device_tool
        return s

    async def test_taught_by_voice_then_run_by_voice(self):
        s = self.session()
        out = " ".join(await self.turn(s, TAUGHT))
        self.assertIn("When you say gel time, I'll set a timer for 45 minutes called gel, then note down: The gel "
                      "started.", out)
        self.assertEqual(self.done, [])
        out = await self.turn(s, "Gel time.")
        timers = [args for name, args in self.done if name.startswith("self.timer")]
        self.assertTrue(timers, self.done)
        self.assertIn("Noted.", out)
        days = list(Path(self.tmp.name).rglob("2*.md"))
        self.assertTrue(any("The gel started" in p.read_text() for p in days), days)
        asked = [m for m in s.conversation.messages if m.get("role") == "user"]
        self.assertTrue(asked[-1].get("dictated"), "a note a routine wrote words a web search")

    async def test_listed_and_forgotten_by_voice(self):
        s = self.session()
        await self.turn(s, TAUGHT)
        out = await self.turn(s, "What routines do you know?")
        self.assertEqual(out[0], "You've taught me 1 routine.")
        out = " ".join(await self.turn(s, "Forget the gel time routine."))
        self.assertIn("Forgotten.", out)
        self.assertNotEqual(getattr(s.command_for("Gel time."), "kind", None), "skill")

    async def test_through_a_shortcut_a_timer_step_says_it_needs_a_body_and_the_rest_is_done(self):
        from puck_server import ask as ask_mod
        s = self.session()
        await self.turn(s, TAUGHT)
        s.body = bodies.Body(kind="phone")
        out = " ".join(await self.turn(s, "Gel time."))
        self.assertIn(ask_mod.NEEDS_A_BODY_SAID.split(".")[0], out)
        self.assertEqual([name for name, _ in self.done if name.startswith("self.timer")], [])
        self.assertTrue(any("The gel started" in p.read_text() for p in Path(self.tmp.name).rglob("2*.md")))

    async def test_answering_puck_s_question_never_runs_a_routine(self):
        s = self.session()
        await self.turn(s, "When I say plates, set a 10 minute timer for the plates.")
        self.assertEqual(s.command_for("Plates.").kind, "skill")
        s.conversation.spoke_at, s.conversation.last_said = time.monotonic(), "Which one first, the gel or the plates?"
        self.assertIsNone(s.command_for("Plates."))
        self.assertIsNone(s.command_for("The plates."))

    async def test_nor_when_an_answer_was_prepared_while_they_paused(self):
        """The answer made ready during the pause stood in the conversation by the time the turn was taken, so Puck's
        own question was forgotten and "The plates." ran the routine (2026-12-22)."""
        s = self.session()
        await self.turn(s, "When I say plates, set a 10 minute timer for the plates.")
        s.conversation.spoke_at, s.conversation.last_said = time.monotonic(), "Which one first, the gel or the plates?"
        self.assertIsNone(s.command_for("The plates."))
        s.conversation.messages += [{"role": "user", "content": "The plates."}, {"role": "assistant", "content": "Plates first, then."}]
        self.assertIsNone(s.command_for("The plates."), "the answer in the making isn't what Puck last said")
        s.conversation.last_said = "Plates first, then."
        self.assertEqual(s.command_for("Plates.").kind, "skill")

    async def test_forget_that_routine_is_the_one_just_taught_or_puck_asks(self):
        s = self.session()
        await self.turn(s, "When I say gel time, set a 45 minute gel timer.")
        await self.turn(s, "When I say yes please, turn off the flashlight.")   # (refused)
        out = " ".join(await self.turn(s, "Forget that routine."))
        self.assertIn("Which routine?", out)
        self.assertEqual([r.trigger for r in routines.read()], ["gel time"])
        await self.turn(s, "When I say lights out, turn off the flashlight.")
        out = " ".join(await self.turn(s, "Forget that routine."))
        self.assertIn("Forgotten. Lights out", out)
        self.assertEqual([r.trigger for r in routines.read()], ["gel time"])

    async def test_a_wish_by_voice(self):
        s = self.session()
        out = " ".join(await self.turn(s, "I wish you could read the plate reader."))
        self.assertIn("On your wish list: read the plate reader.", out)
        out = " ".join(await self.turn(s, "What's on my wish list?"))
        self.assertIn("read the plate reader", out)


if __name__ == "__main__":
    unittest.main()
