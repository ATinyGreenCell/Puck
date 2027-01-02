"""What they meant, when the words don't fit any pattern: "What processes are you running?" -> a health
readout, "Tim the screen" -> dim the screen.

`commands.py` is deliberately strict: a timer must never be set by a guess. But that strictness meant
anything worded a little differently fell through to the language model, which then answered for Puck
and got it wrong -- "I don't have a Wi-Fi signal meter" (it does), "I can't control the flashlight" (it
can), the wrong time, in one case eight hours out (2026-12-13 to 15).

Two matchers, because the misses have two causes:

- **Reworded.** "Are there any subsystems that are not working?" is a health question in words no
  pattern has. Meaning (`meaning.py`, EmbeddingGemma on this machine's processor, ~0.1 s) finds those.
- **Misheard.** "Tim the screen", "increase might gain", "Cane voice guitars". Those are the right
  words with the sounds knocked about, so they are matched by how they sound (`_sounds_like`), not by
  meaning: an embedding of a mishearing means nothing.

What it may do is limited on purpose:

- Only ever for what did NOT parse. A real command always wins.
- `TELLS` -- only reporting (the time, the battery, how it hears) -- is carried out. Being wrong there
  costs one wrong answer, which they hear immediately. Those carry nothing that could be got wrong:
  "the weather" means here and now, which is what was asked. What Puck keeps about them is told only
  when they ask about themselves.
- `WAYS` -- the flashlight, the screen, the voice -- is offered, never done: "Did you mean: flashlight
  off? Say yes." Acting on a guess is what a mishearing must never buy. Each way of asking carries the
  words Puck offers back, so "light off" is never offered as "flashlight on", and every one of those
  really parses to that same command (`tests/test_meant.py` checks all of them): Puck never offers
  words that would fail if they said them. The sentence itself then says which way it goes and to what
  number (`_as_asked`): "you're too quiet" gets "louder", and where that isn't clear nothing is offered.
- Timers, notes, protocols, "forget", anything that writes or that someone depends on: never. They stay
  exactly as strict as they are, whatever this module thinks.

Measured against every sentence Puck has really heard (`bench/20261216-meant`): of the 39 that should
have been commands it finds 36, with no wrong kind, and no false alarm among the 427 that the language
model should go on answering. (Since 2026-12-22 a mishearing is checked word by word, `_misheard`: as
many of the labelled ones are found, and "What do you know about CRISPR?" is a question again.)

With no model files, or if they break, the sound matcher still works and meaning returns nothing, so
Puck behaves as it did before.
"""

import difflib
import functools
import logging
import re

from . import meaning
from .quickparse import normalize

log = logging.getLogger(__name__)

# Found by measuring against every sentence Puck has heard (bench/20261216-meant).
NEAR = 0.62          # in meaning, for a kind that only reports
CLEARLY_NEAR = 0.66  # ...and for one that does something, which is then offered, not done
MARGIN = 0.02        # ahead of the next kind: a tie is no answer
# Nothing else comes close, so a weaker likeness is still an answer ("what's the name of the
# language model?" is 0.58 for what it runs on and 0.27 for anything else).
ALONE = 0.54
ALONE_MARGIN = 0.20
SOUNDS = 0.78        # how alike two sentences sound, 0 to 1
SOUND_MARGIN = 0.04  # ...and ahead of the next kind: "what wi-fi are you on" sounds like two of them
WAIT_S = 0.25        # at most, for phrasings not taken in yet (the rest come in behind the scenes)

# Reporting only, and nothing in the command to get wrong: carried out on a guess.
TELLS = frozenset({"time", "date", "weather", "battery", "wifi", "health", "about", "about_net",
                   "about_firmware", "location", "memory", "abilities", "voice_ask", "voice_list",
                   "persona_ask", "volume_ask", "speech_level", "mic_gain_ask", "noise", "note_read",
                   "remembered", "brain_ask"})

# How each is asked for, in the words people use. Several each: one phrasing is one point in meaning,
# and a kind with one phrasing only matches what is nearly that sentence. These are for matching, so
# they may be worded in ways the parser itself does not take.
EXAMPLES: dict[str, tuple[str, ...]] = {
    "time": ("what time is it", "what's the time", "do you know what time it is",
             "what's the time right now"),
    "date": ("what's the date", "what day is it today", "what's today's date"),
    "weather": ("what's the weather like", "what's the forecast", "is it going to rain",
                "how cold is it outside", "what's the temperature outside"),
    "battery": ("how's your battery", "what's your battery level", "how much charge have you got left",
                "how long will your battery last", "how much power are you drawing",
                "what's your power draw"),
    "wifi": ("what's your wi-fi signal", "how strong is your wi-fi", "how's your wi-fi signal",
             "check your wi-fi strength", "what's the signal strength"),
    "health": ("is anything not working", "status report", "tell me a readout of all the systems",
               "are there any faults", "are all your systems working", "what's broken",
               "what processes are you running", "is everything working on your end",
               "are there any subsystems that aren't working", "how much space do you have left",
               "are your microphones working"),
    "about": ("what model are you running", "what language model are you using",
              "what are you running on", "what hardware are you", "which chip are you on",
              "what's your name", "who are you", "what are you", "what sensors do you have",
              "what's in you", "what speech recognition do you use", "which voice model do you use",
              "what version of parakeet are you running", "which model do you think with"),
    "about_net": ("how are you connected right now", "what network are you on", "what wi-fi are you on",
                  "which wi-fi are you connected to", "what connection are you using",
                  "are you on the home network"),
    "about_firmware": ("what firmware are you running", "what version are you on",
                       "what version of the watch are you running",
                       "which build is this", "what software version are you running",
                       "when were you last updated"),
    "location": ("where am I", "where are we right now", "what's my location", "what city are we in",
                 "where are you"),
    "memory": ("how much of your context window is left", "how much memory have you got left",
               "how full is your memory", "how much can you still remember"),
    "remembered": ("what do you remember about my work", "what have you learned about me",
                   "what do you know about my work"),
    "abilities": ("what can you do", "what are you good for", "how do you function",
                  "what are you able to do", "what's your job"),
    "noise": ("how loud is it in here", "what's the noise level", "how noisy is the room",
              "how much noise is there right now", "what's the noise right now"),
    "note_read": ("read my last note", "what was my last note", "read the last entry from my notebook"),
    "voice_ask": ("what voice is this", "which voice are you using", "who do you sound like"),
    "voice_list": ("what voices do you have", "which voices can you do", "list your voices",
                   "can you change your voice", "what other voices are there", "change your voice"),
    "persona_ask": ("what's your humor setting", "how funny are you set", "what are your settings"),
    "volume_ask": ("what's your volume", "how loud are you set"),
    "speech_level": ("how loud is my voice", "how loud am I talking", "what level is my voice coming in at",
                     "am I speaking loudly enough for you"),
    "mic_gain_ask": ("what's your mic gain", "what's your microphone set to"),
    "brain_ask": ("where is your brain", "who has your brain right now", "is your brain lent out"),
}

# Whose it is. "How loud is my voice?" and "how loud is your voice?" are one sentence to an embedding
# (0.68 to Puck's volume, 0.64 to the next thing), so the first was answered "My volume is at 73
# percent" three times in a day, the last after "No, how loud is MY voice?" (2026-12-18). Between
# these two kinds the words decide and the likeness doesn't: Puck's own setting is never the answer
# to a question about them, and their level is never the answer to one that isn't.
_THEIR_VOICE = re.compile(r"\bmy (?:own )?(?:voice|speech|speaking|talking)\b"
                          r"|\b(?:am|was|should|shall|do|did|can|could|would|must) i\b"
                          r"|\bi(?:'?m| am| was| sound| should| speak| talk)\b|\bhear(?:ing)? me\b"
                          r"|\b(?:loud|quiet) enough for you\b|\bneed me to\b"
                          # "how loud is my boys?": "my voice" as it is sometimes heard, and still theirs
                          r"|\bhow (?:loud|quiet|soft) (?:is|was|are) my\b", re.I)
# ...and it has to be about loudness, in so many words. "Can you hear me?" wants a yes, and the model's
# "Loud and clear" is one; so does "what about now, can you hear me from here?". Without this the
# nearest thing to either was a question about their level, and a greeting was answered in decibels.
_HOW_MUCH = re.compile(r"\b(?:loud|louder|loudly|loudness|quiet|quieter|quietly|soft|softer|softly|volume|level|"
                       r"decibels?)\b", re.I)
# ...unless it names Puck's own sound, which then is what it is about whoever the subject of the
# sentence is: "can I ask what your volume is?", "how loud do I have you set?", "what volume am I
# hearing you at?" all have an "I" in them and were all given the asker's decibels (found in review,
# 2026-12-19, eleven of sixteen such sentences).
_PUCKS_SOUND = re.compile(
    r"\byour (?:own )?(?:volume|loudness|speaker|voice|sound)\b"
    # ("my volume", "my speaker": on a watch the thing that has a volume is theirs, and is Puck)
    r"|\bmy (?:volume|speakers?)\b"
    # ("how loud are you", but not "how loud are you hearing me", which is about them)
    r"|\bhow loud (?:are|is) (?:you|puck)\b(?! (?:hearing|picking|getting|receiving|recording))"
    # ("I have you at", "did I leave you on" -- with a first person in front: a bare "have you" is how
    # "Have you measured how loud I am?" begins, and that was sent back to Puck's volume: second review)
    r"|\b(?:i|we) (?:have|had|left|leave|put) you\b|\b(?:set|hear|hearing|turn|turned) you\b"
    r"|\byou (?:are |were )?(?:set|turned)\b", re.I)
# What Puck keeps about them is private, and read out loud: never the answer to a question that doesn't ask for it.
# "What do you know about CRISPR?" and "What have you learned today?" were answered with it (2026-12-22).
_ABOUT_US = re.compile(r"\b(?:me|us|myself|ourselves|(?:my|our) (?:work|lab))\b", re.I)
ONLY_ABOUT_THEM = frozenset({"speech_level"})
NEVER_ABOUT_THEM = frozenset({"volume_ask"})

# The ones that change something: (how it is asked, what Puck offers back and then carries out).
# The second of each pair must parse to that very kind, so saying it always works -- and the
# direction comes from the way they asked, never from a guess made afterwards.
WAYS: dict[str, tuple[tuple[str, str], ...]] = {
    "flashlight": (("turn on the flashlight", "flashlight on"), ("flashlight on", "flashlight on"),
                   ("light on", "flashlight on"), ("give me a light", "flashlight on"),
                   ("turn the light on", "flashlight on"),
                   ("turn the flashlight off", "flashlight off"), ("light off", "flashlight off"),
                   ("switch on your red flashlight", "red flashlight"),
                   ("give me a red light", "red flashlight")),
    "screen_brightness": (("dim the screen", "dim the screen"),
                          ("make the screen dimmer", "dim the screen"),
                          ("turn the screen down", "dim the screen"),
                          ("brighten the screen", "brighten the screen"),
                          ("make the screen brighter", "brighten the screen"),
                          ("turn the screen up", "brighten the screen"),
                          ("set the brightness to fifty percent", "brightness 50")),
    "screen_mode": (("blackout mode", "blackout mode"), ("turn the screen red", "blackout mode"),
                    ("go into night mode", "blackout mode"),
                    ("back to normal colours", "back to normal colours"),
                    ("turn the colours back on", "back to normal colours")),
    "screen_style": (("show me the wave", "show the wave"), ("use the swarm", "use the swarm"),
                     ("use the orb", "use the orb"), ("show me your face again", "show your face")),
    "voice_set": (("change your voice to tars", "change your voice to TARS"),
                  ("switch your voice to case", "change your voice to CASE"),
                  ("use the michael voice", "change your voice to Michael"),
                  ("go back to your normal voice", "go back to your normal voice"),
                  ("come back to your normal voice", "go back to your normal voice")),
    "voice_speed": (("talk faster", "talk faster"), ("speak more quickly", "talk faster"),
                    ("speed up a little", "talk faster"),
                    ("talk slower", "talk slower"), ("speak more slowly", "talk slower"),
                    ("talk a bit more slowly", "talk slower"), ("slow down a little", "talk slower"),
                    ("double your speed", "double your speed"),
                    ("set your speaking speed to one hundred and twenty percent", "set your speed to 120 percent"),
                    ("speak at your normal speed", "normal speed")),
    "persona_set": (("set your humor to seventy percent", "set your humor to 70 percent"),
                    ("set your honesty to ninety percent", "set your honesty to 90 percent"),
                    ("no more jokes", "no more jokes"), ("stop joking", "no more jokes")),
    "persona_step": (("be more blunt", "turn your honesty up"),
                     ("be more honest", "turn your honesty up"),
                     ("be more direct", "turn your honesty up"),
                     ("be more tactful", "turn your honesty down"),
                     ("be nicer", "turn your honesty down"),
                     ("be funnier", "turn your humor up"), ("be more playful", "turn your humor up"),
                     ("be less silly", "turn your humor down"),
                     ("be more serious", "turn your humor down")),
    "volume": (("turn your volume up", "louder"), ("louder", "louder"), ("speak up", "louder"),
               ("turn your volume down", "quieter"), ("quieter", "quieter"),
               ("you're too loud", "quieter"),
               ("set your volume to fifty percent", "set your volume to 50 percent")),
    "whisper_on": (("whisper mode", "whisper mode"), ("you should be whispering", "whisper mode"),
                   ("talk in a whisper, somebody is asleep", "whisper mode")),
    "mic_gain": (("turn your mic up", "turn your mic up"),
                 ("make your microphone more sensitive", "turn your mic up"),
                 ("increase your mic gain to maximum", "turn your mic up"),
                 ("turn your mic down", "turn your mic down"),
                 ("make your microphone less sensitive", "turn your mic down"),
                 ("set your mic gain to thirty six", "set your mic to 36")),
    "mic_calibrate": (("calibrate your mic", "calibrate your mic"),
                      ("check your microphone", "calibrate your mic"),
                      ("set your mic for the room noise", "calibrate your mic")),
    # (With its brain lent there is no model that could work out a rewording: this is all there is then.)
    "brain_back": (("take your brain back", "take your brain back"), ("you can have your brain back now", "take your brain back"),
                   ("get rid of the coding model and load yourself again", "take your brain back"),
                   ("I'm finished with the other model, go back to your own", "take your brain back")),
}
DOES = frozenset(WAYS)

# What it is never allowed to guess, listed so that adding a kind by mistake can't make Puck act on
# a guess: timers, and anything that writes, ends or steers something.
NEVER = frozenset({"timer_set", "timer_cancel", "timer_change", "timer_extend", "timer_multi",
                   "timer_ask", "timer_query", "timer_clock", "timer_too_long", "alarm_ignore",
                   "stop", "forget", "forget_last", "note", "note_start", "note_end", "note_go_on", "note_leave", "dictate", "remember",
                   "note_that", "note_delete", "remember_that", "hold_on",
                   "unremember", "todo_add", "todo_done", "todo_remove", "todo_read", "todo_ask",
                   "reminder_set", "reminder_ask", "reminder_none", "reminder_list", "reminder_cancel", "reminder_move",
                   "reminder_again", "reminder_once", "bug_add", "bug_ask", "bug_list", "bug_gone", "bug_should", "bug_none", "wish_answer",
                   "protocol_start", "protocol_stop", "protocol_next", "protocol_back", "protocol_goto",
                   "protocol_repeat", "protocol_more", "protocol_where", "protocol_materials",
                   "protocol_timer", "protocol_list", "protocol_about",
                   "training_start", "training_end", "training_switch", "training_sample",
                   "record_noise", "calibrate_room", "hearing_start", "hearing_stop", "hearing_report",
                   "hearing_apply", "lookup", "lookup_own", "think", "paper", "repeat", "body",
                   "instrument", "sensors", "mic_sample", "screen_brightness_range", "mic_gain_range", "update_now", "update_later",
                   "persona_range", "volume_range",
                   "voiceprint_learn", "voiceprint_only", "voiceprint_ask", "voiceprint_guest",
                   "voiceprint_guest_end", "voiceprint_guest_sample"})

# It must be about Puck, or about something only Puck answers. Without this, lab talk of the same
# shape ("is the hood working?", "what's in the buffer?") reaches the same answers.
_ABOUT_PUCK = re.compile(r"\b(?:you|you'?re|your|yours|yourself|puck|pucks)\b", re.I)
# ...except these, which nothing else at this bench is: Puck's own parts, and what it is asked for.
_ITS_OWN = re.compile(r"\b(?:wi[- ]?fi|firmware|puck ?os|flashlight|blackout|context window|"
                      r"what time is it|what'?s the time|the date|weather|forecast|humou?r setting|"
                      # Measured on the box 2026-12-25: without these words the gate held back "How's the battery?"
                      # (0.64 for the battery, 0.42 for anything else), "Is it raining?" (0.69), "What's it like
                      # outside?" (0.66) and "How's the signal?" (0.74), and each went to the model, which has no
                      # battery meter and no weather. What should not be caught stays under the bar anyway: a gel
                      # outside the fridge is 0.35, and the battery on their shaker 0.49.
                      r"battery|charge (?:left|is|remaining)|how much charge|the signal|signal strength|"
                      r"outside|rain(?:ing)?|"
                      r"language model|parakeet|kokoro|qwen|cohere|"
                      r"screen|display|voice|whisper(?:ing)? mode|volume|brightness|mic|mike|microphone|gain|noise|"
                      r"speed|the pace|how loud|"
                      r"(?:my|the) (?:last |latest |first )?(?:note|notes|entry|notebook))\b", re.I)
# A command said as an order, with nothing in it about Puck at all: "talk slowly", "louder",
# "dim the screen", "flashlight on", "blackout mode". Short, and starting with something Puck does.
# ("turn"/"switch": "Turn off the lights." parsed as nothing and went to the model, which said to say "flashlight
# on" -- 2026-12-22. What is offered still has to parse, and a change is only ever offered, never done.)
_ORDER = re.compile(r"^(?:turn|switch|talk|speak|whisper|slow down|speed up|louder|quieter|softer|dim|brighten|darken|lighten|"
                    r"calibrate|flashlight|light|blackout|normal mode|double|halve|mute|be quiet|"
                    r"be (?:more|less|much|a bit|a little|funnier|nicer|blunter|serious)|"
                    r"read (?:my|the) (?:last )?(?:note|entry)|take (?:a|the) (?:lab )?note)\b", re.I)
# Asking Puck to talk ("say something in this voice", "demo your voice") is for the model to answer,
# however much it sounds like the voice commands.
_WANTS_TALK = re.compile(r"\b(?:say something|says something|demo|read something|describe something|"
                         r"tell me something)\b", re.I)
# Their instruments, their samples, their rooms: never this module's business, however it is worded.
# ("turn"/"switch" let short orders through the gate, so every instrument that can be turned on or off has to be
# here by name: "Turn the vacuum down" was offered Puck's own volume, quieter -- found in review, 2026-12-25.)
_THEIRS = re.compile(r"\b(?:incubator|autoclave|centrifuge|shaker|hood|fridge|freezer|gel|plate|dish|"
                     r"stir(?:rer|ring)?|stir plate|hot ?plate|water ?bath|vacuum|pump|compressor|lamp|bulb|"
                     r"u\.?v\.?|laminar|flow bench|balance|scale|oven|furnace|chamber|greenhouse|growth room|"
                     r"nitrogen|n2|argon|helium|gas|tank|valve|regulator|gun|nano ?drop|spec(?:trophotometer)?|"
                     r"thermocycler|pcr machine|microscope|rotator|rocker|vortex|sonicator|chiller|"
                     r"flask|tube|well|culture|buffer|medium|media|agar|sample|plasmid|primer|dna|rna|"
                     r"pcr|reagent|hygromycin|explant|callus|"
                     r"embryo|leaf|leaves|experiment|protocol|notebook entry)\b", re.I)

_THE_SOUNDS = str.maketrans("dtbpgkvfzsj", "ttppkkffsss")   # voiced and unvoiced heard as one


def _sounds(text: str) -> str:
    """A sentence's shape, roughly as it sounds: for comparing a mishearing with what was meant."""
    s = re.sub(r"[^a-z ]+", " ", text.lower())
    s = re.sub(r"\b(?:the|a|an|to|your|my|our|please|puck|okay|ok|uh|um)\b", " ", s)
    s = s.translate(_THE_SOUNDS)
    s = re.sub(r"(.)\1+", r"\1", s)             # doubled letters sound once
    return re.sub(r"\s+", "", s)


def _sounds_like(text: str, phrasings: list[str], guard: bool = True) -> tuple[float, str]:
    """(how near the nearest of them sounds, which one). guard: refuse a pair too different in
    length to be one sentence misheard -- right when choosing between kinds, wrong when choosing
    between one kind's own phrasings ("light off" is shorter than all three of the flashlight's)."""
    mine = _sounds(text)
    if len(mine) < 6:     # too short to tell apart: "a book" sounds like half the list
        return 0.0, ""
    best, nearest = 0.0, ""
    for phrasing in phrasings:
        other = _sounds(phrasing)
        if guard and abs(len(mine) - len(other)) > max(4, min(len(mine), len(other)) // 2):
            continue
        ratio = difflib.SequenceMatcher(None, mine, other, autojunk=False).ratio()
        if ratio > best:
            best, nearest = ratio, phrasing
    return best, nearest


_SMALL = frozenset("the a an to of for is are am be do does did you your my our me it this that "
                   "and or please puck okay ok uh um i we on in at with".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in _SMALL}


# A misheard sentence still has every word of what was meant, some with their sounds knocked about: so what differs has
# to sound alike where it stands, not only over the whole line. "Do you know what EDTA is?" is 0.86 of "do you know what
# time it is", and was told the time; "Which antibiotic are you using?" got the name of Puck's voice (2026-12-22).
WORD_SOUNDS = 0.5
LITTLE_SOUNDS = 0.75   # ...with little words among them, which sound like anything: "limit" is not "is it"
# These come and go without making it another sentence...
_LITTLE = _SMALL | frozenset("was were did does has have had can could will would should s re ve ll d m know now right "
                             "currently just still then so too very really again here there more less much bit little "
                             "notch put turn switch set get give make".split())
# ...and another of these makes it another question: "how are you" is not "who are you".
_QUESTIONS = frozenset("what who how where when why".split())


def _spoken(text: str) -> list[str]:
    return re.findall(r"[a-z]+", re.sub(r"\bwhich\b", "what", re.sub(r"\bwi[- ]fi\b", "wifi", text.lower())))


def _same(one: str, other: str) -> bool:
    """One word, or two forms of it: "batteries" and "battery", "dim" and "dimmer"."""
    return one[:4] == other[:4] or min(len(one), len(other)) == 3 and one[:3] == other[:3]


def _alike(one: list[str], other: list[str]) -> float:
    """How alike a word or a few run together sound, 0 to 1: as _sounds has them, or with the spelling seen through
    ("might" is one sound off "mic"), whichever is nearer."""
    ways = []
    for s in ("".join(one), "".join(other)):
        heard = re.sub(r"c(?=[eiy])", "s", s.replace("gh", "").replace("ph", "f").replace("ck", "k"))
        heard = re.sub(r"(?<=..)e$", "", re.sub(r"c(?!h)", "k", heard))
        ways.append([re.sub(r"(.)\1+", r"\1", x.translate(_THE_SOUNDS)) for x in (s, heard)])
    return max(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() for a, b in zip(*ways))


def _misheard(text: str, phrasing: str) -> bool:
    """Whether they can have said `phrasing`, going word by word."""
    mine, other = _spoken(text), _spoken(phrasing)
    as_said = changed = False
    for what, a, b, c, d in difflib.SequenceMatcher(None, mine, other, autojunk=False).get_opcodes():
        x, y = mine[a:b], other[c:d]
        long_x, long_y = ([w for w in words if w not in _LITTLE] for words in (x, y))
        if what == "equal" or long_x and len(long_x) == len(long_y) and all(map(_same, long_x, long_y)):
            as_said = as_said or any(w not in _QUESTIONS for w in long_x)
            continue
        if not long_x and not long_y or what == "delete" and a == 0 and b <= 2:   # ("Oh pug, what's ...": to Puck)
            continue
        if not _QUESTIONS.isdisjoint(x) and not _QUESTIONS.isdisjoint(y) or long_x and _own_words().issuperset(long_x):
            return False       # another question, or a word Puck knows and has heard right: "loudly" is no "slowly"
        if _alike(long_x, long_y) <= WORD_SOUNDS and _alike(x, y) <= LITTLE_SOUNDS:
            return False
        changed = True
    return as_said or not changed   # (nothing of it as it is said: any sentence of that shape)


@functools.cache
def _own_words() -> frozenset[str]:
    return frozenset(w for p in _all_phrasings() for w in _spoken(p))


# The kinds that go two ways: what Puck offers for more, what for less, and the words for either. The nearest phrasing
# doesn't know which way a sentence goes: "Shut off blackout mode" was offered as "blackout mode", "You're too quiet" as
# "quieter", "The screen is too bright" as "brighten the screen", and the yes did it (2026-12-22).
_MORE_OR_LESS = {
    "volume": (("louder", "quieter", r"loud\w*|shout\w*|yell\w*", r"quiet\w*|soft\w*"),),
    "screen_brightness": (("brighten the screen", "dim the screen", r"bright(?!ness)\w*|light\w*", r"dim\w*|dark\w*"),),
    "voice_speed": (("talk faster", "talk slower", r"fast\w*|quick\w*", r"slow\w*"),),
    "mic_gain": (("turn your mic up", "turn your mic down", r"sensitive", r"deaf"),),
    "persona_step": (("turn your honesty up", "turn your honesty down", r"honest\w*|blunt\w*|direct\w*|rude\w*",
                      r"tactful\w*|nice\w*|kind\w*|gentl\w*|polite\w*"),
                     ("turn your humor up", "turn your humor down", r"funn\w*|playful\w*|silly|humou?r\w*|jok\w*",
                      r"serious\w*")),
}
_ON_OR_OFF = {"flashlight": ("flashlight on", "flashlight off"), "whisper_on": ("whisper mode", "whisper mode off"),
              "screen_mode": ("blackout mode", "back to normal colours")}
_UP = r"up|raise|high(?:er|est)?|increase\w*|boost|bump|max\w*"
_DOWN = r"down|low(?:er|est)?|decrease\w*|reduce\w*|min(?:imum)?"
_NOT = re.compile(r"\b(?:no|not|never|without|don'?t)\b")
_ENDS = re.compile(r"\b(?:off|(?<!black )out|over|kill|end|quit|exit|stop|lose|shut|cancel|cut|done|finish\w*|enough|rid|undo|"
                   r"deactivate|disable|less|too|leav(?:e|ing)(?!.*\bon\b)|of$)\b")
_STARTS = re.compile(r"\b(?:on|into|enter|start|activate|enable|use|go to|back to)\b")
# One asks how it is, or says so: nothing to switch.
_HOW_IT_IS = re.compile(r"^\W*(?:(?:and|so|but|well|puck)\W+)*(?:(?:is|are)(?! (?:it possible|there a|you able))|was|were|"
                        r"did|does|has|have|why|when|what|which|who|where|how(?! (?:do|can|could|would|should|to|about)\b))\b|"
                        r"\b(?:work(?:s|ing)?|broken)\b|\b(?:is|isn'?t|are)(?: \w+)? (?:on|off)\b")
# A change ("up", "dimmer", "slow down"), as against how it is ("bright", "so fast").
_A_CHANGE = re.compile(r"(?:up|down|raise|lower\w*|increase\w*|boost|bump|max\w*|decrease\w*|reduce\w*|(?!whisper)\w+er|"
                       r"\w+en(?:ing)?|dimming|slowing)\b|dim (?:the|your|my|it|that|screen)\b|\w+ (?:it |that )?(?:up|down)\b")
_SAID_OF_IT = re.compile(r"(?:\b(?:is|are|was|were)(?:n'?t)?|\b(?:seems?|sounds?|looks?|went|gone|got)|'s|'re|"
                         r"\byou (?:don'?t )?(?:talk|speak|go)|re (?:talk|speak|go)ing)"
                         r"(?: (?:not|so|that|very|really|quite|pretty|rather|awfully|super|a bit|a little|way|just|always|still))* $")
_DENIED = re.compile(r"\b(?:no|not|never|without|stop|quit|(?:do|does|did|is|are|was|were|has|have|should|need)n'?t|off|kill|"
                     r"cut|end|lose|drop|enough)\b")


def _way(s: str, more: str, less: str, remarks: bool = True) -> int | None:
    """Which way a sentence goes: 1 for more, -1 for less, 0 if it's to be left as it is or that isn't clear, None with
    none of the words in it. `remarks`: saying how it is asks for a change of it ("you're very loud" does, "you're very
    funny" doesn't)."""
    ways = set()
    for m in re.finditer(rf"\b(un-?)?(?:({_UP}|{more})|(?:{_DOWN}|{less}))\b", s):
        way = 1 if bool(m[2]) != bool(m[1]) else -1
        before = re.split(r"[.,;:!?]", s[max(0, m.start() - 60):m.start()])[-1]
        change = _A_CHANGE.match(s, m.end(1) if m[1] else m.start()) is not None
        denied = len(_DENIED.findall(before))
        if re.search(r"\bhow $", before):                # "how loud are you?"
            way = 0
        elif re.match(r" enough\b", s[m.end():]):        # "not loud enough"; "loud enough" is right as it is
            way = way if denied else 0
        elif re.search(r"\b(?:too|less|fewer|overly)(?: \w+)? $", before):
            way = -way
        elif not change and (_SAID_OF_IT.search(before) or not denied and before.endswith(" so ")):
            way = 0 if not remarks else way if denied else -way      # "it isn't very bright", "why are you so loud"
        elif denied:                                     # "don't talk so fast"; but "don't slow down" is: leave it
            way = 0 if change or denied > 1 else -way
        elif not change and re.match(r"\W*(?:is|are|do|does)\b", s):
            way = 0
        ways.add(way)
    return None if not ways else sum(ways)     # (1 and -1: both ways)


def _as_asked(said: str, kind: str, phrasing: str, offer: str) -> str:
    """What Puck offers, made to go the way they asked and to have their number in it; "" if it can't."""
    s = normalize(said.lower().replace("\u2019", "'"))
    if re.search(r"\d", offer):
        numbers = re.findall(r"\d+", s)
        if len(numbers) == 1 and " by " not in s:      # ("by ten percent" isn't to ten percent)
            return re.sub(r"\d+", numbers[0], offer)
        offer = ""
    clause = next((c for c in re.split(r"[.,;:!?]", s) if _words(c) & _words(phrasing)), s)
    before, rest = s[:s.index(clause)], s[s.index(clause) + len(clause):]
    clause = clause.strip()
    denied, ends = _NOT.search(clause), _ENDS.search(clause)
    if kind in _ON_OR_OFF:
        on, off = _ON_OR_OFF[kind]
        after = re.search(r"\b(?:it|that) (on|off|out)\b|^\W*(?:(?:please|now)\W+)?(on|off|out|away|stop|enough)\b|\bno more\b", rest)
        if after is None and not (denied or ends or _STARTS.search(clause)):   # ("Off, blackout mode." was offered as blackout mode)
            # (and nothing else in front of it: "We turned the lights off, blackout mode please." was offered as the way out of it)
            after = re.search(r"^\W*(?:(?:okay|ok|hey|puck|turn|switch|shut|get|it|that|this|all|please|just|now|right|no|oh|um|so|and|can|could|would|will|you|i|we|want|need|should|be|s|stop)\W+)*(on|off|out|stop|enough)\W+(?:\1\W+)*(?:(?:please|now)\W+)?$", before)
        if after is not None:     # "The light, turn it off."
            return "" if _NOT.search(rest[:after.start()]) else on if "on" in after.groups() else off
        if _HOW_IT_IS.search(clause) or denied and (ends or _STARTS.search(clause)):   # (asked to leave it as it is)
            return ""
        if kind == "screen_mode" and re.search(r"\b(?:normal|colou?rs?)\b", clause):
            return "" if denied or ends else off
        if denied or ends or " from " in clause:       # "come back from blackout mode"
            return off
        return "red flashlight" if kind == "flashlight" and re.search(r"\bred\b", clause) else on
    if kind in _MORE_OR_LESS:
        ways = [(w, up, down) for up, down, more, less in _MORE_OR_LESS[kind]
                if (w := _way(s, more, less, remarks=kind != "persona_step")) is not None]
        if ways:
            way, up, down = ways[0]
            return "" if len(ways) > 1 or not way else up if way > 0 else down
        if not (_words(phrasing) <= _words(said) or _misheard(said, phrasing)):
            return ""     # (nothing in it says which way: the nearest phrasing's would be made up)
    if bool(denied) + bool(ends) == bool(_NOT.search(phrasing)) + bool(_ENDS.search(phrasing)):
        return offer
    return "go back to your normal voice" if kind == "voice_set" and "normal" not in clause else ""


def _offer_for(text: str, kind: str) -> str:
    """The words Puck offers back for a kind: "" for one that just reports, or when it can't be told which way they
    want it.

    Which way they asked decides it, by the words they used first and how it sounds second. Sound
    alone cannot carry a direction -- "flashlight off please" is one letter from "flashlight on" and
    five from "turn the flashlight off" -- and an embedding carries it no better.
    """
    ways = asked(kind)
    if not ways or not ways[0][1]:
        return ""
    said = _words(text)
    phrasing, offer = max(ways, key=lambda way: (len(said & _words(way[0])),
                                                 _sounds_like(text, [way[0]], guard=False)[0]))
    return _as_asked(text, kind, phrasing, offer)


def asked(kind: str) -> tuple[tuple[str, str], ...]:
    """Every way of asking for a kind, as (phrasing, what Puck offers back; "" for a reading)."""
    if kind in WAYS:
        return WAYS[kind]
    return tuple((e, "") for e in EXAMPLES.get(kind, ()))


def kinds(on_watch: bool = False) -> list[str]:
    """What may be guessed at all. Anything in NEVER is left out wherever it was listed."""
    out = [k for k in (*EXAMPLES, *WAYS) if k not in NEVER and (k in TELLS or k in DOES)]
    if on_watch:   # what only the puck on the bench has: it would only say "ask me there"
        out = [k for k in out if not k.startswith(("mic_", "screen_style"))]
    return out


def _all_phrasings() -> list[str]:
    return [p for k in kinds() for p, _ in asked(k)]


def prepare() -> None:
    """Take in the phrasings behind the scenes, so the first guess doesn't wait for them."""
    meaning.later(_all_phrasings())


def guess(text: str, on_watch: bool = False) -> tuple[str, str, float, str] | None:
    """(kind, why, score, offer) for what they probably meant, or None.

    why: "meaning" (reworded) or "sound" (misheard). offer: the words Puck says back and then carries
    out, or "" for a kind that just reports. The caller carries out a TELLS kind and offers the rest;
    nothing else ever comes back from here.
    """
    said = text.strip()
    if len(said) < 4 or _THEIRS.search(said) or _WANTS_TALK.search(said):
        return None
    order = _ORDER.match(said) is not None and len(said.split()) <= 8
    if not (order or _ABOUT_PUCK.search(said) or _ITS_OWN.search(said)):
        return None
    about_them = _THEIR_VOICE.search(said) is not None and _PUCKS_SOUND.search(said) is None
    left_out = (NEVER_ABOUT_THEM if about_them else ONLY_ABOUT_THEM) | \
        (ONLY_ABOUT_THEM if not _HOW_MUCH.search(said) else frozenset()) | \
        (frozenset({"remembered"}) if not _ABOUT_US.search(said) else frozenset())
    mine = [k for k in kinds(on_watch) if k not in left_out]

    # Misheard first: the words are nearly right, so this is both cheaper and surer than meaning.
    sounded = sorted(((_sounds_like(said, [p for p, _ in asked(k)]), k) for k in mine), reverse=True)
    if sounded and sounded[0][0][0] >= SOUNDS and sounded[0][0][0] - sounded[1][0][0] >= SOUND_MARGIN:
        (score, phrasing), kind = sounded[0]
        if any(_sounds_like(said, [p])[0] >= SOUNDS and _misheard(said, p) for p, _ in asked(kind)):
            log.info("%r sounds like %r (%.2f, next %.2f)", said[:60], phrasing, score, sounded[1][0][0])
            return _found(said, kind, "sound", score)

    if not meaning.available():
        return None
    flat = [(k, p, offer) for k in mine for p, offer in asked(k)]
    scores = meaning.likeness(said, [p for _, p, _ in flat], wait_s=WAIT_S)

    best: dict[str, float] = {}
    for (kind, _, _), score in zip(flat, scores):
        best[kind] = max(best.get(kind, 0.0), score)
    if not best:
        return None
    ranked = sorted(best.items(), key=lambda kv: kv[1], reverse=True)
    kind, score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    bar = NEAR if kind in TELLS else CLEARLY_NEAR
    clear = score >= ALONE and score - second >= ALONE_MARGIN
    if (score < bar and not clear) or score - second < MARGIN:
        return None
    log.info("%r means %r (%.2f, next %.2f)", said[:60], kind, score, second)
    return _found(said, kind, "meaning", score)


_OF_WHISPERING = re.compile(r"\b(?:i (?:really |just )?(?:hate|love|like|prefer|dislike|don'?t like|can'?t stand)|annoying|creepy|weird|sucks|"
                            r"(?:is|was|'s) (?:so |really |pretty |very )?(?:nice|great|cool|good|bad|funny|useless|awful))\b", re.I)


def _found(said: str, kind: str, why: str, score: float) -> tuple[str, str, float, str] | None:
    if kind == "whisper_on" and _OF_WHISPERING.search(said):   # ("I hate whisper mode." was offered it)
        return None
    offer = _offer_for(said, kind)
    if kind == "whisper_on" and offer == _ON_OR_OFF[kind][1]:
        kind = "whisper_off"   # (on and off are one command everywhere else)
    if kind in DOES and not offer:
        log.info("%r is about %s, but it doesn't say which way: nothing offered", said[:60], kind)
        return None
    return kind, why, score, offer
