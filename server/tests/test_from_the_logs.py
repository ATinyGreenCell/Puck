"""What the logs of 2026-12-20 and 2026-12-21 showed going wrong, each kept from coming back.

Twenty-three things said to Puck on the watch in a day and a half: three questions about its own updates went to the
web or got "I don't have any update information"; "APUC" (Hey Puck) was corrected instead of answered; "what can you
do" was 23 sentences long and cut off twice; "all the voices" went to the web; CASE came back at 241 percent of its own
speed and nothing said so; "slow down your voice by 2%", "return to normal voice" and "calibrate the wrist snap" weren't
understood; "what's your current version?" gave the watch app's alone; and "tell me if there are anything waiting my
approval" was answered by the model, wrongly, with "nothing is waiting". Behind them: the night's fix loop read none of
the review's eight learnable sentences, the memory dropped a true fact over "mg/L", the rich log lost the end of an
exchange, and the night's jobs held the box while someone talked to Puck.
"""

import asyncio
import json
import os
import tempfile
import threading
import time
import types
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from puck_server import abilities, bodies, changelog, commands, memory, talking
from puck_server import fixes
from puck_server.fixes import _night

import quick


def parsed(text: str):
    cmd = commands.parse(commands.without_the_call(text))
    return (cmd.kind, cmd.text) if cmd is not None else (None, "")


class Heard(unittest.TestCase):
    """The sentences, as the recognizer wrote them, and some that must stay what they are."""

    def test_what_was_said_is_understood(self):
        for said, kind, text in [
            ("Tell me if there are anything waiting my approval.", "fix_list", ""),
            ("Is there anything waiting for my approval?", "fix_list", ""),
            ("Does anything need my approval?", "fix_list", ""),
            ("Do I have anything to approve?", "fix_list", ""),
            ("Let's calibrate the wrist snap.", "training_start", "flick"),
            ("Calibrate the wrist snap wakeward.", "training_start", "flick"),
            ("Return to normal voice.", "voice_set", ""),
            ("List all the names of voices that you have.", "voice_list", "all"),
            ("Tell me all the voices Kokoro has.", "voice_list", "all"),
            ("All your voices.", "voice_list", "all"),
            ("What voices do you have?", "voice_list", ""),
            ("What can you currently do?", "abilities", ""),
            ("Tell me what you can do.", "abilities", ""),
            ("remind me what youre capable of", "abilities", ""),
            ("Remind me what you can do.", "abilities", ""),
            ("Tell me everything you can do.", "abilities", "more"),
            ("What can you do, with examples?", "abilities", "examples"),
            ("What's your current version?", "about_firmware", ""),
            ("What version of the watch are you running?", "about_firmware", ""),   # (2026-12-22: "about")
            ("Summarize briefly all the updates.", "whats_new", "explain"),
            ("APUC, tell me what your latest updates mean.", "whats_new", "explain"),
            ("What's your latest software and what are the newest updates?", "whats_new", "explain"),
            ("What's new in the latest update?", "whats_new", ""),
        ]:
            with self.subTest(said):
                self.assertEqual(parsed(said)[0], kind)
                if text:
                    self.assertEqual(parsed(said)[1], text)

    def test_by_an_amount_slower_and_by_that_amount(self):
        for said, level in [("Slow down your voice by 2%.", -0.02), ("Slow your voice down by 5 percent.", -0.05),
                            ("Speed up your voice by 10%.", 0.1)]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd.kind, cmd.change, cmd.level), ("voice_speed", True, level))

    def test_the_rooms_light_is_the_watchs_to_read(self):
        # (2026-12-21: "What's the brightness in the room right now?" went to a web search)
        for said in ["What's the brightness in the room right now?", "How bright is the room?", "How bright is it in the lab?"]:
            with self.subTest(said):
                self.assertEqual(parsed(said)[0], "instrument")
        self.assertNotEqual(parsed("What's the brightness?")[0], "instrument", "bare, it may be the screen's")

    def test_what_stays_somebody_elses(self):
        for said in ["Is anything waiting in the queue on the OT-2?", "Slow down the centrifuge by 2%.",
                     "Summarize the updates on the outbreak.", "Calibrate the pipettes.", "Return the tips to the rack.",
                     # (a review: these went to Puck's notes or its voice)
                     "Explain the changes.", "Summarize the changes.", "What do these changes mean?",
                     "Tell me about the fixes.", "Walk me through the changes.", "Slow down the speed by 10 percent.",
                     "Speed up the pace by 10%."]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertNotIn(getattr(cmd, "kind", None), ("fix_list", "voice_speed", "whats_new", "training_start",
                                                              "voice_set"))

    def test_the_question_goes_with_it_to_the_model(self):
        cmd = commands.parse("Summarize briefly all the updates.")
        self.assertIn("summarize briefly all the updates", cmd.label.lower())

    def test_APUC_is_the_call_and_pUC19_a_plasmid(self):
        self.assertEqual(commands.strip_wake("APUC, tell me what your latest updates mean."),
                         "tell me what your latest updates mean.")
        for kept in ["A pUC19 digest is running.", "pUC19 is ready.", "a puc vector", "Okay, pUC is ready.",
                     "Hey, pUC vectors are high copy.", "OK, PUC origin is pMB1."]:
            self.assertEqual(commands.strip_wake(kept), kept)

    def test_its_updates_and_voices_are_never_searched_for(self):
        for about_it in ["Summarize briefly all the updates.", "What are the newest updates?",
                         "What's your latest software and what are the newest updates?",
                         "Tell me all the voices Kokoro has.", "What are your voices?"]:
            with self.subTest(about_it):
                self.assertTrue(commands.about_puck_itself(about_it))
        for not_it in ["What's the latest update on the H5N1 outbreak?", "What voices does a parrot have?",
                       "Summarize the updates on the outbreak.", "What did NCBI change in the new release?",
                       "Has Addgene posted the release notes?", "Search the CDC site for the latest updates.",
                       "Is the outbreak getting worse according to the updates?"]:
            with self.subTest(not_it):
                self.assertFalse(commands.about_puck_itself(not_it))


class WhatItCanDo(unittest.TestCase):
    def test_short_first_in_a_sentence_for_each_group(self):
        for watch in (False, True):
            said = abilities.overview(watch)
            self.assertEqual(len(said), len(abilities.OVERVIEW) + 1 + watch)
            self.assertTrue(said[len(abilities.OVERVIEW) - 1].startswith("And "), "the 'And' one is the last")
            self.assertEqual(said[len(abilities.OVERVIEW)], abilities.WHOLE_LIST)
            self.assertLess(sum(len(line) for line in said), 700, "short: the whole list was 23 sentences")
        self.assertIn("heart rate", " ".join(abilities.overview(True)))
        self.assertNotIn("heart rate", " ".join(abilities.overview(False)), "the bench has no heart rate to read")

    def test_every_ability_belongs_to_a_sentence(self):
        for a in abilities.ABILITIES:
            with self.subTest(a.said):
                self.assertIn(a.group, abilities.OVERVIEW)

    def test_the_way_to_the_whole_list_is_one_it_understands(self):
        said = abilities.WHOLE_LIST.split('"')[1]
        self.assertEqual(parsed(said), ("abilities", "more"))


class Fake:
    """A session's surroundings, enough for what is tried here."""

    def __init__(self, one_off=None):
        from test_session import FakeCtx, FakeWS
        from puck_server.session import Session
        self.ctx = FakeCtx()
        self.asked: list[tuple[str, str]] = []

        async def ask(system, question, most=200):
            self.asked.append((system, question))
            if isinstance(one_off, Exception):
                raise one_off
            return one_off or ""
        self.ctx.brain.one_off = ask
        self.session = Session(FakeWS(), self.ctx, "02:00:00:00:01:09")
        self.session.body = types.SimpleNamespace(kind="watch", model="", sensors={}, readings={})

    async def said(self, gen) -> list[str]:
        return [str(line) async for line in gen]


NOTES = """# Puck Changelog

## [9.1.0] — 2026-12-21

### New features

- **You can approve a fix on your watch.** The body says how.
- **Puck says when a fix is in.** More words.

### Bug fixes

- **"APUC" is the call.** And more.

## [9.0.0] — 2026-12-20

### Bug fixes

- **An older change.** Its body.
"""


class Updates(quick.Case):
    """Its updates from its own notes, summed up by the model in plain words: never the web, and never 27 headlines."""

    async def asyncSetUp(self):
        from puck_server import session
        tmp = tempfile.TemporaryDirectory(prefix="puck-notes-")
        self.addCleanup(tmp.cleanup)
        notes = Path(tmp.name) / "CHANGELOG.md"
        notes.write_text(NOTES, encoding="utf-8")
        for patch in (mock.patch.object(changelog, "CHANGELOG", notes), mock.patch.dict(session._RELEASE_SUMMARIES, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_whats_new_says_the_release_in_plain_words_then_the_changes_when_asked_again(self):
        f = Fake("I now let you approve fixes on your watch. I tell you when one is in.")
        said = await f.said(f.session._whats_new(commands.Command("whats_new")))
        self.assertTrue(said[0].startswith("Version 9.1.0"), said)
        self.assertEqual(said[1:3], ["I now let you approve fixes on your watch.", "I tell you when one is in."])
        self.assertIn("Ask me again", said[-1])
        self.assertIn("You can approve a fix on your watch.", f.asked[0][0], "the model is shown the headlines")
        again = await f.said(f.session._whats_new(commands.Command("whats_new")))
        self.assertEqual(again[:2], ["You can approve a fix on your watch.", "Puck says when a fix is in."])
        other = Fake("Something else entirely.")
        said = await other.said(other.session._whats_new(commands.Command("whats_new")))
        self.assertEqual((said[1], other.asked), ("I now let you approve fixes on your watch.", []),
                         "made once a release, and kept while Puck runs")

    async def test_short_whatever_the_model_says(self):
        f = Fake("One. Two. Three. Four. Five.")
        said = await f.said(f.session._whats_new(commands.Command("whats_new")))
        self.assertEqual(said[1:-1], ["One.", "Two."], "two sentences of summary")
        said = await f.said(f.session._whats_new(commands.parse("Summarize briefly all the updates.")))
        self.assertEqual(said[1:], ["One.", "Two.", "Three."], "three, explained")

    async def test_without_the_model_the_headlines_as_before(self):
        f = Fake(RuntimeError("the box is busy"))
        said = await f.said(f.session._whats_new(commands.Command("whats_new")))
        self.assertTrue(said[0].startswith("Version 9.1.0"))
        self.assertEqual(said[1], "You can approve a fix on your watch.")

    async def test_explained_from_the_notes_of_the_last_releases(self):
        f = Fake("I now ask you to approve fixes on your watch, and say when one is in.")
        cmd = commands.parse("Summarize briefly all the updates.")
        said = await f.said(f.session._whats_new(cmd))
        self.assertEqual(said, ["From my own release notes.", "I now ask you to approve fixes on your watch, and say when one is in."])
        system, question = f.asked[0]
        self.assertIn("An older change.", system, "the releases before the newest too")
        self.assertIn("The body says how.", system, "and what is under each headline")
        self.assertEqual(question, cmd.label)

    async def test_explained_without_the_model_says_so(self):
        f = Fake(asyncio.TimeoutError())
        said = await f.said(f.session._whats_new(commands.parse("What do the updates mean?")))
        self.assertEqual(len(said), 2)
        self.assertIn("couldn't sum them up", said[1])

    async def test_its_version_with_the_watch_apps(self):
        from puck_server import watchapp
        from puck_server.app import Context
        ctx = types.SimpleNamespace(watch_apps={"w": bodies.WATCH_APP}, devices={}, watches=watchapp.Watches())
        self.assertEqual(Context.describe_firmware(ctx, "w"), f"I'm Puck 9.1.0, and your watch app is version {bodies.WATCH_APP}.")
        # (typed on the dashboard, with "I can't tell which build this puck runs: it hasn't checked in with me yet.", 2026-12-31)
        self.assertEqual(Context.describe_firmware(ctx, "shortcut:the dashboard"), "I'm Puck 9.1.0.")
        ctx.watch_apps["w"] = "1.6.22"
        self.assertEqual(Context.describe_firmware(ctx, "w"), "I'm Puck 9.1.0, and your watch app is version 1.6.22. "
                                                              f"A newer one, {bodies.WATCH_APP}, is out.")


class Voices(quick.Case):
    async def asyncSetUp(self):
        from puck_server import voices
        tmp = tempfile.TemporaryDirectory(prefix="puck-voices-")
        self.addCleanup(tmp.cleanup)
        ids = {"af_heart", "af_bella", "am_michael", "am_onyx", "bf_emma", "bm_george"}
        self.book = voices.VoiceBook(Path(tmp.name) / "voices.json", voices.make("default", {"af_heart": 1.0}, speed=1.05),
                                     kokoro_ids=ids)
        self.f = Fake()
        self.f.ctx.voices = self.book

        async def set_voice(name):
            self.book.choose(name)
        self.f.ctx.set_voice = set_voice

    async def test_all_of_them_by_name(self):
        said = await self.f.said(self.f.session._voice(commands.Command("voice_list", text="all")))
        self.assertEqual(said[1:-1], ["American women: Bella and Heart.", "American men: Michael and Onyx.",
                                      "British women: Emma.", "British men: George."])
        self.assertIn("TARS and CASE", said[0])

    async def test_a_voice_kept_faster_says_so_when_it_comes_back(self):
        self.book.set_speed("case", 0.77 * 2.41)
        said = await self.f.said(self.f.session._voice(commands.Command("voice_set", label="case")))
        self.assertEqual(said, ["Okay. This is the CASE voice. At 241 percent of its own speed: say normal speed to reset it."])
        self.book.set_speed("case", 0.77)
        said = await self.f.said(self.f.session._voice(commands.Command("voice_set", label="case")))
        self.assertEqual(said, ["Okay. This is the CASE voice."])


class WhatItIs(unittest.TestCase):
    def test_the_prompt_says_what_every_body_is_and_each_body_what_it_is(self):
        from puck_server.config import Settings
        about = Settings.load().about
        self.assertNotIn("ESP32", about, "one prompt for every body: the watch isn't an ESP32 (2026-12-21)")
        self.assertIn("I think with", about)
        settings = types.SimpleNamespace(about=about)
        self.assertIn("on your wrist", bodies.about(bodies.Body(kind="watch", model="Pixel Watch 4"), settings))
        self.assertIn("ESP32-S3", bodies.about(bodies.Body(), settings))
        self.assertIn("Shortcut", bodies.about(bodies.Body(kind="phone"), settings))


class Units(unittest.TestCase):
    """A fact's units are checked against how they were said, not dropped as names nobody said."""

    def test_mg_per_L_is_milligrams_per_liter(self):
        talk = [{"heard": "I plated the cultures that had been in ampicillin, kanamycin, chloramphenicol and carbenicillin "
                          "at 100 milligrams per liter in LB Miller broth", "said": []}]
        self.assertEqual(memory.why_not("Plated cultures that had been in ampicillin, kanamycin, chloramphenicol, and "
                                        "carbenicillin at 100 mg/L in LB-Miller broth.", [1], talk), "")

    def test_a_unit_is_its_own_whole_word(self):
        # (a review: "um" was in "medium", "ul" in "careful", "ma" in "plasma", and "M" took "nanomolar")
        for fact, heard in [("Used 5 \u00b5M picloram.", "we used five nanomolar picloram"),
                            ("Used 5 uM picloram.", "five nanomolar picloram in the medium"),
                            ("Added 5 uL of enzyme.", "added five milliliters of enzyme, be careful"),
                            ("Added 5 L of LB.", "five milliliters of LB"), ("Protein is 50 Da.", "fifty kilodaltons"),
                            ("Ran at 5 mA.", "ran it at five next to the plasma"),
                            ("Spun at 40 C.", "spun at forty degrees fahrenheit")]:
            with self.subTest(fact):
                self.assertNotEqual(memory.why_not(fact, [1], [{"heard": heard, "said": []}]), "")
        self.assertEqual(memory.why_not("Used 5 \u00b5M picloram.", [1], [{"heard": "five micromolar picloram", "said": []}]), "")

    def test_a_real_micro_sign_is_a_u_on_both_sides(self):
        """Typed with one, or said by Puck: "'uL' isn't in their words", and it was forgotten, twice in a night (2027-01-01)."""
        for typed in ("50 \u00b5L of TE for the miniprep", "50 \u03bcL of TE for the miniprep", "50\u00b5L of TE for the miniprep", "50 uL of TE for the miniprep"):
            for kept in ("Uses 50 \u00b5L of TE for the miniprep.", "Uses 50 \u03bcL of TE for the miniprep.", "Uses 50 uL of TE for the miniprep."):
                self.assertEqual(memory.why_not(kept, [1], [{"heard": typed, "said": []}]), "", (typed, kept))
        for typed, kept in (("grew it in 5mM MES at 37C, 100mg/L kanamycin", "Grew it in 5 mM MES at 37 C with 100 mg/L kanamycin."),
                            ("eluted in 30ul of water", "Eluted in 30 \u00b5L of water.")):
            self.assertEqual(memory.why_not(kept, [1], [{"heard": typed, "said": []}]), "", (typed, kept))
        for typed, kept in (("50 \u00b5L of TE", "Uses 50 mL of TE."), ("5mM MES", "Used 5 M MES."), ("5uM picloram", "Used 5 mM picloram."), ("50 mL of TE", "Uses 50 \u00b5L of TE."), ("5 \u00b5M picloram", "Used 5 nM picloram.")):
            self.assertIn("isn't in their words", memory.why_not(kept, [1], [{"heard": typed, "said": []}]), (typed, kept))

    def test_a_unit_they_didnt_say_is_still_not_theirs(self):
        self.assertEqual(memory.why_not("Used 5 uM picloram.", [1], [{"heard": "we used five nanomolar picloram", "said": []}]),
                         "'uM' isn't in their words")
        self.assertEqual(memory.why_not("Plated at 100 mg/L.", [1], [{"heard": "plated at a hundred milligrams", "said": []}]),
                         "'L' isn't in their words")
        self.assertEqual(memory.why_not("Used 5 uM picloram.", [1], [{"heard": "we used five micromolar picloram", "said": []}]), "")


class Talking(unittest.TestCase):
    """The night's jobs give the box way while someone talks to Puck (talking.py)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-talking-")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "talking"
        patch = mock.patch.object(talking, "PATH", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_open_while_touched_and_over_once_old_or_cleared(self):
        self.assertFalse(talking.now())
        talking.touch()
        self.assertTrue(talking.now())
        self.assertFalse(talking.now(at=time.time() + talking.FRESH_S + 1), "a server gone says nothing more")
        talking.clear()
        self.assertFalse(talking.now())
        talking.clear()   # (twice: nothing there)

    def test_a_watch_looks_now_and_then_and_gives_way(self):
        clock = [0.0]
        watch = talking.Watch(looks=lambda: clock[0])
        watch.check()
        talking.touch()
        clock[0] = 0.1
        watch.check()   # (looked a moment ago: not again yet)
        clock[0] = 1.0
        with self.assertRaises(talking.GaveWay):
            watch.check()
        self.assertFalse(isinstance(talking.GaveWay(), RuntimeError), "the handlers of a failed question must not catch it")

    def test_an_answer_read_as_it_comes_stops_when_someone_talks(self):
        from puck_server.skills import _draft
        lines_sent, closed, talks_at = [], threading.Event(), []

        class Stream(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for i in range(40):
                        piece = json.dumps({"message": {"content": f"w{i} "}, "done": False}) + "\n"
                        self.wfile.write(piece.encode())
                        self.wfile.flush()
                        lines_sent.append(i)
                        if i in talks_at:
                            talking.touch()
                        time.sleep(0.05)
                    self.wfile.write((json.dumps({"message": {"content": ""}, "done": True}) + "\n").encode())
                except OSError:
                    closed.set()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Stream)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        settings = types.SimpleNamespace(model_api="ollama", tiiny_url=f"http://127.0.0.1:{server.server_port}",
                                         tiiny_model="m")
        self.assertEqual(_draft.ask_model(settings, [{"role": "user", "content": "x"}]),
                         "".join(f"w{i} " for i in range(40)), "read whole, nobody talking")
        lines_sent.clear()
        talks_at.append(8)
        with self.assertRaises(talking.GaveWay):
            _draft.ask_model(settings, [{"role": "user", "content": "x"}])
        self.assertLess(len(lines_sent), 35, "it stops within a moment of someone talking")
        talking.touch()
        with self.assertRaises(talking.GaveWay):   # (someone talking already: not asked at all)
            _draft.ask_model(settings, [{"role": "user", "content": "x"}])

    def test_an_answer_cut_off_is_no_answer(self):
        from puck_server.skills import _draft

        class Cut(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write((json.dumps({"message": {"content": "PATTERN: _ABOUT\nADD: wha"}, "done": False}) + "\n").encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Cut)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        settings = types.SimpleNamespace(model_api="ollama", tiiny_url=f"http://127.0.0.1:{server.server_port}", tiiny_model="m")
        with self.assertRaises(RuntimeError):
            _draft.ask_model(settings, [{"role": "user", "content": "x"}])

    def test_by_hand_it_waits_a_while_for_quiet(self):
        slept = []
        talking.touch()
        self.assertFalse(talking.wait_until_quiet(most_s=10, every_s=5, sleep=slept.append))
        self.assertEqual(slept, [5, 5])
        talking.clear()
        self.assertTrue(talking.wait_until_quiet(sleep=slept.append))


class NightFixes(unittest.TestCase):
    """A case the night's fix gave way on is asked again once the box is quiet, a run past its time stops at once, and
    the try tool waits a while for a quiet box. (Its own fixes folder and machines: _night makes its work folder in the
    fixes folder, and reads stand-down from the machines file: a review found the real ones in use.)"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-night-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"PUCK_FIXES": str(self.base / "fixes"),
                                             "PUCK_MACHINES": str(self.base / "machines.json")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_given_way_then_asked_again(self):
        tmp = types.SimpleNamespace(name=str(self.base))
        root = Path(tmp.name) / "server"
        (root / "tests").mkdir(parents=True)
        case = _night.Case("Which voice is that?", "voice_ask", "2026-12-20", "14:00")
        tries = []

        def draft(*a, **k):
            tries.append(1)
            if len(tries) == 1:
                raise talking.GaveWay("someone is talking to Puck")
            return "a fix"
        quiet = []
        with mock.patch.object(_night, "cases", lambda *a: [case]), mock.patch.object(_night, "still_open", lambda c: True), \
                mock.patch.object(_night, "for_heard", lambda *a: None), mock.patch.object(_night, "draft", draft), \
                mock.patch.object(_night, "_baseline", lambda *a: None), \
                mock.patch.object(memory, "_wait_for_quiet", lambda give_up=None: quiet.append(1)), \
                mock.patch.object(_night, "_past", lambda when: False):
            made = _night.run(root=root, notebook=Path(tmp.name), today=date(2026, 12, 21), settings=object(), ask=object())
        self.assertEqual((made, len(tries)), (["a fix"], 2))
        self.assertGreaterEqual(len(quiet), 2, "a quiet box waited for before each ask")

    def test_past_its_time_it_stops_and_waits_for_nothing(self):
        root = self.base / "server"
        (root / "tests").mkdir(parents=True)
        cases = [_night.Case(f"Which voice is that {i}?", "voice_ask", "2026-12-20", "14:00") for i in range(2)]
        quiet = []
        with mock.patch.object(_night, "cases", lambda *a: cases), mock.patch.object(_night, "still_open", lambda c: True), \
                mock.patch.object(_night, "for_heard", lambda *a: None), mock.patch.object(_night, "_baseline", lambda *a: None), \
                mock.patch.object(memory, "_wait_for_quiet", lambda give_up=None: quiet.append(1)), \
                mock.patch.object(_night, "_past", lambda when: True), \
                mock.patch.object(_night, "draft", lambda *a, **k: self.fail("nothing is drafted past the night")):
            self.assertEqual(_night.run(root=root, notebook=self.base, today=date(2026, 12, 21), settings=object(),
                                        ask=object()), [])
        self.assertEqual(len(quiet), 1, "one wait, then over: not one for each case left")

    def test_the_try_tool_waits_a_while_for_a_quiet_box(self):
        root = self.base / "server"
        (root / "tests").mkdir(parents=True)
        tries = []

        def draft(*a, **k):
            tries.append(1)
            if len(tries) == 1:
                raise talking.GaveWay("someone is talking to Puck")
            return "a fix"
        with mock.patch.object(_night, "draft", draft), mock.patch.object(_night, "_baseline", lambda *a: None), \
                mock.patch.object(talking, "wait_until_quiet", lambda *a, **k: True):
            self.assertEqual(_night.run_one(_night.Case("x", "about", "", ""), root=root, settings=object(), ask=object()),
                             "a fix")
        with mock.patch.object(_night, "draft", lambda *a, **k: (_ for _ in ()).throw(talking.GaveWay("talking"))), \
                mock.patch.object(_night, "_baseline", lambda *a: None), \
                mock.patch.object(talking, "wait_until_quiet", lambda *a, **k: False):
            self.assertIsNone(_night.run_one(_night.Case("x", "about", "", ""), root=root, settings=object(), ask=object()))


class RichLog(quick.Case):
    async def test_a_turn_left_open_for_the_rest_of_a_question_is_written_when_the_connection_goes(self):
        from puck_server import trace
        f = Fake()
        t = trace.Trace("02:00:00:00:01:09", "s")
        t.add("heard", text="tell me what your latest updates mean")
        f.session._trace = t
        await f.session.close()
        self.assertTrue(t.done, "finished: what there is of it is kept (a review)")


class Quiet(unittest.TestCase):
    def test_an_open_conversation_isnt_a_quiet_box(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-quiet-")
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "talking"
        slept = []
        with mock.patch.object(talking, "PATH", path), mock.patch.object(memory, "DATA_DIR", Path(tmp.name)), \
                mock.patch.object(memory.time, "sleep", lambda s: (slept.append(s), path.unlink(missing_ok=True))):
            talking.touch()
            memory._wait_for_quiet()
            self.assertEqual(slept, [60], "waited while the conversation was open, and went on once it wasn't")
            talking.touch()
            memory._wait_for_quiet(give_up=lambda: True)
        self.assertEqual(slept, [60], "and not at all once the night's time for it is over")


class FixScreen(quick.Case):
    """A fix said to be on the watch's screen is opened there, and one put in is said to be in."""

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-fixes-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "server"
        (self.root / "src" / "puck_server").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "src" / "puck_server" / "commands.py").write_text("WORDS = ['timer']\n")
        (self.root / "tests" / "test_learned.py").write_text("LEARNED = []\n")
        for patch in (mock.patch.dict(os.environ, {"PUCK_FIXES": str(base / "fixes"), "PUCK_MACHINES": str(base / "m.json")}),
                      mock.patch.object(fixes, "SERVER_ROOT", self.root)):
            patch.start()
            self.addCleanup(patch.stop)
        from puck_server import session
        patch = mock.patch.object(session, "_SHOWN_IN", set())
        patch.start()
        self.addCleanup(patch.stop)

    def drafted(self) -> fixes.Fix:
        fix = fixes.Fix(id=fixes.new_id(), made="2026-12-21T04:50:00", heard="Which voice is that?", meant="voice_ask",
                        does=fixes.does("voice_ask"), day="2026-12-20", at="14:02", model="tiiny/Qwen",
                        pattern="_VOICE_ASK", alternative="which voice is that", code=fixes.code_hash(self.root),
                        checks={"said": "all of my tests pass with it"})
        fixes.keep_files(fix, {"src/puck_server/commands.py": b"WORDS = ['timer']\n", "tests/test_learned.py": b"LEARNED = []\n"},
                         {"src/puck_server/commands.py": b"WORDS = ['timer', 'voice']\n",
                          "tests/test_learned.py": b"LEARNED = [('Which voice is that?', 'voice_ask')]\n"})
        fixes.save(fix)
        return fix

    def session(self):
        f = Fake()
        f.session.own_key = True
        return f.session

    def sent(self, s, kind):
        return [o for _, k, o in s.ws.sent if k == "json" and o.get("type") == kind]

    async def test_asked_what_is_waiting_the_watch_opens_it_and_the_conversation_stays(self):
        self.drafted()
        s = self.session()
        said = [str(x) async for x in s._fixes(commands.Command("fix_list"))]
        self.assertEqual(said[-1], "Approve or decline it on this watch's screen.")
        shown = self.sent(s, "fixes")[-1]
        self.assertTrue(shown.get("open"), shown)
        self.assertGreater(s._fix_view_until, time.monotonic() + 60, "held while it is read")
        await s._fixes_to_watch()
        self.assertNotIn("open", self.sent(s, "fixes")[-1], "only when Puck has just said so")

    async def test_nothing_waiting_nothing_opened(self):
        s = self.session()
        await s._fixes_to_watch(open_it=True)
        self.assertNotIn("open", self.sent(s, "fixes")[-1])
        self.assertEqual(s._fix_view_until, 0.0)

    async def test_a_fix_put_in_is_said_on_the_screen_once(self):
        fix = self.drafted()
        fix.state, fix.shipped = "shipped", "2026-12-21T10:39:39"
        fixes.save(fix)
        s = self.session()
        await s._fixes_in_to_watch()
        notes = self.sent(s, "fix")
        self.assertEqual([(n["id"], n["state"]) for n in notes], [(fix.id, "in")])
        self.assertEqual(notes[0]["said"], "The fix is in: I understand \u201cWhich voice is that?\u201d now.")
        again = self.session()
        await again._fixes_in_to_watch()
        self.assertEqual(self.sent(again, "fix"), [], "once")
        self.assertEqual(fixes.get(fix.id).told_done, False, "still said aloud, after the next answer")

    async def test_one_still_being_put_in_counts_once_this_run_is_the_one_with_it(self):
        fix = self.drafted()
        fix.state = "shipping"
        fixes.save(fix)
        fixes.active_file().parent.mkdir(parents=True, exist_ok=True)
        fixes.active_file().write_text(json.dumps({"id": fix.id, "action": "ship", "pid": os.getpid() + 1,
                                                   "boot": fixes._boot()}))
        self.assertEqual(fixes.in_now(), [], "its files aren't in yet: never said to be")
        (self.root / "src" / "puck_server" / "commands.py").write_text("WORDS = ['timer', 'voice']\n")
        (self.root / "tests" / "test_learned.py").write_text("LEARNED = [('Which voice is that?', 'voice_ask')]\n")
        self.assertEqual([f.id for f in fixes.in_now()], [fix.id])
        fixes.active_file().write_text(json.dumps({"id": fix.id, "action": "ship", "pid": os.getpid(),
                                                   "boot": fixes._boot()}))
        self.assertEqual(fixes.in_now(), [], "this run put it in: the next one has it")


class TheNightReadsTheReview(unittest.TestCase):
    def test_a_rewording_understood_is_a_case_for_the_night(self):
        from test_review import SECOND_LOOK, the_day
        from puck_server import review
        text = review.render(the_day(SECOND_LOOK))
        drafted = text.split("## Drafted fixes", 1)[1]
        self.assertIn('    ("What Wi Fi are you on?", "about_net"),', drafted)
        self.assertNotIn('("Tim the screen.', drafted, "a mishearing is never taught")
        self.assertNotIn('("Be more blunt.', drafted, "an offer nobody took up says nothing of what was meant")
        tmp = tempfile.TemporaryDirectory(prefix="puck-review-")
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / review.FOLDER
        folder.mkdir(parents=True)
        (folder / "2026-12-20.md").write_text(text, encoding="utf-8")
        found = [(c.heard, c.meant) for c in _night.cases(Path(tmp.name), date(2026, 12, 21))]
        self.assertIn(("What Wi Fi are you on?", "about_net"), found)


if __name__ == "__main__":
    unittest.main()
