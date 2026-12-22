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

import re
from dataclasses import dataclass, replace
from datetime import datetime
from zoneinfo import ZoneInfo

from . import bodies, power
from .quickparse import normalize, sane

MAX_TIMER_S = 24 * 3600
MAX_LABEL_CHARS = 32


@dataclass(frozen=True)
class Command:
    # timer_set | timer_ask | timer_cancel | timer_query | timer_change | timer_too_long |
    # timer_extend | timer_multi | timer_clock | stop | time | date | battery | note | note_start | note_go_on | note_leave |
    # note_end | note_read | dictate | training_* | record_noise | todo_* | lookup | lookup_own | think |
    # volume | volume_ask | speech_level | mic_gain | mic_gain_ask | mic_gain_range | mic_calibrate | mic_sample |
    # forget | forget_last | about
    kind: str
    seconds: int = 0    # timer_set / timer_change / timer_too_long
    label: str = ""     # timer_set / timer_cancel: which timer ("gel"), "" for none
    every: bool = False  # timer_cancel: all of them
    place: str = ""     # time / date: "France" when they asked about somewhere else
    text: str = ""      # note / dictate: what to write; timer_ask: the question to ask; lookup: what to search
    then: "Command | None" = None  # a second command said in the same breath
    level: float = 0    # volume: percent; mic_gain: dB (a change of one step is +1 or -1)
    change: bool = False  # level is how much to change by, not what to set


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
_JOIN = re.compile(r"^(?:\s*,?\s*(?:and\s+)?)$")
# "a minute thirty", "1 hour 15": a bare number after a unit is the next smaller unit.
_TRAIL = re.compile(r"^\s*,?\s*(?:and\s+)?(?P<n>\d{1,2})(?=\s*(?:$|[,.]|please\b|for\b|to\b|timers?\b|"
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
            total += _part_seconds(parts[j])
            smallest = min(smallest, _UNIT_S[re.sub(r"s$", "", parts[j]["unit"])])
            end = parts[j].end()
            j += 1
        if smallest > 1 and (tail := _TRAIL.match(text[end:])) and int(tail["n"]) < 60:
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


def _clean(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = _FILLER_IN.sub("", text)
    for _ in range(5):   # "the, the, the, the, the"
        said_twice = _STUTTER.sub(lambda m: m[1] if m[1].lower() not in _NOT_A_STUTTER else m[0], text)
        if said_twice == text:
            break
        text = said_twice
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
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
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)  # sentence periods, not decimal points
    text = normalize(text)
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
                   r"(?:what(?:'s| is) the time|what time is it|what time it is|the time|time)" + _WHERE +
                   r"(?: (?:right )?now| please| puck| today| currently| again)*$")
_DATE = re.compile(r"^(?:(?:do you know|can you tell me|could you tell me|tell me) )?"
                   r"(?:what(?:'s| is) (?:the |today'?s )?date|what day is (?:it|today)|what'?s today|"
                   r"what is today|today'?s date|the date|what(?:'s| is) the day)" + _WHERE +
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
                      r"low|full|ok|okay|doing)\b|\bhow(?:'s| is| much)\b.*\bbattery\b|"
                      r"\bwhat(?:'s| is) (?:your|the) battery\b|\bare you (?:charging|plugged in)\b|"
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
_NOTE = re.compile(r"^\W*" + _ASK + r"(?P<trigger>note that|make a note(?: that)?|take a note(?: that)?|"
                   r"add (?:a )?note(?: that)?|save (?:a |this )?note(?: that)?|"
                   r"add (?:this )?to (?:my |the )?(?:lab )?notebook|put (?:this )?in (?:my |the )?(?:lab )?notebook|"
                   r"write (?:this |that )down|write down(?: that)?|jot (?:this )?down(?: that)?|note to self|"
                   r"lab note|log that|log this|note(?=\s*:))\b[\s:,.-]*(?P<rest>.*)$", re.I | re.S)
# "write down the steps for a miniprep" asks for content: it isn't a note.
_CONTENT_REQUEST = re.compile(r"^(?:the |a |an |some |all the )?(?:steps|recipe|protocol|instructions|procedure|"
                              r"list|method|way|how|what|ingredients|directions|formula)\b", re.I)
_ENTRY_OBJECT = (r"(?:(?:lab |notebook )?(?:entry|notes?|notebook entry|lab entry)\b(?! of (?:the |my )?(?:time|date)\b)|"
                 r"(?:lab |notebook )log\b|log$)")
# "Let's try recording a, a lab entry as a bit of a catch up for this week" went to the model, which told them to
# say "note that" (2026-12-17).
_NOTE_START = re.compile(r"^" + _ASK + r"(?:let'?s |let me |i want to |i'?d like to |i need to |can we |could we |shall we )?"
                         r"(?:(?:try to |try and |go ahead and )?(?:(?:start|begin|try) (?:recording|writing|taking|making|doing|"
                         r"starting|dictating|with)|start|begin|open|new|record|take|make|(?:write|dictate|do|log)(?= (?:an? )*"
                         r"(?:new |quick |short )?(?:lab|notebook) ))) (?:(?:an?|the|my|another) )*(?:new |quick |short )*" + _ENTRY_OBJECT)
# The same in what was really said, commas, stutters and all: what comes after it is the entry's first sentence.
_ENTRY_SAID = re.compile(r"^.*?\b(?:lab |notebook )?(?:notebook entry|lab entry|entry|notes?|log)\b[\s,:;.-]*", re.I | re.S)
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
_NOTE_READ = re.compile(r"\b(?:read|what(?:'s| is| was))\b.*\b(?:last|latest|previous|most recent) "
                        r"(?:note|entry|notebook entry|lab entry)\b|\bread (?:me )?(?:back )?(?:my |the )?"
                        r"(?:last |latest )?(?:note|entry)\b")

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
    said, between = text[:m.start()].strip(" ,;:-"), re.match(r"[\s,.;:-]+", m[0])[0]
    if not between.strip() and _GOES_ON.search(said):
        return text, False
    return said + ("." if "." in between else ""), True


def is_left_off(text: str) -> bool:
    """"Where were we?", "continue", "let's pick up where we left off": of a lab entry, if that was the last thing."""
    return bool(_LEFT_OFF.match(_clean(text)))


# For good, in Puck's own memory (memory.py); "note that" is the lab notebook. Not "remember to..." (a
# reminder) nor "do you remember...", and "forget that, what time is it" only drops what was said.
_REMEMBER = re.compile(r"^\W*" + _ASK + r"(?:always |also )?remember(?:\s+(?:that|this)\b|(?=\W+(?:i|my|we|our)\b))"
                       r"[\s:,.-]*(?P<rest>.*)$", re.I | re.S)
_UNREMEMBER = re.compile(r"^\W*" + _ASK + r"(?:forget|don't remember|do not remember|stop remembering) (?:that|about|the (?:fact|bit|thing|part) (?:that|about)|"
                         r"what (?:you know|you remember|i (?:said|told you)) about)\s+(?!and\b)(?P<rest>\w.*)$", re.I | re.S)
_REMEMBERS = re.compile(r"what (?:do|did|have|else do) you (?:actually |really )?(?:remember|know|learn(?:ed|t)?|remembered) about (?:me|us|my work|our work|my lab|our lab)"
                        r"(?: so far)?|what(?:'s| is) in your (?:long[ -]term )?memory|what(?:'s| is) in your long[ -]term memory|"
                        r"what do you remember(?: long[ -]term)?|read (?:me )?your (?:long[ -]term )?memory")


def parse_memory(text: str) -> Command | None:
    """"Remember that my lettuce is in tray four" / "forget that ..." / "what do you remember about me?"."""
    text = text.strip().replace("’", "'")
    if _REMEMBERS.fullmatch(_strip_lead(_clean(text)).strip()):
        return Command("remembered")
    m = _REMEMBER.match(text)
    if m:
        rest = m["rest"].strip(" .,:;-")
        if re.match(r"\W*(?:can|could|would|will) you\b", text, re.I):
            rest = rest.rstrip("?").rstrip()
        elif text.endswith("?"):
            return None  # "remember that paper?"
        if len(rest.split()) < 2 or re.match(r"(?:when|how|what|(?:the |one )?time (?:we|i|you|when|that))\b", rest, re.I):
            return None  # "remember that." / "remember that time we..."
        return Command("remember", text=rest[0].upper() + rest[1:])
    m = _UNREMEMBER.match(text)
    if m and not text.endswith("?") and not re.match(r"(?:it|that|this|them|what i (?:just )?said)\W*$", m["rest"], re.I):
        return Command("unremember", text=m["rest"].strip(" .,:;-"))
    return None


def parse_note(text: str) -> Command | None:
    """'note that the gel ran at 120 volts' -> note (the original wording, case kept)."""
    m = _NOTE.match(text.strip())
    if m:
        rest = m["rest"].strip(" .,:;-")
        polite = re.match(r"\W*(?:can|could|would|will) you\b", text, re.I)
        if polite:
            rest = rest.rstrip("?").rstrip()  # the request's question mark, not the note's
        if not re.search(r"[A-Za-z0-9]", rest):
            # "Note that?" was a question (or a mishearing), not an empty note
            return None if "?" in rest or text.strip().endswith("?") else Command("note_start")
        trigger = m["trigger"].lower()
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
    if _NOTE_START.match(t):
        # "Start a lab entry, the gel ran at 120 volts": that's its first sentence
        first = _ENTRY_SAID.sub("", text.strip(), count=1).strip()
        if not re.search(r"[A-Za-z0-9]", first):
            return Command("note_start")
        return Command("note_start", text=first[0].upper() + first[1:])
    if _NOTE_READ.search(t):
        return Command("note_read")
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
    r"\bhow(?:'s| is| are) (?:the |my )?(?:[\w'-]+ )?timers?\b|"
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


def _label(raw: str) -> str:
    label = _FILLER_LABEL.sub("", raw.strip(" ,.-'"))
    label = re.sub(r"\s+(?:please|now|for me|puck|thanks|thank you)$", "", label).strip()
    if label in _NOT_LABEL or re.fullmatch(r"[\d.\s]+", label):
        return ""
    if all(w in _VAGUE for w in label.split()):
        return ""
    words = label.split()[:5]
    return " ".join(words)[:MAX_LABEL_CHARS].strip()


def _strip_durations(label: str) -> str:
    return re.sub(r"\s+", " ", _PART.sub(" ", label)).strip()


def _canonical_label(label: str) -> str:
    """A label that is only a duration ("5 minute", "five minute", "half hour") is the name an
    unnamed timer got (duration_label), so "cancel the 5 minute timer" finds it."""
    durs = _durations(label)
    if len(durs) == 1 and not _strip_durations(label).replace("long", "").strip():
        return duration_label(durs[0].seconds)
    return label


def _label_before_timer(text: str) -> str:
    """'set a gel timer...' -> 'gel'; 'start the PCR and set a timer' -> '' (nearest article)."""
    m = re.search(r"\b(?:a|an|the|my|our|this|that)\s+(?P<l>(?:(?!" + _LABEL_STOP_WORDS + r"\b)[\w'.-]+\s+){0,4}?)"
                  r"(?:timer|alarm|countdown)\b", text)
    if not m:
        return ""
    return _label(_strip_durations(m["l"]))


def _timer_label(text: str, start: int, end: int) -> str:
    """Name for a timer: 'for the gel', 'called PCR', 'to check the plates', or 'a gel timer'."""
    before, after = text[:start], text[end:]
    for pattern in (r"^\s*(?:timer\s+|alarm\s+)?(?:called|named|labell?ed|for)\s+(?P<l>.+)$",  # ...5 min for the gel
                    r"^\s*(?:,\s*)?to\s+(?P<l>.+)$"):                                     # in 5 min to flip
        m = re.search(pattern, after)
        if m:
            label = re.sub(r"\b(?:timer|alarm)\b", "", m["l"]).strip()
            if (label := _label(label)):
                return label
    m = re.search(r"\b(?:remind|alert|ping|tell|wake|buzz|nudge) me to (?P<l>.+?)\s+(?:in|after)\s*$", before)
    if m and (label := _label(m["l"])):
        return label
    m = re.search(r"\b(?:called|named|labell?ed)\s+(?P<l>.+?)\s+(?:for|of)?\s*$", before)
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
_SET_FORMS = [
    re.compile(r"^(?:set|start|make|create|put on|put|begin|run|give me|get me|set up|setup|add|do|launch|"
               r"i (?:need|want|would like)|i'?d like)\b(?P<body>.*?\b(?:timers?|alarms?|countdowns?)\b.*)$"),
    re.compile(r"^(?P<body>(?:(?:a|an|one|another|the) )?(?:new )?(?:(?!(?:a|an|the|another|set|sets|\w+'s got|there's|here's|" + _NOUN_FORM_STOP[3:] + r"\b)[\w'.-]+ ){0,3}?"
               r"(?:timers?|countdowns?)\b(?=$| (?:for|of|in|to|called|named|please|now|on|\d+|an?|half|puck|thanks|thank)\b).*)$"),
    re.compile(r"^(?:remind|alert|ping|wake|buzz|warn|notify|nudge) me\b(?P<body>.*)$"),
    re.compile(r"^count ?down\b(?P<body>.*)$"),
    re.compile(r"^time me\b(?P<body>.*)$"),
    re.compile(r"^(?:set|start) (?:a |the )?time (?P<body>(?:for|of)\b.*)$"),  # "set a time for 5 minutes"
    re.compile(r"^let me know (?P<body>(?:in|after)\b.*)$"),
]
_NOUN_FORM, _REMIND_FORM = 1, 2
# Things that make a sentence about a timer rather than a request for one.
_NOT_A_REQUEST = re.compile(r"\b(?:ago|already|left|ran out|went off|goes off|is set|was set|says|said|"
                            r"without)\b|^(?:[\w'.-]+ ){0,4}?(?:timers?|countdowns?) (?:is|was|were|has|had|ran|went|"
                            r"goes|says|said|will|would|should|did|does|keeps)\b")
_REMIND_NOT = re.compile(r"^\s*(?:,|why|what|how|if|whether|about|when|that|of|do|does|did|is|are|was|should|"
                         r"which|who|where|again)\b|^\s*,")
_CLOCK_TIME = re.compile(r"\bat (?:\d{1,2}(?::\d\d)?(?: ?[ap]\.? ?m\b| o'?clock\b)?|noon|midnight)|\btomorrow\b|"
                         r"\btonight\b|\bthis (?:afternoon|evening|morning)\b|\b\d{1,2}(?::\d\d)? ?[ap]\.? ?m\b")
_EXTEND = re.compile(r"^(?:add|put|give (?:it|the timer))\b.*\b(?:to|on(?:to)?) (?:the |my )?(?:[\w'-]+ )?"
                     r"(?:timer|alarm)\b|^extend (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm)\b|"
                     r"^(?:add|put) (?:more |extra )?time (?:to|on) ")
_MULTI = re.compile(r"\s*,?\s+(?:and|then)\s+(?:then\s+)?(?:another(?: one| timer)?|a second(?: one| timer)?|"
                    r"(?:one|1) more(?: timer)?|(?:also\s+)?(?:one|1))\b(?!\s*(?:hours?|hrs?|minutes?|mins?|"
                    r"seconds?|secs?|and a half|half)\b)")
_CANCEL_VERB = (r"(?:cancel|stop|delete|remove|clear|kill|turn off|switch off|shut off|end|get rid of|scrap|"
                r"dismiss|silence|mute|abort)")
_CANCEL = re.compile(r"^" + _CANCEL_VERB + r"\s+(?P<what>(?:(?!\band\b).)*?\b" + _TIMER_NOUN + r")\b(?P<after>.*)$")
_CANCEL_WHAT = re.compile(r"^(?:the |my |that |this |our |your )?(?P<all>all (?:of )?(?:the |my |our )?|every |"
                          r"both (?:the |my )?)?(?P<label>.*?)\s*" + _TIMER_NOUN + r"$")
_CANCEL_AFTER = re.compile(r"^(?:\s+(?:for|called|named|labell?ed) (?:the |my )?(?P<label>(?:(?!\b(?:and|then|"
                           r"please|now)\b)[\w' .-])+?))?(?:\s+(?:please|now|for me|puck|thanks|thank you))*"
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
    (rf"^(?:in|after) (?P<d>{_D}) (?:please )?{_TELL_ME} me (?P<what>to .+)$", r"remind me \g<what> in \g<d>"),
    (rf"^(?P<d>{_D}) from now (?:please )?{_TELL_ME} me (?P<what>to .+)$", r"remind me \g<what> in \g<d>"),
    (rf"^(?:in|after) (?P<d>{_D}) {_TELL_ME} me$", r"set a timer for \g<d>"),
    (rf"^(?:set|make|create) (?:a|another) reminder (?:for|in) (?P<d>{_D})(?P<what> to .+)?$", r"set a timer for \g<d>\g<what>"),
    (rf"^(?:set|make|create) (?:a|another) reminder (?P<what>to .+) in (?P<d>{_D})$", r"remind me \g<what> in \g<d>"),
    (rf"^remind me again in (?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^remind me about (?P<what>(?:the |my )?[\w' -]{{1,30}}) in (?P<d>{_D})$", r"set a timer for \g<d> for \g<what>"),
    (rf"^time (?:(?:this|it|that|me) )?(?:for )?(?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^(?:an )?alarm (?:for|in) (?P<d>{_D})$", r"set a timer for \g<d>"),
    (rf"^(?:tell me|let me know) when (?P<d>{_D}) (?:are|is|have|has) (?:up|over|passed|gone(?: by)?)$", r"set a timer for \g<d>"),
    (r"^(?:put on|pop|throw|stick|get|kick off|schedule|turn on|fire up) (?P<x>(?:(?:up|on) )?(?:a|an|another) (?:[\w'.-]+ ){0,4}?"
     r"(?:timer|countdown)\b.*\b(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b.*)$", r"set \g<x>"),
    (rf"^(?P<a>(?:set|start) (?:a|the|an) (?:[\w'.-]+ )?(?:timer|alarm)) (?:on )?at (?P<d>{_D})$", r"\g<a> for \g<d>"),
)]
# "...for 5 minutes, never mind"
_TAKEN_BACK = re.compile(r"\b(?:never ?mind|cancel (?:that|it)|scratch that|forget (?:it|that)|no (?:don'?t|wait don'?t|stop))$")
# "5 minutes, no, 10 minutes"; "10 to 15 minutes", "5 or 10 minutes"
_CORRECTED = re.compile(r"^ ?(?:(?:no|sorry|i mean(?:t)?|actually|wait|scratch that|make (?:it|that)|oops|rather|or) ?)+(?:for )?$")
_EITHER = re.compile(r"\b(?P<a>\d+(?:\.\d+)?) ?(?:to|or|-) ?(?P<b>\d+(?:\.\d+)?) ?(?P<u>hours?|hrs?|minutes?|mins?|seconds?|secs?)\b")
# One that is running: it can only be cancelled and set again, and it says so ("change the gel timer to 10
# minutes" set a second one, and said it was done).
_ALTER = re.compile(r"^(?:change|adjust|reset|update|modify|increase|decrease|shorten|lengthen|extend|delay|pause|hold|resume|unpause|bump)"
                    r" (?:up )?(?:the |my |that )?(?:[\w'-]+ ){0,3}?(?:timer|alarm|countdown)\b(?! (?:on|in|of) the\b)")


def _plainly(s: str) -> str:
    for pattern, words in _PLAINLY:
        if m := pattern.match(s):
            return re.sub(r"\s+", " ", m.expand(words)).strip()
    return s


def _parse_cancel(s: str) -> Command | None:
    s = re.sub(r"^(turn|switch|shut) ((?:the |my |that |this )?(?:[\w'-]+ ){0,3}?" + _TIMER_NOUN + r") off\b",
               r"\1 off \2", s)
    m = _CANCEL.match(s)
    if not m:
        return None
    what = _CANCEL_WHAT.match(m["what"])
    after = _CANCEL_AFTER.match(m["after"])
    if not what or not after:
        return None
    raw = (what["label"] or "").strip()
    if len(raw.split()) > 5 or re.search(r"\b(?:on|in|at|from|of|with)\b", raw):
        return None  # "stop the timer on the thermocycler": another machine
    every = bool(what["all"])
    if every and _label(raw):
        return None
    raw = re.sub(r"^(?:(?:bloody|damn(?:ed)?|stupid|fucking|goddamn|horrible|annoying|awful|noisy|ringing)\s*)+", "", raw)
    label = "" if every else _canonical_label(_label(after["label"] or raw))
    cmd = Command("timer_cancel", label=label, every=every)
    if after["then"]:
        # "...and set a new one for 10 minutes" ("one" may already be "1" here)
        then_text = re.sub(r"\b(?:a )?new (?:one|1)\b|\banother(?: (?:one|1))?\b", "a timer", after["then"])
        then_text = re.sub(r"^((?:set|start|make|put on) )(?:one|1)\b(?!\s*(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b)",
                           r"\1a timer", then_text)
        then = _parse_set(_strip_lead(then_text))
        if then is not None and then.kind == "timer_set":
            cmd = replace(cmd, then=replace(then, label=then.label or label))
    return cmd


def _parse_set(s: str) -> Command | None:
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
    if _CLOCK_TIME.search(s) and not re.search(r"\b(?:in|after|for) (?:\d|an?\b|half|one)", s):
        return Command("timer_clock")  # "remind me at 3 PM": not something a timer can do
    multi = _MULTI.search(s)
    if multi:
        first = _parse_set(s[:multi.start()])
        second = _parse_set("set a timer " + s[multi.end():].strip())
        if first is not None and first.kind == "timer_set" and second is not None and second.kind == "timer_set":
            return replace(first, then=second)
        return Command("timer_multi")
    durs = _durations(s)
    if (m := _EITHER.search(s)) and float(m["a"]) != float(m["b"]):
        unit = _UNIT_S[re.sub(r"s$", "", m["u"])]
        return Command("timer_ask", label=_label_before_timer(s),
                       text=f"Is that {say_duration(round(float(m['a']) * unit))} or {say_duration(round(float(m['b']) * unit))}?")
    if len(durs) == 2 and _CORRECTED.match(s[durs[0].end:durs[1].start]):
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
            label = _label(rm["l"]) if rm else ""
            return Command("timer_ask", label=label, text="In how long?")
        return Command("timer_ask", label=label)  # "For how long?"
    if d.seconds > MAX_TIMER_S:
        return Command("timer_too_long", seconds=d.seconds)
    if i == _REMIND_FORM and d.kind != "prep":
        return None  # "remind me about the 30 second step": no time to remind them in
    return Command("timer_set", seconds=d.seconds, label=_timer_label(s, d.start, d.end))


# "How much/long ... left" is a timer question, as it always was ("how much time's left?", "how long's
# left on the PCR?"), unless what "much" is about isn't time: "how much of your context window is
# remaining?", "how much ethanol is left?" (2026-12-13). "Until"/"before" never on their own: "how
# long until colonies appear?" is a lab question, not one about a timer (audit).
_HOW_LONG_LEFT = re.compile(r"\bhow (?:much|long|many \w+)\b.*\b(?:left|remaining|to go)\b|"
                            r"\bhow long (?:until|till|before) (?:the |my |our |it |that )?(?:[\w'-]+ ){0,2}"
                            r"(?:is |'s )?(?:done|finished|over|up|goes off|rings|ends)\b")
_NOT_TIME = re.compile(r"\bhow many (?!(?:more )?(?:hours?|hrs?|minutes?|mins?|seconds?|secs?|timers?|alarms?)\b)[a-z]|"
                       r"\bhow much (?!(?:more )?time\b|longer\b|more\b|is\b|'s\b|of (?:the|my|our) |do\b|have\b|has\b)[a-z]")


def _is_timer_question(t: str) -> bool:
    if re.fullmatch(r"(?:(?:how much|how many minutes) (?:longer|more time)|(?:and )?(?:the )?time left|how long (?:left|to go)|"
                    r"how many timers (?:are (?:there|running|on|going)|do i have(?: running)?|have i got)|"
                    r"(?:is|are) there (?:a|any) timers? (?:running|on|going|set)|"
                    r"when(?:'s| is) (?:the |my )?(?:[\w'-]+ )?(?:timer|alarm) (?:done|up|over|finished|going off|due))", _POLITE_END.sub("", t)):
        return True
    if not (_TIMER_WORD.search(t) or (_HOW_LONG_LEFT.search(t) and not _NOT_TIME.search(t))):
        return False
    return not _ADVICE.search(t) and bool(_QUERY.search(t))


def parse_duration_answer(text: str) -> Command | None:
    """The answer to "For how long?": a duration ("5 minutes", "for half an hour"), or a bare
    number, taken as minutes (the confirmation says so): "Five." -> 5 minutes. "1:30" -> 90 s."""
    t = _strip_lead(_clean(text))
    t = re.sub(r"^(?:for|in|about|around|maybe|make it|let'?s say|let'?s do|do|set it for|um|uh)\s+", "", t)
    t = re.sub(r"\s+(?:please|thanks|thank you|puck|minutes? please)$", "", t).strip()
    m = re.fullmatch(r"(\d{1,2}):([0-5]\d)", t)
    if m:
        return Command("timer_set", seconds=int(m[1]) * 60 + int(m[2]))
    m = re.fullmatch(r"(\d{1,9}(?:\.\d{1,9})?)", t)
    if m:
        seconds = int(round(float(m[1]) * 60))
        return Command("timer_set", seconds=seconds) if 0 < seconds <= MAX_TIMER_S else None
    durs = _durations(t)
    if len(durs) != 1 or len(t) - (durs[0].end - durs[0].start) > 24:  # mostly the duration itself
        return None
    seconds = durs[0].seconds
    if seconds <= 0:
        return None
    return Command("timer_set", seconds=seconds) if seconds <= MAX_TIMER_S else \
        Command("timer_too_long", seconds=seconds)


def parse_lone_duration(text: str) -> Command | None:
    """Only a duration, with its unit ("For thirty seconds."): what's left of "set a timer for
    thirty seconds" when its start was said before the puck began streaming, right after the wake
    word. Bare numbers don't count here (too little to go on)."""
    t = _strip_lead(_clean(text))
    if not re.search(r"\b(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b", t):
        return None
    cmd = parse_duration_answer(text)
    if text.strip().endswith("?") or (d := _durations(t)) and (t[:d[0].start].strip() not in ("", "for", "in", "of", "timer for", "a timer for") or
                                           not re.match(r"(?: (?:please|now|puck|thanks|timer)| (?:for|to) .+)?$", t[d[0].end:])):
        return None
    return cmd if cmd is not None and cmd.kind == "timer_set" else None


# ---- to-do list -----------------------------------------------------------------------------

_LIST = r"(?:to[- ]?do|todo|task)s?(?: list)?"
_MY_LIST = r"(?:my|the|our)\s+" + _LIST
_TODO_LEAD = r"^\W*(?:(?:hey|hi|ok(?:ay)?|so|um|uh|puck|please|can you|could you|would you|will you)[\s,]+)*"
_TODO_ADD_BEFORE = re.compile(_TODO_LEAD + r"(?:add|put|write|stick|pop|jot)\s+(?P<item>.+?)\s+"
                              r"(?:to|on(?:to)?|in)\s+" + _MY_LIST + r"[\s.!?]*$", re.I)
_TODO_ADD_AFTER = re.compile(_TODO_LEAD + r"(?:add|put|write|jot)\s+(?:something\s+|this\s+)?(?:to|on(?:to)?|in)\s+"
                             + _MY_LIST + r"(?:[\s:,.-]+(?P<item>.*?))?[\s.!?]*$", re.I)
_TODO_NEW = re.compile(_TODO_LEAD + r"(?:(?:add|make|create)\s+(?:a\s+)?(?:new\s+)?|new\s+)(?:to[- ]?do|todo|task)"
                       r"(?:\s+(?:item|for|to))?(?:[\s:,.-]+(?P<item>.*?))?[\s.!?]*$|"
                       + _TODO_LEAD + r"(?:to[- ]?do|todo)\s*:\s*(?P<item2>.+?)[\s.!?]*$", re.I)
_TODO_READ = re.compile(r"\b(?:what(?:'s| is| are| else)?|read|tell me|list|show|go through|anything)\b.*\b(?:on |in )?"
                        + _MY_LIST + r"\b|^\W*(?:my\s+)?" + _LIST + r"[\s?.!]*$|"
                        r"\bwhat (?:do|have) i (?:got |still )?(?:to do|need to do)\b|\bwhat(?:'s| is) (?:left )?to do\b",
                        re.I)
_TODO_DONE = re.compile(_TODO_LEAD + r"(?:cross (?:off|out)|check off|tick off|strike(?: off)?|scratch off)\s+"
                        r"(?P<item>.+?)(?:\s+(?:from|on|off)\s+" + _MY_LIST + r")?[\s.!?]*$|"
                        + _TODO_LEAD + r"mark\s+(?P<item2>.+?)\s+(?:as\s+)?(?:done|complete|completed|finished)"
                        r"(?:\s+(?:on|in)\s+" + _MY_LIST + r")?[\s.!?]*$", re.I)
_TODO_REMOVE = re.compile(_TODO_LEAD + r"(?:remove|delete|take|drop|get rid of)\s+(?P<item>.+?)\s+(?:from|off)\s+"
                          + _MY_LIST + r"[\s.!?]*$", re.I)


def parse_todo(text: str) -> Command | None:
    """"Add order ampicillin to my to-do list" -> todo_add; "add to my to-do list" -> todo_ask
    ("What should I add?"); "what's on my to-do list?" -> todo_read; "cross off number 2" ->
    todo_done; "remove X from my to-do list" -> todo_remove. Wording as said (case kept)."""
    s = text.strip()
    if (m := _TODO_REMOVE.match(s)):
        return Command("todo_remove", text=m["item"].strip())
    if (m := _TODO_DONE.match(s)):
        return Command("todo_done", text=(m["item"] or m["item2"]).strip())
    for pattern in (_TODO_ADD_BEFORE, _TODO_ADD_AFTER, _TODO_NEW):
        if (m := pattern.match(s)):
            item = next((m[g] for g in ("item", "item2") if g in m.groupdict() and m[g]), "") or ""
            item = item.strip(" .,:;!?-")
            if re.fullmatch(r"(?:something|a thing|an item|it|this|that|stuff)?", item, re.I):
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
_LOOKUP_END = (r"(?:[\s,]+(?:online|on (?:the )?(?:web|internet|net|google)|for me|please|puck|real quick|quickly|now|"
               r"thanks|thank you))*[\s.?!]*$")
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
_ABOUT_PUCK = re.compile(
    r"\b(?:how much|what|any)\s+(?:\w+\s+){0,2}?(?:knowledge|training|experience|expertise|background|qualifications?)\b"
    r"[^.?!]{0,30}\bdo you (?:have|know)\b"
    r"|\bdo you (?:have|possess)\s+(?:any |much |some |a lot of |enough )?(?:knowledge|training|experience|expertise|background|certification)\b"
    r"|\bare you (?:trained|certified|qualified|licensed)\b"
    r"|\bwhat(?:'s| is| are)? your (?:power draw|clock speed|cpu|ram|memory size|chip|processor|firmware|"
    r"hardware|architecture|context window|model(?!\s+organism)|version|wake word|sample rate|latency|"
    r"battery(?: level)?|resolution|frame rate|uptime)\b"
    r"|\bhow (?:much|many) (?:ram|memory|power|watts|storage|disk|microphones|mics|cores)\b"
    r"|\bwhat (?:are|is) you made (?:of|from)\b|\bwho (?:made|built|wrote|trained) you\b"
    r"|\bwhat (?:llm|language model|a ?s ?r|speech recognition|recognizer|voice|brain|box) (?:are|do) you\b"
    r"|\bwhat (?:are|is) your (?:specs?|specifications?)\b"
    # Puck's own releases. Not on the web, whatever words the question comes in: asked "what's new
    # with the latest update?" it searched and answered about a React component editor of the same
    # name (2026-12-18). `_WHATS_NEW` reads the notes for the phrasings it knows; this keeps the rest
    # off the web rather than letting the model go looking. Named as Puck's own, so "the latest
    # release of BLAST" and "what version of Python" are still questions for the web.
    r"|\b(?:your|you|puck'?s)\b[^.?!]{0,30}?\b(?:update|updates|release|releases|build|patch|patches|"
    r"changelog|change ?log|release notes|patch notes)\b"
    r"|\b(?:update|release|build|patch|changelog|version)\b[^.?!]{0,25}?\b(?:of you|to you|your|puck'?s)\b"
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
SHORTEST_MECHANISM = 18   # characters: "why?" and "how come" are talk, not a question to search


def asks_mechanism(text: str) -> bool:
    """Whether this asks how or why something works, which is the model's weakest ground."""
    text = text.strip()
    if len(text) < SHORTEST_MECHANISM or _NOT_WORTH_LOOKING_UP.search(text):
        return False
    if about_puck_itself(text) or about_their_own_things(text):
        return False
    return bool(_MECHANISM.search(text))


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
_THEN = (r"(?:yesterday|today|tonight|this (?:morning|afternoon|evening)|last weekend|the other day|last (?:night|week|month|time|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
         r"on (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|(?:a|\d+|two|three|four|five|six|a few|a couple(?: of)?) (?:days?|weeks?|months?) ago)")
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
_NOT_HISTORY = re.compile(r"\b(?:wrong|should|would|could|need to|timers?|alarms?|steps?)\b", re.I)


def about_before(text: str) -> bool:
    """Whether they ask what they did, tried or learned before."""
    s = text.strip()
    return bool(_HISTORY.match(s)) and not _NOT_HISTORY.search(s)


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
    what = m["what"].strip(" ,.:;!-\"'")
    if len(what) < 3 or re.match(r"(?:i|we|you|they|he|she)\b.*\b(?:have|has|had|need|needs|got|should|must)(?: to)?$", what, re.I):
        return None
    return Command("think", text="" if re.fullmatch(_IT, what, re.I) else what)


_TIME_THERE = re.compile(r"(?:the )?(?:current |local )?(?:(?P<zone>time ?zone)|time|clock) (?P<prep>in|for|at) (?P<place>.+)")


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
        what = (m["what"] or m["what2"] if m.re is _INTERNAL_AFTER else m["what"]).strip(" ,.:;!?-\"'")
        if _parse(_clean(what)) is None:
            return Command("lookup_own", text="" if _POINTS_BACK.search(what) else what)
    # However it is worded, searching their own notes, files or freezer is never a web search: that
    # has to be caught before anything of theirs could become a search query.
    if about_before(s) and _parse(_clean(s)) is None:
        return Command("lookup_own", text=s)
    if _OWN_THINGS.search(s) and (_SEARCHING.search(s) or _ASKS_THEIR_OWN.match(s)):
        return Command("lookup_own", text=s)  # their words: this search stays on the LAN
    m = _LOOKUP.match(s) or _LOOKUP_SPLIT.match(s) or _LOOKUP_AFTER.match(s)
    if not m:
        return None
    what = m["what"].strip(" ,.:;!?-\"'")
    if _OWN_THINGS.search(what):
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
)]
_VOLUME_SET = re.compile(rf"(?:(?:set|turn|change|put|bring|make) )?(?:{_VOLUME}|yourself) (?:(?:up|down) )?(?:to |at )?"
                         r"(?P<n>\d{1,3})(?P<pct> ?(?:%|percent))?(?: out of 10)?|"
                         # with "percent" it is never a liquid's
                         rf"(?:increase|raise|boost|lower|decrease|reduce)d? {_VOLUME} (?:up |down )?to (?P<n2>\d{{1,3}}) ?(?:%|percent)")
_VOLUME_BY = re.compile(rf"(?:(?:turn|bring|put) )?(?:{_VOLUME}|yourself) (?P<dir>up|down) (?:by )?(?P<n>\d{{1,2}}) ?(?:%|percent)")
_VOLUME_NAMED = re.compile(rf"(?:(?:set|turn|put|go to) )?(?:{_VOLUME} (?:to |at )?(?:the )?(?P<name>max(?:imum)?|full|half|min(?:imum)?)|"
                           r"(?P<name2>max(?:imum)?|full|half|min(?:imum)?) volume)")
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
_UP = {"up", "louder", "increase", "raise", "boost", "speak up", "more", "too quiet", "too soft", "i can't hear you",
       "i cant hear you"}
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
                    r"what(?:'s| is) your (?:voice |language |reasoning |ai )?(?:model|brain|llm)|what models do you (?:currently )?(?:use|run)(?: on)?")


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
    r"what(?:'s| is) your (?:hardware|chip|processor|microcontroller|cpu|board)|"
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
    rf"(?:what(?:'s| is)|check) {_OWNER} {_CTX}(?: (?:usage|use|level|status|size|left))?|"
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
    r"what(?:'s| is) your (?:connection|network|wi-?fi)(?: (?:type|modality|status|setup))?")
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
    r"what(?:'s| is) your (?:current )?(?:firmware|software|os|build)(?: version| build)?(?: number)?|"
    r"what(?:'s| is) your (?:current |latest )?version(?: number)?(?: now| right now)?|"
    r"(?:what|which) version (?:of puck )?are you(?: on| running| now)?(?: now| right now)?|"
    r"what(?:'s| is) your (?:firmware |software |build |app )?version(?: number)?|"
    # the watch's app; "the app" alone may be anyone's, so it needs "you". "What version of the watch are you
    # running?" went to what Puck thinks with, and no number (2026-12-22).
    r"(?:what|which) version of (?:the |your )?(?:puck|watch|(?:(?:puck|watch) )?app) (?:are you|do you)"
    r"(?: currently| now)?(?: (?:using|running|on|have|run))?(?: now| right now| right| currently)?|"
    r"(?:what|which) version of (?:puck|(?:the |your )?(?:puck|watch) app) is (?:this|it|that)|"
    r"(?:what|which) version (?:is|of puck is) (?:the|your|my) watch(?: app)?(?: (?:on|running|using|at))?"
    r"(?: now| right now| currently)?|"
    r"what(?:'s| is) (?:the|your|my) watch app(?:'s)? version(?: number)?|"
    r"(?:what|which) app version (?:are you|do you)(?: (?:using|running|on|have|run))?(?: now| right now| right)?|"
    r"what(?:'s| is) the (?:firmware |software |build )?version(?: number)? (?:of|for) "
    r"(?:that|this|the|your) (?:build|firmware|software|puck ?os)|"
    r"what(?:'s| is) the (?:firmware|software|build) version(?: number)?|"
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
_BLACKOUT_OFF = re.compile(rf"(?:(?:turn off|switch off|disable|exit|leave|end|stop|cancel) (?:the )?){_BLACKOUT}|"
                           rf"{_BLACKOUT} off|(?:back to |go back to |switch to )?normal (?:screen|display|mode|colou?rs?)"
                           r"(?: mode)?|(?:go |switch )?back to normal|(?:turn|switch) the colou?rs? back on")
_LIGHT = r"(?:flash ?light|torch)"
_FLASHLIGHT_ON = re.compile(rf"(?:(?:turn on|switch on|turn|switch|give me|i need|be|use)(?: on)? (?:(?:the|a|an|your|my) )?)?"
                            rf"(?:(?P<c1>white|red) )?{_LIGHT}"
                            rf"(?: (?:in )?(?P<c2>white|red))?(?: on| mode)?|(?:(?:turn|switch)(?: on)?|give me) (?:a |the |my |your )?"
                            r"(?P<c3>white|red) light(?: on)?|(?:the |a )?(?P<c4>white|red) light on")
_FLASHLIGHT_ON = re.compile("(?:" + _FLASHLIGHT_ON.pattern + ")|(?:" + '(?:so|well|okay|ok|and|then|but)? ?(?:he|it|that|this)? ?(?:did|said|says|is|was)? ?white flashlight' + ")", _FLASHLIGHT_ON.flags)   # learned: fix 20261222-0442-1
_FLASHLIGHT_OFF = re.compile(rf"(?:(?:turn off|switch off|stop|kill|end|cancel) (?:the |your )?)(?:{_LIGHT}|light)|"
                             rf"(?:turn|switch) (?:the |your )?(?:{_LIGHT}|light) off|"
                             rf"(?:{_LIGHT}|lights?) off|(?:that'?s|ok(?:ay)?,? that'?s) enough light")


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
    r"what(?:'s| is) (?:this|that|your current|your) voice(?: called)?|(?:what|which) voice is (?:this|that)|"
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
    rf"what(?:'s| is| are) (?:your |the |puck'?s )?{_SETTING}(?: setting| level)?(?: (?:at|set to))?(?: now| right now)?|"
    r"what(?:'s| is| are) (?:your|puck'?s) (?:settings|personality(?: settings?)?|humou?r and honesty(?: settings?)?)"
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
                             rf"what(?:'s| is) (?:your )?voice ?print|"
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
    rf"(?:record|test|check|hear|listen to) {_OTHER_ONE}(?:'s| else's) voice(?: against mine)?|"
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
               r"(?:this |next |the )weekend|(?:on |this |next )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))")
# Not "the week": that is when, not where ("the forecast for the week").
_NOT_A_PLACE = rf"(?!(?:here|there|{_WHEN_WORDS})\b)"
_A_PLACE = r"[a-z][\w .'-]{1,40}?"
_WHERE_WORDS = rf"(?:(?:in|at|for|around|near|out in) {_NOT_A_PLACE}{_A_PLACE})"
# "right" among them because _POLITE_END has already taken the "now" off "right now"
_OUT = r"(?:outside|out there|outdoors|out|here|today|right)"
_BIT = r"(?:\s+(?:like|going to be|gonna be|supposed to be|expected to be))?"
_WEATHER = re.compile(
    rf"(?:what(?:'s| is)|whats|what are|how(?:'s| is)|hows) (?:the |your |today'?s |tomorrow'?s )?{_WEATHER_WORD}s?{_BIT}"
    rf"(?:\s+{_OUT})?(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?(?:\s+{_OUT})?|"
    rf"(?:what(?:'s| is)|how(?:'s| is)) (?:it|the weather)(?:\s+(?:like|going to be|gonna be|supposed to be))?"
    rf"\s+(?:outside|out there|outdoors)(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:is|will) it (?:be |going to be |gonna be )?(?:really |very |too )?(?:cold|hot|warm|chilly|freezing|nice|humid|cool|muggy|icy)"
    rf"\s+(?:outside|out there|out|outdoors)(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"how (?:cold|warm|hot|windy|wet|rainy) (?:is|will) it(?: be)?(?:\s+{_OUT})?"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:is|will|does) it (?:be |going to |gonna |supposed to |look like )?(?:be )?(?P<wet>rain(?:ing)?|snow(?:ing)?|windy|sunny|wet|dry)(?:\s+(?:outside|out there|at all))?"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:what(?:'s| is) )?(?:the )?{_WEATHER_WORD}(?:\s+{_WHERE_WORDS})?[\s,]+(?:for |over |during )?{_WHEN_WORDS}|"
    rf"when (?:is|does) (?:the )?(?P<sun>sunrise|sunset|the sun (?:rises?|sets?|comes? up|goes? down))"
    rf"(?:\s+{_WHERE_WORDS})?(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?|"
    rf"(?:do|will|am) i need (?:a|an|my) (?P<gear>umbrella|coat|jacket)(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?")
# Their own instruments and rooms, however the sentence is built: never the sky.
_NOT_WEATHER = re.compile(r"\b(?:incubator|bath|oven|autoclave|fridge|freezer|hood|shaker|centrifuge|plate|gel|room|"
                          r"medium|media|agar|sample|culture|buffer|reaction|pcr|annealing|melting|denaturation|"
                          r"chamber|greenhouse|bench|box|flask|jar|tube|well|dish|setting|set to|station|"
                          r"heat[- ]?shock|step|extension|incubation|digestion|ligation|q5|taq|phusion|enzyme|bleach|cells?|"
                          r"spin|water|ethanol|reaction|protocol|minus|selection|rooting|germination|growth)\b", re.I)
# Pulled out of the sentence afterwards, so neither can be named twice in one pattern.
_PLACE_OF = re.compile(rf"\b(?:in|at|for|around|near|out in) {_NOT_A_PLACE}(?P<place>{_A_PLACE})"
                       rf"(?:[\s,]+(?:for |over |during )?{_WHEN_WORDS})?(?:[\s,]+{_OUT})?$")
_WHEN_OF = re.compile(rf"\b(?P<when>{_WHEN_WORDS})(?:[\s,]+{_OUT})?$")


def parse_weather(text: str) -> Command | None:
    """label: "" (the weather), "rain", "wind" or "sun"; place: a town they named; text: when."""
    whole = _strip_lead(_clean(text))   # "right now": _POLITE_END takes the "now" off
    s = _POLITE_END.sub("", whole)
    m = _WEATHER.fullmatch(s)
    if m is None or _NOT_WEATHER.search(s):
        return None
    said = m.groupdict()
    word = said.get("wet") or ""
    if said.get("sun") or re.search(r"\bsun(?:rise|set)\b", s):
        what = "sun"
    elif word.startswith(("rain", "snow", "wet", "dry")) or said.get("gear") == "umbrella" \
            or re.search(r"\b(?:rain|snow)", s):
        what = "rain"
    elif word == "windy" or re.search(r"\bwind(?:y)?\b", s):
        what = "wind"
    else:
        what = ""
    place = (p["place"] if (p := _PLACE_OF.search(whole)) else "").strip(" ,.")
    when = (w["when"] if (w := _WHEN_OF.search(whole)) else "").strip()
    when = re.sub(r"^(?:on|this|next|the next|the coming|the) ", "", when)
    when = {"right now": "now", "week": "week", "seven days": "week", "morning": "today",
            "afternoon": "today", "evening": "tonight"}.get(when, when)
    return Command("weather", label=what, place=place, text=when)


# ---- Where it is: "where am I?" went to the model ("you're at the biology lab bench") and to web
# searches for "current location GPS coordinates" (2026-12-13). Its own place, from its address.
_LOCATION = re.compile(
    r"(?:(?:do you know|can you tell me|tell me) )?where (?:am i|are we|are you|is (?:this|the puck))(?: right| (?:right )?now| at the moment)?"
    r"(?: located| in the world)?|"
    r"(?:do you know|can you tell(?: me)?|tell me|figure out|work out) where (?:i am|we are|you are)(?: right| (?:right )?now)?|"
    r"what(?:'s| is) (?:my|our|your|the puck'?s) (?:current )?(?:location|position|whereabouts)|"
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


def parse_sound(text: str) -> Command | None:
    """Puck's own speaker and microphone: "louder", "volume 50", "turn your mic down", "calibrate
    your mic"."""
    s = _POLITE_END.sub("", _strip_lead(_clean(text)))
    if (m := next((m for p in _VOLUME_STEP if (m := p.fullmatch(s))), None)):
        said = m.groupdict()
        bit = said.get("bit") or said.get("bit2") or ""
        size = 30 if re.search(r"\b(?:lot|way|much)\b", bit) else 8 if bit and "well" not in bit and "all" not in bit else 15
        return Command("volume", level=size if m["dir"] in _UP else -size, change=True)
    if (m := _VOLUME_BY.fullmatch(s)):   # "volume down ten percent": that much less, not ten
        return Command("volume", level=int(m["n"]) * (1 if m["dir"] == "up" else -1), change=True)
    if (m := _VOLUME_SET.fullmatch(s)):
        if m["n2"]:
            return Command("volume", level=min(100, int(m["n2"])))
        n = int(m["n"])
        # "volume seven" is out of ten; "volume ten" is the quietest they can ask for, not the loudest.
        return Command("volume", level=min(100, n * 10 if n < 10 and not m["pct"] else n))
    if (m := _VOLUME_NAMED.fullmatch(s)):
        name = (m["name"] or m["name2"])[:3]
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
    if _ASKS_RAW.search(bare) and (use := bodies.raw_only(bare)):
        # A sensor whose numbers say nothing spoken: Puck says what it uses it for (bodies.RAW_ONLY).
        return Command("raw_sensor", text=use)
    if _ASKS_TO_MEASURE.search(bare) and (what := bodies.never_ours(bare)):
        # A reading the watch has the sensor for and no app of ours may ever take (bodies.NEVER_OURS).
        # Said plainly rather than left to the model, which has no way to know it.
        return Command("cant_read", text=what)
    if (m := _PAPER.match(s)) is not None:
        # "send me that paper": which one is the conversation's business, not the parser's.
        if _JUST_PAPER.search(s):
            return None
        what = "" if _THAT_PAPER.fullmatch(s) else (m["what"] or m["what2"] or "")
        if about := re.search(r"\b" + _PAPER_WORD + r"s?\s+(?:on|about|regarding|covering)\s+(?P<x>\S.*)$", s, re.I):
            what = about["x"]   # "the latest papers on X": X, not "latest"
        return Command("paper", text=re.sub(r"^\s*(?:on|about|regarding)\s+", "", what, flags=re.I).strip(" ,.:;!?-\"'"))
    if _ABOUT_NET.fullmatch(bare):
        return Command("about_net")
    if _ABOUT_FIRMWARE.fullmatch(bare):
        return Command("about_firmware")
    if _WHATS_NEW_EXPLAINED.fullmatch(bare):
        return Command("whats_new", text="explain", label=bare[:LONGEST_COMMAND])   # (label: the question, for the model)
    if _WHATS_NEW.fullmatch(bare):
        return Command("whats_new")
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
    r"(?P<pressure>(?:air|barometric|atmospheric)\s+pressure|barometer(?:\s+reading)?)"
    r"|(?P<skin_temperature>skin\s+temp(?:erature)?|wrist\s+temp(?:erature)?)"
    r"|(?P<cadence>(?:step\s+)?cadence|steps?\s+(?:a|per)\s+minute|step\s+rate)"
    r"|(?P<heading>heading|compass(?:\s+(?:reading|bearing))?|bearing"
    r"|which\s+way\s+(?:am\s+i|i'?m|are\s+you|you'?re)\s+(?:facing|pointing|headed))"
    r"|(?P<on_wrist>on\s+(?:my|your)\s+wrist|off\s+(?:my|your)\s+wrist)"
    r")(?:\s+(?:here|now|right now|please|at the moment|in here))*\s*[?.!]*", re.I)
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
_WHATS_NEW = re.compile(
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
    r"|(?:have you been|were you|did you get)\s+(?:updated|upgraded|an update|an upgrade)"
    r"(?:\s+(?:recently|lately|today|again|since \w+))?\s*[?.!]*"
    r"|(?:your |the )?changelog\s*[?.!]*", re.I)
_HEART_RATE = re.compile(
    r"(?:(?:what'?s|what is|how'?s|how is|tell me|check|measure|read|take|give me|get)\s+)?"
    r"(?:me\s+)?my\s+(?:heart\s*rate|pulse|bpm|heartbeat)(?:\s+(?:now|right now|please|at the moment))?\s*[?.!]*"
    r"|what'?s my heart\s*rate (?:at|right) now\s*[?.!]*", re.I)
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
    r"|(?:tell\s+me\s+)?what\s+(?:else\s+)?you\s+(?:can|could)\s+(?:currently\s+|actually\s+|really\s+)?do"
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
    r"(?:"
    r"(?:is|are)\s+(?:there\s+)?(?:any|anything|something|all|everything)\b.*?"
    r"\b(?:working|broken|wrong|failing|down|ok|okay|alright|fine)\b"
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
# What lies about in a lab, and a paper handed to somebody else.
_JUST_PAPER = re.compile(r"\b(?:filter|weighing|weigh|blotting|blot|ph|litmus|wax|lens|toilet|paper)\s+(?:paper|towels?)\b|"
                         r"\bpaper (?:towels?|clips?|cups?|bags?|plates?)\b|^\W*share\b.*\bwith (?!me\b)", re.I)
# "Send me that paper" / "send that one to me": which paper is the conversation's business.
_THAT_PAPER = re.compile(
    r"^\W*" + _ASK_LEAD +
    r"(?:send|email|e-?mail|get|share|forward|save)\s+(?:me\s+|us\s+|it\s+)*"
    r"(?:that|this|the|it)\s*(?:one|" + _PAPER_WORD + r")?s?\s*"
    r"(?:to me|please|again)?\s*[?.!]*$", re.I)


# While a timer rings, short replies like these mean "turn it off": the context is unmistakable.
_ALARM_STOP = re.compile(r"\b(?:stop|stopped|cancel|off|enough|quiet|shut up|dismiss|done|okay|ok|got it|"
                         r"thanks|thank you|alright|all right|yes|yep|yeah|timer|alarm)\b")


def is_stop_while_ringing(text: str) -> bool:
    """'Stop', 'okay, thanks', 'turn it off', '(Hey Puck, stop) the timer': a short reply to a
    ringing alarm that means turn it off."""
    t = _clean(text)
    return 0 < len(t.split()) <= 6 and bool(_ALARM_STOP.search(t))


def parse_alarm_reply(text: str) -> Command:
    """In the conversation a ringing timer opened to hear "stop": a stop, a timer command, or
    nothing (lab chatter next to the alarm is not for Puck: "alarm_ignore")."""
    cmd = parse(text)
    if cmd is not None and cmd.kind.startswith("timer_") and cmd.kind not in ("timer_ask",):
        return cmd
    if (cmd is not None and cmd.kind == "stop") or is_stop_while_ringing(text):
        return Command("stop")
    return Command("alarm_ignore")


# Right after a timer was set: "cancel that", "never mind", "no, make it ten".
_UNDO = re.compile(r"^(?:no,? )?(?:cancel(?: (?:it|that|this|the timer|that timer))?|never ?mind|forget (?:it|that)|"
                   r"scratch that|undo(?: that)?|take (?:it|that) back|delete (?:it|that)|stop (?:it|that)|"
                   r"remove (?:it|that)|no (?:timer|thanks))(?: (?:please|thanks|thank you|puck))*$")
_CHANGE = re.compile(r"^(?:no,? |actually,? |wait,? |sorry,? |oops,? )*(?:make (?:it|that)|change (?:it|that) to|"
                     r"i (?:meant|said)|set it (?:for|to)|it should be)\s+(?P<rest>.+)$")


def parse_followup(text: str) -> Command | None:
    """A reply to the timer just set: undo it, or change its length. The caller fills in which."""
    t = _strip_lead(_clean(text))
    if _UNDO.match(t):
        return Command("timer_cancel", text="undo")
    m = _CHANGE.match(t) or re.match(rf"^no,? (?P<rest>(?:for )?{_D})$", t)
    if m:
        answer = parse_duration_answer(m["rest"])
        if answer is not None and answer.kind == "timer_set":
            return Command("timer_change", seconds=answer.seconds)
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
_P_BARE = re.compile(r"^(?:run|start|begin|open|do|follow|load)\s+(?:the|a|an|my)?\s*" + _WORD + r"\s*$")
# The (?!.*\bstep) matters: "what protocol step am I on" is a question about where you are, and
# without it Puck read out all twenty-four titles instead of answering.
_P_LIST = re.compile(r"^(?:what|which|how many)\s+" + _WORD + r"\b(?!.*\b(?:step|should|for|best)\b).*$|"
                     r"^(?:list|name|tell me)\s+(?:me\s+)?(?:the|my|all|your)?\s*" + _WORD +
                     r"\b(?!.*\bstep\b).*$|"
                     r"^(?:do (?:i|you) have|have (?:i|you) got)\s+(?:any\s+)?" + _WORD + r"\s*$")
# "what's the protocol for colony cracking": a question, so it describes rather than starts.
_P_ABOUT = re.compile(r"^(?:what(?:'s| is)|which is|tell me about)\s+(?:the|my|your)?\s*" + _WORD +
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
    return re.compile(r"^(?:" + "|".join(alternatives) + r")(?:\s+(?:step|one|it|that|now|please))*\s*$")


# Words that can only mean the protocol: they name a step, or they are the one word for moving on.
_S_NEXT = _whole(r"next", r"next step", r"ok(?:ay)? next", r"move on", r"onwards?",
                 r"what(?:'s| is) the next step")
_S_BACK = _whole(r"back", r"go back", r"back up", r"previous", r"previous step", r"last step",
                 r"the step before", r"back a step", r"one step back")
_S_AGAIN = _whole(r"repeat", r"repeat the step", r"say the step again", r"once more")
_S_MORE = _whole(r"read it(?: all| out| in full)?", r"read the (?:whole|full) step",
                 r"the whole step", r"the full step", r"in full")
_S_WHERE = _whole(r"where (?:am i|was i|are we)", r"what step (?:am i on|is (?:this|it)|are we on)",
                  r"what protocol step (?:am i on|is (?:this|it)|are we on)",
                  r"where (?:am i|are we) in the protocol",
                  r"which step (?:am i on|is (?:this|it)|are we on)", r"how (?:far|much) (?:along|left|more)",
                  r"how many steps (?:are )?(?:left|to go|remain)", r"how much longer")
_S_MATERIALS = _whole(r"what do i need", r"what do we need", r"what(?:'s| is) needed",
                      r"what are the materials", r"the materials", r"materials",
                      r"what do i need for (?:this|it)", r"the equipment", r"what equipment")
# Words Puck itself uses for other things, so they only mean the protocol when the LAST thing
# Puck did was a protocol step. "Say go on, and I'll continue" is how it offers the rest of a long
# answer (tiiny_brain), and "say that again" after a calculation means the number, not the step.
_S_NEXT_LOOSE = _whole(r"done", r"all done", r"finished", r"got it", r"go on", r"carry on",
                       r"keep going", r"continue", r"and then", r"then what", r"after that",
                       r"what(?:'s| is) next")
_S_AGAIN_LOOSE = _whole(r"again", r"repeat that", r"say (?:that|it) again", r"come again",
                        r"what was that", r"i missed that", r"say again")
_S_MORE_LOOSE = _whole(r"more", r"tell me more", r"more detail", r"the details", r"details",
                       r"what does it say", r"read that")
_S_WHERE_LOOSE = _whole(r"status", r"what(?:'s| is) left", r"where were we")
# NOT "finish": "let's finish the protocol" asks to carry on with it, not to abandon it.
_S_STOP = re.compile(r"^(?:stop|end|close|quit|exit|cancel|abandon|forget|leave)\s+"
                     r"(?:the|this|my)?\s*" + _WORD + r"\s*$|"
                     r"^(?:i'?m|i am|we'?re|we are|that'?s|that is)\s+(?:all\s+)?(?:done|finished)\s+with\s+"
                     r"(?:the|this|my)?\s*" + _WORD + r"\s*$|"
                     r"^(?:" + _WORD + r")\s+(?:off|done|over|finished)\s*$")
_S_GOTO = re.compile(r"^(?:go (?:to|back to)|jump to|skip to|take me to|back to)\s+(?:the\s+)?"
                     r"step\s+(?P<n>\d{1,3})\s*$|^step\s+(?P<n2>\d{1,3})\s*$")
_S_FIRST = _whole(r"(?:go|back) to the (?:start|beginning|first step)", r"start (?:it )?(?:over|again)",
                  r"from the (?:top|start|beginning)", r"the first step")
_S_TIMER = re.compile(r"^(?:start|set|begin|run)\s+(?:the|that|its|this)?\s*"
                      r"(?:timer|clock|countdown)\s*$|"
                      r"^(?:timer|clock)\s+(?:on|go|start|please)\s*$")
# Right after Puck offers a step's timer, these mean that timer. Deliberately NOT "yes", "sure",
# "yeah" or "now": those are said to a person standing next to you, and the cost of taking one for
# the timer is a four-hour countdown nobody asked for.
_S_TIMER_BARE = _whole(r"start", r"go", r"begin", r"do it", r"go ahead")


def parse_protocol_step(text: str, offered_timer: bool = False,
                        after_step: bool = False) -> Command | None:
    """What they say while a protocol is open.

    `offered_timer` is true just after Puck has said a step has one, which is the only time a bare
    "start" means the timer. `after_step` is true when the last thing Puck did was a protocol
    step, which is the only time the words it also uses elsewhere ("go on", "more", "say that
    again") are read as being about the protocol."""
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
        for pattern, kind in ((_S_NEXT_LOOSE, "protocol_next"), (_S_AGAIN_LOOSE, "protocol_repeat"),
                              (_S_MORE_LOOSE, "protocol_more"), (_S_WHERE_LOOSE, "protocol_where")):
            if pattern.match(s):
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
_BED_CLEAR = _whole(r"(?:(?:yes|yeah|yep),? )?(?:the )?bed(?:'s| is) clear(?:,? (?:go ahead|start it|go))?",
                    r"(?:(?:yes|yeah|yep),? )?it(?:'s| is) clear", r"(?:yes|yeah|yep),? all clear", r"all clear",
                    r"(?:yes|yeah|yep),? (?:start it|go ahead|print it|go)")


def is_go_ahead(text: str) -> bool:
    """"Run it", right after Puck has described a protocol. Only the whole utterance counts."""
    return bool(_GO_AHEAD.match(_strip_lead(_clean(text))))


def is_bed_clear(text: str) -> bool:
    """"Yes, the bed's clear", right after Puck asked before starting a print. Only the whole utterance counts."""
    return bool(_BED_CLEAR.match(_strip_lead(_clean(text)).strip(" .!?")))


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


_CHANGED_MIND = re.compile(r"(?:(?:oh|ah|um|uh|actually|wait|sorry|no|nope|hmm|okay|ok)[\s,.!]+)*"
                           r"(?:never ?mind|forget (?:it|that|about it)|cancel(?: that| it)?|nothing|scratch that|"
                           r"don'?t (?:bother|worry)(?: about it)?|no(?:thing)?(?: thanks| thank you)?|not now|later|"
                           r"i changed my mind)(?:[\s,.!]+(?:puck|thanks|thank you|then))*", re.I)


def changes_mind(text: str) -> bool:
    """"Actually, never mind", "No, forget it", "Oh no, cancel that": an answer to "What should I add?" that adds nothing.
    They went on the list as items (the audit, 2026-12-19)."""
    return bool(_CHANGED_MIND.fullmatch(_clean(text).strip(" .!?,")))


def answer_to_go_on(text: str) -> Command | None:
    """To "Shall we pick up where we left off on the lab note?": yes, with the next sentence if it came in the same
    breath and plainly carries the entry on; no; or None, something else altogether."""
    if _NOT_NOW.match(_clean(text)):
        return Command("note_leave")
    if is_go_ahead(text) or is_left_off(text):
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
    if _CARRIES_ON.match(rest) and not rest.endswith("?") and parse(rest) is None:
        return Command("note_go_on", text=rest[0].upper() + rest[1:])
    return None


_CARRIES_ON = re.compile(r"(?:and|then|also|next|after that|afterwards)\b", re.I)


# "Can you repeat that? I didn't hear you.": the model retold its answer, and the check on numbers then
# took the retelling for arithmetic (2026-12-16). Only when that is all they say.
_NOT_HEARD = r"(?:i |sorry i )?(?:didn't|did not|couldn't|could not|can't) (?:quite )?(?:hear|catch|get|understand) (?:you|that|it|what you said)|i missed (?:that|it|what you said)"
_REPEAT = re.compile(
    rf"(?:(?:sorry|pardon(?: me)?|excuse me|wait|{_NOT_HEARD}) )*"
    r"(?:(?:(?:can|could|would|will) you )?(?:please )?(?:just )?(?:repeat (?:that|it|yourself|your (?:last )?answer|the (?:last )?answer|"
    r"what you (?:just )?said)|say (?:that|it|what you (?:just )?said)(?: (?:one|1) more time| once more| again))|"
    r"what (?:did|was it) you (?:just )?(?:say|said)|what was that|come again|say again|repeat|(?:one|1) more time|once more|"
    rf"{_NOT_HEARD}|pardon(?: me)?)"
    rf"(?: (?:again|please|for me|(?:one|1) more time|once more|{_NOT_HEARD}))*")


def is_repeat(text: str) -> bool:
    """They want to hear the last answer again: nothing else was said."""
    s = _clean(strip_wake(text)).strip()
    return bool(_REPEAT.fullmatch(s) or _REPEAT.fullmatch(_strip_lead(s)))


_BACKCHANNEL = re.compile(r"(?:(?:oh|ah|uh|um|huh|m+h*m*|mm+ ?hm+|h+m+|uh[- ]?huh|yeah|yes|yep|yup|no|nope|nah|right|okay|ok|"
                          r"sure|cool|nice|great|exactly|totally|definitely|absolutely|true|i see|got it|"
                          r"sounds good|of course|all right|alright|for sure|makes sense|thanks|thank you)\b[ ,.!?-]*)+", re.I)


def is_backchannel(text: str) -> bool:
    """Nothing but the noises people make while someone else talks: "yeah, yeah", "mm-hm, right"."""
    return bool(_BACKCHANNEL.fullmatch(text.strip()))


# "Yo, Parker, what time is it?" (2026-12-15): a name nobody here has, in front of a question. It searched
# the web for the time and was eight hours out. Only for questions that change nothing: "Dave, stop the
# timer" may well be meant for Dave.
_A_NAME = re.compile(r"^\W*(?:(?:hey|hi|hay|yo|eh|oh|okay|ok|a|so|um|uh)[\s,]+)*[a-z][\w'’-]*\s*[,.!?:;]+\s*(?P<rest>\w.*)$", re.I | re.S)
ONLY_ASKS = {"time", "date", "battery", "weather", "wifi", "health", "about", "about_net", "about_firmware",
             "location", "volume_ask", "voice_ask", "persona_ask", "memory", "timer_query", "abilities"}


def parse(text: str) -> Command | None:
    """A command in what was said, or None for anything the model should answer."""
    text = sane(text)
    if len(text) > LONGEST_COMMAND:   # a speech: only something to write down is ever this long
        return parse_todo(text[:LONGEST_COMMAND]) and None or parse_note(text) or parse_memory(text)
    cmd = _parse_whole(text)
    if cmd is None and (m := _A_NAME.match(text)) is not None:
        asked = _parse_whole(m["rest"])
        if asked is not None and asked.kind in ONLY_ASKS:
            return asked
    return cmd


LONGEST_COMMAND = 1200   # characters


# Deleting what was just said, for good, everywhere it is kept, and checking (forget.py). Not the conversation
# ("forget everything", _FORGET), not a fact ("forget that my tips are in drawer two", _UNREMEMBER), not taking back
# a timer ("delete that", _UNDO): the words say which -- what was said, or "that" with "for good".
_FORGET_LAST = re.compile(
    r"(?:please )?(?:forget|delete|erase|remove|wipe)\s+"
    r"(?:what (?:i|we) (?:just )?said(?: just now)?|what i just told you|the last thing (?:i|we) (?:said|told you)|"
    r"(?:that|it|this|our last exchange|the last exchange|that last exchange|that last bit)\s+"
    r"(?:for good|permanently|forever|completely|everywhere|from (?:your|the) (?:memory|memories|records?|logs?|history)))"
    r"(?:\s+(?:for good|permanently|forever|completely|everywhere|please|puck|now))*")


def parse_forget_last(text: str) -> Command | None:
    t = " ".join(re.sub(r"[,;:]", " ", text.strip().lower()).split()).rstrip(".!?")
    t = re.sub(r"^(?:(?:hey|ok|okay)\s+)?puck\s+", "", t)
    return Command("forget_last") if _FORGET_LAST.fullmatch(t) else None


def parse_machine(text: str) -> Command | None:
    """Asking about, or acting on, an enrolled machine (machines/): Command("machine_status"), Command("machine_all"),
    Command("machine_act"), Command("stand_down"), Command("stand_up")."""
    from . import machines   # (it reads its sentences with this module's helpers)
    return machines.parse(text)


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


def parse_fix(text: str) -> Command | None:
    """What is waiting for you, a yes or no to a fix of Puck's own code or a drafted skill, or an undo (fixes/):
    Command("fix_list"), Command("fix_undo"), Command("fix_approve"), Command("fix_decline"), Command("skill_approve"),
    Command("skill_decline")."""
    from . import fixes
    return fixes.parse(text)


def _parse_whole(text: str) -> Command | None:
    cmd = parse_forget_last(text) or parse_fix(text) or parse_machine(text) or parse_routine(text) or parse_wish(text) \
        or parse_voiceprint(text) or parse_weather(text) or parse_todo(text) or parse_note(text) or parse_memory(text) or parse_location(text) or parse_think(text) or parse_lookup(text) or parse_voice(text) \
        or parse_personality(text) \
        or parse_sound(text) \
        or parse_screen(text) or parse_protocol(text) or parse_hearing(text) or _parse(_clean(text)) \
        or (Command("repeat") if is_repeat(text) else None)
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
        return f"I couldn't find a {cmd.label} timer." if cmd.label else "There's no timer running."
    if len(cancelled) == 1:
        c = cancelled[0] if isinstance(cancelled[0], dict) else {}
        name = _timer_name(c)
        return f"Cancelled {name}." if c.get("label") else "Timer cancelled."
    return f"Cancelled {len(cancelled)} timers."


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
