"""Whispering (whisper.py): Puck's own whisper, hearing one, telling it from a voice, and whisper mode in a conversation.

The sound here is made up: a buzz with a mouth's resonances for a voice, and noise with the same ones for a whisper. What
real whispers do was measured with recordings of real people, which are not part of Puck: the numbers are in whisper.py."""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_audit_blind_asks import FastTalk  # noqa: E402
from test_commands import PuckWS  # noqa: E402
from test_realtime import Recorder  # noqa: E402

from puck_server import audio, bodies, claims, commands, handback, meant, notebook, routines, session, voiceprint, whisper  # noqa: E402
from puck_server.audio import IN_RATE, OUT_RATE, Endpointer  # noqa: E402
from puck_server.commands import Command  # noqa: E402

MOUTHS = ((730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410), (660, 1720, 2410))


def db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x, dtype=np.float64))) + 1e-9)


def at(x, dbfs):
    return (x * 10 ** ((dbfs - db(x)) / 20)).astype(np.float32)


def room(seconds, dbfs, rate=IN_RATE, seed=5):
    """What a room sounds like: noise, most of it low."""
    n = int(seconds * rate)
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    return at(np.fft.irfft(spectrum / np.sqrt(np.maximum(np.fft.rfftfreq(n, 1 / rate), 40)), n), dbfs)


def voice(seconds, pitch=120.0, rate=IN_RATE, seed=1):
    """Syllables, one behind the other, every third with an s in front of it."""
    rng, out = np.random.default_rng(seed), []
    while sum(map(len, out)) < seconds * rate:
        if len(out) % 5 == 4:
            hiss = np.diff(rng.standard_normal(int(0.08 * rate) + 1))
            out.append(hiss * np.hanning(len(hiss)) * 0.06)
        n, mouth = int(rng.uniform(0.14, 0.24) * rate), MOUTHS[rng.integers(len(MOUTHS))]
        t = np.arange(n) / rate
        falls = 2 * np.pi * np.cumsum(pitch * (1.03 - 0.06 * t / t[-1])) / rate
        tone = np.zeros(n)
        for k in range(1, int(min(4500, rate / 2 - 200) / pitch)):
            tone += sum(1 / (1 + ((k * pitch - f) / 90) ** 2) / (i + 1) for i, f in enumerate(mouth)) * np.sin(k * falls + k)
        out.append(tone * np.minimum(1, np.minimum(t, t[-1] - t) / 0.03) * 0.1)
        out.append(np.zeros(int(0.03 * rate)))
    return np.concatenate(out)[:int(seconds * rate)].astype(np.float32)


def soft(seconds, pitch=120.0, seed=1):
    """The same, whispered."""
    return whisper.whispered(voice(seconds, pitch, seed=seed), IN_RATE, seed=seed + 50)


def said_in(sound, noise_db, before=1.5, after=2.0, seed=9):
    y = room(before + len(sound) / IN_RATE + after, noise_db, seed=seed)
    s = int(before * IN_RATE)
    y[s:s + len(sound)] += sound
    return y


def int16(x):
    return np.clip(x * 32768, -32768, 32767).astype(np.int16)


class TheSound(unittest.TestCase):
    """What Puck says, whispered."""

    def test_there_is_no_tone_left(self):
        for pitch in (90, 120, 200, 260):
            x = voice(2.0, pitch, OUT_RATE)
            y = whisper.whispered(x, OUT_RATE)
            tone, level, _ = whisper.tones(x, OUT_RATE)
            self.assertGreater(np.mean(tone[level > 0.2 * level.max()] > whisper.A_TONE), 0.5, pitch)
            tone, level, _ = whisper.tones(y, OUT_RATE)
            self.assertLess(np.mean(tone[level > 0.2 * level.max()] > whisper.A_TONE), whisper.MOST, pitch)

    def test_it_is_as_long_and_the_mouth_is_the_same(self):
        x = voice(1.7, 130, OUT_RATE)
        y = whisper.whispered(x, OUT_RATE)
        self.assertEqual(len(y), len(x))

        def bands(z):   # (how loud it is over time, 400 to 4,000 Hz in five bands)
            f = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(z, 1200)[::600] * np.hanning(1200)))
            hz = np.fft.rfftfreq(1200, 1 / OUT_RATE)
            return np.log([f[:, (hz >= a) & (hz < b)].mean(axis=1) + 1e-4 for a, b in ((400, 800), (800, 1300), (1300, 1900), (1900, 2700), (2700, 4000))])
        for one, other in zip(bands(x), bands(y)):
            self.assertGreater(np.corrcoef(one, other)[0, 1], 0.7)

    def test_an_s_stays_what_it_was(self):
        hiss = np.diff(np.random.default_rng(2).standard_normal(OUT_RATE // 2 + 1)).astype(np.float32) * 0.05
        self.assertGreater(np.corrcoef(hiss, whisper.whispered(hiss, OUT_RATE))[0, 1], 0.95)

    def test_as_loud_as_it_is_told_to_be(self):
        for level in (-12, -22, -40):
            pcm = int16(at(voice(1.2, 110, OUT_RATE), level))
            out = whisper.spoken(pcm, -50.0)
            self.assertEqual((out.dtype, len(out)), (np.int16, len(pcm)))
            self.assertAlmostEqual(whisper.loudness(out / 32768, OUT_RATE), -50.0, delta=0.5)

    def test_a_silence_stays_one(self):
        for n in (0, 1, 300, 9600):
            out = whisper.spoken(np.zeros(n, np.int16), -50.0)
            self.assertEqual((len(out), int(np.abs(out).sum())), (n, 0))
        self.assertEqual(len(whisper.spoken(np.full(50, 900, np.int16), -50.0)), 50)

    def test_never_louder_than_there_is(self):
        out = whisper.spoken(int16(at(voice(0.8, 110, OUT_RATE), -20)), 10.0)
        self.assertLessEqual(int(np.abs(out.astype(int)).max()), 32767)


class Telling(unittest.TestCase):
    def test_a_voice_is_none(self):
        for pitch in (85, 110, 150, 210, 280):
            for over in (30, 12, 6)[:2 if pitch > 250 else 3]:
                y = said_in(at(voice(1.5, pitch, seed=pitch), -30), -30 - over)[IN_RATE:-IN_RATE]
                self.assertFalse(whisper.was_whispered(y), (pitch, over))

    def test_a_whisper_is_one(self):
        for pitch in (85, 150, 280):
            for over in (30, 12, 6):
                y = said_in(at(soft(1.5, pitch, seed=pitch), -50), -50 - over)[IN_RATE:-IN_RATE]
                self.assertTrue(whisper.was_whispered(y), (pitch, over))

    def test_in_doubt_it_is_none(self):
        """Beside a hood a voice has hardly a tone left, nor has one from across the room: they asked aloud, and were
        answered in a whisper, which nobody hears there."""
        for pitch, level, around in ((280, -34, -40), (280, -28, -31)):
            y = said_in(at(voice(1.5, pitch, seed=pitch), level), around)
            self.assertFalse(whisper.was_whispered(y), (pitch, level))
        rumble = np.convolve(np.random.default_rng(2).standard_normal(2 * IN_RATE), np.hanning(24), "same").astype(np.float32)
        y = said_in(at(rumble, -50), -70)   # (no tone, and no hiss either: a sleeve, or someone far off)
        self.assertTrue(whisper.no_voice_in_it(y))
        self.assertFalse(whisper.was_whispered(y))

    def test_nobody_whispers_beside_a_hood(self):
        y = said_in(at(soft(1.5), -30), -60)
        self.assertTrue(whisper.was_whispered(y))
        self.assertFalse(whisper.was_whispered(y, floor_db=-40))
        self.assertTrue(whisper.no_voice_in_it(y))

    def test_a_microphone_that_isn_t_on_yet_is_no_quiet_room(self):
        for silence in (0.5, 2.0):
            y = np.concatenate([np.zeros(int(silence * IN_RATE), np.float32), said_in(at(voice(1.5), -30), -45)])
            self.assertFalse(whisper.was_whispered(y))
            self.assertAlmostEqual(whisper._looked_at(y, IN_RATE, None)[2], -45, delta=2)
        self.assertFalse(whisper.was_whispered(np.zeros(IN_RATE, np.float32)))
        ear = whisper.Ear()
        with mock.patch.object(ear.vad, "vad", Detector()):
            through(ear, np.concatenate([np.zeros(2 * IN_RATE, np.float32), room(3.0, -50)]))
        self.assertAlmostEqual(ear.floor_db, -50, delta=2)

    def test_a_click_is_too_little_to_go_by(self):
        y = room(1.0, -70)
        y[8000:8400] += np.random.default_rng(1).standard_normal(400).astype(np.float32) * 0.05
        self.assertFalse(whisper.was_whispered(y))

    def test_of_a_long_one_the_beginning_tells(self):
        with mock.patch.object(whisper, "tones", side_effect=whisper.tones) as looked:
            whisper.was_whispered(room(40.0, -50))
        self.assertLessEqual(len(looked.call_args[0][0]), whisper.LOOK_AT_S * IN_RATE)

    def test_nothing_of_one_is_known_by_its_voice(self):
        """Judged by it, they would be a stranger in their own lab; learned from, the print would become one of a whisper."""
        got = []
        model = types.SimpleNamespace(
            create_stream=lambda: types.SimpleNamespace(accept_waveform=lambda sample_rate, waveform: got.append(len(waveform)), input_finished=lambda: None),
            is_ready=lambda stream: True, compute=lambda stream: [3.0, 4.0])
        print_ = voiceprint.VoicePrint.__new__(voiceprint.VoicePrint)
        with mock.patch.object(voiceprint.VoicePrint, "_model", lambda self: model):
            self.assertIsNone(print_._embed(said_in(at(soft(2.0), -45), -70)))
            self.assertEqual(got, [])
            self.assertIsNotNone(print_._embed(said_in(at(voice(2.0), -25), -70)))
            self.assertIsNotNone(print_._embed(int16(said_in(at(voice(2.0), -25), -70))))


class Detector:
    """In place of the model that finds speech: whatever is louder than a loud room."""

    WINDOW = audio.SileroVad.WINDOW

    def reset(self):
        pass

    def prob(self, window):
        return 1.0 if db(window) > -38 else 0.0


def with_detector(test):
    patch = mock.patch.object(audio, "SileroVad", Detector)
    patch.start()
    test.addCleanup(patch.stop)


def through(ear, sound):
    """[(what came out of it, when)] of what is sent to it as the watch does, 60 ms at a time."""
    out, pcm = [], int16(sound)
    for i in range(0, len(pcm), 960):
        if (utt := ear.feed(pcm[i:i + 960])) is not None:
            out.append((utt, (i + 960) / IN_RATE))
    return out


class Closely(unittest.TestCase):
    """What the recognizer gets of a whisper: of 43 it made nothing of 17, with 2.5 s of the room in front."""

    def test_the_room_around_it_goes(self):
        x = said_in(at(soft(1.6), -50), -70, before=2.5, after=1.0)
        y = whisper.closely(x)
        self.assertAlmostEqual(len(y) / IN_RATE, 1.6 + 2 * whisper.AROUND_S, delta=0.15)
        self.assertAlmostEqual(db(y[int(0.4 * IN_RATE):-int(0.4 * IN_RATE)]), -50, delta=1.0)

    def test_a_pause_in_it_stays(self):
        sound = np.concatenate([at(soft(0.8), -50), np.zeros(int(1.2 * IN_RATE), np.float32), at(soft(0.8, seed=2), -50)])
        self.assertAlmostEqual(len(whisper.closely(said_in(sound, -70))) / IN_RATE, 2.8 + 2 * whisper.AROUND_S, delta=0.15)

    def test_what_doesnt_stand_out_is_left_as_it_is(self):
        for x in (room(3.0, -70), at(soft(2.0), -50), np.zeros(IN_RATE, np.float32), np.zeros(900, np.float32), np.zeros(0, np.float32)):
            self.assertGreaterEqual(len(whisper.closely(x)), len(x) - 0.1 * IN_RATE)
        click = room(3.0, -70)
        click[IN_RATE:IN_RATE + 40] += 0.3
        self.assertEqual(len(whisper.closely(click)), len(click))


class TwoEars(unittest.TestCase):
    def setUp(self):
        with_detector(self)
        self.spoken = said_in(at(voice(1.6), -22), -70)
        self.whisper = said_in(at(soft(1.6), -50), -70)

    def ears(self, **kw):
        return whisper.Ears(Endpointer(end_silence_ms=1000, max_ms=60000), **kw)

    def test_a_voice_comes_out_as_it_always_did(self):
        alone = through(Endpointer(end_silence_ms=1000, max_ms=60000), self.spoken)
        ears = self.ears(beside=True)
        both = through(ears, self.spoken)
        self.assertEqual((len(alone), len(both)), (1, 1))
        np.testing.assert_array_equal(both[0][0], alone[0][0])
        self.assertEqual(both[0][1], alone[0][1])
        self.assertFalse(ears.whispered)
        self.assertFalse(ears.closer)

    def test_a_whisper_is_heard_all_of_it(self):
        self.assertEqual(through(Endpointer(end_silence_ms=1000), self.whisper), [])   # (as it was)
        for kw in ({"beside": True}, {"always": True}):
            ears = self.ears(**kw)
            (utt, when), = through(ears, self.whisper)
            self.assertGreaterEqual(len(utt) / IN_RATE, 1.6 + 1.0)
            self.assertLess(when, 1.5 + 1.6 + 1.5)
            self.assertEqual(ears.whispered, "beside" in kw)   # (alone, it doesn't ask itself what it was)

    def test_one_after_the_other(self):
        ears, told = self.ears(beside=True), []
        for sound in (self.whisper, self.spoken, self.spoken, self.whisper, self.spoken):
            got = through(ears, sound)
            told.append((len(got), ears.whispered))
            ears.reset()   # (after the answer)
        self.assertEqual(told, [(1, True), (1, False), (1, False), (1, True), (1, False)])

    def test_without_a_reset_in_between_too(self):
        ears = self.ears(beside=True)
        self.assertEqual(len(through(ears, np.concatenate([self.whisper, self.spoken, self.whisper]))), 3)

    def test_the_next_table_isn_t_for_puck(self):
        """Somebody talking softly further off: the closer ear hears them, but only a whisper is taken from it."""
        far = said_in(at(voice(1.6, 200), -50), -70)
        self.assertEqual(through(self.ears(beside=True), far), [])
        self.assertEqual(len(through(self.ears(always=True), far)), 1)   # (in whisper mode it may as well be them)

    def test_the_puck_on_the_bench_listens_as_ever(self):
        ears = self.ears()
        self.assertEqual(through(ears, self.whisper), [])
        self.assertEqual(len(through(ears, self.spoken)), 1)
        self.assertFalse(ears.whispered)

    def test_what_one_heard_is_never_taken_for_the_others(self):
        """A transcript made during a pause is used if nothing was said since: known by a count, and each ear has its own."""
        ears = self.ears(beside=True)
        seen = set()
        pcm = int16(self.whisper)
        for i in range(0, len(pcm), 960):
            ears.feed(pcm[i:i + 960])
            seen.add((ears.closer, ears.speech_version))
        self.assertTrue({v for c, v in seen if c} and not {v for c, v in seen if c} & {v for c, v in seen if not c})

    def test_it_is_used_like_one(self):
        ears = self.ears(beside=True)
        self.assertFalse(ears.in_speech)
        self.assertEqual(ears.end_silence_s, ears.usual.end_silence_s)
        through(ears, self.spoken[:2 * IN_RATE])
        self.assertTrue(ears.in_speech)
        self.assertGreater(len(ears.snapshot()), 0)
        ears.end_this_pause_after(0.4)
        self.assertGreater(len(ears.flush()), 0)
        self.assertFalse(ears.in_speech)
        with self.assertRaises(AttributeError):
            ears.no_such_thing

    def beside_others(self, sound, when=6.0, long=14.0, others=-52):
        """Somebody else talks softly, further off, all the while."""
        y = room(long, -70) + at(voice(long, 200, seed=3), others)
        s = int(when * IN_RATE)
        y[s:s + len(sound)] += sound
        return y

    def test_whisper_mode_hears_a_voice_no_worse_than_without_it(self):
        """The closer ear finds no end beside others who talk: there was no answer until half a minute was over."""
        beside = self.beside_others(at(voice(1.6), -22))
        alone = through(Endpointer(end_silence_ms=1000, max_ms=60000), beside)
        self.assertEqual(len(alone), 1)
        for kw in ({"beside": True}, {"always": True}):
            (utt, when), = through(self.ears(**kw), beside)
            self.assertEqual(when, alone[0][1], kw)
            np.testing.assert_array_equal(utt, alone[0][0])

    def test_a_voice_in_whisper_mode_has_its_quiet_beginning(self):
        sound = np.concatenate([at(voice(0.8), -46), at(voice(1.6), -22)])
        self.assertLess(len(through(Endpointer(end_silence_ms=1000), said_in(sound, -70))[0][0]) / IN_RATE, 3.1)
        ears = self.ears(always=True)
        (utt, when), = through(ears, said_in(sound, -70))
        self.assertGreater(len(utt) / IN_RATE, 0.8 + 1.6 + 1.0)
        self.assertLess(when, 1.5 + 2.4 + 1.3)

    def test_a_whisper_goes_on_after_its_loudest_word(self):
        """That is all the usual one hears of it, and finds the end of long before it is one."""
        sound = np.concatenate([at(soft(0.6), -28), at(soft(6.0, seed=2), -50)])
        self.assertLess(through(Endpointer(end_silence_ms=1000), said_in(sound, -70))[0][1], 1.5 + 0.6 + 1.2)
        for kw in ({"beside": True}, {"always": True}):
            ears = self.ears(**kw)
            (utt, when), = through(ears, said_in(sound, -70))
            self.assertGreater(len(utt) / IN_RATE, 6.6, kw)
            self.assertEqual(ears.whispered, "beside" in kw)

    def test_a_whisper_beside_others_has_an_end(self):
        """They talk on: once the usual one has heard an end, only a whisper is waited for."""
        beside = self.beside_others(np.concatenate([at(soft(0.6), -28), at(soft(1.5, seed=2), -46)]), others=-54)
        for kw in ({"beside": True}, {"always": True}):
            ears = self.ears(**kw)
            got = through(ears, beside)
            self.assertEqual(len(got), 1, kw)
            self.assertLess(got[0][1], 6 + 2.1 + 3.0)
            self.assertLess(len(got[0][0]) / IN_RATE, 9)

    def test_nothing_is_lost_when_the_two_disagree(self):
        """The usual one had what might have been a whisper; the closer one all of it, and it wasn't."""
        later = said_in(np.concatenate([at(voice(1.6), -22), at(voice(0.6, seed=2), -50)]), -70)
        for sound, whole in ((self.spoken, 1.6), (later, 2.2)):   # (they find the end at the same time, or one after the other)
            ears = self.ears(beside=True)
            with mock.patch.object(ears, "_whisper", side_effect=lambda x: len(x) < 3.5 * IN_RATE):
                (utt, _), = through(ears, sound)
            self.assertGreater(len(utt) / IN_RATE, whole + 1.0)
            self.assertFalse(ears.whispered)

    def test_a_tap_between_the_two_ends_loses_nothing(self):
        """The usual one has found the end of what might be a whisper, the closer one not yet: and then they tapped."""
        for whisper_it, sound in ((True, np.concatenate([at(soft(0.6), -28), at(soft(4.0, seed=2), -50)])),
                                  (False, np.concatenate([at(voice(1.6), -22), at(voice(3.0, seed=2), -50)]))):
            ears = self.ears(beside=True)
            with mock.patch.object(ears, "_whisper", side_effect=lambda x: whisper_it or len(x) < 3.2 * IN_RATE):
                self.assertEqual(through(ears, said_in(sound, -70)[:int((1.5 + len(sound) / IN_RATE - 0.5) * IN_RATE)]), [])
                self.assertTrue(ears._had and ears.in_speech and not ears.usual.in_speech)
                self.assertGreater(len(ears.flush()) / IN_RATE, 3.5)
            self.assertEqual(ears.whispered, whisper_it)

    def test_a_pause_the_words_make_longer_is_so_for_both(self):
        ears = self.ears(always=True)
        through(ears, self.spoken[:int(3.4 * IN_RATE)])
        self.assertTrue(ears.usual.in_speech and ears.soft.in_speech)
        ears.end_this_pause_after(1.5)
        (_, when), = through(ears, room(3.0, -70))
        self.assertGreater(when, 1.1)

    def test_a_tap_beside_others(self):
        beside = self.beside_others(at(voice(1.6), -22))[:int(8.0 * IN_RATE)]
        ears = self.ears(always=True)
        self.assertEqual(through(ears, beside), [])
        self.assertLess(len(ears.flush()) / IN_RATE, 3.0)   # (theirs, not six seconds of the others as well)
        through(ears, self.whisper[:int(2.9 * IN_RATE)])
        self.assertGreater(len(ears.flush()) / IN_RATE, 1.4)

    def test_a_tap_ends_a_whisper(self):
        ears = self.ears(beside=True)
        through(ears, self.whisper[:int(2.9 * IN_RATE)])
        self.assertGreater(len(ears.flush()), IN_RATE)
        self.assertTrue(ears.whispered)
        self.assertIsNone(ears.unnoticed())

    def carried_on(self, ears, sound):
        """While Puck thinks: did it hear more of the question?"""
        pcm = int16(sound)
        for i in range(0, len(pcm), 960):
            ears.carrying_on(pcm[i:i + 960])
            if ears.in_speech:
                return True
        return False

    def test_who_talks_across_the_room_doesn_t_carry_on_with_their_question(self):
        """Of 120 overheard sentences 44 did: Puck dropped its answer, and answered both as one question."""
        far = said_in(at(voice(1.6, 200), -50), -70)
        ears = self.ears(beside=True)
        self.assertEqual(len(through(ears, self.spoken)), 1)
        self.assertFalse(self.carried_on(ears, far))
        self.assertFalse(self.carried_on(ears, self.whisper))   # (nor who whispers there: they had asked aloud)
        self.assertTrue(self.carried_on(ears, self.spoken))
        for kw in ({"beside": True}, {"always": True}):   # who whispered it whispers the rest of it as well
            ears = self.ears(**kw)
            self.assertEqual(len(through(ears, self.whisper)), 1)
            self.assertTrue(self.carried_on(ears, self.whisper), kw)

    def test_the_rest_of_a_question_comes_out_as_ever(self):
        """Half of it was heard while Puck was thinking, the other half after."""
        for cut in (2.0, 2.6):
            ears, alone = self.ears(beside=True), Endpointer(end_silence_ms=1000, max_ms=60000)
            through(ears, self.spoken)
            through(alone, self.spoken)
            n = int(cut * IN_RATE) // 960 * 960
            self.carried_on(ears, self.spoken[:n])
            through(alone, self.spoken[:n])
            (utt, when), = through(ears, self.spoken[n:])
            (as_ever, then), = through(alone, self.spoken[n:])
            self.assertLessEqual(abs(when - then), 0.7)
            self.assertFalse(ears.whispered)

    def test_two_ears_never_become_four(self):
        """(A device that says hello twice.)"""
        s = types.SimpleNamespace(device_id="none", _on_watch=lambda: True)
        with mock.patch.object(whisper, "on", lambda device: False):
            ears = whisper.AboutWhispering._ears(s, Endpointer())
            again = whisper.AboutWhispering._ears(s, ears)
        self.assertIsInstance(again.usual, Endpointer)
        self.assertNotIsInstance(again.usual, whisper.Ears)

    def test_what_wasnt_noticed_is_there_for_a_tap(self):
        faint = said_in(at(soft(1.6), -88), -90)
        ears = self.ears(always=True)
        self.assertEqual(through(ears, faint), [])
        self.assertAlmostEqual(len(ears.unnoticed()) / IN_RATE, len(faint) / IN_RATE, delta=0.1)
        through(ears, np.tile(faint, 8))
        self.assertLessEqual(len(ears.unnoticed()) / IN_RATE, ears.KEPT_S + 0.1)
        ears.reset()
        self.assertIsNone(ears.unnoticed())   # (nothing since)
        self.assertEqual(len(through(ears, self.whisper)), 1)
        through(ears, faint[:IN_RATE])
        self.assertLess(len(ears.unnoticed()) / IN_RATE, 2.5)   # (only what came after it)

    def test_switched_on_and_off(self):
        ears = self.ears(beside=True)
        ears.whisper_mode(True)
        self.assertTrue(ears.always and ears.closer)
        ears.whisper_mode(False)
        self.assertFalse(ears.always or ears.closer)
        self.assertEqual(len(through(ears, self.spoken)), 1)

    def test_a_long_one_is_cut_as_ever(self):
        ears = whisper.Ears(Endpointer(end_silence_ms=1000, max_ms=3000), beside=True)
        self.assertGreaterEqual(len(through(ears, said_in(at(soft(8.0), -50), -70))), 2)
        ears.reset()
        self.assertGreaterEqual(len(through(ears, said_in(at(voice(8.0), -22), -70))), 2)


class WithTheRealDetector(unittest.TestCase):
    def test_a_quiet_room_is_made_louder_and_nothing_overflows(self):
        ear = whisper.Ear()
        self.assertEqual(through(ear, room(3.0, -75)), [])
        self.assertAlmostEqual(ear.floor_db, -75, delta=3)
        self.assertEqual(through(whisper.Ear(), np.zeros(3 * IN_RATE, np.float32)), [])
        through(whisper.Ear(), np.random.default_rng(1).uniform(-1, 1, IN_RATE).astype(np.float32))


class Kept(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data" / "whisper.json"
        patch = mock.patch.object(whisper, "PATH", self.path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_by_device_and_through_a_restart(self):
        self.assertFalse(whisper.on("a"))
        whisper.keep("a", on=True, used=5.0)
        whisper.keep("b", step=1)
        whisper.keep("a", step=-1)
        self.assertEqual(json.loads(self.path.read_text()), {"a": {"on": True, "used": 5.0, "step": -1}, "b": {"step": 1}})
        self.assertTrue(whisper.on("a") and not whisper.on("b"))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["whisper.json"])

    def test_a_broken_file_is_none(self):
        self.path.parent.mkdir()
        for text in ("", "{", "[1]", '{"a": 3}', '{"a": {"on": 1, "step": "loud", "used": "x"}}', '{"a": {"step": true}}', '{"a": {"step": 99}}'):
            self.path.write_text(text)
            self.assertFalse(whisper.on("a"), text)
            self.assertIn(whisper.step("a"), (0, whisper.LOUDEST), text)
            self.assertFalse(whisper.forgotten("a"), text)
            self.assertTrue(whisper.answers_back("a"), text)
        whisper.keep("a", on=True)
        self.assertTrue(whisper.on("a"))

    def test_two_at_once_lose_nothing(self):
        threads = [threading.Thread(target=whisper.keep, args=(str(i),), kwargs={"on": True}) for i in range(24)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(whisper.on(str(i)) for i in range(24)), 24)

    def test_how_loud(self):
        self.assertEqual(whisper.at_dbfs("a", "watch"), whisper.AT["watch"])
        self.assertEqual(whisper.at_dbfs("a", "puck"), whisper.AT_ELSEWHERE)
        whisper.keep("a", step=2)
        self.assertEqual(whisper.at_dbfs("a", "watch"), whisper.AT["watch"] + 2 * whisper.STEP_DB)

    def test_forgotten_after_a_longer_while(self):
        whisper.keep("a", on=True, used=1000.0)
        self.assertFalse(whisper.forgotten("a", now=1000.0 + whisper.STILL_ON_AFTER_S - 1))
        self.assertTrue(whisper.forgotten("a", now=1000.0 + whisper.STILL_ON_AFTER_S + 1))
        whisper.keep("a", on=False)
        self.assertFalse(whisper.forgotten("a", now=1e9))


ON = ("Whisper mode.", "Whisper.", "Can you whisper?", "Hey Puck, whisper mode on.", "Turn on whisper mode.", "Turn whisper mode on, please.",
      "Go into whisper mode.", "Speak in a whisper.", "Whisper to me.", "Let's whisper.", "I need you to whisper.", "We have to whisper.",
      "Whisper from now on.", "Use your inside voice.", "Start whispering.", "Keep whispering.", "Whisper back.", "Would you mind whispering?",
      "Whisper please, people are sleeping.", "Please whisper, I'm in a meeting.", "Tell me in a whisper.", "Whisker mode.", "Whisper mood.", "Whisper ball.",
      "No, whisper.", "Stop, whisper mode.", "Enough. Whisper.", "No, inside voice.", "Wait, whisper mode.")
OFF = ("Whisper mode off.", "Turn off whisper mode.", "Stop whispering.", "You can stop whispering now.", "You don't have to whisper anymore.",
       "Don't whisper.", "No more whispering.", "Exit whisper mode.", "No whispering.", "Enough whispering.", "No, stop whispering.")
ASKS = {"Are you whispering?": "", "Is whisper mode on?": "", "You're still whispering.": "", "You're not whispering.": "",
        "Why are you whispering?": "why", "Why did you whisper that?": "why", "What's whisper mode?": "what", "How does whisper mode work?": "what",
        "Do you have a whisper mode?": "what", "Can you hear me when I whisper?": "what", "Can I whisper to you?": "what"}
STEPS = {"Whisper louder.": 15, "Whisper a bit softer.": -15, "Whisper a lot louder.": 30, "You're whispering too quietly.": 15,
         "Your whisper is too loud.": -15, "I can't hear you when you whisper.": 15}
NEITHER = ("What's a whisper?", "Whisper is a speech recognizer.", "Who invented whispering?", "The whisper test was negative.",
           "The people next door are whispering.", "Somebody whispered in the seminar.", "Do you know the Whisper model from OpenAI?")
OUT_LOUD = ("Normal voice.", "Use your normal voice.", "Talk normally again.", "You can talk normally again.", "Speak normally.",
            "Back to your normal voice.", "You can talk again.", "Normal volume.", "Back to normal.", "You can use your regular voice now.",
            "Talk to me normally.", "Full voice.", "Normal thoughts.", "Normal vice.", "Speak out loud.", "Talk out loud again.",
            "Thanks. Normal voice.", "Okay, normal voice now.", "Go to normal voice.", "You can talk now.", "You can talk.",
            "Say it out loud.", "Can you read that aloud?")
# ...and in words that fit no pattern (2026-12-30: "Normal voice mode." fitted none, twice, and it went on whispering for a day)
IN_THEIR_OWN_WORDS = (
    "Normal voice mode.", "Normal thoughts mode.", "Regular voice mode, please.", "Turn on normal voice.", "Switch to normal voice mode.", "Voice mode.",
    "Normal speech.", "Loud mode.", "Unwhisper.", "Please stop whispering and talk normally.", "Out loud, please.", "End quiet mode.",
    "We're out of the library, you can talk normally now.", "For the third time, normal voice.", "Okay, enough with the whispering already.",
    "Would you please stop it with the whispering?", "I can't hear you, use your normal voice.", "No need to whisper anymore.", "Talk like a normal person.",
    "Back to how you sounded before.", "The whisper mode, turn it off.", "Can I have your real voice back?", "You may speak aloud again.",
    # (said by somebody who is annoyed by now, and in pieces: a second review, 2027-01-01. All of them went on whispering.)
    "Stop the damn whispering.", "Turn off the stupid whisper mode.", "Can you stop? Whispering I mean.", "Turn it off! Whisper mode!", "Turn it off, whisper mode.", "Off. Whisper mode.",
    "Stop it. Whispering.", "Stop. Whispering. Now.", "Enough. Whispering.", "Normal voice, no whisper.", "Talk normally, no whispering.", "Talk normally for once.",
    "You keep whispering. Stop.", "Is whisper mode still on? Then turn it off.", "The whispering has to stop.", "That's enough whispering for today.", "I asked for your normal voice.",
    "Use your normal voice instead of whispering.", "Stop whispering, yeah?",
    "Oh my god, stop it with the whisper.", "Drop the whisper.", "Lose the whispering, please.", "I want your usual voice again.")
NOT_TO_END_IT = (
    "Don't talk normally yet.", "Do not turn off whisper mode.", "Never stop whispering.", "Keep whispering.", "Is whisper mode still on?", "Stop the timer.",
    "Talk me through the normal protocol.", "What's the normal volume for a miniprep?", "Is it normal for the voice recorder to stop?", "Turn off the light.",
    "Turn off the volume.", "Stop talking.", "The centrifuge is too loud again.", "Switch the screen back to normal mode when the gel is done.", "Loud.",
    "How loud is a normal voice?", "My voice is back to normal.", "Quieter.", "Say that again.", "Give me the normal range for potassium.",
    "You don't have to stop whispering.", "No need to turn off whisper mode.", "We don't need to stop whispering.", "Keep whispering, no normal voice.", "Whisper, no normal voice.",
    "I talked to a normal person on the phone.", "Be quiet.", "Stay quiet.", "What's the voice mode?", "That's enough.", "Stop.", "Done.", "Volume back to fifty.")
# The same words, and the opposite of it, or something else altogether: all of these ended it (a review, 2027-01-01)
THE_OTHER_WAY = (
    "Hush, stop.", "Shush! That's enough.", "Hush now, enough.", "Stop it, shush.", "Hush, I'm done.", "Hush Puck, stop.", "Enough, keep it down.",
    "That's enough, be quiet.", "Stop talking, whisper.", "Stop talking and whisper.", "Stop talking, just whisper.", "Enough talking out loud, whisper.",
    "No more talking, whisper.", "Turn it off and whisper.", "I'm done, whisper.", "It's over, you can whisper.", "Stop talking, whisper from now on.",
    "Stop talking, use your whisper voice.", "Normal voice off, whisper mode on.", "Done. Whisper mode.", "Without your voice, whisper.", "Off you go, whisper.",
    "Drop your voice to a whisper.", "Drop to whisper mode.", "End with a whisper.", "Finish it in a whisper.", "Say it over again in a whisper.", "Say it over, whispering.",
    "Whisper it over again.", "Leave it whispering.", "Leave it in whisper mode.", "Leave the whispering to me.", "I can hear you over the whispering.",
    "Whispering is over there.")
SOMETHING_ELSE = (
    "Will it be loud?", "Would that be loud?", "It's going to be loud in here.", "I'll be loud.", "Should it be normal?", "That should be normal.",
    "The cells look brown, would that be normal?", "Use the full volume.", "Full volume.", "Should I use the full volume?", "Should I go back to the original volume?",
    "Should I use standard mode?", "I have my own talk now.", "I have to give my usual talk.", "Can I get the full talk?", "I'm here for the full talk.",
    "Say it in full.", "Say the full thing again.", "Say the original again.", "Could you say the full thing?")
# ...and these may be meant so. They are asked back.
IT_MAY_BE_MEANT = (
    "Can I talk normally?", "Can I speak normally to you?", "Should I say it out loud?", "I should talk out loud.", "I'll say it out loud.", "Can I use my normal voice?",
    "Can you hear my normal voice?", "That's my normal voice.", "I have a normal voice.", "Can I stop whispering?", "I can stop whispering now.", "I don't have to whisper.",
    "I don't want to whisper.", "Have you stopped whispering?", "No normal voice please.", "No talking out loud please.", "Say that properly.", "Standard mode.",
    "Put it in standard mode.", "It can be loud again.", "Whisper, over.", "You're still talking out loud.", "That's your normal voice.", "Hey, that's your normal voice.",
    "I can hear your normal voice.", "Let me talk normally.", "I want to talk out loud.", "I need to talk normally.", "I like your normal voice.", "I like your whispering. Stop.")
# What the other three must not take with them
STILL_A_WISH = (
    "That's enough with the whispering.", "I don't need that anymore, the quiet talking.", "I don't need you to whisper.", "No need to be so quiet.", "Stop being so quiet.",
    "Stop talking in a whisper.", "You can stop using that whisper voice.", "You don't have to talk to me in a whisper.", "I'm done with the whispering.", "I'm over the whispering.",
    "Switch off whispers.", "Whisper, turn it off.", "Whispering, enough of it.", "The whisper mode, I want it off.", "Can we stop the whispering?", "Use your inside voice no more.",
    "You can be loud again.", "Be normal again.", "I want you to be audible.", "Normal talk.", "Go back to your default mode.", "Back to full volume.", "Full volume again.",
    "Can we go back to normal volume?", "Can I have your normal volume back?", "Say it properly in your normal voice.", "I'd say stop whispering.", "I'll say it once more, normal voice.",
    "My talk is over, stop whispering.", "It's over, normal voice.", "The talk is over, you can talk normally.", "I can talk again.", "We can talk out loud now.", "No, normal voice.",
    "No, no whispering.", "Answer me in full voice.", "I want it in your normal voice.", "Stop whispering and say it again.", "I can hear you, stop whispering.")


class Sentences(unittest.TestCase):
    def test_on_and_off(self):
        for said in ON:
            self.assertEqual(commands.parse(said), Command("whisper_on"), said)
        for said in OFF:
            self.assertEqual(commands.parse(said), Command("whisper_off"), said)

    def test_asked_about(self):
        for said, about in ASKS.items():
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, cmd.label.lower()), ("whisper_ask", about), said)

    def test_answered_in_one_or_not(self):
        for said, way in {"Don't whisper back.": "off", "Stop whispering back to me.": "off", "Whisper back when I whisper.": "on",
                          "Whisper when I whisper.": "on", "Don't whisper when I whisper.": "off"}.items():
            self.assertEqual(commands.parse(said), Command("whisper_back", label=way), said)

    def test_louder_and_softer(self):
        for said, level in STEPS.items():
            self.assertEqual(commands.parse(said), Command("whisper_louder", level=level), said)

    def test_only_talked_about(self):
        for said in NEITHER:
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and (cmd.kind.startswith("whisper") or cmd.kind == "volume"), said)

    def test_with_something_else(self):
        for said, kinds in {"What's in LB? Read it out loud.": None, "What's in LB? Say it out loud, please.": None,
                            "Whisper mode and set a timer for five minutes.": ["whisper_on", "timer_set"],
                            "Whisper mode. What time is it?": ["whisper_on", "time"],
                            "Stop, whisper mode, and set a timer for five minutes.": ["whisper_on", "timer_set"],
                            "Set a timer for five minutes and whisper.": ["timer_set", "whisper_on"],
                            "Set a timer for ten minutes, and stop whispering.": ["timer_set", "whisper_off"],
                            "Set a timer called whisper for ten minutes.": ["timer_set"], "Note that whisper mode works.": ["note"]}.items():
            cmd = commands.parse(said)
            self.assertEqual([c.kind for c in commands.parts(cmd)] if cmd is not None else None, kinds, said)

    def test_read_it_out_loud_is_about_the_answer(self):
        """...unless that is all they said, while it whispers. Without whispering it switched off what wasn't on, and the
        question in front of it went unanswered."""
        for said in ("Read it out loud.", "Say it out loud.", "Speak out loud.", "Can you read that aloud?"):
            self.assertIsNone(commands.parse(said), said)
            self.assertTrue(commands.out_loud(said), said)
        self.assertFalse(commands.out_loud("Read it out loud.", alone=False))
        self.assertTrue(commands.out_loud("Normal voice.", alone=False))

    def test_until_they_leave(self):
        """When that is Puck can't tell. It was offered whisper mode *off*."""
        for said in ("Whisper mode until I leave the library.", "Whisper while I'm in the seminar.", "Whisper until I say so."):
            self.assertEqual(commands.parse(said), Command("whisper_on", label="until"), said)

    def test_what_ends_it_is_something_else_otherwise(self):
        for said in OUT_LOUD:
            self.assertTrue(commands.out_loud(said), said)
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and cmd.kind.startswith("whisper"), said)
        for said in IN_THEIR_OWN_WORDS:
            self.assertTrue(commands.out_loud(said), said)
        for said in (*NOT_TO_END_IT, "Talk to me.", "Your voice sounds normal.", "Is that your normal voice?", "Speak up.", "What's your normal voice?",
                     "Normal saline.", "Is that a normal choice for a buffer?"):
            self.assertFalse(commands.out_loud(said), said)

    def test_the_same_words_the_other_way_round(self):
        """In a library, and it spoke up: "Stop talking, whisper." has the words of an end of it, and so has "Will it be loud?"."""
        for said in (*THE_OTHER_WAY, *SOMETHING_ELSE):
            self.assertFalse(commands.out_loud(said), said)
            self.assertFalse(commands.out_loud(said, sure=False), said)   # (nor is it asked back: said again, that would do it)
            self.assertIsNone(commands.beside_its_voice(said), said)
        for said in IT_MAY_BE_MEANT:
            self.assertEqual((commands.out_loud(said), commands.out_loud(said, sure=False)), (False, True), said)
        for said in STILL_A_WISH:
            self.assertTrue(commands.out_loud(said), said)
        self.assertIsNone(commands.parse("Leave the whispering to me."))
        self.assertEqual(commands.parse("Leave the whisper mode."), Command("whisper_off"))

    def test_what_is_a_yes_to_stop_whispering(self):
        """"Yes, stop." ended the conversation, and it whispered on (a review, 2027-01-01)."""
        for offered in ("stop whispering", "whisper mode off"):
            for said, is_it in (("Yes.", "yes"), ("Yes, stop.", "yes"), ("Yes, quit it.", "yes"), ("Stop it.", "yes"), ("Yes, normal voice.", "yes"), ("Yes, out loud.", "yes"),
                                ("Yes, speak up.", "yes"), ("Yes, I want you to stop.", "yes"), ("Don't stop.", "no"), ("No, don't stop it.", "no"), ("Yes, whisper.", "unsure"),
                                ("Stop.", ""), ("Don't whisper.", ""), ("Whisper it.", ""),
                                # (each of these was asked back three times over, and then: "Okay, I'll leave it.")
                                ("Yes, stop the damn whispering.", "yes"), ("Yes, damn it.", "yes"), ("Yes, turn it off.", "yes"), ("Yes, I'm home.", "yes"), ("Yes, like I said.", "yes"),
                                ("Yes, but not now.", "unsure"), ("Yes, once I'm home.", "unsure"), ("Yes, in a minute.", "later"), ("Yes, I want you to whisper.", "unsure"),
                                ("Yes, I'm in the library.", "unsure"), ("Yes, set a timer for ten minutes.", "unsure"), ("Yes, what time is it?", "")):
                self.assertEqual(commands.answer_to_offer(said, "whisper_off", offered), is_it, (offered, said))

    def test_endless_ones_hold_nothing_up(self):
        for said in ("whisper " * 300, "whisper to me " * 200 + "x", "whisper because the man is " * 100, "you can talk normally again " * 100,
                     "how do i get you to go back to " * 100, "stop, and the whisper, " * 200, "normal, voice, " * 300 + "x", "for the for the " * 200,
                     "voice back on " * 200, "keep it so quiet " * 200, "how you used to sound like before " * 100, "the whispering " * 15, "stop it the " * 10,
                     "i can i can say " * 7 + "aloud", "hush, please, " * 15, "stop all that the any all with the " * 4 + "whisper"):
            for asked in (commands.parse_whisper, commands.out_loud, commands.out_loud_later, commands.how_to_end_it, commands.beside_its_voice,
                          lambda said: whisper.says_its_voice_is_back(said, said)):
                began = time.process_time()
                asked(said)
                self.assertLess(time.process_time() - began, 0.2, said[:40])

    def test_how_to_end_it_is_a_question(self):
        for said in ("How do I turn off whisper mode?", "How can I stop the whispering?", "How do I get you to stop whispering?", "What do I say to end whisper mode?"):
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, cmd.label.lower()), ("whisper_ask", "how"), said)
            self.assertFalse(commands.out_loud(said), said)
        for said in ("How do I get your normal voice back?", "How do I make you talk normally again?", "How do I go back to normal voice?",
                     "What do I have to say to make you talk normally again?", "I forgot the word. How do I get you to speak up again?", "What was the word for normal voice?",
                     "If I want your normal voice later, what do I have to say?", "When you should stop whispering, what do I say?"):
            self.assertTrue(commands.how_to_end_it(said), said)   # (only asked while it whispers)
            self.assertIsNone(commands.parse_whisper(said), said)
        for said in ("How do I speak normally?", "How do I get normal saline?", "How do I switch the centrifuge off?", "How do I use whisper mode?",
                     "How do I get up again?", "How do I talk normally to students?", "How do I get you to speak up at the meeting?"):
            self.assertFalse(commands.how_to_end_it(said), said)

    def test_not_now(self):
        """"Once I'm home, normal voice." had nearly become an end of it on the spot, in the seminar."""
        for said in ("Once I'm home, normal voice.", "After the seminar, you can talk normally again.", "At five o'clock, stop whispering.", "Later, normal voice.",
                     "If I shout, use your normal voice.", "Tomorrow, stop whispering.", "When the talk is over, stop whispering.", "In ten minutes, normal voice.",
                     "Not now, normal voice later.", "You can talk normally again once I'm home.", "Stop whispering at five o'clock.", "Normal voice, but not now.",
                     "Until then, no normal voice.", "I hate it when you use your normal voice.", "What's the difference between your whisper and your normal voice?"):
            self.assertFalse(commands.out_loud(said), said)
            self.assertIsNone(commands.beside_its_voice(said), said)
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and "whisper_off" in [c.kind for c in commands.parts(cmd)], said)
        for said in ("Once I'm home, normal voice.", "After the seminar, you can talk normally again.", "Stop whispering at five o'clock.",
                     "You can stop whispering as soon as the speaker is done.", "Normal voice not now, later."):
            self.assertTrue(commands.out_loud_later(said), said)
        for said in ("Normal voice.", "Stop the timer at five.", "When the gel is done, tell me.", "Turn off the pump in ten minutes.", "Don't whisper when I whisper.",
                     "Remind me to turn the whispering off after the talk.", "I can't hear you when you whisper.", "If I want your normal voice later, what do I say?"):
            self.assertFalse(commands.out_loud_later(said), said)
        for said in ("Don't stop whispering.", "No, no, leave whisper mode on.", "Stay in whisper mode.", "Never stop whispering."):
            self.assertEqual(commands.parse(said), Command("whisper_on"), said)
            self.assertFalse(commands.out_loud(said), said)

    def test_as_it_was_heard_or_meant(self):
        for said in ("You don't have to whisk her anymore.", "No more whisper ring, okay?", "Quick whispering, I can't hear you in here.", "Turn of the whisper mode.",
                     "Can you speak allowed again?", "Use your outside voice.", "Can you, like, not whisper?", "You must not whisper anymore, we are alone.",
                     "Why on earth are you whispering? Knock it off.", "This whispering is driving me crazy, cut it out.", "Ugh, just talk normal, I'm tired."):
            self.assertTrue(commands.out_loud(said), said)
        for said in ("You're not whispering.", "Why don't you whisper?", "The people behind me won't stop whispering, make it stop.", "Put the alarm on, knock it off at nine.",
                     "My throat hurts, cut it out.", "Take it out of the freezer, and turn of the light."):
            self.assertFalse(commands.out_loud(said), said)

    def test_what_the_model_says_of_its_voice(self):
        """It said "Normal voice mode is on.", in a whisper. It can't change that, so this is never true."""
        for said in ("Normal voice mode is on.", "I'll speak normally from now on.", "I've stopped whispering.", "Okay, back to my regular voice.", "Whisper mode is off.",
                     "Sure, I'm no longer whispering.", "Alright, speaking out loud now.", "Whispering mode has been disabled.", "Voice is back to normal.",
                     "Okay, back to normal.", "I'm back to normal now.", "I can't change my voice.", "Just say \"change your voice\" and a name."):
            self.assertTrue(whisper.says_its_voice_is_back(said, "Voice, the normal one, mode."), said)
        for said in ("Say normal voice to end it.", "Do you want my normal voice?", "The normal range is 3.5 to 5.", "I'm still whispering.", "I'm already whispering.",
                     "Keep the tubes cold.", "If you want, I'll speak normally.", "A normal prep gives 5 micrograms.", "Say \"louder\" and I'll turn it up.",
                     "Good, the cells are back to normal.", "Then everything is back to normal.", "Speak normally and slowly.", "It records at normal volume.",
                     "Normal volume is 50 microliters.", "Normal mode is the default on most readers.", "The speaker talks out loud.", "Your regular voice is fine for it."):
            self.assertFalse(whisper.says_its_voice_is_back(said, "Voice, the normal one, mode."), said)
        for asked in ("What's your normal voice?", "Is whisper mode off?", "Why does he speak normally?", ""):
            self.assertFalse(whisper.says_its_voice_is_back("It's my normal voice.", asked), asked)

    def test_a_reworded_one_is_offered_and_goes_the_right_way(self):
        self.assertEqual(meant._offer_for("You should be whispering now.", "whisper_on"), "whisper mode")
        self.assertEqual(meant._offer_for("I want no whispering in here.", "whisper_on"), "whisper mode off")
        for said, kind in (("You should be whispering now.", "whisper_on"), ("I want no whispering in here.", "whisper_off")):
            kind_, _, _, offer = meant._found(said, "whisper_on", "sound", 0.9)
            self.assertEqual((kind_, commands.parse(offer).kind), (kind, kind))

    def test_what_they_think_of_it_is_no_request(self):
        for said in ("I hate whisper mode.", "Whisper mode is so creepy.", "I really like whisper mode.", "Whisper mode was great."):
            self.assertIsNone(meant._found(said, "whisper_on", "meaning", 0.9), said)

    def test_in_a_routine(self):
        self.assertEqual(routines.said_of(["whisper mode", "dim the screen"]), "whisper, then dim the screen")

    def test_the_model_can_t_say_it_did(self):
        for said in ("Answer in a whisper until I'm out of the library.", "Can you whisper the next one?"):
            self.assertIn("whisper mode", claims.instead(said), said)
        for said in ("Talk to me about phages.", "Tell me about whispering galleries.", "Answer the last question again."):
            self.assertEqual(claims.instead(said), "", said)


class InAConversation(FastTalk):
    """On the watch. `voices`: how each thing Puck said was said: "voice", or how loud the whisper was."""

    BODY = "watch"

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(whisper, "PATH", Path(folder.name) / "whisper.json"),
                      mock.patch.dict(os.environ, {"PUCK_FIXES": folder.name + "/fixes"}),   # (what waits is looked for there)
                      mock.patch.object(whisper, "spoken", lambda pcm, dbfs: np.full(len(pcm), int(dbfs), np.int16))):
            patch.start()
            self.addCleanup(patch.stop)
        await super().asyncSetUp()

    def begin(self, **kw):
        super().begin(**kw)
        self.s.body = bodies.Body(kind=self.BODY)
        self.s.endpointer = self.s._ears(Endpointer())
        self.voices, packets = [], self.s.opus_out.packets

        def sent(pcm):
            if len(pcm):
                self.voices.append(int(pcm[0]) or "voice")
            return packets(pcm)

        async def synthesize(text):
            return np.zeros(480, np.int16)
        self.s.opus_out.packets, self.ctx.synthesize = sent, synthesize

    async def says(self, text, whispered=False):
        """(What Puck says to it, and the ways it says it in.)"""
        self.s.endpointer.whispered = whispered
        self.voices.clear()
        said = await self.say(text)
        return said, sorted({str(v) for v in self.voices})

    async def test_on_and_off(self):
        said, how = await self.says("Whisper mode.")
        self.assertEqual(said, "Okay, I'm whispering. You can whisper too. Say normal voice when I can talk again.")
        self.assertEqual(how, ["-50"])
        self.assertTrue(self.s.endpointer.always)
        self.assertEqual((await self.says("What time is it?"))[1], ["-50"])
        self.assertEqual(await self.says("Whisper mode."), ("I'm whispering already. For my full voice, say normal voice.", ["-50"]))
        self.assertEqual(await self.says("Are you whispering?"), ("Yes, whisper mode is on. Say normal voice to end it.", ["-50"]))
        self.assertEqual(await self.says("Normal voice."), ("Okay, this is my normal voice again.", ["voice"]))
        self.assertFalse(self.s.endpointer.always)
        self.assertEqual((await self.says("What time is it?"))[1], ["voice"])
        self.assertEqual(await self.says("Stop whispering."), ("I'm not whispering. This is my normal voice.", ["voice"]))

    async def test_the_answer_is_what_is_read_out_loud(self):
        await self.says("Whisper mode.")
        for text in ("What time is it? Read it out loud.", "What time is it? Say it out loud, please."):
            self.assertNotIn("normal voice", (await self.says(text))[0], text)
            self.assertTrue(whisper.on(self.s.device_id), text)

    async def test_normal_voice_after_something_else(self):
        for text in ("Set a timer for five minutes and normal voice.", "Set a timer for five minutes, and back to your normal voice.",
                     "Set a timer for five minutes and talk normally again."):
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            said, how = await self.says(text)
            self.assertIn("normal voice again", said, text)
            self.assertIn("5 minute", said.lower().replace("five", "5"), text)
            self.assertFalse(whisper.on(self.s.device_id), text)

    async def test_said_twice_it_takes_no_voice_away(self):
        """The second "Normal voice." set Puck's voice back to its first one, and the one they had chosen was gone."""
        await self.says("Whisper mode.")
        await self.says("Normal voice.")
        self.assertEqual(await self.says("Normal voice."), ("I'm not whispering. This is my normal voice.", ["voice"]))
        self.assertEqual(self.s.command_for("Default voice.").kind, "voice_set")   # (that is what this one is about)
        self.assertEqual(self.s.command_for("Use your original voice.").kind, "voice_set")

    async def test_until_they_leave_it_says_how_to_end_it(self):
        for _ in range(whisper.HINTS):
            await self.says("Whisper mode.")
            await self.says("Stop whispering.")
        self.assertEqual((await self.says("Whisper mode until I leave the library."))[0],
                         "Okay, I'm whispering. Say normal voice when I can talk again.")

    async def test_what_is_recorded_for_the_training_is_the_usual_ear_s(self):
        """The closer one keeps 2.5 s of the room in front: every "Hey Puck" was refused as too long."""
        for name, value in (("_training", "wake_word"), ("_guest", types.SimpleNamespace()), ("_mic_check", types.SimpleNamespace(noise_db=1.0))):
            whisper.keep(self.s.device_id, on=True)
            setattr(self.s, name, value)
            self.s._clear_ear()
            self.assertFalse(self.s.endpointer.always or self.s.endpointer.beside, name)
            setattr(self.s, name, None)
            self.s._clear_ear()
            self.assertEqual((self.s.endpointer.always, self.s.endpointer.beside), (True, self.BODY == "watch"), name)

    async def test_a_training_that_a_tap_picks_up_again_as_well(self):
        """That is set after the ear was, and no answer comes in between."""
        whisper.keep(self.s.device_id, on=True)
        self.s._clear_ear()
        self.assertTrue(self.s.endpointer.always)
        self.s.opus_in = types.SimpleNamespace(decode=lambda data: np.zeros(960, np.int16))
        self.s.listening, self.s._training = True, "wake_word"
        self.addCleanup(setattr, self.s, "_training", None)
        await self.s.handle_audio(b"")
        self.assertFalse(self.s.endpointer.always or self.s.endpointer.beside)
        self.s._training = None
        await self.s.handle_audio(b"")
        self.assertTrue(self.s.endpointer.always)

    async def test_the_first_half_of_a_question_tells_how_it_was_said(self):
        gap, half = np.zeros(10, np.float32), np.ones(100, np.float32)
        for first in (True, False):
            self.s._carry, self.s._carry_whispered, self.s.endpointer.whispered = half, first, not first
            self.assertEqual(len(self.s._both_halves(half, gap)), 210)
            self.assertEqual((self.s.endpointer.whispered, self.s._carry), (first, None))
        self.s.endpointer.whispered = True
        self.assertIs(self.s._both_halves(half, gap), half)   # (nothing before it)
        self.assertTrue(self.s.endpointer.whispered)
        self.assertIsNone(self.s._both_halves(None, gap))
        self.s._carry = half
        self.assertIs(self.s._both_halves(None, gap), half)   # (what followed was a cough)

    async def test_how_it_was_said_is_known_before_puck_listens_on(self):
        """The transcript takes a moment, and meanwhile somebody else says something."""
        async def slow(audio, keep_all=False):
            return "What time is it?"

        def transcribe(audio, keep_all=False):
            self.s.endpointer.whispered = False
            return "What time is it?"
        self.ctx.stt.transcribe = transcribe
        self.s.endpointer.whispered = True
        self.voices.clear()
        self.s.start(self.s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.4))
        for _ in range(200):
            await asyncio.sleep(0.01)
        self.assertEqual({str(v) for v in self.voices}, {"-50" if self.BODY == "watch" else "voice"})

    async def test_every_way_of_ending_it(self):
        for text in (*OFF, *OUT_LOUD, *IN_THEIR_OWN_WORDS):
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            said, how = await self.says(text)
            self.assertIn("this is my normal voice again", said, text)
            self.assertFalse(whisper.on(self.s.device_id), text)
            self.assertEqual(how[-1:], ["voice"], text)

    async def test_ended_and_something_else(self):
        whisper.keep(self.s.device_id, on=True)
        said, how = await self.says("Normal voice, and what time is it?")
        self.assertIn("normal voice again", said)
        self.assertRegex(said, r"\d")
        self.assertEqual(how, ["voice"])

    async def test_behind_something_else_it_comes_first_and_is_no_part_of_it(self):
        """All of it went into the note, and Puck went on whispering."""
        for text, noted in (("Note that the plates are in the incubator, and go back to your normal voice.", "plates are in the incubator"),
                            ("Log that the gel ran too long, and you don't need to whisper anymore.", "gel ran too long")):
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            said, how = await self.says(text)
            self.assertTrue(said.startswith("Okay, this is my normal voice again."), said)
            self.assertEqual(how, ["voice"], text)
            kept = "".join(p.read_text() for p in notebook.NOTEBOOK_DIR.rglob("*.md"))
            self.assertIn(noted, kept.lower())
            self.assertNotRegex(kept.lower(), "normal voice|whisper")
        whisper.keep(self.s.device_id, on=True)
        said, how = await self.says("How many tubes fit in the small rotor, and stop with the quiet voice.")
        self.assertIn("Ask me the rest again", said.replace("I left the rest: ask me that again", "Ask me the rest again"))
        self.assertEqual(how, ["voice"])

    async def test_how_do_i_end_it(self):
        await self.says("Whisper mode.")
        for text in ("How do I turn off whisper mode?", "How do I get your normal voice back?"):
            self.assertEqual(await self.says(text), ("Say normal voice, and I stop whispering.", ["-50"]), text)
        if self.BODY == "watch":   # (it whispers because it was whispered to: the puck on the bench doesn't)
            whisper.keep(self.s.device_id, on=False)
            self.begin()
            self.assertEqual(await self.says("How do I get your normal voice back?", whispered=True), ("Say normal voice, and I stop whispering.", ["-50"]))
            whisper.keep(self.s.device_id, on=True)
        for text in ("Once I'm home, normal voice.", "Stop whispering at five."):   # (when that is, Puck would have to be told)
            self.assertEqual(await self.says(text), ("Tell me then: say normal voice, and I stop whispering.", ["-50"]), text)
        self.assertTrue(whisper.on(self.s.device_id))
        await self.says("Normal voice.")
        self.assertIn("Say whisper mode", (await self.says("How do I turn off whisper mode?"))[0])
        self.assertNotIn("Tell me then", (await self.says("Once I'm home, normal voice."))[0])

    async def test_the_model_knows_from_the_very_next_question_on(self):
        """Its answer is prepared in the pause behind that, with the note as it stands then: written before whisper mode was
        switched on, in the first live trial, and "The library voice can retire now." got "Could you clarify?"."""
        with mock.patch.dict(os.environ, {handback.SPOKEN_KEY: "1"}):
            self.begin()
            await self.says("What time is it?")
            self.assertNotIn("Puck whispers", self.s.conversation.briefing)
            await self.says("Whisper mode.")
            self.assertIn("Puck whispers", self.s.conversation.briefing)
            await self.says("Normal voice.")
            self.assertNotIn("Puck whispers", self.s.conversation.briefing)

    async def test_the_model_is_not_believed(self):
        """Whatever way they put it, and whatever the model says to it: the question comes, and a yes ends it."""
        OFFER = "Did you mean: stop whispering? Say yes, and I will."
        for reply in (["Normal voice mode is on."], ["Okay.", "I'll speak normally now."], [handback.HandedBack("stop whispering")]):
            whisper.keep(self.s.device_id, on=True)
            self.begin(replies=reply)
            said, how = await self.says("The seminar is over, you know.")
            self.assertTrue(said.endswith(OFFER), said)
            self.assertNotRegex(said, "mode is on|normally now")
            self.assertEqual(how, ["-50"], "a voice in the library is worse than a question")
            self.assertEqual(await self.says("Yes."), ("Okay, this is my normal voice again.", ["voice"]))
            self.assertFalse(whisper.on(self.s.device_id))

    async def test_asked_for_again_it_is_done(self):
        """Nobody has to find the right words, or hear the question."""
        whisper.keep(self.s.device_id, on=True)
        self.begin(replies=["Normal voice mode is on."])
        self.assertIn("Did you mean", (await self.says("The seminar is over, you know."))[0])
        said, how = await self.says("I said, talk so that I hear it.")
        self.assertEqual((said, how), ("Okay, this is my normal voice again.", ["voice"]))

    async def test_what_may_be_about_them_is_asked_back(self):
        """"Can I talk normally?", in a seminar: it spoke up (a review, 2027-01-01)."""
        OFFER = ("Did you mean: stop whispering? Say yes, and I will.", ["-50"])
        for yes in ("Yes.", "Yes, stop.", "Yes please, stop it.", "Yes, stop whispering.", "Yes, normal voice.", "Yes, I want you to stop.", "Yes, talk normally."):
            whisper.keep(self.s.device_id, on=True)
            self.begin()
            self.assertEqual(await self.says("Can I talk normally?"), OFFER)
            self.assertTrue(whisper.on(self.s.device_id))
            self.assertEqual(await self.says(yes), ("Okay, this is my normal voice again.", ["voice"]), yes)
            self.assertFalse(whisper.on(self.s.device_id), yes)
        for no in ("No.", "No, don't stop.", "Stop.", "What time is it?", "Don't."):
            whisper.keep(self.s.device_id, on=True)
            self.begin()
            await self.says("That's my normal voice.")
            await self.says(no)
            self.assertTrue(whisper.on(self.s.device_id), no)
        whisper.keep(self.s.device_id, on=True)
        self.begin()
        await self.says("Can I talk normally?")
        self.assertEqual(await self.says("Can I talk normally?"), ("Okay, this is my normal voice again.", ["voice"]))   # (asked for again: done)
        self.assertEqual(self.s.command_for("Can I talk normally?"), None)   # (not whispering, it is a question like any other)

    async def test_swearing_at_it_helps(self):
        """It was asked back what that means, and so was every yes of theirs, and then it whispered on (a second review, 2027-01-01)."""
        for yes in ("Yes, stop the damn whispering.", "Yes, damn it.", "Yes, turn it off.", "Yes, I'm home."):
            whisper.keep(self.s.device_id, on=True)
            self.begin()
            await self.says("That's my normal voice.")
            self.assertEqual(await self.says(yes), ("Okay, this is my normal voice again.", ["voice"]), yes)

    async def test_a_yes_that_says_where_they_are(self):
        """"Yes, I'm at the museum.", and it spoke out loud (a fourth look, 2027-01-01)."""
        for answer, ends in (("Yes, I'm at the museum.", False), ("Yes, I'm in a talk.", False), ("Yes, I'm on the train.", False), ("Yes, in an hour.", False), ("Yes, people are studying here.", False), ("Yes, the talk isn't over.", False),
                             ("Yes, I left the library.", True), ("Yes, we're out of the library.", True), ("Yes, class is over.", True), ("Yes, I'm not in the library any more.", True), ("Yes, they're gone.", True), ("Yes, immediately.", True)):
            await self.s.close()
            self.begin()
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            self.assertIn("Say yes", (await self.says("Should I talk normally?"))[0])
            await self.says(answer)
            self.assertEqual(whisper.on(self.s.device_id), not ends, answer)

    async def test_plain_orders_in_other_words(self):
        """They didn't end it: 159 of 924, by somebody who wrote them without seeing the patterns (a fourth look, 2027-01-01)."""
        for said in ("Stop whispering immediately.", "Normal voice immediately.", "Stop whispering at once.", "Once and for all, stop whispering.", "If you don't mind, normal voice.", "Stop whispering, you idiot.",
                     "Cut the whispering.", "Knock off the whispering.", "Forget whisper mode.", "Skip the whisper.", "I'm sick of the whispering.", "I hate the whispering.", "Enough with this whispering nonsense.",
                     "Stop the endless whispering.", "The whispering isn't needed anymore.", "Can't you talk normally?", "Can't you just stop whispering?", "Why can't you just talk normally?", "Is it so hard to talk normally?",
                     "No, I said normal voice.", "No I said normal voice.", "I just said normal voice.", "Yes, out loud.", "Don't be so quiet.", "Stop talking so quietly.", "Don't keep whispering.", "Not in a whisper.", "Don't answer me in a whisper.",
                     "Shut it off, whisper mode.", "Turn this off, whisper mode.", "That's enough, whisper mode.", "Kill it. Whisper mode.", "Whisper mode is still on, turn it off.", "Nobody is here, speak up.", "I'm alone, speak up.",
                     "Normal voice, for fuck's sake.", "Use your damn voice.", "Switch back to normal.", "Ugh, normal voice.", "Perfect, now normal voice."):
            await self.s.close()
            self.begin()
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            _, how = await self.says(said)
            self.assertEqual((whisper.on(self.s.device_id), how), (False, ["voice"]), said)

    async def test_what_keeps_it_from_being_heard_is_no_wish_for_a_louder_whisper(self):
        """"Okay, this is my normal voice again. Okay, I'm whispering.", each time they said it (2027-01-01)."""
        for said in ("I can't hear you when you whisper. Normal voice.", "I can't understand your whispering. Normal voice.", "Your whispering is too quiet. Normal voice.", "Your whisper is too soft. Normal voice please."):
            whisper.keep(self.s.device_id, on=True)
            answer, how = await self.says(said)
            self.assertEqual((whisper.on(self.s.device_id), how), (False, ["voice"]), said)
            self.assertNotIn("I'm whispering", answer)

    async def test_what_is_said_of_somebody_elses_whispering_leaves_its_own(self):
        """177 of 796 such sentences ended it, out loud, and 47 before these patterns."""
        for said in ("Somebody is whispering. Stop.", "The fan is whispering. Turn it off.", "It is whisper quiet in here. Stop.", "I need you to whisper. Stop.", "You're whispering, thanks. Stop.", "Keep the whisper mode. Stop.",
                     "What is Whisper? Stop.", "No whispering over there.", "No whispering, you two.", "Stop whispering, you two.", "The students are whispering. Stop it.", "Use the usual volume.", "Two milliliters, the usual volume.",
                     "Normal volume for a well?", "Anna, stop whispering.", "Stop whispering, Anna.", "The whispering next door is annoying. Stop.", "The people whispering behind me are annoying. Stop.", "What is the Whisper model? Stop.",
                     "I want whisper mode. Stop.", "Thanks for the whispering. Stop.", "No loud voices.", "I'm sick of the students whispering.", "I'm sick of the whispering in the library.", "Nobody is here, remind me to lock up."):
            await self.s.close()
            self.begin()
            whisper.keep(self.s.device_id, on=True)
            self.s._listen_as_set()
            await self.says(said)
            self.assertTrue(whisper.on(self.s.device_id), said)

    async def test_something_else_in_its_normal_voice(self):
        whisper.keep(self.s.device_id, on=True)
        await self.says("Repeat that in your normal voice.")
        self.assertFalse(whisper.on(self.s.device_id))

    async def test_what_says_the_opposite_is_left_to_the_model(self):
        for text in ("Stop it, shush.", "Will it be loud?", "Drop your voice to a whisper."):
            whisper.keep(self.s.device_id, on=True)
            self.begin(replies=["All right."])
            for _ in range(2):
                self.assertEqual(await self.says(text), ("All right.", ["-50"]), text)
            self.assertTrue(whisper.on(self.s.device_id), text)
        whisper.keep(self.s.device_id, on=True)
        self.begin()
        self.assertEqual([c.kind for c in commands.parts(self.s.command_for("Stop talking, just whisper."))], ["stop", "whisper_on"])
        self.assertEqual(self.s.command_for("Full volume."), Command("volume", level=100))

    async def test_a_louder_whisper_from_the_model_is_never_a_first_one(self):
        """Their watch whispers, and to this one they say that they can't hear it: it began to whisper as well (a review, 2027-01-01)."""
        whisper.keep("another", on=True)
        self.begin(replies=[handback.HandedBack("whisper louder")])
        with mock.patch.object(self.s, "device_tool", side_effect=self._speaker):
            said, how = await self.says("I can hardly make out a word of it.")
        self.assertEqual((said, how), ("Volume 65 percent.", ["voice"]))
        self.assertEqual((whisper.where(), whisper.step("another")), (["another"], 0))
        whisper.keep(self.s.device_id, on=True)
        self.begin(replies=[handback.HandedBack("whisper louder")])
        self.assertIn("A bit louder.", (await self.says("I can hardly make out a word of it."))[0])
        self.assertEqual(whisper.step(self.s.device_id), 1)

    @staticmethod
    async def _speaker(tool, args, **kw):
        return "ok", {"volume": 50} if tool.endswith("status") else True

    async def test_asked_twice_for_something_else_it_stays_quiet(self):
        """Twice misunderstood, in a seminar: it may ask as often as it likes, and must not speak up."""
        whisper.keep(self.s.device_id, on=True)
        self.begin(replies=[handback.HandedBack("stop whispering")])
        for text in ("Shh, I'm still in the seminar.", "Shh, I'm still in the seminar.", "Over and out.", "Don't talk so much.", "I love how you whisper."):
            said, how = await self.says(text)
            self.assertIn("Did you mean: stop whispering?", said, text)
            self.assertEqual(how, ["-50"], text)
        self.assertTrue(whisper.on(self.s.device_id))

    async def test_a_no_leaves_it_and_it_is_asked_again(self):
        whisper.keep(self.s.device_id, on=True)
        self.begin(replies=["Normal voice mode is on."])
        for _ in range(2):
            self.assertIn("Did you mean", (await self.says("The seminar is over, you know."))[0])
            self.assertEqual((await self.says("No."))[1], ["-50"])
            self.assertTrue(whisper.on(self.s.device_id))

    async def test_what_the_model_says_of_voices_otherwise_stays(self):
        for on, asked, reply in ((False, "What do you think of my seminar?", "Speak normally and slowly."), (True, "What's a stage whisper?", "It's not whispering."),
                                 (True, "How should I talk to the students?", "Speak normally and slowly.")):
            whisper.keep(self.s.device_id, on=on)
            self.begin(replies=[reply])
            self.assertEqual((await self.says(asked))[0], reply)
            self.assertEqual(whisper.on(self.s.device_id), on)

    async def test_it_stays_on_in_the_next_conversation(self):
        await self.says("Whisper mode.")
        self.begin()
        self.assertTrue(self.s.endpointer.always)
        self.assertEqual((await self.says("What time is it?"))[1], ["-50"])

    async def test_how_to_end_it_is_said_the_first_few_times(self):
        told = []
        for _ in range(whisper.HINTS + 2):
            told.append("Say normal voice" in (await self.says("Whisper mode."))[0])
            await self.says("Stop whispering.")
        self.assertEqual(told, [True] * whisper.HINTS + [False] * 2)

    async def test_a_whisper_is_answered_in_one(self):
        self.assertEqual((await self.says("What time is it?", whispered=True))[1], ["-50"])
        self.assertFalse(whisper.on(self.s.device_id))
        self.assertEqual((await self.says("Why are you whispering?", whispered=True))[0],
                         "Because you did. To have me whisper all the time, say whisper mode.")
        self.assertEqual((await self.says("What time is it?"))[1], ["voice"])
        self.assertEqual(await self.says("Are you whispering?"), ("I'm not whispering. Say whisper mode, and I will.", ["voice"]))

    async def test_unless_they_said_otherwise(self):
        said, how = await self.says("Don't whisper back.", whispered=True)
        self.assertEqual((said, how), ("Okay, I won't whisper back. For a whisper, say whisper mode.", ["voice"]))
        self.assertEqual((await self.says("What time is it?", whispered=True))[1], ["voice"])
        self.begin()
        self.assertEqual((await self.says("What time is it?", whispered=True))[1], ["voice"])
        self.assertEqual((await self.says("Whisper mode.", whispered=True))[1], ["-50"])
        await self.says("Normal voice.")
        self.assertEqual((await self.says("Whisper back when I whisper.", whispered=True))[1], ["-50"])

    async def test_normal_voice_whispered_is_for_this_conversation(self):
        self.assertEqual(await self.says("Normal voice.", whispered=True), ("Okay, this is my normal voice again.", ["voice"]))
        self.assertEqual((await self.says("What time is it?", whispered=True))[1], ["voice"])
        self.begin()
        self.assertEqual((await self.says("What time is it?", whispered=True))[1], ["-50"])

    async def test_normal_voice_when_it_doesn_t_whisper_is_puck_s_own_again(self):
        self.assertEqual(self.s.command_for("Normal voice."), Command("voice_set", label="default"))
        self.assertEqual(self.s.command_for("Talk normally again.").kind, "voice_speed")

    async def test_louder_is_a_louder_whisper(self):
        self.s.device_tool = mock.AsyncMock(side_effect=AssertionError("the volume stays what it is"))
        await self.says("Whisper mode.")
        self.assertEqual(await self.says("Louder."), ("A bit louder. For my full voice, say normal voice.", ["-45"]))   # (once in a conversation)
        self.assertEqual(await self.says("I can't hear you."), ("A bit louder.", ["-40"]))
        self.assertEqual(await self.says("Whisper louder."), ("A bit louder.", ["-35"]))
        self.assertEqual(await self.says("Speak up."), ("I can't whisper any louder. For my full voice, say normal voice.", ["-35"]))
        for _ in range(whisper.LOUDEST - whisper.SOFTEST):
            said, how = await self.says("Quieter.")
        self.assertEqual((said, how), ("A bit softer.", ["-60"]))
        self.assertEqual((await self.says("Quieter."))[0], "I can't whisper any softer.")

    async def test_whisper_louder_when_it_doesn_t(self):
        said, how = await self.says("Whisper louder.")
        self.assertTrue(said.startswith("Okay, I'm whispering."))
        self.assertEqual(how, ["-45"])

    async def test_a_number_is_the_volume_as_ever(self):
        tools = self.s.device_tool = mock.AsyncMock(return_value=("ok", {"volume": 40, "gain": 30.0}))
        await self.says("Whisper mode.")
        await self.says("Volume 50 percent.")
        self.assertIn(mock.call("self.audio_speaker.set_volume", {"volume": 50}), tools.call_args_list)
        self.assertEqual(whisper.step(self.s.device_id), 0)

    async def test_full_volume_says_how_to_have_its_voice(self):
        """It may have been meant: they were whispered at for a day (2026-12-30)."""
        self.s.device_tool = mock.AsyncMock(return_value=("ok", {"volume": 40, "gain": 30.0}))
        self.assertEqual((await self.says("Full volume."))[0], "Volume 100 percent.")
        await self.says("Whisper mode.")
        self.assertEqual((await self.says("Volume 30 percent."))[0], "Volume 30 percent.")
        self.assertEqual((await self.says("Full volume."))[0], "Volume 100 percent. For my full voice, say normal voice.")
        self.assertTrue(whisper.on(self.s.device_id))
        self.assertEqual((await self.says("Full volume."))[0], "Volume 100 percent.", "once in a conversation")

    async def test_quiet_mode(self):
        self.assertEqual(self.s.command_for("Quiet screen.").kind, "screen_style")   # (that one names the screen)
        self.assertIn("I'm whispering", (await self.says("Quiet mode."))[0])
        self.assertTrue(whisper.on(self.s.device_id))

    async def test_it_says_that_it_is_still_on(self):
        for ago, news in ((60, False), (whisper.STILL_ON_AFTER_S + 60, True)):
            whisper.keep(self.s.device_id, on=True, used=time.time() - ago)
            self.begin()
            mark = len(self.ws.sent)
            await self.says("What time is it?")
            for _ in range(400):
                await asyncio.sleep(0.01)
            said = [o["text"] for _, k, o in self.ws.sent[mark:] if k == "json" and o.get("state") == "sentence_start"]
            self.assertEqual("I'm still whispering." in " ".join(said), news, said)
            self.assertLess(time.time() - whisper.kept(self.s.device_id)["used"], 60)

    async def test_and_the_next_time_if_the_answer_was_tapped_away(self):
        long_ago = time.time() - whisper.STILL_ON_AFTER_S - 60
        whisper.keep(self.s.device_id, on=True, used=long_ago)
        self.begin()
        self.s._said_so(False)   # (they said something: and tapped, so nothing of the news was said)
        await asyncio.sleep(0.05)
        self.assertEqual(whisper.kept(self.s.device_id)["used"], long_ago)
        self.begin()
        self.s._said_so(False)
        self.assertIn("I'm still whispering", self.s._still_whispering())
        await asyncio.sleep(0.05)
        self.assertLess(time.time() - whisper.kept(self.s.device_id)["used"], 60)
        self.assertEqual(self.s._still_whispering(), "")

    async def test_a_tap_hands_over_what_wasnt_noticed(self):
        await self.says("Whisper mode.")
        ears, asked = self.s.endpointer, []
        self.ctx.stt.transcribe = lambda audio: asked.append(len(audio) / IN_RATE) or "What time is it?"
        ears._since.extend([np.zeros(960, np.int16)] * 40)
        mark = len(self.ws.sent)
        await self.s.handle_text(json.dumps({"type": "listen", "state": "stop"}))
        for _ in range(300):
            await asyncio.sleep(0.01)
        self.assertEqual([round(s, 1) for s in asked], [2.4])
        self.assertTrue([o for _, k, o in self.ws.sent[mark:] if k == "json" and o.get("state") == "sentence_start"])

    async def test_and_with_no_words_in_it_the_watch_stops_listening(self):
        await self.says("Whisper mode.")
        self.ctx.stt.transcribe = lambda audio, keep_all=False: ""
        self.s.endpointer._since.extend([np.zeros(960, np.int16)] * 40)
        mark = len(self.ws.sent)
        await self.s.handle_text(json.dumps({"type": "listen", "state": "stop"}))
        for _ in range(300):
            await asyncio.sleep(0.01)
        self.assertIn("stop", [o.get("state") for _, k, o in self.ws.sent[mark:] if k == "json" and o.get("type") == "tts"])

    async def test_but_never_into_a_lab_entry(self):
        """The recognizer hears a word in one of twenty empty rooms: written down, it would be something nobody said."""
        await self.says("Whisper mode.")
        self.s._dictation = types.SimpleNamespace(over=False)
        self.addCleanup(setattr, self.s, "_dictation", None)
        self.s.endpointer._since.extend([np.zeros(960, np.int16)] * 40)
        self.assertIsNone(self.s._that_was_all())

    async def test_a_short_whisper_that_only_one_of_the_recognizers_heard(self):
        """Where Cohere makes nothing of it Parakeet often has it: but in a noise that hears words nobody said."""
        asked = []

        def transcribe(audio, keep_all=False):
            asked.append(keep_all)
            return "What time is it?" if keep_all else ""
        for ears, heard in (({"whispered": True}, True), ({"always": True}, True), ({}, False)):
            for name in ("whispered", "always"):
                setattr(self.s.endpointer, name, ears.get(name, False))
            self.ctx.stt.transcribe = transcribe
            self.assertEqual(self.s._recognizer()(np.zeros(16000, np.float32)), "What time is it?" if heard else "", ears)
            long = []
            self.ctx.stt.transcribe = lambda audio, keep_all=False: long.append(len(audio) / IN_RATE) or ""
            self.s._recognizer()(said_in(at(soft(1.6), -50), -70, before=2.5))
            self.assertEqual(long[0] < 3.0, heard)   # (and it gets the whisper, without the room around it)
        self.ctx.stt.transcribe = transcribe
        self.s.endpointer.whispered = True   # (the last one was. This one is still being said, and isn't)
        self.assertEqual(self.s._recognizer(still_talking=True)(np.zeros(16000, np.float32)), "")
        self.s.endpointer.lead = self.s.endpointer.soft
        self.assertEqual(self.s._recognizer(still_talking=True)(np.zeros(16000, np.float32)), "What time is it?")
        self.ctx.stt.transcribe = lambda audio, keep_all=False: "Thank you." if keep_all else ""
        self.assertEqual(self.s._recognizer()(np.zeros(16000, np.float32)), "")   # (that is what noise is heard as)

    async def test_a_plain_ear_will_do(self):
        """(What some of the tests give it, and what an older conversation has.)"""
        self.s.endpointer = Endpointer()
        self.voices.clear()
        await self.say("Whisper mode.")
        await self.say("What time is it?")
        self.assertEqual(set(self.voices), {-50 if self.BODY == "watch" else -36})
        self.assertIsNone(self.s._that_was_all())
        self.s._clear_ear()

    async def test_a_whisper_that_can_t_be_made_is_its_voice_no_louder(self):
        """Not at full voice, of all places, and not nothing either."""
        async def synthesize(text):
            return np.full(480, 8000, np.int16)
        await self.says("Whisper mode.")
        self.ctx.synthesize = synthesize
        with mock.patch.object(whisper, "spoken", side_effect=ValueError("nonsense")), self.assertLogs("puck_server.whisper", "ERROR"):
            said, how = await self.says("What time is it?")
        self.assertTrue(said)
        self.assertLess(max(int(h) for h in how), 8000 * 0.25)
        self.assertGreater(min(int(h) for h in how), 0)

    async def test_what_isn_t_about_it_isn_t_looked_at_twice(self):
        with mock.patch.object(commands, "in_one_breath", side_effect=AssertionError("read once more, for nothing")):
            self.assertIsNone(self.s._about_whispering("Set a timer for ten minutes and note that the gel started."))

    async def test_not_being_able_to_write_it_down_is_said(self):
        with mock.patch.object(whisper, "keep", side_effect=OSError("disk full")), self.assertLogs("puck_server.whisper", "ERROR"):
            self.assertEqual((await self.says("Whisper mode."))[0], "Sorry, I couldn't change that.")

    async def test_a_full_disk_keeps_nobody_in_it(self):
        """"Normal voice." got "Sorry, I couldn't change that.", whispered, as often as they said it (a review, 2027-01-01)."""
        self.addCleanup(lambda: whisper._unwritten.clear())
        NOT_KEPT = " But I couldn't write that down, so it's only until I'm restarted."

        def full(made, to, really=os.replace):
            if Path(to) == whisper.PATH:
                raise OSError(28, "No space left on device")
            return really(made, to)
        await self.says("Whisper mode.")
        with mock.patch.object(os, "replace", full), self.assertLogs("puck_server.whisper", "WARNING"):
            self.assertEqual(await self.says("Normal voice."), ("Okay, this is my normal voice again." + NOT_KEPT, ["voice"]))
            self.assertEqual((await self.says("What time is it?"))[1], ["voice"])
            self.begin()   # (in the next conversation too)
            self.assertEqual((await self.says("What time is it?"))[1], ["voice"])
            said, how = await self.says("Whisper mode.")
            self.assertTrue(said.startswith("Okay, I'm whispering.") and said.endswith(NOT_KEPT), said)
            self.assertEqual(how, ["-50"])
            self.assertEqual((await self.says("Whisper mode."))[0], "I'm whispering already. For my full voice, say normal voice.")   # (nothing new, and nothing more about the disk)
            async def and_used(cmd, really=self.s._whisper_on):   # (and that is noted while it says so: "... But I couldn't write that down" again, now and then)
                whisper.keep(self.s.device_id, used=1.0)
                async for line in really(cmd):
                    yield line
            with mock.patch.object(self.s, "_whisper_on", and_used):
                self.assertEqual((await self.says("Whisper mode."))[0], "I'm whispering already. For my full voice, say normal voice.")
            for _ in range(200):   # (that it was used is noted behind the scenes, and has its file this very moment, now and then)
                if not (left := [p.name for p in whisper.PATH.parent.glob(".whisper.*")]):
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(left, [])
        self.assertEqual(await self.says("Normal voice."), ("Okay, this is my normal voice again.", ["voice"]))   # (there is room again)
        self.assertEqual((whisper._unwritten, json.loads(whisper.PATH.read_text())[self.s.device_id]["on"]), ({}, False))


class OnTheBench(InAConversation):
    """The puck: its whisper is as loud as its volume makes it, and it can't tell theirs."""

    BODY = "puck"

    async def says(self, text, whispered=False):
        said, how = await super().says(text, whispered=False)
        return said, [{"-36": "-50", "-31": "-45", "-26": "-40", "-21": "-35", "-46": "-60"}.get(h, h) for h in how]

    test_a_whisper_is_answered_in_one = test_unless_they_said_otherwise = None
    test_normal_voice_whispered_is_for_this_conversation = test_and_with_no_words_in_it_the_watch_stops_listening = None
    test_how_it_was_said_is_known_before_puck_listens_on = None

    async def test_quiet_mode(self):
        self.assertEqual(self.s.command_for("Quiet mode.").kind, "screen_style")   # (the calm screen it has had all along)
        self.assertFalse(whisper.on(self.s.device_id))

    async def test_whisper_back_is_the_watch_s(self):
        self.assertIn("On your watch", (await self.says("Whisper back when I whisper."))[0])


class TheEarOfEachBody(quick.Case):
    async def test_the_hello_decides(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(whisper, "PATH", Path(folder) / "whisper.json"):
            whisper.keep("quiet", on=True)
            for device, body, always, beside in (("w", "watch", False, True), ("p", "puck", False, False), ("quiet", "watch", True, True)):
                s = session.Session(PuckWS(), Recorder(), device)
                s.body = bodies.Body(kind=body)
                ears = s._ears(Endpointer())
                self.assertEqual((ears.always, ears.beside), (always, beside), device)


if __name__ == "__main__":
    unittest.main()
