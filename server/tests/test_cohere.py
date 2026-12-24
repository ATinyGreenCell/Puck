"""Hearing with Cohere on the graphics card and Parakeet beside it (cohere.py), with a stand-in for the
process: whatever it does, Puck hears, at worst with Parakeet alone."""

import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import card, cohere, commands, health, labwords, speech
from puck_server.cohere import CohereSTT
from puck_server.labwords import with_lab_words

SECOND = np.zeros(16000, np.float32)
FAKE = """
import json, struct, sys, time, os
def say(m):
    d = m if isinstance(m, bytes) else json.dumps(m).encode()
    sys.stdout.buffer.write(struct.pack("<I", len(d)) + d); sys.stdout.buffer.flush()
%s
while len(h := sys.stdin.buffer.read(4)) == 4:
    n = struct.unpack("<I", h)[0]; a = sys.stdin.buffer.read(4 * n)
    %s
"""
READY = 'say({"ready": "a test"})'


class Parakeet:
    def __init__(self, text="what's on parakeet", plain=None):
        self.text, self.plain = text, plain   # plain: what it hears without the list of lab words

    def listening(self, audio):
        return self.text

    def checked(self, audio, heard):
        return heard if self.plain is None else self.plain

    def transcribe(self, audio, keep_all=False):
        return speech._filtered(self.checked(audio, self.listening(audio)), keep_all)


class Hearing(unittest.TestCase):
    def hear(self, answer, start=READY, parakeet="what parakeet heard", wait=True, plain=None):
        stt = CohereSTT(Parakeet(parakeet, plain), [sys.executable, "-c", FAKE % (start, answer)])
        self.addCleanup(stt.close)
        if wait:
            self.until(lambda: stt.worker is not None)
        return stt

    def until(self, what, limit=10):
        end = time.monotonic() + limit
        while not what():
            self.assertLess(time.monotonic(), end, "it never happened")
            time.sleep(0.01)

    def setUp(self):
        self.enterContext(mock.patch.object(card, "RETRY_S", (0.05,)))
        self.enterContext(mock.patch.object(cohere, "LATE_S", 0.5))

    def test_cohere_is_what_counts(self):
        stt = self.hear('say({"text": "Samples %d" % n})')
        self.assertIsNone(stt.trouble)
        self.assertEqual(stt.transcribe(SECOND), "Samples 16000")
        self.assertEqual(stt.transcribe(SECOND[:800]), "Samples 800")

    def test_the_audio_arrives_as_it_was(self):
        stt = self.hear('say({"text": " ".join("%.2f" % x for x in struct.unpack("<%df" % n, a))})')
        self.assertEqual(stt.transcribe(np.array([0.5, -0.25, 1.0])), "0.50 -0.25 1.00")   # float64 too

    def test_while_it_loads_parakeet_hears(self):
        stt = self.hear('say({"text": "cohere"})', start="time.sleep(0.6)\n" + READY, wait=False)
        self.assertEqual(stt.transcribe(SECOND), "what parakeet heard")
        self.assertTrue(stt.trouble)
        self.until(lambda: stt.worker is not None)
        self.assertEqual(stt.transcribe(SECOND), "cohere")

    def test_whatever_goes_wrong_parakeet_hears_and_cohere_comes_back(self):
        # the first process misbehaves; the next one is fine
        for wrong in ('os._exit(3)', 'say({"error": "CUDA out of memory"}); break', 'time.sleep(60)',
                      'say(b"not json")', 'say(b"[1]")', 'say({"text": 5})', 'say({})',
                      'sys.stdout.buffer.write(b"\\xff" * 8); sys.stdout.buffer.flush()'):
            with self.subTest(wrong):
                stt = self.hear(wrong)
                first = stt.worker
                stt.command = [sys.executable, "-c", FAKE % (READY, 'say({"text": "back again"})')]
                t = time.monotonic()
                self.assertEqual(stt.transcribe(SECOND), "what parakeet heard")
                self.assertLess(time.monotonic() - t, 10)   # (not the minute that one of them takes)
                self.until(lambda: first.proc.poll() is not None)   # the old one goes, before the next
                self.until(lambda: stt.worker is not None)
                self.assertEqual(stt.transcribe(SECOND), "back again")
                self.assertIsNone(stt.trouble)
                stt.close()

    def test_one_that_never_starts_is_tried_again(self):
        for start in ('say({"error": "no graphics card to run on"}); sys.exit()', "sys.exit(1)"):
            stt = self.hear("pass", start=start, wait=False)
            self.until(lambda: stt._failures >= 3)
            self.assertEqual(stt.transcribe(SECOND), "what parakeet heard")
            self.assertTrue(stt.trouble)
            stt.close()
        stt = CohereSTT(Parakeet(), ["/no/such/program"])
        self.addCleanup(stt.close)
        self.until(lambda: stt._failures >= 2)

    def test_closing_ends_the_process(self):
        stt = self.hear('say({"text": "x"})')
        proc = stt.worker.proc
        stt.close()
        self.assertIsNotNone(proc.poll())
        self.assertEqual(stt.transcribe(SECOND), "what parakeet heard")

    def test_nothing_said(self):
        stt = self.hear('say({"text": ""})', parakeet="carbenicillin carbenicillin")
        self.assertEqual(stt.transcribe(SECOND), "")   # Parakeet's lab words in background talk don't count
        self.assertEqual(stt.transcribe(SECOND, keep_all=True), "carbenicillin carbenicillin")   # a training clip
        stt = self.hear('say({"text": "Thank you."})')
        self.assertEqual(stt.transcribe(SECOND), "")
        self.assertEqual(stt.transcribe(SECOND, keep_all=True), "Thank you.")

    def test_health_says_so(self):
        good = {"microphone": {"ok": True}, "wake_word": {"running": True}}
        ctx = types.SimpleNamespace(brain=object(), voice_ready=True, voice_error=None,
                                    stt=types.SimpleNamespace(trouble="no graphics card to run on"))
        self.assertIn("Parakeet", " ".join(health.faults(good, health.server_checks(ctx))))
        ctx.stt.trouble = None
        self.assertEqual(health.faults(good, health.server_checks(ctx)), [])
        ctx.stt = object()   # Parakeet or Whisper, chosen: nothing is wrong
        self.assertEqual(health.faults(good, health.server_checks(ctx)), [])

    def test_a_recognizer_that_leaves_english_is_not_believed(self):
        """68 s of plain English about chemicals came back as Romanian, then Cyrillic, then 400 invalid
        characters. Parakeet, which knows only English, had the first sentence right (2026-12-17)."""
        drifted = ("So, prima kese cianfokut, \u015bciun modelan karep\u0142atis prim kuvuntu magnesium sulfate, "
                   "deja \u015bci\u010de greutate de magnesium")
        stt = self.hear('say({"text": %r})' % drifted, parakeet="I am downloading all chemicals in existence")
        with self.assertLogs("puck_server.cohere", "WARNING"):
            self.assertEqual(stt.transcribe(SECOND), "I am downloading all chemicals in existence")
        stt = self.hear('say({"text": "all good. \ufffd"})', parakeet="all good")
        with self.assertLogs("puck_server.cohere", "WARNING"):
            self.assertEqual(stt.transcribe(SECOND), "all good")

    def test_where_parakeet_is_the_answer_its_lab_words_are_checked(self):
        """It listens for them, and wrote "Salmonella." for "Sure.", "Start." and "Skip.": beside Cohere that is never
        believed, but the moment Cohere was late or gone it was the answer."""
        for answer in ("os._exit(3)", 'say({"text": "\ufffd\ufffd"})'):
            stt = self.hear(answer, parakeet="Salmonella. Salmonella.", plain="Skip.")
            with self.assertLogs("puck_server", "WARNING"):
                self.assertEqual(stt.transcribe(SECOND), "Skip.", answer)
        stt = self.hear('say({"text": ""})', parakeet="Salmonella.", plain="Sure.")
        self.assertEqual(stt.transcribe(SECOND, keep_all=True), "Sure.")
        self.assertEqual(stt.transcribe(SECOND), "")

    def test_but_english_with_the_marks_a_bench_uses_is(self):
        """A bench writes \u212b, \u221220 \u00b0C, 37\u2103, mg L\u207b\u00b9, 100 \u03a9 and Falcon\u2122, and every one of those was thrown
        away as "not English" by a check that looked at characters instead of alphabets (2026-12-17 audit)."""
        for said in ("Add 50 \u00b5g/mL at 25 \u00b0C.", "The \u03b1 and \u03b2 subunits.", "Caf\u00e9, na\u00efve, \u00c5ngstr\u00f6m.",
                     "Gelrite 2.5 g/L \u2014 fine.", "A 3 \u212b sieve and a 4 \u212b sieve.",
                     "Put it in the \u221220 \u00b0C freezer, not the \u221280 \u00b0C one.",
                     "Store at 4\u2103 then incubate at 37\u2103.", "Use the Falcon\u2122 and Eppendorf\u2122 tubes.",
                     "The probe reads 50 \u2126 and the other 100 \u2126.", "The dose was 50 mg L\u207b\u00b9 and the stock 500 mg L\u207b\u00b9."):
            stt = self.hear('say({"text": %r})' % said, parakeet="not this")
            self.assertEqual(stt.transcribe(SECOND), said, said)

    def test_where_it_is_not_installed_it_is_parakeet(self):
        with mock.patch.object(cohere, "PYTHON", Path("/no/such/python")), \
                mock.patch.object(speech, "ParakeetSTT", return_value="parakeet") as made, \
                self.assertLogs("puck_server.speech", "WARNING"):
            self.assertEqual(speech.make_stt("cohere"), "parakeet")
        made.assert_called_once_with()


class LabWords(unittest.TestCase):
    LAB = {labwords.flat(w) for w in speech.lab_words()} - {"puck"}

    def mix(self, heard, parakeet):
        return with_lab_words(heard, parakeet, self.LAB)

    def test_a_lab_word_both_heard_is_spelled_from_the_list(self):
        self.assertEqual(self.mix("How long can I keep carbenacillin?", "how long can I keep carbenicillin"),
                         "How long can I keep carbenicillin")
        self.assertEqual(self.mix("Is canna mycin light sensitive?", "Is kanamycin light sensitive?"),
                         "Is kanamycin light sensitive?")
        # As the two once wrote it: the second one was right, and "calli" was not on the list
        self.assertEqual(self.mix("What's the latest on transforming Cali in order to get stable lines?",
                                  "What's the latest on transforming Calli in order to get stable lines?"),
                         "What's the latest on transforming Calli in order to get stable lines?")
        self.assertEqual(self.mix("Cali is a city in Colombia.", "Kelly is a city in Colombia."), "Cali is a city in Colombia.")

    def test_a_word_that_only_begins_like_a_short_lab_word_is_not_one(self):
        """Found in review: with "calli" on the list, "calling" was a lab word, and so was "Callie"."""
        for heard, parakeet in (("We are culling the seedlings today.", "We are calling the seedlings today."),
                                ("I'm killing the cells now.", "I'm calling the cells now."),
                                ("Cooling the agar first.", "Calling the agar first."),
                                ("The colony count was low.", "The Callie count was low.")):
            self.assertEqual(self.mix(heard, parakeet), heard)
        for word, lab in (("calli", True), ("Calli", True), ("calling", False), ("Callie", False), ("calligraphy", False),
                          ("lysogens", True), ("holins", True), ("lysogeny", True), ("EcoRI-HF", True),
                          ("HEPES-buffered", True), ("kanamycin-resistant", True), ("pipestone", False),
                          ("well-known", False), ("self-calling", False)):
            self.assertEqual(labwords.is_lab(word, self.LAB), lab, word)

    def test_a_lab_word_only_parakeet_heard_is_not_believed(self):
        for heard, parakeet in (("Flashlight off.", "Salmonella."), ("Stop listening.", "Staphylococcus."),
                                ("Set volume back to 55%.", "So volume bacteriophage."), ("", "Polymyxin."),
                                ("I've got some glue sticks.", "Carbenicillin sticks."), ("Hey, Buck.", "HEPES")):
            self.assertEqual(self.mix(heard, parakeet), heard)

    def test_the_rest_stays_coheres(self):
        self.assertEqual(self.mix("What time is it in Paris, France?", "What time is it in Paris, friends?"),
                         "What time is it in Paris, France?")
        self.assertEqual(self.mix("Is ampicillin stable?", ""), "Is ampicillin stable?")

    def test_the_brains_name(self):
        for said, right in (("How does QN4 compare to QN3.6?", "How does Qwen 4 compare to Qwen 3.6?"),
                            ("the features of QWEM4", "the features of Qwen 4"), ("Is Quen 4 better?", "Is Qwen 4 better?"),
                            ("the Queen 4 times", "the Queen 4 times"), ("Q4 results", "Q4 results")):
            self.assertEqual(speech.fix_lab_terms(said), right)


class ParakeetByItself(unittest.TestCase):
    """What most people hear with, who have no graphics card. Every pair here is what it really wrote, listening for the
    lab words and without them, of a sentence spoken by a synthetic voice (2026-12-22)."""

    def heard(self, listening, plain):
        """What comes of it, and how often the recording was heard."""
        stt, times = speech.ParakeetSTT.__new__(speech.ParakeetSTT), []
        stt.listen_for, stt.lab = "Salmonella/kanamycin", LabWords.LAB
        stt.recognizer = types.SimpleNamespace(
            create_stream=lambda listen_for="": types.SimpleNamespace(
                accept_waveform=lambda rate, audio: None,
                result=types.SimpleNamespace(text=listening if listen_for else plain)),
            decode_stream=times.append)
        return stt.transcribe(SECOND), len(times)

    def test_a_lab_word_nobody_said_is_not_heard(self):
        for listening, plain in (("Salmonella.", "Sure."), ("Salmonella. Salmonella.", "Storative."),
                                 ("Salmonella. Salmonella. Skip.", "Skip."), ("Streptomycin Staphylococcus.", "Stop."),
                                 ("Salmonella. Salmonella. Salmonella.", "Smaller."), ("Salmonella.", "Set it."),
                                 ("Salmonella. Salmonella. Salmonella.", "Sunday."), ("Salmonella.", "Something.")):
            self.assertEqual(self.heard(listening, plain), (plain, 2))

    def test_but_one_that_was_said_is(self):
        for listening, plain in (("Add gentamicin to the plates.", "Add gentamison to the plates."),
                                 ("Do I need rifampicin for this strain?", "Do I need rifimpicin for this strain?"),
                                 ("Add EDTA to the buffer.", "Add Ed2 to the buffer."),
                                 ("Add rifampicin to the plates.", "Add riff and piss into the plates."),
                                 ("Is EcoRI in the freezer?", "Iziko Rai in the freezer."),
                                 ("How much MOPS is left?", "How much marks is left?"),
                                 ("Kanamycin.", "Canamicin."),
                                 ("Salmonella.", "Salmonella.")):
            self.assertEqual(self.heard(listening, plain), (listening, 2))

    def test_one_said_and_one_not(self):
        self.assertEqual(self.heard("Salmonella. Add kanamycin to the plates.", "Some. Add canamisin to the plates."),
                         ("Some. Add kanamycin to the plates.", 2))

    def test_and_without_one_it_is_heard_once(self):
        self.assertEqual(self.heard("Set a timer for five minutes.", "not asked"), ("Set a timer for five minutes.", 1))

    def test_nor_is_noise_a_lab_word(self):
        self.assertEqual(self.heard("Streptomyces.", ""), ("", 2))
        self.assertEqual(self.heard("Salmonella.", "Um."), ("", 2))


class AsCohereWritesIt(unittest.TestCase):
    def test_percent_signs(self):
        for text in ("Slow down 10%.", "Slow down ten percent.", "Slow down 10 %."):
            cmd = commands.parse(text)
            self.assertEqual((cmd.kind, cmd.level), ("voice_speed", -0.1), text)
        self.assertEqual(commands.parse("Volume to 55%.").level, 55)

    def test_where_i_live(self):
        self.assertEqual(commands.parse("Use the IP address to look up where I live.").kind, "location")


if __name__ == "__main__":
    unittest.main()
