"""The utterance archive: WAV + index, and the size cap."""

import tempfile
import unittest
import wave
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import audio_archive


class Archive(unittest.TestCase):
    def test_saved_with_an_index_line(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audio_archive, "ENABLED", True):
            audio = (0.1 * np.sin(np.arange(16000) / 5)).astype(np.float32)
            path = audio_archive.save(audio, "Hey Puck.", Path(tmp), datetime(2026, 12, 9, 13, 19, 15))
            self.assertEqual(path.name, "131915-001.0s.wav")
            with wave.open(str(path)) as w:
                self.assertEqual((w.getframerate(), w.getnframes()), (16000, 16000))
            index = (Path(tmp) / "2026-12-09" / "index.tsv").read_text().splitlines()
            self.assertEqual(index[0].split("\t")[0], "time")
            self.assertEqual(index[1].split("\t")[5], "Hey Puck.")   # where the review reads it
            self.assertTrue(index[1].endswith("\tHey Puck.\t"))      # and no device was named
            self.assertAlmostEqual(float(index[1].split("\t")[3]), -23.0, delta=0.5)  # 0.1 sine RMS

    def test_which_body_heard_it(self):
        """Last on the line, so that what reads the index by position (the nightly review) is unchanged,
        and read back the same from a day begun before the column existed."""
        import csv
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audio_archive, "ENABLED", True):
            day = Path(tmp) / "2026-12-19"
            day.mkdir()
            (day / "index.tsv").write_text("time\tfile\tseconds\tlevel_dbfs\tpeak\theard\n"
                                           "09:00:00\t090000-005.0s.wav\t5.00\t-35.0\t0.1\tfrom before\n")
            audio = (0.1 * np.sin(np.arange(16000) / 5)).astype(np.float32)
            audio_archive.save(audio, "Hey Puck.", Path(tmp), datetime(2026, 12, 19, 13, 0, 0), device="watch")
            fresh = Path(tmp) / "2026-12-20"
            audio_archive.save(audio, "Hi.", Path(tmp), datetime(2026, 12, 20, 9, 0, 0), device="sim")
            for folder, want in ((day, ["", "watch"]), (fresh, ["sim"])):
                with open(folder / "index.tsv", newline="") as f:
                    rows = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
                self.assertEqual([audio_archive.row_device(r) for r in rows], want)
                self.assertTrue(all(len(line.split("\t")) >= 6 for line in
                                    (folder / "index.tsv").read_text().splitlines()))

    def test_off_saves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audio_archive, "ENABLED", False):
            self.assertIsNone(audio_archive.save(np.ones(100, np.float32), "", Path(tmp)))

    def test_oldest_days_go_first_over_the_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            for day in ("2026-12-07", "2026-12-08", "2026-12-09"):
                (Path(tmp) / day).mkdir()
                (Path(tmp) / day / "a.wav").write_bytes(b"x" * 1000)
            audio_archive.prune(Path(tmp), max_bytes=2500)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["2026-12-08", "2026-12-09"])


if __name__ == "__main__":
    unittest.main()
