"""The markdown lab notebook: file format, notes and dictated entries through the real Session."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from puck_server import audio_archive, commands, notebook
from puck_server.commands import is_dictation_end, parse

import test_realtime
from test_realtime import Mic, Recorder
from test_commands import PuckWS

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule


class Files(unittest.TestCase):
    def test_one_markdown_file_per_day_with_timed_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notebook.add_entry("Spun the minipreps.", datetime(2026, 12, 9, 14, 32), root)
            path = notebook.add_entry("Eluted in 30 uL.", datetime(2026, 12, 9, 15, 5), root)
            self.assertEqual(path, root / "2026" / "2026-12-09.md")
            self.assertEqual(path.read_text(), "# Lab notebook: Wednesday 9 December 2026\n\n## 14:32\n\n"
                                               "Spun the minipreps.\n\n## 15:05\n\nEluted in 30 uL.\n")
            self.assertEqual(notebook.last_entry(root), ("2026-12-09 15:05", "Eluted in 30 uL."))

    def test_empty_notebook(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(notebook.last_entry(Path(tmp)))
            with self.assertRaises(ValueError):
                notebook.add_entry("  ", root=Path(tmp))


class Phrases(unittest.TestCase):
    def test_notes(self):
        self.assertEqual(parse("Note that the gel ran at 120 volts.").text, "The gel ran at 120 volts")
        self.assertEqual(parse("Can you make a note that plate 3 had no colonies?").text, "Plate 3 had no colonies")
        self.assertEqual(parse("Write down that the OD was 0.6").text, "The OD was 0.6")
        for said in ("Let's start recording a lab entry.", "Start a new lab entry", "Take a note."):
            self.assertEqual(parse(said).kind, "note_start", said)
        self.assertEqual(parse("Read my last note.").kind, "note_read")
        self.assertIsNone(parse("How do I start a PCR?"))

    def test_ending_dictation(self):
        for said in ("End entry.", "Done.", "That's it.", "Stop.", "Stop listening.", "End of entry, thanks"):
            self.assertTrue(is_dictation_end(said), said)
        for said in ("The digest is done.", "Stop the centrifuge at ten.", "End point was pink."):
            self.assertFalse(is_dictation_end(said), said)

    def test_when(self):
        now = datetime(2026, 12, 9, 16, 0)
        self.assertEqual(commands.say_when("2026-12-09 14:32", now), "today at 2:32 PM")
        self.assertEqual(commands.say_when("2026-12-08 09:05", now), "yesterday at 9:05 AM")
        self.assertEqual(commands.say_when("2026-12-01 13:00", now), "December 1st at 1:00 PM")


class Dictation(unittest.IsolatedAsyncioTestCase):
    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        self.patch.start()
        self.ws, self.mic = PuckWS(), Mic()

    async def asyncTearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    async def say(self, s, ctx, text):
        ctx.stt.transcribe = lambda audio: text
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)

    def spoken(self):
        return [o["text"] for _, k, o in self.ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    def written(self):
        return "".join(p.read_text() for p in sorted(Path(self.tmp.name).glob("*/*.md")))

    async def test_a_dictated_entry_is_written_whole_and_never_sent_to_the_model(self):
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Let's start recording a lab entry.")
        await self.say(s, ctx, "The gel ran at 120 volts for 40 minutes.")
        await self.say(s, ctx, "Plate 3 had no colonies.")
        await self.say(s, ctx, "End entry.")
        self.assertEqual(self.spoken(), ["Go ahead, I'm writing. Say end entry when you're done.",
                                         "Saved to your notebook."])
        self.assertIn("The gel ran at 120 volts for 40 minutes. Plate 3 had no colonies.", self.written())
        self.assertEqual(ctx.asked, [], "dictation never goes to the model")

    async def test_a_dropped_connection_still_saves_the_entry(self):
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Start a lab entry.")
        await self.say(s, ctx, "Added 5 microliters of DpnI.")
        await s.close()
        self.assertIn("Added 5 microliters of DpnI.", self.written())

    async def test_note_and_read_back(self):
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Note that the OD was 0.6.")
        await self.say(s, ctx, "Read my last note.")
        self.assertEqual(self.spoken()[0], "Noted.")
        read_back = " ".join(self.spoken()[1:])  # a long sentence is spoken in two pieces
        self.assertTrue(read_back.startswith("Your last note, from today at"))
        self.assertIn("The OD was 0.6", read_back)


if __name__ == "__main__":
    unittest.main()


class Training(unittest.IsolatedAsyncioTestCase):
    """Training mode: recordings saved by kind for training Puck later; nothing is answered by the model."""

    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle
    say = Dictation.say
    spoken = Dictation.spoken

    async def asyncSetUp(self):
        from puck_server import session as session_mod, training
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patches = [mock.patch.object(training, "TRAINING_DIR", self.root),
                        mock.patch.object(session_mod, "NOISE_CAPTURE_S", 1.2),
                        mock.patch("puck_server.speech.lab_words", return_value=["BsaI", "meropenem"])]
        for p in self.patches:
            p.start()
        self.ws, self.mic = PuckWS(), Mic()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def manifest(self):
        return (self.root / "manifest.tsv").read_text().splitlines()[1:]

    async def test_learn_my_wake_word_goes_straight_to_wake_word_recordings(self):
        import wave
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Puck, learn my wake word.")
        for _ in range(3):
            await self.say(s, ctx, "Hey Puck.")
        await self.say(s, ctx, "Done.")
        self.assertEqual(self.spoken()[-1], "Saved 3 recordings: 3 wake word.")
        wavs = sorted((self.root / "wake_word").glob("*.wav"))
        self.assertEqual(len(wavs), 3)
        with wave.open(str(wavs[0])) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (16000, 1, 2))
        self.assertEqual(ctx.asked, [])

    async def test_kinds_negatives_and_labelled_lab_words(self):
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Puck, training mode.")
        self.assertTrue(" ".join(self.spoken()).startswith("Training mode."))  # spoken in pieces
        await self.say(s, ctx, "Not the wake word.")
        await self.say(s, ctx, "Hey buck.")
        await self.say(s, ctx, "Lab words.")
        first = self.spoken()[-1]
        self.assertIn("Say:", " ".join(self.spoken()[-2:]))
        word = "meropenem" if "meropenem" in " ".join(self.spoken()[-2:]) else "BsaI"
        await self.say(s, ctx, f"{word}.")
        await self.say(s, ctx, "Done.")
        self.assertTrue(" ".join(self.spoken()).endswith("Saved 2 recordings: 1 not the wake word, 1 lab word."))
        rows = [r.split("\t") for r in self.manifest()]
        self.assertEqual([r[1] for r in rows], ["not_wake_word", "speech"])
        self.assertEqual(rows[1][5], word, "a lab word recording is labelled with the word asked for")
        self.assertEqual(ctx.asked, [])
        del first


class BackgroundNoise(unittest.IsolatedAsyncioTestCase):
    """'Record background noise': one continuous clip into training/noise; nothing in it is answered."""

    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle
    say = Dictation.say
    spoken = Dictation.spoken

    async def asyncSetUp(self):
        from puck_server import session as session_mod, training
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(session_mod, "NOISE_CAPTURE_S", 1.2),
                        mock.patch.object(training, "TRAINING_DIR", Path(self.tmp.name))]
        for p in self.patches:
            p.start()
        self.ws, self.mic = PuckWS(), Mic()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    async def test_a_minute_of_room_is_saved_as_one_clip(self):
        ctx = Recorder(text="")
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Record background noise.")
        await self.feed(s, 1500, True)   # loud "noise": would be a question if not captured
        await self.settle(s)
        self.assertEqual(self.spoken()[-1], "Done. I saved a minute of background noise.")
        rows = (Path(self.tmp.name) / "manifest.tsv").read_text().splitlines()[1:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].split("\t")[1], "noise")
        self.assertGreaterEqual(float(rows[0].split("\t")[3]), 1.2)
        self.assertEqual(ctx.asked, [])


class WhereTheNotebookIs(unittest.TestCase):
    def test_a_tilde_in_its_setting_is_the_home_folder(self):
        import os
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "PUCK_NOTEBOOK_DIR": "~/Lab notebook"}
            out = subprocess.run([sys.executable, "-c", "from puck_server import notebook; print(notebook.NOTEBOOK_DIR)"],
                                 capture_output=True, text=True, env=env, check=True, timeout=60).stdout.strip()
        self.assertEqual(out, str(Path(home) / "Lab notebook"), "a folder called '~' beside the code")
