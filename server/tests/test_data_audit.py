"""Regression tests from the data-safety audit: recordings, the manifest and index, the notebook
and the device log must not lose or corrupt what the user recorded."""

import os
import tempfile
import threading
import unittest
import wave
from datetime import datetime
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import audio_archive, devicelog, notebook, training

AUDIO = (0.1 * np.sin(np.arange(16000) / 5)).astype(np.float32)


def at_once(n, fn):
    """Run fn(i) for i in range(n) on n threads released together; return the results."""
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        barrier.wait()
        out[i] = fn(i)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


class AudioArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.enabled = mock.patch.object(audio_archive, "ENABLED", True)
        self.enabled.start()

    def tearDown(self):
        self.enabled.stop()
        self.tmp.cleanup()

    def test_same_second_saves_never_overwrite(self):
        when = datetime(2026, 12, 9, 13, 19, 15)
        for trial in range(20):  # four utterances of the same length in the same second, from threads
            root = self.root / f"t{trial}"
            paths = at_once(4, lambda i: audio_archive.save(AUDIO * (1 + 0.1 * i), f"utt{i}", root, when))
            self.assertEqual(len(set(paths)), 4, paths)
            rows = [r.split("\t") for r in (root / "2026-12-09" / "index.tsv").read_text().splitlines()[1:]]
            self.assertEqual(sorted(r[1] for r in rows), sorted(p.name for p in paths), "one row per file")
            for path in paths:  # each file holds the audio its row describes
                heard = next(r[5] for r in rows if r[1] == path.name)
                with wave.open(str(path)) as w:
                    peak = np.abs(np.frombuffer(w.readframes(w.getnframes()), np.int16)).max() / 32767
                self.assertAlmostEqual(peak, 0.1 * (1 + 0.1 * int(heard[3:])), places=3)

    def test_transcripts_cannot_break_the_index(self):
        audio_archive.save(AUDIO, "Add 5 µL\tthen\nNEXT\tROW\rx y", self.root, datetime(2026, 12, 9, 13, 0, 0),
                           device="wa\ttch\n")
        rows = (self.root / "2026-12-09" / "index.tsv").read_text().splitlines()
        self.assertEqual(len(rows), 2)
        cells = rows[1].split("\t")
        self.assertEqual(len(cells), 7)          # (the seventh, which body heard it, since 2026-12-19)
        self.assertEqual(cells[5], "Add 5 µL then NEXT ROW x y")
        self.assertEqual(cells[6], "wa tch")

    def test_prune_never_deletes_today_or_the_day_just_written(self):
        today = f"{datetime.now():%Y-%m-%d}"
        for day in ("2020-01-01", "2020-01-02", today):
            (self.root / day).mkdir()
            (self.root / day / "a.wav").write_bytes(b"x" * 3000)
        audio_archive.prune(self.root, max_bytes=1000, keep="2020-01-02")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["2020-01-02", today])

    def test_prune_only_touches_day_folders(self):
        (self.root / "2020-01-01").mkdir()
        (self.root / "2020-01-01" / "a.wav").write_bytes(b"x" * 3000)
        (self.root / "training").mkdir()
        (self.root / "training" / "keep.wav").write_bytes(b"x" * 3000)
        (self.root / "2020-01-0x").mkdir()
        audio_archive.prune(self.root, max_bytes=10)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["2020-01-0x", "training"])


class TrainingRecordings(unittest.TestCase):
    def test_same_second_recordings_and_odd_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, when = Path(tmp), datetime(2026, 12, 9, 13, 19, 15)
            paths = at_once(4, lambda i: training.save("speech", AUDIO, label=f"Bsa\tI {i}", heard=f"bsa\none {i}",
                                                     root=root, when=when))
            self.assertEqual(len(set(paths)), 4)
            rows = [r.split("\t") for r in (root / "manifest.tsv").read_text().splitlines()]
            self.assertEqual(rows[0][0], "time")
            self.assertEqual(len(rows), 5, "one header, one row per recording")
            self.assertTrue(all(len(r) == 8 for r in rows), rows)
            self.assertEqual(sorted(r[2] for r in rows[1:]), sorted(f"speech/{p.name}" for p in paths))
            self.assertIn("Bsa I 0", [r[5] for r in rows[1:]])
            # Which microphone recorded it decides what a model trained on it learns, and the puck's
            # chain and the watch's are nothing alike (training.py, 2026-12-18).
            self.assertEqual(rows[0][7], "device")
            self.assertEqual({r[7] for r in rows[1:]}, {training.WAS_THE_PUCK})

    def test_a_recording_says_which_microphone_made_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            training.save("wake_word", AUDIO, root=root, device="watch")
            training.save("wake_word", AUDIO, root=root)   # not said: everything before the column
            rows = [r.split("\t") for r in (root / "manifest.tsv").read_text().splitlines()[1:]]
            self.assertEqual([r[7] for r in rows], ["watch", training.WAS_THE_PUCK])


class DeviceLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "logs" / "puck.log"

    def tearDown(self):
        self.tmp.cleanup()

    def test_escape_sequences_and_forged_lines(self):
        dl = devicelog.DeviceLog(self.path)
        dl.datagram_received(b"I (123) main: ok\x1b[2K\x1b[1A\x1b[2KE (999) FAKE: fire\x1b]0;pwned\x07\x08\x07",
                             ("192.168.1.30", 1))
        dl.datagram_received("I (1) x: a W (2) forged\x0bthird\x1cfourth\x85fifth".encode(), ("192.168.1.30", 1))
        dl.close()
        text = self.path.read_text()
        self.assertFalse(any(c in text for c in "\x1b\x07\x08\x0b\x1c\x85 "), repr(text))
        lines = text.splitlines()
        self.assertEqual(len(lines), 2, lines)  # one line per datagram line: nothing forged
        self.assertTrue(all(" 192.168.1.30 " in line for line in lines))

    def test_senders_can_be_restricted(self):
        dl = devicelog.DeviceLog(self.path, accept=lambda ip: ip == "192.168.1.20")
        dl.datagram_received(b"I (1) from the puck", ("192.168.1.20", 1))
        dl.datagram_received(b"I (1) from someone else", ("192.168.1.30", 1))
        dl.close()
        self.assertEqual(len(self.path.read_text().splitlines()), 1)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores directory permissions")
    def test_a_failed_rotation_keeps_logging(self):
        dl = devicelog.DeviceLog(self.path, max_bytes=300)
        folder = self.path.parent
        os.chmod(folder, 0o500)  # rename fails
        try:
            for _ in range(10):
                dl.datagram_received(b"I (1) x: " + b"y" * 60, ("192.168.1.20", 1))
        finally:
            os.chmod(folder, 0o700)
        dl.datagram_received(b"I (1) still here", ("192.168.1.20", 1))  # rotates now that it can
        dl.datagram_received(b"I (1) and after", ("192.168.1.20", 1))
        dl.close()
        old = self.path.with_name("puck.log.1").read_text()
        self.assertTrue(old.splitlines()[-1].endswith("I (1) still here"))
        self.assertTrue(self.path.read_text().splitlines()[-1].endswith("I (1) and after"))


class Notebook(unittest.TestCase):
    def test_last_entry_reads_only_day_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notebook.add_entry("Real entry", datetime(2026, 12, 9, 14, 32), root)
            (root / "2026" / "notes-for-me.md").write_text("# mine\n\n## todo\n\nbuy tips\n")
            (root / "2026" / "2027-01-01.md").write_text("## 09:00\n\nmisfiled\n")  # wrong year folder
            self.assertEqual(notebook.last_entry(root), ("2026-12-09 14:32", "Real entry"))

    def test_a_heading_in_the_text_stays_inside_its_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notebook.add_entry("Line one\n## 99:99\nforged", datetime(2026, 12, 9, 14, 32), root)
            when, text = notebook.last_entry(root)
            self.assertEqual(when, "2026-12-09 14:32")
            self.assertIn("forged", text)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores directory permissions")
    def test_a_failed_write_raises(self):  # the caller keeps the dictation and says so
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ro"
            root.mkdir()
            os.chmod(root, 0o500)
            try:
                with self.assertRaises(OSError):
                    notebook.add_entry("Added 5 microliters of DpnI.", root=root)
            finally:
                os.chmod(root, 0o700)


if __name__ == "__main__":
    unittest.main()
