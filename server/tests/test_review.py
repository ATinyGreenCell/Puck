"""The nightly "what Puck got wrong" report: built from log lines in the server's real formats."""

import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import date, datetime, time as dtime
from pathlib import Path
from unittest import mock

from puck_server import bodies, entries, notebook, record, review, session, skills

# Puck's own skills only: the review reads yours from the data folder, and a test must never run a file of yours
# (the second review found this one running an approved skill from a stand-in data folder).
review._skills = skills.Registry()
from puck_server.own import Own

DAY = date(2026, 12, 13)
PUCK = "02:00:00:00:00:0b"


def rec(clock: str, text: str, level: str = "INFO", logger: str = "puck_server.session", pid: int = 100) -> dict:
    """One journal record, as `journalctl -o json` gives it."""
    at = datetime.combine(DAY, dtime.fromisoformat(clock))
    msg = f"{clock} {level:<7} {logger}: {text}" if level else text
    return {"__REALTIME_TIMESTAMP": str(int(at.timestamp() * 1e6)), "MESSAGE": msg, "_PID": str(pid)}


def turn_line(clock: str, wait: float) -> dict:
    return rec(clock, f"turn (2.0s speech) (prepared during the pause): stt 0.00s, first_sentence 1.00s, "
                      f"first_audio {wait - 0.5:.2f}s | you stopped talking -> first audio {wait:.2f}s | 1 chunks")


def brain(clock: str) -> dict:
    return rec(clock, "Tiiny first text after 1.50s", logger="puck_server.tiiny_brain")


A_DAY = [
    rec("12:00:00", f"puck {PUCK} connected from away (protocol v1)", logger="puck"),
    rec("12:00:00", "wake word: Hi Puck"),
    rec("12:00:01", "say: Puck here, what's up?"),
    # the greeting leaked in front of a command, which went to the model: fixed since
    rec("12:00:05", "heard 2.0s of speech at -38 dBFS: \"Puck here, what's up? Calibrate the microphone.\""),
    brain("12:00:07"),
    rec("12:00:08", "say: To calibrate the microphone, say calibrate your mic."),
    turn_line("12:00:09", 2.55),
    # a request the parser doesn't know, said again (the second time in two pieces)
    rec("12:00:20", "heard 1.6s of speech at -35 dBFS: 'Shine a red light at me.'"),
    brain("12:00:21"),
    rec("12:00:22", "say: I can't control lights."),
    turn_line("12:00:23", 2.66),
    rec("12:00:30", "heard 1.2s of speech at -35 dBFS: 'Shine your red'"),
    rec("12:00:31", "they kept talking after a pause: dropping the half-made reply and listening on"),
    rec("12:00:33", "heard 3.0s of speech at -36 dBFS: 'Shine your red light on me, please.'"),
    brain("12:00:35"),
    rec("12:00:36", "say: I can't control lights."),
    turn_line("12:00:37", 2.9),
    # about itself, searched on the web: the about command has it now
    rec("12:01:00", "heard 2.4s of speech at -40 dBFS: 'What version firmware are you using?'"),
    brain("12:01:01"),
    rec("12:01:01", "say: Let me look that up."),
    rec("12:01:01", "searched Exa for 'Puck voice assistant firmware version 2026': 5 pages in 0.33s (meetpuck.app)",
        logger="puck_server.lookup"),
    rec("12:01:03", "say: I am running puckOS firmware."),
    turn_line("12:01:04", 1.15),
    # about itself, still open
    rec("12:02:00", "heard 1.0s of speech at -40 dBFS: 'What were you trained on?'"),
    brain("12:02:01"),
    rec("12:02:02", "say: A team of engineers."),
    turn_line("12:02:03", 2.0),
    # not understood
    rec("12:03:00", "heard 1.2s of speech at -35 dBFS: 'Um hip hot.'"),
    brain("12:03:01"),
    rec("12:03:02", "say: I'm not sure what \"um hip hot\" means."),
    turn_line("12:03:03", 2.9),
    # a guard caught the model
    rec("12:04:00", "heard 1.4s of speech at -36 dBFS: 'Can you Google search something?'"),
    brain("12:04:01"),
    rec("12:04:02", "the model made up a lookup ('I can search the web for you.'): looking it up for real",
        level="WARNING", logger="puck_server.tiiny_brain"),
    rec("12:04:03", "say: I found pages about it, but I'm not sure of the exact number."),
    turn_line("12:04:04", 3.0),
    # slow, with a search
    rec("12:05:00", "heard 2.0s of speech at -36 dBFS: 'How do you make hydroxyapatite crystals?'"),
    brain("12:05:01"),
    rec("12:05:02", "searched Exa for 'how to make hydroxyapatite crystals': 5 pages in 0.40s (a.org)",
        logger="puck_server.lookup"),
    rec("12:05:13", "say: Mix calcium and phosphate at pH 10."),
    turn_line("12:05:14", 12.5),
    # the same command twice, both worked: not "said again"
    rec("12:06:00", "heard 1.5s of speech at -36 dBFS: 'Louder.'"),
    rec("12:06:00", "command: Command(kind='volume', seconds=0, label='', every=False, place='', text='', "
                    "then=None, level=15, change=True)"),
    rec("12:06:01", "say: Volume 85 percent."),
    turn_line("12:06:01", 0.9),
    rec("12:06:05", "heard 1.5s of speech at -36 dBFS: 'Louder.'"),
    rec("12:06:05", "command: Command(kind='volume', seconds=0, label='', every=False, place='', text='', "
                    "then=None, level=15, change=True)"),
    rec("12:06:06", "say: Volume 100 percent."),
    turn_line("12:06:06", 0.9),
    # speech with no words: one loud, one quiet
    rec("12:07:00", "heard 1.9s of speech at -30 dBFS: ''"),
    rec("12:07:05", "heard 1.9s of speech at -50 dBFS: ''"),
    # stopped mid-answer
    rec("12:08:00", "heard 2.0s of speech at -34 dBFS: \"What's inside a spin column?\""),
    brain("12:08:01"),
    rec("12:08:02", "say: A silica membrane that binds DNA."),
    rec("12:08:03", "abort (user)"),
    turn_line("12:08:04", 1.8),
    # stopped before it answered, then hung up: them ending it, not a breakage
    rec("12:09:00", "heard 1.7s of speech at -42 dBFS: 'I think we got a clean band.'"),
    rec("12:09:01", "abort (user)"),
    rec("12:09:02", f"puck {PUCK} disconnected", logger="puck"),
    # a simulated puck's conversation isn't Puck's day
    rec("12:10:00", "puck sim:00:00:00:00:01 connected (protocol v1)", logger="puck"),
    rec("12:10:01", "heard 1.0s of speech at -30 dBFS: 'Simulated question?'"),
    brain("12:10:02"),
    rec("12:10:03", "say: I can't do that myself. I can only talk."),
    turn_line("12:10:04", 9.0),
    rec("12:10:05", "puck sim:00:00:00:00:01 disconnected", logger="puck"),
    # an error mid-answer, with its traceback, then the server restarts
    rec("12:11:00", f"puck {PUCK} connected from away (protocol v1)", logger="puck"),
    rec("12:11:01", "say: Hi! I'm listening."),
    rec("12:11:05", "heard 2.0s of speech at -36 dBFS: \"What's the weather?\""),
    rec("12:11:06", "reply failed", level="ERROR"),
    rec("12:11:06", "Traceback (most recent call last):", level=""),
    rec("12:11:06", '  File "x.py", line 1, in <module>', level=""),
    rec("12:11:06", "RuntimeError: the box went away", level=""),
    rec("12:11:30", "Started puck-server.service - Puck voice server.", level="", pid=1),
    rec("12:11:31", "away listener on 127.0.0.1:8443, for Tailscale Funnel", logger="puck", pid=200),
    rec("12:12:00", "words count mismatch on 100.0% of the lines (1/1)", level="WARNING", logger="phonemizer", pid=200),
    rec("12:12:01", "rejected a voice connection from away (203.0.113.4): not a paired puck's token",
        level="WARNING", logger="puck", pid=200),
]


def journal(records: list[dict]) -> list[bytes]:
    return [json.dumps(r).encode() for r in records]


def the_day(records: list[dict] = A_DAY) -> review.Day:
    return review.assemble(list(review.parse_json_lines(journal(records))), DAY)


class Assemble(unittest.TestCase):
    def setUp(self):
        self.d = the_day()
        self.by_text = {t.heard: t for t in self.d.turns}

    def test_counts(self):
        d = self.d
        self.assertEqual((d.sessions, d.away, d.wakes, d.restarts), (2, 2, 1, 1))
        self.assertEqual(len(d.empty), 2)
        self.assertIn("rejected a voice connection", d.refused[0])
        self.assertNotIn("Simulated question?", self.by_text, "a simulated puck's turn")
        self.assertNotIn("Shine your red", self.by_text, "a piece they kept talking after")

    def test_routes(self):
        t = self.by_text
        self.assertEqual(t["Louder."].route, "command")
        self.assertEqual(t["What version firmware are you using?"].route, "search")
        self.assertEqual(t["What were you trained on?"].route, "model")
        self.assertEqual(t["What version firmware are you using?"].searches, ["Puck voice assistant firmware version 2026"])
        self.assertEqual(t["How do you make hydroxyapatite crystals?"].latency, 12.5)

    def test_what_went_wrong(self):
        d = self.d
        review.mark_again(d.turns)
        review.mark_now(d.turns)
        got = {t.heard: review.classify(t)[0] for t in d.turns}
        self.assertEqual(got["Puck here, what's up? Calibrate the microphone."], "miss")
        self.assertEqual(got["Shine a red light at me."], "cant")
        self.assertEqual(got["What version firmware are you using?"], "itself")
        self.assertEqual(got["What were you trained on?"], "itself")
        self.assertEqual(got["Um hip hot."], "didnt_get")
        self.assertEqual(got["Can you Google search something?"], "guard")
        self.assertEqual(got["What's the weather?"], "broke")
        self.assertEqual(got["I think we got a clean band."], "", "stopped, then hung up: that was them")
        self.assertEqual(got["Louder."], "")
        t = self.by_text
        self.assertEqual(t["Shine a red light at me."].again.heard, "Shine your red light on me, please.")
        self.assertIsNone(t["Louder."].again, "two louders that both worked")
        self.assertEqual(t["Puck here, what's up? Calibrate the microphone."].now, "mic_calibrate", "with the greeting gone")
        self.assertEqual(t["What version firmware are you using?"].now, "about_firmware")
        self.assertEqual(t["What were you trained on?"].now, "")
        self.assertEqual(t["What's the weather?"].errors, ["reply failed"])

    def test_traceback_names_the_exception(self):
        (error,) = self.d.errors.values()
        self.assertEqual(error[1:], ["puck_server.session: reply failed", 1, "RuntimeError: the box went away"])


class NewGuards(unittest.TestCase):
    """What the nightly report must notice about the sums calculator and the box (2026-12-18)."""

    def one(self, warning):
        turn = review.Turn(at=datetime(2026, 12, 18, 10, 0), heard="How many gallons?", brain=True)
        turn.warnings.append(warning)
        return review.classify(turn)

    def test_a_sum_that_could_not_be_worked_out(self):
        self.assertEqual(self.one("a sum the model wrote can't be worked out: '[= lots of]'"),
                         ("guard", "wrote a sum that couldn't be worked out"))
        self.assertEqual(self.one("a sum the model began was never finished: '[= 3 * 90'")[1],
                         "wrote a sum that couldn't be worked out")

    def test_the_wrong_amount_converted(self):
        self.assertEqual(self.one("the box set up the same amount again ('2 * 90 liters to gallons') instead of "
                                  "changing the units of what it had just said (540.0 liters): saying 142.7 gallons")[1],
                         "changed the units of the wrong amount")

    def test_a_sum_that_nearly_reached_the_voice(self):
        self.assertEqual(self.one("a sum reached the voice unworked ('That is [= 3 * 14] runs.'): not said")[1],
                         "nearly read a sum out as written")

    def test_the_brain_being_loaded_back(self):
        self.assertEqual(self.one("taking the box back: it has Qwen3.8-27B, and Puck needs Qwen4-35B-A3B")[1],
                         "had to load its brain back onto the Tiiny box")

    def test_files_that_came_back_too_late_to_be_used(self):
        """They asked Puck to look in their files, their notebook answered first, and the box's vault
        was still reading when a further sentence would have been an interruption (FILES_BY_S)."""
        self.assertEqual(self.one("their files hadn't come back 8s after the answer: answered without them")[1],
                         "answered before your files could be read")


class Report(unittest.TestCase):
    def setUp(self):
        self.text = review.render(the_day())

    def test_sections(self):
        text = self.text
        self.assertTrue(text.startswith("# What Puck got wrong: Sunday 13 December 2026\n"))
        for heading in ("Broke mid-answer", "Caught by its guards", "Not understood", "Said it couldn't",
                        "Questions about itself", "Maybe a command", "Slow", "Cut off mid-answer",
                        "Speech with no words", "Errors", "Connections", "Drafted fixes"):
            self.assertIn(f"\n## {heading}\n", text)
        self.assertIn("Fixed since: now understood as `mic_calibrate`.", text)
        self.assertIn('Said again 10 s later: "Shine your red light on me, please."', text)
        self.assertIn("RuntimeError: the box went away", text)
        self.assertIn("1 more time it was stopped before it said anything.", text)
        self.assertIn("12.5 s, the model, after a search", text)
        self.assertIn("**12:07:00** 1.9 s at -30 dBFS", text)
        self.assertNotIn("12:07:05", text, "too quiet to have been words")
        self.assertNotIn("Simulated", text)
        self.assertNotIn("phonemizer", text)

    def test_drafted_fixes_are_only_whats_open(self):
        drafts = self.text.split("## Drafted fixes", 1)[1]
        self.assertIn('    ("What were you trained on?", "about"),', drafts)
        self.assertIn('    ("Shine a red light at me.", "flashlight"),', drafts)
        self.assertNotIn("Calibrate the microphone", drafts, "fixed since")
        self.assertNotIn("version firmware", drafts, "fixed since")
        for line in drafts.splitlines():
            self.assertFalse(line.startswith("    ") and line.endswith(" "), f"no hard breaks in code: {line!r}")

    def test_nothing_wrong(self):
        d = the_day([rec("09:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck"),
                     rec("09:00:02", "heard 1.5s of speech at -36 dBFS: 'Louder.'"),
                     rec("09:00:02", "command: Command(kind='volume', seconds=0, label='')"),
                     rec("09:00:03", "say: Volume 85 percent."), turn_line("09:00:03", 0.9)])
        self.assertIn("Nothing went wrong that the log can show.", review.render(d))


class HowLongAStartTook(unittest.TestCase):
    """The watch's hello says it (app 1.10.0 on): asked about on 2026-12-24, no log could tell."""

    def day(self, *starts):
        said = [(at, bodies.start_line({"body": {"start": {"over": over, "wifi_up": over == "wifi", "found_ms": ms // 2, "open_ms": ms}}}))
                for at, over, ms in starts]
        return the_day([rec(at, text) for at, text in said]
                       + [rec("12:00:00", "heard 1.5s of speech at -36 dBFS: 'Louder.'"),
                          rec("12:00:00", "command: Command(kind='volume', seconds=0, label='')"),
                          rec("12:00:01", "say: Volume 85 percent."), turn_line("12:00:01", 0.9)])

    def test_in_the_report(self):
        text = review.render(self.day(("09:00:00", "phone", 1100), ("10:00:00", "phone", 6400), ("11:00:00", "wifi", 300)))
        self.assertIn("Typical wait from a tap on the watch until it was through to Puck: 1.1 s, 6.4 s at most "
                      "(2 over the phone, 1 over Wi-Fi).", text)
        self.assertIn("until it was through to Puck: 0.3 s (1 over Wi-Fi).", review.render(self.day(("09:00:00", "wifi", 300))))
        self.assertNotIn("until it was through", review.render(self.day()))

    def test_how_many_of_them_had_the_way_got_ready(self):
        """The watch finds the way as the wrist comes up (app 1.13.0): the report says for how many taps that was worth it, and why not
        for the others. It said nothing at all on a day when it was worth it for none (a review, 2026-12-27)."""
        def report(*starts):
            said = [rec(f"{9 + i:02}:00:00", bodies.start_line({"body": {"start": {"over": "phone", "wifi_up": False, "found_ms": 3, "open_ms": 300, **s}}}))
                    for i, s in enumerate(starts)]
            return re.search(r"through to Puck: 0.3 s, 0.3 s at most \((.*)\)\.", review.render(the_day(said)))[1]
        ready, slow, dead = {"ready_ms": 4100, "ready_times": 7}, {"ready_times": 2, "ready_not": "slow"}, {"ready_times": 9, "ready_not": "failed"}
        self.assertEqual(report(ready, dict(ready, ready_ms=0)), "2 over the phone; the way was got ready before the tap for 2 of 2")
        self.assertEqual(report(ready, slow, dead, {"ready_times": 0}, dead),
                         "5 over the phone; the way was got ready before the tap for 1 of 5; not for the others: its connection was no good (2), "
                         "it didn't answer in time (1), none begun since the tap before (1)")
        self.assertEqual(report(dead, {"ready_times": 0}), "2 over the phone; the way was got ready before the tap for 0 of 2; not for the others: "
                                                           "its connection was no good (1), none begun since the tap before (1)")
        self.assertEqual(report({}, {}), "2 over the phone", "an older app doesn't say")
        for why, sentence in bodies.NOT_TAKEN.items():
            self.assertIn(f"others: {sentence} (2)", report({"ready_times": 1, "ready_not": why}, {"ready_times": 3, "ready_not": why}))


class HowItWentOver(unittest.TestCase):
    """What shows without a word is counted too, each day against the week before it (2026-12-24)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        for patch in (mock.patch.object(record, "RECORD_DIR", self.data / "record"), mock.patch.object(entries, "FILE", self.data / "entry-checks.json")):
            patch.start()
            self.addCleanup(patch.stop)

    def line(self, of="How it went over"):
        return next((x for x in review.render(the_day()).splitlines() if x.startswith(of)), "")

    def test_a_day_by_itself(self):
        self.assertRegex(self.line(), r"^How it went over: 1 asked again, 2 cut off\. That is \d+ signs of trouble in 100 exchanges\.$")

    def test_against_the_week_before(self):
        (self.data / "record").mkdir()
        fine = {"at": "2026-12-10T12:00:00", "heard": "What time is it?"}
        rows = [fine] * 36 + [fine | {"said_again": True}, fine | {"interrupted": True}, fine | {"heard": "No, I said tomato."}, fine | {"heard": "Go on."}]
        (self.data / "record" / "2026-12-10.jsonl").write_text("\n".join(map(json.dumps, rows)))
        (self.data / "record" / "2026-12-01.jsonl").write_text("\n".join([json.dumps(fine | {"interrupted": True})] * 50))
        self.assertIn(" in 100 exchanges; in the 7 days before it was 8.", self.line())

    def test_what_is_praise_and_what_is_wanting_more(self):
        n = lambda heard: [k for k in ("wanted more", "praised", "put right") if review.went_over([{"heard": heard}])[k]]
        for heard, what in (("Perfect.", "praised"), ("Great, thanks.", "praised"), ("That was a good answer, Puck.", "praised"),
                            ("Exactly what I needed.", "praised"), ("Wow, that's amazing.", "praised"), ("That's correct.", "praised"),
                            ("Go on.", "wanted more"), ("Yes, tell me more about it, please.", "wanted more"), ("What else?", "wanted more"),
                            ("No, it's 72 degrees.", "put right")):
            with self.subTest(heard):
                self.assertEqual(n(heard), [what])
        for heard in ("Great, now set a timer.", "Is that the right one?", "What's the perfect temperature?", "Thank you.", "Okay.",
                      "Continue with step five.", "Good morning.", "No, thanks."):
            with self.subTest(heard):
                self.assertEqual(n(heard), [])

    def test_its_own_questions(self):
        self.assertEqual(self.line("Puck asked"), "")
        entries.FILE.write_text(json.dumps({"entries": [], "answers": [
            ["2026-12-13", "weighed", "wrong"], ["2026-12-13", "weighed", "right"], ["2026-12-13", "diluted", "none"], ["2026-12-12", "ph", "wrong"]]}))
        self.assertEqual(self.line("Puck asked"), "Puck asked 3 questions about lab entries: 1 put something right, 1 was about something that "
                                                  "was right, 1 not answered or left open.")


class Edges(unittest.TestCase):
    def test_bad_records_are_skipped(self):
        bad = rec("12:00:05", "", level="")
        bad["MESSAGE"] = list(b"12:00:05 INFO    puck_server.session: heard 1.0s of speech at -40 dBFS: 'caf\xff'")
        lines = list(review.parse_json_lines([b"not json", b"[]", b"", json.dumps({"MESSAGE": "no time"}).encode(),
                                              json.dumps(bad).encode()]))
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].logger, "puck_server.session")
        self.assertIn("caf", lines[0].text)

    def test_other_days_are_left_out(self):
        other = rec("12:00:05", "heard 1.0s of speech at -40 dBFS: 'Yesterday.'")
        other["__REALTIME_TIMESTAMP"] = str(int(datetime(2026, 12, 12, 23, 0).timestamp() * 1e6))
        self.assertEqual(the_day([other]).turns, [])

    def test_greeting_matches_the_session(self):
        for text, greeting in [("Puck here, what's up? Calibrate the microphone.", "Puck here, what's up?"),
                               ("Hi! I'm listening. Set a timer.", "Hi! I'm listening."),
                               ("Puck here.", "Puck here, what's up?"), ("Set a timer.", "")]:
            self.assertEqual(review.after_greeting(text, greeting), session._strip_greeting_echo(text, greeting))

    def test_parse_day(self):
        today = date(2026, 12, 13)
        self.assertEqual(review.parse_day("yesterday", today), date(2026, 12, 12))
        self.assertEqual(review.parse_day("today", today), today)
        self.assertEqual(review.parse_day("2026-01-02", today), date(2026, 1, 2))
        with self.assertRaises(ValueError):
            review.parse_day("last tuesday", today)

    def test_audio_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index.tsv"
            index.write_text("time\tfile\tseconds\tlevel_dbfs\tpeak\theard\n"
                             "12:03:00\t120300-001.2s.wav\t1.20\t-35.0\t0.1\tUm hip hot.\n"
                             "12:03:01\t120301-000.4s.wav\t0.40\t-50.0\t0.1\tUm\n"
                             "broken line\n")
            d = the_day()
            review.attach_audio(d, index)
            (t,) = [t for t in d.turns if t.heard == "Um hip hot."]
            self.assertTrue(t.audio.endswith("120300-001.2s.wav"))


# Nothing parsed, so meant.py had a second look; and whose voice Puck thought it was hearing.
SECOND_LOOK = [
    rec("08:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck"),
    # misheard, offered rather than done, and taken up
    rec("08:00:05", "heard 1.2s of speech at -36 dBFS: 'Tim the screen.'"),
    rec("08:00:05", "'Tim the screen.' sounds like 'dim the screen' (0.86, next 0.79)", logger="puck_server.meant"),
    rec("08:00:05", "nothing parsed; 'Tim the screen.' sound like 'dim the screen' (0.86) -> screen_brightness"),
    rec("08:00:05", "command: Command(kind='meant_offer', seconds=0, label='', text='dim the screen')"),
    rec("08:00:06", "say: Did you mean: dim the screen? Say yes, and I will."),
    turn_line("08:00:06", 0.9),
    rec("08:00:12", "heard 0.8s of speech at -36 dBFS: 'Yes.'"),
    rec("08:00:12", "they said yes to the guess: screen_brightness"),
    rec("08:00:12", "command: Command(kind='screen_brightness', seconds=0, label='', level=50)"),
    rec("08:00:13", "say: Screen 50 percent."),
    turn_line("08:00:13", 0.8),
    # said another way: a reading, so it just answered
    rec("08:01:00", "heard 2.0s of speech at -38 dBFS: 'What Wi Fi are you on?'"),
    rec("08:01:00", "'What Wi Fi are you on?' means 'about_net' (0.71, next 0.52)", logger="puck_server.meant"),
    rec("08:01:00", "nothing parsed; 'What Wi Fi are you on?' meaning like 'about_net' (0.71) -> about_net"),
    rec("08:01:00", "command: Command(kind='about_net', seconds=0, label='')"),
    rec("08:01:01", "say: I'm on the home network, over Wi-Fi."),
    turn_line("08:01:01", 1.0),
    # offered, and nobody said yes (the parser has learned these words since)
    rec("08:02:00", "heard 1.5s of speech at -36 dBFS: 'Be more blunt.'"),
    rec("08:02:00", "'Be more blunt.' means 'persona_step' (0.69, next 0.60)", logger="puck_server.meant"),
    rec("08:02:00", "nothing parsed; 'Be more blunt.' meaning like 'turn your humor down' (0.69) -> persona_step"),
    rec("08:02:00", "command: Command(kind='meant_offer', seconds=0, label='', text='turn your humor down')"),
    rec("08:02:01", "say: Did you mean: turn your humor down? Say yes, and I will."),
    turn_line("08:02:01", 0.9),
    # a long answer that went to a voice it doesn't know: judged in a thread, so written down after
    rec("08:03:00", "heard 6.0s of speech at -30 dBFS: 'Tell me how phage display selects binders.'"),
    brain("08:03:01"),
    rec("08:03:02", "say: Phage display puts the peptide on the coat protein."),
    turn_line("08:03:03", 1.2),
    rec("08:03:04", "that long answer went to a voice I don't know (0.18); say only answer me to "
                    "have me keep quiet for those"),
    # the same, with "only answer me" on: no answer at all, and that isn't a breakage
    rec("08:04:00", "heard 5.0s of speech at -31 dBFS: 'What is the melting point of agarose?'"),
    rec("08:04:01", "that wasn't the user (0.11, and only answering them is on): not answering"),
    rec("08:04:30", f"puck {PUCK} disconnected", logger="puck"),
]


class SecondLook(unittest.TestCase):
    """What meant.py made of sentences no pattern fitted."""

    def setUp(self):
        self.d = the_day(SECOND_LOOK)
        self.by_text = {t.heard: t for t in self.d.turns}
        self.text = review.render(self.d)

    def test_a_mishearing_is_offered_and_taken_up(self):
        g = self.by_text["Tim the screen."].guess
        self.assertEqual((g.why, g.kind, g.like, g.phrasing), ("sound", "screen_brightness",
                                                               "dim the screen", "dim the screen"))
        self.assertEqual((g.score, g.next_best), (0.86, 0.79))
        self.assertTrue(g.said_yes, "the next thing said was a yes")
        self.assertEqual(self.by_text["Tim the screen."].command, "meant_offer")

    def test_a_rewording_is_answered_outright(self):
        t = self.by_text["What Wi Fi are you on?"]
        self.assertEqual((t.guess.why, t.guess.kind, t.command), ("meaning", "about_net", "about_net"))
        self.assertEqual(t.guess.next_best, 0.52)
        self.assertFalse(t.guess.said_yes, "nothing was offered: it just answered")

    def test_an_offer_nobody_took_up(self):
        t = self.by_text["Be more blunt."]
        self.assertEqual((t.command, t.guess.like), ("meant_offer", "turn your humor down"))
        self.assertFalse(t.guess.said_yes)
        self.assertEqual(t.now, "persona_step", "the parser has learned these words since")

    def test_the_report_tells_the_two_apart(self):
        text = self.text
        self.assertIn("\n## Worked out what you meant\n", text)
        self.assertIn("3 things needed a second look to understand (2 said another way, 1 misheard)"
                      "; 1 of 2 offers taken up.", text)
        self.assertIn('misheard: nearest to "dim the screen" (0.86, next 0.79); offered "dim the screen", '
                      "and you said yes.", text)
        self.assertIn("said another way: it means `about_net` (0.71, next 0.52); answered as `about_net`.", text)
        self.assertIn('offered "turn your humor down", and no yes came, so nothing was done.', text)
        self.assertIn("Fixed since: the parser knows these words now, as `persona_step`.", text)

    def test_only_rewordings_are_drafted_for_the_parser(self):
        drafted = self.text.split("## Worked out what you meant", 1)[1]
        self.assertIn('    ("What Wi Fi are you on?", "about_net"),', drafted)
        self.assertNotIn('("Tim the screen.', drafted, "a mishearing must never be taught as a command")
        self.assertNotIn('("Be more blunt.', drafted, "the parser knows it now")

    def test_no_section_when_nothing_needed_a_second_look(self):
        self.assertNotIn("Worked out what you meant", review.render(the_day()))


# 2026-12-18, with one word changed so that the parser still doesn't know the sentence: asked how
# loud their voice was, Puck gave its own volume, was told no, and gave it again.
GUESSED_WRONG = [
    rec("17:50:50", f"puck {PUCK} connected (protocol v1)", logger="puck"),
    rec("17:51:01", "heard 1.8s of speech at -39 dBFS: 'How strong is my voice?'"),
    rec("17:51:01", "'How strong is my voice?' means 'volume_ask' (0.68, next 0.64)", logger="puck_server.meant"),
    rec("17:51:01", "nothing parsed; 'How strong is my voice?' meaning like 'volume_ask' (0.68) -> volume_ask"),
    rec("17:51:01", "command: Command(kind='volume_ask', seconds=0, label='')"),
    rec("17:51:01", "say: My volume is at 73 percent."),
    turn_line("17:51:04", 0.8),
    rec("17:51:09", "heard 2.9s of speech at -39 dBFS: 'No, how strong is my voice?'"),
    rec("17:51:09", "'No, how strong is my voice?' means 'volume_ask' (0.70, next 0.63)", logger="puck_server.meant"),
    rec("17:51:09", "nothing parsed; 'No, how strong is my voice?' meaning like 'volume_ask' (0.70) -> volume_ask"),
    rec("17:51:09", "command: Command(kind='volume_ask', seconds=0, label='')"),
    rec("17:51:09", "say: My volume is at 73 percent."),
    turn_line("17:51:12", 0.8),
    # the same command twice, and nobody objecting: two commands that worked
    rec("17:52:00", "heard 1.0s of speech at -36 dBFS: 'Louder.'"),
    rec("17:52:00", "command: Command(kind='volume', seconds=0, label='', level=15, change=True)"),
    rec("17:52:01", "say: Volume 88 percent."),
    turn_line("17:52:01", 0.8),
    rec("17:52:05", "heard 1.0s of speech at -36 dBFS: 'Louder.'"),
    rec("17:52:05", "command: Command(kind='volume', seconds=0, label='', level=15, change=True)"),
    rec("17:52:06", "say: Volume 100 percent."),
    turn_line("17:52:06", 0.8),
    # a rewording nobody objected to is still one to teach
    rec("17:53:00", "heard 2.0s of speech at -38 dBFS: 'What Wi Fi are you on?'"),
    rec("17:53:00", "'What Wi Fi are you on?' means 'about_net' (0.71, next 0.52)", logger="puck_server.meant"),
    rec("17:53:00", "nothing parsed; 'What Wi Fi are you on?' meaning like 'about_net' (0.71) -> about_net"),
    rec("17:53:00", "command: Command(kind='about_net', seconds=0, label='')"),
    rec("17:53:01", "say: I'm on the home network, over Wi-Fi."),
    turn_line("17:53:01", 1.0),
    rec("17:53:30", f"puck {PUCK} disconnected", logger="puck"),
]


class ToldNo(unittest.TestCase):
    """A guess that ran without a hitch and answered the wrong question looks, in the log, exactly like one
    that was right. What tells them apart is what was said next."""

    def setUp(self):
        self.d = the_day(GUESSED_WRONG)
        self.text = review.render(self.d)
        self.by_text = {t.heard: t for t in self.d.turns}

    def test_these_words_are_still_unknown_to_the_parser(self):
        """(Or this class tests nothing: a sentence the parser has learned since is never drafted anyway.)"""
        for t in self.d.turns:
            if "strong" in t.heard:
                self.assertEqual(t.now, "", t.heard)

    def test_no_and_the_same_words_again_means_the_answer_was_wrong(self):
        first = self.by_text["How strong is my voice?"]
        self.assertTrue(first.objected)
        self.assertIs(first.again, self.by_text["No, how strong is my voice?"])
        self.assertEqual(review.classify(first), ("again", "they said no, and asked again"))
        section = self.text.split("## Had to say it again", 1)[1].split("\n## ", 1)[0]
        self.assertIn('"How strong is my voice?"', section)
        self.assertIn("They said no, and asked again.", section)
        self.assertIn('Said again 5 s later: "No, how strong is my voice?"', section)

    def test_the_same_command_twice_with_no_objection_is_just_that(self):
        louder = [t for t in self.d.turns if t.heard == "Louder."]
        self.assertEqual([(t.again, t.objected) for t in louder], [(None, False), (None, False)])
        self.assertNotIn('"Louder."', self.text.split("## Had to say it again", 1)[1].split("\n## ", 1)[0])

    def test_a_guess_they_said_no_to_is_never_drafted_as_a_test(self):
        guessed = self.text.split("## Worked out what you meant", 1)[1]
        self.assertIn("They said no and asked again: this guess was wrong", guessed)
        self.assertNotIn('("How strong is my voice?", "volume_ask")', guessed)
        self.assertNotIn('("No, how strong is my voice?", "volume_ask")', guessed, "the objection is guessed the same way")
        self.assertIn('    ("What Wi Fi are you on?", "about_net"),', guessed, "one nobody objected to is still taught")

    def test_nor_is_it_drafted_from_the_family_its_words_belong_to(self):
        """Found in review: the list above was guarded and the one below it was not. "How strong is the volume of
        my voice?", taken for Puck's volume and objected to, came out under Drafted fixes as a command to *set*
        the volume, because "volume" is one of the words that names a family."""
        records = [rec("09:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck")]
        for clock, said in (("09:00:05", "How strong is the volume of my voice?"), ("09:00:12", "No, how strong is the volume of my voice?")):
            records += [rec(clock, f"heard 2.0s of speech at -39 dBFS: {said!r}"),
                        rec(clock, f"{said!r} means 'volume_ask' (0.68, next 0.64)", logger="puck_server.meant"),
                        rec(clock, f"nothing parsed; {said!r} meaning like 'volume_ask' (0.68) -> volume_ask"),
                        rec(clock, "command: Command(kind='volume_ask', seconds=0, label='')"),
                        rec(clock, "say: My volume is at 73 percent."),
                        turn_line(clock, 0.8)]
        records.append(rec("09:01:00", f"puck {PUCK} disconnected", logger="puck"))
        d = the_day(records)
        text = review.render(d)
        first = next(t for t in d.turns if t.heard.startswith("How strong"))
        self.assertTrue(first.objected and not first.now, "or this tests nothing")
        self.assertTrue(review.family(first.heard), "it has to name a family for a draft to be made of it at all")
        self.assertIn("## Had to say it again", text)
        self.assertNotIn("## Drafted fixes", text)
        self.assertNotIn('"volume"),', text)

    def test_nor_is_the_no_itself_drafted(self):
        """Found in the review of the fix above: the sentence they said no to was skipped, and the "no" that
        followed it, the same words with a no in front, was drafted as the same wrong command."""
        records = [rec("09:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck")]
        for clock, said in (("09:00:05", "How strong is the volume of my voice?"), ("09:00:12", "No, how strong is the volume of my voice?")):
            records += [rec(clock, f"heard 2.0s of speech at -39 dBFS: {said!r}"), brain(clock),
                        rec(clock, "say: I can't change that."), turn_line(clock, 0.8)]
        records.append(rec("09:01:00", f"puck {PUCK} disconnected", logger="puck"))
        d = the_day(records)
        text = review.render(d)
        self.assertEqual([review.classify(t)[0] for t in d.turns], ["cant", "cant"], "or neither is in a section to be drafted from")
        self.assertTrue(d.turns[0].objected)
        self.assertNotIn("## Drafted fixes", text)
        self.assertNotIn('"volume"),', text)

    def test_what_counts_as_saying_no(self):
        for said, objects in (("No, how loud is my voice?", True), ("Nope. How loud is my voice?", True),
                              ("I said how loud is my voice", True), ("That's not what I asked.", True),
                              ("Hey Puck, no, how loud is my voice?", True),
                              ("Not what I'd call loud.", False), ("Notebook entry.", False),
                              ("Normal mode.", False), ("How loud is my voice?", False), ("Noise level?", False)):
            self.assertEqual(review._OBJECTS.match(review._bare(said)) is not None, objects, said)

    def test_the_call_is_taken_off_as_the_session_takes_it_off(self):
        """Found in review: this file knew "Hey Puck" only when it was spelled right, and the recognizer writes
        "Hey Buck" for it about four times in ten."""
        for said, objects in (("Hey Buck, no, how loud is my voice?", True), ("A buck, no, how loud is my voice?", True),
                              ("Hey yo, Buck, no. How loud is my voice?", True), ("Hey Buck, how loud is my voice?", False)):
            self.assertEqual(review._OBJECTS.match(review._bare(said)) is not None, objects, said)
        self.assertEqual(review._bare("Hey Buck."), "Hey Buck.", "a call alone stays as it was heard")
        self.assertEqual(review.family("Hey Buck, set a timer for ten minutes."), "timer")
        # ...and what the model got at the time is read again as the session would read it today
        records = [rec("09:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck"),
                   rec("09:00:05", "heard 2.4s of speech at -36 dBFS: 'Hey Buck, calibrate my mic.'"),
                   brain("09:00:06"), rec("09:00:07", "say: I can't run that myself."), turn_line("09:00:08", 1.4),
                   rec("09:01:00", f"puck {PUCK} disconnected", logger="puck")]
        (turn,) = the_day(records).turns
        self.assertIsNone(review.commands.parse(turn.heard), "the parser takes the call off itself now: use another sentence")
        review.mark_now([turn])
        self.assertEqual(turn.now, "mic_calibrate")

    def test_what_a_skill_answers_now_counts_as_fixed_since(self):
        """A question the model got, that one of Puck's skills (skills/) answers today."""
        records = [rec("09:00:00", f"puck {PUCK} connected (protocol v1)", logger="puck"),
                   rec("09:00:05", "heard 2.1s of speech at -36 dBFS: 'Hey Puck, which machine are you on?'"),
                   brain("09:00:06"), rec("09:00:07", "say: I run on a small computer."), turn_line("09:00:08", 1.4),
                   rec("09:01:00", f"puck {PUCK} disconnected", logger="puck")]
        (turn,) = the_day(records).turns
        self.assertIsNone(review.commands.parse(turn.heard))
        review.mark_now([turn])
        self.assertEqual(turn.now, "the whereabouts skill")


class WhoseVoice(unittest.TestCase):
    """The voiceprint's own lines: a stranger noted, and a stranger not answered."""

    def setUp(self):
        self.d = the_day(SECOND_LOOK)
        self.by_text = {t.heard: t for t in self.d.turns}
        self.text = review.render(self.d)

    def test_both_are_counted(self):
        self.assertEqual([score for _, score in self.d.strangers], [0.18, 0.11])
        self.assertEqual(self.by_text["What is the melting point of agarose?"].not_answered, 0.11)
        self.assertEqual(self.by_text["Tell me how phage display selects binders."].voice, 0.18)
        self.assertIsNone(self.by_text["Tell me how phage display selects binders."].not_answered)

    def test_keeping_quiet_is_not_a_breakage(self):
        t = self.by_text["What is the melting point of agarose?"]
        self.assertEqual((t.not_answered, t.cut), (0.11, ""))
        self.assertEqual(review.classify(t)[0], "", "it said nothing on purpose")

    def test_the_report_shows_what_it_heard(self):
        text = self.text
        self.assertIn("\n## A voice it didn't know\n", text)
        self.assertIn("2 of the 2 things heard that were long and clear enough to judge scored under the "
                      "line your voiceprint draws (never under 0.30)", text)
        self.assertIn("1 time it kept quiet, because only answering you is on.", text)
        self.assertIn('scored 0.11 (5.0 s at -31 dBFS): didn\'t answer "What is the melting point of agarose?"', text)
        self.assertIn('scored 0.18 (6.0 s at -30 dBFS): answered "Tell me how phage display selects binders."', text)
        self.assertIn("1 not answered (a voice it didn't know)", text, "in the list of things to look at")

    def test_a_simulated_pucks_voice_is_nobodys_request(self):
        d = the_day(SECOND_LOOK + [
            rec("09:00:00", "puck sim:00:00:00:00:01 connected (protocol v1)", logger="puck"),
            rec("09:00:01", "heard 5.0s of speech at -30 dBFS: 'Simulated question?'"),
            brain("09:00:02"),
            rec("09:00:03", "say: Something."),
            turn_line("09:00:04", 1.0),
            rec("09:00:05", "that long answer went to a voice I don't know (0.02); say only answer me to "
                            "have me keep quiet for those"),
        ])
        text = review.render(d)
        self.assertIn("2 of the 2 things heard", text, "devsim's voice is a stranger, and no request of theirs")
        self.assertIn("- …and 1 more, with no request to tie them to.", text)
        self.assertNotIn("Simulated", text)

    def test_no_section_without_the_voiceprint(self):
        self.assertNotIn("A voice it didn't know", review.render(the_day()))


class Main(unittest.TestCase):
    def test_writes_the_report_into_its_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "journal.json"
            src.write_bytes(b"\n".join(journal(A_DAY)))
            out = Path(tmp) / "notebook" / review.FOLDER
            self.assertEqual(review.main(["--date", "2026-12-13", "--journal", str(src), "--out", str(out)]), 0)
            report = out / "2026-12-13.md"
            self.assertTrue(report.read_text().startswith("# What Puck got wrong"))
            self.assertEqual([p.name for p in out.iterdir()], ["2026-12-13.md"], "no temporary files left")
            self.assertEqual(review.main(["--date", "2026-12-13", "--journal", str(src), "--out", str(out)]), 0)

    def test_no_report_for_a_quiet_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "journal.json"
            src.write_bytes(b"")
            out = Path(tmp) / "out"
            self.assertEqual(review.main(["--date", "2026-12-13", "--journal", str(src), "--out", str(out)]), 0)
            self.assertFalse(out.exists())

    def test_journal_trouble_fails_cleanly(self):
        with mock.patch.object(review.subprocess, "run", side_effect=FileNotFoundError("journalctl")):
            self.assertEqual(review.main(["--date", "2026-12-13"]), 1)
        failed = subprocess.CompletedProcess([], 1, b"", b"No journal files were found.")
        with mock.patch.object(review.subprocess, "run", return_value=failed):
            self.assertEqual(review.main(["--date", "2026-12-13"]), 1)

    def test_reads_the_servers_journal_for_that_day(self):
        done = subprocess.CompletedProcess([], 0, b"\n".join(journal(A_DAY[:3])), b"")
        with mock.patch.object(review.subprocess, "run", return_value=done) as run:
            lines = review.read_journal(DAY)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:5], ["journalctl", "--user", "--unit", "puck-server", "--no-pager"])
        self.assertEqual(cmd[-4:], ["--since", "2026-12-13 00:00:00", "--until", "2026-12-14 00:00:00"])
        self.assertEqual(len(lines), 3)

    def test_on_the_box_it_reads_the_system_service_puck(self):
        # The box runs Puck as the system's "puck" (box-install writes PUCK_UNIT=puck, PUCK_JOURNAL=system): with
        # the laptop's defaults every night read a unit that isn't there and found nothing to record.
        done = subprocess.CompletedProcess([], 0, b"\n".join(journal(A_DAY[:3])), b"")
        with mock.patch.object(review, "UNIT", "puck"), mock.patch.object(review, "SYSTEM_JOURNAL", True), \
                mock.patch.object(review.subprocess, "run", return_value=done) as run:
            lines = review.read_journal(DAY)
            self.assertEqual(review.journal_command(), "journalctl -u puck")
        self.assertEqual(run.call_args[0][0][:4], ["journalctl", "--unit", "puck", "--no-pager"])
        self.assertEqual(len(lines), 3)


class CatchingUp(unittest.TestCase):
    def test_due_days_are_missing_or_unfinished(self):
        today = date(2026, 12, 13)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            done = folder / "2026-12-12.md"
            done.write_text("# What Puck got wrong: finished")
            empty = folder / "2026-12-10.md"
            empty.write_text("")  # a power cut's leftover: written late, but not a report
            midday = folder / "2026-12-11.md"
            midday.write_text("written while the day was on")
            at = datetime(2026, 12, 11, 13, 0).timestamp()
            os.utime(midday, (at, at))
            late = datetime(2026, 12, 13, 3, 30).timestamp()
            os.utime(done, (late, late))
            os.utime(empty, (late, late))
            self.assertEqual(review.due(folder, today), [date(2026, 12, d) for d in range(6, 12)])

    def test_the_nightly_run_writes_each_due_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            done = subprocess.CompletedProcess([], 0, b"\n".join(journal(A_DAY)), b"")
            quiet = subprocess.CompletedProcess([], 0, b"", b"")

            def run(cmd, **kwargs):
                return done if "2026-12-13 00:00:00" in cmd else quiet

            with mock.patch.object(review.subprocess, "run", side_effect=run), \
                    mock.patch.object(review, "date", wraps=date) as fake_date:
                fake_date.today.return_value = date(2026, 12, 14)
                self.assertEqual(review.main(["--out", str(out)]), 0)
            self.assertEqual([p.name for p in out.iterdir()], ["2026-12-13.md"], "quiet days get no report")

    def test_the_servers_notebook_setting_wins(self):
        shown = subprocess.CompletedProcess([], 0, 'PUCK_BRAIN=tiiny "PUCK_NOTEBOOK_DIR=/srv/lab notebook"\n', "")
        with mock.patch.dict(review.os.environ, {"PUCK_NOTEBOOK_DIR": ""}), \
                mock.patch.object(review.subprocess, "run", return_value=shown):
            self.assertEqual(review.notebook_dir(), Path("/srv/lab notebook"))
        with mock.patch.dict(review.os.environ, {"PUCK_NOTEBOOK_DIR": ""}), \
                mock.patch.object(review.subprocess, "run", side_effect=FileNotFoundError("systemctl")):
            self.assertEqual(review.notebook_dir(), notebook.NOTEBOOK_DIR)


class NotesSearchLeavesReportsAlone(unittest.TestCase):
    def test_only_day_files_are_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "2026").mkdir()
            (root / "2026" / "2026-12-13.md").write_text("## 14:00\n\nGrew hydroxyapatite crystals at pH 10.\n")
            (root / review.FOLDER).mkdir()
            (root / review.FOLDER / "2026-12-13.md").write_text(
                '# What Puck got wrong\n\n"How do you make hydroxyapatite crystals?" pH 10 search\n')
            pages = Own(notebook_root=root).notebook_pages("hydroxyapatite crystals pH")
            self.assertEqual([p.title for p in pages], ["the notebook, 2026-12-13"])
            self.assertEqual(notebook.last_entry(root)[1], "Grew hydroxyapatite crystals at pH 10.")


if __name__ == "__main__":
    unittest.main()
