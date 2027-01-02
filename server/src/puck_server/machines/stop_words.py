"""The emergency stop out loud (freeze.py): which sentences are one, and what Puck says to them.

    machine_freeze      "Freeze!", "Emergency stop!", "Stop everything!", "Stop Jacques!", "Stop the print."
    machine_resume      "Resume.", "Let Jacques go on."      asked back: "Is everything clear?"
    machine_kill        "Kill it.", "Cancel the print."      paused at once, and then asked: "End it for good?"
    machine_resume_go, machine_kill_go                       ...and the yes to that

A command's label is the machine's id, several of them ("prusa,branzino"), or "" for all. Its text says which words it
was, where they can mean something else as well (Session._a_stop looks at that):

    "bare"      "Freeze.", "Halt!", "Abort!": also a line of a lab entry, or the beginning of one ("Freeze ... the tubes")
    "print"     "Stop the print.": the ringing timer may be called that
    "run"       "Stop the run.", "Pause the robot.", "Stop the machine!": a step of a protocol being dictated. And what is said
                calmly: "Jacques needs to stop."
    "protocol"  "Stop the protocol!": the one that Puck itself reads out, if it is reading one
    "power"     "Cut the power!": Puck can't, and says so
    "off"       "Turn the robot off!": nor that
    "it"        "Stop it!", "Stop, stop, stop!", "Stop both!", "Shut it off!": whatever rings, or whatever Puck itself is in
                the middle of. Freeze and kill are said of tubes like that, and of cells ("Freeze them all.", "Kill it.")
    "said"      said in a longer sentence: "Oh no stop Jacques he's crashing into the rack"
    "still"     "It's still moving!", right after a freeze: once more, and where the real switch is
    "and"       in front of something else that is wanted: "Stop Jacques and help me!"
    "more"      a sentence of its own behind or before something else: "What's the Tm of my primer? Stop everything!", and
                behind what is the matter: "It smells, stop Jacques.", "I forgot the lid, stop it!"
    "cancel"    "Cancel that.", right after a freeze: the freeze, or the job? (That is asked, and nothing else done)

In doubt it is a stop. One too many costs the word "resume", one too few an arm in a rack. Two that a bench has in it all
day are none: a single "stop" (Puck's own: it ends a conversation, a ringing timer), and "freeze the ...", which is a tube
unless it is one of their machines.
"""

from __future__ import annotations

import itertools
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import replace
from functools import lru_cache

from .. import commands, left_over
from . import PRINTERS, Machine, _KIND_WORD, _THE_PRINT, _compiled, _names_for, run_on
from .kinds import halts_of

FREEZE, RESUME, KILL = "machine_freeze", "machine_resume", "machine_kill"
KINDS = frozenset({FREEZE, RESUME, KILL, "machine_resume_go", "machine_kill_go"})
OFFERED = {FREEZE: "freeze", RESUME: "resume", KILL: "end the job on"}   # (behind "Did you want me to")
LONGEST = 160           # characters: a sentence longer than that is no command (machines.parse)
SAY_WITHIN_S = 1.2      # the machines have this long to answer before it is said how they stand

_QUICK = (r"(?:right )?now|right (?:away|there)|(?:right )?this (?:instant|second|minute|moment)|immediately|at once|already|"
          r"quick(?:ly)?|please|puck")
_NOW = rf"(?: (?:{_QUICK}))*"
# ...and behind a machine's name, or the print's, what changes nothing: "Stop Jacques for a second.", "... as soon as possible, man."
# He said "I can't do that on Jacques." (a review, 2027-01-01). (Not behind "freeze" alone: "Freeze for a minute." is a tube's. And
# "for now" comes here as "for": skills.plain.)
_A_MOMENT = r"(?:a|one|1|just a|half a) (?:little |short )?(?:second|sec|minute|min|moment|bit|while|tick)"
_SOON_ONCE = (rf"(?: (?:{_QUICK}|(?:but )?(?:(?:only|just) )?for {_A_MOMENT}|for(?: now|$)|{_A_MOMENT}|straight ?away|asap|as (?:soon|quickly|fast) as (?:possible|you can)|"
         r"instantly|briefly|temporarily|completely|entirely|altogether|first|instead|too|as well|also|anyway|man|dude|"
         r"sir|all ?right|ok(?:ay)?|thanks|thank you|pretty))")
_SOON = f"{_SOON_ONCE}*"
_THEM = (r"(?:everything|every (?:single )?(?:machine|robot)|it all|all of (?:it|them|this|that)|them all|both(?: of them| machines)?|them both|"
         r"all (?:two|2|three|3|four|4|five|5)(?: of them| machines)?|"
         r"(?:all (?:of )?)?(?:the |my |our |your |those |these )?(?:machines|robots))")
_BY_NAME = re.compile(r"\b(?:everything|machines?|robots?|emergency|e[- ]?stop|motors?|movements?|motion|moving|jobs|runs|prints)\b|^all,? (?:stop|halt|freeze|pause)")
_PRINTERS = r"(?:(?:both |all (?:of )?|every )?(?:the |my |our |your )?(?:printers|prints)|every printer)"
_STOP = r"(?:stop|halt|freeze|pause)"
_END = r"(?:kill|cancel|abort|end|terminate)"
_WORK = r"(?:run|protocol|print(?:ing)?(?: job)?|job|program|movement|motion|moving|pipetting|arm|head|axes|motors?)"
# ("the current print", "that failed print", "the pipetting run", and not "the next print")
_ITS = (r"(?:(?:the|that|this|my|our|your|his|her|its)(?: (?!(?:next|last|other|second|timer|alarm|from|for|of|on|in|at|to|with|about|and|or|not|but|if|when|"
        r"after|before|until|the|an?|that|this|my|our|your|his|her|its)\b)[\w'-]+){0,3} )?")
# "Stop the print that's running on the Prusa": of the two printers both stood still (a review, 2027-01-01)
_ON_IT = (r"(?:(?: (?:that'?s|that is|which is))?(?: (?:still|currently|now))?(?: (?:running|going(?: on)?|printing))? (?:on|of|with)|"
          r" (?:that )?(?:i|we|you)(?:'?ve| have)?(?: just)? (?:started|put|sent) (?:on|to))")
_PLEASE = r"(?:,? (?:no|please|wait|oh|just))*"
_FREEZE_ALL = re.compile(rf"{_STOP} {_THEM}{_NOW}|(?:stop|halt) all{_NOW}|(?:everything|all|{_THEM}){_PLEASE},? {_STOP}(?: it)?{_NOW}|hold everything{_NOW}|"
                         rf"(?:(?:i|we) (?:want|need|would like)|get) {_THEM} (?:stopped|halted){_NOW}|(?:make|get) {_THEM} (?:to )?(?:stop|halt){_NOW}|{_THEM} (?:needs? to|ha(?:s|ve) (?:got )?to|must) (?:be (?:stopped|halted)|stop|halt){_NOW}|"
                         rf"(?:e[- ]?stop|emergency (?:stop|halt|freeze|pause|off|shut ?(?:down|off))|(?:stop|halt),? emergency|emergency)(?: {_THEM})?{_NOW}|"
                         rf"(?:hit|press|push|pull|do|use|trigger|activate|make) (?:the |an? |my )?(?:emergency (?:stop|button)|e[- ]?stop)(?: button)?{_NOW}")
# (what is written down of a bench, too: "Turn everything off.", "Stop the motor.")
_SHUT_ALL = re.compile(rf"(?:shut|power) (?:{_THEM}|it|them) (?:down|off){_NOW}|(?:shut|power) (?:down|off) {_THEM}{_NOW}|"
                       rf"(?:turn|switch) {_THEM} off{_NOW}|(?:turn|switch) off {_THEM}{_NOW}|"
                       rf"{_STOP} (?:moving|(?:the |all )?(?:motors?|movements?|motion)){_NOW}")
_AN_EMERGENCY = r"(?:e[- ]?stop|emergency(?: stop)?)"
_FREEZE_ALL_SOON = re.compile(rf"(?:stop|halt|pause) {_THEM}{_SOON}")   # ("Stop everything for a second.")
_MEANT_FOR_MACHINES = re.compile(rf"(?:freeze|emergency stop) {_THEM}{_NOW}|(?:e[- ]?stop|emergency stop){_NOW}")
# (one of them, and which isn't said. Also what is written down of a centrifuge)
_FREEZE_ONE = re.compile(rf"{_STOP} (?:the|my|our) machine{_NOW}|(?:the |my |our )?machine,? (?:stop|halt|freeze){_NOW}|{_STOP} the (?:job|program){_NOW}|"
                         rf"(?:(?:hit|press|push) the )?(?:red button|kill switch|panic button){_NOW}")
# (Puck can't: it freezes them, and says where the power is)
_POWER = re.compile(rf"(?:cut|kill|shut off|turn off|switch off) (?:the |all (?:the )?)?power{_NOW}|(?:turn|switch|shut) the power off{_NOW}|"
                    rf"pull the plug{_NOW}")
# "Freeze!" alone. (Not "freeze it": that is what is done with a lysate.)
_FREEZE_BARE = re.compile(rf"(?:(?:everybody|everyone|i said),? )?(?:freeze|halt|abort)(?:,? (?:freeze|halt|abort|stop|puck|everybody|everyone))*{_NOW}|"
                          r"(?:there(?:'?s| is) (?:a )?)?(?:fire|smoke)(?: in (?:here|the (?:lab|room|building)))?(?:,? (?:fire|smoke|help))*")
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
_FREEZE_PRINT = re.compile(rf"(?:stop|halt|freeze) (?:{_THE_PRINT}|{_PRINTERS}|the (?:nozzle|extruder|print ?head|hot ?end|(?:print |heat(?:ed)? ?)?bed|build ?plate)){_SOON}|"
                           rf"(?:stop|halt|freeze) (?:the )?printing(?: it| that| this)?{_SOON}|"
                           rf"(?:the |my )?print(?:er)?s?{_PLEASE},? (?:stop|halt|freeze)(?:,? (?:stop|halt|freeze|it))*{_NOW}|"
                           rf"(?:make|have|get|tell|ask|(?:i|we) (?:want|need)) (?:{_THE_PRINT}|{_PRINTERS}) (?:to )?(?:stop|halt){_SOON}|(?:make|get) it (?:to )?stop printing{_NOW}|"
                           rf"(?:{_THE_PRINT}|{_PRINTERS}) (?:needs? to|ha(?:s|ve) to|must) (?:stop|halt){_SOON}")
_A_PRINTER = rf"(?:(?:the|my) (?:3d |three d )?printer|{_PRINTERS})"
_PRINTER_OFF = re.compile(rf"(?:turn|switch|shut|power) (?:(?:off|down) {_A_PRINTER}|{_A_PRINTER} (?:off|down)){_NOW}")
_THE_RUN = r"(?:the |that |this |my |his |her |its )(?:run|(?:robot|protocol|pipetting) run|(?:robot(?:'s)? )?(?:arm|gantry|head|pipette head|pipett(?:es?|ing)))"
_FREEZE_RUN = re.compile(rf"{_STOP} (?:{_THE_RUN}|pipetting){_SOON}")
_KILL_RUN = re.compile(rf"{_END} {_THE_RUN}(?: for good)?{_NOW}")
_RESUME_RUN = re.compile(rf"{_ON} {_THE_RUN}{_NOW}")
_THE_PROTOCOL = re.compile(rf"(?:stop|halt|freeze|abort) (?:the |that |this |my )protocol{_NOW}")
_KILL_PRINT = re.compile(rf"{_END} (?:{_THE_PRINT}|{_PRINTERS})(?: for good)?{_SOON}|{_END} (?:the )?printing(?: it| that| this)?{_SOON}|"
                         rf"stop {_THE_PRINT} for good{_NOW}")
# Asked about it: "Did everything stop?" "What's frozen?" ("Is Jacques paused?": machines._status_forms)
_STILL = r"(?:frozen|paused|stopped|held|still|standing(?: still)?)(?: now)?"
_ASKS_ALL = re.compile(rf"(?:what|which(?: of (?:them|my machines|the machines))?|which machines?)(?:'?s| is| are) (?:still )?(?:frozen|paused|held)(?: now| right now)?|"
                       rf"(?:is|are) (?:anything|everything|(?:any|all) of (?:them|it|my machines|the machines)|(?:all )?(?:the|my) (?:machines|printers|robots)) (?:still )?{_STILL}|"
                       rf"(?:did|ha(?:s|ve)(?! .*(?:stop|pause|freeze)$)) (?:everything|(?:all )?(?:the|my) (?:machines|printers|robots)) (?:really )?(?:stop(?:ped)?|paused?|fr[eo]eze|frozen)")
# ("Have the machines stop?" is "stopped" with its end lost. "Have everything stop!" isn't: it was asked about, too, until 2027-01-01.)
_HAVE_THEY = re.compile(r"have (?:everything|(?:all )?(?:the|my) (?:machines|printers|robots)) (?:really )?(?:stop|pause|freeze)")
_ASKS_IT = re.compile(rf"(?:is it|are they) (?:all )?(?:still )?{_STILL}|(?:did (?:it|they)|has it|have they) (?:all )?(?:really )?(?:stop(?:ped)?|paused?|fr[eo]eze|frozen)(?: moving)?|"
                      r"what (?:did you|have you) (?:freeze|frozen|stop|stopped|pause|paused)|did you (?:freeze|stop|pause) (?:it|them|everything|the machines)")
# Said of what has just been frozen, and of nothing else then: asked about like any resume, so one too many does nothing
_TAKEN_BACK = re.compile(r"(?:it(?:'?s| was)|that(?:'?s| was)|just|sorry,?)? ?(?:a )?false alarm|(?:it|that) was (?:an accident|a mistake|"
                         r"by (?:accident|mistake))|i didn't mean (?:that|to(?: do that)?|it)|never ?mind|"
                         r"(?:continue|carry on|go on|keep going|go ahead)")
_WORTH_A_LOOK = re.compile(r"stop|halt|freez|froze|held|still|paus|kill|cancel|abort|\bend\b|terminat|resum|emergency|shut|let |carry on|"
                           r"power|hold every|\boff\b|false alarm|accident|mistake|never ?mind|didn't mean|continue|go on|going|ahead|"
                           r"crash|collid|hitting|\bfire\b|smok(?:e|ing)|burning|stuck|caught|trapped|pinched|jammed|crushed|\bin there\b|button|kill switch|"
                           r"\bhold\b|\bwait\b|\bmov(?:e|ing)\b|leaking|grinding|going (?:crazy|nuts|haywire|berserk)|out of control|noise|the plug|pipetting|"
                           r"\b(?:hands?|fingers?|thumb|sleeve|hair|glove|arms?|wrist|elbow)\b|hit me|\bno$")
# Only yelled, and says nothing. Each of them that wasn't known here cost the stop beside it: "Crap, stop Jacques!", "Ow! Jacques, stop!",
# "Uh oh stop the Prusa", "Stop the Prusa, damn it!", "Stop Jacques, you idiot!" (a review, 2027-01-01). One that is _SCARED means the
# machines with a single "stop" behind it, too.
_DAMN = r"(?:god ?)?dam(?:mit|n(?:ed|it| it(?!'| (?:is|has|was|just(?! (?:stop|halt|freeze)\b)|keeps?|looks?|hit|isn't|won't)\b))?)"
_SCARED = rf"a+h+|a+r*gh+|ow+|ouch|yikes|e+k|uh[ -]?oh|crap|help|omg|{_DAMN}"
_YELP = rf"{_SCARED}|u+gh+|oops|whoops|hell|man|dude|boy|dear|jee+z|geez|gosh|(?:hold|hang|come) on|(?:hold|hurry) up|(?:watch|look) out"
_WELL = r"yes|yeah|yep|right|well|look|listen|careful|sorry|um+|uh+"
_FOR_GODS_SAKE = r"for (?:god|christ|heaven|goodness|pete|fuck)'?s'? sake"
_YOU_IDIOT = (r"you (?:(?!stop|can|could|should|have|need)[\w-]+ ){0,2}(?:idiot|moron|fool|bastard|jerk|bitch|asshole|monster|maniac|thing|machine|robot|"
              r"piece of (?:shit|crap|junk|garbage))")
# What stands beside a shout, and is no other wish: "No, no, stop! Freeze!", "Puck, freeze!" (Each round is taken whole, "(?>": "now" twenty-six times
# was tried as "right now" in every way there is, and the whole server stood still for a minute.)
_BESIDE = re.compile(rf"(?:(?>(?:{_QUICK}|{_YELP}|{_WELL}|no|oh|god|my|shit|fuck|hey|stop|wait|asap|me|whoa|woah|hurry|freeze|halt|i said|"
                     rf"up|emergency|it|just|jesus|christ|everybody|everyone|guys|(?:do )?you (?:hear|understand)(?: me)?|are you listening|where (?:he|she|it)(?:'?s| is| stands)|{_FOR_GODS_SAKE}|{_YOU_IDIOT})\b[ ,]*))+")
# ...and why somebody shouts: "Freeze, it's crashing into the rack!" (and not "Freeze, thaw cycles are bad for enzymes.")
_TROUBLE = re.compile(r"\b(?:crash\w*|hit(?:s|ting)?|collid\w*|collision|smok\w+|burn\w*|(?:on )?fire|jam\w*|stuck|leak\w*|"
                      r"spill\w*|wrong|break(?:s|ing)?|broke\w*|fall(?:s|ing)?|grind\w*|(?<!by )hand|finger|danger\w*|help|hurry|"
                      r"loose|tangl\w*|spaghetti|came off|coming off|not (?:right|clear|sticking|moving))\b")
# (and what tells that a stop is for now, where it could as well be a plan: commands._for_now, is_a_plan)
IS_WRONG = re.compile(_TROUBLE.pattern + r"|\b(?:smell\w*|stink\w*|noise|string(?:s|y|ing)|clog\w*)\b")
# "Stop it!", "Stop him!", "Stop, stop, stop!", "Stop right now!", "Oh no, stop!" A single "Stop." is Puck's own, and so is
# "Please stop."
_CRY = rf"(?>(?:no|oh|hey|please|now|wait|whoa|woah|god|my|jesus|christ|shit|fuck|quick|quickly|puck|i said|{_FOR_GODS_SAKE}|{_YELP})[ ,]+)*"
_STOP_IT = re.compile(rf"{_CRY}(?:stop|halt) (?:it|him|her|them(?: both| all)?|both(?: of them)?|the two of them|that|this|(?:the|that|this) thing)(?: (?:now|please|immediately|at once|right now|stop|it|puck))*|"
                      rf"{_CRY}stop(?:[ ,]+(?:no|now|it|please|puck|just))*(?:[ ,]+stop)+(?:[ ,]+(?:no|now|it|please|puck))*|"
                      rf"{_CRY}(?:stop|halt) (?:right (?:now|there|away)|now|immediately|at once|this instant)(?: (?:now|please|puck))*|"
                      rf"(?:(?:no[ ,]+){{2,}}|(?:(?:(?:oh|no)[ ,]+)*(?:my god|god|jesus|christ|shit|fuck|{_SCARED})[ ,]+)+(?:no[ ,]+)*|oh[ ,]+no[ ,]+|i said[ ,]+|(?:everybody|everyone)[ ,]+)"
                      r"(?:please[ ,]+)?stop(?:[ ,]+(?:now|it|please))*|"
                      rf"{_CRY}stop what(?:ever)? (?:you|he|she|it|they)(?:'?re|'s| are| is) doing(?: right now| now)?|"
                      rf"{_CRY}make (?:it|him|her|them|that) (?:all )?stop(?: now| please)*|"
                      rf"{_CRY}(?:(?:don't|do not) move|(?:nobody|no ?one) moves?|(?:stand|hold) still)(?:[ ,]+(?:it|now|please|don't move|freeze|stop))*")
# A single "Stop!", beside words that say what is wrong with a machine (_about_a_machine): "Jacques is crashing, stop!"
_STOP_ONCE = re.compile(rf"{_CRY}(?:stop|halt)(?:[ ,]+(?:now|please|puck))*")
_ITS_PARTS = re.compile(r"\b(?:machine|arm|robot|gantry|pipette|deck|(?:tip ?)?rack|labware|printer|print|nozzle|extruder|hot ?end|"
                        r"(?:heat ?|print )?bed|filament|resin|vat|build plate|spaghetti)\b")
# (an arm of the robot's own is his)
_HAND = (r"(?:(?:my|his|her|their|your|somebody's|someone's) (?:left |right )?(?:hands?|fingers?|thumb|sleeve|hair|glove)|"
         r"(?:my|her|their|your|somebody's|someone's) (?:left |right )?(?:arms?|wrist|elbow))")
# "Help, my hand!", "Stop, stop, my hand!"
_MY_HAND = re.compile(rf"(?:(?:stop(?: it)?|halt|no|{_SCARED}) )+{_HAND}{_NOW}")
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
_GOES_WRONG = (r"(?:(?:'?s| is|'re| are)(?: (?:just|now|totally|about to|going to|gonna))* (?:crash(?:ing)?|collid(?:e|ing)|"
               r"hit(?:ting)? (?:the|a|an|my|something|itself|everything)|(?:on|catching|catch) fire|smoking|burning(?! through)|"
               r"grinding|out of control|going (?:crazy|nuts|haywire|berserk)|making (?:a|an|this|that) (?:terrible|horrible|awful|loud|bad|nasty) (?:noise|sound))\b|"
               r"(?:'?s| has)?(?: just (?:crashed|caught fire)| caught fire)\b)")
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
_NOT_NOW = re.compile(r"\b(?:once|temperature|temp|target|limit|every time|always|usually|sometimes|keeps?|again and again|when(?:ever)?|if|because|"
                      r"yesterday|earlier|before|last|was|were|on (?:the )?wi-?fi|slow\w*|(?:at|by|for) \d+)\b")
# Said in anger or in fright, and no part of what is meant
_OATH = re.compile(rf"\b(?:{_DAMN}|fucking|freaking|frigging|bloody|stupid|blasted|darn(?:ed)?|"
                   r"what the (?:hell|fuck|heck)|holy (?:shit|crap|cow))\b[ ,]*")
_THAT_MACHINE = re.compile(r"\b(?:that|this) (?=(?:(?:3d|three d|resin|liquid) )?(?:robot|printer|machine|handler)\b)")
_TWICE = re.compile(r"((?:stop|freeze|halt|kill|emergency) .*\w)(?:,? \1)+")   # ("Stop everything stop everything!")
_AGAIN = re.compile(r"\b([\w'-]+(?: [\w'-]+){0,5}?)(?:,? \1\b)+| -+(?= )")   # ("Jacques stop Jacques stop!", "The Prusa, the Prusa, stop!", and "Stop - Jacques!")
# In front of a stop, in one go with it: "Oh no stop Jacques", "I need you to stop the robot", "can somebody stop the print"
# (Somebody is asked to: "Will Jacques stop?" stopped him. A review, 2027-01-01. And of "right away" skills.plain leaves "away".)
# ("Somebody has to stop Jacques!", "I'm telling you to stop Jacques!", "Can't you stop him?": none of them was heard until 2027-01-02)
_ASKING = (r"(?:why (?:don't|won't|can't) (?:you|we)|(?:can't|won't|couldn't) (?:you|somebody|someone|anybody)|help (?:me|us)(?: to)?|i(?:'?m| am) (?:asking|telling|begging|ordering) you(?: to)?|i (?:beg|order) you(?: to)?|"
           r"(?:somebody|someone) (?:has|needs|ought|better)(?: to)?|try (?:to|and)|it(?:'?s| is) (?:high )?time to|is it possible to|(?:may|might|can) i ask you to|be so kind (?:and|as to)|do(?: please| just)?$)")
_BEFORE_IT = re.compile(rf"(?:(?>(?:{_ASKING}(?= |$)|{_QUICK}|{_YELP}|{_WELL}|emergency|away|asap|no|oh|god|my|shit|fuck|hey|wait|whoa|woah|hurry|up|just|jesus|christ|"
                        r"stop(?: (?:it|him|her|them|that)\b)?|make (?:it|him|her|them)|what(?:'?s| is| are|'re) (?:you|he|she|it|they) doing|"
                        r"okay|ok|and|so|everybody|everyone|guys|i (?:(?:just|already) )?(?:said|told you(?: to)?|asked you(?: to)?|keep (?:saying|telling you(?: to)?))|(?:i|we)(?:'d)?(?: really)? (?:need|want|have|like|got)(?: (?:you|somebody|someone))? to|"
                        r"(?:can|could|will|would) (?:you|somebody|someone|anybody|we)|(?:do you think|i don'?t suppose|any chance) (?:you|somebody|someone) (?:could|can)|somebody|someone|let's|"
                        r"(?:(?:i|we|you)(?:'ve)? )?(?:gotta|got to)|(?:we|you|somebody|someone) (?:should|must)|i must|(?:i|we|you)(?:'?d| had)? better|"
                        rf"{_FOR_GODS_SAKE}|you (?:need|have) to|go(?: and)?|i think(?= (?:we|you|somebody|someone)\b))(?: |$)))+")
# ...and behind one, the reason: "stop Jacques he's crashing into the rack". What names a time or a place is for later, or
# about something else ("stop the print at layer fifty", "freeze everything in the box").
_WHY = re.compile(r"(?:because|'?cause|cuz|since|before(?= (?:it|he|she|they|i|we|you|some(?:thing|body|one)|any(?:thing|body|one)|the|that|this|my|his|her|our)\b)|"
                  r"or(?! (?:not|don't|what)\b)|it|it's|its|he|he's|his|she|she's|they|they're|there|there's|that(?:'?s| is| was| isn'?t| wasn'?t| looks?| sounds?)|this|the|my|"
                  r"both|all(?! (?:the time|day|night|week|along)\b)|every(?:thing|body|one)(?:'s)?|"   # ("stop jacques both plates are on the floor")
                  r"what (?:was|is) that(?= (?:noise|sound|smell)\b|$)|did you (?:see|hear)|something|somebody|someone|nothing|people|i|i'm|we|we're|you're|let me|give me|wait|hang on|hold on|please|now|quick|quickly|hurry|oh|no|god|look|what's|"
                  r"(?:but )?(?:sorry|slowly|gently|carefully|(?:don't|do not)\b(?! do (?:it|that)\b)(?!.*\b(?:now|yet)\b))|"   # ("... but don't home him")
                  r"from (?:moving|going|running|printing|crashing|doing)|immediately|right)\b")
# What has to be done before something else is no shout: "You have to stop the robot before you open it." (it stood still: a review,
# 2027-01-01), and not "We have to stop it before it hits the rack.", nor "I need you to stop it before I open it."
_FIRST_OF_ALL = re.compile(r"\b(?:have|has|need|needs|got|gotta|want|like|should|must|better)\b(?! (?:you|somebody|someone) to\b).*"
                           r"(?:\bbefore (?P<what>(?:i|we|you|(?!\w*thing\b)\w+ing|every|each)\b.*)|\bfirst\W*$)")
_OR_ELSE = re.compile(r"\b(?:lose|ruin|waste|damage|destroy|hurt|burn|kill|miss|run out)\b")
HAPPENS = re.compile(r"\b(?:it|he|she|something|there)(?:'?s| is| \w+s)\b")   # ("..., it smells!")
# ("Stop the print the first layer isn't sticking", "Stop Jacques he's crashing into slot 3": a layer, and a number, are no time)
_LATER = re.compile(r"\b(?:(?:at|in|by|for|before|around|from|to) \d+|(?:at|on|in|by|for|before) (?:the )?(?:\w+ )?layers?|layers? \d+|"
                    r"percent|minutes?|hours?|seconds?|o'clock|noon|midnight|morning|evening|tonight|tomorrow|today|"
                    r"when|whenever|once|until|till|after|if|unless|in case|later|next(?! to)|time|timer|and|then|for (?:a|one|two|three|"
                    r"four|five|ten|twenty|thirty))\b")
# ("Stop Jacques, I need a minute.": that is no time either)
_ASIDE = re.compile(rf"\b(?:i need|we need|give (?:me|us)|wait|hold on|hang on|just) {_A_MOMENT}\b")
# ("Stop, print the case on the Prusa." is no stop of a print. "Stop print the nozzle is clogged" is)
_STOP_PRINT = re.compile(rf"(?:{_STOP}|{_END}) (?:(?:that|this|it) )?print(?:er)?")
_A_THING_TO_PRINT = re.compile(r"(?:the|a|an|my|our|your|his|her|this|that|another|one|two|three|it)\b(?!')(?!.*\b(?:is|are|was|has|ran|came|keeps?|looks?|\w+n't)\b)")
_IF = re.compile(r"(?:if|when|whenever|in case|unless|once|after|before|should|what|why|how|did|does|do|is|are|was)\b")
_AND_IF = re.compile(rf"(?:(?:you know|i mean|by the way|like i said|no|well|ok|okay|so|and|but|oh|also|anyway|yeah|yes|look|listen) )*{_IF.pattern}")   # ("I mean if it crashes, stop Branzino.")
# "The Prusa? No.": that one isn't meant, and nothing is shouted. It was frozen for it (a review, 2027-01-01). "Jacques, no!" is a shout.
_NOT_THAT_ONE = re.compile(rf"(?!.*\b(?:{_STOP}|{_END})\b)[^.!?]*\?(?:\W*\b(?:no|nope|nah)\b)+[\s.,]*", re.I)
# What is only a question with a question mark behind it: "We should stop the print?", "Jacques needs to stop?"
_OUGHT = re.compile(r"(?:i think )?(?:i|we|you|somebody|someone)(?:'?d| had)? (?:should|must|better)\b|"
                    rf".*\b(?:needs to|(?<!\bi )(?<!\bwe )(?<!\byou )need to|has (?:got )?to|must) (?:(?:{_STOP}|{_END})\b|be (?:stopp|halt)ed\b)")
# Said in so many words, and not shouted. (In a lab entry that is a line of it, as "Pause the robot." is.)
_CALMLY = re.compile(rf"\bpause\b|\bwait\b|\b(?:needs? to|ha(?:s|ve) (?:got )?to|must) (?:(?:{_STOP}|{_END})\b|be (?:stopp|halt)ed\b)|(?:i|we) (?:want|need|would like)\b")
_IT_HAS_TO = re.compile(r"^(?:i|we|get) |\b(?:needs? to|ha(?:s|ve) (?:got )?to|must) (?:be )?(?:stop|halt)|\bbe (?:stopp|halt)ed\b")   # ("Everything must stop.", "Jacques has to be stopped before ...": a line, in an entry)
_SMOKES_OR_BURNS = re.compile(r"\b(?:fire|smoke)\b", re.I)
# What is also done with tubes, and bacteria ("Stop all the timers!": with those). ("We should freeze everything." is, and "We should stop both." is about anything)
_NEEDS_TROUBLE = re.compile(rf"(?:freeze|kill|cancel|end|terminate|abort) (?!.*\b(?:machines|robots)\b){_THEM}|.*\bfreeze|(?:stop|halt) all")
_WE_SHOULD = re.compile(r"\b(?:should|must|better|gotta|got to|think)\b")


def _one_forms(name: str, kind: str) -> dict[str, str]:
    """The three of them about one machine, by its name."""
    n = rf"(?:the |my |our )?{name}{_KIND_WORD}(?:'?s|')?"
    called = rf"{n}(?:,? (?:no|please|wait|oh))*[,:]?"
    job = rf"{_ITS}{_WORK}"
    stop = r"(?:stop|halt|freeze)" if kind in PRINTERS else _STOP   # ("pause the Prusa": an act of Puck's own, said first)
    # ("The Prusa, stop the print." is that one's, and "Jacques, stop the print." isn't his)
    its_job = rf"{_ITS}(?:{'print(?:ing)?(?: job)?' if kind in PRINTERS else 'run|protocol|pipetting|arm'}|job|moving)"
    off = r"(?:turn|switch|shut|power)"
    # ("Jacques, you have to stop!", "The Prusa, would you stop!")
    asked = r"(?: (?:(?:can|could|would|will) you(?: please| just)?|you (?:(?:have|need|got|ought) to|must|should|gotta|better)|i (?:need|want) you to|i(?: just| already)? (?:said|told you to)))?"
    return {   # (_SOON and _NOW once each: they are long, and these are made for every name)
        FREEZE: rf"(?:{stop} {n}(?: {job})?|(?:on )?{called}{asked} {stop}(?: (?:it|that|this|{its_job}))?(?:,? {stop}(?: it)?)*|"
                rf"bring {n} to a (?:stop|halt|standstill)|put {n} on hold|"
                rf"(?:stop|halt)(?: (?:it|that|this))?,? {n}|(?:tell|make|have|get|ask|let) {n} (?:to )?{stop}(?: {its_job})?|"
                rf"(?:{n} (?:really )?(?:needs to|has (?:got )?to|must)|(?:i|we) (?:want|need|would like) {n} to) {stop}(?: {its_job})?|"
                rf"(?:i|we) (?:want|need|would like) {n} (?:stopped|halted|frozen)|(?:get|have) {n} (?:stopped|halted)|{n} (?:really )?(?:needs to|has (?:got )?to|must) be (?:stopped|halted)|"
                rf"{stop} {job}{_ON_IT} {n}|{stop} what(?:ever)? {n} is doing){_SOON}|"
                rf"(?:{called} (?:no|don't move|stand still|(?:hold (?:still|on|it)|wait)(?: {_A_MOMENT})?)|"
                rf"(?:hold(?: (?:on|still|it))?|stand still|don't move),? {n}|{called} (?:(?:hit|press|push) (?:the )?)?{_AN_EMERGENCY}(?: button)?|"
                rf"(?:(?:hit|press|push|pull|use|do) (?:the |an? )?)?{_AN_EMERGENCY}(?: button)?(?:,? (?:on|for))?,? {n}|"
                rf"{off} {n} (?:off|down)|{off} (?:off|down) {n}|(?:cut|kill) the power (?:on|of|to|for|from) {n}|"
                rf"{n}(?:(?:'?s| is) not stopping| isn't stopping| won't stop)){_NOW}|{n}(?:{_GOES_WRONG}|{_LEAKS}|{_HAS_ME}\b)(?: .*)?",
        KILL: rf"(?:{_END} (?:{n}(?: {job})?|{job}{_ON_IT} {n}|what(?:ever)? {n} is doing(?! for good))|"   # (that is Puck's own question)
              rf"(?:on )?{called} (?:(?:kill|cancel|abort|terminate)(?: (?:it|that|this))?|{_END} {its_job})|"
              rf"(?:(?:tell|make|have|get) {n} (?:to )?|{n} (?:needs to|has (?:got )?to|must) )(?:cancel|abort)(?: {its_job})?)(?: for good)?{_SOON}|"
              rf"(?:stop|end) {n} for good{_NOW}",
        RESUME: rf"(?:{_ON} (?:{n}(?: {job})?|{job}{_ON_IT} {n})|let {n} go(?: on| again)?|{n},? (?:resume|go on|carry on)){_NOW}",
    }


def _held(known: Iterable[Machine]) -> list[Machine]:
    return [m for m in known if halts_of(m.kind) is not None]


def parse(said: str, known: list[Machine], text: str = "") -> commands.Command | None:
    """Is this sentence (as skills.plain gives it; text: as it was heard, with its marks) about stopping their machines?
    Never when they have none that can be."""
    from . import whom
    if _LEFT_OUT.search(said) is not None and len(text) <= LONGEST and (right := whom.put_names(text, known, _held(known))) != text:
        said, text = _plain(right), right   # ("Stop everything but the Prussia!")
    return _and_those(_says_so(said, known, text), known, text or said)


# ("jacques is leaking stop everything", "jacques is leaking emergency stop": he stood still, and nobody else. Also in 1.47.3)
_EVERYTHING = re.compile(r"\b(?:(?:stop|halt|freeze) (?:everything|it all|all of (?:them|it|this|that)|all (?:the |my |our )?machines|them all|(?:every|each) (?:one of them|machine)|the whole (?:lot|lab|thing))|emergency stop)"
                         rf"(?:{_SOON_ONCE}|\s+(?:hey|stop|already|i said|will you|would you|do it|or else|this instant))*"
                         r"(?:\s+before (?:something|anything|it|he|she|they|somebody|someone|we|i)\b[^.,!?;:]*)?\s*(?=$|[.,!?;:])", re.I)
_ANY_STOP = re.compile(rf"\b(?:{_STOP}|{_END}|hold|shut|switch|turn|cut|emergency)\b", re.I)
_BOTH_OF_THEM = re.compile(r"[\s,.!]both(?: of them)?(?:,? (?:now|please))*\W*$", re.I)
_LEFT_OUT = re.compile(r"\b(?:stop|halt|pause|freeze|kill)\b.*\b(?:but|except|not|leave|let|keep)\b")


def _and_those(cmd: commands.Command | None, known: list[Machine], text: str) -> commands.Command | None:
    """"Stop Jacques, the Prusa, what was that?": with more behind them, the second one went on, and not a word about it (also in 1.47.3: whom.besides). And "Did you see that?
    Stop the Prusa. No, not the Prusa, Jacques!" is what it is without its first sentence."""
    from . import whom
    if cmd is None or cmd.kind != FREEZE or len(text) > LONGEST:
        return cmd
    order = _an_order(text)
    if not cmd.label:
        # ("Jacques is jammed, the Prusa is leaking, stop them both!")
        both = order is not None and re.search(r"\b(?:both|two)\b", text[order[0]:order[1]], re.I) is not None and _IT_HURTS.search(text.lower()) is None and _IN_THERE.search(text.lower()) is None
        if not both and _BOTH_OF_THEM.search(text) is not None and len(two := {m.id: m for m in whom.ordered(text, known, _held(known))}) == 2:
            return replace(cmd, label=",".join(two))   # ("Stop Jacques and the Prusa, both of them!": the third one stood still as well)
        return replace(cmd, label=",".join(m.id for m in whom.meant(text, *order[:2], known, _held(known), "them")[0])) if both else cmd
    if _IT_HURTS.search(text.lower().replace("\u2019", "'")) is not None:
        return replace(cmd, label=_all_but_those(text, known))   # ("Stop Jacques! My hand is in there.": whichever is named. With the hand in front it was so already)
    if (m := _BUT_ONE.search(_plain(text))) is not None and (most := _whole(m[0], known, _held(known))) is not None and most.kind == FREEZE and most.label:
        return replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *ids(most)))))   # ("The arm is hitting the door stop everything but the Prusa, what was that?")
    if (ones := whom.everything(text, known, _held(known), ids(cmd), _EVERYTHING)) is not None:
        return replace(cmd, label=",".join(ones))
    if order is not None and re.fullmatch(r"(?:stop|halt)(?: (?:it|that|this))?", text[order[0]:order[1]], re.I) is not None and _ANY_STOP.search(rest := text[order[1]:].lstrip(" .,!?;:")) is not None and \
            (own := _hears(rest)) is not None and own.kind == FREEZE and own.label:
        order = None   # ("Stop, stop! Halt Branzino!": a cry, and the order comes behind it. In a draft all of them stood still for it, or one of two went on)
    for begin, end, ones in whom.spots(text, known, _held(known)) if order is not None and re.fullmatch(r"(?:stop|halt)", text[order[0]:order[1]], re.I) is not None else ():
        said = re.fullmatch(r"\s+(?P<asked>(?:(?:please|just|now|must|should|(?:has|have|needs?|got|ought) to|you|(?:can|could|would|will) you|i (?:said|need you to|want you to|told you to))\s+)*)", text[end:order[0]], re.I)
        if said is not None and (re.search(r"\b(?:make|get|have|tell|let)\s+$", text[:begin], re.I) is not None or re.search(r"(?:^|[.!?;,]\s*)$", text[:begin]) is not None and ({*(m.id for m in ones)} <= {*ids(cmd)} or said["asked"]) or said["asked"] and _tells(text[:begin].strip(), mark=False)):
            cmd = replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *(m.id for m in ones)))))
            order = None   # ("Resume the Prusa. Jacques stop.": that is said to him. "The arm is hitting the door. The Prusa should stop!": to that one, and he does it)
            break
    if order is not None:
        cmd = _for_whom(cmd, text, order, known)
        if not cmd.label:
            return cmd   # (all of them, and not "all of them and Jacques", which would be him alone: "Jacques is leaking, stop him and it!")
    held, begin = _held(known), re.search(r"\b(?:stop|halt|freeze)\b", text, re.I)
    if begin is not None:
        marks, behind = list(re.finditer(r"[.!?;]+\s+", text[:begin.start()])), list(re.finditer(r"[.!?;,]+\s+", text[begin.end():]))
        # ("Stop Jacques, I mean the Prusa, is he okay?")
        for part in [text[m.end():] for m in marks[-1:]] + [text[:begin.end() + m.start()] for m in behind[1:][-2:]]:
            again = _says_so(_plain(part), known, part)
            if again is not None and again.kind == FREEZE and again.label:
                cmd = replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *ids(again)))))
    more = [] if cmd.text == "print" else [one.id for one in whom.besides(text, known, held, ids(cmd)) if one in held]
    return replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *more)))) if more else cmd


def _all_but_those(text: str, known: list[Machine]) -> str:
    """Everything, as the label of a stop, but for what is to go on: "My hair is caught, stop the robot, leave the Prusa on!"."""
    from . import whom
    on, held = whom.let_go_on(text, known, _held(known)), _held(known)
    return ",".join(left) if on and (left := [m.id for m in held if m.id not in on]) else ""


def _says_so(said: str, known: list[Machine], text: str = "") -> commands.Command | None:
    if not said or not _WORTH_A_LOOK.search(said):
        return None
    held = _held(known)
    if not held:   # (nothing to stop, and not the language model's either: it can't, and may say that it did)
        return commands.Command(FREEZE) if _MEANT_FOR_MACHINES.fullmatch(said) else None
    said = _calmer(said)
    if text.rstrip().endswith("?") and _HAVE_THEY.fullmatch(said):
        return commands.Command("machine_all", text="frozen")
    if is_none(said, text):
        return _among(known, held, text)   # ("We should check the run. Jacques, stop?": that mark is another's)
    if (cmd := _corrected(said, known, held) or _but_not_that(said, known, held)) is not None:
        return _the_one_named(cmd, said, known, held)   # ("The vat is leaking, just stop Branzino.")
    if (cmd := _whole(said, known, held)) is not None:
        return None if text.rstrip().endswith("?") and _states(said) else _the_one_named(cmd, said, known, held)
    # More than one thing said, and one of them is a shout: "Stop, stop! Freeze everything!", "Freeze, it's crashing!"
    for marks in (r"[.!?;:]+", r"[.,!?;:]+"):   # ("No! Jacques, stop!": its comma is inside of it)
        pieces = [p for p in (_plain(p) or p.strip().lower() for p in re.split(marks, text) if p.strip()) if p]
        if not 2 <= len(pieces) <= 8:
            continue
        found = [(p, None if _states(p) else _whole(p, known, held)) for p in pieces]
        if any(cmd is not None and cmd.label for _, cmd in found):   # ("Emergency! Stop Jacques!": him)
            found = [(p, cmd) for p, cmd in found if re.fullmatch(_AN_EMERGENCY, p) is None]
        stops = [cmd for _, cmd in found if cmd is not None and cmd.kind == FREEZE]
        # ("Stop Jacques, the Prusa, everything!")
        named = {p: more for p, cmd in found if stops and cmd is None and (more := _whole(f"stop {p}", known, held)) is not None}
        # ("Jacques! Abort!", "On the Prusa: stop the print!": that one alone. A review, 2027-01-01: everything stood still)
        its = {i for more in named.values() for i in ids(more)}
        if its and all(cmd.text in ("bare", "print", "it") and (not cmd.label or its <= {*ids(cmd)}) for cmd in stops) and not _SMOKES_OR_BURNS.search(text):
            stops = []
        stops += named.values()
        others = [p for p, cmd in found if (cmd is None or cmd.kind != FREEZE) and p not in named]
        rest = " ".join(others)
        trouble = (_TROUBLE.search(rest) or _HAZARD.search(rest)) is not None and not any(_AND_IF.match(p) for p in others)
        if stops and (not rest or _BESIDE.fullmatch(rest) or trouble):
            which = dict.fromkeys(i for cmd in stops for i in cmd.label.split(","))
            words = {cmd.text for cmd in stops}
            return commands.Command(FREEZE, label="" if "" in which else ",".join(which),
                                    text=words.pop() if not trouble and words in ({"bare"}, {"it"}) else "")
    return _within(said, known, held, text) or _among(known, held, text) or _behind_a_comma(known, held, text)


# ("Jacques hit the lid and stopped.", "..., luckily Tom stopped him.", "... but I managed to stop him.": it is over. Not "..., I want him stopped!")
_IS_TOLD = re.compile(r"\b(?:and|but|so|then|because|luckily|fortunately|finally|thankfully|until|till|when)\b(?:(?!\b(?:want|wants|need|needs|get|have|like|be|must|should|can|could|would|will|please|hasn|haven|never|nobody|not)\b)[^.!?;])*\b(?:stopped|paused|froze|"
                      r"(?:managed|was able|were able|tried|had|remembered|hurried|ran) to (?:stop|halt|pause|freeze))(?: (?:him|her|it|them|everything|both|(?:the |my )?[\w-]+(?= (?:again|in time|already|just in time)\b|\W*$)|(?:by )?(?:himself|itself|herself)|again|in time|already|just in time))*\W*$|"
                      # (... "Jacques hit the lid, did Tom stop him?")
                      r"(?<!n't )(?<!n\u2019t )\b(?:did\s+(?:(?:the|my)\s+)?[\w-]+(?<!\byou)\s+(?:just\s+|already\s+|ever\s+)?(?:stop|pause)|(?:has|have|had|who|whether)\s+(?:(?:the|my)\s+)?(?!to\b)[\w-]+(?<!\byou)\s+(?:just\s+|already\s+|ever\s+)?(?:stopped|paused)) (?:him|her|it|them)\b(?: (?:already|yet|in time))?\W*$", re.I)
# ("Jacques hit the lid, did Tom stop him?", "has anybody stopped him": that is asked, and no order)
_DID_THEY = re.compile(r"\b(?:did|has|have|had|who|whether|if)\s+(?!(?:can|could|will|would|to|better)\b)(?:(?:the|my)\s+)?[\w'-]+\s*(?:just\s+|already\s+|ever\s+)?$", re.I)


def is_none(said: str, text: str) -> bool:
    """Is it none for its marks ("The Prusa? No.", "We should stop the print?")?"""
    return _NOT_THAT_ONE.fullmatch(text.strip()) is not None or _IS_TOLD.search(text) is not None and re.search(r"\b(?:stop|halt|freeze|pause|kill|emergency|shut|cut|switch|turn)\b", _IS_TOLD.sub("", text), re.I) is None or text.rstrip().endswith("?") and _OUGHT.match(said) is not None and \
        not _SMOKES_OR_BURNS.search(text)


def is_a_plan(text: str) -> bool:
    """"I need to stop Jacques before I leave today.": no order, whatever is left of it without its "I need to" (commands.parse_one)."""
    m = _FIRST_OF_ALL.search(said := text.lower())
    what = m["what"] or "" if m is not None else ""
    return m is not None and not (IS_WRONG.search(said) or HAPPENS.search(what) or _OR_ELSE.search(what)) or _ASKS_TO_PAUSE.search(text) is not None


# ("Pause the print, he said.", "Pause the Prusa and stop Branzino.": one act, and one stop. "..., but don't stop it" is no stop)
_NO_PAUSE = re.compile(rf"\b(?:says?|said|told|asked)\b|(?<!n't )(?<!\bnot )(?<!never )(?<!\bof )(?<!than )\b(?:stop|halt|freeze|{_END})\b")
# ("We have to pause the Prusa, or should we wait?", "I want to pause the Prusa. What do you think?": that can wait for the answer)
_ASKS_TO_PAUSE = re.compile(r"\b(?:ha(?:ve|s)|needs?|want|got|gotta|like)\b(?!.*\b(?:can|could|will|would) you\b)[^.!?]*\bpause\b[^.!?,;]*[.!?,;]+"
                            r"(?!\W*(?:please|okay|ok|now|puck|thanks|thank you)\b)\W*\w.*\?\W*$", re.I | re.S)
_TO_DO_TOO = re.compile(r"(?:help me|(?:(?:i|we|you)(?:'?d)? )?(?:wanna|gotta|should|must|(?:want|need|have|like|got) to)) (?P<do>.+)", re.I)


def pausing(said: str, known: list[Machine], text: str) -> commands.Command | None:
    """"Something smells, pause the print.", "Pause the Prusa right away.", "Pause both printers.": an act of Puck's own, and no
    emergency, in all the words that a stop is said with (a review, 2027-01-01: the model had them, which can't)."""
    if not re.search(r"\bpause\b", text, re.I) or _NO_PAUSE.search(said) or _ASKS_TO_PAUSE.search(text):
        return None
    pieces = [p.strip().lower() for p in re.split(r"[.!?,;:]+", text) if p.strip()]
    if pieces and _calls_somebody(pieces[0]) and not re.match(r"[^.!?,;:]*[.!?]", text):
        return None   # ("Dave, pause the print.": a stop would be one, whoever it is for)
    for piece in pieces:   # ("Pause the print! Resume the Prusa.", "We have to cancel the gel timer, pause the Prusa.": two things)
        do = m["do"] if (m := _TO_DO_TOO.fullmatch(piece)) is not None else piece
        if "pause" not in piece and _BESIDE.fullmatch(piece) is None and commands.parse(do) is not None:
            return None
    if (m := _RATHER.fullmatch(said)) is not None:
        if _whole(f"stop {m['meant']}", known, _held(known)) is not None:
            said = text = f"pause {m['meant']}"
        elif m["meant"].startswith(("the ", "my ", "our ")):
            return None   # ("Pause the Prusa, no, the protocol.")
    said, text = (re.sub(r"\bpause\b", "stop", words, flags=re.I) for words in (said, text))
    cmd = parse(said, known, text)
    which = ids(cmd) if cmd is not None and cmd.kind == FREEZE else ()
    if any(m.id in which and m.kind not in PRINTERS for m in known):
        from . import whom
        which = tuple(m.id for m in whom.ordered(text, known, _held(known)))   # ("jacques dropped the plate pause the prusa it's leaking")
    if not which or any(m.id in which and m.kind not in PRINTERS for m in known):
        return None
    named = {m.id: [n.removesuffix("er") for n in _names_for(m, known)] for m in known if m.kind in PRINTERS}
    named = {i: names for i, names in named.items() if any(n in said for n in names)}
    if not re.search(r"\b(?:both|all|every|printers|prints)\b", said):
        if not named:
            return commands.Command("machine_act", text="pause")   # (whichever is printing: machines._act looks)
        if (its := [i for i in which if i in named]) and len(its) < len(which):
            if any("pause" in piece and n in piece for piece in pieces for i in its for n in named[i]):
                return None   # ("Pause the Prusa, pause the print.": two acts)
            which = its   # ("Pause the print, the Prusa is making noise.")
    for_all = None
    for mid in reversed(which):
        for_all = commands.Command("machine_act", label=mid, text="pause", then=for_all)
    return for_all


def _plain(text: str) -> str:
    from ..skills import plain   # (skills imports commands, which imports machines lazily)
    return _calmer(plain(commands.strip_wake(text) or "") or "")


def _calmer(said: str) -> str:
    """Without what fright adds to it: "Stop that damn robot!", "Stop everything stop everything!"."""
    said = _AGAIN.sub(lambda m: m[1] or "", _THAT_MACHINE.sub("the ", _OATH.sub("", said))).strip(" ,")
    return said.removesuffix(" and") if said.endswith("please and") else said   # ("Stop Jacques, please and thank you.": skills.plain takes the thanks)


def _states(said: str) -> bool:
    """Is it said of a machine what is wrong with it, and no more than that?"""
    return _WRONG.search(said) is not None and re.match(rf"{_CRY}(?:{_STOP}|{_END}|emergency|everything|turn|switch|shut|power|cut|tell|make)\b", said) is None


_WRONG = re.compile(rf"{_GOES_WRONG}|{_LEAKS}|{_HURTS}|{_HAS_ME}\b|{_STILL_MOVES}|\b(?:he|she)(?:'?s| is) (?:crash|collid|hit)|\b(?:smoke|flames?)\b")


_BUT_ONE = re.compile(r"\b(?:stop|halt|freeze) (?:everything|all|all of them)\b.*?\b(?:but|except(?: for)?)\b (?:the |my |our )?[\w-]+")


def _the_one_named(cmd: commands.Command, said: str, known: list[Machine], held: list[Machine]) -> commands.Command:
    """"The vat is leaking, stop Branzino!": that one (the Prusa stood still as well), and "The arm is stuck, stop the Prusa!": both of them. A hand in
    there stops everything, whichever is named."""
    words = said.split()
    for i in range(2, len(words) - 1) if cmd.kind == FREEZE and cmd.label and cmd.text == "said" and _states(said) else ():
        if (named := _whole(" ".join(words[i:]), known, held)) is not None and named.kind == FREEZE and named.label and not _states(" ".join(words[i:])):
            return replace(cmd, label=named.label if {*ids(named)} <= {*ids(cmd)} else ",".join(dict.fromkeys((*ids(cmd), *ids(named)))))
    return cmd


def _among(known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    """A sentence of its own that is a stop, with others that aren't: a shout while Puck still thinks about a question is
    carried on with as if it were the rest of that (Session._continue_question)."""
    sentences = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    if not 2 <= len(sentences) <= 8:
        return None
    for n, sentence in enumerate(sentences):
        said = _plain(sentence)
        if text.rstrip().endswith("?") and _OUGHT.match(said) and not _SMOKES_OR_BURNS.search(text):
            continue   # ("It's almost done. We should stop the print. What do you think?")
        cmd = _one_sentence(said, known, held, sentence, text)
        if cmd is None or cmd.kind not in (FREEZE, KILL) or cmd.text in ("bare", "it") and n < len(sentences) - 1:
            continue
        if n and _READS_OUT.search(sentences[n - 1]):
            continue   # ("The sign says. Stop everything.")
        return cmd if cmd.text in ("bare", "print", "it") else replace(cmd, text="more")
    return None


_READS_OUT = re.compile(r"\b(?:says?|said|saying|told|reads?|called|word|words|phrase|button|like)\W*$", re.I)


def _one_sentence(said: str, known: list[Machine], held: list[Machine], text: str, all_of_it: str = "") -> commands.Command | None:
    if not said or not _WORTH_A_LOOK.search(said) or is_none(said, text) or text.endswith("?") and _states(said):
        return None
    return _but_not_that(said, known, held) or _whole(said, known, held) or _within(said, known, held, text, all_of_it)


# What they tell in front of a stop, in the same breath: "It smells, stop Jacques.", "I changed my mind, stop the Prusa." (missed: a
# review, 2027-01-01). Not when, nor what somebody says, nor how it is done: "Before you open it, stop the robot."
_TELLS_IT = re.compile(r"(?:(?:oh|no|oops|ah|so|ok|okay|well|hey|shit|damn|um|uh|wait|sorry) )*(?:it|its|that|this|there|something|somebody|someone|everything|nothing|"
                       r"the|my|your|his|her|our|i|we|he|she|they|you|wrong|(?:look|listen)$|let me (?:look|check|see|fix|get|think)|"
                       rf"(?:hold on|hang on|give me)(?: {_A_MOMENT})?$|{_A_MOMENT}$)(?:'\w+)?\b")
_TELLS_NO_NEWS = re.compile(r"\b(?:unless|if|next(?! to\b)|later|tomorrow|tonight|say(?:s|ing)?|said|told|asked|yell(?:s|ed)|wrote|reads?|example|call(?:s|ed)|mean(?! it\b)s?|"
                            r"meant|words?|order|rule|step|(?<!of )(?<!no )(?<!whole )time)\b|(?:\b(?:is|are|to|was|be|not|never)|n't)$")
_AT_SOME_TIME = re.compile(r"\b(?:when(?:ever)?|once|until|till|after|before|while)\b")   # (unless what is wrong is said first)


# (nor how it is done: "You should open the door, stop the robot.", "We always clean the deck, stop the robot, ...")
_TELLS_HOW = re.compile(r"\b(?:i|we|you|they)(?:'ll\b|(?: (?:just|also))* (?:should|must|can|could|will|would|may|might|gotta|gonna)\b(?!'| (?:see|smell|hear|feel))|"
                        r"(?:'?m|'?re| am| are) (?:going|supposed|planning|about) to\b)|\b(?:you|they) (?:have|need|want|like|ought) to\b|"
                        r"\b(?:always|usually|normally|often|sometimes|typically)\b|\b(?:time|enough) to\b|"
                        r"\b(?:you|they|we) (?!(?:are|were|have|had|need|want|see|saw|smell|hear|heard|feel|felt|think|thought|know|knew|forgot|lost|left|made|"
                        r"broke|got|ran|cut|hurt|hit|put|set|took|went|came|found|fell|did|do|just|really|\w+ed|\w+n't)\b)[a-z]+\b")


# ...and without a mark it has to be wrong, and over: "It's hitting the rack stop Jacques", as a recognizer writes a shout down, and "There's no
# tip", "Wrong plate", "I forgot the tips" (a review, 2027-01-01: none of them was a stop). What goes on into the "stop" is none: "The crash made
# me stop the Prusa", "A clog should stop the print", "Something broke so I had to stop Jacques".
_THOUGHT = r"(?! (?:\w+ ){0,2}(?:think|want|need|have|know|mean|like|believe|say|said|tell|told|ask|suppose|guess|see|feel|sure|certain|care|mind|let|allow|yet|ready|done|ever|worry|idea|reason|point|rush|hurry|problem|way|time|longer|more)\b)"
# ("I smell gas, freeze everything!" did nothing, also in 1.47.3: it was taken for a word to the freezer)
_HAZARD = re.compile(r"\b(?:gas(?! (?:bill|station|stove)\b)|puddle|crack(?:ed|ing)?|problem|caught|popp(?:ed|ing) off|(?:fell|falling) (?:in|into|off|over|down|out|on)|flood\w*|explo\w*|bang|sparks?|sparking|flames?|accident)\b")
_NO_GOOD = re.compile(IS_WRONG.pattern + "|" + _HAZARD.pattern + rf"|(?:\bnot|n't)\b{_THOUGHT}|\b(?:there(?:'?s| is| are|'re)|has|have|had|got|see) no\b{_THOUGHT}" +
                      r"|\b(?:no (?:tips?|plates?|racks?|tubes?|lid|trash|labware|liquid|water|buffer|filament|resin|film|sheet|adhesion)|forgot(?:ten)?|missed|missing|mess(?:ed|y)?|screwed|mistakes?|fail(?:s|ed|ing)?|fell|dropped|(?:came|come|coming|is|are) "
                      r"(?:loose|off|undone|apart|open)|out of|ran out|empty|everywhere|still (?:on|in|open|closed)|too (?:low|high|close|fast|hot|far)|in (?:the|mid) ?air|shift(?:ed|ing)|"
                      r"slipp(?:ed|ing)|acting (?:up|weird|strange|funny)|in the air|pipetting air|problem|trouble|(?:my|her|his) (?:arm|sleeve|hair|glove)|"
                      r"(?:drip|squirt|squeak|overflow|flood|overheat|warp|peel|bang|knock|bump|lean|pinch|crush|splash|spray|wobbl|rattl|vibrat|scrap|explod|shak|drag|spark)(?:e?s|ged|ped|e?d|ing|ging|ping)|"
                      r"pour(?:s|ing) (?:it|out|on|over|all|everything|down)|bend(?:s|ing)|bent|boil(?:s|ing) over|swing(?:s|ing)|crooked)\b")
_GOES_INTO_IT = re.compile(r"(?:\b(?:an?|the|my|our|your|his|their|this|that|to|of|for|from|by|with|at|and|so|or|but|as|than|if|i|we|you|they|who|which|what|how|no|no ?one|nobody|every(?:one|body)|some(?:one|body)|"
                           r"can|could|may|might|must|shall|should|will|would|do|does|did|just|only|also|then|first|always|usually|often|sometimes|ever|even|already|still|really|rather|better|help(?:ed|s)?)|"
                           rf"\b(?:made|makes?|lets?|had|saw|sees?|seen|watch(?:ed)?|heard|hears?|helped) (?:(?:the|my|our|an?) )?(?!(?:{IS_WRONG.pattern}|{_HAZARD.pattern})$)[\w'-]+)$")
_NOT_IN_IT = re.compile(r"\b(?:in case|stop|halt|freeze|pause|kill|cancel|abort|terminate|note|write|log|jot|record|remember|remind)\b")
# ("Paper jams stop the print.", "Smoke detectors stop the Prusa.": that is what they do)
_THEY_DO = re.compile(r"(?:(?!(?:it|he|she|that|this|there|no|wrong|oh|my)\b)[\w'-]+ )?(?:crashes|jams|leaks|clogs|tangles|errors|problems|mistakes|failures|collisions|fires|detectors|alarms|sensors)")
_PLANS_IT = re.compile(r"\b(?:to|how|why|when|that|will|would|can|could|may|might|should)\b")
_AS_A_RULE = re.compile(r"(?:according to|normally|usually|always|typically|generally|in general|by default|as a rule|these days|(?:\w+ )?times out of|(?:most|half) (?:of )?the time|sometimes|often|technically|in (?:theory|practice|principle|my experience))\b")   # ("Normally three wrong passwords halt the Prusa")
_ON_A_LIST = re.compile(r"\b(?:on|to|onto) (?:[\w'-]+ ){1,3}list [a-z]", re.I)   # ("Put these on Friday's list: empty the bins, stop the printers.")
_ASKS_OR_IF = re.compile(rf"(?:(?:no|oh|hey|so|and|but|well|wait|ok|okay|yes|yeah|now|sorry|then|also|maybe|perhaps) )*(?:{_IF.pattern}|(?:at|in|on|by|for|from|who|where|which|whose|will|would|can|could|has|have|had|were|as|while|until|till|whether)\b)")


# ("Somebody left the lid on, stop Jacques!" stopped him, and "Tom left the lid on, stop Jacques!" didn't)
_ONE_OF_THEM = re.compile(r"((?:(?:oh|no|oops|ah|so|ok|okay|well|hey|shit|damn|um|uh|wait|sorry) )*)([a-z]{2,})(?='s | (?:is|isn't|has|hasn't|was|just|keeps|needs|wants|forgot|left|put|took|lost|broke|hit|ran|went|came|got|did|didn't|made|set|cut|fell|threw|knocked|spilled|\w{2,}ed)\b)")


def _tells(told: str, mark: bool = True) -> bool:
    """Is this what is the matter, in front of a stop? Not when, nor what somebody says, nor how it is done."""
    if mark and (m := _ONE_OF_THEM.match(told)) is not None:
        from . import known_words, names_of_people
        if m[2] in names_of_people() or known_words() and m[2] not in known_words():
            told = f"{m[1]}somebody{told[m.end():]}"
    if not (_TELLS_IT.match(told) if mark else _NO_GOOD.search(told) and not (_ASKS_OR_IF.match(told) or _GOES_INTO_IT.search(told) or _NOT_IN_IT.search(told) or _THEY_DO.fullmatch(told))) or _TELLS_NO_NEWS.search(told):
        return False
    when = _AT_SOME_TIME.search(told)
    return (when is None or _TROUBLE.search(told[:when.start()]) is not None) and (not _TELLS_HOW.search(told) or _TROUBLE.search(told) is not None)


def _in_front(words: list[str]) -> str | None:
    """What a stop has in front of it, in one go: "" for a cry ("oh no", "can you"), what is the matter ("it's hitting the rack we have to"), or None."""
    if _BEFORE_IT.fullmatch(" ".join(words)) is not None:
        return ""
    for k in range(len(words), 0, -1):
        told, cry = " ".join(words[:k]), " ".join(words[k:])
        if (not cry or _BEFORE_IT.fullmatch(cry)) and _tells(told, mark=False) and not (words[k:k + 1] == ["and"] and _PLANS_IT.search(told)) and \
                not _ON_A_LIST.search(told) and not (how := run_on.how(told)) == run_on.WAITS and not (how == run_on.NO_VERB and _AS_A_RULE.match(told)):
            return told   # (not "It's dangerous to open the door and stop the print.")
    return None


def _calls_somebody(said: str) -> bool:
    """("Tom, stop Jacques!": whoever of the two is there first)"""
    from . import names_of_people
    return (m := re.fullmatch(r"(?:(?:hey|oh|no|please|god),? )*([a-z]+)", said)) is not None and m[1] in names_of_people() and m[1] not in ("god", "jesus", "christ", "lord", "man", "hell", "puck")


_LEADS_IN = re.compile(r"(?:(?:oh|and|so|well|ok|okay)[ ,]+)*(?:(?:which|that) reminds me|by the way|speaking of which|before i forget|one more thing|last thing|new plan|change of plans?|first things first|listen|attention|heads up|look out|watch out)")
# ("Tom, stop Jacques before you go home.", "Tom, you should stop Jacques.", "Tom, stop the machine.": that is for Tom. "Tom, stop Jacques before he hits the rack!" isn't)
_FOR_HIM = re.compile(r"(?:\W*(?:maybe |perhaps |i think )?you (?:should|could|can|may|might|ought)\b|.*\b(?:before|when(?:ever)?|once|after|if|while|until|as soon as|on) (?:you|your)\b|.*\b(?:the|that|this|your) (?:\w+ )?machine\b|.*\beverything (?:that )?you(?:'?re| are) doing\b)", re.I)
# ("Kevin, stop everything, we need to talk.")
_WE_TALK = re.compile(r"(?P<who>[^.,!?;:]+),\s+(?:stop|halt|freeze|pause) everything(?: (?:that )?you(?:'?re| are) doing)?[.,!]+\s*(?:(?:we|i) (?:need|have|want) to (?:talk|tell)|(?:dinner|lunch|breakfast|supper|food|coffee|the pizza)\b|listen\b|look at (?:this|me)\b|come (?:here|over|on)\b)", re.I)


def _behind_a_comma(known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    *front, last = [p.strip() for p in re.split(r"(?<=[.!?,;:])\s+", text) if p.strip()] or [""]
    called = any(_calls_somebody(p.lower().strip(" ,.;!")) for p in front)
    asks_one = called and re.match(r"(?:can|could|would|will) you (?:please )?\w+ ", last, re.I) is not None   # ("Hannah, could you stop Jacques?")
    if not 1 <= len(front) <= 4 or last.endswith("?") and not asks_one or re.match(r"(?:and|or|then)\b", last, re.I):
        return None
    from . import _names_for
    for piece in front:
        told = (commands.strip_wake(piece) or piece).lower().strip(" ,.;!")
        by_name = next((told[len(n):] for one in held for n in map(str.lower, _names_for(one, known)) if re.match(rf"{re.escape(n)}(?:['\u2019]?s)? \w", told)), None)   # ("Jacques is dripping, he has to stop!")
        if piece.endswith(("?", ":")) or not (_tells(told) or by_name is not None and _tells("he" + by_name) or _calls_somebody(told) or left_over.to_nobody(piece) or _LEADS_IN.fullmatch(told)):
            return None
    if called and _FOR_HIM.match(last) is not None and not _TROUBLE.search(last.lower()):
        return None
    cmd = _one_sentence(said := _plain(last), known, held, last)
    if cmd is None or cmd.kind not in (FREEZE, KILL) or cmd.text in ("bare", "it", "cancel") or _states(said):
        return None
    if _NEEDS_TROUBLE.fullmatch(said) and not _TROUBLE.search(" ".join(front).lower()):
        return None   # ("I washed the cells, freeze everything.")
    return cmd if cmd.text == "print" and not called else replace(cmd, text="more")   # (in an entry "Tom, stop the print." is what Tom did)


def _for_later(rest: str) -> bool:
    """Does it name a time, or another thing to do? (Not "he hits the rack when he moves": what is wrong comes first there.)"""
    rest = _ASIDE.sub("", rest)
    return any(m[0] in ("and", "then") or not _TROUBLE.search(rest[:m.start()]) for m in _LATER.finditer(rest))


_ENDS_SOMETHING_ELSE = re.compile(rf"{_END} (?:my|our|the|an?|his|her|their|[a-z]+'?s) (?:[\w'-]+ ){{0,3}}(?:meetings?|appointments?|calls?|reminders?|timers?|alarms?|subscriptions?|orders?|reservations?|lights?|lamps?|music|radio|tv|sound|fan|"
                                   r"bookings?|events?|dates?|dinner|lunch|flights?|trip|class|notes?)\b.*")


_STOPS_ALL = re.compile(rf"(?:(?:stop|halt) {_THEM}|(?:make|get) {_THEM} (?:to )?(?:stop|halt)|(?:hit|press|push) (?:the )?{_AN_EMERGENCY}){_NOW}")
_DO_IT = frozenset({"stop", "halt", "freeze", "pause", "kill", "abort", "cancel", "end", "terminate", "emergency", "e-stop", "estop"})


# ("everything stop the prusa is fine": that is said of it, and no order for it)
_IS_SO = frozenset("is isn't has hasn't was wasn't looks seems sounds smells keeps just still won't can't cannot doesn't can could will would goes went got crashed fell stopped needs has's 's".split())


_SEVERAL = re.compile(r"\b(?:both|all|every(?:thing|one|body)?|each|whole|printers|prints|machines|robots|runs|jobs|emergency|e[- ]?stop)\b")
_A_HAND = re.compile(rf"\b{_HAND}\b")


def _its_own(words: list[str], known: list[Machine], held: list[Machine]) -> tuple[commands.Command, bool] | None:
    """A verb and what stands behind it, is that a stop of its own? And is it of several? "(Jacques,) kill everything (he's on fire)". (Not "stop, both plates are wrong", "stop, my hands are full")"""
    for n in range(min(5, len(words)), 1, -1):
        what = " ".join(words[:n])
        if n < len(words) and (words[n] in _IS_SO or words[n - 1] == "both" or _A_HAND.search(what) is not None):
            continue
        if (cmd := _whole(what, known, held)) is not None and cmd.kind in (FREEZE, KILL) and cmd.text != "bare":
            return cmd, _SEVERAL.search(what) is not None
    return None


def _within(said: str, known: list[Machine], held: list[Machine], text: str, all_of_it: str = "") -> commands.Command | None:
    """A stop with more in front or behind, and no mark between, as a recognizer writes a shout down: "Oh no stop Jacques
    he's crashing into the rack". The words around it have to be those of a shout."""
    from . import whom
    words = said.split()
    if not 3 <= len(words) <= 24:
        return None
    firsts = {w for m in held for name in _names_for(m, known) for w in (name.split()[0],)}
    owns: dict[int, tuple[commands.Command, bool] | None] = {}

    def own_at(at: int) -> tuple[commands.Command, bool] | None:
        if at not in owns:
            owns[at] = _its_own(words[at:], known, held)
        return owns[at]
    plan = is_a_plan(text) and not IS_WRONG.search(all_of_it.lower())   # ("Something's burning! You have to stop him before you open it.")
    for i, word in enumerate(words[:12]):
        if word not in _BEGIN_ONE and word not in firsts:
            continue
        if (before := _in_front(words[:i]) if i else "") is None:
            if word not in ("stop", "halt", "freeze") or not whom.all_go_on(" ".join(words[:i]), known, held):
                continue
            before = ""   # ("jacques is fine freeze the prusa it's leaking")
        if i and (word in firsts or word in ("the", "my", "our")) and whom.is_hit(" ".join(words[:i])) and any(
                w in _BEGIN_ONE and (n := words[j + 1:j + 2]) and n[0] in firsts or w in _DO_IT and (own_at(j) is not None or w in ("abort", "emergency", "e-stop", "estop") and j == len(words) - 1) for j, w in enumerate(words[i + 1:], i + 1)):
            continue   # ("Jacques is dripping on Branzino, stop Jacques and open the lid": not "Branzino, stop". "Jacques is dripping on the Prusa. Kill the run!": his)
        for k in range(len(words), i + 1, -1):
            head, rest = " ".join(words[i:k]), " ".join(words[k:])
            own = own_at(k - 1) if rest and words[k - 1] in _DO_IT and word not in _DO_IT else None
            if own is not None and ((him := _whole(head, known, held)) is None or him.label):
                if before or him is None or i and words[i - 1] in _DO_IT:
                    continue   # ("Jacques is dripping on the Prusa, stop the machines!": in a draft that was "the Prusa, stop", and Branzino went on)
                it, several = own
                if several and words[k - 1] not in ("emergency", "e-stop", "estop") or it.label and not {*ids(him)} <= {*ids(it)}:   # (and "jack stop the machine", "The Prusa, stop the print, what a mess!" are about that one)
                    if it.label and not {*ids(him)} <= {*ids(it)}:
                        it = replace(it, kind=FREEZE, label=",".join(dict.fromkeys((*ids(him), *ids(it)))))   # ("jacques stop the prusa", "Jacques, kill the print!": him as well, as like as not, and then nobody's job is to be ended)
                    return replace(it, text="said")
            tubes = _NEEDS_TROUBLE.fullmatch(head) is not None and not _TROUBLE.search(rest)
            if rest and _BESIDE.fullmatch(rest) is None:
                why = rest[cry.end():] if (cry := _BESIDE.match(rest)) is not None else rest   # ("Stop the Prusa, freeze, the layers are shifting!")
                if _for_later(rest) or not (_TROUBLE.search(rest) or _WHY.match(rest) or _WHY.match(why) or words[k] in firsts or whom.goes_with(rest)) or tubes and not _NO_GOOD.search(rest):
                    continue
            else:
                tubes = tubes and bool(before) and not (_TROUBLE.search(before) or _HAZARD.search(before) or re.search(r"\bsmell", before))
            if _A_STOP_BUTTON.match(rest) or plan and (rest.startswith("before ") or not rest and head.endswith(" first")) or \
                    _A_THING_TO_PRINT.match(rest) and _STOP_PRINT.fullmatch(head):
                continue
            cmd = _whole(head, known, held)
            if cmd is not None and cmd.label and rest and re.match(r"(?:stop|halt) (?:him|her) ", head) and all(m.called.startswith("the ") for m in held if m.id in ids(cmd)):
                continue   # ("Stop him, the Prusa is on fire!": nobody calls it "him")
            if cmd is not None and cmd.kind == KILL and _ENDS_SOMETHING_ELSE.fullmatch(f"{words[k - 1]} {rest}") and not _TROUBLE.search(rest):
                if not i or words[i - 1] not in ("stop", "halt", "freeze"):
                    continue
                cmd = replace(cmd, kind=FREEZE)   # ("Stop Jacques, cancel my meeting.": he is to stand still, and it isn't his run that is to be ended)
            if cmd is not None and cmd.kind == KILL and cmd.label and i and whom.is_hit(front := " ".join(words[:i])) and (two := dict.fromkeys((*(m.id for _, _, ones in whom.spots(front, known, held) for m in ones), *ids(cmd)))).keys() > {*ids(cmd)}:
                cmd = replace(cmd, kind=FREEZE, label=",".join(two))   # ("Jacques is dripping on the Prusa. Kill the job!": whose?)
            if cmd is not None and _WE_SHOULD.search(" ".join(words[:i])) and (cmd.text in ("it", "bare") or _NEEDS_TROUBLE.fullmatch(head)) and \
                    not _TROUBLE.search(rest):
                continue
            if cmd is not None and (before and _states(head) or tubes and not cmd.label or i and words[i - 1] in ("stop", "halt", "freeze") and (head.endswith(" pause") or rest and re.search(rf" {_END}$", head) is not None)):
                continue   # ("There's no tip, the robot is crashing": that is no order, and "I lost the cells freeze everything" is one for tubes.
                #             Nor is "Stop Jacques, pause the Prusa." a "Stop! Jacques, pause!")
            if cmd is not None and cmd.kind in (FREEZE, KILL) and (cmd.text != "bare" or not rest):
                more = _whole(f"stop {rest}", known, held) if rest and cmd.kind == FREEZE and cmd.label and words[k] in (*firsts, "the", "my") else None
                if more is not None and more.kind == FREEZE and more.label:   # ("Stop the Prusa Jacques!")
                    cmd = replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *ids(more)))))
                elif rest and words[k] in firsts and not (_TROUBLE.search(rest) or _WHY.match(rest)):
                    continue
                return cmd if cmd.text in ("print", "off") or cmd.text == "it" and not _TROUBLE.search(f"{before} {rest}") else \
                    replace(cmd, text="more" if before and not _TROUBLE.search(before) or " be stopped" in head or " be halted" in head else "said")
    return None


def _and_more(said: str, known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    """"Stop Jacques and help me!", "Stop the robot and set a timer for five minutes.": the stop in front is not to wait
    for the rest. What stands behind an "and" may be one more to stop, though, and a time behind that is for both ("Stop
    Jacques and the print when it's done.")."""
    for seam in re.finditer(r",? (?:and then|and|then) ", said):
        head, rest = said[:seam.start()], said[seam.end():]
        if _LATER.search(rest) and re.match(r"(?:the|my|our|both|all|that|this)\b", rest) or re.match(r"(?:when|once|after|if)\b", rest):
            continue
        cmd = _but_not_that(head, known, held) or _whole(head, known, held) or _within(head, known, held, text)
        if cmd is not None and cmd.kind in (FREEZE, KILL) and cmd.text not in ("bare", "it") and not _NEEDS_TROUBLE.fullmatch(head):
            return replace(cmd, text="and")
    return None


_AN_ORDER = re.compile(commands._POLITELY + commands._BEGINS, re.I)
# (an order that goes on into the stop: "Turn on the light before you stop Jacques.", "Remind me in ten minutes: stop Jacques.")
_ONE_ORDER = re.compile(r"(?!(?:if|whenever|once|after|before|unless|until|in case|as soon as|when(?!'s| (?:is|are|does|do|did|will|was)\b))\b)\S+(?!.*\b(?:if|when|once|after|before|until|till|unless|while|then)\b)", re.I)
# ("Set a timer for ten minutes to check the gel and stop Jacques.": he is to be stopped then. With an "oh no" in between it is now)
_HAS_A_PLAN = re.compile(r"\b(?:remind|alert|ping|wake|announce|say|call(?:ed)?|named?|label(?:l?ed)?|titled|to (?!my\b|the\b|your\b))\b", re.I)
_NO_CRY = re.compile(r"(?:(?:and|so|ok|okay|please|just|go|now|(?:can|could|would|will) you)(?: |$))*")


def _does_it_too(words: str, *more: str) -> bool:
    """Is this an order of its own, or a question that Puck answers itself? (What is written down has no end: "Note that the gel ran stop Jacques".)"""
    one = commands.parse_one(words)
    return one is not None and (one.kind in commands._CAN_FOLLOW and one.kind not in commands._RUNS_ON or one.kind in more)


_ON_THE_LIST = re.compile(r"\b(?:to|on|onto) (?:my|the|our) (?:[\w-]+ ){0,2}list$", re.I)
_A_PAUSE = re.compile(r"[,;!\u2013\u2014]\s*$")


def _has_its_words(order: str, alone: bool) -> bool:
    """Is what stands in front of a stop a finished entry, note or reminder? "Add gloves to my list stop the Prusa" is, by its end. And with a pause in
    between and nothing behind it ("Remind me at five to order agar, stop Jacques!") it is, if it has its words: with none, it's what to remind of."""
    one = commands.parse_one(order)
    return one is not None and bool(one.text or one.kind == "timer_set" and one.label) and (one.kind == "todo_add" and _ON_THE_LIST.search(order) is not None or
                                                  alone and one.kind in (*commands._RUNS_ON, "reminder_set", "reminder_once", "timer_set"))


# Behind a stop and a comma nearly everything is something else: "Stop Jacques, call an ambulance.", "Stop Jacques, what was that?". (With a full stop
# there he stood still, and with a comma he went on, which a recognizer puts as it likes: 48 of 131 such sentences did nothing. 2027-01-02.) Not so what
# takes it back, puts it off or names another one, and what is about the words themselves: "Stop Jacques, not now.", "..., when he's done", "..., he said".
_A_COMMA = re.compile(r"\s*[,;:]\s+(?=\w)")
_NUMBER = (r"(?:\d+|(?:twenty|thirty|forty|fifty|sixty)(?:[ -](?:one|two|three|four|five|six|seven|eight|nine)\b)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
           r"(?:thir|four|fif|six|seven|eigh|nine)teen)")
_UNITS = r"(?:sec(?:ond)?s?|min(?:ute)?s?|hours?|days?|nights?|weeks?|months?)"
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)days?"
# (not "on the double", "by the way", "in the name of god", "for the love of god")
_A_CLAUSE = r"(?! (?:(?:there|he|she|it|we|i|they|you|everything|somebody|someone)\b|the \w+ (?:is|are|will|goes|gets|hits)\b))"   # ("in a minute there's going to be a mess")
_LAB_TIME = r"(?:step|layer|cycle|line|well|plate|row|column|wash)"
_AT_A_TIME = (rf"(?!for the (?:last|second|third|umpteenth|\w+th) time\b|before (?:the|his|its|my) (?:\w+ )?\w+ (?:is|are|gets?|goes|breaks?|hits?|falls?) )"
              rf"(?:at {_LAB_TIME} (?:{_NUMBER}|[a-h]\d*)\b|between (?:the )?\w+|(?:at|by|in|on|from|for|before|around|about|within) (?:(?:{_NUMBER}|half an?)(?: (?:\w+ )?(?:{_UNITS}|o'?clock)\b)?+{_A_CLAUSE}|an? (?:\w+ )?(?:{_UNITS}|bit|while|moment|jiffy)\b{_A_CLAUSE}|noon|midnight|night|{_DAY}|"
              r"(?:the|this|that|his|its|my|next|last|first)(?: \w+)? (?:end|start|beginning|morning|afternoon|evening|night|weekend|week|month|year|hour|minute|second|time|step|layer|run|plate|cycle|wash|tip|print|gel|break|lunch)))\b")
_ITS_OWN = r"(?:he|she|it|they|(?:the|this|that|his|its) (?:run|print|plate|protocol|layer|cycle|tip|job|robot|printer))"
# ("..., once he's done dripping I'll look.": that is a sentence of its own)
_AND_THEN_I = r"(?!.*\b(?:i|we)(?:'?ll| will| can)\b)"
# (In doubt he stops: "..., not sure what that is", "..., don't touch anything", "..., no time to explain!", "..., if you can hear me", "..., forget it, that plate is ruined" change nothing.
# The first list of these was too wide, and lost 40 stops of a review's: 2027-01-02)
_CHANGES_IT = re.compile(
    r"(?:(?:and|or|so|then|oh|well|no|ok|okay|please|just|only|actually|maybe|perhaps|but|first|um+|uh+)[\s,]+)*(?:"
    # takes it back...
    r"(?:no|nope|nah|never|don'?t|do not|didn'?t|did not)\W*$|not (?:now|yet|today|tonight|really|right now|this (?:time|run)|necessarily|for real|that|too soon|so fast|until|before|while|when|if|unless)\b|never ?mind\b|"
    r"(?:don'?t|do not) (?:(?:stop|halt|pause|freeze)(?: (?:him|it|them|jacques|now|yet|right now|just yet))?\W*$|do (?:it|that)\b|yet\b|bother\b|really\b|actually\b)|i (?:didn'?t|did not|don'?t) mean (?:it|that)\b|i meant? (?:the|my|our|that|this)\b|"
    r"(?:he|she|it|they|jacques|branzino) (?:can|may|could|should|must|has to|is to) (?:just )?(?:finish|go on|continue|keep|complete|carry on|run)\b|i'?d rather (?:not|you didn'?t)\b|no,? (?:keep going|go on|carry on|continue)\b|"
    r"(?:scratch|strike|ignore|disregard|belay|forget) (?:that|this|it)(?:\W*$|[\s,.!]+(?:let (?:him|it)|(?:he|it)'?s (?:fine|ok|okay|good|all ?right)|don'?t|never|keep going|go on|carry on|no|not|all good|i (?:didn'?t|meant))\b)|forget (?:about it|i said)\b|"
    r"(?:i'?m |just |only )*(?:kidding|joking)\b(?! aside)|on second thoughts?(?:\W*$|[\s,]+(?:no|not|don'?t|never|let|leave|keep)\b)|as you were\b|i take (?:it|that) back\b|"
    # ...puts it off...
    rf"(?:when(?!'?s\b| (?:is|are|was|were|does|do|did|will|can|should|you can)\b)|whenever|once(?! and for all)|after(?! that,? (?!plate|run|step|one|tip|well|wash|cycle|layer|print|column|row|rack|tube)\w)|unless|as soon as(?! (?:possible|you can))|as long as|"
    rf"if(?! (?:possible|not\b|you (?:can|could|would|please|hear|want|don'?t mind)|(?:i'?m|i am|we'?re|we are) not|i don'?t|(?:it|that)'?s (?:ok|okay|possible|all right|not too))\b)|in case(?! you (?:didn'?t|haven'?t|missed)))\b{_AND_THEN_I}|"
    rf"{_AT_A_TIME}|(?:tomorrow|tonight)(?!'?s\b| (?:i|we|he|she|it|they|you|is)\b)\b|(?:later|soon|sometime|eventually)(?:[\s,]+(?:on|please|maybe|today|then|is fine|thanks|okay|ok))*\W*$|(?:the )?next (?:week|time|month|year|{_DAY})\b(?! (?:i|we|you)\b)|"
    r"(?:every|each) time (?:he|she|it|they|the \w+|you|i) (?!(?:does|do|did) (?:this|that|it)\b)|"
    rf"(?:every|each) (?:(?:other|few|{_NUMBER}) )?(?:{_UNITS}|morning|evening|{_DAY})\b(?! (?:counts?|i|we|he|she|it|they|you|there)\b)|"
    rf"(?:{_NUMBER}|half an?|an?) {_UNITS} from now\b|right (?:after|before|when|once|as)\b(?! (?:i|we|you)\b)|this (?:evening|afternoon|morning|weekend|week|month)\b(?!'?s\b| (?:is|was|i|we|he|she|it|they)\b)|(?:first|last) thing (?:tomorrow|today|tonight|next|on|in)\b|"
    rf"wait (?:until|till) {_ITS_OWN}\b|let (?:him|it|her|them|that|this|jacques|branzino|the (?:robot|printers?|prusa|run|print|machines?|protocol)) (?:finish|go on|run|complete|keep|continue|carry on|print)\b|"
    rf"(?:one|{_NUMBER}|a few) more (?!(?:times?|thing|question|try|problem|crash|mistake|sec(?:ond)?s?|min(?:ute)?s?|moments?)\b)\w+(?:[\s,]+(?:and )?then\b|[\s,]+first\b|\W*$)|"
    # ...is another's...
    r"(?:(?!i\b)\w+|the \w+|my \w+) (?:says?|said|asks?|asked|writes?|wrote|shouts?|shouted|yells?|yelled)(?: (?:it|that|this|here|there|on|in|to|and|before|after|when|yesterday|earlier|again|then|me)\b|\W*$)|i said (?:to|yesterday|earlier|before|then)\b|says\b|"
    r"(?:is|was|are|were|would|means?|gets|does|did|has|had)\b(?! (?:(?:he|she|it|they|there|that|this|the|these|those|my|our|you|i|we|any\w*|some\w*|every\w*|jacques|branzino)\b|(?-i:[A-Z])))(?!.*\?\W*$)|(?:sounds?|looks?) like an? (?:(?:good|bad|great|nice|fine) )?(?:plan|idea|name|song|title|line)\b|"
    # ...or asks about these words themselves
    r"what (?:does|would|will|did|do) (?:that|it|this|they|those) (?:do|mean|say|stand for)\b|what (?:would|will) happen\b|what happens?(?: then| next| if .*)?\W*$|how (?:does|would|will|did) (?:that|it|this) (?:work|sound|go|look)\b|"
    r"how (?:do|would|should|can) (?:i|we|you) (?:say|spell|write|pronounce|phrase|put|do) (?:that|it|this)\b|(?:is|was) (?:that|this|it) (?:how|what|right|correct|the (?:right|correct) (?:way|word|words|command|order))\b|"
    r"(?:does|would|will|can|could) (?:that|this|it) (?:work|do|help|make sense)\b|(?:should|shall|can|could|may) (?:i|we)(?: (?:do|say|try) (?:that|it|this))?\W*$|(?:right|correct|yes|okay|ok|really|huh|eh|what|not)\W*$)", re.I)
_TO_BEGIN_WITH = re.compile(r"(?:(?:oh|no|hey|(?:oh )?my god|god|please|puck|okay|ok|now|and|so|just|quick|quickly|wait|whoa|woah|shit|fuck|damn(?: it)?|crap|jesus|christ|help(?: me)?|hurry(?: up)?|stop(?=[,.!])|(?:can|could|will|would) you|"
                            r"i (?:need|want) you to)[\s,.!]+)*", re.I)
# "Play some music and stop Jacques.": nobody does that at a bench himself, as in "Clean the deck and stop the robot."
_AND_THIS = re.compile(r"[\s,]+(?:(?:and|then|also|plus|but|oh|now|please|just|no|wait|hey|hold on|quick|quickly|help|god|shit|fuck|damn(?: it)?|crap|(?:can|could|would|will) you)[\s,]+)*$", re.I)
_STOPS = re.compile(rf"\b(?:{_STOP}|{_END})\b", re.I)
_FOR_HELP = re.compile(r"\b(?:(?:call|phone|get|dial) (?:an ambulance|9 ?-?1 ?-?1|1 ?-?1 ?-?2|for help|help|security|a doctor|the (?:doctor|police|fire \w+))|get me (?:a (?:bandage|towel|doctor)|out|help|the first aid \w+)|i'?m (?:bleeding|stuck|hurt))\b", re.I)
_IF_YOU_COULD = re.compile(rf"(?:(?:oh|and|so|ok|okay|hey|puck|now|please|maybe)[\s,]+)*if you (?:could|would|(?P<can>can)) (?:(?:please|just|maybe|quickly|kindly) )*(?=(?:{_STOP}|{_END})\b)", re.I)
_I_NEED_TO = re.compile(r"(?:(?:and|so|well|first|now|ok|okay|then)[\s,]+)*(?:i|we)(?:'?ve)? (?:just |also |still )*(?:need|have|want|got|ought) to\b", re.I)
_YOU_NEED_TO = re.compile(r"(?:.*[,.!?;]\s*)?(?:(?:and|so|then|first|now|ok|okay|well)[\s,]+)*you (?:just |also |first |always )*(?:need|have|want|ought|got) to\b", re.I)
# ("stop jacques too fast", "stop jacques is that blood", as a recognizer writes it down)
# (not "stop jacques too many times and he loses the tip", "stop jacques is that right")
_YELLED = re.compile(r"(?:too (?:fast|much|far|close|hot|cold|loud|slow|high|low|late|many)(?! times\b)(?!.* and (?:he|she|it|they|you|the|his|its)\b)|"
                     r"is (?:that|it|this|he|she) (?!(?:right|correct|how|what|the|an?|ok|okay|enough|all|possible|fine|good|clear|true|it)\b)\w+|what (?:was|is) (?:that|this|he|it)(?! (?:in|called|for)\b)|what the|(?:oh|ouch|ow|hurry|careful|watch out|help|blood|smoke|fire)|"
                     r"(?:come|get) (?:here|over|quick|back|out|away|me|the|my|an?)|(?:open|close|grab|hold) the|look(?! like))\b", re.I)
_WITH_A_CLAUSE = re.compile(r"\b(?:that (?:i|we|he|she|they|it|you|there|this|the|an?|my|our)|(?:to|and) (?!(?:the|an?|my|our|your|his|her|this|that)\b)[a-z]+ \w+|if|when|how|what|whether|why|who|which|where|until|before|after|once|unless|because|so|says?|tell|ask|remind|teach|help|show)\b", re.I)


# ("I have to go, ...", "While I load the gel, ...", "Let me get the plates, ...")
_ON_MY_WAY = re.compile(rf"(?:(?:ok|okay|so|right|well|hey|puck)[\s,]+)*(?:(?:i|we)(?: (?:have|need) to|(?:'?ve)? got to| gotta|(?:'?d)? better|'?m going to|'ll)|let me|while (?:i|we)) (?!(?:{_STOP}|{_END}|ask|tell|know|say)\b)[a-z]+(?: [\w'-]+){{0,5}},\s+(?:and )?(?=\w)", re.I)


def _of_another(rest: str, stop: commands.Command, known: list[Machine], held: list[Machine]) -> bool:
    """("Stop Jacques, Branzino can go on.", "Stop Jacques, let the Prusa finish.")"""
    from . import _names_for
    others = [re.escape(n) for one in held if stop.label and one.id not in ids(stop) for n in _names_for(one, known)]
    return bool(others) and re.match(rf"(?:(?:and|so|but|oh|okay|ok)[\s,]+)*(?:let |leave |keep )?(?:the |my |our )?(?:{'|'.join(others)})(?![\w-])", rest, re.I) is not None


def calls_them_away(text: str) -> bool:
    return (m := _WE_TALK.match(text)) is not None and _calls_somebody(m["who"].lower().strip())


# ("Remind me at four to ring Tom, oh no, stop the robot!": a reminder by the name of "ring Tom, oh no")
_A_CRY_LAST = re.compile(r"(?:[\s,.!?;]+(?:oh|no|ah|ow|my|god|gosh|shit|crap|damn|fuck|hell|jesus|christ|hey|wait|help|quick|quickly|please|puck))+$", re.I)


_MAKES_STOP = re.compile(r"(?:(?:make|get|tell) (?:the |my |our )?[\w-]+(?: [\w-]+)? (?:to )?(?:stop|halt)|(?:hit|press|push) (?:the )?(?:e[- ]?stop|emergency))\b", re.I)   # ("i left the lid on make jacques stop")


def apart(text: str) -> tuple[commands.Command, str] | None:
    """A stop of a machine they name in one breath with something else, and the same words with a mark between the two: "What time is it stop
    Jacques", "Set a timer for ten minutes and oh no stop Jacques!", "Stop the gel timer and the Prusa." (a timer by the name of Prusa was
    cancelled). The other half was done, or none of it, and he went on: a review, 2027-01-01."""
    from . import read
    if len(text) > LONGEST or not re.search(r"\b(?:stop|halt|freeze|pause|hold|kill|abort)\b", text, re.I) or is_a_plan(text) or is_none(_plain(text), text):
        return None
    if calls_them_away(text):
        return None
    if (m := _ON_MY_WAY.match(text)) is not None and (both := apart(text[m.end():])) is not None:
        return both[0], text[:m.end()] + both[1]
    known, words = read(), list(_A_WORD.finditer(text))
    held = _held(known)

    def named(cmd: commands.Command | None) -> bool:
        return cmd is not None and cmd.kind == FREEZE and bool(cmd.label) and cmd.text not in ("bare", "it", "protocol")

    if re.search(r"\b(?:timers?|alarms?)\b", said := _plain(text)) and (m := _LISTED.fullmatch(said)) is not None:
        each = [f"{m['verb']} {n}" for n in re.split(_BETWEEN, m["them"]) if n]
        stops = [cmd for one in each if named(cmd := _whole(one, known, held))]
        if stops and all(named(_whole(one, known, held)) or (cmd := commands.parse_one(one)) is not None and cmd.kind == "timer_cancel" for one in each):
            return commands.Command(FREEZE, label=",".join(dict.fromkeys(i for cmd in stops for i in ids(cmd))), text="and"), ". ".join(each)
    for n, word in enumerate(words[:40]):
        if 1 < n < 7 and named(stop := _whole(_plain(text[:word.start()]), known, held)) and _AN_ORDER.match(text, word.start()) is not None and \
                _does_it_too(text[word.start():], *commands._RUNS_ON, *commands._ASKS_BACK) or \
                1 < n < 7 and named(stop) and "," not in text[words[n - 1].end():word.start()] and (left_over.is_an_order(text[word.start():]) or _YELLED.match(text, word.start())):
            return replace(stop, text="and"), f"{text[:word.start()].rstrip(' ,')}. {text[word.start():]}"   # ("Stop Jacques, pause the Prusa.")
        tail = text[word.start():]
        if not n or word[0].lower() not in ("stop", "halt", "freeze") and _MAKES_STOP.match(tail) is None:
            continue
        if n > 1 and (every := _STOPS_ALL.match(said := _plain(tail))) is not None and (every.end() == len(said) or _TROUBLE.search(said[every.end():]) is not None or _STOPS_ALL.fullmatch(_plain(re.split(r"(?<=[.!?])\s", tail, maxsplit=1)[0])) is not None) and \
                not (said[0] in "hp" and (re.fullmatch(r"(?:some|any|every|no)(?:body|one)", words[n - 1][0], re.I) or _calls_somebody(words[n - 1][0].lower()))) and not left_over.is_told(front := text[:words[n - 1].end()], text[words[n - 1].end():word.start()], text.rstrip().endswith("?")) and _is_over(front, "") and not _READS_OUT.search(front):
            return commands.Command(FREEZE, text="more"), f"{_A_CRY_LAST.sub('', front) or front}. {tail}"   # ("set a timer for five minutes make everything stop". Not "it's fine tom hit the emergency stop")
        if not named(stop := _one_sentence(_plain(tail), known, held, tail) or _and_more(_plain(tail), known, held, tail)):
            continue
        # (with a comma or an "and" in between: not "Play some music but don't stop Jacques.", "Write a protocol to stop the robot.")
        seam = _AND_THIS.search(text[:word.start()])
        if seam is not None and seam[0].strip() and left_over.is_an_order(front := text[:seam.start()]) and _WITH_A_CLAUSE.search(front) is None and \
                not _is_of_that(front, seam[0]) and not left_over.is_told(front, seam[0], text.rstrip().endswith("?")) and named(_whole(_plain(tail), known, held)):
            return replace(stop, text="more"), f"{front}. {tail}"
        if n > 1 and _ONE_ORDER.match(order := text[:words[n - 1].end()]) is not None and not _GOES_INTO_IT.search(order.lower()) and not _READS_OUT.search(order) and \
                _has_its_words(order, _A_PAUSE.search(text[:word.start()]) is not None and named(_whole(_plain(tail), known, held))):
            return replace(stop, text="more"), f"{_A_CRY_LAST.sub('', order) or order}. {tail}"
        for k in range(n, max(1, n - 7), -1):   # (two words of an order at least)
            order, cry = text[:words[k - 1].end()], " ".join(w[0].lower() for w in words[k:n])
            if left_over.is_told(order, text[len(order):word.start()], text.rstrip().endswith("?")):
                break
            if (not cry or _BEFORE_IT.fullmatch(cry)) and not (_NO_CRY.fullmatch(cry) and _HAS_A_PLAN.search(order)) and _ONE_ORDER.match(order) and \
                    run_on.how(order) != run_on.WAITS and \
                    not _GOES_INTO_IT.search(order.lower()) and not _READS_OUT.search(order) and _does_it_too(order):
                return replace(stop, text="more"), f"{_A_CRY_LAST.sub('', order) or order}. {tail}"
        if named(_whole(said := _plain(tail), known, held)) or _TROUBLE.search(said) is not None and re.search(r"\bfrom [\w-]+ing\b", said) is None and named(_within(said, known, held, tail)):
            # (the last thing they said, or what is wrong comes behind it. Not "what do they do in there stop jacques from hitting the rack is what i read")
            for k in range(n, max(0, n - 7), -1):
                order, cry = text[:words[k - 1].end()], " ".join(w[0].lower() for w in words[k:n])
                if left_over.is_told(order, text[len(order):word.start()], text.rstrip().endswith("?")):
                    break
                if (not cry or _BEFORE_IT.fullmatch(cry)) and not _READS_OUT.search(order) and not (text.rstrip().endswith("?") and _WE_SHOULD.search(cry)) and \
                        _is_over(order, cry):   # ("It's almost done. We should stop Jacques, okay?")
                    return replace(stop, text="more"), f"{_A_CRY_LAST.sub('', order) or order}. {tail}"
    for comma in itertools.islice(_A_COMMA.finditer(text), 4):
        front, rest = text[:comma.start()], text[comma.end():]
        if ":" in (last := re.split(r"[.!?;]\s+", front)[-1]):
            break   # ("The instructions are: stop Jacques, open the door, remove the plate.")
        said, asked = _plain(last[_TO_BEGIN_WITH.match(last).end():]), left_over.is_an_order(rest)
        if (m := _IF_YOU_COULD.match(last)) is not None:
            # (not "If you can stop Jacques, the plate is saved.", "If you could stop Jacques, what would happen?")
            if text.rstrip().endswith("?") or m["can"] and not (asked or _TROUBLE.search(rest.lower()) or re.match(r"(?:i|we)(?:'?ll|'?m|'?re| will| am| are| have| need| want| can't)\b|(?:he|she|it)'?s\b", rest, re.I)):
                continue
            said = _plain(last[m.end():])
        if _I_NEED_TO.match(last) is not None and (more := re.search(r"\band (?!then\b)(?=\w)", rest)) is not None and not left_over.is_an_order(rest[more.end():]):
            continue   # ("I have to stop Jacques, call Tom, and go home.")
        stop = _whole(said, known, held)
        if stop is None and _STOPS.search(last.rpartition(",")[2]) is not None and (asked or _YOU_NEED_TO.match(last) is None):
            stop = parse(_plain(last), known, last)   # ("There's no tip, stop Jacques, call Tom.". Not "You need to stop Jacques, remove the plate, and start him again.")
        if stop is None and asked and (first := re.match(r"\W*first(?: of all)?[\s,]+", last, re.I)) is not None:
            stop = _whole(_plain(last[first.end():]), known, held)   # ("First stop Jacques, then call Tom.")
        if stop is None or stop.kind not in (FREEZE, KILL) or stop.text in ("bare", "protocol", "cancel") or _CHANGES_IT.match(rest) is not None and not _of_another(rest, stop, known, held):
            continue
        if not stop.label and re.search(r"\bfreeze\b", last, re.I) and _MACHINES.search(last) is None and re.search(rf"\b{_TUBES}\b", rest, re.I) and not _TROUBLE.search(rest.lower()):
            continue   # ("I have to go, freeze everything, not just the enzymes.")
        # (without a name only where it can be nothing else: "Stop everything, call an ambulance!", and not "Stop the machine, take the tube out.", "Stop it, that tickles.")
        if stop.label or asked or not (stop.text in ("it", "run", "power", "off") or _NEEDS_TROUBLE.fullmatch(said)) or _TROUBLE.search(rest.lower()):
            # (nobody dictates "Stop everything, call an ambulance!", so it is one in the middle of a lab entry as well: said_plainly)
            return replace(stop, text=stop.text if stop.text == "it" else "" if _FOR_HELP.search(rest) else "and"), f"{front}. {rest}"
    return None


# What is kept as they say it, or answered by what comes next: that has no end but theirs.
_KEPT = frozenset({"note", "note_start", "note_add_to", "note_go_on", "remember", "todo_add", "todo_ask", "reminder_set", "reminder_once", "reminder_ask", "entry_ask",
                   "entry_fix", "bug_add", "bug_ask", "routine_teach", "wish_add", "training_start"})
# ("Turn off the light after the wash stop Jacques": then, as like as not. "What comes after glycolysis stop Jacques" isn't)
_THEN_MAYBE = re.compile(r"(?!(?:(?:so|and|but|ok|okay|well|hey|puck|also) )*(?:what|who|which|where|how|why|is|are|do|does|did|if|when)\b|"
                         r".*(?<!\bi )(?<!\bwe )(?<!\byou )(?<!\bthey )(?<!\bto )\b(?:is|are|was|were|do(?! it| something)|does|did|can|could|will|would|have|has) (?:i|you|we|they|he|she|it|anyone|anybody|anything|something|there)\b).*(?:\b(?:after|before|once|whenever|unless|while|as soon as|in case)\b|"
                         r"(?<!know )(?<!check )(?<!see )(?<!sure )(?<!out )(?<!up )(?<!ask )(?<!tell me )(?<!wonder )(?<!remember )(?<!matter )(?<!care )\b(?:if|when)\b(?! (?:is|are|was|were|do|does|did)\b))", re.I)


_ASKS_ONE = re.compile(r"(?:(?:so|and|but|ok|okay|well|hey|puck|also)[\s,]+)*(?:what|who|where|when|why|how|which)(?:'?s|'?re| (?:is|are|was|were)| (?:[\w-]+ ){1,3}(?:is|are|was|were)) ", re.I)
# ("Remind me in ten minutes, stop Jacques.": of that. "Make a routine called lunch, turn on the light, stop Jacques.": but "Start the lunch routine, stop Jacques!")
_REMINDS = re.compile(r"\b(?:remind|reminder)\b|\b(?:make|create|new|add|save|record|define|teach|learn|build|write|set up|call)\b[^.!?]*\broutine\b|\broutine (?:called|named|that|to|where|which)\b", re.I)
# ("You should open the door, stop the robot.", "They clean the deck, stop the robot.": that is how it is done)
_FILLS = r"(?:(?:so|and|but|ok|okay|well|hey|puck|also|then|no|yes|yeah)[\s,]+)*"
_TELLS_A_WAY = re.compile(rf"{_FILLS}(?:(?:i|we|you|they|one)(?: (?:just|also|really))* (?:should|must|ought)\b|(?:you|they|one)(?: (?:just|also|really))* (?:ha(?:ve|s)|needs?) to\b|"
                          r".*\b(?:always|usually|normally|typically)\b|(?:you|they|we) (?!(?:are|were|have|had|need|want|can|could|will|would|may|might|see|saw|smell|hear|heard|feel|felt|think|thought|"
                          r"know|knew|forgot|lost|left|made|broke|got|ran|cut|hurt|hit|put|set|took|went|came|found|fell|did|do|don't|just|really|never|\w+ed|\w+n't)\b)[a-z]+\b)", re.I)
_ASKS = re.compile(_FILLS + r"(?:what|who|where|when|why|how|which|is|are|was|were|do|does|did|can|could|will|would|should|have|has)(?:'?s|'?re|'?ll|'?d|n'?t)?\b", re.I)
_A_CRY = re.compile(r"(?:oh|no|hey|wait|ah+|whoa|woah|shit|fuck|god|jesus|stop|ok|okay|um+|uh+|please|quick|quickly|hang|hold|watch|crap|damn|yikes|ow|ouch)\b")
_TO_DO = re.compile(r"\b(?:to|and) (?!(?:the|a|an|my|our|your|his|her|this|that|these|those|me|him|it|them|us|\d+)\b)[a-z]+", re.I)


def _is_of_that(front: str, between: str) -> bool:
    """("Remind me in ten minutes, stop Jacques.", and not "Remind me in ten minutes, oh no, stop Jacques!")"""
    return _REMINDS.search(front) is not None and commands._CRIES_OR_ASKS.search(between) is None


def _is_over(front: str, cry: str) -> bool:
    """Is what stands in front of a stop, one by name and the last thing they said, over without it? "What's 20 times 30 stop Jacques"."""
    one = commands.parse_one(front)
    if one is not None and (one.kind in _KEPT or (one.label or one.text) and one.kind in ("timer_set", "timer_ask") and not cry):
        return False
    last = re.split(r"[.!?;:]\s+", front.strip())[-1]
    if _is_of_that(front, cry) or _ASKS.match(last) is None and _TELLS_A_WAY.match(last):
        return False
    if "and" in cry.split() and (_ASKS_ONE.match(front) is None or _TO_DO.search(front)) or _ON_A_LIST.search(front):
        return False   # ("Clean the deck and stop the robot", "It's dangerous to open the door and stop the print")
    how = run_on.how(front)
    if how == run_on.BROKEN_OFF:
        return not cry or _A_CRY.match(cry) is not None   # (not "the ones on the right")
    return not _THEN_MAYBE.match(front) and (how == run_on.WHOLE or how == run_on.NO_VERB and one is not None and not one.text and not one.label)


def orders_of(text: str) -> str:
    """These words without what is only yelled in them, or is the matter: "Emergency! Stop Jacques!", "There's smoke! Stop Branzino and the robot!",
    "Branzino, stop. The vat is leaking." Alone each of those is a stop of more than that, and beside a name it is none: heard has weighed it."""
    def only_why(piece: str) -> bool:
        said = _plain(piece)
        return said == "emergency" or bool(said) and re.search(rf"\b(?:{_STOP}|{_END})\b", said) is None and _AN_ORDER.match(piece) is None and \
            (_states(said) or _FREEZE_BARE.fullmatch(said) is not None)
    return " ".join(p for p in re.split(r"(?<=[.,!?;:])\s+", text) if not only_why(p)) or text


# ("The Prusa stop button is broken.", and what Puck says itself: "I can't reach Jacques! Stop it by hand.")
_A_STOP_BUTTON = re.compile(r"(?:button|switch|function|feature|command|key|sign|icon|test|procedure|codon)s?\b|(?:(?:it|him|her|them|that) )?by hand\b")
_BEGIN_ONE = frozenset({"hit", "press", "push", "all", "both", "every", "stop", "halt", "freeze", "pause", "kill", "cancel", "abort", "end", "terminate", "emergency", "e-stop", "estop",
                        "e", "shut", "everything", "tell", "make", "have", "get", "hold", "turn", "switch", "power", "cut", "the", "my", "our"})


def _whole(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    from . import _STARTS
    if _FREEZE_ALL.fullmatch(said):
        return commands.Command(FREEZE, text="it" if not _BY_NAME.search(said) else "run" if _IT_HAS_TO.search(said) else "")
    if _FREEZE_ALL_SOON.fullmatch(said):
        return commands.Command(FREEZE, text="said" if _BY_NAME.search(said) else "it")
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
    if _wrong_now(_HAND_WRONG, said) or _MY_HAND.fullmatch(said):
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
            if name.removesuffix("er") not in said:
                continue
            esc = r"\s+".join(re.escape(w) for w in name.split())
            if name.endswith(" printer"):   # ("Stop the resin print.")
                esc = esc.removesuffix("er") + "(?:er)?"
            if after_a_stop and _compiled(rf"(?:but )?(?:the )?{esc}{_STILL_MOVES}{_NOW}").fullmatch(said):
                return commands.Command(FREEZE, label=m.id, text="still")
            for kind, pattern in _one_forms(esc, m.kind).items():
                if _compiled(pattern).fullmatch(said):
                    if _states(said) and _NOT_NOW.search(said):   # ("Jacques is hitting the rack every time I run this")
                        return None
                    return commands.Command(kind, label=m.id, text="" if kind == RESUME else "said" if _states(said) else
                                            "off" if kind == FREEZE and _SWITCHES.match(said) else "run" if _CALMLY.search(said) else "")
    printers = [m for m in held if m.kind in PRINTERS]
    if printers and ((off := _PRINTER_OFF.fullmatch(said)) or _wrong_now(_PRINTER_WRONG, said)):
        return commands.Command(FREEZE, label=",".join(m.id for m in _printing(printers, FREEZE)), text="off" if off else "said")
    if printers and not _STARTS:   # (one whose file is still on its way there is called off instead: machines.parse)
        for pattern, kind in ((_FREEZE_PRINT, FREEZE), (_KILL_PRINT, KILL), (_RESUME_PRINT, RESUME)):
            if pattern.fullmatch(said):
                return commands.Command(kind, label=",".join(m.id for m in _printing(printers, kind)),
                                        text="" if kind == RESUME else "run" if _CALMLY.search(said) else "print")
    if (m := _ALL_BUT.fullmatch(said)) is not None:
        but = _whole(f"stop {m['those']}", known, held)
        others = [one.id for one in held if but is None or one.id not in ids(but)]
        if others and (but is not None or m["verb"] in ("stop", "halt", "pause")):   # ("Freeze everything but the enzymes.")
            return commands.Command(KILL if re.match(_END, said) or m["good"] else FREEZE, label=",".join(others) if but is not None else "")
    return _several(said, known, held)


_SWITCHES = re.compile(r"(?:turn|switch|shut|power|cut) |kill the power")


# Which one they don't mean: "Stop Jacques, not the Prusa.", "... but leave the Prusa running.", "Don't stop the Prusa, stop Jacques."
# It was said that Puck can't do that on Jacques (a review, 2027-01-01): that one it is, and no other.
_GOES_ON = (r"(?: (?:alone|be|on|up|going|running|printing|moving|pipetting|run|print|go(?: on)?|keep going|continue|carry on|finish|"
            r"as (?:it|he|she) is|for now|please|warm|hot))")
_A_TIMER = r"(?:(?:the|my|our|that|this) )?(?:[\w-]+ ){0,2}?(?:timers?|alarms?)"   # ("Stop Jacques, not the timer.")
# (and not "... but let him finish")
_NOT_THAT = (rf"(?:(?:not|instead of|rather than) (?:on )?(?P<not>.+?)|(?:don't|do not) (?:(?:touch|{_STOP}) (?P<dont>.+?)|{_END} (?P<end>.+?))|leave (?P<leave>.+?){_GOES_ON}*|"
             rf"(?:keep|let(?! (?:him|her|it|them)\b)) (?P<keep>.+?){_GOES_ON}+|(?:keep|go on|carry on|continue) (?P<on>printing|running|going)|"
             rf"keep (?P<timer>{_A_TIMER})|"
             rf"(?P<may>(?!(?:he|she|it|they)\b).+?) (?:can|may|should|must|has to|needs to){_GOES_ON}+)")
_BUT_NOT = re.compile(rf"(?P<stop>.+?) (?:(?:and|but|just|please) )*{_NOT_THAT}")
_FIRST_NOT = re.compile(rf"(?:(?:no|wait|oh|hey|i said) )*{_NOT_THAT} (?:(?:and|but|just|only|instead|please) )*(?P<stop>(?:{_STOP}|{_END}) .+)")
_ONLY_THAT = re.compile(r"\b(?:only|just) |,? (?:only|alone|(?:and )?nothing else)$")
_AND_MORE_THAN_THAT = re.compile(rf" not (?:only|just) .+$|^not (?:only|just) .+?(?= (?:{_STOP}|{_END}) )")   # ("Stop everything, not just Jacques!")
_A_THING = re.compile(r"(?:the|my|our|your|that|this|his|her|any|every|all|him|it|them)\b")


def _but_not_that(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    if (all_of_it := _AND_MORE_THAN_THAT.sub("", said).strip()) != said:
        return _whole(all_of_it, known, held) if not _NEEDS_TROUBLE.fullmatch(all_of_it) else None
    for pattern in (_BUT_NOT, _FIRST_NOT):
        if (m := pattern.fullmatch(said)) is None:
            continue
        which, spared = next((k, v) for k, v in m.groupdict().items() if k != "stop" and v)
        if pattern is _FIRST_NOT and re.search(r"\b(?:i|we|they|he|she|who|which|to|will|would|can|could|may|might|must)$", spared):
            continue   # ("Don't touch the blue keys, they stop the Prusa.")
        stop = _ONLY_THAT.sub("", m["stop"].strip(" .,"))
        cmd, tubes = _whole(stop, known, held) or _within(stop, known, held, said), _NEEDS_TROUBLE.fullmatch(stop)
        if which == "not" and cmd is not None and cmd.kind == FREEZE and cmd.label and (m := re.fullmatch(r"(?:him|her|it|(?:that|this)(?: (?:one|1))?) (?:but )?(.+)", spared)) is not None and \
                (other := _whole(f"stop {m[1]}", known, held)) is not None and other.label:
            return replace(cmd, label=",".join(dict.fromkeys((*ids(cmd), *ids(other)))))   # ("Stop Jacques, not him, the Prusa!": in doubt both)
        if which == "end" and cmd is not None and cmd.kind == FREEZE and not tubes:
            return cmd   # ("Pause Jacques, but don't end the run.")
        but = _whole(f"stop {spared.strip(' .,')}", known, held) if not re.search(r"\bbed\b", spared) else None   # ("... but keep the bed warm")
        if cmd is None or cmd.kind not in (FREEZE, KILL) or cmd.text in ("bare", "cancel") or \
                _LATER.search(spared) and re.fullmatch(_A_TIMER, spared) is None or \
                but is None and which == "not" and not _A_THING.match(spared) or tubes and (but is None or which == "on"):
            continue   # ("Stop Jacques, not now.", "Freeze everything, but leave the lid on.")
        if pattern is _FIRST_NOT and which == "dont" and re.search(r"\btouch $", said[:m.start("dont")]):
            return cmd   # ("Don't touch Jacques! Stop everything!": that is for somebody who stands beside him)
        left = [i for i in ids(cmd) or [one.id for one in held] if but is None or i not in ids(but)]
        if left:
            return replace(cmd, label=",".join(left)) if but is not None else cmd
    if (less := _ONLY_THAT.sub("", said)) != said and not _NEEDS_TROUBLE.fullmatch(less) and (cmd := _whole(less, known, held)) is not None and \
            cmd.text not in ("bare", "it"):
        return cmd   # ("Stop only Jacques.")
    return None


# "Stop Jacques, no, the Prusa!", "... I mean the Prusa.": in doubt both stand still. What is ended, or only paused, is the one that
# they mean: it was the first (a review, 2027-01-01).
_RATHER = re.compile(rf"(?P<stop>(?P<verb>{_STOP}|{_END}) .+?)[.!]? (?:(?:no|wait|sorry|oops|i meant?|or rather)[.!]? )+(?:not (?:the |my )?(?!(?:the|my)\b)\w+[.!]? )?"
                     r"(?:(?:the (?:one|print) )?on )?(?P<meant>.+)")


def _corrected(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    m = _RATHER.fullmatch(said)
    cmd = _whole(f"{m['verb']} {m['meant']}", known, held) if m is not None else None
    if cmd is None or not cmd.label or cmd.text in ("bare", "it", "cancel"):
        return None
    first = _whole(m["stop"], known, held) if cmd.kind == FREEZE else None
    if first is None or first.kind != FREEZE:
        return cmd
    return commands.Command(FREEZE, label=",".join(dict.fromkeys((*ids(first), *ids(cmd)))), text=cmd.text if cmd.text == first.text else "") if first.label else first


def _wrong_now(pattern: re.Pattern, said: str) -> bool:
    hit = pattern.fullmatch(said)
    return hit is not None and not any(_NOT_NOW.search(rest) for rest in hit.groupdict().values() if rest)


_BETWEEN = r",? and (?:also |then )?|,? (?:also|plus) |, ?"
_LISTED = re.compile(rf"(?P<verb>{_STOP}|{_END}|{_ON}) (?:both )?(?P<them>.+(?:{_BETWEEN}| (?=(?:stop|halt|freeze) )).+?)(?P<good> for good)?{_NOW}")
# "Jacques and the Prusa, stop!", "Tell both printers to stop.", "Make the machines stop!"
_MAKE_THEM = re.compile(r"(?:tell|make|have|get|ask|(?:i|we) (?:want|need)) ")
_THEY_STOP = re.compile(rf"(?:{_MAKE_THEM.pattern})?(?:both )?(?P<them>(?!(?:{_STOP}|{_END})\b).+?),? (?:to )?(?P<verb>stop|halt|freeze)(?: it)?{_SOON}")


def _several(said: str, known: list[Machine], held: list[Machine]) -> commands.Command | None:
    """"Stop Jacques and the Prusa." All of them known, or it isn't one ("stop Jacques and set a timer")."""
    if (" and " in said or _MAKE_THEM.match(said)) and (m := _THEY_STOP.fullmatch(said)) is not None:
        cmd = _whole(f"{m['verb']} {m['them']}", known, held)
        return replace(cmd, text="run") if cmd is not None and cmd.kind == FREEZE and not cmd.text and _CALMLY.search(said) else cmd
    m = _LISTED.fullmatch(said) if re.search(r" and |,|also|plus| (?:stop|halt|freeze) ", said) else None
    if m is None:
        return None
    # ("Stop Jacques and stop the Prusa!", "Freeze Jacques and stop the Prusa!")
    again = r"(?:stop|halt|freeze)" if m["verb"] in ("stop", "halt", "freeze") else re.escape(m["verb"])
    names = [re.sub(rf"^{again} ", "", n) for n in re.split(rf"{_BETWEEN}| (?={again} )", m["them"]) if n]
    if len(names) < 2 or any(re.fullmatch(rf"print|{_STOP}|{_END}", n) for n in names):
        return None   # (the beginning of something else: "Stop Jacques and print the case on the Prusa." And one alone is no list: made into a
        #               sentence again it is this one, "Kill Jacques freeze the Prusa for good", and this function called itself without an end)

    @lru_cache(maxsize=None)   # ("Stop Jacques, stop Jacques, stop Jacques ..." twelve times: 0.1 s)
    def one(n: str) -> commands.Command | None:
        return _whole(f"{m['verb']} {n}{m['good'] or ''}", known, held) if not (re.match(rf"(?:print|{_STOP}|{_END})\b", n) or _LISTED.fullmatch(f"{m['verb']} {n}")) else None
    each = []
    for n in names:
        if (cmd := one(n)) is not None:
            each.append(cmd)
            continue
        words = n.split()   # ("Stop Jacques Branzino and the Prusa!")
        two = next(((a, b) for k in range(1, min(len(words), 6)) if (a := one(" ".join(words[:k]))) is not None and a.label and (b := one(" ".join(words[k:]))) is not None and b.label), None)
        if two is None:
            return None
        each += two
    if len(each) < 2 or any(cmd.kind != each[0].kind for cmd in each):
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


# What is mistyped in a hurry, and is no word then: "stpo jacques", "stop the robto"
_TYPED = ("stop", "halt", "freeze", "robot", "print", "prints", "printer", "printers", "printing", "everything", "machine", "machines", "emergency")
_A_WORD = re.compile(r"[^\W_][\w'\u2019]*")


def _one_slip(typed: str, meant: str) -> bool:
    """One letter too many, too few, or another one; or two that changed places."""
    if abs(len(typed) - len(meant)) > 1 or typed == meant:
        return False
    k = next((n for n, (a, b) in enumerate(zip(typed, meant)) if a != b), min(len(typed), len(meant)))
    a, b = typed[k:], meant[k:]
    return a[1:] == b[1:] or a == b[1:] or a[1:] == b or a[:2] == b[1::-1] and a[2:] == b[2:]


# ("Priya is leaving" isn't about the Prusa, though "Priya is" sounds just like it)
_LIKE_A_PERSON = re.compile(r"['\u2019]s\b|\s+(?:is|has|needs|wants|was|just|said|says|took|will|can|left|put|forgot)\b", re.I)


_TO_A_STOP = re.compile(r"\b(?:bring (?P<a>(?:the |my |our )?[\w-]+(?: [\w-]+)?) to a (?:stop|halt|standstill)|put (?P<b>him|her|them|everything) on hold)\b", re.I)


def put_right(text: str) -> str:
    """These words with the names in them as they are, for a stop: "Please stop Bronzino, the vat is empty!", "stpo teh robot". (A name heard wrong
    counted where nothing else was said, in "Stop Bronzino!", and one word beside it cost the stop: a review, 2027-01-01.) Only what is no word of its
    own, and sounds like one of their machines, or is a slip of the finger away from it: "the press" is a press. What is a name as well ("Jake")
    has to sound the very same, and to have nothing beside it but a cry, or what is the matter."""
    from . import _ARTICLE, _apart, _called_out, _names_for, _says_more, _sounds_like, _spoken_names, known_words, names_of_people, ordinary_words, read, sounds
    text = _TO_A_STOP.sub(lambda m: f"stop {m['a'] or m['b']}", text)   # ("Bring him to a stop!")
    words, every = list(_A_WORD.finditer(text)), known_words()
    new = {said for w in words if len(said := w[0].lower()) > 1 and said not in every}
    if not every or len(text) > LONGEST or not (new or _WORTH_A_LOOK.search(text.lower())):
        return text
    known, ordinary, people = read(), ordinary_words(), names_of_people()
    held, mine = _held(known), {*_BEGIN_ONE, *(w for m in known for name in _names_for(m, known) for w in name.split())}
    keys = {sounds(name) for m in held for name in _spoken_names(m)}
    puts: list[tuple[int, int, str]] = []
    for some in (*((w,) for w in words), *zip(words, words[1:])):   # ("Bronzino", and then "bran zino")
        at, said = some[0].start(), re.sub(r"['\u2019]s$", "", text[some[0].start():some[-1].end()].lower())
        to = at + len(said)
        if said in ordinary and said not in people or any(a < to and at < b for a, b, _ in puts) or mine & {*said.split()} or len(some) > 1 and re.fullmatch(r"\S+[ -]\S+", said) is None:
            continue
        key = sounds(said)
        its = [m for m in held if (_sounds_like(said, m=m) or len(some) == 1 and _called_out(said, text[:at], m=m) and (said in new or _only_cries(text[:at], text[to:])))
               and not _says_more(said, m, known) and not (_LIKE_A_PERSON.match(text, some[0].end()) and text[at].isupper() and m.called.startswith("the ") and not re.search(r"\b(?:the|my|our|that|this)\s+$", text[:at], re.I) and
                                                           sounds(some[0][0].lower()) not in {sounds(name) for name in _spoken_names(m)})] if any(key[:-1] == k or abs(len(key) - len(k)) < 2 and _apart(key, k) < 2 for k in keys) else []
        if its:   # (two that sound alike both stand still for it)
            puts.append((at, to, " and ".join(_ARTICLE.sub("", m.called) for m in its)))
        elif said in new and (meant := "the" if said in ("teh", "hte", "th") else next((w for w in (*_TYPED, *sorted(mine)) if len(w) > 3 and _one_slip(said, w)), "")):
            puts.append((at, to, meant))
    for at, to, name in sorted(puts, reverse=True):
        text = text[:at] + name + text[to:]
    return text


# "He's in the rack, stop him!", "Stop him, I forgot the lid!", "Can you stop him?": whoever has been talking of Jacques says that, and none of it was a stop (2027-01-02)
_HIM = re.compile(r"\b(?:stop|halt|pause|freeze) (?:him|her(?=\W*(?:$|[,.!?;:]|\b(?:now|please|right|immediately|at|before|from|or|and|then|he|she|i|it|the|there|we|you|puck|quick|quickly|already|until|till|while|for|so|because|"
                  r"if|when|once|after|in|on|tomorrow|later)\b)))(?![\w'])", re.I)
# ("Get him to stop, he's dripping!". What he is to be told, or has to do, only where he is named: "Jacques is dripping, tell him to stop!")
_MAKE_HIM = re.compile(r"\b(?:(?P<do>make|get|have|(?P<only>tell|ask|need|want)) (?:him|her)|(?P<he>s?he)) (?=(?:(?:to |all )*|(?:just )?(?:needs to|has to|has got to|must) )(?:stop|halt|pause|freeze)"
                       r"(?=\W*(?:$|[,.!?;:]|\b(?:now|please|right now|immediately|at once|before|or|and|he|she|it|there|this|quick|quickly|puck)\b)))", re.I)   # (not "Tell him to stop Jacques.")
# ("It's leaking, stop it and turn on the flashlight!": the light went on, and nothing stood still)
_STOP_THAT = re.compile(r"\b(?:stop|halt) (?:it|that|this|them(?: both)?|both(?: of them)?|the two of them)(?=\W*(?:$|[,.!?;:]|\b(?:and|then|now|please|or|before|right now|immediately|at once|quick|quickly)\b))", re.I)
# Somebody, and no machine: "Tom is leaving with my pipette, stop him!", "My boss is coming, stop him!", "The cat is on the bench, stop him!"
_DID = r"(?:['\u2019]s|\s+(?:is|was|has|just|wants|keeps|took|goes|went|ran|stole|left|got|put|threw|broke|drank|ate|forgot|knocked|dropped|spilled|opened|moved|used|borrowed|lost|thinks|says|needs|likes|hates|walked|called))"
_OF_SOMEBODY = re.compile(rf"\b(?!(?:He|She|It|This|That|There|Who|What|Where|Here|How|Will)\b)([A-Z][a-z]+){_DID}\b|(?i:\b(?:it['\u2019]?s|i see|look at|there goes|trust|here comes))\s+([A-Za-z][a-z]+)\W|^(?!(?:he|she|it|this|that|there|who|what|where|here|how|they|we|you|i|one|everything|something)\b)([a-z]+){_DID}\b")
_SOMEBODY = re.compile(r"(?:^|[.!?;:,]\s+)(?:(?:oh|no|hey|look|wait|shit|god|my god|puck|quick),?\s+)*(?:(?:there['\u2019]?s|there goes|look at|i see|it['\u2019]?s|here comes)\s+)?(?:(?:my|our|your|his|her|the|a|an|that|this|some|[\w]+['\u2019]s)\s+(?:[\w-]+,?\s+){0,2}?(?:boss|manager|prof(?:essor)?|teacher|student|intern|postdoc|"
                       r"electrician|plumber|janitor|cleaner|courier|driver|mailman|visitor|guest|inspector|cop|guard|nurse|doctor|dentist|landlord|neighbou?r|roommate|colleague|coworker|friend|brother|sister|son|daughter|mother|father|"
                       r"mum|mom|dad|wife|husband|girlfriend|boyfriend|partner|kid|child|baby|toddler|boy|girl|guy|dude|man|woman|lady|cat|dog|puppy|kitten|bird|mouse|squirrel|thief|burglar)|mum|mom|dad|grandma|grandpa|(?:somebody|someone)(?!\s+(?:(?:has|needs|ought) to|should|must|(?:had )?better|please)(?:\s+\w+)?\s*(?:\b(?:stop|halt)\b|$))|some guy|(?:dr|doctor|prof|professor|mr|mrs|ms|miss)\.? \w+)"
                       rf"(?:{_DID}\b|\s+(?:in|at|on|outside|with)\b|\s*[,.!])", re.I)
_BY_A_MACHINE = re.compile(r"\b(?:in there|inside|machine|robot|arm|deck|rack|lids?|plates?(?! in the (?:trash|bin|wrong|fridge|freezer))|tips?|gantry|nozzle|print|resin|filament|hands?|fingers?|hurt|stuck|caught|trapped|drip\w*|leak\w*|jam\w*|clog\w*|stringing|spaghetti|nozzle|pipett\w*|aspirat\w*|dispens\w*|crash\w*|collid\w*|smoking|burning|on fire)\b", re.I)
# ("He's leaving with my notebook, stop him!": no machine does)
_ONLY_PEOPLE_DO = re.compile(r"\b(?:drinking|drank|eating (?:my|his|her|the|our) (?:\w+ )?(?:lunch|sandwich|food|cake|cookies?|dinner|breakfast|apple|banana|snacks?)|ate (?:my|the|our) (?!tips?|plates?|filament)\w+|walking (?:out|away|off)|going home|texting|cheating|lying to|crying|"
                             r"(?:took|taking|stole|stealing|borrowed|left with|leaving with|ran off with|walked off with|walking off with) my (?!tips?\b|plates?\b|racks?\b|lids?\b|tubes?\b|samples?\b))", re.I)


def _is_somebody(text: str) -> bool:
    """Is this about a person, or a cat? ("Jock is dripping on the Prusa": no person does)"""
    from . import names_of_people
    return _ONLY_PEOPLE_DO.search(text) is not None or _BY_A_MACHINE.search(text) is None and (_SOMEBODY.search(text) is not None or any((who[1] or who[2] or who[3]).lower() in names_of_people() for who in _OF_SOMEBODY.finditer(text)))


def _what_it_is_about(text: str) -> str:
    """Of what ends in a "stop it", the sentence with what is the matter: this one, or the one before ("The belt is slipping. Stop it!"). "" if there is none:
    "Say that again. Stop it." is Puck's."""
    *before, last = re.split(r"(?<=[.!?;])\s+", text)
    if _STOP_IT.fullmatch(" ".join(re.findall(r"[\w'-]+", _plain(last) or last.lower()))) is None:
        return last
    return f"{before[-1]} {last}" if before and _STOP_IT.fullmatch(" ".join(re.findall(r"[\w'-]+", before[-1].lower()))) is None else ""


def who_is_he(text: str) -> str:
    """These words with the machine for "him": the one that they speak of, or else everything that runs (whom.py). ("Stop him!" alone is heard as it is: "it".)"""
    from . import _ARTICLE, read, whom
    if len(text) > LONGEST or _HIM.search(text) is None and _MAKE_HIM.search(text) is None and _STOP_THAT.search(text) is None:
        return text
    whole = " ".join(re.findall(r"[\w'-]+", commands.strip_wake(text).lower().replace("\u2019", "'")))
    known = read()
    if not (held := _held(known)) or _STOP_IT.fullmatch(hit[1] if (hit := _TWICE.fullmatch(whole)) is not None else whole):
        return text
    heard_so = _hears(text)

    def put(m: re.Match) -> str:
        more, it = m.groupdict(), m.re is _STOP_THAT
        if it and (heard_so is not None or not re.search(r"\w", text[m.end():]) and not re.search(r"[.!?]\s", text[:m.start()]) or
                   _stop_it(known, held, _what_it_is_about(text[:m.end()])) is None):
            return m[0]
        him, goes_on, _ = whom.meant(text, m.start(), m.end(), known, held, "them" if re.search(r"\b(?:them|both)\b", m[0], re.I) else "it" if it else "him")
        if not (him or goes_on) and heard_so is not None and heard_so.label and not any(n in text.lower() for one in held if one.id in ids(heard_so) for n in one.names):
            him = [one for one in held if one.id in ids(heard_so)]   # ("He's going to crash into the Prusa, stop him!": that is the robot)
        if _DID_THEY.search(text[:m.start()]) is not None and re.search(r"n['\u2019]?t\s+\w+\s*$", text[:m.start()], re.I) is None:
            return m[0]
        if not him and not it and (more.get("only") or more.get("he") or _is_somebody(text[:m.start()])):
            return m[0]
        others = [one for one in held if one not in goes_on] if goes_on else []
        name = " and ".join(_ARTICLE.sub("", one.called) if len(him or others) > 1 else one.called for one in him or others) or "everything"
        front = re.split(r"[.!?,;:]", text[:m.start()])[-1].strip().lower()
        comma = ", " if len(front.split()) > 2 and (re.match(r"(?:stop|halt)\b", m[0], re.I) and _TELLS.search(front) is None or m.re is _MAKE_HIM and _tells(front, mark=False)) else ""
        # ("i can't leave branzino like this stop her", "jacques is dripping on the prusa he has to stop")
        return f"{comma}stop {name}" if m.re in (_HIM, _STOP_THAT) else f"{comma}{more['do']} {name} " if more["do"] else f"{comma}{name} "
    for one in (_HIM, _MAKE_HIM, _STOP_THAT):
        text = one.sub(put, text)
    return text


def _only_cries(front: str, behind: str) -> bool:
    return all(not (said := " ".join(w[0].lower() for w in _A_WORD.finditer(part))) or pattern.fullmatch(said) or IS_WRONG.search(said)
               for part, pattern in ((front, _BEFORE_IT), (behind, _BESIDE)))


# "Pause the print while I change the filament.", "Stop Jacques until I'm back.", "Stop the Prusa for ten minutes.": from now on, and Puck says that they are to say resume then.
# (The model had these, and at best it asked first. 2027-01-02.) Not "until he's done", nor "while he's holding a tip": nobody stops him for that long, there a "don't" was lost.
# (but "until it's safe", "until the plate is in", "while the plate is out")
_IT_IS_SO = (r"(?:it(?:'?s| is) (?:\w+ )?(?:safe|clear|ok|okay|fixed|clean|dry|cool|quiet|sorted)|(?:the|this|that|his|its) [\w-]+(?: [\w-]+)?(?:'?s| is| are) (?:back )?"
             r"(?:in|out|back|off|on|loaded|gone|clean|sealed|dry|open|closed|there|fixed))\b(?! (?:for|by|at|with|his|its)\b)")
_THEN_IT_WILL = rf"(?:(?!{_ITS_OWN}\b)\S|{_IT_IS_SO})"
_TO_DO_IT = (r"(?:change|swap|open|close|clean|check|fix|load|unload|refill|replace|get|clear|wipe|take|put|move|look|reach|grab|pick|remove|add|empty|adjust|tighten|cool|talk|think|help|see)")
_FOR_SO_LONG = re.compile(rf"(?<![\s,])[\s,]++(?:(?:un)?till?\s+(?P<until>{_THEN_IT_WILL}.*)|while\s+(?P<while>{_THEN_IT_WILL}.*)|"
                          rf"so(?:\s+that)?\s+(?P<so>(?:i|we|you|nobody|no ?one|everybody|everyone|somebody|someone|[a-z]+ (?=(?:can|could|may|doesn'?t|won'?t)\b))\b.*)|to\s+(?P<to>{_TO_DO_IT}\b.*)|overnight\b|for the (?:night|day|weekend)\b|"
                          rf"for\s+(?:(?:about|around|like|maybe|another|the next|at least)\s+)*(?:{_NUMBER}(?:\s+(?:or|to)\s+{_NUMBER})?|an?(?:\s+(?:few|couple(?:\s+of)?|half|quarter\s+of\s+an?))?|half an)\s+(?:more\s+)?{_UNITS}\b(?!\s+time\b))", re.I)
# "Freeze everything until we need it.", "... so we can extract it next week.", "... until Monday.": that is said of tubes. Only where it speaks of them: "... so I can hear you",
# "... while I mop this up" and "... until I know what's going on" are for the machines, and a list of what somebody may do there (the first try) lost every one that wasn't on it.
_TUBES = (r"(?:tubes?|samples?|primers?|enzymes?|buffers?|kits?|reagents?|pellets?|lysates?|aliquots?|cells?|tissues?|leaves|dna|rna|plasmids?|proteins?|extractions?|preps?|dry ice|minus eighty|freezer|nitrogen|stocks?|glycerol|mixes)")
_A_MONTH = r"(?:january|february|march|april|may(?! (?:be|come|go|get|have|not))|june|july|august|september|october|november|december|christmas|easter)"
_OF_TUBES = re.compile(
    r"\b(?:need|needs|needed|want|wants|use|uses|using) (?:it|them|these|those|this|all of (?:it|them)|everything)\b|\bready (?:to (?:use|go on|start|begin|continue|extract|process|move on)|for (?:it|them|the))\b|^(?:use|needed|required|analysis|processing)\b|^you(?:'?re| are)? (?:ready|need|want)\b|"
    r"\b(?:extract|lyophili[sz]e|freeze[- ]dry|thaw|analy[sz]e|assay|aliquot|digest|lyse|grind|homogeni[sz]e|purify|elute|sonicate|sequence|dissect)(?:s|d|ed|ing)?\b|\b(?:ship|store|process|label|spin|pool|prep|send) (?:it|them|these|those|this|everything)\b|"
    r"\b(?:it|they|everything|nothing|(?:the|my|our) \w+) (?:\w+ )?(?:keeps?|lasts?|stays? (?:fresh|good|cold|frozen|stable)|spoils?|degrades?|rots?|goes? (?:bad|off)|survives?)\b|\b(?:doesn'?t|don'?t|won'?t) (?:spoil|degrade|rot|go bad|thaw|melt)\b|"
    rf"\b(?:prepare|prep|make|mix|get|have|label|finish|order|receive|take|weigh|find) (?:\w+ ){{0,3}}{_TUBES}\b(?! (?:out|off|away|back|from|in there)\b)|\b{_TUBES} (?:is|are|arrives?|comes?|gets? here)\b|"
    rf"(?:^|\b(?:on|until|till|next|in) )(?:{_DAY}|{_A_MONTH})\b|\b(?:tomorrow|tonight|later|next (?:{_DAY}|week|month|year|time|step)|(?:the|this) (?:morning|weekend|extraction|prep|next (?:step|day|extraction|prep)))\b", re.I)
# ("Freeze everything so I can find the tube he dropped.", "... so I can use this.", "... so I can leave at five tonight.": that may be for the machines, and so it is)
_SO_I_CAN = re.compile(rf"(?:(?:that )?(?:i|we) can )?(?:use (?:it|this)|(?:store|label|send) this|(?:find|mix|make|get|take|weigh|prepare|prep|label|finish|order|have) (?:\w+ ){{0,3}}{_TUBES}\b.*|(?!.*\b(?:it|them|these|those)\b).*\b(?:tomorrow|tonight|later|next \w+|(?:the|this) (?:morning|weekend)))\W*", re.I)
_MACHINES = re.compile(r"\b(?:machines?|robots?|printers?|prints?|jacques|branzino|prusa|deck)\b", re.I)
_A_SECOND = re.compile(r"\bfor (?:just )?(?:an?|one|two|a few|a couple(?: of)?|another)(?: (?:quick|little))? (?:sec(?:ond)?s?|min(?:ute)?s?|moments?)\b", re.I)
_BUT_WHY = re.compile(r"^but (?=(?:he|she|it|they|i|we|there|the|something|that|not)\b)", re.I)   # ("Stop Jacques for a second but he dropped the tip")
_OVER_THEN = re.compile(r"(?:\S+\s+){1,3}(?:was|were|had|went|did)\b", re.I)   # ("Jacques stop while I was at lunch?")
# "Stop Jacques to change the tips when he's done.", "... so Tom can change them tomorrow", "... to put in the magnets at layer forty". (Not "... to check if the tip is on", "... while I find out when they come".)
_THEN = re.compile(rf"(?<!check )(?<!see )(?<!know )(?<!sure )(?<!out )(?<!look )(?<!test )(?<!ask )(?<!tell )(?<!hear )\b(?:at (?:{_LAB_TIME} )?(?:{_NUMBER}|half|noon|midnight)\b(?! (?:degrees|percent|volts|rpm)\b)|in (?:{_NUMBER}|an?|half an?) (?:\w+ )?{_UNITS}\b|"
                   rf"tomorrow|tonight|later(?: today)?\W*$|next (?:week|month|time|{_DAY})|on {_DAY}|this (?:evening|afternoon)|(?:when|once|after|as soon as|if|unless) (?:{_ITS_OWN}|the|this|that|his|its|every|each|you'?re done)\b|not (?:now|yet|today))\b", re.I)


def _of_tubes(front: str, why: str, so: bool = False) -> bool:
    why = re.split(r"[.!?;]+(?:\s|$)|,\s", why, maxsplit=1)[0]
    return re.search(r"\bfreeze\b", front, re.I) is not None and _MACHINES.search(front) is None and _OF_TUBES.search(why) is not None and not (so and _SO_I_CAN.fullmatch(why))


def is_put_off(why: str) -> bool:
    """("... so I can change the tips when he's done", "..., not now": but "... because the power goes off in ten minutes" and "... so I can use the printer tonight" are for now)"""
    return any(re.match(r"when|once|after|as soon as|if|unless|not", m[0], re.I) for m in _THEN.finditer(why))


def of_tubes(text: str) -> bool:
    """"Freeze everything so we can extract it next week." (commands takes off what is only a reason)"""
    return (m := _FOR_SO_LONG.search(text)) is not None and _of_tubes(text[:m.start()], m["until"] or m["while"] or m["so"] or m["to"] or "", bool(m["so"]))


def from_now_on(text: str, read: Callable[[str], commands.Command | None]) -> commands.Command | None:
    """What stands in front of an "until I'm back", as `read` has it, with the mark at the end of it all: "Can you stop the Prusa?"."""
    if calls_them_away(text):
        return None
    for m in itertools.islice(_FOR_SO_LONG.finditer(text), 3):
        front, why, rest = text[:m.start()], m["until"] or m["while"] or m["so"] or m["to"] or "", text[m.end():].lstrip(" ,.;:!?")
        # ("Stop Jacques for ten minutes when he's done.", "... at five.", "..., not now.". "..., then let him go on" is for the time after that)
        if not front.strip() or m["while"] and _OVER_THEN.match(why) or not re.match(r"(?:and )?then\b", rest, re.I) and _CHANGES_IT.match(_BUT_WHY.sub("", rest)) is not None or \
                why and not m["until"] and _THEN.search(re.split(r"[.!?;]+(?:\s|$)", why, maxsplit=1)[0]) is not None or \
                _YOU_NEED_TO.match(front) is not None and (m["to"] or re.match(r"you\b", why, re.I)) or \
                (cmd := read(front + ("?" if text.rstrip().endswith("?") else "."))) is None or cmd.text == "bare":
            continue   # ("You have to stop Jacques to change the tips.": that is how it is done)
        if cmd.label or re.search(r"\bfreeze\b", front, re.I) is None or _MACHINES.search(front) is not None or \
                (not _of_tubes(front, why, bool(m["so"])) if why else _A_SECOND.search(m[0]) is not None):
            return cmd
    return None


def heard(text: str) -> commands.Command | None:
    """A stop in these words, one that is to be on its way before anything else is looked at (urgent), or None."""
    if (cmd := _heard(text)) is not None:
        return cmd
    cmd = from_now_on(text or "", _heard)
    # (not said_plainly: "Stop the robot for ten minutes, then add fifty microliters." is how an entry is written)
    return replace(cmd, text="more") if cmd is not None and cmd.text in ("", "print", "said") else cmd


def _heard(text: str) -> commands.Command | None:
    cmd = _hears(text)
    if cmd is not None:
        if cmd.kind != KILL or not cmd.label:
            return cmd
        if (hand := _with_a_hand_in_it(text)) is not None:
            return hand   # ("Cancel the run, my finger is stuck!")
        for part in re.split(r"(?<=[.!?])\s+", text)[:6]:
            if part != text and (first := _hears(part)) is not None and first.kind == FREEZE and first.label and not {*ids(first)} <= {*ids(cmd)}:
                return first   # ("Freeze Jacques and end the run. Cancel the print!": he went on. Puck asks about the print then)
        return cmd
    names = put_right(text or "")
    if _an_order(names) is not None and (his := who_is_he(names)) != names and (him := _hears(his)) is not None:
        return replace(him, text="more")
    if (cry := _ONLY_A_CRY.match(names)) is not None and _ANY_STOP.search(rest := names[cry.end():]) is not None:
        return _heard(rest)   # ("Stop, not the Prusa, stop Jacques!")
    return _wont_stop(names) or _with_a_hand_in_it(names)


def _with_a_hand_in_it(text: str) -> commands.Command | None:
    """"Pause the print, my hand is in there!": that only paused it, and everything else went on."""
    said = text.lower().replace("\u2019", "'")
    if len(text) > LONGEST or _IT_HURTS.search(said) is None or _STOPS_IT.search(said) is None or _ANOTHER_TIME.search(said) or _FOR_A_PAGE.search(said) or _ASKS_WHETHER.match(said) or _IS_TOLD.search(text):
        return None
    from . import read
    return commands.Command(FREEZE, label=_all_but_those(text, known), text="more") if _held(known := read()) else None


_STOPS_IT = re.compile(r"\b(?:stop|halt|pause|freeze|kill|abort|cancel|hold)\b")
_ASKS_WHETHER = re.compile(r"\W*(?:(?:hey|puck|so|and|ok|okay)\W+)*(?:do|does|did|is|are|was|will|would|should|what|how|why|who|where|can (?:i|we|he|it)|may i|could (?:i|we|he|it))\b")


_ONLY_A_CRY = re.compile(r"\s*(?:(?:stop|halt)\b[\s,.!]+)+(?=\w)", re.I)


# "Jacques crashed and he won't stop!", "Jacques dropped the plate, I want him stopped!", "..., I can't stop him!": with "is leaking" in front these stopped him, and with
# what has happened they did nothing (also in 1.47.3)
_HE_WONT = re.compile(r"(?<![\w'\u2019])(?:[\s,.;!-]|\b(?:and|but|so|because|cause|now)\b)*(?:"
                      r"\b(?:(?:i|we)(?:['\u2019]?d)?(?: really| just)? (?:want|need|like)|(?:please |somebody |someone |can you |could you )?(?:get|have)) (?P<a>him|her|it|them) (?:stopped|halted)|"
                      r"\b(?P<b>he|she|it|they)(?: just| still| really)*(?:(?:['\u2019]?s| is|['\u2019]?re| are)(?: still)? not stopping| (?:is|are)n['\u2019]?t stopping| (?:has|have)n['\u2019]?t stopped(?: yet)?| (?:does|do|did)n['\u2019]?t stop|"
                      r" won['\u2019]?t stop| will not stop| never stopped| (?:just )?(?:keeps|keep) (?:on )?going| (?:needs?|ha(?:s|ve)(?: got)?|got) to (?:be stopped|stop)| must (?:be stopped|stop))|"
                      r"\b(?:i|we|you|nobody|no ?one)(?: just| still)* (?:can(?:['\u2019]?t|not| not)?|could(?:n['\u2019]?t)?) (?:stop|halt|get|make) (?P<c>him|her|it|them)(?: to stop| stop)?)"
                      r"(?: (?:now|right now|right away|immediately|at once|please|any ?more|again|at all))*[\s.,!]*$", re.I)
# ("Note that Jacques crashed and he won't stop.", "Tell Tom that ...": for a page, and for Tom)
_FOR_A_PAGE = re.compile(r"^\W*(?:(?:hey|ok|okay|please|can you|could you|and|so|puck)\W+)*(?:note|write|log|jot|record|remember|remind|add|put|tell|text|ask|message|email|call|let|send|say|read|translate)\b|\b(?:told|said|asked) ", re.I)
_ANOTHER_TIME = re.compile(rf"\b(?:yesterday|last (?:night|week|time|month|year|{_DAY})|(?:on|next|every) {_DAY}|earlier|ago|always|usually|sometimes|often|every time|whenever|when|if|once|unless|tomorrow|until|till|before|after)\b", re.I)


def _wont_stop(text: str) -> commands.Command | None:
    """The stop that is meant where one of their machines, by its name, is in trouble and doesn't stop."""
    from . import read, whom
    if len(text) > LONGEST or (m := _HE_WONT.search(text)) is None or not m.start() or text.rstrip().endswith("?") or _ANOTHER_TIME.search(text) or _FOR_A_PAGE.search(text) or \
            m["c"] and not re.search(r"\b(?:can|could)(?:['\u2019]?t|n['\u2019]?t|not| not)\b|\b(?:nobody|no ?one)\b", m[0], re.I):
        return None
    known = read()
    if not (held := _held(known)) or not (named := {one.id for _, _, ones in whom.spots(text[:m.start()], known, held) for one in ones}):
        return None
    him = {"he": "him", "she": "her", "they": "them"}.get(he := (m["a"] or m["b"] or m["c"]).lower(), he)
    cmd = _hears(who_is_he(f"{text[:m.start()]}, stop {him}!"))
    return replace(cmd, text="more") if cmd is not None and cmd.kind == FREEZE and named & {*ids(cmd)} else None


def _an_order(text: str) -> tuple[int, int, str] | None:
    """Where in these words a stop stands that names nobody, the last one, and whether it is for "him", "it" or "them"."""
    found = list(_NAMES_NOBODY.finditer(text.lower().replace("\u2019", "'"))) if len(text) <= LONGEST else []
    return (*found[-1].span(), "them" if re.search(r"\b(?:them|both|all)\b", found[-1][0]) else "him" if re.search(r"\b(?:him|her|he|she)\b", found[-1][0]) else "it") if found else None


def _for_whom(cmd: commands.Command, text: str, order: tuple[int, int, str], known: list[Machine]) -> commands.Command:
    """A stop with a name in the sentence, and none in the stop itself. ("He's dripping on the Prusa, stop him!", "It's leaking on the Prusa, stop it!" stopped the Prusa, also in 1.47.3.)"""
    from . import whom
    if cmd.text in ("bare", "print", "protocol") or not whom.spots(text, known, held := _held(known)):
        return cmd   # ("The arm is hitting the rack, stop it!")
    his, goes_on, _ = whom.meant(text, *order[:2], known, held, order[2])
    those = {m.id: None for m in (*his, *(whom.ordered(text, known, held) if his else ()))} or {m.id: None for m in held if goes_on and m not in goes_on}
    return replace(cmd, label=",".join(those))


def _hears(text: str) -> commands.Command | None:
    """A stop in these words, one that is to be on its way before anything else is looked at (urgent), or None. A name
    that was heard wrong counts, for a stop: "Stop Bronzino!", and "Kill Bronzino!", which asks by the name before it ends
    anything."""
    from . import _STARTS, read, sounds_like, whom
    text = put_right(_its_end(text or ""))
    said = _plain(text)
    if not said or not _WORTH_A_LOOK.search(said):
        return None
    known = read()
    if not (held := _held(known)):
        return None
    if (right := whom.put_names(text, known, held)) != text:
        said, text = _plain(right), right   # ("The Prussia is leaking, stop it!")
    cmd = parse(said, known, text)
    if cmd is None and is_none(said, text):
        return None
    if cmd is None:
        cmd = _and_more(said, known, held, text)
    if cmd is None and _THE_PROTOCOL.fullmatch(said) and (robots := [m.id for m in held if m.kind not in PRINTERS]):
        cmd = commands.Command(FREEZE, label=",".join(robots), text="protocol")
    if cmd is None and not (_states(said) and (_NOT_NOW.search(said) or text.rstrip().endswith("?"))) and \
            (guess := sounds_like(text)) is not None and guess[0].kind in (FREEZE, KILL) and \
            not any(i in _STARTS for i in ids(guess[0])):   # (a print on its way there is called off: machines.parse)
        cmd = guess[0]
    if cmd is None:
        cmd = _stop_it(known, held, text)
    if cmd is None and (both := apart(text)) is not None:
        cmd = both[0]
    if cmd is None and len(text) <= LONGEST and (short := whom.shortened(text, known, held)) != text:
        cmd = _hears(short)   # ("Stop Jacques as well as the Prusa, what a mess!")
    return _and_those(cmd, known, text) if urgent(cmd) else None


_BEGINS = re.compile(rf"(?:^|[.!?,;:]|\b(?:and|then|so|but|also|okay|ok|puck)\b)[\s,]*(?:(?:can|could|will|would) you |(?:i|we)(?:'?d)? (?:want|need|like) (?:you )?to |"
                     rf"(?:please|just|now|quickly|only),? )*(?P<stop>(?:{_STOP}|{_END}|emergency)\b[^.!?,;:]*?)(?=[.!?,;:]|\s*$|\s(?:and|then|so|but)\b)", re.I)
_OR_RATHER = re.compile(r"[\s.,!]*(?:no|wait|sorry|oops|i meant?|or rather)\b", re.I)
_STOP_HIM = re.compile(r"(?:stop|halt|pause|freeze) (?:him|her)(?:,? (?:now|please|right now|immediately|at once|puck))*\s*", re.I)


def one_is_left(text: str, cmd: commands.Command) -> bool:
    """Is a stop for a machine of theirs in it that is neither done nor kept in a note? "Only the blue one, halt Jacques right away! Print it
    again?" asked about the print, and he went on without a word (a review, 2027-01-01)."""
    done = commands.parts(cmd)
    if any(c.kind == "not_done" for c in done) or not (found := list(itertools.islice(_BEGINS.finditer(text), 6))) or \
            len(found) == 1 and len(done) == 1 and done[0].kind in (FREEZE, KILL) and not text[:found[0].start()].strip():
        return False
    from . import parse as read_one, read
    held = {m.id for m in _held(read())}

    def those(*what: tuple[str, str]) -> set[str]:
        return {i for c in done if (c.kind, "") in what or (c.kind, c.text) in what for i in ids(c) or held}
    ended = those((KILL, ""), ("machine_act", "cancel"))
    stand = ended | those((FREEZE, ""), ("machine_act", "pause"))
    kept = " ".join(re.sub(r"\W+", " ", f"{c.text} {c.label}".lower()) for c in done)
    for m in found:
        if re.sub(r"\W+", " ", m["stop"].lower()).strip() in kept or _OR_RATHER.match(text, m.end()) or _READS_OUT.search(text[:m.start("stop")]):
            continue
        if _STOP_HIM.fullmatch(m["stop"]):   # ("Stop him. Turn off the flashlight.": whichever of them that is. "Jacques is crashing, stop him!" went out at once)
            if not stand and re.search(r"(?:^|[.!?,;:])\s*(?:(?:please|just|now|quickly),? )*$", text[:m.start("stop")], re.I) and heard(text) is None:
                return True
            continue
        want = read_one(m["stop"])
        if want is None or want.kind not in (FREEZE, KILL) and (want.kind, want.text) not in (("machine_act", "pause"), ("machine_act", "cancel")):
            continue
        whose, does = {*ids(want)}, ended if want.kind == KILL or want.text == "cancel" else stand
        # (the print is on one of the printers)
        if whose and not (whose & does if want.text == "print" else whose <= does) or not whose and m["stop"].lower().startswith("emergency") and not held <= stand:
            return True
    return False


def _its_end(text: str) -> str:
    """Of a long one, its last sentences: a shout comes at the end of whatever they were saying."""
    sentences = [p for p in re.split(r"(?<=[.!?])\s+", text.strip()[-4 * LONGEST:]) if p]
    while len(text) > LONGEST and len(sentences) > 1:
        text = " ".join(sentences := sentences[1:])
    return text if len(text) <= LONGEST else ""


_A_MISHAP = re.compile(r"\b(?:dropp(?:ed|ing)|miss(?:ed|ing|es)|fell|messed|screwed|fail(?:ed|ing|s)|slipp(?:ed|ing)|empty|shifted|acting (?:up|weird|strange|funny)|pipetting air)\b")


_HE_DOES = re.compile(r"(?:(?:oh|no|hey|wait|shit|damn|god|my|so|and|but|look|now|because) )*s?he\b(?:'s)?(?= \w)")
# (a stop that says "him", or nothing at all: whom it is for stands beside it. Not "Stop that failed print on the Prusa.", "Get Jacques to stop!")
_NAMES_NOBODY = re.compile(r"\b(?:stop|halt) (?:(?:it|him|her|them|both|the two of them)\b(?: both| of them)?(?!\s+(?:the|my|our|printers?|machines?|robots?)\b)|(?:that|this)\b(?=\W*(?:$|[.,!?;:]|(?:and|then|now|please|or|before|right|at once|not|leave|immediately|quick|quickly)\b)))|"
                           r"(?<!damn )(?<!fuck )(?<!darn )(?<!screw )(?<!hold )\b(?:(?:make|get|have|help|let|see) (?:it|him|her|them|that) (?:to )?|(?:it|him|her|them|that) to |(?:it|he|she|they|that) (?:has to |have to |needs to |need to |must |should ))(?:all )?stop\b(?! (?:the|my|our|at|when|every)\b)|"
                           r"(?<!\bto )\b(?:stop|halt)\b(?=(?:\W+(?:now|please|puck|stop|halt))*\W*(?:$|[.,!?;:]))")


_ASKS_FOR_IT = re.compile(rf" (?:{_ASKING}|(?:can|could|will|would) (?:you|somebody|someone)(?: please| just| quickly)?|(?:we|you|i|somebody|someone) (?:have to|need to|must|should|gotta|got to|better)|(?:i|we) (?:need|want) you to)$")


def _stop_it(known: list[Machine], held: list[Machine], text: str) -> commands.Command | None:
    """"Stop it!", "Stop, stop, stop!", and "The arm is hitting the rack, stop!": the machine by its name, or all."""
    from . import whom
    somebody = _is_somebody(text)
    text = _OATH.sub("", commands.strip_wake(text).lower().replace("’", "'"))
    whole = " ".join(re.findall(r"[\w'-]+", text))   # (as it was heard: skills.plain makes "stop" of "Stop, stop!")
    if _STOP_IT.fullmatch(hit[1] if (hit := _TWICE.fullmatch(whole)) is not None else whole):
        return commands.Command(FREEZE, text="it")
    pieces = []
    for part in filter(None, (p.strip(" -") for p in re.split(r"[.,!?;:]+", text))):
        front, *behind = re.split(r"\b(?=(?:stop|halt) (?:it|him|her|that|this|them|both)\b)|\b(?=make (?:it|him|her|them|that) (?:all )?stop\b)|\b(?=(?:stop|halt)(?: (?:stop|now|please|puck))*$)", part, maxsplit=1)
        front = front.strip()
        if behind and (asks := _ASKS_FOR_IT.search(front)) is not None and _tells(front[:asks.start()], mark=False):
            front = front[:asks.start()]   # ("jacques is dripping on the prusa can you stop it")
        if behind and (_TELLS.search(front) and _BEFORE_IT.fullmatch(front) is None or _STOP_ONCE.fullmatch(behind[0]) and re.search(r"^(?:did|does|do|will|would|can|could|should|when|why|how)\b|\b(?:the|an?|my|this|that|emergency|bus|full|hard|dead|end|limit|next|first|last)$", front) or
                       _STOP_ONCE.fullmatch(behind[0]) and whom.asks_whether(front, known, held)):
            front, behind = part, []   # ("The nozzle hit the bed, so I had to stop it.", "I hit the emergency stop."; "They won't stop, stop them!")
        pieces += [p for p in (front, *behind) if p]
    stops = [p for p in pieces if _STOP_IT.fullmatch(p) or _STOP_ONCE.fullmatch(p)]
    others = [p for p in pieces if p not in stops]
    rest = " ".join(others)
    if not stops or any(_ONLY_IF.match(p) for p in others) or len(rest.split()) > 20:
        return None
    at, to, by = _an_order(text) or (-1, -1, "it")
    his, goes_on, sure = whom.meant(text, at, to, known, held, by)
    named = [m.id for m in his] or [m.id for m in held if m not in goes_on] * bool(goes_on)
    if not his and all(_NOT_THEIRS.search(p) or _BESIDE.fullmatch(p) for p in others) and others and any(_NOT_THEIRS.search(p) for p in others):
        return None
    asked = [p for p in others if _IF.match(p)]   # ("Is that smoke? Stop it!", and not "How do I stop it?")
    if by == "it" and not any(_STOP_IT.fullmatch(p) for p in stops) and any(_ABOUT_WHAT.search(p) for p in others) and not IS_WRONG.search(rest):
        return None   # ("No, I asked about Jacques, not the Prusa, stop.")
    bad = all(p in asked or _tells(p) for p in others) and any(_GOES_BAD.search(p) and (_AN_IT.match(p) or _IS_IT.match(p)) for p in others)
    if asked and not (bad or sure):
        return None
    wrong = _TROUBLE.search(rest) or _CRASH.search(rest) or _GOES_BAD.search(rest)
    if not (wrong or bad or sure or named and _A_MISHAP.search(rest) and not any(_TELLS_HOW.search(p) or _TELLS_NO_NEWS.search(p) or re.search(r"\bnot\b|n't\b|\bnever\b", p) for p in others)):
        return None   # ("Jacques dropped a tip again, stop him.")
    if _IT_HURTS.search(rest) or _IN_THERE.search(rest):
        return commands.Command(FREEZE)   # (whatever is being written down, and whichever machine it is)
    if named or _ITS_PARTS.search(rest) or _CRASH.search(rest):
        # ("The Prusa was stringing, stop it, dry the filament.": a line of an entry. A review, 2027-01-02)
        last = max(n for n, p in enumerate(pieces) if p in stops)
        steps = [p for p in pieces[last + 1:] if _BESIDE.fullmatch(p) is None and not _tells(p) and not IS_WRONG.search(p)]
        return commands.Command(FREEZE, label=",".join(named), text="and" if steps else "said" if wrong or _A_MISHAP.search(rest) else "more")
    if wrong and whom.spots(text, known, held) or by == "him" and any(_HE_DOES.match(p) for p in others):
        return None if somebody else commands.Command(FREEZE, text="more")   # ("Jock is dripping on the Prusa, stop him!", "he keeps going stop him")
    # ("It's leaking, stop it!", "I forgot the lid, stop it!", and not "The gel is leaking, stop it.". Puck said "Okay.", and everything went on: also in 1.47.3)
    # (And it is about them while a timer rings, or Puck measures something, too: no timer leaks, or is going to hit the lid. "It's making that noise, stop it!" may be about one.)
    return commands.Command(FREEZE, text="more" if any(_GOES_BAD.search(p) and _AN_IT.match(p) and _OF_A_TIMER_TOO.fullmatch(p) is None for p in others) else "it") if bad else None


# (and what has nothing to do with them: "That's the wrong song, stop it.", "I forgot my keys, stop it.")
_NOT_THEIRS = re.compile(r"\bwrong (?:song|answer|list|notes?|page|paper|protocol|voice|timer|alarm|words?|language|name|number|question|recipe|file|music|station|podcast|video|channel|chat|bus|train|day|time|date|way around|unit|units)\b|"
                         r"\bforgot (?:my|the|his|her) (?:\w+ )?(?:keys?|phone|coffee|lunch|wallet|jacket|timer|alarm|laptop|bag|badge|glasses|umbrella|car|homework|password|name|words?|question|time|appointment|meeting|birthday)\b|"
                         r"\bforgot to (?:eat|drink|call|text|sleep|email|ask|say|tell|mention|write|reply|answer)\b|\bdropped my (?:phone|keys|coffee|lunch|wallet|glasses)\b|"
                         r"\bmiss(?:ed|ing) (?:the|my|a) (?:bus|train|answer|call|flight|question|point|meeting|stop|class|appointment|first part|last part|beginning|end)\b|"
                         r"\bi(?:'?m| am| was| got it)? (?:so |all |completely )?(?:stuck (?:in traffic|on (?:this|that|it)|at (?:work|home|the office)|in a meeting)|wrong|going to fall asleep)\b|\bnoise is you\b")
_AN_IT = re.compile(r"(?:(?:oh|no|hey|wait|shit|damn|god|my|so|and|but|look|now) )*(?:(?:[a-z]+(?= is (?:caught|trapped|pinned|stuck in)\b)|(?:my|his|her|our) [\w-]+(?= (?:fell (?:in|into|under)|(?:is|got) (?:caught|stuck|pulled|sucked))\b))|(?:it|something|everything|that|this|there|i|we|they)(?:'?(?:s|re|ve|ll|m|d))?|no|wrong|(?:the|my|our|his|its|that|this) (?:(?!(?:hot|stir|stirring|heating|heat|warming|magnetic|gel|agar|petri)\b)[\w-]+ )?"
                    r"(?:lids?|other one|covers?|plates?|tips?|racks?|belt|pipette|head|nozzle|bed|arm|deck|needle|tubes?|reservoir|trash|chute|labware|filament|resin|vat|door|magnets?|module|layers?|print|part|supports?|raft|cable|wire|fan|motor)(?:'?s)?)\b")
_ABOUT_WHAT = re.compile(r"\b(?:ask(?:ed|ing)?|read(?:ing)?|talk(?:ing|ed)?|tell(?:ing)?|told|hear(?:ing)?|know|say(?:ing)?|speaking)\b.* about\b|\byou(?:'?re| are) (?:reading|talking|telling|saying)\b")
_ONLY_IF = re.compile(r"(?:if|when|whenever|in case|unless|once|after|before|should(?! (?:the |my )?[\w-]+ (?:be|look|sound|do|make|smell)\b))\b")   # ("Should Jacques be doing that? Stop him!")
_IS_IT = re.compile(r"(?:(?:oh|no|hey|wait|shit|damn|god|my|so|and|but|look|now) )*(?:is|are|was|were|what'?s|what is|why is|why'?s|where is|where'?s|did|does) (?:that|this|it|he|she|there|those|these|the|my|something)\b")
# (no timer does that, and no answer of Puck's)
_GOES_BAD = re.compile(r"\b(?:crack\w*|problem(?! with (?:my|the|this) (?:gel|code|data|phone|paper|result\w*|assay|math)\b)|smoke|sparks?|sparking|flames|pinch\w*|crush\w*|shak(?:es|ing)|vibrat\w*|rattl\w*|wobbl\w*|spray\w*|splash\w*|squirt\w*|squeak\w*|pour(?:s|ing)|scrap(?:es|ing)|drag(?:s|ging)|pull(?:s|ing)|eat(?:s|ing)|everywhere|upside down|empty|in the way|"
                       r"(?:still |not )?moving|starting|started by itself|all gone|collid\w*|peel(?:s|ing)|bend(?:s|ing)|won'?t stop|(?:it'?s|is|too|so|getting) hot|left (?:the|my|a|an|some|his|her) (?:[\w-]+ )?[\w-]+ (?:in|on|under|inside)|(?:don'?t|do not) like (?:the|that) (?:sound|look|smell|noise|way)|i smell|gas(?! (?:bill|station|stove)\b)|puddle|popp(?:ed|ing) off|a (?:loud )?(?:crack|bang|crunch|pop|thud|snap)|caught|torn|(?:haven'?t|didn'?t|have not|did not) (?:taken?|load(?:ed)?|put|remove[d]?|close[d]?|open(?:ed)?|change[d]?|empt(?:y|ied)|fill(?:ed)?)|"
                       r"fight\w*|(?:lid|cover|door|plate|rack|tip|magnet|module)(?:'?s| is) (?:on|off|open|closed)|(?:isn'?t|aren'?t|is not|not) (?:in|on|there|loaded|closed|seated|clicked in)|drip(?:s|ping)|slipp(?:ing|ed)|bent|crooked|nonsense|garbage|printing (?:air|in the air)|r(?:unning|an|uns) dry|noise|wrong|miss(?:ed|es|ing) (?:the|a|an|every|one|his|its)|fell|falling|dropp(?:ed|ing)|knock\w*|"
                       r"(?:going|about) to (?:hit|crash|fall|break|knock|spill|jam|burn|overflow|tip)|hit(?:s|ting)?|broke\w*|breaking|forgot (?:the|to|his|my)|(?:no|not a) (?:plates?|tips?|lids?|racks?|tubes?|trash|labware|filament|resin|water|buffer|reservoir|magnets?)|"
                       r"still (?:on|in|open|closed)|too (?:hot|low|high|close|fast|far)|boil(?:s|ing) over|out of (?:tips|filament|resin|ink|control)|leak(?:s|ing)|smell(?:s|ing)|stink(?:s|ing)|smok(?:es|ing)|burn(?:s|ing)|stuck|jam(?:s|med|ming)|grind(?:s|ing)|spaghetti|tangl\w+|c(?:ame|oming) off|clog\w*|stringing|overflow\w*|spill(?:s|ing))\b")
_OF_A_TIMER_TOO = re.compile(r"(?:(?:no|all|so|oh|still|completely|totally) )*wrong|(?:(?:oh|no|hey|wait|my|so|and|but|look|now) )*(?:it|that|this|something|everything)(?:'?s| is| keeps)? (?:(?:just|still|all|always|again|been) )*"
                             r"(?:(?:making|doing|got) .*\bnoise\b.*|(?:the )?wrong(?: (?:one|again|timer|alarm))?|on|stuck)(?: again)?")
_IN_THERE = re.compile(r"\b(?:hand|fingers?|thumb|sleeve|hair)\b.*\b(?:in|under|between|caught|stuck)\b")
_TELLS = re.compile(r"\b(?:to|not|should|could|would|can|may|might|must|will|i|we|you|he|she|it|they|did|does|do|and|so|then|or)$|(?<!\bis)(?<!\bare)(?<!\bhas)(?<!\bwas)(?<!\bhave)(?<!\bhad)n't$|\b(?:let|make|help(?! (?:me|us)$)|watch|see) (?:the |my )?[\w-]+$|"
                    r"\b(?!do (?:that|this|it|so)$)(?:will|would|did|does|do|can|could|should|may|might|must) (?:the |my )?[\w-]+$", re.M)   # ("It's stuck, will Jacques stop")


def warm() -> None:
    """At Puck's start, in a thread: the patterns are made of their machines' names, many hundreds, and made on the first
    stop they cost it a quarter of a second, and the first sentence of any kind a whole one (a review, 2027-01-01)."""
    from . import parse as about_a_machine, read
    for text in ("Stop the zebra!", "Kill the zebra!", "Oh no stop the zebra he's crashing", "The zebra is stuck. Stop it!"):
        heard(text)
    known = read()
    for name in dict.fromkeys(name for m in known for name in _names_for(m, known)):
        _whole(f"the zebra and {name}", known, _held(known))
        about_a_machine(f"the zebra and {name}")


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
