"""Puck reads its own release notes aloud, and never goes to the web for them (2026-12-18).

The hole these exist for: asked "What's new with the latest update?", Puck searched for 'Puck OS latest
update changelog 2026', got GitHub pages for a React component editor that happens to be called Puck,
and said "Those results are for a different project called Puck, a visual editor for React". Honest,
and nothing to do with the question -- Puck's releases are beside its code and are not on the web.
"""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import changelog, commands

NOTES = """# Puck Changelog

> Some preamble that is not a release.

---

## [1.6.8] — 2026-12-18

### Bug fixes

- **Walking to the flow hood ended a training session.** It died seventy seconds in, nowhere near
  any timeout, because the watch face took over with the display still lit.

- **A session that broke off could never be picked up on the watch.** Puck waited for a wake word
  the watch has not got.

### New features

- **Something new.** With a body nobody has to hear.

- **A second new thing.** So there is more than one answer's worth to read.

- **A third new thing.** Which is what makes the batching worth testing.

## [1.6.7] — 2026-12-14

### Bug fixes

- **An older thing.** Said differently.
"""


class ReadingTheNotes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "CHANGELOG.md"
        self.path.write_text(NOTES, encoding="utf-8")

    def test_the_newest_release_comes_first(self):
        rs = changelog.releases(self.path)
        self.assertEqual([r.version for r in rs], ["1.6.8", "1.6.7"])
        self.assertEqual(changelog.latest(self.path).version, "1.6.8")

    def test_the_preamble_is_not_a_release(self):
        self.assertEqual(len(changelog.releases(self.path)), 2)

    def test_sections_keep_the_order_they_are_written_in(self):
        latest = changelog.latest(self.path)
        self.assertEqual([name for name, _ in latest.sections], ["Bug fixes", "New features"])
        self.assertEqual(len(latest.headlines), 5)

    def test_a_headline_is_the_bold_part_only(self):
        """The rest of the bullet is for reading here, not for hearing."""
        heads = changelog.latest(self.path).headlines
        self.assertEqual(heads[0], "Walking to the flow hood ended a training session.")
        for said in heads:
            self.assertNotIn("*", said)
            self.assertNotIn("`", said)
            self.assertNotIn("\n", said)

    def test_what_kind_of_release_it_was(self):
        self.assertEqual(changelog.latest(self.path).counted(), "two bug fixes and three new features")

    def test_when_it_went_out_is_said_not_spelled(self):
        """An ISO date read by the voice is a string of digits nobody follows."""
        r = changelog.latest(self.path)
        self.assertEqual(r.when(date(2026, 12, 18)), "today")
        self.assertEqual(r.when(date(2026, 12, 19)), "yesterday")
        self.assertEqual(r.when(date(2026, 12, 21)), "on Friday")
        self.assertEqual(r.when(date(2027, 2, 1)), "on the eighteenth of December")

    def test_how_it_is_spoken(self):
        said = changelog.spoken(changelog.latest(self.path))
        self.assertIn("Version 1.6.8", said[0])
        self.assertIn("two bug fixes and three new features", said[0])
        self.assertEqual(said[1], "Walking to the flow hood ended a training session.")

    def test_a_long_release_is_read_a_few_at_a_time(self):
        r = changelog.latest(self.path)
        said = changelog.spoken(r, start=0)
        self.assertLessEqual(len([s for s in said if s in r.headlines]), changelog.HEADLINES)
        self.assertTrue(any("Ask me again" in line for line in said), said)
        more = changelog.spoken(r, start=changelog.HEADLINES, version_said=True)
        self.assertNotIn("Version", more[0], "the version is not said twice")
        self.assertIn(r.headlines[changelog.HEADLINES], more, "it carried on where it stopped")

    def test_asked_again_once_it_is_all_read(self):
        """Not silence: a "go on" past the end has to say something."""
        r = changelog.latest(self.path)
        said = changelog.spoken(r, start=len(r.headlines), version_said=True)
        self.assertEqual(said, [f"That's all of version {r.version}."])

    def test_no_notes_at_all_is_said_plainly(self):
        self.assertIn("can't find my own release notes", changelog.spoken(None)[0])
        self.assertEqual(changelog.releases(Path(self.tmp.name) / "nothing.md"), [])

    def test_the_real_changelog_parses(self):
        """The one that ships: if this stops parsing, Puck says it can't find its notes."""
        real = changelog.latest()
        self.assertIsNotNone(real, f"{changelog.CHANGELOG} did not parse")
        self.assertTrue(real.headlines, "the newest release has no headlines to read")
        self.assertRegex(real.version, r"^\d+\.\d+\.\d+$")


class AskingForThem(unittest.TestCase):
    def test_the_question_reaches_the_notes(self):
        for text in ("what's new with the latest update", "what's new", "what changed",
                     "what has changed", "read me the patch notes",
                     "patch notes for the latest release", "what's in the latest update",
                     "what did you just change", "changelog",
                     # 2026-12-18 11:14: the first way it was ever asked, and the one the fix that evening missed
                     "Tell me all your recent updates.", "What are your latest changes?", "List your recent updates",
                     "What's your latest update?", "What did the last update change?", "Have you been updated recently?",
                     "Hey Puck, tell me about your latest release"):
            with self.subTest(text):
                self.assertEqual(getattr(commands.parse(text), "kind", None), "whats_new", text)

    def test_a_phrasing_it_does_not_know_still_stays_off_the_web(self):
        """`_WHATS_NEW` reads the notes for what it recognises; `about_puck_itself` keeps the rest from
        being searched for, rather than letting the model go looking."""
        for text in ("any news on the puck update", "what did your last update do",
                     "is there a new version of you", "what got better in this build",
                     "anything in your changelog", "what was in your last release"):
            with self.subTest(text):
                self.assertTrue(commands.about_puck_itself(text)
                                or getattr(commands.parse(text), "kind", None) == "whats_new", text)

    def test_but_another_project_s_release_is_still_a_question_for_the_web(self):
        for text in ("what is the latest release of BLAST", "what version of Python should I use",
                     "when was the last release of Benchling", "what changed in CRISPR guidelines",
                     "how do I build a plasmid", "what is the newest version of SnapGene",
                     "what's new in CRISPR research", "tell me the latest changes to the protocol",
                     "what are the latest releases of Biopython", "what did the last update change in SnapGene",
                     "list the recent papers on electroporation", "tell me your latest results"):
            with self.subTest(text):
                self.assertFalse(commands.about_puck_itself(text), text)
                self.assertNotEqual(getattr(commands.parse(text), "kind", None), "whats_new", text)

    def test_and_a_question_about_their_notes_is_still_theirs(self):
        self.assertEqual(getattr(commands.parse("what changed in my notes"), "kind", None), "lookup_own")


if __name__ == "__main__":
    unittest.main()
