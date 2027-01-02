"""One Puck, several bodies (bodies.py): which body it speaks through, what that body can sense,
one conversation for all of them. Built 2026-12-14, after the watch, asked "how much do you know
about the container you're in?", answered "I'm Puck, running Puck OS on an ESP32-S3"."""
import asyncio
import json
import re
import tempfile
import time
import unittest
from unittest import mock
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import quick
import test_brain
from test_realtime import ClosableWS, setUpModule, tearDownModule  # noqa: F401
from test_session import FakeCtx
from puck_server import bodies, review
from puck_server.app import Context, UNIFIED_KEY
from puck_server.brain import Conversation
from puck_server import session as session_mod
from puck_server.session import Session
from test_brain import chunk

WATCH_HELLO = {"type": "hello", "body": {
    "kind": "watch", "model": "Pixel Watch 4", "haptics": True,
    "sensors": ["heart_rate", "steps", "moving", "on_wrist"],
    "readings": {"heart_rate": 72, "heart_rate_age_s": 60, "steps_today": 4312, "moving": False, "on_wrist": True}}}


class WhatTheBodySays(unittest.TestCase):
    def test_a_hello_says_what_the_start_took(self):
        """"Many seconds" of galaxy, asked about on 2026-12-24, and the log couldn't say what they were spent on."""
        def line(**start):
            return bodies.start_line({"type": "hello", "body": {"kind": "watch", "start": start}})
        said = line(over="phone", wifi_up=False, found_ms=740, open_ms=1050)
        self.assertEqual(said, "the watch was through 1.1 s after the tap: over the phone, Wi-Fi asleep "
                               "(0.7 s to find the way, 0.3 s to open it)")
        self.assertIn("over Wi-Fi, Wi-Fi up (0.1 s to find the way, 0.1 s to open it, the app itself up 0.6 s before)",
                      line(over="wifi", wifi_up=True, found_ms=60, open_ms=140, app_ms=620))
        for text in (said, line(over="wifi", wifi_up=True, found_ms=60, open_ms=140, app_ms=620)):
            self.assertTrue(review._THROUGH.match(text), text)
        for junk in ({}, {"over": "the moon", "found_ms": 1, "open_ms": 2}, {"over": "wifi", "found_ms": "1", "open_ms": 2},
                     {"over": "wifi", "found_ms": 5, "open_ms": 2}, {"over": "wifi", "found_ms": True, "open_ms": 2},
                     {"over": "wifi", "found_ms": 1, "open_ms": 10**9}, {"over": "wifi", "found_ms": -1, "open_ms": 2}):
            self.assertEqual(line(**junk), "", junk)
        for hello in ({}, {"body": None}, {"body": []}, {"body": {"start": "soon"}}, [], None):
            self.assertEqual(bodies.start_line(hello), "", hello)
        self.assertIn("the app itself", line(over="wifi", found_ms=1, open_ms=2, app_ms=3))
        self.assertNotIn("the app itself", line(over="wifi", found_ms=1, open_ms=2, app_ms="3"))

    def test_a_hello_says_that_the_way_was_got_ready_before_the_tap(self):
        """App 1.13.0 on: the way to Puck is found before a tap, and the log says whether it was there, and what that costs."""
        def line(**more):
            return bodies.start_line({"type": "hello", "body": {"start": {"over": "phone", "wifi_up": False, "found_ms": 4, "open_ms": 310, **more}}})
        said = line(ready_ms=4120, ready_times=12)
        self.assertEqual(said, "the watch was through 0.3 s after the tap: over the phone, Wi-Fi asleep (0.0 s to find the way, "
                               "got ready 4.1 s before the tap, 0.3 s to open it; 12 begun since the tap before)")
        self.assertTrue(review._THROUGH.match(said))
        self.assertIn("0.3 s to open it; 3 begun since the tap before)", line(ready_times=3), "none was there for this one")
        self.assertIn("0.3 s to open it; none begun since the tap before)", line(ready_times=0, ready_not="old"), "Puck's tile may not be among the watch's")
        self.assertIn("(0.0 s to find the way, got ready 0.0 s before the tap, 0.3 s to open it)", line(ready_ms=0))
        for junk in ({}, {"ready_ms": "4120", "ready_times": "3"}, {"ready_ms": True, "ready_times": True}, {"ready_ms": None, "ready_times": []},
                     {"ready_ms": -1, "ready_times": -3}, {"ready_ms": 10**9, "ready_times": 10**9}, {"ready_times": "0"}, {"ready_times": False}, {"ready_not": "old"}):
            self.assertNotIn("ready", line(**junk), junk)
            self.assertNotIn("begun", line(**junk), junk)
            self.assertTrue(line(**junk), junk)

    def test_why_the_way_that_was_got_ready_was_not_taken(self):
        """Without it nobody could tell from the log whether it is any good on a wrist: only that it was made."""
        def line(**more):
            return bodies.start_line({"type": "hello", "body": {"start": {"over": "phone", "found_ms": 900, "open_ms": 1200, "ready_times": 2, **more}}})
        self.assertTrue(line(ready_not="gone").endswith("; 2 begun since the tap before, the last not taken: its network had gone)"), line(ready_not="gone"))
        self.assertFalse(review._THROUGH.match(line(ready_not="gone"))[4], "not one of those that were worth it")
        self.assertNotIn("not taken", line(ready_not="gone", ready_ms=3000))
        for junk in ("", "x" * 5000, "gone)\n00:00:00 INFO    puck: heard", 1, None, True, ["gone"], {"gone": 1}):
            self.assertEqual(line(ready_not=junk), line(), junk)

    KOTLIN = Path(__file__).resolve().parents[2] / "watch/app/src/main/java/net/puck/watch/PuckClient.kt"

    @unittest.skipUnless(KOTLIN.exists(), "the watch app's code isn't here")   # (on the box: the night held every fix against this failure)
    def test_every_word_the_watch_may_say_has_its_sentence(self):
        """And none is here that it never says."""
        self.assertEqual(set(re.findall(r'(?:notTaken|throw NotReady|\?: NotReady)\("(\w+)"', self.KOTLIN.read_text())), set(bodies.NOT_TAKEN))

    def test_the_watch(self):
        b = bodies.from_hello(WATCH_HELLO)
        self.assertEqual((b.kind, b.model), ("watch", "Pixel Watch 4"))
        self.assertTrue(b.can("heart_rate"))
        self.assertEqual(b.readings["steps_today"], 4312)

    def test_no_body_is_the_puck(self):
        self.assertEqual(bodies.from_hello({"type": "hello"}).kind, "puck")
        self.assertFalse(bodies.from_hello({"type": "hello"}).can("heart_rate"))

    def test_nonsense_is_dropped(self):
        b = bodies.from_hello({"body": {"kind": "toaster", "model": "x" * 500 + "\x1b[2J",
                                        "sensors": ["heart_rate", "x-ray"],
                                        "readings": {"heart_rate": 900, "steps_today": -3, "moving": "yes"}}})
        self.assertEqual(b.kind, "puck")
        self.assertLessEqual(len(b.model), 40)
        self.assertNotIn("\x1b", b.model)
        self.assertEqual(b.sensors, ("heart_rate",))
        self.assertEqual(b.readings, {})


class WhatPuckIsTold(unittest.TestCase):
    def test_on_the_wrist(self):
        body = bodies.from_hello(WATCH_HELLO)
        line, state = bodies.prompt_line(body), bodies.describe_state(body.readings)
        self.assertIn("on their wrist", line)
        self.assertIn("Pixel Watch 4", line)
        self.assertIn("4,312 steps today", state)
        self.assertIn("heart rate 72", state)

    def test_old_readings_are_not_now(self):
        say = bodies.describe_state
        self.assertEqual(say({"activity": "still"}), "")   # only "neither exercising nor asleep"
        self.assertEqual(say({"activity": "exercising", "activity_age_s": 107315}), "")
        self.assertEqual(say({"steps_today": 40, "steps_today_age_s": 45296}),
                         "From their watch: 40 steps today (counted 13 hours ago).")
        self.assertEqual(say({"steps_today": 40, "steps_today_age_s": 60}), "From their watch: 40 steps today.")
        log, noon = bodies.BodyLog(None), datetime(2026, 12, 16, 12).timestamp()
        log.record("w", {"steps_today": 40, "steps_today_age_s": 11 * 3600}, noon)
        self.assertIn("counted 11 hours ago", say(log.recent(noon)))   # what the brain is really given

    def test_on_the_bench(self):
        line = bodies.prompt_line(bodies.Body())
        self.assertIn("puck on their lab bench", line)

    def test_who_are_you(self):
        settings = SimpleNamespace(about="I'm Puck, running Puck OS on an ESP32-S3 with a round screen. "
                                         "I think with Qwen, hear with Parakeet, and speak with Kokoro.")
        on_wrist = bodies.about(bodies.from_hello(WATCH_HELLO), settings)
        self.assertIn("on your wrist", on_wrist)
        self.assertNotIn("ESP32", on_wrist)
        self.assertIn("I think with Qwen", on_wrist)
        on_the_bench = bodies.about(bodies.Body(), settings)
        self.assertIn("ESP32-S3", on_the_bench)   # (said by the body, not by the prompt every body shares: 2026-12-21)
        self.assertIn("I think with Qwen", on_the_bench)


class TheLog(unittest.TestCase):
    def test_kept_and_recent(self):
        with tempfile.TemporaryDirectory() as d:
            log = bodies.BodyLog(Path(d))
            now = time.time()
            log.record("02:00:00:00:00:0a", {"heart_rate": 72, "heart_rate_age_s": 120, "steps_today": 4000}, when=now)
            recent = log.recent(now)
            self.assertEqual(recent["heart_rate"], 72)
            self.assertAlmostEqual(recent["heart_rate_age_s"], 120, delta=1)
            self.assertEqual(list(Path(d).glob("*.tsv")), [])   # the watch's own log brings it, once
            self.assertNotIn("heart_rate", log.recent(now + 2 * 3600))   # stale: not "now" any more

    def test_an_older_reading_never_replaces_a_newer_one(self):
        log = bodies.BodyLog(None)
        now = time.time()
        log.record("w", {"heart_rate": 80}, when=now)
        log.record("w", {"heart_rate": 60, "heart_rate_age_s": 600}, when=now)
        self.assertEqual(log.recent(now)["heart_rate"], 80)


class OneConversation(unittest.TestCase):
    def ctx(self, convos):
        ctx = object.__new__(Context)
        ctx._conversations = convos
        return ctx

    def test_every_body_shares_it(self):
        ctx = self.ctx({})
        puck = ctx.conversation_for("02:00:00:00:00:0b")
        self.assertIs(ctx.conversation_for("02:00:00:00:00:0a"), puck)

    def test_what_was_said_before_is_carried_on(self):
        old = Conversation([{"role": "user", "content": "The competent cells are in the freezer."}])
        ctx = self.ctx({"02:00:00:00:00:0b": old})
        self.assertIs(ctx.conversation_for("02:00:00:00:00:0a"), old)
        self.assertEqual(list(ctx._conversations), [UNIFIED_KEY])

    def test_simulators_keep_their_own(self):
        ctx = self.ctx({})
        self.assertIsNot(ctx.conversation_for("sim:1"), ctx.conversation_for("02:00:00:00:00:0b"))


class ThroughTheSession(quick.Case):
    def said(self, ws):
        return " ".join(o["text"] for _, k, o in ws.sent
                        if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start")

    async def run_command(self, s, cmd):
        async for line in s.run_command(cmd):
            yield line

    async def lines(self, s, cmd):
        return [line async for line in s.run_command(cmd)]

    async def test_the_watch_knows_it_is_the_watch(self):
        from puck_server.commands import Command
        ctx = FakeCtx()
        ctx.settings.about = "I'm Puck, running Puck OS on an ESP32-S3 with a round screen. I think with Qwen."
        ctx.body_log = bodies.BodyLog(None)
        s = Session(ClosableWS(), ctx, "02:00:00:00:00:0a")
        await s.handle_text(json.dumps(WATCH_HELLO))
        self.assertEqual(s.body.kind, "watch")
        self.assertIn("on their wrist", s.conversation.body)
        said = " ".join(await self.lines(s, Command("about")))
        self.assertIn("on your wrist", said)
        await s.close()

    async def test_away_from_home_the_watch_says_so_and_is_not_asked_for_wifi(self):
        """Paired, it would have been asked after every conversation to fetch the puck's Wi-Fi list."""
        from types import SimpleNamespace
        ctx = FakeCtx()
        ctx.body_log = bodies.BodyLog(None)
        ctx.devices = {}
        ctx.away = SimpleNamespace(key_for=lambda device: "11" * 32, payload=lambda: {"sync": "new"})
        asked = []

        async def call(name, args, wait_s=None):
            asked.append(name)

        for hello, device in ((WATCH_HELLO, "02:00:00:00:00:0a"), ({"type": "hello"}, "02:00:00:00:00:0b")):
            s = Session(ClosableWS(), ctx, device)
            await s.handle_text(json.dumps(hello))
            s.call_device_tool = call
            asked.clear()
            await s._maybe_sync_net()
            self.assertEqual(asked, [] if hello is WATCH_HELLO else ["self.network.check_in"])
            if hello is WATCH_HELLO:
                self.assertIn("your home network", s._about_net())
                s.links = object()
                # (the machine Puck really runs on: it named the wrong machine for two days after moving to a Tiiny box)
                with mock.patch("puck_server.homenet.on_the_box", return_value=True):
                    self.assertIn("on your wrist, and I reach your Tiiny box over the internet", s._about_net())
                s.links = None
            await s.close()

    async def test_heart_rate_on_the_wrist_is_measured(self):
        from puck_server.commands import Command
        ctx = FakeCtx()
        ctx.body_log = bodies.BodyLog(None)
        s = Session(ClosableWS(), ctx, "02:00:00:00:00:0a")
        await s.handle_text(json.dumps(WATCH_HELLO))
        asked = []

        async def device_tool(name, args, wait_s=None):
            asked.append((name, args))
            return "ok", {"heart_rate": 81, "heart_rate_age_s": 0}

        s.device_tool = device_tool
        said = await self.lines(s, Command("body", text="heart_rate"))
        self.assertEqual(said, ["Your heart rate is 81 beats a minute."])
        self.assertEqual(asked, [("self.body.status", {"measure": True})])
        self.assertEqual(ctx.body_log.recent()["heart_rate"], 81)
        await s.close()

    async def test_what_the_watch_s_start_took_is_in_the_log(self):
        s = Session(ClosableWS(), FakeCtx(), "02:00:00:00:00:0a")
        hello = {**WATCH_HELLO, "body": {**WATCH_HELLO["body"], "start": {"over": "phone", "wifi_up": False, "found_ms": 700, "open_ms": 1000}}}
        with self.assertLogs("puck_server.session", "INFO") as logs:
            await s.handle_text(json.dumps(hello))
        self.assertTrue(any("the watch was through 1.0 s after the tap: over the phone, Wi-Fi asleep" in line for line in logs.output))
        await s.close()

    async def test_from_the_puck_it_is_the_watch_s_last_reading(self):
        from puck_server.commands import Command
        ctx = FakeCtx()
        ctx.body_log = bodies.BodyLog(None)
        ctx.body_log.record("02:00:00:00:00:0a", {"heart_rate": 70, "heart_rate_age_s": 300})
        s = Session(ClosableWS(), ctx, "02:00:00:00:00:0b")
        await s.handle_text(json.dumps({"type": "hello"}))
        said = await self.lines(s, Command("body", text="heart_rate"))
        self.assertEqual(said, ["Your watch read 70 beats a minute, 5 minutes ago."])
        s2 = Session(ClosableWS(), FakeCtx(), "02:00:00:00:00:0b")
        s2.ctx.body_log = bodies.BodyLog(None)
        self.assertEqual(await self.lines(s2, Command("body", text="steps")),
                         ["I can only read your steps from your watch. Ask me there."])
        await s.close()
        await s2.close()


class ToldToTheModel(test_brain.Brain):
    for _name in [n for n in dir(test_brain.Brain) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def test_the_body_goes_with_the_question(self):
        body = bodies.from_hello(WATCH_HELLO)
        self.convo.body, self.convo.wearer = bodies.prompt_line(body), bodies.describe_state(body.readings)
        self.bridge.lines = [chunk("Fine.", done=True, reason="stop")]
        await self.ask("How am I doing?")
        messages = self.bridge.requests[-1]["messages"]
        self.assertTrue(messages[0]["content"].endswith(self.convo.body))
        # How they seem changes by the minute: right in front of the question, never at the top, where
        # one different word makes the box read everything again.
        self.assertIn("From their watch:", self.convo.wearer)
        self.assertEqual([m["content"] for m in messages[-2:]], [self.convo.wearer, "How am I doing?"])
        self.assertNotIn("From their watch:", messages[0]["content"])

    async def test_an_alert_goes_with_the_question_that_follows_it(self):
        """"The Prusa needs you: it stopped the gear at 40 percent." -- "What should I do about it?" The model had never
        heard of it (2026-12-22)."""
        self.bridge.lines = [chunk("Look at the nozzle.", done=True, reason="stop")]
        self.convo.unasked = "The Prusa needs you: it stopped the gear at 40 percent."
        self.convo.spoke_at = time.monotonic()
        await self.ask("What should I do about it?")
        before, question = [m["content"] for m in self.bridge.requests[-1]["messages"][-2:]]
        self.assertIn(self.convo.unasked, before)
        self.assertEqual(question, "What should I do about it?")
        self.assertNotIn("Prusa", self.convo.their_words(), "Puck's words, never theirs to search the web with")
        self.convo.spoke_at -= 900
        await self.ask("How do I store competent cells?")
        self.assertNotIn("without being asked", json.dumps(self.bridge.requests[-1]["messages"]), "a while ago")


class TheWatchesBatch(unittest.TestCase):
    def test_checked_and_kept_each_at_its_own_time(self):
        now = time.time()
        raw = [{"t": (now - 3600) * 1000, "metric": "heart_rate", "value": 64},
               {"t": (now - 60) * 1000, "metric": "steps_today", "value": 5210},
               {"t": (now - 30) * 1000, "metric": "activity", "value": "exercising"},
               {"t": (now + 9999) * 1000, "metric": "heart_rate", "value": 70},     # the future
               {"t": (now - 30) * 1000, "metric": "blood_type", "value": "O"},      # not a metric
               {"t": (now - 30) * 1000, "metric": "heart_rate", "value": 999},      # not a heart
               "garbage"]
        entries = bodies.clean_batch(raw, now)
        self.assertEqual([m for _, m, _ in entries], ["heart_rate", "steps_today", "activity"])
        log = bodies.BodyLog(None)
        log.record_batch("w", entries)
        self.assertEqual(log.recent(now)["activity"], "exercising")
        self.assertEqual(log.recent(now)["steps_today"], 5210)
        self.assertIn("they are exercising", bodies.describe_state(log.recent(now)))


class OnlyThePuckHasARing(quick.Case):
    async def test_the_watch_is_not_asked_for_the_puck_s_memory_ring(self):
        ctx = FakeCtx()
        ctx.settings.memory_ring = True
        ctx.body_log = bodies.BodyLog(None)
        s = Session(ClosableWS(), ctx, "02:00:00:00:00:0a")
        await s.handle_text(json.dumps(WATCH_HELLO))
        await asyncio.sleep(0.05)
        tools = [o["payload"]["params"]["name"] for _, k, o in s.ws.sent if k == "json" and o.get("type") == "mcp"]
        self.assertNotIn("self.screen.memory", tools)
        await s.close()


class NothingOfABatchIsLost(unittest.TestCase):
    """The first night (2026-12-14): 382 readings sent, 44 rows on disk, and no background heart
    rate among them, because the hello's newer reading arrived first and older ones were skipped."""

    def rows(self, d):
        return [line.split("\t") for p in sorted(Path(d).glob("*.tsv")) for line in p.read_text().splitlines()[1:]]

    def test_older_than_the_hello_is_still_kept(self):
        now = time.time()
        entries = bodies.clean_batch([{"t": (now - 600 + 2 * i) * 1000, "metric": "heart_rate", "value": 60 + i % 30}
                                      for i in range(282)], now)
        with tempfile.TemporaryDirectory() as d:
            log = bodies.BodyLog(Path(d))
            log.record("w", {"heart_rate": 94, "heart_rate_age_s": 5}, when=now)   # the hello
            log.record_batch("w", entries)
            self.assertTrue(log.save("w", entries))
            self.assertEqual(len(self.rows(d)), 282)
            self.assertEqual(log.recent(now)["heart_rate"], 94)   # and the newest is still the newest

    def test_sent_twice_is_kept_once(self):
        now = time.time()
        entries = [(now - 60 + i, "heart_rate", 70) for i in range(10)]
        with tempfile.TemporaryDirectory() as d:
            log = bodies.BodyLog(Path(d))
            log.save("w", entries)
            log.save("w", entries + [(now - 5, "steps_today", 12)])
            self.assertEqual(len(self.rows(d)), 11)

    def test_each_in_the_file_of_its_day(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            bodies.BodyLog(Path(d)).save("w", [(now, "heart_rate", 70), (now - 86400, "heart_rate", 60)])
            self.assertEqual([p.read_text().count("\n") for p in sorted(Path(d).glob("*.tsv"))], [2, 2])

    def test_half_a_line_is_not_joined_onto(self):
        now = time.time()
        with tempfile.TemporaryDirectory() as d:
            log = bodies.BodyLog(Path(d))
            log.save("w", [(now, "heart_rate", 70)])
            path = next(Path(d).glob("*.tsv"))
            path.write_text(path.read_text() + "2026-12-1")
            log.save("w", [(now, "steps_today", 5)])
            self.assertTrue(path.read_text().splitlines()[-1].endswith("\tsteps_today\t5"))

    def test_a_disk_that_refuses_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "body").write_text("a file where the folder should be")
            self.assertFalse(bodies.BodyLog(Path(d) / "body").save("w", [(time.time(), "heart_rate", 70)]))

    def test_a_number_too_big_to_be_a_time(self):
        self.assertEqual(bodies.clean_batch([{"t": 10 ** 400, "metric": "heart_rate", "value": 70}]), [])


class TheWatchHearsItWasKept(quick.Case):
    async def test_acknowledged_only_once_on_disk(self):
        now = time.time()
        msg = {"type": "body_log", "id": "seg-1", "entries": [{"t": now * 1000, "metric": "heart_rate", "value": 70}]}
        with tempfile.TemporaryDirectory() as d:
            ctx = FakeCtx()
            ctx.body_log = bodies.BodyLog(Path(d) / "body")
            s = Session(ClosableWS(), ctx, "w")
            acks = lambda: [o for _, k, o in s.ws.sent if k == "json" and o.get("type") == "body_log"]
            await s.handle_text(json.dumps(msg))
            self.assertEqual([(a["id"], a["saved"]) for a in acks()], [("seg-1", True)])
            blocked = Path(d) / "blocked"
            blocked.write_text("")
            ctx.body_log = bodies.BodyLog(blocked)
            await s.handle_text(json.dumps({**msg, "id": "seg-2"}))
            self.assertEqual(len(acks()), 1)   # not kept: the watch sends it again next time
            # Nothing usable in it: acknowledged, or the watch would send it for ever.
            await s.handle_text(json.dumps({"type": "body_log", "id": "seg-3", "entries": ["garbage"]}))
            self.assertEqual(acks()[-1]["id"], "seg-3")
            await s.close()


class TheWatchIsNotThePuck(quick.Case):
    async def watch(self):
        ctx = FakeCtx()
        ctx.body_log = bodies.BodyLog(None)
        s = Session(ClosableWS(), ctx, "w")
        await s.handle_text(json.dumps(WATCH_HELLO))
        return s

    async def test_a_failed_measurement_is_not_passed_off_as_now(self):
        from puck_server.commands import Command
        s = await self.watch()

        async def device_tool(name, args, wait_s=None):
            return "ok", {"heart_rate": 80, "heart_rate_age_s": 4 * 3600}   # it couldn't measure: the last it had

        s.device_tool = device_tool
        said = " ".join([line async for line in s.run_command(Command("body", text="heart_rate"))])
        self.assertIn("couldn't get a steady reading", said)
        self.assertIn("80 beats a minute, 4 hours ago", said)
        self.assertNotIn("Your heart rate is", said)
        await s.close()

    async def test_an_old_step_count_says_how_old_it_is(self):
        """2026-12-16: with the watch off the wrist, a count from hours before would have been said as if it
        were now."""
        from puck_server.commands import Command
        for age, expected in ((600, "You've taken 40 steps today."),
                              (45296, "Your watch counted 40 steps today, as of 13 hours ago.")):
            s = await self.watch()

            async def device_tool(name, args, wait_s=None):
                return "ok", {"steps_today": 40, "steps_today_age_s": age}
            s.device_tool = device_tool
            self.assertEqual([line async for line in s.run_command(Command("body", text="steps"))], [expected])
            await s.close()

    async def test_which_version(self):
        """Asked on the watch (2026-12-16): "only the puck on the bench can do" that."""
        from puck_server.commands import Command
        s = await self.watch()
        s.ctx.describe_firmware = lambda device: f"version of {device}"
        self.assertEqual([line async for line in s.run_command(Command("about_firmware"))], ["version of w"])
        await s.close()

    async def test_the_puck_s_own_things_are_asked_for_there(self):
        """What the watch really cannot do, each with its own reason rather than one blanket line."""
        from puck_server.commands import Command
        from puck_server.session import PUCK_ONLY
        s = await self.watch()
        for kind, expect in (("screen_style", "screen"),
                             ("mic_gain", "microphone gain"), ("hearing_start", "no wake word")):
            said = [line async for line in s.run_command(Command(kind, text="face"))]
            self.assertEqual(len(said), 1, kind)
            self.assertIn(expect, said[0], kind)
            self.assertIn("bench", said[0], kind)
        self.assertIsNone(s._training)
        await s.close()

    async def test_the_watch_asks_for_the_arm_not_the_room(self):
        """A watch is on their wrist and cannot be across the room from them. And since its wake word
        is gated on a wrist raise, the commonest real "Hey Puck" is said with the arm already up, so
        that is what it asks for first (the user pointed this out, 2026-12-18)."""
        from puck_server import session as sess
        s = await self.watch()
        places = s._wake_places()
        self.assertIs(places, sess.WAKE_WORD_PLACES_ON_THE_WRIST)
        self.assertIn("wrist up", places[0])
        self.assertIn("wrist up", places[-1], "the case that has to work is asked for again at the end")
        for impossible in ("across the room", "metres back", "one side of me", "back turned"):
            self.assertFalse(any(impossible in p for p in places), impossible)
        self.assertIn("wrist up", s._wake_word_opening())
        await s.close()

    async def test_the_bench_puck_still_asks_for_the_room(self):
        """It sits on the bench and they walk around it: that set was right for it."""
        from puck_server import session as sess
        s = await self.watch()
        s.body = bodies.Body(kind="puck")
        self.assertIs(s._wake_places(), sess.WAKE_WORD_PLACES)
        self.assertIn("across the room", " ".join(s._wake_places()))
        await s.close()

    async def test_a_place_past_the_end_does_not_fall_off_it(self):
        """The two lists are different lengths, and a session paused on the watch and picked up on the
        puck (or the other way) would index past the end of the shorter one."""
        from puck_server import session as sess
        s = await self.watch()
        s._wake_place = len(sess.WAKE_WORD_PLACES_ON_THE_WRIST) + 5
        self.assertTrue(s._wake_places()[min(s._wake_place, len(s._wake_places()) - 1)])
        s.body = bodies.Body(kind="puck")
        self.assertTrue(s._wake_places()[min(s._wake_place, len(s._wake_places()) - 1)])
        await s.close()

    async def test_recording_the_room_and_training_are_not_the_puck_s_alone(self):
        """They are pure microphone work: the audio arrives the same way from either body, and a wake
        word for the watch has to be trained on the watch's own microphone (2026-12-18)."""
        from puck_server.commands import Command
        s = await self.watch()
        for kind in ("record_noise", "calibrate_room"):
            said = [line async for line in s.run_command(Command(kind))]
            self.assertTrue(said and "bench" not in said[0], f"{kind}: {said}")
            self.assertIsNotNone(s._noise, kind)
            s._noise, s._calibrating = None, False
        said = [line async for line in s.run_command(Command("training_start", text="wake_word"))]
        self.assertTrue(said and "bench" not in said[0], said)
        self.assertEqual(s._training, "wake_word")
        await s.close()

    async def test_the_bench_puck_says_whose_wrist_it_would_be(self):
        """It has no wrist to watch, and the session must not be left half-open."""
        from puck_server.commands import Command
        s = await self.watch()
        s.body = bodies.Body(kind="puck")
        said = " ".join([line async for line in s.run_command(Command("training_start", text="flick"))])
        self.assertIn("your watch", said)
        self.assertIsNone(s._training, "a session was left open on a body with no wrist")
        await s.close()

    async def test_and_on_the_watch_it_opens_and_asks_the_watch_to_watch(self):
        from puck_server.commands import Command
        s = await self.watch()
        sent = []
        async def send_json(msg):
            sent.append(msg)
        s.send_json = send_json
        said = " ".join([line async for line in s.run_command(Command("training_start", text="flick"))])
        self.assertIn("Wrist flicks", said)
        self.assertEqual(s._training, "flick")
        self.assertIn({"type": "gesture", "state": "start"}, sent)
        await s.close()

    async def test_a_capture_tells_the_watch_to_outlive_the_screen(self):
        """The hole this closes: told to say it "with your gloves on and your hands in the hood", they
        walked to the hood, the watch face took over with the display still lit, and the session was
        ended on the way -- 30 recordings with no way back to them (2026-12-18)."""
        s = await self.watch()
        self.assertFalse(s._capturing())
        for attr, value in (("_noise", []), ("_training", "wake_word")):
            setattr(s, attr, value)
            self.assertTrue(s._capturing(), attr)
            setattr(s, attr, None)
        await s.close()

    async def test_a_tap_picks_a_broken_off_session_up_again(self):
        """It used to be picked up only by a wake word, which the watch hasn't got -- so on the watch a
        session broken off could never be resumed at all."""
        import time as _time
        s = await self.watch()
        s.ctx.training_paused = {"kind": "wake_word", "place": 5,
                                 "counts": {"wake_word": 30}, "at": _time.monotonic()}
        again = s._resume_training()
        self.assertIn("30 recordings so far", again)
        self.assertIn("gloves", again, "it picks up at the position they had reached")
        self.assertEqual(s._training, "wake_word")
        self.assertEqual(s._wake_place, 5)
        await s.close()

    async def test_but_not_one_that_went_cold(self):
        import time as _time
        from puck_server import session as sess
        s = await self.watch()
        s.ctx.training_paused = {"kind": "wake_word", "place": 5, "counts": {"wake_word": 30},
                                 "at": _time.monotonic() - sess.TRAINING_RESUME_S - 1}
        self.assertEqual(s._resume_training(), "")
        self.assertIsNone(s._training)
        await s.close()

    async def test_the_watch_is_told_to_keep_listening_while_it_records(self):
        """The hole this closes: the command was accepted, Puck said "Recording a minute of background
        noise", and then the watch's microphone went off after the answer and a minute of nothing was
        recorded. The puck never showed it, because the puck never stops listening (2026-12-18)."""
        s = await self.watch()
        self.assertFalse(s._their_turn_next(), "nothing is being recorded yet")
        for attr, value in (("_noise", []), ("_training", "wake_word")):
            setattr(s, attr, value)
            self.assertTrue(s._their_turn_next(), attr)
            setattr(s, attr, None)
        await s.close()

    async def test_a_recording_says_which_microphone_made_it(self):
        """The puck's chain and the watch's are nothing alike, and a model trained on a mixture of the
        two learns neither (training.py)."""
        s = await self.watch()
        self.assertEqual(s._recorded_on(), s.body.kind)
        self.assertNotEqual(s._recorded_on(), "puck")
        await s.close()

    async def ask(self, cmd, answers):
        """What the watch says to `cmd`, and the tools it was asked for; `answers`: tool -> its value."""
        s, calls = await self.watch(), []

        async def device_tool(name, arguments, wait_s=None):
            calls.append((name, arguments))
            return ("ok", answers[name]) if name in answers else ("unknown", "Unknown tool")
        s.device_tool = device_tool
        said = " ".join([line async for line in s.run_command(cmd)])
        await s.close()
        return said, calls

    async def test_one_reading_taken_when_asked(self):
        """Puck asks the watch for the barometer, and says what came back."""
        from puck_server.commands import Command
        s = await self.watch()
        s.body = bodies.Body(kind="watch", sensors=("pressure",))
        calls = []

        async def device_tool(name, arguments, wait_s=None):
            calls.append((name, arguments))
            return "ok", {"pressure_hpa": 1013.4}
        s.device_tool = device_tool
        said = " ".join([line async for line in s.run_command(Command("sensor", text="pressure"))])
        self.assertEqual(calls, [("self.sensor.read", {"what": "pressure"})])
        self.assertIn("1013 hectopascals", said)
        await s.close()

    async def test_a_sensor_the_watch_never_claimed_is_not_asked_for(self):
        from puck_server.commands import Command
        s = await self.watch()
        s.body = bodies.Body(kind="watch", sensors=("heart_rate",))
        calls = []

        async def device_tool(name, arguments, wait_s=None):
            calls.append((name, arguments))
            return "ok", {}
        s.device_tool = device_tool
        said = " ".join([line async for line in s.run_command(Command("sensor", text="skin_temperature"))])
        self.assertEqual(calls, [], "it asked for a sensor the watch doesn't have")
        self.assertIn("didn't tell me it has", said)
        await s.close()

    async def test_a_sensor_that_answers_nothing_is_not_a_zero(self):
        from puck_server.commands import Command
        s = await self.watch()
        s.body = bodies.Body(kind="watch", sensors=("pressure",))

        async def device_tool(name, arguments, wait_s=None):
            return "ok", {}          # registered, and no event arrived in time
        s.device_tool = device_tool
        said = " ".join([line async for line in s.run_command(Command("sensor", text="pressure"))])
        self.assertIn("couldn't get a reading", said)
        for not_said in ("0 hectopascals", "hectopascals,"):
            self.assertNotIn(not_said, said)
        await s.close()

    async def test_a_reading_out_of_range_from_the_watch_is_refused(self):
        from puck_server.commands import Command
        s = await self.watch()
        s.body = bodies.Body(kind="watch", sensors=("pressure",))

        async def device_tool(name, arguments, wait_s=None):
            return "ok", {"pressure_hpa": 7.0}   # not a pressure any barometer of ours reads
        s.device_tool = device_tool
        with self.assertLogs("puck_server.session", "WARNING"):
            said = " ".join([line async for line in s.run_command(Command("sensor", text="pressure"))])
        self.assertIn("didn't look right", said)
        await s.close()

    async def test_the_puck_does_not_claim_an_accelerometer_it_hasnt_got(self):
        """"What does your accelerometer say" on the bench puck: only the watch has one."""
        from puck_server.commands import Command, parse
        s = await self.watch()
        s.body = bodies.Body(kind="puck")
        cmd = parse("what does your accelerometer say")
        said = " ".join([line async for line in s.run_command(cmd)])
        self.assertIn("only have microphones", said)
        self.assertNotIn("shaker", said)
        s.body = bodies.Body(kind="watch")
        said = " ".join([line async for line in s.run_command(cmd)])
        self.assertIn("shaker", said)
        await s.close()

    async def test_the_puck_sends_them_to_the_watch(self):
        from puck_server.commands import Command as C
        s = await self.watch()
        s.body = bodies.Body(kind="puck")
        said = " ".join([line async for line in s.run_command(C("sensor", text="pressure"))])
        self.assertIn("on your watch", said)
        await s.close()

    async def test_the_watch_answers_for_itself(self):
        """Its own battery, volume, Wi-Fi and screen: these used to be "ask me there"."""
        from puck_server.commands import Command, parse
        power = {"battery_present": True, "level": 64, "charging": False, "usb_power": False}
        for value, expect in ((power, "Your watch is at 64 percent."),
                              ({**power, "level": 9}, "Your watch is at 9 percent. Charge it soon."),
                              ({**power, "charging": True, "usb_power": True}, "Your watch is at 64 percent, charging."),
                              ({**power, "level": 100, "usb_power": True}, "Your watch is at 100 percent, on its charger.")):
            said, _ = await self.ask(parse("how's your battery"), {"self.power.status": value})
            self.assertEqual(said, expect)
        for words, volume in (("louder", 88), ("quieter", 58), ("volume 40", 40)):
            said, calls = await self.ask(parse(words), {"self.audio.status": {"volume": 73},
                                                        "self.audio_speaker.set_volume": {"volume": volume}})
            self.assertEqual((said, calls[-1]), (f"Volume {volume} percent.",
                                                 ("self.audio_speaker.set_volume", {"volume": volume})), words)
        for value, expect in (({"network": {"connected": True, "rssi": -55}, "phone": False}, "The Wi-Fi is excellent: minus 55 dBm."),
                              ({"network": {"connected": True}, "phone": False}, "I'm on Wi-Fi, but I can't read the signal strength."),
                              ({"network": {"connected": False}, "phone": True},
                               "I'm not using Wi-Fi: I'm talking to you through your phone's connection.")):
            said, _ = await self.ask(parse("how's the wifi"), {"self.system.health": value})
            self.assertEqual(said, expect)
        said, calls = await self.ask(parse("flashlight on"), {"self.screen.flashlight": {"color": "white"}})
        self.assertEqual((said, calls), ("Flashlight on.", [("self.screen.flashlight", {"color": "white"})]))
        # Blackout mode is the watch's own too (app 1.6.10): done, and not a word about it
        for words, mode in (("blackout mode", "blackout"), ("back to normal colours", "normal")):
            s = await self.watch()
            calls = []

            async def device_tool(name, arguments, wait_s=None, _calls=calls, _mode=mode):
                _calls.append((name, arguments))
                return "ok", {"mode": _mode, "brightness": 15}
            s.device_tool = device_tool
            lines = [line async for line in s.run_command(parse(words))]
            self.assertEqual(calls, [("self.screen.mode", {"mode": mode})], words)
            self.assertTrue(lines and all(isinstance(line, session_mod.Quietly) for line in lines), f"{words}: {lines}")
            await s.close()
        said, _ = await self.ask(parse("blackout mode"), {})   # the app before 1.6.10 has no such tool
        self.assertEqual(said, "That comes with my next update.")
        said, calls = await self.ask(parse("brightness 40"), {"self.screen.brightness": {"brightness": 40, "mode": "normal"}})
        self.assertEqual(said, "My screen is at 40 percent. The rest of the watch stays as it was.")
        self.assertEqual(calls, [("self.screen.brightness", {"percent": 40})])
        said, _ = await self.ask(Command("battery"), {})   # the app before 1.5.0
        self.assertIn("next update", said)

    async def test_the_watch_as_an_instrument(self):
        from puck_server.commands import Command, parse
        for words, what in (("how fast is the shaker", "shaker"), ("How fast is the shaker going?", "shaker"),
                            ("what speed is the shaker at", "shaker"), ("what's the speed of the orbital shaker", "shaker"),
                            ("measure the shaker speed", "shaker"), ("shaker RPM", "shaker"), ("measure the shaker", "shaker"),
                            ("what RPM is the stir plate?", "stir"), ("how fast is the stirrer spinning", "stir"),
                            ("measure the stir plate", "stir"), ("what's the stir plate's speed", "stir"),
                            ("how bright is it in here", "light"), ("How much light is there?", "light"),
                            ("measure the light", "light"), ("what's the light level", "light"), ("light meter", "light"),
                            ("how much light do my plants get", "light"), ("how bright is it on this shelf", "light")):
            self.assertEqual(parse(words), Command("instrument", text=what), words)
        for words in ("how fast should the shaker be for Agro", "what speed should I set the shaker to", "how fast is the shaker supposed to go",
                      "is the shaker broken", "the shaker is at 200 rpm", "how bright is your screen", "how bright is the sun",
                      "how much light do orchids need", "turn off the light", "light the burner", "check the shaker",
                      "how fast is light", "what's the speed of light", "measure the light chain by Western"):
            got = parse(words)
            self.assertTrue(got is None or got.kind != "instrument", words)
        said, calls = await self.ask(parse("how fast is the shaker"), {"self.instrument.open": {"kind": "shaker"}})
        self.assertEqual(calls, [("self.instrument.open", {"kind": "shaker"})])
        self.assertIn("Strap me to the platform", said)
        said, _ = await self.ask(parse("how bright is it in here"), {"self.instrument.open": {"kind": "light", "lux": 8437}})
        self.assertEqual(said, "About 8,400 lux: like shade outdoors.")
        said, _ = await self.ask(parse("measure the light"), {"self.instrument.open": {"kind": "light"}})
        self.assertEqual(said, "It's on my screen.")
        said, _ = await self.ask(parse("shaker speed"), {})
        self.assertIn("next update", said)

    async def test_how_loud_it_is_in_decibels(self):
        from puck_server.commands import parse
        s = await self.watch()
        s._mic_frames[58], s._mic_frames[40] = 60, 40   # the room at -58 dBFS, speech at -40
        said = [line async for line in s.run_command(parse("how loud is it in here"))]
        self.assertEqual(said, ["Roughly 44 decibels: quiet."])
        self.assertEqual(bodies.say_room(-120), "Roughly 25 decibels: very quiet.")
        await s.close()

    async def test_people_agreeing_with_each_other_are_not_answered(self):
        """Started by a stray touch, it heard someone nearby say "Yeah, yeah." and asked out loud what was being
        agreed with."""
        s = await self.watch()
        s.conversation.messages.clear()
        for text in ("Yeah, yeah.", "Yeah.", "Mm-hmm, right.", "Okay, sure.", "No, no."):
            self.assertTrue(s._overheard(text), text)
        for text in ("Yeah, set a timer", "Right, what's the Tm?", "No, the other one", "Okay Puck"):
            self.assertFalse(s._overheard(text), text)
        s.conversation.touch()   # as an answer prepared during the pause does
        self.assertTrue(s._overheard("Yeah, yeah."))
        s.conversation.spoke_at = time.monotonic()
        self.assertFalse(s._overheard("Yeah, yeah."))   # an answer to that
        s.conversation.spoke_at -= 600
        self.assertTrue(s._overheard("Yeah, yeah."))    # ten minutes later it isn't
        s.body = bodies.Body()
        s.conversation.spoke_at = float("-inf")
        self.assertFalse(s._overheard("Yeah, yeah."))   # the puck was called by name
        await s.close()

    async def test_the_meeting(self):
        """All the way: a touch, "Yeah, yeah.", and not a word back. But an answer to Puck is one."""
        import numpy as np
        for spoke_at, answered in ((float("-inf"), False), (time.monotonic(), True)):
            ctx, ws = FakeCtx(text="Yeah, yeah."), ClosableWS()
            s = Session(ws, ctx, "02:00:00:00:00:0a")
            await s.handle_text(json.dumps(WATCH_HELLO))
            await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
            s.conversation.spoke_at = spoke_at
            s.conversation.touch()
            s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
            await asyncio.wait_for(s.task, 10)
            spoken = [m["text"] for _, kind, m in ws.sent if kind == "json" and m.get("state") == "sentence_start"]
            self.assertEqual(bool(spoken), answered, spoken)
            await s.close()

    async def test_is_anything_not_working_is_answered_on_the_watch(self):
        """With the puck put away, "ask me there" left nobody to say Puck is on its backup hearing."""
        import types
        from puck_server.commands import Command
        s = await self.watch()
        s.ctx.brain, s.ctx.voice_ready, s.ctx.voice_error = object(), True, None
        s.ctx.stt = types.SimpleNamespace(trouble=None)

        async def ask():
            return " ".join([line async for line in s.run_command(Command("health"))])
        self.assertEqual(await ask(), "My brain, my hearing and my voice are all working. "
                                      "I can't check the watch itself.")
        s.ctx.stt.trouble = "it stopped"
        self.assertIn("I'm on my backup, Parakeet", await ask())
        s.ctx.brain = None
        self.assertNotIn("all working", await ask())
        s.ctx.stt.trouble = None
        self.assertEqual(await ask(), "One thing: I couldn't check my brain on the Tiiny box.")
        await s.close()

    async def test_an_update_waiting_for_the_puck_is_not_spent_on_the_watch(self):
        ctx = FakeCtx()
        ctx.reboot_to_update = True
        s = Session(ClosableWS(), ctx, "w")
        await s.handle_text(json.dumps(WATCH_HELLO))
        self.assertTrue(ctx.reboot_to_update)
        self.assertFalse([o for _, k, o in s.ws.sent if k == "json" and o.get("type") == "system"])
        p = Session(ClosableWS(), ctx, "02:00:00:00:00:0b")
        await p.handle_text(json.dumps({"type": "hello"}))
        self.assertFalse(ctx.reboot_to_update)
        await s.close()
        await p.close()

    async def test_steps_at_the_bench_are_the_protocol_s(self):
        s = await self.watch()
        self.assertEqual(s.command_for("How many steps have I done?").kind, "body")
        s.ctx.protocols = SimpleNamespace(open=lambda device: SimpleNamespace(step=3, slug="x"))
        self.assertEqual(s.command_for("How many steps have I done?").kind, "protocol_where")
        self.assertEqual(s.command_for("How many steps have I done today?").kind, "body")
        await s.close()


if __name__ == "__main__":
    unittest.main()


class ReadingsTakenWhenAsked(unittest.TestCase):
    """The sensors the watch reads once, on request (bodies.ASKED_FOR), and the ones no app of ours may
    ever read. Measured on the real Pixel Watch 4 with `dumpsys sensorservice`, 2026-12-18."""

    def test_the_questions_route_to_a_reading(self):
        from puck_server import commands
        for text, what in (("what's the air pressure", "pressure"),
                           ("read the barometer", "pressure"),
                           ("what's the barometric pressure here", "pressure"),
                           ("what's my skin temperature", "skin_temperature"),
                           ("what's my wrist temp", "skin_temperature")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("sensor", what), text)

    def test_every_other_readable_sensor_routes_too(self):
        """Asked for on the user's word, 2026-12-18: "port out ALL the sensors available to puck"."""
        from puck_server import commands
        for text, what in (("what's my cadence", "cadence"), ("how many steps a minute", "cadence"),
                           ("what's my heading", "heading"), ("which way am I facing", "heading"),
                           ("what's the compass bearing", "heading"),
                           ("are you on my wrist", "on_wrist"), ("am I on your wrist", "on_wrist")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("sensor", what), text)

    def test_steps_today_is_still_the_step_count_not_the_cadence(self):
        from puck_server import commands
        cmd = commands.parse("how many steps today")
        self.assertEqual((cmd.kind, cmd.text), ("body", "steps"))

    def test_a_raw_sensor_says_what_it_is_for(self):
        """An accelerometer reading says nothing spoken. Puck says what it does with it instead."""
        from puck_server import commands
        for text, use in (("what does your accelerometer say", "shaker"),
                          ("read the gyroscope", "flick"),
                          ("what does the magnetometer say", "stir-plate")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual(cmd.kind, "raw_sensor", text)
                self.assertIn(use, cmd.text)

    def test_but_a_question_about_what_a_sensor_is_stays_a_question(self):
        """"What does an accelerometer measure" is about the world, not about Puck's own."""
        from puck_server import commands
        for text in ("what does an accelerometer measure", "how does a gyroscope work",
                     "what is a magnetometer for"):
            with self.subTest(text):
                self.assertNotEqual(getattr(commands.parse(text), "kind", None), "raw_sensor", text)

    def test_how_the_new_readings_are_spoken(self):
        self.assertIn("north", bodies.say_heading(5))
        self.assertIn("east", bodies.say_heading(93))
        self.assertIn("roughly", bodies.say_heading(93), "a wrist compass next to a bench is not a survey")
        self.assertIn("not walking", bodies.say_cadence(0))
        self.assertIn("104 steps a minute", bodies.say_cadence(104))
        self.assertIn("on your wrist", bodies.say_on_wrist(1.0))
        self.assertIn("off your wrist", bodies.say_on_wrist(0.0))

    def test_a_heading_outside_the_compass_is_refused(self):
        self.assertEqual(bodies.clean_readings({"heading_deg": 400.0}), {})
        self.assertEqual(bodies.clean_readings({"cadence_spm": -5}), {})
        self.assertEqual(bodies.clean_readings({"heading_deg": 93.4, "cadence_spm": 104}),
                         {"heading_deg": 93.4, "cadence_spm": 104.0})

    def test_the_sensor_tables_cannot_drift_apart(self):
        """Five tables have to agree about every asked-for reading, and a missing entry in any of them
        is a KeyError in the middle of an answer rather than a wrong word."""
        for what in bodies.ASKED_FOR:
            with self.subTest(what):
                self.assertIn(what, bodies.SENSORS)
                self.assertIn(what, bodies.READING_OF)
                self.assertIn(what, bodies.SAY_READING)
                self.assertIn(what, bodies.SENSOR_NAMES)
        for what in bodies.SAY_READING:
            self.assertIn(what, bodies.READING_OF, what)

    def test_every_asked_for_reading_survives_the_round_trip(self):
        """A real value for each, through the range check and into words."""
        for what, value in (("pressure", 1013.4), ("light", 420.0), ("skin_temperature", 33.2),
                            ("on_wrist", True), ("cadence", 104.0), ("heading", 93.4)):
            with self.subTest(what):
                metric = bodies.READING_OF[what]
                kept = bodies.clean_readings({metric: value})
                self.assertIn(metric, kept, f"{what}: a real reading was refused")
                self.assertTrue(bodies.SAY_READING[what](kept[metric]).strip())

    def test_a_lab_question_about_pressure_is_not_the_barometer(self):
        """The barometer knows nothing about an autoclave or a gas regulator."""
        from puck_server import commands
        for text in ("what is the pressure in the autoclave", "what pressure should the gas regulator be",
                     "how much pressure for the French press"):
            with self.subTest(text):
                self.assertNotEqual(getattr(commands.parse(text), "kind", None), "sensor", text)

    def test_light_stays_with_the_instrument_that_already_works(self):
        """"How bright is it" opened the light gauge and spoke the reading long before this existed. A
        second way to the same answer is how two of them drift apart."""
        from puck_server import commands
        for text in ("how bright is it", "what's the light level here"):
            with self.subTest(text):
                self.assertEqual(getattr(commands.parse(text), "kind", None), "instrument")

    def test_what_can_never_be_read_is_said_plainly(self):
        from puck_server import commands
        for text, what in (("what's my blood oxygen", "blood oxygen"), ("check my spo2", "blood oxygen"),
                           ("what's my oxygen saturation", "blood oxygen"),
                           ("can you read my ecg", "an ECG"),
                           ("measure my skin conductance", "skin conductance")):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("cant_read", what), text)
        self.assertIn("only Google's own apps", bodies.NOT_GRANTABLE)

    def test_but_a_question_about_the_world_is_not_a_request_to_measure(self):
        """"What does blood oxygen measure" contains "measure" and is not asking Puck for a reading."""
        from puck_server import commands
        for text in ("what does blood oxygen measure", "why does spo2 drop at altitude",
                     "what is the oxygen level in the incubator", "how much oxygen do my cells need"):
            with self.subTest(text):
                self.assertNotEqual(getattr(commands.parse(text), "kind", None), "cant_read", text)

    def test_a_reading_out_of_range_is_not_a_reading(self):
        """It arrives over the network: a sensor that answered nonsense is not spoken."""
        self.assertEqual(bodies.clean_readings({"pressure_hpa": 1013.4, "skin_temp_c": 33.2,
                                                "light_lux": 420}),
                         {"pressure_hpa": 1013.4, "skin_temp_c": 33.2, "light_lux": 420.0})
        self.assertEqual(bodies.clean_readings({"pressure_hpa": 5, "skin_temp_c": 900, "light_lux": -2}), {})

    def test_how_each_is_spoken(self):
        self.assertIn("1013 hectopascals", bodies.say_pressure(1013.4))
        self.assertIn("29.93 inches of mercury", bodies.say_pressure(1013.4))
        said = bodies.say_skin_temp(33.2)
        self.assertIn("33.2 degrees", said)
        self.assertIn("not your core", said, "skin temperature must not read as a fever")

    def test_only_what_the_watch_says_it_has_is_offered(self):
        """A watch that never reported a barometer is not offered one."""
        bare = bodies.Body(kind="watch", sensors=("heart_rate", "steps"))
        self.assertNotIn("air pressure", bodies.say_sensors(bare))
        full = bodies.Body(kind="watch", sensors=("heart_rate", "pressure", "skin_temperature"))
        self.assertIn("air pressure", bodies.say_sensors(full))
        self.assertIn("skin temperature", bodies.say_sensors(full))


class WatchingTheWrist(unittest.TestCase):
    """Movements kept so the flick detector's nine hand-set limits can be judged against real ones
    (gestures.py, 2026-12-18). What matters is not a missed flick -- that costs a repeat -- but
    something else taken for one, because a false flick steps a protocol or silences a ringing timer."""

    def setUp(self):
        from puck_server import gestures
        self.gestures = gestures
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.samples = [(i * 20_000_000, 7.2 if i < 10 else -5.1, 0.3, 0.2) for i in range(30)]

    def test_both_verdicts_are_kept(self):
        """The ones it called a flick and the ones it didn't: a file with only the yeses tells you
        nothing about the noes."""
        self.gestures.save(self.samples, "a flick", "+7.2/41 -5.1/38", True, root=self.root)
        self.gestures.save(self.samples, "raising to look", "+7.2/41", True, root=self.root)
        self.gestures.save(self.samples, "a flick", "+2.0/8", False, root=self.root)
        rows = (self.root / "flick" / "manifest.tsv").read_text().splitlines()
        self.assertEqual(len(rows), 4, "a header and three movements")
        self.assertEqual([r.split("\t")[4] for r in rows[1:]], ["flick", "flick", "not a flick"])

    def test_the_disagreement_is_what_the_file_is_for(self):
        """Labelled "raising to look" and called a flick: that row is a false accept, and it is the
        number that matters."""
        self.gestures.save(self.samples, "raising to look", "+7.2/41", True, root=self.root)
        row = (self.root / "flick" / "manifest.tsv").read_text().splitlines()[1].split("\t")
        self.assertEqual((row[2], row[4]), ("raising to look", "flick"))

    def test_the_rate_it_really_came_in_at_is_kept(self):
        """Android gives what it gives, not what was asked for."""
        import json
        path = self.gestures.save(self.samples, "a flick", "", True, root=self.root)
        self.assertEqual(json.loads(path.read_text())["hz"], 50.0)

    def test_the_raw_samples_are_kept_not_just_the_summary(self):
        """The summary is produced *by* the constants being judged, so with it alone how fast counts as
        moving and how still is still enough could never be changed."""
        import json
        path = self.gestures.save(self.samples, "a flick", "+7.2/41", True, root=self.root)
        kept = json.loads(path.read_text())
        self.assertEqual(len(kept["samples"]), len(self.samples))
        self.assertEqual(kept["samples"][0][1], 7.2)

    def test_what_arrives_over_the_network_is_not_trusted(self):
        self.assertEqual(self.gestures.clean("not a list"), [])
        self.assertEqual(self.gestures.clean([[1, 2, 3]]), [], "four numbers or nothing")
        self.assertEqual(self.gestures.clean([[-1, 0.0, 0.0, 0.0]]), [], "no clock runs backwards")
        self.assertEqual(self.gestures.clean([[0, 500.0, 0.0, 0.0]]), [],
                         "a gyroscope does not turn at 500 radians a second")
        self.assertEqual(self.gestures.clean([[0, True, 0.0, 0.0]]), [], "a bool is not a rate")
        self.assertEqual(self.gestures.clean([[0, 1.0, 2.0, 3.0]]), [(0, 1.0, 2.0, 3.0)])
        self.assertLessEqual(len(self.gestures.clean([[i, 1.0, 1.0, 1.0] for i in range(9999)])),
                             self.gestures.MOST_SAMPLES)

    def test_a_movement_with_nothing_in_it_is_refused(self):
        with self.assertRaises(ValueError):
            self.gestures.save([], "a flick", "", True, root=self.root)
        with self.assertRaises(ValueError):
            self.gestures.save([(i, 1.0, 1.0, 1.0) for i in range(self.gestures.MOST_SAMPLES + 1)],
                               "a flick", "", True, root=self.root)

    def test_counting_what_there_is(self):
        for label in ("a flick", "a flick", "pipetting"):
            self.gestures.save(self.samples, label, "", label == "a flick", root=self.root)
        self.assertEqual(self.gestures.counted(self.root), {"a flick": 2, "pipetting": 1})
        self.assertEqual(self.gestures.counted(Path(self.tmp.name) / "nowhere"), {})

    def test_most_of_what_is_asked_for_must_not_count(self):
        """A false flick is the failure that matters, so the session asks mostly for things that are
        not flicks, at the bench, where they really happen."""
        from puck_server import session as sess
        labels = [label for label, _ in sess.FLICK_THINGS]
        self.assertEqual(labels[0], "a flick")
        self.assertEqual(labels[-1], "a flick", "and flicks again, once it has seen the rest")
        self.assertGreater(len([x for x in labels if x != "a flick"]), 3)
        for label, prompt in sess.FLICK_THINGS:
            self.assertIn(label, self.gestures.LABELS, label)
            self.assertTrue(prompt.strip().endswith((".", "!")), prompt)


class StartingTheWristSession(unittest.TestCase):
    """"Wrist flick" said cold has to start one. It only ever switched a session that was already open,
    so said on its own it went to the model and got chat back -- which is exactly what happened when
    a user asked for it (2026-12-19: "Wrist flick." -> "Yeah, the Pixel Watch 4 handles it well.").
    What you want to do is a thing you can say."""

    def test_the_phrase_that_failed(self):
        from puck_server import commands
        for text in ("Wrist flick.", "wrist flick", "Wrist flicks", "wrist snap", "wrist-flick"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("training_start", "flick"), text)

    def test_and_the_ways_a_person_might_ask_for_it(self):
        from puck_server import commands
        for text in ("train my wrist flick", "learn my wrist flick", "wrist flick training",
                     "flick training", "let's do wrist flicks", "record my wrist", "watch my wrist",
                     "train my flick", "start wrist flick", "wrist snap training"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertEqual((cmd.kind, cmd.text), ("training_start", "flick"), text)

    def test_but_not_a_bare_wrist_or_flick(self):
        """One is a part of the body and the other turns the torch on."""
        from puck_server import commands
        for text in ("wrist", "flick", "my wrist hurts", "flick the torch on",
                     "what is a wrist flick", "how does the wrist flick work",
                     "is the wrist flick working", "I have a training session at 3"):
            with self.subTest(text):
                cmd = commands.parse(text)
                self.assertNotEqual((getattr(cmd, "kind", None), getattr(cmd, "text", "")),
                                    ("training_start", "flick"), text)

    def test_the_other_sessions_still_start_their_own_way(self):
        from puck_server import commands
        self.assertEqual(commands.parse("learn my wake word").text, "wake_word")
        self.assertEqual(getattr(commands.parse("training mode"), "kind", None), "training_start")
        self.assertEqual(getattr(commands.parse("record background noise"), "kind", None), "record_noise")
