"""How Puck talks to its language model: either way a local model server speaks.

    PUCK_MODEL_API=ollama   (the default)  Ollama, and the Tiiny box's bridge:  POST {url}/api/chat
    PUCK_MODEL_API=openai                  llama.cpp's llama-server, LM Studio, vLLM, and others that speak
                                           OpenAI's format:                     POST {url}/v1/chat/completions

The brain (tiiny_brain.py) asks in one shape and reads answers in one shape; this turns each into the other. Both
kinds keep the prompt they read last, so Puck's reading ahead (a request for one token) works the same: Ollama and
llama.cpp do it by themselves, vLLM with --enable-prefix-caching.

Thinking: Qwen-style models think aloud unless told not to. Ollama has "think": false; the OpenAI kind passes
chat_template_kwargs {"enable_thinking": false} (llama.cpp with --jinja, vLLM), and whatever thinking still comes as
<think>...</think> in the answer is taken out here, so it is never spoken -- also when a server cuts a tag in two
between pieces of the stream ("<thi" + "nk>"): the end of a piece that may be the start of a tag waits for the next.

What a server sends that nobody expected (a chunk with no choice in it, bytes that aren't UTF-8) is read as far as it
can be; a shape that can't be read at all is the model server's trouble (RuntimeError), like any other.
"""

import json
import re
from dataclasses import dataclass, field

_OPEN, _CLOSE = "<think>", "</think>"
# What a server's address may end in when it is copied from its own page ("http://localhost:1234/v1"): the address
# Puck asks is made from what comes before. One of them, once: "https://example.org/api/v1" keeps its "/api".
_TAILS = ("/api/chat", "/v1/chat/completions", "/api", "/v1")


@dataclass
class Piece:
    """One thing out of a streamed answer: ("text", ...), ("thought", ...), or ("done", reason) with what is known of
    how much was read and written."""
    kind: str
    text: str = ""
    read_tokens: int | None = None
    read_s: float | None = None
    wrote_tokens: int | None = None


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _held_back(text: str, tag: str) -> int:
    """How many characters at the end of `text` may be the first part of `tag`, the rest of it still on its way."""
    for n in range(min(len(tag) - 1, len(text)), 0, -1):
        if text.endswith(tag[:n]):
            return n
    return 0


@dataclass
class API:
    kind: str           # "ollama" or "openai"
    url: str            # the server's base address
    model: str
    # The stream start_stream() began, for one reader at a time (a test, hardware.bench). The brain reads each answer
    # with a Reader of its own: two answers at once (a Shortcut's and the watch's) shared one, and one's "<" was lost.
    _reader: "Reader | None" = field(default=None, repr=False)

    @classmethod
    def of(cls, kind: str, url: str, model: str) -> "API":
        kind = (kind or "ollama").strip().lower()
        if kind not in ("ollama", "openai"):
            raise ValueError(f"PUCK_MODEL_API is 'ollama' or 'openai', not {kind!r}")
        base = (url or "").strip().rstrip("/")
        for tail in _TAILS:
            if base.endswith(tail):
                base = base[: -len(tail)].rstrip("/")
                break
        return cls(kind, base, model)

    @property
    def chat_url(self) -> str:
        return self.url + ("/api/chat" if self.kind == "ollama" else "/v1/chat/completions")

    def body(self, messages: list[dict], *, stream: bool, think: bool = False, most: int = 400,
             temperature: float = 0.3, schema: dict | None = None) -> dict:
        if self.kind == "ollama":
            b = {"model": self.model, "messages": messages, "stream": stream, "think": think,
                 "options": {"temperature": temperature, "num_predict": most}}
            if schema is not None:
                b["format"] = schema
            return b
        b = {"model": self.model, "messages": messages, "stream": stream, "temperature": temperature,
             "max_tokens": most, "chat_template_kwargs": {"enable_thinking": think}}
        if stream:
            b["stream_options"] = {"include_usage": True}
        if schema is not None:
            b["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema, "strict": True}}
        return b

    def reader(self) -> "Reader":
        """A reader for one streamed answer: what it holds back, and whether it is inside <think>, are its own."""
        return Reader(self)

    def start_stream(self) -> None:
        self._reader = self.reader()

    def read_line(self, line: bytes) -> list[Piece]:
        if self._reader is None:
            self.start_stream()
        return self._reader.read_line(line)

    def flush(self) -> list[Piece]:
        return self._reader.flush() if self._reader is not None else []

    def answer(self, data) -> str:
        """The whole answer of a request that wasn't streamed."""
        if not isinstance(data, dict):
            raise ValueError(f"the model server's answer isn't a JSON object: {data!r:.80}")
        if data.get("error"):
            raise RuntimeError(str(data["error"])[:300])
        if self.kind == "ollama":
            msg = data.get("message")
            return str((msg if isinstance(msg, dict) else {}).get("content") or "")
        choices = data.get("choices") if isinstance(data.get("choices"), list) else []
        first = choices[0] if choices and isinstance(choices[0], dict) else {}
        msg = first.get("message") if isinstance(first.get("message"), dict) else {}
        text = str(msg.get("content") or "")
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


@dataclass
class Reader:
    """One streamed answer, read line by line into pieces."""
    api: API
    _thinking: bool = field(default=False, repr=False)   # inside a <think> block
    _held: str = field(default="", repr=False)           # the end of the last piece, which may be half a tag

    def flush(self) -> list[Piece]:
        """What was held back as maybe the start of a tag, now that nothing more is coming: it wasn't one."""
        held, self._held = self._held, ""
        return [Piece("thought" if self._thinking else "text", held)] if held else []

    def read_line(self, line: bytes) -> list[Piece]:
        """What one line of a streamed answer says; [] for a line that says nothing (or isn't JSON)."""
        line = line.strip()
        if not line:
            return []
        if self.api.kind == "openai":
            if not line.startswith(b"data:"):
                return []          # ": keep-alive", "event: ...", "id: ...": nothing of the answer
            line = line[5:].strip()
            if line == b"[DONE]":
                return [*self.flush(), Piece("done", "stop")]
        try:
            obj = json.loads(line.decode("utf-8", "replace"))   # (a byte that isn't UTF-8 costs that character only)
        except ValueError:
            return []
        if not isinstance(obj, dict):
            return []
        if obj.get("error"):
            raise RuntimeError(str(obj["error"])[:300])
        try:
            return self._ollama(obj) if self.api.kind == "ollama" else self._openai(obj)
        except (AttributeError, TypeError, KeyError, ValueError) as e:
            raise RuntimeError(f"the model server sent an answer of a shape Puck can't read ({type(e).__name__})") from None

    def _ollama(self, obj: dict) -> list[Piece]:
        out = []
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        if isinstance(msg.get("thinking"), str) and msg["thinking"]:
            out.append(Piece("thought", msg["thinking"]))
        if isinstance(msg.get("content"), str) and msg["content"]:
            out += self._unthink(msg["content"])
        if obj.get("done"):
            read_s = obj["prompt_eval_duration"] / 1e9 if isinstance(obj.get("prompt_eval_duration"), (int, float)) else None
            out += self.flush()
            out.append(Piece("done", str(obj.get("done_reason") or "stop"), _count(obj.get("prompt_eval_count")), read_s,
                             _count(obj.get("eval_count"))))
        return out

    def _openai(self, obj: dict) -> list[Piece]:
        out = []
        choices = obj.get("choices") if isinstance(obj.get("choices"), list) else []
        usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else None
        timings = obj.get("timings") if isinstance(obj.get("timings"), dict) else {}   # llama.cpp's own
        for c in choices[:1]:
            if not isinstance(c, dict):
                continue           # {"choices": [null]}: nothing in it
            delta = c.get("delta") if isinstance(c.get("delta"), dict) else c.get("message")
            delta = delta if isinstance(delta, dict) else {}
            if isinstance(delta.get("reasoning_content"), str) and delta["reasoning_content"]:
                out.append(Piece("thought", delta["reasoning_content"]))
            if isinstance(delta.get("content"), str) and delta["content"]:
                out += self._unthink(delta["content"])
            if c.get("finish_reason"):
                out += self.flush()
                out.append(Piece("done", "length" if c["finish_reason"] == "length" else "stop"))
        if usage is not None or timings:
            read_s = timings["prompt_ms"] / 1000 if isinstance(timings.get("prompt_ms"), (int, float)) else None
            info = (dict(read_tokens=_count(usage.get("prompt_tokens")), read_s=read_s,
                         wrote_tokens=_count(usage.get("completion_tokens"))) if usage is not None else
                    dict(read_tokens=_count(timings.get("prompt_n")), read_s=read_s,
                         wrote_tokens=_count(timings.get("predicted_n"))))
            done = next((p for p in out if p.kind == "done"), None)
            if done is not None:
                done.read_tokens, done.read_s, done.wrote_tokens = info["read_tokens"], info["read_s"], info["wrote_tokens"]
            elif usage is not None:
                out.append(Piece("usage", **info))
        return out

    def _unthink(self, text: str) -> list[Piece]:
        """Thinking that came inside the answer, as <think>...</think>: a thought, never something to say. A tag may come
        in two pieces: the end of this one that could be its start is held back until the next one says."""
        text, self._held = self._held + text, ""
        out = []
        while text:
            tag, kind = (_CLOSE, "thought") if self._thinking else (_OPEN, "text")
            at = text.find(tag)
            if at < 0:
                if keep := _held_back(text, tag):
                    text, self._held = text[:-keep], text[-keep:]
                out.append(Piece(kind, text))
                break
            out.append(Piece(kind, text[:at]))
            self._thinking, text = not self._thinking, text[at + len(tag):]
        return [p for p in out if p.text]
