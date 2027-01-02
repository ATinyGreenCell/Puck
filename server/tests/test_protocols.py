"""Protocols: the file format, finding one by what was said, and walking through it.

The dangerous parts, which the tests below pin down:
  * a one-word step ("next") must never move anything when no protocol is open, and must never be
    triggered by bench talk that merely contains the word;
  * a protocol left alone for hours must not silently skip the step you never saw;
  * a step's timer is offered, never started on its own;
  * a cue that is only a cue: the step as written is always there to be read out.
"""

import atexit
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from puck_server import commands, protocols
from puck_server.commands import parse, parse_protocol_step

SAMPLE = """\
# Agrobacterium Colony PCR

Screening of transformed bacterial colonies via PCR.

- source: https://app.notion.com/p/your-page-id
- tags: Bacteria, PCR, DNA
- warning: Ethidium bromide is a mutagen. Gloves, and the gel waste bin.

## Materials

- Taq 5X master mix
- Sterile tips

## Equipment

- Thermocycler

## Steps

### Add 20 microlitres of master mix to each labelled tube
Add 20uL of PCR master mix to each labelled tube, keeping it on ice while you work.

### Heat it at 95 degrees to lyse the cells  [5 min]
Heat at 95C for 5 min to lyse the cells before the first cycle.

### Run the thermocycling programme
Begin your PCR thermocycling program.
"""

OTHER = """\
# E. coli Colony PCR

Screening of transformed bacterial colonies via PCR.

## Steps

### Touch a colony with a tip and swirl it in a tube
Touch a single colony with a sterile tip and swirl it in the tube.
"""


_TMP = tempfile.mkdtemp()      # for all that these tests write, and gone with them
atexit.register(shutil.rmtree, _TMP, True)


def _folder(**files: str) -> Path:
    root = Path(tempfile.mkdtemp(dir=_TMP))
    for name, text in files.items():
        (root / f"{name}.md").write_text(text, encoding="utf-8")
    return root


class ParsingFiles(unittest.TestCase):
    def setUp(self):
        self.root = _folder(**{"agrobacterium-colony-pcr": SAMPLE, "e-coli-colony-pcr": OTHER})
        self.p = protocols.load(self.root / "agrobacterium-colony-pcr.md")

    def test_header(self):
        self.assertEqual(self.p.title, "Agrobacterium Colony PCR")
        self.assertEqual(self.p.description, "Screening of transformed bacterial colonies via PCR.")
        self.assertIn("your-page-id", self.p.source)
        self.assertEqual(self.p.tags, ("Bacteria", "PCR", "DNA"))
        self.assertEqual(len(self.p.warnings), 1)
        self.assertEqual(self.p.materials, ("Taq 5X master mix", "Sterile tips"))
        self.assertEqual(self.p.equipment, ("Thermocycler",))

    def test_steps_and_timers(self):
        self.assertEqual(len(self.p), 3)
        self.assertEqual(self.p.timers, 1)
        self.assertEqual(self.p.steps[1].seconds, 300)
        # The duration is taken out of the cue, not left in it to be said twice.
        self.assertNotIn("[", self.p.steps[1].cue)
        self.assertEqual(self.p.steps[0].seconds, 0)

    def test_the_step_as_written_is_kept(self):
        """The cue is a cue. Every quantity in the step itself is still there to be read out."""
        self.assertTrue(self.p.steps[0].has_more)
        self.assertIn("20uL", self.p.steps[0].text)
        self.assertIn("keeping it on ice", self.p.steps[0].text)

    def test_a_file_without_steps_is_not_offered(self):
        self.assertIsNone(protocols.parse("# Title only\n\nSome words.\n"))
        self.assertIsNone(protocols.parse("### A step with no title\nBody.\n"))

    def test_only_a_real_duration_becomes_a_timer(self):
        for bracket, seconds in (("[5 min]", 300), ("[90 s]", 90), ("[2 h]", 7200),
                                 ("[1 h 30 min]", 5400), ("[overnight]", 0),
                                 ("[until the pellet dries]", 0), ("[2 weeks]", 0), ("[48 h]", 0)):
            p = protocols.parse(f"# T\n\n## Steps\n\n### Do the thing  {bracket}\nBody.\n")
            with self.subTest(bracket=bracket):
                self.assertEqual(p.steps[0].seconds, seconds)
                if seconds == 0:  # not a timer, so it stays in the cue rather than vanishing
                    self.assertIn(bracket, p.steps[0].cue)


class FindingOne(unittest.TestCase):
    def setUp(self):
        self.root = _folder(**{"agrobacterium-colony-pcr": SAMPLE, "e-coli-colony-pcr": OTHER})

    def find(self, said):
        return protocols.find(said, root=self.root)

    def test_a_clear_name_wins(self):
        one, several = self.find("agrobacterium colony PCR")
        self.assertEqual(one.title, "Agrobacterium Colony PCR")
        self.assertEqual(several, [])

    def test_an_ambiguous_name_asks_rather_than_guesses(self):
        one, several = self.find("colony PCR")
        self.assertIsNone(one)
        self.assertEqual({p.title for p in several},
                         {"Agrobacterium Colony PCR", "E. coli Colony PCR"})

    def test_a_name_we_do_not_have(self):
        self.assertEqual(self.find("western blot"), (None, []))

    def test_filler_words_do_not_decide(self):
        for said in ("the agrobacterium colony PCR protocol", "agrobacterium colony pcr"):
            with self.subTest(said=said):
                self.assertEqual(self.find(said)[0].title, "Agrobacterium Colony PCR")


class StartingByVoice(unittest.TestCase):
    def test_starting(self):
        for said in ("run the colony cracking protocol", "start the colony cracking protocol",
                     "run the protocol for colony cracking",
                     "walk me through the colony cracking protocol"):
            with self.subTest(said=said):
                cmd = parse(said)
                self.assertEqual(cmd.kind, "protocol_start")
                self.assertEqual(cmd.label.lower(), "colony cracking")

    def test_listing_and_asking(self):
        self.assertEqual(parse("what protocols do I have").kind, "protocol_list")
        self.assertEqual(parse("list my protocols").kind, "protocol_list")
        self.assertEqual(parse("start a protocol").kind, "protocol_ask")
        self.assertEqual(parse("what's the protocol for colony cracking").kind, "protocol_about")

    def test_bench_talk_never_starts_one(self):
        """Only an imperative that says "protocol" acts: a question or bench talk does not."""
        for said in ("run the gel", "should I run the miniprep protocol?",
                     "I ran the colony cracking protocol yesterday",
                     "is there a protocol for this", "we need a protocol for orchids"):
            with self.subTest(said=said):
                cmd = parse(said)
                self.assertNotEqual(getattr(cmd, "kind", None), "protocol_start")


class SteppingByVoice(unittest.TestCase):
    """These only ever run while a protocol is open (the session checks that first)."""

    def test_moving(self):
        for said in ("next", "next step", "okay next", "move on", "onwards"):
            with self.subTest(said=said):
                self.assertEqual(parse_protocol_step(said).kind, "protocol_next")
        for said in ("back", "go back", "previous step", "back a step"):
            with self.subTest(said=said):
                self.assertEqual(parse_protocol_step(said).kind, "protocol_back")

    def test_words_puck_uses_elsewhere_only_count_right_after_a_step(self):
        """Puck ends a long answer with "Say go on, and I'll continue". With a protocol open that
        moved the step instead and the rest of the answer was lost, so these only mean the
        protocol when the last thing Puck did WAS a step."""
        for said, kind in (("go on", "protocol_next"), ("keep going", "protocol_next"),
                           ("continue", "protocol_next"), ("done", "protocol_next"),
                           ("got it", "protocol_next"), ("say that again", "protocol_repeat"),
                           ("what was that", "protocol_repeat"), ("more", "protocol_more"),
                           ("tell me more", "protocol_more"), ("status", "protocol_where")):
            with self.subTest(said=said):
                self.assertIsNone(parse_protocol_step(said))
                self.assertEqual(parse_protocol_step(said, after_step=True).kind, kind)

    def test_the_rest(self):
        cases = {"repeat": "protocol_repeat", "repeat the step": "protocol_repeat",
                 "read it all": "protocol_more", "the whole step": "protocol_more",
                 "what step am I on": "protocol_where", "how many steps left": "protocol_where",
                 "what do I need": "protocol_materials",
                 "stop the protocol": "protocol_stop",
                 "I am done with the protocol": "protocol_stop",
                 "start the timer": "protocol_timer"}
        for said, kind in cases.items():
            with self.subTest(said=said):
                self.assertEqual(parse_protocol_step(said).kind, kind)

    def test_going_to_a_numbered_step(self):
        for said, step in (("go to step 7", 7), ("step 12", 12), ("jump to step 3", 3),
                           ("start over", 1), ("from the top", 1)):
            with self.subTest(said=said):
                cmd = parse_protocol_step(said)
                self.assertEqual((cmd.kind, cmd.level), ("protocol_goto", step))

    def test_a_sentence_that_merely_contains_next_moves_nothing(self):
        """The mic is open for 20 seconds after the wake word, so bench talk arrives here."""
        for said in ("the next thing we should do is cut the leaves",
                     "next time let's use agarose instead",
                     "I'll do the next one tomorrow",
                     "that's done so the gel can go back in",
                     "more master mix went in than I meant",
                     "go back to the bench and get the tips"):
            with self.subTest(said=said):
                self.assertIsNone(parse_protocol_step(said))

    def test_a_bare_start_is_the_timer_only_when_one_was_offered(self):
        for said in ("start", "go", "do it", "go ahead"):
            with self.subTest(said=said):
                self.assertIsNone(parse_protocol_step(said))
                self.assertEqual(parse_protocol_step(said, offered_timer=True).kind, "protocol_timer")

    def test_plain_assent_never_starts_a_timer(self):
        """"Sure." and "Yeah." are said to the person next to you, and the cost of taking one for
        the timer is a four-hour countdown nobody asked for."""
        for said in ("yes", "yeah", "yep", "sure", "now", "please do", "ok"):
            with self.subTest(said=said):
                self.assertIsNone(parse_protocol_step(said, offered_timer=True))

    def test_start_the_timer_always_works(self):
        self.assertEqual(parse_protocol_step("start the timer").kind, "protocol_timer")

    def test_go_ahead_only_as_the_whole_sentence(self):
        self.assertTrue(commands.is_go_ahead("run it"))
        self.assertTrue(commands.is_go_ahead("yes"))
        self.assertFalse(commands.is_go_ahead("run it through the gel"))
        self.assertFalse(commands.is_go_ahead("yes I already did that"))


class WhereYouAre(unittest.TestCase):
    def setUp(self):
        self.runs = protocols.Runs(Path(tempfile.mkdtemp(dir=_TMP)) / "runs.json")

    def test_a_run_survives_being_reloaded(self):
        run = self.runs.start("puck", "colony-cracking")
        run.step = 5
        self.runs.put("puck", run)
        again = protocols.Runs(self.runs.path)
        self.assertEqual(again.open("puck").step, 5)

    def test_stopping_remembers_the_step_for_next_time(self):
        run = self.runs.start("puck", "colony-cracking")
        run.step = 5
        self.runs.put("puck", run)
        self.runs.close("puck")
        self.assertIsNone(self.runs.open("puck"))
        self.assertEqual(self.runs.last_step("puck", "colony-cracking"), 5)

    def test_one_puck_does_not_see_another_s_protocol(self):
        self.runs.start("puck-a", "colony-cracking")
        self.assertIsNone(self.runs.open("puck-b"))

    def test_hours_away_makes_it_stale(self):
        run = self.runs.start("puck", "colony-cracking")
        self.assertFalse(run.stale)
        run.touched = (datetime.now() - timedelta(hours=5)).isoformat(timespec="seconds")
        self.assertTrue(run.stale)

    def test_an_unreadable_file_is_not_a_crash(self):
        path = Path(tempfile.mkdtemp(dir=_TMP)) / "runs.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(protocols.Runs(path).open("puck"))

    def test_how_long_ago(self):
        now = datetime.now()
        self.assertEqual(protocols.said_when(now.isoformat()), "a moment ago")
        self.assertEqual(protocols.said_when((now - timedelta(hours=3)).isoformat()), "3 hours ago")
        self.assertIn("day", protocols.said_when((now - timedelta(days=3)).isoformat()))


class ScreenText(unittest.TestCase):
    def test_signs_the_font_lacks_are_spelled(self):
        for cue, there in (("Add 5 µL at 95°C", "Add 5 uL at 95 deg C"), ("Add 5 \u03bcL at 95 \u2103", "Add 5 uL at 95 deg C"),
                           ("2 × 10⁶ cells, 10⁻⁶ M", "2 x 10^6 cells, 10^-6 M"), ("1·5 mL, or 1½ volumes", "1.5 mL, or 1 1/2 volumes"),
                           ("50\u00a0µL, 50\u202fµL", "50 uL, 50 uL"), ("keep it at −20 °C, ±1", "keep it at -20 deg C, +/-1"), ("≤ 5 min, ≥ 95%", "<= 5 min, >= 95%"),
                           ("α-tubulin, ΔG, 5 mM β-ME", "alpha-tubulin, DeltaG, 5 mM beta-ME"), ("5′→3′ in TE™, Bjørn’s café", "5'->3' in TE, Bj?rn's cafe"),
                           ("🧪 Mix\u200b it", "Mix it"), ("37 º C", "37 deg C"), ("pH ≠ 7", "pH not 7"), ("2⅛ mL of ∼50", "2 1/8 mL of ~50")):
            self.assertEqual(protocols.screen_text(cue), there)

    def test_a_long_cue_is_cut_at_a_word(self):
        cut = protocols.screen_text("word " * 60)
        self.assertLessEqual(len(cut), 154)
        self.assertTrue(cut.endswith("..."))
        self.assertNotIn("wor...", cut)


if __name__ == "__main__":
    unittest.main()


class WhatAnAuditFound(unittest.TestCase):
    """One test per finding from the adversarial review of 2026-12-14. Each of these was real."""

    def one(self, text, **kw):
        return protocols.parse(text, **kw)

    def test_a_cue_that_starts_with_a_decimal_keeps_its_whole_number(self):
        """Stripping "2." off "2.5 mL of master mix" left "5 mL", spoken as fact: a tenfold dose."""
        for heading, expect in (("2.5 mL of master mix into each tube", "2.5 mL of master mix into each tube"),
                                ("0.5 M NaOH, 200 microlitres per tube", "0.5 M NaOH, 200 microlitres per tube"),
                                ("10.0 microlitres of primer", "10.0 microlitres of primer"),
                                ("1.5 hours at 30 degrees", "1.5 hours at 30 degrees"),
                                ("1. Pick the leaves", "Pick the leaves"),
                                ("step 3) Spin it down", "Spin it down")):
            with self.subTest(heading=heading):
                p = self.one(f"# T\n\n## Steps\n\n### {heading}\nBody.\n")
                self.assertEqual(p.steps[0].cue, expect)

    def test_a_heading_that_is_only_a_number_keeps_its_step(self):
        """Dropping it renumbered every later step, moving someone mid-protocol without a word."""
        p = self.one("# T\n\n## Steps\n\n### 1.\nPick the leaves.\n\n### Second thing\nBody.\n")
        self.assertEqual(len(p), 2)
        self.assertEqual(p.steps[0].cue, "Pick the leaves.")
        self.assertEqual(p.steps[1].cue, "Second thing")

    def test_finishing_does_not_bookmark_the_last_step(self):
        """Bookmarking it had the next run open on the last step and skip the whole protocol,
        while saying they had "stopped" at something they had finished."""
        runs = protocols.Runs(Path(tempfile.mkdtemp(dir=_TMP)) / "runs.json")
        run = runs.start("puck", "colony-cracking")
        run.step = 3
        runs.put("puck", run)
        runs.close("puck", bookmark=False)
        self.assertEqual(runs.last_step("puck", "colony-cracking"), 0)
        # ...but stopping part way through still does
        run = runs.start("puck", "colony-cracking")
        run.step = 2
        runs.put("puck", run)
        runs.close("puck")
        self.assertEqual(runs.last_step("puck", "colony-cracking"), 2)

    def test_a_broken_runs_file_never_breaks_every_command(self):
        """`open` is read on every utterance, so a list here made the whole assistant answer
        "something went wrong" to everything, protocol or not."""
        for bad in ('{"open": [{"slug": "x"}], "last": {}}',
                    '{"open": {"d": {"slug": "x"}}, "last": []}',
                    '{"open": {"d": {"slug": "x", "step": "2"}}}',
                    '{"open": {"d": {"slug": "x", "step": 0}}}',
                    '{"open": {"d": {"slug": "x", "step": -2}}}',
                    '{"open": {"d": {"slug": "x", "step": true}}}',
                    '{"open": {"d": {"step": 3}}}',
                    '[1, 2, 3]', '{not json', ''):
            with self.subTest(bad=bad):
                path = Path(tempfile.mkdtemp(dir=_TMP)) / "runs.json"
                path.write_text(bad, encoding="utf-8")
                runs = protocols.Runs(path)
                run = runs.open("d")                       # must not raise
                self.assertTrue(run is None or run.step >= 1)
                self.assertEqual(runs.last_step("d", "x"), 0)
                runs.close("d")                            # must not raise either
