"""Is this a whole sentence, or does it go on into the "stop" behind it?

"What's 20 times 30 stop Jacques": said in one breath, and the recognizer writes no comma where it heard none. Of ninety ordinary sentences with a stop
run on behind them 72 did nothing (2027-01-01). What tells them from "does the door sensor stop the Prusa", "the alarms in the lid stop Jacques" and
"I saw the alarm stop him" is that these are short of something without it: a helping verb waits for its verb, a subject for one of its own, and "I saw
the alarm" for what it did. So they are read from left to right, with every sentence inside another ("what time | it is", "the gel | you asked about"),
and it is seen whether one still waits at the end.

Where there is no verb at all ("the door sensor in the lid") nobody can tell, and it is no stop, as before. This is only asked where the stop is by name
and the very last thing that was said (stop_words.apart).
"""

from __future__ import annotations

import re

WHOLE, WAITS, BROKEN_OFF, NO_VERB = "whole", "waits", "broken off", ""


def _words(s: str) -> frozenset[str]:
    return frozenset(s.split())


_HELPS = _words("can could will would shall should may might must do does did")
_IS = _words("is are am was were")
_HAS = _words("have has had")
_US = _words("i we you he she they")
_WHO = _US | _words("it this that these those there who anyone anybody someone somebody everyone everybody nobody everything something nothing")
_WHOM = _words("me us him her them it you")
_POINTS = _words("this that these those")
_THE = _words("the a an my our your his her its their this that these those some any every each another no all both half most many few several more")
_WHERE = _words("by in at on for with from of to into onto over under about near behind between through during without within per via like beside besides despite except off up down out than")
_BY_THE_WAY = _words("just really also already still only never always finally almost even probably actually now then not all both ever usually often sometimes currently simply please maybe "
                     "definitely certainly kind sort of been being")
# A sentence inside the sentence begins: "what time | it is", "the alarms | that are in the lid". Those that ask have their subject behind something else
_BEGINS_ONE = _words("that which who whoever whose whom what whatever how why when where whether if because since unless until till while before after once as than cause")
_ASKS = _words("what how which whose when where why")
_WHICH = _words("that which who whoever what whatever")
_ALSO_A_TIME = _words("before after since until till than as once")   # ("after glycolysis": no sentence)
# ...and with no word for it behind these: "I think | power cuts", "make sure | the alarms"
_THINKS = _words("think thinks thought guess guessed know knows knew hope hopes believe believes suspect assume assumed figure figured bet wish says said heard read reads found learned swear "
                 "doubt suppose understand remember mean means meant noticed sure certain afraid realize realized imagine claim claims knowing thinking hoping guessing assuming believing")
# What somebody, or something, is then told or seen to do: "I saw | the alarm stop it"
_MAKES = _words("make makes made making let lets letting help helps helped helping watch watched watching see sees saw seen seeing hear hears heard feel felt notice noticed had having bid")
_SEEN = _words("see seen hear heard watch watched")
_MINE = _words("my our your any")
# A verb as it stands behind "does the gel", or begins a request. Those in the second list are a thing as well: "the door switch", "a power cut"
_DOES = _words(
    "add amplify anneal arrive ask autoclave be begin belong bind boil break bring build buy calculate cause cleave clean clear close come compare connect contain convert cook count define "
    "degrade deliver denature derive describe die digest dilute dim dissolve divide do double drive dry eat elute encode enter evaporate exist expire explain explode express fall fill find "
    "finish fit "
    "follow forget form freeze get give go google grow guess halve happen hatch hate have hide hold home include incubate inhibit invent involve keep kill know last learn leave let lie ligate "
    "listen live look lose love "
    "lower make mean meet melt mention mind multiply need open pay pick preheat prepare prime produce pull put raise react read recommend remain remove rename repeat replace replicate reset restart rinse "
    "rotate save say see "
    "seem sell send set shake share shut sing sit skip sleep smell solve speak spell spend stand stay subtract suggest survive take talk taste teach tell thaw throw translate touch treat try turn "
    "type unlock unmute vortex wait wake walk warm wear weigh win wipe worry write")
_ALSO_A_THING = _words(
    "answer call change charge check cool cost cover cut end flash fold grab hand heat help increase list load lock matter measure mix move mute order pass place play plug pour print pump "
    "push reach return round run scale schedule search seal ship show slow sound spin stain start step store sum support switch test transfer update use wash watch work wrap")
# ...and as it stands behind "the gel", and can't be anything else there
_DID = _words("went took gave came ran began broke fell got grew knew froze wrote spoke ate drank drove flew threw wore tore chose sank rang sang swam forgot made looks seems works needs "
              "takes goes comes gets feels means says wants keeps happens contains weighs melts boils dissolves costs becomes belongs expires arrives finished happened looked worked seemed "
              "arrived started ended")
# What comes next belongs to these: "I had to", "how do I", "the last step is", "don't you dare", "he yelled"
_GOES_ON = _HELPS | _US | _IS | _words(
    "to not never and or but so then who which that always usually often sometimes just only also even ever rather better please first next finally dare gonna gotta wanna hafta than except "
    "besides say says said tell tells told yell yells yelled shout shouts shouted scream screams screamed cried call calls called type types typed write writes wrote written read reads press "
    "presses pressed hit hits click clicks clicked tap taps tapped") | _THINKS - _words("found heard") | _MAKES - _words("see heard")
_TOLD = _words("tell tells told ask asks asked")
_GO_NOWHERE = _words("go come fall sleep sit stand arrive belong happen live lie die exist wait walk")
_ABSTRACT = _words("thing trouble problem issue point guess idea rule theory truth fact reason risk danger catch trick news joke saying hope fear worry hunch downside upside advantage result")
_ONLY_ORDERS = _words("tell ask get give take put bring write send show find let")
_TAKES_IT = (_IS | _DOES | _ALSO_A_THING | _words("of in on at to for with from about by like thank love miss told")) - _HELPS   # ("how are you", "repeat that")
_WHOSE = _words("and or thank love tell show give ask let")   # (what is said, or done, to you)
# ...and here nothing can: "can you look up the | stop Jacques"
_THE_WHAT = _words("the a an my our your his its their")
_OF_WHAT = _words("of per between")
# ("Look at step four, stop the robot.", "Look this up: freeze Jacques", "what's the German for stop the printers")
_THE_WORD_FOR = re.compile(r"\b(?:(?:step|number|item|point|line|slide|page) (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)|(?<!is )(?<!was )(?:this|the following)(?: (?:up|down|out|in))?|(?:words?|term|name|sign|code|command|button|key|shortcut|gesture|german|french|spanish|italian|dutch|polish|japanese|chinese|latin) for|"
                           r"(?:named|titled|labell?ed|nicknamed) (?:it|him|her|them|this|(?:the|my|our|a|this|that) \w+)|called (?:it|this)|as in|such as|(?:is|are) there in)$")

_SHORT = (("can't", "can not"), ("won't", "will not"), ("n't", " not"), ("'re", " are"), ("'ve", " have"), ("'ll", " will"), ("'m", " am"), ("'d", " would"), ("'s", " is"))
# ("whats 20 times 30", "dont save it": as some recognizers write it. Not "lets", "its", "well" and "ill", which are words of their own)
_NO_APOSTROPHE = re.compile(r"\b(?:(?P<is>what|how|where|who|when|why|that|there|here)(?=s\b)|(?P<not>do|does|did|ca|wo|is|are|was|were|has|have|had|could|would|should)n(?=t\b)|"
                            r"(?P<am>i)(?=m\b)|(?P<have>i|you|we|they)(?=ve\b)|(?P<are>you|they)(?=re\b))")
_FIRST = re.compile(   # (what stands in front of a sentence, and is no part of it)
    r"(?:(?:so|and|but|ok|okay|well|hey|oh|ah|um|uh|erm|er|uhm|mm|hm|please|puck|now|also|then|sorry|alright|hi|hello|actually|anyway|hmm|great|good|cool|nice|fine|perfect|just|whatever|"
    r"(?P<answers>yes|yeah|yep|sure|no|nope)|right(?! (?:now|after|before))|wait(?! (?:for|until|till)\b)|(?:look|listen)(?! (?:up|at|for|into|in|to)\b)|good (?:morning|afternoon|evening|night)|"
    r"(?:thanks|thank you)(?: (?:puck|so much|very much|a lot|for (?:that|this|the help|your help)))?) )+(?=\S)")
_SAYS_NOTHING = re.compile(r"\b(?:let(?:'?s| me| us) (?:see|think)(?! (?:if|what|how|whether|the|my|your|our|where|when|who|which|this|it|them|some|a|about|for)\b)(?! that (?!would|is|makes|was|should)\w)|by the way|(?<!do )(?<!did )(?<!if )you know|i mean|like i said|for what it's worth|according to (?:the|my|our|his|her) \w+) ")
_ONLY_KIND = re.compile(   # (no sentence, and nothing is missing)
    r"(?:(?:oh|ok|okay|yes|yeah|no|well|great|good|cool|nice|perfect|awesome|wonderful|and|hey|so|all|right|alright|puck|many|very|much|hi|hello|thanks?|thank you|you|a lot|again|whatever|"
    r"(?:good )?(?:morning|afternoon|evening|night)|bye|goodbye|see you(?: (?:later|soon|then|there|around|tomorrow|tonight|(?:on )?(?:mon|tues|wednes|thurs|fri|satur|sun)day))?|never ?mind|"
    r"forget it|got it|sounds good|sorry|cheers|there|for (?:that|this|now|the help|your help)) ?)+")
_N = r"\d[\d.,]*"
_A_SUM = re.compile(rf"(?:{_N}(?: (?:percent|degrees|\w{{1,2}}))?(?: (?:times|plus|minus|x|and|over|of|(?:divided|multiplied) by|to the(?: power of)?) {_N})+|"
                    r"how (?:many|much) [\w ]+ (?:in|per) (?:a|an|one) (?:pound|ounce|cup|pint|quart|gallon|lit(?:er|re)|mile|inch|foot|yard|teaspoon|tablespoon|mole|kilo\w*|gram|ton|dozen))")
_A_CONDITION = re.compile(r"(?:if|whenever|once|after|before|until|till|unless|while|as soon as|as long as|in case|when(?! (?:is|are|was|were|do|does|did|will|can|should|would|could|has|have)\b))\b")
_THEN_ASKS = re.compile(r" (?=(?:what|who|where|how|why|which|can|could|would|do|does|did|is|are)\b)")
_MANY = re.compile(r"[a-z]{2,}[^sui]s|people|students|children|men|women|mice|feet|teeth|two|three|four|five|six")
_NUMBER = r"(?:\d[\d.,]*|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million)"
# (without minutes and hours: "Five minutes, stop Jacques" may be when)
_A_UNIT = (r"(?:(?:milli|micro|nano|pico|kilo|centi)?(?:lit(?:er|re)|gram|met(?:er|re)|mole|amp|volt|watt)s?|(?:milli|micro|nano)?molar|mils?|mls?|uls?|mgs?|ugs?|ngs?|kgs?|g|mm|cm|um|nm|rpm|degrees?|percent|pounds?|"
           r"ounces?|cups?|inch(?:es)?|feet|foot|times|x|drops?|base pairs?|bp|kb|kilobases?|kilos?|units?|dollars?|euros?|cents?)")
# Answers, and what is said of a thing: there is no verb, and nothing in it that could be what stops somebody ("37 degrees", "the one from Tuesday",
# "probably on the second shelf", "what a lovely colour", "how long until lunch", "what about the second buffer")
_ANSWERS = re.compile(
    rf"(?:(?:about|around|roughly|approximately|maybe|probably|like|exactly|only|just|another|nearly|almost|up to|less than|more than|say) )*(?:{_NUMBER}(?: (?:and a half|and|point|to|or))? )+{_A_UNIT}"
    rf"(?: (?:each|celsius|fahrenheit|(?:per|of|a) \w*[^s\W]|long|in total|or so|maybe|i think|please))?|(?:{_NUMBER} ){{2,}}{_NUMBER}|\w*[a-z]\w*\d\w*|\d[\d.,]*|"
    r"(?:the|that|this) (?:\w+ ){0,2}one(?: (?:from|on|in|with|at|under|by|next to|behind) (?:(?:the|my|your|our) )?(?:\w+ ){0,2}\w*[^s\W])?|"
    r"(?:(?:probably|maybe|i think|somewhere|right|still|over|back|just|up|down) )*(?:on|in|at|under|behind|near|next to|inside|by|to)(?: (?:the|my|our|your|this|that))?(?: (?!the\b|my\b|our\b)\w+){0,2} "
    r"(?:shelf|fridge|freezer|drawer|bench|table|box|rack|incubator|cupboard|cabinet|room|lab|door|window|sink|hood|bag|left|right|back|front|top|bottom|middle|corner|floor|desk|kitchen|office|hallway|centrifuge|wall)|"
    r"what an? (?:\w+ ){0,3}\w*[^s\W]|how (?:long|far|old|big|tall|high|deep|hot|cold|warm|heavy|fast|soon|often|late|early|wide|thick|strong|much)\b(?: [\w'-]+)*? [\w'-]*[^s\W]|"
    r"how (?:long|much|many|far) (?:[\w'-]+ ){0,4}(?:until|till|per|for|from|to|away)(?: [\w'-]+)+")
_WHAT_ABOUT = re.compile(r"\b(?:what|how) about (?P<it>(?:[\w'-]+ ?){1,5})$")
_HERE_IT_IS = re.compile(r"\b(?:here|there) (?:(?:it|he|she|that) is|(?:they|we|you) (?:are|go))$|\b(?:think|hope|guess|believe|suppose|say) so$")
# (that end like more than one, and aren't)
_NOT_MANY = _words("thanks always perhaps sometimes besides towards yours ours hers theirs afterwards")
_MORE = re.compile(r"(?:bright|dark|dimm|loud|quiet|bigg|small|larg|fast|slow|high|low|long|short|warm|cool|cold|hott|soft|simpl|thinn|thick)er|bright|dark|loud|quiet|red|green|blue|white|sure|work")


def _read(text: str) -> tuple[list[str], bool]:
    said = " ".join(re.findall(r"[a-z0-9][\w.'-]*", text.lower().replace("’", "'"))).strip(".")
    said = _SAYS_NOTHING.sub("", f"{said} ").strip()
    first = _FIRST.match(said)
    if first is not None:
        said = said[first.end():]
    said = _NO_APOSTROPHE.sub(lambda m: f"{m[0]}'", said)
    for short, full in _SHORT:
        said = re.sub(rf"{short}\b", full, said)
    return said.split(), first is not None and first["answers"] is not None


def _several(words: list[str], n: int) -> bool:
    """Is this more than one of something, which could be what stops a machine? (Not "37 degrees".)"""
    return _MANY.fullmatch(words[n]) is not None and words[n] not in _NOT_MANY and not (re.fullmatch(_A_UNIT, words[n]) and n and re.fullmatch(_NUMBER, words[n - 1]))


def _goes_on(words: list[str]) -> bool:
    """Does it end in a word that the next one belongs to? ("What do I press to safely": that is the "to".)"""
    n = len(words)
    while n > 1 and (words[n - 1].endswith("ly") or words[n - 1] == "last" or words[n - 1] in _BY_THE_WAY - _GOES_ON):
        n -= 1
    last, before, asks = words[n - 1], words[n - 2] if n > 1 else "", any(w in _ASKS or w == "who" for w in words[1:n - 1])
    if last in _WHOM and before in _TOLD or last == "that" and before in _GO_NOWHERE or _THE_WORD_FOR.search(" ".join(words)) is not None:   # ("he told me")
        return True
    if _HERE_IT_IS.search(" ".join(words)) is not None or last in _THINKS and words[0] in _ASKS | {"who"} and words[1:2] and words[1] in _HELPS:   # ("what does that mean")
        return False
    if last in _IS and asks or last in ("first", "next") and before in _IS or last == "do" and any(w in _HELPS for w in words[:n - 1]):   # ("do you know where he is", "what can you do")
        return False
    return last in _GOES_ON and not (last in _WHO and before in _TAKES_IT)


# What a sentence waits for: its subject, or a verb behind that; the verb, which is the very next word ("do I | need"); or one that has to be looked for
# ("does the gel | run"); or nothing any more.
_SUBJECT, _NEXT, _A_VERB, _NOTHING = "subject", "next", "a verb", ""


class _Inside:
    def __init__(self, at: int, asks: bool = False, waits: str = _SUBJECT, maybe: bool = False) -> None:
        self.at, self.asks, self.waits, self.maybe = at, asks, waits, maybe


def _is_done(w: str, before: str, behind: str) -> bool:
    """Is this a verb where one has to come, far behind its helping verb? "Does the Prusa run PLA"; not "does the door switch", "last night"."""
    if before in _THE or before == "power" or w == "last" and behind not in _WHERE | {""}:
        return False
    return w in _DOES or w in _ALSO_A_THING and behind != "" and behind not in _WHERE


def how(text: str) -> str:
    """Is this WHOLE, so that a "stop" behind it is another thing they want? Or does something in it still wait (WAITS), is it BROKEN_OFF where nothing
    can follow but a breath, or has it NO_VERB at all?"""
    if _ONLY_KIND.fullmatch(" ".join(re.findall(r"[\w']+", text.lower()))):
        return WHOLE
    words, answers = _read(text)
    if not words:
        return WAITS
    if words[-1] in _THE_WHAT:
        return BROKEN_OFF if len(words) > 1 else WAITS
    if _A_SUM.fullmatch(" ".join(words)):
        return WHOLE
    if _A_CONDITION.match(" ".join(words)):   # ("If I dilute it one to 50 what's the final concentration": what is asked behind it)
        asked = _THEN_ASKS.split(" ".join(words[3:]), maxsplit=1)
        return how(asked[1]) if len(asked) > 1 else WAITS
    if _goes_on(words):
        return WAITS
    if (m := _WHAT_ABOUT.search(" ".join(words))) is not None and not {*m["it"].split()} & (_HELPS | _IS | _US | _MAKES | _BEGINS_ONE):
        return WHOLE
    if words[0] in _WHERE | {"since"} and len(words) > 2 and words[1] in _ASKS | {"who", "whom"}:   # ("at | what voltage should I run it")
        words = words[1:]
    inside, verbs = [_Inside(0, words[0] in _ASKS)], 0
    for n, w in enumerate(words):
        before, behind, now = words[n - 1] if n else "", words[n + 1] if n + 1 < len(words) else "", inside[-1]
        first, verb, stem = n == now.at, False, re.sub(r"(?<=sh|ch|ss|.x)es$|(?<=[^s])s$", "", w)
        if w in _BY_THE_WAY and now.waits == _NEXT:
            continue
        if n and w in _ASKS and before in ("and", "but", "so", "then", "also"):   # ("flashlight on and | how much time is left")
            inside = [_Inside(n + 1, True)]
            continue
        if before == "and" and w in _ONLY_ORDERS and not verbs and len(inside) == 1:   # ("the side door please and | tell the driver")
            inside = [_Inside(n)]
            now, first = inside[0], True
        several = any(_several(words, k) for k in range(n + 1, len(words)))
        if behind and several and (w in _IS and before in _ABSTRACT and len(inside) == 1 or not now.waits and w == "out" and before in ("turns", "turned")):   # ("the nice thing is | the floor mats")
            now.waits, verbs = _NOTHING, verbs + 1
            inside.append(_Inside(n + 1, maybe=True))
            continue
        if w == "that" and behind and before in _IS | {"be"} and not now.asks and n - 1 != now.at and several:   # ("my guess is that | voltage spikes")
            inside.append(_Inside(n + 1))
            continue
        if not now.waits and (w in _THE and before in ("there", "here", "again", "alone") or before == "then" and "and" not in words[:n] and w in _THE) and _several(words, len(words) - 1):
            inside.append(_Inside(n))   # ("keep your sleeves out of there | the red lasers", "then | the relays")
        if n and w in _BEGINS_ONE and not (w == "that" and (behind == "one" or not behind or before in _TAKES_IT | _HELPS | _WHERE and words[n - 2:n] != ["power", "cut"])) \
                and not (w in _ALSO_A_TIME and n + 2 >= len(words) and not _MANY.fullmatch(words[-1])):
            inside.append(_Inside(n + 1, w in _ASKS))
            continue
        does = w == "do" and now.waits in (_NEXT, _A_VERB) and any(x in _HELPS for x in words[now.at:n]) or \
            w in ("do", "does", "did") and before in ("that", "which", "who") and behind not in ("", "not") and not any(_is_done(x, "", "") for x in words[n + 1:])   # ("what can you | do", "that | does rye bread")
        if w in _HELPS and not does and before != "to" or w in _HAS and now.waits == _SUBJECT and (first or now.asks and behind in _WHO):
            if not now.waits and any(one.waits for one in inside):   # ("the gel | you asked about | will")
                while not inside[-1].waits:
                    inside.pop()
                inside[-1].waits = _NEXT
            elif not now.waits:   # ("... their own rna | do phages do that")
                inside.append(_Inside(n, waits=_A_VERB))
            elif now.waits != _NEXT:
                now.waits = _A_VERB if first or now.asks else _NEXT   # ("does the gel", and "the update will")
            continue
        if n == 1 and w == "not" and before == "do" and behind in _DOES | _ALSO_A_THING:   # ("don't | save it")
            now.waits = _NEXT
            continue
        if now.asks and first and w == "to":   # ("where | to cut")
            now.waits = _NEXT
            continue
        if now.waits == _SUBJECT and w in _WHO and (first or now.asks) or now.waits == _A_VERB and w in _WHO and before in _HELPS | _HAS | {"not"}:
            if w not in _POINTS or behind in _DID or behind.endswith("ed"):   # (not "this gel")
                now.waits = _NEXT
            continue
        if now.waits == _NEXT and w in _US:   # ("only then do | you")
            continue
        if w in _US and (now.waits == _SUBJECT or not now.waits and before not in _WHERE | _IS | _HAS | _WHOSE and not (behind == "" and before in _TAKES_IT)):
            if now.maybe and now.waits and behind in _IS and not (words[n + 2:n + 3] or [""])[0].endswith("ing"):
                inside.pop()   # ("I found the cuvettes they were behind the centrifuge")
            inside.append(_Inside(n, waits=_NEXT))   # ("the alarms | I was testing")
            continue
        if now.waits == _NEXT and w in _WHERE | _THE:   # ("something about the plates")
            now.waits = _SUBJECT
        elif now.waits == _A_VERB and w in _IS:   # ("will tonight's power cut")
            continue
        elif now.waits == _NEXT or w in _IS or w in _HAS and now.waits:
            verb = True
        elif now.waits == _A_VERB:
            verb = does or _is_done(w, before, behind)
        elif now.waits == _SUBJECT and not first:
            verb = w in _DID or before in _ASKS and w.endswith("ed") or stem != w and before not in _THE and not _MANY.fullmatch(before) and _is_done(stem, before, behind) or \
                _is_done(w, before, behind) and behind != "" and (_MANY.fullmatch(before) is not None or n == 1 and len(inside) == 1 and before not in _THE | _WHERE | _ASKS)
            # ("when the bakery | closes", "the bands | look really sharp", "Marta | come in")
        elif does:
            verb = True
        elif now.waits == _SUBJECT and len(inside) > 1:   # ("the power cut that | made", "who | sells filter tips"; not "why | updates")
            verb = before in _WHICH and (w in _DID | _MAKES | _THINKS or w.endswith("ed") or _is_done(w, "", behind) or _is_done(stem, "", behind))
        elif now.waits == _SUBJECT:   # ("convert 5 psi", "preheat the thermocycler")
            verb = bool(behind) and w not in _THE | _WHERE | _BEGINS_ONE | {"step"} and not _MANY.fullmatch(w) and (w in _DOES | _ALSO_A_THING or behind in _THE | _WHOM)
        if verb:
            verbs += 1
            while len(inside) > 1 and not inside[-1].waits:   # ("the gel | you asked about | is done": back to the one that still waits)
                inside.pop()
            inside[-1].waits = _NOTHING
        # what is thought, or seen to happen, comes with no word for it ("read my notes" and "have you seen my coat" are none, nor is "I found it")
        if behind and (first or before not in _THE) and not (verb and n == 0 and w in _THINKS) and (
                w in _THINKS and behind not in _BEGINS_ONE | _WHERE and not (behind in _WHOM | _POINTS and (n + 2 == len(words) or words[n + 2] in _WHERE)) and
                not (behind == "so" or behind[0].isdigit() and not _several(words, len(words) - 1)) or
                w in _MAKES and not (w in _SEEN and behind in _MINE) and not (w in ("make", "made") and _MORE.fullmatch(words[-1])) and
                (behind in _THE | _WHOM and not (w[:3] in ("mak", "mad") and behind in ("a", "an", "any", "some", "no")) or n + 2 == len(words) and w not in ("make", "see", "feel") and behind not in _BEGINS_ONE | _BY_THE_WAY)):   # ("I saw Dana")
            inside.append(_Inside(n + 1, maybe=True))
        elif w in ("and", "or", "but") and not inside[-1].waits and behind and "between" not in words[:n] and not (n + 2 == len(words) and _several(words, n - 1)) and \
                (_several(words, len(words) - 1) or words[-2:] == ["of", "them"]) and (not behind[0].isdigit() or words[n + 2:n + 3] == ["of"]):   # (nor "leeks and potatoes")
            k = next((k for k in range(n + 1, len(words)) if words[k] not in _BY_THE_WAY), n + 1)
            if words[k] not in _DOES | _ALSO_A_THING or k + 1 == len(words):   # (not "and also turn on the lights")
                inside.append(_Inside(n + 1))   # ("the gel is done and | the alarms")
    if verbs or inside[0].waits != _SUBJECT or len(inside) > 1:
        return WAITS if any(one.waits for one in inside) else WHOLE
    if words[-1] in _OF_WHAT and len(words) > 1:
        return BROKEN_OFF
    return WHOLE if answers and words[0] in _THE and not _MANY.fullmatch(words[-1]) or _ANSWERS.fullmatch(" ".join(words)) else NO_VERB   # ("No, the other drawer")
