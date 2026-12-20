"""Telling the user's voice from anyone else's (voiceprint.py), and the lines it must not cross.

The model is a 29 MB file that isn't in the repo, so the tests that need it skip without it. What is
checked whatever is installed: that no opinion is the default, that nothing it returns can refuse the
user a timer, and that a missing or broken print changes nothing about how Puck behaves.
"""

import asyncio
import json
import sys
import time
import types
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import audio_archive, commands, review, voiceprint  # noqa: E402
from puck_server import session as session_mod  # noqa: E402
from puck_server.session import ANYONE_MAY, Session  # noqa: E402

from test_session import FakeCtx, FakeWS  # noqa: E402

RATE = voiceprint.RATE
HAVE_MODEL = voiceprint.MODEL.exists()


def speech(seconds: float = 5.0, level: float = -20.0, seed: int = 0) -> np.ndarray:
    """Something of a given length and loudness. Not speech, but the length and level are what the
    gates in front of the model look at."""
    rng = np.random.default_rng(seed)
    audio = rng.standard_normal(int(RATE * seconds)).astype(np.float32)
    audio /= max(float(np.sqrt(np.mean(np.square(audio)))), 1e-9)
    return audio * (10 ** (level / 20))


class ByDefaultItHasNoOpinion(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.path = Path(self.dir.name) / "voiceprint.json"
        self.addCleanup(self.dir.cleanup)

    def print_(self, **kw):
        return voiceprint.VoicePrint(folder=Path(self.dir.name) / "audio", path=self.path, **kw)

    def test_with_nothing_learned_it_says_nothing(self):
        p = self.print_()
        self.assertFalse(p.known)
        self.assertIsNone(p.judge(speech()).them)

    def test_answering_only_them_starts_off(self):
        self.assertFalse(self.print_().only_them)

    def test_it_will_not_be_switched_on_without_a_voice_to_match(self):
        p = self.print_()
        said = p.switch(True)
        self.assertFalse(p.only_them)
        self.assertRegex(said, r"learn my voice|isn't installed")   # (no voice to match either way)

    def test_learning_with_nothing_recorded(self):
        made, said = self.print_().learn()
        self.assertEqual(made, 0)
        self.assertFalse(self.print_().known)
        self.assertRegex(said, r"recordings|installed")

    def test_a_file_full_of_rubbish_is_not_a_crash(self):
        for rubbish in ('{"print": "nonsense"}', '{"clips_kept": [[]]}', "not json at all",
                        '{"print": [0, 0, 0]}', '[]', '{"clips_kept": 5, "only_them": "yes"}'):
            self.path.write_text(rubbish)
            p = self.print_()
            self.assertIsNone(p.judge(speech()).them, rubbish)

    def test_what_it_says_about_itself_when_it_knows_nothing(self):
        self.assertRegex(self.print_().describe(), r"haven't learned|isn't installed")


class WhatItRefusesToJudge(unittest.TestCase):
    """The gates in front of the model, which hold whether or not it is installed."""

    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.p = voiceprint.VoicePrint(folder=Path(self.dir.name) / "audio",
                                       path=Path(self.dir.name) / "v.json")
        # a print of pure invention: enough for the gates, which run before the model
        self.p._clips_kept = np.eye(4, 512, dtype=np.float32)
        self.p._print = self.p._clips_kept.mean(axis=0)

    def test_a_short_request_gets_no_opinion(self):
        """Most of what anyone says is two seconds long, and those scatter too much to judge."""
        said = self.p.judge(speech(seconds=2.0))
        self.assertIsNone(said.them)
        self.assertIn("short", said.why)

    def test_something_too_quiet_gets_no_opinion(self):
        said = self.p.judge(speech(seconds=6.0, level=-60.0))
        self.assertIsNone(said.them)
        self.assertIn("quiet", said.why)

    def test_nothing_at_all(self):
        self.assertIsNone(self.p.judge(np.zeros(0, np.float32)).them)

    def test_the_length_it_judges_is_the_length_that_was_measured(self):
        self.assertGreaterEqual(voiceprint.JUDGE_AT_LEAST_S, 4.0)

    def test_the_bar_sits_under_the_lowest_the_user_scored(self):
        """0.35 was the lowest of 80 of their own long recordings (bench/20261216-voice)."""
        self.assertLess(voiceprint.KNOWN, 0.35)


class WhatIsNeverGated(unittest.TestCase):
    def test_stopping_a_timer_is_never_gated(self):
        """Whoever is standing nearest may be the one who has to stop the alarm."""
        for said in ("stop", "stop listening", "cancel the timer", "stop the timer",
                     "how long is left on the timer"):
            cmd = commands.parse(said)
            self.assertIsNotNone(cmd, said)
            self.assertTrue(cmd.kind.startswith(ANYONE_MAY), f"{said!r} -> {cmd.kind}")

    def test_the_never_gated_list_covers_timers_and_stopping(self):
        self.assertIn("stop", ANYONE_MAY)
        self.assertIn("timer_", ANYONE_MAY)
        self.assertIn("alarm_", ANYONE_MAY)


class AskingAboutIt(unittest.TestCase):
    def test_how_it_is_asked_for(self):
        for said, kind, label in (("learn my voice", "voiceprint_learn", ""),
                                  ("remember my voice", "voiceprint_learn", ""),
                                  ("only answer me", "voiceprint_only", "on"),
                                  ("answer only me", "voiceprint_only", "on"),
                                  ("don't answer anyone else", "voiceprint_only", "on"),
                                  ("answer anyone again", "voiceprint_only", "off"),
                                  ("stop only answering me", "voiceprint_only", "off"),
                                  ("do you know my voice", "voiceprint_ask", ""),
                                  ("are you answering only me", "voiceprint_ask", "")):
            cmd = commands.parse(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual((cmd.kind, cmd.label), (kind, label), said)

    def test_it_is_not_confused_with_pucks_own_speaking_voice(self):
        for said, kind in (("change your voice to TARS", "voice_set"), ("what voice is this", "voice_ask"),
                           ("what voices do you have", "voice_list"), ("talk faster", "voice_speed"),
                           ("learn my wake word", "training_start")):
            self.assertEqual(commands.parse(said).kind, kind, said)

    def test_the_bench_is_not_asking_for_any_of_this(self):
        for said in ("learn my protocol", "only answer the question", "answer me honestly",
                     "do you know my plasmid", "remember my lettuce is in tray 4"):
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and cmd.kind.startswith("voiceprint_"), said)


@unittest.skipUnless(HAVE_MODEL, "the voiceprint model isn't installed here")
class WithTheModel(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.audio = Path(self.dir.name) / "audio" / "2026-12-16"
        self.audio.mkdir(parents=True)
        self.path = Path(self.dir.name) / "v.json"

    def record(self, how_many: int, seconds: float = 5.0, seed: int = 0) -> None:
        """Clips with an index beside them, as Puck keeps them."""
        lines = ["time\tfile\tseconds\tlevel_dbfs\tpeak\theard"]
        for i in range(how_many):
            name = f"1200{i:02d}-00{seconds:.1f}s.wav"
            audio = speech(seconds, level=-35.0, seed=seed + i)
            with open(self.audio / name, "wb") as f:
                audio_archive.write_wav(f, audio)
            lines.append(f"12:00:{i:02d}\t{name}\t{seconds:.2f}\t-35.0\t0.2\tfour words at least here")
        (self.audio / "index.tsv").write_text("\n".join(lines) + "\n")

    def print_(self):
        return voiceprint.VoicePrint(folder=Path(self.dir.name) / "audio", path=self.path)

    def test_it_needs_enough_recordings_before_it_will_learn(self):
        self.record(4)
        p = self.print_()
        made, said = p.learn()
        self.assertEqual(made, 0)
        self.assertFalse(p.known)
        self.assertIn(str(voiceprint.LEAST_CLIPS), said)

    def test_learning_and_then_knowing_it_again_after_a_restart(self):
        self.record(14)
        made, _ = self.print_().learn()
        self.assertGreaterEqual(made, voiceprint.LEAST_CLIPS)
        again = self.print_()
        self.assertTrue(again.known)
        self.assertIn("14 recordings", again.describe())

    def test_the_file_is_the_users_alone(self):
        self.record(14)
        self.print_().learn()
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_the_switch_is_remembered(self):
        self.record(14)
        guests, voiceprint.GUESTS_DIR = voiceprint.GUESTS_DIR, Path(self.dir.name) / "others"
        self.addCleanup(setattr, voiceprint, "GUESTS_DIR", guests)   # never this machine's own checks
        p = self.print_()
        p.learn()
        said = p.switch(True)
        self.assertTrue(p.only_them)
        self.assertIn("answer anyone", said)       # how to undo it, said at the time
        self.assertIn("never checked anyone else", said)   # and what it cannot promise
        self.assertTrue(self.print_().only_them)
        p.switch(False)
        self.assertFalse(self.print_().only_them)

    def test_the_same_voice_it_learned_is_known(self):
        self.record(14, seed=100)
        p = self.print_()
        p.learn()
        said = p.judge(speech(5.0, level=-35.0, seed=100))   # one of the very clips it learned
        self.assertIsNotNone(said.them)
        self.assertTrue(said.them, said.score)

    def test_a_print_that_was_saved_is_used_without_learning_again(self):
        self.record(14)
        self.print_().learn()
        saved = json.loads(self.path.read_text())
        self.assertIsInstance(saved["clips_kept"], list)
        self.assertLessEqual(len(saved["clips_kept"]), voiceprint.KEPT_CLIPS)


class ThroughTheSession(unittest.IsolatedAsyncioTestCase):
    """The gate on the real reply path, with a print that calls every voice a stranger. The log
    lines are pinned to the nightly review's patterns: it is the only record of how often this
    happens, and the only evidence for whether the gate is worth switching on."""

    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail

    def session(self, only_them: bool):
        ctx = FakeCtx()
        ctx.voiceprint = types.SimpleNamespace(
            known=True, only_them=only_them, available=lambda: True,
            judge=lambda audio, rate: voiceprint.Verdict(them=False, score=0.11, why="nobody it knows"))
        return Session(FakeWS(), ctx, "test")

    async def turn(self, s, text: str) -> list[str]:
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        s.start(s.reply_to_audio(speech(5.0), endpoint_s=0.55))      # long enough to be judged
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_it_keeps_quiet_for_a_voice_it_was_told_not_to_answer(self):
        s = self.session(only_them=True)
        with self.assertLogs("puck_server.session", level="INFO") as caught:
            said = await self.turn(s, "What is the melting point of agarose?")
        self.assertEqual(said, [], "it answered a voice it had been told to ignore")
        kept_quiet = [m for r in caught.records if (m := review._NOT_THEM.match(r.getMessage()))]
        self.assertEqual([m[1] for m in kept_quiet], ["0.11"], "the line the nightly review reads")

    async def test_with_the_gate_off_it_answers_anyone(self):
        s = self.session(only_them=False)
        self.assertTrue(await self.turn(s, "What is the melting point of agarose?"))

    async def test_the_note_it_writes_while_it_is_only_watching(self):
        s = self.session(only_them=False)
        with self.assertLogs("puck_server.session", level="INFO") as caught:
            await s._note_whose_voice(speech(5.0))
        said = [r.getMessage() for r in caught.records]
        self.assertTrue(any(review._A_STRANGER.match(line) for line in said), said)


# ---- "test my voiceprint with a friend" (2026-12-19) -------------------------------------------

class AskingForAVoiceCheck(unittest.TestCase):
    def test_the_ways_of_asking_for_it(self):
        for said in ("Test my voiceprint with a friend.", "Hey Puck, check my voice print.",
                     "Record my friend's voice.", "See if you can tell us apart.",
                     "Can you test whether you can tell me from my friend?", "Voiceprint test",
                     "Test someone else's voice against mine.", "Check the voiceprint with my colleague, please."):
            cmd = commands.parse(said)
            self.assertEqual(cmd.kind if cmd else None, "voiceprint_guest", said)

    def test_what_stays_what_it_was(self):
        self.assertEqual(commands.parse("Learn my voice.").kind, "voiceprint_learn")
        self.assertEqual(commands.parse("Do you know my voice?").kind, "voiceprint_ask")
        for said in ("Can you tell voices apart?", "How do I test a voice recorder?",
                     "Check my voice memo.", "Record a note."):
            cmd = commands.parse(said)
            self.assertNotEqual(cmd.kind if cmd else None, "voiceprint_guest", said)

    def test_ending_it_early(self):
        for said in ("Done.", "That's enough, thanks.", "Stop the test.", "We're done.", "Stop"):
            self.assertTrue(commands.is_guest_end(said), said)
        for said in voiceprint.GUEST_SENTENCES:
            self.assertFalse(commands.is_guest_end(said), said)

    def test_the_sentences_mean_nothing_to_puck_during_a_check(self):
        """Nothing in them ends the check or touches a timer, and each is long enough to judge."""
        for said in voiceprint.GUEST_SENTENCES:
            cmd = commands.parse(said)
            self.assertFalse(cmd is not None and (cmd.kind == "stop" or cmd.kind.startswith("timer_")), said)
            self.assertGreaterEqual(len(said.split()), 13, f"too short to take 4 seconds: {said}")
            self.assertNotIn(",", said, "spoken in pieces at a comma: only the last would be on the screen")
        self.assertGreaterEqual(len(voiceprint.GUEST_SENTENCES), voiceprint.GUEST_ASKED)


class WhatACheckSays(unittest.TestCase):
    def test_told_apart(self):
        said = voiceprint.check_result([(0.19, 5.0), (0.24, 5.5)], own=[0.41, 0.53, 0.6])
        self.assertIn("I can tell you apart", said)
        self.assertIn("came to 24", said)
        self.assertIn("don't go under 41", said)
        self.assertIn(f"line at {round(100 * voiceprint.KNOWN)}", said)
        self.assertIn("first voice", said)

    def test_passed_for_them(self):
        said = voiceprint.check_result([(0.19, 5.0), (0.36, 5.5)], own=[0.5], earlier=2)
        self.assertNotIn("tell you apart", said)
        self.assertIn("1 of their 2 sentences passed for you", said)
        self.assertIn("3 voices", said)

    def test_short_ones_are_said_to_be_short(self):
        said = voiceprint.check_result([(0.2, 5.0), (0.5, 2.0)], own=[])
        self.assertIn("I can tell you apart", said)      # the short 0.5 is not a verdict
        self.assertIn("1 of theirs was too short", said)
        self.assertNotIn("don't go under", said)          # nothing of the user's to hold it against

    def test_their_own_low_ones_are_not_hidden(self):
        said = voiceprint.check_result([(0.1, 5.0)], own=[0.28, 0.5])
        self.assertIn("Some of your own sentences fall under the line too", said)

    def test_nothing_heard(self):
        self.assertIn("didn't get any", voiceprint.check_result([(None, 5.0)], own=[0.5]))


class WhereTheirVoiceIsKept(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def test_kept_apart_and_private(self):
        path = voiceprint.keep_guest(speech(5.0), "A plaque assay counts...", "watch", root=self.root / "others")
        self.assertTrue(path.exists())
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        index = (path.parent / "index.tsv").read_text().splitlines()
        self.assertEqual(index[0].split("\t")[4], "device")
        self.assertIn("watch", index[1])

    def test_what_it_says_about_other_voices_follows_the_checks(self):
        root = self.root / "others"
        self.assertIn("never checked", voiceprint.others_heard(root))
        voiceprint.save_check({"scores": [0.2, 0.25, 0.9], "seconds": [5.0, 5.0, 2.0]}, root)
        self.assertIn("one other voice", voiceprint.others_heard(root))
        self.assertIn("none of their 2 sentences", voiceprint.others_heard(root))   # the short one isn't judged
        voiceprint.save_check({"scores": [0.4], "seconds": [5.0]}, root)
        self.assertIn("1 of their 3 sentences passed", voiceprint.others_heard(root))

    def test_a_sentence_carried_on_after_a_pause_counts_once(self):
        check = voiceprint.GuestCheck("watch")
        check.take(speech(2.0), "How many grams of sodium chloride", None)
        check.take(speech(5.0), "How many grams of sodium chloride do I need for half a liter?", None)
        self.assertEqual(len(check.clips), 1)
        self.assertEqual(len(check.clips[0][0]), 5 * RATE)
        check.take(speech(5.0), "The boiling point of ethanol is lower.", None)
        self.assertEqual(len(check.clips), 2)

    def test_recordings_known_not_to_be_them_are_not_learned_from(self):
        """A recording someone else spoke over, written down as not theirs, is in the user's archive."""
        day = self.root / "audio" / "2026-12-19"
        day.mkdir(parents=True)
        lines = ["time\tfile\tseconds\tlevel_dbfs\tpeak\theard"]
        for name in ("101010-004.9s.wav", "101500-005.0s.wav"):
            with open(day / name, "wb") as f:
                audio_archive.write_wav(f, speech(5.0, level=-35.0))
            lines.append(f"10:10:10\t{name}\t5.00\t-35.0\t0.2\tfour words at least here")
        (day / "index.tsv").write_text("\n".join(lines) + "\n")
        others = self.root / "others"
        others.mkdir()
        (others / voiceprint.NOT_THEM_NAME).write_text("# someone else spoke over them\n2026-12-19/101010-004.9s.wav\n")
        guests, voiceprint.GUESTS_DIR = voiceprint.GUESTS_DIR, others
        self.addCleanup(setattr, voiceprint, "GUESTS_DIR", guests)
        p = voiceprint.VoicePrint(folder=self.root / "audio", path=self.root / "v.json")
        self.assertEqual([c.name for c in p._clips_worth_learning_from(self.root / "audio")], ["101500-005.0s.wav"])


class AVoiceCheckThroughTheSession(unittest.IsolatedAsyncioTestCase):
    """Someone else says the sentences: kept apart, never answered, and what it came to said at the end."""

    def setUp(self):
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0
        self.dir = TemporaryDirectory()
        self.guests = voiceprint.GUESTS_DIR
        voiceprint.GUESTS_DIR = Path(self.dir.name) / "others"
        self.archived = []
        self._save = audio_archive.save
        self.devices = []
        audio_archive.save = lambda audio, heard, *a, **k: (self.archived.append(heard),
                                                             self.devices.append(k.get("device")))

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail
        voiceprint.GUESTS_DIR = self.guests
        audio_archive.save = self._save
        self.dir.cleanup()

    def session(self, known: bool = True, score: float = 0.2):
        ctx = FakeCtx()
        ctx.voiceprint = types.SimpleNamespace(
            known=known, only_them=False, available=lambda: True,
            judge=lambda audio, rate: voiceprint.Verdict(them=None),
            score=lambda audio, rate: score, own_scores=lambda: [0.41, 0.5], bar=voiceprint.KNOWN)
        return Session(FakeWS(), ctx, "test")

    async def turn(self, s, text: str) -> list[str]:
        before = len(s.ws.sent)
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        s.start(s.reply_to_audio(speech(5.0), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent[before:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_the_whole_check(self):
        s = self.session()
        said = await self.turn(s, "Test my voiceprint with a friend.")
        self.assertEqual(said[-1], voiceprint.GUEST_SENTENCES[0])     # left on the screen to read
        self.assertTrue(s._their_turn_next(), "the watch would switch its microphone off")
        convo = len(s.conversation.messages)
        for i in range(voiceprint.GUEST_ASKED):
            said = await self.turn(s, voiceprint.GUEST_SENTENCES[i])
            if i + 1 < voiceprint.GUEST_ASKED:
                # one piece, so the whole of it is on the screen to read (and nothing else is said)
                self.assertEqual(said, [voiceprint.GUEST_SENTENCES[i + 1]], "it answered their sentence")
        self.assertIn("I can tell you apart", " ".join(said))
        self.assertIsNone(s._guest)
        self.assertFalse(s._their_turn_next())
        self.assertEqual(len(s.conversation.messages), convo, "their sentences went into the conversation")
        self.assertEqual(self.archived, ["Test my voiceprint with a friend."],
                         "their voice went where the user's is learned from")
        self.assertEqual(self.devices, ["puck"])   # which body heard it, written beside it
        kept = list(voiceprint.GUESTS_DIR.glob("*/*.wav"))
        self.assertEqual(len(kept), voiceprint.GUEST_ASKED)
        rows = voiceprint.checks_so_far()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["own"], [0.41, 0.5])

    async def test_done_early_still_reports(self):
        s = self.session(score=0.5)
        await self.turn(s, "Test my voiceprint with a friend.")
        await self.turn(s, voiceprint.GUEST_SENTENCES[0])
        said = " ".join(await self.turn(s, "Done."))
        self.assertIn("1 of their 1 sentences passed for you", said)
        self.assertIsNone(s._guest)

    async def test_done_before_anything_was_said(self):
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        said = " ".join(await self.turn(s, "Never mind."))
        self.assertIn("nothing to compare", said)
        self.assertEqual(voiceprint.checks_so_far(), [])

    async def test_not_without_a_voice_to_test_against(self):
        s = self.session(known=False)
        said = " ".join(await self.turn(s, "Test my voiceprint with a friend."))
        self.assertIn("learn my voice", said)
        self.assertIsNone(s._guest)


# ---- getting better with use: the nightly improvement (2026-12-19) ----------------------------

DIM = 64
_VOICES = {}


def _voice(name: str) -> np.ndarray:
    """A direction for each made-up speaker. The friend is a little like the user, as real voices are."""
    if name not in _VOICES:
        rng = np.random.default_rng(len(_VOICES) + 7)
        v = rng.standard_normal(DIM)
        if name == "friend":
            v = 0.25 * _voice("user") / np.linalg.norm(_voice("user")) + v / np.linalg.norm(v)
        _VOICES[name] = v / np.linalg.norm(v)
    return _VOICES[name]


# Who is speaking, and into which microphone, said by a faint offset in the audio
OFFSET = {("user", "watch"): 0.004, ("user", "bench"): 0.008,
          ("friend", "watch"): -0.004, ("friend", "bench"): -0.008}


def spoken_by(name: str, seconds: float = 5.0, seed: int = 0, mic: str = "watch") -> np.ndarray:
    """Audio at about -35 dBFS that the stand-in model can tell the speaker and microphone of."""
    return speech(seconds, level=-35.0, seed=seed) + OFFSET[(name, mic)]


def stand_in_embed(audio: np.ndarray, rate: int = RATE):
    """The model, made up: each speaker is a direction, a microphone pulls every voice its own way
    (as the bench puck's and the watch's do), and each recording wanders off both."""
    import zlib
    if audio.size == 0:
        return None
    m = float(np.mean(audio))
    who, mic = ("user" if m > 0 else "friend"), ("bench" if abs(m) > 0.006 else "watch")
    rng = np.random.default_rng(zlib.crc32(np.asarray(audio[:4000], np.float32).tobytes()))
    v = _voice(who) + 0.5 * _voice(f"mic {mic}") + 0.09 * rng.standard_normal(DIM)
    return (v / np.linalg.norm(v)).astype(np.float32)


class GettingBetterWithUse(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.audio, self.others = self.root / "audio", self.root / "others"
        self.path = self.root / "voiceprint.json"
        guests, voiceprint.GUESTS_DIR = voiceprint.GUESTS_DIR, self.others
        self.addCleanup(setattr, voiceprint, "GUESTS_DIR", guests)
        self.seed = 0

    def record(self, day: str, who: str, how_many: int, device: str = "watch", seconds: float = 5.0,
               mic: str = "watch") -> None:
        folder = self.audio / day
        folder.mkdir(parents=True, exist_ok=True)
        index = folder / "index.tsv"
        lines = [] if index.exists() else ["time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice"]
        start = len(list(folder.glob("*.wav")))
        for i in range(start, start + how_many):
            self.seed += 1
            name = f"{10 + i // 60:02d}{i % 60:02d}00-{seconds:05.1f}s.wav"
            with open(folder / name, "wb") as f:
                audio_archive.write_wav(f, spoken_by(who, seconds, seed=self.seed, mic=mic))
            lines.append(f"{10 + i // 60:02d}:{i % 60:02d}:00\t{name}\t{seconds:.2f}\t-35.0\t0.1\t"
                         f"four words at least here\t{device}")
        with open(index, "a") as f:
            f.write("\n".join(lines) + "\n")

    def friend_checked(self, how_many: int = 6) -> None:
        for i in range(how_many):
            self.seed += 1
            voiceprint.keep_guest(spoken_by("friend", 5.0, seed=self.seed), "a sentence", "watch", root=self.others)

    def print_(self) -> voiceprint.VoicePrint:
        p = voiceprint.VoicePrint(folder=self.audio, path=self.path)
        p._embed = stand_in_embed
        p.available = lambda: True
        return p

    def learned(self) -> voiceprint.VoicePrint:
        """Learned on the bench puck's microphone; what comes after is the watch's (as on 2026-12-16)."""
        self.record("2026-12-16", "user", 30, device="", mic="bench")
        p = self.print_()
        made, _ = p.learn()
        self.assertEqual(made, 30)
        return p

    def history(self) -> list[dict]:
        f = self.root / voiceprint.HISTORY_NAME
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def test_nothing_new_nothing_done(self):
        p = self.learned()
        self.record("2026-12-17", "user", 2)
        row = p.improve()
        self.assertEqual(row["kept"], "old")
        self.assertIn("only 2 new", row["why"])

    def test_it_learns_from_newer_recordings_and_says_so(self):
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        row = p.improve()
        self.assertEqual(row["kept"], "new", row)
        self.assertEqual(row["held_out"], voiceprint.HELD_OUT)
        again = self.print_()                       # what the server would read
        self.assertEqual(again._improved, 1)
        self.assertTrue(any(k.startswith("2026-12-19/") for k in again._from))
        held = {f"2026-12-19/{c.path.name}" for c in again._pool(self.audio, 999)
                if c.key.startswith("2026-12-19/")}
        newest = sorted(held, reverse=True)[:voiceprint.HELD_OUT]
        self.assertFalse(set(newest) & again._from, "it was built from what it was tested on")
        self.assertIn("got better once", again.describe())
        self.assertEqual(self.history()[-1]["kept"], "new")

    def test_a_friend_in_the_archive_is_not_learned_as_them(self):
        """The friend spoke into the user's archive and was recorded in a check: the print is built only
        from what it is sure of, which is never them."""
        p = self.learned()
        self.friend_checked()
        self.record("2026-12-19", "user", 30)
        self.record("2026-12-19", "friend", 10)
        row = p.improve()
        friend_keys = {c.key for c in p._pool(self.audio, 999)
                       if float(np.mean(voiceprint._read(c.path)[0])) < 0}
        self.assertEqual(len(friend_keys), 10)
        self.assertFalse(friend_keys & self.print_()._from, "the friend's recordings went into the print")
        self.assertGreater(row["sure_at"], row["before"]["others_max"])
        self.assertEqual(row["other_voices"], 6)
        self.assertEqual(row["held_out"], 10, "the friend's recordings were counted as the user's")
        if row["kept"] == "new":
            self.assertEqual(row["after"]["let_in"], 0)
        # the line follows what the check measured, either way: between them and the friend
        line = self.print_().bar
        self.assertGreater(line, row["before"]["others_max"])
        self.assertGreater(line, voiceprint.KNOWN)

    def test_a_stranger_let_in_is_never_traded_for_anything(self):
        before = {"bar": 0.3, "own_low": 0.3, "missed": 8, "others_max": 0.25, "let_in": 0}
        after = {"bar": 0.3, "own_low": 0.6, "missed": 0, "others_max": 0.35, "let_in": 1}
        self.assertFalse(voiceprint._no_worse(after, before))
        self.assertTrue(voiceprint._no_worse({**after, "let_in": 0}, before))
        self.assertFalse(voiceprint._no_worse({**before, "missed": 9}, before))

    def test_where_the_line_goes(self):
        self.assertEqual(voiceprint.best_bar([0.6, 0.7], []), voiceprint.KNOWN)      # nobody else measured
        self.assertAlmostEqual(voiceprint.best_bar([0.6] * 10, [0.2]), 0.4)          # halfway
        self.assertEqual(voiceprint.best_bar([0.31] * 10, [0.1]), voiceprint.KNOWN)  # never lower
        self.assertEqual(voiceprint.best_bar([0.95] * 10, [0.5]), voiceprint.HIGHEST_BAR)
        self.assertEqual(voiceprint.best_bar([0.4] * 10, [0.5]), voiceprint.KNOWN)   # not apart: as it was

    def test_the_line_it_judges_by_is_the_prints_own(self):
        p = self.learned()
        p._bar = 0.99
        self.assertFalse(p.judge(spoken_by("user", 5.0, seed=1)).them)

    def test_when_nothing_has_changed_it_stays_as_it_was(self):
        """Same microphone, same voice: a print built again is a hair different by chance, and a hair
        worse is still worse (found while writing these, 2026-12-19: 0.696 against 0.698)."""
        self.record("2026-12-16", "user", 30)
        p = self.print_()
        p.learn()
        self.record("2026-12-19", "user", 40)
        row = p.improve()
        if row["kept"] == "new":
            self.assertTrue(voiceprint._no_worse(row["after"], row["before"]))
        else:
            self.assertFalse(voiceprint._no_worse(row["after"], row["before"]))

    def test_a_worse_print_is_not_kept(self):
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        before = self.path.read_text()
        rng = np.random.default_rng(3)
        bad = [v / np.linalg.norm(v) for v in rng.standard_normal((30, DIM)).astype(np.float32)]
        with unittest.mock.patch.object(voiceprint, "_build", lambda vectors: (bad[0], np.stack(bad))):
            row = p.improve()
        self.assertEqual(row["kept"], "old")
        # The print is as it was; only which recordings it has now been tested on is new.
        was, now = json.loads(before), json.loads(self.path.read_text())
        self.assertTrue(now["tested"])
        for k in ("print", "clips_kept", "clips", "at", "from", "improved", "bar", "only_them"):
            self.assertEqual(now[k], was[k], k)
        self.assertEqual(self.history()[-1]["kept"], "old")

    def test_trying_it_changes_nothing(self):
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        before = self.path.read_text()
        row = p.improve(keep=False)
        self.assertEqual(row["kept"], "new")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.history(), [])

    def test_the_switch_they_flipped_meanwhile_stays(self):
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        self.print_().switch(True)          # the server, while the night's work was under way
        p.improve()
        self.assertTrue(self.print_().only_them)

    def test_the_server_reads_a_new_print_by_itself(self):
        p = self.learned()
        live = self.print_()                # the server's, made before the night's work
        self.assertEqual(live._improved, 0)
        self.record("2026-12-19", "user", 40)
        p.improve()
        self.assertTrue(live.known)         # asking anything of it reads the file again
        self.assertEqual(live._improved, 1)

    def test_loud_is_learned_from_when_the_body_is_known(self):
        """Before 2026-12-19 a loud recording could only be the test puck's voice; now the index says."""
        day = self.audio / "2026-12-19"
        day.mkdir(parents=True)
        rows = ["time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice"]
        for i, (level, device) in enumerate(((-25.0, "watch"), (-25.0, ""), (-25.0, "sim"), (-35.0, ""),
                                             (-8.0, "watch"))):
            name = f"1200{i:02d}-005.0s.wav"
            with open(day / name, "wb") as f:
                audio_archive.write_wav(f, spoken_by("user", 5.0, seed=i))
            rows.append(f"12:00:{i:02d}\t{name}\t5.00\t{level}\t0.5\tfour words at least here\t{device}")
        (day / "index.tsv").write_text("\n".join(rows) + "\n")
        kept = sorted(c.key for c in self.print_()._pool(self.audio, 999))
        self.assertEqual(kept, ["2026-12-19/120000-005.0s.wav", "2026-12-19/120003-005.0s.wav"])

    def test_the_test_pucks_voice_is_never_learned(self):
        self.record("2026-12-16", "user", 20)
        self.record("2026-12-16", "friend", 5, device="sim")   # (the test puck: synthesised, not a friend)
        keys = [c.key for c in self.print_()._pool(self.audio, 999)]
        self.assertEqual(len(keys), 20)

    def test_a_check_holds_them_against_recordings_the_print_was_not_built_from(self):
        p = self.learned()
        self.assertEqual(p.own_scores(), [])        # everything there is, it was built from
        self.record("2026-12-19", "user", 5)
        self.assertEqual(len(p.own_scores()), 5)

    def test_the_file_is_never_half_written(self):
        p = self.learned()
        self.assertFalse(any(self.root.glob("*.part")))
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.assertEqual(json.loads(self.path.read_text())["improved"], 0)


if __name__ == "__main__":
    unittest.main()


# ---- what the audit of 2026-12-19 found ---------------------------------------------------------

def close_to_user(seed: int) -> np.ndarray:
    """Someone whose voice the stand-in model can hardly tell from the user's."""
    rng = np.random.default_rng(1000 + seed)
    v = _voice("user") + 0.5 * _voice("mic watch") + 0.12 * rng.standard_normal(DIM)
    return (v / np.linalg.norm(v)).astype(np.float32)


class TheNightlyImprovementAudited(GettingBetterWithUse):
    """The audit's findings about the nightly improvement (2026-12-19). Inherits the fixture, and the
    earlier tests run again with it."""

    def test_a_second_voice_close_to_theirs_does_not_lower_the_line(self):
        """A voice that can't be told from theirs left the line at 0.30, the least there is: both checked
        voices were then let in every time."""
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        self.friend_checked()
        p.improve()                                  # the first friend: a line between them
        first = p.bar
        self.assertGreater(first, voiceprint.KNOWN)
        self.record("2026-12-19", "user", 10)       # more of them, and a second voice hardly unlike theirs
        close = [close_to_user(i) for i in range(6)]
        theirs = voiceprint._other_voices(p) + close
        with unittest.mock.patch.object(voiceprint, "_other_voices", lambda print_, root=None: theirs):
            row = p.improve()
        self.assertGreaterEqual(p.bar, first, row)
        after = row.get("after") if row["kept"] == "new" else row["before"]
        self.assertLessEqual(after["let_in"], row["before"]["let_in"])

    def test_the_same_recordings_twice_is_not_better_twice(self):
        """The twenty held back were never written down as seen, so every night had "new" recordings, the same
        print was built again, and "it has got better" was counted every time."""
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        p.improve()
        improved = p._improved
        for _ in range(3):
            row = p.improve()
            self.assertEqual(row["kept"], "old", row)
            self.assertIn("new recordings", row["why"])
        self.assertEqual(voiceprint.VoicePrint(folder=self.audio, path=self.path)._improved, improved)

    def test_learning_again_while_it_runs_is_not_undone(self):
        """"Learn my voice" said at 04:15, while the nightly improvement ran in its own process: its save put
        the old print back."""
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        server = self.print_()
        real = voiceprint._other_voices

        def meanwhile(print_, root=None):
            server.learn()            # the server, in the middle of the night's work
            return real(print_, root)
        with unittest.mock.patch.object(voiceprint, "_other_voices", meanwhile):
            row = p.improve()
        self.assertEqual(row["kept"], "old")
        self.assertIn("changed while this ran", row["why"])
        on_disk = json.loads(self.path.read_text())
        self.assertEqual(on_disk["clips"], 70)          # what the server learned, all of it
        self.assertEqual(on_disk["improved"], 0)

    def test_an_empty_recording_does_not_stop_the_night(self):
        """A 0-byte wav (a disk that filled up mid-check) raised EOFError, every night."""
        p = self.learned()
        self.record("2026-12-19", "user", 40)
        self.friend_checked(3)
        (next(self.others.glob("*/")) / "120000-005.0s.wav").write_bytes(b"")
        (self.audio / "2026-12-19" / "100100-005.0s.wav").write_bytes(b"RIFF")   # cut off in its header
        p.improve()
        p.own_scores()
        self.assertEqual(voiceprint._read(self.audio / "2026-12-19" / "100100-005.0s.wav")[0].size, 0)

    def test_a_failed_write_leaves_no_half_recording(self):
        def full(f, audio):
            f.write(b"RIFF")
            raise OSError(28, "No space left on device")
        with unittest.mock.patch.object(audio_archive, "write_wav", full):
            self.assertIsNone(voiceprint.keep_guest(spoken_by("friend"), "a sentence", "watch", root=self.others))
        self.assertEqual(list(self.others.glob("*/*.wav")), [])

    def test_other_voices_are_kept_out_of_sight(self):
        self.friend_checked(1)
        for folder in (self.others, *self.others.glob("*/")):
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700, folder)

    def test_not_them_as_a_person_writes_it(self):
        self.others.mkdir(parents=True, exist_ok=True)
        (self.others / voiceprint.NOT_THEM_NAME).write_text(
            "\ufeff2026-12-19/a.wav\n2026-12-19/b.wav   # someone else talked over it\n"
            "data/audio/2026-12-19/c.wav\n# 2026-12-19/d.wav\n\n", encoding="utf-8")
        self.assertEqual(voiceprint._not_them(self.others),
                         {"2026-12-19/a.wav", "2026-12-19/b.wav", "2026-12-19/c.wav"})

    def test_a_row_without_a_file_name_is_not_a_recording(self):
        self.record("2026-12-19", "user", 2)
        with open(self.audio / "2026-12-19" / "index.tsv", "a") as f:
            f.write("11:00:00\t\t5.00\t-35.0\t0.1\tfour words at least here\twatch\n")
        p = self.print_()
        self.assertTrue(all(c.path.is_file() for c in p._pool(self.audio, 100)))


class ReadingTheSentence(unittest.TestCase):
    def test_a_reading_with_a_recognizers_slips(self):
        self.assertTrue(voiceprint.reads("A plaque essay counts how many infectious fage particles are in a sample",
                                         voiceprint.GUEST_SENTENCES[3]))
        self.assertTrue(voiceprint.reads("If I dilute a 10x stock down to 1x I add 5 mL to 50",
                                         voiceprint.GUEST_SENTENCES[2]))

    def test_something_else(self):
        for said in ("What time is it?", "Is that it?", "Do I say it now?",
                     "How much sodium chloride do I need for the gel buffer?"):
            for line in voiceprint.GUEST_SENTENCES:
                self.assertFalse(voiceprint.reads(said, line), (said, line))


class AVoiceCheckAudited(AVoiceCheckThroughTheSession):
    """The audit's findings about the voice check in the session (2026-12-19)."""

    async def test_their_words_are_not_written_down(self):
        """The log's "heard" lines are what the nightly review makes into the day's record, and the memory into
        facts about the user: the friend's six sentences went there as the user's."""
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        with self.assertLogs("puck_server.session", "INFO") as logs:
            await self.turn(s, voiceprint.GUEST_SENTENCES[0])
        self.assertFalse(any(voiceprint.GUEST_SENTENCES[0][:30] in line for line in logs.output), logs.output)
        self.assertFalse(any(review._HEARD.search(line) for line in logs.output), logs.output)

    async def test_a_tap_cuts_the_sentence_short_and_the_check_goes_on(self):
        """Ended by a tap without a word, the friend read on, and their next sentence was kept as the user's
        (the second review, 2026-12-19)."""
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        await self.turn(s, voiceprint.GUEST_SENTENCES[0])
        await s.handle_text(json.dumps({"type": "abort", "reason": "tap"}))
        self.assertIsNotNone(s._guest)
        self.assertTrue(s._their_turn_next())
        await self.turn(s, voiceprint.GUEST_SENTENCES[1])
        self.assertEqual(self.archived, ["Test my voiceprint with a friend."], "their sentence went where yours are")

    async def test_a_tap_to_talk_ends_it_but_the_watch_listening_again_does_not(self):
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertIsNotNone(s._guest, "the watch turning its microphone on again, as Puck asked, ended it")
        s._handed_back = time.monotonic() - session_mod.HANDED_BACK_S - 1
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
        self.assertIsNone(s._guest)

    async def test_what_isnt_the_sentence_is_not_kept(self):
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        said = await self.turn(s, "How do I store competent cells?")
        self.assertEqual(said[-1], voiceprint.GUEST_SENTENCES[0])     # the sentence again
        self.assertEqual(list(voiceprint.GUESTS_DIR.glob("*/*.wav")), [])
        self.assertIsNotNone(s._guest)
        said = " ".join(await self.turn(s, "What time is it?"))
        self.assertIn("stopped the voice check", said)
        self.assertIsNone(s._guest)
        self.assertEqual(list(voiceprint.GUESTS_DIR.glob("*/*.wav")), [])

    async def test_talk_after_the_last_sentence_does_not_reopen_it(self):
        """"Is that it?" said while Puck was still working out the verdict cancelled it: the sixth sentence was
        carried into a question, kept as the user's recording, answered, and the check never written down."""
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        for i in range(voiceprint.GUEST_ASKED - 1):
            await self.turn(s, voiceprint.GUEST_SENTENCES[i])
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: voiceprint.GUEST_SENTENCES[voiceprint.GUEST_ASKED - 1])
        s.start(s.reply_to_audio(speech(5.0), endpoint_s=0.55))
        for _ in range(200):          # until the last sentence is being scored
            await asyncio.sleep(0.01)
            if s._committed:
                break
        self.assertTrue(s._committed, "talk now would still cancel the verdict and carry the sentence on")
        await asyncio.wait_for(s.task, 20)
        self.assertEqual(len(voiceprint.checks_so_far()), 1)
        self.assertEqual(self.archived, ["Test my voiceprint with a friend."])

    async def test_stop_with_a_timer_ringing_stops_the_timer(self):
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        calls = []

        async def tool(name, arguments, wait_s=None):
            calls.append(name)
            if name == "self.timer.list":
                return "ok", {"timers": [{"label": "gel", "remaining": 0, "ringing": True}]}
            return "ok", {"cancelled": ["gel"]}
        s.device_tool = tool
        said = await self.turn(s, "Stop.")
        self.assertIn("self.timer.cancel", calls)
        self.assertIn("Timer stopped.", said)
        self.assertEqual(said[-1], voiceprint.GUEST_SENTENCES[0])
        self.assertIsNotNone(s._guest)

    async def test_stop_with_nothing_ringing_ends_the_check(self):
        s = self.session()
        await self.turn(s, "Test my voiceprint with a friend.")
        await self.turn(s, voiceprint.GUEST_SENTENCES[0])

        async def tool(name, arguments, wait_s=None):
            return "ok", {"timers": []}
        s.device_tool = tool
        said = " ".join(await self.turn(s, "Stop."))
        self.assertIn("passed for you" if "passed" in said else "tell you apart", said)
        self.assertIsNone(s._guest)
