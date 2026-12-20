"""Measuring the room, and what Puck says it means for hearing "Hey Puck"."""

import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from puck_server import commands, roomnoise
from puck_server.audio import IN_RATE


def noise(seconds: float, level_db: float, swing_db: float = 0.0, seed: int = 3) -> np.ndarray:
    """A recording of a room at `level_db`, optionally coming and going by `swing_db`."""
    rng = np.random.default_rng(seed)
    samples = int(seconds * IN_RATE)
    amplitude = 10 ** (level_db / 20)
    sound = rng.normal(0, amplitude, samples).astype(np.float32)
    if swing_db:
        # Half the recording louder: a centrifuge spinning up, a conversation next door.
        sound[samples // 2:] *= 10 ** (swing_db / 20)
    return np.clip(sound, -1.0, 1.0)


class Measuring(unittest.TestCase):
    def test_the_floor_is_the_room(self):
        room = roomnoise.measure(noise(10, -60))
        self.assertAlmostEqual(room.floor_db, -60, delta=2)
        self.assertAlmostEqual(room.seconds, 10, delta=0.1)

    def test_a_steady_room_is_called_steady(self):
        room = roomnoise.measure(noise(10, -65))
        self.assertEqual(room.steadiness, "steady")
        self.assertLess(room.spread_db, roomnoise.STEADY_DB)

    def test_a_room_that_comes_and_goes_is_called_lively(self):
        room = roomnoise.measure(noise(10, -70, swing_db=15))
        self.assertEqual(room.steadiness, "lively")
        self.assertGreater(room.spread_db, roomnoise.LIVELY_DB)

    def test_nothing_recorded_is_not_a_measurement(self):
        room = roomnoise.measure(np.zeros(10, dtype=np.float32))
        self.assertEqual(room.seconds, 0.0)
        self.assertEqual(room.floor_db, -120.0)

    def test_the_words_match_the_numbers(self):
        for floor, word in ((-80, "very quiet"), (-65, "quiet"), (-55, "a bit noisy"),
                            (-45, "noisy"), (-30, "loud")):
            self.assertEqual(roomnoise.describe_room(floor), word, floor)


class WhatItMeans(unittest.TestCase):
    def room(self, floor=-65.0, loud=None):
        return roomnoise.Room(seconds=60.0, floor_db=floor, median_db=floor + 1,
                              loud_db=loud if loud is not None else floor + 2,
                              peak_db=floor + 20, when="2026-12-14T18:00:00")

    def test_plenty_of_headroom_is_said_to_be_plenty(self):
        said = " ".join(roomnoise.say(self.room(-70), speech_db=-40))
        self.assertIn("30 dB above the room", said)
        self.assertIn("plenty", said)

    def test_thin_headroom_warns(self):
        said = " ".join(roomnoise.say(self.room(-55), speech_db=-40))
        self.assertIn("workable but thin", said)

    def test_too_little_headroom_says_no_setting_fixes_it(self):
        # The honest answer: gain moves speech and noise together.
        said = " ".join(roomnoise.say(self.room(-45), speech_db=-40))
        self.assertIn("too little", said)
        self.assertIn("No setting on my side fixes that", said)

    def test_it_compares_with_last_time(self):
        before = self.room(-70)
        said = " ".join(roomnoise.say(self.room(-55), before=before))
        self.assertIn("15 dB louder than last time", said)
        same = " ".join(roomnoise.say(self.room(-69), before=before))
        self.assertIn("about the same as last time", same)

    def test_without_a_voice_it_says_nothing_about_hearing(self):
        said = " ".join(roomnoise.say(self.room(-65)))
        self.assertNotIn("above the room", said)


class Keeping(unittest.TestCase):
    def test_it_remembers_so_the_next_one_can_compare(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first = roomnoise.measure(noise(5, -70), when=datetime(2026, 12, 14, 9, 0))
            roomnoise.save(first, folder)
            self.assertIsNotNone(roomnoise.last(folder))
            self.assertAlmostEqual(roomnoise.last(folder).floor_db, first.floor_db, places=3)
            second = roomnoise.measure(noise(5, -50), when=datetime(2026, 12, 14, 18, 0))
            roomnoise.save(second, folder)
            self.assertAlmostEqual(roomnoise.last(folder).floor_db, second.floor_db, places=3)
            self.assertEqual(len(json.loads((folder / "room-noise.json").read_text())), 2)

    def test_nothing_saved_yet_is_not_an_error(self):
        with TemporaryDirectory() as tmp:
            self.assertIsNone(roomnoise.last(Path(tmp)))

    def test_a_broken_file_is_not_an_error(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "room-noise.json").write_text("{not json")
            self.assertIsNone(roomnoise.last(folder))
            self.assertIsNotNone(roomnoise.save(roomnoise.measure(noise(2, -60)), folder))

    def test_the_note_says_the_numbers_and_what_they_mean(self):
        with TemporaryDirectory() as tmp:
            room = roomnoise.measure(noise(60, -62))
            text = roomnoise.report(room, None, -35.0, Path("20261214-180000.wav"))
            self.assertIn("Floor (the room itself)", text)
            self.assertIn("dB above the room", text)
            self.assertIn("20261214-180000.wav", text)
            self.assertIn("false-wakes-per-hour", text)
            path = roomnoise.write_report(text, Path(tmp))
            self.assertTrue(path.read_text().startswith("# Room noise"))


class Asking(unittest.TestCase):
    def test_how_it_is_asked_for(self):
        for text in ("calibrate room noise", "calibrate the room", "measure the room noise",
                     "check the background noise", "measure the ambient noise", "profile the room"):
            cmd = commands.parse(text)
            self.assertEqual(cmd.kind if cmd else None, "calibrate_room", text)

    def test_it_is_not_the_other_measurements(self):
        self.assertEqual(commands.parse("calibrate your mic").kind, "mic_calibrate")
        self.assertEqual(commands.parse("record background noise").kind, "record_noise")
        self.assertEqual(commands.parse("how loud is it in here").kind, "noise")

    def test_the_bench_is_not_the_room(self):
        for text in ("measure 50 microlitres", "check the gel", "measure the plate"):
            cmd = commands.parse(text)
            self.assertNotEqual(cmd.kind if cmd else None, "calibrate_room", text)


if __name__ == "__main__":
    unittest.main()
