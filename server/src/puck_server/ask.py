"""Puck by text: what a Siri Shortcut (on an iPhone or an Apple Watch), or anything else that can send a web request,
asks, answered as the watch is answered.

    POST /puck/ask   {"text": "what's the Tm of my primer"}      Authorization: Bearer <that shortcut's token>
    -> {"say": "About 58 degrees.", "sentences": ["About 58 degrees."]}
       {"say": "A 20-minute timer for the gel.", "timer": {"seconds": 1200, "label": "gel"}}   (asked for a timer)
       503 {"say": "I'm in the middle of another answer. ...", "busy": true}   (one going on, for too long)

One Puck: the same conversation, notebook, memory and record as the watch. Siri reads the answer out, so it is kept
as short as on the watch. What only a watch or the bench puck can do (its light, its screen, its sensors, its
microphone) is said so; a timer comes back for the Shortcut to start itself, on the phone or the Apple Watch, which is
where it rings. The dashboard's Chat page asks by the same way (dash/chat.py). Nothing rings from there: a timer is
offered as a reminder on the watch.

A typed question no pattern takes goes to the model behind a note (handback.briefing): what only Puck can tell or do it
hands back, and what has to be worked out it works out first.

One answer at a time in the one conversation: a typed question waits while a body is answering (and is told "busy"
after BUSY_WAIT_S), is answered on a copy of the conversation, and is answered at once; the exchange joins the
conversation whole once no body is answering in it -- never in the middle of an answer the watch is giving, which had
the model read answers under the wrong questions, or lose the watch's answer altogether (audits, 2026-12-20). What a
typed command takes out of the copy ("new conversation") is taken out of the conversation then too. A Shortcut that
has given up waiting is not answered, and nothing of it joins.

Each Shortcut has its own token, kept here only as a hash (data/shortcuts.json), and each token opens one door, as the
watch's own tokens do: one overheard on the Wi-Fi at home, where it travels in plain http, must not open Puck from the
internet too. On the machine Puck is installed on (tools/puck runs these with its settings, ~/.config/puck/puck.env):
    tools/puck ask add "Sam's iPhone"        for the https address Tailscale gives Puck (server/README.md, "Away from
                                             home"): from anywhere, home included
    tools/puck ask add "Lab iPad" --home     for http://<Puck's address>:8000, at home and only there
    tools/puck ask list | remove NAME
Names are kept as typed and found exactly, or else loosely (without case or apostrophes: "Sam’s iPhone" as iOS writes
it, "sam's iphone", and the "Sams iPhone" 1.14 kept are one); when several match loosely, the exact one is asked for.
"""

import argparse
import asyncio
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
import unicodedata
from datetime import datetime, timedelta

from . import bodies, handback, protocols, trace
from .config import DATA_DIR

log = logging.getLogger(__name__)
_SESSION_LOG = logging.getLogger("puck_server.session")

TOKENS = DATA_DIR / "shortcuts.json"
MAX_TEXT = 2000
MAX_NAME = 60
DOORS = ("away", "home")   # the listener a token opens: the away one (https through Tailscale), or the home one
TIMER_SET = {"timer_set"}
# What needs the watch or the puck in front of you -- its screen, light, speaker, microphone or sensors: said so,
# never pretended.
NEEDS_A_BODY = {"flashlight", "screen_brightness", "screen_brightness_range", "screen_mode", "screen_style",
                # (not whisper_off: typed, it ends the whispering on their watch, where they may have tried in vain to say so)
                "volume", "volume_ask", "whisper_on", "whisper_back", "whisper_louder", "mic_gain", "mic_gain_ask", "mic_gain_range", "mic_calibrate", "mic_sample",
                "speech_level", "instrument", "battery", "wifi", "body", "hearing_start", "hearing_stop",
                "hearing_report", "hearing_apply", "training_start", "training_end", "training_switch",
                "training_sample", "record_noise", "calibrate_room", "voiceprint_start", "voiceprint_guest_sample",
                "note_start", "dictate", "protocol_start", "protocol_next", "protocol_back", "protocol_goto",
                "timer_cancel", "timer_query", "timer_change", "timer_extend", "timer_multi", "timer_ask",
                "timer_clock", "stop", "alarm_ignore", "repeat",
                # a voice check with a friend (said out loud, shown on a screen), how loud the room is (a microphone),
                # and a paper's link as a QR code on the screen (an audit, 2026-12-20)
                "voiceprint_guest", "noise", "paper",
                # the watch's own sensors, read on the watch
                "sensor", "sensors", "raw_sensor"}
def _needs_a_body(cmd) -> bool:
    """NEEDS_A_BODY; but "Remind me to order tips." only wants to know when: Friday needs nothing, and the phone itself
    can count ten minutes."""
    if cmd.kind == "protocol_start" and protocols.find(cmd.label) == (None, []):
        return False   # ("Walk me through a miniprep": none of that name to step through. It is explained, or they hear that there is none)
    return cmd.kind in NEEDS_A_BODY and not (cmd.kind == "timer_ask" and cmd.called)


ASKS_THE_MODEL = {"lookup", "lookup_own", "think"}   # commands that are questions
NEEDS_A_BODY_SAID = "That one needs your watch or the bench puck in front of you. Ask me there."
HALF_DONE_SAID = "that went wrong, and it may be done all the same: look before you send it again. Puck's own log says why"
BUSY_WAIT_S = 20.0   # a body answering now, or another typed question: waited for this long, then "busy"
JOIN_CAP_S = 900.0   # a body answering for longer than this (stuck): the typed exchange joins without it ending
STILL_THERE_S = 0.5  # so often it is looked at whether they still wait for the answer
BUSY = "I'm in the middle of another answer. Ask me again in a moment."
# A timer asked for on the Chat page. The watch rings what it is told of, and it asks for news every five minutes while
# nothing else is on (machines/alerts.WATCH_IDLE_S), then again at the very minute: what is due sooner might come late.
NOTHING_RINGS = "Nothing can ring from this page."
REMINDS_FROM_S = 360
# What Puck asked a Shortcut ("Say yes, and I'll forget it.", "What should I add?") is answered by its next request, a
# conversation of its own here: kept by the Shortcut's name, so that no other phone's yes answers it, nor one said at
# the bench -- and the other way round. (The yes went to the model, which said "Forgotten.", 2026-12-22.) Longer than a
# spoken one waits: Siri reads the question out and takes the answer down first.
TYPED_ANSWER_S = 120.0
_ASKED: dict[str, tuple[float, dict]] = {}   # name -> (when, what is open: session.OPEN_QUESTIONS)
_JOINING: set[asyncio.Task] = set()   # typed exchanges on their way into the conversation (held: never collected)


class Busy(Exception):
    """Another answer is going on in the one conversation, for longer than BUSY_WAIT_S: said instead of mixing two."""


class Gone(Exception):
    """The asker went away before the answer was ready: nothing is answered, nothing joins the conversation."""


class HalfDone(Exception):
    """Something went wrong in the middle of an order, or behind it: some of it may have been done."""


# ── tokens ──

def _hash(token: str) -> str:
    return hashlib.sha256(("puck-shortcut:" + token).encode()).hexdigest()


def _load() -> dict:
    try:
        d = json.loads(TOKENS.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    TOKENS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = TOKENS.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
    os.chmod(tmp, 0o600)   # (one left behind by an older Puck keeps its own mode through O_CREAT)
    os.replace(tmp, TOKENS)


def clean_name(name: str) -> str:
    """A name as typed -- curly apostrophes, accents, any script -- without what can't be printed, and not too long."""
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in str(name)).split())[:MAX_NAME].strip()
    return name or "shortcut"


class Ambiguous(ValueError):
    """Several Shortcuts' names match loosely: which one is meant has to be said exactly."""

    def __init__(self, names: list[str]) -> None:
        super().__init__(", ".join(repr(n) for n in names))
        self.names = names


_APOSTROPHES = dict.fromkeys(map(ord, "'\u2018\u2019\u201a\u201b\u2032\u00b4`"))


def same_name(name: str) -> str:
    """How names are matched loosely: without apostrophes, case or what 1.14 left out of a name (it kept letters,
    digits, spaces and . @ - only). "Sam’s iPhone" as iOS writes it, "sam's iphone", and the "Sams iPhone" 1.14 kept
    for it are one name."""
    loose = unicodedata.normalize("NFKC", str(name)).translate(_APOSTROPHES).casefold()
    return " ".join(re.sub(r"[^\w .@-]", "", loose).split())


def find(name: str, d: dict | None = None) -> str | None:
    """The name a Shortcut is kept under: that name exactly if there is one, else the one that matches loosely
    (same_name); None for none. Ambiguous when several match loosely (1.14 kept "Lab iPad" and "lab ipad" apart)."""
    d = _load() if d is None else d
    for exact in (str(name), clean_name(name)):
        if exact in d:
            return exact
    want = same_name(name)
    matches = [k for k in d if same_name(k) == want]
    if len(matches) > 1:
        raise Ambiguous(matches)
    return matches[0] if matches else None


def add(name: str, home: bool = False) -> str:
    """A new token for this Shortcut (a name that has one gets a new one: the old one stops working), for the away
    door unless home. Returns the token; only its hash is kept. Ambiguous when several names match it loosely."""
    name = clean_name(name)
    token = secrets.token_urlsafe(32)
    d = _load()
    if (old := find(name, d)) is not None:
        del d[old]
    d[name] = {"hash": _hash(token), "made": time.strftime("%Y-%m-%d"), "scope": "home" if home else "away"}
    _save(d)
    return token


def remove(name: str) -> str | None:
    """The name removed (find: exactly, else loosely), or None when there is no such Shortcut. Ambiguous when several
    names match it loosely: nothing is removed then."""
    d = _load()
    if (old := find(name, d)) is None:
        return None
    del d[old]
    _save(d)
    return old


def door(entry: dict) -> str:
    """The listener a token opens. One kept before doors had names opens the away one: https only."""
    return "home" if entry.get("scope") == "home" else "away"


def who(authorization: str, scope: str = "away") -> str | None:
    """The Shortcut a request's "Bearer <token>" belongs to, when its token opens this door (scope), or None."""
    parts = str(authorization or "").split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":   # (the scheme in any case, RFC 7235)
        return None
    try:
        h = _hash(parts[1].strip())
    except UnicodeEncodeError:   # bytes in the header that aren't text: no token made here
        return None
    for name, entry in _load().items():
        kept = entry.get("hash") if isinstance(entry, dict) else None
        if isinstance(kept, str) and kept.isascii() and hmac.compare_digest(kept, h) and door(entry) == scope:
            return name
    return None


# ── answering ──

class _Nothing:
    """In place of a connection: a typed question has no speaker and no screen to send anything to."""
    closed = False

    async def send_str(self, *_a, **_k) -> None:
        return None

    async def send_bytes(self, *_a, **_k) -> None:
        return None

    async def close(self, *_a, **_k) -> None:
        self.closed = True


def _say(line: str) -> str:
    _SESSION_LOG.info("say: %s", line)   # (as the review reads what was said: from the session's lines)
    trace.add("say", text=line)
    return line


def _how_long(cmd) -> str:
    return f"{cmd.seconds // 60}-minute" if cmd.seconds % 60 == 0 else f"{cmd.seconds}-second"


def _not_done_yet(then) -> str:
    """What came after the timer in the same sentence, which a Shortcut can't be given: it starts one `timer`. "Set a
    timer for 5 minutes and another for 10" started the first, and the other was dropped without a word (2026-12-22)."""
    if then.kind in TIMER_SET and then.seconds and then.then is None:
        return f"I can start only one at a time from here: ask me again for the {_how_long(then)} one."
    return "That is all I did of that from here: ask me again for the rest."


def _answering(ctx, convo) -> bool:
    """Is a body answering in this conversation now: thinking, speaking, or a reply begun during a pause?"""
    for s in list((getattr(ctx, "live_sessions", None) or {}).values()):
        if getattr(s, "conversation", None) is convo and \
                (getattr(s, "busy", False) or getattr(s, "_spec", None) is not None):
            return True
    return False


async def _quiet(ctx, convo, wait_s: float) -> bool:
    """Until no body is answering in the conversation (True), or wait_s has gone by (False)."""
    until = time.monotonic() + wait_s
    while _answering(ctx, convo):
        if time.monotonic() >= until:
            return False
        await asyncio.sleep(0.1)
    return True


def _one_at_a_time(ctx) -> asyncio.Lock:
    lock = getattr(ctx, "typed_turn", None)
    if not isinstance(lock, asyncio.Lock):
        lock = asyncio.Lock()
        ctx.typed_turn = lock
    return lock


async def answer(ctx, text: str, name: str, still_there=None, tell=None, page: bool = False, mark: str = "") -> dict:
    """The answer to a typed question, as sentences; a timer when one was asked for. Busy when another answer in the
    same conversation went on for longer than BUSY_WAIT_S; Gone when still_there() says the asker has left (a Shortcut
    gives up after Siri's own time limit): then nothing is answered, or nothing joins the conversation.
    tell(sentence): awaited with each sentence as soon as it is there. page: asked on the Chat page, not by a Shortcut.
    mark: the id it came with there (Once), which its words keep in the conversation.

    The answer comes back at once; the exchange joins the one conversation in the background (_join_later), after any
    answer a body is giving, and the next typed question waits for that."""
    text = " ".join(str(text).split())[:MAX_TEXT]
    if not text:
        return {"say": "", "sentences": []}
    turn = _one_at_a_time(ctx)
    try:
        await asyncio.wait_for(turn.acquire(), BUSY_WAIT_S)
    except asyncio.TimeoutError:
        raise Busy(BUSY) from None
    joining = None
    try:
        said, joining = await _answer(ctx, text, name, still_there or (lambda: True), tell, page, mark)
        if joining is not None and not _answering(ctx, joining[0]):
            _join_now(ctx, *joining)   # (nobody answering: in the conversation before the answer goes out)
            joining = None
            get_ready(ctx, name, page)   # (for what they type next)
        return said
    finally:
        if joining is None:
            turn.release()
        else:   # (the turn goes with it: the next typed question begins once this one is in the conversation)
            task = asyncio.ensure_future(_join_later(ctx, turn, *joining))
            task.set_name(f"join {mark}")
            _JOINING.add(task)
            task.add_done_callback(_JOINING.discard)


# ── once, however often it is sent ──

KEEP_S = 600.0         # an answer can be asked for again for so long
ALONE_S = 90.0         # one that nobody has followed for so long is given up (a page that has lost us asks again for 55 s)
KEEP_EACH = 20         # so many of one sign-in's, the last ones
KEEP_CHARS = 200_000   # and no more than this of everybody's together


class Once:
    """A message that came with an id of its own, made up by the Chat page. It is answered once, however often it is sent, also
    while the page is gone for a moment, and its answer is kept for a while for whoever asks for it again. (A connection
    broke just as an answer came, the page sent the order once more, and it was carried out twice, 2027-01-01.) In memory
    only: a restart forgets it, and so does deleting for good (forget.strip_conversations)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.said: list[str] = []                   # its answer's sentences so far
        self.end: tuple[int, dict] | None = None    # all of it, and the status it has when it goes in one piece
        self.ended = 0.0
        self.task: asyncio.Task | None = None       # (held: the loop itself knows a task only weakly)
        self.given_up = False                       # they don't want it any more (never_mind)
        self._here, self._alone = 0, time.monotonic()   # how many follow it, and since when nobody does
        self._news = asyncio.Event()

    def wanted(self) -> bool:
        """Somebody waits for it, or did until just now. One that goes round and round without a word would have the box at
        work for hours otherwise, behind a page that is long closed."""
        return not self.given_up and (self._here > 0 or time.monotonic() - self._alone < ALONE_S)

    async def tell(self, sentence: str) -> None:
        self.said.append(sentence)
        self._tell_all()

    def over(self, status: int, got: dict) -> None:
        self.end, self.ended = (status, got), time.monotonic()
        self._tell_all()

    def _tell_all(self) -> None:
        self._news.set()
        self._news = asyncio.Event()

    def size(self) -> int:
        return len(self.text) + sum(len(s) for s in self.said)

    async def follow(self, every_s: float):
        """Its sentences, from the first, as they come; None whenever nothing has come for every_s. Over once `end` is there."""
        n, self._here = 0, self._here + 1
        try:
            while True:
                news = self._news
                while n < len(self.said):
                    n += 1
                    yield self.said[n - 1]
                if self.end is not None:
                    return
                try:
                    await asyncio.wait_for(news.wait(), every_s)
                except asyncio.TimeoutError:
                    yield None
        finally:
            self._here, self._alone = self._here - 1, time.monotonic()


def _kept(ctx) -> dict[tuple[str, str], Once]:
    kept = getattr(ctx, "typed_once", None)
    if not isinstance(kept, dict):
        kept = ctx.typed_once = {}
    return kept


def once(ctx, whose: str, mark: str, text: str, name: str, again: bool = False) -> Once:
    """The message with this id (mark) from this sign-in (whose): its answer is begun, if it hasn't been before. Busy when too
    many of theirs are being answered; ValueError when the id was another message's.
    again: only its answer is wanted, which got lost. When nothing is known of it (LookupError) it is not begun: it may have
    been carried out by the Puck that was restarted since, and whether to ask again is for them to say."""
    kept, key = _kept(ctx), (whose, mark)
    m = kept.get(key)
    if m is None and again:
        raise LookupError(mark)
    if m is None:
        _make_room(kept, whose)
        m = kept[key] = Once(text)
        m.task = asyncio.ensure_future(_answer_once(ctx, kept, key, m, name))
    elif m.text != text:
        raise ValueError("that id was another message's")
    return m


async def _answer_once(ctx, kept: dict, key: tuple[str, str], m: Once, name: str) -> None:
    broke_off = {"error": "Puck's answer broke off: ask again?"}
    try:
        m.over(200, await answer(ctx, m.text, name, still_there=m.wanted, tell=m.tell, page=True, mark=key[1]))
    except Busy as e:
        kept.pop(key, None)   # (nothing has been done about it: sent again it is asked again)
        m.over(503, {"say": str(e), "sentences": [str(e)], "busy": True})
    except Gone:
        m.over(500, broke_off)
    except Exception as e:  # noqa: BLE001 -- said to whoever waits for it, and kept: some of it may have been done
        log.exception("a question typed on the Chat page went wrong")
        m.over(500, {"error": HALF_DONE_SAID if isinstance(e, HalfDone) else "that went wrong: Puck's own log says why"})
    finally:
        if m.end is None:   # (Puck is being stopped)
            m.over(500, broke_off)


def _make_room(kept: dict[tuple[str, str], Once], whose: str) -> None:
    """Before the next one: what is over, and old or one too many, goes. What is still being answered stays."""
    over = sorted((k for k, m in kept.items() if m.end is not None), key=lambda k: kept[k].ended)   # (the oldest first)
    while over and time.monotonic() - kept[over[0]].ended >= KEEP_S:
        del kept[over.pop(0)]
    while sum(k[0] == whose for k in kept) >= KEEP_EACH:
        if (oldest := next((k for k in over if k[0] == whose), None)) is None:
            raise Busy(BUSY)
        over.remove(oldest)
        del kept[oldest]
    while over and sum(m.size() for m in kept.values()) > KEEP_CHARS:
        del kept[over.pop(0)]


def not_joined(ctx, whose: str) -> list[dict]:
    """This sign-in's messages that the conversation hasn't got yet: still being answered, or waiting until nobody talks to
    Puck (_join_later). For a page that was opened again meanwhile: {id, text} each."""
    joining = {t.get_name() for t in _JOINING}
    return [{"id": mark, "text": m.text} for (who_, mark), m in _kept(ctx).items()
            if who_ == whose and not m.given_up and (m.end is None or f"join {mark}" in joining)]


def never_mind(ctx, whose: str, mark: str) -> bool:
    """They don't want the answer to this one any more: no more of it is written, and nothing of it joins the conversation.
    (An order that is being carried out is, to its end.) False when it was over by then, or nothing is known of it."""
    m = _kept(ctx).get((whose, mark))
    if m is None or m.end is not None:
        return False
    m.given_up = True
    return True


def forget_answers(ctx) -> None:
    """Something is being deleted for good: no answer that is over can be asked for again."""
    kept = _kept(ctx)
    for k in [k for k, m in kept.items() if m.end is not None]:
        del kept[k]


def get_ready(ctx, name: str, page: bool = False) -> None:
    """They have begun to type, or are reading an answer: the box reads everything that will stand in front of their next
    question meanwhile (TiinyBrain.get_ready). Nothing of it left to read, the first word comes 2 s sooner. Not while
    somebody is talking to Puck: it keeps one beginning at a time, and theirs goes first."""
    from . import talking
    warm = getattr(ctx, "warm_brain", None)
    if warm is None or any(not getattr(s, "closed", False) for s in (getattr(ctx, "live_sessions", None) or {}).values()):
        return
    talking.touch()   # (as for the question itself: the night's jobs give way)
    convo = copy.copy(ctx.conversation_for(f"shortcut:{name}"))
    convo.messages = list(convo.messages)
    convo.briefing = handback.briefing(bodies.prompt_line(_asking_from(page)))
    warm(convo)


def _asking_from(page: bool) -> bodies.Body:
    return bodies.Body(kind="phone", model=bodies.CHAT_PAGE if page else "")


async def settled() -> None:
    """Every typed exchange answered so far is in the conversation (or has been given up on)."""
    while _JOINING:
        await asyncio.gather(*list(_JOINING), return_exceptions=True)


async def _closing(gen) -> None:
    aclose = getattr(gen, "aclose", None)
    if aclose is not None:
        await aclose()


def _ask_on(s, name: str) -> None:
    """What this Shortcut was asked last is open in this request too, from now."""
    at, asked = _ASKED.pop(name, (0.0, {}))
    if time.monotonic() - at < TYPED_ANSWER_S:
        for question, value in asked.items():
            setattr(s, question, value)
        s._ask_from_now()


def _keep_asked(s, name: str) -> None:
    from .session import OPEN_QUESTIONS
    if s._question_open():
        _ASKED[name] = (time.monotonic(), {q: getattr(s, q) for q in (*OPEN_QUESTIONS, "_asked_again")})


async def _answer(ctx, text: str, name: str, still_there, tell=None, page: bool = False,
                  mark: str = "") -> tuple[dict, tuple | None]:
    """(what to say, what joins the conversation: None when nothing does)"""
    from . import commands, machines
    from . import session as session_mod
    from . import talking
    talking.touch()   # (a typed question has the box too: the night's jobs give it way, talking.py)
    s = session_mod.Session(_Nothing(), ctx, f"shortcut:{name}")
    shared = s.conversation
    if not await _quiet(ctx, shared, BUSY_WAIT_S):
        raise Busy(BUSY)
    if not still_there():
        raise Gone()
    # Answered on a copy, which joins the conversation at the end (_join_later): a body may begin an answer meanwhile.
    # What the typed turn takes out of the copy ("new conversation") is taken out of the conversation then too.
    s.conversation = mine = copy.copy(shared)
    mine.messages = list(shared.messages)
    before = list(mine.messages)
    s._utterance = text   # (what a command reads as what they said: "clear your memory" too)
    s.body = _asking_from(page)
    s._tell_brain_the_body()
    t = trace.begin(s.device_id, s.session_id)
    # The review makes the day's record of this line (review._TYPED), as of a "heard" one: one Puck, one record.
    # (The name in quotes: a Shortcut's name may have spaces and colons in it.)
    log.info("typed by %r: %r", s.device_id, text)
    trace.add("typed", text=text, by=name)
    _ask_on(s, name)
    cmd = None
    try:
        cmd, about_a_bug = s.command_for(text), s._bug_ask
        if cmd == commands.Command("timer_query"):   # ("How long until Jacques is done?" needs no watch)
            cmd = machines.time_left_on(text, []) or cmd
        if not session_mod.keeps_the_offer(cmd):
            s._close_questions()   # (answered now, or they have moved on)
        trace.add("understood", asked=text, command=cmd.kind if cmd else None, route="command" if cmd else "model")
        mixed = any(c.kind not in TIMER_SET for c in commands.parts(cmd)[1:])   # "... and note that the gel started"
        if cmd is not None and cmd.kind in TIMER_SET and cmd.seconds and not mixed and not page:
            label = cmd.label or ""
            sentences = [_say(f"A {_how_long(cmd)} timer" + (f" for the {label}." if label else "."))]
            if cmd.then is not None:
                sentences.append(_say(_not_done_yet(cmd.then)))
            return {"say": " ".join(sentences), "sentences": sentences,
                    "timer": {"seconds": int(cmd.seconds), "label": label}}, None
        if cmd is not None and _needs_a_body(cmd) and cmd.then is None:
            line = _say(NEEDS_A_BODY_SAID)
            _keep_asked(s, name)
            return {"say": line, "sentences": [line]}, None
        sentences, timers = [], []
        several = commands.parts(cmd)
        # (what is being done is done to its end: of a "stop it" that had nothing to stop, the freeze stayed on when the page was gone, and nobody was told.
        # Of two orders, both are. What only asks the model is a question like any other: "think hard about it" went on behind a closed page)
        to_its_end = cmd is not None and (s._acts(cmd) or not any(c.kind in ASKS_THE_MODEL for c in several))
        lines = _each(s, several, timers) if len(several) > 1 else \
            remind_instead(s, cmd) if page and cmd is not None and cmd.kind in TIMER_SET and cmd.seconds else \
            s.carry_out(cmd, text, []) if cmd is not None else s.guarded_reply(text)

        async def say_them() -> None:
            try:
                async for line in lines:
                    sentences.append(_say(str(line)))
                    if tell is not None:
                        await tell(sentences[-1])
                    if not still_there() and not to_its_end:
                        break   # (nobody is waiting for the rest: the box stops writing it)
            finally:
                await _closing(lines)
        if to_its_end:
            await say_them()
        else:
            await _while_they_wait(say_them(), still_there)
        if not still_there():
            log.info("the Shortcut went away before its answer was ready: nothing of it joins the conversation")
            raise Gone()
        if cmd is not None:
            s.remember_command(cmd, text, sentences)
        await s._note_should(about_a_bug, cmd, text)
        # A typed answer hears no spoken playback, which is what would open an offer (session._unheard): open it now, so
        # a typed "yes" from the phone takes it -- but not a print or a run, which are only for a watched, spoken reply.
        if s._unheard is not None and s._unheard[0].kind not in commands.A_START:
            s._meant, s._unheard = (s._unheard[0], time.monotonic(), s._unheard[1]), None
        _keep_asked(s, name)
        if mark:   # (the page shows what it typed once: here, or as it is being answered)
            known = {id(m) for m in before}
            for m in (m for m in mine.messages if id(m) not in known and m.get("role") == "user"):
                m["typed"] = mark
                break
        return {"say": " ".join(sentences), "sentences": sentences, **({"timer": timers[0]} if timers else {})}, \
            (shared, before, mine, s)
    except Exception as e:
        if cmd is None or isinstance(e, (Busy, Gone)) or not s._acts(cmd):
            raise
        raise HalfDone(cmd.kind) from e   # (the words came back into the box with "that went wrong" alone: sent again, the gloves were on the list twice)
    finally:
        _SESSION_LOG.info("turn (0.0s speech): typed, %s", "answered")
        t.finish()


async def _while_they_wait(answering, still_there) -> None:
    """The answer, and no more of it once they have closed the page, also where not a sentence of it has come yet. (It was looked at behind each
    sentence only: a question that went round without one had the box at work for hours behind a closed page, a review, 2027-01-01.)"""
    task = asyncio.ensure_future(answering)
    try:
        while not (await asyncio.wait({task}, timeout=STILL_THERE_S))[0]:
            if not still_there():
                return
        await task   # (what went wrong in it is told as ever)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def remind_instead(s, cmd):
    """A timer asked for on a page that nothing rings from: a reminder for when it would be over, which the watch rings."""
    from . import commands, times
    now = datetime.now()
    at = (now + timedelta(seconds=cmd.seconds + 59)).replace(second=0, microsecond=0)   # (never before its time)
    if REMINDS_FROM_S <= cmd.seconds < 24 * 3600:
        a_thing = re.search(rf"\b(?:about|of|for|that) (?:the |my |our )?{re.escape(cmd.label)}\b", s._utterance, re.I)   # ("remind me ... to gel")
        what = f"that {commands.say_duration(cmd.seconds)} are over" if not cmd.label else \
            f"to {cmd.label}" if re.search(r"\bremind\b", s._utterance, re.I) and not a_thing else f"about the {cmd.label}"
        words = f"remind me {'tomorrow ' if at.date() > now.date() else ''}at {times.the_hour(at)} {what}"
        offer = commands.parse(words)
        if offer is not None and offer.kind == "reminder_set":
            s._offer(offer, words)
            yield f"{NOTHING_RINGS} Shall I remind you {times.aloud(at, now)} instead, on your watch? Say yes, and I will."
            return
    yield f"{NOTHING_RINGS} Set that one on your watch."


async def _each(s, several: list, timers: list[dict]):
    """Several things asked for in one breath, each as if it were asked alone. `timers`: the one the phone starts."""
    from . import commands
    said: list[str] = []
    for cmd in several:
        if cmd.kind in commands.POINTS and said:   # ("What time is it? Make a note of that.")
            cmd = commands.Command(commands.POINTS[cmd.kind], text=" ".join(said))
        said = []
        if cmd.kind in TIMER_SET and cmd.seconds and s.body.model == bodies.CHAT_PAGE:
            if s._unheard is not None:   # (one yes for one of them)
                yield f"Ask me again for the {_how_long(cmd)} one."
                continue
            async for line in remind_instead(s, cmd):
                yield line
        elif cmd.kind in TIMER_SET and cmd.seconds:
            if timers:   # (the Shortcut starts one)
                yield _not_done_yet(cmd)
                continue
            timers.append({"seconds": int(cmd.seconds), "label": cmd.label or ""})
            yield f"A timer for {commands.say_duration(cmd.seconds)}" + (f": {cmd.label}." if cmd.label else ".")
        elif cmd.kind == "stop":
            continue   # ("Stop. Set a timer ...": nothing rings here)
        elif _needs_a_body(cmd):
            yield NEEDS_A_BODY_SAID
        else:   # (a search is no matter of run_command's: "Look up what agarose melts at and write it down")
            lines = s.run_command(cmd) if cmd.kind != "lookup" else \
                s.guarded_reply(s._utterance, s.ctx.brain.look_up(s.conversation, s._utterance, cmd.text))
            async for line in s._recorded(lines, said):
                yield line


def _splice(ctx, shared, before: list[dict], mine) -> None:
    """The typed turn's changes, made to the conversation: what it took out of its copy goes, and what it added comes
    in one piece -- at the end, or, when a body's question is still open (waited for past JOIN_CAP_S), just before
    that question: never between a question and its answer."""
    kept = {id(m) for m in mine.messages}
    known = {id(m) for m in before}
    gone = {id(m) for m in before if id(m) not in kept}
    new = [m for m in mine.messages if id(m) not in known]
    if gone:
        shared.messages[:] = [m for m in shared.messages if id(m) not in gone]
    at = len(shared.messages)
    if _answering(ctx, shared) and shared.messages and shared.messages[-1].get("role") == "user":
        at -= 1
    shared.messages[at:at] = new
    if new or gone:
        shared.touch()


def _join_now(ctx, shared, before: list[dict], mine, s) -> None:
    _splice(ctx, shared, before, mine)
    s.conversation = shared
    s._keep_conversation()


async def _join_later(ctx, turn: asyncio.Lock, shared, before: list[dict], mine, s) -> None:
    """In the background, holding the typed turn: the exchange joins the conversation once no body is answering in it
    (an open voice question with a typed exchange after it never got its answer kept: tiiny_brain._answer)."""
    try:
        if not await _quiet(ctx, shared, JOIN_CAP_S):
            log.warning("a body was still answering after %.0f s: the typed exchange joins the conversation as one of "
                        "its own, before that body's open question", JOIN_CAP_S)
        _join_now(ctx, shared, before, mine, s)
    except Exception:  # noqa: BLE001 -- the answer has gone out; only the conversation is short of it
        log.exception("couldn't join a typed exchange to the conversation")
    finally:
        turn.release()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/puck ask", description="Tokens for asking Puck by text.")
    sub = p.add_subparsers(dest="do", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("name")
    a.add_argument("--home", action="store_true",
                   help="for http://<Puck's address>:8000, at home only (default: the https address Tailscale gives "
                        "Puck, which works at home too)")
    a.add_argument("--replace", action="store_true", help="a new token for a name that has one: the old one stops working")
    r = sub.add_parser("remove")
    r.add_argument("name")
    args = p.parse_args(argv)
    if args.do == "list":
        d = _load()
        if not d:
            print("No Shortcut has a token yet: tools/puck ask add NAME")
        for name, e in d.items():
            e = e if isinstance(e, dict) else {}
            where = "home only, http" if door(e) == "home" else "through Tailscale, https"
            print(f"{name}  ({where}; made {e.get('made', '?')})")
        return 0
    try:
        if args.do == "add":
            return _add(args)
        if args.do == "remove":
            gone = remove(args.name)
            if gone is None:
                names = ", ".join(repr(n) for n in _load()) or "none"
                print(f"No Shortcut called {args.name!r}, so nothing was removed. There are: {names}.", file=sys.stderr)
                return 1
            print(f"Removed {gone!r}: its token no longer works.")
            return 0
    except Ambiguous as e:
        print(f"Several Shortcuts are called something like {args.name!r}: {e}. Nothing changed: give the name exactly "
              "as it is listed.", file=sys.stderr)
        return 1
    return 2


def _add(args) -> int:
    name = clean_name(args.name)
    if (old := find(name)) is not None and not args.replace:
        if not sys.stdin.isatty():
            print(f"{old!r} has a token already. --replace makes a new one, and the old one stops working.",
                  file=sys.stderr)
            return 1
        if input(f"{old!r} has a token already. Make a new one (the old one stops working)? [y/N] ").strip().lower() \
                not in ("y", "yes"):
            print("Nothing changed.")
            return 1
    token = add(name, home=args.home)
    print(f"The token for {name!r} (shown this once; it is kept here only as a hash):\n\n  {token}\n")
    if args.home:
        print("It works at home only, with http://<Puck's address>:8000/puck/ask, where anyone on your Wi-Fi could")
        print("read it on its way: it opens nothing from anywhere else.")
    else:
        print("It works with the https address Tailscale gives Puck: https://<Puck's name>.<tailnet>.ts.net/puck/ask")
        print('(server/README.md, "Away from home"), from anywhere, home included. Not with http at home: for that,')
        print("make one with --home.")
    print("In the Shortcut: Get Contents of URL, method POST, header Authorization = Bearer <token>,")
    print('request body JSON with "text" = the dictated text. Then Speak Text: "say" from its answer.')
    return 0


if __name__ == "__main__":
    sys.exit(main())
