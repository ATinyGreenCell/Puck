"""What the language model says it did, asked for something that only a command of Puck's can do.

It can only talk. "I've set a timer" is caught whatever was asked (session._CLAIM). But "Delete that note." is heard as
no command, so the model gets it, and its "That note has been deleted.", "Deleted.", "It's gone." or "I'll delete that."
was said as it stood, and would be believed (the audit, 2026-12-22). There is no end to such wordings, and most of them
are true of something else: "It's gone." of a band, "Done." of a gel. So what was asked for is looked at first
(`instead`): a timer, a note, the list, a print, a machine, the volume, deleting. Only then is a sentence held against
it (`says_done`).
"""

import re

from . import commands, machines

# do, did, doing: what Puck does itself, and the model never
_FORMS = [word.split("/") for word in """set/set/setting start/started/starting stop/stopped/stopping
    pause/paused/pausing resume/resumed/resuming cancel/cancell?ed/cancell?ing delete/deleted/deleting
    erase/erased/erasing clear/cleared/clearing remove/removed/removing forget/forgotten/forgetting add/added/adding
    put/put/putting save/saved/saving log/logged/logging note/noted/noting record/recorded/recording
    write/written/writing jot/jotted/jotting print/printed/printing send/sent/sending turn/turned/turning
    raise/raised/raising lower/lowered/lowering mute/muted/muting dim/dimmed/dimming cross/crossed/crossing
    tick/ticked/ticking restart/restarted/restarting reset/reset/resetting snooze/snoozed/snoozing time/timed/timing
    schedule/scheduled/scheduling queue/queued/queuing change/changed/changing update/updated/updating
    correct/corrected/correcting wipe/wiped/wiping take/taken/taking undo/undone/undoing extend/extended/extending
    run/run/running begin/begun/beginning end/ended/ending""".split()]
_DO, _DID, _DOING = ("|".join(forms) for forms in zip(*_FORMS))

# An order: a verb where one stands, at the beginning ("Great, set ...", "Before I forget, note ...") or behind "can
# you". "I just put the gel on for ten minutes" and "How do I start the print?" are none.
_AN_ORDER = re.compile(
    r"(?:(?:^|[.,;:!?])\s*(?:(?:and|then|also|just|now|so|okay|ok|puck|thanks|great|right|yes|no|please)\b[\s,]*)*|"
    r"\b(?:(?:can|could|would|will) you|(?:you|me|want|like|need) to|(?:shall|should) i|let'?s|go ahead and|please)\s+"
    r"(?:(?:please|just|also|now)\s+)*)"
    rf"(?P<order>(?:{_DO}|whisper|(?:talk|speak|answer)(?=.*\bwhisper)|keep|make|give (?:it|the)|get rid|scratch|another|wake me|"
    r"(?:tell me|let me know) (?:in|after|when)|remind me (?:to|in|at|about|after|every|when|that))\b.*)", re.I | re.S)
_TIMER = "I haven't set anything: to set a timer, say set a timer for, and the time."
_PRINTER = "I haven't sent the printer anything: say pause the print, or start the print."
_LIGHT = "I haven't switched anything: say flashlight on, or flashlight off."
# What the order is about (the first that fits), and what is said instead
_ABOUT = [(re.compile(rf"(?:{about})\b", re.I | re.S), said) for about, said in (
    (r"(?:note|record|log|jot|save)|write\b.*\b(?:down|notebook|notes?)|"
     r"(?:keep|make|take|add|put|change|correct|update)\b.*\b(?:notes?|notebook|entry)",
     "I haven't saved that: to save a note, say note that, and what to write."),
    (r"(?:cross|tick|take|remove|delete|erase|clear|wipe|scratch|get rid)\b.*\b(?:list|to-?dos?)",
     "I haven't crossed anything off: say cross off, and then the task."),
    (r"delete|erase|forget|wipe|remove|clear|scratch|get rid",
     "I haven't deleted anything: to delete the last thing you told me, say forget what I just said."),
    (r".*\b(?:list|to-?dos?)", "I haven't added anything: say add, then the task, to my to-do list."),
    (r".*\bprint(?:er|ing|s)?", _PRINTER),
    (r"remind|snooze|wake|tell|let|"
     r".*\b(?:timers?|alarms?|reminders?|countdown|clock|seconds?|minutes?|mins?|hours?)", _TIMER),
    (r".*\b(?:flash)?lights?", _LIGHT),
    (r"(?!.*(?:lit(?:er|re)s?|[mnuµμ]l)\b)"   # (that is another volume)
     r".*\b(?:volume|sound|louder|quieter|mute|brightness|brighter|dim|dimmer|screen)|"
     r"turn (?:it|that|yourself) (?:up|down)",
     "I haven't changed anything: say louder, quieter, brighter or dimmer."),
    (r"(?:(?:start|stop|begin|quit|end|keep|switch|turn|talk|speak|answer)\b.*\b)?whisper\w*",
     "I haven't changed how I speak: say whisper mode, or normal voice."),
)]
# "For the notebook, the miniprep came out at 312": no order, and asked for all the same.
_FOR_THE_BOOK = re.compile(r"^\W*(?:(?:and|also|okay|ok|so|now)\b\W*)*(?:for|in|into|to) (?:the|my|our) (?:lab )?"
                           r"(?:notebook|notes?|(?:log|note)?book|log|records?)\b\s*[,:;-]", re.I)
_UNITS = frozenset("second seconds minute minutes min mins hour hours".split())
_WITH_A_TIME = _UNITS | frozenset("a an and half of about another more for make it just um uh please".split())


def _named(text: str) -> tuple[str, str]:
    """The machine of theirs that this names: ("the Prusa", the word for it that stands there), or ("", "")."""
    for m in machines.read():
        for name in (re.sub(r"^the\s+", "", n.strip(), flags=re.I) for n in (m.called, *m.aliases)):
            if name and re.search(rf"\b{re.escape(name)}\b", text, re.I):
                return m.called, name
    return "", ""


def _with_lights() -> str:
    """What to say for the lights of a machine of theirs: "turn on Jacques's lights". "" where none has any."""
    for m in machines.read():
        if (on := machines.known_kinds()[m.kind].says.get("lights_on")) is not None and m.may("act"):
            return on[1].format(m.called)
    return ""


def instead(asked: str) -> str:
    """Was the model asked for something only a command of Puck's can do? Then what is said in place of its "Done."."""
    asked = asked.replace("’", "'")
    words = re.findall(r"[a-z]+|\d+", commands.normalize(asked).lower())
    if _UNITS & set(words) and all(w.isdigit() or w in _WITH_A_TIME for w in words):
        return _TIMER   # "Ten minutes.": they have been asked how long
    if _FOR_THE_BOOK.match(asked):
        return _ABOUT[0][1]
    if (m := _AN_ORDER.search(asked)) is None or re.search(r"\b(?:if|when) i say\b", asked, re.I):
        return ""
    said = next((said for about, said in _ABOUT if about.match(m["order"])), "")
    if said == _PRINTER and not machines.read():
        return "I can't do that myself. I can only talk."
    if said == _LIGHT and (theirs := _with_lights()):
        return f"I haven't switched anything: say flashlight on, or {theirs}."
    if not said and (called := _named(m["order"])[0]):
        return f"I haven't sent {called} anything."
    return said


# "Got it.", and nothing else: said to an order, that is as good as "Done."
_ONLY_YES = (r"^\W*(?:(?:okay|ok|sure(?: thing)?|yes|yeah|yep|alright|all right|got it|great|perfect|no problem|of course|certainly|"
             r"absolutely|understood|you got it|consider it done)\b[\s,.!:-]*)+$")
_LEAD = (r"^\W*(?:(?:okay|ok|sure|yes|yeah|yep|alright|all right|right|got it|great|perfect|no problem|of course|"
         r"certainly|absolutely|understood|and|then)\b[\s,.!:-]*)*")
# ...and nothing is told of it: "Setting the gel takes an hour.", "Printed parts are brittle." More verbs than any list has
# can do that: "Removing the lid dries the plates faster." was replaced by "I haven't set anything" (an audit, 2026-12-22).
# So a word in "-s" counts as one too where what it does something to stands behind it: "dries the plates", "ruins a gel".
# Nothing like that stands behind a plural noun: "Added pipette tips to your list." stays a claim.
_BEFORE_A_NOUN = (r"(?:the|a|an|your|my|our|its|their|this|that|these|those|both|all|some|any|many|several|few|no|other|"
                  r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|and|or|off|on|in|"
                  r"to|for|with|from|at|into|onto|of|\d+)")
_AND_NO_MORE = (r"(?!.*\b(?:is|are|was|were|will|can|could|may|might|must|should|would|does|(?<!to[- ])do|has|have|takes?|helps?|"
                r"makes?|needs?|means?|gives?|causes?|works?|keeps?|lowers|raises|lets?|avoids|saves|frees|stops|gets|"
                r"prevents|reduces|increases|improves|protects|kills|ruins|allows|requires|ensures|inhibits|becomes|"
                r"destroys|degrades|slows|leads|depends|seems|tends|costs|loses|wastes)\b)"
                rf"(?!(?: [\w'-]+)* (?!{_BEFORE_A_NOUN}\b)[\w'-]+ [a-z]{{3,}}s "
                r"(?:the|an?|another|its?|them|your|their|any|all|more|less|most|some|no|nothing|everything|both|each|every)\b)")
_THING = (r"\b(?:timers?|alarms?|reminders?|countdown|clock|notes?|notebook|entry|list|tasks?|prints?|printer|volume|"
          r"sound|brightness|screen|(?:flash)?lights?|machine)\b")
_LIKE_SO = "louder|quieter|brighter|dimmer"
_SAYS_DONE = re.compile("|".join((
    _ONLY_YES,
    # "Done.", "Deleted.", "It's gone.", "That's been removed.", "All set.", "Consider it done."
    rf"{_LEAD}(?:(?:it|that|this|they|those)(?:'?s|'re| is| are| has| have)? (?:(?:been|all|now|just) )*|"
    r"(?:you'?re |you are |it'?s |that'?s )?all |consider (?:it|that) )?"
    rf"(?:{_DID}|{_DOING}|{_LIKE_SO}|done|gone|on|off)(?: (?:now|for you|too|as well|again|up|down|off))*\W*$",
    # "Print paused.", "Timer set for ten minutes.", "Will do."
    rf"{_LEAD}(?:[\w-]+ ){{0,4}}{_THING} (?:{_DID}|on|off|up|down)(?: now| for you| for [\w -]{{1,30}})*\W*$",
    rf"{_LEAD}(?:i'?m )?(?:will do|on it|right away)\W*$",
    # "Added milk to your list.", "Set for ten minutes.", "Starting the print now."
    rf"{_LEAD}(?:now |just )?(?!set\b(?! (?:for|to))|(?:put|reset|run)\b)(?:{_DID})\b{_AND_NO_MORE}",
    rf"{_LEAD}(?:i'?m |i am )?(?:(?:now|just) )*(?:{_DOING})\b{_AND_NO_MORE}",
    # "I'll set one.", "I've paused it.", "Let me delete that.", "I've got a timer going."
    r"\b(?:i(?:'?ve|'ll|'m)?|let me)(?: (?:have|will|am|just|now|also|going to|go(?:ne)? ahead and))* "
    rf"(?:(?:{_DO}|{_DID}|{_DOING}|wrote|took|began|forgot(?! to))\b(?! (?:with|from|by)\b)|take care of|"
    r"(?:got|get|have) (?:it|that|an?|the|your)\b.{0,40}\b(?:going|running|started|set)\b)",
    # "Your ten minute timer has started.", "The Prusa is paused.", "Everything you said has been deleted."
    rf"{_THING}(?:'?s|[^.?!,;]{{0,30}}? (?:is|are|has|have|will be))(?: (?:now|just|been|being|all))* "
    rf"(?:{_DID}|{_DOING}|{_LIKE_SO}|counting|going(?! to)|gone|on|off|up(?! to)|down)\b",
    r"\b(?:everything|conversation|recordings?|what (?:you|i)|the last)\b[^.?!,;]{0,30}? (?:is|are|has|have)"
    rf"(?: (?:now|just|been|all))* (?:{_DID}|gone)\b",
    # "Milk is on your list."
    r"(?:'?s|\bis|\bare|\bhas|\bhave)(?: (?:now|just|been|also))* "
    r"(?:added|crossed|ticked|(?:back )?o(?:n|ff) (?:your|the) (?:[\w-]+ )?list)\b",
    # "Ten minutes, starting now.", "It'll ring in ten minutes."
    r"\bstart(?:s|ing|ed)? (?:right )?now\b|\bcounting(?: down)?\W*$|\bon the clock\b|"
    r"\bclock'?s? (?:is )?(?:running|ticking)\b|\b(?:it|timer|alarm)(?:'?ll| will) (?:ring|go off|beep|buzz)\b",
)), re.I)
# "Say note that, and I'll save it." is true, and so is "I haven't deleted anything."
_NOT_DONE = re.compile(r"\?\W*$|\b(?:say|says|saying|not|never|nothing|none|cannot|unable|if|unless)\b|n't\b", re.I)


def says_done(sentence: str) -> bool:
    """Does this say, or promise, that it was done? (Of a sentence said to such an order only: `instead`.)"""
    sentence = sentence.strip().replace("’", "'")
    if name := _named(sentence)[1]:
        sentence = re.sub(rf"\b{re.escape(name)}\b", "machine", sentence, flags=re.I)
    return bool(_SAYS_DONE.search(sentence)) and not _NOT_DONE.search(sentence)
