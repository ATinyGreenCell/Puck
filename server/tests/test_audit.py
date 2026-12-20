"""What the adversarial audit of 2026-12-13 found, pinned so it stays fixed. One test per finding
(or a few close ones), named for what must hold."""

import asyncio
import hashlib
import hmac
import json
import math
import random
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path

import numpy as np

from puck_server import app as app_mod
from puck_server import commands, personality, review, session as session_mod, voices
from puck_server.brain import Conversation
from puck_server.personality import Personality
from puck_server.speech import TextToSpeech

import test_brain
from test_away import KEY, OTHER_KEY, PUCK, new_away
from test_brain import chunk
from test_review import A_DAY, journal, rec
from test_updates import ReleaseDir, make_ctx
from test_voices import KOKORO, book

NEW_ELF = "e" * 64


class AwayPairing(unittest.TestCase):
    """A stranger who once saw the code on the puck's screen could make a key that showed it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.away = new_away(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_code_is_keyed_with_the_servers_secret(self):
        code = self.away.code_for(PUCK, KEY)
        self.assertNotEqual(code, hashlib.sha256(bytes.fromhex(KEY)).hexdigest()[:6].upper(), "not a plain hash")
        with tempfile.TemporaryDirectory() as other:
            self.assertNotEqual(new_away(Path(other)).code_for(PUCK, KEY), code, "another secret, another code")

    def test_no_code_for_a_request_that_isnt_kept_and_one_address_keeps_few(self):
        for i in range(app_mod.away_mod.PENDING_PER_SOURCE):
            self.away.check_key(f"02:00:00:00:00:{i:02x}", f"{i + 1:064x}", "203.0.113.9")
        self.away.check_key("02:00:00:00:01:00", "ab" * 32, "203.0.113.9")
        self.assertIsNone(self.away.pending_code("02:00:00:00:01:00", "ab" * 32), "past this address's share")
        self.away.check_key(PUCK, KEY, "198.51.100.7")
        self.assertEqual(self.away.pending_code(PUCK, KEY), self.away.code_for(PUCK, KEY))
        request = types.SimpleNamespace(headers={"X-Puck-Key": "ab" * 32, "X-Forwarded-For": "203.0.113.9"},
                                        remote="127.0.0.1")
        refused = app_mod._away_refusal(request, self.away, "02:00:00:00:01:00")
        self.assertEqual((refused.status, json.loads(refused.body)), (429, {"error": "pairing busy"}))

    def test_a_paired_puck_keeps_its_key_unless_replaced(self):
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))
        self.away.check_key(PUCK, OTHER_KEY)
        with self.assertRaisesRegex(ValueError, "already paired"):
            self.away.approve(self.away.code_for(PUCK, OTHER_KEY))
        self.assertEqual(self.away.key_for(PUCK), KEY)

    def test_lan_replies_are_signed_with_the_pucks_own_key(self):
        body = b'{"websocket": {"url": "ws://x"}}'
        self.assertIsNone(self.away.sign_lan(PUCK, body), "not paired: nothing to sign with")
        self.away.check_key(PUCK, KEY)
        self.away.approve(self.away.code_for(PUCK, KEY))
        self.assertEqual(self.away.sign_lan(PUCK, body),
                         hmac.new(bytes.fromhex(KEY), body, hashlib.sha256).hexdigest())

    def test_a_wifi_box_says_how_new_it_is(self):
        first = self.away.payload()["seq"]
        self.away.set_network("Lab", "secret-pass")
        self.assertGreaterEqual(self.away.payload()["seq"], first)
        self.assertGreater(self.away.payload()["seq"], 0)

    def test_debug_is_never_reached_through_a_proxy(self):
        for proxy in ({"X-Forwarded-For": "1.2.3.4"}, {"Forwarded": "for=1.2.3.4"}, {"Tailscale-User-Login": "x"}):
            request = types.SimpleNamespace(remote="127.0.0.1",
                                            headers={"X-Puck-Debug": "1", "Host": "127.0.0.1:8000", **proxy})
            with self.subTest(proxy), self.assertRaises(app_mod.web.HTTPForbidden):
                app_mod._require_local_debug(request)

    def test_codes_stay_out_of_the_notebook(self):
        d = review.assemble(list(review.parse_json_lines(journal([
            rec("12:00:00", "pairing request from 02:00:00:00:00:0b (code 9A0B2D, via 1.2.3.4)", level="WARNING",
                logger="puck.away")]))), date(2026, 12, 13))
        self.assertNotIn("9A0B2D", json.dumps([v[1] for v in d.warnings.values()]))


class Downloads(unittest.TestCase):
    def test_fetching_a_link_again_is_not_another_install(self):
        release = ReleaseDir()   # (it saves devices.json: this wrote over the real one)
        self.addCleanup(release.close)
        ctx = make_ctx({PUCK: {"elf_sha256": "o" * 64, "board": "puck"}})
        ctx.note_app_sent(None, NEW_ELF, PUCK)
        ctx.note_app_sent(None, NEW_ELF, PUCK)  # someone else with the link, or a second fetch
        self.assertEqual(ctx.devices[PUCK]["offer"]["tries"], 1)
        ctx.devices[PUCK]["offer"]["again"] = True  # it checked in on the old build and was offered again
        ctx.note_app_sent(None, NEW_ELF, PUCK)
        self.assertEqual(ctx.devices[PUCK]["offer"]["tries"], 2, "a real retry still counts")


class Saying(unittest.TestCase):
    def kind(self, text):
        cmd = commands.parse(text)
        return cmd.kind if cmd else None

    def test_timers_hear_their_questions_and_only_theirs(self):
        for text in ("How much time's left?", "How long's left?", "How much time does the PCR have left?",
                     "How long's left on the PCR?", "How long until the PCR is done?"):
            with self.subTest(text):
                self.assertEqual(self.kind(text), "timer_query")
        for text in ("How long until colonies appear?", "How long before the agar sets?", "How much ethanol is left?"):
            with self.subTest(text):
                self.assertIsNone(self.kind(text))

    def test_the_time_of_something_is_a_search(self):
        self.assertEqual(self.kind("Look up the time of sunset in Boston."), "lookup")
        self.assertEqual(self.kind("Look up the time for boiling eggs."), "lookup")
        self.assertEqual(self.kind("Look up the time zone for Paris Van."), "time", "a clock, never a page's")
        self.assertEqual(commands.parse("What time is it in Vancouver, Canada?").kind, "time")

    def test_idioms_never_wipe_the_memory(self):
        for text in ("Forget what I said.", "Delete all of it.", "Clean slate.", "New session.", "Flush everything."):
            with self.subTest(text):
                self.assertNotEqual(self.kind(text), "forget")
        for text in ("Clear memory.", "Forget everything we talked about.", "Clear the conversation history."):
            with self.subTest(text):
                self.assertEqual(self.kind(text), "forget")

    def test_one_word_answers_change_nothing(self):
        for text in ("Red.", "Night.", "The red light.", "White light.", "Nicer.", "More serious.", "Funnier.",
                     "What are the settings?", "What's the context?", "What device is this?", "What software is that?"):
            with self.subTest(text):
                self.assertIsNone(self.kind(text))
        self.assertEqual(self.kind("Set the screen to 40 percent."), "screen_brightness")

    def test_a_voice_change_keeps_what_was_said_after_it(self):
        cmd = commands.parse("Change your voice to TARS and set a timer for five minutes.")
        self.assertEqual((cmd.kind, cmd.label, cmd.then.kind, cmd.then.seconds), ("voice_set", "TARS", "timer_set", 300))
        for text in ("Change your voice to normal.", "Change your voice back.", "Switch your voice back to the default."):
            with self.subTest(text):
                self.assertEqual((commands.parse(text).kind, commands.parse(text).label), ("voice_set", "default"))
        self.assertEqual(commands.parse("Speaking speed 3.5.").level, 350)


class Voices(unittest.TestCase):
    def test_names_mean_what_they_say(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = book(tmp)
            self.assertIsNone(b.find("tars two"), "not TARS: a word that means something isn't dropped")
            b.put(voices.make("tars two", "am_onyx", known=KOKORO))
            self.assertEqual(b.find("tars 2").name, "tars two")
            for taken in ("chase", "normal", "old"):
                with self.subTest(taken), self.assertRaisesRegex(ValueError, "taken"):
                    b.put(voices.make(taken, "am_onyx", known=KOKORO))
            self.assertIsNone(b.find("x " * 5000), "a huge name is cut short, not searched for minutes")

    def test_bad_numbers_and_files_never_take_voices_down(self):
        for mix in ({"am_onyx": 10 ** 400}, {"am_onyx": float("nan")}, {"am_onyx": float("inf")}):
            with self.subTest(mix), self.assertRaises(ValueError):
                voices.make("x", mix, known=KOKORO)
        with self.assertRaises(ValueError):
            voices.make("x", "am_onyx", speed=10 ** 400, known=KOKORO)
        for bad in ({"speed": [1]}, {"voices": "x"}, "[" * 5000):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(bad):
                (Path(tmp) / "voices.json").write_text(bad if isinstance(bad, str) else json.dumps(bad))
                self.assertEqual(book(tmp).now().name, "default")
                self.assertTrue((Path(tmp) / "voices.broken.json").exists(), "set aside, so it doesn't recur")

    def test_a_pace_change_needs_no_new_measurement(self):
        class Counting:
            calls = 0

            def get_voice_style(self, name):
                return np.full(4, 0.2, np.float32)

            def create(self, text, voice, speed, lang):
                Counting.calls += 1
                return 0.2 * np.sin(np.arange(int(2400 / speed))), 24000

        tts = TextToSpeech.__new__(TextToSpeech)
        tts.kokoro, tts.voice, tts.speed = Counting(), "af_heart", 1.05
        tts._active, tts._gains, tts._level_target = None, {}, None
        tts.use(voices.make("v", {"am_onyx": 1, "bm_george": 1}, speed=0.7, known=KOKORO))
        before = Counting.calls
        tts.use(voices.make("v", {"am_onyx": 1, "bm_george": 1}, speed=0.9, known=KOKORO))
        self.assertEqual(Counting.calls, before, "talk slower: no synthesis on the voice's thread")


class Personalities(unittest.TestCase):
    def test_a_bad_file_never_stops_the_server(self):
        for bad in ('{"humor": ' + "9" * 400 + "}", "[" * 5000, '{"honesty": "x"}'):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(bad[:20]):
                (Path(tmp) / "p.json").write_text(bad)
                p = Personality.load(Path(tmp) / "p.json")
                self.assertIn(p.humor, range(0, 101))

    def test_honesty_never_buys_a_guess_and_humor_spares_hazards(self):
        p = Personality(humor=100, honesty=100)
        self.assertIn("If you're unsure, still say so.", p.manner())
        self.assertNotIn("hedge", p.manner())
        self.assertIn("never about hazards", p.manner())

    def test_no_quip_after_a_question_a_nothing_or_a_setting(self):
        self.assertTrue(personality.failed("Nothing to save."))
        self.assertTrue(personality.failed("Which one: run the gel, or pour the gel?"))
        self.assertIsNone(personality.quip_kind("volume", level=10, change=False))
        self.assertEqual(personality.quip_kind("volume", level=15, change=True), "louder")


class Remembering(unittest.IsolatedAsyncioTestCase):
    async def test_a_notes_search_is_recorded_once(self):
        convo = Conversation()

        async def look_up_own(c, question, query):
            c.messages.append({"role": "user", "content": question, "query": query, "found": "pages"})
            c.messages.append({"role": "assistant", "content": "It's in your notes."})
            yield "It's in your notes."

        s = session_mod.Session.__new__(session_mod.Session)
        s.ctx = types.SimpleNamespace(brain=types.SimpleNamespace(look_up_own=look_up_own),
                                      save_conversation=lambda device: None)
        s.conversation, s._utterance, s.device_id = convo, "Search my notes for lettuce.", "d"
        cmd = commands.parse("Search my notes for lettuce.")
        said = [line async for line in s._recorded(s.run_command(cmd), [])]
        if cmd.kind not in ("note_end", "forget", "lookup_own"):
            s._remember_turn("Search my notes for lettuce.", said)
        self.assertEqual(len(convo.messages), 2, "once, with its pages")
        self.assertTrue(convo.shows_pages(), "so the next 'go on' still has them")

    async def test_the_ring_is_renewed_while_the_memory_stays_full(self):
        sent = []
        s = session_mod.Session.__new__(session_mod.Session)
        s.ctx = types.SimpleNamespace(settings=types.SimpleNamespace(memory_ring=True))
        s.conversation = Conversation()
        s.conversation.messages = [{"role": "user", "content": "x" * 400}, {"role": "assistant", "content": "y"}] * 40
        s._memory_shown = None

        async def call_device_tool(name, args, wait_s=0.0):
            sent.append(args)

        s.call_device_tool = call_device_tool
        await s._show_memory()
        # A turn two minutes later: the same 100 percent, a deadline two minutes later. (Shown as
        # if the one sent before were two minutes earlier.)
        s._memory_shown = (s._memory_shown[0], s._memory_shown[1] - 4)
        await s._show_memory()
        self.assertEqual(len(sent), 2, "...sent again")


class Answering(test_brain.Brain):
    for _name in [n for n in dir(test_brain.Brain) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def test_no_more_after_a_complete_answer(self):
        self.bridge.lines = [chunk("Your gel is smiling, because the middle runs hot. "), chunk("Lower the voltage. "),
                             chunk("Fresh buffer helps. "), chunk("I hope that helps! "), chunk("", True, "stop")]
        said = await self.ask("Why is my gel smiling?")
        self.assertNotIn(test_brain.MORE, said)

    async def test_more_when_more_really_follows(self):
        self.bridge.lines = [chunk(f"Reason {i} is heat. ") for i in range(6)] + [chunk("", True, "stop")]
        said = await self.ask("Why is my gel smiling?")
        self.assertEqual(said[-1], test_brain.MORE)


class Reviewing(unittest.TestCase):
    def day(self, records):
        return review.assemble(list(review.parse_json_lines(journal(records))), date(2026, 12, 13))

    def test_chatter_by_an_alarm_and_dictation_are_not_breakages(self):
        d = self.day([rec("12:00:00", f"puck {PUCK} connected from away (protocol v1)", logger="puck"),
                      rec("12:00:05", "heard 1.0s of speech at -40 dBFS: 'Oh that is my gel.'"),
                      rec("12:00:05", "alarm conversation: not a stop, ignored"),
                      rec("12:00:09", "heard 2.0s of speech at -40 dBFS: 'Ran the gel at 120 volts.'"),
                      rec("12:00:09", "dictation: 1 part(s) so far"),
                      rec("12:03:00", f"puck {PUCK} disconnected", logger="puck")])
        self.assertEqual([review.classify(t)[0] for t in d.turns], ["", ""])

    def test_an_old_connections_late_goodbye_cuts_nothing(self):
        d = self.day([rec("12:00:00", f"puck {PUCK} connected from away (protocol v1)", logger="puck"),
                      rec("12:00:30", f"puck {PUCK} connected from away (protocol v1)", logger="puck"),
                      rec("12:00:31", "heard 1.0s of speech at -40 dBFS: 'What time is it?'"),
                      rec("12:00:31", f"puck {PUCK} disconnected", logger="puck"),  # the dead one, late
                      rec("12:00:32", "say: It's noon."),
                      review_turn("12:00:33", 1.0)])
        self.assertEqual(review.classify(d.turns[0])[0], "")

    def test_good_answers_are_not_filed_as_questions_about_itself(self):
        for text in ("Could you check the net charge on this peptide?", "Have you made the buffer?",
                     "What volume of ethanol goes in the wash?", "What's a good screen for this mutant?"):
            t = review.Turn(at=datetime(2026, 12, 13, 12), heard=text, brain=True, said=["It's fine."])
            with self.subTest(text):
                self.assertEqual(review.classify(t)[0], "")

    def test_two_questions_alike_are_just_two_questions(self):
        a = review.Turn(at=datetime(2026, 12, 13, 12), heard="What's 5 times 7?", brain=True, said=["35."])
        b = review.Turn(at=datetime(2026, 12, 13, 12, 0, 5), heard="What's 6 times 7?", brain=True, said=["42."])
        review.mark_again([a, b])
        self.assertEqual(review.classify(a)[0], "")

    def test_warnings_in_a_turn_are_shown_and_a_search_that_got_through_did_not_fail(self):
        t = review.Turn(at=datetime(2026, 12, 13, 12), heard="Where's the gel box?", brain=True, said=["On the shelf."],
                        warnings=["couldn't save the utterance audio: No space left on device"])
        self.assertEqual(review.classify(t)[0], "warned")
        d = self.day([rec("12:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck"),
                      rec("12:00:01", "heard 1.0s of speech at -40 dBFS: 'Who discovered CRISPR?'"),
                      rec("12:00:02", "Exa couldn't search after 4.0s: timeout", level="WARNING", logger="puck_server.lookup"),
                      rec("12:00:03", "searched Parallel for 'crispr discovery': 5 pages in 1.00s (a.org)",
                          logger="puck_server.lookup"),
                      rec("12:00:04", "say: Doudna and Charpentier."), review_turn("12:00:05", 2.0)])
        self.assertFalse(d.turns[0].search_failed)


def review_turn(clock, wait):
    from test_review import turn_line
    return turn_line(clock, wait)


if __name__ == "__main__":
    unittest.main()
