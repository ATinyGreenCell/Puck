"""Puck's dashboard Chat tab: text Puck from a phone (a browser on the tailnet, add-to-home-screen) when you would
rather not talk -- in the one conversation the watch shares.

    POST /api/v1/chat   {"text": "what's the Tm of my primer"}
    -> {"say": "About 58 degrees.", "sentences": ["About 58 degrees."]}
       503 {"say": "I'm in the middle of another answer. ...", "busy": true}   (one going on, for too long)
    with {"stream": true} in it, the answer comes as it is written, a line of JSON for each sentence and then all of it:
       {"sentence": "About 58 degrees."}
       {"say": "About 58 degrees.", "sentences": ["About 58 degrees."]}

    POST /api/v1/chat/ready   {}   they have begun to type: Puck's brain reads all but the question meanwhile

The answer is ask.answer's (ask.py): the very path a Siri Shortcut's typed question takes, so the Chat tab shares the
one conversation, notebook, memory and record with the watch -- a typed "yes" here takes an offer Puck left open just
as the watch's would, and the exchange joins the one conversation in the background, after any answer a body is giving.
ask.answer is that whole answer core with no HTTP or token of its own: the Shortcut's token door is app.ask_by_text's
wrapper, and this tab's door is the dashboard's (auth.py -- the owner's session or token, X-Puck on every change,
Puck's own names only), so texting Puck here reaches its brain without opening a second, tokenless way in. Nothing new
asks the box's model: ask.py does, on the one conversation.

An answer is to be there as soon as the watch would begin to say it, about a second and a half (2026-12-31: with the
working it does first, handback.py). Two things make up for that: everything but the question is read while they type, and
they see each sentence as it comes.

Recent history, to show on open, is the live conversation itself -- voice and text together -- read from the dashboard's
own GET /api/v1/conversations (dash/__init__.py). There is no store of its own here, and nothing leaves the box.
"""

from __future__ import annotations

import json

from aiohttp import web

from .. import ask
from . import _body, _ctx, _json, _text, route

# Whose typed turn this is, for ask.py: one name for every browser signed in here (it is the one owner, in the one
# conversation), so a question that opens a follow-up ("Say yes, and I'll forget it.") is answered by the next message
# typed here, whichever device it comes from. The day's record reads "typed by shortcut:the dashboard" (review.py).
NAME = "the dashboard"


@route("POST", "/api/v1/chat", "Text Puck a typed question, answered as the watch would answer it, in the one "
                               "conversation (ask.py): {text} -> {say, sentences}. {text, stream: true}: a line of JSON "
                               "for each sentence as it is written, {sentence}, then the same as without. What needs the "
                               "watch or the bench puck in front of you says so, and a timer is offered as a reminder on "
                               "the watch. 503 {busy: true} while another answer is still going on. One typed exchange "
                               "in the day's record.", writes=True)
async def chat_say(request, who):
    body = await _body(request)
    text = _text(body, "text", ask.MAX_TEXT)
    lines: web.StreamResponse | None = None

    def still_there() -> bool:   # (the page went away mid-answer: ask.py stops writing, and nothing of it joins)
        return (t := request.transport) is not None and not t.is_closing()

    async def tell(sentence: str) -> None:
        nonlocal lines
        if lines is None:   # (not before there is something to say: "busy" is a 503 of its own)
            lines = web.StreamResponse(headers={"Content-Type": "application/x-ndjson", "Cache-Control": "no-store",
                                                "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"})
            await lines.prepare(request)
        await lines.write(_line({"sentence": sentence}))
    try:
        got = await ask.answer(_ctx(request), text, NAME, still_there, tell if body.get("stream") is True else None, page=True)
        if lines is None:
            return got
        await lines.write(_line(got))
        await lines.write_eof()
        return lines
    except ask.Busy as e:   # (the shape /puck/ask uses, so a reader of either path finds the same keys)
        return _json({"say": str(e), "sentences": [str(e)], "busy": True}, status=503)
    except (ask.Gone, ConnectionResetError):
        return lines or web.Response(status=499, text="gone\n")   # (nobody there to read it)


def _line(of: dict) -> bytes:
    return (json.dumps(of, ensure_ascii=False) + "\n").encode()


@route("POST", "/api/v1/chat/ready", "They have begun to type on the Chat page: Puck's brain reads everything but the "
                                     "question meanwhile, so that the answer begins about two seconds sooner. Nothing is "
                                     "kept or answered.", writes=True)
async def chat_ready(request, who):
    ask.get_ready(_ctx(request), NAME, page=True)
    return {"ok": True}
