"""Protocol tests for Session against a fake puck connection and fake speech/brain components."""

import asyncio
import json
import os
import tempfile
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import session as session_mod
from puck_server import audio_archive, dictation, gestures, notebook, training

audio_archive.ENABLED = False  # tests must not fill the real archive
_tmp = tempfile.TemporaryDirectory(prefix="puck-test-")   # (nor one leave a cut-off lab entry for the next)
dictation.STATE_FILE, dictation.DRAFT_FILE = Path(_tmp.name) / "entry.json", Path(_tmp.name) / "draft.json"
# Nor write a lab entry into the real notebook, or a wrist-flick sample into the real training data: two tests did,
# on every run, from 2026-12-18 and 12-19 (found 2026-12-20). test_zz_wrote_nothing_real keeps it so.
notebook.NOTEBOOK_DIR = Path(_tmp.name) / "notebook"
os.environ["PUCK_MACHINES"] = str(Path(_tmp.name) / "machines.json")   # (nor read the real machines, or stand-down)
gestures.TRAINING_DIR = training.TRAINING_DIR = Path(_tmp.name) / "training"
from puck_server.brain import Conversation
from puck_server.session import MIN_START_GAP, Session


async def no_timers(self):
    return False


class FakeWS:
    def __init__(self):
        self.sent: list[tuple[float, str, object]] = []
        self.closed = False

    async def send_str(self, s):
        if self.closed:
            raise ConnectionResetError
        self.sent.append((time.monotonic(), "json", json.loads(s)))

    async def send_bytes(self, b):
        if self.closed:
            raise ConnectionResetError
        self.sent.append((time.monotonic(), "audio", len(b)))

    def kinds(self):
        out = []
        for _, kind, obj in self.sent:
            if kind == "audio":
                if not out or out[-1] != "audio":
                    out.append("audio")
            elif obj.get("type") == "tts":
                out.append(f"tts:{obj['state']}")
            elif obj.get("type") == "llm":
                out.append(f"emotion:{obj['emotion']}")
            else:
                out.append(obj.get("type"))
        return out


class FakeBrain:
    def __init__(self, replies, error=None, delay=0.0):
        self.replies, self.error, self.delay = replies, error, delay

    async def reply(self, convo, text):
        convo.messages.append({"role": "user", "content": text})
        for r in self.replies:
            await asyncio.sleep(self.delay)
            yield r
        if self.error:
            raise self.error
        convo.messages.append({"role": "assistant", "content": " ".join(self.replies)})


class FakeCtx:
    def __init__(self, text="How do I store competent cells?", replies=("Keep them frozen.", "Thaw on ice."),
                 error=None, delay=0.0):
        self.stt_pool = ThreadPoolExecutor(1)
        self.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        self.settings = types.SimpleNamespace(public_host="127.0.0.1", port=8000)
        self.snapshots_wanted = 0
        self.reboot_to_update = False
        self.brain = FakeBrain(replies, error, delay)
        self.convo = Conversation()
        self.pending = {"app": False, "assets": None}

    def new_snapshot_key(self):
        return "k"

    def note_assets_push(self, device_id):
        self.assets_pushes = getattr(self, "assets_pushes", 0) + 1

    def pending_update(self, device_id, host=None):
        return self.pending

    async def run_blocking(self, fn, *args):
        return fn(*args)

    async def synthesize(self, text):
        return np.zeros(int(24000 * 0.12), np.int16)  # two 60 ms frames

    def conversation_for(self, device_id):
        return self.convo

    def warm_brain(self, convo=None):
        self.read_ahead = getattr(self, "read_ahead", 0) + 1


class SessionProtocol(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Keep tests fast: no tail wait for the puck's buffer.
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0

    def tearDown(self):
        session_mod.TAIL_MARGIN_S = self._tail

    async def run_turn(self, ctx):
        ws = FakeWS()
        s = Session(ws, ctx, "test")
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 10)
        return ws, s

    async def test_turn_order(self):
        ws, _ = await self.run_turn(FakeCtx())
        self.assertEqual(ws.kinds(), ["tts:start", "stt", "emotion:thinking", "emotion:talking",
                                      "tts:sentence_start", "audio", "tts:sentence_start", "audio",
                                      "tts:stop", "emotion:listening"])

    async def test_first_audio_waits_after_tts_start(self):
        ws, _ = await self.run_turn(FakeCtx())
        start = next(t for t, k, o in ws.sent if k == "json" and o.get("type") == "tts" and o["state"] == "start")
        first_audio = next(t for t, k, _ in ws.sent if k == "audio")
        self.assertGreaterEqual(first_audio - start, MIN_START_GAP - 0.01)

    async def test_empty_transcript_sends_nothing(self):
        ws, _ = await self.run_turn(FakeCtx(text=""))
        self.assertEqual(ws.kinds(), [])

    async def test_brain_failure_is_spoken_not_silent(self):
        ws, s = await self.run_turn(FakeCtx(replies=(), error=RuntimeError("box unplugged")))
        kinds = ws.kinds()
        self.assertIn("audio", kinds)
        self.assertEqual(kinds[-2:], ["tts:stop", "emotion:listening"])
        self.assertFalse(s.busy)

    async def test_disconnect_mid_reply_is_quiet(self):
        ctx = FakeCtx(delay=0.2)
        ws = FakeWS()
        s = Session(ws, ctx, "test")
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.sleep(0.05)
        ws.closed = True
        await asyncio.wait_for(s.task, 10)  # must finish without raising
        self.assertFalse(s.busy)

    async def test_abort_stops_once(self):
        ctx = FakeCtx(delay=0.3)
        ws = FakeWS()
        s = Session(ws, ctx, "test")
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.sleep(0.1)
        await s.handle_text(json.dumps({"type": "abort"}))
        stops = [k for k in ws.kinds() if k == "tts:stop"]
        self.assertEqual(len(stops), 1)
        self.assertFalse(s.busy)

    async def test_update_after_answer(self):
        ctx = FakeCtx()
        ctx.pending = {"app": True, "assets": "http://x/puck/assets.bin"}
        with mock.patch.object(Session, "timers_running", no_timers):
            ws, _ = await self.run_turn(ctx)
        sent = [o for _, k, o in ws.sent if k == "json"]
        mcp = [o["payload"]["params"]["name"] for o in sent if o.get("type") == "mcp"]
        # The battery first (an update waits for the charger when low), then the assets' URL.
        self.assertEqual(mcp[:2], ["self.power.status", "self.assets.set_download_url"])
        self.assertEqual(sent[-1], {"type": "system", "command": "reboot", "session_id": sent[-1]["session_id"]})
        spoken = [o["text"] for o in sent if o.get("type") == "tts" and o.get("state") == "sentence_start"]
        self.assertIn("installing an update", " ".join(spoken))

    async def test_snapshot_is_taken_before_the_update_reboot(self):
        ctx = FakeCtx()
        ctx.snapshots_wanted = 1
        ctx.pending = {"app": True, "assets": None}
        ws = FakeWS()
        s = Session(ws, ctx, "test")
        replied_at = []

        async def puck_answers(obj):  # the puck replies to its tool call a moment later
            if obj.get("type") == "mcp" and obj["payload"]["params"]["name"] == "self.screen.snapshot":
                await asyncio.sleep(0.2)
                replied_at.append(time.monotonic())
                await s.handle_text(json.dumps({"type": "mcp", "payload": {
                    "jsonrpc": "2.0", "id": obj["payload"]["id"], "result": {"content": []}}}))

        send = ws.send_str

        async def send_and_answer(text):
            await send(text)
            asyncio.get_running_loop().create_task(puck_answers(json.loads(text)))

        ws.send_str = send_and_answer
        s.timers_running = lambda: no_timers(s)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 10)
        sent = [(t, o) for t, k, o in ws.sent if k == "json"]
        names = [o.get("payload", {}).get("params", {}).get("name") for _, o in sent if o.get("type") == "mcp"]
        # status: debug aid; power: an update waits for the charger when the battery is low
        self.assertEqual(names, ["self.screen.snapshot", "self.get_device_status", "self.power.status"])
        reboot_at = [t for t, o in sent if o.get("type") == "system"]
        self.assertEqual(len(reboot_at), 1)
        self.assertTrue(replied_at and reboot_at[0] >= replied_at[0], "rebooted before the upload finished")
        self.assertEqual(ctx.snapshots_wanted, 0)

    async def test_no_update_on_a_low_battery(self):
        ctx = FakeCtx()
        ctx.pending = {"app": True, "assets": None}

        async def low(self, name, arguments, wait_s=None):
            if name == "self.power.status":
                return "ok", {"battery_present": True, "usb_power": False, "level": 30}
            return "none", None

        with mock.patch.object(Session, "timers_running", no_timers), \
                mock.patch.object(Session, "device_tool", low):
            ws, _ = await self.run_turn(ctx)
        self.assertEqual([o for _, k, o in ws.sent if k == "json" and o.get("type") == "system"], [])

    async def test_no_update_when_the_puck_does_not_say_whether_a_timer_runs(self):
        ctx = FakeCtx()
        ctx.pending = {"app": True, "assets": None}
        with mock.patch.object(session_mod, "TOOL_WAIT_S", 0.2):
            ws, _ = await self.run_turn(ctx)  # FakeWS never answers tool calls
        self.assertEqual([o for _, k, o in ws.sent if k == "json" and o.get("type") == "system"], [])

    async def test_snapshot_without_answer_does_not_hang(self):
        ctx = FakeCtx()
        ctx.snapshots_wanted = 1
        saved = session_mod.SNAPSHOT_WAIT_S
        session_mod.SNAPSHOT_WAIT_S = 0.1
        try:
            ws, s = await self.run_turn(ctx)
        finally:
            session_mod.SNAPSHOT_WAIT_S = saved
        self.assertEqual(s._mcp_waiters, {})
        self.assertIn("tts:stop", ws.kinds())

    async def test_bad_input_is_ignored(self):
        ws = FakeWS()
        s = Session(ws, FakeCtx(), "test")
        await s.handle_text("not json")
        await s.handle_text("[1, 2, 3]")
        await s.handle_text(json.dumps({"type": "mystery"}))
        s.listening = True
        await s.handle_audio(b"\x00\x01garbage")  # corrupt Opus
        self.assertEqual(ws.kinds(), [])


if __name__ == "__main__":
    unittest.main()


class GreetingEchoInFront(unittest.TestCase):
    """The greeting leaked into the mic and was glued in front of a command (2026-12-13): the command
    must still be heard, and nothing else is cut."""

    def test_a_leaked_greeting_is_dropped_from_the_front(self):
        from puck_server.session import _strip_greeting_echo as strip
        g = "Puck here. What's up?"
        self.assertEqual(strip("Puck here, what's up? Calibrate the microphone.", g), "Calibrate the microphone.")
        self.assertEqual(strip("Puck here what's up calibrate your mic", g), "calibrate your mic")
        for kept in ("Puck here, what's up?", "Calibrate the microphone.", "Puck, here is a question",
                     "What's up with the gel? Puck here."):
            self.assertEqual(strip(kept, g), kept)
        self.assertEqual(strip("Hi! I'm listening.", ""), "Hi! I'm listening.")
