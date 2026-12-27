"""What the logs of 2026-12-22 to 2026-12-24 showed going wrong, each kept from coming back.

A lab entry was read back up to the middle of a sentence, "um" and "uh" and all, and there was no way to hear the rest.
Told "Continue, you were cut off", Puck went on with an answer from seven minutes before: the older ones are given to the
model in short form, and those ended in "...". "What were the latest updates to your operating system?" was looked for on
the web, "Which systems are online?" got "I can't see your systems", "What about now?" after the loudness of their voice
was answered with a printer, "a paper that focuses on X" was looked for in those words, "here's the link" was said on a
watch that can't show one, and the watch, which has no wake word, was said to have one. One in six of the facts the nights
had learned ended in the middle of something. The voice read "friable" as "fri-uh-BLEH".

And on the afternoon of the 24th: "Turn up your volume to 50%" got "Did you mean: louder?", and "Any new updates for you to
download?" was looked for on the web as "assistant latest version release", which has the release notes of other assistants."""

import asyncio
import re
import time
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import bodies, brain, changelog, commands, forget, machines, memory, notebook, papers, session as session_mod, watchapp
from puck_server.app import Context
from puck_server.machines import Reading
from puck_server.session import Session
from puck_server.text import voice_text

import quick
import test_lookup
from test_machines import Folder
from test_session import FakeCtx, FakeWS

ENTRY = ("So, uh, I moved the seedlings to fresh plates today. Um, there are twelve plates, uh, with four seedlings each. "
         "The roots look healthy on ten of them, and two have roots that are short and a little brown at the tips. "
         "I put the plates back into the growth chamber at 22 degrees, on the second shelf, under the usual lights. "
         "Um, the medium was poured last week and it had dried a bit at the edge of the older plates. "
         "Next time I'll pour them the day before, and I'll wrap them with film so that they don't dry out. "
         "Uh, the pH was 5.8 before the agar went in. I'll look at all of them again on Friday morning.")


def parsed(text: str):
    cmd = commands.parse(commands.without_the_call(text))
    return (cmd.kind, cmd.text) if cmd is not None else (None, "")


class Heard(unittest.TestCase):
    def test_understood(self):
        for kind, said in {
            "whats_new": ("What were the latest updates to your operating system?", "What are the latest updates to your software?",
                          "What are the recent changes to your firmware?", "What are the updates in Puck?",
                          "Tell me about the latest updates to your operating system."),
            "about_firmware": ("What's the version number of your operating system?", "What operating system are you running?",
                               "What's your operating system version?", "What is the version of your software?"),
            "repeat": ("Continue, you were cut off.", "You were cut off.", "You got cut off.", "Sorry, you cut out.",
                       "Go on, your voice cut out.", "You stopped in the middle.", "You broke up."),
            "sensor": ("What's the pressure outside?", "What's the outside pressure?"),
        }.items():
            for text in said:
                with self.subTest(text):
                    self.assertEqual(parsed(text)[0], kind)

    def test_somebody_elses(self):
        for text in ("What were the latest updates to the protocol?", "What are the latest changes to the medium?",
                     "What are the changes in the protocol?", "What's the version number of the OT-2?",
                     "What operating system does the plate reader run?", "The gel was cut off at the top.", "It was cut off.",
                     "What's the pressure outside the cell?", "What's the osmotic pressure?"):
            with self.subTest(text):
                self.assertNotIn(parsed(text)[0], ("whats_new", "about_firmware", "repeat", "sensor"))

    def test_which_are_online(self):
        for text in ("Can you tell me which systems are online?", "Which machines are online?", "Which of my machines are up?",
                     "Is everything online?", "Which computers are offline?"):
            with self.subTest(text):
                self.assertEqual(parsed(text), ("machine_all", "online"))
        for text in ("What's up?", "What's online?", "Which device is connected to the pump?", "Which plates are up next?"):
            with self.subTest(text):
                self.assertNotEqual(parsed(text), ("machine_all", "online"))

    def test_a_paper_that_focuses_on_something(self):
        for text, about in (("Find a paper that focuses on the mechanism of root growth.", "the mechanism of root growth"),
                            ("Find me a paper which is about seed storage.", "seed storage"),
                            ("Send me a study that looked at LED light.", "led light"),
                            ("Find a paper dealing with leaf color.", "leaf color"),
                            ("Get me the paper on seed storage.", "seed storage")):
            with self.subTest(text):
                self.assertEqual(parsed(text), ("paper", about))
        self.assertEqual(parsed("Get me the Mullis 1987 paper."), ("paper", "mullis 1987"))


class Volume(unittest.TestCase):
    def test_up_said_first_or_last(self):
        for text, level, by in (("Turn up your volume to 50%.", 50, False), ("Turn down the volume to 20 percent.", 20, False),
                                ("Can you turn up your volume to 70%?", 70, False), ("Turn up your volume to 7.", 70, False),
                                ("Turn up your voice to 50%.", 50, False), ("Turn up your volume to max.", 100, False),
                                ("Turn your volume all the way up.", 100, False), ("Turn your volume down to half.", 50, False),
                                ("Speak at 50% volume.", 50, False), ("Crank your volume up to 80%.", 80, False),
                                ("Turn up your volume by 20%.", 20, True), ("Turn down the volume by 10 percent.", -10, True),
                                ("Reduce the volume by 10 percent.", -10, True), ("Increase your volume by 20%.", 20, True),
                                ("Turn up your volume.", 15, True), ("Turn down your voice.", -15, True)):
            with self.subTest(text):
                self.assertEqual(commands.parse(text), commands.Command("volume", level=level, change=by))

    def test_somebody_elses(self):
        for text in ("Turn up the heat to 50%.", "Bring the volume up to 50 milliliters.", "Reduce the volume by 10 microliters.", "Turn up the brightness to 50%.",
                     "Bring up the volume of the buffer to 50 milliliters.", "Turn it up to 50%.", "Turn up the stirrer to 50."):
            with self.subTest(text):
                self.assertNotEqual(parsed(text)[0], "volume")


class ItsUpdates(unittest.TestCase):
    ASKED = ("Any new updates for you to download?", "Any new updates?", "Are there any updates for you?", "Do you have any updates?",
             "Is there an update available?", "Is there a new version of you?", "Are you up to date?", "Do you need an update?",
             "Can you check for updates?", "Is your software up to date?", "Is there a newer version of your software?",
             "Is there an update for my watch app?", "Are you on the latest version?",
             "Are you running the latest software?", "Do you have the latest update?", "Can you download updates by yourself?",
             "Tell me if there are any updates.", "Is there a newer version of the watch app?", "Did you get any new updates today?")
    ORDERED = ("Update yourself.", "Update.", "Update Puck.", "Self-update.", "Puck, update now.")   # (since 1.40.0 it does: updating.py)

    def test_are_never_looked_for_on_the_web(self):
        for text in self.ASKED:
            with self.subTest(text):
                self.assertEqual(parsed(text), ("about_firmware", "updates"))
        for text in self.ORDERED:
            with self.subTest(text):
                self.assertEqual(parsed(text), ("update_now", ""))
        for text in ("Any updates on the callus experiment?", "Is there a new update for the OT-2?", "Is the protocol up to date?",
                     "Is there a new version of BLAST?", "Do you have any updates for me?", "Are you up to date on the literature?",
                     "Check for updates to the protocol.", "Update the notebook.", "Is this the latest version of the protocol?",
                     "Is there a new version?", "The update.", "A new build.", "Is there a newer version of the protocol?", "Update the note.",
                     "Update me on the print."):
            with self.subTest(text):
                self.assertNotEqual(parsed(text), ("about_firmware", "updates"))
        self.assertEqual(parsed("What's your current software version?"), ("about_firmware", ""))

    def test_it_says_what_is_newer_and_how_it_gets_on(self):
        ctx = types.SimpleNamespace(watch_apps={"w": "1.0.0"}, devices={}, watches=watchapp.Watches(),
                                    describe_firmware=lambda device: f"The build of {device}.")
        with mock.patch.object(changelog, "latest", return_value=changelog.Release("9.1.0", date.today().isoformat(), "")):
            self.assertEqual(Context.describe_updates(ctx, "w"),
                             f"There's one for your watch: its app is 1.0.0, and {bodies.WATCH_APP} is out. But I haven't got it here to put "
                             "in: it has to be published from your computer first. I'm Puck 9.1.0, from today.")
            ctx.watch_apps["w"] = bodies.WATCH_APP
            self.assertIn(f"your watch app is {bodies.WATCH_APP}, the newest.", Context.describe_updates(ctx, "w"))
            self.assertTrue(Context.describe_updates(ctx, "p").startswith("The build of p. My own updates come"))
        for older in ("1.7.5", "1.7.10", "0.9"):
            self.assertTrue(bodies.older_app(older), older)
        for not_older in (bodies.WATCH_APP, "99.0.0", bodies.WATCH_APP + "-debug"):
            self.assertFalse(bodies.older_app(not_older), not_older)

    def test_the_newest_watch_app_is_the_one_in_this_repository(self):
        gradle = Path(__file__).resolve().parents[2] / "watch/app/build.gradle.kts"
        if not gradle.exists():
            self.skipTest("the watch app isn't here")
        self.assertEqual(bodies.WATCH_APP, re.search(r'versionName = "([^"]+)"', gradle.read_text(encoding="utf-8"))[1])


class NotOnTheWeb(test_lookup.Lookups):
    for _name in [n for n in dir(test_lookup.Lookups) if n.startswith("test_")]:   # (those run over there)
        locals()[_name] = None
    del _name

    async def test_a_search_for_an_assistant_called_puck(self):
        await self.start(["SEARCH: Puck voice assistant supported languages"], ["Only English, so far."])
        self.assertEqual(await self.ask("Which languages could one speak with you?"), ["Only English, so far."])
        self.assertEqual(self.web.asked, [])

    def test_whose_search_it_is(self):
        for query in ("Puck voice assistant latest version release", "Puck assistant pair new watch setup", "Puck's lab assistant manual"):
            self.assertTrue(commands.searches_for_itself(query), query)
        for query in ("NHL regulation puck weight", "Puck A Midsummer Night's Dream", "best voice assistant 2026", "moon Puck Uranus radius"):
            self.assertFalse(commands.searches_for_itself(query), query)


class Pieces(unittest.TestCase):
    def test_a_word_or_two_are_no_piece_of_their_own(self):
        for whole in ("Did you mean: louder? Say yes, and I will.", "That is all of it, I think."):
            self.assertEqual(brain.split_first_clause(whole), [whole])
        self.assertEqual(brain.split_first_clause("Use 1 microliter of stock, plus 49 microliters of diluent."),
                         ["Use 1 microliter of stock,", "plus 49 microliters of diluent."])


class Pronounced(unittest.TestCase):
    def test_lab_words_the_voice_misreads(self):
        for written, said in (("The callus is friable.", "The callus is fryable."), ("Friable callus.", "fryable callus."),
                              ("Trichomes and trichome.", "trykomes and trykome."), ("Murashige and Skoog.", "moora sheegay and Skoog."),
                              ("A homozygous plant, and a heterozygote.", "A homo-zygous plant, and a hetero-zygote."),
                              ("Cytokinins to auxin.", "cyto-kynins to auxin.")):
            self.assertEqual(voice_text(written), said)
        for as_it_is in ("The seeds are viable.", "Is it reliable?", "Tetracyclic rings.", "mCherry and GFP."):
            self.assertEqual(voice_text(as_it_is), as_it_is)


class InShort(unittest.TestCase):
    def test_an_older_answer_in_short_form_doesnt_look_cut_off(self):
        said = "A ratio is what it measures, and not a fixed amount: you always compare with something that you know."
        told = brain._told([{"role": "user", "content": "Why?"}, {"role": "assistant", "content": said}], brief=True)
        self.assertNotIn("...", told)
        self.assertTrue(told.endswith(brain.SHORTENED), told)
        kept = told.split("You said: ")[1].removesuffix(brain.SHORTENED).strip()
        self.assertTrue(said.startswith(kept) and said[len(kept)] in " ,:", kept)   # (whole words)
        self.assertIn("You said: Twelve.", brain._told([{"role": "assistant", "content": "Twelve."}], brief=True))
        self.assertIn("x" * 80, brain._shortened("x" * 200))


class Facts(unittest.TestCase):
    def test_one_ends_where_something_in_it_ends(self):
        whole = ("Moved the seedlings to fresh plates with kanamycin, spectinomycin, timentin and cefotaxime (all poured the day "
                 "before), and put them into the growth chamber on the second shelf, under the usual lights, where the older "
                 "ones had been until now.")
        self.assertGreater(len(whole), 200)
        self.assertEqual(memory.tidy(whole), whole)
        for start in ("Moved the seedlings to plates with kanamycin (all poured the day before the older ones were taken out",
                      "Moved the seedlings to plates; the roots look healthy, and", "Tested seeds from the first, second and"):
            for more in (" very" * 90, " and" * 110, ", and more," * 45, "; then again" * 40):
                self.assertGreater(len(start + more), memory.MAX_FACT_CHARS)
                fact = memory.tidy(start + more)
                with self.subTest(fact=fact):
                    self.assertLessEqual(len(fact), memory.MAX_FACT_CHARS)
                    self.assertNotRegex(fact, r"[\s,;:(-]$|\b(?:and|or|with|the|of)$")
                    self.assertEqual(fact.count("("), fact.count(")"))
                    self.assertTrue(fact)

    def test_whole_sentences_first(self):
        self.assertEqual(memory.tidy("Moved the seedlings to fresh plates this morning. " + "Then " * 80),
                         "Moved the seedlings to fresh plates this morning.")


class Aloud(unittest.TestCase):
    def test_an_entry_without_its_ums(self):
        for written, read in (("So, uh, I moved them.", "So I moved them."),
                              ("Um, this is plate 3. Uh, um, it has two.", "This is plate 3. It has two."),
                              ("Uh, pH 5.8 it is.", "pH 5.8 it is."), ("It's done. Um.", "It's done."),
                              ("A 0.2 um filter with 5 um pores.", "A 0.2 um filter with 5 um pores."),
                              ("ER stress in the museum.", "ER stress in the museum."), ("Hmm.", ""), ("", "")):
            with self.subTest(written):
                self.assertEqual(notebook.aloud(written), read)


class Conversing(Folder, quick.Case):
    def setUp(self):
        super().setUp()
        self.ctx = FakeCtx()
        self.s = Session(FakeWS(), self.ctx, "test")
        self.s.conversation = self.ctx.convo

    async def ask(self, text: str) -> list[str]:
        """What a sentence is answered with, said out loud as the session does it: the last of it is what Puck said last."""
        self.s._turn_no += 1
        cmd = self.s.command_for(text)
        if cmd is None:
            return []
        lines = [line async for line in self.s.run_command(cmd)]
        for line in lines:
            pieces, rest = brain.pop_sentences(line + " ")
            self.s.conversation.last_said = [*pieces, rest][-1] or pieces[-1]
        self.s.conversation.spoke_at = time.monotonic()
        return lines


class ReadBack(Conversing):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(notebook, "last_entry", lambda *a: (f"{datetime.now():%Y-%m-%d} 09:30", ENTRY))
        patch.start()
        self.addCleanup(patch.stop)

    async def test_whole_sentences_and_the_rest_when_asked(self):
        first = await self.ask("Read me back my last note.")
        self.assertTrue(first[0].startswith("Your last note, from today at"), first)
        self.assertEqual(first[-1], session_mod.READ_BACK_REST)
        self.assertNotIn("...", " ".join(first))
        self.assertTrue(first[-2].endswith("."), first)
        second = await self.ask("Go on.")
        self.assertTrue(second)
        heard = " ".join([first[0].split(": ", 1)[1], *first[1:-1], *(x for x in second if x != session_mod.READ_BACK_REST)])
        self.assertEqual(heard, notebook.aloud(ENTRY))
        self.assertNotRegex(heard, r"(?i)\bu[hm]\b")
        self.assertEqual(self.s.conversation.entry_left, [])
        self.assertIsNone(self.s.command_for("Go on."))   # (the model's again: nothing is left)

    async def test_a_yes_is_enough_and_not_to_something_else(self):
        await self.ask("Read my last note.")
        self.assertEqual(self.s.command_for("Yes, please."), commands.Command("note_read", label="rest"))
        self.assertNotEqual(getattr(self.s.command_for("Read the protocol."), "label", ""), "rest")
        self.s.conversation.last_said = "The Prusa has finished."   # (Puck has said something since)
        self.assertNotEqual(getattr(self.s.command_for("Go on."), "label", ""), "rest")

    async def test_go_on_once_is_all_of_the_rest(self):
        """An entry of 177 words took "go on" three times, each time to hear "I'll read the rest" (2026-12-24)."""
        long = " ".join(f"Plate {n} has four seedlings with long white roots and two green leaves each." for n in range(1, 21))
        with mock.patch.object(notebook, "last_entry", lambda *a: ("2026-12-24 09:30", long)):
            first = await self.ask("Read my last note.")
        self.assertEqual(first[-1], session_mod.READ_BACK_REST)
        rest = await self.ask("Go on.")
        self.assertEqual(" ".join([first[0].split(": ", 1)[1], *first[1:-1], *rest]), long)
        with mock.patch.object(notebook, "last_entry", lambda *a: ("2026-12-24 09:30", " ".join([long] * 3))):   # (five minutes of it)
            await self.ask("Read my last note.")
            some = await self.ask("Go on.")
        self.assertEqual(some[-1], session_mod.READ_BACK_REST)
        self.assertGreater(sum(len(s.split()) for s in some), 350)

    async def test_not_an_hour_later(self):
        await self.ask("Read my last note.")
        self.s.conversation.spoke_at -= session_mod.READ_BACK_GOES_ON_S + 1
        self.assertIsNone(self.s.command_for("Go on."))

    async def test_in_a_whole_turn_as_it_is_spoken(self):
        """What is said last is what "go on" goes by, and the session cuts what it says into pieces."""
        heard = []
        with mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0):
            for text in ("Read me back my last note.", "Go on.", "Go on."):
                self.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, text=text: text)
                before = len(self.s.ws.sent)
                self.s.start(self.s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
                await asyncio.wait_for(self.s.task, 20)
                heard.append(" ".join(o["text"] for _, kind, o in self.s.ws.sent[before:]
                                      if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"))
        self.assertTrue(heard[0].endswith(session_mod.READ_BACK_REST), heard[0])
        read = " ".join([heard[0].split(": ", 1)[1].removesuffix(session_mod.READ_BACK_REST).strip(), heard[1]])
        self.assertEqual(read, notebook.aloud(ENTRY))
        self.assertEqual(heard[2], "Keep them frozen. Thaw on ice.")   # (nothing left: the model's)

    async def test_what_is_left_goes_with_what_is_forgotten(self):
        await self.ask("Read my last note.")
        self.assertTrue(self.s.conversation.entry_left)
        self.ctx._conversations = {"test": self.s.conversation}
        with mock.patch.object(forget, "_strip", lambda *a: 0), mock.patch.object(forget.trace, "only_own_words"):
            forget.strip_conversations([object()], self.ctx)
        self.assertEqual(self.s.conversation.entry_left, [])
        await self.ask("Read my last note.")
        self.s._utterance = "Fresh start."
        self.assertTrue([line async for line in self.s.run_command(commands.Command("forget"))])
        self.assertEqual(self.s.conversation.entry_left, [])

    async def test_a_short_one_whole(self):
        with mock.patch.object(notebook, "last_entry", lambda *a: ("2026-12-24 09:30", "The gel ran at 120 volts.")):
            said = await self.ask("Read my last note.")
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].endswith("The gel ran at 120 volts."), said)

    async def test_one_endless_sentence_is_read_all_the_same(self):
        with mock.patch.object(notebook, "last_entry", lambda *a: ("2026-12-24 09:30", "and then " * 200)):
            said = await self.ask("Read my last note.")
        self.assertIn("and then and then", " ".join(said))


class WhatAboutNow(Conversing):
    async def test_the_reading_once_more(self):
        loud = commands.Command("speech_level")
        self.assertEqual(self.s.command_for("How loud is my voice?"), loud)
        self.assertIsNone(self.s.command_for("What about now?"))   # (nothing to go by yet)
        with mock.patch.object(Session, "_say_speech_level", lambda self: "Roughly 67 decibels."):
            await self.ask("How loud is my voice?")
            self.assertEqual(await self.ask("What about now?"), ["Roughly 67 decibels."])
            self.assertEqual(await self.ask("And now?"), ["Roughly 67 decibels."])   # (and again)
        self.s._turn_no += 2   # (something else was asked in between)
        self.assertIsNone(self.s.command_for("What about now?"))
        self.assertIsNone(self.s.command_for("What about now? Can you hear me from this distance?"))

    async def test_turn_it_up_right_after_the_volume(self):
        volume = [0]

        async def tool(name, args, *a, **kw):
            volume[0] = args.get("volume", volume[0])
            return "ok", {"volume": volume[0]}

        self.assertIsNone(self.s.command_for("Turn it up to 50%."))   # (what?)
        with mock.patch.object(self.s, "device_tool", tool):
            self.assertEqual(await self.ask("What's your volume?"), ["My volume is at 0 percent."])
            self.assertEqual(await self.ask("Turn it up to 50%."), ["Volume 50 percent."])
            self.assertEqual(await self.ask("A bit more."), ["Volume 58 percent."])
            self.assertEqual(await self.ask("Make it 7."), ["Volume 70 percent."])
            self.assertEqual(await self.ask("40 percent."), ["Volume 40 percent."])
            self.s._turn_no += 1
            for text in ("Turn it off.", "Check it again.", "Make it 50 milliliters."):   # (nothing is changed twice)
                self.assertNotEqual(getattr(self.s.command_for(text), "kind", None), "volume", text)


class Online(Conversing):
    async def test_which_ones_answer(self):
        class Adapter:
            def __init__(self, ok):
                self.ok = ok

            async def status(self, m, secret):
                return Reading([f"{m.said} is idle."], ok=self.ok)

        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=())
        self.enrol(id="reader", called="the plate reader", kind="nanodrop", address="stick:bench", aliases=())
        for ok, said in (({"opentrons": True, "prusalink": False, "nanodrop": True},
                          ["Jacques and the plate reader are online.", "I can't reach the Prusa."]),
                         ({"opentrons": True, "prusalink": True, "nanodrop": True},
                          ["Jacques, the Prusa and the plate reader are online."]),
                         ({"opentrons": False, "prusalink": False, "nanodrop": False},
                          ["None of them: I can't reach Jacques, the Prusa or the plate reader."])):
            with self.subTest(ok), mock.patch.object(machines, "_adapter", lambda kind, ok=ok: Adapter(ok[kind])):
                self.assertEqual(await self.ask("Which machines are online?"), said)

    async def test_with_none_enrolled(self):
        self.assertIn("none is enrolled", " ".join(await self.ask("Which machines are online?")))


class ALink(Conversing):
    async def paper(self, qr: bool, saved=None) -> str:
        found = papers.Paper(title="Seed storage at low temperature", authors=["A. Author"], year=2019, doi="10.1/x",
                             page_url="https://example.org/p")

        class Finder:
            async def find(self, asked):
                return [found]

            async def fetch(self, paper):
                return None

            def note(self, paper, asked_for=""):
                return "reading-list.md"

        self.ctx.papers = Finder()

        async def show(url, title):
            return qr

        with mock.patch.object(self.s, "_show_qr", show):
            return " ".join(await self.ask("Get me the paper on seed storage."))

    async def test_is_only_here_where_it_can_be_shown(self):
        shown, not_shown = await self.paper(True), await self.paper(False)
        self.assertIn("here's the link and it's on my screen to scan", shown)
        self.assertNotIn("here's the link", not_shown)
        self.assertIn("the link is on your reading list", not_shown)


class NoWakeWord(unittest.TestCase):
    def test_the_model_knows_the_watch_has_none(self):
        watch = bodies.Body(kind="watch", model="Pixel Watch 4")
        self.assertIn("no wake word on the watch", bodies.prompt_line(watch))
        self.assertIn("tap you", bodies.prompt_line(watch))
        self.assertNotIn("no wake word", bodies.prompt_line(bodies.Body()))   # (the bench puck has one)


if __name__ == "__main__":
    unittest.main()
