"""Pretend to be a puck, to test the server without hardware.

    uv run python -m puck_server.devsim "What's the Tm of a primer with 10 G or C and 10 A or T?"

Synthesizes the question with Kokoro, streams it as 16 kHz Opus over the real protocol, and
prints every message the server sends back plus how much reply audio arrived.
"""

import asyncio
import json
import os
import sys
import time

import aiohttp
import numpy as np
import opuslib

from .config import Settings
from .speech import TextToSpeech


def _resample(pcm: np.ndarray, src: int, dst: int) -> np.ndarray:
    n = int(len(pcm) * dst / src)
    x = np.interp(np.linspace(0, len(pcm), n, endpoint=False), np.arange(len(pcm)), pcm.astype(np.float32))
    return x.astype(np.int16)


async def run(question: str) -> None:
    settings = Settings.load()
    base = f"http://127.0.0.1:{settings.port}"
    print("synthesizing the question...")
    tts = TextToSpeech(settings.voice, 1.0, npu=False)  # (the one asking: the NPU is the live Puck's voice)
    parts = [_resample(tts.synthesize(part.strip()), 24000, 16000) for part in question.split("|")]
    gap = np.zeros(int(16000 * 0.4), np.int16)  # "a | b" = a 400 ms mid-sentence pause
    voiced = np.concatenate([x for part in parts for x in (part, gap)][:-1])
    lead = 4800
    speech = np.concatenate([np.zeros(lead, np.int16), voiced, np.zeros(32000, np.int16)])  # pad with silence
    speech_end_sample = lead + len(voiced)

    headers = {"Device-Id": "sim:00:00:00:00:01", "Client-Id": "00000000-0000-4000-8000-000000000001"}
    async with aiohttp.ClientSession() as http:
        async with http.post(f"{base}/xiaozhi/ota/", json={"application": {"version": "2.6.0"}}, headers=headers) as r:
            cfg = await r.json()
        print("OTA ->", cfg["websocket"]["url"])
        url = cfg["websocket"]["url"].replace(settings.public_host, "127.0.0.1")
        ws_headers = {**headers, "Authorization": f"Bearer {cfg['websocket']['token']}", "Protocol-Version": "1"}
        # PUCK_SIM_REASON=1 or 0: with or without the note that has the model reason (handback.py), whatever is set
        if (reason := os.environ.get("PUCK_SIM_REASON")) in ("0", "1"):
            ws_headers["Puck-Reason"] = reason
        async with http.ws_connect(url, headers=ws_headers) as ws:
            await ws.send_str(json.dumps({"type": "hello", "version": 1, "transport": "websocket",
                                          "audio_params": {"format": "opus", "sample_rate": 16000,
                                                           "channels": 1, "frame_duration": 60}}))
            hello = await ws.receive_json()
            print("server hello:", hello)
            sid = hello.get("session_id", "")
            await ws.send_str(json.dumps({"session_id": sid, "type": "listen", "state": "start", "mode": "auto"}))

            enc = opuslib.Encoder(16000, 1, opuslib.APPLICATION_VOIP)
            # PUCK_SIM_LATE=1.5: the connection took that long, and what was said meanwhile comes all at once (the watch)
            sent_at = time.monotonic() - float(os.environ.get("PUCK_SIM_LATE", 0))
            speech_ended_at = None
            replies: list = []

            async def receive():
                async for msg in ws:
                    replies.append((time.monotonic(), msg.type, msg.data))
                    # a "stop" before any reply audio is the server abandoning a mid-pause guess
                    got_audio = any(k == aiohttp.WSMsgType.BINARY for _, k, _ in replies)
                    if msg.type == aiohttp.WSMsgType.TEXT and '"stop"' in msg.data and '"tts"' in msg.data and got_audio:
                        return

            receiver = asyncio.create_task(receive())
            for i in range(0, len(speech) - 960 + 1, 960):  # real time, like the puck's mic
                await ws.send_bytes(enc.encode(speech[i : i + 960].tobytes(), 960))
                if speech_ended_at is None and i + 960 >= speech_end_sample:
                    speech_ended_at = time.monotonic()
                await asyncio.sleep(max(0.0, sent_at + (i + 960) / 16000 - time.monotonic()))
                if receiver.done():
                    break
            await asyncio.wait_for(receiver, 60)

            frames, first_audio = 0, None
            for t, kind, data in replies:
                if kind == aiohttp.WSMsgType.BINARY:
                    frames += 1
                    first_audio = first_audio or t
                elif kind == aiohttp.WSMsgType.TEXT:
                    obj = json.loads(data)
                    obj.pop("session_id", None)
                    print(f"[{t - speech_ended_at:+5.2f}s] {obj}")
            if first_audio:
                print(f"reply audio: {frames} frames = {frames * 0.06:.1f}s; "
                      f"first audio {first_audio - speech_ended_at:.2f}s after the question ended")


if __name__ == "__main__":
    asyncio.run(run(" ".join(sys.argv[1:]) or "What is a good annealing temperature for a primer with a Tm of 58 degrees?"))
