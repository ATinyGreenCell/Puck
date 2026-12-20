"""Findings of the 2026-12-14 battery audit, pinned."""
import time
import unittest

from puck_server import power
from test_realtime import setUpModule, tearDownModule  # noqa: F401  (the voice detector stub)
from puck_server.app import Context, _battery_holds_update

LINE = ("I (962143) PuckBoard: Battery: 32%, discharging, USB power no, 3741 mV; screen off; "
        "wake word gated, recognizer ran 12% (1 openings, room -63 dBFS)")


def bare_context(devices):
    ctx = object.__new__(Context)
    ctx.devices = devices
    ctx.battery = power.BatteryHistory()
    ctx.wake_check = None
    ctx.wake_threshold_pct = 15
    return ctx


class LogLinesFromStrangers(unittest.TestCase):
    """The hearing check's sender filter read "address", which nothing stored: it never filtered.
    Battery lines now decide whether an update waits, so they mustn't come from just anyone."""

    def test_a_stranger_cannot_write_the_battery(self):
        ctx = bare_context({"aa:bb": {"ip": "192.168.1.20"}})
        ctx.device_log_line("192.168.1.30", LINE)
        self.assertIsNone(ctx.battery.latest())
        ctx.device_log_line("192.168.1.20", LINE)
        self.assertEqual(ctx.battery.latest().level, 32)

    def test_nothing_known_yet_takes_everything(self):
        ctx = bare_context({})
        ctx.device_log_line("192.168.1.30", LINE)
        self.assertEqual(ctx.battery.latest().level, 32)

    def test_a_stranger_cannot_set_the_threshold(self):
        ctx = bare_context({"aa:bb": {"ip": "192.168.1.20"}})
        ctx.device_log_line("192.168.1.30", "I (6113) CustomWakeWord: Wake word threshold 0.05, window 3000 ms")
        self.assertEqual(ctx.wake_threshold_pct, 15)


class UpdatesWaitForTheCharger(unittest.TestCase):
    def test_low_on_battery_waits(self):
        self.assertTrue(power.update_waits_for_power(32, True))
        self.assertFalse(power.update_waits_for_power(32, False))
        self.assertFalse(power.update_waits_for_power(80, True))
        self.assertFalse(power.update_waits_for_power(None, True))

    def test_the_offer_follows_the_last_fresh_battery_line(self):
        ctx = bare_context({})
        self.assertFalse(_battery_holds_update(ctx), "no reading: offered as before")
        ctx.device_log_line("192.168.1.20", LINE)
        self.assertTrue(_battery_holds_update(ctx))
        real = time.monotonic
        try:   # an hour later, that reading proves nothing about now
            time.monotonic = lambda: real() + 3600
            self.assertFalse(_battery_holds_update(ctx))
        finally:
            time.monotonic = real


if __name__ == "__main__":
    unittest.main()


class TheWatchdog(unittest.IsolatedAsyncioTestCase):
    """The only thing that ends a session the puck didn't end: it must never just stop."""

    async def test_a_failing_pass_ends_the_session(self):
        import asyncio
        from test_realtime import ClosableWS
        from test_session import FakeCtx
        from puck_server.session import Session
        ws = ClosableWS()
        s = Session(ws, FakeCtx(), "test")

        async def broken():
            raise OSError("disk full")

        s._watch_once = broken
        await asyncio.wait_for(s._idle_watchdog(), 5)
        self.assertTrue(ws.closed)

    async def test_chatter_cannot_hold_an_alarm_session_open(self):
        import asyncio
        from test_realtime import ClosableWS
        from test_session import FakeCtx
        from puck_server import session as session_mod
        from puck_server.session import Session
        ws = ClosableWS()
        s = Session(ws, FakeCtx(), "test")
        s._alarm_session = True
        saved = session_mod.ALARM_SESSION_S
        session_mod.ALARM_SESSION_S = 0.3
        try:
            for _ in range(20):
                s._last_activity = time.monotonic()   # someone keeps talking next to it
                if await s._watch_once():
                    break
                await asyncio.sleep(0.05)
        finally:
            session_mod.ALARM_SESSION_S = saved
        self.assertTrue(ws.closed)


class QuickFollowUp(unittest.IsolatedAsyncioTestCase):
    """After a finished one-shot command the session waits 6 s, not 20: the mic, the radio at full
    power and the screen cost the puck the whole time it is open."""

    def session(self):
        from test_realtime import ClosableWS, Recorder
        from puck_server.session import Session
        ws = ClosableWS()
        return ws, Session(ws, Recorder(text="What time is it?"), "test")

    async def test_window_length_follows_the_flag(self):
        ws, s = self.session()
        s._last_activity = s._last_words = time.monotonic() - 7
        self.assertFalse(await s._watch_once(), "an ordinary turn waits 20 s")
        s._quick_follow_up = True
        self.assertTrue(await s._watch_once())
        self.assertTrue(ws.closed)

    async def test_set_after_telling_the_time_and_not_after_a_question(self):
        import asyncio
        from test_realtime import Mic
        ws, s = self.session()
        s.listening = True
        mic = Mic()
        for _ in range(10):
            await s.handle_audio(mic.frame(True))
        for _ in range(12):
            await s.handle_audio(mic.frame(False))
        for _ in range(200):
            if s.task is not None and s.task.done():
                break
            await asyncio.sleep(0.02)
        self.assertTrue(s._quick_follow_up, "the time was told: nothing more is expected")
        s.ctx.text = "How do I store competent cells?"
        s.ctx.stt.transcribe = lambda audio: "How do I store competent cells?"
        for _ in range(10):
            await s.handle_audio(mic.frame(True))
        for _ in range(12):
            await s.handle_audio(mic.frame(False))
        await asyncio.sleep(0.05)
        for _ in range(200):
            if s.task is not None and s.task.done():
                break
            await asyncio.sleep(0.02)
        self.assertFalse(s._quick_follow_up, "a model answer keeps the long window")


class ScreenStyle(unittest.TestCase):
    """Face, wave or swarm: what the screen shows. It had no tests at all before the swarm."""

    def style(self, said):
        from puck_server.commands import parse
        cmd = parse(said)
        return cmd.text if cmd is not None and cmd.kind == "screen_style" else None

    def test_each_style(self):
        self.assertEqual(self.style("Show the wave."), "wave")
        self.assertEqual(self.style("quiet screen please"), "wave")
        self.assertEqual(self.style("Use the swarm."), "swarm")
        self.assertEqual(self.style("switch to point cloud"), "orb")
        self.assertEqual(self.style("Use the orb."), "orb")
        self.assertEqual(self.style("show me the sphere"), "orb")
        self.assertEqual(self.style("show me the particles"), "swarm")
        self.assertEqual(self.style("Bring your face back."), "face")
        # what was actually said to the puck, 2026-12-14: only the last one switched
        self.assertEqual(self.style("Please try swarm mode."), "swarm")
        self.assertEqual(self.style("Let's see the swarm."), "swarm")
        self.assertEqual(self.style("Use swarm."), "swarm")

    def test_bench_talk_is_not_a_style(self):
        for said in ("The bacteria swarm on the plate.", "I can see dots on the gel.",
                     "Look at the particles in the tube.", "wash your face",
                     "The cells form a sphere.", "Put the ball in the bin.",
                     # an answer, or a thing to see: these turned Puck into an orb
                     "Planet.", "A cloud.", "Dots.", "Show me a ball.", "Give me a planet."):
            self.assertIsNone(self.style(said), said)
