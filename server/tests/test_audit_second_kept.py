"""What a second review found on 2026-12-22 in what Puck keeps and what it deletes, in the changes of that day: each
fault's test failed on the code it was found in; the ones named "but not..." hold the fixes back."""

import json
import resource
import shutil
import time
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from puck_server import (bigread, commands, dictation, forget, memory, notebook, own, privlog, review, session, todo,
                         trace, usual)
from puck_server.fixes import _night
from puck_server.text import speakable
import quick
from test_audit_blind_records import Talked
from test_commands import PuckWS
from test_forget import log_line
from test_session import FakeCtx


class Heard(Talked):
    """test_audit_blind_records' world, with a session that answers. What it says goes into the logs as well, as it is
    said (units in words), and into the conversation."""
    ASK = "Forget what I just said."
    NONE = "nothing of it is left"

    def setUp(self):
        super().setUp()
        self.session = session.Session(PuckWS(), FakeCtx(), "dev-a")
        self.session.ws.session = self.session   # (a watch that answers when it is asked for a timer)

    def answered(self, asked: str, answer: str, ago_s: float = 40) -> str:
        """A question the model answered: its exchange, in every log and in the conversation."""
        at = datetime.now() - timedelta(seconds=ago_s)
        self.session.conversation.messages += [
            {"role": "user", "content": asked, "at": at.timestamp() + 2},
            {"role": "assistant", "content": answer, "at": at.timestamp() + 2}]
        return self.say(at, asked, said=speakable(answer))

    def asks(self, words: str) -> list[str]:
        async def turn():
            me = trace.begin("dev-a", "s1")
            me.add("heard", text=words)
            self.session._utterance = words
            cmd = self.session.command_for(words)
            self.assertIsNotNone(cmd, words)
            me.add("understood", asked=words, command=session._fields(cmd), route="command")
            lines = [str(line) async for line in self.session.run_command(cmd)]
            for line in lines:
                me.add("say", text=speakable(line))
            self.session.remember_command(cmd, words, lines)
            me.finish()
            return lines
        return quick.run(turn())

    def forgotten(self) -> str:
        """What Puck says once what was said last has been deleted."""
        return self.asks(self.ASK)[-1]

    def told(self, words: str, ago_s: float) -> str:
        """What they had it remember so many seconds ago: in the memory as the session puts it there, and logged."""
        at = datetime.now() - timedelta(seconds=ago_s)

        class Then(date):
            @classmethod
            def today(cls):
                return at.date()
        with mock.patch.object(memory, "now", lambda: f"{at + timedelta(seconds=1):%Y-%m-%dT%H:%M:%S}"), \
                mock.patch.object(memory, "date", Then):
            said = self.session._long_term(commands.parse(words))
        return self.say(at, words, said=said)

    def facts(self) -> list[str]:
        return [f.text for f in memory.read()]

    def nothing_known(self) -> None:
        """A memory as on the first day, for the next case."""
        shutil.rmtree(memory.STATE_DIR, ignore_errors=True)
        for name in (memory.FILE_NAME, memory.MAP_NAME):
            (self.notes / name).unlink(missing_ok=True)


class WhatItWroteDownIsNamed(Heard):
    """"Forget what I just said." has to say what stays in the notebook. It went by the first thing the logs say was
    asked for, and by the words that were heard: of "Make a note of that", and of the second thing said in one breath,
    it said "nothing of it is left"."""
    NOTE, TODO = "still in your notebook, as the note you made", "still on your to-do list"
    LONG = ("The begonia explants need five micromolar TDZ for two weeks, then a week without any hormone. After that "
            "they go on half strength medium with a little IBA until the roots are two centimeters long. Keep the "
            "plates in the dark for the first seven days.")

    def check(self, words: str, *stays: str) -> None:
        with self.subTest(words):
            self.asks(words)
            said = self.forgotten()
            for what in (self.NOTE, self.TODO):
                (self.assertIn if what in stays else self.assertNotIn)(what, said)
            self.assertNotIn(self.NONE, said)
            for p in self.notes.rglob("*.md"):
                p.unlink()

    def test_a_note_made_of_an_answer(self):
        for answer in (self.LONG, "They need 5 µM TDZ and 22 °C for two weeks.", "Two weeks."):
            for words in ("Make a note of that.", "Note that down and set a timer for five minutes."):
                self.answered("How long do the begonia explants stay on TDZ?", answer)
                self.check(words, self.NOTE)
        self.check("What time is it? Make a note of that.", self.NOTE)

    def test_everything_asked_for_in_one_breath(self):
        self.check("Set a timer for five minutes and note that the gel is running at ninety volts.", self.NOTE)
        self.check("Set a timer for five minutes and add filter tips to my to-do list.", self.TODO)
        self.check("Add agarose to my to-do list and note that the freezer is full.", self.TODO, self.NOTE)
        self.check("Remember that the spare rotor is in cabinet nine and note that Kim has the only key.", self.NOTE)

    def test_what_was_written_as_the_connection_went(self):
        for words, stays in (("Note that the gel box leaks.", self.NOTE),
                             ("Add filter tips to my to-do list.", self.TODO)):
            with self.subTest(words):
                at = datetime.now()
                turn = f"{at:%Y%m%d-%H%M%S}-{len(self.rich_ids()):06x}"
                self.write(at, turn, [], [{"t": 1.0, "kind": "heard", "text": words}], "dev-a")   # (all there is)
                if stays == self.NOTE:
                    notebook.add_entry(f"The gel box leaks{session.MAYBE_CUT}", at)
                else:
                    todo.add(f"filter tips{session.MAYBE_CUT}")
                said = self.forgotten()
                self.assertIn(stays, said)
                self.assertNotIn(self.NONE, said)

    def test_a_lab_entry_begun_with_its_first_words_and_dictated_in_several_goes(self):
        goes = ("We moved the explants to fresh plates today.", "Forty of them are in the north room, under the lamp.",
                "The shaker is in the other corner now, and it is quiet.")
        turns = [self.say(self.after(0), f"Start a lab entry. {goes[0]}", said="Go ahead, I'm writing.")]
        turns += [self.dictate(self.after(20), goes[1]), self.dictate(self.after(40), goes[2], "End entry.")]
        notebook.add_entry(" ".join(goes), self.after(0))
        for turn in turns:
            self.assertEqual([x["as"] for x in self.deleted(turn)["still_yours"]], ["lab entry"], turn)

    def test_with_puck_s_lines_on_top_and_what_it_learned_from_it(self):
        """(entries.py: a short version above their words, and usual.md)"""
        said = "I used MS salts at 4.26 grams per liter in one liter and weighed 4.26 grams of them."
        turn = self.dictate(self.after(0), said, "End entry.")
        page = notebook.add_entry(said, self.after(0))
        (e,) = notebook.read_day(page)[1]
        notebook.put_on_top(page, 0, e.sha, f"> {notebook.IN_SHORT} Medium\n> - Something else altogether, in other words than theirs")
        usual.learn("MS salts", "4.26 grams per liter", self.after(0).date())
        usual.learn("agarose", "1 percent", self.after(0).date())
        r = self.deleted(turn)
        self.assertEqual([x["as"] for x in r["still_yours"]], ["usual amount", "lab entry"])
        self.assertIn('say "forget what you learned about", and what it is.', forget._STAYS["usual amount"])

    def test_but_not_what_else_was_noted_in_that_minute(self):
        self.asks("Note that the shaker is broken again.")
        self.asks("Add milk to my to-do list.")
        self.answered("How many volts for a one percent gel?", "Ninety volts for forty minutes.", ago_s=0)
        self.assertTrue(self.forgotten().endswith(f"{self.NONE}."))

    def test_it_is_looked_for_as_puck_reads_it_back(self):
        for that in (("", "Lane 3 is empty"), ("Which lane?", self.LONG)):
            said = session._kept_as("Noted", *that)
            read_back = forget._READ_BACK.search(said)[1].split()[:forget.WINDOW]
            self.assertEqual(" ".join(read_back).rstrip("."), " ".join(that[1].split()[:forget.WINDOW]), said)
        self.assertEqual(forget._MAYBE_CUT, session.MAYBE_CUT.strip())
        self.assertEqual({c.kind for c in commands.taken_as("Make a note of that.")}, {"note_that"})


class AnEntryCutOffAfterItsFirstWords(Heard):
    """"Start a lab entry. We moved the explants today.", and the watch is out of reach: Puck went on offering to go on
    with it once it was deleted, and said that some of it was left."""
    FIRST = "We moved the explants to fresh plates today."

    def cut_off(self, text: str):
        left = self.data / "lab-entry.json"
        with mock.patch.object(dictation, "STATE_FILE", left):
            dictation.Left(text, self.after(5).timestamp(), "", f"{self.today:%H:%M}").keep()
        return left

    def test_what_is_kept_to_go_on_with_goes(self):
        for cut in ("", session.MAYBE_CUT):
            with self.subTest(cut):
                left = self.cut_off(f"{self.FIRST.rstrip('.')}{cut}")
                self.deleted(self.say(self.after(0), f"Start a lab entry. {self.FIRST}", said="Go ahead, I'm writing."))
                self.assertFalse(left.exists())
                self.today += timedelta(seconds=60)

    def test_and_the_page_may_be_yesterday_s(self):
        """Begun before midnight and gone on with after it: the words go into yesterday's page, and Puck said "nothing of
        it is left" while they sat there (the suite, run at one minute past midnight)."""
        then = "And then I poured plates three and four."
        last_night = datetime.combine(self.today.date() - timedelta(days=1), dtime(23, 58))
        page = notebook.add_entry(f"{self.FIRST}\n\n{then}", last_night)
        e = forget.Exchange(self.today.date(), datetime.combine(self.today.date(), dtime(0, 1)),
                            f"Yes, {then[0].lower()}{then[1:]}", did={"note_go_on"})
        self.assertEqual(forget._still_yours([e]), [{"as": "lab entry", "where": f"notebook/{page.parent.name}/{page.name}"}])

    def test_what_else_was_asked_for_with_the_yes_is_none_of_its_words(self):
        for said, first in (("Yes, and add gloves to my to-do list.", ""), ("Yes, and note that it leaks.", "It leaks"),
                            ("Yes, and then we moved them.", "And then we moved them.")):
            e = forget.Exchange(datetime.now().date(), datetime.now(), said, did={"note_go_on"})
            self.assertEqual(e.begun_with(), first, said)

    def test_so_do_the_first_words_said_with_the_yes_to_go_on_with_one(self):
        """"Shall we pick up where we left off?" "Yes, and then I poured plates three and four."""
        then = "And then I poured plates three and four at fifty degrees."
        at = datetime.now() - timedelta(minutes=2)
        with mock.patch.object(dictation, "STATE_FILE", self.data / "lab-entry.json"):
            page = notebook.add_entry(self.FIRST, at)
            dictation.Left(self.FIRST, at.timestamp(), str(page), f"{at:%H:%M}").keep()
            self.remember(at, f"{session.ENTRY_REMEMBERED} {self.FIRST}", "It's in your notebook.", dictated=True)
            self.session._go_on_offer = time.monotonic()
            self.asks(f"Yes, {then[0].lower()}{then[1:]}")
            self.assertEqual(self.session.save_dictation("the connection went", cut_off=True), "saved")
            self.remember(datetime.now(), f"{session.ENTRY_REMEMBERED} {then}", "It's in your notebook.", dictated=True)
            self.assertEqual(dictation.left_off().text, then)
            self.assertRegex(self.forgotten(), r"^Deleted from \d places, and I checked every file I keep\. It's still "
                                               r"in your notebook, as the lab entry you dictated\.")
            self.assertIsNone(dictation.left_off())
        entries = [m for m in self.messages() if m.startswith(session.ENTRY_REMEMBERED)]
        self.assertEqual(entries, [f"{session.ENTRY_REMEMBERED} {self.FIRST}"], "...and the one before stays")
        self.assertEqual([e.text for e in notebook.read_day(page)[1]], [f"{self.FIRST}\n\n{then}"])

    def test_but_not_an_entry_that_only_a_question_was_about(self):
        left = self.cut_off(self.FIRST)
        turn = self.say(self.after(30), "Did I write that we moved the explants to fresh plates?", said="You did.")
        forget.forget([self.exchange(turn)])
        self.assertTrue(left.exists())


class WhatTheyHadItRemember(Heard):
    """What they tell Puck to remember goes with the exchange they told it in, and with no other. The memory kept only
    the day of it, so on that day it couldn't be told from a copy of what is deleted; and of "Remember that." it kept a
    sentence that Puck hadn't always said."""
    BIKE, ITS_FACT = "Remember that my bike is at rack 12 near the door.", "My bike is at rack 12 near the door"

    def test_it_is_no_remainder_of_the_question_it_was_read_out_to(self):
        for before_s in (3600, 35):
            with self.subTest(before_s):
                self.told(self.BIKE, 600 + before_s)
                self.deleted(self.say(self.after(0), "Where's my bike?",
                                      said="You told me your bike is at rack 12 near the door."))
                self.assertEqual(self.facts(), [self.ITS_FACT])
                self.nothing_known()

    def test_that_goes_when_what_they_said_to_remember_it_is_deleted(self):
        for answer, words in ((WhatItWroteDownIsNamed.LONG + " And then nothing at all is left to do for them. " * 4,
                               "Remember that."),
                              ("They need 5 µM TDZ and 22 °C for two weeks.", "Remember that."),
                              ("They need 5 µM TDZ and 22 °C for two weeks.", "Remember that and flip a coin.")):
            with self.subTest(answer[:30], words=words):
                self.told(self.BIKE, 60)
                self.answered("How do the begonia explants root?", answer, ago_s=30)
                self.asks(words)
                self.assertEqual(len(self.facts()), 2)
                self.assertTrue(self.forgotten().endswith(f"{self.NONE}."))
                self.assertEqual(self.facts(), [self.ITS_FACT], "...and what they told it a minute before stays")
                self.nothing_known()

    def test_or_the_question_that_was(self):
        turn = self.answered("How do the begonia explants root?", "They need 5 µM TDZ for two weeks.")
        self.asks("Remember that.")
        self.assertEqual(len(self.facts()), 1)
        forget.forget([self.exchange(turn)])
        self.assertEqual(self.facts(), [])

    def test_a_fact_kept_by_their_yes_goes_with_the_yes(self):
        self.session._meant = (commands.parse(self.BIKE), time.monotonic(), "")
        self.assertEqual(self.asks("Yes."), [session.REMEMBERED])
        self.assertEqual(self.facts(), [self.ITS_FACT])
        self.forgotten()
        self.assertEqual(self.facts(), [])

    def test_nor_is_a_correction_of_that_day(self):
        self.answered("What do we select the begonias on?", "You select the begonias on kanamycin.", ago_s=1200)
        with mock.patch.object(memory, "now", lambda: f"{datetime.now() - timedelta(seconds=1180):%Y-%m-%dT%H:%M:%S}"):
            self.assertTrue(self.session._keep_a_correction("No, the begonias are on spectinomycin this year."))
        self.deleted(self.say(self.after(0), "What are they on?",
                              said="You told me: the begonias are on spectinomycin this year."))
        self.assertEqual(self.facts(), [f"{memory.PUT_RIGHT} No, the begonias are on spectinomycin this year."])


class ToldAgain(Heard):
    """"Remember that ..." of something Puck had been told on another day: "I know that already." Then deleted, "nothing
    of it is left", and Puck went on knowing it."""
    CODE, ITS_FACT = "Remember that my rack number of the primers is 4417.", "My rack number of the primers is 4417"

    def test_it_goes_with_the_last_time_as_well(self):
        for days in (0.01, 1, 3):
            with self.subTest(days):
                self.told(self.CODE, days * 86400)
                self.assertEqual(self.asks(self.CODE), ["I know that already."])
                self.assertTrue(self.forgotten().endswith(f"{self.NONE}."))
                self.assertEqual(self.facts(), [])

    def test_and_with_the_first(self):
        turn = self.told(self.CODE, 3 * 86400)
        self.asks(self.CODE)
        forget.forget([self.exchange(turn)])
        self.assertEqual(self.facts(), [])

    def test_but_not_with_a_question_about_it(self):
        self.told(self.CODE, 3 * 86400)
        self.told(self.CODE, 90)
        self.deleted(self.answered("What is my rack number?", "Your rack number of the primers is 4417."))
        self.assertEqual(self.facts(), [self.ITS_FACT])


class Reported(Heard):
    AGAROSE = "How much agarose goes in a one percent gel?"

    def setUp(self):
        super().setUp()
        self.today = datetime(2026, 12, 18, 10, 0)
        for name, folder in (("AUDIO_DIR", "audio"), ("FLAGS_DIR", "review-flags")):
            there = mock.patch.object(review, name, self.data / folder)
            there.start()
            self.addCleanup(there.stop)

    def report(self, day: date) -> Path:
        self.assertEqual(review.main(["--date", f"{day:%Y-%m-%d}", "--out", str(self.notes / review.FOLDER)]), 0)
        return self.notes / review.FOLDER / f"{day:%Y-%m-%d}.md"


class InTheNightlyReport(Reported):
    """Deleting a sentence takes what the nightly reports have of it, and of no other exchange. An entry with a day in
    front was nobody's, and whatever line went took all below it along."""
    HERE = "I can't check that from here."

    def test_a_flag_and_a_note_stay_when_the_same_is_said_days_later_and_deleted(self):
        flagged = self.say(self.after(0), self.AGAROSE, said="One gram in a hundred milliliters.")
        self.report(self.today.date())
        again = self.say(self.after(2 * 86400 + 400), self.AGAROSE, said="One gram in a hundred milliliters.")
        review.set_flag(self.today.date(), flagged, "ask which gel box first")   # (after its own day's report)
        report = self.report(date.today())
        self.assertIn("Ask which gel box first", before := report.read_text())
        self.deleted(again)
        self.assertEqual(report.read_text(), before)
        self.deleted(flagged)
        self.assertNotIn("agarose", report.read_text())
        self.assertNotIn("gel box", report.read_text())

    def test_nothing_of_the_exchanges_beside_it(self):
        words = ("Give me a battery check of the watch.", "Dim that screen of yours down a bit for me.",
                 "Make the display of the watch go dark for the night.")
        first, *_ = [self.say(self.after(600 * i), w, said=self.HERE) for i, w in enumerate(words)]
        report = self.report(self.today.date())
        self.assertEqual(report.read_text().count(self.HERE), 3)
        self.assertEqual(len(_night.cases(self.notes, date(2026, 12, 19))), 3)
        self.deleted(first)
        self.assertEqual(report.read_text().count(self.HERE), 2, "what the others were told")
        self.assertEqual([c.heard for c in _night.cases(self.notes, date(2026, 12, 19))], [*words[1:]])

    def test_a_slow_one_of_two_words_goes_by_its_time(self):
        turns = [self.say(self.after(600 * i), "Weigh this.", said="I have no scale.") for i in range(2)]
        log = privlog.path(self.today.date())
        log.write_text(log.read_text().replace("1 chunks", "1 chunks | you stopped talking -> first audio 9.90s"))
        report = self.report(self.today.date())
        self.assertEqual(report.read_text().count(': "Weigh this."'), 2)
        self.deleted(turns[1])
        self.assertIn("**10:00:01** 9.9 s", report.read_text())
        self.assertNotIn("**10:10:01**", report.read_text())


class ADaySavedByAnOldEditor(Heard):
    """Some editors on Windows still save in its old alphabet. A to-do list, a protocol or the bench file saved so was
    read as it was written; of a day of the notebook Puck read out "added 5 L of enzyme", as the model was given it."""
    WORDS = "Added 5 µL of enzyme to 45 µL of buffer at 37 °C."

    def saved(self, text: str) -> Path:
        page = notebook.day_file(datetime.now())
        page.parent.mkdir(exist_ok=True)
        page.write_bytes(text.replace("\n", "\r\n").encode("cp1252"))
        return page

    def test_its_amounts_are_read_with_their_units(self):
        for heading in ("", "## 00:02\n\n"):   # (without a heading: written by hand)
            with self.subTest(heading):
                page = self.saved(f"# Today\n\n{heading}{self.WORDS}\n")
                pages = own.Own(notebook_root=self.notes).notebook_pages
                for shown in (pages("enzyme buffer"), pages("", said="What did I do today?")):
                    self.assertIn(self.WORDS, " ".join(p.text for p in shown))
                self.assertIn(self.WORDS, [e["heard"] for e in bigread.everything(date.today())])
        self.assertEqual([e.text for e in notebook.read_day(page)[1]], [self.WORDS])
        self.assertIn(self.WORDS, self.asks("Read my last note.")[-1])

    def test_a_note_in_it_is_named_when_what_they_said_is_deleted(self):
        self.asks("Note that we added 5 µL of BsaI.")
        page = notebook.day_file(datetime.now())
        self.saved(page.read_text(encoding="utf-8"))
        self.assertIn(WhatItWroteDownIsNamed.NOTE, self.forgotten())

    def test_a_lab_entry_in_it_goes_on_in_the_same_entry(self):
        page = self.saved(f"# Today\n\n## 00:02\n\n{self.WORDS}\n")
        self.assertTrue(notebook.go_on(page, "00:02", "Then 5 µL more.", after="45 µL of buffer at 37 °C."))
        self.assertEqual([e.text for e in notebook.read_day(page)[1]], [f"{self.WORDS}\n\nThen 5 µL more."])


class ToldInWordsAndLearnedInFigures(Heard):
    """"Remember that I water the begonias every two days", and the night learned "Waters the begonias every 2 days" as well:
    the memory had it twice, and "forget that ..." took one of the two out."""
    SAME = (("I water the begonias every two days", "Waters the begonias every 2 days"),
            ("The tobacco SR1 calli grow on MS with five micromolar picloram",
             "Grows tobacco SR1 calli on MS with 5 µM picloram"))
    TWO = (("I water the begonias every two days", "Waters the begonias every 3 days"),
           ("The tobacco SR1 calli grow on MS with five micromolar picloram",
            "Grows tobacco SR1 calli on MS with 5 mM picloram"),
           ("The two spare rotors are in the red cabinet", "The 2 spare rotors are in the blue cabinet"))

    def test_it_is_known_whichever_came_first(self):
        for words, figures in self.SAME:
            for first, then in ((words, figures), (figures, words)):
                for told in (True, False):   # (the second time: said by them, or learned by a night)
                    with self.subTest(first, again=then, told=told):
                        self.assertTrue(memory.add(first, told=first is words))
                        self.assertFalse(memory.add(then, told=told))
                        self.assertEqual(self.facts(), [first])
                        self.nothing_known()

    def test_but_what_differs_is_not(self):
        for first, then in self.TWO:
            for told in (True, False):
                with self.subTest(first, then=then, told=told):
                    self.assertEqual([memory.add(first, told=True), memory.add(then, told=told)], [True, True])
                    self.nothing_known()


class APlainCorrection(Heard):
    """"No, the begonias get ten micromolar TDZ." was to be kept the minute it's said, not that night. Since only what says
    what is right counts as one, it wasn't any more without an "is" or a "use" in it: Puck went on with the wrong
    amount, and didn't say so."""
    TDZ = ("How much TDZ do the begonias get?", "The begonias get 5 micromolar TDZ for two weeks.")
    SPIN = ("How long do I spin it?", "Spin it for five minutes at full speed.")

    def kept(self, talk: tuple[str, str], *said: str) -> list[str]:
        out = []
        for words in said:
            self.answered(*talk, ago_s=5)
            if self.session._keep_a_correction(words):
                out.append(words)
        return out

    def test_an_amount_or_a_number_in_the_place_of_one_is_kept(self):
        for talk, *said in (
                (self.TDZ, "No, the begonias get ten micromolar TDZ.", "No, the begonias get 5 millimolar TDZ."),
                (self.SPIN, "No, we spin it for ten minutes."),
                (("What's the annealing temperature?", "68 degrees."), "No, we anneal those at 62 degrees."),
                (("How do I pour top agar?", "Cool it to 50 degrees and add 100 microliters of cells."),
                 "No, we add 300 microliters of cells."),
                (("Where's my bike?", "Your bike is at rack 12."), "No, I moved it to rack 14."),
                (("What beads do I use?", "You use agarose for the pull-down."), "I said we use sepharose.")):
            self.assertEqual(self.kept(talk, *said), said)

    def test_but_not_what_was_said_to_somebody_else(self):
        self.assertEqual(self.kept(self.TDZ, "No, I'll be back in five minutes.", "No, he stays for two weeks.",
                                   "No, Kim took two of the begonias home.", "No, I need 3 more of the begonias."), [])
        self.assertEqual(self.kept(self.SPIN, "No, I'll be there in ten minutes.", "No, it took me five minutes."), [])
        self.assertEqual(self.kept(("What speed do I use?", "You use 500 g for leaves."), "No, I'm good for now.",
                                   "No, you can use the centrifuge after me.", "No, I'll call you at 3."), [])


class TwoRequestsInARow(Heard):
    """In a conversation Puck listens again the moment it has answered. Of two to-dos in a row, the first one's "to my
    to-do list" was called left behind of the second: "I deleted it, but my check still found some of it"."""
    PAIRS = ((("Add filter tips to my to-do list.", "Added: Filter tips."),
              ("Add agarose to my to-do list.", "Added: Agarose. That's 2 things on your list.")),
             (("Remember that my bike is at rack 12.", "I'll remember that."),
              ("Remember that the tips are in drawer 2.", "I'll remember that.")))

    def next(self, words: str, said: str) -> str:
        """Its turn begins as the one before was answered; it takes three seconds to say."""
        at, heard = self.today, self.after(3)
        turn = f"{at:%Y%m%d-%H%M%S}-{len(self.rich_ids()):06x}"
        self.write(at, turn, [log_line(heard, f"heard 2.1s of speech at -16 dBFS: {words!r}", turn),
                              log_line(self.after(4), f"say: {said}", turn)],
                   [{"t": 3.0, "kind": "heard", "text": words}, {"t": 3.1, "kind": "understood", "asked": words},
                    {"t": 3.2, "kind": "audio", "file": self.recording(heard, words)},
                    {"t": 4.0, "kind": "say", "text": said}], "dev-a")
        self.today = self.after(5)
        self.remember(self.today, words, said)
        return turn

    def test_neither_is_called_left_behind_of_the_other(self):
        for pair in self.PAIRS:
            for which in (0, 1):
                with self.subTest(pair[which][0]):
                    self.today = self.after(60)
                    turns = [self.next(*said) for said in pair]
                    other = self.of(turns[1 - which])
                    receipt = Path(self.deleted(turns[which])["file"])
                    self.assertEqual(self.of(turns[1 - which]), other)
                    self.assertEqual(forget.verify(receipt, journal=False)["verdict"], "still gone")

    def test_a_copy_of_it_made_as_it_was_heard_still_is(self):
        turn = self.next("Add agarose to my to-do list.", "Added: Agarose.")
        self.remember(self.after(-2), "Add agarose to my to-do list.", "Added: Agarose.")
        with mock.patch.object(forget, "_from_conversations_file", return_value=0):
            r = forget.forget([self.exchange(turn)])
        self.assertEqual({x["where"] for x in r["left_behind"]}, {"data/conversations.json"})
        self.assertEqual(len(r["left_behind"]), 2)

    def test_a_receipt_from_before_is_checked_as_it_was(self):
        receipt = Path(self.deleted(self.next("Where did I leave the spare rotor keys?", "I don't know."))["file"])
        r = json.loads(receipt.read_text())
        self.assertIsNotNone(r["deleted"]["which"][0].pop("heard"))
        receipt.write_text(json.dumps(r))
        self.assertEqual(forget.verify(receipt, journal=False)["verdict"], "still gone")


class TwoRecordingsOfOneName(Reported):
    """A recording is named by the second of the day and its length: another day has one of the same name now and then.
    Of a whole day that was deleted, "my check still found some of it": the other days'. And another exchange's entry in
    a nightly report lost where its recording is."""
    NAME = "100001-001.5s.wav"

    def setUp(self):
        super().setUp()
        self.later = self.after(2 * 86400)
        self.turn = self.say(self.after(0), self.AGAROSE, said="One gram.")
        self.other = self.say(self.later, "Where did I leave the spare rotor keys?", said="I don't know.")

    def index(self, at: datetime) -> Path:
        return self.data / "audio" / f"{at:%Y-%m-%d}" / "index.tsv"

    def found_again(self, receipt: str) -> list[tuple[str, str]]:
        return [(x["where"], x["what"]) for x in forget.verify(Path(receipt), journal=False)["left_behind"]]

    def test_the_other_days_stays_and_is_not_called_left_behind(self):
        review.set_flag(self.later.date(), self.other, "")
        report = self.report(self.later.date())
        self.assertIn(f"{self.later:%Y-%m-%d}/{self.NAME}", report.read_text())
        prints = self.data / "voiceprint.json"
        prints.write_text(json.dumps({"from": [f"{d:%Y-%m-%d}/{self.NAME}" for d in (self.today, self.later)]}))
        theirs = [report, self.index(self.later), self.index(self.later).with_name(self.NAME),
                  *(self.data / name / f"{self.later:%Y-%m-%d}.jsonl" for name in ("rich", "log"))]
        before = [p.read_bytes() for p in theirs]
        receipt = self.deleted(self.turn)["file"]
        self.assertEqual([p.read_bytes() for p in theirs], before)
        self.assertEqual(json.loads(prints.read_text()), {"from": [f"{self.later:%Y-%m-%d}/{self.NAME}"]})
        self.assertEqual(self.found_again(receipt), [])

    def test_but_what_is_left_of_its_own_is(self):
        with mock.patch.object(forget, "_delete_recordings", return_value=set()):
            r = forget.forget([self.exchange(self.turn)])
        self.assertEqual([x["where"] for x in r["left_behind"]], [f"data/audio/{self.today:%Y-%m-%d}/index.tsv"])
        self.index(self.today).unlink()
        self.assertEqual(self.found_again(r["file"]), [])
        own, by_hand = f"{self.today:%Y-%m-%d}/{self.NAME}", self.data / "voices" / "others" / "not_them.txt"
        by_hand.parent.mkdir(parents=True)
        log = self.data / "log" / f"{self.later:%Y-%m-%d}.jsonl"
        for p, line in ((self.index(self.today), f"10:00:01\t{self.NAME}\t1.50\t-15.8\t0.307\t\twatch"),
                        (by_hand, self.NAME), (by_hand, own), (log, own)):
            with self.subTest(p.name, line=line):
                was = p.read_bytes() if p.exists() else b""
                p.write_bytes(was + line.encode() + b"\n")
                self.assertEqual(self.found_again(r["file"]), [(forget._shown(p), "id")])
                p.write_bytes(was)

    def test_nor_what_is_left_of_one_heard_past_midnight(self):
        begun = datetime.combine(self.later.date(), datetime.max.time()).replace(microsecond=0)
        turn = self.say(begun, "Is the incubator still at thirty seven?", said="It is.")
        rich = self.data / "rich" / f"{begun:%Y-%m-%d}.jsonl"
        next_day, line = self.index(self.after(3 * 86400)), json.loads(rich.read_text().splitlines()[-1])
        self.assertIn(name := "000000-001.5s.wav", next_day.read_text())
        receipt = self.deleted(turn)["file"]
        self.assertEqual(self.found_again(receipt), [])
        with open(next_day, "a") as f:
            f.write(f"00:00:00\t{name}\t1.50\t-15.8\t0.307\t\twatch\n")
        with open(rich, "a") as f:
            line |= {"id": "", "events": [e for e in line["events"] if e["kind"] == "audio"]}
            f.write(json.dumps(line) + "\n")
        # (in whatever order the files are walked: the two came back the other way round on GitHub, 2026-12-23)
        self.assertEqual(sorted(self.found_again(receipt)), sorted((forget._shown(p), "id") for p in (next_day, rich)))


class WhileSomethingElseIsAnswered(Heard):
    """Deleted on the dashboard or from a computer while Puck is in the middle of another answer: that answer's line in
    the rich log is written once it is over, and had the deleted words in it, as the model was shown them. Puck had
    just said that nothing of it was left."""
    SECRET, NEXT = "My landlord wants to cancel the lease of the whole house.", "How do I store competent cells?"

    def ask(self, meanwhile=lambda: None) -> None:
        """The next question, as the session and the brain write it down: what the model was shown, when it is done."""
        shown = [dict(m) for m in self.session.conversation.messages] + [{"role": "user", "content": self.NEXT}]
        me = trace.begin("dev-a", "s1")
        me.add("heard", text=self.NEXT)
        meanwhile()
        trace.add("model", messages=trace.messages(shown), output="At minus eighty.")
        trace.add("say", text="At minus eighty.")
        me.finish()

    def test_what_the_model_was_shown_for_it_is_not_written_down(self):
        turn = self.answered(self.SECRET, "That sounds annoying.")
        live = SimpleNamespace(_conversations={"puck": self.session.conversation})

        def delete():
            gone = [e for e in forget.exchanges(date.today()) if e.turn == turn]
            r = forget.forget(gone, journal=False, stripped=forget.strip_conversations(gone, live))
            self.assertEqual(r["verdict"], "gone")
        self.ask(delete)
        self.assertNotIn(b"landlord", self.everything())
        self.assertIn(b"competent cells", self.everything(), "its own words are kept")

    def test_but_an_answer_begun_later_is_kept_with_what_it_was_shown(self):
        self.answered("The spare rotor is in cabinet nine.", "All right.")
        forget.strip_conversations(forget.exchanges(date.today()), SimpleNamespace())
        self.answered("Kim has the only key to the cold room.", "Good to know.")
        self.ask()
        self.assertIn('"kind": "model"', (trace.RICH_DIR / f"{date.today()}.jsonl").read_text().splitlines()[-1])


class ANoteKeptForLaterOnAFullDisk(Heard):
    """The notebook can't be written, and the disk fills up in the middle of the note that is kept beside it until it
    can: "Added 1" of "Added 15 µL" went into the notebook once there was room again."""

    def test_it_is_kept_whole_or_not_at_all(self):
        at = datetime.now()
        note = "Added 15 µL of BsaI to the second tube."
        with mock.patch.object(session, "UNSAVED_NOTES", self.data / "unsaved-notes.md"):
            for written in ("Added 1", "Added 15 µ"):
                with self.subTest(written):
                    self.assertTrue(session.keep_note("Order more agarose.", at))
                    begun = f"\n## {at:%Y-%m-%d %H:%M}\n\n{written}".encode()
                    # (up to there, or up to the middle of the "µ")
                    room = session.UNSAVED_NOTES.stat().st_size + len(begun) - ("µ" in written)
                    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
                    resource.setrlimit(resource.RLIMIT_FSIZE, (room, hard))
                    try:
                        self.assertFalse(session.keep_note(note, at))
                    finally:
                        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
                    self.assertEqual(session.write_unsaved(), [])
                    entries = notebook.read_day(notebook.day_file(at))[1]
                    self.assertEqual([e.text for e in entries], ["Order more agarose."])
                    notebook.day_file(at).unlink()
