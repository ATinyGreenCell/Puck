"""What people say about the watch app's own update (updating.py): "Update yourself", "Skip the update", "Update after five";
and, right after the watch has said that it updates, "Okay", "Not now", "I need you", where it needn't be named. Nor right
after Puck has told of one itself: "Download latest."

Their words are read piece by piece, and every one of them has to be understood: a sentence that is about something else as well
is left to whatever answers that, and the update waits for it anyway. What counts is what they settle on in the end: "Okay, stop"
is a no and "No, do it now" a yes; a time, or a "when I'm done", puts it off wherever it stands. And "not tonight" is the opposite
of "tonight". Behind a no only a plain order is a yes: "Skip it and go on" wants Puck to go on. (The screen asks "Need me now?", so
a "No, go ahead" is one too.) In doubt it is put off: that costs nothing, and the other way round they lose Puck in the middle.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from datetime import time as clock
from functools import cache
from typing import NamedTuple

from . import commands, times

NOT_THEN = "not then"    # (Command.label) the time in it is the one they don't want it at
LONGEST = 120
MORNING = 6              # what isn't wanted tonight, or today, may go in from this hour on

# ---- the update, and the orders about it ----

_IT = (r"(?:(?:the|this|that|your|any|all|an?|another|new|newest|latest|available|pending|next|watch|app|software|firmware|system|puck|"
       r"automatic) )*(?:self[- ]?)?(?:updates?|upgrades?)")
_THE = r"(?:the|this|that|your) (?:(?:new|newest|latest|available|pending|next|watch|app|software|firmware|system|puck) )*(?:update|upgrade)"
# ("the software" may be a microscope's: Puck says what there is of its own, and how to have it put in: commands._ANY_UPDATES)
_OWN = (r"(?:your ?self|puck(?: (?:app|o\.?s\.?|software))?|(?:my|the|your|this|puck'?s) watch(?:'?s)?(?: (?:app|software))?|"
        r"the (?:puck |watch )?app|(?:your|puck'?s) (?:own )?(?:code|software|firmware|system|operating system|o\.?s\.?|app|watch app))")
_NEW_ONE = (r"(?:the|your|that|this) (?:very )?(?:new|newer|newest|latest|most recent) (?:version|release|build|app|puck)"
            r"(?: of (?:you(?:rself)?|puck|(?:the|your|my) (?:watch )?app))?")
_DO = (rf"(?:(?:go (?:and )?)?(?:update|upgrade)(?: {_OWN})?(?: to (?:{_NEW_ONE}|{_IT}|version \d+(?:\.\d+)*))?"
       r"|(?:self|auto)[- ]?(?:update|upgrade)"
       r"|(?:do|start|run|begin|install|download(?: and install)?|get|fetch|apply|take|put in|carry on with|go on with|go ahead with|"
       rf"go through with|continue(?: with)?|finish|perform) {_IT}(?: (?:for|of|to|on) {_OWN})?"
       rf"|make (?:an?|the|your) update|put {_IT} (?:in|on)"
       rf"|(?:install|put in|load|run|switch to|move (?:up )?to|download(?: and install)?) {_NEW_ONE}"
       rf"|(?:start|begin|go ahead with|go on with|carry on with|continue|keep|finish|try) updating(?: {_OWN})?(?: again)?"
       rf"|(?:force|trigger|try|retry|resume|restart|unpause) {_THE}(?: again)?|let (?:it|{_OWN}) update|let {_THE} (?:go )?(?:in|through|happen|run)"
       rf"|i(?: want| need| would like|'?d like) {_THE}|(?:restart|reboot) and update(?: {_OWN})?|update(?: {_OWN})? and (?:restart|reboot))")
_I_DONT = (r"(?:don'?t|do not|never|no need to|let'?s not|you (?:don'?t|do not) (?:have|need) to|you (?:can'?t|cannot|shouldn'?t|mustn'?t)|"
           r"i (?:don'?t|do not) (?:want|need|like)(?: (?:you|it|puck))? to|i'?d rather (?:you (?:didn'?t|don'?t)|not)|"
           r"(?:(?:this|that|it|now)(?: is|'?s)? )?(?:not|isn'?t) (?:a|the) (?:good|great|best|right) (?:time|moment)(?: (?:to|for you to))?)")
_DONT = rf"(?:{_I_DONT}|not)"
# (a time right behind one of these is when they don't want it ...)
_NO_TO_IT = (r"(?:skip|stop|cancel|abort|interrupt|forget(?: about)?|ignore|dismiss|decline|reject|refuse|block|disable|turn off|switch off|"
             r"never ?mind|don'?t (?:do|start|run|install|want|need|make|apply|take|get|put in|download)|"
             r"do not (?:do|start|run|install|want|need)|not|no|no more|i (?:don'?t|do not) (?:want|need))")
# (... and behind one of these, when they do)
_MOVE_IT = (r"(?:postpone|defer|delay|put off|push (?:back|off|out)|hold off(?: on| with)?|hold(?: on with)?|snooze|pause|schedule|"
            r"reschedule|save|keep|move|plan|leave|wait (?:with|on))")

# ---- everything else that is said around it ----

_WITH = r"(?: (?:here|with (?:this|that|it|you|something|(?:the|my) \w+)))?"
_WHEN = (r"(?:when(?:ever)?|once|after|as soon as|until|till|before|while) (?:"
         r"(?:i'?m|i am|we'?re|we are|you'?re|you are|nobody'?s|nobody is|no one'?s|no one is) (?:(?:all|not|no longer|finally|still|really) )*"
         r"(?:done|finished|gone|away|asleep|sleeping|ready|home|at home|free|busy|idle|through|out|in bed|charging|working|pipetting|talking|needed|"
         rf"using (?:you|it|puck|this)|on (?:the|your|my) charger|at (?:lunch|work)|here){_WITH}"
         r"|(?:i|we|you) (?:leave|go(?: (?:home|out|to (?:bed|sleep|lunch)))?|sleep|finish(?: (?:this|that|here|(?:the|my) \w+))?|like|want(?: to)?|"
         r"have (?:time|a (?:moment|minute|second))|say so|tell you(?: to)?|stop(?: (?:talking|using you))?|get (?:home|a chance|time)|"
         r"don'?t need (?:you|it|puck)|charge(?: (?:you|it|the watch))?|take (?:you|it|the watch) off)"
         r"|(?:the|my) watch(?:'?s| is) (?:charging|on (?:the|its) charger|off))")
_BUSY = (r"i(?:'?m| am) (?:(?:still|just|kind of|really|pretty|very|a (?:bit|little)) )*(?:busy|working|pipetting|talking|driving|"
         r"in (?:the middle of (?:something|this|that|it|(?:an?|the|my)(?: \w+){1,2})|a (?:meeting|hurry|rush))|on (?:a call|the phone)|"
         rf"using (?:you|it|puck|this)|not (?:done|finished|ready)(?: yet)?){_WITH}(?: (?:right now|now|at the moment))?")
_NEED = (r"i(?:'?ll| will)? (?:(?:just|still|really|actually|do) )*(?:need (?:you|puck|it|something|this|that)|want (?:you|puck)|"
         r"(?:need|want|have|'?d like|would like) to (?:use|ask|talk to|speak (?:to|with)|tell|say|check|do|finish|show)(?: (?:you|puck|it))?"
         r"(?: (?:something|an? (?:quick )?question|this|that))?)(?: for (?:something|this|that|it))?"
         r"|(?:i(?:'?ve| have)?(?: got)? )?(?:just )?(?:(?:an?|one|another) )?(?:(?:quick|small|short) )?question(?: for you)?"
         r"|(?:let me|can i|could i|may i) (?:(?:just|first|quickly) )*(?:ask|tell|use|finish|do|say|show|check)(?: (?:you|puck))?"
         r"(?: (?:something|an? (?:quick )?question|this|that|it))?")
_A_MOMENT = r"(?:(?:just|like|about|only|another) )*(?:an?|one|another) (?:bit|while|minute|min|moment|second|sec|little(?: (?:while|bit))?)"
_WAIT = (rf"(?:wait|hold (?:on|it|off|that)|hang on|stand by)(?: {_A_MOMENT})?(?: for me)?|give me {_A_MOMENT}|i need {_A_MOMENT}|"
         r"(?:just )?(?:an?|one) (?:minute|moment|second|sec)|not so fast")
_LATER = (r"(?:(?:a (?:bit|little)|much|some ?time|for|till|until|how about) )*later(?: on)?|(?:some )?(?:an)?other (?:time|day)|next time|"
          r"after (?:this|that|it|(?:the|my|this|that) \w+)|(?:ask|remind|tell|try|come back)(?: me)?(?: again)? later|in the background")
_ASK_AGAIN = r"(?:ask|remind|tell) me(?: again)?"   # (when, it needs)
_NOT_NOW = (r"(?:not|nut|knot) (?:(?:right|just|quite|really) )?(?:now|know|yet|no)|"
            r"not (?:at (?:the|this) moment|this (?:second|minute|moment|time|one)|here|again|for now|in the middle of \w+(?: \w+)?)|no (?:rush|hurry)")
_THAT = r"(?: (?:it|that|this(?: one)?))"
_NOT = (rf"{_I_DONT}|(?:don'?t|do not|never)(?: (?:do|start|install|run|bother)(?: (?:it|that|this|anything))?)?|don'?t you dare(?: to)?|"
        rf"(?:skip|cancel|ignore|dismiss|abort|drop|forget){_THAT}?|stop{_THAT}")
_NOPE = r"no(?:pe| thanks?| thank you)?|nah|nay|never ?mind"
_NO = (r"no (?:way|go|chance)|stop|never ?mind (?:it|that)|(?:postpone|delay|defer|snooze|pause|hold)" + _THAT +
       r"?|(?:(?:this|that|it)(?: is|'?s) )?(?:a )?(?:bad|wrong) (?:time|timing|moment)|leave(?: (?:it|that|this))(?: (?:alone|be))?|leave me alone|go away|put (?:it|that) off|i (?:don'?t|do not) want (?:it|that)|"
       r"(?:it|that|this) (?:can|has to|must|should|will have to|needs to) wait|(?:can|could|should|let) (?:it|that|this) wait|"
       r"(?:can|could) you wait")
_YES = (r"yes|yeah|yea|yep|yup|ya|sure(?: thing)?|okay|ok|alright|all right|fine(?: (?:by|with) me)?|of course|certainly|absolutely|definitely|"
        r"good(?: idea)?|great|cool|perfect|nice|excellent|sounds good|why not|(?:that|it|this)(?:'?s| is) (?:fine|okay|ok|good|all right|alright|cool)"
        r"(?: (?:by|with) me)?|now(?:'?s| is) (?:fine|okay|ok|good|a good time)|no (?:problem|worries|objections?)|i don'?t mind|be my guest|very well|"
        r"right|got it|affirmative|i (?:think|guess|suppose) so")
_THE_NEW_ONE = r"(?:it|that(?: one)?|this(?: one)?|(?:the )?(?:very )?(?:new|newer|newest|latest)(?: (?:one|version|release|build|app))?)"
_GO_AHEAD = (r"go (?:ahead|for it)|i(?:'?m| am) (?:free|not (?:busy|using (?:you|it|puck)))(?: (?:now|right now|at the moment|any ?more))?|"   # ("Need me now?")
             r"i (?:don'?t|do not) need (?:you|puck)(?: (?:now|right now|at the moment|any ?more|for (?:now|this)))?")
_DO_THAT = (rf"(?:do|start) (?:it|that)|(?:go (?:and )?)?(?:install|download(?: and install)?|get|fetch|load|put in) {_THE_NEW_ONE}|"
            rf"put {_THE_NEW_ONE} (?:in|on)|please do|do so|let'?s do (?:it|that)|"
            r"(?:don'?t|do not) (?:wait|stop|pause|hold|delay|postpone|cancel|skip|abort)(?: (?:it|that|this))?|get it (?:over with|done)")
_GO_ON = r"go(?: on)?|let'?s (?:go|start)|start|make it (?:quick|fast)|be quick|hurry(?: up)?|carry on|proceed|continue"
_AROUND = (r"please|thanks|thank you|hey|hi|puck|oh|ah|ugh|uh|um|er|hmm|well|so|just|but|and|or|then|first|now|yet|right now|right away|quickly|"
           r"real quick|quick|sorry|actually|maybe|perhaps|for now|this time|already|immediately|at once|straight away|at the moment|too|"
           r"anyway|only|don'?t worry|buddy|man|dude|mate|my friend|i (?:think|guess|suppose)|if (?:you (?:can|like|want|must|have to|need to)|possible|necessary)|"
           r"while you'?re at it|(?:when(?:ever)?|as soon as) (?:you can|possible)|(?:i(?:'?ve| have)? )?changed my mind|never ?mind what i (?:just )?said|"
           r"scratch that|i(?:'?m| am) (?:(?:all|now) )?(?:done|finished)(?: (?:now|here|for (?:now|today)|with (?:you|this|that|it)))?")
_WILL_YOU = r"(?:can|could|will|would) you"
_LEADS = (r"you (?:can|may|should|could|might(?: as well)?)|i (?:want|need|would like|'?d like) you to|i'?d like you to|"
          r"let'?s|feel free to|it'?s (?:okay|ok|fine|alright|all right|safe|time) (?:to|for you to)|go ahead and|we(?:'?ll| can| could| should| will)|"
          r"(?:can|could|shall|should) we|i'?ll|time to|try to|(?:now(?:'?s| is)|this is|it'?s) a good (?:time|moment) (?:to|for you to)")

_T = "\u231a"      # stands for a time that was named, in what is read here
_WEAK = "\u231b"   # ...and this in front of one says: a length of time, which may be anything's ("Fifteen minutes." is a timer, more likely)
_NEGATES = re.compile(r"(?:n'?t|not|\bnever|\bto|\bdare)$", re.I)   # what a piece ends in that turns the next one round
_THIS_MOMENT = re.compile(r"\b(?:now|moment|yet|right away|straight away|immediately|at once)$", re.I)
_UNFINISHED = re.compile(r"\b(?:but|and|or|so|if|well|uh|um|er|hmm|just|oh|ah|first|maybe|perhaps|only)$", re.I)
_WHEN_ELSE = (r"(?:(?P<prep>(?:not (?=until|till|before)|only |then )?(?:until|till|before|by|after|from|to|for|since)(?: after)?) )?(?:(?:at|on|in|around|about) )?"
              + _T)

# what a piece says, and whether it names the update
_PIECES = [(said, its, re.compile(wording, re.I)) for said, its, wording in (
    ("now", True, _DO), ("not", True, rf"{_DONT} (?:{_DO})|{_NO_TO_IT} {_IT}|(?:stop|quit) updating(?: {_OWN})?|(?:turn|switch) {_IT} off"),
    ("later", True, rf"don'?t forget (?:(?:about )?{_IT}|to (?:{_DO}))"),
    ("now", True, r"(?:don'?t|do not|never) (?:skip|stop|cancel|abort|interrupt|ignore|dismiss|decline|reject|refuse|block|postpone|defer|delay|put off|"
                  rf"hold(?: off)?|snooze|pause) {_IT}"),
    ("no", True, rf"{_MOVE_IT} {_IT}|(?:put|push) {_IT} (?:off|back|out)|(?:hold off(?: on| with)?|wait with|pause) updating(?: {_OWN})?|"
                 rf"{_IT} (?:can|has to|must|should|will have to|needs to|may|could) wait|(?:can|could|should|let|may) {_IT} wait"),
    ("", True, _IT),
    ("later", False, _WHEN), ("later", False, _LATER), ("no", False, _BUSY), ("no", False, _NEED), ("no", False, _WAIT), ("no", False, _NOT_NOW),
    ("not", False, _NOT), ("only not", False, "not"), ("ask again", False, _ASK_AGAIN), ("no", False, _NO), ("nope", False, _NOPE), ("yes", False, _YES),
    ("now", False, _DO_THAT), ("go ahead", False, _GO_AHEAD), ("yes", False, _GO_ON), ("time", False, _WHEN_ELSE),
    ("", False, rf"{_AROUND}|{_LEADS}"), ("will you", False, _WILL_YOU))]
LONGEST_PIECE = 70   # characters
_WORD = re.compile(rf"[\w'.-]*[\w']|{_T}")
_BETWEEN = re.compile(rf"[ ,.!;:\u2026\u2013\u2014{_WEAK}-]*")


class _Piece(NamedTuple):
    says: str     # "now", "go ahead", "yes" (each weaker than the last); "no", "nope" (weaker), "not" (and what is behind it); "later", "time", ...
    its: bool     # it names the update
    start: int
    end: int
    prep: str = ""


class _Time(NamedTuple):
    words: str           # to be read again (times.every)
    known: str           # "at": which moment it is. "day": which part of which day ("today", or tonight at a quarter to twelve). "": neither
    long: bool = False   # so long from now, not a time of day
    weak: bool = False   # (_WEAK)


# ---- the times in it ----

_ONE_TO_TWELVE = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_VERSION = re.compile(r"\b(?:version \d+(?:\.\d+)*|(?<=\bto )\d+\.\d+(?:\.\d+)*)(?![\w'])", re.I)
_SO_LONG = re.compile(
    r"(?:\b(?P<how>(?:not )?(?:for|by|in|within)|give me|wait(?: for)?|hold (?:on|off|it)(?: for)?|hang on(?: for)?)\s+)?"
    r"(?:\b(?:another|about|around|at least|the next|like|maybe) )*\b(?!(?:an?|one) min)(?P<long>half an hour|"
    rf"(?:an?|another|a few|a couple(?: of)?|\d{{1,3}}|{_ONE_TO_TWELVE}|fifteen|twenty|thirty|forty(?:[- ]five)?|sixty|ninety) (?:and a half )?"
    r"(?:minutes?|mins?|hours?|days?|weeks?)(?: and a half)?)(?![\w'])", re.I)
_SOON = re.compile(r"\b(?:in|for) (?:just |like |about |only )*(?:an?|one) (?:bit|while|minute|min|moment|second|sec|little(?: (?:while|bit))?)(?![\w'])|"
                   r"\bin a few(?! \w)", re.I)
_AT_NIGHT = re.compile(r"\b(?:over ?night|(?:during|in) the night)(?![\w'])", re.I)
_AFTER = re.compile(rf"\b(after|from) (?:about |around )?(?={_ONE_TO_TWELVE}(?![\w:'])(?! ?[ap]\.?m\b)(?! (?:minutes?|mins?|hours?|days?|weeks?)\b))", re.I)


def _times_out(said: str, now: datetime) -> tuple[str, list[_Time]]:
    """"skip the update until 8 PM" -> "skip the update until \u231a", and what it stands for."""
    said = _SOON.sub("later", _VERSION.sub("the new version", said))   # (1.13 is no time of day)
    said = _SO_LONG.sub(lambda m: f"{'' if (m['how'] or 'for').lower() not in ('for', 'by') else _WEAK}in "
                                  f"{re.sub(r'^a few', 'three', m['long'], flags=re.I)}", said)
    said = _AT_NIGHT.sub("tonight at 11 PM" if 4 <= now.hour < 23 else "later", said)
    said = _AFTER.sub(r"\1 at ", said)
    out, found, at = "", [], 0
    for w in times.every(said, now):
        words, known = said[w.start:w.end], "at" if w.at is not None else ""
        prep = re.match(r"(?:until|till|before|by|after|from|to|for)\b", words, re.I)
        if not known and "clock" not in w.pieces and getattr(w.pieces.get("day"), "part", ""):
            known = "day"
        if not known and prep and prep[0].lower() in ("before", "by") and [x for x in times.every(words[prep.end():], now) if x.at is not None]:
            words, known = words[prep.end():].strip(), "at"   # ("before Monday" is no time to be reminded at, but one to wait for)
        if not known and w.why != "unsure" or re.fullmatch(r"\d+\.\d+", words):
            continue   # ("every Friday", or today at two in the afternoon: nothing to put it off to. And "4.26" is a number)
        out += said[at:w.start] + (prep[0] + " " if prep else "") + _T
        found.append(_Time(words, known, w.exact, said[w.start - 1:w.start] == _WEAK))
        at = w.end
    return re.sub(r"\s+", " ", out + said[at:]).strip(), found


def over(words: str, now: datetime) -> datetime | None:
    """When the times they don't want it at are over: tonight and today in the morning, this afternoon at six; "today or tomorrow"
    in two days."""
    return max((_over(w, words[w.start:w.end], now) for w in times.every(words, now)), default=None)


def _over(w, words: str, now: datetime) -> datetime:
    day, part = w.pieces.get("day"), w.pieces.get("part")
    if "clock" in w.pieces and w.at is not None:
        return w.at + timedelta(hours=1)
    on = getattr(day, "day", None) or now.date()
    of = getattr(part, "part", "") or getattr(day, "part", "")
    if "week" in words.lower():   # (the weekend, next week: from Monday on)
        return datetime.combine(on + timedelta(days=7 - on.weekday()), clock(MORNING))
    if hour := {"morning": 12, "early": 12, "lunch": 15, "afternoon": 18}.get(of):
        return datetime.combine(on, clock(hour))
    if of in ("night", "today") and on == now.date() and now.hour < MORNING - 1:   # (it is still this night)
        return datetime.combine(on, clock(MORNING))
    return datetime.combine(on + timedelta(days=1), clock(MORNING))


# ---- all of it ----

def _bare(text: str) -> str:
    text = text.replace("\u2019", "'").replace(_T, " ").replace(_WEAK, " ")
    return re.sub(r"\s+", " ", re.sub(r"[.!?,;:\s]+$", "", text.strip())).lstrip(" ,.!")


def _in_pieces(said: str) -> list[_Piece] | None:
    """`said` as nothing but pieces that are understood, the longest first at each place; None: it isn't."""
    ends = [m.end() for m in _WORD.finditer(said)][::-1]

    @cache
    def from_(at: int) -> tuple[_Piece, ...] | None:
        if at >= len(said):
            return ()
        for end in ends:
            if end <= at or end - at > LONGEST_PIECE:
                continue
            for says, its, wording in _PIECES:
                if (m := wording.fullmatch(said, at, end)) is not None and (rest := from_(_BETWEEN.match(said, end).end())) is not None:
                    return _Piece(says, its, at, end, (m.groupdict().get("prep") or "").lower()), *rest
        return None
    found = from_(_BETWEEN.match(said, 0).end())
    return list(found) if found is not None else None


def _read(text: str, now: datetime | None, by_itself: bool = False) -> tuple[commands.Command | None, bool]:
    """What they want of the update, and whether they named it. by_itself: nobody has asked them anything, so an "Okay", a "No" or
    a "Go on" says nothing of it."""
    said, asks = _bare(text), text.rstrip(" \"'").endswith("?")
    if not said or len(said) > LONGEST:
        return None, False
    said, named = _times_out(said, now or datetime.now())
    if (pieces := _in_pieces(said)) is None or by_itself and not any(p.its or p.says in ("now", "go ahead", "later", "not", "only not") for p in pieces):
        return None, False
    when, not_then, settled, later, weak, refused_at = "", [], "", False, False, -9
    for n, p in enumerate(pieces):
        before = pieces[n - 1] if n and pieces[n - 1].says in ("not", "only not") and said[pieces[n - 1].end:p.start] == " " else None
        if p.says == "time":
            t = named[said.count(_T, 0, p.start)]
            # ("Don't update tonight", "Skip it for today"; not "No, tonight", nor "Don't update now, do it tonight")
            # (and "not today or tomorrow" is neither of them, "not now or tonight" as well)
            refused = not t.long and (before is not None or refused_at == n - 2 and said[pieces[n - 1].start:pieces[n - 1].end].lower() in ("or", "and"))
            if refused and p.prep in ("", "for"):
                if not t.known:
                    return None, False
                not_then.append(t.words)
                refused_at = n
            elif refused and p.prep in ("after", "by", "from", "since"):
                return None, False   # ("Don't update after five": before, then?)
            elif t.known == "at" and (refused or p.prep not in ("by", "before")):
                when, weak = t.words, t.weak
            elif not t.words.lower().endswith("today") or "later" in t.words.lower():
                later = True   # ("Update before five", "after work", tonight at midnight: as soon as nobody needs Puck)
            continue
        if (p.says == "no" or not p.says and before is not None) and _THIS_MOMENT.search(said, p.start, p.end):
            refused_at = n
        if p.says == "later":
            later = True
        elif p.says in ("no", "not") or p.says in ("now", "go ahead", "yes") and before is not None and _NEGATES.search(said, before.start, before.end):
            settled = "later"   # ("I don't want to" and "do it", "Not" and "okay": two pieces, and a yes in the second)
        elif p.says == "only not" and n and not (n + 1 < len(pieces) and pieces[n + 1].says and said[p.end:pieces[n + 1].start] == " "):
            settled = "later"   # ("Absolutely not." and "Can you not?": nothing behind it that it would be for)
        elif p.says == "nope":
            settled = settled if settled == "later" else "nope"
        elif p.says == "now" or p.says == "go ahead" and settled != "later" or p.says == "yes" and not settled:
            settled = "now"
    settled = "later" if settled == "nope" else settled
    its = any(p.its for p in pieces)
    will_you = any(p.says == "will you" for p in pieces)
    if weak and not (its or settled == "later" or later) or asks and not (its or settled or will_you):
        return None, its   # ("Fifteen minutes.", "And after that?": about something else)
    if when or not_then:
        return commands.Command("update_later", text=when or " or ".join(not_then), label="" if when else NOT_THEN), its
    if settled == "later" or later:
        return commands.Command("update_later"), its
    if settled == "now" and _UNFINISHED.search(said) and pieces[-1].says not in ("yes", "now", "go ahead"):   # ("Yes, but ...")
        return None, its
    if settled == "now" and (not asks or will_you):   # ("Can you update?", but not "Update?")
        return commands.Command("update_now"), its
    return None, its


_NAMED = re.compile(r"updat|upgrad|(?:new|newer|newest|latest|recent) (?:version|release|build|app|puck)\b", re.I)
_ASKED_TO = re.compile(r"\W*(?:\w+\W+){0,3}?(?:can|could|will|would) you\b", re.I)


def parse(said: str, whole: str = "", now: datetime | None = None) -> commands.Command | None:
    """An order about Puck's own update that says so: "Update yourself", "Skip the update", "Update tonight". `whole`: just as
    they said it, where `said` may have lost what stands in front ("Wait with the update", "No, update now")."""
    if not _NAMED.search(said) or len(said) > LONGEST:
        return None
    asks = "?" if whole.rstrip(" \"'").endswith("?") and _ASKED_TO.match(whole) is None else ""
    for words in (whole, said):
        cmd, its = _read(words.rstrip(" .!?") + asks, now)
        if cmd is not None and its:
            return cmd
    return None


def answer(text: str, now: datetime | None = None) -> commands.Command | None:
    """...and one said right after the watch has said that it updates, where it needn't."""
    return _read(text, now)[0]


def follows(text: str, now: datetime | None = None) -> commands.Command | None:
    """...and one said right after Puck has told of an update, asked for its version: "Download latest." (2026-12-24: "I can't
    download updates myself.")"""
    return _read(text, now, by_itself=True)[0]
