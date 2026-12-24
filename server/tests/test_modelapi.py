"""Talking to the model server either way (modelapi.py): Ollama's /api/chat and OpenAI's /v1/chat/completions, from the
same request and into the same pieces, and thinking never spoken."""

import asyncio
import json
import unittest

from puck_server import modelapi
from puck_server.brain import Conversation


def sse(obj) -> bytes:
    return b"data: " + json.dumps(obj).encode()


class Requests(unittest.TestCase):
    def test_the_same_question_either_way(self):
        msgs = [{"role": "user", "content": "hi"}]
        o = modelapi.API.of("ollama", "http://127.0.0.1:11435/", "qwen3:30b-a3b")
        self.assertEqual(o.chat_url, "http://127.0.0.1:11435/api/chat")
        self.assertEqual(o.body(msgs, stream=True, most=1), {"model": "qwen3:30b-a3b", "messages": msgs, "stream": True,
                                                             "think": False, "options": {"temperature": 0.3, "num_predict": 1}})
        a = modelapi.API.of("openai", "http://localhost:8080/v1", "qwen")
        self.assertEqual(a.chat_url, "http://localhost:8080/v1/chat/completions")
        b = a.body(msgs, stream=True, most=200, temperature=0)
        self.assertEqual((b["max_tokens"], b["temperature"], b["chat_template_kwargs"]), (200, 0, {"enable_thinking": False}))
        self.assertEqual(b["stream_options"], {"include_usage": True})

    def test_a_schema_either_way(self):
        schema = {"type": "object", "properties": {"applies": {"type": "boolean"}}}
        self.assertEqual(modelapi.API.of("ollama", "u", "m").body([], stream=False, schema=schema)["format"], schema)
        rf = modelapi.API.of("openai", "u", "m").body([], stream=False, schema=schema)["response_format"]
        self.assertEqual(rf["json_schema"]["schema"], schema)

    def test_only_the_two_kinds(self):
        with self.assertRaises(ValueError):
            modelapi.API.of("anthropic", "u", "m")


class Streams(unittest.TestCase):
    def read(self, api, lines):
        api.start_stream()
        return [(p.kind, p.text) for line in lines for p in api.read_line(line)]

    def test_ollama(self):
        api = modelapi.API.of("ollama", "u", "m")
        got = api.read_line(json.dumps({"message": {"content": "It's "}}).encode())
        self.assertEqual([(p.kind, p.text) for p in got], [("text", "It's ")])
        done = api.read_line(json.dumps({"message": {"content": ""}, "done": True, "done_reason": "stop",
                                         "prompt_eval_count": 1855, "prompt_eval_duration": 380_000_000,
                                         "eval_count": 12}).encode())
        self.assertEqual((done[0].kind, done[0].read_tokens, done[0].read_s, done[0].wrote_tokens), ("done", 1855, 0.38, 12))

    def test_openai(self):
        api = modelapi.API.of("openai", "u", "m")
        lines = [b": keep-alive", sse({"choices": [{"delta": {"content": "That's "}}]}),
                 sse({"choices": [{"delta": {"content": "36."}, "finish_reason": None}]}),
                 sse({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
                 sse({"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 4}, "timings": {"prompt_ms": 410}}),
                 b"data: [DONE]"]
        api.start_stream()
        pieces = [p for line in lines for p in api.read_line(line)]
        self.assertEqual("".join(p.text for p in pieces if p.kind == "text"), "That's 36.")
        self.assertEqual(pieces[2].kind, "done")
        usage = next(p for p in pieces if p.kind == "usage")
        self.assertEqual((usage.read_tokens, usage.read_s, usage.wrote_tokens), (900, 0.41, 4))

    def test_thinking_in_the_answer_is_never_spoken(self):
        api = modelapi.API.of("openai", "u", "m")
        lines = [sse({"choices": [{"delta": {"content": "<think>the user wants"}}]}),
                 sse({"choices": [{"delta": {"content": " a number</think>Thirty"}}]}),
                 sse({"choices": [{"delta": {"content": "-six."}}]})]
        got = self.read(api, lines)
        self.assertEqual("".join(t for k, t in got if k == "text"), "Thirty-six.")
        self.assertEqual("".join(t for k, t in got if k == "thought"), "the user wants a number")
        self.assertEqual(api.answer({"choices": [{"message": {"content": "<think>x</think> Yes."}}]}), "Yes.")

    def test_an_error_is_an_error(self):
        with self.assertRaises(RuntimeError):
            modelapi.API.of("openai", "u", "m").read_line(sse({"error": {"message": "model not loaded"}}))


if __name__ == "__main__":
    unittest.main()


class TheBrainEitherWay(unittest.IsolatedAsyncioTestCase):
    """The brain itself against an OpenAI-style server (llama.cpp, LM Studio, vLLM): the same answer as from Ollama's."""

    async def asyncSetUp(self):
        import types
        from aiohttp import web
        from aiohttp.test_utils import TestServer
        from puck_server.brain import Conversation
        from puck_server.tiiny_brain import TiinyBrain
        self.requests = []

        async def chat(request):
            body = await request.json()
            self.requests.append(body)
            if body.get("response_format"):
                return web.json_response({"choices": [{"message": {"content": json.dumps({"applies": False})}}]})
            if not body.get("stream"):
                return web.json_response({"choices": [{"message": {"content": "."}}]})
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(request)
            for part in ("<think>they want a temperature</think>", "Store competent cells ", "at minus eighty. ",
                         "Thaw them on ice."):
                await resp.write(sse({"choices": [{"delta": {"content": part}}]}) + b"\n\n")
            await resp.write(sse({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + b"\n\n")
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        self.server = TestServer(app)
        await self.server.start_server()
        settings = types.SimpleNamespace(tiiny_url=str(self.server.make_url("")), tiiny_model="qwen3-30b-a3b",
                                         model_api="openai", on_tiiny=False)
        self.brain = TiinyBrain(settings)
        self.convo = Conversation()

    async def asyncTearDown(self):
        if self.brain._http:
            await self.brain._http.close()
        await self.server.close()

    async def test_an_answer_without_its_thinking(self):
        said = [s async for s in self.brain.reply(self.convo, "How do I store competent cells?")]
        self.assertEqual(said, ["Store competent cells at minus eighty.", "Thaw them on ice."])
        asked = next(r for r in self.requests if r.get("stream"))
        self.assertEqual(asked["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(asked["model"], "qwen3-30b-a3b")

    async def test_reading_ahead_asks_for_one_token(self):
        await self.brain.warm(self.convo)
        self.assertEqual(self.requests[-1]["max_tokens"], 1)
        self.assertFalse(self.requests[-1]["stream"])

    async def test_trouble_names_the_model_server_not_a_tiiny_box(self):
        self.assertEqual(self.brain.where, "the model server")
        self.assertIn("the model server", self.brain._box_trouble(RuntimeError("connection refused")))


class Pieces(unittest.TestCase):
    """What a server sends in odd pieces (an audit, 2026-12-20)."""

    def read(self, api, lines):
        api.start_stream()
        return [(p.kind, p.text) for line in lines for p in api.read_line(line)]

    def test_a_think_mark_cut_in_two_still_hides_the_thinking(self):
        api = modelapi.API.of("openai", "u", "m")
        got = self.read(api, [sse({"choices": [{"delta": {"content": "<thi"}}]}),
                              sse({"choices": [{"delta": {"content": "nk>I should not say this.</thi"}}]}),
                              sse({"choices": [{"delta": {"content": "nk>The answer is 42."}}]}),
                              sse({"choices": [{"delta": {}, "finish_reason": "stop"}]})])
        self.assertEqual("".join(t for k, t in got if k == "text"), "The answer is 42.")
        self.assertEqual("".join(t for k, t in got if k == "thought"), "I should not say this.")

    def test_the_end_of_thinking_cut_in_two_does_not_swallow_the_answer(self):
        api = modelapi.API.of("ollama", "u", "m")
        got = self.read(api, [json.dumps({"message": {"content": "<think>pondering</"}}).encode(),
                              json.dumps({"message": {"content": "think>Forty-two."}}).encode(),
                              json.dumps({"message": {"content": ""}, "done": True}).encode()])
        self.assertEqual("".join(t for k, t in got if k == "text"), "Forty-two.")

    def test_what_only_looked_like_the_start_of_a_mark_is_said_in_the_end(self):
        api = modelapi.API.of("openai", "u", "m")
        got = self.read(api, [sse({"choices": [{"delta": {"content": "x <"}}]}),
                              sse({"choices": [{"delta": {"content": " 5, and y <"}}]}), b"data: [DONE]"])
        self.assertEqual("".join(t for k, t in got if k == "text"), "x < 5, and y <")
        self.assertEqual(got[-1], ("done", "stop"))

    def test_odd_shapes_are_passed_over_or_the_servers_trouble(self):
        api = modelapi.API.of("openai", "u", "m")
        self.assertEqual(self.read(api, [sse({"choices": [None]}), sse({"choices": [{"message": "oops"}]}),
                                         sse({"choices": [{"delta": {"content": None}}]})]), [])
        self.assertEqual(api.answer({"choices": [None]}), "")
        self.assertEqual(modelapi.API.of("ollama", "u", "m").answer({"message": "oops"}), "")

    def test_a_byte_that_is_not_utf8_costs_one_character_not_the_piece(self):
        api = modelapi.API.of("openai", "u", "m")
        got = self.read(api, [b'data: {"choices":[{"delta":{"content":"Caf\xe9 au lait"}}]}'])
        self.assertEqual(got, [("text", "Caf\ufffd au lait")])

    def test_an_address_copied_with_its_api_on_the_end(self):
        self.assertEqual(modelapi.API.of("ollama", "http://h:11434/api", "m").chat_url, "http://h:11434/api/chat")
        self.assertEqual(modelapi.API.of("ollama", "http://h:11434/api/", "m").chat_url, "http://h:11434/api/chat")
        self.assertEqual(modelapi.API.of("openai", "http://h:1234/v1/", "m").chat_url, "http://h:1234/v1/chat/completions")
        self.assertEqual(modelapi.API.of("openai", "https://e.org/api/v1", "m").chat_url,
                         "https://e.org/api/v1/chat/completions")   # (one tail, once)

    def test_llama_cpp_s_own_timings_count_when_there_is_no_usage(self):
        api = modelapi.API.of("openai", "u", "m")
        api.start_stream()
        done = api.read_line(sse({"choices": [{"delta": {}, "finish_reason": "stop"}],
                                  "timings": {"prompt_n": 1500, "prompt_ms": 812.5, "predicted_n": 7}}))[-1]
        self.assertEqual((done.kind, done.read_tokens, done.read_s, done.wrote_tokens), ("done", 1500, 0.8125, 7))


class AServerOfAnyKind(unittest.IsolatedAsyncioTestCase):
    """The brain against a server that misbehaves: never a crash, never for ever, and its trouble said as the model
    server's, not the Tiiny box's, off the box."""

    async def asyncSetUp(self):
        import types
        from aiohttp import web
        from aiohttp.test_utils import TestServer
        from puck_server.tiiny_brain import TiinyBrain
        self.scenario = "usage"

        async def chat(request):
            body = await request.json()
            if self.scenario == "latin1-error":
                return web.Response(status=503, body=b"<html>\xff\xfe Fehler \xe4</html>", content_type="text/html")
            if self.scenario == "oom":
                return web.json_response({"error": "CUDA error: out of memory"}, status=500)
            if self.scenario == "locked":
                return web.json_response({"error": "the model is locked by another request"}, status=423)
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(request)
            if self.scenario == "pinger":
                for _ in range(100):
                    await resp.write(b": keep-alive\n\n")
                    await asyncio.sleep(0.1)
            if self.scenario == "null-choice":
                await resp.write(sse({"choices": [None]}) + b"\n\n")
            await resp.write(sse({"choices": [{"delta": {"content": "Forty-two."}}]}) + b"\n\n")
            await resp.write(sse({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + b"\n\n")
            await resp.write(sse({"choices": [], "usage": {"prompt_tokens": 1500, "completion_tokens": 3}}) + b"\n\n")
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        app.router.add_post("/api/chat", chat)
        self.server = TestServer(app)
        await self.server.start_server()
        url = str(self.server.make_url(""))
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=url, tiiny_model="m", model_api="openai", on_tiiny=False))
        self.ollama = TiinyBrain(types.SimpleNamespace(tiiny_url=url, tiiny_model="m", model_api="ollama", on_tiiny=False))

    async def asyncTearDown(self):
        for b in (self.brain, self.ollama):
            if b._http:
                await b._http.close()
        await self.server.close()

    async def pieces(self, brain=None):
        read = {}
        got = [p async for p in (brain or self.brain)._stream_from_box(
            (brain or self.brain).api.body([{"role": "user", "content": "hi"}], stream=True), {}, False, read)]
        return got, read

    async def test_how_much_was_read_comes_after_the_last_piece_and_is_kept(self):
        got, read = await self.pieces()
        self.assertEqual(got, [("text", "Forty-two."), ("done", "stop")])
        self.assertEqual((read.get("read_tokens"), read.get("wrote_tokens")), (1500, 3))

    async def test_a_choice_of_nothing_is_passed_over(self):
        self.scenario = "null-choice"
        got, _ = await self.pieces()
        self.assertEqual(got, [("text", "Forty-two."), ("done", "stop")])

    async def test_an_error_page_in_another_charset_is_the_servers_trouble(self):
        self.scenario = "latin1-error"
        with self.assertRaisesRegex(RuntimeError, "answered 503"):
            await self.pieces()

    async def test_keep_alives_cannot_hold_an_answer_open_for_ever(self):
        from unittest import mock
        from puck_server import tiiny_brain
        self.scenario = "pinger"
        import time
        with mock.patch.object(tiiny_brain, "ANSWER_S", 0.1):   # (a first one, which has to load what every answer needs)
            _ = [s async for s in self.brain.reply(Conversation(), "Why does my gel smear?")]
        with mock.patch.object(tiiny_brain, "ANSWER_S", 1.0):
            t0 = time.monotonic()
            said = [s async for s in self.brain.reply(Conversation(), "Why does my gel smear?")]
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("busy", " ".join(said))

    async def test_off_the_box_there_is_no_box_and_no_tiiny_box_in_its_trouble(self):
        from puck_server import boxcheck, health
        self.assertIsInstance(self.ollama.box, boxcheck.Nobody, "Ollama on a laptop has no Tiiny box to look at")
        self.assertEqual(self.ollama.where, "the model server")
        for e in (RuntimeError("the model server answered 500: CUDA error: out of memory"),
                  RuntimeError("the model server answered 423: the model is locked by another request")):
            for brain in (self.brain, self.ollama):
                said = brain._box_trouble(e)
                self.assertNotIn("Tiiny", said)
                self.assertNotIn("tk unlock", said)
                self.assertNotIn("Tiiny", brain.brain_fault)
        self.assertIn("out of memory", self.ollama._box_trouble(RuntimeError("answered 500: CUDA error: out of memory")))
        said = health.say_server_health({"brain": False, "brain_why": self.ollama.brain_fault,
                                         "brain_where": self.ollama.where, "stt": True, "tts": True})
        self.assertIn("my brain on the model server isn't working", said)
        self.assertNotIn("Tiiny", said)

    async def test_on_the_box_its_own_words_stay(self):
        import types
        from puck_server import boxcheck
        box = __import__("puck_server.tiiny_brain", fromlist=["TiinyBrain"]).TiinyBrain(
            types.SimpleNamespace(tiiny_url="http://127.0.0.1:11435", tiiny_model="m"))
        self.assertIsInstance(box.box, boxcheck.Box)
        self.assertIn("tk unlock", box._box_trouble(RuntimeError("the box is locked")))
        box.box.in_the_background = lambda *a, **k: None
        self.assertIn("Tiiny box", box._box_trouble(RuntimeError("bridge answered 500: out of memory")))
        if box._http:
            await box._http.close()


class TheNightlyMemoryEitherWay(unittest.IsolatedAsyncioTestCase):
    """memory.box, which the nightly memory and the big read ask through: every kind of server, and the Tiiny box sent
    exactly what it always was."""

    async def asyncSetUp(self):
        from aiohttp import web
        from aiohttp.test_utils import TestServer
        self.raw = []

        async def openai(request):
            self.raw.append(await request.read())
            return web.json_response({"choices": [{"message": {"content": '{"facts": []}'}}]})

        async def ollama(request):
            self.raw.append(await request.read())
            return web.json_response({"message": {"content": '{"facts": [{"fact": "x"}]}'}, "done": True})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", openai)
        app.router.add_post("/api/chat", ollama)
        self.server = TestServer(app)
        await self.server.start_server()
        self.url = str(self.server.make_url("")).rstrip("/")

    async def asyncTearDown(self):
        await self.server.close()

    async def test_an_openai_style_server(self):
        import types
        from puck_server import memory
        for url in (self.url, self.url + "/v1"):
            s = types.SimpleNamespace(tiiny_url=url, tiiny_model="qwen", model_api="openai")
            self.assertEqual(await asyncio.to_thread(memory.box, s, "sys", "user", {"type": "object"}), {"facts": []})
        sent = json.loads(self.raw[-1])
        self.assertEqual((sent["max_tokens"], sent["response_format"]["json_schema"]["schema"]), (1200, {"type": "object"}))

    async def test_the_tiiny_box_is_sent_what_it_always_was(self):
        import types
        from puck_server import memory
        s = types.SimpleNamespace(tiiny_url=self.url, tiiny_model="tiiny/Qwen/Qwen4-35B-A3B")
        schema = {"type": "object", "properties": {"facts": {"type": "array"}}}
        got = await asyncio.to_thread(memory.box, s, "sys", "user", schema, 900)
        self.assertEqual(got, {"facts": [{"fact": "x"}]})
        before = {"model": "tiiny/Qwen/Qwen4-35B-A3B", "stream": False, "think": False, "format": schema,
                  "options": {"temperature": 0, "num_predict": 900},
                  "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "user"}]}
        self.assertEqual(self.raw[-1], json.dumps(before).encode(), "byte for byte what 1.14 sent")


class SecondAudit(unittest.IsolatedAsyncioTestCase):
    """What a second audit of the model server's side found (2026-12-20)."""

    async def asyncSetUp(self):
        import types
        from aiohttp import web
        from aiohttp.test_utils import TestServer
        from puck_server.tiiny_brain import TiinyBrain

        async def chat(request):
            body = await request.json()
            asked = body["messages"][-1]["content"]
            resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await resp.prepare(request)
            parts = {"A": [("x ", 0), ("<", 0.02), ("5 mM.", 0.4)], "B": [("Hello.", 0)],
                     "huge": [("x" * 3_000_000, 0)]}[asked]
            for text, wait in parts:
                await asyncio.sleep(wait)
                await resp.write(sse({"choices": [{"delta": {"content": text}}]}) + b"\n\n")
            await resp.write(sse({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + b"\n\n")
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp
        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        self.server = TestServer(app)
        await self.server.start_server()
        self.brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(self.server.make_url("/v1")), tiiny_model="m",
                                                      model_api="openai", on_tiiny=False))

    async def asyncTearDown(self):
        if self.brain._http:
            await self.brain._http.close()
        await self.server.close()

    async def text(self, asked):
        return "".join(p for k, p in [x async for x in self.brain._stream([{"role": "user", "content": asked}])]
                       if k == "text")

    async def test_two_answers_at_once_each_keep_what_they_held_back(self):
        async def b_meanwhile():
            await asyncio.sleep(0.1)
            return await self.text("B")
        a, b = await asyncio.gather(self.text("A"), b_meanwhile())
        self.assertEqual((a, b), ("x <5 mM.", "Hello."), "one answer's '<' lost when another began")

    async def test_a_line_too_long_to_read_is_the_model_servers_trouble(self):
        with self.assertRaisesRegex(RuntimeError, "line too long"):
            await self.text("huge")
        said = [s async for s in self.brain.reply(Conversation(), "huge")]
        self.assertIn("the model server", " ".join(said))

    def test_on_tiiny_with_the_address_as_it_was_copied(self):
        from puck_server.config import Settings
        base = dict(port=8000, public_host="x", token="t", model="m", effort="low", stt_model="parakeet", voice="v",
                    speed=1.0, brain="tiiny", tiiny_model="m", lookups=False)
        for url in ("http://127.0.0.1:11435", "http://127.0.0.1:11435/", "http://127.0.0.1:11435/api",
                    "http://127.0.0.1:11435/api/chat", "http://127.0.0.1:11435/v1"):
            self.assertTrue(Settings(**base, tiiny_url=url).on_tiiny, url)
        self.assertFalse(Settings(**base, tiiny_url="http://127.0.0.1:11434/api").on_tiiny)
        self.assertFalse(Settings(**base, tiiny_url="http://127.0.0.1:11435", model_api="openai").on_tiiny)
