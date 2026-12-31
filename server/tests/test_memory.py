"""A conversation is remembered whole, from the first "Hey Puck" until it ends: what goes along with
every question, what comes back when it's needed, dictated entries, and server restarts."""

import json
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from puck_server import app as app_mod
from puck_server import brain, commands, dictation, handback
from puck_server.brain import Conversation, pop_speech_chunks

import quick
import test_lookup
from test_session import FakeCtx, FakeWS
from puck_server.session import Session

TEST_ONE = ("Test one is an Agrobacterium experiment on lettuce leaf disks using pCAMBIA1301, that's the plasmid, "
            "and acetosyringone in the cocultivation medium.")


def conversation(*exchanges, filler=0):
    c = Conversation()
    for q, a in (*exchanges, *((f"Chat number {i} about the weather?", f"Reply {i}.") for i in range(filler))):
        c.messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    return c


class Earlier(unittest.TestCase):
    def test_what_is_still_in_the_window_is_not_repeated(self):
        c = conversation((TEST_ONE, "Okay."))
        c.messages.append({"role": "user", "content": "What plasmid did I say?"})
        self.assertEqual(c.earlier("What plasmid did I say?"), "")
        self.assertIn("pCAMBIA1301", json.dumps(c.window()))

    def test_asking_about_the_conversation_brings_all_of_it(self):
        c = conversation((TEST_ONE, "Okay."), ("How are oxen perceived in plants?", "You likely mean auxins."), filler=20)
        for question in ("What was the first thing I said?", "Can you recap our conversation?", "What did I say about test one?",
                         "Remind me what plasmid that was", "Do you remember what we talked about?", "Summarize this chat."):
            with self.subTest(question):
                text = c.earlier(question)
                self.assertTrue(text.startswith(f"They said: {TEST_ONE}\nYou said: Okay.\nThey said: How are oxen"))
                self.assertIn("Chat number 10 ", text)

    def test_an_ordinary_question_brings_back_only_what_it_is_about(self):
        c = conversation((TEST_ONE, "Okay."), filler=30)
        self.assertIn("pCAMBIA1301", c.earlier("How much acetosyringone goes with pCAMBIA1301?"))
        self.assertLessEqual(c.earlier("How much acetosyringone goes with pCAMBIA1301?").count("They said"), 3)
        self.assertEqual(c.earlier("What does ligase do?"), "")

    def test_a_very_long_one_keeps_their_words_first(self):
        c = conversation(*((f"My fact {i} is {i * 7}.", "A long answer. " * 30) for i in range(100)))
        text = c.earlier("What did I say at the start?")
        self.assertLessEqual(len(text), brain._EARLIER_CHARS + 20)
        self.assertIn("My fact 0 is 0.", text)
        self.assertIn("My fact 90 is 630.", text)

    def test_only_the_last_exchanges_always_go_along(self):
        c = conversation(filler=40)
        self.assertEqual(len(c.window()), brain._MAX_HISTORY_MESSAGES)
        self.assertEqual(len(c.messages), 80, "but nothing is forgotten")

    def test_starting_over(self):
        for text in ("Forget everything.", "Forget this conversation", "Hey Puck, new conversation",
                     "Clear your memory", "Start a new conversation"):
            self.assertEqual(commands.parse(text), commands.Command("forget"), text)
        # "let's start over" is about the experiment, and wiping the conversation on it is unrecoverable
        for text in ("Forget it.", "Start over.", "Let's start over", "Start fresh", "I need to start over",
                     "Start over the gel?", "I forget the conversation we had"):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), "forget", text)


def said_at(c, hours_ago):
    """The conversation so far, as if said that long ago."""
    for m in c.messages:
        m.setdefault("at", time.time() - hours_ago * 3600)
    return c


class AllDay(unittest.TestCase):
    def ask(self, c, question):
        c.messages.append({"role": "user", "content": question})
        return c.earlier(question), c.window()

    def test_this_morning_does_not_go_along_with_everything(self):
        c = said_at(conversation((TEST_ONE, "Okay."), ("Is TDZ a cytokinin?", "Yes."), ("And BAP?", "Also."), ("Nice weather?", "Sunny.")), 5)
        earlier, window = self.ask(c, "What does ligase do?")
        self.assertEqual(window, [{"role": "user", "content": "What does ligase do?"}])
        self.assertEqual(earlier.count("They said"), 2, "only the last two, in case it follows on from them")
        self.assertRegex(earlier, r"^\((?:yesterday )?at \d+:\d\d\)\nThey said: And BAP\?")

    def test_within_a_quarter_of_an_hour_nothing_changes(self):
        c = said_at(conversation((TEST_ONE, "Okay.")), 0.2)
        earlier, window = self.ask(c, "How much acetosyringone?")
        self.assertEqual((earlier, len(window)), ("", 3))

    def test_this_morning_comes_back_when_asked_about(self):
        c = said_at(conversation(("What range of TDZ should I use?", "Try 1 to 3 milligrams per liter, as in coffee. " * 3)), 6)
        c = conversation_after(c, *((f"Chat {i} about the weather, at some length?", f"Reply {i}. " * 20) for i in range(60)))
        for question in ("What was that TDZ range again?", "What TDZ range did you give me this morning?"):
            earlier, _ = self.ask(c, question)
            self.assertIn("as in coffee. Try 1 to 3", earlier, "Puck's own words in full, not cut short")
            self.assertLessEqual(len(earlier), brain._EARLIER_CHARS)
            c.messages.pop()

    def test_a_day_later_it_is_gone(self):
        c = said_at(conversation((TEST_ONE, "Okay.")), 25)
        c.messages += said_at(conversation(("Is TDZ a cytokinin?", "Yes.")), 20).messages
        c.forget_old()
        self.assertEqual(len(c.messages), 4, "never while somebody may be talking")
        c._touched -= 1200
        c.forget_old()
        self.assertEqual([m["content"] for m in c.messages], ["Is TDZ a cytokinin?", "Yes."])


def conversation_after(c, *exchanges):
    c.messages += said_at(conversation(*exchanges), 1).messages
    return c


class SayThatAgain(quick.Case):
    def test_what_counts_as_asking(self):
        for text in ("Can you repeat that? I didn't hear you.", "Can you repeat that?", "Say that again.", "Repeat that, please.",
                     "What did you say?", "Sorry, what did you just say?", "I didn't catch that.", "Pardon?", "What was that?",
                     "Hey Puck, could you say that one more time?", "Sorry, I didn't hear that. Can you say it again?", "Come again?"):
            self.assertEqual(commands.parse(text), commands.Command("repeat"), text)
        for text in ("What did you say about TDZ?", "Repeat the PCR with more cycles", "Should I repeat that experiment?", "What did I say?",
                     "Say that again in Spanish", "Do it again", "What was that plasmid called?", "I didn't get the plasmid to ligate"):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), "repeat", text)

    async def repeat(self, *messages):
        ctx = FakeCtx()
        ctx.convo.messages[:] = [{"role": r, "content": t} for r, t in messages]
        s = Session(FakeWS(), ctx, "test")
        s.conversation = ctx.convo
        return ctx, [line async for line in s.run_command(commands.Command("repeat"))]

    async def test_word_for_word_numbers_and_all(self):
        _, said = await self.repeat(("user", "Range?"), ("assistant", "Use 0.1 to 5 milligrams per liter. Start at 1."))
        self.assertEqual(said, ["Use 0.1 to 5 milligrams per liter.", "Start at 1."])

    async def test_a_question_that_was_stopped_is_answered_now(self):
        ctx, said = await self.repeat(("user", "Range?"), ("assistant", "One to five."), ("user", "Is 10 worth testing?"))
        self.assertTrue(said)
        self.assertNotIn("One to five.", said)
        self.assertEqual(sum(m["content"] == "Is 10 worth testing?" for m in ctx.convo.messages), 1)

    async def test_nothing_said_yet(self):
        self.assertEqual((await self.repeat())[1], ["I haven't said anything yet."])


class InThePrompt(test_lookup.Lookups):
    for _name in [n for n in dir(test_lookup.Lookups) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def test_recall_reaches_the_model_and_its_answer_is_not_second_guessed(self):
        await self.start(["You said 5 micrograms of pCAMBIA1301, and I looked it up for you. "])
        self.convo.messages[:] = conversation(("I used 5 micrograms of pCAMBIA1301.", "Noted."), filler=20).messages
        said = await self.ask("How many micrograms did I say I used, 3 micrograms?")
        self.assertEqual(said, ["You said 5 micrograms of pCAMBIA1301, and I looked it up for you."])
        # it goes in front of the question, never into the system prompt (which stays cacheable)
        self.assertNotIn("pCAMBIA1301", self.prompt(message=0))
        self.assertIn("They said: I used 5 micrograms of pCAMBIA1301.", self.prompt(message=-3))
        self.assertIn("since that reminder", self.prompt(message=-2))   # (what they said after it: tiiny_brain._said_so_far)
        self.assertEqual(self.web.asked, [])

    async def test_a_range_from_this_morning_is_said_again_and_not_searched_for(self):
        await self.start(["I said 1 to 3 milligrams per liter. "])
        self.convo.messages[:] = said_at(conversation(("How much TDZ?", "Use 1 to 3 milligrams per liter.")), 5).messages
        said = await self.ask("What TDZ range did you give me this morning?")
        self.assertEqual((said, self.web.asked), (["I said 1 to 3 milligrams per liter."], []))

    async def test_with_the_unit_said_once_for_a_list(self):
        for answer, spoken in (("You can use 1 to 3 milligrams per liter. ", True), ("You can use 7 milligrams per liter. ", False)):
            await self.start([answer], ["none"])
            self.convo.messages[:] = said_at(conversation(
                ("How much TDZ and BAP?", "TDZ around 1 to 3, and BAP around 0.5 to 2 milligrams per liter.")), 5).messages
            said = await self.ask("What TDZ range did you give me this morning?")
            self.assertEqual(said == [answer.strip()], spoken, said)

    async def test_the_time_it_was_said_at_is_not_a_number_that_was_said(self):
        """The test above failed for one hour of the day: five hours before a few minutes past noon is "(at
        7:08)", and the reminder's own time stamp made 7 a number Puck had given. Whatever the clock says."""
        import datetime as dt
        from puck_server import brain as brain_mod
        answer = "You can use 7 milligrams per liter. "
        for hour, minute in ((7, 8), (6, 7), (19, 7), (7, 0)):
            then = dt.datetime.combine(dt.date.today(), dt.time(hour, minute)).timestamp()
            if then > time.time():
                then -= 86400     # yesterday at that time
            await self.start([answer], ["none"])
            convo = conversation(("How much TDZ and BAP?", "TDZ around 1 to 3, and BAP around 0.5 to 2 milligrams per liter."))
            for m in convo.messages:
                m["at"] = then
            self.convo.messages[:] = convo.messages
            self.assertRegex(self.convo.earlier("What TDZ range did you give me this morning?") or "(at 7:08)", r"at \d+:\d\d\)")
            said = await self.ask("What TDZ range did you give me this morning?")
            self.assertNotEqual(said, [answer.strip()], f"said at {hour}:{minute:02d}, 7 was a number it had given")

    async def test_nothing_extra_when_nothing_is_needed(self):
        await self.start(["It joins DNA. "])
        self.convo.messages[:] = conversation((TEST_ONE, "Okay."), filler=20).messages
        await self.ask("What does ligase do?")
        self.assertNotIn("Earlier in this conversation", self.prompt(message=0))


class Entries(quick.Case):
    async def test_a_dictated_entry_is_remembered(self):
        ctx = FakeCtx()
        ctx.saved = []
        ctx.save_conversation = ctx.saved.append
        s = Session(FakeWS(), ctx, "test")
        s._dictation = dictation.Dictation(None, "Step one, prepare the Agrobacterium culture. Step two, cut out fresh leaves.")
        with mock.patch.object(s, "_write_note", return_value=("saved", None, False)):
            s.save_dictation("they said so")
        self.assertEqual(ctx.convo.messages[0]["content"],
                         "My lab entry: Step one, prepare the Agrobacterium culture. Step two, cut out fresh leaves.")
        self.assertEqual(ctx.saved, ["test"])


class WhatIsWrittenDown(quick.Case):
    async def test_the_claude_brain_s_history_can_be_written(self):
        """Its assistant turns hold API blocks, not text: json.dumps raised, every answer became
        "something went wrong", and nothing was ever saved."""
        block = types.SimpleNamespace(type="text", text="Keep them frozen.")
        c = Conversation([{"role": "user", "content": "How do I store cells?"},
                          {"role": "assistant", "content": [block]}])
        self.assertEqual(brain.text_of(c.messages[1]["content"]), "Keep them frozen.")
        self.assertEqual(brain.text_of([{"type": "text", "text": "Hi"}]), "Hi")
        self.assertEqual(brain.text_of(None), "")
        ctx = types.SimpleNamespace(_conversations={"02:00:00:00:00:0b": c})
        payload = {d: {"at": 0, "messages": [{"role": m["role"], "content": brain.text_of(m["content"])}
                                             for m in convo.messages]}
                   for d, convo in ctx._conversations.items()}
        self.assertIn("Keep them frozen.", json.dumps(payload))

    async def test_page_text_is_dropped_once_it_is_out_of_view(self):
        c = conversation(filler=20)
        c.messages[-10].update(query="eclipse", found="page text " * 300)   # in the window, out of view
        c.messages[-2].update(query="moon", found="newer page text " * 300)
        c.forget_old_pages()
        self.assertNotIn("found", c.messages[-10], "the bulk of a day, and never shown again")
        self.assertEqual(c.messages[-10]["query"], "eclipse", "but it still knows it searched")
        self.assertIn("found", c.messages[-2])
        self.assertIn("SEARCH: eclipse", json.dumps(c.window(with_found=True)))

    async def test_a_message_without_its_query_does_not_break_every_reply(self):
        c = Conversation([{"role": "user", "content": "x", "found": "pages"},
                          {"role": "assistant", "content": "y"}])
        self.assertEqual(len(c.window(with_found=True)), 2)


class Restarts(quick.Case):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "conversations.json"
        patcher = mock.patch.object(app_mod, "CONVERSATIONS_FILE", self.file)
        patcher.start()
        self.addCleanup(patcher.stop)

    def context(self):
        settings = types.SimpleNamespace(tiiny_url="", tiiny_model="", brain="tiiny", lookups=False)
        return app_mod.Context(settings, load_voice=False)

    async def test_a_restart_is_not_the_end(self):
        ctx = self.context()
        ctx.conversation_for("02:00:00:00:00:0b").messages += conversation((TEST_ONE, "Okay.")).messages
        ctx.conversation_for("sim:1").messages += conversation(("A test.", "Yes.")).messages
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600, "what's said at the bench is private")
        self.assertNotIn("A test.", self.file.read_text())
        self.assertEqual(self.context().conversation_for("02:00:00:00:00:0b").messages[0]["content"], TEST_ONE)

    async def test_where_the_puck_is_and_which_body_speaks_survive_a_restart(self):
        """They stand at the top of every prompt. The first prompt after a restart began without them, so the box
        read the whole conversation twice before the first answer, 2-3 s each (2026-12-19)."""
        ctx = self.context()
        convo = ctx.conversation_for("dev-b")
        convo.messages += conversation((TEST_ONE, "Okay.")).messages
        convo.where = "- The puck is in or near Boston, Massachusetts (from its internet address, so approximate)."
        convo.body = "Right now you are speaking through their Pixel Watch 4, on their wrist."
        ctx.save_conversation("dev-b")
        await ctx._saving
        again = self.context().conversation_for("dev-b")
        self.assertEqual((again.where, again.body), (convo.where, convo.body))

    async def test_a_damaged_prompt_line_is_left_out_and_the_rest_kept(self):
        key = self.context().conversation_key("dev-b")
        self.file.write_text(json.dumps({key: {"at": time.time(), "where": ["not", "a", "line"], "body": "x" * 5000,
                                               "messages": [{"role": "user", "content": TEST_ONE, "at": time.time()}]}}))
        again = self.context().conversation_for("dev-b")
        self.assertEqual((again.where, again.body), ("", ""))
        self.assertEqual(again.messages[0]["content"], TEST_ONE)

    async def test_the_box_reads_ahead_the_conversation_that_goes_on(self):
        ctx = self.context()
        self.assertIsNone(ctx.likely_next(), "nothing said yet")
        ctx.conversation_for("sim:1").messages += conversation(("A test.", "Yes.")).messages
        self.assertIsNone(ctx.likely_next(), "never a simulator's")
        convo = ctx.conversation_for("dev-b")
        convo.messages += conversation((TEST_ONE, "Okay.")).messages
        self.assertIs(ctx.likely_next(), convo)
        ctx.save_conversation("dev-b")
        await ctx._saving
        again = self.context()
        self.assertIs(again.likely_next(), again.conversation_for("02:00:00:00:00:0a"),
                      "after a restart: the very conversation the watch then gets")

    async def test_it_reads_the_note_ahead_only_where_the_question_will_come_behind_it(self):
        """The box takes up only a prompt that begins as the one it read. Switched on or off by voice or on the page, the
        next question's is another one."""
        ctx = self.context()
        convo = ctx.conversation_for("dev-b")
        convo.messages += conversation((TEST_ONE, "Okay.")).messages
        for switched in ("1", "0", "1"):
            with mock.patch.dict(os.environ, {handback.SPOKEN_KEY: switched}):
                self.assertEqual(ctx.likely_next().briefing, handback.briefing() if switched == "1" else "")
        with mock.patch.dict(os.environ):
            os.environ.pop(handback.SPOKEN_KEY, None)
            self.assertEqual(ctx.likely_next().briefing, "", "off unless it is switched on")

    async def test_what_a_message_is_marked_as_survives_a_restart(self):
        """A dictated lab entry is in the conversation and is not a question they asked, so it never words a web
        search (Conversation.their_words). The mark that says so was not written down: a restart of the server
        took it off, and the entry's words were theirs to search with again."""
        ctx = self.context()
        ctx.conversation_for("02:00:00:00:00:0b").messages += [
            {"role": "user", "content": "the older ethanol read 0.819 grams, plasmid pGFP-4 is in box three", "dictated": True},
            {"role": "assistant", "content": "Saved to your notebook."},
            {"role": "user", "content": "read my last note", "own": True},
            {"role": "assistant", "content": "You wrote about ethanol."},
            {"role": "user", "content": "flashlight on"},
            {"role": "assistant", "content": "Flashlight on.", "quiet": True},
            {"role": "user", "content": TEST_ONE},
            {"role": "assistant", "content": "Okay."}]
        self.assertNotIn("pGFP-4", ctx.conversation_for("02:00:00:00:00:0b").their_words())
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        back = self.context().conversation_for("02:00:00:00:00:0b")
        self.assertEqual([(m.get("dictated"), m.get("own"), m.get("quiet")) for m in back.messages],
                         [(True, None, None), (None, None, None), (None, True, None), (None, None, None),
                          (None, None, None), (None, None, True), (None, None, None), (None, None, None)])
        self.assertNotIn("pGFP-4", back.their_words(), "after a restart the entry's words could word a web search")
        self.assertIn(TEST_ONE, back.their_words())

    async def test_an_entry_written_down_before_its_mark_was_kept_gets_it_back(self):
        """What was on the server on 2026-12-19: the entry of the day before, fifteen hours old and unmarked."""
        self.file.write_text(json.dumps({"02:00:00:00:00:0b": {"at": time.time() - 60, "messages": [
            {"role": "user", "content": "My lab entry: plasmid pGFP-4 is in box three", "at": time.time() - 3600},
            {"role": "assistant", "content": "It's in your notebook.", "at": time.time() - 3600},
            {"role": "user", "content": "My lab entry was about what?", "at": time.time() - 60},
            {"role": "assistant", "content": "My lab entry: is not how an answer is marked.", "at": time.time() - 60}]}}))
        back = self.context().conversation_for("02:00:00:00:00:0b")
        self.assertEqual([bool(m.get("dictated")) for m in back.messages], [True, False, False, False])
        self.assertNotIn("pGFP-4", back.their_words())

    async def test_when_it_was_said_survives_a_restart(self):
        ctx = self.context()
        ctx.conversation_for("02:00:00:00:00:0b").messages += said_at(conversation((TEST_ONE, "Okay.")), 5).messages
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        c = self.context().conversation_for("02:00:00:00:00:0b")
        self.assertAlmostEqual(c.messages[0]["at"], time.time() - 5 * 3600, delta=5)

    async def test_an_old_one_has_ended(self):
        self.file.write_text(json.dumps({"02:00:00:00:00:0b": {"at": time.time() - app_mod.CONVERSATION_TTL_S - 5,
                                                   "messages": [{"role": "user", "content": "x"}]}}))
        self.assertEqual(self.context().conversation_for("02:00:00:00:00:0b").messages, [])

    async def test_the_file_is_private_and_whole(self):
        ctx = self.context()
        ctx.conversation_for("02:00:00:00:00:0b").messages += conversation((TEST_ONE, "Okay.")).messages
        self.file.parent.chmod(0o777)
        (sneaky := self.file.with_suffix(".json.tmp")).write_text("x")
        sneaky.chmod(0o666)
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600, "a leftover tmp file must not set the mode")
        elsewhere = self.file.parent / "elsewhere.json"
        sneaky.unlink(missing_ok=True)
        sneaky.symlink_to(elsewhere)
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        self.assertFalse(elsewhere.exists(), "a symlink at the tmp path must not be written through")

    async def test_an_ended_conversation_is_not_left_on_disk(self):
        ctx = self.context()
        ctx.conversation_for("02:00:00:00:00:0b").messages += conversation((TEST_ONE, "Okay.")).messages
        ctx.save_conversation("02:00:00:00:00:0b")
        await ctx._saving
        self.assertIn(TEST_ONE, self.file.read_text())
        ctx._conversations[ctx.conversation_key("02:00:00:00:00:0b")]._touched -= app_mod.CONVERSATION_TTL_S + 1
        ctx.forget_expired()
        self.assertFalse(self.file.exists(), "what was said at the bench isn't left lying around")
        self.assertEqual(ctx._conversations, {})

    async def test_a_clock_that_went_back_does_not_resurrect_one(self):
        self.file.write_text(json.dumps({"02:00:00:00:00:0b": {"at": time.time() + 3600,
                                                   "messages": [{"role": "user", "content": TEST_ONE}]}}))
        self.assertEqual(self.context().conversation_for("02:00:00:00:00:0b").messages, [])

    async def test_one_damaged_entry_does_not_lose_the_others(self):
        self.file.write_text(json.dumps({"bad": {"at": "x", "messages": 3},
                                         "good": {"at": time.time(), "messages": [{"role": "user", "content": "kept"}]}}))
        with self.assertLogs("puck", "WARNING"):
            ctx = self.context()
        self.assertEqual(ctx.conversation_for("good").messages[0]["content"], "kept")

    async def test_only_so_many_devices_are_remembered(self):
        ctx = self.context()
        for i in range(app_mod.MAX_CONVERSATIONS + 4):
            ctx.conversation_for(f"puck-{i}").messages.append({"role": "user", "content": "x"})
        self.assertLessEqual(len(ctx._conversations), app_mod.MAX_CONVERSATIONS)

    async def test_a_damaged_file_is_not_a_problem(self):
        for text in ("{", "[]", '{"a": 1}', '{"a": {"at": "x", "messages": 3}}'):
            self.file.write_text(text)
            self.assertEqual(self.context().conversation_for("a").messages, [])


class SoonerToTheFirstWord(unittest.TestCase):
    def test_long_first_sentences_start_at_a_natural_break(self):
        for text, first in {
            "Electroporation gene delivery works by opening microscopic pores with voltage and pulling DNA into cells.":
                "Electroporation gene delivery works by opening microscopic pores with voltage,",
            "Calcium and magnesium work for binding DNA to silica because they help neutralize the charges on both.":
                "Calcium and magnesium work for binding DNA to silica,"}.items():
            chunks, rest = pop_speech_chunks(text, first=True)
            self.assertEqual(chunks, [first])
            self.assertEqual(f"{first[:-1]} {rest}", text, "no word is lost")
            self.assertEqual(pop_speech_chunks(text + " ", first=False), ([text], ""))

    def test_short_ones_are_left_alone(self):
        self.assertEqual(pop_speech_chunks("Keep them at minus eighty degrees Celsius. ", first=True),
                         (["Keep them at minus eighty degrees Celsius."], ""))


if __name__ == "__main__":
    unittest.main()
