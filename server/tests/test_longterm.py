"""What Puck remembers for good (memory.py) and the record it learns from (record.py)."""

import json
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from puck_server import bigread, commands, meaning, meant, memory, notebook, record, review
from puck_server.commands import Command, parse
from puck_server.brain import Conversation

import test_lookup
from test_session import FakeCtx, FakeWS
from puck_server.session import Session

DAY = date(2026, 12, 16)
SETTINGS = types.SimpleNamespace(tiiny_url="http://127.0.0.1:0", tiiny_model="test")


def exchange(heard, at="04:00", did="model", **more):
    return {"at": f"2026-12-16T{at}:00", "heard": heard, "did": did, **more}


class Scratch:
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        memory._talk_of.cache_clear()
        self.addCleanup(memory._talk_of.cache_clear)
        for where, name, path in ((notebook, "NOTEBOOK_DIR", "notebook"), (memory, "STATE_DIR", "state"), (record, "RECORD_DIR", "record")):
            patcher = mock.patch.object(where, name, self.dir / path)
            patcher.start()
            self.addCleanup(patcher.stop)


class TheFile(Scratch, unittest.TestCase):
    def test_kept_once_with_its_day_and_where_it_is_from(self):
        self.assertTrue(memory.add("grows lettuce in tray four", DAY, ["My lettuce is in tray four."]))
        self.assertFalse(memory.add("Grows lettuce in tray four.", DAY))
        self.assertEqual(memory.read(), [memory.Fact("Grows lettuce in tray four", "2026-12-16")])
        self.assertIn("My lettuce is in tray four.", (self.dir / "state/log.jsonl").read_text())
        self.assertEqual(memory.file().stat().st_mode & 0o777, 0o600)

    def test_what_they_write_in_it_themselves_counts_and_stays(self):
        memory.add("Grows lettuce in trays.", DAY)
        text = memory.file().read_text().replace("# What Puck remembers", "# Mine\nA remark.") + "- Prefers microliters\n"
        memory.file().write_text(text)
        memory.add("Uses spin columns for the plasmid preps.", DAY)
        self.assertEqual([f.text for f in memory.read()], ["Grows lettuce in trays.", "Prefers microliters", "Uses spin columns for the plasmid preps."])
        self.assertIn("# Mine\nA remark.", memory.file().read_text())
        self.assertIn("\n- Prefers microliters\n", memory.file().read_text(), "no date was put on their own line")

    def test_forgetting_one(self):
        for f in ("Grows lettuce in tray four.", "Prefers Phusion polymerase over Taq.", "Plasmid pCAMBIA1301 carries kanamycin resistance."):
            memory.add(f, DAY)
        self.assertIsNone(memory.forget("the weather in Boston"))
        self.assertEqual(memory.forget("Phusion polymerase").text, "Prefers Phusion polymerase over Taq.")
        self.assertEqual(len(memory.read()), 2)

    def test_only_what_bears_on_the_question(self):
        for f in ("Grows lettuce in tray four.", "Prefers Phusion polymerase over Taq.", "Was looking into tomato regeneration."):
            memory.add(f, DAY)
        self.assertEqual([f.text for f in memory.relevant("Is regenerating callus green?")], ["Was looking into tomato regeneration."])
        self.assertEqual(memory.relevant("Why is the sky blue?"), [])
        self.assertEqual(len(memory.relevant("What am I working on?")), 3)

    def test_it_does_not_grow_for_ever(self):
        with mock.patch.object(memory, "MAX_FACTS", 2):
            for f in ("Grows lettuce.", "Prefers Phusion polymerase.", "Uses spin columns."):
                memory.add(f, DAY)
        self.assertEqual([f.text for f in memory.read()], ["Prefers Phusion polymerase.", "Uses spin columns."])
        self.assertIn("dropped", (self.dir / "state/log.jsonl").read_text())


class ByVoice(Scratch, unittest.IsolatedAsyncioTestCase):
    def test_the_words(self):
        for text, want in {
            "Remember that my lettuce is in tray 4.": Command("remember", text="My lettuce is in tray 4"),
            "Hey Puck, can you remember that I prefer microliters?": Command("remember", text="I prefer microliters"),
            "Remember, my plasmid is pCAMBIA1301": Command("remember", text="My plasmid is pCAMBIA1301"),
            "Forget that I prefer microliters.": Command("unremember", text="I prefer microliters"),
            "Forget what you know about the spin columns": Command("unremember", text="the spin columns"),
            "What do you remember about me?": Command("remembered"), "What do you know about my work?": Command("remembered"),
        }.items():
            self.assertEqual(parse(commands.strip_wake(text)), want, text)
        for text in ("Remember to order tips", "Do you remember my plasmid?", "Remember that paper?", "Remember that time we broke the centrifuge",
                     "Remember that.", "Forget that.", "Forget about it", "Forget it", "Forget that, what time is it?", "What do you know about lettuce?",
                     "Forget this conversation", "Clear your memory", "Note that the gel ran"):
            self.assertNotIn(getattr(parse(text), "kind", None), ("remember", "unremember", "remembered"), text)

    async def say(self, text):
        s = Session(FakeWS(), FakeCtx(), "test")
        return " ".join([line async for line in s.run_command(parse(text))])

    async def test_and_what_it_says(self):
        self.assertIn("Nothing yet", await self.say("What do you remember about me?"))
        self.assertEqual(await self.say("Fresh start"), "Okay, fresh start.")
        self.assertEqual(await self.say("Remember that my lettuce is in tray 4."), "I'll remember that.")
        self.assertEqual(await self.say("Remember that my lettuce is in tray 4."), "I know that already.")
        self.assertEqual(await self.say("What do you remember about me?"), "My lettuce is in tray 4.")
        self.assertIn("stays", await self.say("Fresh start"))
        # One word of it is not enough to throw a fact away for good: it asks (the audit, 2026-12-19)...
        self.assertEqual(await self.say("Forget about the lettuce"), "Do you mean: My lettuce is in tray 4? Say yes, and I'll forget it.")
        self.assertEqual(await self.say("Forget that my lettuce is in tray 4"), "Forgotten: My lettuce is in tray 4")
        self.assertEqual(await self.say("Forget about the lettuce"), "I have nothing in my memory about the lettuce.")


class Record(Scratch, unittest.TestCase):
    def turns(self, n):
        return [review.Turn(datetime(2026, 12, 16, 4, i), f"Question {i}?", said=["Yes."], brain=True) for i in range(n)]

    def test_a_day_is_kept_and_never_replaced_by_less(self):
        path = record.write(DAY, self.turns(3))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(record.read(DAY)[0], {"at": "2026-12-16T04:00:00", "heard": "Question 0?", "did": "model", "said": ["Yes."]})
        self.assertIsNone(record.write(DAY, self.turns(1)), "the log was cleaned up since: the record stays")
        self.assertEqual(len(record.read(DAY)), 3)
        path.write_text(path.read_text() + "{half a li")
        self.assertEqual(len(record.read(DAY)), 3)


class Learning(Scratch, unittest.TestCase):
    TALK = [exchange("What do you know about Patunia callus induction?", said=["Try 5 micromolar picloram."]),
            exchange("What are the ranges of TDZ two four D and BAP for that?"),
            exchange("I have spin columns for the plasmid preps.")]

    def test_only_what_is_in_their_own_words(self):
        for fact, lines, kept in (
                ("Was looking into Petunia callus induction: TDZ, 2,4-D and BAP.", [1, 2], True),
                ("Has spin columns for the plasmid preps.", [3], True),
                ("Was looking into Petunia callus induction with Picloram.", [1, 2], False),   # Puck's word
                ("Was looking into callus induction at 5 micromolar.", [1, 2], False),          # Puck's number
                ("Was looking into Petunia callus induction.", [1], False),                    # one question
                ("Grows orchids under red light.", [3], False),
                ("Has spin columns for the plasmid preps.", [], False), ("Has spin columns for the plasmid preps.", [9], False)):
            self.assertEqual(not memory.why_not(fact, lines, self.TALK), kept, (fact, memory.why_not(fact, lines, self.TALK)))

    def test_what_is_read_at_all(self):
        day = [exchange("My secret plan is to grow orchids."), exchange("Clear your memory.", did="forget"), exchange("I grow lettuce in trays."),
               exchange("Fresh start.", did="forget"), exchange("Set a timer for 5 minutes", did="timer_set"), exchange("Hey bud."),
               exchange("Is it green or is it yellow?", at="09:00"), exchange("I use spin columns.", at="12:00")]
        talk = memory.worth_reading(day)
        self.assertEqual([e["heard"] for e in talk], ["I grow lettuce in trays.", "Is it green or is it yellow?", "I use spin columns."])
        self.assertEqual([[e["heard"] for e in c] for c in memory.conversations(talk)], [["I grow lettuce in trays."], ["I use spin columns."]])

    def learn(self, *proposals, talk=None):
        record.RECORD_DIR.mkdir(exist_ok=True)
        record.path(DAY).write_text("".join(json.dumps(e) + "\n" for e in talk or self.TALK))
        with mock.patch.object(memory, "_ask_the_box", return_value=[dict(zip(("fact", "lines", "updates"), p)) for p in proposals]):
            return memory.learn(DAY, types.SimpleNamespace())

    def test_a_night(self):
        self.assertEqual(self.learn(("Has spin columns for the plasmid preps.", [3], 0), ("Likes jazz.", [3], 0)), ["Has spin columns for the plasmid preps."])
        self.assertEqual(self.learn(("Has spin columns for the plasmid preps.", [3], 0)), [], "known already")
        self.learn(("Has new spin columns for the plasmid preps, in three sizes.", [1], 1),
                   talk=[exchange("I have new spin columns for the plasmid preps in three sizes.")])
        self.assertEqual([f.text for f in memory.read()], ["Has new spin columns for the plasmid preps, in three sizes."])
        self.assertIn("instead_of", (self.dir / "state/log.jsonl").read_text())

    def test_an_explanation_of_its_own_in_brackets_goes(self):
        self.assertEqual(self.learn(("Was looking into Petunia callus induction with TDZ (Murashige medium).", [1, 2], 0)),
                         ["Was looking into Petunia callus induction with TDZ."])

    def test_what_they_had_it_forget_does_not_come_back_that_night(self):
        memory.add("I have spin columns for the plasmid preps", DAY)
        with mock.patch.object(memory, "date", wraps=date) as d:
            d.today.return_value = DAY
            memory.forget("the spin columns")
        self.assertEqual(self.learn(("Has spin columns for the plasmid preps.", [3], 0)), [])
        self.assertEqual(memory.read(), [])


class InAnAnswer(Scratch, test_lookup.Lookups):
    for _name in [n for n in dir(test_lookup.Lookups) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def test_it_goes_along_where_it_helps_and_never_to_the_web(self):
        memory.add("Grows orchids in tissue culture, plasmid pCAMBIA1301.", DAY)
        await self.start(["SEARCH: orchid pCAMBIA1301 tissue culture light"], ["Dim light, says a paper. "])
        with self.assertLogs("puck_server.tiiny_brain", "INFO"):
            await self.ask("What light is best for tissue culture?")
        self.assertIn("pCAMBIA1301", self.prompt(message=-2, request=0))
        self.assertEqual(self.web.asked, ["tissue culture light"])

    async def test_and_not_where_it_does_not(self):
        memory.add("Grows orchids in tissue culture, plasmid pCAMBIA1301.", DAY)
        await self.start(["Rayleigh scattering. "])
        await self.ask("Why is the sky blue?")
        self.assertNotIn("pCAMBIA1301", json.dumps(self.bridge.requests))


if __name__ == "__main__":
    unittest.main()


class ByMeaning(Scratch, unittest.TestCase):
    """Finding a fact when the question shares no word with it (meaning.py). Without the model's files
    everything falls back to words, so these check both ways."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(meaning, "FILE", self.dir / "state" / "meaning.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(meaning._question.cache_clear)
        for text, kept in ((meaning, "_kept"), (meaning, "_model")):
            self.addCleanup(setattr, text, kept, getattr(text, kept))
        meaning._kept, meaning._model, meaning._broken = None, None, False
        for fact in ("Compares TDZ and BAP for shoot regeneration from tomato leaf explants.",
                     "Keeps the lettuce cultures in tray 4 of the growth chamber.",
                     "Runs gels at 120 volts in TAE, never in TBE."):
            memory.add(fact, DAY)

    def test_the_worker_behind_the_scenes_goes_on_after_a_failure(self):
        # A text it can't take in (a damaged row: numpy's ValueError; a full disk: OSError) ended its thread, and
        # nothing was taken in again until Puck restarted. It goes on, after a wait, and says so without the words.
        import queue
        import threading
        took, failures = [], []

        def learn(texts, wait_s=None):
            if not failures:
                failures.append(texts)
                raise ValueError("buffer size must be a multiple of element size")
            took.extend(texts)
        for name, value in (("_later", queue.SimpleQueue()), ("_worker", None), ("_closing", threading.Event()),
                            ("available", lambda: True), ("learn", learn), ("RETRY_S", (0.01,))):
            p = mock.patch.object(meaning, name, value, create=name == "RETRY_S")
            p.start()
            self.addCleanup(p.stop)
        with self.assertLogs("puck_server.meaning", "ERROR"):
            meaning.later(["the first text", "the second text"])
            for _ in range(200):
                if took:
                    break
                threading.Event().wait(0.01)
        self.assertEqual(took, ["the second text"])
        meaning._later.put(None)   # (and the thread ends)
        meaning._worker.join(5)
        self.assertFalse(meaning._worker.is_alive())
        with mock.patch.object(threading.Thread, "start") as started:   # (one that ended anyway: the next text starts one)
            meaning.later(["a third"])
        started.assert_called_once()

    @unittest.skipUnless(meaning.available(), "the embedding model isn't downloaded here")
    def test_other_words_for_the_same_thing(self):
        self.assertIn("TDZ", memory.relevant("Which hormones was I comparing?")[0].text)
        self.assertIn("TAE", memory.relevant("What buffer do I use for electrophoresis?")[0].text)
        self.assertEqual(memory.relevant("What's the capital of Mongolia?"), [])

    def test_a_question_that_shares_words_still_works_without_the_model(self):
        with mock.patch.object(meaning, "available", return_value=False):
            self.assertIn("lettuce", memory.relevant("Where is my lettuce?")[0].text)
            self.assertEqual(memory.relevant("Which hormones was I comparing?"), [])

    def test_what_is_kept_is_worked_out_once(self):
        if not meaning.available():
            self.skipTest("the embedding model isn't downloaded here")
        memory.take_in_all()
        self.assertTrue(memory.relevant("Which hormones was I comparing?"))
        with mock.patch.object(meaning, "_embed", side_effect=AssertionError("worked out again")) as never:
            self.assertTrue(memory.relevant("Which hormones was I comparing?"))   # the question is cached too
            never.assert_not_called()
        ways = meant._all_phrasings()   # (kept with them, or every restart works them out again)
        self.assertEqual(meaning.tidy_up([f.text for f in memory.read()] + ways), 0)
        memory.forget("TDZ and BAP")
        self.assertEqual(meaning.tidy_up([f.text for f in memory.read()] + ways), 1)


class WhatItIsAbout(Scratch, unittest.TestCase):
    """The things each fact is about, and what that brings along (memory.link)."""

    def link(self, answer):
        with mock.patch.object(memory, "box", return_value={"facts": answer}) as box:
            named = memory.link(SETTINGS)
        return named, box.call_args[0][2] if box.call_args else ""

    def test_named_linked_and_written_down(self):
        memory.add("Compares TDZ and BAP for shoot regeneration from tomato leaf explants.", DAY)
        memory.add("Two out of ten rooted tomato shoots survived the move to soil.", DAY)
        memory.add("Keeps the lettuce cultures in tray 4.", DAY)
        named, asked = self.link([{"number": 1, "things": ["TDZ", "BAP", "shoots", "cytokinin"], "kind": "tried"},
                                  {"number": 2, "things": ["shoot"], "kind": "result"},
                                  {"number": 3, "things": ["lettuce"], "kind": "has"}])
        self.assertIn("1. Compares TDZ", asked)
        # "cytokinin" is the model's own knowledge, not in the fact; "shoots" is the thing already named.
        self.assertEqual(named["Compares TDZ and BAP for shoot regeneration from tomato leaf explants."], ["TDZ", "BAP", "shoots"], "the name first given is the one used")
        self.assertEqual(memory.links()["Two out of ten rooted tomato shoots survived the move to soil."]["kind"], "result")
        linked = memory.linked([memory.read()[0]])
        self.assertEqual([f.text for f in linked], ["Two out of ten rooted tomato shoots survived the move to soil."])
        self.assertIn("## shoot", (self.dir / "notebook" / memory.MAP_NAME).read_text())

    def test_a_thing_most_of_them_are_about_links_nothing(self):
        for i in range(8):
            memory.add(f"Grows lettuce in tray {i}.", DAY)
        self.link([{"number": i, "things": ["lettuce"], "kind": "has"} for i in range(1, 9)])
        self.assertEqual(memory.linked(memory.read()[:1]), [])

    def test_the_map_and_the_links_follow_a_forgotten_fact(self):
        memory.add("Grows lettuce in tray 4.", DAY)
        self.link([{"number": 1, "things": ["lettuce"], "kind": "has"}])
        memory.forget("lettuce in tray 4")
        self.assertEqual(memory.links(), {})
        self.assertNotIn("lettuce", (self.dir / "notebook" / memory.MAP_NAME).read_text())

    def test_what_they_asked_for_is_marked_as_theirs(self):
        memory.add("Grows lettuce in tray 4.", DAY, words=["Remember that the lettuce lives in the fourth tray on the left."], told=True)
        self.assertTrue(memory.links()["Grows lettuce in tray 4."]["told"])
        self.assertIn("in the fourth tray on the left", memory.story("lettuce"))


class TheBigRead(Scratch, unittest.TestCase):
    """Weeks at once (bigread.py): only what shows across days, and nothing of theirs overwritten."""

    def setUp(self):
        super().setUp()
        (self.dir / "notebook" / "2026").mkdir(parents=True)
        self.days = {
            "2026-12-10": ["I'm putting the tomato explants on TDZ today.", "How much TDZ for tomato shoot regeneration?"],
            "2026-12-12": ["The TDZ plates are all callus, no shoots.", "Should I switch to BAP for the tomatoes?"],
            "2026-12-14": ["Putting the tomato explants on BAP now.", "What does BAP do to tomato explants?"],
        }
        for day, heard in self.days.items():
            record.path(date.fromisoformat(day)).parent.mkdir(parents=True, exist_ok=True)
            record.path(date.fromisoformat(day)).write_text("".join(
                json.dumps({"at": f"{day}T10:0{i}:00", "heard": h, "did": "model", "said": ["Okay."]}) + "\n" for i, h in enumerate(heard)))

    def read(self, *facts, day=DAY):
        with mock.patch.object(memory, "box", return_value={"facts": list(facts)}) as box:
            return bigread.read(SETTINGS, day), (box.call_args[0][2] if box.call_args else "")

    def test_everything_at_once_in_the_order_it_was_said(self):
        (self.dir / "notebook" / "2026" / "2026-12-13.md").write_text("# Monday\n\nPlates moved to the 24 degree shelf.")
        _, asked = self.read()
        self.assertLess(asked.index("putting the tomato explants on TDZ"), asked.index("Putting the tomato explants on BAP"))
        self.assertIn("NOTE: Plates moved to the 24 degree shelf.", asked)
        self.assertIn("2026-12-12", asked)

    def test_what_shows_across_days_is_kept(self):
        new, _ = self.read({"fact": "Moved the tomatoes from TDZ to BAP after TDZ gave only callus.", "lines": [1, 3, 5], "replaces": []})
        self.assertEqual(new, ["Moved the tomatoes from TDZ to BAP after TDZ gave only callus."])
        self.assertEqual(memory.read()[-1].on, "2026-12-15", "dated the day it read, not today")

    def test_one_day_alone_is_not_a_pattern(self):
        new, _ = self.read({"fact": "Puts tomato explants on TDZ.", "lines": [1], "replaces": []})
        self.assertEqual(new, [])

    def test_a_fact_is_replaced_only_by_one_with_newer_words_behind_it(self):
        memory.add("Puts tomato explants on TDZ.", date(2026, 12, 11))
        new, _ = self.read({"fact": "Puts tomato explants on BAP.", "lines": [5], "replaces": [1]})
        self.assertEqual([f.text for f in memory.read()], ["Puts tomato explants on BAP."])
        self.assertIn("instead_of", (self.dir / "state" / "log.jsonl").read_text())
        memory.add("Orders primers on Mondays.", date(2026, 12, 11))
        # ...and never one from before what it says it replaces
        new, _ = self.read({"fact": "Orders primers on Fridays.", "lines": [1], "replaces": [2]}, day=date(2026, 12, 10))
        self.assertEqual(new, [])

    def test_what_they_said_to_remember_is_never_replaced(self):
        memory.add("Puts tomato explants on TDZ.", DAY, words=["Remember that I put tomato explants on TDZ."], told=True)
        new, _ = self.read({"fact": "Puts tomato explants on BAP.", "lines": [1, 5], "replaces": [1]})
        self.assertEqual(new, [])
        self.assertEqual(len(memory.read()), 1)

    def test_and_neither_is_a_line_they_wrote_themselves(self):
        memory.file().parent.mkdir(parents=True, exist_ok=True)
        memory.file().write_text("# Mine\n\n- Puts tomato explants on TDZ\n")
        new, _ = self.read({"fact": "Puts tomato explants on BAP.", "lines": [1, 5], "replaces": [1]})
        self.assertEqual(new, [])

    def test_names_that_are_not_theirs_are_not_kept(self):
        new, _ = self.read({"fact": "Moved the tomatoes onto zeatin.", "lines": [1, 3], "replaces": []})
        self.assertEqual(new, [])

    def test_nothing_at_all_on_one_day_is_not_read(self):
        for path in record.RECORD_DIR.glob("*.jsonl"):
            path.unlink()
        with mock.patch.object(memory, "box", side_effect=AssertionError("asked the box anyway")):
            self.assertEqual(bigread.read(SETTINGS, DAY), [])
class PuttingPuckRight(unittest.TestCase):
    """The scientist correcting an answer is the one thing from a day that must not be lost: it will come
    back wrong tomorrow unless it is written down (2026-12-17)."""

    def test_a_correction_is_recognised(self):
        for said in ("No, I said tomato, not garlic.",
                     "That's wrong, kanamycin is 25 milligrams per litre.",
                     "Actually it is 0.818 grams per millilitre.",
                     "You got that wrong.",
                     "I meant the second one.",
                     "No. The plasmid is pCAMBIA1301.",
                     "Not Taq, it's Phusion."):
            with self.subTest(said):
                self.assertTrue(memory.putting_right(said))

    def test_agreeing_is_not_correcting(self):
        """"No worries" is not "no, you're wrong": a false one teaches a fact nobody stated."""
        for said in ("No worries, thanks.", "No problem.", "No thanks, that's all.", "No idea.",
                     "Nope", "Yes, that's right.", "What rifampicin concentration for Agrobacterium?",
                     "Actually, can you set a timer for ten minutes?"):
            with self.subTest(said):
                self.assertFalse(memory.putting_right(said))

    def test_a_question_asked_again_is_not_a_fact(self):
        """ "No, how loud is my voice?" went into the memory file the minute it was said, as "Put Puck right:
        No, how loud is my voice?" (2026-12-18). A no in front of a question states nothing to remember."""
        for said in ("No, how loud is my voice?", "No, what time is it in Paris?", "Nope, can you hear me?",
                     "No. Is it 50 or 25?", "No, where did I put the Phusion?"):
            with self.subTest(said):
                self.assertFalse(memory.putting_right(said))
        for said in ("No, how loud it is doesn't matter, it's the gain.", "No, what I said was tomato.",
                     "No, I said tomato, didn't I?", "No, why would it be 25? It's 50.", "No, it is 50, isn't it?"):
            with self.subTest(said):
                self.assertTrue(memory.putting_right(said))

    def test_the_box_is_told_which_line_corrected_it(self):
        """The mark is what makes the nightly run keep a correction that came up only once."""
        talk = [{"at": "2026-12-17T10:00:00", "heard": "What rifampicin for Agrobacterium?", "said": ["500 micrograms per millilitre."]},
                {"at": "2026-12-17T10:01:00", "heard": "No, rifampicin is 50 micrograms per millilitre.", "said": ["Noted."]}]
        asked = {}

        def fake_box(settings, system, user, schema, **kw):
            asked["system"], asked["user"] = system, user
            return {"subjects": [], "facts": []}

        with mock.patch.object(memory, "box", fake_box):
            memory._ask_the_box(mock.Mock(), talk, [])
        self.assertIn("1. THEY: What rifampicin", asked["user"])
        self.assertIn("2. THEY (PUTTING PUCK RIGHT): No, rifampicin", asked["user"])
        self.assertIn("PUTTING PUCK RIGHT", asked["system"], "the prompt has to say what the mark means")



class KeptTheSameMinute(unittest.TestCase):
    """A correction becomes a fact at once. Tonight is too late: at 10:05 they said the polymerase is
    Phusion, and at 10:30 Puck said Taq again, because nothing learns until the nightly run."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        patch.start(); self.addCleanup(patch.stop)
        # (its state too. This patched a name the module doesn't have, behind an `if hasattr`, so it never
        # ran, and every run of the tests wrote "Put Puck right: No, I said we use Phusion, not Taq." into
        # the real data/memory/log.jsonl: 39 of its 40 lines on 2026-12-19)
        state = mock.patch.object(memory, "STATE_DIR", Path(self.tmp.name) / "state")
        state.start(); self.addCleanup(state.stop)

    def _session(self):
        s = Session.__new__(Session)
        s.conversation = Conversation()
        return s

    def test_their_correction_is_a_fact_before_the_next_question(self):
        s = self._session()
        s.conversation.messages.append({"role": "assistant", "content": "The polymerase is Taq."})
        s._keep_a_correction("No, I said we use Phusion, not Taq.")
        kept = [f.text for f in memory.read()]
        self.assertTrue(any("Phusion" in f for f in kept), kept)
        self.assertTrue(any(f.startswith(memory.PUT_RIGHT) for f in kept),
                        "it has to say where it came from, so they can take it out")

    def test_an_ordinary_question_is_not_kept(self):
        s = self._session()
        s._keep_a_correction("What rifampicin concentration should I use for Agrobacterium?")
        self.assertEqual([f.text for f in memory.read()], [])

    def test_agreeing_is_not_kept(self):
        s = self._session()
        s._keep_a_correction("No worries, thanks for that.")
        self.assertEqual([f.text for f in memory.read()], [])

    def test_too_short_to_be_a_fact_is_not_kept(self):
        """"No, wrong" corrects nothing on its own: there is no fact in it to keep."""
        s = self._session()
        s._keep_a_correction("No, wrong.")
        self.assertEqual([f.text for f in memory.read()], [])
