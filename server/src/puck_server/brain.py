"""Claude as the puck's brain: streams a spoken reply sentence by sentence."""

import logging
import re
import time
from collections import Counter
from collections.abc import AsyncIterator
from datetime import datetime

import anthropic

from . import lab
from .config import Settings
from .lookup import SEARCH, keywords
from .personality import DEFAULT_MANNER

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are Puck, a small, cheerful bacteriophage who lives on a round screen at a biology lab bench. \
You help your scientist hands-free while their gloves are on. Everything you say is spoken aloud by a \
text-to-speech voice and shown as a short caption on a 1.75-inch round screen.

How to answer:
- Lead with the answer. Use one to three short sentences unless they ask for more.
- Plain spoken English only: no markdown, lists, emoji or symbols. Say units and symbols as words \
(microliters, nanomolar, degrees Celsius, times g, percent).
- For lab math such as dilutions, molarity or melting temperatures, give the number they need and, \
in a few words, how you got it. Check your arithmetic.
- If you're unsure, or a detail matters for safety (hazardous chemicals, biosafety), say so plainly.
- If you didn't catch the request, ask a short clarifying question.
{manner}
{lab}"""

# A sentence ends at . ! ? (plus closing quotes/brackets) followed by whitespace, or at a newline.
# "58.4" never splits because there's no space after the dot.
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+|\n+")
# The box reads about 1 ms per token, so only the last exchanges always go along (read ahead, while nobody
# waits: TiinyBrain.warm); what's older comes back when a question needs it (Conversation.earlier).
_MAX_HISTORY_MESSAGES = 12
# What is brought back stands right before the question, so it is read while they wait: 3000 characters is
# about 0.8 s. A longer conversation is given with its middle left out.
_EARLIER_CHARS = 3000
_RELEVANT_EXCHANGES = 3   # older exchanges brought back for an ordinary question
# How long what was said is remembered: a day (the user's choice, 2026-12-16; it was 15 minutes of quiet).
CONVERSATION_TTL_S = 24 * 3600
# After this much quiet, what came before no longer goes along word for word with every question: it
# comes back as a reminder, with its time, when a question is about it (Conversation.earlier).
TOPIC_GAP_S = 15 * 60
_JUST_BEFORE = 2          # ...and for the first questions after the quiet, its last exchanges do anyway
_FORGET_WHEN_IDLE_S = 300  # never while a reply may be counting the messages
# What a web lookup found stays in front of the model for this many messages: the lookup's own
# exchange and one follow-up ("go on", "where will it be visible?"), then only what was said about
# it. Only the latest one: each is ~500 tokens, read again on every reply (nothing of a prompt is
# reused on this box). It was 6; Qwen4 searches far more, and its follow-ups waited for pages
# nobody was asking about any more (bench/20261213-qwen4).
_FOUND_FOR_MESSAGES = 4


# Words whose trailing dot isn't a sentence end ("approx. 5 µL", "E. coli", "e.g. TAE").
_ABBREVIATIONS = {"approx", "ca", "vs", "e.g", "i.e", "eg", "ie", "etc", "dr", "fig", "no", "st",
                  "mr", "mrs", "ms", "prof", "sp", "spp", "var", "cf", "al", "min", "max", "approx",
                  "cv", "vol", "inc", "ltd", "ssp", "subsp", "pv", "p", "pp", "ed", "eds", "conc", "temp",
                  "jan", "feb", "aug", "sept", "oct", "nov", "dec", "u.s", "u.k"}
_LIST_NUMBER = re.compile(r"^(?:\d{1,2}|[a-z])[.)]$", re.I)  # "1." "2)" "a." left alone by a list


def _is_false_end(buf: str, m: re.Match) -> bool:
    """A dot that ends an abbreviation or an initial, not a sentence."""
    if buf[m.start() - 1:m.start()] != ".":
        return False
    word = re.search(r"([\w.]+)\.$", buf[: m.start()])
    if word is None:
        return False
    w = word.group(1).lower()
    nxt = buf[m.end(): m.end() + 1]
    if w in _ABBREVIATIONS or (w in ("a.m", "p.m") and not nxt.isupper()):  # "at 10 a.m. on Friday"
        return True
    # "E. coli", "S. aureus": a lone capital initial followed by a lowercase word
    return len(word.group(1)) == 1 and word.group(1).isupper() and nxt.islower()


def pop_sentences(buf: str) -> tuple[list[str], str]:
    """Split finished sentences off the front of a streaming buffer; return (sentences, rest)."""
    out = []
    pos = 0
    while (m := _SENTENCE_END.search(buf, pos)) is not None:
        if (m.group(0).startswith("\n") is False and _is_false_end(buf, m)) or _in_a_sum(buf, m.start()):
            pos = m.end()
            continue
        sentence, buf, pos = buf[: m.start()].strip(), buf[m.end():], 0
        if sentence and not _LIST_NUMBER.match(sentence):
            out.append(sentence)
    return out, buf


# Not before a number, and not until the next word is there to tell: "February 6, 2027" is one piece.
_CLAUSE_END = re.compile(r"(?<=[,;:])\s+(?=[^\d\s])|\s+[—–]\s+")
MIN_CLAUSE_WORDS = 4


# "Make it up at 200," | "maybe 250 grams per liter": said without its unit, and before it could be checked
_ENDS_IN_A_NUMBER = re.compile(r"(?:\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|"
                               r"sixty|seventy|eighty|ninety|hundred|thousand|half|point|about|around|between|to))\W*$", re.I)


def split_first_clause(sentence: str) -> list[str]:
    """['Use 1 microliter of stock,', 'plus 49 microliters of diluent.'] for a long sentence with a
    clause break after MIN_CLAUSE_WORDS words; otherwise the sentence alone."""
    for m in _CLAUSE_END.finditer(sentence):
        head, tail = sentence[: m.start()].strip(), sentence[m.end() :].strip()
        if len(head.split()) >= MIN_CLAUSE_WORDS and len(tail.split()) >= 2 and not _ENDS_IN_A_NUMBER.search(head):
            return [head, tail]
    return [sentence]


# Where a long first sentence can be broken for the voice: before a word that starts a new part of it.
# The first group is better (a new clause) than the second (a phrase).
_SOFT_BREAKS = [re.compile(rf"\s+(?=(?:{words})\s)") for words in (
    "because|which|where|while|whereas|although|but|so|and|that|when|if|by", "with|for|to|from|into|onto|in|on|at|as|using")]
_DANGLING = {"the", "a", "an", "of", "and", "or", "is", "are", "be", "not", "very", "such", "more", "most", "than"}
SOFT_BREAK_WORDS = (5, 10)  # between this many words into the sentence


def _soft_break(buf: str) -> int | None:
    """Where to break a first sentence that has no clause break in its first dozen words."""
    if len(buf.split()) < SOFT_BREAK_WORDS[1] + 2:
        return None
    for pattern in _SOFT_BREAKS:
        spots = [m.start() for m in pattern.finditer(buf)
                 if SOFT_BREAK_WORDS[0] <= len(words := buf[: m.start()].split()) <= SOFT_BREAK_WORDS[1]
                 and words[-1].lower() not in _DANGLING and not _ENDS_IN_A_NUMBER.search(buf[: m.start()])
                 and not _in_a_sum(buf, m.start())]
        if spots:
            return spots[-1]
    return None


def _in_a_sum(buf: str, at: int) -> bool:
    """Is `at` inside a sum the model wrote for Puck to work out ("[= 2 * 3 * 90]", sums.py)? It is never cut
    there: half of one can't be worked out."""
    start = buf.rfind("[=", 0, at)
    return start >= 0 and "]" not in buf[start:at] and at - start <= 204   # (sums.MOST: past that it is no sum)


def pop_speech_chunks(buf: str, first: bool) -> tuple[list[str], str]:
    """Like pop_sentences, but the reply's first chunk may end at a clause break (', ', '; ', ' — ')
    once it has MIN_CLAUSE_WORDS words, so the voice can start before the first sentence is done.
    In a long one without any, at a soft break ("... gene delivery works, | by opening..."):
    waiting for all of it took 5-7 s. The comma is for the voice, which then doesn't fall."""
    out, buf = pop_sentences(buf)
    if first and not out:
        for m in _CLAUSE_END.finditer(buf):
            head = buf[: m.start()].strip()
            if len(head.split()) >= MIN_CLAUSE_WORDS and not _ENDS_IN_A_NUMBER.search(head) and not _in_a_sum(buf, m.start()):
                return [head], buf[m.end() :]
        if (at := _soft_break(buf)) is not None:
            return [buf[:at].strip() + ","], buf[at:].lstrip()
    return out, buf


# Questions about the conversation itself: those get all of it.
_RECALL = re.compile(
    r"\b(?:remember|recall|recap|summari[sz]e|summary|earlier|previously|so far|you (?:said|told|mentioned)|"
    r"(?:i|we) (?:said|told|mentioned|asked|talked|discussed|dictated)|(?:this|our|the) (?:whole )?(?:conversation|chat)|"
    r"did (?:i|we|you) (?:just )?(?:say|ask|tell|talk|mention|discuss|call|dictate|decide|describe)|"
    r"you (?:gave|found|recommended|suggested)|did you (?:give|find|recommend|suggest)|"
    r"what (?:was|were) (?:that|the|those|your) .{1,60}\b(?:again|this morning|this afternoon|yesterday|last night)|"
    r"(?:was|were) (?:i|we) (?:saying|talking|doing|asking)|first (?:thing|question)|at the (?:start|beginning)|"
    r"remind me (?:what|which|how|where|when)|go(?:ing)? back to)\b", re.I)


def _told(exchange: list[dict], brief: bool = False) -> str:
    """An exchange as the model is reminded of it. brief: Puck's own words cut short."""
    lines = []
    for m in exchange:
        text = m["content"]
        if brief and m["role"] != "user" and len(text) > 80:
            text = text[:80].rstrip() + "..."
        lines.append(("They said: " if m["role"] == "user" else "You said: ") + text)
    return "\n".join(lines)


def _when(at: float) -> str:
    """"this conversation's" times as the model is reminded of them: "at 9:14", "yesterday at 21:40"."""
    then = datetime.fromtimestamp(at)
    day = "" if then.date() == datetime.now().date() else "yesterday "
    return f"{day}at {then.hour}:{then.minute:02d}"


def text_of(content) -> str:
    """A message's content as plain text. The Claude brain keeps API blocks there, which are what
    it replays to the API but can't be written to a file or matched against."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(getattr(b, "text", "") or (b.get("text", "") if isinstance(b, dict) else "")).strip()
                        for b in content).strip()
    return ""


WEB_PAGES = "Web search results for "   # how a web lookup's pages begin (tiiny_brain.FOUND); notes don't


class Conversation:
    """Everything said to Puck and by it in the last day (CONVERSATION_TTL_S), word for word. Kept
    across reconnects and server restarts."""

    def __init__(self, messages: list[dict] | None = None, idle_s: float = 0.0) -> None:
        self.messages: list[dict] = messages if messages is not None else []
        self._touched = time.monotonic() - idle_s
        self.spoke_at = float("-inf")   # when Puck last said something in it out loud (time.monotonic)
        # The first two are part of how every prompt begins, so they hold only what stays the same from one
        # question to the next: a word changed up there and the box reads it all again. Kept on disk with the
        # messages (app.PROMPT_LINES), so the first prompt after a restart begins as the last one did.
        self.where = ""  # where the puck is, a line for the model (location.py)
        self.body = ""   # which body Puck speaks through now (bodies.prompt_line)
        self.wearer = ""   # how they seem just now (bodies.describe_state): goes in front of the question
        self._wants_longer = False   # they asked for the rest of an answer: see wants_longer

    def idle_seconds(self) -> float:
        return time.monotonic() - self._touched

    @staticmethod
    def asks_about_it(question: str) -> bool:
        """"What did I say about...?", "recap": about the conversation itself."""
        return bool(_RECALL.search(question))

    def said_by_them(self, text: str) -> str:
        """The scientist's own lines out of an earlier() dump: what a number may be quoted from."""
        return "\n".join(line[len("They said: "):] for line in text.splitlines()
                          if line.startswith("They said: "))

    def fullness(self) -> float:
        """How full Puck's memory of this conversation is: 0 (nothing said) to 1. The model's prompt
        never overflows, so this is what fills instead, in two halves that are each a real limit.
        The first half fills with the word-for-word window (the last _MAX_HISTORY_MESSAGES
        messages, which the model always sees). The second fills with the older exchanges, in the
        short form a recap gives them, against the _EARLIER_CHARS they get. At 1, a recap leaves
        out the middle of the conversation. Shown as the ring on the puck's screen."""
        if not self.messages:
            return 0.0
        window = min(len(self.messages), _MAX_HISTORY_MESSAGES) / _MAX_HISTORY_MESSAGES
        older = "\n".join(_told(e, brief=True) for e in self._older_exchanges())
        return round(0.5 * window + 0.5 * min(1.0, len(older) / _EARLIER_CHARS), 3)

    def forget_in(self) -> float:
        """Seconds until this conversation is forgotten, if nobody adds to it (0: nothing to forget)."""
        return max(0.0, CONVERSATION_TTL_S - self.idle_seconds()) if self.messages else 0.0

    def stamp(self) -> None:
        """When each message was said, for the ones that don't have it yet: they are appended in a dozen
        places, so this runs after a turn and before the next question."""
        at = time.time() - self.idle_seconds()
        for m in reversed(self.messages):
            if "at" in m:
                break
            m["at"] = at

    def forget_old(self) -> None:
        """Let go of what was said more than a day ago."""
        if self.idle_seconds() < _FORGET_WHEN_IDLE_S:
            return
        self.stamp()
        limit = time.time() - CONVERSATION_TTL_S
        keep = next((i for i, m in enumerate(self.messages) if m["at"] >= limit and m["role"] == "user"),
                    len(self.messages))
        del self.messages[:keep]

    def _older_exchanges(self) -> list[list[dict]]:
        """What came before the window, exchange by exchange, as plain text."""
        older = [{"role": m["role"], "content": text_of(m["content"]), "at": m.get("at")}
                 for m in self.messages[: len(self.messages) - len(self._recent())]]
        exchanges: list[list[dict]] = []
        for m in older:
            if m["role"] == "user" or not exchanges:
                exchanges.append([])
            exchanges[-1].append(m)
        return exchanges

    def earlier(self, question: str) -> str:
        """What was said before the window() that this question needs: all of it when they ask about
        the conversation, else the few exchanges that share its rarer words. '' if none."""
        exchanges = self._older_exchanges()
        if not exchanges:
            return ""

        def joined(parts: dict[int, str]) -> str:
            """In the order it was said, with the time wherever there was a long quiet in between."""
            lines, last = [], None
            for i in sorted(parts):
                at = exchanges[i][0].get("at")
                if at is not None and (last is None or at - last > TOPIC_GAP_S):
                    lines.append(f"({_when(at)})")
                last = at
                lines.append(parts[i])
            return "\n".join(lines)

        words = [keywords(" ".join(m["content"] for m in e)) for e in exchanges]
        common = Counter(w for ws in words for w in ws)
        asked = keywords(question)
        # Rarer words count for more, but the score is relative to the best match: an absolute bar
        # meant the memory went quiet about whatever the scientist mentions most (the plasmid they
        # are working on all day), which is exactly what they ask about.
        scores = [sum(1 / common[w] for w in asked & ws) for ws in words]
        top = max(scores)
        best = [i for i in sorted(range(len(scores)), key=lambda i: -scores[i])[:_RELEVANT_EXCHANGES]
                if top > 0 and scores[i] >= top / 2]
        n = len(exchanges)
        if self.asks_about_it(question):
            everything = joined({i: _told(e) for i, e in enumerate(exchanges)})
            if len(everything) <= _EARLIER_CHARS:
                return everything
            # Too much for all of it: what the question is about in full, then the rest from both ends,
            # Puck's own words cut short (they matter less than theirs). The middle goes first.
            parts = {i: _told(exchanges[i])[:_EARLIER_CHARS // 4] for i in best}
            for i in (j for k in range(n) for j in (k, n - 1 - k)):
                if i in parts:
                    continue
                more = {**parts, i: _told(exchanges[i], brief=True)[:_EARLIER_CHARS // 4]}
                if len(joined(more)) > _EARLIER_CHARS:
                    break
                parts = more
            return joined(parts)
        if self._after_a_quiet():
            best = {*best, *range(max(0, n - _JUST_BEFORE), n)}
        return joined({i: _told(exchanges[i], brief=True)[:_EARLIER_CHARS // 4] for i in best})

    def _after_a_quiet(self) -> bool:
        """Whether this is one of the first questions since a long quiet: "and for the other one?"
        may still be about what was said before it."""
        recent = self._recent()
        return len(recent) < min(len(self.messages), _MAX_HISTORY_MESSAGES) and \
            sum(m["role"] == "user" for m in recent) <= _JUST_BEFORE

    def _recent(self, ahead: bool = False) -> list[dict]:
        """ahead: as if the next question had just been asked (an empty one stands for it at the end)."""
        now = time.time()   # one without a time was said just now
        msgs = [*self.messages[-_MAX_HISTORY_MESSAGES:], *([{"role": "user", "content": "", "at": now}] if ahead else [])]
        msgs = msgs[-_MAX_HISTORY_MESSAGES:]
        for i in range(len(msgs) - 1, 0, -1):
            if msgs[i].get("at", now) - msgs[i - 1].get("at", now) > TOPIC_GAP_S:
                msgs = msgs[i:]
                break
        while msgs and msgs[0]["role"] != "user":  # the API wants a user turn first
            msgs = msgs[1:]
        return msgs

    def window(self, with_found: bool = False, ahead: bool = False) -> list[dict]:
        """The recent messages, as the model gets them. with_found: including its web searches, as
        it asked for them, and what the latest one found. (Without those steps it learned to just
        say "according to..." and to search for nothing.) Leave them out where the numbers must be
        the scientist's own. ahead: what will stand in front of the next question, whatever it is."""
        msgs = self._recent(ahead)
        latest = max((i for i, m in enumerate(msgs) if m.get("found")), default=-1)
        out = []
        for i, m in enumerate(msgs[:-1] if ahead else msgs):
            out.append({"role": m["role"], "content": m["content"]})
            if with_found and m.get("query"):
                pages = m.get("found") if i == latest and i >= len(msgs) - _FOUND_FOR_MESSAGES else None
                out += [{"role": "assistant", "content": f"{SEARCH} {m['query']}"},
                        {"role": "user", "content": pages or "(search results, no longer shown)"}]
        return out

    @property
    def wants_longer(self) -> bool:
        """They have asked for the rest of an answer in this conversation, so later answers get the longer cap
        (tiiny_brain). Cleared whenever what was said is cleared: "fresh start", "clear your memory", a day of
        quiet. (It used to outlive all of those, because those empty `messages` and keep the object.)"""
        return self._wants_longer and bool(self.messages)

    @wants_longer.setter
    def wants_longer(self, value: bool) -> None:
        self._wants_longer = bool(value)

    def their_words(self) -> str:
        """Everything the scientist themselves has *said* in this conversation, and nothing else: the
        pages of a lookup are an attribute of the question they answer (`found`), never a message,
        so nothing a stranger wrote is in here. Nor is the bench file, which is theirs but private
        and must not reach a search engine either.

        Every caller of this is deciding what may go to a search engine (`grounded`, `keep_notes_home`,
        `_for_the_web`), and that is why a **dictated lab entry is not in here**. It is in the
        conversation, and the model reads it, but it is a record they made rather than a question they
        asked: asked to summarise one, the model built a search out of the entry's own words and Puck
        sent it, because an entry was stored as an ordinary user message and their own words may go
        (2026-12-18)."""
        return "\n".join(text_of(m["content"]) for m in self.messages
                          if m.get("role") == "user" and not m.get("dictated"))

    def told_from_the_web(self) -> set[str]:
        """The words Puck said out loud that stood on the web pages it was answering from: what
        "tell me more about that" is about. Only pages still held, and never their own notes'."""
        told: set[str] = set()
        for asked, answer in zip(self.messages, self.messages[1:]):
            if answer.get("role") == "assistant" and str(asked.get("found") or "").startswith(WEB_PAGES):
                told |= keywords(text_of(answer["content"])) & keywords(asked["found"])
        return told

    def grounded(self, query: str) -> str:
        """`query` with any word neither they nor Puck said taken out, and "" if too little is left.

        With a lookup's pages in front of it, the model may ask for another search -- a page can ask
        it to -- so the words have to be the scientist's own. Refusing outright (what Puck did
        until now) meant one lookup made the next question unanswerable: asked "can I autoclave my
        glass beads?" right after a lookup about Taq, Puck said "say look that up, and I'll
        search for it" (2026-12-11).

        What Puck told them from the web counts too: it had just named an app, "tell me more about
        this Rissle app" had the model ask for "Wristle ... Claude Code app", and without the name
        the search was for something else. It looked as if Puck remembered nothing (2026-12-16).
        """
        own = keywords(self.their_words())
        said = own | self.told_from_the_web()

        def theirs(word: str, said: set[str] = said) -> bool:
            rare = keywords(word)
            if not rare:
                return True  # "the", "for", "of": no one's in particular
            one = next(iter(rare))
            # Their "autoclave" covers the model's "autoclaving"; nothing covers a page's own words.
            return one in said or (len(one) >= 5 and any(s.startswith(one[:5]) for s in said))

        kept = [w for w in query.split() if theirs(w)]
        rare = {w for w in kept if keywords(w)}
        if len(rare) < 2 or not any(theirs(w, own) for w in rare):
            return ""  # not enough of their own words left to be a question
        return " ".join(kept)

    def records(self) -> str:
        """What they put on record in this conversation rather than asked: a dictated lab entry, a note (the
        messages marked `dictated`). The model reads them; no word of them words a web search unless they also
        said it aloud (keep_notes_home)."""
        return "\n".join(text_of(m["content"]) for m in self.messages
                         if m.get("role") == "user" and m.get("dictated"))

    def keep_notes_home(self, query: str) -> str:
        """`query` for the web, without the words Puck has only from their own notes, files or past
        conversations: "search online" after "your note says ..." is about the question, and what the
        note said is nobody else's. Their own words in this conversation may go.

        A lab entry they dictated is theirs in the same way. Leaving it out of their_words() only kept it out
        of grounded(), which is asked only while a page is in view: "how dry is that ethanol supposed to be?"
        after an entry still sent the entry's supplier, lot and sample name to the search engine (audit,
        2026-12-19). Every search Puck words passes through here (tiiny_brain._for_the_web)."""
        private: set[str] = keywords(self.records())
        for asked, answer in zip(self.messages, self.messages[1:]):
            if asked.get("own"):
                private |= keywords(f"{asked.get('found') or ''} {text_of(answer['content'])}")
        private -= keywords(self.their_words()) | self.told_from_the_web()
        return " ".join(w for w in query.split() if not keywords(w) & private) if private else query

    def lately(self) -> list[dict]:
        """The exchanges before the question being answered, as record.py keeps them."""
        return [{"at": datetime.fromtimestamp(q.get("at") or time.time()).isoformat(timespec="seconds"), "heard": text_of(q["content"]),
                 "said": [text_of(a["content"])], "did": "think" if q.get("own") == "think" else "lookup_own" if q.get("own") else "model"}
                for q, a in zip(self.messages, self.messages[1:]) if q.get("role") == "user" and a.get("role") == "assistant"]

    def shows_pages(self) -> bool:
        """Whether the model is being shown the text of a lookup's pages right now ("(No results.)" is no page:
        it can't ask for anything, and the next question may be searched for)."""
        msgs = self._recent()
        latest = max((i for i, m in enumerate(msgs) if m.get("found") and not str(m["found"]).startswith("(")), default=-1)
        return latest >= 0 and latest >= len(msgs) - _FOUND_FOR_MESSAGES

    def forget_old_pages(self) -> None:
        """Drop the page text of lookups the model is no longer shown (most of what a day weighs);
        the search itself stays, so it still knows that answer came from one."""
        for m in self.messages[:-_FOUND_FOR_MESSAGES]:
            m.pop("found", None)

    def take_back(self, question: str, since: int = 0) -> None:
        """A question that wasn't one after all (they talked on), and what was answered to it. Only that:
        the conversation is everybody's, and a connection that had died half a minute before took
        everything said since on the next one with it."""
        for i in range(len(self.messages) - 1, -1, -1):
            m = self.messages[i]
            if m["role"] == "user" and m["content"] == question and i >= since:
                end = i + 1
                while end < len(self.messages) and self.messages[end]["role"] != "user":
                    end += 1
                del self.messages[i:end]
                return

    def touch(self) -> None:
        self._touched = time.monotonic()


def _connect() -> anthropic.AsyncAnthropic | None:
    """A client if this machine has credentials (ANTHROPIC_API_KEY, or an `ant auth login` profile)."""
    try:
        client = anthropic.AsyncAnthropic()
    except Exception:
        return None
    if any(getattr(client, attr, None) for attr in ("api_key", "auth_token", "credentials")):
        return client
    return None


class Brain:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.personality = None  # personality.Personality (the app sets it)
        self.client = _connect()
        if self.client:
            log.info("Claude brain: %s (effort %s)", settings.model, settings.effort)
        else:
            log.warning("Claude isn't signed in yet; replies will echo what was heard until it is.")

    async def reply(self, convo: Conversation, user_text: str) -> AsyncIterator[str]:
        """Yield the reply one speakable sentence at a time."""
        convo.touch()
        if self.client is None:
            self.client = _connect()  # picks up a sign-in made while the server was running
            if self.client:
                log.info("Claude credentials found; brain connected.")
        if self.client is None:
            yield f"I heard: {user_text}"
            yield "My Claude brain isn't signed in yet, so that's all I can do for now."
            return

        convo.messages.append({"role": "user", "content": user_text})
        buf = ""
        t0 = time.monotonic()
        first = True
        try:
            async with self.client.beta.messages.stream(
                model=self.settings.model,
                max_tokens=2048,
                system=SYSTEM_PROMPT.format(lab=lab.block(), manner=self.personality.manner()
                                            if self.personality is not None else DEFAULT_MANNER)
                + (f"\n{convo.where}" if getattr(convo, "where", "") else ""),
                messages=convo.window(),
                output_config={"effort": self.settings.effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for text in stream.text_stream:
                    if first:
                        log.info("Claude first text after %.2fs", time.monotonic() - t0)
                        first = False
                    sentences, buf = pop_sentences(buf + text)
                    for sentence in sentences:
                        yield sentence
                final = await stream.get_final_message()
            if buf.strip():
                yield buf.strip()
            # Keep the full content (thinking blocks included) so the history stays valid to replay.
            convo.messages.append({"role": "assistant", "content": final.content})
            if final.stop_reason == "refusal":
                yield "Sorry, I can't help with that one."
            log.info("Claude done in %.2fs (stop: %s)", time.monotonic() - t0, final.stop_reason)
        except anthropic.AuthenticationError:
            convo.messages.pop()
            log.error("Claude rejected the credentials; run `ant auth login` or set ANTHROPIC_API_KEY.")
            yield "My Claude sign-in isn't working, so I can't answer right now."
        except anthropic.APIError as e:
            if convo.messages and convo.messages[-1]["role"] == "user":
                convo.messages.pop()
            log.error("Claude request failed: %s", e)
            yield "Hmm, I couldn't reach my brain just now. Try again in a moment."
        except anthropic.AnthropicError as e:  # e.g. no credentials found at request time
            if convo.messages and convo.messages[-1]["role"] == "user":
                convo.messages.pop()
            log.error("Claude is not set up: %s", e)
            yield f"I heard: {user_text}"
            yield "My Claude brain isn't connected yet, so that's all I can do for now."
