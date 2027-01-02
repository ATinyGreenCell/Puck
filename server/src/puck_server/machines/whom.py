"""Which of their machines a stop is for, where it doesn't say so itself: "Jacques is dripping on the Prusa, stop him!", "The Prusa is stringing, stop it!", "Stop Jacques,
Branzino is leaking too!".

What was here at first looked for the one that is meant, and wherever it was wrong about that, the one that was crashing went on and the others stood still ("Don't let Jacques hit the
lid, stop him!": a review, 2027-01-02, and two before it had found the same fault elsewhere). So it is the other way round. Every machine counts that may be meant, and one is left out only
  - if it is to go on, in so many words: "leave the Prusa alone", "the Prusa is fine", "stop him, not the Prusa",
  - if it is what another one, that is named too, does something to, and the stop is for "him": "Jacques is dripping on the Prusa, stop him!" (for "stop it!" both stand still),
  - if it only does its work ("the Prusa is printing"), beside one that is in trouble.
With nobody left, it is all of them but those that are to go on. One too many costs the word "resume"."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from . import stop_words

# What may stand in front of a name that what comes next is about: "Oh no, Jacques is crashing", "It's Jacques", "How is Jacques doing"
_FILL = (r"(?:(?:oh|ah|no|nah|nope|hey|hi|and|but|so|now|wait|hold on|hang on|come on|watch out|careful|hurry|hurry up|look|look at|puck|shit|crap|damn|fuck|help|because|['\u2019]?cause|then|god|my|jesus|ok|okay|well|um+|uh+|uh oh|quick|please|just|also|next|only|yes|yeah|"
         r"sorry|seriously|guys|i said|i mean|i meant|i think|i guess|looks like|i see|see|it['\u2019]?s|it is|that['\u2019]?s|that is|is|is that|is it|was that|was it|how['\u2019]?s|how is|what['\u2019]?s|what is|what about|"
         r"what does|where['\u2019]?s|where is|why['\u2019]?s|why is|why does|this one|that one|the one is|it was|that was|maybe|probably|now it['\u2019]?s|or)[\s,]+)*")
_FILLED = re.compile(_FILL.replace(r")[\s,]+)*", r")(?:[\s,]+|$))*"), re.I)
_TAIL = r"(?:\s+(?:now|again|already|too|as well|by itself|by himself|for now|though|please|then|thanks|okay|ok|puck|there|today|at the moment|as (?:it|he|she) is))*"
# Who is to go on, as an order: "leave the Prusa alone", "let Branzino finish", "forget the Prusa", "don't touch the Prusa". (Not "I can't leave Jacques like this", "Don't let Jacques crash".)
_SPARE = re.compile(rf"{_FILL}(?P<how>leave|keep|let|never ?mind|forget(?: about)?|(?:don['\u2019]?t|do not) (?:stop|pause|halt|freeze)|(?:just |only )?not|anything but|except(?: for)?|but|other than|apart from|besides)\s*", re.I)
# ("the nozzle is clogged leave jacques stop it", as it comes without its marks)
_SPARE_LAST = re.compile(r"(?<!\bto )(?<!\bi )(?<!\byou )(?<!\bwe )(?<!\bhe )(?<!\bwho )(?<!\bme )(?<!\bwill )(?<!\bjust )(?<!\bcould )(?<!\bwould )(?<!\bshould )(?<!\bplease )(?<!n't )(?<!n\u2019t )(?<!\bnever )(?<!\bnot )(?<!\bis )(?<!\bwas )(?<!'s )(?<!'m )(?<!\bbut )"
                         r"\b(?P<how>leave|keep|not)\s*$", re.I)
_SPARED = {
    "leave": re.compile(rf"(?!\s+(?:in |over |right )?(?:there|here)\b)(?:\s+(?:alone|be|on|running|going|printing|out of (?:it|this)|(?:to|so) (?:finish|run|print)\b.*))?{_TAIL}\W*", re.I),
    "keep": re.compile(rf"\s+(?:going|running|printing|on|at it)(?!\s+(?:there|here)\b){_TAIL}\W*", re.I),
    "let": re.compile(rf"\s+(?:be|run|go|go on|stay on|carry on|continue|keep (?:going|running|printing)|print|finish|complete|do (?:its|his|her) (?:thing|job|work|bit))(?: (?:its|his|her|the|that|this) [\w-]+)?{_TAIL}\W*", re.I),
    "": re.compile(rf"{_TAIL}\W*", re.I)}
# ...and as a statement, to the end of its clause: "the Prusa is fine", "Jacques can go on". (Not "Jacques is still going", nor "is on the Prusa".)
_IS = r"(?:['\u2019]?s|\s+(?:is|are|looks|seems|(?:is|['\u2019]s) doing))"
_IS_FINE = re.compile(rf"(?:{_IS}(?:\s+(?:all|just|still|doing|running|printing|perfectly|totally|completely|absolutely|working|now|actually|really|probably|good and))*\s+(?:fine|okay|ok|good|great|well|alright|all right|perfect|safe|innocent|"
                      r"not (?:the )?(?:problem|issue|one|it))|\s+(?:can|may|should|could|must|has to|needs to|gets to)(?:\s+(?:just|still|probably|stay and))*\s+(?:go on|keep (?:going|running|printing|on)|continue|finish(?: \w+ \w+)?|run(?: on)?|"
                      rf"stay on|carry on|print(?: on)?)|\s+stays on(?! (?:the|my|a|his|her|its)\b)|\s+(?:doesn['\u2019]?t|does not) (?:matter|need to(?: stop)?|have to(?: stop)?)){_TAIL}\W*", re.I)
_FINE_AND_THEN = re.compile(rf"{_IS}(?:\s+(?:all|just|still|doing|running|printing))*\s+(?:fine|okay|ok|good|great|alright)\s+(?=(?:it|he|she|they|the|there|that|this|i|we|you|my|something)(?:['\u2019]|\s+\w))", re.I)
_WAS_FINE = re.compile(rf"\s+(?:was|were|has been)(?:\s+\w+)?\s+(?:fine|okay|ok|good|alright|right|working){_TAIL}\W*", re.I)
_OVER = re.compile(rf"(?:\s+(?:can|may|could)\s+(?:wait|stay(?: there| here)?)|(?:{_IS}|\s+(?:has|had|was|just))?(?:\s+(?:all|just|already|now|almost|nearly|finally))*\s+(?:done|finished|off|stopped|ready|idle|paused|free|waiting|quiet|next)){_TAIL}\W*", re.I)
_AT_WORK = re.compile(rf"(?:{_IS}|\s+(?:was|keeps|has been|just))?(?:\s+(?:just|already|now|still|only))*\s+(?:printing|running|working|heating(?: up)?|warming(?: up)?|homing|pipetting|calibrating|busy|started|starting|loaded|doing (?:its|his|her|a|the|my) \w+)"
                      rf"(?: (?:its|his|her|a|the|my) [\w-]+(?: [\w-]+)?)?{_TAIL}\W*", re.I)
_NOT_YET = re.compile(r"\s*(?:['\u2019]s not|\s(?:is not|isn['\u2019]?t|ain['\u2019]?t|hasn['\u2019]?t|has not|didn['\u2019]?t|did not|won['\u2019]?t|will not|can['\u2019]?t|cannot|doesn['\u2019]?t|does not|wasn['\u2019]?t|never))\b", re.I)
_DOES = re.compile(r"(?:['\u2019]s\b|\s+(?:is|isn['\u2019]?t|are|aren['\u2019]?t|have|has|hasn['\u2019]?t|was|wasn['\u2019]?t|just|keeps|needs|wants|can|can['\u2019]?t|cannot|will|won['\u2019]?t|may|could|couldn['\u2019]?t|had|shouldn['\u2019]?t|mustn['\u2019]?t|wouldn['\u2019]?t|did|didn['\u2019]?t|does|doesn['\u2019]?t|goes|got|gets|went|ran|fell|hit|hits|broke|"
                   r"stuck|came|comes|lost|never|still|must|should|might|\w{2,}ed|\w{2,}ing|(?!this|as|his|its|yes|us|plus|less|across|always|perhaps|besides|thus)\w{2,}s)\b)(?!\s+(?:that|this|it|he|she|there|what|you|we|i)\b(?!['\u2019]?s?\s+(?:is|what|how)\b)(?=\W*\w*\W*$))", re.I)
_BAD = re.compile(r"\b(?:ooz\w*|blob\w*|hairball|torn|tear(?:s|ing)|ripp\w*|knots?|on the floor|hiss\w*|foam\w*|click\w*|beep\w*|jerk\w*|crack\w*|curl\w*|lift(?:ed|ing|s)|popp\w*|in circles|by itself|by himself|on its own|on his own|bad|trouble|danger\w*|weird|strange|odd|odds|"
                  r"is the (?:one|problem|culprit)|over the clips?|off the bed|crash\w*|hit(?:s|ting)?|collid\w*|collision|smok\w+|burn\w*|fire|flam\w+|spark\w*|jam\w*|stuck|leak\w*|spill\w*|spray\w*|splash\w*|squirt\w*|pour\w*|drip\w*|wrong|break\w*|broke\w*|fall\w*|fell|grind\w*|scrap\w*|drag\w*|scratch\w*|crush\w*|"
                  r"bend\w*|bent|pinch\w*|squeez\w*|shak\w*|vibrat\w*|rattl\w*|squeak\w*|smell\w*|stink\w*|noise|noisy|loud|string(?:s|y|ing)|clog\w*|tangl\w*|spaghetti|nonsense|garbage|loose|off track|crooked|upside down|slipp\w*|shift\w*|knock\w*|bump\w*|ram\w*|smash\w*|"
                  r"miss(?:ed|es|ing)|dropp\w*|drops?|lost|empty|(?:run|runs|ran|running) (?:dry|out|low|into|away|wild|hot|amok)|too (?:hot|low|high|close|fast|far|much|hard)|overflow\w*|overheat\w*|peel\w*|warp\w*|com(?:es|ing|e) (?:off|loose|apart|undone)|came (?:off|loose|apart)|"
                  r"going (?:to|for|crazy|nuts|haywire|berserk|wild|mad|down|wrong|off|over|through)|about to|out of (?:tips?|control|resin|filament|ink|line|water|buffer)|acting (?:up|weird|strange|funny)|at it again|messed|messing|mess|screw\w*|fail\w*|error|fight\w*|pull\w*|push\w*|lean\w*|"
                  r"eat(?:s|ing)?|ate|swallow\w*|melt\w*|destroy\w*|ruin\w*|wreck\w*|kill\w*|hurt\w*|bit(?:es|ing)?|caught|catch\w*|trapp\w*|block\w*|touch\w*|forgot|in (?:the|my|his|her) way|not (?:right|moving|sticking|stopping|okay|ok|fine|good|clear)|no (?:tips?|plates?|lids?|water|resin|filament)|"
                  r"without (?:a|the|any)|(?:can['\u2019]?t|cannot|must not|mustn['\u2019]?t) (?:go on|continue|keep)|(?:has|needs|ought) to stop|(?:should|must) stop|spaz\w*|wild|crazy|insane|berserk|flood\w*|explod\w*|bubbl\w*|boil\w*|freak\w*|glitch\w*|twitch\w*|wobbl\w*|swing\w*|tilt\w*|tip(?:s|ping|ped) over|toppl\w*|skipp\w*|aspirating air|pipetting air|printing (?:air|in the air|in mid ?air|nothing))\b", re.I)
# ("Jacques is in the rack", "The robot is on the Prusa": he is where he shouldn't be)
_IS_IN = re.compile(rf"(?:{_IS}|\s+(?:was|keeps|got|stays))(?:\s+(?:just|already|now|still|all|right|again|way|going|running|stuck))*\s+(?:on|on top of|onto|in|into|inside|over|against|under|through|up against)\s*(?P<what>(?:the|my|his|her|its|that|a|an)\s+\w.*)?$", re.I)
# Whose part that is: "The Prusa is okay but the bed is loose, stop it!"
_PARTS = {"opentrons": re.compile(r"\b(?:tips?|(?:tip )?racks?|deck|pipettes?|gantry|arm|head|gripper|trash|chute|labware|(?<!build )plates?|reservoir|lids?|magnets?|module|tubes?|wells?|protocol)\b", re.I),
          "prusalink": re.compile(r"\b(?:bed|nozzle|extruder|hot ?end|filament|spool|(?:first )?layers?|raft|brim|print|sheet|supports?|spaghetti|belt|fan)\b", re.I),
          "elegoo": re.compile(r"\b(?:vat|resin|film|fep|build plate|screen|print|(?:first )?layers?|supports?|raft|lid|cover)\b", re.I)}
# ...and what only one kind of them has, said without its name: "Jacques is waiting and the resin is leaking, stop it!" stopped Jacques, and it went on leaking (also in 1.47.3)
_ITS_ALONE = {"opentrons": re.compile(r"(?:tip ?)?(?:tips?|racks?)|(?:\w+ )?deck|(?:\w+ )?pipettes?|gantry|labware|trash chute", re.I),
              "prusalink": re.compile(r"(?:(?:print|heat(?:ed)?) ?)?bed|(?:\w+ )?nozzle|extruder|hot ?end|(?:\w+ )?filament|spool|(?:first |\w+ )?layers?|supports?", re.I),
              "elegoo": re.compile(r"(?:resin )?(?:vat|tank)|resin|(?:fep )?film|fep|build ?plate|(?:first |\w+ )?layers?|supports?", re.I)}
_ANYBODYS = re.compile(r"\b(?:lids?|covers?|doors?|(?<!build )plates?|fans?|belts?|cables?|magnets?|sheets?)\b", re.I)
_BUT = re.compile(r"(?:^|[\s,.;])(?:but|only|except|though|although|yet|however)\b(?!\s+(?:please\s+|just\s+|now\s+|you\s+|can\s+you\s+|still\s+)*(?:stop|halt|freeze|pause|kill|leave|let|keep|don['\u2019]?t)\b)\s*(?=\w)", re.I)
# ("The Prusa is fine, it's just that the bed is loose", "... fine except that ...", "... is okay only the bed broke": as a "but")
_JUST_THAT = re.compile(r"(?P<fine>\b(?:fine|okay|ok|good|great|well|alright|right|perfect|on|going|running|printing|working)\b[\s,.;]+)(?P<but>(?:and\s+|but\s+)?(?:only|except(?:\s+that)?|(?:it|that)(?:['\u2019]?s| is)\s+(?:just|only)(?:\s+that)?))"
                        r"(?=\s+(?:the|his|her|its|my|our|that|there|he|she|it|something|one)\b)", re.I)
# ("The Prusa is okay, the gantry is dirty, stop!": what is said of a part, in front of a stop, is what is wrong with it, unless it is fine)
_A_PART_IS = re.compile(r"^\s*(?:(?:and|so|now|but)\s+)*(?:the|his|her|its|my|our|that|one of the)\s+(?P<part>(?:[\w-]+\s+){0,2}?[\w-]+?)(?P<is>['\u2019]s|\s+(?:is|isn['\u2019]?t|are|aren['\u2019]?t|has|hasn['\u2019]?t|have|was|keeps?|looks?|just|needs?|still|won['\u2019]?t|doesn['\u2019]?t|didn['\u2019]?t|broke|fell|came|went|ran|got|\w{2,}ed))\b(?P<how>.*)", re.I | re.S)
# ("Not just Jacques, all of them are jammed, stop it!")
_ALL_ARE = re.compile(r"\b(?:(?:all|every one|both|each) of them|everything|everybody|they(?=(?:['\u2019]re| are| have) (?:all|both)\b)|all (?:three|the machines|my machines|our machines))(?=['\u2019]|\s+(?:is|are|has|have|was|were|keeps?|just|seems?|looks?)\b)(?P<does>[^.,!?;:]*)", re.I)
# ("Jacques is leaking, stop him and it!", "..., stop him, then her!", "..., stop him and that one too!")
_AND_THAT_ONE = re.compile(r"[\s,.!]*\b(?:and|then|plus)\s+(?:then\s+|also\s+|stop\s+)*(?:it|her|him|them|that(?: one)?|this(?: one)?|those)\b(?:\s+(?:too|as well|also|both|now|please))*\s*(?:[.!?,]|$)", re.I)
_STOP_ONE = re.compile(r"\b(?:stop|halt)\s+(him|her)\b", re.I)   # ("Jacques is leaking, stop him, and stop her too!")
_AND_ALL = re.compile(r"[\s,.!]+(?:(?:and|no|wait|actually|sorry|oops|or)[\s,]+)*(?:everything|(?<=and )everybody|all of (?:it|them)|(?:all|them all)|both(?: of them)?|them both)(?:\s+(?:now|please))?\s*(?:[.!?,]|$)", re.I)
# ("Tom says the Prusa is smoking too!")
_TAKEN_BACK = re.compile(r"\b(?:no|wait|wrong one|actually|sorry|oops|scratch that|make that|i meant?|rather)\b", re.I)
_THEY_SAY = re.compile(r"\b(?:says|said|thinks|swears|shouts|yells|screams|(?:just )?told (?:me|us)|texted(?: me)?)(?: that)?$", re.I)
_LOOK_AT = re.compile(r"\b(?:look(?:ing)?(?: over)? at|see|watch|check(?: on)?)\s+(?:(?:the|my|our)\s*)?$", re.I)
# ("Stop him! Branzino is soaked!": somebody drips on it)
_SUFFERS = re.compile(r"\b(?:soaked|wet|drenched|flooded|covered|trapped|in danger|(?:getting|being|gets|got|was|been) (?:hit|squashed|crushed|wet|soaked|dripped on|knocked)|in the way|in (?:his|her|its|their) way|can['\u2019]?t move)\b", re.I)
# ("It can't be Jacques, it's the Prusa, stop it!", "The Prusa has nothing to do with it", "The Prusa isn't the one that's leaking")
_ISNT_IT = re.compile(r"(?:['\u2019]s not|\s+(?:is not|isn['\u2019]?t|wasn['\u2019]?t|was not))\s+(?:(?:the )?(?:one|problem|issue|culprit)|it|him|her)\b|\s+(?:has|had|have|got) nothing to do with\b|\s+(?:didn['\u2019]?t|did not) do (?:anything|it|that)\b|\s+did nothing\b", re.I)
# Whom it happens to: "... is dripping on the Prusa", "... hit the Prusa", "I'm at the Prusa"
_ONTO = re.compile(r"(?:\b(?:on|onto|on top of|into|in|inside|at|against|over|across|towards?|near|(?:right )?next to|close to|beside|under|underneath|around|through|all over|for|off|off of|behind|between|to|of|about|with|without|like|than|past|above|below|instead of|rather than)|"
                   r"\b(?:hit|hits|hitting|crash|bump\w*|crush\w*|touch\w*|push\w*|pull\w*|damag\w*|destroy\w*|ruin\w*|wreck\w*|break|breaks|breaking|broke|scratch\w*|splash\w*|spray\w*|soak\w*|burn\w*|bend\w*|bent|knock\w*|ram\w*|smash\w*|block\w*|shak\w*|shook|reach\w*|kick\w*|"
                   r"attack\w*|eat|eats|eating|melt\w*|flood\w*|fight\w*|hurt\w*|drop\w*))(?:\s+(?:over|up|down|all|half|most of|part of|parts? (?:of|off)|straight|right))*\s*$", re.I)
# ...and what is wrong is his: "There's something wrong with Jacques", "There's smoke coming from the Prusa", "My sleeve is caught in Jacques", "was hit by Jacques"
_OF_HIS = re.compile(r"(?:\b(?:sounds?|noises?|look|smell) of|\beyes? on|\blook(?:ing)? after|\b(?:wrong|matter|problem|trouble|up|happen(?:s|ing|ed)|going on|issue|fire|smoke|sparks?|flames?)\b(?:\s+\w+)?\s+(?:with|to|at|on|in|inside)|\blook(?:ing)?(?:\s+\w+)?\s+at|\b(?:from|out of|because of|due to|by|thanks to)|"
                     r"\b(?:my|his|her|your|our|somebody['\u2019]?s|someone['\u2019]?s|the kid['\u2019]?s)\s+(?:\w+\s+)?(?:hands?|fingers?|thumb|arm|hair|sleeve|glove|shirt|coat|scarf|cable|phone)\b(?:\s+\w+){0,4}?\s+(?:in|inside|under|between|by|on))\s*$", re.I)
# ("Don't let Jacques go on": his going on is no news of its own)
_HAS_ITS_OWN = re.compile(r"\b(?:let|lets|letting|make|makes|see|watch|hear|help|if|when|that|until|till|before|after|once|unless|whether|think|hope|sure|say|says|said|who|what|why|how|on|onto|into|in|at|to|with|of|for|by|from)\s*$", re.I)
_IT_IS_A = re.compile(r"\b(?:it|that)(?:['\u2019]?s| is) (?:the|my|a|our) \w", re.I)   # ("It's the printer, not Jacques, stop it!")
_STARTS_IT = re.compile(rf"^{_FILL}(?:start|restart|resume|continue|unpause|launch|turn on|switch on)\s*$", re.I)
_IS_NOT = re.compile(r"(?:['\u2019]?s| is| was) not$|\b(?:is|was)n['\u2019]?t$|\b(?:can['\u2019]?t|cannot|couldn['\u2019]?t) be$|\b(?:didn['\u2019]?t|did not|don['\u2019]?t|never) (?:mean|say|said|want)$", re.I)
_DO_THIS_TO = re.compile(r"\b(?:eyes? on|look(?:ing)? after|print on)\s+(?:(?:the|my|our)\s+)?$", re.I)   # ("Stop Jacques, keep an eye on the Prusa.", "Hannah, stop Jacques, print on Prusa")
_ONLY_SOON = re.compile(r"(?:\W*\b(?:please|now|quick|quickly|right now|immediately|at once|puck|thanks)\b)*\W*", re.I)
_LETS_IT = re.compile(r"\b(?:let|lets|letting|see|saw|seen|watch|watched|hear|heard|make|makes|made|have|had|keep|stop)\s*$", re.I)
_DETERMINER = re.compile(r"\b(?:the|my|our|that|this|your|both|poor|stupid|damn|fucking|bloody|old)\s*$", re.I)
_LEADS = re.compile(r"\b(?:and|but|so|because|['\u2019]?cause|cuz|since|while|though|although|then|when|whenever|if|once|unless|until|till|before|after|or|yet|as soon as|that|who|which|as)\b", re.I)
_LATER = re.compile(r"\b(?:when|whenever|if|once|unless|until|till|before|after|as soon as)$", re.I)
_TOO = re.compile(r"\s*,?\s*(?:too|as well|also|both|either|next|after that|afterwards)\b(?:\s+(?:please|now|quick))*\W*", re.I)
_I_SAID = re.compile(r"\b(?:i|you|we|they|somebody|someone|tom)\b.*\b(?:said|say|meant?|wanted|want|told|tell|asked|ask|stopp?(?:ed)?|paused|started|start|chose|picked|stop)\b|\b(?:has |have |just )?(?:stopped|stops)\b", re.I)
_AND = re.compile(r"\s*(?:[,&]|\band\b|\bor\b)?\s*(?:and\s+)?(?:the\s+|my\s+|our\s+)?", re.I)
_AND_BAD = re.compile(r"\s*(?:and|but|yet|though|although|except|only)\s+(?!(?:it|he|she|the|there|my|his|something|i|we|you|they|that|this|leave|let|keep)\b)\w", re.I)
# ("Jacques is fine, but he's leaking, stop him!", "jacques was fine now he's dripping stop him")
_BUT_HE = re.compile(r"(?:^|[,.;:!?\u2014\u2013-]|\b(?:and|so|because|as|oh|no|wait|look|(?P<but>but|now|then|still|only|until|till|though|although))\b)[\s,]*(?P<who>he|she|it|they)\b(?P<does>[^,.;:!?]*)", re.I)
_NO_LONGER = re.compile(r"\b(?:not|never|no longer|isn|aren|wasn|doesn|didn|won)\b|n['\u2019]t\b", re.I)
# ("The lid is still on Jacques, stop!": that is his trouble, and nothing that another does to him)
_IS_ON_HIM = re.compile(r"(?:^|\b)(?:the|a|an|my|your|his|her|some|no|that|this)\s+(?:[\w-]+\s+)?(?:lids?|covers?|doors?|plates?|racks?|tips?|box|boxes|tubes?|bottles?|beakers?|dish|dishes|tape|foil|film|spools?|filament|gloves?|tools?|screwdriver|knife|paper|bag|cloth|towel|cup|"
                        r"coffee|water|cables?|magnets?|adapter|sheet|bed|cap|caps|resin|vat)\s*(?:['\u2019]?s|is|are|was|were|isn['\u2019]?t|aren['\u2019]?t|wasn['\u2019]?t)(?:\s+(?:still|not|no longer|already|just|all|stuck|right))*\s+(?:on|on top of|in|inside|off|under|underneath)\s*$", re.I)
_THERE_IS = re.compile(r"(?:\bthere(?:['\u2019]?s|\s+is|\s+are|['\u2019]re)\s+(?!(?:no|nothing|nobody)\b)|\b(?:i|we|somebody|someone)(?:['\u2019]ve| have| just)*\s+(?:left|forgot|put|dropped|lost)\s+(?:a|an|my|the|some|his|her|our)\b)[^.,!?;:]*\b(?:on|on top of|in|inside|under|underneath|between|behind)\s*$", re.I)
# ("Jacques over there", "the Prusa as always": nothing that he does)
_SAYS_WHERE = re.compile(rf"(?:\s+(?:again|now|too|please|there|here|over (?:there|here)|this (?:time|one)|as (?:always|usual)|always|of course|maybe|probably|first|next|instead|either|both|alone|only|himself|itself|thing|one|ones|no|oh|hey|wait|what|damn|shit)|"
                         rf"\s+(?:on|in|at|by|next to|with|from|of|near|behind|under|over|beside|for|like|than|or|and)\b[^.,!?;:]*)*{_TAIL}\W*", re.I)
_MARK = re.compile(r"[.!?;:,\u2014\u2013]+(?=\s|$)")


# ("Stop him! Is Branzino okay?", "stop him and how's the Prusa", "Stop Jacques! Oh, and text Tom that the Prusa is jammed.": that is about it, and no stop of it)
_ASKED = re.compile(r"(?:^\s*|[,;:.!?]\s*|\b(?:and|then|also|plus|oh)\s+)(?:(?:and|then|also|oh|plus|now|please|so|but|puck|well|okay|ok|hey|maybe)\b\W*)*(?!(?:did|do|can|don['\u2019]?t|can['\u2019]?t|have) you (?:not )?(?:see|hear|smell|seen)\b)"
                    r"(?:(?:how|what|where|why|who|when|which|is|are|was|were|does|did|has|had|can|could|will|would|should|check|status|tell|ask|show|say|read|write|note|log|record|remember|remind|text|e-?mail|message|call|add|set|start|restart|resume|continue|turn|look|open|close|clean|help)\b|"
                    r"(?:do|have) (?:i|you|we|they)\b|(?:i|we|he|she|they|you)['\u2019]?(?:ll|m|re)?\s+(?:(?:will|am|are|going to|gonna|need to|have to|want to|just)\s+)*(?:check\w*|look\w*|go|get|fix\w*|see|help\w*|clean\w*|open\w*|ask\w*|call\w*)\b)[^,.!?;:]*$", re.I)
# ("Stop Jacques and don't forget the Prusa!", "..., don't leave the Prusa running!", "..., same for the Prusa!", "..., and do the Prusa too!", "..., shut the Prusa down too!")
_THIS_TOO = re.compile(r"(?<![\w'\u2019-])(?:(?:don['\u2019]?t|do not|never|(?:you|we|i) (?:can['\u2019]?t|cannot|won['\u2019]?t)) (?:forget(?: about)?|leave|let|keep|miss|spare)|(?:the )?same (?:for|with|goes for|thing (?:for|with))|do(?: the same (?:with|for|to)| so with)?|"
                       r"(?P<off>shut|turn|switch|power)|(?:shut|turn|switch|power) (?:down|off)|(?P<want>(?:i|we) (?:want|need|have))|you too|halt|freeze|stop|kill|followed by|not (?:just|only))\s*(?:the|my|our)?\s*$", re.I)


@dataclass(frozen=True)
class Named:
    """One of their machines in a sentence (or all the printers: "the printer"), and what is said of it: bad, his (something is wrong with it), is ("It's Jacques"), does (something, whatever it is), named,
    work, over, hit (by another), holds ("There's a tip in the Prusa"), fine, spared (they say so as an order), not ("It's stringing, not Jacques"), with ("stop him and Jacques"), later, part (something is wrong, and it may be its own); and behind the stop: asked (after it), aside."""
    ones: tuple
    begin: int
    end: int
    how: str


@lru_cache(maxsize=64)
def _pattern(names: tuple[str, ...]) -> re.Pattern:
    """("jacks" is "jack" as well, and "the robots" the robot)"""
    some = "|".join(re.escape(n) + ("" if n.endswith("s") else "s?") for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<![\w'\u2019-])(?:(?:the|my|our|that|this)\s+)?(?:{some})(?![\w-])", re.I)


_THE_PRINTERS = re.compile(r"(?<![\w'\u2019-])(?:(?:all|both)(?:\s+of)?(?:\s+(?:the|my|our))?|the|my|our|these|those|that|this)\s+(?:two\s+)?printers?(?![\w'\u2019-])(?!\s+(?:upstairs|downstairs|next door|(?:in|of|at) (?:the|my|our) (?:office|hall\w*|kitchen|other)|"
                           r"head|bed|job|queue|time|quality|name|file|speed|settings?|farm|room)\b)", re.I)
# ("Stop Jacques and everything else!", "Leave the Prusa, stop the other two!")
# ("Can you stop Jacques, I'll do the rest.": of the work)
_THE_REST = re.compile(r"(?:^|[.,!?;:]\s*|\b(?:and|plus|but|or|stop|halt|freeze|pause|kill|leave|let|keep|not|also|then|except|while|because|that|if|so|now|touch)\s+)$", re.I)
_THE_OTHERS = re.compile(r"(?<![\w'\u2019-])(?:(?:all (?:of )?)?the\s+(?:other\s+(?:two|ones?|machines?|(?P<printers>printers?))|others|rest(?:\s+of (?:them|it|the machines))?(?!\s+of\b)|lot(?!\s+(?:of|number)\b))|(?:everything|everybody|everyone|all)\s+else)(?![\w-])", re.I)
# Where a machine's name stands, if it was heard wrong: "The Prussia is leaking", "Jock is dripping", "leave the Prussia alone", "not Jock"
_MAYBE = re.compile(r"(?<![\w'\u2019-])(?:(?<=\bleave )|(?<=\bnot )|(?<=\bexcept )|(?<=\bbut )|(?<=\bkeep )|(?<=\blet ))?(?P<name>(?:(?:the|my|our)\s+)?(?!(?:it|he|she|they|we|you|i|there|that|this|what|who|the|my|our)\b)[a-z]{3,}(?:-[a-z]+)?)(?=(?P<then>['\u2019]s\b|\s+(?:is|has|was|can|keeps|just)\b)|[\s\w]*\W*$|\s+(?:alone|be|finish|run|print|go|going|running)\b|\s*[,.!?;])", re.I)


def _misheard(text: str, m: re.Match) -> list:
    from . import names_of_people
    begin = m.start("name")
    if not (m["then"] or re.search(r"\b(?:leave|not|except|but|keep|let)\s+$", text[:begin], re.I)) or not (its := _heard_as(m["name"])):
        return []
    # ("Priya is leaving")
    somebody = (text[begin].isupper() or m["name"].lower() in names_of_people()) and its[0].called.startswith("the ") and not re.match(r"(?:the|my|our)\b", m["name"], re.I)
    return [] if somebody else its


def spots(text: str, known: list, held: list) -> list[tuple[int, int, tuple]]:
    """Where each of them is named, by the longest name that fits."""
    from . import _names_for
    at: dict[tuple[int, int], list] = {}
    for one in held:
        for m in _pattern(_names_for(one, known)).finditer(text):
            at.setdefault(m.span(), []).append(one)
    printers = stop_words._printing([one for one in held if one.kind in stop_words.PRINTERS], stop_words.FREEZE)
    for m in _THE_PRINTERS.finditer(text) if printers else ():
        at.setdefault(m.span(), []).extend(printers)
    for m in _MAYBE.finditer(text):
        begin, end = m.span("name")
        if not any(c < end and begin < d for c, d in at) and (its := _misheard(text, m)):
            at[begin, end] = its
    for m in [m for m in _THE_OTHERS.finditer(text) if at and (not m[0].lower().endswith("the rest") or _THE_REST.search(text[:m.start()]) is not None) and not any(begin >= m.end() and re.fullmatch(r"[\s,.]*", text[m.end():begin]) for begin, _ in at)]:
        named = {one.id for ones in at.values() for one in ones}
        if others := [one for one in held if one.id not in named and (not m["printers"] or one.kind in stop_words.PRINTERS)]:
            at[m.span()] = others
    found = [(a, b, tuple(ones)) for (a, b), ones in at.items() if not any(c <= a and b <= d and (c, d) != (a, b) for c, d in at)]
    return sorted(found, key=lambda x: x[:2])


_ITS_THING = re.compile(r"(?:['\u2019]s?\s+(?!(?:on|in|at|a|an|the|my|not|no|so|too|just|still|about|going|got|been|done|fine|okay|ok|good|all|right|off|out|up|down|back|over|under|here|there|now|dead|broken|jammed|stuck|loose|empty|crazy|wrong|hot|mad|insane|drunk|\w+ing|\w+ed)\b)"
                        r"|['\u2019]\s+)(?:\w+\s+)?[\w-]+", re.I)   # ("Jacques' plate", "the Prusa's spool"; "the Prusa's on fire" is no such thing)


def who(text: str, known: list, held: list, at: int = -1, to: int = -1) -> list[Named]:
    """Each machine in this sentence, and what is said of it. at, to: where the "stop him" stands in it."""
    text = _JUST_THAT.sub(lambda m: m["fine"] + "but".ljust(len(m["but"])), text)   # (as long as it was: at and to)
    found = spots(text, known, held)
    marks = sorted([(m.start(), m.end()) for m in _MARK.finditer(text)] + ([(at, to)] if to > 0 else []))
    out: list[Named] = []
    then: dict[int, int] = {}   # (where the words go on, behind what is said of each)
    for n, (begin, end, ones) in enumerate(found):
        before = max((b for a, b in marks if b <= begin), default=0)
        after = min((a for a, b in marks if a >= end), default=len(text))
        its = m.end() if (m := _ITS_THING.match(text, end, after)) is not None else end
        up_to = min(after, *(a for a, _, _ in found[n + 1:n + 2]), len(text))
        whole = text[its:up_to]
        behind = whole[:lead_behind.start()] if (lead_behind := _LEADS.search(whole)) is not None else whole
        nearer = re.sub(r"\s+(?:the|my|our)?\s*$", "", behind, flags=re.I)
        if n and out and found[n - 1][1] > before:   # (another one stands in front, with no mark between)
            between = text[found[n - 1][1]:begin]
            if _DOES.match(nearer) is not None and not (_ONTO.search(between) or _OF_HIS.search(between)) and (not re.search(r"\w", between) or _DOES.match(between) is not None or out[-1].how in ("spared", "fine")):
                before = begin   # ("the prusa is fine jacques is crashing stop him", as it comes without its marks)
        front = text[before:begin]
        leads = list(_LEADS.finditer(front))
        lead = leads[-1] if leads else None
        near = _DETERMINER.sub("", front[lead.end():] if lead is not None else front).strip(" \t\n\"'")
        if out and _AND.fullmatch(text, found[n - 1][1], begin) is not None and (out[-1].how in ("hit", "holds", "his", "named", "is", "asked") and not re.search(r"\w", behind) or
                                                                                 out[-1].how in ("spared", "fine", "not") and _TOO.fullmatch(behind) is None and any(p.fullmatch(nearer) is not None for p in _SPARED.values())):
            out.append(Named(ones, begin, end, out[-1].how))   # ("It's dripping on Jacques and the Prusa", "Leave Jacques and the Prusa alone")
            continue
        how = _how(text, begin, its, before, to, front, near, lead[0].lower() if lead is not None else "", behind, nearer, lead_behind is None and up_to < after and n + 1 < len(found), whole[len(behind):], n > 0)
        if how == "hit" and _IS_ON_HIM.search(near) is not None:
            how = "his"
        elif how == "hit" and _THERE_IS.search(near) is not None:
            how = "holds"
        elif how == "hit" and re.search(r"\b(?:instead of|rather than|unlike|like|than|without|about)\s*$", near, re.I) is not None:
            how = "aside"
        elif how == "named" and stop_words._is_somebody(front):
            how = "hit"   # ("Tom is taking Jacques apart, stop him!")
        if 0 <= to <= begin and how == "named" and re.fullmatch(r"[\s,.!]*", text[to:begin]) is not None and _ONLY_SOON.fullmatch(behind) is not None:
            how = "bad"   # ("Stop, the robot please?")
        if 0 <= to <= begin and not (how == "spared" and _STARTS_IT.search(near) is not None and re.search(r"\b(?:him|her)\b", text[at:to], re.I) is not None):   # (not "It's leaking, stop it! Oh, and resume the Prusa.")
            if _asks_after(text, to, begin, end):
                how = "asked"
            elif _SUFFERS.search(behind) is not None or how in ("named", "hit", "over"):
                how = "aside"   # ("Stop him! Branzino is soaked!", "Stop it! It's on the Prusa!")
        out.append(Named(ones, begin, end, how))
        then[begin] = its + (m.end() if (m := _FINE_AND_THEN.match(behind)) is not None else len(behind))
    return _by_their_parts(text, _after_all(text, out, then, at, held), at, held)


def _asks_after(text: str, first: int, begin: int, end: int) -> bool:
    """Is a name behind a stop there for a question or a request? (Not "..., look at the Prusa, it's smoking!")"""
    return _ASKED.search(text[first:begin]) is not None and not (_LOOK_AT.search(text[first:begin]) is not None and _BAD.search(re.split(r"[.!?]", text[end:])[0]) is not None)


def _by_their_parts(text: str, found: list[Named], at: int, held: list) -> list[Named]:
    """...and the one whose part is in trouble, where only others are named. (Not where it happens to one of them: then all of them stop in any case.)"""
    if not found or any(one.how in ("hit", "holds", "aside", "asked", "with", "later", "part") for one in found):
        return found
    there = {m.kind for one in found for m in one.ones}
    theirs: dict = {}
    for clause in re.split(r"[,.;:!?]|\b(?:and|but|because|cause|since|so|while|though|although|yet|now|then)\b", text[:at] if at >= 0 else text):
        its = _A_PART_IS.match(clause)
        if its is None or re.match(r"\s*(?:\w+\s+)*?(?:my|our)\b", clause, re.I) is not None or (bad := _BAD.search(its["how"] if its["is"].strip().lower() in ("is", "are", "'s", "\u2019s") else its["is"] + its["how"])) is None or \
                _NO_LONGER.search(its["is"] + its["how"][:bad.start()]) is not None:
            continue
        owners = {kind for kind, parts in _ITS_ALONE.items() if parts.fullmatch(its["part"]) is not None}
        if not owners & there:
            theirs.update({m.id: m for m in held if m.kind in owners})
    # (and the one that only does its work stops with it: "The Prusa is printing and the tip is stuck, stop it!", somebody may call the nozzle that)
    return [*(replace(one, how="bad") if one.how == "work" else one for one in found), Named(tuple(theirs.values()), at, at, "his")] if theirs else found


def _after_all(text: str, found: list[Named], then: dict[int, int], at: int, held: list) -> list[Named]:
    """...and what the words behind them make of it: "Jacques is fine, but he's leaking, stop him!", "Jacques and the Prusa are fine, it's Branzino, stop it!"."""
    out = list(found)
    for n in range(len(out) - 2, -1, -1):
        one, other = out[n], out[n + 1]
        if one.how == "is" and other.how in ("fine", "over", "work") and re.match(r"\s+(?:are|were)\b", text[other.end:], re.I) is not None and re.fullmatch(r"\s*(?:,|and)\s*(?:and\s+)?", text[one.end:other.begin], re.I) is not None:
            out[n] = replace(one, how=other.how)
    if any(one.how in ("bad", "his", "does") for one in out):
        return out
    fine = {m.id for one in out if one.how == "fine" for m in one.ones}
    for n, one in enumerate(out):
        if one.how not in ("fine", "over", "work", "spared"):
            continue
        until = min([other.begin for other in out[n + 1:n + 2]] + [at] * (at >= one.end) + [len(text)])
        rest = text[then.get(one.begin, one.end):until]
        was_fine = one.how == "over" and len(out) == 1 and _WAS_FINE.match(text, one.end) is not None
        if (one.how == "fine" and len(fine) == 1 or was_fine) and (part := _what_isnt(rest, until == at)) is not None:   # (with two that are fine it is the third: "Jacques and the Prusa are fine but the vat is leaking, stop it!")
            owners = {kind for kind, parts in _PARTS.items() if parts.search(part) is not None}
            if {m.kind for m in one.ones} & owners:
                out[n] = replace(one, how="bad")
            elif _ANYBODYS.search(part) is None and (theirs := tuple(m for m in held if m.kind in owners)):
                out.append(Named(theirs, until, until, "his"))   # ("Jacques is fine but the vat is leaking, stop it!")
            else:
                out[n] = replace(one, how="part")
            continue
        for m in _BUT_HE.finditer(rest):
            bad = _BAD.search(m["does"])
            if one.how == "fine" and re.fullmatch(r"but|though|although", m["but"] or "", re.I) and m["who"].lower() in ("he", "she") and not _NO_LONGER.search(m["does"]) and not one.ones[0].called.startswith("the "):
                out[n] = replace(one, how="bad")   # ("Jacques is alright but he's off the deck, stop him!": whatever it is)
                break
            if (bad is None or _NO_LONGER.search(m["does"][:bad.start()]) is not None) and not (one.how == "fine" and re.fullmatch(r"until|till", m["but"] or "", re.I)):
                continue   # ("The Prusa is okay until it reaches the clip, stop it!")
            thing = one.ones[0].called.startswith("the ")
            if one.how == "spared":
                out[n] = replace(one, how="hit")   # ("Leave Jacques alone! He's leaking, stop him!": that may be for somebody who stands beside him)
            elif (m["who"].lower() in ("he", "she")) != thing:
                out[n] = replace(one, how="bad")
            elif not thing and m["but"]:
                out[n] = replace(one, how="hit")   # ("Jacques is fine, but it's leaking, stop it!": who knows. "Jacques is fine, it's printing spaghetti, stop it!" is about a printer)
            break
    return out


def _what_isnt(rest: str, to_the_stop: bool) -> str | None:
    """Behind "the Prusa is fine": what isn't ("but the bed is loose", "the filament isn't", "but the lid is still on"), or None."""
    for part in re.split(r"[,.;:!?]|\b(?:and|but|only|though|although|except|yet|now)\b", rest):
        if re.match(r"\s*(?:he|she|it|they)\b", part, re.I) is None and ((bad := _BAD.search(part)) is not None and _NO_LONGER.search(part[:bad.start()]) is None or re.search(r"\w\s+(?:isn['\u2019]?t|aren['\u2019]?t|is not|are not)\s*$", part, re.I)):
            return part
        if to_the_stop and (its := _A_PART_IS.match(part)) is not None and any(p.search(its["part"]) is not None for p in _PARTS.values()) and \
                _IS_FINE.fullmatch(f"{its['is']}{its['how']}".rstrip()) is None and _NO_LONGER.search(its["how"]) is None:
            return its["part"]
    but = _BUT.search(rest) if to_the_stop else None
    return rest[but.end():] if but is not None and re.match(r"(?:(?:now|just|then|today|suddenly)\s+)*(?:he|she|it|they)\b", rest[but.end():], re.I) is None else None


def _how(text: str, begin: int, its: int, before: int, to: int, front: str, near: str, lead: str, behind: str, nearer: str, another: bool, rest: str, others: bool) -> str:
    bare = not re.search(r"\w", behind)
    does = _DOES.match(behind) is not None or _NOT_YET.match(behind) is not None
    order = _SPARE.fullmatch(_DETERMINER.sub("", front)) or _SPARE.fullmatch(f"{lead} {near}".strip() if lead not in ("that", "who", "which") else near) or _SPARE_LAST.search(near)
    if order is not None:
        how = re.sub(r"['\u2019]", "", order["how"].lower())
        is_behind = 0 <= to <= begin
        if how in ("leave", "keep", "let"):
            if _SPARED[how].fullmatch(nearer) is not None and not (how == "let" and another):
                return "spared"
        elif how.endswith("not"):
            # "Stop him, not the Prusa!", "Jacques, not the Prusa, stop him!", "It's stringing, not Jacques, stop it!" (and not "You stopped the Prusa but not Jacques", nor "Oh no, not Jacques!")
            told = text[:begin - len(front) + re.search(r"(?:\b(?:but|just|only|and)\s+)*\bnot\b(?!.*\bnot\b)", front, re.I).start()]
            if _SPARED[""].fullmatch(nearer) is not None and not re.search(r"\bagain\b", nearer) and (is_behind or (_BAD.search(told) is not None or _IT_IS_A.search(told) is not None or others) and _I_SAID.search(told) is None):
                return "spared" if is_behind else "not"
        elif how in ("but", "except", "except for", "anything but", "other than", "apart from", "besides"):
            if bare and (is_behind or re.search(r"\b(?:stop|halt|pause|freeze|kill)\b[^.!?;]*$", text[:begin], re.I) is not None):
                return "spared"   # ("Stop him, but not ...", "Stop everything but Jacques")
        elif _SPARED[""].fullmatch(nearer) is not None:
            return "spared"
    if 0 <= to <= begin and _STARTS_IT.search(near) is not None:
        return "spared"   # ("Stop him and start the Prusa!")
    if _FILLED.fullmatch(near) is not None and _TOO.fullmatch(behind) is not None:
        return "with"   # ("Jacques is leaking, stop him! Branzino too!", "stop jacques he's leaking and the prusa too")
    if _IS_NOT.search(near) is not None and bare or _ISNT_IT.match(behind) is not None and (_FILLED.fullmatch(near) is not None or not near):
        return "denied"   # ("It's not the Prusa, it's Jacques, stop it!")
    if to <= begin and (m := _THIS_TOO.search(front)) is not None and (order is None or order["how"].lower() != "not") and (not (m["off"] or m["want"]) or re.match(r"\s+(?:off|down)\b" if m["off"] else r"\s+(?:stopped|halted|to (?:stop|halt))\b", behind, re.I)):
        return "with"
    if 0 <= to <= begin and not near and lead in ("and", "or") and (bare or _TOO.fullmatch(behind) is not None) and not re.search(r"\w", text[to:begin][:-len(front)] if front else ""):
        return "with"
    subject = (_FILLED.fullmatch(near) is not None or does and _THEY_SAY.search(near) is not None or does and _IS_FINE.fullmatch(nearer) is not None and _HAS_ITS_OWN.search(near) is None) and not re.search(r"\b(?:look at|see)\s*$", near, re.I)
    if subject or does and lead and not near:
        if _LATER.search(lead) and lead != "before" and not (lead == "if" and re.search(r"\b(?:know|sure|see|tell|clear|wonder)\s+if\b[^.!?;]*$", front, re.I)):
            return "later"   # (not "I don't know if it's Jacques or the Prusa, stop it!")
        if _NOT_YET.match(behind) is None:
            if _FINE_AND_THEN.match(nearer) is not None:
                return "fine"
            if _IS_FINE.fullmatch(nearer) is not None and not another:
                return "bad" if _AND_BAD.match(rest) is not None and _BAD.search(rest) is not None else "fine"   # ("Jacques is good and stuck", "Jacques is okay but leaking")
            if _WAS_FINE.fullmatch(nearer) is not None:
                return "over"
            if _OVER.fullmatch(nearer) is not None:
                return "over"
        if _NOT_YET.fullmatch(re.sub(rf"{_TAIL}\W*$", "", behind, flags=re.I)) is not None:
            return "bad"   # ("The Prusa stopped but Jacques didn't", "..., the Prusa is fine but Branzino isn't!")
        if (on := _IS_IN.fullmatch(nearer)) is not None and (on["what"] or another) or _BAD.search(behind) is not None:
            return "bad"
        if _AT_WORK.fullmatch(nearer) is not None:
            return "work"
        return "does" if does or not bare and _SAYS_WHERE.fullmatch(behind) is None else "is" if bare else "named"   # ("Jacques put a plate on the Prusa": whatever the verb is)
    if _OF_HIS.search(near) is not None:
        return "his"
    if _LETS_IT.search(near) is not None and _BAD.search(behind) is not None:
        return "bad"   # ("Don't let Jacques hit the lid")
    if re.fullmatch(r"(?:(?:the|my|our|that|this) )?print on", near, re.I) is not None:
        return "bad"   # ("stop, print on prusa": that one's)
    if _ONTO.search(near) is not None:
        return "hit"
    return "named"


def meant(text: str, at: int, to: int, known: list, held: list, by: str = "him") -> tuple[list, list, bool]:
    """Whom a "stop him" (by: him, it, them) that stands from `at` to `to` is for, whom it isn't for in any case, and whether what is said of the machines makes it a stop at all. Nobody in the
    first: all but the others."""
    ways: dict[str, list] = {}
    order: set[str] = set()   # (who is left out behind it: "Stop him, not Branzino!")
    a_he: set[str] = set()   # (Jacques, and not "the Prusa", nor Branzino where he is "the printer": nobody calls those "him")
    for one in who(text, known, held, at, to):
        ways.setdefault(one.how, []).extend(one.ones)
        order |= {m.id for m in one.ones} if one.how == "spared" and 0 <= to <= one.begin else set()
        a_he |= {m.id for m in one.ones if not m.called.startswith("the ") and not (m.kind in stop_words.PRINTERS and re.match(r"(?:the|my|our|both|all|that|this|these|those)\b", text[one.begin:one.end], re.I))}

    def of(*hows: str) -> list:
        return [m for how in hows for m in ways.get(how, [])]
    if by == "him":
        ways["hit"] = of("hit", "holds")
    else:
        ways["his"] = of("his", "holds")
    bad, some, named = of("bad", "his", "is"), of("does"), of("named")
    if not bad:
        named += of("denied")
    plain = of("work") + [m for m in of("over") if by != "him" or m.id in a_he]   # ("Jacques is done, stop him!")
    if bad:
        # ("I'm loading the Prusa and Jacques is leaking, stop him!"; "I said the Prusa, not Jacques, stop him!")
        things = by == "him" and not any(m.id in a_he for m in bad)   # ("The Prusa is smoking and Jacques is running, stop him!", "The Prusa is blocking Jacques, stop him!")
        his = bad + some + (named if by != "him" or things else []) + (of("hit") if by != "him" else []) + [m for m in of("work", "over", "hit") if things and m.id in a_he]
        if things and not any(m.id in a_he for m in his) and not any(one.end <= at and one.how in ("bad", "his", "is") for one in who(text, known, held, at, to)):
            his = []   # ("Stop him, the Prusa is on fire!")
    else:
        his = some + named + (of("hit") if by != "him" and (some or named) else []) or plain   # ("Jacques is waiting for the Prusa, it's smoking, stop it!")
        if by == "him" and not any(m.id in a_he for m in his) or by == "it" and of("hit") and not (some or named):
            his = []   # ("The Prusa is printing, stop him!", "It's leaking on the Prusa, stop it!": whoever it is isn't named)
    his += of("with") if his or by == "them" else []
    if by == "them" and len({m.id for m in his}) < 2:
        his += of("hit", "named") + plain
        his = his if len({m.id for m in his}) > 1 else []
    all_named = {m.id for ones in ways.values() for m in ones}
    every = any(_BAD.search(re.split(r"\b(?:but|and|except|only|because)\b", m["does"])[0]) is not None and not (len(all_named) > 1 and re.search(r"\bboth\b", m[0], re.I)) for m in _ALL_ARE.finditer(text, 0, max(at, 0)))
    if every or to > 0 and _AND_THAT_ONE.match(text, to) is not None or len({m[1].lower() for m in _STOP_ONE.finditer(text)}) > 1:
        his = []
    ids = {m.id for m in his}
    goes_on = of("fine", "spared")
    if by == "him" and not his:
        goes_on = [m for m in goes_on + of("not") if m.id not in a_he or m.id in order]   # ("Jacques is fine but the lid is open, stop him!", "Leave Jacques alone! Stop him!": nobody else is "him")
    spared = [m for m in goes_on + of(*(("not",) if his or by != "him" else ()), *(("denied",) if bad else ())) if m.id not in ids]
    return list({m.id: m for m in his}.values()), list({m.id: m for m in spared}.values()), bool(bad or some or named or plain or every or of("part"))


# What a list of them is joined by: "Stop Jacques, the Prusa!", "Stop Jacques as well as the Prusa!", and "stop jacques the prusa", as it comes without its marks
_JOINED = re.compile(r"(?:\s*[,&.]\s*|\s+)(?:(?:and|or|as well as|along with|together with|plus|then|also|too|maybe|please|&|not (?:only|just)|but|first|next|after that|uh+|um+|er+|like|i mean|i meant|no|wait|oops|sorry|actually|or rather|rather|scratch that|make that|wrong one|correction|followed by|while you['\u2019]?re at it|the other one|the one next to (?:it|him))[\s,.]+)*", re.I)
_A_NAME = re.compile(r"(?:(?:the|my|our)\s+)?[\w\u2019'-]+", re.I)
_SOME_OTHER = re.compile(r"(?!(?:him|her|it|them)\b)(?:(?:the|my|our|this|that)\s+)?[\w\u2019'-]+(?:\s*,)?\s+(?:(?:and|as well as|along with|together with|plus)\s+(?:also\s+|then\s+)?)", re.I)
_ORDER = re.compile(r"(?<!n't )(?<!n\u2019t )(?<!\bnot )(?<!\bto )(?<!\bnever )(?<!\bwithout )\b(?P<do>stop|halt|freeze|pause)(?:\s+(?:first|these two|those two|these|those|the pair of them|both(?: of them)?|not (?:only|just)|all of them|the two of them|them both|them all)\b[,.:]?)?\s+", re.I)
_SAYS_OR_WAS = re.compile(r"\b(?:remind|note|write|remember|log|tell|ask|add|say|set|timer|yesterday|last (?:week|night|month|time|year)|ago|earlier|this morning|if|when|once|unless|whether)\b", re.I)


def _lists(text: str, known: list, held: list, found: list[Named]):
    """Each order that names some of them: its match, where the last name ends, and who they are."""
    from . import names_of_people
    at_first = {one.begin: one for one in found}
    for order in _ORDER.finditer(text):
        here, last, these, at_all = order.end(), 0, [], order["do"].lower() != "pause"
        for n in range(6):
            one = at_first.get(here)
            if one is not None:
                if n and (one.how in ("fine", "spared", "not", "denied", "over", "work", "later", "asked") or _DOES.match(text, one.end) is not None or _NOT_YET.match(text, one.end) is not None):
                    break   # ("Stop Jacques, the Prusa is fine.")
                these += one.ones
                at_all = at_all or any(m.kind not in stop_words.PRINTERS for m in one.ones)   # (a print is paused, and that is no stop)
                last = here = one.end
            elif (m := _A_NAME.match(text, here)) is not None and (its := _heard_as(m[0])) and not (n == 0 and m[0].lower() in names_of_people() and _BAD.search(text, m.end()) is None and max(at_first, default=0) < here):
                these += its   # ("Stop Jacques and the Prussia!", and not "stop jake it's not funny")
                at_all = at_all or any(m.kind not in stop_words.PRINTERS for m in its)
                last = here = m.end()
            elif n == 0 and (m := _SOME_OTHER.match(text, here)) is not None and m.end() in at_first:
                here = m.end()   # ("Stop this one and the Prusa!": that one at least)
                continue
            else:
                break
            if (m := _JOINED.match(text, here)) is None:
                break
            here = m.end()
        if these and at_all:
            yield order, last, these


def ordered(text: str, known: list, held: list, found: list[Named] | None = None) -> list:
    """Those that a stop in it names, one after the other: "Stop Jacques, the Prusa, what a mess!", "Stop Jacques and the Prussia!", "stop jacques he's leaking stop the prusa too"."""
    found = who(text, known, held) if found is None else found
    return list({m.id: m for _, _, these in _lists(text, known, held, found) for m in these if m in held}.values())


_JUST = re.compile(r"(?:\s+(?:just|ever|really|actually|finally|suddenly|usually|normally|always|already|then|now|even|again|not|all|both))*\s*$", re.I)
_WHETHER = re.compile(r"\b(?:did|does|do|will|would|can|could|should|may|might|must|makes?|made|making|lets?)(?:n['\u2019]?t)?\s*$", re.I)


def asks_whether(front: str, known: list, held: list) -> bool:
    """Is a "stop" behind these words no order, but what one of them does? "Yeah, where did the 3D printer stop?", "what makes Jacques and the Prusa stop"."""
    front = _JUST.sub("", front)
    found = spots(front, known, held)
    if not found or found[-1][1] != len(front):
        return False
    begin = found[-1][0]
    for a, b, _ in reversed(found[:-1]):
        if _AND.fullmatch(front, b, begin) is None:
            break
        begin = a
    return _WHETHER.search(front[:begin]) is not None


def put_names(text: str, known: list, held: list) -> str:
    """These words with the names in them as they are, where a word that exists was heard for one: "Stop everything but the Prussia!", "The Prussia is leaking, stop it!"."""
    for m in reversed(list(_MAYBE.finditer(text))):
        its = _misheard(text, m)
        if its and not any(_pattern(_all_names(one, known)).fullmatch(m["name"]) for one in held):
            text = text[:m.start("name")] + its[0].called + text[m.end("name"):]
    return text


_CRIES = re.compile(r"\s+(?=(?:what (?:a|an|the)|what was that|what(?:['\u2019]?s| is) (?:that (?:noise|smell|sound)|going on|happening|wrong|(?:he|she|it) doing)|oh|this|that|there|it|he|she|i|my|we|you|something|somebody|everything|look|watch)\b)", re.I)


def shortened(text: str, known: list, held: list) -> str:
    """These words with one machine where an order has several, and that one by its own name: "Stop Jacques as well as the Prussia, what a mess!" is heard as "Stop Jacques, what a mess!", and
    the rest of them stand still too (besides). And with a mark where a sentence begins: "stop jacques what a mess"."""
    found = who(text, known, held)
    begins = {one.begin for one in found}
    for order, last, these in reversed(list(_lists(text, known, held, found))):
        rest, as_heard = text[last:], text[order.end():last]
        rest = re.sub(r"^\s+(?:first|next|after that|afterwards|then|too|as well|also|both)\b", "", rest, flags=re.I)
        mark = "," if _CRIES.match(rest) is not None or last + len(rest) - len(rest.lstrip()) in begins and re.match(r"\s", rest) else ""   # ("stop jacques branzino can go on")
        name = as_heard if len(these) == 1 and _pattern(_all_names(these[0], known)).fullmatch(as_heard) else these[0].called
        text = f"{text[:order.start()]}{order['do']} {name}{mark}{rest}"
    return text


def _all_names(one, known: list) -> tuple[str, ...]:
    from . import _names_for
    return tuple(_names_for(one, known))


def is_hit(front: str) -> bool:
    """Does a name behind these words belong to them? "jacques bumped the ..", "jacques is dripping on .." """
    return _ONTO.search(_DETERMINER.sub("", front)) is not None or re.search(r"\b\w{2,}(?:ed|ing|s) (?:the|my|our)$", front, re.I) is not None


def all_go_on(front: str, known: list, held: list) -> bool:
    """Is that all it says, that some of them may go on? "jacques is fine freeze the prusa it's leaking", "branzino is done"."""
    found = who(front, known, held)
    return bool(found) and re.search(r"\b(?:then|first|finish|when|once|after|before)\b", front, re.I) is None and all(one.how in ("fine", "over", "work", "spared") for one in found) and re.fullmatch(rf"{_FILL}(?:(?:leave|keep|let|the|my|our|don['\u2019]?t (?:stop|touch))\s+)*", front[:found[0].begin], re.I) is not None


def goes_with(rest: str) -> bool:
    """What a stop of one of them has behind it, without a mark: what it does ("stop the prusa is stringing"), or the other one ("stop jacques same for the prusa")?"""
    bad = _BAD.search(rest)
    return re.match(r"(?:is|isn['\u2019]?t|are|aren['\u2019]?t|has|hasn['\u2019]?t|just|keeps|won['\u2019]?t|can['\u2019]?t|cannot|doesn['\u2019]?t|will|gets|got|goes|still)\b(?!.*\blist\b)", rest, re.I) is not None and (bad is not None and _NO_LONGER.search(rest[:bad.start()]) is None or _IS_IN.fullmatch(f" {rest}") is not None) or \
        re.match(r"(?:and |but |also |oh )*(?:(?:the )?same (?:for|with|goes for|thing (?:for|with))|do(?: the same| so)? (?:with |for |to )?(?:the |my )?\w+(?: too| as well|$)|shut (?!(?:down|off)\s+\w)\w+|(?:turn|switch|power) (?:(?:it|him|her|them) )?off\s*$|don['\u2019]?t (?:forget|leave|let)|you too|followed by)\b", rest, re.I) is not None


_LEFT_OUT = re.compile(r"(?<!n't )\b(?:not|but|except(?: for)?|besides|apart from|other than)\s+(?:the|my|our)?\s*$", re.I)


def _one_by_one(text: str, last: int, found: list[Named]) -> int:
    """Where the last of the names ends that stand one right behind the other, with no word and no mark between: "stop jacques the prusa everything"."""
    for one in found:
        if one.begin >= last and not text[last:one.begin].strip():
            last = one.end
    return last


def everything(text: str, known: list, held: list, ids: tuple[str, ...], said: re.Pattern) -> tuple[str, ...] | None:
    """The machines for a stop that says "everything" (said) beside one that it names: "jacques is leaking stop everything". None where it says no such thing. () for all of them."""
    at = said.search(text)
    found = who(text, known, held)
    if at is not None and at[0].lower().startswith("emergency") and re.search(r"\b(?:hit|press|push)\s+(?:the\s+)?$", text[:at.start()], re.I) is None and not any(one.how in ("bad", "his", "holds") or one.how == "does" and _DOES.match(text, one.end) is not None for one in found):
        return None   # ("jacques emergency stop")
    left = [m.id for m in held if m.id not in ids] if ids else []
    if left and all(any(m in [o.id for o in one.ones] and _LEFT_OUT.search(text[:one.begin]) is not None for one in found) for m in left):
        return ids   # ("Not the Prusa, stop everything!")
    at = at or next((m for _, last, _ in _lists(text, known, held, found) if (m := _AND_ALL.match(text, _one_by_one(text, last, found))) is not None and
                     not ("both" in m[0].lower() and len({x.id for one in found if one.begin < m.start() for x in one.ones}) > 1)), None)   # ("stop jacques the prusa everything", and not "stop jacques and the prusa both of them")
    if at is None and not any(text[:one.begin].rstrip().lower().endswith("emergency stop") and (_DOES.match(text, one.end) is not None or _NOT_YET.match(text, one.end) is not None) for one in found):
        return None   # ("emergency stop jacques is leaking")
    by_order, also = ({m.id for one in found if one.how in hows for m in one.ones} for hows in (("spared", "not", "denied"), ("fine",)))
    if also and set(ids) == {m.id for m in held} - by_order - also:
        return ids   # ("The Prusa can go on, stop everything.")
    return tuple(m.id for m in held if m.id not in by_order) if by_order else ()


def let_go_on(text: str, known: list, held: list) -> set[str]:
    """Those that are to go on because they say so: "leave the Prusa on", "..., but not Branzino"."""
    return {m.id for one in who(text, known, held) if one.how in ("spared", "not", "denied") for m in one.ones}


def besides(text: str, known: list, held: list, ids: tuple[str, ...]) -> list:
    """The others that a stop of these is for as well: named right behind, or with an order of their own, or in trouble too. ("Stop Jacques, the Prusa, what a mess!" stopped one of the two, and
    not a word about the other: also in 1.47.3.)"""
    found = who(text, known, held)
    more = ordered(text, known, held, found)
    for one in found:
        mark = _MARK.search(text, one.end)
        clause = text[max((m.end() for m in _MARK.finditer(text, 0, one.begin)), default=0):mark.start() if mark else len(text)]
        mark, first = mark[0] if mark else "", next((order.end() for order in _ORDER.finditer(text) if order.end() <= one.begin), 0)
        if mark.startswith("?") or _SAYS_OR_WAS.search(clause) is not None or _DO_THIS_TO.search(text[:one.begin]) is not None or \
                first and (_asks_after(text, first, one.begin, one.end) or re.search(r"\bnot\s+(?:(?:the|my|our)\s+)?$", text[first:one.begin], re.I) is not None):
            continue   # ("I have to go, stop Jacques, no, not the Prusa.")
        these = len(one.ones) == 1 or not re.fullmatch(r"(?:the|my|our) printer", text[one.begin:one.end], re.I)
        if first and _TAKEN_BACK.search(text[first:one.begin]) is not None and one.how not in ("fine", "spared", "not", "denied", "over", "later"):
            more += one.ones   # ("stop the prusa no it's jacques who's leaking")
        elif one.how in ("bad", "his", "holds") or first and (one.how in ("is", "with") and these or one.how == "does" and (mark.startswith("!") or re.search(r"\b(?:too|either|as well|also)\b", clause, re.I) is not None)):
            more += one.ones   # ("Stop Jacques, Branzino is leaking too!", "stop jacques he's leaking and the prusa")
    return [m for m in {m.id: m for m in more}.values() if m.id not in ids]


@lru_cache(maxsize=256)
def _sounds(name: str, known: tuple) -> tuple[str, ...]:
    from . import _names_for, read, sounds_like
    hit = sounds_like(f"Stop {name}!")
    if hit is not None and hit[0].kind == stop_words.FREEZE:
        return stop_words.ids(hit[0])
    if (right := stop_words.put_right(said := f"Stop {name}!")) == said or re.match(r"(?:the|my|our)\b", name, re.I):
        return ()
    return tuple(m.id for m in read() if _pattern(tuple(_names_for(m, read()))).search(right))   # ("Stop Jock!")


def _heard_as(name: str) -> list:
    from . import read
    known = read()
    ids = _sounds(name, tuple((m.id, m.names) for m in known))
    return [m for m in known if m.id in ids]
