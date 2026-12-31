"""The emergency stop out loud (freeze.py): which sentences are one, and what Puck says to them.

    machine_freeze      "Freeze!", "Emergency stop!", "Stop everything!", "Stop Jacques!", "Stop the print."
    machine_resume      "Resume.", "Let Jacques go on."      asked back: "Is everything clear?"
    machine_kill        "Kill it.", "Cancel the print."      paused at once, and then asked: "End it for good?"
    machine_resume_go, machine_kill_go                       ...and the yes to that

A command's label is the machine's id, several of them ("prusa,branzino"), or "" for all. Its text says which words it
was, where they can mean something else as well (Session._a_stop looks at that):

    "bare"      "Freeze.", "Halt!", "Abort!": also a line of a lab entry, or the beginning of one ("Freeze ... the tubes")
    "print"     "Stop the print.": the ringing timer may be called that
    "run"       "Stop the run.", "Pause the robot.", "Stop the machine!": a step of a protocol being dictated
    "protocol"  "Stop the protocol!": the one that Puck itself reads out, if it is reading one
    "power"     "Cut the power!": Puck can't, and says so
    "off"       "Turn the robot off!": nor that
    "it"        "Stop it!", "Stop, stop, stop!", "Stop both!", "Shut it off!": whatever rings, or whatever Puck itself is in
                the middle of. Freeze and kill are said of tubes like that, and of cells ("Freeze them all.", "Kill it.")
    "said"      said in a longer sentence: "Oh no stop Jacques he's crashing into the rack"
    "still"     "It's still moving!", right after a freeze: once more, and where the real switch is
    "and"       in front of something else that is wanted: "Stop Jacques and help me!"
    "more"      a sentence of its own behind or before something else: "What's the Tm of my primer? Stop everything!"
    "cancel"    "Cancel that.", right after a freeze: the freeze, or the job? (That is asked, and nothing else done)

In doubt it is a stop. One too many costs the word "resume", one too few an arm in a rack. Two that a bench has in it all
day are none: a single "stop" (Puck's own: it ends a conversation, a ringing timer), and "freeze the ...", which is a tube
unless it is one of their machines.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator, Iterable
from dataclasses import replace

from .. import commands
from . import PRINTERS, Machine, _KIND_WORD, _THE_PRINT, _compiled, _names_for
from .kinds import halts_of

FREEZE, RESUME, KILL = "machine_freeze", "machine_resume", "machine_kill"
KINDS = frozenset({FREEZE, RESUME, KILL, "machine_resume_go", "machine_kill_go"})
OFFERED = {FREEZE: "freeze", RESUME: "resume", KILL: "end the job on"}   # (behind "Did you want me to")
LONGEST = 160           # characters: a sentence longer than that is no command (machines.parse)
SAY_WITHIN_S = 1.2      # the machines have this long to answer before it is said how they stand

_NOW = (r"(?: (?:(?:right )?now|right (?:away|there)|(?:right )?this (?:instant|second|minute|moment)|immediately|at once|already|"
        r"quick(?:ly)?|please|puck))*")
_THEM = (r"(?:everything|every (?:single )?(?:machine|robot)|it all|all of (?:it|them|this|that)|them all|both(?: of them| machines)?|them both|"
         r"all (?:two|2|three|3|four|4|five|5)(?: of them| machines)?|"
         r"(?:all (?:of )?)?(?:the |my |our |your |those |these )?(?:machines|robots))")
_BY_NAME = re.compile(r"\b(?:everything|machines?|robots?|emergency|e[- ]?stop|motors?|movements?|motion|moving|jobs|runs|prints)\b|^all,? (?:stop|halt|freeze|pause)")
_PRINTERS = r"(?:(?:both |all (?:of )?|every )?(?:the |my |our |your )?(?:printers|prints)|every printer)"
_STOP = r"(?:stop|halt|freeze|pause)"
_END = r"(?:kill|cancel|abort|end|terminate)"
_WORK = r"(?:run|protocol|print(?: job)?|job|program|movement|motion|arm|head|axes|motors?)"
_FREEZE_ALL = re.compile(rf"{_STOP} {_THEM}{_NOW}|(?:everything|all|{_THEM}),? {_STOP}{_NOW}|hold everything{_NOW}|"
                         rf"(?:e[- ]?stop|emergency (?:stop|halt|freeze|pause|off|shut ?(?:down|off))|(?:stop|halt),? emergency|emergency)(?: {_THEM})?{_NOW}|"
                         rf"(?:hit|press|push|pull|do|use|trigger|activate|make) (?:the |an? |my )?(?:emergency (?:stop|button)|e[- ]?stop)(?: button)?{_NOW}")
# (what is written down of a bench, too: "Turn everything off.", "Stop the motor.")
_SHUT_ALL = re.compile(rf"(?:shut|power) (?:{_THEM}|it|them) (?:down|off){_NOW}|(?:shut|power) (?:down|off) {_THEM}{_NOW}|"
                       rf"(?:turn|switch) {_THEM} off{_NOW}|(?:turn|switch) off {_THEM}{_NOW}|"
                       rf"{_STOP} (?:moving|(?:the |all )?(?:motors?|movements?|motion)){_NOW}")
_MEANT_FOR_MACHINES = re.compile(rf"(?:freeze|emergency stop) {_THEM}{_NOW}|(?:e[- ]?stop|emergency stop){_NOW}")
# (one of them, and which isn't said. Also what is written down of a centrifuge)
_FREEZE_ONE = re.compile(rf"{_STOP} (?:the|my|our) machine{_NOW}|(?:the |my |our )?machine,? (?:stop|halt|freeze){_NOW}|{_STOP} the (?:job|program){_NOW}|"
                         rf"(?:(?:hit|press|push) the )?(?:red button|kill switch|panic button){_NOW}")
# (Puck can't: it freezes them, and says where the power is)
_POWER = re.compile(rf"(?:cut|kill|shut off|turn off|switch off) (?:the |all (?:the )?)?power{_NOW}|(?:turn|switch|shut) the power off{_NOW}|"
                    rf"pull the plug{_NOW}")
# "Freeze!" alone. (Not "freeze it": that is what is done with a lysate.)
_FREEZE_BARE = re.compile(rf"(?:(?:everybody|everyone|i said),? )?(?:freeze|halt|abort)(?:,? (?:freeze|halt|abort|stop|puck|everybody|everyone))*{_NOW}|"
                          r"(?:fire|smoke)(?:,? (?:fire|smoke|help))*")
# "Stop everything but the Prusa!": the others
_ALL_BUT = re.compile(rf"(?P<verb>{_STOP}|{_END}) {_THEM},? (?:but|except(?: for)?|apart from|other than|besides) (?P<those>.+?)(?P<good> for good)?{_NOW}")
_KILL_ALL = re.compile(rf"{_END} {_THEM}(?: for good)?{_NOW}|{_STOP} {_THEM} for good{_NOW}|"
                       rf"{_END} (?:all )?(?:the |my )?(?:jobs|runs|prints){_NOW}")
_KILL_JOB = re.compile(rf"{_END} the (?:job|run)(?: for good)?{_NOW}")
_KILL_BARE = re.compile(rf"(?:kill|abort|end|terminate) (?:it|them|that|this)(?: all)?(?: for good)?{_NOW}|"
                        rf"(?:stop|end|cancel) (?:it|them|that|this)(?: all)? for good{_NOW}")
_CANCEL_BARE = re.compile(rf"cancel (?:it|them|that|this|it all|them all|both(?: of them)?|them both|all of (?:it|them|this|that)){_NOW}")
_ON_ALONE = r"(?:resume|unfreeze|unpause|un-freeze)"
_ON = r"(?:resume|unfreeze|unpause|un-freeze|continue(?: with)?)"   # ("Continue." alone: just after a freeze only, _TAKEN_BACK)
_RESUME_ALL = re.compile(rf"{_ON} {_THEM}{_NOW}|let {_THEM} go(?: on| again)?{_NOW}")
_RESUME_BARE = re.compile(rf"{_ON_ALONE}(?: (?:it|them|that|this))?{_NOW}|{_ON} the (?:job|run|jobs|runs|prints){_NOW}|"
                          rf"let (?:it|them) go(?: on| again)?{_NOW}|carry on with (?:the|my) machines")
_RESUME_PRINT = re.compile(rf"{_ON} (?:{_THE_PRINT}|(?:the )?printing){_NOW}|let {_THE_PRINT} go on{_NOW}")
_FREEZE_PRINT = re.compile(rf"(?:stop|halt|freeze) (?:{_THE_PRINT}|{_PRINTERS}|the (?:nozzle|extruder|print ?head|hot ?end|(?:print |heat(?:ed)? ?)?bed|build ?plate)){_NOW}|"
                           rf"(?:stop|halt) (?:the )?printing(?: it| that| this)?{_NOW}|"
                           rf"(?:the |my )?printers?,? (?:stop|halt|freeze)(?:,? (?:stop|halt|freeze|it))*{_NOW}")
_A_PRINTER = rf"(?:(?:the|my) (?:3d |three d )?printer|{_PRINTERS})"
_PRINTER_OFF = re.compile(rf"(?:turn|switch|shut|power) (?:(?:off|down) {_A_PRINTER}|{_A_PRINTER} (?:off|down)){_NOW}")
_THE_RUN = r"(?:the |that |this |my |his |her |its )(?:run|(?:robot|protocol) run|(?:robot(?:'s)? )?(?:arm|gantry|head|pipette head|pipett(?:es?|ing)))"
_FREEZE_RUN = re.compile(rf"{_STOP} (?:{_THE_RUN}|pipetting){_NOW}")
_KILL_RUN = re.compile(rf"{_END} {_THE_RUN}(?: for good)?{_NOW}")
_RESUME_RUN = re.compile(rf"{_ON} {_THE_RUN}{_NOW}")
_THE_PROTOCOL = re.compile(rf"(?:stop|halt|freeze|abort) (?:the |that |this |my )protocol{_NOW}")
_KILL_PRINT = re.compile(rf"{_END} {_THE_PRINT}(?: for good)?{_NOW}|{_END} (?:the )?printing(?: it| that| this)?{_NOW}|"
                         rf"stop {_THE_PRINT} for good{_NOW}")
# Asked about it: "Did everything stop?" "What's frozen?" ("Is Jacques paused?": machines._status_forms)
_STILL = r"(?:frozen|paused|stopped|held|still|standing(?: still)?)(?: now)?"
_ASKS_ALL = re.compile(rf"(?:what|which(?: of (?:them|my machines|the machines))?|which machines?)(?:'?s| is| are) (?:still )?(?:frozen|paused|held)(?: now| right now)?|"
                       rf"(?:is|are) (?:anything|everything|(?:any|all) of (?:them|it|my machines|the machines)|(?:all )?(?:the|my) (?:machines|printers|robots)) (?:still )?{_STILL}|"
                       rf"(?:did|has|have) (?:everything|(?:all )?(?:the|my) (?:machines|printers|robots)) (?:really )?(?:stop(?:ped)?|paused?|fr[eo]eze|frozen)")
_ASKS_IT = re.compile(rf"(?:is it|are they) (?:all )?(?:still )?{_STILL}|(?:did (?:it|they)|has it|have they) (?:all )?(?:really )?(?:stop(?:ped)?|paused?|fr[eo]eze|frozen)(?: moving)?|"
                      r"what (?:did you|have you) (?:freeze|frozen|stop|stopped|pause|paused)|did you (?:freeze|stop|pause) (?:it|them|everything|the machines)")
# Said of what has just been frozen, and of nothing else then: asked about like any resume, so one too many does nothing
_TAKEN_BACK = re.compile(r"(?:it(?:'?s| was)|that(?:'?s| was)|just|sorry,?)? ?(?:a )?false alarm|(?:it|that) was (?:an accident|a mistake|"
                         r"by (?:accident|mistake))|i didn't mean (?:that|to(?: do that)?|it)|never ?mind|"
                         r"(?:continue|carry on|go on|keep going|go ahead)")
_WORTH_A_LOOK = re.compile(r"stop|halt|freez|froze|held|still|paus|kill|cancel|abort|\bend\b|terminat|resum|emergency|shut|let |carry on|"
                           r"power|hold every|\boff\b|false alarm|accident|mistake|never ?mind|didn't mean|continue|go on|going|ahead|"
                           r"crash|collid|hitting|\bfire\b|smok(?:e|ing)|burning|stuck|caught|trapped|pinched|jammed|crushed|\bin there\b|button|kill switch|"
                           r"\bhold\b|\bmov(?:e|ing)\b|leaking|grinding|going (?:crazy|nuts|haywire|berserk)|out of control|noise|the plug|pipetting|"
                           r"\b(?:hands?|fingers?|thumb|sleeve|hair|glove)\b|hit me|\bno$")
# What stands beside a shout, and is no other wish: "No, no, stop! Freeze!", "Puck, freeze!"
_BESIDE = re.compile(r"(?:(?:no|oh|god|my|shit|fuck|damn|hey|puck|stop|wait|quick|quickly|now|please|help|me|whoa|woah|hurry|"
                     r"up|emergency|it|just|jesus|christ|everybody|everyone|guys)\b[ ,]*)+")
# ...and why somebody shouts: "Freeze, it's crashing into the rack!" (and not "Freeze, thaw cycles are bad for enzymes.")
_TROUBLE = re.compile(r"\b(?:crash\w*|hit(?:s|ting)?|collid\w*|collision|smok\w+|burn\w*|(?:on )?fire|jam\w*|stuck|leak\w*|"
                      r"spill\w*|wrong|break(?:s|ing)?|broke\w*|fall(?:s|ing)?|grind\w*|hand|finger|danger\w*|help|hurry|"
                      r"loose|tangl\w*|spaghetti|came off|coming off|not (?:right|clear|sticking|moving))\b")
# "Stop it!", "Stop him!", "Stop, stop, stop!", "Stop right now!", "Oh no, stop!" A single "Stop." is Puck's own, and so is
# "Please stop."
_CRY = r"(?:(?:no|oh|hey|please|now|wait|whoa|woah|god|my|jesus|christ|shit|fuck|damn|quick|quickly|puck|help|i said)[ ,]+)*"
_STOP_IT = re.compile(rf"{_CRY}(?:stop|halt) (?:it|him|her|them|that|this|(?:the|that|this) thing)(?: (?:now|please|immediately|at once|right now|stop|it|puck))*|"
                      rf"{_CRY}stop(?:[ ,]+(?:no|now|it|please|puck|just))*(?:[ ,]+stop)+(?:[ ,]+(?:no|now|it|please|puck))*|"
                      rf"{_CRY}(?:stop|halt) (?:right (?:now|there|away)|now|immediately|at once|this instant)(?: (?:now|please|puck))*|"
                      r"(?:(?:no[ ,]+){2,}|(?:oh[ ,]+)?(?:my god|god|jesus|christ|shit|fuck)[ ,]+(?:no[ ,]+)*|oh[ ,]+no[ ,]+|i said[ ,]+|(?:everybody|everyone)[ ,]+)"
                      r"(?:please[ ,]+)?stop(?:[ ,]+(?:now|it|please))*|"
                      rf"{_CRY}stop what(?:ever)? (?:you|he|she|it|they)(?:'?re|'s| are| is) doing(?: right now| now)?|"
                      rf"{_CRY}make (?:it|him|her|them|that) (?:all )?stop(?: now| please)*|"
                      rf"{_CRY}(?:(?:don't|do not) move|(?:stand|hold) still)(?:[ ,]+(?:it|now|please|don't move))*")
# A single "Stop!", beside words that say what is wrong with a machine (_about_a_machine): "Jacques is crashing, stop!"
_STOP_ONCE = re.compile(rf"{_CRY}(?:stop|halt)(?:[ ,]+(?:now|please|puck))*")
_ITS_PARTS = re.compile(r"\b(?:machine|arm|robot|gantry|pipette|deck|(?:tip ?)?rack|labware|printer|print|nozzle|extruder|hot ?end|"
                        r"(?:heat ?|print )?bed|filament|resin|vat|build plate|spaghetti)\b")
_HAND = r"(?:my|his|her|their|your|somebody's|someone's) (?:left |right )?(?:hands?|fingers?|thumb|sleeve|hair|glove)"
_HURTS = (rf"{_HAND}(?: (?:is|are|got|gets|was)|'s)? "
          r"(?:still )?(?:stuck|caught|trapped|pinched|jammed|crushed|(?:in|under) (?:there|the (?:way|robot|machine|printer|arm|deck|gantry)))")
_IT_HURTS = re.compile(rf"\b(?:{_HURTS})\b")
# ...and who does it: "He's got my hand!", "Jacques is on my finger!", "It hit me!" (and not "It hit me that I forgot the tips.")
_HAS_ME = (rf"(?:(?:(?:'?s| has)?(?: just)?(?: got| caught| grabbed| trapped| pinned)|(?: has| hit| crushed| pinched)|"
           rf"(?:'?s| is)(?: (?:just|now|still))* (?:crushing|squeezing|pinching|pulling|holding|hitting|on(?: top of)?)) {_HAND}|"
           r"(?: just)? hit me(?! that| why| how| what| when))")
_IN_IT = r"i(?:'?m| am) (?:stuck|caught|trapped) (?:in|under|between|on) (?:the |that |this )?(?:robot|machine|printer|arm|deck|gantry|bed)"
_CRASH = re.compile(r"\b(?:crash(?:ing|ed|es)?|collid(?:ing|ed|es)|hit(?:s|ting) (?:the|a|an|my|something|itself|everything)|(?:on|catching) fire|"
                    r"smoking|burning(?! through))\b")
# Nobody has said "stop" at all: "Jacques is crashing!", "The printer is on fire!", "My hand is stuck!"
_GOES_WRONG = (r"(?:'?s| is|'re| are)(?: (?:just|now|totally|about to|going to|gonna))* (?:crash(?:ing)?|collid(?:e|ing)|"
               r"hit(?:ting)? (?:the|a|an|my|something|itself|everything)|(?:on|catching|catch) fire|smoking|burning(?! through)|"
               r"grinding|out of control|going (?:crazy|nuts|haywire|berserk)|making (?:a|an|this|that) (?:terrible|horrible|awful|loud|bad|nasty) (?:noise|sound))\b")
# (not of "the pipette": there is one in everybody's hand that does)
_LEAKS = r"(?:'?s| is)(?: (?:just|now))* leaking\b"
_ROBOT_WRONG = re.compile(rf"{_CRY}(?:(?:the |that |this )?(?:robot|(?:robot(?:'s)? )?arm|gantry|pipette)(?P<rest>{_GOES_WRONG}.*)|"
                          r"(?:he|she)(?:'?s| is)(?: (?:just|now|about to|going to|gonna))* (?:crash(?:ing)?|collid(?:e|ing)|hit(?:ting)? the "
                          r"(?:(?:tip ?)?rack|deck|plate|labware|tips?|tubes?|wall|side|trash))\b(?P<his>.*))")
_PRINTER_WRONG = re.compile(rf"{_CRY}(?:the |that |this )?(?:3d |three d )?(?:printer|print ?head|nozzle|extruder|vat|resin (?:vat|tank))(?P<rest>(?:{_GOES_WRONG}|{_LEAKS}).*)")
_HAND_WRONG = re.compile(rf"{_CRY}(?:{_HURTS}|(?:he|she|it|that thing|(?:the |that |this )?(?:robot|(?:robot(?:'s)? )?arm|gantry|printer|machine|bed)){_HAS_ME}|{_IN_IT})\b(?P<rest>.*)")
# "There's smoke coming from the printer!"
_SMOKES = re.compile(rf"{_CRY}(?:there(?:'?s| is)|i (?:can )?(?:see|smell)) (?:some |a lot of )?(?:smoke|fire|flames?)(?: (?:coming|pouring))?"
                     r" (?:from|out of|in|on|inside|under|behind) (?P<where>.+)")
# "It's still moving!", "Why isn't he stopping?", as Puck has just stopped it
_STILL_MOVES = (r"(?:(?:'?s| is|'re| are) (?:still (?:moving|going|running|printing)|not (?:stopping|standing still))|(?: is| are)n't stopping|"
                r"(?: has| have)n't stopped|(?: did| does| do)n't stop| won't stop)")
_IT_STILL_MOVES = re.compile(rf"{_CRY}(?:but )?(?:(?:it|he|she|they|that thing|(?:the |that )?(?:robot|arm|printer|print|machine|machines|gantry)){_STILL_MOVES}|"
                             rf"why (?:is|are|does|do|did|has|have)n't (?:it|he|she|they) (?:stop(?:ping|ped)?|standing still)){_NOW}")
_NOT_NOW = re.compile(r"\b(?:temperature|temp|target|limit|every time|always|usually|sometimes|keeps?|again and again|when(?:ever)?|if|because|"
                      r"yesterday|earlier|before|last|was|were|on (?:the )?wi-?fi|slow\w*|(?:at|by|for) \d+)\b")
# Said in anger or in fright, and no part of what is meant
_OATH = re.compile(r"\b(?:(?:god ?)?damn(?:ed|it)?|fucking|freaking|frigging|bloody|stupid|blasted|darn(?:ed)?|"
                   r"what the (?:hell|fuck|heck)|holy (?:shit|crap|cow))\b[ ,]*")
_THAT_MACHINE = re.compile(r"\b(?:that|this) (?=(?:(?:3d|three d|resin|liquid) )?(?:robot|printer|machine|handler)\b)")
_TWICE = re.compile(r"((?:stop|freeze|halt|kill|emergency) .*\w)(?:,? \1)+")   # ("Stop everything stop everything!")
# In front of a stop, in one go with it: "Oh no stop Jacques", "I need you to stop the robot", "can somebody stop the print"
_BEFORE_IT = re.compile(r"(?:(?:no|oh|god|my|shit|fuck|damn|hey|puck|wait|quick|quickly|please|help|whoa|woah|hurry|up|just|jesus|christ|"
                        r"stop|now|okay|ok|and|so|everybody|everyone|guys|i (?:said|told you to)|(?:i|we)(?:'d)?(?: really)? (?:need|want|have|like|got)(?: (?:you|somebody|someone))? to|"
                        r"(?:can|could|will|would)(?: (?:you|somebody|someone|anybody|we))?|somebody|someone|let's|"
                        r"you (?:need|have) to|go(?: and)?)(?: |$))+")
# ...and behind one, the reason: "stop Jacques he's crashing into the rack". What names a time or a place is for later, or
# about something else ("stop the print at layer fifty", "freeze everything in the box").
_WHY = re.compile(r"(?:because|'?cause|cuz|since|before|or|it|it's|its|he|he's|his|she|she's|they|they're|there|there's|that's|this|the|"
                  r"something|somebody|i|i'm|we|we're|you're|please|now|quick|quickly|hurry|oh|no|god|look|what's|"
                  r"from (?:moving|going|running|printing|crashing|doing)|immediately|right)\b")
# ("Stop the print the first layer isn't sticking", "Stop Jacques he's crashing into slot 3": a layer, and a number, are no time)
_LATER = re.compile(r"\b(?:(?:at|in|by|for|before|around|from|to) \d+|(?:at|on|in|by|for|before) (?:the )?(?:\w+ )?layers?|layers? \d+|"
                    r"percent|minutes?|hours?|seconds?|o'clock|noon|midnight|morning|evening|tonight|tomorrow|today|"
                    r"when|whenever|once|until|till|after|if|unless|in case|later|next(?! to)|time|timer|and|then|for (?:a|one|two|three|"
                    r"four|five|ten|twenty|thirty))\b")
_IF = re.compile(r"(?:if|when|whenever|in case|unless|once|after|before|should|what|why|how|did|does|do|is|are|was)\b")
_NEEDS_TROUBLE = re.compile(rf"(?:freeze|kill|cancel|end|terminate|abort) {_THEM}|.*\bfreeze")   # (what is also done with tubes, and bacteria)


def _one_forms(name: str, kind: str) -> dict[str, str]:
    """The three of them about one machine, by its name."""
    n = rf"(?:the |my )?{name}{_KIND_WORD}(?:'?s|')?"
    of_it = rf"(?: (?:the |his |her |its )?{_WORK})?"
    stop = r"(?:stop|halt|freeze)" if kind in PRINTERS else _STOP   # ("pause the Prusa": an act of Puck's own, said first)
    off = r"(?:turn|switch|shut|power)"
    return {
        FREEZE: rf"{stop} {n}{of_it}{_NOW}|{n}(?:,? (?:no|please|wait|oh))*,? (?:stop|halt|freeze)(?: (?:it|that|this|moving))?(?:,? (?:stop|halt|freeze)(?: it)?)*{_NOW}|"
                rf"{n}(?:,? (?:no|please|wait|oh))*,? (?:no|don't move|stand still|hold (?:still|on|it)){_NOW}|(?:hold(?: (?:on|still|it))?|stand still|don't move),? {n}{_NOW}|"
                rf"(?:stop|halt)(?: (?:it|that|this))?,? {n}{_NOW}|(?:tell|make|have) {n} (?:to )?(?:stop|halt|freeze){_NOW}|"
                rf"{stop} (?:the |that |this )?{_WORK} (?:on|of|with) {n}{_NOW}|(?:stop|halt) what(?:ever)? {n} is doing{_NOW}|"
                rf"(?:e[- ]?stop|emergency stop)(?:,? (?:on|for))?,? {n}{_NOW}|{off} {n} (?:off|down){_NOW}|{off} (?:off|down) {n}{_NOW}|"
                rf"(?:cut|kill) the power (?:on|of|to|for|from) {n}{_NOW}|{n}(?:{_GOES_WRONG}|{_LEAKS}|{_HAS_ME}\b)(?: .*)?|"
                rf"{n}(?:(?:'?s| is) not stopping| isn't stopping| won't stop){_NOW}",
        KILL: rf"{_END} {n}{of_it}(?: for good)?{_NOW}|{_END} (?:the |that |this )?{_WORK} (?:on|of|with) {n}(?: for good)?{_NOW}|"
              rf"(?:stop|end) {n} for good{_NOW}|{_END} what(?:ever)? {n} is doing{_NOW}",
        RESUME: rf"{_ON} {n}{of_it}{_NOW}|{_ON} (?:the |that )?{_WORK} (?:on|of|with) {n}{_NOW}|let {n} go(?: on| again)?{_NOW}|"
                rf"{n},? (?:resume|go on|carry on){_NOW}",
    }


def _held(known: Iterable[Machine]) -> list[Machine]:
    return [m for m in known if halts_of(m.kind) is not None]


def parse(said: str, known: list[Machine], text: str = "") -> commands.Command | None:
    """Is this sentence (as skills.plain gives it; text: as it was heard, with its marks) about stopping their machines?
    Never when they have none that can be."""
    if not said or not _WORTH_A_LOOK.search(said):
        return None
    held = _held(known)
    if not held:   # (nothing to stop, and not the language model's either: it can't, and may say that it did)
        return commands.Command(FREEZE) if _MEANT_FOR_MACHINES.fullmatch(said) else None
    said = _calmer(said)
    if (cmd := _whole(said, known, held)) is not None:
        return None if text.rstrip().endswith("?") and _states(said) else cmd
    # More than one thing said, and one of them is a shout: "Stop, stop! Freeze everything!", "Freeze, it's crashing!"
    for marks in (r"[.!?;:]+", r"[.,!?;:]+"):   # ("No! Jacques, stop!": its comma is inside of it)
        pieces = [p for p in (_plain(p) or p.strip().lower() for p in re.split(marks, text) if p.strip()) if p]
        if not 2 <= len(pieces) <= 8:
            continue
        found = [(p, None if _states(p) else _whole(p, known, held)) for p in pieces]
        stops = [cmd for _, cmd in found if cmd is not None and cmd.kind == FREEZE]
        # ("Stop Jacques, the Prusa, everything!")
        named = {p: more for p, cmd in found if stops and cmd is None and (more := _whole(f"stop {p}", known, held)) is not None}
        stops += named.values()
        others = [p for p, cmd in found if (cmd is None or cmd.kind != FREEZE) and p not in named]
        rest = " ".join(others)
        trouble = _TROUBLE.search(rest) is not None and not any(_IF.match(p) for p in others)
        if stops and (not rest or _BESIDE.fullmatch(rest) or trouble):
            which = dict.fromkeys(i for cmd in stops for i in cmd.label.split(","))
            words = {cmd.text for cmd in stops}
            return commands.Command(FREEZE, label="" if "" in which else ",".join(which),
                                    text=words.pop() if not trouble and words in ({"bare"}, {"it"}) else "")
    return _within(said, known, held) or _among(known, held, text)


def _plain(text: str) -> str:
    from ..skills import plain   # (skills imports commands, which imports machines lazily)
    return _calmer(plain(commands.strip_wake(text) or "") or "")


def _calmer(said: str) -> str:
    """Without what fright adds to it: "Stop that damn robot!", "Stop everything stop everything!"."""
    said = _THAT_MACHINE.sub("the ", _OATH.sub("", said)).strip(" ,")
    return hit[1] if (hit := _TWICE.fullmatch(said)) is not None else said


def _states(said: str) -> bool:
    """Is it said of a machine what is wrong with it, and no more than that?"""
    return _WRONG.search(said) is not None and re.match(rf"{_CRY}(?:{_STOP}|{_END}|emergency|everything|turn|switch|shut|power|cut|tell|make)\b", said) is None


_WRONG = re.compile(rf"{_GOES_WRONG}|{_LEAKS}|{_HURTS}|{_HAS_ME}\b|{_STILL_MOVES}|\b(?:he|she)(?:'?s| is) (?:crash|collid|hit)|\b(?:smoke|flames?)\b")


def _among(known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    """A sentence of its own that is a stop, with others that aren't: a shout while Puck still thinks about a question is
    carried on with as if it were the rest of that (Session._continue_question)."""
    sentences = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    if not 2 <= len(sentences) <= 8:
        return None
    for n, sentence in enumerate(sentences):
        said = _plain(sentence)
        cmd = (_whole(said, known, held) or _within(said, known, held)) if said and _WORTH_A_LOOK.search(said) else None
        if cmd is None or cmd.kind not in (FREEZE, KILL) or cmd.text in ("bare", "it") and n < len(sentences) - 1:
            continue
        if _states(said) and sentence.endswith("?"):
            continue
        if n and _READS_OUT.search(sentences[n - 1]):
            continue   # ("The sign says. Stop everything.")
        return cmd if cmd.text in ("bare", "print", "it") else replace(cmd, text="more")
    return None


_READS_OUT = re.compile(r"\b(?:says?|said|saying|told|reads?|called|word|words|phrase|button|like)\W*$", re.I)


def _within(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    """A stop with more in front or behind, and no mark between, as a recognizer writes a shout down: "Oh no stop Jacques
    he's crashing into the rack". The words around it have to be those of a shout."""
    words = said.split()
    if not 3 <= len(words) <= 24:
        return None
    firsts = {w for m in held for name in _names_for(m, known) for w in (name.split()[0],)}
    for i, word in enumerate(words[:10]):
        if word not in _BEGIN_ONE and word not in firsts or i and _BEFORE_IT.fullmatch(" ".join(words[:i])) is None:
            continue
        for k in range(len(words), i + 1, -1):
            head, rest = " ".join(words[i:k]), " ".join(words[k:])
            if rest and (_LATER.search(rest) or not (_TROUBLE.search(rest) or
                                                     _WHY.match(rest) and not _NEEDS_TROUBLE.fullmatch(head))):
                continue
            cmd = _whole(head, known, held)
            if cmd is not None and cmd.kind in (FREEZE, KILL) and (cmd.text != "bare" or not rest):
                return cmd if cmd.text in ("print", "off") or cmd.text == "it" and not _TROUBLE.search(rest) else replace(cmd, text="said")
    return None


def _and_more(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    """"Stop Jacques and help me!", "Stop the robot and set a timer for five minutes.": the stop in front is not to wait
    for the rest. What stands behind an "and" may be one more to stop, though, and a time behind that is for both ("Stop
    Jacques and the print when it's done.")."""
    for seam in re.finditer(r",? (?:and then|and|then) ", said):
        head, rest = said[:seam.start()], said[seam.end():]
        if _LATER.search(rest) and re.match(r"(?:the|my|our|both|all|that|this)\b", rest) or re.match(r"(?:when|once|after|if)\b", rest):
            continue
        cmd = _whole(head, known, held) or _within(head, known, held)
        if cmd is not None and cmd.kind in (FREEZE, KILL) and cmd.text not in ("bare", "it") and not _NEEDS_TROUBLE.fullmatch(head):
            return replace(cmd, text="and")
    return None


_BEGIN_ONE = frozenset({"stop", "halt", "freeze", "pause", "kill", "cancel", "abort", "end", "terminate", "emergency", "e-stop", "estop",
                        "e", "shut", "everything", "tell", "make", "have", "hold", "turn", "switch", "power", "cut", "the", "my"})


def _whole(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    from . import _STARTS
    if _FREEZE_ALL.fullmatch(said):
        return commands.Command(FREEZE, text="" if _BY_NAME.search(said) else "it")
    if _SHUT_ALL.fullmatch(said) or _FREEZE_ONE.fullmatch(said):
        return commands.Command(FREEZE, text="run" if _BY_NAME.search(said) or _FREEZE_ONE.fullmatch(said) else "it")
    if _POWER.fullmatch(said):
        return commands.Command(FREEZE, text="power")
    if _CANCEL_BARE.fullmatch(said):   # (a timer, as like as not)
        return commands.Command(KILL, label=_all_that_is_held(), text="cancel") if _is_frozen() and _just_now() else None
    if _KILL_ALL.fullmatch(said):
        return commands.Command(KILL, text="" if _BY_NAME.search(said) and not re.match(r"(?:cancel|end) everything", said) else "it")
    if _FREEZE_BARE.fullmatch(said):
        return commands.Command(FREEZE, text="bare")
    if _RESUME_ALL.fullmatch(said):
        return commands.Command(RESUME)
    if _RESUME_RUN.fullmatch(said) and (on := _robots_that_wait(held)):
        return commands.Command(RESUME, label=",".join(on))
    if _RESUME_BARE.fullmatch(said) and _is_on():
        return commands.Command(RESUME)
    if (it := _KILL_BARE.fullmatch(said)) or _KILL_JOB.fullmatch(said):   # (that is what is frozen, and no more than that)
        # ("Abort the run!", with a print paused and the robot at work, is the robot: it was taken for a yes, to end the print)
        if (_is_frozen() or _just_now()) and (it or not (_KILL_RUN.fullmatch(said) and _a_robot_runs(held))):
            return commands.Command(KILL, label=_all_that_is_held(), text="it" if it else "run")
    if _wrong_now(_HAND_WRONG, said):
        return commands.Command(FREEZE)
    after_a_stop = _is_frozen() and _just_now()
    if after_a_stop and _IT_STILL_MOVES.fullmatch(said):
        return commands.Command(FREEZE, label=_all_that_is_held(), text="still")
    if (smoke := _SMOKES.fullmatch(said)) is not None:
        where = _whole(f"stop {smoke['where']}", known, held)
        return replace(where, text="said") if where is not None and where.kind == FREEZE else None
    if _TAKEN_BACK.fullmatch(said) and _just_now():
        return commands.Command(RESUME)
    if _ASKS_ALL.fullmatch(said) or _ASKS_IT.fullmatch(said) and _just_now():
        return commands.Command("machine_all", text="frozen")
    robots = [m for m in held if m.kind not in PRINTERS]
    if robots and (_FREEZE_RUN.fullmatch(said) or _KILL_RUN.fullmatch(said)):
        return commands.Command(FREEZE if _FREEZE_RUN.fullmatch(said) else KILL, label=",".join(m.id for m in robots), text="run")
    if robots and _wrong_now(_ROBOT_WRONG, said):
        return commands.Command(FREEZE, label=",".join(m.id for m in robots), text="said")
    for m in held:
        if m.id in _STARTS:
            continue
        for name in _names_for(m, known):
            esc = r"\s+".join(re.escape(w) for w in name.split())
            if after_a_stop and _compiled(rf"(?:but )?(?:the )?{esc}{_STILL_MOVES}{_NOW}").fullmatch(said):
                return commands.Command(FREEZE, label=m.id, text="still")
            for kind, pattern in _one_forms(esc, m.kind).items():
                if _compiled(pattern).fullmatch(said):
                    if _states(said) and _NOT_NOW.search(said):   # ("Jacques is hitting the rack every time I run this")
                        return None
                    return commands.Command(kind, label=m.id, text="run" if said.startswith("pause ") else "said" if _states(said) else
                                            "off" if kind == FREEZE and _SWITCHES.match(said) else "")
    printers = [m for m in held if m.kind in PRINTERS]
    if printers and ((off := _PRINTER_OFF.fullmatch(said)) or _wrong_now(_PRINTER_WRONG, said)):
        return commands.Command(FREEZE, label=",".join(m.id for m in _printing(printers, FREEZE)), text="off" if off else "said")
    if printers and not _STARTS:   # (one whose file is still on its way there is called off instead: machines.parse)
        for pattern, kind in ((_FREEZE_PRINT, FREEZE), (_KILL_PRINT, KILL), (_RESUME_PRINT, RESUME)):
            if pattern.fullmatch(said):
                return commands.Command(kind, label=",".join(m.id for m in _printing(printers, kind)),
                                        text="" if kind == RESUME else "print")
    if (m := _ALL_BUT.fullmatch(said)) is not None:
        but = _whole(f"stop {m['those']}", known, held)
        others = [one.id for one in held if but is None or one.id not in ids(but)]
        if others and (but is not None or m["verb"] in ("stop", "halt", "pause")):   # ("Freeze everything but the enzymes.")
            return commands.Command(KILL if re.match(_END, said) or m["good"] else FREEZE, label=",".join(others) if but is not None else "")
    return _several(said, known, held)


_SWITCHES = re.compile(r"(?:turn|switch|shut|power|cut) |kill the power")


def _wrong_now(pattern: re.Pattern, said: str) -> bool:
    hit = pattern.fullmatch(said)
    return hit is not None and not any(_NOT_NOW.search(rest) for rest in hit.groupdict().values() if rest)


_LISTED = re.compile(rf"(?P<verb>{_STOP}|{_END}|{_ON}) (?P<them>.+(?: and |, ).+?)(?P<good> for good)?{_NOW}")


def _several(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    """"Stop Jacques and the Prusa." All of them known, or it isn't one ("stop Jacques and set a timer")."""
    m = _LISTED.fullmatch(said)
    if m is None:
        return None
    # ("Stop Jacques and stop the Prusa!")
    names = [re.sub(rf"^{re.escape(m['verb'])} ", "", n) for n in re.split(r",? and |, ?", m["them"]) if n]
    each = [_whole(f"{m['verb']} {n}{m['good'] or ''}", known, held) if not _LISTED.fullmatch(f"{m['verb']} {n}") else None for n in names]
    if len(each) < 2 or any(cmd is None or cmd.kind != each[0].kind for cmd in each if each[0] is not None) or each[0] is None:
        return None
    which = dict.fromkeys(i for cmd in each for i in cmd.label.split(","))
    return commands.Command(each[0].kind, label="" if "" in which else ",".join(which))


def _a_robot_runs(held: list[Machine]) -> bool:
    """...as far as Puck knows: one that hasn't been frozen."""
    from .freeze import FREEZER
    return any(m.kind not in PRINTERS and not FREEZER.holds(m.id) for m in held)


def _robots_that_wait(held: list[Machine]) -> list[str]:
    """Whose run "the run" is, to one that goes on: those that wait to, or get ready to."""
    from .freeze import FREEZER
    robots = [m.id for m in held if m.kind not in PRINTERS]
    return [i for i in robots if FREEZER.can_resume(i)] or [i for i in robots if FREEZER.getting_ready((i,))]


def _is_on() -> bool:
    from .freeze import FREEZER
    return FREEZER.live


def _is_frozen() -> bool:
    """...and no print that somebody only wanted paused."""
    from .freeze import FREEZER
    return FREEZER.on


def _all_that_is_held() -> str:
    from .freeze import FREEZER
    return "" if FREEZER.all else ",".join(i for i, it in FREEZER.items.items() if it.latched or it.ours)


def _just_now() -> bool:
    """Has something been frozen, or gone on, in the last minutes?"""
    from .freeze import FREEZER, SHOWN_FOR_S
    return _is_on() and time.time() - FREEZER.changed < SHOWN_FOR_S


def _printing(printers: list[Machine], kind: str) -> list[Machine]:
    """Which printer "the print" is on: those with one on, as far as is known; to let one go on, those that are held."""
    from . import alerts
    from .freeze import FREEZER
    if kind == RESUME:
        on = [m for m in printers if FREEZER.can_resume(m.id)] or [m for m in printers if FREEZER.getting_ready((m.id,))]
    else:
        stand = [m for m in printers if FREEZER.holds(m.id) and (it := FREEZER.items.get(m.id)) is not None and
                 it.how not in ("nothing", "over", "ended", "quiet", "theirs")]
        on = stand if kind == KILL and stand else [m for m in printers if alerts.WATCHER.last(m.id) is not None]
    return on or printers


def heard(text: str) -> commands.Command | None:
    """A stop in these words, one that is to be on its way before anything else is looked at (urgent), or None. A name
    that was heard wrong counts, for a stop: "Stop Bronzino!", and "Kill Bronzino!", which asks by the name before it ends
    anything."""
    from . import _STARTS, read, sounds_like
    text = _its_end(text or "")
    said = _plain(text)
    if not said or not _WORTH_A_LOOK.search(said):
        return None
    known = read()
    if not (held := _held(known)):
        return None
    cmd = parse(said, known, text)
    if cmd is None:
        cmd = _and_more(said, known, held)
    if cmd is None and _THE_PROTOCOL.fullmatch(said) and (robots := [m.id for m in held if m.kind not in PRINTERS]):
        cmd = commands.Command(FREEZE, label=",".join(robots), text="protocol")
    if cmd is None and not (_states(said) and (_NOT_NOW.search(said) or text.rstrip().endswith("?"))) and \
            (guess := sounds_like(text)) is not None and guess[0].kind in (FREEZE, KILL) and \
            not any(i in _STARTS for i in ids(guess[0])):   # (a print on its way there is called off: machines.parse)
        cmd = guess[0]
    if cmd is None:
        cmd = _stop_it(known, held, text)
    return cmd if urgent(cmd) else None


def _its_end(text: str) -> str:
    """Of a long one, its last sentences: a shout comes at the end of whatever they were saying."""
    sentences = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p]
    while len(text) > LONGEST and len(sentences) > 1:
        text = " ".join(sentences := sentences[1:])
    return text if len(text) <= LONGEST else ""


def _stop_it(known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    """"Stop it!", "Stop, stop, stop!", and "The arm is hitting the rack, stop!": the machine by its name, or all."""
    text = _OATH.sub("", commands.strip_wake(text).lower().replace("’", "'"))
    whole = " ".join(re.findall(r"[\w'-]+", text))   # (as it was heard: skills.plain makes "stop" of "Stop, stop!")
    if _STOP_IT.fullmatch(hit[1] if (hit := _TWICE.fullmatch(whole)) is not None else whole):
        return commands.Command(FREEZE, text="it")
    pieces = []
    for part in filter(None, (p.strip(" -") for p in re.split(r"[.,!?;:]+", text))):
        front, *behind = re.split(r"\b(?=(?:stop|halt) (?:it|him|her|that|this|them)\b)|\b(?=(?:stop|halt)(?: (?:stop|now|please|puck))*$)", part, maxsplit=1)
        front = front.strip()
        if behind and _TELLS.search(front) and _BEFORE_IT.fullmatch(front) is None:
            return None   # ("The nozzle hit the bed, so I had to stop it.")
        pieces += [p for p in (front, *behind) if p]
    stops = [p for p in pieces if _STOP_IT.fullmatch(p) or _STOP_ONCE.fullmatch(p)]
    others = [p for p in pieces if p not in stops]
    rest = " ".join(others)
    if not stops or not (_TROUBLE.search(rest) or _CRASH.search(rest)) or any(_IF.match(p) for p in others) or len(rest.split()) > 20:
        return None
    named = [m.id for m in held if any(re.search(rf"\b{re.escape(n.lower().removeprefix('the '))}\b", rest) for n in _names_for(m, known))]
    if _IT_HURTS.search(rest) or _IN_THERE.search(rest):
        return commands.Command(FREEZE)   # (whatever is being written down, and whichever machine it is)
    if named or _ITS_PARTS.search(rest) or _CRASH.search(rest):
        return commands.Command(FREEZE, label=",".join(named), text="said")
    return None


_IN_THERE = re.compile(r"\b(?:hand|fingers?|thumb|sleeve|hair)\b.*\b(?:in|under|between|caught|stuck)\b")
_TELLS = re.compile(r"\b(?:to|not|should|could|would|can|may|might|must|will|i|we|you|he|she|it|they|did|does|do|and|so|then|or)$|n't$", re.M)


def warm() -> None:
    """At Puck's start, in a thread: the patterns are made of their machines' names, some hundreds, and made on the first
    stop they cost it a quarter of a second."""
    for text in ("Stop the zebra!", "Kill the zebra!", "Oh no stop the zebra he's crashing", "The zebra is stuck. Stop it!"):
        heard(text)


def urgent(cmd: commands.Command | None) -> bool:
    """Is this to be on its way before anything else is looked at? A stop, and what is to end for good while it still
    moves: that is paused first (speak)."""
    return cmd is not None and (cmd.kind == FREEZE or cmd.kind == KILL and cmd.text != "cancel" and not _stands(ids(cmd)))


def said_plainly(cmd: commands.Command | None) -> bool:
    """A stop in words that nobody would dictate, or say to a wake word's recording: the only ones that count there."""
    return cmd is not None and cmd.kind in (FREEZE, KILL) and (cmd.text in ("", "print") or cmd.text == "said" and bool(cmd.label))


def may_be_an_entry(cmd: commands.Command) -> bool:
    """Is it to be written down as well? "Freeze everything." is a line of an entry too, and one that names a machine isn't."""
    return cmd.text == "print" or not cmd.label


def ids(cmd: commands.Command) -> tuple[str, ...]:
    return tuple(i for i in cmd.label.lower().split(",") if i)


# ---- the answers ----

def frozen_line(only: Iterable[str]) -> str:
    """Behind how these machines are: that it was Puck that froze them, and the way out."""
    from .freeze import FREEZER
    held = [i for i in only if FREEZER.holds(i)]
    if not held:
        return ""
    ago = time.time() - FREEZER.at
    when = "just now" if ago < 90 else f"{commands.say_duration(60 * round(ago / 60))} ago" if ago < 86400 else "a while ago"
    going = any(FREEZER.can_resume(i) for i in held)
    return f"I froze {'it' if len(held) == 1 else 'them'} {when}. Say resume " + (
        "when it's clear to go on." if going else "to let me start things there again.")


async def how_it_stands() -> AsyncIterator[str]:
    """"Did everything stop?": asked of the machines themselves, now."""
    from .freeze import FREEZER, spoken
    if not FREEZER.live:
        yield "Nothing is frozen."
        return
    await FREEZER.looked(SAY_WITHIN_S)
    for line in spoken(FREEZER.items.values()) if FREEZER.items else ():
        yield line
    if line := frozen_line(FREEZER.items):
        yield line


def _names(items) -> str:
    from ..situation import listed
    return listed([it.called for it in items])


def _said(items) -> str:
    """...at the beginning of a sentence."""
    names = _names(items)
    return names[:1].upper() + names[1:]


def _their_jobs(items) -> str:
    """"the print on the Prusa and Jacques' run"."""
    from ..situation import listed
    out = []
    for it in items:
        far = f", at {it.percent} percent," if it.percent else ""
        out.append(f"the print on {it.called}{far}" if it.kind in PRINTERS else f"what {it.called} is doing")
    return listed(out).removesuffix(",")


async def speak(cmd: commands.Command, offer=None, by: str = "a voice", press: str = "") -> AsyncIterator[str]:
    """What Puck does and says. offer(command, what), when given, keeps a question whose yes is that command
    (machines.speak); without it nothing is offered, so nothing goes on or ends. press: this stop has been on its way
    since the words were heard, under that number (Session._freeze_at_once)."""
    from . import frozen
    from .freeze import FREEZER, spoken
    only, now, before = ids(cmd), urgent(cmd), FREEZER.on
    if now or press:
        FREEZER.freeze(by, only, press)
        await FREEZER.settled(SAY_WITHIN_S)
    # (nothing was frozen until these words, and nobody has pressed since: what somebody else has frozen isn't taken back)
    opened = (now and not before or bool(press) and FREEZER.press == press) and FREEZER.untouched
    concerned = [it for it in FREEZER.items.values() if not only or it.id in only]
    if now or press:
        FREEZER.said(concerned)
    quiet = all(it.how in ("nothing", "over", "quiet", "ended") for it in concerned)
    if cmd.kind == FREEZE:
        if not concerned and not only:
            yield "There's no machine I can stop: use its own switch."
            if opened:
                FREEZER.resume(by)
            return
        if cmd.text in ("it", "run", "protocol", "off") and quiet and opened:
            FREEZER.resume(by, only)   # ("Stop it!", "Stop the run.", and no machine was running: that was about something else)
            if cmd.text != "it":
                for line in spoken(concerned):
                    yield line
        else:
            if cmd.text == "power":
                yield "I can't cut the power: that's at the plug."
            for line in _frozen_said(concerned, spoken(concerned), quiet):
                yield line
            if cmd.text == "still":   # (it says that it stands, and they see it move)
                yield f"If {concerned[0].called if len(concerned) == 1 else 'anything'} still moves, switch it off at its own switch!"
        if cmd.text == "off":
            yield "I can't switch it off, though: that's at its own switch."
        return
    if cmd.text == "cancel":   # ("Cancel that.", right after a freeze)
        yield "Say resume to let it go on, or kill it to end it for good."
        return
    if cmd.kind == KILL:
        if not (now or press):
            await FREEZER.looked(SAY_WITHIN_S)   # (somebody may have let it go on, or ended it, at its own screen since)
            if any(it.how in ("went on", "runs on") for it in concerned):
                FREEZER.freeze(by, only)
                await FREEZER.settled(SAY_WITHIN_S)
                now = True
        if concerned and all(it.want == "end" and not it.done for it in concerned):   # (they have said yes to that already)
            for line in spoken(concerned):
                yield line
            return
        jobs = [it for it in concerned if it.may and it.how not in ("nothing", "over", "ended", "quiet", "theirs", "left", "went on")]
        # (what isn't known to stand is never called paused: "Paused. End the print?" was said of a printer that hadn't answered)
        stand = [it for it in jobs if it.done and it.how in ("paused", "paused before", "waits")]
        trouble = [it for it in concerned if it.how in ("away", "odd", "refusing", "theirs", "only look", "asking", "by itself", "warming", "runs on")]
        for line in spoken(trouble) if trouble else ():
            yield line
        if not jobs:
            if opened and quiet:
                FREEZER.resume(by, only)   # (nothing was on: nothing is held for it either)
            if not trouble:
                yield f"{_said(concerned)} {'has' if len(concerned) == 1 else 'have'} nothing to end." \
                    if concerned else "There's nothing to end."
            return
        if offer is None:
            yield f"{_said(jobs)} {'is' if len(jobs) == 1 else 'are'} frozen. Ending it for good is only for your own watch, unlocked."
            return
        robot = next((it for it in jobs if it.kind == "opentrons"), None)
        told = (now or press) and any(it.taken for it in jobs)   # (one that stood already hasn't been paused by this)
        paused = "" if trouble or not told else "Paused. " if len(stand) == len(jobs) else "Pausing. "
        yield (f"{paused}End {_their_jobs(jobs)} for good?" +
               (f" {robot.said} homes itself after that, so keep your hands out." if robot is not None else "") + " Say yes to end it.")
        ends = FREEZER.can_end()   # (each with a word for its job: another one that is on by the time they say yes isn't ended)
        offer(commands.Command("machine_kill_go", label=",".join(it.id for it in jobs),
                               text=" ".join([FREEZER.stamp, *(f"{it.id}={ends.get(it.id, '')}" for it in jobs)])),
              f"end {_their_jobs(jobs)} for good")
        return
    if cmd.kind == RESUME:
        await FREEZER.looked(SAY_WITHIN_S)   # (somebody may have let it go on, or ended it, at its own screen since)
        going, everything = FREEZER.would_go(only), not only
        if not going and not only:   # (several of them that go on only when they are asked for by name: here they are)
            going, everything = FREEZER.would_go(FREEZER.only_by_name() or ("",)), False
        if not going and FREEZER.on and (not only or any(frozen(i) for i in only)):
            lost = [it for it in concerned if it.how in ("away", "odd", "refusing", "asking", "runs on")]
            FREEZER.resume(by, only)   # (nothing moves for it: no question)
            if lost:
                yield (f"I've stopped telling {_names(lost)} to pause. {'It was' if len(lost) == 1 else 'They were'} never seen to stand, "
                       f"so look at {'it' if len(lost) == 1 else 'them'}.")
            elif not only:
                yield "There was nothing to let go on. I can act on your machines again."
            else:
                yield f"{_said(concerned)} had nothing to go on with. I can act there again."
            return
        if not going:
            if ready := FREEZER.getting_ready(only):   # (asked for a second time, while it heats up)
                for line in spoken(ready):
                    yield line
            else:
                yield ("Nothing is frozen." if not only else
                       "I can only let go on what I froze myself. Resume it at the machine.")
            return
        if offer is None:
            yield "Letting go on is only for your own watch, unlocked."
            return
        clear = "nobody is at it" if len(going) == 1 else "nobody is at them"
        yield f"Let {_names(going)} go on? Say yes if {clear if any(it.sent_there for it in going) else 'everything is clear'}."
        # (those that were named. With everything asked for, the freeze is over too, but for what still has to be seen to)
        offer(commands.Command("machine_resume_go", label=",".join(it.id for it in going), text=FREEZER.stamp + (_ALL_THE_REST if everything else "")),
              f"let {_names(going)} go on")
        return
    # The yes to one of those: only if nobody has frozen, let go or ended anything since it was asked
    stamp, *jobs = cmd.text.removesuffix(_ALL_THE_REST).split(" ")
    ends = FREEZER.still_ends(dict(job.split("=", 1) for job in jobs), only)
    if stamp != FREEZER.stamp or not FREEZER.live or cmd.kind == "machine_kill_go" and not ends:
        yield "That has changed since I asked, so I did nothing. Ask me again."
        return
    if cmd.kind == "machine_kill_go":
        FREEZER.kill(by, ends)
        await FREEZER.settled(SAY_WITHIN_S)
        for line in spoken(FREEZER.items[i] for i in only if i in FREEZER.items):
            yield line
        return
    waited = [it for it in FREEZER.items.values() if it.latched and it.id not in only and it.how not in ("nothing", "over", "ended", "quiet", "left")]
    if cmd.text.endswith(_ALL_THE_REST):
        FREEZER.resume(by, shown=only)
    else:
        FREEZER.resume(by, only)
    await FREEZER.settled(SAY_WITHIN_S)
    for line in spoken(it for it in FREEZER.items.values() if it.id in only and it.want == "go on"):
        yield line
    # What hasn't gone on with them, and why: nobody is to think that all of it has
    for line in _the_others(waited):
        yield line


def _the_others(waited) -> list[str]:
    from .freeze import FREEZER, sentence, stands
    out = []
    if frozen_yet := [it for it in waited if it.latched and stands(it) and FREEZER.can_resume(it.id)]:
        one = len(frozen_yet) == 1
        out.append(f"{_said(frozen_yet)} {'stays' if one else 'stay'} frozen, in case somebody is at {'it' if one else 'them'}. "
                   "Say resume again when it's clear there.")
    if paused := [it for it in waited if not it.latched and it.how == "paused"]:
        out.append(f"{_said(paused)} {'stays' if len(paused) == 1 else 'stay'} paused, as before.")
    return out + [sentence(it) + (" I keep trying to pause it." if it.how == "away" else "") for it in waited if it.latched and not stands(it)]


_ALL_THE_REST = "+"


def asks_for_all(yes: commands.Command) -> bool:
    """Was that question about everything that is frozen, and not about some of them by their names?"""
    return yes.kind == "machine_resume_go" and yes.text.endswith(_ALL_THE_REST)


def _stands(only: tuple[str, ...]) -> bool:
    """Is all of it frozen already, so that nothing has to be paused before it is asked about?"""
    from .freeze import FREEZER
    return FREEZER.on and FREEZER.in_hand(only)


def _frozen_said(items, lines: list[str], quiet: bool) -> list[str]:
    from .freeze import FREEZER, stands
    if quiet:
        return [*lines, "I'll start nothing until you say resume."]
    if not all(stands(it) for it in items):
        return lines   # (nothing is called frozen that isn't known to be)
    return ["Frozen.", *lines, *(["Say resume when it's clear to go on."] if any(FREEZER.can_resume(it.id) for it in items) else [])]
