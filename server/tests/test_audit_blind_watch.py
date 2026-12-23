"""The watch app's side of the audit of 2026-12-22 (done without a look at any audit before it): what the server does for
it. Each fault's test failed on the code of that morning; the ones named "but..." hold the fixes back, and passed then too.
The app's own tests are in watch/app/src/test."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import roomnoise, session as session_mod, training

import test_realtime
from test_realtime import ClosableWS, Mic, Recorder

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule

HELLO = {"type": "hello", "version": 1, "transport": "websocket", "body": {"kind": "watch", "model": "Pixel Watch 4"}}


class WatchWS(ClosableWS):
    """The watch app's timers, as Timers.kt keeps them: "set" answers with the timer's id ([ids]; an older app doesn't),
    "cancel" takes that one; without an id, of two with one name the one that ends first."""

    def __init__(self, ids=True):
        super().__init__()
        self.ids, self.timers, self.calls, self.made, self.session = ids, [], [], 0, None

    def set(self, args):
        self.made += 1
        self.timers.append({"id": self.made, "label": args["label"], "remaining": args["seconds"], "duration": args["seconds"]})
        return {"timers": len(self.timers), **({"id": self.made} if self.ids else {})}

    def cancel(self, args):
        fits = [t for t in self.timers if t["label"].lower() == args["label"].lower()]
        chosen = self.timers if args["all"] else [t for t in self.timers if t["id"] == args["id"]] \
            if self.ids and args.get("id") else fits[:1]
        self.timers = [t for t in self.timers if t not in chosen]
        return {"cancelled": chosen, "timers": self.timers, "ambiguous": False}

    def list(self, args):
        return {"timers": self.timers}

    async def send_str(self, s):
        await super().send_str(s)
        msg = json.loads(s)
        if msg.get("type") != "mcp" or msg["payload"].get("method") != "tools/call":
            return
        name, args = msg["payload"]["params"]["name"], msg["payload"]["params"]["arguments"]
        self.calls.append((name, args))
        value = getattr(self, name.rsplit(".", 1)[1])(args)
        reply = {"jsonrpc": "2.0", "id": msg["payload"]["id"],
                 "result": {"content": [{"type": "text", "text": json.dumps(value)}], "isError": False}}
        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(
            self.session.handle_text(json.dumps({"type": "mcp", "payload": reply}))))


class OnTheWatch(unittest.IsolatedAsyncioTestCase):
    """Scripted sound through the real Session, from a watch."""
    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle

    async def asyncSetUp(self):
        self.mic = Mic()

    async def start(self, ws=None):
        self.ws, self.ctx = ws or WatchWS(), Recorder(text="")
        s = self.ws.session = self.session(self.ctx)
        await s.handle_text(json.dumps(HELLO))
        return s

    async def say(self, s, words):
        self.ctx.stt.transcribe = lambda audio, **kw: words
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)

    def said(self):
        return [o["text"] for _, k, o in self.ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]


class TheTimerJustSet(OnTheWatch):
    """Two timers of one length have one name ("5 minute"). "Cancel that", right after the second was set, went to the watch
    with the name alone, and the first was cancelled: minutes along, while the one just set ran on."""

    async def two(self, ws=None):
        s = await self.start(ws)
        await self.say(s, "Set a timer for five minutes.")
        self.ws.timers[0]["remaining"] = 60   # (four minutes later)
        await self.say(s, "Set a timer for five minutes.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [60, 300])
        return s

    async def test_cancel_that_cancels_the_one_just_set(self):
        s = await self.two()
        await self.say(s, "Cancel that.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [60], "the one with a minute to go is gone")
        self.assertEqual(self.said()[-1], "Cancelled the 5 minute timer.")

    async def test_no_make_it_ten_changes_the_one_just_set(self):
        s = await self.two()
        await self.say(s, "No, make it ten.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [60, 600])
        self.assertEqual(self.said()[-1], "Timer set for 10 minutes.")

    async def test_the_one_just_set_is_gone_already(self):
        s = await self.two()
        self.ws.timers.pop()   # (stopped on the watch)
        await self.say(s, "Cancel that.")
        self.assertEqual([t["remaining"] for t in self.ws.timers], [60], "another was cancelled in its place")
        self.assertEqual(self.said()[-1], "That timer isn't running any more.", "there is a 5 minute timer running")

    async def test_but_a_timer_named_outright_goes_by_its_name(self):
        s = await self.two()
        await self.say(s, "Cancel the five minute timer.")
        self.assertEqual(self.ws.calls[-1], ("self.timer.cancel", {"label": "5 minute", "all": False}))

    async def test_but_an_older_app_is_asked_as_it_always_was(self):
        s = await self.two(WatchWS(ids=False))
        await self.say(s, "Cancel that.")
        self.assertEqual(self.ws.calls[-1], ("self.timer.cancel", {"label": "5 minute", "all": False}))
        self.assertEqual(len(self.ws.timers), 1)
        self.assertEqual(self.said()[-1], "Cancelled the 5 minute timer.")


class AMinuteOfNothing(OnTheWatch):
    """Android hands an app that may not have the microphone pure silence. A minute of it was "The room is at minus 120 dBFS:
    very quiet and steady", kept as the measure for the next one, and as training data."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(session_mod, "NOISE_CAPTURE_S", 1.8), mock.patch.object(session_mod, "DATA_DIR", Path(self.tmp.name)),
                  mock.patch.object(training, "TRAINING_DIR", Path(self.tmp.name) / "training"),
                  mock.patch.object(roomnoise, "REPORTS_DIR", Path(self.tmp.name) / "reports")):
            p.start()
            self.addCleanup(p.stop)

    def room(self, level_db):
        """A 60 ms packet of a room this loud (as the watch would send it)."""
        pcm = np.random.default_rng(self.mic.n).normal(0, 10 ** (level_db / 20), 960) if level_db is not None else np.zeros(960)
        self.mic.n += 960
        return self.mic.enc.encode((pcm * 32767).astype(np.int16).tobytes(), 960)

    async def minute(self, words, levels):
        s = await self.start()
        await self.say(s, words)
        for level_db in levels:
            await s.handle_audio(self.room(level_db))
        await self.settle(s)
        return s

    def kept(self):
        return sorted(p.name for p in Path(self.tmp.name).rglob("*") if p.is_file())

    async def test_measure_the_room_with_the_microphone_off(self):
        await self.minute("Measure the room.", [None] * 40)
        self.assertTrue(" ".join(self.said()).endswith("I can't measure the room by that: my microphone wasn't on for all of "
                                                       "it. Keep me on the screen, and ask again."), self.said())
        self.assertEqual(self.kept(), [], "silence kept as a room")

    async def test_measure_the_room_with_the_microphone_off_part_of_the_way(self):
        await self.minute("Measure the room.", [-55] * 15 + [None] * 25)
        self.assertIn("wasn't on for all of it", self.said()[-2])
        self.assertEqual(self.kept(), [])

    async def test_record_background_noise_with_the_microphone_off(self):
        s = await self.minute("Record background noise.", [None] * 40)
        self.assertTrue(" ".join(self.said()).endswith("I haven't kept that: my microphone wasn't on for all of it. Keep me "
                                                       "on the screen, and ask again."), self.said())
        self.assertEqual(self.kept(), [])
        self.assertIsNone(s._noise, "still recording")
        self.assertFalse(s._their_turn_next(), "the watch's microphone is asked for again")

    async def test_a_minute_cut_short_with_the_microphone_off(self):
        for level_db, kept in ((None, 0), (-78, 1)):   # (and a quiet room cut short is kept, as before)
            with mock.patch.object(session_mod, "NOISE_CAPTURE_S", 60), mock.patch.object(session_mod, "NOISE_KEEP_MIN_S", 1.0):
                s = await self.minute("Record background noise.", [level_db] * 40)
                await s.handle_text(json.dumps({"type": "abort", "reason": "left"}))
            self.assertEqual(len([n for n in self.kept() if n.endswith(".wav")]), kept, f"{level_db} dBFS")

    async def test_but_a_very_quiet_room_is_measured_and_kept(self):
        await self.minute("Measure the room.", [-78] * 40)
        said = " ".join(self.said())
        self.assertIn("very quiet and steady", said)
        self.assertNotIn("microphone", said)
        self.assertIn("room-noise.json", self.kept())
        self.assertEqual(len([n for n in self.kept() if n.endswith(".wav")]), 1)


if __name__ == "__main__":
    unittest.main()
