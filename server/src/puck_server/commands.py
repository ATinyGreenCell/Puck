"""Spoken commands Puck carries out itself, never via the language model: timers, stopping, the time.

The model can only talk, so anything that *does* something is recognized here, deterministically,
before a question reaches the model (which would otherwise happily claim to have done it).
Timers run on the puck itself (its self.timer.* tools), so they ring even when this server or the
Wi-Fi is down.

Timers are mission critical, so the parser is strict about what counts as a request: a command
starts with what it asks for ("set a timer...", "cancel the gel timer", "remind me in 10 minutes
to..."), after at most some politeness ("okay Puck, can you please..."). Questions ("when does
the timer end?"), statements ("I set a timer on my phone"), negations ("don't stop the timer")
and talk about other machines' alarms never set or cancel anything.
"""

import contextvars
import functools
import itertools
import re
from dataclasses import dataclass, replace
from datetime import datetime
from zoneinfo import ZoneInfo

from . import bodies, left_over, power, which
from .quickparse import _SMALL, NUMBER_AHEAD, detect, normalize, sane, trimmed

MAX_TIMER_S = 24 * 3600
MAX_LABEL_CHARS = 32
MAX_TASK_CHARS = 48   # (what a timer is for, "to check the gel and stop the print": three lines on the watch)


@dataclass(frozen=True)
class Command:
    # timer_set | timer_ask | timer_cancel | timer_query | timer_change | timer_too_long |
    # timer_extend | timer_multi | timer_clock | stop | time | date | battery | note | note_start | note_go_on | note_add_to | note_leave |
    # note_end | note_read | dictate | training_* | record_noise | todo_* | lookup | lookup_own | think |
    # volume | volume_ask | whisper_on, _off, _ask, _back, _louder (whisper.py) | speech_level | mic_gain | mic_gain_ask | mic_gain_range | mic_calibrate | mic_sample |
    # forget | forget_last | about | reminder_* (reminders.py) | usual_*, entry_checks (usual.py) | entry_* (entries.py) |
    # bug_* (bugs.py) | culture_* (cultures.py) | recipe_* (recipes.py) | update_now, _later (update_words.py) | brain_back, _ask (swap.py) |
    # build_ask, _why, _tell, project_list, _ask (projects.py)
    kind: str
    seconds: int = 0    # timer_set / timer_change / timer_too_long
    label: str = ""     # timer_set / timer_cancel: which timer ("gel"), "" for none
    every: bool = False  # timer_cancel: all of them
    place: str = ""     # time / date: "France" when they asked about somewhere else; reminder_*: "on Friday at nine"; build_tell: what they
    #                     want to do then
    text: str = ""      # note / dictate: what to write; timer_ask: the question to ask; lookup: what to search
    then: "Command | None" = None  # a second command said in the same breath
    level: float = 0    # volume: percent; mic_gain: dB (a change of one step is +1 or -1)
    change: bool = False  # level is how much to change by, not what to set
    called: str = ""    # machine_act: what they call what is put in it ("sample 2"); reminder_set: "to", "that", "about";
    #                     timer_ask: all of what they want to be reminded of, which may turn out to be for another day


# ---- durations -------------------------------------------------------------------------------

_UNIT_S = {"hour": 3600, "hr": 3600, "minute": 60, "min": 60, "second": 1, "sec": 1}
_UNIT = r"(?P<unit>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b"
_FRAC = r"(?:(?:a |one |1 )?(?:half|quarter)|(?:three|3) quarters?)"
# One duration part. The leading \b matters: "acetone second wash" is not "one second".
_PART = re.compile(
    r"\b(?:"
    r"(?P<half>(?:a |one )?half (?:an? |of an? )?)|"                              # half an hour
    r"(?P<quarters>(?:(?P<qn>\d+|an?|one|two|three) )?quarters? (?:of )?(?:an? )?)|"  # 3 quarters of an hour
    r"(?P<num>\d+(?:\.\d+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:-\s*)?(?P<frac1>and " + _FRAC + r" )?"   # 1 and a quarter hours
    r")" + _UNIT +
    r"(?P<frac2> and " + _FRAC + r")?")                                           # an hour and a half
_JOIN = re.compile(r"^(?:\s*,?\s*(?:(?:and|plus)\s+)?)$")
# "a minute thirty", "1 hour 15": a bare number after a unit is the next smaller unit.
# (never 1: "start a 10 minute one" was a timer of 10 minutes and a second)
_TRAIL = re.compile(r"^\s*,?\s*(?:and\s+)?(?P<n>(?!1\b)\d{1,2})(?=\s*(?:$|[,.]|please\b|for\b|to\b|timers?\b|"
                    r"now\b|called\b|named\b|on\b|and\b|then\b|thanks?\b|thank you\b|puck\b|alarm\b|"
                    r"countdown\b|minutes?\b(?!\s+\d)))")
_PREP_BEFORE = re.compile(r"(?:\b(?:for|in|after|from|of)|\btimers?,?|\bcountdown,?|\balarm,?)\s+"
                          r"(?:(?:about|around|exactly|roughly|just|another|an extra|only)\s+)?$")
_TIMER_AFTER = re.compile(r"^\s*(?:-\s*)?(?:long\s+)?(?:timers?|countdowns?|alarms?)\b")


@dataclass(frozen=True)
class _Dur:
    seconds: int
    start: int
    end: int
    kind: str  # "prep" (for/in/after 5 minutes), "timer" (a 5 minute timer), "other" (the 2 hour digest)


def _frac(s: str | None) -> float:
    if not s:
        return 0.0
    if re.search(r"(?:three|3) quarter", s):
        return 0.75
    return 0.25 if "quarter" in s else 0.5


def _part_seconds(m: re.Match) -> float:
    unit = _UNIT_S[re.sub(r"s$", "", m["unit"])]
    if m["half"] is not None:
        return 0.5 * unit
    if m["quarters"] is not None:
        qn = m["qn"]
        n = 1 if qn in (None, "a", "an", "one") else 2 if qn == "two" else 3 if qn == "three" else int(qn)
        return 0.25 * n * unit
    n = 1.0 if m["num"] in ("a", "an", "one") else float(normalize(m["num"]))
    return (n + _frac(m["frac1"]) + _frac(m["frac2"])) * unit


def _durations(text: str) -> list[_Dur]:
    """Every spoken duration in `text` (already cleaned), adjacent parts added up ("1 hour 20
    minutes", "2 minutes and 30 seconds", "a minute thirty"), each classified by how it's used."""
    found: list[_Dur] = []
    parts = [m for m in _PART.finditer(text) if not (m["num"] == "a" and m["unit"] == "second" and
             re.match(r" (?:[\w'-]+ ){0,2}?(?:timer|alarm|countdown|one|reminder)\b", text[m.end():]))]
    i = 0
    while i < len(parts):
        first = parts[i]
        total, start, end = _part_seconds(first), first.start(), first.end()
        smallest = _UNIT_S[re.sub(r"s$", "", first["unit"])]
        j = i + 1
        while j < len(parts) and _JOIN.match(text[end:parts[j].start()]):
            unit = _UNIT_S[re.sub(r"s$", "", parts[j]["unit"])]
            if unit >= smallest and "plus" not in text[end:parts[j].start()]:
                break   # one length goes down: "timers for 5 minutes and 10 minutes" were one of 15 (2026-12-22)
            total += _part_seconds(parts[j])
            smallest = min(unit, smallest)
            end = parts[j].end()
            j += 1
        if smallest > 1 and (tail := _TRAIL.match(text[end:])) and int(tail["n"]) < 60 and \
                (j == len(parts) or end + tail.end("n") <= parts[j].start()):   # (not the number of the next one)
            total += int(tail["n"]) * (smallest // 60)
            end += tail.end()
        if _PREP_BEFORE.search(text[:start]):
            kind = "prep"
        elif _TIMER_AFTER.match(text[end:]):
            kind = "timer"
        else:
            kind = "other"
        found.append(_Dur(int(round(total)), start, end, kind))
        i = j
    return found


def parse_duration(text: str) -> tuple[int, int, int] | None:
    """First spoken duration in `text` (already cleaned): (seconds, start, end), or None."""
    durs = _durations(text)
    if not durs or durs[0].seconds <= 0:
        return None
    return durs[0].seconds, durs[0].start, durs[0].end


def _pick(durs: list[_Dur]) -> tuple[str, _Dur | None]:
    """Which duration a timer request means: the one after for/in/after, else the one naming the
    timer ("a 5 minute timer"), else the only one. ("conflict", None) when they disagree."""
    preps = [d for d in durs if d.kind == "prep"]
    timers = [d for d in durs if d.kind == "timer"]
    if len(durs) > 1 and len({d.seconds for d in durs}) == 1:
        return "ok", (preps or timers or durs)[0]   # the same one, said twice
    if len(preps) == 1:
        if any(t.seconds != preps[0].seconds for t in timers):
            return "conflict", None
        return "ok", preps[0]
    if len(preps) > 1 or len(timers) > 1:
        return "conflict", None
    if timers:
        return "ok", timers[0]
    if len(durs) == 1:
        return "ok", durs[0]
    return ("none", None) if not durs else ("conflict", None)


def say_duration(seconds: int) -> str:
    """90 -> '1 minute 30 seconds', 3600 -> '1 hour'."""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    out = []
    for n, word in ((h, "hour"), (m, "minute"), (s, "second")):
        if n:
            out.append(f"{n} {word}{'' if n == 1 else 's'}")
    return " ".join(out) or "0 seconds"


def duration_label(seconds: int) -> str:
    """The name an unnamed timer gets, so two can be told apart by voice: '5 minute' ("cancel the
    5 minute timer"), '90 second', '2 hour'."""
    if seconds % 3600 == 0:
        return f"{seconds // 3600} hour"
    if seconds % 60 == 0:
        return f"{seconds // 60} minute"
    return f"{seconds} second"


# ---- what was said ---------------------------------------------------------------------------

# A stutter is the same word said twice, not a different one: "White, white flashlight" could not be read
# at all, so it was guessed at, and Puck offered the red one instead (2026-12-17). "Uh" and "um" in the
# middle of a sentence go the way the ones in front of it already did (_LEAD).
# Not "er": that is erbium, and they do ask what elements weigh. Not at the end either, where it is the
# thing being asked about ("say um again").
_FILLER_IN = re.compile(r"(?<=\s)(?:um|uh|erm)\b[\s,]*(?=\S)", re.I)
# Said twice over, but never a number: "nine nine percent" is 99, and collapsing it made it 9, while
# "set brightness to nine nine" became brightness 9 -- a dark screen at a bench (2026-12-17 audit).
# Nor the words that really are said twice, nor "it, it's", where the second is a different word.
_NOT_A_STUTTER = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred "
    "thousand point oh a half quarter had that very so bye night no yes now then more less out up down "
    "long way far much many well right left".split())
_STUTTER = re.compile(r"\b([^\W\d]{1,12})\b[\s,]+\1\b(?![\'\u2019\w])", re.I)
# "how loud's my voice", "how far's the shaker": after "how", an adjective's "'s" can only be an "is" the recognizer
# wrote short. Anywhere else it may be a possessive or a name -- "Long's protocol", "the cold's getting to the plates"
# -- and rewriting those put "cold is done" on a timer they had named "the cold's done" (found in review, 2026-12-25).
_IS_SAID_SHORT = re.compile(r"\bhow (loud|quiet|soft|noisy|bright|dark|dim|fast|slow|far|long|big|small|hot|cold|warm|"
                            r"full|empty|old|new|close|deep|high|low|strong|weak|clear)'s\b", re.I)


# A length of time written in one piece, "one-and-a-half hours", "a two-and-a-half minute timer": with its hyphens in, it was
# read from its last words on, as half an hour and 30 seconds (2026-12-22). Only what is all such words ("half-life" is a
# name), and between two numbers the hyphen stays ("twenty-five", "10-15 minutes").
_OF_TIME = frozenset("and a an of half quarter quarters hour hours hr hrs minute minutes min mins second seconds sec secs".split())
_IN_ONE_PIECE = re.compile(r"(?<![\w.-])[a-z\d.]+(?:-[a-z\d.]+)+(?![\w-])")


def _in_words(m: re.Match) -> str:
    parts = m[0].split("-")
    numbers = [p in _SMALL or p[0].isdigit() for p in parts]
    if not all(n or p in _OF_TIME for n, p in zip(numbers, parts)) or all(numbers):
        return m[0]
    return parts[0] + "".join(("-" if a and b else " ") + p for a, b, p in zip(numbers, numbers[1:], parts[1:]))


# (Some twenty patterns ask for the same sentence, one behind the other. No more of what they said is kept than that.)
@functools.lru_cache(maxsize=8)
def _clean(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = _FILLER_IN.sub("", text)
    for _ in range(5):   # "the, the, the, the, the"
        said_twice = _STUTTER.sub(lambda m: m[1] if m[1].lower() not in _NOT_A_STUTTER else m[0], text)
        if said_twice == text:
            break
        text = said_twice
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    # An adjective owns nothing, so its "'s" is an "is" the recognizer wrote short: "How loud's my voice?" fell
    # through to the model, which answered for Puck (a replay of their own sentences, 2026-12-25). Only these words:
    # a noun's "'s" is a possessive ("the puck's volume"), and taking that apart would break what reads it.
    text = _IS_SAID_SHORT.sub(r"how \1 is", text)
    # (?<!\d): without it \d+ starts again at every digit of a long number, and a recognizer makes those
    # out of noise -- 16,000 digits took 1.1 s here, on the thread that also carries the voice (2026-12-17).
    text = re.sub(r"(?<!\d)(\d+)\s+(?:and\s+)?1/2\b", r"\1.5", text)   # "2 1/2 minutes"
    text = re.sub(r"(?<!\d)(\d+)\s+(?:and\s+)?1/4\b", r"\1.25", text)
    text = re.sub(r"(?<!\d)(\d+)\s+(?:and\s+)?3/4\b", r"\1.75", text)
    text = re.sub(r"(?<![\d/])1/2\s+(?:an?\s+)?(hour|minute)", r"half an \1", text)
    text = re.sub(r"(?<![\d/])([13])/4\s+(?:of\s+)?(?:an?\s+)?(hour|minute)s?\b", r"\1 quarters of an \2", text)
    text = re.sub(r"(?<=\d)\s*%", " percent", text)   # as it's said ("slow down 10%" was not understood)
    text = re.sub(r"\bper cent\b", "percent", text)     # "seventy per cent", as it is often written down
    text = re.sub(r"[^\w\s':.-]", " ", text)   # keep decimals, times, contractions
    # Sentence periods, not decimal points -- nor the one a number begins with: a timer "for .5 hours" was set for 5
    # (2026-12-22).
    text = re.sub(r"(?<=[^\s\d])\.|\.(?!\d)", " ", text)
    text = normalize(_IN_ONE_PIECE.sub(_in_words, text))
    text = re.sub(r"(\d)-(?=[a-z])", r"\1 ", text)  # "10-minute" -> "10 minute"
    return re.sub(r"\s+", " ", text).strip()


# Fillers and politeness before a command: "okay Puck, can you please set a timer..."
_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|alright|all right|so|um|uh|er|erm|oh|yeah|yes|well|puck|please|"
                   r"and|but|just|actually|now|right|then|wait|hmm|sorry)[\s,]+)+")
_INTENT = re.compile(r"^(?:(?:can|could|would|will) you (?:please |just |go ahead and )?|please |go ahead and |"
                     r"let'?s |let us |i (?:need|want|would like) you to |i'?d like you to |"
                     r"i (?:need|want) to |i'?d like to |i would like to )")


# "Hey Puck" said along with the question, the way people talk to the watch (the puck hears the
# wake word itself and streams only what follows). As the speech recognizer actually writes it, from
# 661 wake-word transcripts (2026-12-15): Hey Puck, Hey Buck, Hay Book, Haybook, A buck, A book,
# Hey Park, Yo puck, Puck, Tuck, Apuck, Apak. The timer parser happened to search the whole
# sentence, so "A buck set a timer for ten seconds" worked; most parsers want the request first.
# After "a"/"oh" only Puck and Buck count on their own: "a park near here", "a PAK inhibitor" and
# "oh, park it" are sentences, so the others need a pause or a request right behind them.
_WAKE_CLEAR = r"(?:puck|buck|pug|pak|pock|puk|park)"   # not words anyone starts a request with
_WAKE_END = r"(?![\w'’-])"                              # the whole word: not "Puck's", not "PAK1"
_WAKE_PAUSE = r"(?=\s*[,.!?;:]|\s*$)"
_WAKE_ASK = (r"(?=\s+(?:set|start|stop|cancel|add|note|look|tell|show|turn|remind|what|what's|whats|how|when|"
             r"where|who|can you|could you|please)\b)")
_WAKE_WORDY = r"(?:book|tuck|bok|duck)"                # real words: only with a greeting or a pause
# Heard for "Hey Puck" with nothing after it (2026-12-14, 12-18): "Hey Bug.", "Hey, fuck." Only as
# the whole of what was said, because "hey, bug me about the gel at five" is a sentence.
_WAKE_ONLY_ALONE = r"(?:bug|fuck)"
_WAKE = re.compile(
    r"^\W*(?:"
    # One greeting or two: "Hey yo, Buck, what's..." reached the model whole, which answered "It's
    # Puck, not Buck" before it answered anything (2026-12-18 20:39). "Ayo Puck" is theirs too.
    r"(?:(?:hey|hay|hi|yo|ayo|eh|okay|ok)[\s,]+){1,2}" + _WAKE_CLEAR + _WAKE_END +       # hey puck, hey yo buck
    r"|(?:hey|hay)[\s,]+" + _WAKE_ONLY_ALONE + r"(?=\s*[.!?]*\s*$)" +                    # "Hey Bug." and no more
    r"|(?:a|oh)[\s,]+(?:puck|buck)" + _WAKE_END +                                        # a buck
    r"|(?:a|oh)[\s,]+" + _WAKE_CLEAR + r"(?:" + _WAKE_PAUSE + r"|" + _WAKE_ASK + r")"    # "a park, set..."
    r"|puck" + _WAKE_END +                                                              # "Puck, ..." alone
    r"|buck(?:" + _WAKE_PAUSE + r"|" + _WAKE_ASK + r")"                                 # not "Buck converter"
    r"|(?:hey|hay|hi|yo|eh)[\s,]+" + _WAKE_WORDY + _WAKE_END +                           # hey book / yo tuck
    r"|(?:a|oh)[\s,]+" + _WAKE_WORDY + r"(?=\s*[,.!?;:]|\s*$)"                         # "A book." / "a book,"
    r"|" + _WAKE_WORDY + r"(?=\s*[,.!?;:])"                                             # "Tuck, look up..."
    # "APUC": Cohere's "Hey Puck" (2026-12-21: answered "I'm Puck, not APUC"). Fused only: on its own, "pUC" is
    # a plasmid ("Okay, pUC is ready" lost its first words to this: a review).
    r"|(?:hay|hey|a|uh)(?:book|buck|puck|pak|puk|puc|park|bok)" + _WAKE_END +           # Haybook, Apuck, Apak, APUC
    r")[\s,.!?;:–—-]*", re.I)


def strip_wake(text: str) -> str:
    """What they said without "Hey Puck" (or how it was heard) in front. Only the wake phrase
    alone ("Hey Buck."): "" (the caller decides what a bare call means)."""
    for _ in range(3):   # "Hey Puck... hey Puck, set a timer"
        rest = _WAKE.sub("", text, count=1).strip()
        if rest == text:
            break
        text = rest
    return text.strip()


# What a bare call is, however the recognizer wrote it. The model greets "Hey Puck."; shown "Hey
# Buck." it has a name to put right, and does.
CALLED = "Hey Puck."
# ...except that "Okay, Puck." is more than a call: it turns off a ringing timer, and it is a yes to
# "shall we pick up where we left off?". Spelled right, it must still say okay (found in review,
# 2026-12-19: as "Hey Puck." the timer rang on).
OKAYED = "Okay, Puck."
# (anywhere in it, not only in front: "Hey, okay, Puck." and "Puck. Okay, Puck." are an okay too. Looked for
# only at the start, they were a bare call and the timer rang on: second review)
_AN_OKAY = re.compile(r"\bok(?:ay)?\b", re.I)


def without_the_call(text: str) -> str:
    """What they asked, as every parser and the model should see it: the request without the wake
    phrase in front, or, when the wake phrase is all there was, the call itself spelled right."""
    bare = strip_wake(text)
    if bare or not text.strip():
        return bare
    return OKAYED if _AN_OKAY.search(text) else CALLED


def _strip_lead(t: str) -> str:
    for _ in range(3):
        before = t
        t = _LEAD.sub("", t)
        t = _INTENT.sub("", t)
        if t == before:
            break
    return t.strip()


def _all_said(wording: str) -> str:
    """A wording a fix adds to a pattern (fixes.learned_line), as the whole of what is said, but for the words in front
    of a request and the politeness behind it. Many patterns are looked for anywhere in a sentence, or at its start:
    "give me the power level", taught for the battery, also took "Give me the power level of the laser on the confocal"
    from the model (an audit, 2026-12-22)."""
    return (f"(?:^(?:{_LEAD.pattern[1:]})?(?:{_INTENT.pattern[1:]})?(?:{wording})"
            r"(?:[\s,]+(?:please|puck|now|for me|thanks|thank you))*$)")


_POLITE = r"(?:(?:hey |hi |ok(?:ay)? |alright |so |um |uh |oh |yeah |well |puck,? |please |thanks,? |thank you,? )*)"
_STOP = re.compile(
    r"^" + _POLITE + r"(?:stop(?:[ ,]+stop)*(?: listening| talking| it| whistling)?|go (?:to sleep|back to sleep|away)|"
    r"sleep|never ?mind|forget it|that'?s (?:all|it|everything)(?: for now)?|cancel|nothing|"
    r"(?:good ?)?bye|see you(?: later)?|be quiet|quiet|shut up|hush|dismiss|"
    r"no thanks?(?: you)?|i'?m (?:good|done|fine|all set)|we'?re (?:done|good)|done)"
    r"(?: (?:thanks|thank you|puck|please|now|for now|bye|goodbye))*$")
# Only whole questions about the clock: "what time point should I sample at?" is lab talk.
_WHERE = r"(?P<where>(?: (?:in|at) [a-z][a-z .'-]*?)?)"
_TIME = re.compile(r"^(?:(?:do you know|can you tell me|could you tell me|tell me) )?"
                   r"(?:what(?:'?s| is) the time|what time is it|what time it is|the time|time)" + _WHERE +
                   r"(?: (?:right )?now| please| puck| today| currently| again)*$")
_DATE = re.compile(r"^(?:(?:do you know|can you tell me|could you tell me|tell me) )?"
                   r"(?:what(?:'?s| is) (?:the |today'?s )?date|what day is (?:it|today)|what'?s today|"
                   r"what is today|today'?s date|the date|what(?:'?s| is) the day)" + _WHERE +
                   r"(?: (?:right )?now| please| puck| today| again)*$")

TIME_ZONES = {
    "france": "Europe/Paris", "paris": "Europe/Paris", "germany": "Europe/Berlin",
    "berlin": "Europe/Berlin", "spain": "Europe/Madrid", "madrid": "Europe/Madrid",
    "italy": "Europe/Rome", "rome": "Europe/Rome", "netherlands": "Europe/Amsterdam",
    "amsterdam": "Europe/Amsterdam", "belgium": "Europe/Brussels", "switzerland": "Europe/Zurich",
    "zurich": "Europe/Zurich", "geneva": "Europe/Zurich", "austria": "Europe/Vienna",
    "vienna": "Europe/Vienna", "sweden": "Europe/Stockholm", "stockholm": "Europe/Stockholm",
    "norway": "Europe/Oslo", "denmark": "Europe/Copenhagen", "copenhagen": "Europe/Copenhagen",
    "finland": "Europe/Helsinki", "poland": "Europe/Warsaw", "portugal": "Europe/Lisbon",
    "lisbon": "Europe/Lisbon", "greece": "Europe/Athens", "athens": "Europe/Athens",
    "ireland": "Europe/Dublin", "dublin": "Europe/Dublin", "uk": "Europe/London",
    "the uk": "Europe/London", "england": "Europe/London", "london": "Europe/London",
    "britain": "Europe/London", "scotland": "Europe/London", "romania": "Europe/Bucharest",
    "bucharest": "Europe/Bucharest", "ukraine": "Europe/Kyiv", "russia": "Europe/Moscow",
    "moscow": "Europe/Moscow", "turkey": "Europe/Istanbul", "istanbul": "Europe/Istanbul",
    "israel": "Asia/Jerusalem", "egypt": "Africa/Cairo", "south africa": "Africa/Johannesburg",
    "kenya": "Africa/Nairobi", "nigeria": "Africa/Lagos", "dubai": "Asia/Dubai",
    "india": "Asia/Kolkata", "china": "Asia/Shanghai", "beijing": "Asia/Shanghai",
    "shanghai": "Asia/Shanghai", "hong kong": "Asia/Hong_Kong", "taiwan": "Asia/Taipei",
    "japan": "Asia/Tokyo", "tokyo": "Asia/Tokyo", "korea": "Asia/Seoul",
    "south korea": "Asia/Seoul", "seoul": "Asia/Seoul", "singapore": "Asia/Singapore",
    "thailand": "Asia/Bangkok", "vietnam": "Asia/Ho_Chi_Minh", "indonesia": "Asia/Jakarta",
    "philippines": "Asia/Manila", "australia": "Australia/Sydney", "sydney": "Australia/Sydney",
    "melbourne": "Australia/Melbourne", "perth": "Australia/Perth", "new zealand": "Pacific/Auckland",
    "brazil": "America/Sao_Paulo", "sao paulo": "America/Sao_Paulo", "argentina": "America/Argentina/Buenos_Aires",
    "chile": "America/Santiago", "colombia": "America/Bogota", "peru": "America/Lima",
    "mexico": "America/Mexico_City", "mexico city": "America/Mexico_City", "canada": "America/Toronto",
    "toronto": "America/Toronto", "montreal": "America/Toronto", "vancouver": "America/Vancouver",
    "new york": "America/New_York", "boston": "America/New_York", "washington": "America/New_York",
    "miami": "America/New_York", "chicago": "America/Chicago", "texas": "America/Chicago",
    "houston": "America/Chicago", "denver": "America/Denver", "colorado": "America/Denver",
    "arizona": "America/Phoenix", "phoenix": "America/Phoenix", "california": "America/Los_Angeles",
    "los angeles": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "seattle": "America/Los_Angeles", "hawaii": "Pacific/Honolulu", "alaska": "America/Anchorage",
    "utc": "UTC", "gmt": "UTC",
}

_BATTERY = re.compile(r"\b(?:battery|batteries)\b.*\b(?:level|status|life|left|charge|charged|percent|"
                      r"low|full|ok|okay|doing)\b|\bhow(?:'?s| is| much)\b.*\bbattery\b|"
                      r"\bwhat(?:'?s| is) (?:your|the) battery\b|\bare you (?:charging|plugged in)\b|"
                      r"\bhow long\b.*\b(?:your|the) battery\b.*\blast\b|"
                      # Its own power, never a gel box's: about "you", and not "...do you use for a run".
                      r"\byour (?:power|energy|current) (?:draw|consumption|usage|use)\b|"
                      r"\bhow much (?:power|energy|current|juice) (?:are you|do you|you're|you are) "
                      r"(?:(?:currently|actually|really|right now|now|still) )?"
                      r"(?:use|using|draw|drawing|consume|consuming|pull|pulling|burn|burning)\b"
                      r"(?!\s+(?:for|to|on|in|with|when|at|per)\b)|"
                      r"\bhow long (?:will|can|do|would) you (?:still )?last\b|"
                      r"\bhow long (?:until|till|before) you (?:run out|die|need (?:charging|to be charged|"
                      r"a charge)|go flat|shut down|turn off|power off)\b")

# ---- notebook --------------------------------------------------------------------------------

_ASK = r"(?:(?:hey |hi |ok(?:ay)? |so |um |puck,? |please |can you |could you |would you |will you )*)"
# The marks between "note that" and what to note: not the minus or the point its number begins with (quickparse.trimmed).
_MARK = rf"(?:(?<=\w)-|(?!{NUMBER_AHEAD})[\s:;,.-])"
_NOTE = re.compile(r"^\W*" + _ASK + r"(?P<trigger>note that|"
                   r"(?:make|take) a note(?: that| of(?: (?:it|this|that)(?=\s*[:;,.]))?)?|"
                   r"add (?:a )?note(?: that)?|save (?:a |this )?note(?: that)?|"
                   r"add (?:this )?to (?:my |the )?(?:lab )?notebook|put (?:this )?in (?:my |the )?(?:lab )?notebook|"
                   r"write (?:this |that )down|write down(?: that)?|jot (?:this )?down(?: that)?|note to self|"
                   # ("Record that the gel ran at 120 volts" went to the model; "Record that." only points)
                   r"record that(?=\s+(?!(?:as|in|into|to|for|down|one|last|number|reading|value|sound|noise|please|"
                   r"puck|now|again|too|then)\b)\w)|"
                   rf"lab note|log that|log this|note(?=\s*:))\b{_MARK}*(?P<rest>.*)$", re.I | re.S)
# "For the notebook, the miniprep came out at 312": where it goes, and what. (Not "for the record", which is only said; nor
# what is asked or ordered with it: "For my notes, what's the Tm of this primer?")
_NOTE_FOR = re.compile(r"^\W*" + _ASK + r"(?:(?:and|also|now|this is|this one(?:'?s| is))\b\W*)*for (?:my|the|our)(?: lab)? "
                       rf"(?:notebook|notes|(?:log|note)book)\b\s*[,:;-]{_MARK}*(?P<rest>.+)$", re.I | re.S)
# "Note the gel started at 3", "Log lane 3 is empty": without its "that", as long as it tells something. (Not "Note the
# time", "Log the purified DNA", "Log in first".)
_NOTE_CLAUSE = re.compile(
    r"^\W*" + _ASK + r"(?:note|log)\s+(?P<rest>(?:(?:i|we|he|she|they)(?:'\w+)?\s+\w|"
    r"(?:it|there)(?:'?s|\s+(?:is|was|has|ran|went|came|took))\b|"
    r"(?!(?:in|out|on|off|that|to|down|taking|book|pad)\b)[\w'-]+(?:\s+[\w'-]+){0,6}?(?:"
    r"\s+(?:is|are|was|were|has|have|had|isn't|aren't|wasn't|weren't|ran|went|came|took|got|broke|fell|spun|began)\b|"
    r"\s+\w{2,}ed(?=\W*$|\s+(?:at|in|on|to|for|with|by|from|again|now|already|fine|well|out|up|down|off|after|"
    r"before|over|about|around|and|\d)))).*)$", re.I | re.S)
# These only point at what was just said, and have no words of their own to keep: "Make a note of that" was "Noted.",
# and the notebook said "Of that" (2026-12-22). What it is, the session knows (Session._that).
_POINTED_AT = (r"(?:that|it|(?:that|the|your)(?: last)? (?:answer|number|value|result|amount|figure|part|bit|one|1)|"
               r"what (?:you|i)(?: just)? (?:said|told (?:me|you)))")
_BOOK = r"(?:my|the|our)(?: lab)? (?:notebook|notes?|book|log)"
_ALSO = (r"(?:(?:and|also|now|then|just|yes|yeah|great|good|perfect|cool|nice|oh|wow|hmm|actually|thanks|thank you|"
         r"i (?:want|need) you to|go ahead and|let'?s|let us|i(?:'?d| would) like to|i (?:want|need|have|should|must|"
         r"better)(?: to)?|we (?:should|need to|have to)|you (?:can|should)|maybe) )*")
_IN_THE_END = (r"(?: (?:down|please|puck|(?:right )?now|then|too|as well|for (?:me|us|later|next time|the record|today|"
               r"tomorrow)|real quick|quickly|right away|somewhere|in there|before i forget|"
               rf"if you (?:can|could|would|will|don't mind)|okay|ok|thanks|thank you|in {_BOOK}))*")
_NOTE_THAT = re.compile(
    rf"^{_ASK}{_ALSO}(?:(?:make|take|keep) (?:a )?(?:quick )?note of (?:{_POINTED_AT}|this)|"
    rf"(?:note|log|record|save) {_POINTED_AT}|"
    rf"(?:write|jot|get) {_POINTED_AT} down|(?:write|jot) down {_POINTED_AT}|"
    rf"(?:put|write|save|add|log|record|enter) {_POINTED_AT}(?: down)? (?:in|into|to) {_BOOK}){_IN_THE_END}$")
_REMEMBER_THAT = re.compile(rf"^{_ASK}{_ALSO}remember (?:{_POINTED_AT}|this(?= for )){_IN_THE_END}$")
# ...but what to note may be about to come: an entry is opened for it, as ever.
_NOT_YET_SAID = re.compile(rf"^{_ASK}(?:note that|log that|(?:write|jot) down that)$")
POINTS = {"note_that": "note", "remember_that": "remember"}
# "Write that down, it's important", "... I'll need it tomorrow", "... so I don't forget": why, and nothing to write.
_THEN_WHY = re.compile(r"[.,;!?]+\s+|\s+(?=(?:so|because|since|before|in case)\b)", re.I)
_WHY = frozenset("""it it's that that's this is was i i'll i'm i'd we we'll we're be will would may might can could want
    need use forget forgot remember lose always never keep have so because since before in case and or if okay ok all
    right alright please thanks thank you great good perfect cool nice sure really very quite pretty important useful
    helpful handy interesting later soon again tomorrow tonight today next time week for the now then don't won't too
    also just me us""".split())


def parse_pointing(text: str) -> Command | None:
    """"Make a note of that, please", "remember that for next time": what was just said, whatever it was."""
    for m in itertools.islice(_THEN_WHY.finditer(text), 4):
        head = _clean(text[:m.start()])
        kind = "note_that" if _NOTE_THAT.match(head) else "remember_that" if _REMEMBER_THAT.match(head) else ""
        why = _clean(text[m.end():]) if kind else ""
        # (words of their own: "Note that, because of the heat, the gel ran fast", "... before I forget: the hood ...")
        their_own = re.search(r"\b(?:note|log|down|remember) that$", head) or re.search(r":(?!\d)", text[m.end():])
        if kind and (_WHY.issuperset(why.split()) or
                     not their_own and re.match(r"(?:so|because|since|before|in case)\b", why)):
            return Command(kind)
    asked = text.rstrip().endswith("?")
    if asked and not re.match(r"\W*(?:\w+\W+){0,2}(?:(?:can|could|would|will) you|make|take|keep)\b", text, re.I):
        return None   # ("Remember that one?", "Note that?")
    t = _clean(text)
    if _NOTE_THAT.match(t) and (asked or not _NOT_YET_SAID.match(t)):
        return Command("note_that")
    return Command("remember_that") if _REMEMBER_THAT.match(t) else None


# Puck can't take a note out again: it says so, and where it can be done.
_NOTE_OUT = re.compile(
    rf"^{_ASK}(?:delete|remove|erase|scratch|discard|get rid of|take(?= .+ out)) (?:all (?:of )?)?(?:my|the|that|this|"
    rf"your) "
    r"(?:very )?(?:last |latest |previous |newest )?(?:lab |notebook )?(?:notes?|entry|entries)"
    r"(?: (?:i|you|we)(?: have)?(?: just)? (?:made|took|taken|wrote|written|saved|added))?(?: about .+)?"
    rf"(?: (?:out(?: of)?|from|in)(?: {_BOOK})?)?(?: (?:again|please|puck|now))*$")
# "write down the steps for a miniprep" asks for content: it isn't a note.
_CONTENT_REQUEST = re.compile(r"^(?:the |a |an |some |all the )?(?:steps|recipe|protocol|instructions|procedure|"
                              r"list|method|way|how|what|ingredients|directions|formula)\b", re.I)
_ENTRY_OBJECT = (r"(?:(?:lab |notebook )?(?:entry|notes?|notebook entry|lab entry)\b(?! of (?:the |my )?(?:time|date)\b)|"
                 r"(?:lab |notebook )log\b|log$)")
# "Let's try recording a, a lab entry as a bit of a catch up for this week" went to the model, which told them to
# say "note that" (2026-12-17).
_NOTE_START = re.compile(r"^" + _ASK + r"(?:let'?s |let me |i want to |i'?d like to |i need to |can we |could we |shall we )?"
                         r"(?:(?:try to |try and |go ahead and )?(?:(?:start|begin|try) (?:recording|writing|taking|making|doing|"
                         r"starting|dictating|with)|start|begin|open(?! (?:the|my|our) (?!new ))|new|record|take|make|"
                         r"(?:write|dictate|do|log)(?= (?:an? )*"
                         r"(?:new |quick |short )?(?:lab|notebook) ))) (?:(?:an?|the|my|another) )*(?:new |quick |short )*" + _ENTRY_OBJECT)
# "Open the notes from yesterday" is asked by somebody who wants to hear them: it opened a new entry, and what they
# asked next was silently taken down (2026-12-22). Only a new one, "open a lab entry", is written.
_NOTE_OPEN = re.compile(r"^" + _ASK + r"(?:let'?s |i want to |i'?d like to |can we |could we )?open(?: up)? "
                        r"(?:the|my|our) (?:(?:last|latest|lab|notebook) )*(?:entry|entries|notes?|log(?= from |$))\b"
                        r"(?P<which>.*)$")
# The same in what was really said, commas, stutters and all: what comes after it is the entry's first sentence.
_ENTRY_SAID = re.compile(r"^.*?\b(?:lab |notebook )?(?:notebook entry|lab entry|entry|notes?|log)\b" + _MARK + "*", re.I | re.S)
# More for a note that is already saved, said in one breath: "add to the note that the pH came out at 5.9". Puck used
# to answer that it couldn't edit notes, only save new ones, and the thought was lost (2026-12-24). Said bare, with
# nothing to add, it is _NOTE_GO_ON's: that reopens the dictation and reads back where they were.
_NOTE_ADD_TO = re.compile(r"^\W*" + _ASK + r"(?:also )?(?:add|append|put|tack)\s+(?:(?:this|that|the following|in)\s+)?"
                          r"(?:on)?to\s+(?:the|my|our|that|this)\s+(?:very\s+)?(?:(?:last|latest|previous|same|current)\s+)?"
                          r"(?:lab\s+|notebook\s+)?(?:notebook entry|lab entry|note|entry)\b"
                          rf"(?:{_MARK}*(?:that|saying|and say|and add)\b)?{_MARK}*(?P<rest>.*)$", re.I | re.S)
# ...and the other way round: "add that the pH came out at 5.9 to my last note".
_ADD_TO_NOTE_AFTER = re.compile(r"^\W*" + _ASK + r"(?:also )?(?:add|append|put|tack)\s+(?:that\s+)?(?P<rest>.+?)\s+"
                                r"(?:on)?to\s+(?:the|my|our|that|this)\s+(?:very\s+)?(?:(?:last|latest|previous|same|current)\s+)?"
                                r"(?:lab\s+|notebook\s+)?(?:notebook entry|lab entry|note|entry)\b\W*$", re.I | re.S)
# "add more to my note" asks to go on with it, and is no note of the word "more".
_NOTHING_TO_ADD = re.compile(r"^(?:some\s+)?(?:more|it|this|that|them|those|stuff|something)$", re.I)
# ...and what follows the noun may say WHICH note they mean, which Puck cannot honour -- it only ever adds to the
# last. Taken as the words to write, "Add that to the notebook entry from yesterday." put "From yesterday" into
# today's entry as though it were lab data (2026-12-25). _NOTE_OPEN reads the same tail as "which one".
_WHICH_NOTE = re.compile(r"^(?:from|of|for|in)\s+(?:yesterday|today|this (?:morning|afternoon|evening)|last \w+|"
                         r"earlier|before|the \w+day|\w+day|the \d{1,2}(?:st|nd|rd|th)?)\b", re.I)
# An entry that was cut off (a call, the crown), or the last one: "go on with the lab note".
_NOTE_GO_ON = re.compile(r"^" + _ASK + r"(?:let'?s |let me |i want to |i'?d like to |i need to |can we |could we |shall we )?"
                         r"(?:(?:continue|resume|reopen|finish|go on|carry on|keep going|go back|get back|pick up|pick back up)"
                         r"(?: (?:with|to|on|in|recording|writing|dictating|doing))* (?:(?:the|my|that|this|our|last|previous|same) )*"
                         r"(?:lab |notebook )?(?:entry|notes?|dictation|notebook entry|lab entry)|"
                         r"pick (?:it |that )?(?:back )?up where (?:we|i) left off (?:on|with|in) (?:the |my |that )?(?:last )?(?:lab |notebook )?"
                         r"(?:entry|notes?)|pick (?:the |my |that )?(?:lab |notebook )?(?:entry|note) (?:back )?up|add (?:some )?(?:more )?to (?:the|my|that) (?:last|previous|same) (?:lab |notebook )?(?:entry|note))"
                         r"(?: (?:now|please|puck|again|from (?:before|earlier|today)|where (?:we|i) left off))*$")
# ...and after one was cut off, also without saying of what.
_LEFT_OFF = re.compile(r"^" + _ASK + r"(?:let'?s |let me |i want to |we can |can we |shall we )?(?:pick (?:it |that )?(?:back )?up(?: from)? where (?:we|i) "
                       r"(?:left|were|stopped)(?: off)?|(?:continue|resume|carry on|go on|keep going|go ahead)(?: (?:from )?where (?:we|i) "
                       r"(?:left|were|stopped)(?: off)?)?|where (?:were we|was i))(?: (?:now|please|puck))*$")
# Ends a dictated entry when it's all that was said ("and entry" is how "end entry" is often heard).
_WHICH_ENTRY = r"(?: the| my| this| that)?(?: (?:lab|test|notebook|new|first|second|last|whole|current|voice))*"
_END_ENTRY = (rf"(?:end|and|finish|close|save|stop|done with|end of){_WHICH_ENTRY} (?:entry|notes?|dictation|recording)|"
              rf"(?:end|finish|close|save|stop)(?: [a-z]+){{0,2}} entry|(?:that'?s |this is )?the end of{_WHICH_ENTRY} (?:entry|note|dictation)|"
              r"stop (?:listening|recording|writing|taking notes|dictation|dictating)|done (?:dictating|writing)")
_END_BARE = (r"(?:i'?m|we'?re|all) done|done|finished|that'?s (?:it|all|the end)|"
             r"that is (?:it|all)|end it|end|stop|save|finish|close|cancel|never ?mind")
_NOTE_END, _NOTE_END_SURE = (re.compile(
    r"^(?:(?:um|uh|okay|ok|so|and|puck|well)[\s,]+)*(?:" + phrase + r")(?: (?:now|please|puck|thanks|thank you|for the entry))*$")
    for phrase in (_END_ENTRY + "|" + _END_BARE, _END_ENTRY))
# ...and at the end of a longer dictated sentence, only unmistakable ones.
_NOTE_END_TAIL = re.compile(rf"[\s,.;:-]+(?:end(?: of)?{_WHICH_ENTRY} (?:entry|note|dictation)|stop dictating|"
                            rf"that'?s the end of{_WHICH_ENTRY} entry)(?: (?:now|please|puck|thanks|thank you))*"
                            r"[\s.!]*$", re.I)
# "The map goes at the end of this note" doesn't end it.
_GOES_ON = re.compile(r"\b(?:the|an?|at|by|to|till|until|near|before|after|for|in|on|of|this|that|my|week|month|year|day)$", re.I)
_NOTE_READ = re.compile(r"\b(?:read|what(?:'?s| is| was))\b.*\b(?:last|latest|previous|most recent) "
                        r"(?:note|entry|notebook entry|lab entry)\b|\bread (?:me )?(?:back )?(?:my |the )?"
                        r"(?:last |latest )?(?:note|entry)\b")

# The lines Puck put on top of it (entries.py): "Read me the short version of my last note.", "Summarize my last entry."
_LAST_ENTRY = r"(?:my |the |that )?(?:last |latest |most recent )?(?:lab |notebook )?(?:note|entry)"
_NOTE_SHORT = re.compile(rf"\b(?:short|shorter|tidy|tidied(?: up)?|clean) version (?:of|on|for) {_LAST_ENTRY}\b|"
                         rf"^(?:{_ASK})?(?:summari[sz]e|sum up|recap|(?:give|read|tell) me (?:a |the )?(?:summary|gist|short form) of) "
                         r"(?:my |the |that )?(?:last|latest|most recent) (?:lab |notebook )?(?:note|entry)$")

# Training mode and noise capture change what the mic is used for: only explicit requests, at the
# start of what was said ("I have a training session at 3" is not one).
_TRAINING = re.compile(r"^(?:(?:start|enter|begin|turn on|switch to|go (?:in)?to|open|activate) (?:the )?)?"
                       r"(?:training mode|train(?:ing)? mode)\b|^(?:start|begin) (?:a )?training(?: session)?$")
_ENROLL = re.compile(r"^(?:learn|train on|train|record|enroll|teach yourself|memorize) (?:my |the )?wake ?words?\b|"
                     r"^wake ?word training\b")
# The wrist, started by name ("Let's calibrate the wrist snap" got "I can't calibrate hardware" from the model:
# calibrating it is what this training is). "Wrist flick" alone only ever switched a session that was already open,
# so said cold it went to the model and got chat back -- which is what happened when a user
# asked for it. What you want to do is a thing you can say.
_ENROLL_FLICK = re.compile(
    r"^(?:(?:let'?s |lets |can we |please )?(?:do|start|begin|run) (?:the |a |some )?)?"
    r"(?:learn|train on|train|record|study|watch|judge|check|calibrate|recalibrate|tune) (?:my |the )?wrist(?: flicks?| snaps?)?\b"
    r"|^(?:learn|train on|train|record|study|watch|judge|check|calibrate|recalibrate|tune) (?:my |the )?(?:flicks?|snaps?)\b"
    r"|^wrist(?: flick| snap)? training\b"
    r"|^(?:flick|wrist flick|wrist snap) training\b"
    r"|^(?:(?:let'?s |lets |can we |please )?(?:do|start|begin|run) (?:the |a |some )?)"
    r"(?:wrist(?: flicks?| snaps?)?|flicks?|snaps?)\b"
    # The compound on its own, which is what they actually said. Not a bare "wrist" or "flick": one is
    # a part of the body and the other turns the torch on.
    r"|^wrist[ -](?:flicks?|snaps?)$", re.I)
_NOISE = re.compile(r"^record (?:some |the |a minute of (?:the )?)?(?:background |room |ambient |hood |fan |bench )?"
                    r"(?:noise|sound)(?: of (?:the |my |this )?[\w -]{1,30}?)?"
                    r"(?: (?:now|please|for (?:a )?(?:minute|while|training)))*$")
_TRAINING_END = re.compile(r"^(?:(?:i'?m|we'?re|all) done|done|finished|that'?s (?:it|all|enough)|exit|quit|stop|"
                           r"cancel|never ?mind|end|leave|turn off|switch off|close)"
                           r"(?: (?:the )?training(?: mode)?)?(?: (?:now|please|puck|thanks|thank you))*$|"
                           r"\b(?:exit|leave|stop|end|quit|finish|turn off|switch off|close) (?:the )?training\b")


def parse_training(text: str) -> Command | None:
    """In training mode: a short 'wake word' / 'not the wake word' / 'noise' / 'lab words' picks
    what to record; 'done' ends it. Anything else is a recording (returns None)."""
    t = _clean(text)
    if _TRAINING_END.search(_strip_lead(t)):
        return Command("training_end")
    if len(t.split()) > 5:  # a sentence: that's a recording, not an instruction
        return None
    if re.search(r"\b(?:wrist )?(?:flicks?|snaps?)\b|\bwrist\b", t, re.I):
        return Command("training_switch", text="flick")
    if re.search(r"\bnot (?:the |a )?wake ?words?\b|\bnegatives?\b|\bother (?:words|phrases|things)\b|"
                 r"\bsound ?alikes?\b|\bfalse (?:wakes?|alarms?)\b", t):
        return Command("training_switch", text="not_wake_word")
    if re.search(r"\bwake ?words?\b", t):
        return Command("training_switch", text="wake_word")
    if re.search(r"\b(?:background|room|hood|ambient|fan)?\s*noise\b|^background$", t):
        return Command("training_switch", text="noise")
    if re.search(r"\blab words?\b|\bvocabulary\b|\breading\b|\bwords\b|\bterms\b", t):
        return Command("training_switch", text="speech")
    if re.search(r"\b(?:what can|options|menu|help)\b", t):
        return Command("training_switch", text="menu")
    return None


def is_dictation_end(text: str, unfinished: bool = False) -> bool:
    """While Puck is writing down a lab entry: 'end entry', 'done', 'that's it' end it. `unfinished`: what came
    before stopped in the middle of a sentence ("...and the digest is", a pause, "done"): then only an
    unmistakable one does."""
    return bool((_NOTE_END_SURE if unfinished else _NOTE_END).match(_clean(text)))


def split_dictation_end(text: str) -> tuple[str, bool]:
    """'The gel ran at 120 volts, end entry.' -> ('The gel ran at 120 volts', True)."""
    m = _NOTE_END_TAIL.search(text)
    if not m:
        return text, False
    said, between = trimmed(text[:m.start()], " ,;:-"), re.match(r"[\s,.;:-]+", m[0])[0]
    if not between.strip() and _GOES_ON.search(said):
        return text, False
    return said + ("." if "." in between else ""), True


def split_sentence_end(sentence: str) -> tuple[str, bool]:
    """The same for one sentence out of several, which may be nothing else: "End entry. Set a timer for ten minutes."
    (Not "Stop recording." in the middle of something: that may be the instrument's.)"""
    if _NOTE_END_TAIL.fullmatch(" " + sentence) or is_dictation_end(sentence, True) and "entry" in sentence.lower():
        return "", True
    return split_dictation_end(sentence)


def is_left_off(text: str) -> bool:
    """"Where were we?", "continue", "let's pick up where we left off": of a lab entry, if that was the last thing."""
    return bool(_LEFT_OFF.match(_clean(text)))


# For good, in Puck's own memory (memory.py); "note that" is the lab notebook. Not "remember to..." (a
# reminder) nor "do you remember...", and "forget that, what time is it" only drops what was said.
_REMEMBER = re.compile(r"^\W*" + _ASK + r"(?:always |also )?remember(?:\s+(?:that|this)\b|(?=\W+(?:i|my|we|our)\b)|"
                       r"\s*:|(?=\s+(?:the|all|every|there|it)\s+(?:[\w'-]+\s+){0,8}?(?:is|are|isn't|aren't|has|have|"
                       r"goes?|needs?|belongs?|lives?|stays?|must|can't|cannot|should|shouldn't|will|won't)\s+\w))"
                       + _MARK + r"*(?P<rest>.*)$", re.I | re.S)
_UNREMEMBER = re.compile(r"^\W*" + _ASK + r"(?:forget|don't remember|do not remember|stop remembering) (?:that|about|the (?:fact|bit|thing|part) (?:that|about)|"
                         rf"what (?:you know|you remember|i (?:said|told you)) about)\s+(?!and\b)(?P<rest>(?:\w|{NUMBER_AHEAD}).*)$", re.I | re.S)
_REMEMBERS = re.compile(r"what (?:do|did|have|else do) you (?:actually |really )?(?:remember|know|learn(?:ed|t)?|remembered) about (?:me|us|my work|our work|my lab|our lab)"
                        r"(?: so far)?|what(?:'?s| is) in your (?:long[ -]term )?memory|what(?:'?s| is) in your long[ -]term memory|"
                        r"what do you remember(?: long[ -]term)?|read (?:me )?your (?:long[ -]term )?memory")


def parse_memory(text: str) -> Command | None:
    """"Remember that my lettuce is in tray four" / "forget that ..." / "what do you remember about me?"."""
    text = text.strip().replace("’", "'")
    if _REMEMBERS.fullmatch(_strip_lead(_clean(text)).strip()):
        return Command("remembered")
    m = _REMEMBER.match(text)
    if m:
        rest = trimmed(m["rest"], " .,:;-")
        if re.match(r"\W*(?:can|could|would|will) you\b", text, re.I):
            rest = rest.rstrip("?").rstrip()
        elif text.endswith("?"):
            return None  # "remember that paper?"
        if len(rest.split()) < 2 or re.match(r"(?:when|how|what|(?:the |one )?time (?:we|i|you|when|that))\b", rest, re.I):
            return None  # "remember that." / "remember that time we..."
        return Command("remember", text=rest[0].upper() + rest[1:])
    m = _UNREMEMBER.match(text)
    if m and not text.endswith("?") and not re.match(r"(?:it|that|this|them|what i (?:just )?said)\W*$", m["rest"], re.I):
        return Command("unremember", text=trimmed(m["rest"], " .,:;-"))
    return None


# "Record that gel.", "log that run": something on the bench, and nothing about it. The notebook said "Gel"
# (2026-12-22).
_A_THING = re.compile(r"(?:[\w'-]+ ){0,2}(?:gel|blot|run|conversation|call|talk|meeting|lecture|seminar|interview|"
                      r"video|movie|clip|audio|song|music|picture|photo|image|screen|sequence|spectrum|curve|trace|"
                      r"plate|tube|sample|experiment|session|message|memo|value|result|reading|measurement|data|"
                      r"weight|temperature|time|sound|voice|noise)s?|[a-z]+", re.I)
# "Take a note please, the gel ran at 120 volts."
_PLEASE_FIRST = re.compile(r"^[\s,.:;-]*(?:(?:please|puck)\b[\s,.:;-]*|for me\s*[,.:;-]+\s*)+(?=\S)", re.I)


def parse_note(text: str) -> Command | None:
    """'note that the gel ran at 120 volts' -> note (the original wording, case kept)."""
    if (that := parse_pointing(text)) is not None:
        return that
    if _NOTE_OUT.match(_clean(text)):
        return Command("note_delete")
    m = _NOTE.match(text.strip())
    if m:
        # (not of "note that please is a word")
        rest = m["rest"] if m["trigger"].lower().endswith(("that", "self")) else _PLEASE_FIRST.sub("", m["rest"])
        rest = trimmed(rest, " .,:;-")
        polite = re.match(r"\W*(?:can|could|would|will) you\b", text, re.I)
        if polite:
            rest = rest.rstrip("?").rstrip()  # the request's question mark, not the note's
        if not re.search(r"[A-Za-z0-9]", rest):
            # "Note that?" was a question (or a mishearing), not an empty note
            return None if "?" in rest or text.strip().endswith("?") else Command("note_start")
        trigger = m["trigger"].lower()
        if trigger in ("record that", "log that", "log this") and ":" not in text and _A_THING.fullmatch(rest):
            return None
        if trigger.startswith(("write down", "jot")) and "that" not in trigger and ":" not in text and \
                (_CONTENT_REQUEST.match(rest) or text.strip().endswith("?")):
            return None  # "write down the recipe for LB": they want the recipe
        return Command("note", text=rest[0].upper() + rest[1:])
    t = _clean(text)
    asking = _QUESTION.match(t) and not _POLITE_ASK.match(t)  # "how do I record...?" is advice
    s = _strip_lead(t)
    if not asking and _TRAINING.match(s):
        return Command("training_start")
    if not asking and _ENROLL.match(s):
        return Command("training_start", text="wake_word")
    if not asking and _ENROLL_FLICK.match(s):
        return Command("training_start", text="flick")
    if not asking and _NOISE.match(s):
        return Command("record_noise")
    if _NOTE_GO_ON.match(t):
        return Command("note_go_on")
    for pattern in (_NOTE_ADD_TO, _ADD_TO_NOTE_AFTER):
        if (m := pattern.match(text.strip())) is not None:
            more = trimmed(m["rest"], " .,:;-")
            if re.match(r"\W*(?:can|could|would|will|may)\s+(?:you|i|we)\b", text, re.I):
                more = trimmed(more.rstrip("?").rstrip(), " .,:;-")   # the request's question mark, not the note's
            if not re.search(r"[A-Za-z0-9]", more):
                return Command("note_go_on")        # nothing to add: reopen it and read back where they were
            if _NOTHING_TO_ADD.fullmatch(more):
                return Command("note_go_on")
            if _WHICH_NOTE.match(more):
                return None                         # they say which note: not one Puck can pick, so not its command
            return Command("note_add_to", text=more[0].upper() + more[1:])
    if (m := _NOTE_OPEN.match(t)) is not None:
        which = _POLITE_END.sub("", m["which"]).strip()     # "... from yesterday": looked for among all of them
        return Command("lookup_own", text=text.strip()) if which else Command("note_read")
    if _NOTE_START.match(t):
        # "Start a lab entry, the gel ran at 120 volts": that's its first sentence
        first = _ENTRY_SAID.sub("", text.strip(), count=1).strip()
        if not re.search(r"[A-Za-z0-9]", first):
            return Command("note_start")
        return Command("note_start", text=first[0].upper() + first[1:])
    if _NOTE_SHORT.search(t):
        return Command("note_read", label="short")
    if _NOTE_READ.search(t):
        return Command("note_read")
    if (m := _NOTE_CLAUSE.match(text.strip())) is not None and not text.rstrip().endswith("?"):
        rest = trimmed(m["rest"], " .,:;-")
        return Command("note", text=rest[0].upper() + rest[1:])
    if (m := _NOTE_FOR.match(text.strip())) is not None and not text.rstrip().endswith("?"):
        rest = trimmed(m["rest"], " .,:;-")
        if (cmd := parse(rest)) is not None:
            return cmd if cmd.kind.startswith("note") else None   # ("For my notebook, note that lane 3 was empty.")
        if re.search(r"[A-Za-z0-9]", rest) and not _QUESTION.match(_clean(rest)):
            return Command("note", text=rest[0].upper() + rest[1:])
    return None


# ---- timers ----------------------------------------------------------------------------------

_TIMER_WORD = re.compile(r"\btimers?\b|\balarms?\b|\bcountdowns?\b")
_TIMER_NOUN = r"(?:timers?|alarms?|countdowns?|reminders?)"
# A question about timing ("how long should I set it for?"), not a request: unless they're asking
# politely for one ("can you set a timer...").
_QUESTION = re.compile(r"^(?:how|should|do|does|did|what|why|when|which|is|are|was|were)\b")
_POLITE_ASK = re.compile(r"^(?:can|could|would|will) you\b|^please\b")
# After politeness is stripped ("can you" is gone): what's left starting like this is a question.
_QUESTION_START = re.compile(r"^(?:how|should|do(?! (?:a|an|another)\b)|does|did|what|why|when|which|is|are|was|"
                             r"were|will|would|could|can|has|have|if|whether|who|where|isn'?t|aren'?t|"
                             r"doesn'?t|didn'?t|hasn'?t)\b")
_NEGATED = re.compile(r"^(?:[\w']+ ){0,3}?(?:don'?t|do not|dont|didn'?t|did not|won'?t|will not|never(?! ?mind)|"
                      r"no need to|not)\b")
_ADVICE = re.compile(r"\b(?:should|recommend\w*|typical(?:ly)?|usually|best|ideal|need to|have to|supposed to|"
                     r"how long do (?:i|you|we)|how long does (?:it|the \w+) take)\b")
_QUERY = re.compile(
    r"\bhow (?:much|long|many \w+)\b.*\b(?:left|remaining|to go|until|till|before)\b|"
    r"\b(?:time|timers?) (?:left|remaining)\b|\bwhat timers\b|\bany timers\b|\btimers? status\b|"
    r"\b(?:check|status of|list) (?:the |my |on (?:the |my )?)?(?:[\w'-]+ )?timers?\b|"
    r"\bhow(?:'?s| is| are) (?:the |my )?(?:[\w'-]+ )?timers?\b|"
    r"\b(?:when|what time) (?:does|will|is|did) (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm|countdown)\b|"
    r"\b(?:is|are) (?:the |my )?(?:[\w'-]+ )?(?:timers?|alarms?) (?:still )?(?:running|going|on|done|finished|set|"
    r"ringing|up)\b|"
    r"\b(?:did|has|have) (?:the |my )?(?:[\w'-]+ )?(?:timers?|alarms?) (?:end|ended|finish|finished|go off|gone off|"
    r"ring|rung|run out|stop|stopped|started|start)\b|"
    r"\bwhat'?s (?:left )?on (?:the |my )?(?:[\w'-]+ )?timer\b|\bhow long did i set\b|"
    r"\bwhy did (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm)\b|\bwhat (?:timers? )?(?:is|are) (?:running|set)\b")
_FILLER_LABEL = re.compile(r"^(?:the|my|a|an|our|this|that|your)\s+")
_NOT_LABEL = {"", "me", "it", "now", "please", "a timer", "timer", "the timer", "you", "us", "alarm",
              "the alarm", "one", "new", "new one", "another", "another one"}
# Words that describe a timer without naming it: "cancel the stupid timer" means the timer.
_VAGUE = {"stupid", "damn", "annoying", "running", "current", "active", "last", "latest", "first", "new", "old",
          "other", "ringing", "existing", "only", "one", "this", "that", "loud", "beeping"}
_LABEL_STOP_WORDS = r"(?:a|an|the|my|our|and|set|start|then|to|for|is|was|on|in|of|with|it|that|this)"
# ("Twenty minute timer for the gel because the last one ran off the end": "gel because the last 1")
_FOR_A_REASON = re.compile(r"(?<![\s,])[\s,]++(?:because|'cause|since (?:it|the|my|i|we|he|she|they)|as (?:it|i|we|he|she|they))\b.*$")


def _label(raw: str, most: int = MAX_LABEL_CHARS) -> str:
    label = _FILLER_LABEL.sub("", " ".join((_FOR_A_REASON.sub("", raw) if most == MAX_LABEL_CHARS else raw).split()).strip(" ,.-'"))
    label = re.sub(r"\s+(?:please|now|for me|puck|thanks|thank you)$", "", label).strip()
    if label in _NOT_LABEL or re.fullmatch(r"(?:[\d.\s]|and\b)+|(?:on|in|for|of|with|to)(?:\s+(?:the|my|our|an?|it|that|this))?", label):
        return ""   # ("I'd like 18 minutes on the timer.": that was "on the")
    if all(w in _VAGUE for w in label.split()):
        return ""
    # (all of it where it fits: "Remind me in ten minutes to check the gel and stop the print." was "check the gel and stop", a
    # review, 2027-01-01. Of more than that, what comes before its last "and")
    if len(label) > most:
        label = " ".join(label.split()[:5])[:most] if most == MAX_LABEL_CHARS else label[:most + 1].rpartition(" ")[0]
        if most > MAX_LABEL_CHARS and (m := re.match(r"(.{12,}?) (?:and|or|then|but|so|before|after|when|if|until)\b(?!.* (?:and|then)\b)", label)):
            label = m[1]
        label = re.sub(r"(?: (?:and|or|then|when|if|to|the|a|an|my|our|of|for|in|on|at|from|with))+$", "", label)
    return label.strip()


def _strip_durations(label: str) -> str:
    return re.sub(r"\s+", " ", _PART.sub(" ", label)).strip()


def _canonical_label(label: str) -> str:
    """A label that is only a duration ("5 minute", "five minute", "half hour") is the name an
    unnamed timer got (duration_label), so "cancel the 5 minute timer" finds it."""
    durs = _durations(label)
    if len(durs) == 1 and not _strip_durations(label).replace("long", "").strip():
        return duration_label(durs[0].seconds)
    return label


def timer_name(said: str) -> str:
    """What a timer is called that they name so ("the five minute one", "to flip the gel")."""
    return _canonical_label(_label(_clean(said)))


def _label_before_timer(text: str) -> str:
    """'set a gel timer...' -> 'gel'; 'start the PCR and set a timer' -> '' (nearest article)."""
    word = r"(?:(?!" + _LABEL_STOP_WORDS + r"\b)[\w'.-]+\s+)"
    m = re.search(rf"\b(?:a|an|the|my|our|this|that)\s+(?P<l>{word}{{0,4}}?(?:{word}and\s+{word}{{1,3}}?)?)"   # (wash and stain)
                  r"(?:timer|alarm|countdown)\b", text)
    if not m:
        return ""
    return _label(_strip_durations(m["l"]))


# "Remind me to check the gel in ten minutes and wash the membrane.": of both (not "... and then we'll see")
_AND_TO = re.compile(r",?(?: and| then)+ (?!(?:how|what|why|when|where|who|which|whether|if|is|are|was|were|do|does|did|can|could|will|would|"
                     r"should|has|have|i|we|you|he|she|it|they|i'm|we're|it's|that's|there|there's|here|let|let's|the|a|an|my|our|your|his|her|"
                     r"their|this|that|these|those|no|not|again|also|every|each|in|at|on|by|for|before|after|maybe|so|or|please|thanks|"
                     r"remind|tell|then|\d\S*|\w+ed)\b)[a-z]+ [^.!?]*", re.I)


def _timer_label(text: str, start: int, end: int) -> str:
    """Name for a timer: 'for the gel', 'called PCR', 'to check the plates', or 'a gel timer'."""
    before, after = text[:start], text[end:]
    for pattern, most in ((r"^\s*(?:timer\s+|alarm\s+)?(?:called|named|labell?ed|for)\s+(?P<l>.+)$", MAX_LABEL_CHARS),  # ...5 min for the gel
                          (r"^\s*(?:,\s*)?to\s+(?P<l>.+)$", MAX_TASK_CHARS),                    # in 5 min to flip
                          (rf"^(?: timer| alarm)?(?: and| then)* {_TELL_ME} me to (?P<l>.+)$", MAX_TASK_CHARS)):   # 5 min and remind me to flip
        m = re.search(pattern, after)
        if m:
            # (not in what is to be done: "Remind me in ten minutes to cancel the timer." was "cancel the")
            label = m["l"] if most > MAX_LABEL_CHARS else re.sub(r"\b(?:timer|alarm)\b", "", m["l"]).strip()
            if (label := _label(label, most)):
                return label
    # "remind me in 2 hours that the gel is done"
    m = re.search(rf"\b{_TELL_ME} me\b", before) and re.match(
        r"\s+that (?:(?:i|we)(?:'ve)? (?:need|have|want|got|ought) to |(?:i|we) (?:should|must) )?(?P<l>.+?)"
        r"(?:(?:'?s| is| are| will be| should be) (?:done|ready|finished|over|up|due|through))?\s*$", after)
    if m and (label := _label(m["l"], MAX_TASK_CHARS)):
        return label
    m = re.search(r"\b(?:remind|alert|ping|tell|wake|buzz|nudge) me to (?P<l>.+?)\s+"
                  r"(?:in|after|(?:(?:and|then|so) )*(?:set|start) (?:a|the) (?:timer|alarm) (?:for|in))\s*$", before)
    if m and (label := _label(m["l"] + (more[0] if (more := _AND_TO.match(after)) else ""), MAX_TASK_CHARS)):
        return label
    m = re.search(r"\b(?:called|named|labell?ed)\s+(?P<l>.+?)\s+(?:for|of)?\s*$", before) or \
        re.search(r"\b(?:timer|alarm|countdown) for (?P<l>.+?) (?:for|in)\s*$", before) or \
        re.search(r"\b(?:timer|alarm|countdown) for (?:the|my|our) "
                  r"(?!(?:next|first|second|third|last|full|whole|entire|rest|usual|same|length|duration)(?: of)? $)"
                  r"(?P<l>[a-z].+?)"
                  r"(?: (?:about|around|roughly|maybe|(?:let'?s )?say|like|of|exactly|just|it's|that's|"
                  r"(?:(?:it|that) )?(?:is|was|needs|takes)))?\s*$", before)   # a timer for the gel for 5 min; for the gel, 5 min
    if m and (label := _label(m["l"])):
        return label
    if (label := _label_before_timer(before + " " + after.split(" for ")[0])):
        return label
    m = re.match(r"\s*(?P<l>[\w' -]+?)\s+timer\b", after)  # "set a 10 minute gel timer"
    if m and (label := _label(_strip_durations(m["l"]))):
        return label
    return ""


# Words that can't come before "timer" in a request like "a 5 minute gel timer for...".
_NOUN_FORM_STOP = (r"(?:is|was|were|are|says|said|ran|went|when|what|why|how|where|which|who|does|did|do|don'?t|"
                   r"my|your|his|her|their|our|i|you|we|they|it|stop|cancel|end|kill|delete|clear|check|not|no|"
                   r"if|whether|without|of|on|in|at|to|and|or|but|so|then|that|this|these|those)")
# What a timer request looks like, once fillers and politeness are stripped.
# A word of a length of time. (Each can only be read one way, and a gap stands between two: a run of digits, or a
# recognizer's "half an half an half an...", is read once from end to end, not in every way it could be cut up.)
_TIME_WORD = r"(?:\d+(?:\.\d+)?|half|one|and|an?|quarters?|of|hours?|hrs?|minutes?|mins?|seconds?|secs?)\b"
_SET_FORMS = [
    re.compile(r"^(?:set|start|make(?! sure (?!(?:to|you) set))|create|put on|put|begin|run|give me|get me|set up|"
               r"setup|add|do|launch|"
               r"i (?:need|want|would like)|i'?d like)\b(?P<body>.*?\b(?:timers?|alarms?|countdowns?)\b.*)$"),
    re.compile(r"^(?P<body>(?:(?:a|an|one|another|the) )?(?:new )?(?:(?!(?:a|an|the|another|set|sets|\w+'s got|there's|here's|" + _NOUN_FORM_STOP[3:] + r"\b)[\w'.-]+ ){0,3}?"
               r"(?:timers?|countdowns?)\b(?=$| (?:for|of|in|to|called|named|please|now|on|\d+|an?|half|puck|thanks|thank)\b).*)$"),
    re.compile(r"^(?:remind|alert|ping|wake|buzz|warn|notify|nudge) me\b(?P<body>.*)$"),
    re.compile(r"^count ?down\b(?P<body>.*)$"),
    re.compile(r"^time me\b(?P<body>.*)$"),
    re.compile(r"^(?:set|start) (?:a |the )?time (?P<body>(?:for|of)\b.*)$"),  # "set a time for 5 minutes"
    re.compile(r"^let me know (?P<body>(?:in|after)\b.*)$"),
    # "Set twenty minutes for the gel": the time itself right behind "set", and at most what it is for
    re.compile(rf"^(?:set|start) (?P<body>(?:another )?{_TIME_WORD}(?:[ -]+{_TIME_WORD})*(?: (?:for|called) (?!(?:each|every|all)\b)"
               r"(?:the |my |a )?[\w'-]+(?: [\w'-]+){0,2})?(?: please| now)?)$"),
]
_NOUN_FORM, _REMIND_FORM = 1, 2
# Things that make a sentence about a timer rather than a request for one.
_NOT_A_REQUEST = re.compile(r"\b(?:ago|already|left|ran out|went off|goes off|is set|was set|says|said|"
                            r"without)\b|^(?:[\w'.-]+ ){0,4}?(?:timers?|countdowns?) (?:is|was|were|has|had|ran|went|"
                            r"goes|says|said|will|would|should|did|does|keeps)\b")
_REMIND_NOT = re.compile(r"^\s*(?:,|why|what|how|if|whether|about|when|that|of|do|does|did|is|are|was|should|"
                         r"which|who|where|again)\b|^\s*,")
_CLOCK_TIME = re.compile(r"\bat (?:\d{1,2}(?::\d\d| ?[ap]\.? ?m\b| o'?clock\b)|noon|midnight)|\btomorrow\b(?!')|"
                         r"\b(?:for|until|till?|by) (?:\d{1,2}(?::\d\d)? o'?clock|noon|midnight)\b|\balarm for \d{1,2}:\d\d|"
                         r"\btonight\b(?!')|\bthis (?:afternoon|evening|morning)\b(?!')|\b\d{1,2}(?::\d\d)? ?[ap]\.? ?m\b|"
                         r"\b(?:every|each) (?:(?:other|single|second|week) ?)?(?:morning|afternoon|evening|night|week|"
                         r"month|(?:mon|tues|wednes|thurs|fri|satur|sun)?day)s?\b(?!')")
# "Remind me at 3 to ...": an hour, when nothing measured follows. "At 42 degrees" and "at 4000 rpm" were hours as well,
# and "a 45 second timer for the heat shock at 42 degrees" was refused (2026-12-22).
_BARE_HOUR = re.compile(r"\bat (?:1\d|2[0-4]|[1-9])(?= (?:[0-5]\d|to|and|or|for|on|in|so|that|because|when|if|i|we|today|"
                        r"sharp|please|puck|thanks)\b|$)")
_EXTEND = re.compile(r"^(?:add|put|give (?:it|the timer))\b.*\b(?:to|on(?:to)?) (?:the |my )?(?:[\w'-]+ )?"
                     r"(?:timer|alarm)\b|^extend (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm)\b|"
                     r"^(?:add|put) (?:more |extra )?time (?:to|on) ")
_MULTI = re.compile(r"\s*,?\s+(?:and|then)\s+(?:then\s+)?(?:another(?: one| timer)?|a second(?: one| timer)?|"
                    r"(?:one|1) more(?: timer)?|(?:also\s+)?(?:one|1))\b(?!\s*(?:hours?|hrs?|minutes?|mins?|"
                    r"seconds?|secs?|and a half|half)\b)")
_CANCEL_VERB = (r"(?:cancel|stop|delete|remove|clear|kill|turn off|switch off|shut off|end|get rid of|scrap|"
                r"dismiss|silence|mute|abort)")
# (one "and" may be in its name, "the wash and stain timer": not one with "the", or something else to do, behind it)
_CANCEL = re.compile(r"^" + _CANCEL_VERB + r"\s+(?P<what>(?:(?!\b(?:and|(?:set|start|make|put) (?:an?|another|me|one|1))\b).)*?\b"
                     rf"(?:and (?:(?!(?:{_LABEL_STOP_WORDS}|all|both|{_CANCEL_VERB}|{_TIMER_NOUN})\b)[\w'.-]+ ){{1,3}}?)?"
                     + _TIMER_NOUN + r")\b(?P<after>.*)$")
_CANCEL_WHAT = re.compile(r"^(?:the |my |that |this |our |your |an? |any )?(?P<all>all (?:of )?(?:the |my |our )?|every |"
                          r"both (?:the |my )?)?(?P<label>.*?)\s*" + _TIMER_NOUN + r"$")
_CANCEL_AFTER = re.compile(r"^(?:\s+(?:for|called|named|labell?ed) (?:the |my )?(?P<label>(?:(?!\b(?:and|then|"
                           r"please|now)\b)[\w' .-])+?"
                           rf"(?: and(?: (?!(?:{_LABEL_STOP_WORDS}|all|both|another|{_CANCEL_VERB}|{_TIMER_NOUN}|"
                           rf"please|now|remind|make|put|give|begin|tell|turn|add|note)\b)[\w'.-]+){{1,3}}?)?))?"
                           r"(?:\s+(?:please|now|for me|puck|thanks|thank you))*"
                           r"(?:\s*,?\s+(?:and|then)\s+(?:then\s+)?(?P<then>.+))?\s*$")


_D = (r"(?:(?:an?|one|half an?|(?:an?|one|\d+(?:\.\d+)?)(?: and a half)?|\d+ quarters? of an?|a quarter of an|a couple of|a few) ?)"
      r"(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)(?: and a (?:half|quarter))?"
      r"(?:(?: and)? \d+ ?(?:minutes?|mins?|seconds?|secs?)?)?")
_TELL_ME = r"(?:remind|tell|alert|ping|wake|buzz|nudge|notify|warn)"
_SET_ONE = r"(?:set|start|cancel|stop|remind|make|put|give|begin)"
# "No, set a timer...", "Hello Puck, set...", "Never mind, cancel the timer"
_BEFORE_IT = re.compile(rf"^(?:(?:no|nope|hello|good (?:morning|evening|afternoon)|never ?mind|forget (?:it|that)(?: and)?|puck)[ ,]+)+(?={_SET_ONE}\b)")
# "Can I have / can we set / we need a timer for..."
_MAY_I = re.compile(r"^(?:(?:can|could|may) (?:i|we) (?:please |just )*(?:have|get|set|start)|we (?:need|want)|i'?ll (?:need|have)) "
                    r"(?=(?:a|an|another)\b.*\b(?:timer|alarm|countdown|reminder)\b)")


def _before_a_request(s: str) -> str:
    return _MAY_I.sub("set ", _BEFORE_IT.sub("", s))


# The same request in other words -> the words the strict forms below take. Each needs a length of time in
# it, so nothing here can make a timer out of a remark.
_PLAINLY = [(re.compile(p), r) for p, r in (
    (rf"^(?P<e>every (?:{_D}|(?:half )?(?:hour|minute))) (?P<x>{_TELL_ME} me)\b(?P<r>.*)$", r"\g<x> \g<e>\g<r>"),
    (r"^(?:(?:give me a )?(?:beep|buzz|ring|chime)(?: me)?|tell me|let me know) (?P<r>(?:every|each) .*)$",
     r"remind me \g<r>"),
    (r"^(?:set|make|create|give me) (?:a|an|another) (?:(?:recurring|repeating|regular) )?reminder "
     r"(?P<r>(?:to .+ )?(?:every|each) .+)$", r"remind me \g<r>"),
    (rf"^(?:in|after) (?P<d>{_D}) (?:please )?{_TELL_ME} me (?P<what>to .+)$", r"remind me \g<what> in \g<d>"),
    (rf"^(?P<d>{_D}) from now (?:please )?{_TELL_ME} me (?P<what>to .+)$", r"remind me \g<what> in \g<d>"),
    (rf"^(?:in|after) (?P<d>{_D}) {_TELL_ME} me$", r"set a timer for \g<d>"),
    (rf"^(?:set|make|create) (?:a|another) reminder (?:for|in) (?P<d>{_D})(?P<what> to .+)?$", r"set a timer for \g<d>\g<what>"),
    (rf"^(?:set|make|create) (?:a|another) reminder (?P<what>to .+) in (?P<d>{_D})$", r"remind me \g<what> in \g<d>"),
    (r"^(?:set|make|create) reminders (?P<x>(?:for|in) .+)$", r"set timers \g<x>"),
    (rf"^(?:remind me|ring) again in (?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^(?:set|start|make|give me|do) (?:another|a second|a new|one|1)(?: (?:one|1))? (?:for|of|in) (?P<d>{_D})"
     r"(?P<what> (?:for|to|called) .+)?$",
     r"set a timer for \g<d>\g<what>"),
    (rf"^remind me about (?P<what>(?:the |my )?[\w' -]{{1,30}}) in (?P<d>{_D})$", r"set a timer for \g<d> for \g<what>"),
    # (the gel was lost the other way round, without a word: a review, 2027-01-01)
    (rf"^{_TELL_ME} me in (?P<d>{_D}) about (?P<what>(?!(?:it|this|that|them|what|how)\b)(?:the |my )?[\w' -]{{1,30}})$",
     r"set a timer for \g<d> for \g<what>"),
    (rf"^time (?:(?:this|it|that|me) )?(?:for )?(?P<d>{_D})(?: for me)?$", r"set a timer for \g<d>"),
    (rf"^time (?P<d>{_D})(?P<what> for .+)$", r"set a timer for \g<d>\g<what>"),
    (rf"^time (?P<what>(?:the|my) [\w' -]{{1,30}}) for (?P<d>{_D})$", r"set a timer for \g<d> for \g<what>"),
    (rf"^(?:tell me|let me know) in (?P<d>{_D})(?P<what> (?:to|that) .+)$", r"remind me in \g<d>\g<what>"),
    (rf"^tell me (?P<what>to .+) in (?P<d>{_D})$", r"remind me \g<what> in \g<d>"),
    # (but "tell me in a minute" is only: not now)
    (rf"^tell me in (?!(?:an?|one|1) (?:min|sec)[a-z]*$)(?P<d>{_D})$", r"remind me in \g<d>"),
    (rf"^(?:put|set|give me|run) (?P<d>{_D}) on the clock(?P<name> for .+)?$", r"set a timer for \g<d>\g<name>"),
    (rf"^(?:set|give me) (?P<d>{_D}) on (?:the|my|a) timer(?P<name> for .+)?$", r"set a timer for \g<d>\g<name>"),
    (rf"^(?:set|start) the (?:clock|countdown) for (?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^(?:an )?alarm (?:for|in) (?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^(?:tell me|let me know) when (?P<d>{_D}) (?:are|is|have|has) (?:up|over|passed|gone(?: by)?)$", r"set a timer for \g<d>"),
    (r"^(?:put on|pop|throw|stick|get|kick off|schedule|turn on|fire up) (?P<x>(?:(?:up|on) )?(?:a|an|another) (?:[\w'.-]+ ){0,4}?"
     r"(?:timer|countdown)\b.*\b(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b.*)$", r"set \g<x>"),
    (rf"^(?P<a>(?:set|start) (?:a|the|an) (?:[\w'.-]+ )?(?:timer|alarm)) (?:on )?at (?P<d>{_D})$", r"\g<a> for \g<d>"),
)]
# "...for 5 minutes, never mind"
_TAKEN_BACK = re.compile(r"\b(?:never ?mind|cancel (?:that|it)|scratch that|forget (?:it|that)|no (?:don'?t|wait don'?t|stop)|"
                         r"actually (?:no )?don'?t|(?:actually|wait) no)$|"
                         r"\bnever ?mind\b(?!.*\d)")   # ("..., never mind, I'll do it")
# "5 minutes, no, 10 minutes"; "10 to 15 minutes", "5 or 10 minutes"
_CORRECTED = re.compile(r"^ ?(?:(?:no|sorry|i mean(?:t)?|actually|wait|scratch that|make (?:it|that)|oops|rather|or) ?)+(?:for )?$")
_EITHER = re.compile(r"\b(?P<a>\d+(?:\.\d+)?) ?(?:to|or|-) ?(?P<b>\d+(?:\.\d+)?) ?(?P<u>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b")
_EITHER_AND = re.compile(r"\b(?:for|in|after|an?) (?P<a>\d+(?:\.\d+)?) and (?P<b>\d+(?:\.\d+)?) ?(?P<u>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b")
# One that is running: it can only be cancelled and set again, and it says so ("change the gel timer to 10
# minutes" set a second one, and said it was done).
_ALTER = re.compile(r"^(?:change|adjust|reset|restart|update|modify|increase|decrease|shorten|lengthen|extend|delay|"
                    r"pause|"
                    r"hold(?! on (?!(?:the|my|that) ))|resume|unpause|bump)"
                    r" (?:up )?(?:the |my |that )?(?:[\w'-]+ ){0,3}?(?:timer|alarm|countdown)\b(?! (?:on|in|of) the\b)")


def _in_turn(cmds: list[Command]) -> Command:
    """One command that does all of them, in this order (each of them may have more behind it already)."""
    first, *rest = cmds
    if first.then is not None:
        rest = [first.then, *rest]
    return replace(first, then=_in_turn(rest)) if rest else first


def all_of(cmds: list[Command]) -> Command:
    """One command that does these, each by itself, in this order."""
    return _in_turn([replace(c, then=None) for c in cmds])


def _plainly(s: str) -> str:
    for pattern, words in _PLAINLY:
        if m := pattern.match(s):
            return re.sub(r"\s+", " ", m.expand(words)).strip()
    return s


# (not "the gel is done")
_A_THING_MORE = (r"(?:the|my) (?!.*(?:'?s|\b(?:is|are|was|were|has|have|can|should|ran|went|looks?|stays?|\w+ed))\b)"
                 r"[\w'.-]+")
_AND_THE = re.compile(rf" and {_A_THING_MORE}(?: [\w'.-]+)?$")


def _names_to_cancel(s: str) -> list[str]:
    """The timers of "the gel timer and the PCR timer", "the gel and PCR timers", "the 5 and the 10 minute timer": only the
    first was cancelled, or none (2026-12-22). [] for one timer, or none."""
    m = re.match(_CANCEL_VERB + r" (?:both )?(?P<them>[\w' .-]+?)(?: (?:please|now|for me|puck|thanks|thank you))*$", s)
    them, ordered_twice = re.subn(rf"(?:(?: (?:and|then|plus|also))+|(?<=timer)|(?<=alarm)) {_CANCEL_VERB} ", " and ",
                                  m["them"] if m else "")   # "stop the gel timer and stop the pcr timer"
    # (where a comma was: "the gel timer, the pcr timer and ...", "the gel, the pcr and the wash timers"; "flip the gel" is a name)
    after = r"(?<!\band)(?<!\bfor)(?<!\bthen)(?<!\balso)(?<!\bplus)" if " and " in them and them.endswith("s") else r"(?<=timer)"
    them = re.sub(after + r" (?=(?:the|my) )", " and ", them)
    said = re.split(r" (?:and|then|plus|also)(?: (?:and|then|also))* ", them)
    for i in range(len(said) - 1, 0, -1):   # "the wash and stain timer": by its one "the" and "timer", one name
        if re.search(r"(?:timer|alarm|countdown|reminder)$", said[i]) and not re.match(r"(?:the|my|that|this) ", said[i]) \
                and not re.search(rf"\b{_TIMER_NOUN}$|\d$", said[i - 1]):
            said[i - 1:i + 1] = [f"{said[i - 1]} and {said[i]}"]
    parts = [re.sub(r"^(?:the|my|that|this|our) ", "", p) for p in said]
    for_what = [re.fullmatch(rf"{_TIMER_NOUN} (?:for|called|named) (?:the |my )?(.+)", p) for p in parts]
    names = [f[1] if f else re.sub(rf"(?:^| ){_TIMER_NOUN}$", "", p) for f, p in zip(for_what, parts)]
    each_its_own = all(re.match(r"(?:the|my|that|this) ", p) for p in said)
    if len(parts) < 2 or not (
            all(f or n != p for f, n, p in zip(for_what, names, parts))              # "the gel timer and the pcr timer"
            or not ordered_twice and names[-1] and not any(for_what)                 # "the gel and pcr timers"
            and (parts[-1].endswith("s") or each_its_own or all(n[0].isdigit() for n in names if n)) and names[-1] != parts[-1]
            or names[0] != parts[0] and parts[-1].endswith((" one", " 1"))           # "the gel timer and the pcr one"
            or for_what[0] and (parts[0].startswith("timers") or each_its_own)       # "the timer for the gel and ..."
            or names[0] not in ("", parts[0]) and each_its_own and _AND_THE.search(m["them"])):   # "... and the pcr"
        return []
    names = [re.sub(r" (?:one|1)$", "", n) for n in names]
    if unit := re.fullmatch(r"\d+(?:\.\d+)? ?(hours?|hrs?|minutes?|mins?|seconds?|secs?)", names[-1]):
        names = [f"{n} {unit[1]}" if re.fullmatch(r"\d+(?:\.\d+)?", n) else n for n in names]
    odd = re.compile(rf"\b(?:all|every|each|first|second|third|last|other|not|but|keep|leave|on|in|at|from|of|with|for|"
                     r"lights?|flashlight|torch|lamp|screen|mode|volume|music|protocol|print(?:er|s|ing)?|job|order|"
                     rf"meeting|notes?|list|search|rest|{_TIMER_NOUN}|{_SET_ONE})\b")
    return names if any(names) and not any(len(n.split()) > 5 or odd.search(n) for n in names) else []


# "Cancel the timer and the print", "... and set it to ten minutes", "... and start it again": more than a cancelled
# timer, and only that was done, without a word (2026-12-22)
_AND_MORE = re.compile(rf"(?!.*\b{_TIMER_NOUN}$){_A_THING_MORE}(?: [\w'.-]+){{0,3}}$|"
                       r"(?:set|start|restart|run|make) (?:it|that|them|1|one)\b")


_ON_A_MACHINE = re.compile(r"^ on (?:(?:the|my|our) )?(?P<label>(?!.*\b(?:not|but|instead|rather)\b)[\w' .-]+?)(?=(?: (?:please|now|for me|puck|thanks|thank you))*$)")


def _on_a_machine(after: str) -> bool:
    """"Stop the timer on the cycler.": Puck's own for it, where that is a machine of theirs (a review, 2027-01-01: what ran on the
    cycler was to be stopped). On any other one it is that machine's."""
    from . import machines   # (it makes its commands with this module)
    return (m := _ON_A_MACHINE.match(after)) is not None and bool(machines.named_in(m["label"]))


def _parse_cancel(s: str) -> Command | None:
    several = [_parse_cancel(f"cancel the {name} timer".replace("  ", " ")) for name in _names_to_cancel(s)]
    if several and all(several):
        return _in_turn(several)
    s = re.sub(r"^(turn|switch|shut) ((?:the |my |that |this )?(?:[\w'-]+ ){0,3}?" + _TIMER_NOUN + r") off\b",
               r"\1 off \2", s)
    m = _CANCEL.match(s)
    if not m:
        return None
    what = _CANCEL_WHAT.match(m["what"])
    after = m["after"]
    if _on_a_machine(after):   # ("The gel timer on the Prusa" has a name of its own)
        after = _ON_A_MACHINE.sub("" if what and what["label"] else r" for \g<label>", after)
    after = _CANCEL_AFTER.match(after)
    if not what or not after:
        return None
    raw = (what["label"] or "").strip()
    if len(raw.split()) > 5 or re.search(r"\b(?:on|in|at|from|of|with)\b", raw):
        return None  # "stop the timer on the thermocycler": another machine
    every = bool(what["all"])
    if every and _label(raw):
        return None
    mine = not (every or raw or after["label"]) and m["what"].endswith("s")   # "cancel my timers": of one that rings, only those
    raw = re.sub(r"^(?:(?:bloody|damn(?:ed)?|stupid|fucking|goddamn|horrible|annoying|awful|noisy|ringing)\s*)+", "", raw)
    label = "" if every else _canonical_label(_label(after["label"] or raw))
    cmd = Command("timer_cancel", label=label, every=every or mine, text="the timers" if mine else "")
    if after["then"]:
        # "...and set a new one for 10 minutes" ("one" may already be "1" here)
        then_text = re.sub(r"\b(?:a )?new (?:one|1)\b|\banother(?: (?:one|1))?\b", "a timer", after["then"])
        then_text = re.sub(r"^((?:set|start|make|put on) )(?:one|1)\b(?!\s*(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b)",
                           r"\1a timer", then_text)
        then = _parse_set(_strip_lead(then_text))
        if then is not None and then.kind == "timer_set":
            cmd = replace(cmd, then=replace(then, label=then.label or label))
        elif _AND_MORE.match(after["then"]):
            cmd = replace(cmd, then=Command("not_done", text=LEFT_OUT))
    return cmd


# Several timers in one request: "timers for 5, 10 and 15 minutes" (the commas are gone by here), "a 5 and a 10 minute
# timer"; and what stands around a further length that is a timer of its own ("... and 10 minutes for the PCR", "and a 10
# minute one", "and in 20 minutes to stop it", "and for the PCR for 10 minutes"; not "and the 5 minute incubation").
_NUMBER_WORDS = "|".join(_SMALL)
_ONLY_A_UNIT = r"(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b"
# (the first ones of a list are left in words by normalize(): "five and ten" is no number)
_LISTED = re.compile(rf"\b(?:{_NUMBER_WORDS})\b(?=(?:(?: (?:and|an?)){{0,2}} (?:\d+(?:\.\d+)?|{_NUMBER_WORDS})\b){{0,6}} {_ONLY_A_UNIT})")
_A_LIST = re.compile(r"\b(?P<n>(?:an? )?\d+(?:\.\d+)?(?: \d+(?:\.\d+)?)*)(?P<and> and (?:(?:an?|another|one|1) (?:(?:timer|one|1) )?"
                     rf"(?:for )?)?)(?P<last>\d+(?:\.\d+)?) ?(?P<unit>{_ONLY_A_UNIT})")
_AND_ANOTHER = re.compile(
    r"(?: timer)?(?: (?:and|also|plus|then|again))+(?P<head>"
    r"(?: (?:another|a second|an?|one|1)(?: (?:one|1|timer))?)?(?: (?:for|in|after))?|"
    r" (?:for|to)(?: [\w'.-]+){1,6}? (?:for|in|after)|"
    r" (?:an?|another|the|my)(?: [\w'.-]+){0,3}? timer(?: (?:for|called|named)(?: [\w'.-]+){1,5}?)? (?:for|in)) $")
_A_PAUSE = re.compile(r"(?: timer)?(?: (?:an?|for|in))? ")
# "5 minutes for the gel, 10 minutes for the PCR and ...": where the second begins, without a word that says so
_NEXT_NAME = re.compile(r" for(?: [\w'.-]+){1,5}?(?P<one> (?:another|a second|an?|one|1)(?: (?:one|1|timer))? (?:for|in))? ")
_OF_THINGS = re.compile(rf" to |\d+(?!\d| ?{_ONLY_A_UNIT})")   # ("... to thaw 3 vials for the assay and 2 for the backup")
# "for the gel for 5 minutes, the PCR for 10 and one for the blot for 15"
_NAME_FIRST = re.compile(r" (?:for|called|named|to) (?:the |my |our )?[^\d ]+(?: [^\d ]+){0,4} (?:(?:for|in|after) )?$")
_ITS_NAME = re.compile(r"(?P<and> and)?(?P<one> (?:another|a second|an?|one|1)(?: (?:one|1|timer))?)?(?P<for> for)?"
                       r"(?P<name> (?:the|my|our)(?: [\w'.-]+){1,3}?)(?: (?:for|in|after))? $")
_NO_NAME_ENDS_SO = re.compile(r" (?:the|an?|my|our|this|that|of|at|by|with|after|in|on|to|for|over|about|another|or|no|not|"
                              r"and(?: \w+)?|is|are|runs?|goes|takes?|needs?|lasts?|spins?|sits?|stays?)$")
# "5 minutes for the gel and 10 for the PCR", "the gel for 5 minutes and the PCR for 10": the unit, said once.
# (Without a name it is asked, as it was: "one for 5 minutes and one for 10".)
_UNIT_ONCE = re.compile(r"(?:(?<= for )|(?<= in ))\d+(?:\.\d+)?(?= (?:for|to) )|"
                        r"(?<= for )(?<! 1 for )(?<!one for )(?<!other for )(?<!second for )(?<!timer for )"
                        r"\d+(?:\.\d+)?(?= and |$)|(?<= in )\d+(?:\.\d+)?(?= and |$)")
_AND_SO_MANY = re.compile(r"(?<=[a-z] and )\d+(?:\.\d+)?(?= for (?:the|my|our) )")
_SO_MANY_FOR = re.compile(r"(?<=[a-z] )\d+(?:\.\d+)?(?= for (?:the|my|our) )")
_ALONE = re.compile(r" ?(?:$|(?:timers?|alarms?|countdowns?|reminders?|one|1|for|to|called|named|labell?ed|and|then|plus|again|please|now|thanks)\b)")
_SO_MANY = re.compile(rf"\b(?:both|[2-9]|two|three|four|five|six) (?:[\w.]+ ){{0,3}}?(?:timers|alarms|countdowns|reminders)\b")
ONE_WILL_DO = "They'd ring together, so I set just one."


def _with_units(m: re.Match) -> str:   # ("5 10 and 15 minutes" -> "5 minutes and 10 minutes and 15 minutes")
    return " and ".join(f"{n} {m['unit']}" for n in re.findall(r"\d+(?:\.\d+)?", m["n"])) + f"{m['and']}{m['last']} {m['unit']}"


def _each_timer(s: str) -> Command | None:
    """Several timers asked for at once, as one behind the other. Their lengths were added up ("timers for 5 minutes and 10
    minutes": one of 15), or the second went into the first one's name (2026-12-22). None when it asks for one."""
    many = re.search(r"\b(?:timers|alarms|countdowns|reminders)\b", s) is not None
    if many or re.search(r"\d and (?:an?|another|one|1)\b[a-z1 ]* \d", s):
        s = _A_LIST.sub(_with_units, s)
    durs = _durations(s)
    if durs and unit_said(s) and not re.match(r" and (?!1 for )\d", rest := s[durs[0].end:]):   # ("5 minutes and 10")
        unit = rf"\g<0> {re.search(rf' ?{_ONLY_A_UNIT}', s)[0].strip()}"
        if (m := _AND_SO_MANY.search(rest)) and not _OF_THINGS.search(_SO_MANY_FOR.sub("", rest[:m.start()])):
            rest = _SO_MANY_FOR.sub(unit, rest)
        durs = _durations(s := s[:durs[0].end] + _UNIT_ONCE.sub(unit, rest))
    if many and len(durs) == 1:   # "timers for 1 hour and 30 minutes" are two
        durs = _durations(s := re.sub(rf"({_ONLY_A_UNIT}) and (?=\d)", r"\1 and for ", s))
    seams = []   # (where the timer before ends, what is said between them, where the next one's length begins)
    for a, b in zip(durs, durs[1:]):
        if not _ALONE.match(s, b.end):
            continue   # ("... and a 5 minute incubation": said about the one before)
        if joint := _AND_ANOTHER.search(s, a.end, b.start):
            seams.append((joint.start(), joint["head"].strip(), b.start))
        elif _A_PAUSE.fullmatch(s, a.end, b.start):
            seams.append((a.end, None, b.start))
        elif (joint := _ITS_NAME.search(s, a.end, b.start)) and not _NO_NAME_ENDS_SO.search(joint["name"]) and \
                (joint["for"] and (joint["and"] or joint["one"]) or
                 joint.start() == a.end and _NAME_FIRST.search(s[:durs[0].start])):
            seams.append((joint.start(), f"for{joint['name']} for", b.start))
        elif (named := _NEXT_NAME.fullmatch(s, a.end, b.start)) and re.match(" (?:for|called|named) ", s[b.end:]) and \
                not _NO_NAME_ENDS_SO.search(s[:named.start("one") if named["one"] else b.start].rstrip()):
            seams.append((named.start("one") if named["one"] else b.start, "", b.start))
    while seams and seams[-1][1] is None and not many:   # "for 5 minutes, 10 minutes": which of them is asked
        seams.pop()
    if not seams or len(seams) > 7:   # (nobody asks for nine: noise, or a list that is read out)
        return None
    reminds = re.match(rf"{_TELL_ME} me\b", s) is not None
    each = [_parse_set(s[:seams[0][0]])]
    for (end, head, at), (upto, _, _) in zip(seams, [*seams[1:], (len(s), None, None)]):
        gap, rest = s[end:at], re.sub(r"^(\S+ \S+) (?:one|1)\b", r"\1", s[at:upto])
        if not many and re.search(r"\bthen (?:for )?$", gap):
            # "10 minutes, then 5 minutes": both at once would ring in the wrong order
            later = _parse_set("set a timer for " + rest)
            if later is not None and later.kind == "timer_set":
                each.append(Command("not_done", text="I can't start one after the other: ask me for the "
                                                     f"{say_duration(later.seconds)} when it rings."))
                break
        head = head or ""
        each.append(_parse_set(("remind me " + head if head.startswith("to ") else "remind me in" if reminds and head.endswith("in") else
                                "set " + head if re.search(r" timer (?:for|in|called|named)\b", head) else
                                "set a timer " + head if re.match(r"for \S", head) else "set a timer for") + " " + rest))
    if any(c is None or c.kind not in ("timer_set", "not_done") for c in each):
        return None
    each = [replace(c, then=None) for c in each]   # ("two timers" is said of the first one here, and this is the second)
    if reminds and not many:   # "remind me to check the gel in 10 minutes and in 20 minutes": of the gel, both times
        each = [c if c.label or c.kind != "timer_set" else replace(c, label=each[0].label) for c in each]
    if len({(c.seconds, c.label) for c in each}) < len(each):   # (the same one twice)
        each = [*dict.fromkeys(each), Command("not_done", text=ONE_WILL_DO)]
    return _in_turn(each)


# "A repeating timer for 10 minutes", "remind me every 10 minutes to flip the tube for an hour": one rings once
_EVERY = re.compile(rf" (?:every|each) (?:(?P<d>{_D})|(?P<half>half )?(?P<u>hour|minute|second)(?= (?:to|for|and|please)\b|$))")
_FOR_SO_LONG = re.compile(rf" (?:for (?:{_D}|the (?:next|whole|rest of the) (?:{_D}|hour|day|night|morning|afternoon))|"
                          r"until \S.*|all (?:day|night|morning|afternoon))$")
_OVER_AND_OVER = re.compile(
    r"\b(?:repeating|recurring|looping|loop|interval) (?=(?:[\w'-]+ ){0,3}?(?:timer|alarm|reminder|countdown)s?\b)|"
    r" (?:(?:and )?(?:on (?:repeat|a loop)|in a loop|that (?:repeats|loops)|repeating|recurring|repeatedly|"
    r"over and over(?: again)?|again and again)|"
    r"(?:(?<=hour )|(?<=hours )|(?<=minute )|(?<=minutes )|(?<=seconds ))\d+ times)$")
RINGS_ONCE = "I can only ring once."


def _rings_once(s: str) -> Command | None:
    """What should ring again and again, as the first of them, offered as just that. ("Timer set for 10 minutes:
    repeating." It rang once. 2026-12-22)"""
    t = s
    if m := _EVERY.search(s):
        before, length = s[:m.start()], m["d"] or (f"half an {m['u']}" if m["half"] else f"1 {m['u']}")
        if not _durations(before):   # (it has: "a timer for 5 minutes every hour")
            before += (" in " if re.match(rf"{_TELL_ME} me\b", s) else " for ") + length
        elif " to " in before:
            return None   # ("Remind me in ten minutes to swirl it every minute")
        t = before + _FOR_SO_LONG.sub("", s[m.end():])
    t = _OVER_AND_OVER.sub("", t)
    if t == s or (first := _parse_set(t)) is None:
        return None
    if first.kind == "timer_ask":
        return replace(first, text=f"{RINGS_ONCE} {first.text or 'For how long?'}")
    if first.kind != "timer_set":
        return first
    if first.then is not None:
        return _in_turn([first, Command("not_done", text=RINGS_ONCE)])
    return Command("timer_ask", seconds=first.seconds, label=first.label,
                   text=f"{RINGS_ONCE} Shall I set the first, for {say_duration(first.seconds)}?")


def _either(m: re.Match) -> Command:
    unit = _UNIT_S[re.sub(r"s$", "", m["u"])]
    return Command("timer_ask", text=f"Is that {say_duration(round(float(m['a']) * unit))} or "
                                     f"{say_duration(round(float(m['b']) * unit))}?")


IN_HOW_LONG = "In how long?"   # ("Remind me to order tips.": said as "When?", for a day will do as well)


def _at_an_hour(s: str) -> bool:
    """"Set an alarm for half past two.", "... for seven in the morning": Puck asked "For how long?"."""
    from . import times
    alarm = re.search(r"\balarm\b|^wake ", s) is not None   # ("Set a timer for two thirty.": minutes, or o'clock?)
    return any("clock" in when.pieces and (alarm or re.search(r"\b(?:past|to|quarter|o'?clock|noon|midnight|[ap]\.? ?m)\b", s[when.start:when.end])) for when in times.every(s, datetime(2027, 1, 1))) or \
        re.search(rf"\b(?:for|at|until|till|by) (?:\d{{1,2}}|{_NUMBER_WORDS}) (?:in the (?:morning|afternoon|evening)|at night|sharp|on the dot)\b", s) is not None


def _parse_set(s: str) -> Command | None:
    s = _LISTED.sub(lambda m: str(_SMALL[m[0]]), s)
    i, m = next(((n, m) for n, form in enumerate(_SET_FORMS) if (m := form.match(s))), (-1, None))
    if m is None:
        return None
    if _TAKEN_BACK.search(s) or re.search(r"\bwithout (?:a|an|the|any) (?:timer|alarm)\b", s):
        return None  # "...for five minutes, never mind"
    if re.match(r"put (?:the|my|that|this) ", s) and not _durations(s):
        return None  # "put the timer on the shelf"
    if i == _NOUN_FORM and _NOT_A_REQUEST.search(s):
        return None  # "the timer ran out 5 minutes ago", "the PCR timer is set for 2 hours"
    if i == _REMIND_FORM and _REMIND_NOT.match(m["body"]):
        return None  # "remind me, do I heat shock for 45 seconds?", "remind me why..."
    if (once := _rings_once(s)) is not None:
        return once
    durs = _durations(s)
    clock = _CLOCK_TIME.search(s) or (hour := _BARE_HOUR.search(s)) and (   # ("a 10 minute timer for the spin at 4")
        not durs or i == _REMIND_FORM or re.search(r"\b(?:timer|alarm)$", s[:hour.start()].rstrip()))
    if clock and not any(d.kind == "prep" and (
            i != _REMIND_FORM or re.search(r"\b(?:in|after) (?:\S+ )?$", s[:d.start])) for d in durs):
        # ("remind me at 3 to spin it for 5 minutes" has a length, but not to 3)
        return Command("timer_clock")  # "remind me at 3 PM": not something a timer can do
    if (each := _each_timer(s)) is not None:
        return each
    multi = _MULTI.search(s)
    if multi:
        first = _parse_set(s[:multi.start()])
        second = _parse_set("set a timer " + s[multi.end():].strip())
        if first is not None and first.kind == "timer_set" and second is not None and second.kind == "timer_set":
            return replace(first, then=second)
        return Command("timer_multi")
    if (m := _EITHER.search(s) or _EITHER_AND.search(s)) and float(m["a"]) != float(m["b"]):
        return replace(_either(m), label=_label_before_timer(s))
    if len(durs) == 2 and durs[0].seconds != durs[1].seconds and \
            (_CORRECTED.match(between := s[durs[0].end:durs[1].start]) or not between.strip()):
        return Command("timer_ask", label=_label_before_timer(s),
                       text=f"Is that {say_duration(durs[0].seconds)} or {say_duration(durs[1].seconds)}?")
    verdict, d = _pick(durs)
    if verdict == "conflict":
        options = sorted({x.seconds for x in durs if x.kind in ("prep", "timer")} or {x.seconds for x in durs})
        question = "For how long?" if len(options) != 2 else \
            f"Is that {say_duration(options[0])} or {say_duration(options[1])}?"
        return Command("timer_ask", label=_label_before_timer(s), text=question)
    if d is None or d.seconds <= 0:
        if i == _NOUN_FORM and not re.fullmatch(r"(?:(?:a|an|one|another|the) )?(?:new )?(?:[\w'.-]+ ){0,3}?"
                                                 r"(?:timers?|countdowns?)(?: (?:for|called|named) (?:the |my )?"
                                                 r"[\w' -]{1,30})?(?: (?:please|now|for me|puck))*", s):
            return None  # "timer status": not a request for a timer
        label = _label_before_timer(s) or (_label(lm["l"]) if (lm := re.search(
            r"\b(?:timers?|countdowns?) (?:for|called|named) (?P<l>.+)$", s)) else "")
        if i == _REMIND_FORM:
            rm = re.search(r"\bme to (?P<l>.+)$", s)
            label = _label(rm["l"], MAX_TASK_CHARS) if rm else ""
            return Command("timer_clock") if s.startswith("wake ") and _at_an_hour(s) else Command("timer_ask", label=label, text=IN_HOW_LONG)
        if _SO_MANY.search(s):
            return Command("timer_multi")
        return Command("timer_clock") if _at_an_hour(s) else Command("timer_ask", label=label)  # "For how long?"
    if d.seconds > MAX_TIMER_S:
        return Command("timer_too_long", seconds=d.seconds)
    if i == _REMIND_FORM and d.kind != "prep":
        return None  # "remind me about the 30 second step": no time to remind them in
    cmd = Command("timer_set", seconds=d.seconds, label=_timer_label(s, d.start, d.end))
    return replace(cmd, then=Command("not_done", text=ONE_WILL_DO)) if _SO_MANY.search(s) else cmd


# "How much/long ... left" is a timer question, as it always was ("how much time's left?", "how long's
# left on the PCR?"), unless what "much" is about isn't time: "how much of your context window is
# remaining?", "how much ethanol is left?" (2026-12-13). "Until"/"before" never on their own: "how
# long until colonies appear?" is a lab question, not one about a timer (audit).
_HOW_LONG_LEFT = re.compile(r"\bhow (?:much|long|many \w+)\b.*\b(?:left|remaining|to go)\b|"
                            r"\bhow long (?:until|till|before) (?:the |my |our |it |that )?(?:[\w'-]+ ){0,2}"
                            r"(?:is |'s )?(?:done|finished|over|up|goes off|rings|ends)\b")
_NOT_TIME = re.compile(r"\bhow many (?!(?:more )?(?:hours?|hrs?|minutes?|mins?|seconds?|secs?|timers?|alarms?)\b)[a-z]|"
                       r"\bhow much (?!(?:more )?time\b|longer\b|more\b|is\b|'s\b|of (?:the|my|our) |do\b|have\b|has\b)[a-z]")


# "Two thirds of my 300 mils is gone, how much is left?", "half my media is gone how much is left": "No timers running." (2027-01-01)
_TAKEN_AWAY = re.compile(r"\b(?:gone|used|spill(?:ed|t)|lost|took|taken|poured|ate|eaten|threw|drank|gave|broke|dropped|half|halves|thirds?|quarters?|fifths?|tenths?|percent)\b|%|"
                         # ("How much is left if I take 250 microliters 6 times from a 2 milliliter tube?": "No timers running.", 2027-01-01)
                         r"\bif (?:i|we|you) (?:take|use|pour|remove|add|give|need|throw|pipette|aliquot|put|load)\b|\d ?(?:mikes?|mils?|[mu\u00b5]?l|[mu\u00b5]?g|kg|(?:milli|micro|nano)?(?:lit(?:er|re)s?|grams?)|kilos?|plates|tubes|tips)\b|"
                         r"\b(?:in|of) (?:the|my|our|that|this) (?:bottles?|tubes?|flasks?|jars?|bag|box|tank|beaker|carboy|aliquots?|stock|media|medium|agar|buffer|ethanol|enzyme)\b")
_ABOUT_TIME = re.compile(r"\b(?:time|hours?|hrs?|minutes?|mins?|seconds?|secs?|longer|wait\w*|until|till)\b")


def _is_timer_question(t: str) -> bool:
    if re.fullmatch(r"(?:(?:how much|how many minutes) (?:longer|more time)|(?:and )?(?:the )?time left|how long (?:left|to go)|"
                    r"how many timers (?:are (?:there|running|on|going)|do i have(?: running)?|have i got)|"
                    r"(?:is|are) there (?:a|any) timers? (?:running|on|going|set)|"
                    r"when(?:'?s| is) (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm) (?:done|up|over|finished|going off|due))", _POLITE_END.sub("", t)):
        return True
    if not (_TIMER_WORD.search(t) or (_HOW_LONG_LEFT.search(t) and not _NOT_TIME.search(t) and not (_TAKEN_AWAY.search(t) and not _ABOUT_TIME.search(t)))):
        return False
    return not _ADVICE.search(t) and bool(_QUERY.search(t))


_AN_HOUR = re.compile(r"(?:(?:at|until|till?|by) )?(?:\d{1,2}(?::\d\d)?(?: ?[ap]\.? ?m\.?| o'?clock)|noon|midnight)|"
                      r"(?:at|until|till?|by) \d{1,2}(?::\d\d)?")


def without_please(text: str) -> str:
    """"Tips, please." -> "Tips", for what is written down."""
    return _AND_POLITE.sub("", text)


def name_behind_a_length(text: str) -> str:
    """"Five minutes for the gel.": "gel". What the answer to "For how long?" calls the timer."""
    t = _strip_lead(_clean(text))
    durs = _durations(t)
    if len(durs) != 1:
        return ""
    return _fix_case(Command("timer_set", label=_timer_label(t, durs[0].start, durs[0].end)), text).label


def parse_duration_answer(text: str, unit: int = 60, alarm: bool = False) -> Command | None:
    """The answer to "For how long?": a duration ("5 minutes", "for half an hour"), or a bare
    number, taken as minutes (the confirmation says so): "Five." -> 5 minutes. "1:30" -> 90 s.
    unit: what a bare number is in when it isn't minutes ("Is that 45 seconds or 30 seconds?" "Thirty.")
    alarm: they asked for an alarm, and "7:30" is when."""
    t = _strip_lead(_clean(text))
    t = re.sub(r"^(?:for|in|about|around|maybe|make it|let'?s say|let'?s do|do|set it for|um|uh)\s+", "", t)
    t = re.sub(r"\s+(?:please|thanks|thank you|puck|minutes? please)$", "", t).strip()
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)", t)
    if m and alarm:
        return Command("timer_clock")
    if m:
        return Command("timer_set", seconds=int(m[1]) * 60 + int(m[2]))
    m = re.fullmatch(r"(\d{1,9}(?:\.\d{1,9})?)", t)
    if m:
        seconds = int(round(float(m[1]) * unit))
        if seconds <= 0:
            return None
        return Command("timer_set" if seconds <= MAX_TIMER_S else "timer_too_long", seconds=seconds)
    if (m := _EITHER.fullmatch(t)) and float(m["a"]) != float(m["b"]):
        return _either(m)   # ("Five to ten minutes": ten of them were set)
    if _AN_HOUR.fullmatch(t):
        return Command("timer_clock")   # ("Until 3 pm")
    durs = _durations(t)
    if len(durs) != 1 or len(t) - (durs[0].end - durs[0].start) > 24:  # mostly the duration itself
        return None
    seconds = durs[0].seconds
    if seconds <= 0:
        return None
    return Command("timer_set", seconds=seconds) if seconds <= MAX_TIMER_S else \
        Command("timer_too_long", seconds=seconds)


# "Just a second", "Hold on, let me think": the question Puck asked is still open. It was a timer of one second, and a
# thing to do (2026-12-22). A minute is a length of time, a second is none anybody sets.
_A_MOMENT_PLEASE = re.compile(
    r"(?:(?:um+|uh+|er+|hm+|oh|well|okay|ok|sorry|please|puck|yeah|yes|no|hey) )*"
    r"(?:(?:hold|hang) on(?: (?:a|1) (?:second|sec|minute|min|moment|tick))?|wait(?: (?:a|1) (?:second|sec|minute|min|moment))?|"
    r"(?:give me|just|wait) (?:a|1) (?:second|sec|minute|min|moment)|(?:a|1) (?:second|sec|moment)|bear with me|"
    r"(?:just )?let me (?:think|see|check|look)(?: (?:about (?:it|that)|for a (?:second|sec|moment|minute)))?|"
    r"i(?:'m)? (?:do not know|don'?t know|not sure|thinking)(?: yet)?|not sure(?: yet)?|good question|um+|uh+|hm+)"
    r"(?: (?:please|puck|thanks|let me (?:think|see|check|look)|i'm thinking|a (?:second|sec|moment)))*")


def holds_on(text: str) -> Command | None:
    return Command("hold_on") if _A_MOMENT_PLEASE.fullmatch(_clean(text)) else None


def after_a_moment(text: str) -> str:
    """The answer alone, without the "Hold on, let me think." they said before it."""
    while (m := re.match(r"[^.!?\u2026,]{1,40}[.!?\u2026,]+\s+(?=\S)", text)) and holds_on(m[0]):
        text = text[m.end():]
    return text


def parse_lone_duration(text: str) -> Command | None:
    """Only a duration, with its unit ("For thirty seconds."): what's left of "set a timer for
    thirty seconds" when its start was said before the puck began streaming, right after the wake
    word. Bare numbers don't count here (too little to go on)."""
    t = _strip_lead(_clean(text))
    if not re.search(r"\b(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b", t):
        return None
    if re.match(r"(?:for |in )?(?:\d|an? |half |a quarter )", t) and not text.strip().endswith("?") and \
            (each := _each_timer("set a timer for " + re.sub(r"^(?:for|in) ", "", t))) is not None:
        return _fix_case(each, text)   # "5 minutes for the gel and 10 minutes for the PCR"
    cmd = parse_duration_answer(text)
    if text.strip().endswith("?") or (d := _durations(t)) and (t[:d[0].start].strip() not in ("", "for", "in", "of", "timer for", "a timer for") or
                                           not re.match(r"(?: (?:please|now|puck|thanks|timer)| (?:for|to) .+)?$", t[d[0].end:])):
        return None
    if cmd is None or cmd.kind != "timer_set":
        return None
    # ("...for the gel": it is the gel's)
    return _fix_case(replace(cmd, label=_timer_label(t, d[0].start, d[0].end)), text) if d else cmd


# ---- to-do list -----------------------------------------------------------------------------

_LIST = r"(?:to[- ]?do|todo|task)s?(?: list)?"
# "My list" is that one: the others Puck keeps have a name ("my reading list", "my wish list"). "Add email Tom to my list"
# and "what's on my list?" were looked for in the notes (2026-12-22). Not "the list", which may be one just talked about.
_MY_LIST = r"(?:(?:my|the|our)\s+" + _LIST + r"|(?:my|our)\s+list\b(?!\s+of\b))"
_TODO_LEAD = r"^\W*(?:(?:hey|hi|ok(?:ay)?|so|um|uh|puck|please|can you|could you|would you|will you)[\s,]+)*"
_TODO_ADD_BEFORE = re.compile(_TODO_LEAD + r"(?:add|put|write|stick|pop|jot)\s+(?P<item>.+?)\s+"
                              r"(?:to|on(?:to)?|in)\s+" + _MY_LIST + r"(?:\s+(?:too|also|as well))?[\s.!?]*$", re.I)
_TODO_ADD_AFTER = re.compile(_TODO_LEAD + r"(?:add|put|write|jot)\s+(?:(?:something|this|"
                             r"(?:one|1) (?:more|other) thing|an(?:other)? (?:thing|item|task|one)|"
                             r"a (?:new )?(?:thing|item|task))(?:\s+(?:else|more))?\s+)?"
                             r"(?:to|on(?:to)?|in)\s+"
                             + _MY_LIST + rf"(?:{_MARK}+(?P<item>.*?))?[\s.!?]*$", re.I)
# (the "list" of "make a to-do list" is not what goes on it; that of "add a task: list the primers" is)
_TODO_NEW = re.compile(_TODO_LEAD + r"(?:(?:add|make|create)\s+(?:a\s+)?(?:new\s+)?|new\s+)(?:to[- ]?do|todo|task)"
                       r"(?:\s+(?:item|for|to|list with|list(?: for (?:me|us|today|tomorrow|this week))?(?=\s*(?:[:,.!?]|$))))?"
                       rf"(?:{_MARK}+(?P<item>.*?))?[\s.!?]*$|"
                       + _TODO_LEAD + r"(?:to[- ]?do|todo)\s*:\s*(?P<item2>.+?)[\s.!?]*$|"
                       + _TODO_LEAD + r"(?:(?:here(?:'?s| is) )?(?:one|another|another one|something|a thing|an item|one more|one more thing|another thing))(?: more)? for "
                       + _MY_LIST + r"\s*[:,.\u2013\u2014-]\s*(?P<item3>.+?)[\s.!?]*$", re.I)
# "What do I need to do today?", and nothing more than that: "... to make competent cells?" is about the work, and was
# answered with the to-do list (2026-12-22).
# (...and only words that are about the list itself in front of it: "What's the concentration of Triton in my list?" and
# "Tell me about Dave, he's on my list." got all of it read out, 2026-12-22)
_OF_THE_LIST = (r"(?:me|us|out|aloud|back|what(?:'?s)?|that(?:'?s)?|there(?:'?s)?|which|is|are|was|were|left|still|else|"
                r"currently|now|today|tomorrow|tonight|again|the|all|any|every|anything|everything|something|things?|"
                r"items?|tasks?|to-?dos?|stuff|do|does|did|i|we|you|have|has|had|got|through|of|to|for|first|next|last|"
                r"new|open|remaining|put|add(?:ed)?|already|on|in|from|please|puck|up|with|right|look|one|top|rest|"
                r"contents?|whole|entire|full|current|see|hear|know|need|buy|order|get|done|finish(?:ed)?|due|so|far|"
                r"many|exactly|even|"
                r"written|write|wrote|down|and|just|it|be|supposed|must|should|can|could|would|like|read|show|tell)")
_TODO_READ = re.compile(r"\b(?:what(?:'?s)?|how many|read|tell me|list|show|go through|anything)"
                        rf"(?:[\s,]+{_OF_THE_LIST}\b){{0,14}}[\s,]+"
                        + _MY_LIST + r"\b|^\W*(?:my\s+)?" + _LIST + r"[\s?.!]*$|"
                        r"\b(?:what (?:do|have) i (?:got |still )?(?:to do|need to do)|what(?:'?s| is) (?:left )?to do)"
                        r"(?:[\s,]+(?:today|tonight|tomorrow|(?:right )?now|next|first|again|then|please|puck|"
                        r"this (?:morning|afternoon|evening|week)|next week|on \w+day|for (?:today|tomorrow|the day)|"
                        r"(?:in the|in my|at) (?:lab|work)|before i (?:go(?: home)?|leave)))*[\s?.!]*$",
                        re.I)
_TODO_DONE = re.compile(_TODO_LEAD + r"(?:cross (?:off|out)|check off|tick off|strike(?: off)?|scratch off)\s+"
                        r"(?P<item>.+?)(?:\s+(?:from|on|off)\s+" + _MY_LIST + r")?[\s.!?]*$|"
                        + _TODO_LEAD + r"mark\s+(?P<item2>.+?)\s+(?:as\s+)?(?:done|complete|completed|finished)"
                        r"(?:\s+(?:on|in)\s+" + _MY_LIST + r")?[\s.!?]*$|"
                        # ("Cross tips off my list": "check tips off my to-do list" was looked up in the notes, 2026-12-22)
                        + _TODO_LEAD + r"(?:cross|check|tick|strike|scratch)\s+(?P<item3>.+?)\s+(?:off|out)(?:\s+(?:of|on|from))?\s+"
                        + _MY_LIST + r"[\s.!?]*$", re.I)
_TODO_REMOVE = re.compile(_TODO_LEAD + r"(?:remove|delete|take|drop|get rid of)\s+(?P<item>.+?)\s+(?:from|off)\s+"
                          + _MY_LIST + r"[\s.!?]*$", re.I)


# "Add to my list that I need to order tips."
_THAT_I_NEED = re.compile(r"^that\s+(?:(?:i|we)(?:'?ve|\s+have)?\s+(?:(?:still|also|really)\s+)?"
                          r"(?:need|have|want|got|ought|must|should)(?:\s+to)?\s+)?(?=\w)", re.I)


# "Cross off tips, no, gloves.": the gloves. "Cross off tips. No, don't.": nothing (the tips were, 2026-12-22)
_NO_THAT_ONE = re.compile(r"[.,!?;]+\s+(?:oh[\s,]+)?(?:(?:(?:no|nope|wait)(?=\W*(?:[.,!?;]|$)|\s+(?:no|wait|sorry|"
                          r"don'?t|not|stop|just)\b)|sorry|oops|actually|i mean(?:t)?|(?:or )?rather|never ?mind|"
                          r"scratch that)\b[\s,.!?;]*)+(?:just )?"
                          r"(?P<none>$|(?:not|don'?t|do not|stop|leave|keep)\b)?", re.I)


def _off_the_list(cmd: Command) -> Command | None:
    item, no = cmd.text.strip(), None
    for no in _NO_THAT_ONE.finditer(item):
        pass
    return replace(cmd, text=item[no.end():] if no else item) if no is None or no["none"] is None else None


def parse_todo(text: str) -> Command | None:
    """"Add order ampicillin to my to-do list" -> todo_add; "add to my to-do list" -> todo_ask
    ("What should I add?"); "what's on my to-do list?" -> todo_read; "cross off number 2" ->
    todo_done; "remove X from my to-do list" -> todo_remove. Wording as said (case kept)."""
    s = text.strip()
    if (m := _TODO_REMOVE.match(s)):
        return _off_the_list(Command("todo_remove", text=m["item"]))
    if (m := _TODO_DONE.match(s)):
        return _off_the_list(Command("todo_done", text=m["item"] or m["item2"] or m["item3"]))
    for pattern in (_TODO_ADD_BEFORE, _TODO_ADD_AFTER, _TODO_NEW):
        if (m := pattern.match(s)):
            item = next((m[g] for g in ("item", "item2", "item3") if g in m.groupdict() and m[g]), "") or ""
            item = _THAT_I_NEED.sub("", trimmed(item, " .,:;!?-"))
            # ("We're out of tips, add them to my list.": "Them" stood on it, 2026-12-22)
            if re.fullmatch(r"(?:something(?: else)?|(?:an?|another|(?:one|1) more)(?: new)? (?:thing|item|task|one)|"
                            r"it|this|that|stuff|them|those|these|both|(?:some|one) more)?"
                            r"(?:(?:^|[\s,]+)(?:for )?(?:me|please|puck|too|as well))*", item, re.I):
                return Command("todo_ask")
            return Command("todo_add", text=item)
    if _TODO_READ.search(s):
        return Command("todo_read")
    return None


# ---- looking things up online -----------------------------------------------------------------

# The wake word's tail is often misheard: "Tuck, look up...", "P look up...", "look at look up...".
# (Possessive, \W*+ and [\s,.]++: what comes after the lead always begins with a letter, so giving back punctuation can
# never help a match, and over a long run of it the retrying was quadratic -- the audit, 2026-12-19.)
_LOOKUP_LEAD = (r"\W*+(?:(?:hey|hi|ok(?:ay)?|alright|so|um|uh|oh|yeah|yes|well|and|now|then|just|actually|please|"
                r"puck|tuck|buck|duck|pack|park|pock|puk|book|pick|p|look at(?= look)|"
                r"(?:can|could|would|will) you|go ahead and|let'?s|i (?:need|want|would like) (?:you )?to|"
                r"i'?d like (?:you )?to)[\s,.]++)*")
_ONLINE = r"(?:online|(?:the )?(?:web|internet|net|google))"
# Places a search can actually happen, for "search PubMed for ...".
_SOURCES = (r"pubmed|google|wikipedia|scholar|addgene|ncbi|neb|the web|the internet|the literature|"
            r"the news|papers|the papers")
_LOOKUP_END = (r"(?:[\s,]+(?:online|on (?:the )?(?:web|internet|net|google)|for me|please|puck|real quick|quickly|"
               r"(?:right )?now|thanks|thank you))*[\s.?!]*$")
_LOOKUP = re.compile(r"^" + _LOOKUP_LEAD + r"(?:"
                     r"look ?up(?! (?:at|and|from|to|into)\b)|"
                     r"(?:look|check|search)(?: on)? " + _ONLINE + r"(?: (?:for|about|to (?:see|find out)))?|"
                     r"(?:do|run) an? (?:quick )?(?:(?:web|google|internet|online) )?search (?:for|on|about)|"
                     r"(?:web|google|internet|online) search(?: (?:for|up))?|"
                     # "search for X" and "search PubMed for X" are web searches; "search the
                     # freezer for the glycerol stocks" is not, so a bare "search <thing> for" isn't.
                     rf"search(?:\s+(?:on\s+|in\s+)?(?:{_SOURCES}))?\s+for|"
                     r"google(?: for)?(?= (?:the|an?|how|what|when|where|who|why|which|whether|if|is|are|does|do)\b)"
                     r")[\s,:]+(?P<what>.+?)" + _LOOKUP_END, re.I | re.S)
_LOOKUP_SPLIT = re.compile(r"^" + _LOOKUP_LEAD + r"look (?!what'?s\b)(?P<what>.+?) up" + _LOOKUP_END, re.I | re.S)
# "When's the next eclipse? Look it up."
_LOOKUP_AFTER = re.compile(r"^(?P<what>.+?)(?<![.?!,;])[.?!,;]++\s+" + _LOOKUP_LEAD + r"(?:look (?:it|that|this) up|"
                           r"look up (?:it|that|this)|google (?:it|that|this)|search (?:for )?(?:it|that|this)|"
                           r"(?:look|check|search)(?: it)?(?: up)? " + _ONLINE + r")" + _LOOKUP_END, re.I | re.S)
_SEARCHING = re.compile(r"\b(?:look ?up|look|search|google|check|find)\b", re.I)
# Asking what their own notes hold, without the word "search": "what do my notes say about the
# column", "is AB1234 in my plasmid list", "anything in my notes about glycerol". These are worth
# asking the box's vault for; a passing mention of their plasmids ("how do I store my plasmids?")
# is not, and is left to the brain, which reads the notebook alone and says nothing. The vault's
# four to seven seconds no longer hold up the answer -- their notebook answers first and the files
# are added when the box comes back (own.in_two_passes, 2026-12-18) -- but it is still the box's
# whole embedding model, asked for every one of these.
_ASKS_THEIR_OWN = re.compile(r"^(?:what|which|who|when|where|how many|how much|anything|is|are|was|were|"
                             r"does|do|did|have|has|had)\b.{0,80}?\b(?:say|says|said|mention|mentions|"
                             r"mentioned|write|wrote|note|noted|record|recorded|in|on|about|from)\b", re.I)
# What Puck says when asked to search something of theirs, wherever that is noticed.
# Said only when there is nowhere of theirs to search (no notebook on this machine, no box).
OWN_THINGS_REPLY = "I can't read your own notes or files from here."


def about_their_own_things(text: str) -> bool:
    """Their notes, files, freezer or plasmid list: not on the web, and not to be sent to it."""
    return bool(_OWN_THINGS.search(text))


# What Puck itself knows, is trained on, runs on or is made of. No web page is evidence for any of it:
# asked how much it knew about first aid, Puck searched, read the American Heart Association's pages and
# said it had "solid knowledge of bleeding control, CPR and recognizing emergencies, based on their
# guidelines" -- 4 times out of 4, where without the pages it says "enough for basics, not a substitute
# for a certified course" (2026-12-17). "What do you know about plasmolysis?" is a question about
# plasmolysis, and still goes to the web.
# "Power", "release", "build" and "patch" are words of the bench as well: "how much power should I use to sonicate
# chromatin?" and "what concentration of cellulase do you use to release protoplasts?" were kept off the web, and
# answered out of the model's memory (an audit, 2026-12-22). So they have to be said of Puck.
_ITS_PARTS = r"\bhow (?:much|many) (?:ram|memory|power|watts|storage|disk(?: space)?|microphones|mics|cores)\b"
_WHICH_ONE = (r"(?:(?:very|most|latest|last|newest|new|recent|current|next|previous|first|own|software|firmware|code|"
              r"app)\s+)")
_ABOUT_PUCK = re.compile(
    r"\b(?:how much|what|any)\s+(?:\w+\s+){0,2}?(?:knowledge|training|experience|expertise|background|qualifications?)\b"
    r"[^.?!]{0,30}\bdo you (?:have|know)\b"
    r"|\bdo you (?:have|possess)\s+(?:any |much |some |a lot of |enough )?(?:knowledge|training|experience|expertise|background|certification)\b"
    r"|\bare you (?:trained|certified|qualified|licensed)\b"
    r"|\bwhat(?:'?s| is| are)? your (?:power draw|clock speed|cpu|ram|memory size|chip|processor|firmware|"
    r"hardware|architecture|context window|model(?!\s+organism)|version|wake word|sample rate|latency|"
    r"battery(?: level)?|resolution|frame rate|uptime)\b"
    rf"|{_ITS_PARTS}[^.?!]{{0,30}}?\b(?:you have|you got|your|puck|the box|(?:left|free|(?:is|are) there)\W*$)"
    rf"|{_ITS_PARTS}[^.?!]{{0,20}}?\byou (?:use|need|draw|take|consume|burn|run on)\b"
    r"(?!(?: \w+){0,3}? (?:to|for|with|on|in|per|at|from) (?!night\b|the moment\b|idle\b|rest\b|total\b|your\b))"
    r"|\bwhat (?:are|is) you made (?:of|from)\b|\bwho (?:made|built|wrote|trained) you\b"
    r"|\bwhat (?:llm|language model|a ?s ?r|speech recognition|recognizer|voice|brain|box) (?:are|do) you\b"
    r"|\bwhat (?:are|is) your (?:specs?|specifications?)\b"
    # Puck's own releases. Not on the web, whatever words the question comes in: asked "what's new
    # with the latest update?" it searched and answered about a React component editor of the same
    # name (2026-12-18). `_WHATS_NEW` reads the notes for the phrasings it knows; this keeps the rest
    # off the web rather than letting the model go looking. Named as Puck's own, so "the latest
    # release of BLAST" and "what version of Python" are still questions for the web.
    rf"|\b(?:your|puck'?s)\s+{_WHICH_ONE}{{0,3}}(?:updates?|releases?|builds?|patch(?:es)?)\b(?! (?:clamp|pipette))"
    rf"|\byou\b[^.?!]{{0,30}}?\b{_WHICH_ONE}(?:releases?|build|patch(?:es)?)\b(?! (?:clamp|(?:of|from|for|by) (?!you)))"
    r"|\b(?:your|you|puck'?s)\b[^.?!]{0,30}?\b(?:updates?|change ?log|release notes|patch notes)\b"
    r"(?! (?:on|about|of|in|for|from|to|my|our|the|this|that|these|those|me|us|it)\b(?! (?:you|your|puck)))"
    r"|\b(?:update|changelog|version|(?:the|this|that|an?|any|which|what|new|newest|latest|last) "
    r"(?:release|build|patch))\b[^.?!]{0,25}?\b(?:of you|to you|your|puck'?s)\b"
    r"|\bpuck'?s?\s+(?:\w+\s+){0,2}?(?:update|release|build|patch|changelog|version)\b"
    r"|\b(?:this|the latest|the last|the newest) build\b"
    # The updates, bare ("summarize briefly all the updates", "what are the newest updates?"): nothing after them
    # makes them anyone else's (2026-12-20: it searched and found a web editor called Puck).
    # (the whole sentence: "what did NCBI change in the new release?" is NCBI's, and goes to the web: a review)
    r"|^\W*(?:(?:can you |could you |please )?(?:summari[sz]e|sum up|explain|go over|tell me about|what are|what were|"
    r"what'?s|what is|list|read me|give me|show me)\s+)?(?:briefly\s+)?(?:all\s+(?:of\s+)?)?(?:the|your)\s+"
    r"(?:(?:most\s+)?recent\s+|latest\s+|last\s+|newest\s+|new\s+)?(?:updates?|releases?|release notes|patch notes)"
    r"(?:\s+(?:briefly|quickly))?\s*[?.!]*$"
    r"|\byour (?:latest|newest|current|new) (?:software|build|release)\b"
    # Its own voices: Kokoro's are what it speaks with (2026-12-20: the web listed voices it doesn't have).
    r"|\bkokoro'?s?\b[^.?!]{0,20}?\bvoices?\b|\bvoices?\b[^.?!]{0,20}?\bkokoro\b|\byour (?:other )?voices\b"
    r"|\bwhat\b[^.?!]{0,25}?\b(?:version|model(?!\s+(?:organism|system|plant|species|crop))|chip|processor|firmware|"
    r"hardware|software|recognizer|brain|voice|speech engine)\b[^.?!]{0,20}?\b(?:are|do) you (?:running|run|use|using|on)\b"
    r"|\bwhat processes are you (?:currently )?running\b"
    r"|\bhow many (?:voices|speakers|languages|mics|microphones|timers) can you\b", re.I)


# How something works, and why. The model is least reliable here and does not know it: asked how a
# common reagent works, it described a mechanism nobody else does, and in another answer it swapped two
# reagents' roles mid-sentence. Ten of eleven such questions this week were answered out of the model's
# memory, with no search (2026-12-17). A strength from memory already goes to the web; so does a mechanism now.
_MECHANISM = re.compile(
    r"\bwhy\s+(?:is|are|was|were|do|does|did|would|should|can|cannot|can'?t|the|a|an|my|we|you)\b"
    r"|\bhow\s+(?:does|do|did|is|are|was|were|can|would)\b[^.?!]{0,60}\b(?:work|works|working|happen|happens|"
    r"form|forms|bind|binds|get|gets|end up|cause|causes|affect|affects|differ|help|helps|protect|protects)\b"
    r"|\bhow\s+(?:does|do|is|are|can|could)\s+(?:that|this|it|they)\b"
    r"|\bwhat\s+does\s+[\w\s-]{2,40}\s+do\b|\bwhat'?s? the (?:mechanism|reason|point|purpose|role|state of the art)\b"
    r"|\bexplain\b|\bmechanism of\b|\bwhat is going on\b|\bhow come\b", re.I)
# Not a question about the world: about Puck, about their own things, or a scrap of talk.
_NOT_WORTH_LOOKING_UP = re.compile(r"\bhow are you\b|\bwhy not\b|\bhow so\b|\bwhy'?s? that\b$|"
                                   r"\bhow do i (?:say|ask|tell you|get you)\b|\bexplain (?:that )?again\b", re.I)
# Nor one about somebody, about themselves or about Puck: "Why is Dave so upset with me today?", "Why do my eyes
# itch?" and "Why did you say that?" went to the search service, unasked and word for word (an audit, 2026-12-22).
# "Can you explain to me ..." is only how it is asked. The names no list can know are the model's to see
# (tiiny_brain.ASK_WORDS_UNASKED).
_HOW_IT_IS_ASKED = re.compile(r"\b(?:(?:can|could|would|will|do) you (?:please |maybe |happen to )?"
                              r"(?:explain|tell|show|know)|explain|tell|show)\b(?: (?:to )?me\b)?", re.I)
_THE_ONE_AT_WORK = r"supervisor|boss|professor|prof|advisor|adviser|students?|postdocs?|technicians?|reviewers?"
_SOMEBODY = (rf"{_THE_ONE_AT_WORK}|pi(?! stain)|mentor|manager|colleagues?|co-?workers?|lab ?mates?|editor|wife|"
             r"husband|partner|girlfriend|boyfriend|ex|mother|mom|mum|father|dad|parents?|sisters?|brothers?|sons?|"
             r"daughters?|kids?|child|children|baby|friends?|family|neighbou?rs?|roommates?|doctor|therapist|landlord")
_OF_THEIRS = (r"chest|head|back|neck|stomach|belly|skin|throat|eyes?|ears?|nose|hands?|arms?|legs?|foot|feet|knees?|"
              r"shoulders?|tooth|teeth|heart|blood pressure|body|face|hair|period|sleep|mood|health|weight|life|"
              r"marriage|job|salary|career|contract|paper|manuscript|thesis|grant|application")
_ABOUT_SOMEONE = re.compile(
    r"\b(?:you|your|yours|yourself|he|she|him|her|hers|his(?![ -]?(?:tag|\d))|himself|herself|somebody|someone|"
    r"everybody|everyone|me|myself|am i|i am|i['’]m|"
    r"i (?:feel|felt|say|said|think|thought|forget|hate|miss|cry|sleep|dream)|"
    rf"the (?:{_THE_ONE_AT_WORK})|(?:my|our) (?:own )?(?:{_SOMEBODY}|{_OF_THEIRS})|"
    r"upset|angry|annoyed|jealous|lonely|heartbroken|exhausted|hungover)\b", re.I)
SHORTEST_MECHANISM = 18   # characters: "why?" and "how come" are talk, not a question to search


def asks_mechanism(text: str) -> bool:
    """Whether this asks how or why something works, which is the model's weakest ground."""
    text = text.strip()
    if len(text) < SHORTEST_MECHANISM or _NOT_WORTH_LOOKING_UP.search(text):
        return False
    if about_puck_itself(text) or about_their_own_things(text) or _ABOUT_SOMEONE.search(_HOW_IT_IS_ASKED.sub("", text)):
        return False
    return bool(_MECHANISM.search(text))


# As the model calls itself when it wants to search for it: "Puck voice assistant latest version release"
_CALLS_IT_AN_ASSISTANT = re.compile(r"\bpuck'?s?\s+(?:[\w-]+\s+){0,2}?assistant\b", re.I)


def searches_for_itself(query: str) -> bool:
    """Search words of the model's that are about Puck, whatever the question was. Without the "Puck", which is theirs and
    never leaves, "any new updates for you to download?" became "assistant latest version release" (2026-12-24)."""
    return _CALLS_IT_AN_ASSISTANT.search(query) is not None


def about_puck_itself(text: str) -> bool:
    """A question whose subject is Puck: what it knows, what it runs on, what it is made of."""
    return bool(_ABOUT_PUCK.search(text))
# Only makes sense with what was said before: the model works out what to search for.
_REFERS_BACK = re.compile(r"\b(?:it|its|that|this|those|these|them|they|their|he|she|his|her|him|one|again|more|else|"
                          r"there(?!'?s\b| (?:is|are|was|were|any)\b)|my|our|mine|ours)\b", re.I)
_ANYTHING = re.compile(r"(?:(?:some|any)(?:thing|\s+(?:things?|stuff))|things?|stuff)(?:\s+(?:up|else))?", re.I)
# Their own things are not on the web, and what's in them shouldn't end up in a search.
_OWN_THINGS = re.compile(r"\b(?:my|our|the lab'?s?)\s+(?:[\w'-]+\s+){0,3}?(?:notes?|notebooks?|entry|entries|"
                         r"to-?dos?(?: list)?|list|protocols?|files?|documents?|folders?|e-?mails?|messages?|calendar|"
                         r"schedule|data|results|inventory|freezer|plasmids?|primers?|strains?|constructs?|sequences?)\b"
                         r"|\b(?:the|lab) notebook\b"
                         # A particular entry of theirs: "summarize the last lab entry", "read my
                         # latest note back". Without these, "Can you summarize the last lab entry?"
                         # matched nothing here -- the openers below want what/which/is/are -- and the
                         # model was allowed to search the web, which it did: it answered about the
                         # product in the note, out of the note's own words (2026-12-18).
                         r"|\b(?:my|our)\s+(?:[\w'-]+\s+){0,2}?(?:lab\s+)?(?:entry|entries)\b"
                         r"|\b(?:the|that|this)\s+(?:last|latest|previous|most recent|recent|newest|"
                         r"current|today'?s|yesterday'?s)\s+(?:lab\s+)?(?:entry|entries|note|notes)\b"
                         r"|\blab (?:entry|entries)\b", re.I)


# What they said, did or were told, and what they are working on: "look up what I told you about Dave's grant" and "find
# my draft paper" went to the search service and the paper catalogues word for word (2026-12-22). In doubt it is theirs:
# it is looked for here, and Puck offers to search online. Not theirs: "what I need for a Gibson", "how we know that",
# "my phone's battery life", "yesterday's weather".
_THEIR_DOING = (r"(?:told|said|asked|mentioned|discussed|talked|spoke|chatted|decided|agreed|noted|wrote|written|"
                r"recorded|logged|saved|kept|stored|put|left|filed|used|did|done|made|mixed|prepared|prepped|poured|ran|"
                r"loaded|set up|started|tried|tested|found|ordered|bought|planned|picked|grew|planted|transformed|cloned|"
                r"digested|ligated|sequenced|measured|counted|read|sent|gave|learned|learnt|worked|added|"
                r"took|chose|published|presented|submitted|drafted)")
_DAY_OF_THEIRS = (r"(?:yesterday|today|tonight|this (?:morning|week)|last (?:night|week|month|year)|"
                  r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)")
_THEIRS_TO_FIND = re.compile(
    r"(?<!\bdo )(?<!\bcan )(?<!should )(?<!could )(?<!would )\b(?:i|we)(?:['\u2019]ve| have| had)?"
    r"(?: (?:just|already|once|also|both|all|last|actually|previously))? " + _THEIR_DOING + r"\b|"
    r"\b(?:did|have|had) (?:i|we)\b|"
    r"\b(?:i|we) (?:got|had|have|keep|store)(?= (?:got|left|here|from|in|at|on|yesterday|last|today)\b|[\s.?!]*$)|"
    r"\b(?:i['\u2019]m|i am|we['\u2019]re|we are|i was|we were|i['\u2019]ve been|we['\u2019]ve been) (?:writing|working on|"
    r"drafting|preparing|planning|running|growing|doing|making|using|submitting|editing|revising|cloning|testing|trying|"
    r"reading|presenting)\b|"
    r"\b(?:told|sent|gave|showed|e-?mailed|texted|asked) (?:me|us)\b|"
    r"\byou (?:told|said|sent|found|showed|gave|read|mentioned|suggested|recommended|wrote)\b|"
    r"\b" + _DAY_OF_THEIRS + r"['\u2019]?s (?:[\w-]+ ){0,2}?(?:notes?|talks?|conversations?|chats?|results?|data|"
    r"experiments?|gels?|blots?|preps?|entry|entries|readings?|meetings?)\b|"
    r"\b(?:my|our) (?:[\w-]+ ){0,3}?(?:papers?|articles?|publications?|stud(?:y|ies)|pdfs?|preprints?|manuscripts?|"
    r"drafts?|thesis|dissertation|grants?|proposals?|abstracts?|posters?|slides?|presentations?|reports?|appointments?|"
    r"meetings?|orders?|figures?|spreadsheets?|records?|measurements?|readings?|conversations?|chats?|discussions?|"
    r"lab ?book)\b|"
    # (what stands on the bench, unless it is advice they want: "why my gel is smearing")
    r"^(?!(?:why|how (?!my|our)|if|whether|what (?:to|can|could|should|would|might|causes?|makes?)|(?:the )?best)\b).{0,60}?"
    r"\b(?:my|our) (?:[\w-]+ ){0,3}?(?:experiments?|projects?|samples?|cultures?|gels?|blots?|preps?|stocks?|recipes?)\b", re.I)


def of_theirs(text: str) -> bool:
    """Whether what they want found is something of their own, which no search service is to be asked about."""
    return bool(_OWN_THINGS.search(text) or _THEIRS_TO_FIND.search(text))


# Said outright: "search internally for the glycerol stocks", "check our old conversations for kanamycin",
# "what's the prep? Search offline." Only right after the verb, or at the end of a request to search: how
# plasmids replicate internally, an internal standard and where to buy agarose locally are other questions.
_INTERNALLY = r"(?:internally|locally|offline|in[- ]house|internal(?= for\b))"
_OUR_TALKS = (r"(?:(?:the )?(?:(?:my|our|all|old|past|previous|earlier|last) ){1,3}(?:conversations?|chats?|discussions?)(?: history)?|"
              r"the conversation(?: history)?|what (?:we(?:'ve)? (?:talked about|discussed|said)|i(?:'ve)? (?:told you|said|asked you)))")
_YOUR_MEMORY = r"(?:your|our) (?:own )?(?:(?:long[ -]term|conversation) )?(?:memory|memories|records?|history)"
_INTERNAL = re.compile(r"^" + _LOOKUP_LEAD + r"(?:"
                       r"(?:search|look|check)(?: (?:it|that|this))?(?: up)? " + _INTERNALLY + r" (?:for|about|on)|"
                       r"(?:search|look) internally|"
                       r"(?:(?:do|run) an? (?:quick )?)?(?:internal|local|offline) search (?:for|on|about)|"
                       r"(?:search|check|go|look)(?: back)?(?: (?:for|in|through|at|into))? (?:" + _OUR_TALKS + r"|" + _YOUR_MEMORY +
                       r") (?:for|about|on|to see(?: if)?)"
                       r")[\s,:]+(?P<what>.+?)" + _LOOKUP_END, re.I | re.S)
_INTERNAL_AFTER = re.compile(r"^(?:(?P<what>.+?)(?<![.?!,;])[.?!,;]++\s+" + _LOOKUP_LEAD + r"(?:search|look|check)(?: (?:for )?(?:it|that|this))?(?: up)? " + _INTERNALLY +
                             r"|" + _LOOKUP_LEAD + r"(?:look ?up|search for) (?P<what2>.+?) (?:internally|offline|in[- ]house))" + _LOOKUP_END, re.I | re.S)
_POINTS_BACK = re.compile(r"\b(?:it|its|that|this|those|these|them|they|their)\b", re.I)
_THIS_DAY = re.compile(r"\bthis (?:morning|afternoon|evening|week|weekend|month|year)\b", re.I)
# With nothing to search for: after an answer, "search online", "and online?", "now check my notes".
_AGAIN = r"(?:(?:try|search|look|check|go|do it)(?: (?:it|that|this|for it|for that|for this))?(?: up)?(?: (?:for|in|on|through))?|what about|how about) "
_BARE_ONLINE = re.compile(r"^" + _LOOKUP_LEAD + r"(?:" + _AGAIN + _ONLINE + r"|online)(?: instead| then| too)?" + _LOOKUP_END, re.I)
_BARE_INTERNAL = re.compile(r"^" + _LOOKUP_LEAD + r"(?:" + _AGAIN + r"(?:" + _INTERNALLY + r"|" + _OUR_TALKS +
                            r"|my (?:own )?(?:notes?|notebook|files?))|internally)(?: instead| then| too)?" + _LOOKUP_END, re.I)
_TALKS = re.compile(r"\b(?:" + _OUR_TALKS + r"|" + _YOUR_MEMORY + r")\b", re.I)


# What they did before and what came of it, without the word "search": "what have I tried on tomato?", "how did
# my GUS assay go?". Only about themselves, and not asking for advice ("what did I do wrong?").
_I = r"(?:i|we)"
_OURS = (r"(?:(?:my|our) (?:[\w'-]+ ){0,4}?[\w'-]+|the (?:[\w'-]+ ){0,4}?(?:assays?|experiments?|blots?|gels?|pcrs?|transformations?|"
         r"ligations?|assembly|assemblies|cloning|cultures?|preps?|minipreps?|digests?|selection|staining|sequencing|infection|regeneration))")
# A day or a week that is over (own.days_meant finds which).
_SOME = r"(?:an?|\d+|two|three|four|five|six|seven|eight|nine|ten|(?:a )?few|(?:a )?couple(?: of)?)"
_IN_MONTH = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
_THEN = (r"(?:yesterday|today|tonight|this (?:morning|afternoon|evening)|last weekend|the other day|last (?:night|week|month|time|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
         rf"on (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|{_SOME} (?:days?|weeks?|months?) ago|"
         rf"the week before last|the (?:last|past) (?:{_SOME} )?(?:days?|weeks?|months?)|"
         rf"(?:in|on|during) {_IN_MONTH}|on (?:the )?\d{{1,2}}(?:st|nd|rd|th)?(?: of)? {_IN_MONTH}|"
         r"on the \d{1,2}(?:st|nd|rd|th)(?! [a-z]))")
_DONE = r"(?:tried|try|tested|test|done|do|used|use|learn(?:ed|t)?|found(?: out)?|find(?: out)?|figured out|compared?|grown|grow|transformed?|made|make)"
_HISTORY = re.compile(r"^" + _LOOKUP_LEAD + r"(?:"
                      rf"(?:what|which)(?: [\w'-]+){{0,4}} (?:have|had|did) {_I} (?:(?:already|ever|all|previously|actually) )?{_DONE}\b|"
                      rf"have {_I} (?:(?:already|ever|previously) )?{_DONE} .|"
                      rf"did {_I} (?:already|ever|previously) {_DONE} .|"
                      rf"what (?:came|has come|became) of (?:the |that )?.|what happened (?:with|to) {_OURS}\b|"
                      rf"how did {_OURS} (?:go|turn out|work(?: out)?|do|come out)\b|did {_OURS} (?:ever )?(?:work|succeed|turn out|come out)\b|"
                      rf"what do you (?:know|remember) about (?:{_OURS}|(?=.*\b{_I}\b))|what do you remember about .|"
                      rf"(?:what|when|which|where)\b.{{0,60}}\bdid {_I} (?:say|tell you|ask|mention|decide|talk)\b.{{0,80}}\b{_THEN}\b|"
                      rf"what (?:did we talk|were we talking|was i talking|did we (?:say|discuss))\b.{{0,60}}\b{_THEN}\b|"
                      rf"(?:what|which)(?: [\w'-]+){{0,4}} (?:was|were|am|are) {_I} (?:comparing|testing|trying|using|looking (?:into|at)|reading about|planning|working (?:on|with))\b"
                      r")", re.I)
# (Nor is what they walked or slept for a notebook: the watch told the model. "How far did I walk today?", 2026-12-22)
_NOT_HISTORY = re.compile(r"\b(?:wrong|should|would|could|need to|timers?|alarms?|steps?|walk(?:ed)?|sle(?:ep|pt)|"
                          r"calories|exercised?|heart ?rate)\b", re.I)
# What else somebody asks of their own work, in the words they have for it: "When did I infiltrate the benthamiana?",
# "What voltage did I run the gel at?", "How much timentin is in the selection plates?". The notebook had the answer to
# 17 such questions, and 15 got "I don't have a record of that", or a web page's (tried with the real model, 2026-12-22).
_BENCH_VERB = (r"(?:add|aliquot|amplify|anneal|autoclave|blot|buy|clone|collect|cut|digest|dilute|dissolve|elute|extract|"
               r"feed|filter|freeze|germinate|harvest|heat|image|incubate|infect|infiltrate|inoculate|isolate|label|leave|"
               r"ligate|load|measure|mini ?prep|mix|move|open|order|pick|plant|plate|pour|prep|prepare|purify|put|repot|"
               r"resuspend|run|seed|send|sequence|set up|sow|spin|stain|start|sterili[sz]e|store|streak|subculture|submit|"
               r"switch|take|thaw|throw|transfer|transfect|vortex|wash|water|weigh)")
_BENCH_THING = (r"(?:plates?|tubes?|flasks?|bottles?|jars?|cultures?|explants?|callus|calli|seeds?|seedlings?|plantlets?|"
                r"cotyledons?|leaf dis[ck]s?|leaves|colony|colonies|(?:mini|midi|maxi)?-?preps?|digests?|ligations?|"
                r"transformations?|electroporation?|infiltrations?|infections?|inoculations?|gels?|blots?|pcrs?|assays?|"
                r"experiments?|reactions?|lysates?|pellets?|eluates?|elutions?|samples?|aliquots?|stocks?|agro|selection|"
                r"media|medium|membranes?|contamination|sequencing)(?! (?:reader|washer|counter|imager|machine|genome)s?\b)")
_FEW = r"(?:[\w'-]+ ){0,4}"
# "Who threw out plate 3?" went to a search engine: a plate, a tube or a line that has a number, or a letter, is theirs.
_NUMBERED = (r"(?:plate|tube|flask|bottle|jar|dish|box|batch|sample|colony|culture|clone|plant|pot|tray|rack|shelf|"
             r"lane|prep|miniprep|gel|replicate|treatment|line) (?:number |no\.? )?"
             r"(?:\d{1,4}[a-z]?|(?-i:[A-H]\d{0,2}))(?![\w'-])"
             r"(?! ?(?:%|(?:percent|times?|x|[munµk]?[lgm]|m[eio]\w*(?:grams?|lit(?:er|re)s?|met(?:er|re)s?)|"
             r"seconds?|minutes?|hours?|days?|weeks?|months?|seeds?|cells?)\b))")
_THEIR_THING = rf"(?:(?:my|our) {_FEW}[\w'-]+|the {_FEW}{_BENCH_THING}|{_NUMBERED})\b"
_HOW_MUCH = (r"how (?:long|many|much|often|far|hot|cold|hard|fast|high|low|strong|concentrated|dilute|dense|pure|clean|good|bad|"
             r"big|old|thick|well)")
_NOT_TALK = (r"(?!(?:just |ever )?(?:say|ask|tell|mention|mean|talk|speak|call|hear|want|think|miss|wake|sound|look|seem|win|pass|"
             r"get (?:it|that|this)|do (?:right|well|okay|ok))\b)")
_WHEN_I = r"(?:(?:just|last|first|ever|already|actually|originally) )?"
_I_DID = (rf"\bdid (?:i {_WHEN_I}{_NOT_TALK}[a-z]|we (?:(?:just|last|already|actually) )?(?:{_BENCH_VERB}|{_DONE})\b)")
_PAST = (r"(?:(?!(?:asked|mentioned|talked|called|wanted|needed|looked|seemed|sounded|missed|[a-z]*eed)\b)[a-z]+ed|ran|made|took|put|got|did|"
         r"spun|froze|grew|left|bought|sent|cut|set up|threw|kept|found|wrote)")
_THEY_DID = re.compile(
    r"^" + _LOOKUP_LEAD + r"(?:"
    rf"(?:what|which|when|where|who|{_HOW_MUCH})\b(?: [\w'-]+){{0,6}} {_I_DID}|how did {_I} {_WHEN_I}(?:{_BENCH_VERB}|{_DONE})\b|"
    rf"did {_I} {_WHEN_I}{_BENCH_VERB}\b|when was the last time {_I}\b|"
    rf"(?:(?:tell|remind) me|do you (?:know|remember|recall))(?: again)? (?:what|which|when|where|who|how \w+)\b.{{0,60}}?"
    rf"\b{_I} {_WHEN_I}{_PAST}\b)", re.I)
# The same without an "I" in it: a thing of theirs, or "the" plates, gel, miniprep... None of it is for the notebook when
# it asks what is best, usual or known ("Which gel is best...", "When was the first PCR done?").
_THEIR_BENCH = re.compile(
    r"^" + _LOOKUP_LEAD + r"(?:(?:tell me|do you (?:know|remember)) )?(?:"
    rf"(?:what|which|{_HOW_MUCH})(?: [\w'-]+){{0,5}} (?:was|were) {_THEIR_THING}|"
    rf"what (?:was|were) (?:the )?(?:[\w'-]+ ){{1,4}}(?:of|on|in|for|from|with|at) {_THEIR_THING}|"
    rf"when (?:was|were) (?:the {_FEW}(?:of|on|in|for|from|with) )?{_THEIR_THING}|(?:was|were) {_THEIR_THING}|"
    rf"(?:what|which|{_HOW_MUCH})(?: [\w'-]+){{0,5}} (?:(?:was|were) (?:in|on|at) {_THEIR_THING}|"
    # ("What is in the agarose gel loading dye?" is about a dye)
    rf"(?:is|are) (?:in|on|at) {_THEIR_THING}(?! (?:loading|running|sample|lysis|wash|buffer|dye|stain|kit)\b))|"
    rf"(?:what|which)(?: [\w'-]+){{0,4}} (?:is|are) (?:my|our) {_FEW}{_BENCH_THING}(?: (?:on|in|at|growing|sitting)){{0,2}}[?.! ]*$|"
    rf"how old (?:is|are) {_THEIR_THING}|"
    r"where(?:'?s| is| are) (?!.* in (?:the|an?) (?:plant|cell|leaf|flower|fruit|genome|body|wild|world)s?[\s?.!]*$)"
    rf"(?:(?:my|our|the) {_FEW}{_BENCH_THING}\b|{_NUMBERED})|"
    rf"which (?:of (?:my|our|the) )?{_FEW}{_BENCH_THING} (?:got|was|were|had|died|failed|worked|grew|came|gave|showed|looked)\b|"
    rf"{_HOW_MUCH}\b(?: [\w'-]+){{0,5}} did {_THEIR_THING}|"
    rf"did {_THEIR_THING} (?:grow|germinate|root|survive|die|arrive|run|finish|come|take|set)\b|what happened (?:with|to|on|in) {_THEIR_THING}"
    r")", re.I)
_GENERAL = re.compile(r"\b(?:first|best|better|usual(?:ly)?|typical(?:ly)?|normal(?:ly)?|general(?:ly)?|recommended|common(?:ly)?|"
                      r"standard|average|discovered|invented|developed|published|described|introduced|named|history|world|year|"
                      r"century|people|scientists?|questions?|answers?|mistakes?|heart|pulse|name)\b", re.I)
_ASKED_NICELY = re.compile(r"^" + _LOOKUP_LEAD, re.I)


# Which number they use or used, in whatever words: "what psi did I run the lysate at?", "how much do I load per
# lane?". The model answered these with a number of its own, where their notes have another (an audit, 2026-12-22).
_WHICH_NUMBER = re.compile(
    r"\b(?:what|which)\b(?: [\w'-]+){0,4}? (?:pressures?|psi|vacuum|inches|volume|amount|dose|mass|weight|settings?|"
    r"number|size|length|percent(?:age)?|concentration|strength|temperature|speed|"
    # "What are the ranges of TDZ, 2,4-D, BAP and NAA?" was answered "It depends on the species, but a few papers
    # give useful starting points." and nothing else, because a range was not a number to this list (2026-12-25).
    r"ranges?|ratios?|levels?|molarity|dilutions?)\b|"
    r"\bhow (?:much|many|far|long|high|hard|strong|deep|low|hot|fast)\b|\bwhat'?s (?:my|our)\b", re.I)
_ASK_OF_BEFORE = re.compile(r"\b(?:did|have|had|was|were) (?:i|we)\b", re.I)
_ASK_OF_THEIRS = re.compile(r"\b(?:i|we|my|our)\b", re.I)
_FOR_ADVICE = re.compile(r"\b(?:should|would|could|can|may|might|need to|have to|try|instead|better|best|else|"
                         r"different|next|other|wrong|safe|allowed|maximum|minimum|max|min|at (?:most|least))\b", re.I)


# "What's the range?" is "what is the range": without this the "'s" ate the space the pattern wants after "what",
# so only "what range" was ever a question about numbers (2026-12-25).
_WHATS = re.compile(r"\b(what|which)(?:'|\u2019)s\b", re.I)


def asks_a_number(text: str) -> bool:
    return bool(_WHICH_NUMBER.search(_WHATS.sub(r"\1 is", text)))


def asks_their_number(text: str) -> str:
    """"did" when they ask which number they used, "do" when it is the one they use, or "". Not for advice."""
    text = _WHATS.sub(r"\1 is", text)
    if not _WHICH_NUMBER.search(text) or _FOR_ADVICE.search(text):
        return ""
    return "did" if _ASK_OF_BEFORE.search(text) else "do" if _ASK_OF_THEIRS.search(text) else ""


def about_before(text: str) -> bool:
    """Whether they ask what they did, tried, measured or learned before, or what is in something of theirs."""
    s = _ASKED_NICELY.sub("", text.strip(), count=1)   # ("Could you tell me when I ...": that could is no "could I")
    return not _NOT_HISTORY.search(s) and bool(_HISTORY.match(s) or not _GENERAL.search(s) and
                                               (_THEY_DID.match(s) or _THEIR_BENCH.match(s)))


_SAYS_THEIRS = re.compile(rf"\b(?:my|our|mine|ours)\b|\b(?:did|have|had|was|were|am|are) {_I}\b|\b{_I} {_WHEN_I}{_PAST}\b|"
                          rf"\bthe {_FEW}{_BENCH_THING}\b|\b{_NUMBERED}", re.I)
_ASKS_ADVICE = re.compile(r"\b(?:should|would|could|can|may|might|shall|why|how (?:do|to|does)|wrong|supposed|explain|recommend\w*|"
                          r"suggest\w*|need|help)\b", re.I)
_OF_PUCK = re.compile(r"\b(?:do|are|were|have) you\b(?! (?:know|remember|recall)\b)|\bdid you (?!say|tell|mention|find|give|recommend|suggest)|"
                      r"\byou(?:r|rs|rself)\b", re.I)


# "What's new in the transformation of tomatoes?": no notebook has it.
_NEWS = re.compile(r"\b(?:news|new (?:in|about|with|on)|(?:the )?latest (?:in|on|about|with|research|papers?|findings?|work|version))\b", re.I)


def asks_a_fact(text: str) -> bool:
    """A question that a notebook could answer, whoever it is about: not for advice, and not about Puck."""
    s = _ASKED_NICELY.sub("", text.strip(), count=1)
    return not any(p.search(s) for p in (_ASKS_ADVICE, _GENERAL, _OF_PUCK, _NEWS))


def may_be_theirs(text: str) -> bool:
    """A question of that kind that may well be about their own work: before the web is asked for it, their notebook is."""
    return bool(_SAYS_THEIRS.search(text)) and asks_a_fact(text)


def place_of_theirs(text: str) -> str:
    """Where a search of their own things looks: "notes" (notebook and files), "talks" (past
    conversations and what Puck remembers), "history" (the notebook and those) when they only asked what
    they did before, or "all" when they named neither, or both."""
    notes, talks = bool(_OWN_THINGS.search(text)), bool(_TALKS.search(text))
    if not notes and not talks and about_before(text):
        return "history"
    return "all" if notes == talks else "notes" if notes else "talks"


# "Think hard about why my tomatoes won't root": a minute over all there is of theirs (tiiny_brain.think).
# Only as something asked of Puck: "I have to think hard about this" is talk.
_HARD = r"(?:(?:really |very |extra )?(?:hard|harder|deeply|carefully)|long and hard)"
_IT = r"(?:it|this|that|this one|that one)"
_THINK = re.compile(r"^" + _LOOKUP_LEAD + r"(?:think " + _HARD + r"(?: (?:about|on|over|through)\b|(?=\s*[:,]))|"
                    r"take your time (?:and think |thinking )?(?:about|on|over|with)\b|"
                    r"give (?=.+ some (?:real|serious|proper|hard|careful) thought))"
                    r"[\s:,]*(?:" + _IT + r"\s*[:,]\s*)?(?P<what>.+?)(?: some (?:real|serious|proper|hard|careful) thought)?" + _LOOKUP_END, re.I | re.S)
_THINK_AFTER = re.compile(r"^(?P<what>.+?)(?<![.?!,;])[.?!,;]++\s+(?:and )?" + _LOOKUP_LEAD + r"think " + _HARD + r"(?: (?:about|on|over) " + _IT + r")?" + _LOOKUP_END, re.I | re.S)
_THINK_BARE = re.compile(r"^" + _LOOKUP_LEAD + r"think (?:(?:about|on|over) " + _IT + r" )?" + _HARD + r"(?: (?:about|on|over) " + _IT + r")?(?: again)?" + _LOOKUP_END, re.I)


def parse_think(text: str) -> Command | None:
    """"Think hard about ...": think, with what about; with none when the conversation says what."""
    s = text.strip()
    if _THINK_BARE.match(s):
        return Command("think")
    if not (m := _THINK.match(s) or _THINK_AFTER.match(s)):
        return None
    what = trimmed(m["what"], " ,.:;!-\"'")
    if len(what) < 3 or re.match(r"(?:i|we|you|they|he|she)\b.*\b(?:have|has|had|need|needs|got|should|must)(?: to)?$", what, re.I):
        return None
    return Command("think", text="" if re.fullmatch(_IT, what, re.I) else what)


_TIME_THERE = re.compile(r"(?:the )?(?:current |local )?(?:(?P<zone>time ?zone)|time|clock) (?P<prep>in|for|at) (?P<place>.+)")


# They do it themselves, and say nothing of what for (not "I want to check my notes on lysis")
_THEY_LOOK = re.compile(r"^\W*(?:(?:okay|ok|so|well|and|then|now|wait|hold on|sorry|right|all ?right)\W+)*(?:i(?:'?ll| will|'?m going to| am going to|'?m gonna| have to| need to| should| must|'?ve got to|"
                        r" gotta| want to)|let me|(?:while|as|when|after|before|until|once) i(?:'?m| am|'?ve| have)?)(?: (?:just|quickly|also|first|go|and))* (?:check(?:ing|ed)?|look(?:ing|ed)? at|go through|look through|read) my (?:lab )?(?:notes?|notebook|e-?mails?|mails?|inbox|calendar|files?)"
                        r"(?:\W+(?:first|again|now|quickly|later|too|for a (?:second|minute|moment)))*\W*$", re.I)


# Their own things are only mentioned: "Remind me in ten minutes to check my email." (see _in_passing)
_NO_SEARCH = contextvars.ContextVar("no_search", default=False)


def _asks_for_their_own(s: str) -> bool:
    return _OWN_THINGS.search(s) is not None and (_SEARCHING.search(s) or _ASKS_THEIR_OWN.match(s)) is not None


def parse_lookup(text: str) -> Command | None:
    """An explicit "look up the next solar eclipse": lookup, with what to search for, or with none
    when that takes the conversation to know ("look it up", "look up what that costs"). Their own
    notes or files: lookup_own (they aren't on the web)."""
    s = text.strip()
    if _BARE_ONLINE.match(s):
        return Command("lookup", text="")
    if _BARE_INTERNAL.match(s):
        return Command("lookup_own", text="")
    if m := _INTERNAL.match(s) or _INTERNAL_AFTER.match(s):
        what = trimmed(m["what"] or m["what2"] if m.re is _INTERNAL_AFTER else m["what"], " ,.:;!?-\"'")
        if _parse(_clean(what)) is None:
            return Command("lookup_own", text="" if _POINTS_BACK.search(what) else what)
    # However it is worded, searching their own notes, files or freezer is never a web search: that
    # has to be caught before anything of theirs could become a search query.
    if about_before(s) and _parse(_clean(s)) is None:
        # ("How strong was it?": what was, the conversation knows)
        return Command("lookup_own", text="" if _POINTS_BACK.search(_THIS_DAY.sub(" ", s)) else s)
    if _THEY_LOOK.match(s):
        return None   # ("I have to check my email.": a search of all there is of theirs began)
    if _asks_for_their_own(s) and not _NO_SEARCH.get():
        if not _SEARCHING.search(s) and detect(s) is not None:
            return None   # "How much of my 100 micromolar primer do I need for ...": to be worked out, not looked for
        return Command("lookup_own", text=s)  # their words: this search stays on the LAN
    m = _LOOKUP.match(s) or _LOOKUP_SPLIT.match(s) or _LOOKUP_AFTER.match(s)
    if not m:
        return None
    what = trimmed(m["what"], " ,.:;!?-\"'")
    if (cmd := that_paper(what)) is not None:
        return cmd
    if of_theirs(what):
        return Command("lookup_own", text=what)
    inner = _parse(_clean(what))
    if inner is not None and inner.kind != "battery":  # (an iPhone's battery life is a fine thing to look up)
        # "Look up the time in Tokyo": our clock, not a web page's. "Set a timer..., look it up": a timer.
        return inner if inner.kind in ("time", "date") else None
    if (m := _TIME_THERE.fullmatch(_clean(what))) and (m["zone"] or m["prep"] != "for"
                                                        or _where(m["place"])[1] is not None):
        # "Look up the time zone for Paris": a page only shows the time it was crawled at (it said
        # 10:13 AM, for Vancouver, when asked about Paris at 7 PM there): our clock. Only for a place
        # we know: "the time of sunset in Boston" and "the time for boiling eggs" are searches.
        return Command("time", place=m["place"])
    # "Look up the weather in Paris": the forecast, not what a page said of it when it was crawled (2026-12-22)
    if (forecast := parse_weather(what) or parse_weather(f"what's {what}")) is not None:
        return _fix_case(forecast, s)
    if len(what) < 3 and not _REFERS_BACK.search(what) or _ANYTHING.fullmatch(what):
        return None  # "can you look something up?": the model asks what
    return Command("lookup", text="" if _REFERS_BACK.search(what) else what)


# ---- Puck's own sound ------------------------------------------------------------------------

# Whole requests only: at a bench, "volume 50 microliters" and "reduce the volume to 50" are lab talk.
_VOLUME = r"(?:(?:the|your|puck'?s|speaker|voice|sound) )*volume"
_A_BIT = r"(?:a (?:little|bit|touch|tad)(?: bit)?|slightly|some|a lot|way|much)"
_VOLUME_STEP = [re.compile(p) for p in (
    rf"(?:turn|crank|bring) (?:yourself|{_VOLUME}) (?:(?P<bit>{_A_BIT}) )?(?P<dir>up|down)(?: (?P<bit2>{_A_BIT}))?",
    rf"(?:turn|crank|bring) (?P<dir>up|down) {_VOLUME}(?: (?P<bit>{_A_BIT}))?",
    rf"(?P<dir>increase|raise|boost|lower|decrease|reduce) (?:your|the speaker|the voice) volume(?: (?P<bit>{_A_BIT}))?",
    rf"{_VOLUME} (?P<dir>up|down)(?: (?P<bit>{_A_BIT}))?",
    rf"(?:(?:be|speak|talk|get|go|make it|make yourself) )?(?:(?P<bit>{_A_BIT}) )?(?P<dir>louder|quieter|softer)(?: (?P<bit2>{_A_BIT}))?",
    r"(?P<dir>speak up|i can'?t hear you)(?: (?P<bit>very well|at all))?",
    r"(?:you'?re|you are|that'?s|it'?s) (?:(?P<bit>way|much|a (?:little|bit)) )?(?P<dir>too (?:quiet|soft|loud))",
    rf"(?:speak|talk) (?:to me )?(?:(?P<bit>{_A_BIT}) )?(?:more )?(?P<dir>softly|quietly|loudly)",
    r"(?P<dir>(?:lower|drop|soften) your voice|keep (?:it|your voice) down)(?: (?P<bit>a (?:little|bit)|a lot))?",
)]
# "Turn up your volume to 50%" got "Did you mean: louder?" (2026-12-24): only "turn your volume up to 50%" was understood. So
# the one becomes the other. (And its voice, turned up or down, is its volume.)
_UP_YOUR_VOLUME = re.compile(rf"(?P<verb>turn|crank|bring|put) (?:(?P<way>up|down) (?P<what>{_VOLUME}|your voice)|"
                             r"your voice (?P<way2>up|down))(?= (?:to|by|at|all the way)\b|$)")
_BY_SO_MUCH = re.compile(rf"(?:(?P<up>increase|raise|boost)|lower|decrease|reduce) (?P<what>{_VOLUME})(?= by \d{{1,3}} ?(?:%|percent)$)")
_VOLUME_SET = re.compile(rf"(?:(?:set|turn|change|put|bring|make|crank) )?(?:{_VOLUME}|yourself) (?:(?P<dir>up|down) )?(?:to |at )?"
                         r"(?P<n>\d{1,3})(?:(?P<pct> ?(?:%|percent))|(?P<of> out of 10))?|"
                         # with "percent" it is never a liquid's
                         rf"(?:increase|raise|boost|lower|decrease|reduce)d? {_VOLUME} (?:up |down )?to (?P<n2>\d{{1,3}}) ?(?:%|percent)|"
                         r"(?:(?:speak|talk|play|be) )?(?:at |to )?(?P<n3>\d{1,3}) ?(?:%|percent) volume")
# (without "to" it is by how much: "turn the volume up two" went from 50 to 20, 2026-12-22)
_VOLUME_BY = re.compile(rf"(?:(?:turn|bring|put) )?(?:{_VOLUME}|yourself) (?P<dir>up|down) (?P<by>by )?(?P<n>\d{{1,3}})(?P<pct> ?(?:%|percent))?")
_VOLUME_NAMED = re.compile(rf"(?:(?:set|turn|put|go to|crank|bring) )?(?:{_VOLUME} (?:up |down )?(?:to |at )?(?:the )?"
                           r"(?P<name>max(?:imum)?|full|half|min(?:imum)?)|(?P<name2>max(?:imum)?|full|half|min(?:imum)?) volume|"
                           rf"(?:{_VOLUME}|yourself) (?:all the way (?P<all>up|down)|(?P<all2>up|down) all the way))")
# Whispering (whisper.py). "Can you whisper?" got "No, I can't change how I speak" (2026-12-21), and then a lower volume.
# (whispered themselves, these come out as "Whisper ball." and "Normal thoughts.": a whisper has no v, no z and no d)
_WHISPER_MISHEARD = re.compile(r"\b(?:wh?isper|whisker)s? (?:mode|mood|mold|mod|mo|moat|mowed|mole|ball|bowl|mall|moan|mope)\b")
_NORMAL_VOICE_MISHEARD = re.compile(r"\b(?:normal|regular|usual) (?:voices|vice|thoughts?|boys?|choices?|forces?|poise|noise|toys|house|twice|fours|royce|advice)"
                                    r"(?= (?:mode|mood|mold|mod|mo|motor|please|again|now|on|i mean)\b|$)")
_WHISPERING = r"(?:(?:the |your |a )?(?:whisper(?:s|ing)?(?: (?:mode|voice))?|(?:inside|indoor|library) voice))"
_FOR_NOW = (r"(?: (?:to me|at me|back|again|now|only|instead|here|in here|from now on|any ?more|any longer|already|please|"
            r"for (?:now|a (?:bit|while|minute|moment|sec(?:ond)?))|when you (?:talk|speak|answer)))*")
_WHISPER_WHY = (r"(?: (?:(?:because|since|as|cause) )?(?:people|every(?:one|body)|some(?:one|body)|they|he|she|it|we|i|the \w+|my \w+)"
                r"(?:'?s|'re|'m| is| are| am) (?:\w+ ){0,3}(?:asleep|sleeping|quiet|late|night|working|studying|talking|recording|"
                r"library|meeting|seminar|lecture|bed|bedroom|theat(?:er|re)|cinema))?")
_WHISPER_UNTIL = re.compile(r" (?:until|till|while|as long as) .{2,60}$")   # "Whisper mode until I leave the library": its end isn't Puck's to see
_WHISPER_ON = [re.compile(p) for p in (
    rf"(?:(?:(?:turn|switch|put|set|go|get|change|move|be)(?: (?:it|yourself|that|back|over))?(?: (?:on|to|into|in))?|"
    rf"start|begin|use|enter|enable|activate|engage|try|do|keep(?: on)?|(?:(?:would|do) you )?mind) )?{_WHISPERING}(?: on)?{_FOR_NOW}{_WHISPER_WHY}",
    r"(?:(?:speak|talk|say (?:it|that)|tell me|answer|reply|respond|read (?:it|that))(?: (?:to me|me|back))* )?(?:in )?(?:a )?"
    rf"whisper(?:s|ing)?{_FOR_NOW}{_WHISPER_WHY}",
    rf"(?:we|i)(?:'?ll|'ve)? (?:have to|need to|got to|gotta|want to|should|must|better) whisper{_FOR_NOW}{_WHISPER_WHY}",
    rf"(?:no )*(?:(?:don'?t|do not|never) (?:stop|quit|end|turn off|switch off|exit) {_WHISPERING}|(?:leave|keep|have) {_WHISPERING} (?:on|going|running)|"
    rf"(?:stay|remain) in {_WHISPERING}|(?:go|carry) on {_WHISPERING}|continue {_WHISPERING}){_FOR_NOW}{_WHISPER_WHY}",
)]
_WHISPER_OFF = [re.compile(p) for p in (
    rf"(?:turn|switch|shut) off {_WHISPERING}{_FOR_NOW}|(?:(?:turn|switch|shut) )?{_WHISPERING} off{_FOR_NOW}",
    r"(?:you (?:can|may|should) )?(?:stop|quit|end|exit|leave(?!.* to (?:me|us)\b)|cancel|disable|deactivate|finish|drop|(?:get|come|go) out of|no more|"
    rf"no|enough(?: of| with)?) {_WHISPERING}{_FOR_NOW}",
    r"(?:don'?t|do not|you (?:don'?t|do not) (?:have|need) to(?: be)?|you needn'?t|(?:there'?s )?no need to|no need for|no need for the) "
    rf"whisper(?:ing)?{_FOR_NOW}",
)]
# What ends it while it is on, and is about Puck's voice or its pace otherwise ("Normal voice." is its own voice again).
_USUAL = r"(?:normal|regular|usual|full|speaking|real|own|default|original)"
_OUT_LOUD = re.compile(
    rf"(?:(?:you (?:can|may) )?(?:use|go(?: back)? to|back to|switch(?: back)? to|return to|in|with) )?(?:your |the |a )?{_USUAL} voice{_FOR_NOW}|"
    rf"(?:(?:you|we|i) (?:can|may|could) )?(?:speak|talk)(?: to me)? (?:{_USUAL}(?:ly)?|freely|loudly|like (?:normal|usual)|"
    rf"(?:at|in|with) (?:a |your )?{_USUAL} (?:volume|voice)){_FOR_NOW}|"
    r"(?:i|we|you) can (?:talk|speak)(?: up)?(?: (?:again|now|freely))*|(?:go )?back to normal|normal mode|normal volume|"
    rf"(?:you (?:can|may) )?(?:speak|talk|answer)(?: (?:to me|me))? (?:out loud|aloud){_FOR_NOW}")
# ...and in other words than those, while it whispers. "Normal voice mode." fitted none of them, twice in a row, and the model said
# "Normal voice mode is on.", in a whisper (2026-12-30). So the rest goes by its words, in whatever order they come: each has to be
# about how Puck speaks, or nothing at all (_BESIDE_IT), and together they say which way. Of 80 ways to ask for it, written by somebody
# who hadn't seen the patterns, those above took 27. First what is several words, as one:
_SWEARING = (r"(?:god ?)?damn(?:ed|it)?|(?:mother)?fucking|freaking|frigging|bloody|stupid|annoying|creepy|silly|dumb|weird|infernal|"
             r"idiotic|shitty|crappy|awful|terrible|horrible|ridiculous|constant|endless|eternal|incessant|whole|entire")
_AS_ONE = [(re.compile(rf"(?<![\w'])(?:{said})(?![\w'])"), word) for said, word in (
    (r"a gain", "again"),
    # (a fourth look, 2027-01-01: "Stop whispering immediately.", "Normal voice, you idiot.", "Can't you talk normally?", "Cut the whispering.", "I'm sick of your whispering.")
    (r"immediately|instantly|(?:right )?this (?:instant|minute|second)|(?<= )today$|you (?:\w+ )?(?:idiot|moron|dummy|fool|bastard|asshole|dumbass|jerk|(?:stupid|dumb) (?:thing|machine|watch|robot|puck))|"
     r"(?:why )?(?:can|could)n?'?t you(?: just)?|^no i (?:just |already )?said|would it kill you to|(?:is it|how) (?:(?:so|that|this|really) )?hard(?: is it)?(?: for you)? to|i (?:just |already )?(?:said|asked for)", ""),
    (r"(?:don'?t|do not|stop|quit) (?:be|being|talk|talking|speak|speaking)(?: (?:so|that|this|too))? (?:quiet|quietly|softly|soft|low|silent)(?: any ?more)?|sound normal(?:ly)?|switch (?:back )?to normal", "normal voice"),
    (r"(?:cut(?: out)?|knock off|lay off|skip|forget(?: about)?|spare me|(?:can|stop|quit|give) it(?: a rest)? with|shut up with|that(?:'?s| is) (?:it|all) (?:for|with)|that will do with|(?:don'?t|do not) keep|"
     r"(?:i'?m|we'?re|i am|we are) (?:so |really |just )?(?:sick and tired|sick|tired|fed up|done|finished|through) (?:with|of)|(?:i|we) (?:really )?(?:hate|can'?t stand)|(?:i'?ve|we'?ve|i have|we have) had enough of)"
     r"(?= (?:(?:the|this|that|your|all) ){0,2}whisper)|not(?= whisper(?:ing)? any ?more)", "stop"),
    (r"(?:not|(?:don'?t|do not) (?:answer|talk|speak|say|read|tell)(?: (?:to|me|it|that|this))*) in a whisper", "stop whispering"),
    (r"give ((?:(?:the|this|that|your) )?whispering) a rest", r"stop \1"),
    (r"(?<=whispering )(?:nonsense|business|stuff|crap|bullshit)|(?<=whisper )time", ""),
    (r"(?:isn'?t|is not|is no longer|no longer) (?:needed|necessary|required)(?: any ?more)?", "stop"),
    (rf"(?:{_SWEARING})(?= (?:the |this |that |your )?(?:whisper|quiet|normal|voice))|for (?:today|tonight|(?:one|1) day|the (?:day|night))$|^(?:once (?:more|again|and for all)|if you (?:don'?t mind|please|would|could)) |(?<= )(?:at once|once and for all)$|"
     r"(?:instead of|rather than|and not) (?:the |a |that |this |your )?whisper(?:ing|s)?|(?:has|needs|have|need) to(?= stop\b)|(?:i asked for|i(?:'?d| would)? prefer)(?= your)", ""),
    (r"no(?= (?:the |this |that |your )?whisper)", "stop"),
    # (as it was heard: "whisk her", "no more whisper ring", "quick whispering", "turn of the whisper mode", "speak allowed")
    (r"whisk(?:er|ers|ed)? (?:her|ring)|whisper (?:ring|rings|her)|whiskering|wh?isperring|wisper(?:ing)?", "whispering"),
    (r"quick(?= (?:the |this |that |your )?whisper)", "quit"), (r"(?<=turn )of(?= )|(?<=switch )of(?= )", "off"),
    (r"(?<=speak )allowed|(?<=talk )allowed|(?<= it )allowed|out allowed|a loud", "aloud"),
    # ("No, leave whisper mode on.": that is no end of it)
    (r"(?:leave|keep|have) (?:(?:the|your|this|that) )?(?:whisper(?:ing|s)?(?: mode)?|it|that) (?:on|going|running)", "kept"),
    (r"for (?:crying out loud|(?:god|heaven|goodness|pete|christ|fuck|pity)'?s? sake)|(?:oh )?my (?:god|goodness|gosh)|for the \w+ time|"
     r"or whatever(?: (?:it'?s|that'?s|you) (?:called|call it))?|or something|i (?:just |already )?(?:told|asked) you(?: to)?|i think|"
     r"(?:is it|would it be) possible(?: for you)? to|(?:are|were) you able to|(?:do|would|will) you mind|(?:how|what) about|"
     r"why (?:don'?t|can'?t|won'?t) you|do (?:it|that|so)|(?:can|could|may) (?:i|we) (?:have|get|hear)|it'?s (?:fine|okay|ok|safe) to", ""),
    (r"(?:too|so|that|less|as) loud(?:ly)?", "softer"),   # (that is the other way)
    (r"be (?:loud|normal|audible)", "normal voice"),
    (r"(?:outside|outdoor|big|loud|full|grown[- ]?up|adult|audible|ordinary|actual) (?:(?:speaking|talking) )?voice|"
     r"(?:your |the )?(?:voice|vocal (?:cords?|chords?)) (?:back )?on(?: again)?|"
     r"put back (?:your |the )?voice|(?:your |the )?voice (?:(?:of|from|like|you had) )+before", "normal voice"),
    (r"out loud|loudly", "aloud"),
    (r"keep (?:it|that|(?:your|the) (?:voice|noise|volume)) down|(?:keep|be|stay) (?:(?:so|that|this|too) )?(?:quiet|silent|soft|hushed)", "hush"),
    (r"(?:being|staying) (?:(?:so|that|this|too) )?(?:quiet|silent|soft|hushed)|"
     r"(?:(?:quiet|silent|silence|stealth|secret|library|inside|indoor|soft|low|hushed|private|sneaky|ninja|sleepy)(?:[- ]whisper)?) (?:mode|voice|thing|talk|talking|speech|time)", "hushed"),
    (r"(?:don'?t|do not|needn'?t|no longer) (?:have|need|got)(?: to)?|no need (?:to|for)|needn'?t|no (?:more|longer)|not any ?more|"
     r"cut (?:it|that|this) out|knock (?:it|that) off|get(?:ting)? rid of|(?:is|are) (?:over|done|finished)(?! (?:there|here))|un(?=-?whisper)", "stop"),
    (r"un-?whisper", "stop whisper"),
    (r"how you (?:used to )?(?:sound(?:ed)?|were|talked|spoke)(?: (?:before|like|normally|usually|earlier))*|"
     r"(?:the way|how) you (?:(?:normally|usually|always|actually|used to|did|do) )*(?:talk|speak|sound)(?:ed)?(?: (?:before|normally|usually))*|"
     r"reset (?:your |the )?voice|voice (?:back )?on|(?:voice|speaking|talking|sound) mode(?: on)?|(?:your |the )?voice back|use your (?:actual |vocal )?(?:voice|vocal cords?)", "normal voice"),
    (r"(?:like|as) (?:you (?:used to|did|do|always do|usually do|normally do|were)(?: before)?|(?:an? )?(?:(?:normal|regular|real|proper) )?"
     r"(?:person|people|human(?: being)?|adult|everybody(?: else)?)|before|usual|normal|always)", "normally"),
)]
_WHISPERED = frozenset("whisper whispers whispering whispered whisker whiskers whisking whimper whimpering murmur murmurs murmuring mumble mumbling "
                       "hush hushed hushing shush shushing".split())
_ENDED = frozenset("stop stopped stopping quit quitting end ending ended exit exiting leave leaving cancel disable deactivate drop dropping off enough "
                   "done finish finished over kill lose ditch scrap undo without out".split())
_AS_USUAL = frozenset("normal normally regular regularly usual usually full real own everyday default original old ordinary proper properly "
                      "standard aloud loud audible audibly".split())
_TALKING_WORDS = frozenset("voice voices talk talking speak speaking speech say aloud".split())
_OF_A_THING = frozenset("it its it's that that's i i'm my motor".split())
_ITS_VOICE = frozenset("voice voices talk talking speak speaking speech say volume loudness tone mode mood modes motor mold mod mo".split())
_BESIDE_IT = frozenset("a an the your you you're you've i i'm i'd i'll we we're us me my it it's that that's this to in on with for of at up and or but so just "
                       "please puck hey hi ok okay now again back go going get getting put set turn turning switch change return use using start be being can "
                       "could may might should would will want wanna need like let let's already no oh sorry mean thing one once still all altogether "
                       "completely entirely right away thanks thank come actually rather instead hello well then there here anymore any more longer really ahead "
                       "finally seriously hear miss shut yes immediately instantly give enable activate engage enter resume restore bring make louder hardly barely must ugh argh damn hell heck yeah yep doing things answer answers from have raise allowed 1 um uh er erm hmm".split())   # ("your everyday one")
# The same words say the opposite, too: "Hush, stop.", "Stop talking, whisper.", "Drop your voice to a whisper." Those ended it, and so did "Will it be
# loud?" and "Use the full volume." (113 sentences of a review's, 2027-01-01). So how they stand to each other counts as well. " . " is a pause.
_KIND = r"(?:mode|mood|motor|mold|mod|mo|voice|thing|talk|talking|speech|tone)"
_HUSH, _LOUD = rf"(?:{'|'.join(sorted(_WHISPERED))})", rf"(?:{'|'.join(sorted(_AS_USUAL))})"
_TO_HUSH = r"(?:whisper|whiskers?|whimper|murmur|mumble|hush|shush)"   # (these may be an order: "Stop it, whisper.")
_THE_HUSH = rf"(?:(?:(?:the|your|this|that|all|any|no) )+{_HUSH}|(?!{_TO_HUSH}\b(?! {_KIND}\b)){_HUSH})(?: {_KIND})*\b(?! on(?: \.|$))"
_FROM_NOW = r"(?: (?:it|that|this|now|please|already|with|of|for|me|again|altogether|completely|entirely|right|away|anymore|okay|ok))*(?= (?:\.|and|in)(?: |$)|$)"
# What is to end is the whispering: "stop it with the whispering", "I don't need that anymore, the quiet talking", "stop talking in a whisper",
_ENDS_WHISPERING = re.compile(
    rf"\b(?:{'|'.join(sorted(_ENDED - {'over', 'leave'}))}|leave(?! (?:it|yourself) {_HUSH}\b(?! {_KIND}\b))(?!.* to (?:me|us)\b)|(?:i'm|we're|get) over|over with)"
    r"(?: (?:it|that|this|with|of|be|being|all|any|the|anymore|now|already|please|just|from|altogether))*(?: you to)?(?:"
    rf"(?: \.(?= (?:(?:the|your|this|that|all|no) |whispering\b)))? {_THE_HUSH}| (?:use|using|put|putting)(?: on)?(?: {_THE_HUSH}| a {_HUSH}\b)|"
    rf" (?:talk|speak|say|answer)(?:ing|s)?(?: (?:to|me|it|that|this|things))* (?:in|with) (?:(?:a|the|your|this|that) )*{_HUSH}\b)|"
    # ..."no need to whisper", "the whisper mode, turn it off", "whisper mode over"
    rf"\b(?:stop(?: you)?(?: to)?|quit|end|cancel|drop|kill|lose|ditch|scrap|undo|exit|without) {_TO_HUSH}\b(?! (?:it|that|this)\b)|"
    rf"{_THE_HUSH}(?: \.)?(?: (?!(?:over|{_HUSH}|{_LOUD}|{'|'.join(sorted(_ITS_VOICE))})\b)[\w'-]+){{0,7}} "
    rf"(?:off|stop|stopped|done|finished|enough|ended|end|out|quit|cancel|drop|lose|kill|ditch|scrap|undo){_FROM_NOW}|"
    rf"(?:(?:^|\b(?:turn|switch|shut) (?:it|that|this) )off|^(?:kill|end|cancel|disable|drop|stop|quit) (?:it|that|this)|^(?:cancel|end|disable|exit|deactivate)|^(?:that's |that is )?enough)(?: (?:please|now))* \. {_THE_HUSH}(?!.* on\b)|{_THE_HUSH} over{_FROM_NOW}|^whisper \. (?:turn|switch|shut) (?:it|that|this) off\b")
_THE_OTHER_WAY = re.compile(
    rf"(?:^(?!whisper)|\. |\b(?:and|so|but|just|please|now|then|(?:you|i|we) can|(?:can|could|will|would) you) ){_TO_HUSH}(?: mode)?"
    r"(?: (?:now|from|up|please|puck|it|that|this|to|me|again|for|then|on|a|bit))*(?= \.|$)|"
    r"\b(?:to|in|into|with|over|at|use|start|begin|enter|enable|activate|engage|(?:turn|switch) on|leave (?:it|that|yourself)|keep it) "
    rf"(?:(?:a|the|your|this|that) )*{_HUSH}\b|\bleave .*{_HUSH} .*\bto (?:me|us)\b|\b{_HUSH}(?: {_KIND})? on(?= \.|$)|"
    r"\b(?:say|hear|read|tell) (?:\w+ )?over\b|\bover (?:again|there|here)\b")
# "Will it be loud?", "Use the full volume.", "I have to give my own talk now.", "Say the original again.", "Should I use the standard mode?"
_NOT_ITS_VOICE = re.compile(
    r"\b(?:it|that|this|they|these|those|there|i|we|he|she)(?:'\w+)? (?:(?!you\b)\w+ ){0,3}be (?:loud|normal|audible)\b(?! again)|"
    r"\b(?:normal|usual|regular|standard|full) volume (?:for|in|of|per)\b|^(?:(?:use|take|add|just) )*(?:the |a )?usual volume$|^i'?m (?:\w+ ){0,3}(?:aloud|out loud)$|"   # (so much of a liquid; and "I'm doing things out loud.")
    r"(?:^|\b(?:use|take|add|need) )(?:the |a )?full volume\b(?! (?:again|back|voice))|\bin full$|"
    r"\b(?:own|full|real|original|standard|(?:an?|my|our|his|her|their) (?:usual|regular|normal|proper|old|ordinary|default)) talk\b(?! (?:back|again|mode))|"
    rf"\bsay (?:me )?(?:the|a) {_LOUD}\b(?! (?:voice|speech|tone|volume|loudness|mode|talk))|"
    r"\b(?:(?:should|shall|must|do) (?:i|we)|(?:can|could|may) i) (?!(?:please )?(?:have|get|hear)\b)(?!.*\b(?:your?|voice|talk\w*|speak\w*)\b).*\b(?:volume|mode)\b")
# It may be meant so, and it may be about their own voice: "Can I talk normally?", "That's my normal voice.", "I can stop whispering."
_THEIR_OWN = re.compile(
    r"\bmy (?:\w+ ){0,2}(?:voice|speech|volume|tone)\b|\bi have (?:an?|my|aloud)\b|^have you\b|"
    r"\b(?:(?:can|could|should|shall|may|might|must|do|did|would|will) i|i(?:'?ll|'?m going to| will| can| could| should| may| might| must| have to|(?:'?d| would)(?! like)))\b"
    rf"(?!.*\byour\b)(?: (?!(?:you|say)\b)[\w']+){{0,3}}? (?:(?:talk|talking|speak|speaking|say|use|be|go|get|switch|change) (?:(?!\.)\S+ ){{0,4}}?{_LOUD}|"
    rf"(?:stop |not |keep )*(?:the |this )?{_HUSH})\b|"
    rf"\bi (?:stop|stopped|not|don'?t want|do not want|shouldn'?t|mustn'?t) (?:to )?{_TO_HUSH}\b(?! {_KIND})|\bi stopped {_HUSH}\b")
# ...or about anything: "No loud voice.", "Standard mode.", "Say that properly.", "It can be loud again." ("Say it properly, in your normal voice." isn't.)
_ABOUT_WHAT = re.compile(
    rf"^(?!.*\byour {_LOUD}\b).*(?:"
    r"\bno (?:\w+ ){0,2}(?:voices?|speech|volume|tone|talking|speaking)\b|(?<!your )\b(?:standard|default) mode\b(?! (?:back|again))|\bsay (?:it|that|this) proper(?:ly)?\b|"
    r"\b(?:(?:can|could|should|may|might|must|will|would|do) (?:it|that|this|they|there)|(?:it|that|this)(?:'?s|'?ll|'?d| will| can| could| should| may| might| must| would))\b"
    rf"(?: (?!you\b)[\w']+){{0,4}} {_LOUD}\b)")
# ("Can you, like, not whisper?", "You must not whisper anymore." "You're not whispering." is no wish)
_RATHER_NOT = re.compile(r"\b(?:(?:can|could|would|will|must|should|please|want|rather|prefer|try)\b.*\b(?:not|never)|don'?t|do not|mustn'?t|shouldn'?t)\b"
                         r"(?: \w+){0,3}? whisper")
# ("Once I'm home, normal voice.", "At five, stop whispering.": not now)
_UNDER_A_CONDITION = re.compile(r"\W*(?:(?:and|but|so|okay|ok|oh|well|no|only|just|maybe|then|starting|from)\W+)*(?:when(?:ever)?|once|if|after|before|as soon as|until|till|unless|later|"
                      r"tomorrow|tonight|next|not (?:now|yet|today|until|till|before|while|when|at|in(?! a whisper)|here)|during|while|as long as|(?:at|in|by|around|past) (?:\w+[ -]){0,2}"
                      r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|half|noon|midnight|an?|few|couple|minutes?|hours?))\b", re.I)
# What they think of its whispering, and then that it is to stop: "This whispering is driving me nuts, cut it out."
_ITS_WHISPERING = re.compile(r"\b(?:you(?:'?re)?(?: \w+){0,3}?|(?:your|this|that|the)(?: (?!(?:is|are|was|were)\b)\w+)?)\W+whisper|\bwhisper mode(?:'?s| is)\b|\bis whisper mode\b|^\W*whisper mode (?:again|still)\b|"
                             r"(?:\b(?:puck|it)(?:'?s| is)|^\W*is)(?: (?:still|again|always|now))* whispering\b", re.I)
# ...and that they mind it: with a mere "Stop." behind it, "I need you to whisper." and "You're whispering, good." are no wish for the voice
_THEY_MIND_IT = re.compile(
    r"\b(?:still|again|always|you keep|enough|hate|sick of|tired of|annoy\w*|creep\w*|weird|stupid|silly|dumb|ridiculous|awful|terrible|horrible|useless|getting old|nuts|crazy|"
    r"insane|mad|nerves|sucks|can'?t|cannot|barely|hardly|nobody can|too (?:quiet|soft)\w*|(?:god ?)?damn\w*|bloody|\w*fucking|whatever)\b|"
    r"\b(?:are|do|must|will|would|why)(?: (?!hear\b)\w+){0,2} you(?: (?!hear\b)\w+){0,3} whisper|\bis (?:this |that |the )?whisper mode\b|\b(?:what'?s|what is|why)(?: it)?(?: all)?(?: with)? (?:the|this|your) whisper", re.I)
_THEY_LIKE_IT = re.compile(r"\b(?:like|love|enjoy|nice|good|great|cool|fine|cute|perfect|lovely|thanks|thank you|i can hear)\b|(?<!don't )(?<!dont )(?<!do not )\b(?:want|need|prefer)\b", re.I)   # ("I like your whispering. Stop.": that is the conversation)
_CUT_IT_OUT = re.compile(r"(?:(?:so|and|then|please|just|now|really|seriously|(?:will|would|can|could) you(?: please)?|you (?:can|need to|have to)) )*"
                         r"(?:(?:cut|knock) (?:it|that|this) (?:out|off)|(?:give|put) (?:it|that|this) (?:a rest|to rest)|make (?:it|that|this) (?:stop|go away)|"
                         r"(?:stop|quit)(?: (?:it|that|this|doing (?:it|that|this)|with (?:it|that|this)))?|(?:turn|switch|shut) (?:it|that|this) off|(?:it|that|this) (?:has to|needs to|must) stop)"
                         r"(?: (?:now|then|please|already|right now|will you|would you|okay|ok|puck|at once))*")
_TURNED_ROUND = re.compile(r"\b(?:don'?t|do not|not|never|nor|won'?t|can'?t|cannot|isn'?t|shouldn'?t)\b")
# ("You don't have to stop whispering.", "No need to turn off whisper mode.": that ended it)
_NEED_NOT_END = re.compile(r"\b(?:(?:don'?t|do not|doesn'?t|didn'?t) (?:have|need|want|got)(?: you)?(?: to)?|needn'?t|no need(?: for you)? to) "
                           r"(?:stop|quit|end|leave|exit|drop|cancel|finish|disable|(?:turn|switch|shut)\b.*\boff)\b")
# Told, and it may be a wish, or not: "You're still talking out loud.", "That's your normal voice.", "I can hear your real voice." It is asked back.
_MERELY_TOLD = re.compile(
    r"(?:^|\. )(?:stop )*(?:(?:you'?re|you are|are you|were you|should you)(?: (?:still|already|just|now|really|suddenly|be|not))* (?:talk|speak|us|back|in|on)|"
    r"(?:that'?s|that is|this is|it'?s|it is)(?: (?:still|already|just|now|really|not))* (?:your|a|the) .*voice|"
    r"i (?:can |could )?(?:still |already )?(?:hear|heard|hearing)\b.*\byour?\b)|"
    r"\b(?:let me|(?:i|we)(?:'?d)? (?:want|need|have|got|like|love|prefer)(?: to)?|hear me) (?:talk|speak)")
# ("I want to talk out loud.", "I like your normal voice.", "Hey, that's your normal voice.": what is asked in front of it is taken off, and the rest was a wish)
_TOLD_OF_A_VOICE = re.compile(r"(?:(?:hey|no|yes|yeah|well|oh|okay|ok|so|and|but|hmm|ah)\s+)*(?:(?:i|we)(?:'?d)? (?:want|need|have|like|love|prefer)(?: to)? (?:talk|speak)|"
                              r"i (?:like|love) your|(?:that'?s|that is|this is|it'?s) your)\b")
_MOST_WORDS = 30
# ("What's in LB? Read it out loud." is about the answer)
_IT_OUT_LOUD = re.compile(rf"(?:(?:can|could|would|will) you )?(?:say|read|tell me)(?: (?:it|that|this))? (?:out loud|aloud){_FOR_NOW}")
_NOT_LIKE_THAT = re.compile(r"\s*(?:no|nope|stop|enough|quit|wait|don'?t)\s*[,.!;:\u2014-]+\s*(?=\w)", re.I)   # "No, whisper."
_STOP_WHISPERING = re.compile(r"^(?P<stop>\W*(?:stop|quit|enough))\s*[,.!;:\u2014-]+\s*(?=(?:(?:the|this|that|your) )?whispering\b)", re.I)   # ("Stop. Whispering.")
_WHISPER_ASK = re.compile(
    r"(?P<why>why|how come)(?: (?:are|do|did) you| you(?:'?re| are))(?: (?:still|always|even|now))* (?:whisper(?:ing)?|in whisper mode)"
    r"(?: (?:to me|that|now|right now|at the moment))*|(?P<why2>why) is whisper mode (?:still )?on|"
    r"(?:are you|do you|you're|you are)(?: (?:still|always|even|now|not))* (?:whispering|in whisper mode)(?: (?:to me|now|right now|at the moment|again))*|"
    r"(?:is (?:the )?)?whisper mode (?:is )?(?:still |already |not )?(?:on|off|active)(?: now| right now)|"
    r"is (?:the )?whisper mode (?:still |already )?(?:on|off|active)|"
    r"(?P<what>(?:what(?:'?s| is)|what does|how does|how do i use|tell me about|explain|is there|do you have|have you got)(?: (?:the|your|a))? "
    r"whisper mode(?: (?:do|work|for|mean))?|"
    r"(?:(?:can|do|will|would) you )?(?:hear|understand|notice)(?: me)?(?: (?:if|when) i)?(?: a)? whisper(?:s|ing)?(?: to you)?|(?:can|may) i whisper(?: to you)?)")
_AFTERWARDS = r"(?: (?:again|later|afterwards|then|when i'?m done|once i'?m done|back|now))*"
_HOW_TO_END_IT = re.compile(
    r"(?:how (?:do|can|could|would|should|am) (?:i|we)(?: supposed to)?|how to|what (?:do|should|can|must) i (?:have to |need to )?(?:say|do) (?:to|so (?:that )?you)|"
    r"(?:what(?:'?s| is| was)|i (?:forgot|don'?t (?:know|remember))) (?:the |your )?(?:magic )?(?:word|words|command|phrase|trick)(?: again)? (?:to|for|so you)) "
    r"(?:(?P<you>(?:get|make|have|tell|ask) you) (?:to )?)?(?:"
    r"(?:(?:turn|switch|shut) (?:off )?|end|stop|exit|leave|cancel|quit|disable|(?:get|go|come) (?:you )?out of|get rid of)\W*(?:the |your |this |that |a )?"
    rf"whisper(?:ing|s)?(?: mode)?(?: off)?{_AFTERWARDS}|"
    r"(?P<its>(?:(?:get|have|hear|go|switch|change|turn|return|come|speak|talk|sound)(?: you)?(?: back)?(?: to| in| with)?)? ?(?:the |your |a )?"
    rf"(?:(?:normal|regular|usual|full|real|proper) (?:voice|speech|volume|mode)|normally|normal|out loud|aloud|up)(?: on)?{_AFTERWARDS}))")
_WHISPER_BACK = re.compile(
    r"(?:(?P<no>don'?t|do not|never|stop) (?:whisper(?:ing)? back|(?:whisper(?:ing)?|answer(?:ing)?(?: me)? in a whisper)(?= (?:when|if)))|"
    r"(?:always |you can )?(?:whisper back|(?:whisper|answer(?: me)? in a whisper)(?=(?: to me| back)* (?:when|if))))"
    r"(?: (?:to|at) me)?(?P<when> (?:when(?:ever)?|if) i(?:'?m| am)?(?: whisper(?:ing)?)?(?: to you)?)?")
_WHISPER_STEP = re.compile(
    rf"whisper(?:ing)? (?:(?P<bit>{_A_BIT}) )?(?:(?P<up>louder|more loudly|up)|quieter|softer|more (?:quietly|softly))|"
    rf"(?:a )?(?:(?P<bit2>{_A_BIT}) )?(?:(?P<up2>louder)|quieter|softer) whisper(?:ing)?|"
    r"(?:(?:you're|you are) whispering|(?:your|the) whisper(?:ing)? is) (?:(?P<much>way|much) )?too (?:(?P<up3>quiet(?:ly)?|soft(?:ly)?|low)|loud(?:ly)?)|"
    r"(?P<up4>i (?:can'?t|cannot|can hardly|can barely) (?:hear|understand)(?: you)? (?:(?:when|if) you )?(?:your )?whisper(?:ing)?)")
# Right behind the volume, asked for or changed: "turn it up to 50%", "make it 7", "a bit more", "50 percent"
_IT_IS_THE_VOLUME = re.compile(r"\b(?P<verb>turn|crank|bring|put|set|make|change|raise|lower|increase|decrease|reduce) (?:it|that)\b")
_MORE_OF_IT = re.compile(rf"(?:(?P<bit>{_A_BIT}) )?(?P<way>more|higher|up|less|lower|down)|(?:to |at )?(?P<n>\d{{1,3}}) ?(?:%|percent)")
_VOLUME_ASK = re.compile(r"(?:what'?s|what is) (?:your|puck'?s|the speaker|the voice) volume(?: (?:level|at|set to|right now|now))*|"
                         r"what volume are you (?:at|on|set to)|how loud are you(?: set)?")
# How loud *they* are, which is not how loud Puck is set. "How loud is my voice?" was answered "My
# volume is at 73 percent" three times in a day, the last after "No, how loud is MY voice?"
# (2026-12-18): nothing parsed it, and to the second look "my voice" and "your volume" are one
# sentence. It is measured from the question itself, which is their voice and the newest there is.
_VOICE_LEVEL = re.compile(
    r"(?:no )*(?:"
    # (only in the first person: "how loud was that?" may be the centrifuge)
    r"how (?:loud|loudly|quiet|quietly|soft|softly) (?:is my (?:own )?voice|am i(?: (?:talking|speaking|being))?|"
    r"was (?:i|my voice)|(?:do|did) i sound)"
    r"|(?:what'?s|what is|what was) (?:the )?(?:loudness|volume|level) of my (?:own )?voice"
    r"|(?:what'?s|what is) my (?:voice|speaking|speech) (?:level|volume|loudness)"
    # ("how well do you hear me" is the hearing check's, and on the watch comes to the same answer)
    r"|how (?:loud|loudly) (?:do|can|did|could) you hear me"
    r"|how (?:loud|loudly) (?:am i coming|did i come|do i come) (?:in|through|across)"
    r"|am i (?:(?:talking|speaking) )?(?:loud|loudly) enough(?: for you)?"
    r"|am i (?:(?:talking|speaking|being) )?too (?:loud|loudly|quiet|quietly|soft|softly)"
    # In decibels, which is the answer either way: "How many decibels am I at?"
    r"|how many (?:decibels|dbs?) (?:am i|is my voice|was i|was my voice)(?: (?:at|coming in at|speaking at|talking at))?"
    r"|(?:what'?s|what is|what was) my (?:voice )?(?:level|loudness|volume) (?:coming )?(?:in|through) at"
    r"|(?:what'?s|what is|what was) my (?:level|loudness)"
    r"|how (?:loud|loudly|quiet|quietly|soft|softly) is my (?:own )?voice (?:coming|getting) (?:in|through|across|over)"
    # ("right": _POLITE_END has taken the "now" off "right now" by the time this is asked. And never
    # "right now" beside "right" and "now": two ways to read the same words is 2**n ways to fail on n of
    # them, and a recognizer stuck on a phrase stopped the whole server for it: 0.8 s at 22, found in review)
    r")(?: (?:currently|right|now|at the moment|to you|for you|from here|from this distance|just then))*")
# "Calibrate my mic" is said of Puck's microphone as often as "your mic" is: it is theirs, on their wrist.
_MIC = r"(?:(?:the|your|my|puck'?s) )*(?:mic|mike|microphone)s?(?: (?:gain|sensitivity|volume|level|input))?"
_MIC_STEP = [re.compile(p) for p in (
    rf"(?:turn|crank|bring) {_MIC} (?P<dir>up|down)(?: {_A_BIT})?",
    rf"(?:turn|crank|bring) (?P<dir>up|down) {_MIC}(?: {_A_BIT})?",
    rf"(?P<dir>increase|raise|boost|lower|decrease|reduce) {_MIC}(?: {_A_BIT})?",
    rf"{_MIC} (?P<dir>up|down)(?: {_A_BIT})?",
    rf"(?:make|be) (?:{_MIC} |yourself )?(?:{_A_BIT} )?(?P<dir>more|less) sensitive",
)]
_MIC_SET = re.compile(rf"(?:(?:set|change|put|turn) )?{_MIC} (?:(?:up|down) )?(?:to |at )?(?P<n>\d{{1,2}}(?:\.\d)?)"
                      r"(?: ?(?:db|decibels?))?")
_MIC_ASK = re.compile(rf"(?:what'?s|what is) {_MIC}(?: (?:at|set to|right now|now))*")
_FOR_THE_ROOM = r"(?:for|to) (?:the |this |a )?(?:[\w-]+ )?(?:noise|noisy \w+|room|hood|lab|environment|background)(?: noise)?"
_MIC_CALIBRATE = re.compile(rf"(?:re-?)?calibrate (?:{_MIC}|yourself|your hearing)(?: {_FOR_THE_ROOM})?|"
                            rf"(?:re-?)?calibrate {_FOR_THE_ROOM}|"
                            rf"(?:adjust|tune|adapt|set up) (?:{_MIC}|yourself) {_FOR_THE_ROOM}|"
                            # "Let's do a mic gain check", "calibrate my mic" (2026-12-18): the model got both
                            rf"(?:(?:do|run|start|try) )?(?:(?:a|an|the|another) )?{_MIC} (?:check|test|calibration)|"
                            rf"(?:test|check) (?:the|your|my) (?:mic|mike|microphone)")
_UP = {"up", "louder", "loudly", "increase", "raise", "boost", "speak up", "more", "too quiet", "too soft",
       "i can't hear you", "i cant hear you"}
_POLITE_END = re.compile(r"(?:[\s,]+(?:please|puck|now|for me|thanks|thank you))+$")


# Forgetting the conversation (the memory ring empties). "Clear memory." went to the model, which said
# "I can't clear memory" (2026-12-13). Only unmistakable words: "start over" and "start fresh" are
# lab talk about an experiment (tests/test_sound.py), and this wipes what Puck remembers.
# (Audit: "forget what I said", "delete all of it" after hearing the to-do list, "clean slate": idioms.)
_REMEMBERED = (r"(?:(?:(?:this|our|your|its|puck'?s|current|whole|entire|short[ -]term|working) )*"
               r"(?:conversation|chat|memory|memories|context(?: window)?)(?: (?:history|memory|context))?|"
               r"(?:the |this |our )(?:conversation|chat)(?: history)?)")
_FORGET = re.compile(rf"(?:forget|clear|erase|wipe|reset|delete)(?: out)? {_REMEMBERED}|"
                     r"forget everything|(?:forget|clear|erase|wipe|reset) everything (?:i|we)(?:'ve)? (?:said|talked about|discussed)"
                     r"(?: so far)?|"
                     r"(?:start|begin) (?:a )?(?:new|fresh) (?:conversation|chat)|new conversation|(?:a )?fresh start")


# What it runs on: asked that, the model made something up.
_ABOUT = re.compile(r"(?:what|which)(?: kind of)? (?:(?:voice|speech|text to speech|tts|reasoning|language|large language|ai|chat|"
                    r"speech recognition|voice recognition) )?(?:model|voice|engine|llm|ai)s? (?:are you (?:currently |now )?(?:using|running)(?: on)?|"
                    r"do you (?:currently )?(?:use|run)(?: on)?)|what are you (?:running on|built on|based on)|"
                    r"what(?:'?s| is) your (?:voice |language |reasoning |ai )?(?:model|brain|llm)|what models do you (?:currently )?(?:use|run)(?: on)?")


# What it is and runs on, said other ways (the model made these up: "I do not run a language model",
# "I do not have a microcontroller", 2026-12-13), and with the speech recogniser's slips: "Lawrence
# language model are you running?" (it lost "what large").
_ABOUT_MORE = re.compile(
    r"(?:(?:what|which) )?(?:[\w']+ )?language model (?:are|do) you(?: currently| now)? (?:using|running|use|run)(?: on)?|"
    r"what (?:model|llm|ai|ai model|language model|large language model) are you|"
    r"what are you (?:currently |now )?(?:running|running on|built on|based on|made of|made with|powered by)|"
    r"(?:what|which)(?: kind of| type of)? (?:microcontroller|micro controller|chip|processor|cpu|board|hardware|device|"
    r"computer)(?: are you| do you)(?: currently| now)?(?: (?:using|running|running on|run on|use|built on|"
    r"on|have))?|"
    r"what(?:'?s| is) your (?:hardware|chip|processor|microcontroller|cpu|board)|"
    r"who (?:made|built|created|designed|programmed) you|who are you|what are you|"
    r"(?:are you|is this) (?:chatgpt|gpt|claude|gemini|siri|alexa|qwen|an ai|a robot)")
_ABOUT_MORE = re.compile("(?:" + _ABOUT_MORE.pattern + ")|(?:" + '(?:what|which) (?:language |large language |ai )?model powers you' + ")", _ABOUT_MORE.flags)   # learned: fix 20261221-0401-1
# How much room is left in its memory of the conversation ("how much of your context window is
# remaining?" went to the timers, which said "No timers running", 2026-12-13).
_CTX = r"(?:context(?: window)?|memory|short[ -]term memory|working memory|conversation memory)"
_OWNER = r"(?:your|its|puck'?s)"  # not "the": "what's the context?" is about something else
_MEMORY = re.compile(
    rf"how (?:much|full)(?: of)? (?:is )?{_OWNER} {_CTX}(?: (?:is|are|do you have|have you got))?"
    rf"(?: (?:still|now|right now))*(?: (?:left|remaining|used|used up|free|full|available|filled|taken))?"
    rf"(?: (?:now|right now|so far))?|"
    rf"how much {_CTX} (?:do you have|have you got|is there|are you using|have you used|is|are|remains)"
    rf"(?: (?:still|now))*(?: (?:left|remaining|used|used up|free|full|available))?(?: (?:now|right now|so far))?|"
    rf"how (?:full|big|large) is {_OWNER} {_CTX}(?: (?:now|right now|so far))?|"
    rf"(?:what(?:'?s| is)|check) {_OWNER} {_CTX}(?: (?:usage|use|level|status|size|left))?|"
    rf"(?:is|are) {_OWNER} {_CTX} (?:full|filling up|almost full|getting full|running out)|"
    rf"how much (?:more )?can you (?:remember|hold|keep)(?: in {_OWNER} {_CTX})?")
_FILLERS = re.compile(r"\b(?:uh+|um+|uhm|erm?|hmm+)\b\s*")


# How it reaches the server and which firmware it runs: asked that, the model made something up ("I am
# connected via the lab bench network"; a web search for its own firmware, 2026-12-13).
_ABOUT_NET = re.compile(
    r"(?:how|where) are you (?:currently |now )?(?:connected|connecting|getting online|online)"
    r"(?: to (?:the |my |our )?(?:internet|server|network|wi-?fi|me))?(?: right now| right| now)?|"
    r"(?:what|which)(?: kind of| type of| sort of)? (?:connection|network|wi-?fi|wireless(?: network)?|internet)"
    r"(?: (?:modality|method|type|kind|mode|setup))? (?:are you|is this|do you)(?: currently| now)?"
    r"(?: (?:using|on|connected (?:to|through|over|with)|connecting (?:to|through|over|with)|have))?(?: right now| right| now)?|"
    r"are you (?:on|connected to|using) (?:the |my |our )?(?:home )?(?:network|wi-?fi|lan|internet|funnel|tailscale)|"
    r"what(?:'?s| is) your (?:connection|network|wi-?fi)(?: (?:type|modality|status|setup))?")
_ABOUT_FIRMWARE = re.compile(
    # "what firmware is this", "what version of the software are you running"
    # ("what software is that?" / "what OS is this?" may be about a computer: those need "you")
    r"(?:what|which)(?: (?:version|build|kind|type))?(?: of)?(?: the)? (?:firmware|puck ?os)"
    r"(?: version| build)?(?: number)? (?:are you|do you|is (?:this|it))(?: currently| now)?"
    r"(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    r"(?:what|which)(?: (?:version|build|kind|type))?(?: of)?(?: the)? (?:software|os)"
    r"(?: version| build)?(?: number)? (?:are you|do you)(?: currently| now)?"
    r"(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    # bare "version"/"build" only about "you": "what version is that?" may be about anything
    r"(?:what|which) (?:version|build)(?: number)? (?:are you|do you)(?: currently| now)?"
    r"(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    r"what(?:'?s| is) your (?:current )?(?:firmware|software|os|build)(?: version| build)?(?: number)?|"
    r"what(?:'?s| is) your (?:current |latest )?version(?: number)?(?: now| right now)?|"
    # ("Puck version number? need it for a methods section": "I don't know my version number.", 2026-12-31. The "Puck" is
    # taken for its name being called, and is gone by here.)
    r"(?:(?:(?:what(?:'?s| is)|tell me|give me|i need) )?(?:the |your )?(?:(?:current |exact )?puck(?:'?s)? |(?<=your ))|(?=version number\b))"
    r"(?:current |exact )?version(?: number)?(?: please| again)?(?: (?:i |we )?(?:need|want) (?:it|that)\b.{0,80})?|"
    r"(?:what|which) version (?:of puck )?are you(?: on| running| now)?(?: now| right now)?|"
    r"what(?:'?s| is) your (?:firmware |software |build |app )?version(?: number)?|"
    # the watch's app; "the app" alone may be anyone's, so it needs "you". "What version of the watch are you
    # running?" went to what Puck thinks with, and no number (2026-12-22).
    r"(?:what|which) version of (?:the |your )?(?:puck|watch|(?:(?:puck|watch) )?app) (?:are you|do you)"
    r"(?: currently| now)?(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    r"(?:what|which) version of (?:puck|(?:the |your )?(?:puck|watch) app) is (?:this|it|that)|"
    r"(?:what|which) version (?:is|of puck is) (?:the|your|my) watch(?: app)?(?: (?:on|running|using|at))?"
    r"(?: now| right now| currently)?|"
    r"what(?:'?s| is) (?:the|your|my) watch app(?:'s)? version(?: number)?|"
    r"(?:what|which) app version (?:are you|do you)(?: (?:using|running|on|have|run))?(?: now| right now| right)?|"
    r"what(?:'?s| is) the (?:firmware |software |build )?version(?: number)? (?:of|for) "
    r"(?:that|this|the|your) (?:build|firmware|software|puck ?os)|"
    r"what(?:'?s| is) the (?:firmware|software|build) version(?: number)?|"
    # "... the version number of your operating system" was searched for on the web, "every time" (their note, 2026-12-22)
    r"(?:(?:what(?:'?s| is)|tell me|check) )?the (?:current |latest |newest |exact )?version(?: number)? (?:of|for|on) your "
    r"(?:own )?(?:operating system|software|firmware|os|app|system|code)|"
    r"what(?:'?s| is) your (?:current |latest )?operating system(?: version)?(?: number)?|"
    r"(?:what|which)(?: version of(?: the| your)?)? operating system(?: version)?(?: number)? (?:are you|do you|is (?:this|it))"
    r"(?: currently| now)?(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    r"(?:when|how recently) (?:were you|was your (?:firmware|software)) (?:last )?(?:updated|built|flashed|installed)")


# ---- The screen: brightness, blackout, the flashlight. Whole requests only: "dim the lights" (the
# room's) or "the red light is blinking" (a machine's) are lab talk, never a command.
_SCREEN = r"(?:(?:the|your|puck'?s) )?(?:screen|display)"
_SCREEN_STEP = [re.compile(p) for p in (
    rf"(?P<dir>dim|darken|brighten|lighten) {_SCREEN}(?: (?P<bit>{_A_BIT}))?(?: more)?",
    rf"(?:make|turn) {_SCREEN} (?:(?P<bit>{_A_BIT}) )?(?P<dir>dimmer|darker|brighter|lighter)",
    rf"(?:turn|bring) {_SCREEN} (?P<dir>up|down)(?: (?P<bit>{_A_BIT}))?",
    rf"(?:turn|bring) (?P<dir>up|down) {_SCREEN}(?: (?P<bit>{_A_BIT}))?",
    rf"(?:{_SCREEN} )?(?:(?P<bit>{_A_BIT}) )?(?P<dir>dimmer|darker|brighter)",
    rf"(?P<dir>increase|raise|lower|decrease|reduce) (?:{_SCREEN} )?brightness(?: (?P<bit>{_A_BIT}))?",
)]
_SCREEN_SET = re.compile(rf"(?:(?:set|turn|change|put|make) )?(?:{_SCREEN} |(?:the|your) )?brightness (?:to |at )?"
                         r"(?P<n>\d{1,3})(?: ?(?:%|percent))?|"
                         rf"(?:set|turn|put) {_SCREEN} (?:to |at )?(?P<n2>\d{{1,3}}) ?(?:%|percent)(?: brightness)?")
# "Dim the screen fifty percent" (to the model, which said it couldn't, 2026-12-14). Puck says the level it
# is at now, so either reading of "fifty percent" is heard at once. "By", or brightening, is a change.
_SCREEN_AMOUNT = re.compile(rf"(?P<dir>dim|darken|lower|brighten|lighten) {_SCREEN}(?: brightness)? (?:(?P<how>to|by) )?"
                            r"(?P<n>\d{1,3}) ?(?:%|percent)(?: brightness)?")
_SCREEN_NAMED = re.compile(rf"(?:(?:set|turn|put) )?(?:{_SCREEN} )?(?:to )?(?P<name>max(?:imum)?|full|min(?:imum)?|lowest)"
                           rf" brightness|(?:(?:set|turn|put) )?(?:{_SCREEN} |(?:the|your) )?brightness (?:to |at )?(?:the )?"
                           r"(?P<name2>max(?:imum)?|full|min(?:imum)?|lowest)")
# "Red." or "Night." answering a question must not black the screen out (and stay so): those need "mode"
_BLACKOUT = r"(?:(?:blackout|black out|night|dark ?room|red) mode|blackout)"
_BLACKOUT_ON = re.compile(rf"(?:(?:turn on|switch on|enable|start|switch to|go to|go into|use) (?:the )?)?{_BLACKOUT}(?: on)?|"
                          r"black out (?:the |your )?(?:screen|display)|go dark")
_BLACKOUT_OFF = re.compile(rf"(?:(?:(?:turn|switch|shut) off|disable|exit|leave|end|stop|cancel|kill|quit|no more|"
                           rf"(?:get|come|go) out of) (?:the )?){_BLACKOUT}|(?:turn|switch|shut) (?:the )?{_BLACKOUT} off|"
                           rf"{_BLACKOUT} off|(?:back to |go back to |switch to )?normal (?:screen|display|mode|colou?rs?)"
                           r"(?: mode)?|(?:go |switch )?back to normal|(?:turn|switch) the colou?rs? back on")
_LIGHT = r"(?:flash ?light|torch)"
_FLASHLIGHT_ON = re.compile(rf"(?:(?:turn on|switch on|turn|switch|give me|get me|i need|be|use|put on|(?:put|flip|click)(?=.* on$)|on(?! the\b))(?: on)? "
                            rf"(?:(?:the|a|an|your|my|that|this) )?)?"
                            rf"(?:(?P<c1>white|red) )?{_LIGHT}"
                            rf"(?: (?:in )?(?P<c2>white|red))?(?: on| mode)?|(?:(?:turn|switch)(?: on)?|give me) (?:a |the |my |your )?"
                            r"(?P<c3>white|red) light(?: on)?|(?:the |a )?(?P<c4>white|red) light on")
_FLASHLIGHT_ON = re.compile("(?:" + _FLASHLIGHT_ON.pattern + ")|(?:" + '(?:so|well|okay|ok|and|then|but)? ?(?:he|it|that|this)? ?(?:did|said|says|is|was)? ?white flashlight' + ")", _FLASHLIGHT_ON.flags)   # learned: fix 20261222-0442-1
_FLASHLIGHT_OFF = re.compile(rf"(?:(?:turn off|switch off|stop|kill|end|cancel) (?:the |your )?)(?:{_LIGHT}|light)|"
                             rf"(?:turn|switch) (?:the |your )?(?:{_LIGHT}|light) off|"
                             # ("Shut off the flashlight", "turn that flashlight off": not understood, found by the night's own practice)
                             rf"(?:(?:turn|switch|shut|put|flip|click) (?:off|out)|stop|kill|cut|douse|end|cancel|disable|off(?: with)?|no more) "
                             rf"(?:(?:the|your|my|that|this) )?(?:(?:red|white) )?{_LIGHT}|"
                             rf"(?:turn|switch|shut|put|flip|click) (?:(?:the|your|my|that|this) )?(?:(?:red|white) )?{_LIGHT} (?:off|out|away)|"
                             rf"(?:{_LIGHT}|lights?) off|(?:that'?s|ok(?:ay)?,? that'?s) enough light")

# "Turn off the lights.", "Turn them back on.": which ones, only the conversation knows (Session._that_light).
_THE_LIGHTS = re.compile(
    r"(?:(?:turn|switch|put|shut|flip) )?(?:back )?(?P<a>on|off) (?:again )?LIGHTS|"
    r"(?:(?:turn|switch|put|shut|flip) )?LIGHTS(?: back)? (?P<b>on|off|out)|(?:kill|cut) LIGHTS".replace(
        "LIGHTS", r"(?:all )?(?:the |its |those |these |that |all )?(?:deck )?lights?(?: (?:there|in there|on it|inside))?"))
_TURN_IT = re.compile(r"(?:turn|switch|shut|flip) (?:(?:back )?(?P<a>on|off) IT|IT(?: back)? (?P<b>on|off))|"
                      r"(?:back )?(?P<c>on|off)".replace("IT", r"(?:it|them|that|those|these)(?: all)?"))


def switches_a_light(text: str) -> tuple[str, bool] | None:
    """Told to switch a light, said without whose: ("on" or "off", whether they call it a light). None for anything else.
    ("Turn it off" is one too, right after a light: that is for the conversation to know.)"""
    for said in (text, *_undressed(text, False)):
        said = re.sub(r"(?: again| now)+$", "", _POLITE_END.sub("", _strip_lead(_clean(said))).strip(" ,.!?;:"))
        for pattern in (_THE_LIGHTS, _TURN_IT):
            if (m := pattern.fullmatch(said)) is not None:
                return "on" if "on" in m.groups() else "off", pattern is _THE_LIGHTS
    return None


# ---- Its voice: "change your voice to TARS", "what voices do you have", "speak slower". The name
# is looked up by the session (voices.VoiceBook.find), which knows the voices.
_VOICE_NAME = r"(?P<name>[a-z][a-z0-9' -]{0,40}?)"
_VOICE_SET = [re.compile(p) for p in (
    rf"(?:change|switch|set|turn) (?:your |the )?voice (?:to|into) (?:the |a )?{_VOICE_NAME}(?:'s)?(?: voice)?",
    rf"(?:use|try|switch to|change to|go to|give me) (?:the |a )?{_VOICE_NAME}(?:'s)? voice",
    rf"(?:talk|speak|sound) like (?:the )?{_VOICE_NAME}(?: voice)?",
    rf"(?:be|become) (?:the )?{_VOICE_NAME} (?:voice|now)",
)]
_VOICE_DEFAULT = re.compile(
    r"(?:(?:go|switch|change|get|return|revert) back to|back to|return to|revert to|use|switch to|change to|reset to) "
    r"(?:your |the |my )?(?:normal|default|usual|old|original|regular|own|first) voice|reset (?:your |the )?voice|"
    r"(?:your )?(?:normal|usual|default) voice(?: again)?|"
    # "change your voice back", "...to normal", "switch your voice back to the default" (audit)
    r"(?:change|switch|set|turn|put) (?:your |the )?voice back(?: to (?:normal|(?:the |your )?(?:default|normal|usual|old|"
    r"original|regular)(?: voice| one)?))?|"
    r"(?:change|switch|set|turn) (?:your |the )?voice to (?:normal|(?:the |your )?(?:default|normal|usual|old|original|"
    r"regular)(?: voice| one)?)")
_VOICE_LIST = re.compile(
    r"(?:what|which) (?:other )?voices (?:do you have|can you (?:do|use|speak with|speak in|talk in)|are there|"
    r"are available|have you got|do you know)|(?:list|name) (?:all )?(?:your |the )?(?:other )?voices|"
    r"(?:what|which) (?:other )?voices|do you have (?:any )?other voices")
# Every one of them by name. "List all the names of voices that you have" got three of them, and "tell me all the
# voices Kokoro has" went to the web, which listed Japanese and Spanish voices Puck doesn't have (2026-12-20).
_VOICES_ALL = re.compile(
    r"(?:(?:list|name|tell me|say|read(?: me)?|give me|what are) )?(?:me )?(?:all|every one)(?: of)? (?:the |your )?"
    r"(?:names(?: of)? (?:the |your |all )?)?(?:other )?voices(?: names)?"
    r"(?: (?:that |which )?(?:you (?:have|know|can (?:do|use|speak (?:with|in)))|kokoro (?:has|have)|there are|you've got))?"
    r"|(?:list|name|tell me|say) (?:the |your )?names of (?:all )?(?:the |your )?voices(?: (?:that |which )?you have)?"
    r"|(?:what|which) voices (?:does|do) kokoro have|(?:tell me |list |name )?(?:all )?kokoro'?s voices"
    r"|every voice (?:you have|you know|kokoro has)")
_VOICE_ASK = re.compile(
    r"what(?:'?s| is) (?:this|that|your current|your) voice(?: called)?|(?:what|which) voice is (?:this|that)|"
    r"(?:what|which) voice are you (?:using|in|speaking (?:in|with))(?: now| right now)?|who do you sound like")
_VOICE_SPEED = re.compile(
    r"(?:(?:speak|talk) (?P<bit>a (?:bit|little|lot) |much |way |even )?(?P<dir>slower|faster|quicker|more slowly|"
    r"more quickly)|(?P<dir2>slow down|speed up)(?: (?P<bit2>a (?:bit|little|lot)))?)(?: when you (?:speak|talk))?")
# With an amount ("but double the speed" went to the model, which said it couldn't, 2026-12-13).
# Whose speed: the words make it Puck's, so "speed up the centrifuge" and "set the speed to 3000"
# stay lab talk. Percentages are of the voice's own pace: "speed 100 percent" is its normal.
_YOUR_SPEED = r"(?:your |the )?(?:speaking |talking |voice |speech )?(?:speed|pace)"
_SPEED_TIMES = [re.compile(p) for p in (
    rf"(?P<twice>double|triple) {_YOUR_SPEED}",
    r"(?:speak|talk|go) (?P<twice>twice|two times) as fast",
    r"(?:speak|talk|go) (?:at )?(?P<twice>double) speed",
    rf"(?P<half>half|halve) {_YOUR_SPEED}",
    r"(?:speak|talk|go) (?P<half>half) as fast|(?:speak|talk|go) (?:at )?(?P<half2>half) speed|half speed",
    r"(?:speak|talk|go) (?P<pct>\d{1,3}) ?(?:%|percent) (?P<dir>faster|slower)",
    # ("the speed" and "the pace" may be a shaker's: "slow down the speed by 10 percent" isn't Puck's: a review)
    r"(?P<dir3>slow down|speed up)(?: (?:your (?:voice|speech|talking|speaking|pace|speed)|the (?:voice|speech|talking)))?"
    r"(?: by)? (?P<pct3>\d{1,3}) ?(?:%|percent)",
    r"(?P<dir4>slow|speed) (?:your (?:voice|speech|talking|speaking|pace|speed)|the (?:voice|speech|talking)) "
    r"(?P<way4>down|up)(?: by)? (?P<pct4>\d{1,3}) ?(?:%|percent)",
    r"(?:speak|talk|go) (?P<times>\d(?:\.\d+)?) times (?P<dir2>faster|slower)",
)]
_SPEED_TO = [re.compile(p) for p in (
    # "set the speed to 300" may be a centrifuge's: setting a number needs it to be Puck's own
    r"(?:set|change|put|make|turn) (?:your (?:speaking |talking |voice |speech )?|(?:the )?(?:speaking|talking|voice|speech) )"
    r"(?:speed|pace) (?:to|at) (?P<n>\d{1,3}(?:\.\d+)?)(?: ?(?P<pct>%|percent))?",
    rf"(?:your |speaking |talking |voice )(?:speed|pace) (?P<n>\d{{1,3}}(?:\.\d+)?)(?: ?(?P<pct>%|percent))?",
    r"(?:speak|talk) (?:at )?(?P<n>\d(?:\.\d+)?) ?(?:x|times) speed",
    r"(?:speak|talk) at (?P<n>\d{1,3}) ?(?P<pct>%|percent)(?: speed)?",
)]
_SPEED_NORMAL = re.compile(r"(?:(?:go back to|back to|use|speak at|talk at|at) )?(?:your |the )?(?:normal|regular|usual|default) "
                           r"(?:speed|pace|speaking speed)|reset (?:your |the )?(?:speaking |talking |voice )?(?:speed|pace)|"
                           r"(?:speak|talk) normally")


def parse_voice(text: str) -> Command | None:
    """Puck's own voice. Label: the voice's name as said ("tars"), for voice_set."""
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    if _VOICE_DEFAULT.fullmatch(s):
        return Command("voice_set", label="default")
    if (m := next((m for p in _VOICE_SET if (m := p.fullmatch(s))), None)):
        name, *rest = re.split(r"\s*,\s*|\s+(?:and then|and|then)\s+", m["name"].strip(" '"), maxsplit=1)
        then = None
        if rest and rest[0].strip():
            then = parse(rest[0])  # "change your voice to TARS and set a timer for 5 minutes" (audit)
            if then is None:
                return None  # "...and tell me a joke": not ours to split; the model hears all of it
        if not name or name in ("my", "your"):
            return None
        return Command("voice_set", label=name, then=then)
    if _VOICES_ALL.fullmatch(s):
        return Command("voice_list", text="all")
    if _VOICE_LIST.fullmatch(s):
        return Command("voice_list")
    if _VOICE_ASK.fullmatch(s):
        return Command("voice_ask")
    if _SPEED_NORMAL.fullmatch(s):
        return Command("voice_speed", level=100)
    if (m := next((m for p in _SPEED_TO if (m := p.fullmatch(s))), None)):
        n = float(m["n"])
        pct = n if m.groupdict().get("pct") or n >= 10 else n * 100  # "speed 1.5" is 150 percent; "4" 400
        return Command("voice_speed", level=round(pct))
    if (m := next((m for p in _SPEED_TIMES if (m := p.fullmatch(s))), None)):
        said = {k: v for k, v in m.groupdict().items() if v}
        if "twice" in said:
            factor = 3.0 if said["twice"] == "triple" else 2.0
        elif "half" in said or "half2" in said:
            factor = 0.5
        elif "pct" in said:
            factor = 1 + int(said["pct"]) / 100 * (1 if said["dir"] == "faster" else -1)
        elif "pct3" in said:
            factor = 1 + int(said["pct3"]) / 100 * (1 if said["dir3"] == "speed up" else -1)
        elif "pct4" in said:
            factor = 1 + int(said["pct4"]) / 100 * (1 if said["way4"] == "up" else -1)
        else:
            t = float(said["times"])
            factor = t if said["dir2"] == "faster" else 1 / t if t else 1.0
        return Command("voice_speed", level=round(factor - 1, 3), change=True)
    if (m := _VOICE_SPEED.fullmatch(s)):
        word = m["dir"] or m["dir2"] or ""
        bit = (m["bit"] or m["bit2"] or "").strip()
        step = 0.05 if bit in ("a bit", "a little") else 0.2 if bit in ("a lot", "much", "way") else 0.1
        faster = word in ("faster", "quicker", "more quickly", "speed up")
        return Command("voice_speed", level=step if faster else -step, change=True)
    return None


# ---- Its personality, after TARS's in Interstellar: "set humor to 75 percent", "honesty 90", "be more blunt",
# "no more jokes", "what are your settings?". Label: "humor" or "honesty".
_SETTING = r"(?P<which>humou?r|honesty|candou?r)"
_PERSONA_SET = [re.compile(p) for p in (
    rf"(?:set|change|put|turn|make|dial) (?:your |the |puck'?s )?{_SETTING}(?: setting| level)? (?:to|at|up to|down to) "
    r"(?P<n>\d{1,3})(?: ?(?:%|percent))?",
    rf"{_SETTING}(?: setting| level)?(?: to| at| is)? (?P<n>\d{{1,3}})(?: ?(?:%|percent))?",
)]
_PERSONA_STEP = [re.compile(p) for p in (
    rf"(?:turn|bring|crank|dial) (?:your |the )?{_SETTING}(?: setting| level)? (?P<dir>up|down)(?: (?P<bit>a (?:bit|little|lot)))?",
    rf"(?:turn|bring|crank|dial) (?P<dir>up|down) (?:your |the )?{_SETTING}(?: setting| level)?",
    # "be/get/act" required: "Nicer." or "More serious." on their own are remarks, and these are kept
    r"(?:be|get|act) (?P<bit>a (?:bit|little|lot) |much |way |even )?(?P<more>funnier|sillier|more fun|more playful)",
    r"(?:be|get|act) (?P<bit>a (?:bit|little|lot) |much |way )?(?P<less>less funny|less silly|more serious|less playful)",
    r"(?:be|get) (?P<bit>a (?:bit|little|lot) |much |way )?(?P<blunt>more blunt|blunter|more direct|more candid|more honest)",
    r"(?:be|get) (?P<bit>a (?:bit|little|lot) |much |way )?(?P<tact>more tactful|more diplomatic|gentler|more gentle|less blunt|nicer)",
)]
_NO_JOKES = re.compile(r"no (?:more )?jokes|stop (?:joking|making jokes|with the jokes)|cut (?:out )?the jokes|"
                       r"(?:turn|switch) (?:off|your) (?:the )?(?:humou?r|jokes)(?: off)?")
_PERSONA_ASK = re.compile(
    rf"what(?:'?s| is| are) (?:your |the |puck'?s )?{_SETTING}(?: setting| level)?(?: (?:at|set to))?(?: now| right now)?|"
    r"what(?:'?s| is| are) (?:your|puck'?s) (?:settings|personality(?: settings?)?|humou?r and honesty(?: settings?)?)"
    r"(?: (?:at|set to))?(?: now| right now)?|how funny are you(?: set)?|"
    r"how honest are you(?: set)?")


# ---- Telling voices apart (voiceprint.py): learning the user's voice, and whether to answer only
# them. "Can I train you to detect only my voice?" (2026-12-14) -- Puck said it couldn't; it can,
# within limits. Deliberately not the same words as its own speaking voice above.
_MY_VOICE = r"(?:my|the user'?s|its owner'?s) voice(?: ?print)?"
_VOICE_LEARN = re.compile(rf"(?:learn|remember|memorize|record|train on|study|get to know) {_MY_VOICE}|"
                          rf"(?:learn|train) to (?:know|recognize|recognise|tell) {_MY_VOICE}|"
                          rf"train yourself on {_MY_VOICE}|"
                          rf"(?:re-?)?learn {_MY_VOICE} again")
_ONLY_ME = re.compile(r"(?:only (?:answer|listen to|reply to|respond to)|(?:answer|listen to|reply to|respond to) only)"
                      r" (?:me|my voice|to me)|"
                      r"(?:don'?t|do not) (?:answer|listen to|reply to|respond to) (?:anyone|anybody|everyone|others|"
                      r"other people|anyone else|anybody else)|"
                      r"ignore (?:everyone|anyone|everybody) (?:but|except) me|"
                      r"(?:answer|listen to) (?:me|my voice) only")
_ANYONE = re.compile(r"(?:answer|listen to|reply to|respond to) (?:anyone|anybody|everyone|everybody|us|all of us)"
                     r"(?: again| now)?|"
                     r"(?:stop|don'?t) (?:only )?(?:answering|listening to) (?:just )?me(?: only)?|"
                     r"(?:turn off|switch off|disable) (?:the )?voice ?(?:print|check|recognition)")
_VOICEPRINT_ASK = re.compile(rf"(?:do you know|have you learned|have you learnt) {_MY_VOICE}|"
                             rf"whose voice (?:do you know|have you learned)|"
                             rf"what(?:'?s| is) (?:your )?voice ?print|"
                             rf"(?:can|could) you tell (?:my voice|voices|me) apart|"
                             rf"are you (?:only )?answering (?:only )?me")

# Someone else says six sentences, and Puck says whether it can tell them from the user (2026-12-19:
# "make it an ability I can ask Puck to do, like the other calibration skills"). A request, not a
# question: "can you tell voices apart?" above is answered, not started.
_OTHER_ONE = (r"(?:a |my |our |the |this )?(?:friend|colleague|guest|visitor|labmate|lab mate|"
              r"someone(?: else)?|somebody(?: else)?|another person|other people|(?:a )?second person)")
_GUEST_CHECK = re.compile(
    rf"(?:test|check|try out|try) (?:my |your |the )?voice ?print(?: (?:with|on|against|using) {_OTHER_ONE})?(?: now)?|"
    r"(?:do |run |start )?(?:a |the )?voice ?print (?:test|check)(?: now)?|"
    rf"(?:record|test|check|hear|listen to) {_OTHER_ONE}(?:'?s| else's) voice(?: against mine)?|"
    r"(?:record|test|check|hear|listen to) (?:another|a different|someone else's|somebody else's) (?:person'?s )?voice(?: against mine)?|"
    rf"(?:see|test|check|find out) (?:if|whether) you can tell (?:us|me and (?:my )?\w+|(?:my )?\w+ and me|our voices|"
    rf"(?:my voice|me) from {_OTHER_ONE}(?:'s(?: voice)?)?)(?: apart)?|"
    r"(?:let'?s )?see if you can tell us apart")
_GUEST_END = re.compile(r"(?:(?:i'?m|we'?re|they'?re|all) done|done|finished|that'?s (?:it|all|enough)|enough|"
                        r"exit|quit|stop|cancel|never ?mind|end|leave)"
                        r"(?: (?:the )?(?:voice ?print )?(?:test|check))?(?: (?:now|please|puck|thanks|thank you))*")


def is_guest_end(text: str) -> bool:
    """During a voice check: "done", "that's enough", "stop the test" end it early (and it reports)."""
    return bool(_GUEST_END.fullmatch(_POLITE_END.sub("", _strip_lead(_clean(text))).strip(" .!?,")))


def parse_voiceprint(text: str) -> Command | None:
    """label: "on" or "off" for voiceprint_only."""
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    if _GUEST_CHECK.fullmatch(s):
        return Command("voiceprint_guest")
    if _VOICE_LEARN.fullmatch(s):
        return Command("voiceprint_learn")
    if _ONLY_ME.fullmatch(s):
        return Command("voiceprint_only", label="on")
    if _ANYONE.fullmatch(s):
        return Command("voiceprint_only", label="off")
    if _VOICEPRINT_ASK.fullmatch(s):
        return Command("voiceprint_ask")
    return None


# ---- The weather, from a forecast service (weather.py), never from a web search: asked five times on
# 2026-12-13, three answers were "I couldn't find..." or a page about something else. Whole questions
# only, so "what's the temperature of the water bath" and "is the incubator humid" stay lab talk.
_WEATHER_WORD = r"(?:weather|forecast|temperature|temp|rain|raining|rainfall|snow|snowing|wind|windy|sunrise|sunset)"
_WHEN_WORDS = (r"(?:right now|now|today|tonight|this (?:morning|afternoon|evening)|tomorrow|this week|"
               r"next week|the(?: next| coming)? (?:week|seven days)|"
               r"(?:this |next |the )weekend|"
               r"(?:in |within )?the next (?:\w+ ){0,2}hours?|"   # (it was looked up as a town, 2026-12-22)
               r"(?:on |this |next )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))")
# Not "the week": that is when, not where ("the forecast for the week").
_NOT_A_PLACE = rf"(?!(?:here|there|{_WHEN_WORDS})\b)"
_A_PLACE = r"[a-z][\w .'-]{1,40}?"
_WHERE_WORDS = rf"(?:(?:in|at|for|around|near|out in) {_NOT_A_PLACE}{_A_PLACE})"
# "right" among them because _POLITE_END has already taken the "now" off "right now"
_OUT = r"(?:outside|out there|outdoors|out|here|today|right)"
_BIT = r"(?:\s+(?:like|going to be|gonna be|supposed to be|expected to be))?"
_WEATHER = re.compile(
    rf"(?:what(?:'?s| is)|whats|what are|how(?:'?s| is)|hows) (?:the |your |today'?s |tomorrow'?s )?{_WEATHER_WORD}s?{_BIT}"
    rf"(?:\s+{_OUT})?(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?(?:\s+{_OUT})?|"
    rf"(?:what(?:'?s| is)|how(?:'?s| is)) (?:it|the weather)(?:\s+(?:like|going to be|gonna be|supposed to be))?"
    rf"\s+(?:outside|out there|outdoors)(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:is|will) it (?:be |going to be |gonna be )?(?:really |very |too )?(?:cold|hot|warm|chilly|freezing|nice|humid|cool|muggy|icy)"
    rf"\s+(?:outside|out there|out|outdoors)(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"how (?:cold|warm|hot|windy|wet|rainy) (?:is|will) it(?: be)?(?:\s+{_OUT})?"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:is|will|does) it (?:be |going to |gonna |supposed to |look like )?(?:be )?(?P<wet>rain(?:ing)?|snow(?:ing)?|windy|sunny|wet|dry)(?:\s+(?:outside|out there|at all))?"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:what(?:'?s| is) )?(?:the )?{_WEATHER_WORD}(?:\s+{_WHERE_WORDS})?[\s,]+(?:for |over |during )?{_WHEN_WORDS}|"
    rf"when (?:is|does) (?:the )?(?P<sun>sunrise|sunset|the sun (?:rises?|sets?|comes? up|goes? down))"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:do|will|am) i need (?:a|an|my) (?P<gear>umbrella|coat|jacket)(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?")
# Their own instruments and rooms, however the sentence is built: never the sky.
_NOT_WEATHER = re.compile(r"\b(?:incubator|bath|oven|autoclave|fridge|freezer|hood|shaker|centrifuge|plate|gel|room|"
                          r"medium|media|agar|sample|culture|buffer|reaction|pcr|annealing|melting|denaturation|"
                          r"chamber|greenhouse|bench|box|flask|jar|tube|well|dish|setting|set to|station|"
                          r"heat[- ]?shock|step|extension|incubation|digestion|ligation|q5|taq|phusion|enzyme|bleach|cells?|"
                          r"lab|tank|heat(?:ing)? block|(?:thermo)?cycler|"
                          r"spin|water|ethanol|reaction|protocol|minus|selection|rooting|germination|growth)\b", re.I)
# Pulled out of the sentence afterwards, so neither can be named twice in one pattern.
_PLACE_OF = re.compile(rf"\b(?:in|at|for|around|near|out in) {_NOT_A_PLACE}(?P<place>{_A_PLACE})"
                       rf"(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?(?:[\s,]+{_OUT})?$")
_WHEN_OF = re.compile(rf"\b(?P<when>{_WHEN_WORDS})(?:[\s,]+{_OUT})?$")
# "What's the temperature for EcoRI?" is asked about an enzyme. The forecast service was sent the name as a town's, and
# there are towns called Gibson (2026-12-22). With no day named, a town's temperature is the one "in" it, or "near" it.
_TEMPERATURE_FOR = re.compile(r"\btemp(?:erature)?s?(?: like)? for\b")


# "Is it raining at the lab?" is asked about here: "the lab" went to the forecast service as a town. (In the lab, it is
# the room that is cold.)
_AT_THE_LAB = re.compile(r" (?:(outside)|at|near|around|by) (?:the |my |our )?(?:lab|office|institute|building|work)\b")


def parse_weather(text: str) -> Command | None:
    """label: "" (the weather), "rain", "snow", "dry", "wind" or "sun"; place: a town they named; text: when."""
    whole = _strip_lead(_clean(text))   # "right now": _POLITE_END takes the "now" off
    whole = _AT_THE_LAB.sub(lambda m: f" {m[1]}" if m[1] else "", whole)
    s = re.sub(r" right$", "", _POLITE_END.sub("", whole))   # ("Is it raining right now?" went to the model)
    m = _WEATHER.fullmatch(s)
    if m is None or _NOT_WEATHER.search(s):
        return None
    said = m.groupdict()
    word = said.get("wet") or ""
    if said.get("sun") or re.search(r"\bsun(?:rise|set)\b", s):
        what = "sun"
    elif word.startswith(("rain", "snow", "wet", "dry")) or said.get("gear") == "umbrella" \
            or re.search(r"\b(?:rain|snow)", s):
        what = "dry" if word == "dry" else "snow" if re.search(r"\bsnow", s) else "rain"
    elif word == "windy" or re.search(r"\bwind(?:y)?\b", s):
        what = "wind"
    else:
        what = ""
    place = (p["place"] if (p := _PLACE_OF.search(whole)) else "").strip(" ,.")
    when = (w["when"] if (w := _WHEN_OF.search(whole)) else "").strip()
    if place and not when and _TEMPERATURE_FOR.search(whole):
        return None
    when = re.sub(r"^(?:on|this|next|the next|the coming|the) ", "", when)
    when = {"right now": "now", "week": "week", "seven days": "week", "morning": "today",
            "afternoon": "today", "evening": "tonight"}.get(when, "now" if "hour" in when else when)
    if not when and re.match(r"is it (?:raining|snowing|dry|wet)\b", s):
        when = "now"   # and not "is it going to rain"
    return Command("weather", label=what, place=place, text=when)


# ---- Where it is: "where am I?" went to the model ("you're at the biology lab bench") and to web
# searches for "current location GPS coordinates" (2026-12-13). Its own place, from its address.
_LOCATION = re.compile(
    r"(?:(?:do you know|can you tell me|tell me) )?where (?:am i|are we|are you|is (?:this|the puck))(?: right| (?:right )?now| at the moment)?"
    r"(?: located| in the world)?|"
    r"(?:do you know|can you tell(?: me)?|tell me|figure out|work out) where (?:i am|we are|you are)(?: right| (?:right )?now)?|"
    r"what(?:'?s| is) (?:my|our|your|the puck'?s) (?:current )?(?:location|position|whereabouts)|"
    r"where is (?:my|our|your) (?:current )?location|"
    r"what (?:city|town|country|state|place|area|neighbou?rhood) (?:am i|are we|are you|is this)(?: in)?(?: right now)?|"
    r"(?:locate|find) (?:me|us|my location|where i am|where we are)|"
    r"(?:look up|find|check|use) (?:my|the|our|your) ip(?: address)?(?: (?:and|to) (?:locate me|find me|find (?:my location|where i am)|"
    r"look up (?:my location|where i am)|see where i am))?|"
    r"(?:use|with) (?:my|the|our|your) ip(?: address)? (?:to )?(?:look up|find|work out|figure out) where (?:i (?:am|live)|we (?:are|live))")


def parse_location(text: str) -> Command | None:
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    return Command("location") if _LOCATION.fullmatch(s) else None


_BOTH_SETTINGS = re.compile(rf"(?P<one>.*\b(?:humou?r|honesty|candou?r)\b.*?\d{{1,3}}(?: ?(?:%|percent))?)\s+(?:and\s+)?"
                            r"(?P<two>(?:set |put |turn |make )?(?:your |the )?(?:humou?r|honesty|candou?r)\b.*)")   # _clean took the comma


def parse_personality(text: str) -> Command | None:
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    if (m := _BOTH_SETTINGS.fullmatch(s)):
        # Both at once went to the model, which said it can't change its own settings (2026-12-13)
        one, two = _one_setting(m["one"].strip()), _one_setting(m["two"].strip())
        if one and two and one.kind == two.kind == "persona_set" and one.label != two.label:
            return replace(one, then=two)
        return None
    return _one_setting(s)


def _one_setting(s: str) -> Command | None:
    which = lambda m: "honesty" if m["which"].startswith(("hon", "cand")) else "humor"
    if (m := next((m for p in _PERSONA_SET if (m := p.fullmatch(s))), None)):
        n = int(m["n"])
        return Command("persona_set", label=which(m), level=n) if n <= 100 else Command("persona_range")
    if _NO_JOKES.fullmatch(s):
        return Command("persona_set", label="humor", level=0)
    if (m := next((m for p in _PERSONA_STEP if (m := p.fullmatch(s))), None)):
        said = m.groupdict()
        bit = (said.get("bit") or "").strip()
        step = 5 if bit in ("a bit", "a little") else 30 if bit in ("a lot", "much", "way") else 15
        if said.get("which"):
            return Command("persona_step", label=which(m), level=step if said["dir"] == "up" else -step, change=True)
        if said.get("more") or said.get("less"):
            return Command("persona_step", label="humor", level=step if said.get("more") else -step, change=True)
        return Command("persona_step", label="honesty", level=step if said.get("blunt") else -step, change=True)
    if _PERSONA_ASK.fullmatch(s):
        return Command("persona_ask")
    return None


def parse_screen(text: str) -> Command | None:
    """The puck's screen: "dim the screen", "brightness 40", "blackout mode", "red flashlight",
    "flashlight off". The level in a step is the change, as for the volume."""
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    if (m := _FLASHLIGHT_OFF.fullmatch(s)):
        return Command("flashlight", label="off")
    if (m := _FLASHLIGHT_ON.fullmatch(s)):
        return Command("flashlight", label=m["c1"] or m["c2"] or m["c3"] or m["c4"] or "white")
    if _BLACKOUT_OFF.fullmatch(s):
        return Command("screen_mode", label="normal")
    if _BLACKOUT_ON.fullmatch(s):
        return Command("screen_mode", label="blackout")
    if (m := _SCREEN_SET.fullmatch(s)):
        n = int(m["n"] or m["n2"])
        return Command("screen_brightness", level=n) if 1 <= n <= 100 else Command("screen_brightness_range")
    if (m := _SCREEN_AMOUNT.fullmatch(s)):
        n, up = int(m["n"]), m["dir"] in ("brighten", "lighten")
        if not 1 <= n <= 100:
            return Command("screen_brightness_range")
        if m["how"] == "by" or (up and m["how"] != "to"):
            return Command("screen_brightness", level=n if up else -n, change=True)
        return Command("screen_brightness", level=n)
    if (m := _SCREEN_NAMED.fullmatch(s)):
        name = (m["name"] or m["name2"])[:3]
        return Command("screen_brightness", level={"max": 100, "ful": 100, "min": 1, "low": 1}[name])
    if (m := next((m for p_ in _SCREEN_STEP if (m := p_.fullmatch(s))), None)):
        up = m["dir"] in ("brighten", "lighten", "brighter", "lighter", "up", "increase", "raise")
        big = (m.groupdict().get("bit") or "") in ("a lot", "way", "much")
        small = (m.groupdict().get("bit") or "") in ("a little", "a bit", "a little bit", "a touch", "a tad",
                                                      "slightly", "some")
        step = 40 if big else 10 if small else 20
        return Command("screen_brightness", level=step if up else -step, change=True)
    return None


def about_the_volume(text: str) -> Command | None:
    """What "it" is, right after Puck's volume was asked for or changed: "turn it up to 50%", "make it 7", "a bit more"."""
    s = _POLITE_END.sub("", _strip_lead(_clean(strip_wake(text))))
    if (m := _MORE_OF_IT.fullmatch(s)) is not None:
        s = f"volume {m['n']}%" if m["n"] else f"{m['bit'] or ''} {'louder' if m['way'] in ('more', 'higher', 'up') else 'quieter'}"
    else:
        s, n = _IT_IS_THE_VOLUME.subn(r"\g<verb> your volume", s, count=1)
        if not n:
            return None
    cmd = parse_sound(s.strip())
    return cmd if cmd is not None and cmd.kind == "volume" else None


def parse_whisper(text: str) -> Command | None:
    """Whisper mode: Command("whisper_on"), Command("whisper_off"), Command("whisper_ask", label="why", "what", "how" (to end it) or ""),
    Command("whisper_back", label="on" or "off"): whether a whisper is answered in one, Command("whisper_louder", level=15 or
    -15, 30 or -30 for a lot)."""
    text = _STOP_WHISPERING.sub(r"\g<stop> ", text, count=1)
    text = _NOT_LIKE_THAT.sub("", text, count=1) if _NOT_LIKE_THAT.match(text) else text
    s = _WHISPER_MISHEARD.sub("whisper mode", _POLITE_END.sub("", _strip_lead(_clean(text))))
    if (m := _WHISPER_BACK.fullmatch(s)) and (m["no"] or m["when"]):   # ("whisper back" is only: whisper)
        return Command("whisper_back", label="off" if m["no"] else "on")
    if any(p.fullmatch(s) for p in _WHISPER_OFF):
        return Command("whisper_off")
    if (m := _WHISPER_STEP.fullmatch(s)):
        size = 30 if re.search(r"\b(?:lot|way|much)\b", m["bit"] or m["bit2"] or m["much"] or "") else 15
        up = m["up"] or m["up2"] or m["up3"] or m["up4"]
        return Command("whisper_louder", level=size if up else -size)
    if (m := _WHISPER_ASK.fullmatch(s)):
        return Command("whisper_ask", label="why" if m["why"] or m["why2"] else "what" if m["what"] else "")
    if (m := _HOW_TO_END_IT.fullmatch(s)) and not m["its"]:
        return Command("whisper_ask", label="how")
    so_long = _WHISPER_UNTIL.search(s)
    return Command("whisper_on", label="until" if so_long else "") if any(
        p.fullmatch(s[:so_long.start()] if so_long else s) for p in _WHISPER_ON) else None


def how_to_end_it(text: str) -> bool:
    """While Puck whispers: "how do I get your normal voice back?". (Not "how do I speak normally?": that is about them.)"""
    def asked(said: str) -> bool:
        s = _NORMAL_VOICE_MISHEARD.sub("normal voice", _POLITE_END.sub("", _strip_lead(_clean(said))))
        return (m := _HOW_TO_END_IT.fullmatch(s)) is not None and (not m["its"] or m["you"] is not None or "voice" in s or " you" in m["its"])
    # ("I forgot the magic word. How do I get you to speak up again?")
    *before, last = [p for p in _PIECES.split(text) if p.strip(" .,!?")] or [text]
    return len(text.split()) <= _MOST_WORDS and (asked(text) or asked(last) and all(remarks(p) for p in before) or
                                                 # ("If I want your normal voice later, what do I have to say?")
                                                 _WHAT_DO_I_SAY.fullmatch(_clean(last)) is not None and any(_ITS_NORMAL_VOICE.search(p) for p in before))


_WHAT_DO_I_SAY = re.compile(r"(?:then |so )?what (?:do|should|must|can|would) i (?:have to |need to )?(?:say|do|tell you)(?: (?:then|to you|again))?")
_ITS_NORMAL_VOICE = re.compile(r"\byour (?:normal|regular|usual|real|full|old) voice\b|\b(?:you|your)\b.{0,20}\b(?:whisper(?:ing)?|(?:talk|speak)(?:ing)? normally)\b", re.I)


def out_loud(text: str, alone: bool = True, sure: bool = True) -> bool:
    """While Puck whispers: "normal voice", "you can talk normally again". alone: nothing else was asked with it. sure: not also where it may be
    meant, by its words, and may be about something else: "Can I talk normally?" """
    text = _PLEASE_TOO.sub("", text)
    if _TOLD_OF_A_VOICE.match(_clean(strip_wake(text))):
        return not sure and len(text.split()) <= _MOST_WORDS and "?" not in text and _about_its_voice(text, alone, sure=False) is True
    for said in (text, *_undressed(text, True)):
        s = _POLITE_END.sub("", _strip_lead(_clean(said)))
        if _OUT_LOUD.fullmatch(_NORMAL_VOICE_MISHEARD.sub("normal voice", s)) or alone and _IT_OUT_LOUD.fullmatch(s):
            return True
    if (about_whispering := parse_whisper(text)) is not None:
        return about_whispering.kind == "whisper_off"   # ("You're not whispering.", "Don't whisper back.")
    text = strip_wake(text)
    if not (pieces := [p for p in (_PIECES.split(text) if alone else [text]) if p.strip(" .,!?")]) or len(text.split()) > _MOST_WORDS or \
            any(_UNDER_A_CONDITION.match(p) and not _AT_ONCE.search(p.strip(" .,!")) for p in pieces):
        return False
    if alone and len(pieces) > 1 and _ENOUGH_TALK.fullmatch(_clean(pieces[-1])) and "whisper" in text.lower() and any(map(_THEY_LIKE_IT.search, pieces)):
        return False
    if alone and len(pieces) == 2 and any(_NOBODY_ELSE.fullmatch(_clean(a)) and _SPEAK_UP.fullmatch(_clean(b)) for a, b in (pieces, pieces[::-1])):
        return True   # ("Nobody is here, speak up.")
    # ("We're out of the library, you can talk normally now.", "I can't hear you, use ...": what is only told beside it is no reason to do nothing)
    about = [_about_its_voice(p, alone, sure) for p in pieces]
    if _about_its_voice(text, alone, sure) is True or True in about and False not in about and \
            all(is_it is True or remarks(p) or _CUT_IT_OUT.fullmatch(_clean(p)) for p, is_it in zip(pieces, about)):
        return True
    return alone and len(pieces) > 1 and False not in about and _CUT_IT_OUT.fullmatch(_clean(pieces[-1])) is not None and \
        any(_ITS_WHISPERING.search(p) and (not sure or _THEY_MIND_IT.search(p)) for p in pieces[:-1]) and not any(map(_THEY_LIKE_IT.search, pieces))


_LATER = re.compile(r"(?P<wish>.{4,80}?)[\s,]+(?P<then>(?:but |and )?(?:when(?:ever)?|(?<!\bfor )once|if|after|as soon as|later|tomorrow|tonight|not (?:now|yet)|"
                    # (not "... in a normal voice again", "... at a normal volume": it asked to be told then)
                    r"(?!(?:at|in) (?:an?|your|the) (?:\w+ )?(?:normal|regular|usual|full|real|proper|loud(?:er)?)\b)(?:at|in|by|around) (?:\w+[ -]){0,2}"
                    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|half|noon|midnight|an?|few|couple|minutes?|hours?))\b.{0,120})", re.I)


_ENOUGH_TALK = re.compile(r"(?:stop|quit)(?: (?:it|that|now|please))*")
_NOBODY_ELSE = re.compile(r"(?:there'?s |there is )?(?:nobody|no one|noone)(?:'?s| is)?(?: else)?(?: is)? (?:here|around|left|sleeping|asleep)(?: (?:any ?more|now))?|(?:i'?m|i am|we'?re|we are) (?:all |the only one )?(?:alone|here)(?: (?:now|here))*|"
                          r"(?:they|everybody|everyone)(?:'?s|'?re| is| are| has| have)? (?:all )?(?:gone|left|awake|up|out)(?: now)?")
_SPEAK_UP = re.compile(r"(?:(?:you|we) can )?(?:speak|talk) up(?: (?:now|again|please))*|(?:you|we) can (?:talk|speak)(?: (?:now|again))*")
# "No whispering over there.", "Stop whispering, you two.", "Anna, stop whispering.": that is for somebody else. And "the whispering next door", and Whisper, the speech model
_TO_OTHERS = re.compile(r"\bwhisper\w*(?: please)?,? (?:(?:over|back|down|in) there|next door|behind (?:me|us|you)|outside|upstairs|downstairs|(?:you (?:two|three|guys|girls|boys|all|lot|people)|kids|boys|girls|guys|ladies|gentlemen|everybody|everyone|folks))\b|"
                        r"\b(?:people|students|kids|colleagues|neighbors|they|somebody|someone|others|patients)(?:'?re| are| is)? (?:\w+ )?whispering\b|\bwhisper(?: (?:large|small|medium|turbo|tiny|base))? (?:model|container|server|service|api|transcri\w+|cpp|weights|install\w*)\b", re.I)
_BY_NAME = re.compile(r"^\W*(?P<first>[A-Z][a-z]+), (?=\w)|, (?P<last>[A-Z][a-z]+)[.!?]*$")
_NO_NAME = {*("god jesus christ man dude buddy mate bro please okay ok yes yeah no nope hey hi now well so oh stop enough right fine alright listen look sorry thanks seriously again normally quit turn whisper whispering "
              "and but or if when once that it i we you just normal voice regular usual quiet louder speak talk also too first next later today tonight anyway finally honestly actually really "
              "ugh argh ah aha hm hmm mm um uh er erm eh huh wow cool awesome excellent wonderful lovely perfect great good nice damn dammit damnit hell shit fuck jeez geez gosh whoa ouch yay shoot crap "
              "sir madam sweetheart darling honey dear baby love friend robot computer machine watch assistant done true correct exactly absolutely sure certainly definitely indeed quickly immediately").split()}


def to_others(text: str) -> bool:
    named = _BY_NAME.search(strip_wake(text))
    return _TO_OTHERS.search(text) is not None or named is not None and (said := (named["first"] or named["last"]).lower()) not in _NO_NAME and \
        re.fullmatch(f"{_WAKE_CLEAR}|{_WAKE_WORDY}|{_WAKE_ONLY_ALONE}", said) is None


_IF_YOU_PLEASE = r"if you (?:don'?t mind|please|would|could)"
_AT_ONCE = re.compile(rf"^once (?:more|again|and for all)\b|\b(?:at once|once and for all|for (?:today|tonight|(?:one|1) day))$|^{_IF_YOU_PLEASE}\b", re.I)
_PLEASE_TOO = re.compile(rf"^\W*{_IF_YOU_PLEASE}\b\W+|\W+{_IF_YOU_PLEASE}\W*$", re.I)


def out_loud_later(text: str) -> bool:
    """While Puck whispers: "once I'm home, normal voice", "stop whispering at five". Puck would have to be told then."""
    text = strip_wake(text).strip(" .,!")
    if len(text.split()) > _MOST_WORDS or "?" in text or parse_whisper(text) is not None:   # ("Don't whisper when I whisper.")
        return False
    if _AT_ONCE.search(text):
        return False   # ("Once and for all, stop whispering.", "Normal voice at once.", "That's enough whispering for tonight.")
    first, _, rest = text.partition(",")
    wishes = [rest] if rest and _UNDER_A_CONDITION.match(first) else [m["wish"]] if (m := _LATER.fullmatch(text)) else []
    return any(out_loud(wish, sure=False) for wish in wishes)


_HOW_IT_IS = re.compile(r"(?:i'?m|i am|i was|i have|i'?ve|we'?re|we are|it'?s|it is|that'?s|this is|there'?s|nobody|no one|everyone|everybody|you'?re|you sound|you look|"
                        r"(?:i|we|they)(?: just| all)? left|they'?re|they are|(?:the |my |our )?\w+ (?:is|are) (?:over|gone|done|finished)|i forgot|i (?:can'?t|cannot|don'?t|didn'?t|couldn'?t) (?:\w+ )?(?:remember|hear|understand|know|catch|get|have to))\b")


def remarks(words: str) -> bool:
    """Beside the wish for its voice: is this only told ("I'm wiped", "We're out of the library"), or nothing at all ("damn it")? Nothing is left
    undone then."""
    s = _clean(strip_wake(words))
    return {w.strip(".:-'") for w in _TURNED_ROUND.sub(" ", s).split()} <= _BESIDE_IT | {""} or tells(words) or _HOW_IT_IS.match(s) is not None and \
        "?" not in words and _WANTS.search(s) is None and not _asks_puck(words) and parse_one(words) is None


_PIECES = re.compile(r"[.,;:!?]+\s+|\s+(?:so|because|since|and so|but)\s+", re.I)
_AT_A_PAUSE = re.compile(r"[.,;:!?]+\s+")


def _as_one(words: str) -> str:
    s = _NORMAL_VOICE_MISHEARD.sub("normal voice", _clean(words))
    for said, word in _AS_ONE:
        s = " ".join(said.sub(word, s).split())   # ("use your damn voice": a blank too many, and the next one didn't see it)
    return s


def _about_its_voice(words: str, alone: bool = True, sure: bool = True) -> bool | None:
    """True: nothing in it but that Puck is to have its voice again, or to stop whispering. False: that it is not to. None: something else."""
    plain = _NORMAL_VOICE_MISHEARD.sub("normal voice", _clean(strip_wake(words)))
    if _OUT_LOUD.fullmatch(bare := _POLITE_END.sub("", _strip_lead(plain))):
        return None if sure and _TOLD_OF_A_VOICE.match(plain) else True
    s, turned = _as_one(strip_wake(words)), False
    if _TURNED_ROUND.search(plain) is not None and (still := _TURNED_ROUND.search(s)) is not None:
        s, turned = s[:still.start()] + s[still.end():], True   # ("Don't talk normally yet.")
    said = {w.strip(".:-'") for w in s.split()} - {"", "yet"}
    if said - _WHISPERED - _ENDED - _AS_USUAL - _ITS_VOICE - _BESIDE_IT:
        return None
    hushed, ended, usual = said & _WHISPERED, said & _ENDED, said & _AS_USUAL
    if hushed and _NEED_NOT_END.search(plain):
        return False
    # ("Stop talking out loud." is no wish for it. "Read it, out loud, please." is one only where nothing else is asked)
    its_voice = usual and (said & _ITS_VOICE or "aloud" in usual) and not (ended or hushed) and (alone or "again" in said or usual - {"aloud", "loud"})
    not_to = turned and hushed and not ended and not usual and _RATHER_NOT.search(plain) is not None
    if not (not_to or hushed and ended or its_voice):
        return None
    if turned and not not_to:
        return False
    spoken = " . ".join(_as_one(p) for p in _AT_A_PAUSE.split(strip_wake(words)) if p.strip(" .,!?"))
    if its_voice and _NOT_ITS_VOICE.search(bare):
        return None
    if hushed and ended and not (plainly := _ENDS_WHISPERING.search(spoken)) and _THE_OTHER_WAY.search(spoken):
        return None
    # ("Bring it up to the full volume." may be a flask, and "Put it back in normal mode." a stirrer: a review, 2027-01-01)
    a_thing = its_voice and said & _OF_A_THING and not said & (_TALKING_WORDS | {"you", "your"})
    return None if sure and (a_thing or _THEIR_OWN.search(spoken) or its_voice and (_ABOUT_WHAT.search(spoken) or _MERELY_TOLD.search(plain)) or hushed and ended and not plainly) else True


_ONE_THEN_ANOTHER = re.compile(r"[.,;:!?]+\s+(?:(?:and|also|oh|but|then|plus)\b[\s,]+)*|\s+(?:and|but|then)\s+(?:(?:also|then)\s+)?", re.I)


_IN_ITS_VOICE = re.compile(r"\s+(?:in|with) (?:your|a) (?:normal|regular|usual|full|real|own) (?:speaking )?voice(?: (?:please|this time|again|now))*[.! ]*$", re.I)
_TO_BE_SAID = re.compile(r"\W*(?:(?:please|now|and|ok|okay|(?:can|could|would|will) you(?: please)?)\W+)*(?:repeat|read|say|tell|answer|give|explain|do|try)\b", re.I)


def beside_its_voice(text: str) -> str | None:
    """What else they said, where the first or the last of it is about Puck's voice: "Log that I added the enzyme at noon, and you don't
    need to whisper anymore." None: no part of it is. (Those that begin as an order does are in_one_breath's.)"""
    if len(text.split()) > 3 * _MOST_WORDS:
        return None
    text = strip_wake(text)
    seams = list(_ONE_THEN_ANOTHER.finditer(text))[:12]
    for m in reversed(seams):
        if _about_its_voice(text[:m.start()], alone=False) and not _UNDER_A_CONDITION.match(text[m.end():]):   # ("Normal voice, but not now.")
            return text[m.end():]
    if (m := _IN_ITS_VOICE.search(text)) is not None and _TO_BE_SAID.match(text):
        return text[:m.start()]   # ("Repeat that in your normal voice.")
    for m in seams:
        # ("What's the difference between your whisper and your normal voice?" has nothing behind its "and" that is to be done)
        if _about_its_voice(text[m.end():], alone=False) and not (m[0][0].isspace() and re.match(r"(?:your|the|an?|my|his|her|their|its)\b", text[m.end():], re.I)):
            return None if any(_UNDER_A_CONDITION.match(p) for p in _PIECES.split(text[:m.start()])) else text[:m.start()]
    return None


def parse_sound(text: str) -> Command | None:
    """Puck's own speaker and microphone: "louder", "volume 50", "turn your mic down", "calibrate
    your mic"."""
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    s = _UP_YOUR_VOLUME.sub(lambda m: f"{m['verb']} {'your volume' if m['way2'] or m['what'] == 'your voice' else m['what']} "
                                      f"{m['way'] or m['way2']}", s)
    s = _BY_SO_MUCH.sub(lambda m: f"turn {m['what']} {'up' if m['up'] else 'down'}", s)
    if (m := next((m for p in _VOLUME_STEP if (m := p.fullmatch(s))), None)):
        said = m.groupdict()
        bit = said.get("bit") or said.get("bit2") or ""
        size = 30 if re.search(r"\b(?:lot|way|much)\b", bit) else 8 if bit and "well" not in bit and "all" not in bit else 15
        return Command("volume", level=size if m["dir"] in _UP else -size, change=True)
    if (m := _VOLUME_BY.fullmatch(s)):   # "volume down ten percent": that much less, not ten; "up two": two of ten steps
        n = int(m["n"])   # ("up ten" is all the way, as "up to ten" is; "up by ten" is ten percent)
        n *= 10 if not m["pct"] and (n < 10 or n == 10 and not m["by"]) else 1
        return Command("volume", level=min(100, n) * (1 if m["dir"] == "up" else -1), change=True)
    if (m := _VOLUME_SET.fullmatch(s)):
        if m["n2"] or m["n3"]:
            return Command("volume", level=min(100, int(m["n2"] or m["n3"])))
        n = int(m["n"])
        # "Volume seven" is out of ten, and so is "volume ten", the loudest: it was the quietest, one more than "volume
        # nine" (2026-12-22). The quietest is "volume ten percent" -- and "down to ten", which can't mean the loudest.
        percent = m["pct"] or n > 10 or n == 10 and m["dir"] == "down" and not m["of"]
        return Command("volume", level=min(100, n if percent else n * 10))
    if (m := _VOLUME_NAMED.fullmatch(s)):
        name = (m["name"] or m["name2"] or {"up": "max", "down": "min"}[m["all"] or m["all2"]])[:3]
        return Command("volume", level={"max": 100, "ful": 100, "hal": 50, "min": 10}[name])
    if _VOLUME_ASK.fullmatch(s):
        return Command("volume_ask")
    if _VOICE_LEVEL.fullmatch(s):
        return Command("speech_level")
    if (m := next((m for p in _MIC_STEP if (m := p.fullmatch(s))), None)):
        return Command("mic_gain", level=1 if m["dir"] in _UP else -1, change=True)
    if (m := _MIC_SET.fullmatch(s)):
        gain = float(m["n"])
        # The chip's range is 24-37.5 dB. "Mic 2" is a mishearing, not a request for 24.
        return Command("mic_gain", level=gain) if 23 <= gain <= 38 else Command("mic_gain_range")
    if _MIC_ASK.fullmatch(s):
        return Command("mic_gain_ask")
    if _MIC_CALIBRATE.fullmatch(s):
        return Command("mic_calibrate")
    bare = _FILLERS.sub("", s).strip()  # "what uh large language model..."
    if _MEMORY.fullmatch(bare):
        return Command("memory")
    if (m := _SCREEN_STYLE.fullmatch(bare)) is not None:
        if (m["swarm"] or m["orb"]) and _JUST_A_THING.fullmatch(bare):
            return None
        style = "wave" if m["wave"] else "swarm" if m["swarm"] else "orb" if m["orb"] else "face"
        return Command("screen_style", text=style)
    if _CALIBRATE_ROOM.fullmatch(bare):
        return Command("calibrate_room")
    if _NOISE_ASK.fullmatch(bare):
        return Command("noise")
    if (m := _INSTRUMENT.fullmatch(bare)) is not None:
        return Command("instrument", text="light" if m["light"] else "stir" if "stir" in m[0].lower() else "shaker")
    if _SENSORS_ASK.fullmatch(bare):
        return Command("sensors")
    if _BODIES_DIFFER.fullmatch(bare):
        return Command("abilities", text="differs")
    if _ABILITIES.fullmatch(bare):
        return Command("abilities", text="examples" if _ABILITIES_EXAMPLES.search(bare) else
                       "more" if _MORE_ABILITIES.search(bare) else "")
    if _WIFI_ASK.fullmatch(bare):
        return Command("wifi")
    if _HEALTH_ASK.fullmatch(bare) and not _THEIR_THINGS.search(bare):
        return Command("health")
    if _ABOUT.fullmatch(s) or _ABOUT.fullmatch(bare) or _ABOUT_MORE.fullmatch(bare):
        return Command("about")
    if _HEART_RATE.fullmatch(bare):
        return Command("body", text="heart_rate")
    if _STEPS.fullmatch(bare):
        return Command("body", text="steps")
    if (m := _SENSOR_ASK.fullmatch(bare)) is not None:
        return Command("sensor", text=_SENSOR_MEANT[next(k for k, v in m.groupdict().items() if v)])
    if (m := next((m for p in _ITS_SENSOR if (m := p.fullmatch(bare))), None)) is not None:
        return Command("sensor", text=next(k for k, v in m.groupdict().items() if v))
    if _ASKS_RAW.search(bare) and (use := bodies.raw_only(bare)):
        # A sensor whose numbers say nothing spoken: Puck says what it uses it for (bodies.RAW_ONLY).
        return Command("raw_sensor", text=use)
    if _ASKS_TO_MEASURE.search(bare) and (what := bodies.never_ours(bare)):
        # A reading the watch has the sensor for and no app of ours may ever take (bodies.NEVER_OURS).
        # Said plainly rather than left to the model, which has no way to know it.
        return Command("cant_read", text=what)
    if (m := _SHOW_ME.match(s)) and (cmd := that_paper(s[m.end():])) is not None:
        return cmd   # (shown as its link, on the screen)
    if (m := _PAPER.match(s)) is not None:
        # "send me that paper": which one is the conversation's business, not the parser's.
        if _JUST_PAPER.search(s):
            return None
        what, before = "" if _THAT_PAPER.fullmatch(s) else (m["what"] or m["what2"] or ""), None
        if m["what2"]:      # "the Mullis paper you mentioned"
            before = _ONE_OF_BEFORE.fullmatch(s[m.end("kind2"):].rstrip(" ?.!,"))
        elif what:
            what, before = _of_before(what)
        if (_MINE.search(what) if before else of_theirs(s)) and not _THAT_PAPER.fullmatch(s):
            return Command("lookup_own", text=s)   # no catalogue has it: "my draft", "the paper Dave sent me"
        about = re.search(r"\b" + _PAPER_WORD + r"s?\s+" + _PAPER_ON + r"\s+(?P<x>\S.*)$", s, re.I)
        if about and not before:
            what = about["x"]   # "the latest papers on X": X, not "latest"
        elif m["what2"] and not before and (by := re.search(r"\b" + _PAPER_WORD + r"s?\s+(?:by|from)\s+(?P<x>\S.*)$", s, re.I)):
            what = f"{m['what2']} {by['x']}"   # "the 1987 paper by Mullis"
        what = trimmed(re.sub(r"^\s*" + _PAPER_ON + r"\s+", "", what, flags=re.I), " ,.:;!?-\"'")
        return Command("paper", text=what, label="another day" if before and before["day"] and not what else "")
    if _ABOUT_NET.fullmatch(bare):
        return Command("about_net")
    if _ABOUT_FIRMWARE.fullmatch(bare):
        return Command("about_firmware")
    from . import swap, update_words   # (they make their commands with this module)
    if (cmd := swap.parse(bare)) is not None:
        return cmd
    if (cmd := update_words.parse(bare, text)) is not None:
        return cmd
    if _ANY_UPDATES.fullmatch(bare):
        return Command("about_firmware", text="updates")
    if _WHATS_NEW_EXPLAINED.fullmatch(bare):
        return Command("whats_new", text="explain", label=bare[:LONGEST_COMMAND])   # (label: the question, for the model)
    # (the whole of it too: "what's new in Puck?" had lost its "Puck" as if Puck were being spoken to)
    if _WHATS_NEW.fullmatch(bare) or _WHATS_NEW.fullmatch(_strip_lead(_clean(text))):
        return Command("whats_new")
    if (of := _OF_THE_UPDATE.fullmatch(bare)) is not None:
        return Command("whats_new", text="explain", label=bare[:LONGEST_COMMAND]) if of["does"] else Command("whats_new")
    return Command("forget") if _FORGET.fullmatch(s) else None


# A question's trailing words, which _POLITE_END may have half-eaten ("right now" -> "right").
_TAIL = r"(?:\s+(?:is it|are you|you|on|getting|right|now|at the moment|currently|at all|like|today|please))*"

# The wearer's body, read from the watch (bodies.py): only a whole question about *their* heart
# rate or steps, never "the heart rate of the mouse" or "how many steps in the protocol".
# A reading the watch takes once, when asked (bodies.ASKED_FOR). Light is deliberately not here: "how
# bright is it" and "what's the light level" already parse as the light instrument, which opens the
# sensor, speaks the reading (bodies.say_light) and leaves it on the screen. A second way to the same
# answer is how two of them drift apart.
#
# "What's the pressure in the autoclave?" is not this, and must not become it: the barometer knows
# nothing about an autoclave. Only the air, named as the air.
_SENSOR_ASK = re.compile(
    r"(?:(?:what'?s|what is|how'?s|how is|how many|tell me|check|measure|read|take|give me|get"
    r"|am i|are you)\s+)?(?:me\s+)?(?:the\s+|my\s+)?(?:"
    # ("What's the pressure outside?" was looked up on the web, for a town, 2026-12-21: it is what the watch reads.)
    r"(?P<pressure>(?:air|barometric|atmospheric)\s+pressure(?:\s+(?:outside|outdoors))?|barometer(?:\s+reading)?"
    r"|pressure\s+(?:outside|outdoors)|(?:outside|outdoor)\s+pressure)"
    r"|(?P<skin_temperature>skin\s+temp(?:erature)?|wrist\s+temp(?:erature)?)"
    r"|(?P<cadence>(?:step\s+)?cadence|steps?\s+(?:a|per)\s+minute|step\s+rate)"
    r"|(?P<heading>heading|compass(?:\s+(?:reading|bearing))?|bearing"
    r"|which\s+way\s+(?:am\s+i|i'?m|are\s+you|you'?re)\s+(?:facing|pointing|headed))"
    r"|(?P<on_wrist>on\s+(?:my|your)\s+wrist|off\s+(?:my|your)\s+wrist)"
    r")(?:\s+(?:here|now|right now|please|at the moment|in here))*\s*[?.!]*", re.I)
# The same, named as Puck's own: "What barometric pressure do your sensors show?" (2026-12-21) reached the model,
# which said it had no barometer. With "your sensors" or "do you read" in it a bare "pressure" is the air's too: nothing
# else of Puck's has one. The whole question again, so "what pressure do you have for the short column" stays theirs.
_A_READING = (r"(?:(?P<pressure>(?:(?:air|barometric|atmospheric|ambient)\s+)?pressure)"
              r"|(?P<skin_temperature>(?:skin|wrist)\s+temp(?:erature)?)|(?P<cadence>(?:step\s+)?cadence)"
              r"|(?P<heading>heading|bearing))")
_ITS_SENSORS = r"your\s+(?:own\s+)?(?:(?:watch|built-in|pressure)\s+)?(?:sensors?|barometer|compass)"
_RIGHT_NOW = r"(?:\s+(?:right|now|here|at the moment|in here|today|please))*\s*[?.!]*"
_ITS_SENSOR = [re.compile(p + _RIGHT_NOW, re.I) for p in (
    rf"(?:what|which)\s+{_A_READING}\s+(?:do|does|can|are|is)\s+(?:you|your\s+watch|{_ITS_SENSORS})\s+"
    rf"(?:have|get|getting|read|reading|measure|measuring|see|seeing|sense|sensing|show|showing|detect|detecting)"
    rf"(?:\s+(?:on|from|with|by)\s+{_ITS_SENSORS})?",
    rf"(?:(?:what'?s|what is|tell me|give me|get|read|check)\s+)(?:me\s+)?(?:the\s+|your\s+)?{_A_READING}(?:\s+reading)?"
    rf"\s+(?:on|from|with|by|according to)\s+{_ITS_SENSORS}",
    r"what\s+(?:does|do)\s+(?:your|the)\s+(?:(?P<pressure>barometer|(?:pressure|barometric)\s+sensor)|(?P<heading>compass))\s+"
    r"(?:say|read|show)",
)]
_SENSOR_MEANT = {"pressure": "pressure", "skin_temperature": "skin_temperature",
                 "cadence": "cadence", "heading": "heading", "on_wrist": "on_wrist"}
# Asking Puck to take a reading, rather than talking about one. "What does blood oxygen measure?" is a
# question about the world; "what's my blood oxygen" is a request to the watch.
# Anchored, because the verb has to be the shape of the request and not a word in it: "what does blood
# oxygen measure" is a question about the world and contains "measure".
_ASKS_TO_MEASURE = re.compile(
    r"^\W*(?:(?:can|could|will|would)\s+you\s+)?"
    r"(?:what'?s|what is|how'?s|how is|tell me|check|measure|read|take|give me|get)\b", re.I)
# Asking about one of Puck's own raw sensors. "What does ... say" belongs here and not above: with it
# above, "what does blood oxygen measure" became a sentence about the watch. Here it is safe, because
# bodies.RAW_ONLY only matches a sensor named as Puck's own ("your accelerometer").
_ASKS_RAW = re.compile(
    r"^\W*(?:(?:can|could|will|would)\s+you\s+)?"
    r"(?:what(?:'?s| is| does| do)|how'?s|how is|tell me|check|measure|read|take|give me|get)\b", re.I)
# "What's new with the latest update?" -- Puck's own release notes, which are beside its code and are
# not on the web. Asked this, it searched, found a React component editor that happens to be called
# Puck, and said so (2026-12-18 19:24). Honest, and nothing to do with the question.
# Its updates summed up or explained, in plain words, from its own notes (session: the model, given them). "Summarize
# briefly all the updates", "tell me what your latest updates mean" and "what's your latest software and what are the
# newest updates?" went to the model, which searched the web and found a web editor called Puck, or said it had no
# update information to share (2026-12-20 and 2026-12-21). Bare, with nothing after "updates":
# "summarize the updates on the outbreak" is about the outbreak.
_LATEST = r"(?:(?:most\s+)?recent\s+|latest\s+|last\s+|newest\s+|new\s+)?"
# "The updates" can only be Puck's, said bare; "the changes", "these fixes" may be a protocol's, or anything just talked
# of ("explain the changes" and "walk me through the changes" were taken for its notes: a review): those only as its own.
_ITS_UPDATES = (r"(?:(?:the|your|puck'?s)\s+" + _LATEST + r"(?:updates?|releases?|release notes|patch notes)"
                r"|(?:your|puck'?s)\s+" + _LATEST + r"(?:changes|fixes|improvements))")
_WHATS_NEW_EXPLAINED = re.compile(
    rf"(?:can you\s+|could you\s+|please\s+)?(?:summari[sz]e|sum up|explain|go over|break down|tell me about)"
    rf"\s+(?:briefly\s+|quickly\s+|simply\s+)?(?:for me\s+)?(?:all\s+(?:of\s+)?)?{_ITS_UPDATES}"
    rf"(?:\s+(?:briefly|quickly|simply|for me|in plain (?:words|english)))*\s*[?.!]*"
    rf"|(?:tell me |explain |say )?what\s+{_ITS_UPDATES}\s+(?:mean|do|are for|are about|did)(?:\s+for me)?\s*[?.!]*"
    rf"|what\s+do(?:es)?\s+{_ITS_UPDATES}\s+mean(?:\s+for me)?\s*[?.!]*"
    rf"|what(?:'?s| is)\s+your\s+(?:latest|newest|new|current)\s+(?:software|build|release|update)"
    rf"(?:\s+and\s+what(?:'?s| is| are| were)\s+{_ITS_UPDATES})?\s*[?.!]*", re.I)
# ...and what is in the one that is coming, or what it will do: "the update", with nothing of what _WHATS_NEW knows.
_OF_THE_UPDATE = re.compile(
    rf"what(?:'?s| is| was)\s+(?:(?:new|different)\s+)?in\s+(?:{_ITS_UPDATES}|the\s+new\s+version)\s*[?.!]*"
    rf"|(?P<does>what\s+(?:does|do|did|will|would)\s+(?:{_ITS_UPDATES}|the\s+new\s+version)\s+(?:do|change|bring|fix|add|include|contain)"
    r"(?:\s+for me)?)\s*[?.!]*", re.I)
# Whether there are any to be had: "Any new updates for you to download?" was searched for on the web, which has the release
# notes of other assistants (2026-12-24). Nothing of anybody else's behind it: "any updates on the gel", "for the OT-2".
_ITS_SOFTWARE = (r"(?:puck(?: (?:app|o\.?s\.?|software))?|(?:my|the) watch(?: app)?|your (?:own )?code|(?:your|puck'?s|the) (?:own )?"
                 r"(?:software|firmware|system|operating system|o\.?s\.?|app))")
# (a new version may be anything's, talked of a moment ago: only Puck's own, named)
_AN_UPDATE = (r"(?:(?:(?:software|firmware|system|app|puck) )?updates?|(?:newer|new|later|more recent) (?:versions?|releases?|builds?)"
              rf"(?= (?:for|of|to|on) (?:you(?:rself)?|{_ITS_SOFTWARE})\b))")
_THE_LATEST = r"the (?:very )?(?:latest|newest|current|most recent) (?:version|release|build|software|firmware|update)s?"
_ITS_OWN_ONES = (rf"(?: (?:(?:right )?now|today|yet|out|out there|available|waiting|pending|ready|(?:for|of|to|on) (?:you(?:rself)?|{_ITS_SOFTWARE})|"
                 r"(?:that )?(?:you|i) (?:can|could|should|need to|have to) (?:download|install|get)|"
                 r"to (?:be )?(?:download|install|get)(?:ed)?))*")
_ANY_UPDATES = re.compile(
    r"(?:(?:(?:(?:tell me|let me know|do you know|check|see) )?if there(?:'?s| is| are)|(?:are|is) there|(?:do|did) you (?:have|get|need|want|see|know of)|"
    rf"have you got|got) (?:any |an |a |some |the )?|any |some )(?:(?:new|newer|more|other|recent|latest) )*?{_AN_UPDATE}{_ITS_OWN_ONES}"
    rf"|(?:are you|is {_ITS_SOFTWARE}) (?:(?:all|fully|completely|currently|still) )*(?:up to date|updated|on {_THE_LATEST}|"
    rf"(?:running|using) {_THE_LATEST})(?: (?:right )?now| today)?|is (?:this|that) {_THE_LATEST} of (?:you|puck)"
    rf"|do you have {_THE_LATEST}|do you (?:need|have|want) (?:to be updated|to update|updating)(?: yourself)?(?: now)?"
    rf"|(?:check|look|search)(?: online)? for (?:(?:any|an|a|the|your|new|newer|latest) )*{_AN_UPDATE}{_ITS_OWN_ONES}"
    rf"|(?:(?:do|can) you )?(?:update (?:yourself|{_ITS_SOFTWARE})|(?:get|download|install|fetch) (?:(?:any|the|your|own|new|latest|available) )*updates?)"
    r"(?: (?:by yourself|yourself|on your own|automatically|now))?"
    # (all by itself, and "Update Puck.": "I don't know what you'd like updated", with a new watch app waiting, 2026-12-24)
    r"|(?:(?:self|auto)[- ]?)?updates?(?: now)?"
    # (and how the last one went, or when the next one will)
    rf"|(?:did|has|have|is|was) (?:(?:the|your|my|that|this) (?:(?:last|latest|new|watch|app|software) )*update|{_ITS_SOFTWARE}) (?:(?:already|all) )?"
    r"(?:go(?:ne)? (?:in|through)|work(?:ed)?|install(?:ed)?|finish(?:ed)?|happen(?:ed)?|succeed(?:ed)?|successful|done|in|through|complete[d]?|(?:been |get )?updated?)(?: (?:yet|already|now|okay|ok))?"
    r"|(?:did|have) you (?:(?:already|just) )?updated?(?: yourself)?(?: (?:yet|already|today))?|(?:should|shall|can|do|must) (?:i|we) (?:(?:need|have) to )?update(?: you)?(?: now)?"
    rf"|when (?:will|do|does|are|is) (?:you|the (?:next |new )?update|{_ITS_SOFTWARE}) (?:going to )?(?:be )?(?:updat(?:e|ed|ing)(?: yourself)?|go(?:ing)? in|happen(?:ing)?|start(?:ing)?|installed)(?: next)?")
_FOR_THEM = re.compile(r"\bfor (?:me|us)\b", re.I)
# Puck by name, or as what it runs: "in the Puck OS", "with you", "about your software". And when: "today", "since
# yesterday". What is new or updated in Puck, or bare and lately, is its own notes': "What is the latest with the Puck
# OS?" and "What was updated today?" were searched for on the web, which knows another Puck (2026-12-21). What is
# new in anything else ("in plant biotech", "in the protocol") isn't.
_PUCK_ITSELF = (r"(?:you(?:rself)?|(?:the\s+)?puck(?:'?s)?(?:\s+(?:o\.?s\.?|app|watch app|software|code|server|system|itself))?"
                r"|(?:your|the)\s+(?:watch app|puck app)"
                r"|your\s+(?:own\s+)?(?:o\.?s\.?|operating system|app|software|firmware|code|server|system))")
_LATELY = (r"(?:\s+(?:today|yesterday|tonight|lately|recently|overnight|this (?:morning|afternoon|evening|week|month)|"
           r"last (?:night|week|month)|since (?:yesterday|last (?:night|week|month|time)|(?:mon|tues|wednes|thurs|fri|satur|sun)day)))")
_IN_PUCK = rf"(?:\s+(?:in|with|on|about|for|to|of)\s+{_PUCK_ITSELF})"
_WHATS_NEW = re.compile(
    rf"(?:so\s+)?(?:(?:what'?s|what is|tell me what'?s|anything|is there anything)\s+(?:new|different|changed|(?:been\s+)?updated)"
    rf"(?:{_IN_PUCK}{_LATELY}?|{_LATELY})"
    rf"|(?:what'?s|what is|tell me)\s+the\s+latest{_IN_PUCK}{_LATELY}?"
    rf"|what(?:'?s| has| have| was| were| got| did (?:they|you) get)?\s+(?:(?:been|they|you|just)\s+)*"
    rf"(?:changed|updated|upgraded|improved|fixed|added)(?:{_IN_PUCK}{_LATELY}?)"
    rf"|what(?:'?s| has| have| was| were| got)?\s+(?:been\s+)?(?:changed|updated|upgraded){_LATELY})\s*[?.!]*|"
    r"(?:(?:so )?what'?s|what is|what|tell me|anything)\s+(?:new|changed|different|has changed)"
    r"(?:\s+(?:with|in|about|since)\s+(?:the\s+|your\s+|this\s+)?"
    r"(?:latest|last|newest|recent|new)?\s*(?:update|release|version|build|patch)?)?\s*[?.!]*"
    r"|(?:what|which)\s+(?:did|have)\s+you\s+(?:just\s+)?(?:change|changed|update|updated|fix|fixed)"
    r"[^?.!]*[?.!]*"
    r"|(?:read me |what are |tell me )?(?:your |the )?(?:patch|release|update)\s*notes"
    r"(?:\s+for\s+(?:the\s+)?(?:latest|last|newest)(?:\s+(?:release|update|version))?)?\s*[?.!]*"
    r"|(?:what'?s|what is)\s+in\s+(?:the\s+)?(?:latest|last|newest)\s+(?:update|release|version)\s*[?.!]*"
    # "Tell me all your recent updates" (2026-12-18 11:14, the first time it was asked, and the one
    # way of asking the fix that evening did not reach): the notes named by what is in them.
    # (named as Puck's own: "what are the latest changes" may be about the protocol they are talking of)
    r"|(?:tell me|what are|what were|what'?s|what is|list|give me|read me|show me)\s+(?:about\s+)?(?:all\s+(?:of\s+)?)?"
    r"(?:your|puck'?s)\s+(?:(?:most\s+)?recent|latest|last|newest|new)\s+"
    r"(?:updates?|changes|releases?|fix(?:es)?|patch(?:es)?|improvements|features)\s*[?.!]*"
    r"|what\s+(?:did|does|has)\s+(?:the|your|this)\s+(?:latest|last|newest|new|recent)\s+"
    r"(?:update|release|version|build|patch)\s+(?:change|changed|do|done|add|added|fix|fixed|bring|brought|include)"
    r"(?:\s+(?:in|to|for|about)\s+you)?\s*[?.!]*"
    # "What's the latest updates?", asked straight after "what version are you running": it went to the model,
    # which searched the web for Puck's changelog. Bare -- no "on the election" after it -- it can only be Puck's.
    r"|(?:what'?s|what is|what are|what were)\s+(?:the|your)\s+(?:(?:most\s+)?recent|latest|last|newest)\s+"
    r"(?:updates?|changes|releases?)\s*[?.!]*"
    # "What were the latest updates to your operating system?" (2026-12-22, with a note that Puck looks on the web for
    # this every time): with what is Puck's named behind them.
    r"|(?:(?:tell me|what are|what were|what'?s|what is|list|give me|read me|show me)\s+)?(?:about\s+)?(?:all\s+(?:of\s+)?)?"
    r"(?:the|your)\s+(?:(?:most\s+)?recent\s+|latest\s+|last\s+|newest\s+|new\s+)?"
    rf"(?:updates?|changes|releases?|fix(?:es)?|improvements|features){_IN_PUCK}{_LATELY}?\s*[?.!]*"
    r"|(?:have you been|were you|did you get)\s+(?:updated|upgraded|an update|an upgrade)"
    r"(?:\s+(?:recently|lately|today|again|since \w+))?\s*[?.!]*"
    r"|(?:your |the )?changelog\s*[?.!]*", re.I)
_HEART_RATE = re.compile(
    r"(?:(?:what'?s|what is|how'?s|how is|tell me|check|measure|read|take|give me|get)\s+)?"
    r"(?:me\s+)?my\s+(?:heart\s*rate|pulse|bpm|heartbeat)(?:\s+(?:now|right now|please|at the moment))?\s*[?.!]*"
    r"|what'?s my heart\s*rate (?:at|right) now\s*[?.!]*"
    # (always theirs: Puck's own draft for these took "What is a pulse?" as well, 2026-12-26)
    r"|how\s+fast(?:'?s| is)\s+my\s+(?:heart(?:\s*rate)?|pulse)(?:\s+(?:beating|going|right now))*\s*[?.!]*"
    r"|how\s+many\s+beats\s+(?:per|a)\s+minute\s+(?:am\s+i\s+(?:at|doing)|is\s+my\s+heart\s+(?:at|beating|doing))(?:\s+right now)?\s*[?.!]*",
    re.I)
_STEPS = re.compile(
    r"(?:how many steps (?:have i|did i|i'?ve)\s+(?:taken|take|done|walked|did)(?:\s+today)?"
    r"|(?:what'?s|what is|tell me|check)\s+my\s+step\s*count(?:\s+today)?"
    r"|(?:how many|my)\s+steps\s+today)\s*[?.!]*", re.I)

# "Show the wave" / "use the swarm" / "bring your face back": what the screen does while Puck
# talks and listens. The whole sentence must be the request ("the bacteria swarm" is not).
# Everyday nouns that are also names for a style: alone ("Planet.", an answer) or as any old one
# ("show me a ball") they aren't about the screen. "Use the globe" and "cloud mode" are.
_JUST_A_THING = re.compile(
    r"(?:(?:show|give)\s+(?:me\s+)?(?=a\s)|let me see\s+(?=a\s)|let'?s (?:see|have)\s+(?=a\s))?(?:(?:a|the)\s+)?"
    r"(?:particles?|dots|constellation|sphere|globe|ball|cloud|point cloud|nebula|planet|hologram)\s*[?.!]*", re.I)
_SCREEN_STYLE = re.compile(
    r"(?:(?:please\s+)?(?:show|use|switch to|go to|give me|turn on|bring back|bring|try|let'?s try|"
    r"let'?s see|let me see|let'?s use|let'?s have|see|have)\s+)?"
    r"(?:me\s+)?(?:the\s+|your\s+|a\s+)?"
    r"(?:(?P<wave>wave(?:form)?|bars?|oscilloscope|equali[sz]er|voice bars?|quiet (?:mode|screen|style))"
    r"|(?P<swarm>swarm|swarm face|particles?|particle face|dots|dot face|constellation)"
    r"|(?P<orb>orb|sphere|globe|ball|cloud|point cloud|nebula|planet|hologram)"
    r"|(?P<face>face|phage|animation|animated face|normal face|usual face))"
    r"(?:\s+(?:mode|style|screen|back|again|instead))*"
    + _TAIL + r"\s*[?.!]*", re.I)
# "Calibrate room noise": a deliberate minute of the room, measured and kept, unlike the
# off-the-cuff "how loud is it?".
_CALIBRATE_ROOM = re.compile(
    r"(?:calibrate|measure|check|assess|profile|test)\s+"
    r"(?:the\s+|this\s+|your\s+|my\s+)?(?:room|background|ambient|bench|lab)\s*"
    r"(?:noise|sound|level|levels)?"
    r"|(?:calibrate|measure)\s+(?:the\s+)?(?:noise|sound)\s*(?:level|floor)?"
    r"(?:\s+(?:in\s+)?(?:here|the room))?"
    + _TAIL + r"\s*[?.!]*", re.I)
# "How loud is it in here?": measured, in dBFS, never a guess about the room.
_NOISE_ASK = re.compile(
    r"(?:how\s+(?:loud|noisy|quiet)\s*(?:is\s*)?(?:it|the room|things)?(?:\s+in\s+here)?"
    r"|what(?:'?s| is)\s+(?:the\s+)?(?:background\s+|room\s+|ambient\s+)?"
    r"(?:noise|sound|room)\s*(?:level|floor)?"
    r"|(?:background\s+|room\s+)?noise\s+level"
    # The level in decibels, which is what Puck answers with anyway: "Can you read the decibels in the room right
    # now?" went to the model, which said it had no microphone (a replay of 2026-12-22, run 2026-12-25).
    r"|(?:(?:can|could|will|would)\s+you\s+)?(?:read|tell\s+me|give\s+me|check|measure|take)\s+(?:me\s+)?"
    r"(?:the\s+|a\s+)?(?:decibels?|dbs?|db\s*a|sound|noise)(?:\s+(?:level|reading|meter))?"
    r"(?:\s+(?:in|of)\s+(?:the\s+|this\s+)?(?:room|lab|here|bench))?"
    r"|what(?:'?s| is| are)\s+(?:the\s+)?(?:decibels?|dbs?|db\s*a)(?:\s+(?:level|reading))?"
    r"(?:\s+(?:in|of)\s+(?:the\s+|this\s+)?(?:room|lab|here|bench))?"
    r"|how\s+many\s+decibels?(?:\s+(?:is|are)\s+(?:it|the\s+room))?(?:\s+in\s+here)?"
    r"|how\s+much\s+(?:background\s+)?noise(?:\s+is\s+there)?)"
    + _TAIL + r"\s*[?.!]*", re.I)
# The watch's sensors as instruments: how fast a shaker or a stir plate really goes, how much light there is.
# Only what it is now: "how fast should the shaker go for Agro?" is a question for the brain.
_PLATE = r"(?:the\s+|this\s+|that\s+|my\s+|our\s+)?(?:orbital\s+shaker|incubator\s+shaker|shaking\s+incubator|shaker|" \
         r"(?:magnetic\s+)?stirrer|stir(?:ring)?\s*(?:plate|bar))"
_SPEED = r"(?:speed|rpms?|r\.?\s?p\.?\s?m\.?s?)"
_INSTRUMENT = re.compile(
    rf"(?:how\s+fast\s+is\s+{_PLATE}(?:\s+(?:going|shaking|running|spinning|stirring|turning|moving))?"
    rf"|(?:what|which)(?:'?s|\s+is)?\s+(?:the\s+)?{_SPEED}\s+(?:is|of)\s+{_PLATE}(?:\s+(?:at|on|going|running|running at|going at|spinning at))?"
    rf"|(?:(?:what(?:'?s|\s+is)|measure|check|read|clock|get|show me|tell me)\s+)?{_PLATE}(?:'?s)?\s+{_SPEED}"
    rf"|(?:measure|check|read|clock|get|tell me)\s+(?:the\s+)?{_SPEED}\s+of\s+{_PLATE}"
    rf"|(?:measure|clock)\s+{_PLATE}"
    # ("in the room": "What's the brightness in the room right now?" went to a web search, 2026-12-21)
    r"|(?P<light>how\s+(?:bright|light|dark)\s+is\s+(?:it|the light|the room|this room)(?:\s+(?:in here|over here|here|there|in (?:this|the|my) (?:room|lab)|on (?:this|the) (?:shelf|bench)))?"
    r"|how\s+much\s+light\s+(?:is\s+there|is\s+here|is\s+it|do\s+(?:my|the)\s+plants\s+(?:get|have))(?:\s+(?:in here|over here|here|on (?:this|the) (?:shelf|bench)))?"
    r"|how\s+many\s+lux(?:\s+(?:is\s+it|is\s+this|are\s+there))?(?:\s+(?:in here|over here|here))?"
    r"|(?:(?:what(?:'?s|\s+is)|measure|check|read)\s+)(?:the\s+)?(?:current\s+)?(?:light(?:\s+(?:level|intensity|meter))?|lux|brightness)(?:\s+(?:in here|over here|here|in (?:this|the|my) (?:room|lab)|on (?:this|the) (?:shelf|bench)))"
    r"|(?:(?:what(?:'?s|\s+is)|check|read|open|show me|tell me|give me)\s+)?(?:the\s+)?(?:current\s+)?(?:light|lux)\s+(?:levels?|intensity|meter|reading)(?:\s+(?:in here|over here|here|in (?:this|the) room|(?:on|at) (?:this|the|my) (?:shelf|bench)))?|measure\s+the\s+light))"
    + _TAIL + r"\s*[?.!]*", re.I)
# "What sensors do you have access to currently on the watch?" "I can't access any" (the model, 2026-12-17).
_SENSORS_ASK = re.compile(
    r"(?:(?:what|which)\s+(?:kinds? of\s+)?(?:sensors?|instruments?)\s+(?:do you have|have you got|can you (?:use|read|access|see)|are (?:there|you using|(?:on|in) (?:the|this|my|your) watch)|"
    r"does (?:the|this|my) watch have)|(?:list|tell me)\s+(?:all\s+)?(?:the\s+|your\s+)(?:sensors?|instruments?))"
    r"(?:\s+(?:access(?:\s+to)?|available|got|to))*(?:\s+(?:currently|right now|now))?(?:\s+(?:on|in|from)\s+(?:the|this|my|your)\s+(?:watch|wrist))?"
    + _TAIL + r"\s*[?.!]*", re.I)
# "What can you do?": the list, generated from what Puck can really do (abilities.py).
_ABILITIES = re.compile(
    # "What can you currently do?", "Tell me what you can do." (2026-12-20: both went to meant.py's second look)
    r"(?:(?:tell\s+me\s+)?what\s+(?:else\s+)?(?:can|could)\s+you\s+(?:currently\s+|actually\s+|really\s+|now\s+)?do"
    r"|(?:(?:tell|remind)\s+me\s+)?what\s+(?:else\s+)?you\s+(?:can|could)\s+(?:currently\s+|actually\s+|really\s+)?do"
    r"|(?:tell|remind)\s+me\s+what\s+(?:else\s+)?you(?:'?re|\s+are)\s+(?:able\s+to\s+do|capable\s+of)"
    r"|what\s+(?:else\s+)?are\s+you\s+(?:able\s+to\s+do|capable\s+of)"
    r"|(?:tell\s+me\s+|list\s+)?(?:everything|all\s+(?:the\s+)?things|all)\s+(?:that\s+)?you\s+(?:can|could)\s+do"
    r"|what\s+(?:are\s+)?(?:your|all\s+your)\s+(?:abilities|skills|features|functions|commands|"
    r"powers|tricks)"
    r"|what\s+(?:do|should)\s+I\s+(?:say|ask)(?:\s+you)?"
    r"|(?:list|tell\s+me)\s+(?:all\s+)?(?:your\s+)?(?:abilities|skills|features|functions|commands)"
    r"|help)"
    r"(?:,?\s+(?:with\s+(?:an?\s+|some\s+)?examples?|in\s+detail|and\s+how\s+(?:do\s+i|to)\s+ask(?:\s+for\s+(?:it|them))?))?"
    + _TAIL + r"\s*[?.!]*", re.I)
_MORE_ABILITIES = re.compile(r"\b(?:else|more|all|full|every|detail)", re.I)
# With an example of how to ask for each.
_ABILITIES_EXAMPLES = re.compile(r"\b(?:examples?|how (?:do i|to) ask|detail(?:s|ed)?)\b", re.I)
# "What can you do that the puck bench can't?" (2026-12-18, on the watch): how its two bodies differ, from the
# code (abilities.differences), not from the model, which said "not much". Only Puck's own two bodies: "what
# can you do that the centrifuge can't" is a question for the model.
# Named, so that it is about them: "what's different about you?" asks what changed, and "what's different
# on the bench today?" is about the bench (both were given the comparison: second review). Where two are
# compared, "the bench" is the puck on it. And a sentence that ends in "puck" has had it taken off as
# politeness before it gets here, so the last of the two may be only "the" or "my", or nothing at all.
_NAMED_BODY = r"(?:(?:the\s+|my\s+|your\s+)?(?:other\s+)?(?:bench\s+puck|puck\s+bench|puck\s+on\s+the\s+bench|puck|watch|wrist))"
_A_BODY = rf"(?:you|{_NAMED_BODY}|(?:the\s+)?bench)"
_LAST_BODY = rf"(?:\s+(?:{_A_BODY}|the(?:\s+other)?|my|your))?"
_BODIES_DIFFER = re.compile(
    rf"(?:(?:tell\s+me\s+)?what\s+(?:else\s+)?(?:(?:can|could)\s+{_A_BODY}|{_A_BODY}\s+(?:can|could))\s+do\s+(?:here\s+|there\s+)?"
    rf"that\s+{_A_BODY}\s+(?:can'?t|cannot|couldn'?t)(?:\s+do)?"
    rf"|what(?:'?s|\s+is|\s+are)\s+(?:the\s+)?differen(?:ce|ces|t)\s+between\s+{_A_BODY}\s+and{_LAST_BODY}"
    rf"|how\s+(?:are|is)\s+{_A_BODY}\s+different\s+(?:from|to|than){_LAST_BODY}"
    rf"|what(?:'?s|\s+is)\s+different\s+(?:on|about|with)\s+{_NAMED_BODY}"
    r"|what\s+(?:can'?t|cannot)\s+you\s+do\s+(?:here|on\s+(?:the|my)\s+(?:watch|wrist)|on\s+the\s+bench))"
    + _TAIL + r"\s*[?.!]*", re.I)

# "How's the Wi-Fi?" — its own signal, read from the radio, never the model's guess.
_WIFI_ASK = re.compile(
    r"(?:what(?:'?s| is)|how(?:'?s| is|\s+strong is|\s+good is)|tell me)?\s*"
    r"(?:the\s+|your\s+|my\s+)?(?:wi-?fi|wireless|signal|connection|reception)"
    r"(?:\s+(?:signal|strength|quality|like))?" + _TAIL + r"\s*[?.!]*", re.I)
# "Is anything not working?" — the real check list, never "everything's fine on my end".
# "Are all the plates okay?" is about the plates.
_THEIR_THINGS = re.compile(r"\b(?:plates?|cells?|colon(?:y|ies)|gels?|samples?|tubes?|leaves|leaf|plants?|seedlings?|explants?|callus|calli|"
                           r"cultures?|flasks?|discs?|disks?|mice|bands?|lanes?|primers?|controls?|reactions?|incubators?|hoods?|"
                           r"freezers?|centrifuges?|pcrs?)\b", re.I)
_HEALTH_ASK = re.compile(
    r"(?!\W*(?:(?:and\s+)?check\W*)+$)(?:"   # ("Check. Check, and check.": what is ticked off at a bench)
    r"(?:is|are)\s+(?:there\s+)?(?:any|anything|something|all|everything)\b.*?"
    r"\b(?<!\bmy )(?<!\bto )(?:working|broken|wrong|failing|down|ok|okay|alright|fine)\b"   # (not "waiting for my ok")
    r"|(?:everything|anything)\s+(?:ok|okay|alright|fine|working|good)\b"
    r"|(?:what(?:'?s| is)|any)\s+(?:wrong|broken|the matter|up)\s+with\s+you\b"
    r"|(?:(?:run|do|give me|show me|tell me)\s+)?(?:me\s+)?(?:a\s+|the\s+|your\s+)?(?:self[-\s]?)?"
    r"(?:check|checkup|diagnostics?|status report|system status|health check|health|status|"
    r"readout|rundown|report)\b(?:\s+(?:of|on|for)\s+(?:all\s+)?(?:the\s+|your\s+)?"
    r"(?:systems?|subsystems?|sensors?|parts|hardware|everything))?"
    r"|how\s+are\s+(?:you(?:r)?\s+)?(?:systems?|subsystems?|parts|sensors?|things)\b"
    r"|(?:your\s+|any\s+)?(?:subsystems?|systems?|sensors?)\b.*?\b(?:working|ok|okay|down|broken)\b"
    r")" + _TAIL + r"\s*[?.!]*", re.I)

_ASK_LEAD = (r"(?:(?:hey |hi |ok(?:ay)? |so |um |puck,? |please |can you |could you |would you |"
             r"will you )*)")
_PAPER_WORD = r"(?:paper|article|publication|study|pdf|preprint|manuscript)"
# What comes before what it is about: "Find a paper that focuses on X" was answered "Looking for that focuses on X"
# (2026-12-22), and looked for in those words.
_PAPER_ON = (r"(?:(?:that|which)(?:'?s|\s+is|\s+are|\s+was|\s+were)?\s+)?(?:(?:mainly|mostly|really|specifically|only|also)\s+)?"
             r"(?:on|about|regarding|covering|concerning|focus(?:es|ed|ing)?\s+on|focuss(?:es|ed|ing)\s+on|cent(?:er|re)(?:s|ed)?\s+on|"
             r"deal(?:s|t|ing)?\s+with|look(?:s|ed|ing)?\s+(?:at|into)|talk(?:s|ed|ing)?\s+about|cover(?:s|ed)|describ(?:es|ed|ing)|"
             r"explain(?:s|ed|ing)|discuss(?:es|ed|ing)|investigat(?:es|ed|ing)|examin(?:es|ed|ing)|explor(?:es|ed|ing))")
# "Send me the paper on X", "email me that paper", "get me the Mullis 1987 paper".
_PAPER = re.compile(
    r"^\W*" + _ASK_LEAD +
    r"(?:send|email|e-?mail|get|find|fetch|grab|pull up|look up|share|forward|download)\s+"
    r"(?:me\s+|us\s+|it\s+|that\s+|this\s+)*"
    r"(?:the\s+|a\s+|an\s+|that\s+|this\s+|those\s+|some\s+)?"
    r"(?:"
    r"(?P<kind>" + _PAPER_WORD + r"s?)\b(?P<what>.*)"          # "...the paper on X"
    r"|(?P<what2>[^?.!]*?)\s+(?P<kind2>" + _PAPER_WORD + r"s?)\b[^?.!]*"  # "...the Mullis 1987 paper"
    r")\s*[?.!]*$", re.I)
# "The paper you found yesterday", "the paper we talked about", "the paper from last week": one they have had, and no
# words to search for (the catalogues were asked for "you found yesterday": an audit, 2026-12-22). What comes after it
# is: "the paper you sent me about tomatoes".
_ANOTHER_DAY = (r"(?:yesterday|the other day|on \w{3,6}day|last (?:week|night|month|time|\w{3,6}day)|"
                r"(?:a|one|two|three|\d{1,2}|a few|a couple of) (?:day|week|month)s? ago)")
_ONE_OF_BEFORE = re.compile(
    r"^\s*(?:(?:(?:that |which )?(?:you(?:'?ve| have| had| were| did)? (?:just |already |only )?"
    r"(?:found|sent|got|gave|showed|fetched|mentioned|cited|quoted|named|recommended|suggested|used|looked up|"
    r"brought up|pulled up|read|talked|talking|spoke|told)|"
    r"we(?:'?ve| have| had| were| did)? (?:just |already |only )?(?:talked|talking|spoke|discussed|looked up|found))"
    r"(?: (?:me|us|out|up|to me|for me))?|i(?:'?d| had)? (?:just |already )?asked(?: you)?(?: for)?)\b|"
    rf"(?:from )?(?={_ANOTHER_DAY})|(?:another|other|next|first|second|last|same|right|whole|full)$)"
    rf"(?: ?(?:(?P<day>{_ANOTHER_DAY}(?:'s)?)|just now|earlier(?: today)?|before|today|this (?:morning|afternoon|week)|"
    r"(?:an?|\w+) (?:minute|hour|while)s? ago))?(?: (?:about|on|regarding|covering|by))?\s*", re.I)
_MINE = re.compile(r"\b(?:my|our)\b", re.I)
_A_PAPER_BEFORE = re.compile(r"^(?P<which>that|this|the)\s+(?:same\s+)?" + _PAPER_WORD + r"\b(?P<what>[^?.!]*)[?.!\s]*$", re.I)
_SHOW_ME = re.compile(r"^\W*" + _ASK_LEAD + r"(?:show|open|bring up|put up)\s+(?:me\s+|us\s+)?(?:up\s+)?", re.I)


def _of_before(what: str) -> tuple[str, re.Match | None]:
    """What else is said of a paper besides that they have had it from Puck ("tomatoes", of "you found yesterday about
    tomatoes" and of "on tomatoes you mentioned"), and that part."""
    if before := _ONE_OF_BEFORE.match(what):
        return what[before.end():], before
    for at in re.finditer(r"\s(?=(?:that |which )?(?:you|we)\b)", what, re.I):
        if before := _ONE_OF_BEFORE.fullmatch(what[at.end():].rstrip(" ?.!,")):
            return what[:at.start()], before
    return what, None


def that_paper(text: str) -> Command | None:
    """"That paper", "the paper you mentioned yesterday" and nothing more: one they have had, so there are no words to
    look for. ("The paper you mentioned" was looked for in their notes, and before that in the catalogues.)"""
    if (m := _A_PAPER_BEFORE.match(text)) is None:
        return None
    rest, before = _of_before(m["what"])
    if rest.strip(" ,;") or before is None and m["which"].lower() == "the":
        return None
    return Command("paper", label="another day" if before and before["day"] else "")


# "Another one", to Puck's own "say another one to hear it" (Session: only while that is the last thing it said).
_ANOTHER_ONE = re.compile(
    r"^\W*(?:(?:okay|ok|yes|yeah|sure|please|and|no|hmm|well)\W+){0,3}"
    r"(?:(?:say|tell me|give me|show me|send me|get me|read me|let'?s hear|let me hear|what about|how about|"
    r"what(?:'?s| is| are)) )?(?:(?:the )?(?:next|others?|second|following)(?: (?:one|ones|" + _PAPER_WORD + r"s?))?|"
    r"another(?: (?:one|" + _PAPER_WORD + r"))?|one more(?: " + _PAPER_WORD + r")?)(?:,? please)?\W*$", re.I)
# What lies about in a lab, and a paper handed to somebody else.
_JUST_PAPER = re.compile(r"\b(?:filter|weighing|weigh|blotting|blot|ph|litmus|wax|lens|toilet|paper)\s+(?:paper|towels?)\b|"
                         r"\bpaper (?:towels?|clips?|cups?|bags?|plates?)\b|^\W*share\b.*\bwith (?!me\b)", re.I)
# "Send me that paper" / "send that one to me": which paper is the conversation's business.
_THAT_PAPER = re.compile(
    r"^\W*" + _ASK_LEAD +
    r"(?:send|email|e-?mail|get|share|forward|save)\s+(?:me\s+|us\s+|it\s+)*"
    r"(?:that|this|the|it)\s*(?:one|" + _PAPER_WORD + r")?s?\s*"
    r"(?:to me|please|again)?\s*[?.!]*$", re.I)


def is_another_one(text: str) -> bool:
    """"Another one", "what's the next one?": the whole of it, since the words alone could mean anything."""
    return bool(_ANOTHER_ONE.match(strip_wake(text)))


# While a timer rings, short replies like these mean "turn it off": the context is unmistakable.
_ALARM_STOP = re.compile(r"\b(?:stop|stopped|cancel|off|enough|quiet|shut up|dismiss|done|okay|ok|got it|"
                         r"thanks|thank you|alright|all right|yes|yep|yeah|timer|alarm)\b")


def is_stop_while_ringing(text: str) -> bool:
    """'Stop', 'okay, thanks', 'turn it off', '(Hey Puck, stop) the timer': a short reply to a
    ringing alarm that means turn it off."""
    t = _clean(text)
    return 0 < len(t.split()) <= 6 and bool(_ALARM_STOP.search(t))


_SNOOZED = r"snooze(?: (?:it|that|this|(?:the |this |that )?(?:[\w'-]+ ){0,3}(?:timer|alarm)))?"
_MORE_TIME = re.compile(rf"(?:stop(?: it)? (?:and |for )?)?"
                        rf"(?:(?:just|i need|i want|(?:can|could|may) (?:i|we) (?:have|get)|let me have|"
                        rf"give (?:it|me|that)|let it (?:go|run)|add|(?:set|start)(?: it| that)?|{_SNOOZED}|for) )*"
                        rf"(?:another (?P<a>{_D})|(?P<n>\d+(?:\.\d+)?|an?|a few|a couple(?: of)?) (?:more|"
                        rf"extra) (?P<u>{_ONLY_A_UNIT})|"
                        rf"(?P<b>{_D}) (?:more|longer|extra)|(?:{_SNOOZED}(?: for)?|add) (?P<c>{_D}))"
                        rf"(?: (?:please|then|puck|thanks|thank you))*")


_ONCE_MORE = re.compile(r"(?:(?:restart|reset) (?:it|that|the (?:same ?)?(?P<a>[\w' -]{0,30}?) ?(?:timer|alarm))|"
                        r"(?:start|set|run) (?:it|that|the (?:same ?)?(?P<b>[\w' -]{0,30}?) ?(?:timer|alarm)) (?:again|over))"
                        r"(?: (?:again|please|puck))*")


_SNOOZE = re.compile(_SNOOZED)


def _stops_it(words: str) -> Command | None:
    cmd = parse_one(words)
    stops = is_stop_while_ringing(words) if cmd is None else cmd.kind == "stop" or stops_no_print(cmd)
    return Command("stop") if stops else None


def stops_no_print(cmd: Command) -> bool:
    """"Stop the print", with nothing on its way to a printer (one that prints can only be paused). To a ringing timer,
    that is the timer, which they called "print": it rang on, and the Prusa was spoken of (a review, 2026-12-22). And so
    is "stop the NanoDrop", with nothing being done there. (A print that does run is stopped before this is asked, unless
    the timer is called that: Session._a_stop.)"""
    from . import machines
    return (cmd.kind in ("machine_freeze", "machine_kill") and cmd.text == "print") or (cmd.kind, cmd.text) == ("machine_act", "cancel") and not machines._STARTS and \
        not (cmd.label and machines.under_way(cmd.label.lower()))


_OFF_WITH_IT = re.compile(r"(?:(?:stop|cancel|dismiss|silence|mute|snooze)(?: (?:it|that|this|ringing|beeping|"
                          r"the (?:timer|alarm|noise|ringing|beeping)))?|"
                          r"(?:turn|switch|shut) (?:it|that|this|the (?:timer|alarm)) off|"
                          r"(?:turn|switch|shut) off(?: (?:it|that|this|the (?:timer|alarm)))?|(?:that's )?enough|"
                          r"(?:be )?quiet|shut up)(?: (?:now|please|puck|already|thanks|thank you))*")


def stop_and_more(text: str) -> Command | None:
    """To a ringing timer: it is turned off, and what is asked in the same breath is done. "Okay, ten more minutes" only
    turned it off; "Stop. Set a timer for ten minutes" let it ring on and cancelled another one (2026-12-22)."""
    for said in (text, *_undressed(text, False)):
        s = _strip_lead(_clean(said))
        m = _MORE_TIME.fullmatch(s)
        more = _durations(f"{m['n']} {m['u']}" if m["n"] else m["a"] or m["b"] or m["c"]) if m else []
        if len(more) == 1 and 0 < more[0].seconds <= MAX_TIMER_S:
            return Command("stop", then=Command("timer_set", seconds=more[0].seconds))
        if again := _ONCE_MORE.fullmatch(s):   # (for how long it was, only the watch knows)
            return Command("stop", then=Command("timer_ask", label=again["a"] or again["b"] or ""))
        if _SNOOZE.fullmatch(s):   # (it rang on, 2026-12-22)
            return Command("stop", then=Command("timer_ask"))
    if re.match(r"\W*(?:okay|ok|yes|yeah|all right|alright|so)\s*,", text, re.I):
        return None   # ("Okay, how long is left on the gel timer?")
    cmd = in_one_breath(text, _stops_it)
    if cmd == Command("stop") and not _STOP.match(_clean(re.split(r"[.,!?;]", text.strip())[0])):
        return None   # ("The gel timer is done. Say stop to turn it off": Puck's own words)
    first = re.match(r"\W*([^.,!?;]{3,60})[.,!?;]+\s+(?=\w)", text) if cmd is None else None
    if first is not None and (parse(text) is None or _why(text) is not None):
        # "Stop, I heard you, I'm coming over right now.", "Can you turn that off? I'm on the phone.", "Five more
        # minutes, it's not done yet.": it rang on through all of them (2026-12-22)
        return Command("stop") if _OFF_WITH_IT.fullmatch(_strip_lead(_clean(first[1]))) else stop_and_more(first[1])
    return cmd


def about_a_print(text: str) -> Command | None:
    """"Cancel the print, it failed.": what is to be done with a print, also with the reason behind it."""
    cmd = parse(text) or parse(re.split(r"(?<=\w)[.,!?;]+\s", text.strip())[0])
    of_it = [c.kind == "machine_act" and c.text in ("pause", "cancel") for c in parts(cmd)]
    return cmd if of_it and all(of_it) else None


_SETS_ONE = re.compile(r"\W*(?:(?:okay|ok|hey|puck|please|and|now|great|thanks|(?:can|could) you)\W+)*"
                       r"(?:set|start|make|give|put|remind)\b", re.I)


def parse_alarm_reply(text: str) -> Command:
    """In the conversation a ringing timer opened to hear "stop": a stop, a timer command, or
    nothing (lab chatter next to the alarm is not for Puck: "alarm_ignore")."""
    if (cmd := stop_and_more(text)) is not None:
        return cmd
    cmd = parse(text)
    if any(c.kind.startswith("timer_") and c.kind != "timer_ask" for c in parts(cmd)):
        if cmd.kind == "timer_set" and re.search(r"\b(?:another|again|a second|a new)\b", text, re.I):
            return _in_turn([Command("stop"), cmd])   # ("Set another one for ten minutes": this one has been heard)
        return cmd
    if cmd is not None and cmd.kind == "timer_ask" and (cmd.label or cmd.text) and _SETS_ONE.match(text):
        if cmd.seconds:   # ("every ten minutes": the first, without an offer: a yes isn't heard beside an alarm)
            first = Command("timer_set", seconds=cmd.seconds, label=cmd.label)
            return _in_turn([Command("stop"), first, Command("not_done", text=RINGS_ONCE)])
        return Command("stop", then=cmd)   # "Set a timer for the PCR": turned off to hear the answer ("For how long?")
    if (cmd is not None and cmd.kind == "stop") or is_stop_while_ringing(text):
        return Command("stop")
    return Command("alarm_ignore")


# Right after a timer was set: "cancel that", "never mind", "no, make it ten".
_UNDO = re.compile(r"^(?:no,? )?(?:cancel(?: (?:it|that|this|the timer|that timer))?|never ?mind|forget (?:it|that)|"
                   r"(?:never ?mind|forget)(?: about)? (?:the|that|this) timer|"
                   r"scratch that|undo(?: that)?|take (?:it|that) back|delete (?:it|that)|stop (?:it|that)|"
                   r"remove (?:it|that)|no (?:timer|thanks))(?: (?:please|thanks|thank you|puck))*$")
# (on _in_pieces: a comma stands for any mark)
_UNDO_IT = re.compile(r"^(?:(?:oh|um|uh|well|no|sorry|oops|wait|actually)(?: ,)? )*(?:(?:actually|wait)(?: ,)? no|don'?t(?: "
                      r"(?:bother|(?:do|set|start) (?:it|that|one|(?:an?|the|that) timer)))?)(?: ,)?"
                      r"(?: (?:please|thanks|thank you|puck))*$")
# "No, make it ten", "Sorry, fifteen", "Fifteen, not fifty", "Not fifty, fifteen": a length, and something that says
# that it is put right. ("Wait 15 minutes" is no "Wait, 15 minutes".)
_LENGTH = rf"(?:{_D}|\d{{1,9}}(?:\.\d{{1,9}}|:[0-5]\d)?|(?:hours?|minutes?|seconds?))(?![\w.:])"
_CHANGE = re.compile(
    r"^(?:(?:(?P<no>no|nope|wrong|oops|whoops|sorry|actually|scratch that|never ?mind|wait(?! \w+ (?:min|sec|hour))|"
    r"(?:that|it)'?s (?:wrong|not right|not what i said))|oh|ah|um|uh|puck|hang on|hold on|it'?s|"
    r"i (?:need|want)(?:ed)?|for)(?: ,)? |"
    r"(?P<put>make (?:it|that)|change (?:it|that) to|set (?:it|that) (?:for|to)|i (?:mean|meant|said)|(?:or )?rather|"
    rf"(?:it|that) should(?:'ve been| have been| be))(?: ,)? |not (?P<x>{_LENGTH})(?: ,)?(?: but)? )*"
    rf"(?:an? (?=\d))?(?P<new>{_LENGTH})(?: (?:1|timer)\b)?(?: ,)?"
    r"(?: (?:please|thanks|thank you|puck|(?P<after>sorry|instead|actually))(?: ,)?)*"
    rf"(?: not (?P<y>{_LENGTH}))?$")
_JUST_A_MOMENT = re.compile(r"(?:an?|1|one) (?:(?P<s>sec\w*)|min\w*)")
_NO_BUT = re.compile(r"^\W*(?:(?:no|nope|wrong|oh|puck|sorry|wait|actually)\W+)*(?:no|nope|wrong)"
                     r"(?:\s*[,.;:!-]+\s*|\s+(?!timers?\b|alarms?\b))(?P<new>\w+\W+\w.*)$", re.I | re.S)
_ONE_MORE = re.compile(r"\b(?:another|other|next|second|2nd|also|too|as well|more|extra|additional)\b", re.I)


def _in_pieces(text: str) -> str:
    """Cleaned, but with " ," where a mark was: "Not fifty, fifteen" has two numbers, and "fifty fifteen" has none."""
    return " , ".join(filter(None, map(_clean, re.split(r"[,.;:!]+(?:\s+|$)|\s+[-\u2013\u2014]+\s+", text))))


def unit_said(text: str) -> int:
    """The unit of the lengths in this, in seconds; 0 without one, or with two."""
    units = {_UNIT_S[u.rstrip("s")] for u in re.findall(rf"\b{_ONLY_A_UNIT}", _clean(text))}
    return units.pop() if len(units) == 1 else 0


def _length(said: str, was: int, unit: int) -> int:
    """In seconds. A bare number is in the unit they used before, and a bare unit ("No, minutes") goes with the number
    they did."""
    if re.fullmatch(_ONLY_A_UNIT, said):
        return round(was / unit * _UNIT_S[said.rstrip("s")])
    answer = parse_duration_answer(said, unit)
    return answer.seconds if answer is not None else 0


def parse_followup(text: str, was: int = 0, unit: int = 60) -> Command | None:
    """A reply to the timer just set (for was seconds, in that unit): undo it, or change its length. The caller fills in
    which."""
    t, said = _strip_lead(_clean(text)), _in_pieces(text)
    if _UNDO.match(t) or _UNDO_IT.match(said):
        return Command("timer_cancel", text="undo")
    if text.rstrip().endswith("?"):
        return None   # ("Sorry, fifteen?")
    if m := _CHANGE.match(said):
        how, moment = said[:m.start("new")], _JUST_A_MOMENT.fullmatch(m["new"])
        if moment and not m["put"] and (moment["s"] or not re.search(r"\bno(?:pe)?\b", how) or
                                        re.search("wait|need", how)):
            return None   # ("Sorry, one second", "No, wait a minute")
        old = m["x"] or m["y"]
        if m["no"] or m["put"] or m["after"] or old and _length(old, was, unit) == was > 0:
            seconds = _length(m["new"], was, unit)
            return None if seconds <= 0 else Command("timer_change", seconds=seconds) if seconds <= MAX_TIMER_S else \
                Command("timer_too_long", seconds=seconds)
    if (m := _NO_BUT.match(text)) and not _ONE_MORE.search(m["new"]):   # "No, set a timer for fifteen minutes"
        new = parse(m["new"])
        if new is not None and all(c.kind in ("timer_set", "not_done") for c in parts(new)):
            return Command("timer_change", seconds=new.seconds, text=new.label, then=new.then)
    # "Cancel that, I changed my mind.", "Make it ten minutes, it's a thick gel." (Not "No, it's fine.")
    if (m := _NOT_WANTED.fullmatch(text)) is not None or (m := _why(text)) is not None and _THE_TIMERS.search(
            text[:m.start("why")]):
        return parse_followup(text[:m.start("why")], was, unit)
    if (m := _THEN_THIS_LONG.fullmatch(text)) is not None and _leads_up(m["before"], m["mark"] != ","):
        return parse_followup(m["change"], was, unit)
    return None


_NOT_WANTED = re.compile(
    r".+?[.,!;]\s+(?P<why>(?:i|we) (?:don't|do not|no longer) (?:need|want) (?:it|that|one|(?:a|the) timer)"
    r"(?: any ?more| after all| now)?|(?:i|we)(?:'?ve| have)? changed my mind|(?:i|we) (?:said|gave you|set) the wrong "
    r"\w+)[\s.!]*",
    re.I | re.S)
# "It's a big gel, make it fifteen minutes." (with its unit: "The label is wrong, make it ten." is of something else)
_THEN_THIS_LONG = re.compile(r"(?P<before>.+)(?P<mark>[.,!;])\s+(?P<change>(?:make|change|set) (?:it|that) (?:to )?[^.,!;?]+? "
                             r"(?:hour|minute|second)s?(?: (?:please|instead))?)[\s.!]*", re.I | re.S)
_THE_TIMERS = re.compile(r"\b(?:cancel|undo|timer|(?:make|change|set) (?:it|that)|hours?|minutes?|seconds?)\b", re.I)


_ON_SECOND_THOUGHT = re.compile(r"(?P<mark>[,.;:!?\u2013\u2014-]*)\s+(?=(?:oh|no|nope|sorry|oops|wait|actually|hang on|"
                                r"hold on|scratch that|never ?mind|i (?:mean|meant|said)|make (?:it|that)|"
                                r"change (?:it|that)|set (?:it|that)|(?:or )?rather|it should)\b)", re.I)
_WHAT_FOR = re.compile(r"[,\s]+(?:to|for) (?!\d|an?\b|half\b)[a-z].*$", re.I | re.S)


def _put_right(text: str) -> Command | None:
    """"Set a timer for five minutes. Actually make it ten" is one of ten, and was one of five (2026-12-22). With only a
    "no" or "sorry" between them it asks, as it does for two lengths (_parse_set)."""
    for m in itertools.islice(_ON_SECOND_THOUGHT.finditer(text), 4):
        rest, what_for = text[m.end():], ""
        if (tail := _WHAT_FOR.search(rest)) and not _ONE_MORE.search(tail[0]) and \
                not re.match(r"(?:to|for) \d", _clean(tail[0])):   # ("no, set it for ten": five, 2026-12-22)
            rest, what_for = rest[:tail.start()], tail[0]   # ("Remind me in five minutes, no, ten, to check the gel")
        change = _CHANGE.match(_in_pieces(rest))
        if change is None or not (m["mark"] or change["put"]):   # ("... for sample no. 10")
            continue
        first = parts(_parse(_clean(text[:m.start()] + what_for)))
        if not first or any(c.kind != "timer_set" for c in first):
            continue
        *others, last = first
        new = parse_followup(rest, last.seconds, unit_said(text[:m.start()]) or 60)
        if new is not None and new.kind == "timer_too_long":
            return new
        if new is not None and new.kind == "timer_change":
            either = f"Is that {say_duration(last.seconds)} or {say_duration(new.seconds)}?"
            return _in_turn([*others, replace(last, seconds=new.seconds) if change["put"] else
                             Command("timer_ask", label=last.label, text=either)])
    return None


# ---- protocols: start one, and walk through it ------------------------------------------------

_WORD = r"(?:protocols?|procedures?)"
# "run the colony cracking protocol", "start the protocol for colony cracking". The word
# "protocol" has to be said: "run the gel" is a thing people do at a bench, not a request to me.
_P_NAMED = re.compile(r"^(?:run|start|begin|open|do|follow|load|use|pull up|bring up|read)\s+"
                      r"(?:me\s+)?(?:the|a|an|my)?\s*(?P<name>.{2,70}?)\s+" + _WORD + r"\s*$")
_P_FOR = re.compile(r"^(?:run|start|begin|open|do|follow|load|use|pull up|bring up|read)\s+"
                    r"(?:the|a|an|my)?\s*" + _WORD + r"\s+(?:for|on|about)\s+(?P<name>.{2,70}?)\s*$")
# "walk me through the heat shock transformation": unmistakable without the word.
_P_THROUGH = re.compile(r"^(?:walk|take|step|guide|talk)\s+me\s+through\s+"
                        r"(?:the|a|an|my)?\s*(?P<name>.{2,70}?)(?:\s+" + _WORD + r")?\s*$")
# ...and where none of that name is kept here, it is the explanation they want. ("I don't have a protocol for miniprep.")
EXPLAINED = re.compile(r"\b(?:walk|take|step|guide|talk) me through\b(?!.*\bprotocol\b)", re.I)
_P_BARE = re.compile(r"^(?:run|start|begin|open|do|follow|load)\s+(?:the|a|an|my)?\s*" + _WORD + r"\s*$")
# The (?!.*\bstep) matters: "what protocol step am I on" is a question about where you are, and
# without it Puck read out all twenty-four titles instead of answering.
# And it has to be about theirs, or Puck's: "what protocol did they use in the paper?" got the titles too (2026-12-22).
_P_HAVE = r"\s+(?:you|i|we|there|this|that)\b.*"
_P_LIST = re.compile(r"^(?:what|which|how many)\s+" + _WORD + r"\b(?!.*\b(?:step|should|for|best)\b)"
                     r"(?:\s+(?:are available|is (?:open|running)|(?:do|did|can|could|have|are|is|am|was)" + _P_HAVE + r"))?$|"
                     r"^(?:list|name|tell me)\s+(?:me\s+)?(?:the|my|all|your)?\s*" + _WORD +
                     r"\b(?!.*\bstep\b)(?:\s+(?:available|again)|(?:\s+that)?" + _P_HAVE + r")?$|"
                     r"^(?:do (?:i|you) have|have (?:i|you) got)\s+(?:any\s+)?" + _WORD + r"\s*$")
# "what's the protocol for colony cracking": a question, so it describes rather than starts.
_P_ABOUT = re.compile(r"^(?:what(?:'?s| is)|which is|tell me about)\s+(?:the|my|your)?\s*" + _WORD +
                      r"\s+(?:for|on|about)\s+(?P<name>.{2,70}?)\s*$|"
                      r"^tell me (?:the|my)\s+" + _WORD + r"\s+(?:for|on|about)\s+(?P<name3>.{2,70}?)\s*$|"
                      r"^(?:do (?:i|you) have|is there|have (?:i|you) got)\s+(?:a|an|any)?\s*" + _WORD +
                      r"\s+(?:for|on|about)\s+(?P<name2>.{2,70}?)\s*$")


def parse_protocol(text: str) -> Command | None:
    """Starting a protocol, and asking which ones there are. Said at any time, so each of these
    has to name a protocol out loud; the one-word steps ("next", "back") are parse_protocol_step,
    which only runs while a protocol is actually open."""
    s = _strip_lead(_clean(text))
    if not s:
        return None
    m = _P_ABOUT.match(s)
    if m:
        return Command("protocol_about", label=(m["name"] or m["name2"] or m["name3"]).strip())
    if _P_LIST.match(s):
        return Command("protocol_list")
    # The imperatives are tried before the question guard, because _QUESTION's first alternative
    # is "do" and that made "do the colony cracking protocol" start nothing at all. They are
    # anchored on an imperative verb, so a real question ("should I run the miniprep protocol?")
    # cannot reach them; a trailing question mark still bows out.
    if not text.strip().endswith("?"):
        if _P_BARE.match(s):
            return Command("protocol_ask")  # "start the protocol": which one? (not one called "the")
        for pattern in (_P_FOR, _P_NAMED, _P_THROUGH):
            m = pattern.match(s)
            if m:
                name = m["name"].strip()
                return Command("protocol_start", label=name) if name else Command("protocol_ask")
    if _S_STOP.match(s):
        return Command("protocol_stop")  # it names a protocol, so it is understood either way
    return None


# While a protocol is open. Each has to be the whole thing said, so "the next thing is to cut the
# leaves" never moves the step on; a trailing "please" or "step" is allowed, nothing else.
def _whole(*alternatives: str) -> re.Pattern:
    return re.compile(r"^(?:" + "|".join(alternatives) + r")(?:\s+(?:step|one|1|it|that|now|please))*\s*$")


# Words that can only mean the protocol: they name a step, or they are the one word for moving on.
# "Go to the next step", "Done, next", "Go back one step" and "Skip this step" went to the model, and the run stayed
# where it was (2026-12-22). ("One" is a 1 by the time it gets here.)
_S_NEXT = _whole(r"next", r"next step", r"ok(?:ay)? next", r"move on", r"onwards?",
                 r"(?:(?:(?:go|move|skip|jump|proceed|continue|carry on)(?: on| ahead)?|on) to |what(?:'?s| is) |"
                 r"(?:give|read|tell|show) (?:me )?|(?:i'?m |we'?re )?ready for )?the next",
                 r"(?:that'?s |all )?(?:done|finished|got it|good|great|ready) next", r"skip (?:this|that|the) step",
                 r"(?:(?:i'?m|we'?re) )?(?:done|finished) with (?:this|that|the) step",
                 r"(?:this|that|the) step(?: i|')s (?:done|finished)")
_S_BACK = _whole(r"back", r"go back", r"back up", r"previous", r"previous step", r"last step",
                 r"the step before", r"(?:(?:go|move|take me) )?back (?:a step|1)", r"(?:take )?(?:a|1) step back",
                 r"(?:go (?:back )?to |back to |what was )?the previous", r"(?:go back to|back to|what was) the last")
_S_AGAIN = _whole(r"repeat", r"repeat the step", r"say the step again", r"once more",
                  r"(?:repeat|read(?: me)?|say) (?:this|that|the(?: last| current)?) step(?: again)?")
_S_MORE = _whole(r"read it(?: all| out| in full)?", r"read the (?:whole|full) step",
                 r"the whole step", r"the full step", r"in full")
_S_WHERE = _whole(r"where (?:am i|was i|are we)", r"what step (?:am i on|is (?:this|it)|are we on)",
                  r"what protocol step (?:am i on|is (?:this|it)|are we on)",
                  r"where (?:am i|are we) in the protocol",
                  r"which step (?:am i on|is (?:this|it)|are we on)", r"how (?:far|much) (?:along|left|more)",
                  r"how many steps (?:are )?(?:left|to go|remain)", r"how much longer")
_S_MATERIALS = _whole(r"what do i need", r"what do we need", r"what(?:'?s| is) needed",
                      r"what are the materials", r"the materials", r"materials",
                      r"what do i need for (?:this|it)", r"the equipment", r"what equipment")
# Words Puck itself uses for other things, so they only mean the protocol when the LAST thing
# Puck did was a protocol step. "Say go on, and I'll continue" is how it offers the rest of a long
# answer (tiiny_brain), and "say that again" after a calculation means the number, not the step.
_S_NEXT_LOOSE = _whole(r"done", r"all done", r"finished", r"got it", r"go on", r"carry on",
                       r"keep going", r"continue", r"proceed", r"and then", r"(?:and )?then what", r"after that",
                       r"what(?:'?s| is| comes) next", r"what now", r"now what", r"skip(?: this| ahead)?",
                       r"what (?:do|should) (?:i|we) do (?:now|next)")
_S_AGAIN_LOOSE = _whole(r"again", r"repeat that", r"say (?:that|it) again", r"come again",
                        r"what was that", r"i missed that", r"say again")
_S_MORE_LOOSE = _whole(r"more", r"tell me more", r"more detail", r"the details", r"details",
                       r"what does it say", r"read that")
_S_WHERE_LOOSE = _whole(r"status", r"what(?:'?s| is) left", r"where were we")
# NOT "finish": "let's finish the protocol" asks to carry on with it, not to abandon it.
_S_STOP = re.compile(r"^(?:stop|end|close|quit|exit|cancel|abandon|forget|leave)\s+"
                     r"(?:the|this|my)?\s*" + _WORD + r"\s*$|"
                     r"^(?:i'?m|i am|we'?re|we are|that'?s|that is)\s+(?:all\s+)?(?:done|finished)\s+with\s+"
                     r"(?:the|this|my)?\s*" + _WORD + r"\s*$|"
                     r"^(?:" + _WORD + r")\s+(?:off|done|over|finished)\s*$")
_S_GOTO = re.compile(r"^(?:go (?:to|back to)|jump to|skip to|take me to|back to|repeat|redo|read(?: me)?|say)\s+(?:the\s+)?"
                     r"step\s+(?P<n>\d{1,3})(?: again)?(?: please)?\s*$|^(?:do )?step\s+(?P<n2>\d{1,3})(?: again)?\s*$")
_S_FIRST = _whole(r"(?:go|back) to the (?:start|beginning|first step)", r"start (?:it )?(?:over|again)",
                  r"from the (?:top|start|beginning)", r"the first step")
_S_TIMER = re.compile(r"^(?:start|set|begin|run)\s+(?:the|that|its|this)?\s*"
                      r"(?:timer|clock|countdown)\s*$|"
                      r"^(?:timer|clock)\s+(?:on|go|start|please)\s*$")
# Right after Puck offers a step's timer, these mean that timer. Deliberately NOT "yes", "sure",
# "yeah" or "now": those are said to a person standing next to you, and the cost of taking one for
# the timer is a four-hour countdown nobody asked for.
_S_TIMER_BARE = _whole(r"start", r"go", r"begin", r"do it", r"go ahead")


_PAUSE_IT = _whole(r"pause", r"pause this", r"(?:hit|press) pause")


def is_pause_it(text: str) -> bool:
    """"Pause it.", to an alert about a print."""
    return bool(_PAUSE_IT.match(_strip_lead(_clean(text)).strip(" .!")))


def is_got_it(text: str) -> bool:
    """"Got it.": the step is done, or what Puck has just told them by itself has reached them."""
    return bool(re.fullmatch(r"(?:i(?:'?ve| have)? )?got (?:it|that)", _strip_lead(_clean(text)).strip(" .!?,")))


def parse_protocol_step(text: str, offered_timer: bool = False,
                        after_step: bool = False) -> Command | None:
    """What they say while a protocol is open, however politely: "Start the timer, please." asked for how long.

    `offered_timer` is true just after Puck has said a step has one, which is the only time a bare
    "start" means the timer. `after_step` is true when the last thing Puck did was a protocol
    step, which is the only time the words it also uses elsewhere ("go on", "more", "say that
    again") are read as being about the protocol."""
    # (the loose ones only as they are: "Got it, thanks." isn't on to the next step)
    bare = _undressed(text, False)
    return _a_step(text, offered_timer, after_step) or next(
        (cmd for t in bare if (cmd := _a_step(t, False, False)) is not None), None) or next(
        (cmd for t in (text, *bare) if (cmd := _a_step_by_the_way(t, after_step)) is not None), None)


# "The tubes are spinning, next step.", "Go back, I missed that.": the step is a clause of its own, first or last
_THEN_THE_STEP = re.compile(r"(?P<before>.+)[.,!;]\s+(?P<step>(?!back\W*$)[^.,!;?]+)[\s.!]*", re.S | re.I)
_THE_STEP_FIRST = re.compile(r"(?P<step>[^.,!;?]+)(?P<mark>[.,!;?])\s+(?P<why>.+)", re.S)
# ...and what people say with one. Any other remark only behind the full stop of "Next step.", or before a "next" if it
# is about themselves or a thing: "Next, the gel is stained." and "Dave is done, next!" are said to somebody else.
_MOVES_ON = re.compile(
    r"\W*(?:(?:i|we)(?:'?m|'re| am| are) (?:all )?(?:done|finished|ready|set)|(?:that|this|it)(?: (?:one|step|part))?"
    r"(?:'?s| is| was) (?:all )?(?:done|finished|ready|(?:too|so) (?:fast|quick))|(?:i|we)(?:'?ve| have)? (?:already )?"
    r"(?:missed|did|done|skipped|finished|forgot) (?:it|that|this|something)(?: (?:one|step|part))?|(?:i|we) (?:didn't|"
    r"did not|couldn't) (?:hear|catch|get|see) (?:it|that|you)|(?:i|we) (?:wasn't|weren't) listening|"
    r"(?:i|we) (?:don't|do not) need (?:it|that|to)|that took (?:forever|ages|long|a while))"
    r"(?: (?:already|now|yet|again|all))*\W*", re.I)


def _a_step_by_the_way(text: str, after_step: bool = False) -> Command | None:
    """A step, with a remark before or behind it that asks nobody for anything. (Not "Next, put the tubes on ice.")
    after_step: Puck has just read one out, which is when its own loose words are a step as well -- "Say that again, the
    centrifuge is loud." went to the model, while "Repeat that, ..." was read (2026-12-22)."""
    if (m := _THEN_THE_STEP.fullmatch(text)) is not None and (cmd := _a_step(m["step"], False, after_step)) is not None:
        before, named = m["before"], re.search(r"\bstep\b", m["step"], re.I)
        if _MOVES_ON.fullmatch(before) or not _plain_seams(before) and _leads_up(before, False) and (
                named or _ABOUT_US.match(before)):
            return cmd
    if (m := _THE_STEP_FIRST.fullmatch(text)) is not None and (cmd := _a_step(m["step"], False, after_step)) is not None:
        why, named = m["why"], m["mark"] != "," and re.search(r"\bstep\b", m["step"], re.I)
        if _MOVES_ON.fullmatch(why) or not _plain_seams(why) and "?" not in why and (
                named and _leads_up(why, False) or
                cmd.kind == "protocol_repeat" and (w := _why(text)) is not None and w.start() <= m.start("mark")):
            return cmd
    return None


def _a_step(text: str, offered_timer: bool, after_step: bool) -> Command | None:
    s = _strip_lead(_clean(text))
    if not s:
        return None
    if _S_STOP.match(s):
        return Command("protocol_stop")
    m = _S_GOTO.match(s)
    if m:
        return Command("protocol_goto", level=int(m["n"] or m["n2"]))
    if _S_FIRST.match(s):
        return Command("protocol_goto", level=1)
    if _S_TIMER.match(s) or (offered_timer and _S_TIMER_BARE.match(s)):
        return Command("protocol_timer")
    for pattern, kind in ((_S_NEXT, "protocol_next"), (_S_BACK, "protocol_back"),
                          (_S_AGAIN, "protocol_repeat"), (_S_MORE, "protocol_more"),
                          (_S_WHERE, "protocol_where"), (_S_MATERIALS, "protocol_materials")):
        if pattern.match(s):
            return Command(kind)
    if after_step:
        said = _clean(text)      # ("And then?", "Then what?": what leads up to a sentence is all there is to these)
        for pattern, kind in ((_S_NEXT_LOOSE, "protocol_next"), (_S_AGAIN_LOOSE, "protocol_repeat"),
                              (_S_MORE_LOOSE, "protocol_more"), (_S_WHERE_LOOSE, "protocol_where")):
            if pattern.match(s) or pattern.match(said):
                return Command(kind)
    return None


# ---- the hearing check: how well it hears "Hey Puck" ------------------------------------------

# NOT "listening": "stop listening" is how they end a conversation, and it must stay that.
_HEARING = r"(?:hearing|wake ?words?|ears)"
_H_START = re.compile(r"^(?:test|check|measure|try)\s+(?:your|the|my|its)?\s*" + _HEARING + r"\b.*$|"
                      r"^(?:do|run|start)\s+(?:a|the)?\s*" + _HEARING + r"\s*(?:test|check)\s*$")
# The same check, asked for as a question about them. On the bench puck it is the check all the same. On
# the watch there is no wake word to check, and "Can you hear me okay?" was answered "ask me on the bench
# puck"; there the voice that asked is measured instead (session.run_command), which is what was meant.
_H_HEAR_ME = re.compile(r"^how (?:well|badly|clearly) (?:do|can|could) you hear(?: me)?\s*$|"
                        r"^(?:can you )?hear me (?:properly|well|ok|okay|clearly|alright|all right)\s*$|"
                        r"^why (?:can'?t|don'?t) you hear me\s*$")
# The noun is required, so this can never be "stop listening" with a word in between.
_H_STOP = re.compile(r"^(?:stop|end|cancel|quit|abandon)\s+(?:the|this|your|my)?\s*"
                     r"(?:" + _HEARING + r"\s*)?(?:test|check)\s*$")
_H_REPORT = re.compile(r"^(?:how did|what happened (?:with|to)|what about|tell me about)\s+"
                       r"(?:the|my|your)?\s*" + _HEARING + r"\s*(?:test|check)\b.*$|"
                       r"^(?:the )?" + _HEARING + r"\s*(?:test|check)\s*(?:results?|score|verdict)?\s*$")
# "use ten percent", right after a check has suggested one.
_H_APPLY = re.compile(r"^(?:use|set|try|go with|change it to|make it)\s+(?:it to\s+)?"
                      r"(?P<n>\d{1,2})\s*(?:percent|per cent|%)?\s*$")


def parse_hearing(text: str) -> Command | None:
    s = _strip_lead(_clean(text))
    if not s:
        return None
    if _H_STOP.match(s):
        return Command("hearing_stop")
    if _H_REPORT.match(s):
        return Command("hearing_report")
    if _H_START.match(s):
        return Command("hearing_start")
    if _H_HEAR_ME.match(s):
        return Command("hearing_start", text="me")
    return None


def parse_hearing_apply(text: str) -> Command | None:
    """"Use 10 percent", and only in the moment after Puck has suggested a threshold."""
    m = _H_APPLY.match(_strip_lead(_clean(text)))
    if m is None:
        return None
    n = int(m["n"])
    # 1-99 here, and the session says what it can actually set: refusing to parse "use 3 percent"
    # would send it to the model, which would answer as if it had happened.
    return Command("hearing_apply", level=n) if 1 <= n <= 99 else None


_GO_AHEAD = _whole(r"run it", r"start it", r"do it", r"let'?s do it", r"go ahead", r"yes", r"yeah",
                   r"yep", r"sure", r"please do", r"run that one", r"start that one", r"that one",
                   r"open it", r"load it", r"run")
# The answer to "Is the bed clear?" before a print starts (machines._offer_print), besides a plain yes: only ever
# asked of that offer (session.command_for), never of a protocol's or a lab note's.
_BED_CLEAR = _whole(r"(?:(?:yes|yeah|yep),? )?(?:the )?bed(?:'?s| is) clear(?:,? (?:go ahead|start it|go))?",
                    r"(?:(?:yes|yeah|yep),? )?it(?:'?s| is) clear", r"(?:yes|yeah|yep),? all clear", r"all clear",
                    r"(?:yes|yeah|yep),? (?:start it|go ahead|print it|go)")


def is_go_ahead(text: str) -> bool:
    """"Run it", right after Puck has described a protocol. Only the whole utterance counts."""
    return bool(_GO_AHEAD.match(_strip_lead(_clean(text))))


def only_a_yes(text: str) -> bool:
    """"Yes.", "Yeah, please.": no answer to "What should I add?"."""
    return re.fullmatch(r"(?:(?:yes|yeah|yep|yup|sure|please|do) ?)+", _clean(text)) is not None


def is_bed_clear(text: str) -> bool:
    """"Yes, the bed's clear", right after Puck asked before starting a print. Only the whole utterance counts."""
    return bool(_BED_CLEAR.match(_strip_lead(_clean(text)).strip(" .!?")))


# ---- the answer to something Puck offered ------------------------------------------------------
#
# "Is the bed clear? Say yes to start it." "Yes." was a yes; "Yes, please.", "Yup." and "Yes, it's clear, go ahead."
# went to the model, which had just read the question and could say the print was starting (2026-12-22). What is said
# to an offer is read here, for every offer Puck makes: all of it, phrase by phrase, before anything in front is taken
# off as a filler. What has a word in it that isn't here is never a yes.

# What a machine starts, on the yes to a question of its own: a print, once the bed is clear, and one of the protocols kept on
# an instrument, once the plate is in (machines/prints.py, runs.py)
A_START = frozenset({"machine_print_go", "machine_run_go"})
# Acts that are hard to take back, or that a machine does: for these "okay" is what people say while they think, or to
# someone else, and Puck asks once more.
_TAKES_A_CLEAR_YES = frozenset({*A_START, "machine_act", "machine_resume_go", "machine_kill_go", "unremember", "forget_last", "skill_approve",
                                "skill_decline", "fix_undo", "fix_decline", "reminder_cancel",
                                "culture_forget", "recipe_forget"})
_A_MOMENT = r"(?:a|1|another|half a|a few|a couple of) (?:more )?(?:second|sec|moment|minute|min|tick)s?"
_A_WHILE = (rf"(?:{_A_MOMENT}|(?:an?|\d{{1,3}}|another|half an?|a few|a couple of) (?:more )?"
            r"(?:second|minute|min|bit|while|hour)s?)")
_THAT_ONE = r"(?:that 1|this 1|it|that|this)"
_THE_FIX = rf"(?:{_THAT_ONE}|(?:the|that)(?: last)? fix)"
_THE_BED = r"(?:the |my )?(?:print |build |printer )?(?:bed|plate)"
_CLEAR = r"(?:(?:quite |really |all |completely |totally )?(?:clear(?:ed)?|empty|free|clean))"
_THE_PLATE = (r"(?:(?:(?:both|all)(?: of)? )?(?:the |my )?(?:plates?|samples?|tubes?|strips?|reactions?)|it|they|everything|"
              r"(?:the |my )?(?:heated )?(?:lid|cover))")
# For a run's "Is the plate in, and the lid closed?": what goes in, and a lid that shuts, kept apart -- so a sentence to a
# colleague doesn't start the run (2026-12-30). "put"/"shut" take an "I" ("I've put it in"); "closed"/"shut" on their
# own are for the lid or "it", not the plate; "sealed" starts nothing. ("The plate's in." alone still answers the question.)
_PLATES = r"(?:(?:(?:both|all)(?: of)? )?(?:the |my )?(?:plates?|samples?|tubes?|strips?|reactions?)|it|they|everything)"
_THE_LID = r"(?:(?:the |my )?(?:heated )?(?:lid|cover)|it)"
_NOW_IN, _NOW_SHUT = r"(?:(?:all |both |already )?(?:in(?: there| place)?|loaded)(?: now)?)", r"(?:(?:already )?(?:closed|shut|down)(?: now)?)"
_IS, _IN = r"(?:'?s|'re| is| are| has been| have been)", (r"(?:(?:all |both |already )?(?:in(?: there| place)?|loaded|closed|shut|sealed)(?: now)?)")
# What is said, in the order it is looked for: a longer phrase before the shorter one it begins with.
_SAID_TO_AN_OFFER = (
    ("doubts", r"yeah right(?! now)"),
    ("later", r"not (?:just |quite )?yet|(?:i'm )?not sure|i don't know|no idea|almost|nearly|"
              r"(?:i'm |we're |it's )?(?:not|almost|nearly) (?:quite )?(?:ready|there|done)(?: yet)?|"
              rf"(?:wait|hold on|hang on)(?: (?:for )?{_A_WHILE})?|(?:just )?give me (?:just )?{_A_WHILE}|"
              rf"in {_A_WHILE}|(?:just )?{_A_MOMENT}|"
              rf"let me (?:just )?(?:check|look|see|have a look|take a look|clear (?:it|{_THE_BED}))(?: first| off)?|"
              rf"(?:don't|do not)(?: (?:start|print|do|run))?(?: {_THAT_ONE})?(?: just)? yet"),
    ("agrees", r"no (?:problem|worries)"),
    ("no", r"no way|no|nope|nah|negative|(?:maybe )?later(?: on)?|never ?mind|scratch that|"
           rf"i(?:'?ve| have)? changed my mind|skip {_THAT_ONE}|forget (?:about )?{_THAT_ONE}|"
           rf"not (?:now|today|right now|at the moment|really|this time|{_THAT_ONE})|"
           r"(?:don't|do not)(?: (?:do|start|print|run|bother|worry|delete|erase|remove|wipe|forget|undo|approve|use)"
           rf"(?: (?:{_THAT_ONE}|about it|the print))?)?|"
           rf"(?:leave|keep) {_THAT_ONE}(?: (?:as it is|alone|be|in|on|off|there))?|cancel(?: {_THAT_ONE})?|"
           r"i(?:'?m| am) (?:good|fine)|i (?:didn't|did not|don't|do not)|it(?:'?s| is) not|it isn't|"
           r"(?:that's |that is )?(?:wrong|not (?:right|it|what i (?:meant|said|want|wanted)))"),
    ("yes", r"yes(?: sir)?|yeah|yep|yup|yea|affirmative"),
    ("sure", rf"(?:i'm )?sure(?: thing)?|please do(?: {_THAT_ONE}| so)?|(?:that(?:'?s| is) )?correct|(?:let's )?go for it|"
             rf"that(?:'?s| is) right|it is|go ahead(?: and (?:do|start|print|run) {_THAT_ONE})?|"
             rf"(?:let's |just )?do (?:{_THAT_ONE}|so)"),
    ("meant", r"that(?:'?s| is) (?:the 1|what i (?:meant|said|want|wanted))|that 1|i (?:did|do)"),
    ("that's it", r"that(?:'?s| is)(?: it)?"),
    ("doubts", r"i (?:think|guess|suppose|believe|hope)(?: so| that| it's)?|probably|maybe|possibly|"
               r"(?:it )?should be|got it|i see|cool|nice"),
    ("agrees", r"(?:(?:it|that|everything)'s |we're |i'm )?(?:all )?(?:good|ready|set|fine|okay|ok|great|perfect)"
               r"(?: to go)?|alright|all right|right|exactly|absolutely|definitely|certainly|totally|of course|true|"
               r"sounds good|m+h+m+|mm+[ -]?hm+|uh[ -]?huh|please|let's go|(?:let's |just )?do"),
    ("thanks", r"thanks(?: a lot)?|thank you(?: (?:very|so) much)?"),
    ("", r"puck|now|then|just|also|oh|ah|um|uh|er|hmm|well|so|and|hey|hi|sorry|actually|(?:can|could|will|would) you|"
         r"you (?:can|may)|-"),
)
_ERASE, _FOR_GOOD = r"erase|wipe|scrub|get rid of", r"(?: (?:for good|permanently|forever|completely|everywhere))?"
# The act on offer by its own name, looked for before those: "print it" to "Is the bed clear?".
_ITS_OWN = {
    "machine_print_go": (
        ("later", rf"(?:{_THE_BED}|{_THAT_ONE})(?:'?s| is) (?:not|nearly|almost) {_CLEAR}(?: yet)?|"
                  rf"(?:{_THE_BED}|{_THAT_ONE}) isn't {_CLEAR}(?: yet)?|not {_CLEAR}(?: yet)?|"
                  r"it isn't(?: yet)?|it(?:'?s| is) not(?: yet)?|"
                  r"there(?:'?s| is) (?:still )?(?:something|stuff|a print|an? (?:old|other) 1)(?: still)? on "
                  rf"(?:it|there|{_THE_BED})"),
        ("no", r"cancel the print"),   # (to "Did you mean: pause the print on the Prusa?" it is something else to do)
        ("doubts", rf"please {_CLEAR}|{_CLEAR} please"),   # (whoever is asked to clear it stands there)
        ("act", rf"(?:(?:{_THE_BED}|it)(?:'?s| is| looks) |bed )?{_CLEAR}|"
                rf"i(?:'?ve| have)? (?:just |already )?(?:cleared|emptied) (?:{_THAT_ONE}|{_THE_BED})(?: off)?|"
                rf"(?:print|start|run)(?: (?:{_THAT_ONE}|the print|printing|the printer))?|begin"),
        # ("You can go." is said to a colleague, "Okay, that's clear." to whoever has explained something)
        ("agrees", rf"(?:{_THAT_ONE}|everything)(?:'?s| is| looks) {_CLEAR}|go(?! ahead| for)")),
    # ("Is the plate in, and the lid closed? Say yes to start it.": the instrument's own question, runs.py)
    "machine_run_go": (
        ("later", rf"{_THE_PLATE}(?:{_IS} (?:not|nearly|almost|still)| isn't| aren't) (?:{_IN}|open|out)(?: yet)?|not {_IN}(?: yet)?|"
                  rf"(?:it|the lid)(?:'?s| is) open|(?:it|they) (?:isn't|aren't)(?: yet)?|(?:it's|it is|they're|they are) not(?: yet)?|"
                  rf"let me (?:just )?(?:(?:put|get) {_THE_PLATE} in|(?:close|shut|load|seal|spin) {_THE_PLATE}(?: down)?)(?: first)?"),
        ("no", r"cancel the (?:run|protocol|program|pcr)"),
        ("act", rf"i(?:'?ve| have)? (?:just |already )?(?:put {_PLATES} in|loaded {_PLATES}|(?:closed|shut) {_THE_LID})|"
                rf"(?:loaded {_PLATES}|closed {_THE_LID})|{_PLATES}(?:{_IS})? {_NOW_IN}|{_THE_LID}(?:{_IS})? {_NOW_SHUT}|"
                rf"{_NOW_IN}|{_NOW_SHUT}|they are|both(?: are)?|"
                rf"(?:run|start|begin)(?: (?:{_THAT_ONE}|the (?:run|protocol|program|pcr|cycler)))?")),
    # ("Let Jacques go on? Say yes if everything is clear.")
    "machine_resume_go": (
        ("later", rf"(?:{_THAT_ONE}|everything|the (?:deck|bed|rack))(?:'?s| is) (?:not|nearly|almost) {_CLEAR}(?: yet)?|not {_CLEAR}(?: yet)?|"
                  r"it isn't(?: yet)?|it(?:'?s| is) not(?: yet)?"),
        ("no", rf"(?:stay|keep (?:{_THAT_ONE}|them)) (?:frozen|paused|still)|(?:leave|keep) them(?: (?:as they are|alone|be|there))?"),
        # ("Resume the print." is one as well, if it is that print that was asked about: Freezing._says_which. It let the robot go)
        ("act", rf"(?:(?:{_THAT_ONE}|everything|the (?:deck|bed|rack))(?:'?s| is| looks) )?{_CLEAR}|"
                rf"(?:resume|unfreeze|unpause|continue)(?: (?:{_THAT_ONE}|them))?|carry on|"
                rf"let (?:{_THAT_ONE}|them|him|her) go(?: on)?|go on")),
    # ("End the print on the Prusa for good? Say yes to end it.": "Cancel it." is said to take that back, too: asked again)
    "machine_kill_go": (
        ("no", rf"(?:leave|keep) (?:{_THAT_ONE}|them)(?: (?:paused|frozen|as (?:it is|they are)))?|(?:don't|do not) (?:end|kill|stop|cancel) (?:{_THAT_ONE}|them)"),
        # ("End the print." is one as well, if it is that print: Freezing._says_which. "Abort!" and "Stop the run!" never are:
        # shouted at the other machine, they ended this one's job)
        ("act", rf"(?:end|kill|terminate)(?: (?:{_THAT_ONE}|them))?(?: for good)?|(?:stop|cancel) (?:{_THAT_ONE}|them) for good|for good"),
        ("doubts", rf"(?:cancel|stop)(?: (?:{_THAT_ONE}|them))?")),
    "unremember": (("either", rf"(?:forget|delete|remove|{_ERASE}) (?:about )?{_THAT_ONE}{_FOR_GOOD}"),),
    "forget_last": (("act", rf"(?:delete|remove|{_ERASE}) (?:{_THAT_ONE}|all of (?:it|that)|"
                            rf"what i said(?: (?:before|earlier|then))?){_FOR_GOOD}"),
                    ("either", rf"forget (?:about )?{_THAT_ONE}{_FOR_GOOD}")),
    "skill_approve": (("act", rf"(?:turn|switch) (?:{_THAT_ONE}|the skill) on|(?:turn|switch) on(?: (?:{_THAT_ONE}|the skill))?|"
                              rf"approve(?: (?:{_THAT_ONE}|the skill))?|use {_THAT_ONE}"),),
    "fix_undo": (("act", rf"take {_THE_FIX} (?:back )?out(?: again)?|take out {_THE_FIX}|(?:undo|remove) {_THE_FIX}"),),
    "fix_decline": (("act", rf"decline(?: {_THE_FIX})?|(?:drop|reject) {_THE_FIX}|(?:set|put) {_THAT_ONE} aside|"
                            rf"don't draft {_THAT_ONE}(?: again)?"),),
    "protocol_start": (("act", rf"(?:run|start|open|load|begin)(?: (?:{_THAT_ONE}|the protocol))?"),),
    "note_go_on": (("act", rf"pick {_THAT_ONE} up|(?:continue|carry on|go on|keep going)"
                           rf"(?: (?:with )?(?:{_THAT_ONE}|the (?:lab )?(?:entry|note)))?"),),
}
# Said to a print's question without being an answer in so many words, but about nothing else: "I think the bed is
# clear.", "Is it clear?", "Start it when it's empty.", "Once I've cleared it." Not left to the model either.
_ABOUT_THE_BED = re.compile(r"\b(?:clear(?:ed|ing)?|empt(?:y|ied))\b")
_ABOUT_THE_PLATE = re.compile(r"\b(?:plates?|tubes?|strips?|lid|cover|loaded|sealed)\b|\b(?:is|are) (?:it|they) (?:all )?in\b")
_ABOUT_STARTING = re.compile(r"\b(?:start|print|run) (?:it|that|the print)\b")
_BEGINS_WITH_YES = re.compile(r"(?:(?:oh|um|uh|well|so|okay|ok)\s+)*(?:yes|yeah|yep|yup|sure)\b")
# ("Yes, I'm in the library.", "Yes, I'm at the museum." And not "Yes, I left the library.", "Yes, class is over.", "Yes, I'm not in the library any more.")
_NO_LONGER_THERE = re.compile(r"(?:(?:i|we|they|everybody|everyone)(?:'?ve| have)? (?:just |all )?left|out of|over|finished|gone|(?:not|no longer) (?:in|at) .* any ?more|no longer (?:in|at))\b")
_BUT_STILL = re.compile(r"\b(?:but|isn'?t|aren'?t|haven'?t|hasn'?t|when|once|if|until|till|after|before|still)\b")
_BUT_NOT_NOW = re.compile(r"\b(?:but|not|no|don'?t|isn'?t|never|later|when|once|if|until|till|after|before|wait|soon|minutes?|seconds?|moment|tomorrow|tonight|hour|bit|next|keep|leave|stay|and|still|maybe|"
                          r"library|seminar|meeting|lecture|class(?:room)?|church|theat(?:er|re)|cinema|museum|gallery|concert|opera|(?:in|at) (?:an?|the|this) (?:talk|exam|funeral|ceremony|service|recording|reading room|waiting room|play|movie|show)|"
                          r"(?:on|in) (?:the|a|my) (?:train|bus|plane|tram|subway|metro|flight|night shift)|(?:in|to) bed|hospital|studying|reading|recording|working|sleeping|asleep|quiet|quietly|down)\b")
_SWEARS = re.compile(rf"\b(?:{_SWEARING}|hell|you (?:idiot|moron|stupid \w+|dumb \w+)|for (?:god|christ|heaven|fuck|goodness)'?s? sakes?|jesus(?: christ)?|already|exactly|absolutely|finally)\b")
_WORDS_IN_AN_ANSWER = 24   # longer than this, it is talk, not an answer


@functools.lru_cache(maxsize=32)
def _answers_to(kind: str, what: str) -> tuple[re.Pattern, tuple[str, ...]]:
    """The phrases an answer to this offer is made of, as one pattern, and what each of its groups says."""
    act, on, machine = _clean(what.replace("_", " ")).rpartition(" on ")
    whole = act + on + machine
    said = []   # ("named": the act in full. Without a yes it is the request itself, made again)
    if kind in A_START and on:   # "start the P4 case on the Prusa"
        job = re.escape(re.sub("^start ", "", act))
        said.append(("named", rf"(?:print|start|run) {job}(?: on {re.escape(machine)})?"))
    elif kind == "skill_approve" and whole:   # "turn on coin_flip"
        name = rf"(?:the )?{re.escape(re.sub('^turn on ', '', whole))}(?: skill)?"
        said.append(("named", rf"(?:turn|switch) on {name}|(?:turn|switch) {name} on"))
    elif whole and kind not in _ITS_OWN:   # a guess, as it was offered: "dim the screen"
        verb = re.escape(whole.split(" ")[0]) if kind != "whisper_off" else "(?:stop|quit)"   # (offered as "whisper mode off", too)
        said += [("no", rf"(?:don't|do not) (?:{re.escape(whole)}|{verb}(?: {_THAT_ONE})?)"),
                 ("named", re.escape(whole)), ("act", rf"{verb} {_THAT_ONE}")]
        if kind == "whisper_off":   # ("Yes, stop." ended the conversation, and it went on whispering; "Yes, normal voice." was asked once more: a
            # review, 2027-01-01. A lone "Stop." stays Puck's own here as well: "bare" maps to nothing.)
            said += [("act", r"(?:(?:use|in|with|back to) )?(?:your |the |a )?normal voice|(?:(?:talk|speak) (?:to me )?)?(?:normally|out loud|aloud)|speak up"),
                     ("act", r"(?:turn|switch|shut|knock) (?:it|that|this) off|cut (?:it|that|this) out"),
                     ("bare", verb), ("", r"i want you to|i'd like you to|(?:like|as) i said|i (?:already |just )?said (?:that|so|it)(?: already)?")]
        if kind == "machine_act":   # behind a stop/skip/go-on question (puckos.Asked): its own verb is the act, after a
            # yes ("Yes, stop!") or as the act in full ("Stop the run."). A lone "Stop." stays Puck's own and isn't a yes
            # here (its "bare" group maps to nothing): what runs is said by freezing._after_a_stop.
            verbs = r"go on|carry on|continue" if verb == "let" else verb
            of_it = rf"(?:{_THAT_ONE}|the (?:run|protocol|program|pcr|step))"
            ends = "|end|abort" if verb == "stop" else ""
            said += [("act", rf"(?:let {_THAT_ONE} (?:{verbs})|(?:{verbs}{ends}) {of_it})" + ("(?: for good)?|for good" if ends else "")),
                     ("bare", rf"(?:{verbs})")]
    said += [*_ITS_OWN.get(kind, ()), *_SAID_TO_AN_OFFER]
    phrases = "|".join(f"({words})" for _, words in said)
    return re.compile(rf"(?:{phrases})(?:\s+|$)"), tuple(says for says, _ in said)


def answer_to_offer(text: str, kind: str, what: str = "") -> str:
    """What was said to something Puck offered and waits to hear a yes to (kind: the command the yes carries out;
    what: how it was offered). The one place where a yes is read:

    "yes"     nothing but a yes, or the act by its name: "Yes, thank you.", "It's clear, start it.", "Print it."
    "no"      nothing but a no: "No thanks.", "Not now.", "Never mind."
    "later"   not yet: "Give me a second.", "Yes, in a minute.", "The bed isn't clear yet."
    "unsure"  agreeing, but not clearly enough for this act: "Okay." to a print, "Yes, but ...", "The bed's clear?"
    ""        anything else.

    A question mark is no doubt behind a plain "Yes?" -- the recognizer puts them on short answers. Behind anything else
    it is one, where the act takes a clear yes: "The bed's clear?" is asked of whoever stands at the printer."""
    said = _clean(strip_wake(text)).strip(" .'-:")
    if not said or len(said.split()) > _WORDS_IN_AN_ANSWER:
        return ""
    asked = text.rstrip().endswith("?")
    pattern, says = _answers_to(kind, what)
    at, heard = 0, set()
    last = ""
    while at < len(said) and (m := pattern.match(said, at)) is not None:
        heard.add(is_said := says[m.lastindex - 1])
        last = is_said if is_said not in ("", "thanks") else last
        at = m.end()
    if at < len(said):   # (a word in it that is no part of an answer)
        if kind in A_START and ((_ABOUT_THE_BED if kind == "machine_print_go" else _ABOUT_THE_PLATE).search(said) or
                                not asked and _ABOUT_STARTING.search(said)):
            return "unsure"
        if kind == "whisper_off" and not asked and (yes := _BEGINS_WITH_YES.match(said)) is not None and \
                (_BUT_NOT_NOW.search(said, yes.end()) is None or _NO_LONGER_THERE.search(said, yes.end()) is not None and _BUT_STILL.search(said, yes.end()) is None) and \
                (out_loud(rest := said[yes.end():].strip(), sure=False) or "whisper" not in rest and remarks(_SWEARS.sub(" ", rest))):
            return "yes"   # ("Yes, stop the damn whispering.", three times over, and then: "Okay, I'll leave it.")
        # ("Yes, but ...": what comes behind it is about the offer. "Yes, how much filament is that?" is a question.)
        return "unsure" if _BEGINS_WITH_YES.match(said) and not asked else ""
    # "That's the one." is a yes to "Did you mean ...?" and to nothing else. "Thanks, that's it." is how people stop:
    # said while Puck waited to hear whether the bed is clear, it started the print (2026-12-22).
    if (kind not in _ITS_OWN or kind in ("unremember", "forget_last")) and (
            "meant" in heard or "that's it" in heard and kind not in _TAKES_A_CLEAR_YES):
        heard.add("sure")
    if heard & {"yes", "sure", "act"}:
        if heard & {"no", "doubts"}:
            return "unsure"
        if "later" in heard:   # ("Yes, in a minute." -- but "Wait... yes, it's clear.": which of them now?)
            return "later" if last == "later" else "unsure"
        return "unsure" if asked and "yes" not in heard and kind in _TAKES_A_CLEAR_YES else "yes"
    if "later" in heard or "no" in heard:
        return "later" if "later" in heard else "no"
    # ("Forget it." to "Say yes, and I'll forget it.": that, or never mind?)
    if heard & {"either", "doubts", "meant", "that's it"}:
        return "unsure"
    if "agrees" in heard:
        if kind == "protocol_start" and "thanks" in heard:
            return ""   # ("Say run it to start." "Okay, thanks.": they only wanted to know, and were read step 1)
        return "unsure" if asked or kind in _TAKES_A_CLEAR_YES else "yes"
    return ""


def behind_a_yes(text: str, kind: str, what: str = "") -> Command | None:
    """What is asked for in one breath with a yes to an offer (kind, what: as in answer_to_offer), if it is done in a
    moment: "Yes, start it, and set a timer for 28 minutes." Such a yes is none, for "Yes, but set a timer first." is one
    breath too: Puck does this much, and asks once more. What would ask something itself is left, and said to be. None
    for anything else, and for the act on offer in other words."""
    yes = [m for m in list(_SEAM.finditer(text))[:6]
           if m["thought"] is None and answer_to_offer(text[:m.start()], kind, what) == "yes"]
    if not (yes or _BEGINS_WITH_YES.match(_clean(strip_wake(text))) or answer_to_offer(text, kind, what) == "unsure"):
        return None
    asked = parse(text) or (parse(text[yes[-1].end():]) if yes else None)   # ("Sure, and ...": read without its "sure")
    every = [Command("not_done", text=LEFT_OUT) if c.kind in _ASKS_FIRST else c for c in parts(asked)]
    return _in_turn(every) if every and all(c.kind in _DONE_AT_ONCE and c.kind != kind for c in every) else None


def and_then(cmd: Command | None, last: Command) -> Command:
    """The one, and then the other."""
    return _in_turn([cmd, last]) if cmd is not None else last


def answers_some_offer(text: str) -> bool:
    """Would this be a yes, a no or a "not yet" to anything Puck offers? (No new routine starts with it: routines.py)"""
    return any(answer_to_offer(text, kind) in ("yes", "no", "later") for kind in ("", *_ITS_OWN))


_YES_TO_IT = re.compile(r"^\W*(?:oh\W+|um\W+|uh\W+)?(?:yes|yeah|yep|yup|sure|okay|ok|please|absolutely|definitely|of course|right)\b"
                        r"(?:[\s,.!]+(?:please|puck|let'?s(?: do (?:it|that))?|let'?s go|do it|go ahead|we (?:shall|should|can)|thanks|thank you)\b)*[\s,.!-]*", re.I)
_NOT_NOW = _whole(r"(?:no|nope|nah|not)(?: (?:now|yet|today|really|right now|at the moment|thanks|thank you|that'?s (?:okay|fine|all|it)|"
                  r"i'?m (?:good|fine|done)|leave it(?: as it is)?|it'?s (?:done|fine|finished)|maybe later|later|don'?t))*",
                  r"(?:maybe )?later", r"leave it(?: as it is)?", r"never ?mind", r"don'?t", r"skip (?:it|that)", r"forget (?:it|about it)",
                  r"(?:it'?s|that'?s) (?:done|fine|finished|okay|all)", r"(?:i'?m|we'?re) (?:done|good|finished)(?: with (?:it|that))?")


# A timer order said in the middle of a lab entry, and nothing else: set one, cancel one, change one. What reads as part
# of the entry is written, not acted on: "Timer for the overnight cultures was 16 hours" set a 16-hour timer and
# never reached the notebook, and so did "Kill the timer and restart the run" and "Did the timer go off before we
# plated?" (the audit, 2026-12-19).
_ORDERS_A_TIMER = ("timer_set", "timer_cancel", "timer_change", "timer_extend", "timer_multi", "timer_ask")
# An order begins as one: "Set a timer for an hour and a half", "Can you start a timer?", "Remind me in ten minutes to...".
# (Told by the words in it instead, "and a half" and "while the plates dry" made orders into dictation, and no timer was
# set: the second review of the audit, 2026-12-19.)
_GIVES_AN_ORDER = re.compile(r"(?:(?:please|can you|could you|would you|will you|go ahead and|now)\s+)*"
                             r"(?:set|start|cancel|stop|kill|delete|remove|clear|reset|restart|change|make|add|put on|"
                             r"extend|remind me (?:in|after)\b)\b", re.I)
# ...or it is nothing but a timer and its time: "Timer 10 minutes", "Five minute timer", "A timer for an hour and a half".
_ONLY_A_TIME = frozenset("""a an the timer timers for and half of minute minutes min mins hour hours hr hrs second seconds
    sec secs please puck""".split())


def orders_a_timer_while_dictating(text: str, cmd: Command | None) -> bool:
    """Is this piece of a lab entry an order to Puck about a timer, rather than something to write down?"""
    # "Set a timer." asks "For how long?"; "Remind me to order more agarose" is something to write down.
    if cmd is None or cmd.kind not in _ORDERS_A_TIMER:
        return False
    said = _strip_lead(_clean(text)).strip(" .!?")
    if _GIVES_AN_ORDER.match(said):
        return True
    words = re.findall(r"[a-z]+|\d+(?:\.\d+)?", normalize(said).lower())
    return "timer" in words and all(w in _ONLY_A_TIME or w[0].isdigit() for w in words)


# "Set a timer for five minutes and then add 350 microliters of N3": the order is the first half of it.
_AND_THEN = re.compile(r"[,;]?\s(?:and\s)?then\s", re.I)
# What is said with an order about a timer and is no news, beside its time and the timer's name...
_OF_AN_ORDER = _ONLY_A_TIME | frozenset("""to in after by from it that this my our me all both every another one new
    more now ok okay again too also instead just thanks thank you alarm alarms countdown called named""".split())
# ...and the second order in it: "Cancel the gel timer, then set a new one for ten minutes."
_OF_TWO_ORDERS = _OF_AN_ORDER | {"then", "set", "start", "cancel", "stop", "kill", "delete", "remove", "clear", "reset",
                                 "add"}


def order_in_an_entry(sentence: str) -> tuple[Command | None, str]:
    """The order about a timer that this sentence of a lab entry is, or begins with, and the words of it."""
    cmd, begins = parse(sentence, left=False), _AND_THEN.split(sentence, maxsplit=1)[0]   # (what is left of it is written down)
    if begins != sentence and (cmd is None or cmd.then is None) \
            and orders_a_timer_while_dictating(begins, parse(begins)) \
            and _GIVES_AN_ORDER.match(_strip_lead(_clean(begins))):   # (not "A timer for ten minutes, then we washed")
        return parse(begins), begins
    return (cmd if orders_a_timer_while_dictating(sentence, cmd) else None), sentence


def says_more_than(cmd: Command, text: str) -> bool:
    """Does it say anything beside this order about a timer? Then it is something for the notebook too."""
    said = normalize(_strip_lead(_clean(text))).lower()
    if verb := _GIVES_AN_ORDER.match(said):
        said = said[verb.end():]
        if verb[0].startswith("remind"):   # all of it is the reminder; an amount in it is for the notebook as well
            return bool(re.search(r"\b(?:to|that|about)\b.*\d", said))
    known = _OF_AN_ORDER if cmd.then is None else _OF_TWO_ORDERS
    named = {w for c in (cmd, cmd.then) if c is not None and not re.search(r"\d", c.label)
             for w in re.findall(r"[a-z]+", c.label.lower())}
    for name in re.findall(r"((?:[a-z]+ ){1,3})timers?\b", said):   # "the gel timer"
        named.update(name.split())
    return any(w not in known and w not in named and normalize(w).isalpha()   # ("five and ten minutes")
               for w in re.findall(r"[a-z]+", said))


_CHANGED_MIND = re.compile(r"(?:(?:oh|ah|um|uh|actually|wait|sorry|no|nope|hmm|okay|ok)[\s,.!]+)*"
                           r"(?:never ?mind|forget (?:it|that|about it)|cancel(?: that| it)?|nothing|scratch that|"
                           r"don'?t (?:bother|worry)(?: about it)?|no(?:thing)?(?: thanks| thank you)?|not now|later|"
                           r"i changed my mind)(?:[\s,.!]+(?:puck|thanks|thank you|then))*", re.I)


def changes_mind(text: str) -> bool:
    """"Actually, never mind", "No, forget it", "Oh no, cancel that": an answer to "What should I add?" that adds nothing.
    They went on the list as items (the audit, 2026-12-19)."""
    return bool(_CHANGED_MIND.fullmatch(_clean(text).strip(" .!?,")))


@dataclass(frozen=True)
class Which:
    """What Puck has asked "Which one?" about: what is done, by the name of each. said: the names it said aloud, in that
    order, for "the second one" and "both"; every: what does all of them at once, where one command does."""
    choices: dict[str, Command]
    said: tuple[str, ...] = ()
    every: Command | None = None


_NONE_OF_THEM = re.compile(r"(?:no )?(?:(?:none|neither|not any)(?: of (?:them|those|these))?(?: 1)?|"
                           r"(?:just )?leave (?:them|it|both)(?: (?:all|both))?(?: (?:alone|be))?)")


def answer_to_which(text: str, asked: Which) -> Command | None:
    """The answer to that: "The gel one", "The first", "Both". It was asked, and the answer went to the model, which can
    do none of it (2026-12-22). None when it is something else: "Stop" is, with "Stop the pump" on the list, and "Set a
    timer for the gel"."""
    names = list(asked.choices)
    picked, unclear = which.chosen(text, names, list(asked.said))
    if not picked and not unclear:
        none = _NONE_OF_THEM.fullmatch(_clean(text)) or changes_mind(text)
        return Command("not_done", text="Okay.") if none else None
    kinds = {c.kind for c in (*asked.choices.values(), asked.every) if c is not None}
    own = parse_one(text)   # ("The gel timer." is one to set, by itself)
    if own is not None and own.kind not in kinds | {"timer_ask"} and not which.exactly(text, names):
        return None
    if unclear:
        return Command("hold_on", text="Which one: " + ", or ".join(unclear[:3]) + "?")
    if len(picked) == 1:
        return asked.choices[picked[0]]
    if asked.every is not None and picked == list(asked.said):
        return asked.every
    if any(kind.startswith("protocol_") or kind in ("machine_print", "machine_run") for kind in kinds):
        return Command("hold_on", text="One at a time: which one first?")
    return _in_turn([asked.choices[name] for name in picked])


def answer_to_go_on(text: str) -> Command | None:
    """To "Shall we pick up where we left off on the lab note?": yes, with the next sentence if it came in the same
    breath and plainly carries the entry on; no; or None, something else altogether."""
    if _NOT_NOW.match(_clean(text)):
        return Command("note_leave")
    if is_go_ahead(text) or answer_to_offer(text, "note_go_on") == "yes" or is_left_off(text):
        return Command("note_go_on")
    m = _YES_TO_IT.match(text)
    if not m:
        return None
    # A yes and nothing else. With more after it, it is something else that happens to begin "yeah" or "okay":
    # the offer holds the microphone open, and "Yeah, I think so, give me a second", said by someone nearby,
    # opened the entry without a word and wrote the conversation that followed into the notebook (the audit,
    # 2026-12-19); "Okay, how do I make LB?" opened it too, and was never answered.
    rest = text[m.end():].strip()
    if not rest or is_left_off(rest):
        return Command("note_go_on")
    if (also := parse(rest)) is not None and also.kind == "note_go_on":   # "Yes, continue the entry."
        return Command("note_go_on")
    # ...or what follows plainly carries the entry on: "Yes, and then I poured plates three and four."
    if _CARRIES_ON.match(rest) and not rest.endswith("?") and also is None:
        return Command("note_go_on", text=rest[0].upper() + rest[1:])
    # "Yes, and add gloves to my to-do list." is both: that was done, and nothing was said of the entry, whose next words
    # went to the model (a review, 2026-12-22). ("Okay, what time is it?" is no yes: an "okay" begins any request.)
    if _BEGINS_WITH_YES.match(_clean(strip_wake(text))) and (first := behind_a_yes(text, "note_go_on")) is not None:
        if all(c.kind == "note" for c in parts(first)):   # ("Yes, and note that it ran at 120 volts.")
            return Command("note_go_on", text=" ".join(c.text for c in parts(first)))
        return and_then(first, Command("note_go_on"))
    return None


_CARRIES_ON = re.compile(r"(?:and|then|also|next|after that|afterwards)\b", re.I)


# "Can you repeat that? I didn't hear you.": the model retold its answer, and the check on numbers then
# took the retelling for arithmetic (2026-12-16). Only when that is all they say.
_NOT_HEARD = r"(?:i |sorry i )?(?:didn't|did not|couldn't|could not|can't) (?:quite )?(?:hear|catch|get|understand) (?:you|that|it|what you said)|i missed (?:that|it|what you said)"
# "Continue, you were cut off." (2026-12-22: the model went on with an answer from seven minutes before.) What they
# missed is said again.
_CUT_OFF = (r"(?:(?:go on|keep going|continue|carry on|finish|sorry|wait|hey|and|but|no|because|i think)[ ,]+)*"
            r"(?:(?:you|your (?:voice|answer|audio)|the (?:sound|audio|voice|answer))(?:'?re|'s)? "
            r"(?:(?:were|was|got|are|is|just|have|has|been|being|had|kept|keep) )*(?:cut off|cut out|cutting out|cut short|interrupted)|"
            r"you (?:just )?(?:broke up|were breaking up|are breaking up|didn't finish|"
            r"stopped (?:halfway|midway|in the middle|mid[- ]?(?:sentence|way))(?: (?:through|of (?:it|that|the sentence)))?))")
_REPEAT = re.compile(
    rf"(?:(?:sorry|pardon(?: me)?|excuse me|wait|{_NOT_HEARD}) )*"
    r"(?:(?:(?:can|could|would|will) you )?(?:please )?(?:just )?(?:repeat (?:that|it|yourself|your (?:last )?answer|the (?:last )?answer|"
    r"what you (?:just )?said)|say (?:that|it|what you (?:just )?said)(?: (?:one|1) more time| once more| again))|"
    r"what (?:did|was it) you (?:just )?(?:say|said)|what was that|come again|say again|repeat|(?:one|1) more time|once more|"
    rf"{_NOT_HEARD}|{_CUT_OFF}|pardon(?: me)?)"
    rf"(?: (?:again|please|for me|(?:one|1) more time|once more|{_NOT_HEARD}))*")


_READ_ON = re.compile(r"(?:(?:yes|yeah|yep|sure|okay|ok|please|and|puck) )*(?:go on|go ahead|keep (?:going|reading)|carry on|"
                      r"continue(?: reading)?|read on|(?:read )?(?:me )?(?:the rest|more)(?: of (?:it|that|them))?|"
                      r"read (?:me )?(?:it all|all of it)|and then|what else)(?: (?:please|puck|now|then|with it))*")


def goes_on(text: str) -> bool:
    """"Go on", "the rest, please", or a bare yes: to "There's more. Say go on ..."."""
    s = _clean(strip_wake(text)).strip(" .,!?")
    return only_a_yes(s) or _READ_ON.fullmatch(s) is not None


_AND_NOW = re.compile(r"(?:(?:okay|ok|and|so|alright|all right|well) )*(?:(?:what|how) about (?:right )?now|and (?:right )?now|"
                      r"(?:what|how) is it (?:right )?now|check (?:it )?again|(?:try|measure) (?:it |that )?again)(?: (?:please|puck|then))*")


def and_now(text: str) -> bool:
    """"What about now?", and nothing else: what was asked before it, once more."""
    return _AND_NOW.fullmatch(_clean(strip_wake(text)).strip(" .,!?")) is not None


def is_repeat(text: str) -> bool:
    """They want to hear the last answer again: nothing else was said."""
    s = _clean(strip_wake(text)).strip()
    return bool(_REPEAT.fullmatch(s) or _REPEAT.fullmatch(_strip_lead(s)))


# (each round taken whole, "(?>": a hum can be cut up in as many ways as it has letters, and eighteen "mm-hmm" with
# another word behind them were tried in every way of all of them, 2.2 s in which the whole server stood still: 2026-12-22)
_BACKCHANNEL = re.compile(r"(?>(?:oh|ah|uh|um|huh|m+h*m*|mm+ ?hm+|h+m+|uh[- ]?huh|yeah|yes|yep|yup|no|nope|nah|right|okay|ok|"
                          r"sure|cool|nice|great|exactly|totally|definitely|absolutely|true|i see|got it|"
                          r"sounds good|of course|all right|alright|for sure|makes sense|thanks|thank you)\b[ ,.!?-]*)+", re.I)


def is_backchannel(text: str) -> bool:
    """Nothing but the noises people make while someone else talks: "yeah, yeah", "mm-hm, right"."""
    return bool(_BACKCHANNEL.fullmatch(text.strip()))


# "Yo, Parker, what time is it?" (2026-12-15): a name nobody here has, in front of a question. It searched
# the web for the time and was eight hours out. Only for questions that change nothing: "Dave, stop the
# timer" may well be meant for Dave.
_A_NAME = re.compile(r"^\W*(?:(?:hey|hi|hay|yo|eh|oh|okay|ok|a|so|um|uh)[\s,]+)*[a-z][\w'’-]*\s*[,.!?:;]+\s*(?P<rest>\w.*)$", re.I | re.S)
ONLY_ASKS = {"culture_ask", "culture_moved", "culture_list", "culture_due", "recipe_ask", "recipe_list",
             "time", "date", "battery", "weather", "wifi", "health", "about", "about_net", "about_firmware",
             "location", "volume_ask", "voice_ask", "persona_ask", "memory", "timer_query", "abilities",
             "build_ask", "build_why", "project_list", "project_ask"}


# "Remind me, what's the date?" is a question. (It was answered, and then came "In how long?": 2026-12-31)
_REMIND_ME_WHAT = re.compile(r"^((?:\W*(?:hey|ok|okay|so|and|puck|please|(?:can|could|would|will) you)\b)*\W*)remind me\s*[,:]\s*"
                             r"(?=(?:(?:what|how|where|which|who|why)(?:['’]?s)?|whose|when (?:is|are|was|were|did|do|does|will)|(?:do|have) (?:i|we|you|they)|"   # ("have the gel ready at three")
                             r"(?:is|are|was|were|did|does|has) (?:the|my|there|i|we|you|it|that|this|any))\b)", re.I)


# "That's enough, whisper mode." turned it on, and "okay that's enough, blackout mode" the screen off: only the second half was read (2027-01-01).
# (Not "Stop, whisper mode.", which asks for it, nor "That's it, whisper mode!")
_ENOUGH_OF_IT = r"(?:that'?s (?:quite |really )?enough|(?:that'?ll|that will) do|enough(?: (?:of|with)(?: (?:that|this|it)\b)?)|enough(?= (?:whispering|blackout|black|(?:the |your |that |this )?\w+ mode))|(?:turn|switch) (?:it|this|that) off|(?:stop|quit|end|leave|exit|drop) (?:it|this|that)|no more|i'?m done|we'?re done)"
_A_MODE = r"(?:(?:with|of) )?(?:the |your |that |this )?(?P<mode{n}>whisper(?:ing)?|blackout|black[ -]?out|dark)(?: mode)?"
_MODE_IS_OVER = re.compile(rf"^\W*(?:(?:okay|ok|all ?right|puck|hey|so|well|please|now|no)\W+)*(?:{_ENOUGH_OF_IT}(?: now)?\W+{_A_MODE.format(n=1)}|"
                           rf"{_A_MODE.format(n=2)}\W+{_ENOUGH_OF_IT})(?:\W+(?:please|now|already|puck|thanks|thank you))*\W*$", re.I)


def _a_mode_is_over(text: str) -> Command | None:
    if (m := _MODE_IS_OVER.match(text.replace("’", "'"))) is None or text.rstrip().endswith("?"):
        return None
    return Command("whisper_off") if (m["mode1"] or m["mode2"]).lower().startswith("whisper") else Command("screen_mode", label="normal")


def parse(text: str, left: bool = True) -> Command | None:
    """A command in what was said, or None for anything the model should answer. Several, asked for in one breath, come
    one behind the other (Command.then), in the order they were said. left: a stop in it that isn't done is said to be left."""
    text = _CURSES.sub(" ", _REMIND_ME_WHAT.sub(r"\1", sane(text)))
    cmd = _parse_all(text)
    if not left:
        return cmd
    from .machines import stop_words   # (it makes its commands with this module)
    if (right := stop_words.who_is_he(names := stop_words.put_right(text))) != text and (right != names or cmd is None or any(c.kind == "not_done" for c in parts(cmd)) or stop_words.one_is_left(right, cmd)):
        both = _parse_all(right)   # ("Cancel the timer and also stop Bronzino.": only the timer, and without a word. A review, 2027-01-01)
        if any(c.kind == stop_words.FREEZE for c in parts(both)):
            text, cmd = right, both
    return with_what_is_left(text, cmd)


def with_what_is_left(text: str, cmd: Command | None) -> Command | None:
    """...and that a stop in it isn't done, where that is so (stop_words.one_is_left), or something else that was plainly asked of Puck (left_over)."""
    from .machines import stop_words   # (it makes its commands with this module)
    if cmd is None:
        return None
    done = parts(cmd)
    if not stop_words.one_is_left(text, cmd) and (
            len(text) > LONGEST_COMMAND or any(c.kind in _SAYS_ENOUGH or c.kind.startswith(_ALL_OF_IT) for c in done) or
            not left_over.is_left(text, done, parse_one, _asks_puck, tuple(_ONLY_TOLD), lambda said: parts(_parse_all(said)))):
        return cmd
    return _in_turn([*(c for c in done if c.kind not in _ASKS_BACK), Command("not_done", text=LEFT_OUT), *(c for c in done if c.kind in _ASKS_BACK)])


def _parse_all(text: str) -> Command | None:
    cmd = _parse_these(text)
    plainer = _IF_YOU_COULD.sub(r"\g<at>please ", _WHAT_WAS_IT.sub(r"\g<for> ", _NOT_BEFORE.sub(r"\g<in>", text)))
    if (m := _THAT_D_BE_GREAT.search(plainer)) is not None and m.start():
        plainer = plainer[:m.start()]
    if plainer != text and (cmd is None or cmd.kind not in _RUNS_ON and cmd.kind != "stop"):   # (what is noted is in their own words)
        other = _parse_these(plainer)
        if other is not None and other.kind != "lookup_own" and (cmd is None or cmd.kind in ("lookup_own", "timer_ask", "not_done") or len(parts(other)) > len(parts(cmd)) or
                                                                      len(parts(other)) == len(parts(cmd)) and (any(c.kind == "not_done" for c in parts(cmd)) or other.kind == cmd.kind == "timer_set" and other.label and not cmd.label)):
            return other
    return cmd


_CLAUSE_ENDS = re.compile(r"(?<![,.;:!?])[,.;:!?]++\s+|(?<!\s)\s++(?=(?:while|when|as|so|because|since|until|till|and|then|before|after|in case)\b)", re.I)
_SEARCH_FIRST = re.compile(r"\W*(?:(?:okay|ok|so|well|and|then|now|hey|hi|puck|please|just|also|can|could|would|will|you|i|we|want|need|like|i'd|to|help|me|go|let|let's|quickly)\W+)*"
                           r"(?:search|look|check|find|google|open|pull up|bring up|go (?:to|through|over|back)|what|which|who|when|where|how|is|are|was|were|do|does|did|any|anything|has|had|show|read)\b", re.I)


def _in_passing(text: str) -> tuple[bool, Command | None]:
    """"Remind me in ten minutes to check my email.", "Turn on the flashlight so I can find my primers.", "Pause the print, I have to look at my notes.":
    what is asked there begins no search of their things, as it did until 2027-01-02. Is it so, and what is asked?"""
    clauses = [c for c in _CLAUSE_ENDS.split(text) if c.strip()]
    others = [c for c in clauses if not _THEY_LOOK.match(c)]
    they_look = len(others) < len(clauses) and not _asks_for_their_own(" ".join(others))   # ("I have to check my email and set a timer.": the model's)
    if not clauses or not they_look and _asks_for_their_own(clauses[0]) and _SEARCH_FIRST.match(clauses[0]):
        return False, None
    token = _NO_SEARCH.set(True)
    try:
        cmd = _read_as_one(text)
    finally:
        _NO_SEARCH.reset(token)
    if cmd is not None and not (cmd.kind in _WANTED_FOR or cmd.kind in _CAN_FOLLOW or cmd.kind in _ASKS_BACK):
        cmd = None
    return they_look or cmd is not None, cmd


def _parse_these(text: str) -> Command | None:
    if (over := _a_mode_is_over(text)) is not None:
        return over
    from . import reminders   # (it makes its commands with this module)
    if (cmd := reminders.told_behind(text)) is not None:   # ("I need to order agar tomorrow. Remind me at nine.")
        return cmd
    if len(text) <= LONGEST_COMMAND and (several := in_one_breath(text)) is not None:
        if several == Command("stop") and (cmd := parse_machine(text)) is not None:
            return cmd   # ("No, stop!", with a print on its way to the printer: the print, not a ringing timer)
        return several
    cmd = parse_one(text)
    if cmd is not None and cmd.kind in ("timer_set", "timer_ask", "reminder_set", "reminder_ask", "todo_add"):
        # ("Remind me in an hour to flip the plates. In the meantime, play some music.": all of that was the name of the timer)
        for n, end in enumerate(itertools.islice(_A_SENTENCE_ENDS.finditer(text), 4)):
            if _GOES_ON_TO_THE_END.search(text[:end.start()]) or n == 0 and (asks := parse_one(text[:end.start()])) is not None and asks.kind in ("timer_ask", "reminder_ask", "todo_ask"):
                break
            if left_over.asked(text[end.end():]) and (alone := parse_one(_TRAILS_OFF.sub("", text[:end.start()]))) is not None and alone.kind in ("timer_set", "reminder_set", "todo_add"):
                return alone   # (with_what_is_left says so)
    if cmd is not None and (cmd.kind == "todo_add" and re.fullmatch(rf"(?:{_DROP_IT})\W*", cmd.text, re.I)):
        return None   # ("One more thing for my list, never mind.")
    if cmd is not None and cmd.kind == "timer_set" and cmd.label and not cmd.every and not re.search(r"\b(?:remind|called|named|labell?ed|titled|name it|call it)\b", text, re.I):
        for end in itertools.islice(left_over.BETWEEN.finditer(text), 6):   # ("Set a ten minute timer for the gel, and call Tom.")
            if left_over.is_an_order(text[end.end():]) and (alone := parse_one(text[:end.start()])) is not None and (alone.kind, alone.seconds) == (cmd.kind, cmd.seconds) and \
                    alone.label and len(alone.label) < len(cmd.label) and not re.search(rf"\bto {re.escape(alone.label)}", text, re.I):
                return alone
    if cmd is None and len(text) <= LONGEST_COMMAND:   # ("Pause the print, play some music.": the model can do neither)
        for end in itertools.islice(left_over.BETWEEN.finditer(text), 4):
            if end.start() and (left_over.is_an_order(text[end.end():]) or left_over.to_nobody(text[end.end():]) and not _only_asked(text)) and not left_over.takes_words(text[:end.start()]) and (alone := parse_one(text[:end.start()])) is not None and \
                    (alone.kind in _STAYS_SO or alone.kind in ("machine_act", "machine_freeze", "machine_kill", "timer_cancel")):
                return alone   # (with_what_is_left says so)
    return cmd


# ("Add to my list: call Tom. Order more tips. Email the vendor.", "Remind me tomorrow to do three things. Call Tom. ...")
_SEVERAL_THINGS = rf"\b(?:{_NUMBER_WORDS}|\d+|several|some|a few|these|the following) (?:\w+ )?(?:things|tasks|jobs|points|items|questions)\b"
_GOES_ON_TO_THE_END = re.compile(rf"\b(?:add|put|write|stick|pop|jot)(?: (?:this|these|that|down|something|the following))* (?:to|on|onto) (?:my|the|our)\b|\b(?:list|things|this|these|following)\s*:|"
                                 rf"{_SEVERAL_THINGS}", re.I)
_A_SENTENCE_ENDS = re.compile(r"(?:(?<!\.[a-z])(?<![.!?;])[.!?;]++\s+|,\s+(?=[^.!?;]+\?))(?=\S)", re.I)
_TRAILS_OFF = re.compile(r"(?<![\s,])(?:[\s,]++(?:and|also|oh|so|but|plus|then|while (?:we|i|you)'?(?:re|m) at it|by the way|in the meantime|meanwhile|(?:one|a) (?:more|quick|other|last) (?:thing|question)))+\W*$", re.I)
# "Remind me in ten minutes, not before, to check the plates."
_NOT_BEFORE = re.compile(r"(?P<in>\bin (?:\w+ ){1,4}?(?:seconds?|minutes?|hours?)),? (?:not (?:before|earlier|sooner|later)(?: than that)?|sharp|exactly|on the dot),?(?= to\b)", re.I)
# "Set a timer for, what was it, seven minutes."
_WHAT_WAS_IT = re.compile(r"(?P<for>\b(?:for|in|at|to|of|is|was|by|about|around))\b[\s,]+(?:(?:um+|uh+|oh|er+|like|say)[\s,]+)*(?:what (?:was|is) it|what did (?:i|we|he|she|they|it) say|what'?s it called|let me (?:see|think|check)|"
                          rf"how (?:long|much) was it|hang on|hold on)(?: again)?[\s,?]+(?=(?:(?:um+|uh+|oh)[\s,]+)*(?:\d|{_NUMBER_WORDS}\b|half\b|an?\b|quarter\b))", re.I)


# How people dress a request, in front and behind. The patterns that read one take some of that along, each its own:
# "Open the miniprep protocol, please.", "Add tips to my list, thanks.", "Okay, remember that ..." and "What's my heart
# rate right now?" went to the model, which can do none of it (2026-12-22).
# "Thanks. Remember that the tips are in drawer two.", "Great, turn on the flashlight." (the model's until 2026-12-22)
_AH = (r"great|perfect|cool|nice|awesome|excellent|good(?: (?:morning|afternoon|evening|night))?|brilliant|lovely|"
       r"got it|thanks|thank you|ugh|whoa|wow|damn(?: it)?|shit|crap|oh (?:man|boy|god|my god|dear)")
_IN_FRONT = re.compile(rf"^\W*(?:{_LEAD.pattern[1:]}|{_INTENT.pattern[1:]}|tell me[\s,]*[,:]\s*|(?:just )?(?:a |one )?"
                       r"(?:quick question|real quick|(?:more|other|last) thing|by the way)[\s,.:;!-]+|"
                       # "Also, set a timer for five minutes." went to the model, which can't (2026-12-22)
                       r"(?:also|plus|oops|whoops|yep|yup|hello(?: there)?|anyway|while you'?re at it|"
                       r"(?:(?:can|could|would|will) you )?do me a favou?r(?: and)?)[\s,.:;!-]+|"
                       rf"(?:{_AH})\s*[,.!:;-]+\s*|"
                       # (and as Puck is heard, with an order behind it: "Park, set a timer ...")
                       r"(?:park|pak|puk|pock|pug)\s*[,.!:;]+\s*|"
                       r"(?:hold on|hang on|hold it|wait|(?:just )?(?:(?:give me )?(?:an?|one)|wait an?) "
                       r"(?:sec(?:ond)?|minute|moment))\s*[,.!:;-]+\s*)", re.I)
# "Would you mind turning on the flashlight?"
_MIND_DOING = re.compile(r"^(\W*(?:[a-z]+[\s,]+){0,3}?)(?:would|do) you mind ([a-z]+)ing\b", re.I)
_ORDERS = ("turn", "set", "add", "cancel", "stop", "start", "switch", "make", "take", "read", "tell", "show", "check",
           "remember", "write", "put", "pause", "repeat", "look", "give", "open", "run", "note", "delete", "remove",
           "cross", "remind", "say", "search", "find", "pull", "mark", "print", "resume", "clear", "forget", "record",
           "log")


def _asked_to_do(text: str) -> str:
    """"Would you mind turning ..." -> "turn ...": the word, whatever the "ing" did to it ("setting", "making")."""
    if (m := _MIND_DOING.match(text)) is None:
        return text
    stem = m[2].lower()
    verb = next((v for v in _ORDERS if stem in (v, v[:-1] if v.endswith("e") else v, v + v[-1])), None)
    return text if verb is None else f"{m[1]}{verb}{text[m.end():]}"
_THANKS = r"thanks(?: a lot| so much| again)?|thank you(?: very much| so much| again)?|cheers"
_WHEN_YOU_CAN = (r"if you (?:can|could|would|will|don't mind)|when(?:ever)? you (?:can|could|get a (?:chance|minute|moment|"
                 r"second)|have a (?:chance|minute|moment|second))")
_POLITELY_PUT = (rf"please|puck|(?:right |just |for )?now|for me|{_THANKS}|real quick|quickly|{_WHEN_YOU_CAN}|"
                 r"(?:would|will|could|can) you|ok|okay")
# (not of "ten minutes from now", "Dave said thanks")
_BEHIND = (r"(?<=[^\s,])" + "".join(rf"(?<!\b{w})" for w in ("from", "by", "until", "till", "in", "the", "a")) +
           r"(?!(?:(?<=\bsay)|(?<=\bsaid))\s+(?:please|thank|ok))"
           rf"(?:[\s,]+(?:{_POLITELY_PUT}|%s))+(?=[\s.!?]*$)")
_ASKED_OF_NOW = "at the moment|currently|do you know"
_BEHIND_AN_ORDER, _BEHIND_A_QUESTION, _BEHIND_ONE_READ = (
    [re.compile(r"(?!)"), *(re.compile(_BEHIND % more, re.I) for more in each)] for each in (   # (first: nothing of it)
        ("then", "then|again"), (_ASKED_OF_NOW, _ASKED_OF_NOW + "|again"),
        (_ASKED_OF_NOW, _ASKED_OF_NOW + "|again", _ASKED_OF_NOW + "|again|then")))
_ONLY_POLITE = re.compile(rf"(?:that|this|it)?(?:[\s,]*\b(?:{_POLITELY_PUT}|then|again))+[\s.!?]*", re.I)
# ("Remember that the tips are in drawer two. Thank you." kept the thanks for good. But "He said thank you" is theirs.)
_AND_POLITE = re.compile(rf"(?<=[^\s,])(?:(?:\s*[,.!?;]\s*(?:please|puck|{_THANKS}|okay|ok|{_WHEN_YOU_CAN}|(?:would|will|could|"
                         r"can) you|that'?s (?:all|it)))+|(?<!\bsay)(?<!\bsaid)(?<!\bsays)\s+please)[\s.!?]*$", re.I)


def _undressed(text: str, read: bool) -> list[str]:
    """The sentence without what is in front ("Okay, note that they look okay."), then without what is behind it too,
    and then without an "again" there ("Say that again, thanks." needs its own). read: it is a command as it stands
    ("What was the temperature then?" is none: that is about what was just said)."""
    asked = text.rstrip().endswith("?") or _QUESTION_START.match(_strip_lead(_clean(text)))
    if (does := _asked_to_do(text)) != text:
        return [does.rstrip(" ?"), *_undressed(does.rstrip(" ?"), read)]
    bare = []
    for behind in _BEHIND_AN_ORDER if not asked else _BEHIND_ONE_READ if read else _BEHIND_A_QUESTION:
        rest = behind.sub("", text)
        for _ in range(3):
            before, rest = rest, _IN_FRONT.sub("", rest)
            if rest == before:
                break
        if rest != text and not _QUESTION_START.match(_strip_lead(_clean(rest))):
            rest = rest.rstrip(" ?")   # (the politeness's: "Can you take a note?")
        if rest not in (text, *bare) and rest.strip(" .,!?"):
            bare.append(rest)
    return bare


# What these write down, look for or delete is in their own words: of those, only what is nothing but politeness goes.
_IN_THEIR_WORDS = frozenset({"note", "note_start", "note_add_to", "remember", "unremember", "todo_add", "todo_done", "todo_remove",
                             "culture_forget", "recipe_forget",
                             "wish_add", "bug_add", "routine_teach", "lookup", "lookup_own", "think", "paper", "forget_last"})
_TAKES_THEIR_WORDS = ("note", "note_add_to", "remember", "unremember", "todo_add", "todo_done", "todo_remove", "lookup", "lookup_own",
                      "paper", "think")
_RATHER = {("lookup_own", "remembered"), ("note_start", "note"), ("noise", "volume_ask")}


def _took_it_along(cmd: Command, bare: Command) -> bool:
    """Whether a command has the politeness in it that `bare` was read without: "Take a note, please." wrote a note
    that said "please", "Is it raining at the moment?" asked about a town by the name of "the moment", and "Cancel the
    gel timer for me." lost which one (2026-12-22)."""
    if cmd.kind == bare.kind and cmd.kind in ("todo_done", "todo_remove"):
        return cmd.text != bare.text   # (an entry's name: "Cross off tips real quick.")
    if cmd.kind in _IN_THEIR_WORDS or cmd.kind != bare.kind:
        return (cmd.kind, bare.kind) in _RATHER or bool(cmd.text and _ONLY_POLITE.fullmatch(cmd.text))
    was, now = ((c.label.lower(), c.place.lower()) for c in (cmd, bare))
    return was != now and not (cmd.kind.startswith("timer_") and was[0] == f"{now[0]} again")   # ("to check it again")


def _said_of_tubes(text: str) -> bool:
    from .machines import stop_words   # (as in _only_asked)
    return stop_words.of_tubes(text)


def _is_put_off(text: str, why: str) -> bool:
    from .machines import stop_words
    return stop_words.is_put_off(why) or stop_words.calls_them_away(text)


def _only_asked(text: str) -> bool:
    """Is it only asked whether to ("We should stop Jacques, okay?")?"""
    from .machines import stop_words   # (it makes its commands with this module)
    return text.rstrip().endswith("?") and not stop_words._SMOKES_OR_BURNS.search(text) and \
        any(stop_words.is_none(_clean(piece), "?") for piece in re.split(r"[.!?,;:]+", text))


def _a_plan(text: str) -> bool:
    """Is a stop in it for later ("I need to stop Jacques before I leave today.")?"""
    from .machines import stop_words
    return stop_words.is_a_plan(text)


def parse_one(text: str) -> Command | None:
    """What a sentence asks for when it is read as one request: a routine's steps, say, are one each."""
    cmd = _read_as_one(text)
    if cmd is not None and cmd.kind == "lookup_own" and cmd.text and not _NO_SEARCH.get() and (meant := _in_passing(text))[0]:
        return meant[1]
    return cmd


def _read_as_one(text: str) -> Command | None:
    text = _REMIND_ME_WHAT.sub(r"\1", sane(text))
    if len(text) > LONGEST_COMMAND:   # a speech: only something to write down is ever this long
        return parse_todo(text[:LONGEST_COMMAND]) and None or parse_note(text) or parse_memory(text)
    cmd = _parse_whole(text)
    for bare in _undressed(text, cmd is not None):
        asked = _parse_whole(bare)
        if asked is not None and (asked.kind in ("machine_freeze", "machine_kill") or asked.text == "pause") and (_a_plan(text) or _only_asked(text) or re.search(r"\bnot (?:right |just )?(?:now|yet|today)\W*$", text, re.I)):
            continue
        if asked is not None and asked.kind == "lookup_own" and _THEY_LOOK.match(text):
            continue   # ("I need to check my email.")
        if asked is not None and (cmd is None or _took_it_along(cmd, asked)):
            cmd = replace(asked, label="unsure") if asked.kind == "forget_last" else asked   # (no undoing it: it asks)
    if cmd == Command("about_firmware", text="updates") and _FOR_THEM.search(text):
        return None   # ("Do you have any updates for me?" asks what there is to tell: here "for me" isn't politeness)
    if cmd is not None and cmd.kind in _TAKES_THEIR_WORDS and _AND_POLITE.search(cmd.text):
        cmd = replace(cmd, text=_AND_POLITE.sub("", cmd.text))   # ("Remember that it's in the door, okay?")
    if cmd is None and (m := _A_NAME.match(text)) is not None:
        asked = _parse_whole(m["rest"])
        if asked is not None and asked.kind in ONLY_ASKS:
            return asked
    # ("Cross off tips, they came today." looked for "tips, they came today" on the list)
    if (cmd is None or cmd.kind in ("todo_done", "todo_remove")) and (m := _why(text)) is not None:
        asked = parse_one(text[:m.start()])
        if asked is not None and asked.kind in _WANTED_FOR and (cmd is None or asked.kind == cmd.kind) and not (
                asked.kind == "machine_freeze" and (not asked.label and _said_of_tubes(text) or _is_put_off(text, text[m.start():]))) and not (
                asked.kind == "stop" and re.search(r"\b(?:done|all|everything|that'?s it|good|fine|okay|ok|thanks|you)\W*$",
                                                   text[:m.start()], re.I)):   # ("Done, the gel is loaded.")
            return asked
    if cmd is None and (m := _MEANWHILE.search(text)) is not None and not _plain_seams(m["what"]) and (asked := parse_one(text[:m.start()])) is not None and \
            not ((you := re.match(r"you (?:also )?", m["what"], re.I)) is not None and (left_over.is_an_order(m["what"][you.end():]) or parse_one(m["what"][you.end():]) is not None)) and \
            (asked.kind in _STAYS_SO or asked.kind == "machine_act" and asked.text.startswith("lights")):
        return asked
    if cmd is None:
        from . import projects, swap   # (as reminders, above: they make their commands with this module)
        return swap.loosely(text) or projects.loosely(text)
    return cmd


LONGEST_COMMAND = 1200   # characters


# ---- several things asked for in one breath ---------------------------------------------------

def parts(cmd: Command | None) -> list[Command]:
    """A command and what was asked for behind it, one by one."""
    return [replace(cmd, then=None), *parts(cmd.then)] if cmd is not None else []


def taken_as(text: str) -> list[Command]:
    """Every command those words can have been: each of several asked for in one breath, and all of it as one, which it
    was until 2026-12-22 (forget.py finds what was kept from them)."""
    return [*parts(parse(text)), *parts(parse_one(text))]


LEFT_OUT = "I left the rest: ask me that again."
NO_TIMER_SET = "I haven't set a timer for it."
CANCEL_WHAT = "I don't know what to cancel."
SAY_IT_THEN = {"note_that": "Now say make a note of that, and I will.",
               "remember_that": "Now say remember that, and I will."}


def points_behind(question: str) -> str:
    """"What does ethanol boil at? Make a note of that.": which of POINTS stands behind what the model is asked, or "".
    Its answer isn't there yet to be noted, and nothing said that no note was made (an audit, 2026-12-22)."""
    end = max((seam.end() for seam in _plain_seams(question)), default=0)
    cmd = parse_pointing(question[end:]) if end else None
    return cmd.kind if cmd is not None else ""


_ASKS_BACK = ("timer_ask", "timer_multi", "todo_ask", "reminder_ask", "entry_ask", "bug_ask", "protocol_ask", "machine_print", "machine_run",
              "machine_kill", "machine_resume")   # (one at a time, and last)
# Of Puck itself, in a line or two. (Behind a question for the model they are the model's too: "What's EDTA? Who are
# you?")
_OF_ITSELF = frozenset({"about", "about_net", "about_firmware", "abilities", "health", "wifi", "memory", "noise",
                        "speech_level", "voice_ask", "voice_list", "persona_ask", "volume_ask", "mic_gain_ask",
                        "note_read", "remembered", "whats_new"})
_ONLY_TOLD = _OF_ITSELF | {"time", "date", "battery", "weather", "location", "sensor", "sensors", "timer_query",
                           "todo_read", "reminder_list", "machine_status", "machine_all",
                           "culture_ask", "culture_moved", "culture_list", "culture_due", "recipe_ask", "recipe_list",
                           "build_ask", "build_why", "project_list", "project_ask"}
# What can be done behind something else. The rest (a search, a protocol, a new voice) takes a turn of its own.
_CAN_FOLLOW = _ONLY_TOLD | {*POINTS, "note_delete",
    "timer_set", "timer_cancel", "timer_extend", "timer_clock", "timer_too_long", "note", "remember", "unremember",
    "todo_add", "todo_done", "todo_remove", "reminder_set", "reminder_cancel", "reminder_move", "reminder_once",
    "entry_fix", "entry_right", "entry_later", "entry_back", "entry_checks", "usual_forget",
    "flashlight", "screen_mode", "screen_brightness", "volume", "whisper_on", "whisper_off", "whisper_back",
    "whisper_louder", "machine_act", "machine_freeze", "build_tell"}
# ...and of these, what asks nothing back, nor offers anything, and what asks before it does anything (behind_a_yes)
_DONE_AT_ONCE = _CAN_FOLLOW - {"machine_act", "note_delete", "unremember", "todo_done", "todo_remove", "reminder_cancel",
                               "reminder_move"} | {"not_done"}
_ASKS_FIRST = ("timer_ask", "timer_multi", "todo_ask", "reminder_ask", "entry_ask", "bug_ask", "protocol_ask")
_RUNS_ON = ("note", "todo_add", "remember")   # ("note that X and Y": Y is the note's too, unless it's plainly an order)
_SEARCHES = ("lookup", "lookup_own", "think", "paper")
_ALL_OF_IT = ("routine_", "wish_", "bug_", "note_start", "note_go_on", "note_add_to", "fix_", "skill_", "training_sample")   # (to the end)
# (with these nothing more is to be said: it is told already, they want it quiet, or the rest is what they look for)
_SAYS_ENOUGH = ("not_done", "stop", "stand_down", "repeat", "protocol_start", *_SEARCHES)

_POLITELY = (r"(?:(?:please|puck|now|also|then|just|and|so|(?:can|could|would|will) you|i (?:need|want) you to|"
             r"go ahead and)[\s,]+){0,6}")
# Between two requests: "never mind" takes the one before it back, with "no" the one behind it is there instead, and
# "wait", "sorry", "actually" may as well only mean that something occurs to them.
_DROP_IT = r"never ?mind|scratch that|forget (?:that|it)|cancel that"
_INSTEAD = r"no|nope|nah|i mean|i meant|(?:or )?rather"
_SECOND_THOUGHT = rf"{_DROP_IT}|{_INSTEAD}|wait|sorry|oops|whoops|actually|hang on|hold on|my bad"
# Where the next thing may begin: behind the end of a sentence, a comma or an "and", with a word that begins a request.
# (Not behind the dots of "P.C.R.") The recognizer drops commas ("... for five minutes note that the gel started"):
# without one, only what can't be the rest of the order before it (in_one_breath looks whether there is one).
_BEGINS = (r"(?:set|start|make|put|cancel|stop|delete|remove|clear|kill|turn|switch|shut|remind|wake|alert|ping|"
           r"tell|show|give me|"
           r"note|write|jot|log|record|save|take|add|cross|tick|check|mark|remember|forget|flashlight|lights?|blackout|"
           r"(?:report|file) an?(?:other)? bug|"
           r"volume|brightness|louder|quieter|dim|brighten|lower|raise|increase|decrease|reduce|mute|unmute|"
           r"pause|resume|print|run|begin|restart|get rid of|walk me through|let me know (?:how|what)|"
           r"freeze|unfreeze|halt|abort|end|emergency|blank|measure|"   # (_of_a_machine)
           r"go to|skip|next|repeat|say|speak|talk|change|open|read|look|search|google|find|explain|"
           r"whisper(?:ing)?|(?:back to |use )?(?:your |the )?(?:normal|regular|usual|full|inside) voice|"
           r"calculate|convert|"
           r"what(?:'?s)?|how(?:'?s)?|when(?:'?s)?|where(?:'?s)?|who(?:'?s)?|which|why|is|are|do|does|did|should|"
           r"(?:can|could|would|will) you|"
           r"(?:an?|another|one) [\w' .-]{0,30}?(?:timer|alarm))\b")
_SO_LONG = (rf"(?:\d+|{_NUMBER_WORDS})[ -](?:[\w'-]+ ){{0,4}}?(?:hour|minute|second)s?[ -](?:[\w'-]+ ){{0,2}}?"
            r"(?:timer|alarm)\b")   # ("The gel's loaded. Twenty minute timer.")
# "If you could put foil on my list, that would be great." (And not "If you could stop Jacques, what would happen?")
_IF_YOU_COULD = re.compile(rf"(?P<at>^\W*|[.!?;,]\s+|\b(?:and|also|so|then|okay|ok|puck),?\s+)(?:maybe )?if you (?:could|can|would)(?: (?:just|please|also|maybe|possibly|kindly))*,?\s+(?={_BEGINS})(?![^?]*\?)"
                           # (not "If you can turn off the light, we can image the gel.")
                           r"(?=[^.!?;,]*(?:[.!?;]|$|,\s*(?:(?:and|then|also|please|thanks?|(?:that|it|this)(?:'?d| would)|(?:i|we)(?:'?d|'?ll| would| will)|(?:he|she|it|there|i)'?[sm])\b|"
                           rf"(?:set|start|turn|switch|add|put|remind|cancel|pause|stop|play|call|make|take|note|tell|open|volume|flashlight)\b)))", re.I)
_THAT_D_BE_GREAT = re.compile(r"(?<![\s,.!;-])(?:[\s,.!;-]++(?:(?:that|it|this)(?:'?d| would) (?:really |just )?(?:be (?:\w+ )?(?:great|nice|lovely|good|awesome|perfect|helpful|amazing|wonderful|cool|super|appreciated|handy|useful)|help(?: (?:me|a lot|out))*)|"
                              r"(?:i|we)(?:'?d| would) (?:really )?appreciate (?:it|that))){1,3}[.!\s]*$", re.I)
_PLAIN_ORDER = (r"(?:please )?(?:(?:make a )?note that|remember that|remind me (?:to|in|on|at|tomorrow|next)|"
                r"(?:set|start) (?:an?|another|the) (?:[\w'.-]+ ){0,5}?(?:timer|alarm)|"
                r"(?:add|put) (?:[\w'-]+ ){1,6}?(?:to|on) my (?:to[- ]?do )?list|"
                r"cancel (?:the|my|that|all) (?:[\w'-]+ ){0,4}?(?:timers?|alarms?)|"
                r"turn (?:on|off) the (?:flash)?light|turn the (?:flash)?light (?:on|off))\b")
_NOT_BEHIND = "".join(rf"(?<!\b{word})" for word in (
    "to", "that", "the", "a", "an", "and", "or", "you", "i", "we", "they", "should", "not", "don't", "can", "could",
    "would", "will", "say", "says", "said", "please", "just", "also"))
_SEAM = re.compile(
    # ("Set a timer for ten minutes can you also stop Jacques")
    r"(?:(?P<mark>(?<!\.[a-z])[.!?;]+)\s+|\s*,\s*|\s+(?=(?:can|could|would|will) you (?:also|then)\b)|(?:(?<!\byou)(?<!\byou then)(?<!\byou also)|(?=\s+(?:and|plus)\b))\s+(?=(?:(?:oh|um+|uh+)\s+)?(?:and|then|also|plus|so)\b))"   # ("Add gloves to my list oh and what time is it?")
    rf"(?P<thought>(?:(?:oh|um+|uh+|well|but)[\s,.!]+){{0,2}}(?:(?!no (?:whisper|(?:your |the )?(?:normal|regular|usual|full|real) voice))(?:{_SECOND_THOUGHT})\b[\s,.!;:-]+){{1,5}})?"
    r"(?:(?:and|then|also|plus|but|so|oh|now|while (?:we|you|i)'?(?:re|m) at it|by the way|in the meantime|meanwhile|(?:one|a) more thing|another thing)[\s,]+|(?<=\?\s)if not[\s,]+|(?:okay|ok|um+|uh+|er+|well|right|all right|alright|great|cool|"
    rf"perfect|thanks|thank you|hey)\b[\s,.!]+){{0,5}}(?={_POLITELY}(?:{_BEGINS}|(?P<long>{_SO_LONG})))|"
    rf"(?P<bare>{_NOT_BEHIND}\s+)(?P<no>(?:(?:{_INSTEAD}|sorry|actually)\s+){{1,2}})?(?={_PLAIN_ORDER})", re.I)
_GOES_WRONG = re.compile(r"\b(?:crash|collid|hit|fire|smok|burn|grind|leak|hand|finger|stuck|caught|crush|control)", re.I)
_OH_MY = re.compile(r"(?:(?:oh|my|god|gosh|no|shit|fuck|crap|damn|hell|hey|wait|help|jesus|christ|uh|um|ah|ow|man|quick)\b[\s,.!]*)*", re.I)
# "Remind me in ten minutes to flip the gel. Crap, stop the robot!": a timer by the name of "flip the gel crap"
_CURSES = re.compile(r"(?<=[.!?,;])\s+(?:(?:oh|ah|my|holy|god|what the)\s+)*(?:crap|shit|damn(?: it)?|dammit|fuck|hell|god|gosh|jesus|christ|ugh|argh|yikes|whoa)[\s,.!]+(?=(?:(?:please|quick|quickly|puck|can you|could you)[\s,]+)*(?:stop|halt|freeze|pause)\b)", re.I)
# (with the groups of a _SEAM)
_A_SENTENCE_BEGINS = re.compile(r"(?P<mark>(?<!\.[a-z])[.!?;]+)\s+(?P<thought>(?!))?(?P<bare>(?!))?(?P<no>(?!))?(?P<long>(?!))?(?=\w)", re.I)
# Asked of Puck, though it is no command of its own: something to tell or look up, or a question.
_TELL_IT = (r"(?:tell me (?!when|if|once|as soon)|show me|find (?:me|us|out (?:what|who|when|where|how|why|if|whether))|look (?:\w+ )?up|search|"
            r"google(?! (?:says?|said|is|was|has|thinks)\b)|explain|calculate|convert)\b")
_ASKED = re.compile(
    r"^\W*" + _POLITELY + "(?:" + _TELL_IT + r"|give me(?! (?:just )?(?:an?|one|two|half an?) (?:quick |little )?(?:sec(?:ond)?|minute|moment|break)s?\b)|(?:turn|switch) (?:on|off|up|down)|"
    r"note (?!that\b)\w|log (?!that\b|in\b|out\b|on\b|off\b)\w|(?:write|jot) (?:it |that |this )?down\b|"
    # ("Add ethanol to my shopping list and set a timer": that one isn't Puck's, and it was passed over without a word, 2027-01-02)
    r"(?:add|put|write|jot|stick|pop|cross|check|tick|take|remove|delete)\b.{0,60}\b(?:(?:my|our) (?:[\w-]+ ){0,2}|(?:the|a) (?:to[- ]?do|shopping|grocery|order(?:ing)?|supply|packing|reading|wish) )list\b|"
    r"(?:add|put|enter|book|schedule|write|save)\b.{0,60}\b(?:in|on|to|into) (?:my|our|the) (?:calendar|schedule|diary|agenda)\b|"
    r"walk me through|(?:begin|restart) (?:the|my)\b|let me know (?:how|what)\b|(?:un)?mute\b|"
    r"(?:raise|lower|increase|decrease|reduce|brighten) (?:the|your) (?:volume|brightness|screen)\b|"
    r"(?:turn|switch) (?:the|it|that) (?:\w+ ){0,3}(?:on|off|up|down)|"
    r"(?:go|skip) to (?:the )?(?:next|step|last|previous)|next step|(?:pause|resume) \w|(?:start|stop|"
    r"cancel) the print(?:er|ing)?\b|"
    r"what(?:'?s| is| are| was| were| does?| did| would| should| can| time| day| kind)\b|how(?:'?s| (?:much|many|long|"
    r"do|does|did|is|are|hot|"
    r"cold|big|far|fast|high|should|can|would))\b|where(?:'?s| is| are| do| did| can)\b|who(?:'?s| is| was)\b|why\b|"
    r"which\b(?! (?:is|are|was|were|means?|should|will|would|reminds|makes|gives|leaves|i|we|he|she|it|they)\b(?![^?]*\?))|"   # (not "..., which is plenty")
    r"when (?:is|are|does|do|did|will|was)\b|(?:can|could|would|will) you\b|is (?:it|there|that|the|my)\b|"
    r"are (?:there|the|my|you)\b|"
    r"do (?:you|i|we)\b|does\b|did (?:i|we|you|the)\b|should (?:i|we)\b)", re.I)
_WONDERS = re.compile(r"\W*(?:\w+\W+){0,4}(?:wondering|curious|(?:want|like|love|need) to know)\b(?! (?:when|if)\b)", re.I)
_A_TAG = re.compile(r"\W*(?:(?:can|could|would|will) you(?: (?:please|do (?:that|it)(?: for me)?|manage that))?|"
                    r"is (?:that|it) (?:ok(?:ay)?|all right|fine|possible|good|right|it|all|so)|(?:do|did) you (?:get|hear|"
                    r"have) (?:that|it|me))\W*", re.I)
# A remark an order may follow: "Great, ...", "Before I forget, ...", "The gel is running, ...", "I just loaded it, ..."
_BY_THE_WAY = (rf"okay|ok|oh|and|so|yes|yeah|no|well|right|all right|alright|hm+|um+|uh+|{_AH}|"
               r"before i forget|by the way|one more thing|while i'?m at it|while i remember")
_LEADS_IN = (rf"{_BY_THE_WAY}|{_WAKE_CLEAR}|hey|hi|hello|but|now(?: that)?|then|ah|er|wait|sorry|oops|damn|done|ready|"
             r"finished|careful|look|listen|anyway|actually|finally|luckily|unfortunately|apparently|because|since|as|"
             r"while|although|(?:it )?(?:looks|seems) like|i (?:think|guess|see)(?: that)?")
# (what an order waits for: "After the gel is done, cancel the timer." cancelled it at once, 2026-12-22)
_NOT_YET = (r"(?:if|when(?:ever)?|once(?! (?:more|again))|until|till|unless|whether|after(?! all)|"
            r"before(?! i forget)|in case|as (?:soon|long) as|by the time|provided|assuming)")
# ...in a few words, or as something that has happened, or is so: "The tubes are spinning", "Incubation started"
_IN_SHORT = (
    rf"{_BY_THE_WAY}|(?:i|we)(?:'?ve| have)? forgot|(?:my |both )?hands(?: are)? (?:full|wet|dirty)|"
    r"(?:it'?s )?(?:(?:so|too|very|really|pretty) )?dark(?: in here)?|can'?t see(?: a thing| anything)?|"
    r"(?:i'?m |we'?re )?(?:all )?(?:done|finished|set|ready)(?: with [^\W\d][^,.]{1,25})?")
# (not "All you have to do is, ...", "Tell Dave he is late, ...")
_THING = (r"(?!(?:i|we|you|he|she|it|they|there|who|what|which|how|where|when|why|whose|that|than|to|not|don't|let|"
          r"make|see|check|keep|give|remember|note|perhaps|steps?|rules?|everyone|everybody|nobody|anyone|ones?|is|are|"
          r"and|or|the|my|our|your|an?)\b)[a-z][\w-]*")
_SO_IT_IS = (
    r"(?:(?:i|we)(?:'?ve| have)? (?:just|forgot)|(?:i|we) (?:can'?t|cannot) (?:see|hear|find|reach|read)|i'?m|i am|"
    r"we'?re|we are|it'?s|that'?s|there'?s|there (?:is|are)|(?:the|my|our|this|that|it)\b[^,.]{0,40}?"
    rf"(?:'?s| is| are| has| have)|(?:{_THING} ){{0,2}}{_THING}(?:'?s| is| are| has| have)) .*|"
    rf"(?:(?:the|my|our) )?(?:{_THING} ){{1,3}}(?:started|finished|failed|stopped|broke|fell|spilled|came|went|died|"
    r"crashed|arrived)"
    r"(?: .*)?")
_NO_REMARK = (rf"(?:{_NOT_YET}|should|would|could|might|must|maybe|supposed|need|want|says?|said|tells?|telling|asks?|"
              r"asking|(?<!thank )(?<!hear )(?<!see )you)")
_REMARK = re.compile(rf"\W*(?:(?:{_IN_SHORT})[\s,.!]*){{1,5}}|"
                     rf"(?!.*\b{_NO_REMARK}\b)\W*(?:(?:{_LEADS_IN})[\s,.!]+){{0,5}}(?:{_SO_IT_IS})", re.I)
# "I have to go, set a timer for five minutes.", "While I call Tom, turn off the lights.": what they do themselves. Only with one order behind it, and no "and"
# ("I have to mix it, set a timer, and spin it" is all theirs). ("Well if it crashes, stop Jacques": "well" is no "we'll")
_THEY_DO = re.compile(rf"\W*(?:(?:{_BY_THE_WAY})[\s,.!]+){{0,5}}(?P<who>(?:i'?ll|we'll)|(?:i|we)(?: will| have to| need to|(?:'?ve)? got to| gotta| must| should| (?:had )?better|'?d better|"
                      r"(?:'?m| am|'?re| are) (?:going|about) to|'?m gonna| want to)|let me|(?:while|as) (?:i|we))(?: (?:just|quickly|also|first|really|now|still))* "
                      rf"(?!(?:{_NOT_YET}|in|on|at|to|for|from|with|by|of|not|never|the|an?|step|next|tomorrow|tonight|today|later|know|hear|ask|tell|say|admit|confess|warn|see (?:if|whether|what|how|when|where)|find (?:out|me|us|an?|some|any)|look up|you|am|are|was|were|do|did|can|could)\b)(?P<what>[a-z]+"
                      rf"(?:(?!\b(?:{_NOT_YET}|you|says?|said)\b)[^.!?;])*)", re.I)
_AND_ON_IT_GOES = re.compile(rf"\b(?:and|then)\s+(?:then\s+)?(?!(?:a|one) (?:half|quarter)\b|(?:\d+|{_NUMBER_WORDS})\b)[a-z]+ [a-z]", re.I)
_ABOUT_US = re.compile(rf"\W*(?:(?:{_BY_THE_WAY})[\s,.!]+){{0,5}}(?:i|we|it|that|this|the|my|our|all|done|finished|"
                        r"ready|hold|hang|wait)\b", re.I)
_AND_CALLS_PUCK = re.compile(rf"(?P<mark>[.!?;]?)[\s,]*\b(?:(?:hey|okay|ok|so|and)[\s,]+)*{_WAKE_CLEAR}\W*$", re.I)
_WAITS = re.compile(rf"\W*(?:(?:{_LEADS_IN})[\s,.!]+){{0,5}}(?:{_NOT_YET}|(?:make sure|see|wait) (?:if|that|till|until|"
                    r"for|the|it|this)|check (?:if|that|whether|the|it|this|on))\b", re.I)
# Why they want it, behind what they want: "Cancel the gel timer, it's done.", "Turn on the flashlight so I can see."
# The model had all of it, which can do neither (2026-12-22). It tells something, to the end of what they said...
_WHY_ELSE = re.compile(
    r"(?:\s*[,.!?;\u2013\u2014]+\s+(?:(?:and|because|since|as|okay|ok|oh|well|um+|uh+|thanks|thank you|please)[\s,]+)"
    r"{0,3}|\s+(?:because|since|as)\s+|\s+so (?:that )?(?=(?:i|we) can\b)|"
    # (the recognizer drops commas)
    r"\s+(?=(?:it's|i'm|we're|there's|something's|something is|(?:i|we) (?:can't|don't))\s))"
    r"(?:i (?:think|guess) )?(?P<why>(?:"
    r"(?:i|we|it|they|he|she|there|something|somebody|someone|everything|nothing|people)(?:'\w+)?|"
    r"(?:that|this)(?: one)?(?:'?s| is| was| has| isn't| wasn't| will| won't| did| didn't| doesn't| went| looks|"
    r" sounds)|(?:the|my|our) [\w'-]+(?: [\w'-]+){0,3}?(?:'?s| is| are| was| were| has| have| had| isn't| aren't|"
    r" wasn't| won't| can't| doesn't| don't| came| went| got| looks?| sounds?| keeps?| needs?| broke| fell| ran|"
    r" \w+ed)|"
    r"(?-i:[A-Z][a-z]+) (?=(?:needs|wants|is|has|took|used|already|just)\b)|"
    r"[a-z][\w-]*'s(?= (?:done|finished|ready|over|out|gone|stuck|failing)\b)) ?\b\w.*|no need\b.*|"
    r"(?:the|my|our) [\w'-]+(?: [\w'-]+){0,3}? (?:broke|died|fell|\w{3,}ed)[\s.!]*$|"
    r"you(?:'?re| are) (?:\w+ )?(?:too|so|very) (?:loud|quiet)\b.*)", re.I | re.S)
# ...and sets no condition, puts nothing right ("..., I mean the PCR one", "..., just kidding"), names no other timer
_NO_REASON = re.compile(
    rf"\b(?:{_NOT_YET}|instead|rather|mean|meant|kidding|joking|not (?:the|that)|sure|maybe|perhaps|says?|tells?|told|"
    rf"asks?|asked|said|other|another|also|as well|either|ones?|{_TIMER_NOUN}|(?:i|we) (?:think|guess|suppose|hope)|"
    r"(?:need|want|more|only) .*(?:hour|minute|second)s?|(?:it|that)(?:'?s| is) (?:the|my) (?!wrong|last|same|only|end)|"
    r"(?:it|that) (?:isn't|wasn't) (?:the|my)|that(?:'?s| is| was) (?:\w+ )?(?:wrong|mistake))\b|\btoo\W*$|"
    r",\s*and (?:(?:the|my|some|more) )?[\w-]+\W*$|"
    r"(?:^|[.,;!]\s*)(?:no(?! need\b)|nope|wait|sorry|actually|never ?mind)\b", re.I)
_CAN_YOU = re.compile(r"\W*(?:\w+\W+){0,2}(?:can|could|would|will) you\b", re.I)
# "Blackout mode while I image the gel.", "Turn off the flashlight so I don't wake anybody.": that is for now, and stays so. (A pause is in machines.parse. And nothing that
# moves: "Home Jacques while I change the tips." has a hand in there.)
_MEANWHILE = re.compile(r"[\s,]+(?:while (?=(?:i|we|you|nobody|somebody|someone|everybody|everyone|the|my|our|(?-i:[A-Z][a-z]+))\b)|"
                        r"so (?:that )?(?=(?:(?:i|we|you) (?:can|could|don'?t|do not|won'?t|may|see|hear)|nobody|no ?one|everybody|everyone|somebody|someone)\b))(?P<what>[^.!?;]+)[.!\s]*$", re.I)
_STAYS_SO = frozenset({"flashlight", "screen_mode", "screen_brightness", "volume", "whisper_on", "whisper_off", "timer_extend"})
_WANTED_FOR = _ONLY_TOLD - _OF_ITSELF | {
    "timer_cancel", "timer_extend", "timer_clock", "todo_add", "todo_ask", "todo_done", "todo_remove", "flashlight",
    "screen_mode", "screen_brightness", "volume", "machine_act", "machine_print", "machine_run", "machine_freeze", "machine_kill",
    "machine_resume", "note_delete", "protocol_start", "stop"}


# ("Cancel the gel timer, that's wrong." may be about what Puck has just done. A note is what is wrong itself.)
_SAID_WRONG = re.compile(r"(?:(?:i|we) (?:said|got) (?:it|that)|(?:it|that)(?:'?s| is| was)) (?:\w+ )?(?:wrong|mistake)[\s.!]*",
                         re.I)


def _why(text: str) -> re.Match | None:
    """Where the reason begins that they give for what they ask, if they give one."""
    if (m := _WHY_ELSE.search(text)) is None or len(m["why"]) > 120:
        return None
    why = re.sub(r"^(?:that|this) one\b", "it", m["why"])
    if _SAID_WRONG.fullmatch(why) and re.search(r"\bnote\W*$", text[:m.start()], re.I):
        return m
    if _NO_REASON.search(why) or _plain_seams(why) or why.rstrip().endswith("?") and not _CAN_YOU.match(text):
        return None
    return m


# "Hey Dave, ...", "Kim, it's done, ...", "This is how you do it. ...": the order behind it isn't for Puck either
_TO_SOMEBODY = re.compile(
    rf"\W*(?:(?:{_LEADS_IN})[\s,.!]+){{0,5}}(?!(?:{_LEADS_IN})\b|\w{{3,}}(?:ed|ing)\b)[a-z]{{2,}}\s*,|"
    rf"\W*(?:(?:{_LEADS_IN})[\s,.!]+){{0,3}}?(?:hey|hi|hello|sorry|thanks|thank you)[\s,]+(?!(?:{_LEADS_IN})\b)"
    r"(?-i:[A-Z][a-z]+)\b", re.I)
_EXPLAINS = re.compile(
    r"\b(?:(?:this|that)(?:'?s| is) how|here(?:'?s| is)|for (?:example|instance)|"
    r"it(?:'?s| is) (?:\w+ )?(?:written|printed|easy|simple)|it(?:'?s| is) not (?:that |so )?hard|"
    r"(?:i'm|i am) (?:just )?(?:telling|saying|explaining|showing|teaching|quoting|"
    r"trying to (?:tell|say|explain|show|teach)|reading (?:it|this|that|out|aloud|from)))\b", re.I)
# Told, not asked: "the protocol says: set a timer for 5 minutes", "note that I loaded the gel and set a timer".
_READ_OUT = re.compile(r":(?!\d)|\b(?:says?|said|reads|told|asked)\b", re.I)
_WHO = r"\b(?:i|we|you|they|he|she|(?-i:[A-Z][a-z]+))"
_SOMEBODY_DID = re.compile(r"\b(?:i|we|you|they|he|she)\b(?!(?:'?m|'re| am| are)\b(?! (?:going|about|supposed|"
                           r"ready) to\b))|" + _WHO +
                           r" (?:\w+ed|ran|took|put|made|did|spun|poured|let|left|went|got|began|will|would|can|"
                           r"should|must|has to|needs to|is going to)\b", re.I)
# (not "the gel ran well": "we'll" without its mark is another word, and "..., and add gloves to my to-do list" was only noted, 2027-01-01)
_SOMEBODY_SHOULD = re.compile(_WHO + r"(?: (?:should|must|will|would|can|could|may|might|shall)|'ll)\b|\b(?:you|they)'?ll\b|"
                              r"\b(?:needs?|wants?|have|has|had|going|"
                              r"about|supposed|remember|forget|forgot|try|trying|us|you|(?<!remind )me|them|him|her) to \w",
                              re.I)


# Something to be done, in what they ask about, plan, note or want to be reminded of: what stands behind its "and" is part of it. "Look
# up how to change the filament and pause the Prusa." paused it, and "Make a note to clean the deck and stop the robot." stopped
# that (a review, 2027-01-01).
_TO_BE_DONE = re.compile(
    r"\b(?:to|(?:how|when|if|why|whether|that|down,?|this,?) (?:i|we|you)(?: should)?(?: (?:always|usually|first|then|just|only))?) "
    r"(?!(?:the|a|an|my|our|your|his|her|their|this|that|these|those|it|them|me|us|him|am|are|was|were|have|had|did|got|ran|put|cut|set|"
    r"left|lost|went|came|took|\w+ed|\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|noon|work|home|lunch|know)\b)[a-z]+\b", re.I)
_TO_DO_AS_WELL = re.compile(r"(?:then )?(?:stop|pause|cancel|kill|resume|freeze|unfreeze|halt|abort|hold|end|turn|switch|start|print|run|blank|"
                            r"measure)\b", re.I)
# ("I want to start a timer for five minutes and stop Jacques.": that is asked of Puck, and no plan)
_ASKED_OF_PUCK = re.compile(r"\W*" + _POLITELY + r"(?:(?:i|we)(?:'?d| would)? (?:like|love|need|want|have) (?:(?:for )?you )?to )?", re.I)


def _part_of_a_plan(before: str, seam: re.Match, piece: str) -> bool:
    said = re.split(r"[.!?]\s+", before)[-1]   # (not "Make a note to clean the deck! Something broke, then pause the print.")
    return not seam["mark"] and re.search(r"\b(?:and|then)\b", seam[0], re.I) is not None and _TO_DO_AS_WELL.match(piece) is not None and \
        _TO_BE_DONE.search(said, _ASKED_OF_PUCK.match(said).end()) is not None and not _for_now(piece)


def _for_now(piece: str, sure: bool = False) -> bool:
    """"Look up how to clean the deck and stop the robot, it's on fire!": that is for now, wherever it stands. (Not "... and stop the robot
    from hitting it", or "... before it hits the rack".)"""
    from .machines import stop_words
    said = re.sub(r"\b(?:from \w+ing|before|when(?:ever)?|if|once|until|till|unless|in case)\b.*", "", piece.lower())
    return bool(stop_words.IS_WRONG.search(said) or not sure and stop_words.HAPPENS.search(said)) and \
        (cmd := parse_one(piece)) is not None and cmd.kind.startswith("machine_")


def _its_time_is_said(cmd: Command, before: str) -> bool:
    """"Remind me to check the gel in ten minutes": whatever comes now is no part of that any more. (Not "... in ten minutes to check the gel".)"""
    said = _clean(before)
    if re.search(rf"\b{_TELL_ME} me to\b", said) is None:
        return False
    if cmd.kind == "reminder_set":
        return bool(cmd.place) and said.endswith(_clean(cmd.place))
    return cmd.kind == "timer_set" and bool(cmd.label) and bool(d := _durations(said)) and d[-1].end == len(said)


def _time_behind_both(cmd: Command, order: Command | None, both: Command | None, seam: re.Match, piece: str) -> bool:
    """"Remind me to check the gel and note the time in ten minutes.": one reminder, and when. (It asked in how long, and left the rest: a
    review, 2027-01-01.)"""
    if (cmd.kind, cmd.text) != ("timer_ask", IN_HOW_LONG) or not cmd.label or both is None or both.then is not None or \
            order is not None and order.kind.startswith(("timer_", "reminder_")):
        return False
    return not re.search(r"[.!?;]", seam["mark"] or "") and _AND_TO.match(" and " + _clean(piece)) is not None and (
        both.kind == "reminder_set" or both.kind == "timer_set" and
        re.search(r"\b(?:in|after) (?!.*\b(?:in|after|for)\b)[\w\s.-]+\W*$", piece, re.I) is not None)


_HOLD_ON = re.compile(r"\W*(?:(?:no|oh|ok|okay|so|um+|uh+|and|but|puck)\W+)*(?:wait|hold on|hang on)(?: (?:a|one|just a) "
                      r"(?:second|sec|minute|moment))?\W*", re.I)


def _is_an_order(cmd: Command | None, words: str) -> bool:
    """Is this surely asked of Puck, wherever it stands: a timer by that name, "note that", the list, the flashlight?"""
    if cmd is None:
        return False
    if cmd.kind.startswith(("timer_", "reminder_")):
        return re.search(rf"\b{_TIMER_NOUN}\b|\b{_TELL_ME} me\b", words, re.I) is not None
    if cmd.kind == "note":
        return re.search(r"\b(?:notes?|write|jot|log|record)\b.{0,16}?(?:\bthat\b|:)", words, re.I) is not None
    if cmd.kind in _ONLY_TOLD:   # (a question, wherever it stands)
        return words.rstrip().endswith("?")
    if cmd.kind.startswith("todo_"):
        return not re.match(r"(?:it|that|this|them|those)\b", cmd.text, re.I)
    if cmd.kind in POINTS or cmd.kind == "note_delete":
        return True
    if cmd.kind in ("remember", "unremember"):
        return re.match(_POLITELY + r"(?:remember|forget) that\b", words, re.I) is not None
    return cmd.kind in ("machine_act", "machine_freeze", "machine_kill", "machine_resume") or cmd.kind in ("flashlight", "screen_mode", "screen_brightness", "volume") and \
        re.search(r"\b(?:flashlight|torch|blackout|brightness|screen|volume)\b", words, re.I) is not None


def _asks_puck(words: str) -> bool:
    return (_ASKED.match(words) or _WONDERS.match(words)) is not None and _A_TAG.fullmatch(words) is None


# "Next", "Never mind" and "No, ten" mean a step, or the timer just set, and are said to other people all day long: with
# talk behind them they are talk too, unless they are in these words.
_NAMES_IT = re.compile(rf"\b(?:steps?|protocols?|{_TIMER_NOUN}|cancel|undo)\b|"
                       r"\b(?:make|change|set) (?:it|that)\b.* (?:hours?|minutes?|seconds?)\b", re.I)
_CAN_YOU_TELL = re.compile(r"\b(?:can|could|would|will|do) you (?:\w+ )?(?:tell|show|explain|know|calculate|convert|"
                           r"look|search|find|read|say|repeat|check)\b", re.I)


def _of_the_moment(cmd: Command | None) -> bool:
    """Is this a step of the open protocol, or a word about the timer just set?"""
    return cmd is not None and (cmd.kind.startswith("protocol_") and cmd.kind != "protocol_start" or
                                cmd.kind == "timer_change" or cmd == Command("timer_cancel", text="undo"))


def _a_question_for_puck(words: str) -> bool:
    """("How much P1 do I add?", and not "Are you coming to lunch?")"""
    return words.rstrip().endswith("?") and _asks_puck(words) and \
        re.search(r"\byou", _CAN_YOU_TELL.sub("", words), re.I) is None


# ("Give me a minute and stop both printers.")
_GIVE_ME_A_MOMENT = re.compile(r"\W*(?:(?:no|oh|ok|okay|so|um+|uh+|and|but|puck|please|just|hey|can you|could you)\W+)*give (?:me|us) (?:just )?(?:an?|one|two|five|ten|half an?|a few|a couple(?: of)?|another) (?:quick |little )?(?:sec(?:ond)?|min(?:ute)?|moment)s?"
                               r"(?:\W+(?:here|please|okay|ok|more))*\W*", re.I)


def _leads_up(before: str, mark: bool) -> bool:
    """Is this said by the way, and what stands behind it an order for Puck, and for now? ("The gel is running. Set a
    timer"; not "Hey Dave, the gel is done, cancel the timer" -- but "Dave, it's done. Puck, cancel the timer")"""
    if (called := _AND_CALLS_PUCK.search(before)) is not None:
        before, mark = before[:called.start()], mark or bool(called["mark"])
    if _EXPLAINS.search(before) or called is None and _TO_SOMEBODY.match(before):
        return False
    if _GIVE_ME_A_MOMENT.fullmatch(before):
        return True
    return not _WAITS.match(re.split(r"[.!?;]\s+", before)[-1]) if mark else _REMARK.fullmatch(before) is not None


_A_VERB = re.compile(r"\b(?:is|are|was|were|has|have|had|(?:is|are|was|were|has|have|had|did)n't|(?!need)\w{2,}ed|ran|came|went|took|"
                     r"got|gave|made|put|grew|left|found|saw|broke|fell|lost|spun|began)\b|\w'(?:s|re|ve)\b")
# "That's really useful": about what was just said
_NO_NEWS = re.compile(r"^(?:\w+ )?(?:that|it|this)(?:'?s| is| was)(?: \w+){0,2} (?:good|great|right|correct|perfect|nice|cool|"
                      r"useful|helpful|interesting|important|amazing|wonderful|it|all)\b")
# "I need a recipe", "I was wondering how big it is": a request in other words
_WANTS = re.compile(r"\b(?:i|we)(?: \w+)? (?:need|want|wish|wonder)\b|\bi'd like\b|"
                    r"\b(?:wondering|curious|not sure|don't know)\b")


def tells(text: str) -> bool:
    """Do they tell something here ("Lane 3 is empty"), and neither ask nor order anything?"""
    t = _clean(text)
    return len(t.split()) > 2 and "?" not in text and _A_VERB.search(t) is not None and not (
        _QUESTION_START.match(t) or _asks_puck(text) or _NO_NEWS.search(t) or _WANTS.search(t) or parse_one(text))


def _told(before: str, seam: re.Match, piece: str, note: bool) -> bool:
    """Can `piece` be the rest of what `before` tells, and no order? ("I'm loading the gel and set a timer" is one, and
    so is "I just loaded the gel, set a timer" -- but not in a note.)"""
    if _READ_OUT.search(before) or _part_of_a_plan(before, seam, piece):
        return True
    if seam["mark"] or re.search(r"\b(?:so|okay|ok|all right|alright)\b", seam[0], re.I) or \
            not note and not re.search(r"\band\b", seam[0], re.I) or \
            re.match(r"(?:please|puck|(?:can|could|would|will) you)\b", piece, re.I):
        return False
    return (_SOMEBODY_DID if re.match(r"(?:set|put)\b", piece, re.I) else _SOMEBODY_SHOULD).search(before) is not None


def _stands_still(cmd: Command) -> bool:
    return cmd.kind in ("machine_freeze", "machine_kill") or (cmd.kind, cmd.text) == ("machine_act", "pause")


def _takes_back(seam: re.Match, cmd: Command, order: Command | None, piece: str) -> bool:
    """Is what stands behind a "no" or a "sorry" there instead of the order before it?"""
    if not (thought := seam["thought"] or seam["no"]) or re.search(r"\b(?:also|too|as well)\b", seam[0] + piece, re.I):
        return False
    if re.search(_DROP_IT, thought, re.I):
        return True
    if order is not None and _stands_still(order) and not (_stands_still(cmd) or cmd.kind in ("stop", "timer_cancel", "note_start", *(k for k in _ASKS_BACK if k != "timer_multi")) or cmd.kind.startswith("machine_")):
        return False   # ("Set a timer for ten minutes. Oh no, stop Jacques!": that "no" is no second thought, and the timer was gone without a word)
    no = re.search(rf"\b(?:{_INSTEAD})\b", thought, re.I)
    if order is None:   # ("Turn on the flashlight, wait, turn it off.")
        return cmd.kind not in _RUNS_ON and (no or re.match(_POLITELY + r"\w+ (?:it|that)\b", piece, re.I)) is not None
    if order.kind == "timer_set" == cmd.kind and _ONE_MORE.search(piece):
        return False   # ("No, set another one for ten minutes.")
    if no:   # (what was to be written down stays, before anything else)
        return cmd.kind == order.kind or cmd.kind not in _RUNS_ON and (
            order.kind not in _ONLY_TOLD or cmd.kind in _ONLY_TOLD)
    # ("Cross off tips. Sorry, cross off gloves.": never both. "Sorry, add gloves to my list.": both)
    return cmd.kind == order.kind and cmd.kind not in (*_RUNS_ON, *_ONLY_TOLD) and not (
        cmd.kind == "timer_set" and order.label not in ("", cmd.label))


def _one_of_two(a: Command, b: Command, both: Command | None, words: str) -> Command | None:
    """"Set a timer for 5 minutes and remind me to flip the gel": one, of that name. "Set a timer for the gel. Set a
    timer for the gel for 5 minutes.": one too, and no question."""
    if {a.kind, b.kind} != {"timer_set", "timer_ask"}:
        return b if (a.kind, b.kind) == ("todo_ask", "todo_add") else None   # ("Add it to my list. Add tips to it.")
    if not (a.label and b.label) and both is not None and both.kind == "timer_set" and both.then is None and \
            both.label == (a.label or b.label):
        return both
    if both is not None and both.then is not None or \
            a.kind == "timer_ask" and not a.text and re.search(r"\d", _clean(words)):
        return None   # ("Set a 5 and a 10 minute timer")
    asked, known = (a, b) if a.kind == "timer_ask" else (b, a)
    again = asked.label.lower() == known.label.lower() or asked is a and not asked.label
    return known if again and (asked.text in ("", IN_HOW_LONG) or
                               re.search(rf"\b{say_duration(known.seconds)}\b", asked.text)) else None


_DO_IT = re.compile(r"\W*" + _POLITELY + r"(?P<do>[a-z]+)(?: (?P<how>up|down|on|off))? (?:it|that|them)"
                    r"(?: (?P<how2>up|down|on|off))?(?:[\s,]+(?:please|now|puck|for me|again))*\W*", re.I)


def _same_of_it(short: str, long: str) -> bool:
    """("Pause it", beside "Pause the print")"""
    it = _DO_IT.fullmatch(short)
    return it is not None and all(re.search(rf"\b{word}\b", long, re.I) for word in (it["do"], it["how"], it["how2"])
                                  if word)


def _said_again(cmd: Command, order: Command | None, piece: str, before: str) -> bool:
    """The same order once more? "Add tips to my list. Can you add tips to my list?" put them on it twice, and "It's too
    loud, turn the volume down." went down two steps. (Not "Set another one for five minutes.")"""
    if order is not None and order.kind == cmd.kind == "machine_freeze" and order.label.lower() == cmd.label.lower() and cmd.text not in ("bare", "it"):
        return True   # ("Jacques is crashing, stop Jacques!")
    if _ONE_MORE.search(piece):
        return False
    if order is None:
        return _same_of_it(piece, before)
    words = _clean(piece).split()
    if cmd.change and len(words) < 3 and words == _clean(before).split():
        return False   # ("Louder, louder!": two steps)
    said, more = ([re.sub(r"\W+", " ", x.lower()).strip() if isinstance(x, str) else x for x in vars(c).values()]
                  for c in (cmd, order))
    return said == more


_ABOUT_IT = frozenset("""when how long longer much more many soon what is are will does do has have can could it going
    to be been done finished over up ring go off out last left still running ready on of in charging charged full empty
    now yet and so or about need take time there any anything else that all""".split())


def _asked_twice(cmd: Command, order: Command | None, piece: str, so_far: str) -> bool:
    """The same question once more: "I didn't catch that. Could you say it again?", "How long is left? When is it done?"
    (Not "What time is it in Paris? And here?")"""
    if cmd.kind not in (*_ONLY_TOLD, "repeat"):
        return False
    if order is not None:
        return order == cmd or order == Command(cmd.kind) and not cmd.place and cmd.kind != "weather"
    said = _clean(piece).split()
    both = parse_one(so_far) if {"it", "there", "else"} & {*said} and _ABOUT_IT.issuperset(said) else None
    return both is not None and both.kind == cmd.kind


# "Put gloves on the list and remind me tomorrow to water the plants": the gloves were gone, without a word (2027-01-01). Alone it is the model's to ask
# about: "the list" may be another one. Beside an order it is the one that Puck keeps, and it says so.
_ON_THE_LIST = re.compile(_TODO_LEAD + r"(?:add|put|write|stick|pop|jot)\s+(?!(?:it|that|this|them|those|these)\b)(?P<item>(?:(?!\b(?:to|on|onto|in)\b).)+?)\s+(?:to|on(?:to)?|in)\s+the\s+list"
                          r"(?:\s+(?:too|also|as well))?[\s.,!]*$", re.I)
_NAMES_MY_LIST = re.compile(rf"\b(?:to|on(?:to)?|in)\s+{_MY_LIST}", re.I)
_ADD_MORE = re.compile(r"\W*(?:(?:can|could|would|will) you )?(?:(?:also|then|please) )*(?:add (?!(?:it|that|this|them)\b)|put (?=.* on (?:it|there|my)\b))"
                       r"(?P<item>[^\W\d][^\d.,;:!?]{1,40}?)(?: (?:to|on) (?:it|there|my (?:to[- ]?do )?list))?"
                       r"(?: (?:also|too|as well|please))*\W*", re.I)


_MAY_BE_A_MACHINES = re.compile(_POLITELY + r"(?P<do>freeze|unfreeze|halt|abort|end|emergency|blank|measure)\b", re.I)


def _plain_seams(text: str) -> list[re.Match]:
    """Where the next thing begins, without what needs a second look (_of_a_machine)."""
    return [m for m in _SEAM.finditer(text) if _MAY_BE_A_MACHINES.match(text, m.end()) is None]


def _of_a_machine(seam: re.Match, before: str, behind: str, read) -> bool:
    """"Set a timer for five minutes and freeze Jacques." (the timer alone was set: a review, 2027-01-01) But "..., mix it and freeze
    everything" is done with tubes, and "..., and measure DNA" may be the next step of what they write down."""
    if (m := _MAY_BE_A_MACHINES.match(behind)) is None:
        return True
    do = m["do"].lower()
    if not (re.search(r"[.!?]", seam["mark"] or "") or do not in ("blank", "measure") and (
            do == "emergency" or re.search(r"\b(?:and|then|also|plus)\b", seam[0], re.I) or
            # (behind a comma alone, where a whole order is in front: not "Write this down, freeze Jacques.")
            (first := read(before)) is not None and first.kind in _CAN_FOLLOW and first.kind not in (*_RUNS_ON, *POINTS))) or \
            (cmd := read(behind)) is None or not cmd.kind.startswith("machine_"):
        return False
    from . import machines
    return do in ("blank", "measure") or bool(machines.named_in(behind)) or \
        re.search(r"\b(?:emergency|print(?:ers?|s|ing)?|robots?|machines)\b", behind, re.I) is not None


def _seams(text: str, read) -> list[re.Match]:
    """Where one thing they ask for may end and the next begin."""
    found = list(itertools.islice(_SEAM.finditer(text), 12))
    if _GOES_WRONG.search(text):   # ("Set a timer for ten minutes. Jacques is crashing!": a stop by itself, and the timer was gone without a word)
        found += [m for m in itertools.islice(_A_SENTENCE_BEGINS.finditer(text), 6) if not any(f.start() <= m.start() < f.end() for f in found) and
                  (first := read(text[max([0, *(f.end() for f in found if f.end() <= m.start())]):m.start()])) is not None and not _stands_still(first) and first.kind != "stop" and
                  (told := read(re.split(r"(?<=[.!?;])\s|,\s", text[_OH_MY.match(text, m.end()).end():], maxsplit=1)[0])) is not None and told.kind == "machine_freeze"]
        found.sort(key=lambda m: m.start())
    seams = [m for at, m, end in zip([0, *(m.end() for m in found)], found, [*(m.start() for m in found[1:]), len(text)])
             if _of_a_machine(m, text[at:m.start()], text[m.end():end], read)][:6]
    kept: list[re.Match] = []
    for seam, end in zip(seams, [*(m.start() for m in seams[1:]), len(text)]):
        before, behind = text[kept[-1].end() if kept else 0:seam.start()], text[seam.end():end]
        if seam["long"] is not None and (order := read(before)) is not None and order.kind.startswith("timer_"):
            continue   # ("Cancel the five minute timer, ten minute timer.")
        if seam["bare"] is not None:   # ("Set a timer for five minutes note that ...", and nothing in a note)
            order = read(before)
            if order is None or order.kind in ("note", "remember") or not _is_an_order(read(behind), behind) or \
                    order.kind == "todo_add" and not re.search(r"\blist$", before, re.I):
                continue
        kept.append(seam)
    return kept


_OPENS_THEM = re.compile(r"\W*(?:\w+\W+){0,3}?(?:open|pull up|bring up|go to|get) (?:up )?(?:my|the) [\w ]{3,20}? and (?:then )?(?:find|look|search|check|see|tell|show)\b", re.I)
# ("Take a note, oh no, stop Jacques!", "Make a note, can you stop Jacques?")
_CRIES_OR_ASKS = re.compile(r"\b(?:oh|no|wait|hey|but|please|quick|quickly|help|actually|sorry|shit|fuck|damn|god|(?:can|could|would|will) you)\b", re.I)
_HAS_NO_WORDS_YET = {"note_start": "note", "todo_ask": "todo_add", "reminder_ask": "reminder_set"}
_A_CRY = re.compile(r"\W*(?:(?:oh|ah|aah|ow|hey|puck|please|somebody|someone|god|my|no)\W+)*help(?: me| us)?(?:\W+(?:help(?: me| us)?|please|puck|quick|now))*\W*", re.I)


def in_one_breath(text: str, first=None, means=None) -> Command | None:
    """Several things asked for at once, one behind the other. "Set a timer for 45 minutes and note that it started" set
    the timer, and the note was dropped without a word (2026-12-22). What isn't done of it is said (LEFT_OUT). None when
    it asks for one thing: whatever doesn't read as a request of its own is part of the one before it.
    first: what the first of them means where it was said ("Next. And set a timer ...": parse_protocol_step); None
    without it. means: the same of any of them, before it is read as anywhere else ("..., and normal voice": whisper.py)."""
    # (the same words are read more than once on the way)
    read = functools.cache(parse_one if means is None else lambda said: means(said) or parse_one(said))
    seams, begun = _seams(text, read), None

    def an_order(cmd: Command | None, words: str) -> bool:
        # ("Note that the plates are in, and go back to your normal voice.": all of it was noted, while it whispered)
        return _is_an_order(cmd, words) or means is not None and cmd is not None and cmd.kind == "whisper_off"
    if seams and not seams[0]["mark"] and _HOLD_ON.fullmatch(text[:seams[0].start()]):
        seams = seams[1:]   # ("Wait, what's the time?" is a question. "Wait!" stops a print that is just being sent)
    if seams and (m := _NOT_LIKE_THAT.match(text)) and m.end() == seams[0].end() and \
            parse_whisper(text[:seams[1].start()] if len(seams) > 1 else text) is not None:
        seams = seams[1:]   # ("Stop, whisper mode." is one thing)
    if first is not None:   # (as far as it goes: "No, make it ten. And note ...")
        begins = [(meant, n) for n, m in enumerate(seams) if (meant := first(text[:m.start()])) is not None]
        begun, n = begins[-1] if begins else (None, len(seams))
        seams = seams[n:]
    if seams and begun is None and not re.search(r"[.!?;]", seams[0]["mark"] or "") and not re.search(r"\b(?:and|then|also|plus)\b", seams[0][0], re.I) and \
            (empty := read(text[:seams[0].start()])) is not None and (kept := _HAS_NO_WORDS_YET.get(empty.kind)) is not None and \
            (all_of_it := read(text)) is not None and all_of_it.kind == kept and not text.rstrip().endswith("!") and \
            not _CRIES_OR_ASKS.search(seams[0][0]) and not _CRIES_OR_ASKS.match(text[seams[0].end():]):
        seams = seams[1:]   # (that is what it says)
    if not seams:
        return None
    anybodys = _of_the_moment(begun) and not _NAMES_IT.search(text[:seams[0].start()])
    starts, ends = [0, *(m.end() for m in seams)], [*(m.start() for m in seams), len(text)]
    pieces = [text[a:b] for a, b in zip(starts, ends)]
    whole = read(text)
    if whole is not None and (whole.kind.startswith(_ALL_OF_IT) or whole.kind == "lookup_own" and _OPENS_THEM.match(text) and not any(an_order(read(p), p) for p in pieces[2:])):
        return None   # ("Open my notes and find the lysis recipe.")
    if whole is not None and whole.kind in ("reminder_set", "timer_set", "todo_add") and re.search(rf"{_SEVERAL_THINGS}\W*$", pieces[0], re.I) and \
            (told := read(pieces[0])) is not None and told.kind == whole.kind and not any(an_order(read(p), p) for p in pieces[1:]):
        return None   # ("Remind me at noon to ask Tom three things. When is he leaving? Who has the key?")
    # ("Can you repeat that, and make a note of it?": what is asked at its end is the "can you")
    can_you = re.match(r"\W*(?:\w+\W+){0,2}(?:can|could|would|will) you\b", pieces[0], re.I) is not None
    orders = [begun or read(pieces[0]), *(
        read("can you " + p if can_you and p.rstrip().endswith("?") and not _QUESTION_START.match(_clean(p)) else p)
        for p in pieces[1:])]
    if any(o is not None for o in orders):
        orders = [Command("todo_add", text=m["item"].strip()) if o is None and (m := _ON_THE_LIST.match(p)) is not None else o for o, p in zip(orders, pieces)]
    # ("Turn on the flashlight, what was that?": Puck has said nothing that it could say again)
    orders[1:] = [None if o is not None and o.kind == "repeat" and orders[0] is not None and orders[0].kind in _CAN_FOLLOW and left_over.to_nobody(p) else o for o, p in zip(orders[1:], pieces[1:])]
    if _only_asked(text):   # ("We should stop Jacques. Do you agree?")
        orders = [None if o is not None and (o.kind in ("machine_freeze", "machine_kill") or (o.kind, o.text) == ("machine_act", "pause")) and
                  _only_asked(p + "?") else o for o, p in zip(orders, pieces)]
    if orders[0] is not None and orders[0].kind == "abilities" and _A_CRY.fullmatch(pieces[0]):
        orders[0] = None   # ("Help! Stop Jacques!": he stood still, and then it began to say what it can do)
    undo = orders[0] is None and _UNDO.match(_strip_lead(_clean(pieces[0])))   # (parse_followup, stop_and_more)
    done, left_out, twice, no_timer, skipped, loose, at, cmd = [], False, False, False, False, False, 0, orders[0]
    for n, (seam, piece, order) in enumerate(zip(seams, pieces[1:], orders[1:]), 1):
        if order is None and cmd is not None and cmd.kind == "todo_add" and (more := _ADD_MORE.fullmatch(piece)):
            order = Command("todo_add", text=more["item"].strip())   # ("Add tips to my list and add gloves")
        if order is not None and cmd is not None and order.kind == cmd.kind == "weather" and \
                not re.search(r"\b(?:here|outside|home)\b", piece, re.I):
            # ("What's the weather in Boston tomorrow? Is it going to rain?": there, and then)
            order = replace(order, place=order.place or cmd.place, text=order.text or cmd.text)
        before, clear = text[at:ends[n - 1]], an_order(order, piece)
        if n == 1 and cmd is None and not done and left_over.takes_words(before) and _CRIES_OR_ASKS.search(seam[0]) is None and not re.search(r"[.!?;]", seam["mark"] or "") and not re.search(r"\b(?:and|then|also|plus)\b", seam[0], re.I):
            return None   # ("Text Tom, set a timer for five minutes.": that is the message)
        now = order is not None and (order.kind in _CAN_FOLLOW or order.kind in _ASKS_BACK)
        told = _told(before, seam, piece, cmd is not None and cmd.kind in _RUNS_ON)
        both = read(text[at:ends[n]]) if cmd is not None and cmd is not begun else None
        if cmd is not None and _takes_back(seam, cmd, order, piece):
            same = order is not None and order.kind == cmd.kind
            if cmd is begun and _of_the_moment(begun):
                return None   # ("Next. No, set a timer for five minutes.": read without the "next")
            if (same or cmd is not begun) and (now or not done if order is not None else both is None):
                # ("Cross off tips. No, cross off gloves." crossed off both. "Volume up. No, turn it down.": neither)
                if same and order.kind == "timer_set" and not order.label:
                    order = replace(order, label=cmd.label)
                left_out, twice, skipped, at, cmd = left_out or order is None, True, False, starts[n], order
                continue
        # (cmd: "The gel is done, remind me to order agar set a timer for ten minutes" begins with none, and got no answer at all)
        if seam["bare"] is not None and cmd is not None and cmd == Command("timer_set", seconds=cmd.seconds) and order is not None and \
                order.text == IN_HOW_LONG:
            cmd, twice = replace(cmd, label=order.label), True   # ("... for five minutes remind me to flip the gel")
            continue
        if cmd is not None and order is not None and not _ONE_MORE.search(piece) and \
                (one := _one_of_two(cmd, order, both, before)) is not None:
            twice, cmd = twice or one is not both, one
            continue
        if cmd is not None and _time_behind_both(cmd, order, both, seam, piece):
            cmd, twice = both, True
            continue
        if cmd is not None and cmd.kind.startswith(("timer_", "reminder_")) and order is not None and \
                order.kind in ("machine_freeze", "machine_kill") and _for_now(piece, sure=True):
            done.append(cmd)   # ("Remind me in ten minutes to check the gel and stop Jacques, he's stuck!")
            at, cmd = starts[n], order
            continue
        if cmd is not None and cmd.kind != "stop" and (order is not None or cmd.kind not in _RUNS_ON) and \
                _said_again(cmd, order, piece, before):
            at, twice = starts[n] if order is not None else at, True
            continue
        if cmd is None and order is not None and _same_of_it(before, piece):
            at, cmd, twice = starts[n], order, True   # ("Pause it. Pause the print.")
            continue
        if skipped and order is not None and order.kind in POINTS:
            continue   # ("Set a timer ..., look up what agarose melts at, and write it down": that is left out with it)
        skipped = False
        if cmd is not None and _asked_twice(cmd, order, piece, text[at:ends[n]]):
            if both is not None and (both.kind, both.place) == (cmd.kind, cmd.place):
                cmd = both   # (what's new is explained by the model, which is given the question)
            twice = True
            continue
        if cmd is None and order is not None and (order.kind in POINTS or order.kind == "note_start" and
                                                  _NOT_YET_SAID.match(_clean(piece))) and tells(before) and \
                not _TO_SOMEBODY.match(before):
            # ("Lane 3 is empty. Make a note of that.")
            cmd = begun = Command(POINTS.get(order.kind, "note"), text=trimmed(before, " .,:;-!"))
            at = starts[n]
            continue
        if cmd is None and order is not None and order.kind in POINTS:
            if _WANTS.search(before) or not _REMARK.fullmatch(before):
                continue   # ("What does it boil at? Make a note of that": the model's, whose answer isn't there yet)
            at, cmd = starts[n], order   # ("That's really useful, make a note of that")
            continue
        if order is None and begun is not None and begun.kind == "stop" and first(piece) is not None:
            continue   # ("Stop, turn it off, turn it off")
        if cmd is not None and cmd.kind in ("stop", "timer_cancel") and order == Command("timer_cancel") and \
                not (cmd.label or cmd.every or re.search(r"\bother\b", piece, re.I)):
            cmd, twice = order, True   # ("Stop! Stop the timer!": the one that rings, and not the next one as well)
            continue
        if order is not None and order == cmd and cmd.kind in ("repeat", *_ONLY_TOLD):
            continue   # ("Sorry, I didn't hear that. Can you say it again?": one thing, asked for in two ways)
        if undo and n == 1 and now:   # "Forget that and set a timer ..."; "Cancel that. ...", with nothing to cancel
            if seam["thought"] or seam["no"]:   # ("Cancel that. No, cancel the PCR timer.")
                twice = True
            elif re.search(r"\b(?:cancel|undo|delete|remove)\b", before, re.I):
                done.append(Command("not_done", text=CANCEL_WHAT))
            at, cmd = starts[n], order
            continue
        if cmd is not None and cmd.kind in _SEARCHES and order is not None and order.kind in POINTS:
            if n < len(seams):   # (its answer isn't there yet: "Look up what agarose melts at, and write it down")
                continue
            return replace(cmd, then=Command("not_done", text=SAY_IT_THEN[order.kind]))
        if cmd is None or cmd.kind in _SEARCHES:   # a question for the model, or a remark, and then an order
            # (not "My list says check the gel and stop the print.")
            its = _part_of_a_plan(before, seam, piece) or _READ_OUT.search(before) is not None and not _asks_puck(before) and not _for_now(piece)
            asked = cmd is not None and not its or (_asks_puck(before) or order is not None and left_over.asked(before)) and not re.search(
                rf"\b(?:{_INSTEAD}|{_DROP_IT})\b", seam["thought"] or "", re.I) and (   # ("Is it done? No. Set ...")
                seam["mark"] or not (piece.rstrip().endswith("?") or told)) and not (
                order == Command("timer_query") and re.search(rf"\b{_TIMER_NOUN}\b", before, re.I))
            # ("Did you set the timer? How long is left?": the answer names those that run)
            # ("I have to go, set a timer for five minutes, turn off the flashlight.": both, or the model has all of it)
            theirs = all(an_order(o, p) for o, p in zip(orders[n:], pieces[n:])) and not any(orders[1:n]) and not re.search(r"\b(?:and|then)\b", seam[0], re.I) and \
                (do := _THEY_DO.fullmatch(before)) is not None and not any(o.kind.startswith("timer_") and _AND_ON_IT_GOES.search(p) for o, p in zip(orders[n:], pieces[n:])) and (
                    (its := read(do["what"])) is None or its.kind == "lookup_own")
            # ("We have to cancel the gel timer, pause the Prusa.": that is Puck's too)
            apart = order is not None and not told and (theirs or _leads_up(before, bool(seam["mark"]))) and (
                order.kind not in _ONLY_TOLD or order.kind in ("timer_query", "todo_read") or
                clear and order.kind not in _OF_ITSELF and not re.search(r"\b(?:there|then)\b", piece, re.I))
            clear = clear and order.kind not in _OF_ITSELF
            if now and (asked and clear or apart) and (seam["mark"] or order.kind not in _ASKS_BACK):
                left_out, at, cmd = left_out or bool(asked) and not (left_over.is_a_sigh(before) or order is not None and _stands_still(order) and left_over.in_a_fright(before)) and re.search(rf"\b(?:{_DROP_IT})\b[^?]*$", before, re.I) is None, starts[n], order
                continue
            if apart and not (asked or done) and n == len(seams) and order.kind in ("protocol_start", "stop"):
                return order   # ("The gel is running. Open the miniprep protocol.", "That's enough, stop.")
        elif (cmd.kind.startswith("timer_") or cmd.kind == "protocol_start") and order is not None and _part_of_a_plan(before, seam, piece) and (
                order.kind.startswith("machine_") or order.kind == "timer_cancel" and _its_time_is_said(cmd, before)):
            # ("Set a ten minute timer to check the gel and stop Jacques.", "Walk me through how to open it and stop the print.". It may be
            # either in "Remind me to check the gel in ten minutes and stop Jacques.", and so they are told)
            left_out = left_out or _its_time_is_said(cmd, before)
            continue
        elif both is None or both.kind != cmd.kind or cmd.kind not in _RUNS_ON and not (
                # (what a timer is for ends with the sentence, and a question is no part of it)
                (cmd.kind.startswith("timer_") and cmd.label or cmd.kind in ("reminder_set", "reminder_ask") and cmd.text) and
                # ("I need you to cancel the gel timer and stop Jacques." is no timer for stopping him: a review, 2027-01-01)
                re.search(r"\bto (?!\d)\w", before[_ASKED_OF_PUCK.match(before).end():]) and not _its_time_is_said(cmd, before) and not (
                    seam["mark"] or piece.rstrip().endswith("?") and _QUESTION_START.match(_clean(piece)))):
            if order == Command("repeat") and _stands_still(cmd) and left_over.in_a_fright(piece):
                skipped = True   # ("Jacques, stop, what was that?" asks for nothing to be said again)
                continue
            if order is not None and order.kind != "stop" and \
                    (seam["thought"] or seam["bare"] is not None or
                     len(parts(both)) < len(parts(cmd)) + len(parts(order))) and \
                    not (cmd.kind == "timer_set" and order.kind == "timer_cancel" and not (order.label or order.every)):
                if now:
                    done.append(cmd)
                    at, cmd = starts[n], order
                    continue
                if cmd.kind == "stop":
                    return None   # ("Stop. Look up ...": the search, which needs the whole turn)
                left_out = skipped = True
                continue
            if cmd is begun and anybodys and order is None and first(piece) is None and not (
                    begun.kind != "timer_cancel" and re.search(r"[.!?;]|\band\b", seam[0], re.I) and
                    _a_question_for_puck(piece)):
                # ("Next, put the tubes on ice." moved the protocol, and "Never mind, take the other one." cancelled the
                # timer. "Next. How much P1 do I add?" is for Puck)
                return None
            if order is None and (_asks_puck(piece) or left_over.asked(piece) or re.fullmatch(r"\W*next\W*", piece, re.I)) and \
                    (cmd is begun or cmd.kind in (*_CAN_FOLLOW, *_ASKS_BACK)) and \
                    not (whole is None and cmd.kind in (*_ONLY_TOLD, *_ASKS_BACK)):   # (all of it is for the model)
                if whole is not None and (whole.kind, whole.text) == (cmd.kind, cmd.text) and cmd.kind.startswith(("build_", "project_")) and \
                        re.search(r"\b(?:it|that|they|those|them)\b", piece, re.I):
                    continue   # ("What's the state of the scale driver, is it ready to use or still half done?": of the same)
                if cmd.kind == "timer_query" and left_over.OF_THE_SAME.match(piece) or cmd.kind == "timer_clock" and re.match(r"\W*tell me when it'?s\b", piece, re.I):
                    continue   # ("How long is left? Is it nearly done?", "Set a timer until noon and tell me when it's noon.")
                left_out, skipped = left_out or not (left_over.is_a_sigh(piece) or left_over.to_nobody(piece) or _stands_still(cmd) and left_over.in_a_fright(piece)), True   # ("Stop everything, what was I thinking!")
                continue
            if cmd is begun:
                continue
        else:   # a note, or what a timer is for, runs on: only what is plainly an order isn't part of it
            alone = all(an_order(o, p) and not re.search(r"[.!?;]\s+\w", p) for o, p in zip(orders[n:], pieces[n:]))
            if now and clear and alone and (
                    not told if cmd.kind in _RUNS_ON else order.kind in ("note", "remember", "unremember") or
                    # ("Remind me at 5 to water the plants and add gloves to my list": nobody is to be reminded of that)
                    order.kind == "todo_add" and _NAMES_MY_LIST.search(piece) is not None or
                    (order.kind, order.text) == ("machine_act", "pause") and "," in seam[0] or
                    order.kind.startswith("timer_") and order.kind != "timer_cancel"):
                done.append(cmd)
                at, cmd = starts[n], order
                continue
            if n == len(seams) and cmd.kind in _RUNS_ON:
                # (it stays in the note, if that only told of a timer, or may have ended in a question)
                asked = not told and not now and (
                    re.match(_POLITELY + _TELL_IT, piece, re.I) or
                    seam["mark"] and order is not None and order.kind != "stop" or   # ("Run the miniprep protocol.")
                    re.search("[.!?;,]", seam[0]) and _asks_puck(piece) and
                    re.search(r"\w\W+\w+\W+\w+\?\s*$", piece))
                if asked or clear and order.kind == "timer_set":
                    left_out, no_timer = left_out or not clear, clear
                    kept = read(text[at:]) if order is None or now else None
                    cmd = kept if kept is not None and kept.kind == cmd.kind else cmd
                    break
        longer = read(text[at:ends[n]])
        if longer is None and cmd is not None:
            loose = True   # ("Cancel the gel timer, how was your weekend, and set ...": the first of them was lost)
        else:
            cmd = longer
    if cmd is not None:
        done.append(cmd)
    if loose and len(done) == 1:
        return None   # (all of it is for the model)
    left_out = left_out or loose
    if not done or len(done) == 1 and not (left_out or twice or no_timer) and whole is not None and \
            whole.kind == done[0].kind:
        return None   # (one thing, as ever)
    for n in range(1, len(done)):   # ("Note that lane 3 is empty, and remember that for next time")
        if done[n].kind in POINTS and done[n - 1].kind in ("note", "remember"):
            done[n] = Command(POINTS[done[n].kind], text=done[n - 1].text)
    if sum(c.kind == "timer_set" for c in done) > 1:   # ("Set two timers, a five minute timer and a ten minute timer.")
        done = [replace(c, then=None) if c.then == Command("not_done", text=ONE_WILL_DO) else c for c in done]
    # ("Note that lane 3 is empty. Make a note of that": it is one)
    done = [c for n, c in enumerate(done) if c.kind not in ("note", "remember") or c not in done[:n]]
    asks = [c for c in done if c.kind in _ASKS_BACK]
    done = [c for c in done if c.kind not in _ASKS_BACK]
    said = [NO_TIMER_SET] * no_timer + [LEFT_OUT] * (left_out or len(asks) > 1)
    return _in_turn([*done, *(Command("not_done", text=t) for t in said), *asks[:1]])


# Deleting what was just said, for good, everywhere it is kept, and checking (forget.py). Not the conversation
# ("forget everything", _FORGET), not a fact ("forget that my tips are in drawer two", _UNREMEMBER), not taking back
# a timer ("delete that", _UNDO): the words say which -- what was said, or "that" with "for good".
_JUST_SAID = (r"(?:what (?:i|we)(?:'?ve| have)? (?:just )?said|what (?:i|we)(?:'?ve| have)? just told you|"
              r"(?:the|that) last thing (?:i|we)(?:'?ve| have)? (?:just )?(?:said|told you))(?: (?:just now|to you))*")
_THE_EXCHANGE = r"(?:that|it|this|(?:our|the|that) last exchange|that last bit)"
_FROM_THERE = r"from (?:your|the) (?:memory|memories|records?|logs?|history)"
_FORGET_ENDS = (rf"(?: (?:{_FROM_THERE}|for good|permanently|forever|completely|everywhere|"
                r"please|puck|now|for me|thanks|thank you|okay|ok))*")
_FORGET_LAST = re.compile(
    rf"(?:forget|delete|erase|remove|wipe) (?:{_JUST_SAID}|{_THE_EXCHANGE} {_FROM_THERE}){_FORGET_ENDS}|"
    rf"(?:forget|delete|erase) {_THE_EXCHANGE} (?:for good|permanently|forever|everywhere){_FORGET_ENDS}")
# Words that may as well mean something else: "Remove it completely.", said of a supernatant, deleted the question
# before it for good (2026-12-22). Puck asks first whether what they said is meant.
_FORGET_MAYBE = re.compile(
    r"(?:(?:you (?:can|could|may|should)|permanently|completely|just|oops|never ?mind) )*(?:"
    rf"(?:forget|delete|erase|remove|wipe) {_THE_EXCHANGE} (?:for good|permanently|forever|completely|everywhere)|"
    rf"(?:permanently|completely) (?:forget|delete|erase|remove|wipe) {_THE_EXCHANGE}|"
    rf"(?:forget(?: about)?|delete|erase|remove|wipe|scrub|clear|get rid of|scratch|strike) (?:{_JUST_SAID}|"
    r"what (?:i|we) told you|what you(?:'?ve| have)? (?:just )?(?:said|told me)|"
    r"(?:everything|all) (?:i|we)(?:'?ve| have)? just said|my last words|"
    r"(?:my|our|the|that|this) (?:last )?(?:question|message|request|sentence|recording|exchange))|"
    rf"(?:don't|do not) (?:keep|save|store|record|log|remember) (?:that|{_JUST_SAID}|"
    r"(?:that|my|this) (?:last )?(?:question|recording))|"
    r"(?:take|leave|keep) that (?:off|out of) the records?|that(?:'?s| is| was) off the record)" + _FORGET_ENDS)
# ...and the plain words, said as an answer or to go on ("Yes, delete it for good.": what Puck had asked about, or the
# note of a moment ago), or as people wave something away ("Let's forget what I just said.").
_NOT_ALONE = re.compile(r"\b(?:yes|yeah|(?<!all )right|(?<!ahead )and|then|now|but|let'?s|let us|will you)\b")


def parse_forget_last(text: str, maybe: bool = False) -> Command | None:
    """`maybe`: also in words that may mean something else (its label: "unsure"), for what is no other command."""
    whole = _clean(text)
    t = _strip_lead(whole)
    plain = _FORGET_LAST.fullmatch(t)
    sure = plain and not _NOT_ALONE.search(whole[:len(whole) - len(t)])
    if not sure and (not maybe or text.rstrip().endswith("?") and " you " not in f" {whole} "):
        return None   # ("Remove it completely?": a question)
    # (Never an `if` with the pattern in it: a fix Puck drafts at night adds wordings to those. fixes/_night.context)
    return Command("forget_last", label="" if sure else "unsure") if plain or _FORGET_MAYBE.fullmatch(t) else None


def parse_machine(text: str) -> Command | None:
    """Asking about, or acting on, an enrolled machine (machines/): Command("machine_status"), Command("machine_all"),
    Command("machine_act"), Command("machine_freeze"), Command("machine_resume"), Command("machine_kill"),
    Command("stand_down"), Command("stand_up")."""
    from . import machines   # (it reads its sentences with this module's helpers)
    return machines.parse(text)


def parse_reminder(text: str) -> Command | None:
    """A reminder for a day or a time of day, or about those there are (reminders.py): Command("reminder_set"),
    Command("reminder_ask"), Command("reminder_list"), Command("reminder_cancel"), Command("reminder_move"),
    Command("reminder_again"), Command("reminder_once")."""
    from . import reminders   # (it makes its commands with this module)
    return reminders.parse(text)


def parse_usual(text: str) -> Command | None:
    """What Puck has learned they usually do, and whether it checks their lab entries (usual.py): Command("usual_list"),
    Command("usual_forget"), Command("entry_checks")."""
    from . import usual
    return usual.parse(text)


def parse_routine(text: str) -> Command | None:
    """Teaching, listing or forgetting a routine (routines.py): Command("routine_teach"), Command("routine_list"),
    Command("routine_forget")."""
    from . import routines   # (it reads each step with parse())
    return routines.parse(text)


def parse_wish(text: str) -> Command | None:
    """Making, reading or taking back a wish (wishes.py): Command("wish_add"), Command("wish_list"),
    Command("wish_forget")."""
    from . import wishes
    return wishes.parse(text)


def parse_bug(text: str) -> Command | None:
    """Reporting a bug of Puck's own, the list of them, or ending one (bugs.py): Command("bug_add"), Command("bug_ask"),
    Command("bug_list"), Command("bug_gone")."""
    from . import bugs
    return bugs.parse(text)


def parse_culture(text: str) -> Command | None:
    """A question about what is growing on the bench (cultures.py): Command("culture_ask"), Command("culture_moved"),
    Command("culture_list"), Command("culture_due"), Command("culture_forget")."""
    from . import cultures
    return cultures.parse(text)


def parse_recipe(text: str) -> Command | None:
    """A question about a medium they have made before (recipes.py): Command("recipe_ask"),
    Command("recipe_list"), Command("recipe_forget")."""
    from . import recipes
    return recipes.parse(text)


def parse_project(text: str) -> Command | None:
    """A question about a build or a project of their own (projects.py): Command("build_ask"), Command("build_why"),
    Command("build_tell"), Command("project_list"), Command("project_ask")."""
    from . import projects
    return projects.parse(text)


def parse_fix(text: str) -> Command | None:
    """What is waiting for you, a yes or no to a fix of Puck's own code or a drafted skill, or an undo (fixes/):
    Command("fix_list"), Command("fix_undo"), Command("fix_approve"), Command("fix_decline"), Command("skill_approve"),
    Command("skill_decline")."""
    from . import fixes
    return fixes.parse(text)


# Learned by fixes (fixes.learned_line), a line each: (a wording, the sentence Puck understands that it means the same as).
# For any command there is, also where no pattern above could be widened: a machine's, the weather, the list of fixes.
_SAME_AS: list[tuple[str, str]] = []
_SAME_AS.append(('what (?:can|do) (?:you (?:help me with|help with|help|do|handle|cover|offer|do for me|be useful for)|i (?:ask you for|use you for|get out of you|get from you|ask for))', 'what can you do'))   # learned: fix 20261225-0443-1
_SAME_AS.append(("faster(?: please| than that)?|quicker|talk faster|speak faster|talk quicker|speak quicker|pick up the pace|pick up the speed|hurry up|hurry it up|don't drag on|stop dragging|you're dragging|you are dragging|ramp up the speed|speed up", 'talk faster'))   # learned: fix 20261225-0446-1
_SAME_AS.append(('(?:turn|switch|flip) (?:on|up) the flashlight|(?:turn|switch|flip) the flashlight (?:on|up)|light (?:up )?the flashlight|get the flashlight going|give me a light|light up|flashlight on', 'flashlight on'))   # learned: fix 20261226-0443-1
_SAME_AS.append(('(?:how fast is|what is|what s|give me) my(?: heart| pulse)(?: rate| beating| beat| reading)?(?: am i at)?(?: right now)?|how many beats per minute am i at', "what's my heart rate"))   # learned: fix 20261226-0830-1
_SAME_AS.append(('current time|the current time|the time|what time is it|what time is it now|what s the time|give me the time|time check|what time do we have', 'what time is it'))   # learned: fix 20261227-0459-1
_SAME_AS.append(("(?:tell me )?(?:any news|what(?:'?s| is) (?:the )?news|what(?:'?s| is) new(?: in the (?:lab|world|room))?)", "what's new"))   # learned: fix 20261228-2041-1
_SAME_AS.append(('(?:set|turn on|turn|hit|switch to|enable|go into|go to)? ?blackout(?: mode| the room)?|put (?:us|it|everything|the room) in blackout|make it dark in here', 'blackout mode'))   # learned: fix 20261228-2046-1
_SAME_AS.append(("what do i have waiting for me|(?:what|whats|what's)(?: is|'s|s)?(?: waiting for me| sitting there for me| there for me)|anything for me|anything waiting for me|got anything for me(?: today)?", "what's waiting for me"))   # learned: fix 20261229-1917-1
_SAME_AS.append(("(?:what(?:'?s| is)(?: on)?|pull up|read out|open|let me see|give me|show me|display) my wish list(?: again)?", "what's on my wish list"))   # learned: fix 20261229-1921-1
_SAME_AS.append(('(?:what|which) voices (?:are installed|are available|do you have|do you support|do you offer|can i choose from|can i switch to|are on here|are there to pick|are there)|give me a list of voices', 'what voices do you have'))   # learned: fix 20261231-1925-1
_SAME_AS.append(("how (?:noisy|loud) is it (?:in this room|in here|here)|what's the (?:sound level|noise level|decibel reading|noise reading) here", 'how loud is it in here'))   # learned: fix 20261231-1929-1
_SAME_AS.append(('(?:set|reset)? ?(?:the )?speed (?:to|back to) (?:normal|default)|normal (?:rate|speed|setting for speed)|make it normal speed', 'normal speed'))   # learned: fix 20270101-0940-1


def words_of(text: str) -> str:
    """A sentence as its words alone, which is what the wordings of _SAME_AS are written for."""
    return " ".join(re.findall(r"[\w']+", _strip_lead(_clean(text))))


@functools.lru_cache(maxsize=1000)
def _learned(wording: str) -> re.Pattern:
    return re.compile(_all_said(wording), re.I)


def same_as(text: str, word_for_word: bool | None = None) -> str:
    """The sentence this one was taught to mean, or "". word_for_word: only of those learned as the very words that were
    said (True), or only of those that take other ways to say it too (False)."""
    if not _SAME_AS:
        return ""
    said = words_of(text)
    for wording, like in reversed(_SAME_AS):
        if word_for_word in (None, re.search(r"[(|?]", wording) is None) and _learned(wording).search(said):
            return like
    return ""


def _parse_whole(text: str) -> Command | None:
    """Puck's patterns, and what it was taught. A wording comes last, so that it never takes what a pattern does; but the
    very words of a sentence that was taken for something else come first."""
    if (like := same_as(text, True)):
        return understood(like)
    return understood(text) or (understood(like) if (like := same_as(text, False)) else None)


def understood(text: str) -> Command | None:
    """What the patterns alone make of it, read as one request."""
    cmd = parse_forget_last(text) or parse_fix(text) or parse_bug(text) or parse_project(text) or parse_reminder(text) or parse_usual(text) or parse_machine(text) or parse_routine(text) or parse_wish(text) \
        or parse_voiceprint(text) or parse_weather(text) or parse_culture(text) or parse_recipe(text) \
        or parse_todo(text) or parse_note(text) or parse_memory(text) or parse_location(text) or parse_think(text) or parse_lookup(text) \
        or parse_whisper(text) or parse_voice(text) or parse_personality(text) \
        or parse_sound(text) \
        or parse_screen(text) or parse_protocol(text) or parse_hearing(text) \
        or _put_right(text) or _parse(_clean(text)) \
        or (Command("repeat") if is_repeat(text) else None) or parse_forget_last(text, maybe=True)
    if cmd is not None and (cmd.kind == "timer_ask" and cmd.text == IN_HOW_LONG or cmd.kind == "timer_clock"):
        from . import reminders   # (the answer may be a day: then all of what it is for goes on that list)
        if cmd.kind == "timer_ask" or reminders.task(text):   # ("Remind me to store the plates at four.": degrees, or o'clock?)
            cmd = Command("timer_ask", label=cmd.label, text=IN_HOW_LONG, called=reminders.task(text))
    return _fix_case(cmd, text) if cmd is not None else None


def _fix_case(cmd: Command, text: str) -> Command:
    """Labels and places as they were written ('PCR', not 'pcr'). A place keeps its comma as well:
    "What time is it in Paris, France?" was answered "in paris france", which is what the cleaned
    sentence says and not what anybody wrote (2026-12-18)."""
    return replace(cmd, label=_original_case(cmd.label, text), place=_original_case(cmd.place, text, r"[\s,]+"),
                   then=_fix_case(cmd.then, text) if cmd.then is not None else None)


def _original_case(label: str, text: str, between: str = r"\s+") -> str:
    if not label:
        return label
    m = re.search(between.join(map(re.escape, label.split())), text, re.I)
    return m.group(0) if m else label


def _parse(t: str) -> Command | None:
    if not t:
        return None
    if _STOP.match(t):
        return Command("stop")
    if _BATTERY.search(t) and not re.search(r"\b(?:aa|aaa|9 ?v|lithium|car|phone|pipette|laptop|computer|tablet|drone|bike|camera|meter|"
                                            r"(?:my|the|his|her|their) (?:watch|keyboard|mouse|remote|scale|balance|torch|drill))\b", t):
        return Command("battery")
    s = _before_a_request(_strip_lead(t))
    for kind, pattern in (("time", _TIME), ("date", _DATE)):
        m = pattern.match(s)
        if m:
            return Command(kind, place=re.sub(r"^ (?:in|at) ", "", m["where"] or "").strip())
    if _QUESTION_START.match(s):
        return Command("timer_query") if _is_timer_question(t) else None  # never sets or cancels
    if _NEGATED.match(s):
        return None  # "don't stop the timer", "never cancel..."
    s = _plainly(s)
    cmd = _parse_cancel(s)
    if cmd is not None:
        return cmd
    if _EXTEND.match(s) or _ALTER.match(s):
        return Command("timer_extend")
    cmd = _parse_set(s)
    if cmd is not None:
        return cmd
    return Command("timer_query") if _is_timer_question(t) else None


def _zone_of(place: str) -> str | None:
    """The zone of a place name as the table has it ("the" ignored, except in "the UK")."""
    p = place.lower().strip(" .,")
    return TIME_ZONES.get(re.sub(r"^the ", "", p) if p != "the uk" else p) or TIME_ZONES.get(p)


def _where(place: str) -> tuple[ZoneInfo | None, str]:
    """('Europe/Paris' zone, ' in France') for a place we know; (None, '') for here.
    "Paris, France" or "Tokyo Japan": a city and its country, both known and agreeing. One known
    half alone is not enough: "Paris, Texas" must get an honest "I don't know", never Paris's clock."""
    if not place:
        return None, ""
    zone = _zone_of(place)
    if zone is None:
        words = place.replace(",", " ").split()
        for i in range(1, len(words)):
            first, rest = _zone_of(" ".join(words[:i])), _zone_of(" ".join(words[i:]))
            if first is not None and first == rest:
                zone = first
                break
    return (ZoneInfo(zone), f" in {place.strip(' .')}") if zone else (None, None)


def say_time(now: datetime | None = None, place: str = "", here=None) -> str:
    """here: the zone the puck is in (location.py), when it isn't this server's."""
    zone, where = _where(place)
    if where is None:  # a place we don't know: say so, never the wrong clock
        said = say_time(now, here=here)
        return f"I don't know the time zone for {place}. Here, {said[0].lower()}{said[1:]}"
    zone = zone or here
    now = (now or datetime.now().astimezone()).astimezone(zone) if zone else (now or datetime.now())
    hour = now.hour % 12 or 12
    return f"It's {hour}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}{where}."


def say_date(now: datetime | None = None, place: str = "", here=None) -> str:
    zone, where = _where(place)
    if where is None:
        said = say_date(now, here=here)
        return f"I don't know the time zone for {place}. Here, {said[0].lower()}{said[1:]}"
    zone = zone or here
    now = (now or datetime.now().astimezone()).astimezone(zone) if zone else (now or datetime.now())
    day = now.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"It's {now:%A}, {now:%B} {day}{suffix}{where}."


# ---- what the puck's timers said back --------------------------------------------------------

def say_remaining(seconds: float) -> str:
    """Time left, as precise as is useful: '45 seconds', '4 minutes 10 seconds', '12 minutes'."""
    s = max(0, int(round(seconds)))
    if s >= 3600:
        return say_duration(int(round(s / 60)) * 60)
    if s >= 600:
        return say_duration(int(round(s / 60)) * 60)
    return say_duration(s)


def _timer_name(timer: dict) -> str:
    label = str(timer.get("label") or "").strip()
    return f"the {label} timer" if label else "the timer"


def _timers(value: dict) -> list[dict]:
    timers = value.get("timers") if isinstance(value, dict) else None
    return [t for t in timers if isinstance(t, dict)] if isinstance(timers, list) else []


def ringing(value: dict) -> list[dict]:
    """The puck's timers that are done and waiting to be dismissed (ringing or snoozed)."""
    return [t for t in _timers(value) if t.get("ringing")]


def say_ringing(timers: list[dict]) -> str:
    """'The gel timer is done. Say stop to turn it off.' (said when Puck is woken while one rings)."""
    if len(timers) == 1:
        name = _timer_name(timers[0])
        return f"{name[0].upper()}{name[1:]} is done. Say stop to turn it off."
    return f"{len(timers)} timers are done. Say stop to turn them off."


def say_missed(value: dict) -> str:
    """A timer that rang for half an hour with nobody there (the puck gave up on it): say so."""
    n = int(value.get("missed") or 0) if isinstance(value, dict) else 0
    if n <= 0:
        return ""
    label = str(value.get("missed_label") or "").strip()
    if n == 1:
        return f"The {label} timer went off while you were away." if label else "A timer went off while you were away."
    return f"{n} timers went off while you were away."


def say_timers(value: dict) -> str:
    timers = sorted(_timers(value), key=lambda t: float(t.get("remaining") or 0))
    missed = say_missed(value)
    if not timers:
        return f"No timers running. {missed}" if missed else "No timers running."
    parts = []
    for t in timers[:3]:
        name = _timer_name(t)
        name = name[0].upper() + name[1:]
        if t.get("ringing"):
            parts.append(f"{name} is done.")
        else:
            parts.append(f"{name} has {say_remaining(float(t.get('remaining') or 0))} left.")
    if len(timers) > 3:
        parts.append(f"And {len(timers) - 3} more.")
    if missed:
        parts.append(missed)
    return " ".join(parts)


def say_cancelled(value: dict, cmd: Command) -> str:
    cancelled = value.get("cancelled") if isinstance(value.get("cancelled"), list) else []
    if value.get("ambiguous"):
        timers = _timers(value)
        names = [str(t.get("label") or "").strip() for t in timers]
        if all(names):
            listed = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
            return f"You have {len(timers)} timers: {listed}. Which one? Say cancel the {names[0]} timer, " \
                   "or cancel all timers."
        return f"You have {len(timers)} timers. Say cancel all timers, or ask how much time is left."
    if not cancelled:
        if cmd.text == "undo":   # (the one just set: another of its name may well be running)
            return "That timer isn't running any more."
        return f"I couldn't find a {cmd.label} timer." if cmd.label else "There's no timer running."
    if len(cancelled) == 1:
        c = cancelled[0] if isinstance(cancelled[0], dict) else {}
        name = _timer_name(c)
        return f"Cancelled {name}." if c.get("label") else "Timer cancelled."
    return f"Cancelled {len(cancelled)} timers."


def which_length(cmd: Command) -> Which | None:
    """For "The first" and "Both", to "Is that 5 minutes or 10 minutes?"."""
    choices = {say_duration(d.seconds): Command("timer_set", seconds=d.seconds, label=cmd.label)
               for d in _durations(cmd.text.lower())}
    return Which(choices, tuple(choices)) if len(choices) == 2 else None


def which_timer(value: dict) -> Which:
    """Which timer to cancel: by its name, or its length ("the five minute one")."""
    timers = _timers(value)
    named = [str(t.get("label") or "").strip() for t in timers]
    choices = {name: Command("timer_cancel", label=name) for name in named if name}
    lengths = [int(t.get("duration") or t.get("seconds") or 0) for t in timers]
    choices |= {say_duration(s): Command("timer_cancel", label=name) for s, name in zip(lengths, named)
                if name and s and lengths.count(s) == 1 and say_duration(s) not in choices}
    return Which(choices, tuple(named), Command("timer_cancel", every=True))


def say_power(value: dict, drain=None) -> str:
    """From the puck's self.power.status, and on battery how fast it is going (power.Drain, from
    its log). Its power chip has a fuel gauge but no current meter: the honest measure of what it
    draws is percent an hour, never a number of milliwatts read off a datasheet."""
    if not value.get("battery_present"):
        return "I don't have a battery: I'm running on USB power."
    level = int(value.get("level") or 0)
    if value.get("charging"):
        return f"Battery at {level} percent, charging."
    if value.get("usb_power"):
        return f"Battery at {level} percent, on USB power."
    said = f"Battery at {level} percent"
    if drain is not None and drain.percent_per_hour > 0:
        rate = drain.percent_per_hour
        per_hour = f"{rate:.0f}" if rate >= 2 else f"{rate:.1f}"
        left = power.say_hours(level / rate)
        said += f", using about {per_hour} percent an hour: {left} left at this rate."
    else:
        said += ". I need about twenty minutes on battery to say how fast it's going."
    return said + (" Plug me in soon." if level <= 15 else "")


def say_watch_power(value: dict) -> str:
    """The watch's battery, from its own self.power.status."""
    level = int(value.get("level") or 0)
    if value.get("charging"):
        return f"Your watch is at {level} percent, charging."
    if value.get("usb_power"):
        return f"Your watch is at {level} percent, on its charger."
    return f"Your watch is at {level} percent." + (" Charge it soon." if level <= 15 else "")


def say_when(stamp: str, now: datetime | None = None) -> str:
    """'2026-12-09 14:32' -> 'today at 2:32 PM' / 'yesterday at ...' / 'December 7th at ...'."""
    try:
        when = datetime.strptime(stamp, "%Y-%m-%d %H:%M")
    except ValueError:
        return stamp
    now = now or datetime.now()
    hour = when.hour % 12 or 12
    at = f"{hour}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
    days = (now.date() - when.date()).days
    if days == 0:
        return f"today at {at}"
    if days == 1:
        return f"yesterday at {at}"
    day = when.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{when:%B} {day}{suffix} at {at}"
