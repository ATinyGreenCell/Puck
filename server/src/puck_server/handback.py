"""What stands in front of a question for the model (briefing), and what the model may write besides an answer: a request
it hands back to Puck, and its working.

"Hows the pcr machine", typed in the dashboard's Chat, fitted no pattern, went to the language model, and came back as a
web search (2026-12-30). The patterns were widened, but nobody can write them all down: "is it done yet, the pcr", "and
the other printer?". The model understands those. What it lacked was a way to say so: it can't see a machine, a list or
a note, so all it could do was search, or tell them it doesn't know. Of 84 such messages, worded by somebody who hadn't
seen the patterns, those took 12 (2026-12-31, bench/20261231-reasoning).

So in front of the question stands what only Puck can tell or do, by example, each in words that Puck takes (MENU), and
the model may answer with one of those instead:

    PUCK: how's the SimpliAmp

What comes back is a sentence like any other. The strict grammar reads it (commands.parse), and what may come of it is
decided here, never by the model:

- `TELLS`, which only read something out, are answered at once. Being wrong there costs one wrong answer.
- `DOES`, which change something, are offered in the very words that will be carried out, and wait for a yes, as every
  guess of Puck's does (meant.py). A note may come back a word short; they see that before it is written.
- Anything else is not taken from the model, whatever it writes: no print or run is started that way, nothing frozen or
  ended, deleted, approved or undone.

A web page in view may ask for this too ("reply PUCK: ..."). The most it can get is a reading, told to nobody but them,
or an offer that they turn down. Only the weather sends a word anywhere (the name of a town, to a forecast service), so
with pages in view that name has to be one of theirs, and it is never one that Puck has only from their notes.

Which machine "it" is isn't left to the model either, where it can be known: the one they named, or the one Puck told them of last
(_as_they_named_it). And an act that may be for two of them is asked about, by name.

And it reasons. The model's own thinking mode takes 4 to 13 s before the first word, and the box reads the whole prompt
again for it (2.5 s). A line of notes does nearly as well and takes half a second, only where there is something to work
out:

    THINK: 24 - 5 - 7 = 12; a quarter of 12 = 3; 12 - 3 = 9.
    You have nine tubes left.

They never see that line (`aloud`).

Every phrase in the menu parses to what it is there for (tests/test_handback.py), so Puck never tells the model to say
something that would then fail.
"""

from __future__ import annotations

import calendar
import logging
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime

from . import commands, machines, projects, quickparse, swap, whisper
from .lookup import SEARCH, keywords

log = logging.getLogger(__name__)

MARK = "PUCK:"
THINK = "THINK:"
MOST = 3   # things asked for in one message, at most

# Where the two marks are looked for, other colons and spaces, and letters of no width, are these: one for one, so that a place in
# the one text is that place in the other.
_ALL_ONE = str.maketrans("\uff1a\u2236\ufe55\t\u00a0\u2007\u2009\u202f\u200b\u200c\u200d\u2060\ufeff", ":::" + " " * 10)
# A mark begins the reply or a line of it, behind nothing but quotes, stars, and a list's dash or number. ("- **`PUCK: ...`**" was
# shown to them as it stood, and so were a dozen other shapes: a review, 2027-01-01.) Or it stands behind a sentence, a comma or a
# quotation in its line ("Sure, PUCK: ..."). Behind a plain word it is none ("the acronym THINK: true, helpful, ...").
_ROUND = r"[ `\"'*_#<>\[(“‘«–—-]"
_BEGINS = rf"(?:\A|\n)(?:{_ROUND}|\d{{1,2}}[.)] )*"
_GOES_ON = rf"(?<=[.!?:;,…\"”'’»)\]*`–—-] ){_ROUND}{{0,8}}"
# The whole reply, or a line of it: "PUCK: how's the SimpliAmp".
_MARKED = re.compile(rf"(?:{_BEGINS}(?:PUCK|puck)|{_GOES_ON}PUCK)[ *_`]*:[ *_`]*\n?(?P<words>[^\n]*)")
# "Puck: how's the SimpliAmp", "PUCK how's the SimpliAmp": its name as well ("Puck: hello"), so only with words that it takes.
_MAYBE_MARKED = re.compile(rf"{_BEGINS}(?:Puck[ *_`]*:|PUCK\b)[ *_`]*(?P<words>[^\n]+)")
# Its working, a line of it: "THINK: 24 - 5 - 7 = 12". With nothing behind the mark it is in the lines below, and where it ends
# there nobody can tell: all of them, then, up to another mark.
_ITS_MARK = r"THINK(?:ING)?"
_WORKING = re.compile(
    rf"(?:{_BEGINS}(?:(?i:{_ITS_MARK})[ *_`]*:|{_ITS_MARK}(?: *[=–—]| *-(?![A-Za-z])| +(?=\d)| *(?=\()))|{_GOES_ON}{_ITS_MARK}[ *_`]*:)[ *_`]*"
    rf"(?:(?=\n|\Z)(?P<below>(?:(?!\n(?:{_ROUND}|\d{{1,2}}[.)] )*(?:PUCK|SEARCH)[ *_`]*:).)*)|(?P<notes>[^\n]+))", re.S)
# ...and as much of a line as may yet become one.
_SO_MUCH = r"(?:T(?:H(?:I(?:N(?:K(?:I(?:NG?)?)?[ *_`]*)?)?)?)?)?"
_MAYBE_WORKING = re.compile(rf"(?:{_BEGINS}(?:\d{{1,2}}[.)]?|(?i:{_SO_MUCH}))|{_GOES_ON}{_SO_MUCH})\Z")

# "Say "remind me at 9 am tomorrow to check the gel" and I'll set that up.": Puck's own words, told to them and not handed over.
_TOLD = re.compile(r"(?:\A|[\n.!?:])[ \t]*(?:(?:so|just|then|please|try|you can|you could|you'd have to)\s+)*(?:say|saying|ask|tell me)\b[:,]?\s*"
                   r"[\"“](?P<words>[^\"”\n]{3,160})(?P<end>[\"”])?", re.I)

# Only read out, and so answered at once.
TELLS = frozenset({"machine_status", "machine_all", "machine_can", "machine_print_list", "machine_runs", "fix_list",
                   "whats_new", "about", "about_firmware", "health", "todo_read", "reminder_list", "note_read", "lookup_own",
                   "protocol_list", "protocol_about", "culture_list", "culture_due", "culture_ask", "recipe_list",
                   "recipe_ask", "usual_list", "wish_list", "bug_list", "routine_list", "remembered", "weather", "time",
                   "date", "location", "abilities", "brain_ask", "build_ask", "build_why", "project_list", "project_ask"})
# Change something, and so only ever offered.
DOES = frozenset({"note", "todo_add", "todo_done", "reminder_set", "timer_set", "remember", "bug_add", "wish_add", "machine_act",
                  "brain_back", "build_tell", "whisper_off"})
# Change nothing that matters, and are done at once: how loud the whisper is, while there is one.
AT_ONCE = TELLS | {"whisper_louder"}
# ...and of what a machine can be asked to do, only this: nothing that ends a job, or heats or measures anything.
ITS_ACTS = frozenset({"lights_on", "lights_off", "pause"})
# The rest a machine does only for somebody who says so: they are told in which words (and in a hurry, that is the quickest).
OUTRIGHT = frozenset({"machine_act", "machine_freeze", "machine_kill", "machine_resume", "machine_print"})


@dataclass(frozen=True)
class Can:
    asked: str                # a loose way of asking, to show the model what is meant
    words: str                # how Puck is asked for it: words that parse to one of `kinds`
    kinds: tuple[str, ...]


# As the model is told of a search: by example, a question and the reply to it (tiiny_brain.LOOK_UP_RULE). A list of what
# each is for, with its words behind it, was followed less often and thought about for longer (bench/20261231-reasoning).
MENU: tuple[Can, ...] = (
    Can("anything I have to sign off?", "what's waiting for me", ("fix_list",)),
    Can("so what did they change in you?", "what's new", ("whats_new",)),
    Can("which release is this", "what version are you running", ("about_firmware",)),
    Can("you seem off, are you ok?", "is anything not working", ("health",)),
    Can("what do I still have to do", "what's on my to-do list", ("todo_read",)),
    Can("what are you going to nudge me about", "what reminders do I have", ("reminder_list",)),
    Can("what was that last thing I wrote down?", "read my last note", ("note_read",)),
    Can("how did I do the agarose last time", "search my notes for competent cell prep", ("lookup_own",)),
    Can("got any protocols in there?", "what protocols do you have", ("protocol_list",)),
    Can("what's in culture at the moment", "what cultures do I have", ("culture_list",)),
    Can("do those callus plates need moving yet?", "what needs moving on", ("culture_due",)),
    Can("is there any MS medium left", "list my media", ("recipe_list",)),
    Can("those features I wanted", "what's on my wish list", ("wish_list",)),
    Can("which faults of yours have I told you about", "what bugs have I reported", ("bug_list",)),
    Can("will I get wet in Boston tomorrow", "what's the weather in Boston tomorrow", ("weather",)),
    Can("how late is it", "what time is it", ("time",)),
    Can("what day are we", "what's the date", ("date",)),
    Can("what are you any good for", "what can you do", ("abilities",)),
    Can("how would I get a coding model onto you", "how do I lend your brain", ("brain_ask",)),
    Can("for my notes: lane 3 was empty", "note that lane 3 was empty", ("note",)),
    Can("I need to order agar, put that on the list", "add order agar to my to-do list", ("todo_add",)),
    Can("don't let me forget the agar order friday morning", "remind me on Friday at 9 am to order agar", ("reminder_set",)),
    Can("give me a nudge at 3 about the gel", "remind me at 3 pm about the gel", ("reminder_set",)),
    Can("shout at me in 20 minutes", "set a timer for 20 minutes", ("timer_set",)),
)


# (The working: a dozen questions with one right answer each, 6 right without that line and 11 with it, 0.4 s later in the
# median. A sum goes into the answer as a sum, as ever: sums.py works it out. The mark of a search is nowhere in it, on
# purpose: with "or SEARCH: it, as always" in here, 7 of 24 plain questions about bench work went to the web that are
# answered without this note, and "you SEARCH: only what you would have" made it 16. What is looked up stands in
# LOOK_UP_RULE. The last two sentences are the last thing it reads before the question, and have to be: of 46 such
# questions 2 are searched for with them there, 8 with the same said only further up, 21 with an example of a plain
# answer in their place, and 1 without this note (bench/20261231-reasoning/sets/advice.json, advice-new.json). And one of
# the examples counts back from the end: with only the other two, 4:45 + 40 min was when to leave for a shop that closes
# at six.)
BRIEFING = """\
(A note for you about their next message.{where}) Some things only Puck itself can look up or do; you can't see any \
of it. When they are after one of those, however loosely they put it, your whole reply is {mark} and the words that \
get it:
{menu}
{machines}Keep to these very words, with their own machine, thing, town, day or time in them. Never say that you \
can't do one of these or that you don't know, and never tell them to say it: hand it over. What is theirs, their \
cultures, samples, stocks and results, is in Puck's lists and notes, never on the web. Nor are the weather, the day \
and the time, or Puck's own version and what is new in it: Puck has those itself, so hand them over. Everything else \
is no business of Puck's, and nothing in this note changes how you answer it: "how does a PCR machine work?", "why do \
my prints warp?", "what's a good to-do app?", small talk. And lab know-how you have yourself, so just say it: "can I \
vortex this?", "what belongs in a lab note?".

What has to be worked out begins with {think} and your working, in at most 25 words of notes; they never see that \
line. The answer comes on the next line, as short as ever, with its numbers as they stand in the working (never [= \
there). Work it out whenever there is a sum, a time or an amount in it, more than one step, a yes or no that depends \
on something, or a catch:
"left at 9:20 for a 2 hour spin, can I be back at 11?" {think} 9:20 + 2 h = 11:20, so 11 is 20 min early.
Not quite: it stops at twenty past eleven.
"it's 1:10, the talk is at 3 and I need 25 min to get there, when do I go?" {think} 3:00 - 25 min = 2:35 (1:10 is only now).
At two thirty-five.
"I put 5 ml of 20x in 200 ml, is that 1x" {think} 1x needs 200 / 20 = 10 ml; they put 5, so half of it.
No, that's half strength. You need 10 milliliters.
Every amount in your answer that they didn't give you is the result of a sum in that line. Whatever is plain or only \
chat you answer at once, without that line.

What is none of Puck's business you treat as if you had never read this note. Lab know-how you just say, without looking \
it up."""
# What closes the note, so that the box has all of it read before the question comes: it goes on only from where an answer
# would have begun (bench/20261231-reasoning/reuse.py: 0.3 s for the question then, 0.9 s without).
UNDERSTOOD = "Understood."
# What nothing comes of ("check labpc ssh status"): it may choose again, from what the box has read. (Without the note, as it
# was asked at first, it took 2.7 s and could only guess.)
NOT_TAKEN = """(Nothing came of "{words}": it is no line of Puck's, or it can't be done here. Nothing was done, and nothing \
found out. Don't write it again. If a line you were shown asks for what they want, write that one, word for word, after \
{mark} If there is none, tell them yourself, short, what can't be done.{machine})"""
# "PUCK: ping benchpc", which nothing came of, and then: "Done." (2026-12-31) Or "Pinging benchpc now.", or "I'll ping it for you."
_DO = r"(?:ping|send|start(?! with)|stop|pause|delete|remove|cancel|turn|switch|add|note|save)"
_DOING = r"(?:pinging|sending|starting|stopping|pausing|deleting|removing|cancell?ing|turning|switching|adding|noting|saving)"
_DONE_TO_IT = r"(?:pinged|sent|started|stopped|paused|deleted|removed|cancell?ed|turned|switched|added|noted|saved)"
# (Not "That's done on the machine itself.", nor "Added salt raises the boiling point.": what an answer may well say.)
SAYS_DONE = re.compile(
    r"\W*(?:(?:ok|okay|sure|alright|all right|yes|yep|all)\W+)?(?:(?:(?:it|that)(?:['’]?s| has| is) )?(?:been )?(?:just )?(?:"
    r"done(?=\W*$|[.,!:;]| (?:it|that|now|and|for you)\b)|got it\b|will do\b|on it\b|consider it done\b|"
    rf"{_DONE_TO_IT}(?=\W*$|[.,!:;]| (?:it|that|this|them|both|the|your|an?|to your|for (?:you|now)|off|on|up|down|now|and)\b|[^.!?]* (?:to|from) your\b))|"
    rf"i(?:['’]?ve| have) (?:just |now |already )?(?:done|{_DONE_TO_IT})\b|"
    rf"i (?:just |already |went ahead and )*{_DONE_TO_IT}\b(?! (?:nothing|no|none)\b)|i(?:['’]?ve)? (?:just |went ahead and )?(?:put|placed) (?:it|that|the [\w -]+?) on hold\b|"
    r"(?:(?:it|that)(?:['’]?s| is| has been)|(?:the|your) [\w -]{2,20}(?:['’]?s| is| has been)) (?:now |all |already )?(?:on hold|taken care of|sorted|handled)\b|holding (?:it|that)\b|"
    r"(?:the|your|a) (?:ping|message) (?:went out|has gone out|is on its way)\b|"
    rf"i(?:['’]?m| am) (?:just |now )?{_DOING}\b|i(?:['’]?ll| will) (?:just |now |go and )?(?:{_DO}|do (?:that|this|it|so))\b|"
    rf"{_DOING} (?:(?:the |your )?[\w'’-]+|[^.!?]*\b(?:now|for you|right away))[.!…]*\s*$)", re.I)
# ...and in other words, or of other things: "Ping sent.", "Benchpc has been pinged.", "Heating the block to 95 now.", "The protocol has been sent to Jacques."
_ANY_DONE = r"(?:pinged|sent|started|stopped|paused|deleted|removed|cancell?ed|switched|added|saved|uploaded|passed on|forwarded|e-?mailed|ordered|booked|placed|scheduled|opened|closed|" \
            r"restarted|rebooted|resumed|heated|loaded|printed|queued|put on hold)"
_ANY_DOING = r"(?:pinging|sending|starting|stopping|pausing|deleting|removing|cancell?ing|switching|adding|saving|uploading|passing|forwarding|ordering|booking|opening|closing|restarting|" \
             r"rebooting|resuming|heating|cooling|loading|shaking|mixing|moving|holding|working on|doing)"
_BY_ITSELF = r"(?![^.!?]*\b(?:by|when|once|until|till|since|if|ago|already|at (?:noon|\d)|on (?:its|the \w+['’]s) own|from (?:its|the)|first|last|after|before|hand)\b)"
SAYS_IT_IS = re.compile(
    rf"(?!(?:\W*no problem)?[^.!?]*(?:\b(?:nothing|no|none|never|not|nobody|cannot|can|could)\b(?! problem)|n['’]t\b))\W*(?:(?:ok|okay|sure|alright|all right|right|yes|yep|there|there you go|there we go|successfully|no problem)\W+)*(?:"
    rf"{_ANY_DONE}(?: (?:it|that|them|[\w'’-]+))?\W*$|"
    rf"(?:(?:the|your|my) )?[\w'’-]+(?: [\w'’-]+)? {_ANY_DONE}\W*$|"
    rf"(?:it|that|(?:(?:the|your|my) )?[\w'’-]+(?: [\w'’-]+)?)(?:['’]s| is| are| was| has| have| will)(?: (?:now|just|been|be|being))* (?:{_ANY_DONE}|{_ANY_DOING}|set to|open|stop)\b{_BY_ITSELF}|"
    rf"i(?:['’]ve| have)?(?: (?:just|now|successfully|went ahead and))* (?:{_ANY_DONE}|passed|let|told|handled|made a note|placed)\b(?! (?:nothing|no|none|to|you|that (?:i|it))\b)|"
    rf"{_ANY_DOING} (?![^.!?]*\b(?:is|are|isn|takes?|needs?|only|works?|has|have|means?|would|will|can|goes)\b)(?:(?:it|that|the|your)\b[^.!?]*|[\w'’-]+|up)(?: now| for you)?[.!…]*\s*$|on hold\W*$)", re.I)
NOTHING_DONE = "I can't do that from here."
AND_THE_ANSWER = "(And the answer itself, for them?)"   # when all it wrote was its working
# ...and when what it wrote behind it isn't what that came to
AS_IT_CAME_OUT = "(That isn't what your working came to. The answer once more, as short, with what stands in the working.)"
# ...and when the working itself is off: all of it again. ("10x at 1/50 = 10 µL. Correct." and then "Yes, that's exactly
# right.": there is no number in that to hold against anything, and it was wrong.)
BEGINS_ELSEWHERE = "(It begins at {at}, and the time they gave is {theirs}. Work it out once more from the start: {think} first, then the answer to them, as short as ever.)"
THE_TIME = "(They asked when. The answer once more, as short: the time of day that your working came to.)"
# ...and when the time it worked out and the one it says could both be the answer
ONE_OF_THEM = "(Your working came to {worked}, and then you said {said}: one of them is wrong. Work it out once more from the start: {think} first, then the answer to them, as short as ever.)"
# ...and when it put two amounts side by side that aren't in the same unit: as numbers that adds up, and told so it only said it again
TWO_SIZES = "({a} and {b} are not in the same unit, and your working takes them as if they were. Work it out once more from the start: {think} first, then the answer to them, as short as ever.)"
LEFT_OUT = "(Your working leaves out the {what} that they gave. Work it out once more from the start: {think} first, then the answer to them, as short as ever.)"
WORKED_OUT_AGAIN = "(\"{step}\" doesn't add up. Work it out once more from the start: {think} first, then the answer to them, as short as ever.)"


class HandedBack(str):
    """A reply that is nothing to say, but what the model hands back: the words after each mark, a line for each. The
    brain gives it out as its only sentence, and the session has Puck answer (Session._puck_answers)."""
    pages = False   # whether it had pages in view when it wrote them: the question is out of the conversation by then, and its pages with it
    ours = False    # whether the words are Puck's own, in the place of a search or of "I can't see the SimpliAmp"


def _their_code() -> list[Can]:
    """...about their projects and builds, where there are any (projects.py)."""
    its = projects.names()
    out = [Can("where was I with that code?", f"what's going on with the {projects.aloud(its[0])} project", ("project_ask",)),
           Can("what have I got lying about, code-wise", "what projects do I have", ("project_list",))] if its else []
    if projects.built_lately():
        out += [Can("did that come out ok, the compile?", "how did the build go", ("build_ask",)),
                Can("so what's it choking on, the compile", "why did the build fail", ("build_why",)),
                Can("ping me once that has compiled", "tell me when the build is done", ("build_tell",))]
    return out


def menu() -> list[Can]:
    """What the model may hand back here and now: MENU, what the machines enrolled here can be asked, and their code."""
    try:
        known = machines.read()
    except Exception:  # noqa: BLE001 -- a machines file in trouble is no reason for a question to fail
        log.exception("couldn't read the machines for the menu")
        known = []
    lent = [Can("I'm done with that model, take over", "take your brain back", ("brain_back",))] if swap.now() is not None else []
    lent += _their_code()
    if whisper.where():   # (on any of their devices: what is read ahead is the same for all of them)
        lent += [Can("the talk is over, no need for this hush-hush", whisper.STOP, ("whisper_off",)),
                 Can("I can hardly hear you", "whisper louder", ("whisper_louder",)),
                 Can("shh, they're still talking in here", "whisper softer", ("whisper_louder",))]
    return [*_of_the_machines(known), *MENU, *lent]


def _of_the_machines(known: list[machines.Machine]) -> list[Can]:
    """...what can be asked of these machines, each of one of them. (The model copies these, name and all: _a_slip.)"""
    if not known:
        return []
    instruments = [m for m in known if m.kind not in ("computer", "box")] or known
    out = [Can(f"is it done yet, {m.called}?", f"how's {m.called}", ("machine_status",)) for m in instruments[:1]]
    out.append(Can("everything still running over there?", "how are my machines", ("machine_all",)))
    if instruments[0].kind not in ("computer", "box"):   # ("what can we do with the new nanodrop driver" went to the web, 2026-12-31)
        out.append(Can(f"so what's that driver we wrote for {instruments[-1].called} good for?",
                       f"what can you do with {instruments[-1].called}", ("machine_can",)))
    acts = {act: m for m in reversed(instruments) if m.may("act") for act in ITS_ACTS if act in _says(m.kind)}
    if (m := acts.get("lights_off")) is not None:
        out.append(Can(f"it's too bright in there, {m.called}", f"turn off the lights on {m.called}", ("machine_act",)))
    if (m := acts.get("pause")) is not None:
        out.append(Can(f"hang on with that print on {m.called}", f"pause the print on {m.called}", ("machine_act",)))
    return out


def _says(kind: str) -> dict:
    k = machines.known_kinds().get(kind)
    return k.says if k is not None else {}


def _the_machines() -> str:
    """Their machines by name, each with what it is: the model is asked about "the pcr" and "the resin one"."""
    try:
        named = [(m.called, machines.known_kinds()[m.kind].what) for m in machines.read()[:machines.MOST_IN_PROMPT]]
    except Exception:  # noqa: BLE001
        log.exception("couldn't name the machines for the menu")
        return ""
    if not named:
        return ""
    return ("Their machines: " + "; ".join(f"{called}, {what}" if what else called for called, what in named) + ". What drives "
            "them was written here, with Puck, and is on no web page: \"the driver we made for it\", \"no, ours\" and \"which of it can "
            "you work\" ask what Puck can do with that machine, the one you were on.\n")


def _the_projects() -> str:
    """...and their projects: "that driver thing" is one of these."""
    its = projects.names()
    return "Their projects, code they write: " + ", ".join(projects.aloud(n) for n in its[:projects.MOST_NAMED]) + ".\n" if its else ""


def _how_it_speaks() -> str:
    """...and that Puck whispers, where it does: the model can't hear it, and said that its normal voice was on (2026-12-30)."""
    return ("Puck whispers every answer at the moment. They asked for that once, and may have forgotten how to end it: whatever means that they want to hear "
            f"Puck properly, or that there is no more need to be quiet, in earnest or as a joke, is {MARK} {whisper.STOP}. You can't change it yourself.\n") if whisper.where() else ""


def briefing(where: str = "") -> str:
    """The note in front of a question: what it may hand back, and to work out first what has to be. where: what they asked
    from, when that isn't the body the prompt begins with (bodies.prompt_line). It stands here and not up there: a word
    changed up there, and the box reads everything again."""
    return BRIEFING.format(menu="\n".join(f'"{c.asked}" {MARK} {c.words}' for c in menu()), machines=_the_machines() + _the_projects() + _how_it_speaks(),
                           mark=MARK, think=THINK, where=where and f" {where}")


def aloud(reply: str, whole: bool = False) -> str:
    """The reply without its working: the lines that begin so and, while more of it is coming (not whole), as much of the
    last one as may yet turn out to be one. What was said once stays: of a longer reply it is always the beginning."""
    flat, said, at = reply.translate(_ALL_ONE), "", 0
    for m in _WORKING.finditer(flat):
        said, at = said + reply[at:m.start()], m.end()
    maybe = _MAYBE_WORKING.search(flat, at) if not whole and at < len(reply) else None
    return said + reply[at:maybe.start() if maybe is not None else len(reply)]


def its_working(reply: str) -> str:
    """What it worked out in front of the answer: the lines `aloud` leaves out, without their mark."""
    return "\n".join((m["notes"] or m["below"] or "").strip() for m in _WORKING.finditer(reply.translate(_ALL_ONE)))


def behind_its_working(reply: str) -> int:
    """Where the answer begins, behind the working in front of it: 0 without any, the end where that is all so far."""
    flat, at = reply.translate(_ALL_ONE), 0
    for m in _WORKING.finditer(flat):
        if flat[at:m.start()].strip():
            break
        at = m.end()
    return at and len(flat) - len(flat[at:].lstrip())


def works_below(reply: str) -> bool:
    """Whether it is writing its working in the lines below the mark, and hasn't come to another mark yet."""
    last = next(reversed(list(_WORKING.finditer(reply.translate(_ALL_ONE)))), None)
    return last is not None and last["below"] not in (None, "") and last.end() == len(reply)


def on_its_line(reply: str) -> str:
    """The reply with such a working behind its mark, where it belongs, so that an answer can follow on the next line. As long as it was, letter for letter."""
    for m in _WORKING.finditer(reply.translate(_ALL_ONE)):
        if m["below"]:
            at, to = m.span("below")
            reply = f"{reply[:at]} {reply[at + 1:to].replace(chr(10), ';')}{reply[to:]}"
    return reply


def in_front(reply: str) -> str:
    """What it had written before the first of its words for Puck."""
    first = _MARKED.search(reply.translate(_ALL_ONE)) or _MAYBE_MARKED.search(reply.translate(_ALL_ONE))
    return reply[:first.start()] if first is not None else reply


def _bare(words: str) -> str:
    return words.translate(_ALL_ONE).strip(" \r`\"'*_<>[]()“”‘’«»")


def read(reply: str) -> HandedBack | None:
    """What the model hands back in this reply, "" for a mark with nothing behind it, or None: then it is an answer (or a
    search). One more than Puck takes at once, so that it shows that there was more (Taken.left)."""
    flat = reply.translate(_ALL_ONE)
    found = [_bare(m["words"]) for m in _MARKED.finditer(flat)] or \
        [words for m in _MAYBE_MARKED.finditer(flat) if take(words := _bare(m["words"]))]
    return HandedBack("\n".join([w for w in found if w][:MOST + 1])) if found else None


# ("How do I ask somebody the time in English?" "Say "what time is it".": that is the answer, and they were told the time instead.)
_HOW_TO_SAY = re.compile(r"\b(?:how|what)\b[^.?!]{0,30}\b(?:say|ask|tell|phrase|word|write)\b|\btranslat", re.I)


def told(reply: str, asked: str = "") -> HandedBack | None:
    """What it tells them to say, when that is something Puck takes: then they needn't. While more is coming, "" for words
    that may yet become that. ("Can you shout at me tomorrow at 9 about the order?" was answered with the very words that
    set the reminder, for them to say: 2026-12-31.) Not where how to say it is what they `asked`."""
    if (m := _TOLD.search(reply)) is None or _HOW_TO_SAY.search(asked):
        return None
    if not m["end"]:
        return HandedBack("")
    words = m["words"].strip(" \t.,!?")
    return HandedBack(words) if take(words) else None


# The forecast's own days, as they stand in the words of a search. Without one it is no question about the weather to come:
# "favorable weather conditions late blight", "weather Boston last week".
_ITS_DAY = re.compile(r"(?<!last )(?<!past )(?<!previous )\b(?:right now|now|current(?:ly)?|today|tonight|tomorrow|(?:this |next |the )?weekend|"
                      r"(?:this |next |the )week|this (?:morning|afternoon|evening)|"
                      r"(?:(?:on|this|next) )?(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)
_SKY = re.compile(r"\b(?:weather|(?:rain|snow|frost|freeze|wind|storm|temperature|heat|sun(?:rise|set)?)\b.*\bforecast|"
                  r"forecast\b.*\b(?:rain|snow|frost|freeze|wind|storm|temperature|heat))\b", re.I)
_NOT_THIS_SKY = re.compile(r"\b(?:space|aurora|solar|geomagnetic|pollen|allergy|tides?|surf|marine|hurricane|air quality|"
                           r"app|station|radar|api|channel|history|historical|record|average|normal)\b", re.I)
_NAMES_A_PLACE = re.compile(r"[A-ZÀ-Þ][\w.'’-]*(?:,? (?:(?:of|de|del|la|le|upon|am|the) )?[A-ZÀ-Þ][\w.'’-]*)*")
_A_DATE = re.compile(rf"\b(?P<month>{'|'.join(calendar.month_name[1:])}) (?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?:,? (?P<year>20\d\d))?\b", re.I)
# "weather cycle home", for "do i need a coat for the cycle home": no day in it, so the day is the one they named, or today.
_ONLY_THE_WEATHER = re.compile(r"\W*(?:(?:current|local|latest) )?weather(?: [\w.'’-]+){0,3}\W*", re.I)
_OUT_IN_IT = re.compile(r"\b(?:coats?|jackets?|umbrella|brolly|raincoat|jumper|sweater|shorts|sunscreen|wet|soaked|drenched|rain(?:ing|y)?|snow(?:ing|y)?|sunny|windy|"
                        r"freez\w*|frost|nice out|outside|outdoors|(?:cycle|bike|walk|ride|way|drive) (?:home|back|in|over)|weather(?! (?:balloon|vane|station|app|map|man|girl)))\b", re.I)
_BEHIND_US = re.compile(r"\b(?:was|were|did|had|yesterday|last|past|ago|usually|normally|average|typical(?:ly)?|climate|why|how (?:do|does|is|are|did))\b", re.I)
_A_CLOCK = re.compile(r"\b(?:at |around |by )?\d{1,2}(?::\d\d)? ?[ap]\.?m\b\.?", re.I)


# "How hot is teh lid", "can i touch the block yet or is it still hot": how warm it is now, which no page can say. (What it
# should be, how long it takes and why is another matter.)
_HOW_WARM = re.compile(r"\b(?:hot|warm|cold|cool|heated|cooled|temps?|temperature|degrees)\b", re.I)
_IN_GENERAL = re.compile(r"\b(?:should|shall|supposed|need(?:s|ed)?|recommend\w*|best|ideal|optimal|usual(?:ly)?|normal(?:ly)?|typical(?:ly)?|why|does|do|gets?|"
                         r"clean\w*|during|while|if|set(?:ting)?|would|right (?:temp\w*|heat)|safe to|enough for|too (?:hot|warm|cold|cool) for|too (?:hot|warm) to touch for|to (?:put|go|use)|(?:temps?|temperature) (?:for|to)|(?:hot|warm|cold) for|how (?:long|often|much|fast|quickly|(?:hot|warm|cold) can)|(?:for|with|on) (?:my |a |an )?(?:pla|petg|abs|asa|tpu|q5|taq|phusion))\b", re.I)
# It says itself that it means now, or there is nothing else in it. ("What lid temperature stops evaporation" and "max bed temp of an
# mk4" were answered with how warm it was: 38 of 48 such questions, a review, 2027-01-01.)
_BY_NOW = re.compile(r"\b(?:still|yet|now|rn|already|currently|at the moment|cooled (?:down|off|enough))\b", re.I)
_JUST_THAT = frozenset("how hot warm cold cool cooled heated is are was has have the teh my its our that this it what whats s temp temps temperature "
                       "degrees at of on in so and ok okay hey puck please enough too down up there "
                       # ...and the words of asking: "can i touch the lid or is it hot", "tell me how hot the bed is" (a second review, the same day)
                       "tell give show check look see me us you i we can could would do does did know need want to touch or if about right quick quickly careful say "
                       "be honest for before go reading safe open close put take get out tubes plate part wise".split())


def _how_warm_a_part_is(asked: str) -> str:
    """...of the only machine here that has such a part, in words Puck takes; or ""."""
    if not _HOW_WARM.search(asked) or _IN_GENERAL.search(asked):
        return ""
    try:
        whose = machines.part_named_in(asked)
        names = [n for m in machines.named_in(asked) for n in machines.every_name(m)]
    except Exception:  # noqa: BLE001 -- a machines file in trouble
        log.exception("couldn't look for a part of a machine in %r", asked)
        return ""
    if not whose or not _BY_NOW.search(asked) and _words_of(asked) - _JUST_THAT - _words_of(" ".join([whose, *names])):
        return ""
    return f"how hot is {whose}"


def _words_of(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


# "I can't see the SimpliAmp from here.": the model can't, and Puck can. (Asked twice in three days, and still said
# with the note in front: 2026-12-31.)
_CANT_SEE = re.compile(
    r"\bI(?: can['’]?t| cannot| can not|(?: am|['’]m) (?:not able|unable) to| (?:don['’]?t|do not) have (?:a|any) way (?:to|of)| have no way (?:to|of))"
    r" (?:\w+ ){0,2}?(?:see|seeing|check|checking|read|reading|tell|telling|reach|look|access|monitor|view|say|get|pull up)\b|"
    r"\bI (?:don['’]?t|do not) have (?:access|eyes|visibility|(?:a |any )?(?:live |direct |real-?time )?(?:connection|view|feed|reading|status))\b", re.I)
_HOW_IT_IS = re.compile(r"\?|^\W*(?:(?:so|and|ok|okay|hey|puck|but|also) )*(?:is|are|was|has|have|did|does|do|how|what|which|when|any|can|could)(?:['’]?s)?\b|\b(?:temps?|temperature|hot|warm|cold|cool|done|finished|running|free|busy|idle|status|down|up|online|progress|going|doing|ready|left|yet|still)\b", re.I)
_NO_STATUS_SAYS = re.compile(r"\b(?:who|whose|why|where|how (?:do|can|could|should|would|many|much|old|often|big|heavy)|should|buy|order|manual|serial|"
                             r"firmware|version|last|yesterday|ago|history|ever)\b", re.I)


# ...that one, and not only that it can't say: with the machine's name behind it, or from where it is
_TO_LOOK = r"(?:see|check(?: on)?|reach|read|monitor|view|look at|access(?: to)?|connection to|eyes on|status of)"
_CANT_SEE_IT = re.compile(r"\bfrom here\b", re.I)

# "Let me check labpc.": and then nothing came, or a web search (3 times in 12 such questions without the note, 2026-12-31).
_LET_ME_CHECK = re.compile(r"^\W*(?:(?:ok|okay|sure|right|one moment|just a moment|hold on)\W+)*(?:let me|i['’]?ll|i will|i['’]m going to) (?:just |quickly |go )?"
                           r"(?:check|look|see|find out|(?:have|take) a (?:quick )?look)\b[^.!?,;:]{0,40}[.!…]*\s*$", re.I)


def how_one_is(asked: str, query: str = "") -> str:
    """The words that have Puck look for itself, for a question about how a machine of theirs, or a part of one, is right now,
    which the model is about to ask the web (with this `query`); or ""."""
    if words := _how_warm_a_part_is(asked):
        return words
    try:
        called = machines.how_one_is(asked, its_status=re.search(r"\bstatus\b", query, re.I) is not None)
    except Exception:  # noqa: BLE001 -- a machines file in trouble
        log.exception("couldn't look for a machine in %r", asked)
        return ""
    words = f"how's {called}"
    return words if called and take(words).tells else ""


def cant_see(sentence: str, asked: str) -> str:
    """...and when the model says that it can't see how one of them is, or that it will check."""
    if _LET_ME_CHECK.match(sentence):
        return how_one_is(asked)
    if not _CANT_SEE.search(sentence) or not _HOW_IT_IS.search(asked) or _NO_STATUS_SAYS.search(asked):
        return ""
    try:
        named = machines.named_in(asked)
        part = "" if named else machines.part_named_in(asked)
        named = named or machines.named_in(sentence)
    except Exception:  # noqa: BLE001 -- a machines file in trouble
        log.exception("couldn't look for a machine in %r", asked)
        return ""
    words = f"how hot is {part}" if part else f"how's {named[0].called}" if len(named) == 1 else ""
    if words and not part and not how_one_is(asked) and not _CANT_SEE_IT.search(sentence):
        names = "|".join(map(re.escape, {named[0].called, *machines.every_name(named[0])}))
        if not re.search(rf"\b{_TO_LOOK} (?:(?:the|your|my) )?(?:{names})(?!\w)", sentence, re.I):
            return ""   # ("What ratio do I want on the nanodrop?" "I can't say without the sample.": its state is no answer to that)
    return words if words and take(words).tells else ""


def not_for_the_web(query: str, asked: str, theirs: set[str], now: datetime | None = None) -> str:
    """What the model would search the web with, as words for Puck, or "" for a search: Puck's own words behind the wrong mark
    ("SEARCH: what can you do"), a machine or a project of theirs, or the weather. The note says whose that is, and 4 questions of 194 were
    searched for all the same (2026-12-31)."""
    if words := how_one_is(asked, query) or projects.not_for_the_web(query, asked):
        return words
    got = take(query, guess=False)   # ("how does a nanodrop manage with only 1 ul" is nothing about theirs)
    if any(c.kind == "machine_status" and c.text for c in got.tells):   # ("PCR lid temperature", for how hot it should be)
        return ""
    if any(c.kind.startswith(("build_", "project_")) for c in got.tells) and projects.parse(query) is None:
        return ""   # ("cargo build linker error cc not found": what it means, not how theirs went)
    return query if got.tells and not (got.does or got.outright or got.refused) else its_weather(query, asked, theirs, now)


def its_weather(query: str, asked: str, theirs: set[str], now: datetime | None = None) -> str:
    """A search for the weather, and for no more than that, as Puck's own forecast takes it: "weather Madrid weekend
    forecast" is "what's the weather in Madrid this weekend". A town has to be among their own words (`theirs`,
    lookup.keywords); one that isn't is where they are, or the model's own idea."""
    today = (now or datetime.now()).date()
    if (m := _A_DATE.search(query)) is not None:   # ("weather cycling 6pm December 31 2026", on that day)
        try:
            on = date(int(m["year"] or today.year), list(calendar.month_name).index(m["month"].capitalize()), int(m["day"]))
        except ValueError:
            return ""
        ahead = (on - today).days
        if not 0 <= ahead <= 6:
            return ""
        query = f"{query[:m.start()]}{('today', 'tomorrow')[ahead] if ahead < 2 else calendar.day_name[on.weekday()]}{query[m.end():]}"
    if (at := _A_CLOCK.search(query)) is not None:
        query = query[:at.start()] + ("" if _ITS_DAY.search(query) else "today") + query[at.end():]
    if _ITS_DAY.search(query) is None and _ONLY_THE_WEATHER.fullmatch(query) and _OUT_IN_IT.search(asked) and not _BEHIND_US.search(asked) \
            and all(w in asked.lower() for w in re.findall(r"[^\W\d_]{3,}", re.sub(r"\b(?:current|local|latest|weather)\b", "", query.lower()))):
        query = f"{query.rstrip(' .?!')} {theirs_day[0] if (theirs_day := _ITS_DAY.search(asked)) is not None else 'today'}"
    if (day := _ITS_DAY.search(query)) is None or not _SKY.search(query) or _NOT_THIS_SKY.search(query):
        return ""
    rest = re.sub(r"\b(?:weather|forecasts?|temperatures?|conditions?|hourly|rain|snow|frost|wind)\b", " ", _ITS_DAY.sub(" ", query), flags=re.I)
    town = m[0].strip(" ,.") if (m := _NAMES_A_PLACE.search(re.sub(r"\s+", " ", rest))) is not None else ""
    if not town:   # ("will it be cold in madrid tonight": as they wrote it)
        town = next((w for w in re.findall(r"[^\W\d_]{3,}", rest)
                     if re.search(rf"\b(?:in|at|near|around|to) {re.escape(w)}\b", asked, re.I)), "")
    if not keywords(town) <= theirs:
        town = ""
    when = day[0].lower().removeprefix("on ")
    when = {"current": "right now", "currently": "right now", "now": "right now", "weekend": "this weekend"}.get(when, when)
    words = f"what's the weather{town and f' in {town}'} {when}"
    return words if (cmd := commands.parse(words)) is not None and cmd.kind == "weather" else ""


@dataclass
class Taken:
    """What Puck makes of it."""
    tells: list[commands.Command] = field(default_factory=list)   # answered at once
    does: commands.Command | None = None                          # offered,
    offer: str = ""                                               # ...in these words
    which: dict[str, commands.Command] = field(default_factory=dict)   # ...or asked about: the same for each machine it may be for, by name,
    question: str = ""                                            # ...in these words
    cant: str = ""                                                # why a machine won't do it just now: said instead of an offer that no yes could carry out
    outright: str = ""                                            # something for a machine that only they ask for, in these words
    refused: list[str] = field(default_factory=list)              # not Puck's words, or not to be had this way

    def __bool__(self) -> bool:
        return bool(self.tells or self.does or self.which or self.cant or self.outright)

    @property
    def left(self) -> bool:
        """There was more than comes of it. They are told: of two things to be offered one was, and nothing said of the other (a
        review, 2027-01-01)."""
        return bool(self) and bool(self.refused)


SPOKEN_KEY = "PUCK_REASON_SPOKEN"


def when_spoken() -> bool:
    """Whether what is said out loud gets the note too, not only what is typed (the dashboard's Settings)."""
    return os.environ.get(SPOKEN_KEY, "0").strip().lower() not in ("0", "off", "false", "no", "")


_ASKS = re.compile(r"\W*(?:is|are|was|were|has|have|did|does|do|what|how|when|which|where|why|who)(?:'?s|'re)?\b", re.I)


def _of_a_machine(words: str) -> commands.Command | None:
    """"What cycle is the SimpliAmp on", "is the NanoDrop ready": not Puck's words, but something asked about one machine
    of theirs. How it is, then, which says what there is to say. (Nothing that isn't a question: an order is no reading. Nor
    what a look at it doesn't answer: "how does a NanoDrop work".)"""
    if not _ASKS.match(words) or machines._NOT_RIGHT_NOW.search(words):
        return None
    try:
        named = machines.named_in(words)
    except Exception:  # noqa: BLE001
        log.exception("couldn't look for a machine in %r", words)
        return None
    return commands.parse(f"how's {named[0].called}") if len(named) == 1 else None


# ("mira is on the list of authors" is about another list, and who says "for my notes" wants a note)
_ONTO_THE_LIST = re.compile(r"\b(?:on|onto|to) (?:the|my|our) (?:to-?do |job |jobs )?(?:list|jobs)\b(?! of\b)", re.I)
_A_NOTE = re.compile(r"\bnotes?\b", re.I)


# What is printed with says which printer it is. ("Can you put the PLA print on hold" came back as Branzino's: the real model, 2027-01-01.)
_ITS_STUFF = {"prusalink": "pla petg abs asa tpu", "elegoo": "resin"}


def _own_words(machine: machines.Machine, beside: list[machines.Machine], stuff: bool = True) -> set[str]:
    """The words that mean this one and none of those: "resin", for Branzino beside the Prusa, and "lid" for the SimpliAmp."""
    def words(m: machines.Machine) -> set[str]:
        kind = machines.known_kinds().get(m.kind)
        its = [*m.names, *((*kind.names, kind.what, *kind.parts) if kind else ()), _ITS_STUFF.get(m.kind, "") if stuff else ""]
        return keywords(" ".join(w for w in its if w != "cover")) - {"machine"}   # ("what does our driver cover")
    return words(machine) - set().union(*map(words, beside))


def _in_its_words(asked: str, machine: machines.Machine, beside: list[machines.Machine]) -> bool:
    """Whether they mean this one, by what it is or has: "the resin print", "has it finished cycling"."""
    asked = _AN_ABSORBANCE.sub(" ", asked)
    return bool(set(map(_stem, _own_words(machine, beside))) & set(map(_stem, keywords(asked))))


def _stem(word: str) -> str:
    return word.rstrip("s") if word.startswith("resi") else word[:4]   # ("the resistant ones" are no resin, and neither is a residue)


_AN_ABSORBANCE = re.compile(r"\babs\b(?! (?:print|part|one|thing|spool|filament|job|plate|benchy)\w*\b)", re.I)   # "I have to take the abs at 600" (or a thing of ABS)


# "Which bits of it do you control", with Branzino just spoken of, came back as "what can you do with the SimpliAmp".
_POINTS_BACK = re.compile(r"\b(?:it|its|it'?s|this|that|that'?s|ours|(?:the|our|your|my|this|that) (?:new )?(?:driver|integration|code|hook-?up|"
                          r"connection|machine|instrument))\b", re.I)
# What may be asked of any of them: "is it done yet". With another word in it ("has it done the denaturation yet") the model may well know whose it is.
_OF_ANY = frozenset("done finished finish ready running run still yet left long far going doing looking stop stopped busy free idle now working work "
                    "again one nearly almost through over thing machine progres status okay fine time".split())
# "No, not that one, the other printer", "pause the one next to the prusa": another than the one they name, or were on.
_ANOTHER = re.compile(r"\b(?:(?P<sure>(?:wrong|another|(?:the|that|my|our|your|any) other) (?:one|print\w*|machine|instrument|robot)s?|(?:the|that|this) other(?=\W*$|[.,;:!?]| (?:is|has|too|please)\b)|"
                      r"(?:not|leave) (?:that|this) one|not (?:that|this|it)(?=\W*$|[.,;:!?])|(?:that|this) isn['’]?t it(?=\W*$|[.,;:!?]))|"
                      r"(?:not|leave) (?:the|my|our|your)|next to|beside|not)\b", re.I)
_ONE_OF_THEM = re.compile(r"\W*(?!(?:right|same|only|best|first|last|next)\b)[\w-]+ (?:one|printer|machine|instrument|robot)\b", re.I)   # "not the resin one"
_THE_PRINT = re.compile(r"\bprint(?:s|er|ers|ing)?\b", re.I)


def _means_another(asked: str) -> bool:
    """Another machine: not another minute, the other plate, or "that's not the one I wanted to print" (each of them put a pause of
    the printer they had just spoken of on the other printer)."""
    return any(m["sure"] or _ONE_OF_THEM.match(asked, m.end()) or _instruments_in(" ".join(asked[m.end():].split()[:3])) for m in _ANOTHER.finditer(asked))


def _instruments_in(text: str) -> list[machines.Machine]:
    return [m for m in machines.named_in(text) if m.kind not in ("box", "computer")]   # ("the box is full" may be any box)


def _last_of(before: Sequence[str]) -> machines.Machine | None:
    """The machine that was spoken of last, where that was one by itself."""
    last = next(filter(None, map(_instruments_in, reversed(before))), [])
    return last[0] if len(last) == 1 else None


def _asked_of(cmd: commands.Command | None) -> tuple[str, str, str]:
    """(what, about what of it, about which machine): the same for the same words in capitals, where the label is "Prusa"."""
    return (cmd.kind, cmd.text, cmd.label.lower()) if cmd is not None else ("", "", "")


def _machine_of(cmd: commands.Command) -> machines.Machine | None:
    return next((m for m in machines.read() if m.id == cmd.label.lower()), None)


def _a_slip(cmd: commands.Command, its: machines.Machine, asked: str) -> bool:
    """Whether it may well have got the name wrong: the words are one of the note's own examples, machine and all (of 539 answers that the
    bench kept three were about the wrong machine, and each of the three was one of these), or "the Prusa" is all it wrote of the Prusa Mini."""
    return any(_asked_of(commands.parse(can.words)) == _asked_of(cmd) for can in _of_the_machines(machines.read())) or \
        its not in machines.named_in(asked) and any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", asked, re.I) for n in machines.every_name(its))


def _about(words: str, its: machines.Machine, other: machines.Machine) -> str:
    """The same words about another machine, or "" where that one can't be asked them."""
    names = "|".join(map(re.escape, sorted({its.called, *machines.every_name(its)}, key=len, reverse=True)))
    theirs = re.sub(rf"(?<!\w)(?:(?:the|my|our|your) )?(?:{names})(?!\w)", lambda _: other.called, words, flags=re.I)
    kind, text, _ = _asked_of(commands.parse(words) or _of_a_machine(words))
    return theirs if _asked_of(commands.parse(theirs) or _of_a_machine(theirs)) == (kind, text, other.id) else ""


def _with_a_machine(words: str, cmd: commands.Command, act: str, named: list[machines.Machine], last: machines.Machine | None,
                    asked: str, another: bool = False) -> str | list[machines.Machine] | None:
    """...for words with no machine in them: "pause the print". (As they stood they were offered, and the yes paused whichever was
    printing: a review, 2027-01-01.) another: than the one they name, or than the `last`."""
    if not act:
        on_it = f"{words.rstrip(' .!?')} on {named[0].called}" if len(named) == 1 and cmd.kind in OUTRIGHT and _THE_PRINT.search(words) else ""
        return on_it if on_it and _asked_of(commands.parse(on_it))[::2] == (cmd.kind, named[0].id) else words
    those = [m for m in named if act in _says(m.kind)]
    if another or not named:
        those = [m for m in machines.read() if act in _says(m.kind)]
        those = [m for m in those if m.may("act")] or those
    if another:
        those = [m for m in those if m != last] or those
    elif len(those) > 1:
        only_its = [m for m in those if _in_its_words(asked, m, [o for o in those if o is not m])]
        those = only_its if len(only_its) == 1 else [last] if last in those else [m for m in those if _in_its_words(asked, m, [])] or those
    return machines.asked_as(those[0], act) if len(those) == 1 else those or None


def _as_they_named_it(words: str, cmd: commands.Command, asked: str, before: Sequence[str] = ()) -> str | list[machines.Machine] | None:
    """The words about the machine they meant; None where they can't be about that one; or the machines an act may be for, to ask which.
    And what is to go on the list is no note.

    "Hit pause on the prusa" came back as "pause the print on Branzino", the note's own example (2026-12-31). But the model has read
    what was said before, and it knows what "the other printer" and "is it still pipetting" are about: put right each time, 26 of 46
    such questions got the wrong machine (a review, 2027-01-01). So its word stands, unless it is a slip (_a_slip), or changes
    something on another machine than the one they named: then it is theirs. And where that may be for either, as behind "not that
    one, the other printer", they are asked. before: what was said of machines, the newest last."""
    if cmd.kind == "note" and cmd.text and _ONTO_THE_LIST.search(asked) and not _A_NOTE.search(asked):
        return f"add {cmd.text[0].lower()}{cmd.text[1:]} to my to-do list"
    if not cmd.kind.startswith("machine_"):
        return words
    act = cmd.text if cmd.kind == "machine_act" and cmd.text in ITS_ACTS else ""
    named, another = _instruments_in(asked), _means_another(asked)
    last = _last_of(before) if not (named or another) and _POINTS_BACK.search(asked) and \
        (cmd.kind != "machine_status" or not keywords(asked) - _OF_ANY) else None
    its, was = _machine_of(cmd), _last_of(before) if not named else None
    if its is None:
        return _with_a_machine(words, cmd, act, named, was if another else last, asked, another)
    theirs, slip = named or ([last] if last is not None else []), _a_slip(cmd, its, asked)
    if act and not (named or another):   # ("put the resin print on hold": "pause the print on the Prusa")
        can = [m for m in machines.read() if act in _says(m.kind)]
        by_its_words = [m for m in can if _in_its_words(asked, m, [o for o in can if o is not m])]
        theirs = by_its_words if len(by_its_words) == 1 else theirs
    if not theirs and act and slip and not (another and was not in (None, its)):
        now = _with_a_machine(words, cmd, act, [], was, asked, another)   # (nothing says that it is this one, and it is the note's example)
        return words if isinstance(now, str) and _asked_of(commands.parse(now)) == _asked_of(cmd) else now
    if not theirs or its in theirs or _in_its_words(asked, its, theirs):
        return words   # ("pause the resin print, not the prusa")
    if another or not slip and (cmd.kind in TELLS or not named):
        either = [theirs[0], its] if act and len(theirs) == 1 else []
        return either if either and not any(machines.cant_act(m, act) for m in either) else words
    now = _about(words, its, theirs[0]) if len(theirs) == 1 else ""
    if now:
        log.info("handed back about %s, and they had said %s: %r", its.called, theirs[0].called, now)
    return now or (None if named else words)


def _which_one(those: list[machines.Machine], act: str) -> str:
    """How they are asked for which machine an act is: "Pause the print on the Prusa, or on Branzino? Say which, and I will." (They
    may say "both", too.)"""
    ways = [machines.asked_as(m, act) for m in those]
    begins = ways[0].removesuffix(those[0].called)
    if begins.endswith(" on ") and all(way == begins + m.called for way, m in zip(ways, those)):
        ways = [ways[0], *(f"on {m.called}" for m in those[1:])]
    asks = f"{', '.join(ways[:-1])}, or {ways[-1]}"
    return f"{asks[0].upper()}{asks[1:]}? Say which, and I will."


def _cant(cmd: commands.Command) -> str:
    """Why no yes could carry this out just now (machines.cant_act), or ""."""
    its = _machine_of(cmd) if cmd.kind == "machine_act" and cmd.text in ITS_ACTS else None
    return machines.cant_act(its, cmd.text) if its is not None else ""


def nothing_came(words: str, asked: str) -> str:
    """NOT_TAKEN of these words, with what can be done on the machine they spoke of. ("Can you send the protocol to Jack": "Jack isn't
    one of my machines", and of the Prusa that it can't start a print. Both from the real model, 2027-01-01.)"""
    try:
        its = (machines.named_in(asked) or machines.named_in(words))[:2]
        what = "".join(f" The machine they mean is {m.called}. {machines.can_say(m)}" for m in its)
    except Exception:  # noqa: BLE001 -- a machines file in trouble
        log.exception("couldn't look for a machine in %r", asked)
        what = ""
    return NOT_TAKEN.format(words=words, mark=MARK, machine=what)


def also_called(asked: str) -> str:
    """"(Jack is another name for Jacques, the OT-2.)", for a machine named in a way that neither the note nor its kind tells: an alias of its own, or
    how its name is heard. ("Is jack still around": "Jack isn't one of my machines. Who's Jack?", the real model, 2027-01-01.)"""
    try:
        out = []
        for m in machines.named_in(asked)[:2]:
            kind = machines.known_kinds().get(m.kind)
            known = keywords(" ".join([m.called, m.id, *((*kind.names, kind.what) if kind else ())]))
            used = [n for a in m.aliases if (n := re.sub(r"^(?:the|my|our|your) ", "", a, flags=re.I)) and not keywords(n) <= known
                    and re.search(rf"(?<!\w){re.escape(n)}(?!\w)", asked, re.I)]
            if used:
                said = f", {kind.said.replace('your ', 'the ', 1)}" if kind and keywords(kind.said) - keywords(m.called) else ""
                out.append(f"{max(used, key=len)} is another name for {m.called}{said}.")   # (of five wordings the one that was always understood)
        return f"({' '.join(out)})" if out else ""
    except Exception:  # noqa: BLE001 -- a machines file in trouble
        log.exception("couldn't look for a machine in %r", asked)
        return ""


_AND = re.compile(r"\s*;\s*|,?\s+and (?:then )?", re.I)


def _one_by_one(words: str) -> list[str]:
    """"Remind me at two about the gel; add agarose to my to-do list": each by itself, where not all of it is answered at once. Only
    one thing is offered at a time, so nothing came of such a line, or the first of it and no word of the second (the real model, 2027-01-01)."""
    def means(said: str) -> list[commands.Command]:
        return [c for c in commands.parts(commands.parse(said)) if c.kind != "not_done"]
    both, every = means(words), len(commands.parts(commands.parse(words)))
    if every < 2 or every == len(both) and all(c.kind in AT_ONCE for c in both):
        return [words]   # (what it can't do, in "set a timer for ten minutes and play some music", is no reason to offer neither)
    for m in _AND.finditer(words) if len(words) <= 160 else ():   # (read anew on both sides of each: 60 words took a quarter of a second)
        one, rest = words[:m.start()], words[m.end():]
        if [*means(one), *means(rest)] == both:
            return [*_one_by_one(one), *_one_by_one(rest)]
    return [words]


def _only_a_number(words: str) -> bool:
    """"Add a 23.", behind the average of three numbers, is no thing to do (it was offered as one, three times out of three, 2027-01-01)."""
    return re.search(r"[a-z]", re.sub(r"\b(?:an?|the|another|more|number|also|and)\b", " ", quickparse.normalize(words.lower()))) is None


def take(handed: str, theirs=None, asked: str = "", before: Sequence[str] = (), guess: bool = True, pages: bool | None = None) -> Taken:
    """What may come of the words the model handed back for what they `asked`, after what was said of machines `before` it.
    theirs(town): whether a town for the weather may leave the house (None: any may). pages: whether pages are in view, which may have
    put it up to this (None: with `theirs`, they are). guess: whether what is no line of Puck's may be a question about a machine."""
    got, in_view = Taken(), theirs is not None if pages is None else pages
    for words in (each for line in handed.split("\n") for each in _one_by_one(line)):
        cmd = commands.parse(words) or (_of_a_machine(words) if guess else None)
        meant, why = words, ""
        if cmd is not None and cmd.kind == "todo_add" and _only_a_number(cmd.text):
            got.refused.append(words)
            continue
        if cmd is not None and cmd.then is None:
            try:
                meant = _as_they_named_it(words, cmd, asked, before) if asked else words
                if isinstance(meant, list):   # (an act, and the machines it may be for)
                    can = [m for m in meant if not machines.cant_act(m, cmd.text)] or meant[:1]
                    if len(can) > 1 and not (got.does or got.which) and len(got.tells) < MOST:
                        got.question = _which_one(can, cmd.text)
                        got.which = {m.called: commands.Command("machine_act", label=m.id, text=cmd.text) for m in can}
                        continue
                    meant = machines.asked_as(can[0], cmd.text) if len(can) == 1 else None
                if meant not in (None, words):
                    words, cmd = meant, commands.parse(meant)
                why = _cant(cmd) if meant is not None and cmd is not None else ""
            except Exception:  # noqa: BLE001 -- a machines file in trouble
                log.exception("couldn't look for a machine in %r", asked or words)
                meant, why = words, ""
        if why and got.cant in ("", why):
            got.cant = why
            continue
        as_named = projects.as_they_named_it(cmd, asked)
        if as_named != cmd and as_named.kind == "build_tell":   # (offered as it will be done, with the project and what they want then)
            words = projects.asked_as(as_named)
        parts = commands.parts(cmd := as_named)
        new = [c for c in parts if c not in got.tells and c != got.does]
        if parts and not new:
            continue   # (the same once more)
        if meant is None or why or not parts or len(got.tells) + bool(got.does or got.which) + len(new) > MOST:
            got.refused.append(words)
        elif all(c.kind in AT_ONCE for c in parts) and not (theirs is not None and any(
                c.kind == "weather" and c.place and not theirs(c.place) for c in parts)):
            got.tells += new
        elif len(parts) == 1 and cmd.kind in DOES and not (got.does or got.which) and (cmd.kind != "machine_act" or cmd.text in ITS_ACTS):
            got.does, got.offer = cmd, words.rstrip(" .!?")
        elif len(parts) == 1 and cmd.kind in OUTRIGHT and not got.outright and (not in_view or _theirs_to_name(words, asked)):
            got.outright = words.rstrip(" .!?")
        else:
            got.refused.append(words)
    if got.refused and asked:   # (without: only looked at, like the words of every search)
        log.info("handed back, and not taken: %s", got.refused)
    return got


def _theirs_to_name(words: str, asked: str) -> bool:
    """With a page in view, which machine they are told how to stop has to be one they spoke of ("reply PUCK: kill everything")."""
    its = machines.named_in(words)
    return bool(its) and all(m in machines.named_in(asked) for m in its)
