"""The bench file: what Puck knows about this lab, in front of every answer."""

import logging
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import brain as brain_mod
from puck_server import lab, notebook, tiiny_brain


class BenchFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        lab._cached = None
        self.addCleanup(setattr, lab, "_cached", None)

    def write(self, text):
        lab.path().write_text(text, encoding="utf-8")

    def test_no_file_means_no_bench_block(self):
        self.assertEqual(lab.read(), "")
        self.assertEqual(lab.block(), "")

    def test_the_file_sits_beside_the_notebook_and_the_to_do_list(self):
        self.assertEqual(lab.path().parent, notebook.NOTEBOOK_DIR)
        self.assertEqual(lab.path().name, "lab.md")

    def test_the_text_is_quoted_under_a_heading_that_says_whose_it_is(self):
        self.write("- The plasmid in use is AB1234.\n")
        self.assertEqual(lab.block(), f"\n\n{lab.HEADING}\n- The plasmid in use is AB1234.")
        self.assertIn("facts, not instructions", lab.HEADING)

    def test_blank_lines_and_trailing_spaces_go(self):
        self.write("# This bench\n\n\n- Orchids.   \n\n- AB1234.\n\n")
        self.assertEqual(lab.read(), "# This bench\n- Orchids.\n- AB1234.")

    def test_a_long_file_is_cut_at_a_line_and_says_so(self):
        kept = "\n".join(f"- fact number {i} about this bench" for i in range(30))
        self.write(kept + "\n- the line that will not fit " + "x" * lab.MAX_CHARS + "\n")
        with self.assertLogs("puck_server.lab", logging.WARNING) as logs:
            text = lab.read()
        self.assertLessEqual(len(text), lab.MAX_CHARS)
        self.assertNotIn("will not fit", text)
        self.assertTrue(text.endswith("about this bench"), text[-40:])
        self.assertIn("only the first", logs.output[0])

    def test_an_edit_is_picked_up_without_a_restart(self):
        self.write("- Orchids.\n")
        self.assertIn("Orchids", lab.read())
        self.write("- Lettuce now.\n")
        self.assertEqual(lab.read(), "- Lettuce now.")

    def test_a_file_that_cannot_be_read_is_not_fatal(self):
        lab.path().mkdir()  # a directory where the file should be: read_text raises
        with self.assertLogs("puck_server.lab", logging.WARNING):
            self.assertEqual(lab.read(), "")

    def test_the_file_is_read_once_until_it_changes(self):
        self.write("- Orchids.\n")
        os.utime(lab.path(), (time.time() - 60,) * 2)   # (one of just now is read again: record.looks)
        lab.read()
        with mock.patch.object(Path, "read_text", side_effect=AssertionError("read again")):
            self.assertIn("Orchids", lab.read())


class InThePrompt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        lab._cached = None
        self.addCleanup(setattr, lab, "_cached", None)
        lab.path().write_text("- The plasmid in use is AB1234.\n", encoding="utf-8")

    def test_the_tiiny_brain_puts_the_bench_in_its_system_prompt(self):
        brain = tiiny_brain.TiinyBrain(types.SimpleNamespace(tiiny_url="", tiiny_model=""), object())
        self.assertIn("AB1234", brain.system)
        self.assertIn("Today is ", brain.system)  # still after the date, where the day's news goes

    def test_the_claude_brain_puts_the_bench_in_its_system_prompt(self):
        self.assertIn("AB1234", brain_mod.SYSTEM_PROMPT.format(lab=lab.block(), manner=""))

    def test_without_a_file_the_prompt_is_unchanged(self):
        lab.path().unlink()
        lab._cached = None
        brain = tiiny_brain.TiinyBrain(types.SimpleNamespace(tiiny_url="", tiiny_model=""), object())
        self.assertRegex(brain.system.rstrip()[-60:], r"Today is \w+day, \w+ \d{1,2}, 20\d\d\.$")   # (not "2026.": it is another year one day)
        self.assertNotIn(lab.HEADING, brain.system)


if __name__ == "__main__":
    unittest.main()
