"""Phrasing robustness -- the shore-up harness (2026-12-30).

Every way of asking must reach the same command. A dropped apostrophe ("Hows the pcr machine"), a curly one
("What's", as iOS and some transcribers write it), and a straight one must all route to the SAME command kind;
otherwise the request falls through the matcher to the model -- which runs with reasoning off -- and gets web
searched. This is not hypothetical: live from the dashboard chat, "Hows the pcr machine" answered "Searching
online. I can't see the SimpliAmp from here" because one missing apostrophe dropped it (machines/__init__.py was
taking how's and how is but not hows; commands.py had a few optional-group literals that took 's but not s).

This fuzzes a corpus of real phrasings across the command families with the three apostrophe spellings and asserts
the routing never changes. It is deliberately source-light: add a phrasing to CORPUS and all of its variants are
guarded at once, in every family. If a new phrasing routes nowhere, fix the corpus; if a variant routes somewhere
different, fix the grammar (make the contraction apostrophe-optional, house style ``how'?s``), not this test.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from puck_server import commands, machines, quickparse
from puck_server.machines import Machine

# One apostrophe-bearing phrasing per command family. Each must route somewhere, and every apostrophe variant of
# it must route to the same kind. Machine phrasings resolve against the registry seeded in setUp.
CORPUS = (
    "What's the date?",                 # date
    "What's the battery at?",           # battery
    "What's the Wi-Fi?",                # wifi
    "What's in your memory?",           # remembered
    "What's left to do?",               # todo_read
    "What's on my list?",               # todo_read (optional-group literal that used to need the apostrophe)
    "When's my gel timer done?",        # timer_query
    "What's your volume?",              # volume_ask
    "What's your brain?",               # about
    "How's Jacques doing?",             # machine_status (name ends in s -- must not be eaten)
    "What's the Prusa printing?",       # machine_status
    "How's the pcr machine?",           # machine_status (the live failure)
    "What's the cycler doing?",         # machine_status
    "What's the status on Jacques?",    # machine_status
    "What's the Puck net?",             # machine_all
)


def _apostrophe_variants(phrase: str) -> set[str]:
    """The phrase written the three ways a phone or a recognizer writes an apostrophe: straight, dropped, curly."""
    straight = phrase.replace("\u2019", "'")
    return {straight, straight.replace("'", ""), straight.replace("'", "\u2019")}


class Phrasings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-phrasing-")
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"PUCK_MACHINES": str(Path(tmp.name) / "machines.json")})
        patch.start()
        self.addCleanup(patch.stop)
        machines._STARTED.clear()
        for m in (
            Machine(id="jacques", called="Jacques", kind="opentrons", address="192.0.2.5",
                    scopes=("read", "act"), aliases=("the OT-2",)),
            Machine(id="prusa", called="the Prusa", kind="prusalink", address="192.0.2.6",
                    scopes=("read", "act"), aliases=("the MK4",)),
            Machine(id="simpliamp", called="the SimpliAmp", kind="simpliamp", address="192.0.2.9",
                    scopes=("read", "act")),
        ):
            machines.save(m)

    def test_every_apostrophe_variant_routes_the_same(self):
        for phrase in CORPUS:
            base = commands.parse(phrase)
            self.assertIsNotNone(base, f"corpus phrasing routes nowhere, fix the corpus: {phrase!r}")
            for variant in _apostrophe_variants(phrase):
                with self.subTest(phrase=phrase, variant=variant):
                    got = commands.parse(variant)
                    self.assertIsNotNone(got, f"{variant!r} (a variant of {phrase!r}) fell through the matcher")
                    self.assertEqual(got.kind, base.kind,
                                     f"{variant!r} routed to {got and got.kind}, not {base.kind} like {phrase!r}")

    def test_sane_folds_smart_apostrophes_without_lowercasing(self):
        # The single chokepoint (quickparse.sane, called first by commands.parse) folds curly and transcribed
        # apostrophes to a straight one, so every sub-parser sees the same character -- but it must not lowercase,
        # which would break case-sensitive names like a voice called TARS.
        self.assertEqual(quickparse.sane("What\u2019s up"), "What's up")   # right single quote (iOS)
        self.assertEqual(quickparse.sane("What\u2018s up"), "What's up")   # left single quote
        self.assertEqual(quickparse.sane("What\u02bcs up"), "What's up")   # modifier-letter apostrophe
        self.assertEqual(quickparse.sane("TARS CASE"), "TARS CASE")        # case preserved

    def test_no_contraction_alternation_requires_its_apostrophe(self):
        # House rule, enforced across the shipped grammar: a contraction *alternation* is apostrophe-optional
        # (how'?s, never how's| ), so "hows"/"whats" can't fall through to the model. If a required-apostrophe
        # alternation creeps back in, this fails and names it -- the fix is to write '?s. (Possessive optional
        # groups like a captured name followed by (?:'s)? are deliberately out of scope: there the apostrophe
        # must stay, or a name ending in s loses its last letter -- see the TARS voice case.)
        import re as _re
        import puck_server
        needle = _re.compile(r"\(\?:'(?:s|re|ll|ve|m|d)\|")   # (?:'s| ...   -- apostrophe required, not optional
        offenders = []
        for pyfile in sorted(Path(puck_server.__file__).parent.rglob("*.py")):
            for i, line in enumerate(pyfile.read_text().splitlines(), 1):
                if needle.search(line):
                    offenders.append(f"{pyfile.relative_to(Path(puck_server.__file__).parent)}:{i}")
        self.assertEqual(offenders, [], "contraction alternations still require their apostrophe (use '?s):\n  "
                         + "\n  ".join(offenders))


class ForTheNotebook(unittest.TestCase):
    """Where it goes first, and then what: the model said "Got it." to that, and nothing was written (2026-12-31)."""

    def test_what_follows_is_the_note(self):
        for said, note in (("for the notebook, mini prep came out at 312 ng/ul in 30 ul", "Mini prep came out at 312 ng/ul in 30 ul"),
                           ("For my notes: lane 3 was empty.", "Lane 3 was empty"), ("For our lab notebook - plate 4 is contaminated", "Plate 4 is contaminated"),
                           ("And for my notebook: -80 is at -78 today", "-80 is at -78 today"), ("For the notebook, note that lane 3 was empty.", "Lane 3 was empty")):
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, cmd.text), ("note", note), said)

    def test_what_is_asked_or_ordered_with_it_is_no_note(self):
        for said in ("For my notes, what's the Tm of this primer?", "for my notes, what is the Tm of this primer", "For my notes, how do I pour a gel",
                     "For the record, I never said that.", "for the notebook", "For my notes, set a timer for five minutes", "For the book, read chapter 3"):
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and cmd.kind.startswith("note"), said)
        self.assertEqual(commands.parse("For the notebook, read me the last entry").kind, "note_read")


if __name__ == "__main__":
    unittest.main()
