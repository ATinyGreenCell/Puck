"""Is something asked for in a sentence that nothing has taken up? "What temperature does agarose melt at? Set a timer for five minutes.", "Turn on the
flashlight and check the weather", "Play some music and stop Jacques".

Where Puck knows the first word of a request it sees where one ends and the next begins (commands.in_one_breath). Where it doesn't, the one it knew was
done, and of the other nothing was said: of 10,656 pairs of everyday requests 2,625 lost one so (2027-01-02). So at the end it is looked once more, only for
questions and for what nobody says but to somebody who is to do it for them: nobody tells themselves to translate something. What is done at a bench
("spin it down", "check the gel", "send the samples to sequencing") is theirs, and is passed over, as ever. All that comes of it is a sentence more:
"I left the rest: ask me that again."
"""

from __future__ import annotations

import re
from typing import Callable

_DRESSED = re.compile(r"(?:(?:and|then|also|plus|but|so|oh|now|um+|uh+|ok|okay|well|right|all ?right|hey|hi|puck|please|just|maybe|anyway|afterwards?|after that|while (?:you|we|i)'?(?:re|m) at it|"
                      r"in the meantime|meanwhile|until then|by the way|(?:one|a) (?:more|last|quick|other) (?:thing|question)|another (?:thing|question)|(?:quick )?question(?= (?:is|are|was|do|does|did|can|could|what|how|when|where|who|why|which))|"
                      r"(?:when|once|after) (?:you'?re|you are|that'?s|that is) (?:done|finished|over)(?: with (?:that|this|it))?|(?:can|could|would|will) you|if you (?:could|can|would)|"
                      r"any chance you (?:could|can)|do you think you (?:could|can)|i (?:also |still |just |really )?(?:need|want) you to|i'?d (?:also )?like you to|go ahead and|do me a favou?r and)\b[\s,.!:]*)+", re.I)
_BETWEEN = re.compile(r"(?P<mark>[.!?;]+)(?:\s+|$)|\s*,\s*|(?:(?<!\bi)(?<!\bwe)(?<!\byou)(?<!\byou then)(?<!\byou also)|(?=\s+(?:and|plus|but)\b))\s+(?:(?:oh|um+|uh+)\s+)?(?=(?:and|then|also|plus|but)\b)|\s+(?=(?:can|could|would|will) you (?:also|then|please)\b)", re.I)   # ("Volume up oh and what time is it?")
# What is told, or read out ("He said call Tom."), and what somebody does besides ("I'll go and check my email")
_SAYS = re.compile(r"\b(?:says?|said|told|asked|asks|wrote|writes|called|calls|reads?|(?:he|she|they|i|(?-i:[A-Z][a-z]+)) goe?s?|(?:was|were|is|are|'m|'s|'re|am) like)\b[\s:,\"']*$", re.I)
_SOMEBODY_WILL = re.compile(r"\b(?:(?:i|you|they)'?(?:ll|d)(?! (?:like|love|appreciate)\b)|(?:we|he|she)'(?:ll|d)|(?:i|we|you|he|she|they|who) (?:will|would|should|must|can|could|may|might|have to|has to|had to|need to|want to|got to)|"
                            r"(?:i'?m|(?:we|you|they)'?re|(?:he|she)'?s|i am|(?:we|you|they) are|(?:he|she) is) (?:going|about) to|gonna|gotta)\b", re.I)

_MACHINE = r"(?:jacques|the (?:robot|prusa|printers?|resin printer|ot-?2|build)|branzino)"
_NO_NAME = (r"(?!(?:it|this|that|these|those|me|us|myself|is|are|was|were|has|rings?|rang|ringing|ended|received|failed|waiting|coming|incoming|died|dropped|sent|out|in|up|off|down|for|on|and|or|now|"
            r"later|again|the|a|an|apart|size|box|messages?)\b)")
_SOMEBODY = (r"(?:my \w+|him|her|them|every(?:one|body)|some(?:one|body)|dr|doctor|mr|mrs|ms|security|an ambulance|for help|911|112|the (?:doctor|vendor|company|supplier|office|police|"
             rf"fire \w+|hospital|front desk|help ?desk|technician|core)|{_NO_NAME}[a-z]+(?= (?:that|to|and|if|about|at|back|now|when|tomorrow|tonight|later|again|for)\b|$))\b")
_TO_HEAR = r"(?:jokes?|recipes?|protocols?|papers?|articles?|reviews?|poems?|stor(?:y|ies)|songs?|music|summar(?:y|ies)|explanations?|quotes?|forecast|videos?)"
_WRITTEN = rf"(?:{_TO_HEAR}|e-?mails?|mails?|messages?|texts?|letters?|reports?|scripts?|abstracts?|lists?)"
_RAIN = r"it(?:'?s| is) (?:\w+ ){0,2}(?:rain|snow|storm|freez)\w*"

_THINGS = r"(?:the )?(?:ac|a/c|air ?con\w*|air conditioning|heat(?:ing|er)?|fan|radio|tv|telly|music|kettle|coffee (?:machine|maker)|lab lights|room lights)"
# What can only be told ("I need the reverse complement of GATTACA and a timer for two minutes.")
_TOLD_OF = (r"(?:reverse complement|complement|sequence|molecular weight|weight|mass|melting (?:point|temperature)|boiling point|density|solubility|formula|recipe|name|definition|translation|phone number|number|address|price|cost|"
            r"difference|meaning|structure|summary|explanation|conversion|answer|capital|population|distance|directions|instructions|symptoms|word|plural|opposite|spelling|pronunciation|catalog(?:ue)? number)s?")
# Nobody says these of what they do at a bench themselves
_TO_PUCK = re.compile("|".join((
    rf"(?:call|phone|text|e-?mail|message) {_SOMEBODY}", r"(?:translate|spell|summari[sz]e|recite|pronounce|compute) \w", r"define (?!(?:the|an?|it|this|that)\b)\w", r"sing (?!it\b)\w",
    r"play (?:some|me|us|my|music|something|(?:an?|the|that) (?:\w+ )?(?:music|songs?|radio|videos?|playlist|podcast|news))\b",
    r"(?:put|turn|switch) on (?:(?:some|the|my|our|an?|that) )?(?:[\w'-]+ )?(?:music|songs?|radio|playlist|podcast|news|tv|telly|jazz|album|record player)\b",
    r"(?:draw|find|teach|write|read|sing|buy|book|order|hail|fetch|generate|pick|choose) me \w", r"(?:get|call|hail) (?:me )?(?:an?|the next) (?:cab|taxi|uber|lyft|ride|car)\b",
    r"(?:go|run) (?:over|through) .{1,60} with me\b", r"(?:talk|run|take) me through \w", r"quiz me\b", r"(?:text|e-?mail|message|send) (?-i:[A-Z][a-z]+) (?:the|an?|my|our|his|her|this|that|what|how|when|where|about)\b",
    r"compare (?!(?:the|these|those|both|my|our|it|them|that|this|all|your|his|her|bands?|lanes?|samples?|plates?|wells?|tubes?|gels?|clones?|rows?|columns?)\b)\w", r"(?:plot|graph|chart) (?:the|my|our|last|this|these|those) \w",
    rf"{_THINGS} (?:on|off|up|down)(?: please)?$", rf"(?:send|get|make) me (?:an?|the|that|this|my|some|another) (?:\w+ ){{0,3}}(?:{_WRITTEN}|weather|plan|table|schedule|chart|plot|graph|map)\b",
    r"help me (?:with|to|find|figure|calculate|plan|write|choose|decide|remember|understand|work)\b", r"(?:buy|order|reorder) (?:more|another|some|new|a (?:new|box|pack|kit|case))\b",
    r"(?:book|schedule|reschedule) (?:an?|the|my|us|another|some)\b", r"(?:move|cancel|change|add|postpone|arrange) (?:my|the|an?|another) (?:\w+ ){0,2}(?:meeting|appointment|call)\b(?! \w+s\b)",
    rf"invite {_NO_NAME}[a-z]+ to\b", r"(?:reply|write back) to \w", r"wake (?:me (?:up )?(?:at|in|tomorrow|on)|him|her|them)\b", rf"remind {_NO_NAME}[a-z]+ (?:to|that|about|of|when|if|at)\b",
    r"find (?:out \w|my (?:phone|watch|keys|glasses|notes?))", rf"(?:find|look for) (?:an?|the|some|any|more)? ?(?:\w+ )?(?:{_TO_HEAR}|manual|data ?sheet|price|website|link)\b", r"(?:find|look|look for|search for|order|buy) .{1,40} (?:online|on (?:the )?(?:web|internet|google|youtube|amazon))\b",
    r"check (?:my (?:e-?mails?|mails?|messages|calendar|notes|schedule)|the (?:weather|forecast|news|calendar|web|internet)|how (?:long|much|far|many|hot|cold))\b", rf"check on {_MACHINE}\b",
    rf"(?:see|check|look) (?:if|whether|how|when|what|where) (?:{_RAIN}|{_MACHINE})\b",
    rf"write (?:an?|another|up an?|down an?|the) (?:\w+ ){{0,2}}{_WRITTEN}\b(?! (?:number|name|label|on|in)\b)", rf"(?:answer|send|read) (?:an?|the|my|that|this|his|her) (?:\w+ ){{0,2}}{_WRITTEN}\b(?! (?:number|name|label|carefully|first)\b)",
    r"read (?:my|the) (?:\w+ ){0,2}(?:notes?|entry|entries|steps?)\b", r"read (?:that|it|this|them) (?:back|again|out|aloud|to me)\b",
    r"(?:send|forward|post|upload|download|share|save|back up|sync|export|attach) (?:it|this|that|my|the|these|those) (?:\w+ ){0,2}(?:files?|data|pictures?|photos?|results|notes?|watch|phone|links?|document|spreadsheet|report|e-?mails?|messages?|texts?|pdfs?|invoice|order form)\b",
    r"(?:add|put|write|jot|stick|pop) (?:[\w'-]+ ){1,8}(?:to|on|onto) (?:(?:my|our) (?!to[- ]?do )(?:\w+ ){1,2}|(?:the|a) (?:shopping|grocery|order(?:ing)?|supply|packing|reading|wish) )list\b",
    r"(?:send|forward|post|upload) (?:it|this|that|them) (?:to|on|online)\b(?! (?:the |our )?(?:core|sequenc\w+|facility|lab|company|vendor|mass spec|genewiz|eurofins|azenta|plasmidsaurus)\b)", r"(?:put|add|write) (?:[\w'-]+ ){1,8}(?:to|on|in|into|onto) (?:my|the|our) (?:\w+ )?calendar\b",
    r"(?:start|stop|begin|end|reset|pause|resume) (?:the |my |a )?(?:stopwatch|recording|music|song|podcast|playlist|radio|video)\b", r"(?:skip|repeat|replay) (?:this|that|the|my) (?:song|music|track|podcast|video)\b",
    r"(?:restart|reboot|update|upgrade|reset|introduce) yourself\b", r"dim the (?:lights?|lamps?|room)\b", r"put (?:some|the|my) (?:\w+ )?(?:music|radio|tv|news|playlist|podcast) on\b",
    rf"write {_NO_NAME}[a-z]+ (?:an?|another|the) (?:\w+ )?(?:e-?mail|message|text|letter|note)\b", rf"let (?:him|her|them|every(?:one|body)|my \w+|the \w+|{_NO_NAME}[a-z]+) know\b",
    r"(?:text|e-?mail|forward) (?:the|my|an?|this|that|it|them|these) (?:\w+ ){0,3}to \w", r"kill the (?:lights?|lamps?|music|radio|tv|sound|fan)\b", r"note$", r"remember (?:that )?(?:he|she|it|there|we|(?:the|my|our) (?:\w+ ){1,3}(?:is|are|was|were|has|have|goes|needs?|should|must))\b",
    rf"(?:let me know|(?:tell|warn|alert|ping|notify) me) (?:if|when|once|as soon as) (?:{_MACHINE}|the (?:print|build|run)\b)", r"go (?:back|forward) (?:an?|one|two|three|\d+) steps?\b", r"look (?:in|through|at|over) my notes\b",
    # ("Stop Jacques, start him again in ten minutes.": nothing does that by itself)
    # (not "start the gel at a hundred volts", "continue in the cold room", "carry on after the break": they do that themselves)
    r"(?:start|restart|resume|continue|carry on|go on|unfreeze)\b(?: (?:him|it|them|her|that|again|up|jacques|branzino|the (?:robot|run|protocol|prints?|printers?|prusa|machines?))){0,3} "
    r"(?:in (?:half )?(?:an?|\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|sixty|ninety)(?: \w+)? (?:sec|min|hour|bit|while|moment)\w*|"
    r"at (?:half|quarter|noon|midnight|\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?! (?:degrees|hundred|thousand|volts?|percent|rpm|g|x|c)\b))",
    r"tell me when it'?s (?:\d|noon|midnight|half|quarter|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?! (?:minutes?|degrees))", r"shut down$", r"go to sleep$", r"be quiet for\b", r"count (?:down|up) from\b", r"count to \w",
    r"(?:log|track|record) my (?:weight|steps|sleep|food|water|calories|workout|run|heart rate|mood)\b", r"(?:double|halve|triple|scale) (?:the|this|that|my) (?:\w+ )?recipe\b",
    r"say (?:(?:hello|hi|bye|goodbye|good ?\w+) to|something|that again)\b",
    rf"(?:ask|tell) (?:him|her|them|every(?:one|body)|some(?:one|body)|my \w+|{_MACHINE}|{_NO_NAME}[a-z]+) (?:if|how|what|when|whether|why|where|that|to|about|i|we|it|the|his|her|my|not)\b",
    r"(?:work|figure) out (?:how|what|when|the|my)\b", r"(?:rename|reset|restart|pause|extend) (?:the|my|that) (?:[\w'-]+ )?(?:timer|alarm|reminder)\b", r"make (?:the|this|my) (?:room|lab|office|house)\b",
    r"set (?:the|my) (?:thermostat|ac|air ?con\w*|heating)\b", r"(?:lower|raise|open|close) the (?:blinds|shades|curtains)\b", r"(?:recommend|suggest) (?:an?|some|the|me)\b",
    r"open (?:my|the) (?:e-?mails?|inbox|calendar|browser|app)\b", r"connect to (?:the |my )?(?:wi-?fi|internet|bluetooth|network)\b",
    # (a wish for something that can be told)
    rf"i(?:'?d like| would like| want| need) (?:to (?:know|hear)\b(?! (?:when|if)\b)|(?:an?|the|some|another) (?:\w+ ){{0,2}}(?:{_TO_HEAR}\b|{_TOLD_OF} (?:of|for|between|in|from)\b))",
    rf"let me (?:hear|see) (?:an?|the|my|some) (?:\w+ ){{0,2}}(?:{_WRITTEN}|notes?|steps?|weather|news|radio|forecast|playlist|headlines)\b",
    rf"(?:an?|the) (?:\w+ ){{0,2}}{_TOLD_OF} (?:of|for|between) [^.!?;,]+ please$", r"i don'?t suppose (?:you|there)\b", r"any chance (?:of|you|we|there|that)\b", r"(?:do|would) you happen to know\b", r"you wouldn'?t (?:happen to )?know\b",
    r"(?:see|check|find out|look) (?:if|whether) (?-i:[A-Z][\w-]+) (?:has|have|is|are|sells?|ships?|makes?|offers?|carries|can|does|published)\b",
    rf"(?:\w+ ){{0,3}}(?:{_TO_HEAR}|weather) please$", rf"how about (?:an?|some|another) (?:\w+ )?{_TO_HEAR}\b")), re.I)
_IT = r"(?:it|this|that)"
_OTHERS = r"(?:i|we|he|she|they|these|those|there|the|my|our|his|her|their|any|all|some)"
_NOT_A_THING = (r"(?:it|this|that|these|those|i|we|you|he|she|they|there|the|an?|my|our|his|her|their|your|any|all|some|not|so|too|very|really|now|then|still|already|just|also|ready|done|finished|always|never|ever|"
                r"what|how|when|where|who|which|why|if|and|or|but|to|of|in|on|at|for|with|as|up|off|out|over|like|going|getting|being|me|us|him|them|one|two|three|both|something|nothing|everything|anything|even|only|more|less|"
                r"well|good|bad|okay|ok|fine|right|wrong|nice|great|pretty|quite|almost|nearly|about)")
_TO_BE_ANSWERED = re.compile("|".join((
    # ("Is kanamycin light sensitive, and put foil on my list.", "Do petunias self-pollinate, and ...": a recognizer leaves out the mark)
    rf"(?:is|are|was|were) (?!{_NOT_A_THING}\b)[\w-]+ (?!{_NOT_A_THING}\b)[a-z]", rf"(?:do|did) (?!{_NOT_A_THING}\b)(?:[a-z]+[^s\W]s|bacteria|fungi|algae|people|mice|children) (?!(?:tomorrow|today|tonight|at|on|in|with|for|before|after|first|now|and|later|again|next|by|from)\b)[a-z]",
    rf"how (?!{_NOT_A_THING}\b)(?!(?:long|much)\b)[a-z]+ (?:is|are|was|were|do|does|did|can|could|should|will|would)\b", rf"what(?:'?s| is| are| was) (?:the )?(?:\w+ ){{0,3}}{_TOLD_OF} (?:of|for|between|in)\b",
    r"what (?!(?:an?|the|if|i|we|you|he|she|it|they|matters|ever|luck|fun|else|now|next|happened|happens|is|are|was|were|do|does|did|can|could|will|would|should|has|have|had|s)\b)[a-z]+ \w", r"how (?:often|come|old|heavy|strong|thick|thin|warm|deep|tall|late|soon|loud|bright|wide|dense|toxic|dangerous|safe|stable|expensive|accurate|good|bad)\b",
    r"(?:when|where) (?:is|are|was|were|does|do|did|will|can|should|would|has|have)\b", r"who (?!(?:is|was|s|am|are|cares?|knows?|knew|needs?|wants?|would|could|doesn|says?|said)\b)[a-z]+ \w", r"whose \w",
    rf"(?:is|are|was|were|has|had|does|did|can|could|will|would|should|may) {_OTHERS}\b(?! (?:be|do)\b)", rf"(?:was|has|does|did|can|could|will|would|should|may) {_IT} \w+ \w", r"will it (?:rain|snow|freeze)\b",
    r"(?:do|have|am) (?:i|we|they|these|those)\b(?! right\b)", r"have the \w+ (?:been|gone|come|\w+ed)\b")), re.I)
# ...and with the mark of a question at its end
_WITH_ITS_MARK = re.compile(r"(?:what|how|when|where|who|which|why|whose|is|are|was|were|do|does|did|has|have|had|can|could|will|would|should|may)(?:'\w+)? [\w'-]+ \w|any(?:thing|one|body)? \w", re.I)
_A_QUESTION = re.compile(r"(?:what|how|when|where|who|which|why|is|are|do|does|did|should)\b", re.I)
# (said to somebody, or of what was just said: "What do you think?", "Our NanoDrop driver, what does it do?")
_OF_WHAT_IS_SAID = re.compile(r"\b(?:you|your|yours|you'\w+|it|its|that|this|they|them|those|these|he|she|him|her)\b", re.I)
# ("Is that it?", "What was that?", "Did that work?", "What the hell?": said to oneself)
# (somebody at the bench did it, and Puck can't know who: "Who took my tips?", "Which idiot left the freezer open.")
# (not "Why do we always keep enzymes on ice?", "What am I doing wrong?": those have an answer)
_OH_WELL = (r"why (?:do|did|am|would|should) (?:i|we) (?:(?:even |ever )?(?:bother|try|learn|listen)|(?:always|still|keep) (?:forget|los|drop|break|do(?:ing)? (?:this|that|it)|spill|mess|end up|bother|fall|put up|leav|mak(?:e|ing) (?:this|that|the same))\w*)\b.*|"
            r"what (?:am|was) i (?:even )?(?:doing|thinking|saying)(?: (?:here|there|again|now|anyway|just now|with my life))*|who am i (?:kidding|fooling)\b.*|how hard can it be\b.*|"
            r"(?:who|which (?:idiot|moron|genius|fool|one of you)|what (?:idiot|moron|genius|fool)) (?:the \w+ |on earth )?(?:left|took|touched|ate|stole|moved|used|forgot|broke|put|threw|did|messed|turned|emptied|opened|closed|unplugged|has been|keeps|always)\b.*")
# ("What pretty colonies.", "How cool is that?", "Can I borrow your pen?", "Would anyone like a coffee?")
# (not "What big bands does the ladder have?")
_ASKS_ALL_THE_SAME = r"(?![^,.!?;]*\b(?:do|does|did|is|are|was|were|should|can|could|will|would|has|have|had) (?:i|we|you|he|she|it|they|the|this|that|these|those|my|our|your|an?)\b)"
_FOR_A_MOMENT = r"(?:pens?|pencils?|markers?|sharpies?|gloves?|tissues?|towels?|chairs?|coffees?|teas?|sips?|bites?|hugs?|minutes?|seconds?|secs?|moments?|hands?|lifts?|knife|spoons?|forks?|lighters?|chargers?|cookies?|drinks?|breaks?|tape|scissors)"
_SAID_ALOUD = (rf"what an? {_ASKS_ALL_THE_SAME}.*|what (?:pretty|nice|lovely|beautiful|great|awful|terrible|horrible|stupid|cute|ugly|big|huge|tiny|weird|strange|crazy|wonderful|amazing|gorgeous|perfect|silly|fun|clean|neat|strong|bright|faint|sharp|crisp|fat|"
               rf"good|bad|fantastic|brilliant|incredible|disgusting|funny|sad)\b{_ASKS_ALL_THE_SAME}(?: [\w'-]+){{1,3}}|"
               rf"(?:can|could|may) (?:i|we) (?:have|get|use|grab|take|steal|borrow) (?:an?|the|some|that|one|another|your) (?:[\w'-]+ )?{_FOR_A_MOMENT}\b.*|(?:has|have|did) (?:any|some) ?(?:one|body) (?:else )?(?:seen|got|touched|used|taken|moved|found|see|take|move|touch|use|find)\b.*|"
               r"who (?:wants|needs|brought|ate|is (?:hungry|coming)|else wants)\b.*|are (?:we|you|you guys|you all) (?:all )?(?:done|good|ready|ok|okay|set|coming|hungry|serious|sure|kidding|there|all ?right|hurt|finished)(?: (?:here|now|yet|there|then))*|"
               r"how (?:cool|great|nice|pretty|cute|sweet|crazy|weird|awesome|lovely|stupid|dumb|neat) (?:is|was|are) (?:that|this|it|these|those)\b.*|(?:can|could|may) (?:i|we) (?:borrow\b|(?:use|have|take|see|get|steal) your\b).*|"
               r"(?:is|are|was) (?:any|some|every) ?(?:one|body) (?:there|here|home|in|still|coming|hungry|using|hurt|injured|ok|okay|all ?right|awake|listening|free|around)\b.*|(?:would|does|do|can|could|will) (?:any|some) ?(?:one|body) (?:like|want|have|need|else|help|come|lend|get|feel|mind)\b.*")
_TO_ONESELF = re.compile(r"(?:(?:can|could|will|would) you )?(?:please )?do (?:that|this|it)(?: for me)?(?:[\s,]+(?:please|now|right away|quickly|thanks|thank you|okay|i'?ll be right back))*|"
                         rf"what (?:the|on|in) \w+.*|{_OH_WELL}|{_SAID_ALOUD}|(?!(?:would|will|does) \w+ (?:\w+ )?(?:work|help|matter|do)\b)(?:is|was|did|does|will|would|what(?:'?s| is| was| are)?|who(?:'?s| is| was)?|where(?:'?s| was)?|how(?:'?s| is| was)?|why) (?:{_IT}|these|those|there|i|here)(?: (?:all|it|so|right|ok|okay|fine|good|better|enough|work|help|matter|happen\w*|doing|going|now|about|again))*", re.I)

# "Is he still going? Stop him.", "Did you see that? Stop the robot!", "Who loaded this plate, stop the robot!", "Stop the robot. Okay, where were we?": with a stop beside it, that waits for no answer
# (but "Will it rain?", "Are these plates still good?" and "What's that in Fahrenheit?" do)
_HE_OR_IT = r"(?:he|she|it|that|this|those|these)"
# ("Jacques is leaking, can you stop him?", "..., tell him to stop!": the stop itself)
_STOPS_HIM = re.compile(r"(?:(?:can|could|will|would|can'?t|won'?t) you )?(?:please |just )?(?:(?:stop|halt|pause|freeze) (?:him|her|it|them|that|this|both)|(?:tell|ask|get|make|have|need|want) (?:him|her|it|them|that) (?:to )?(?:all )?stop)\b(?:[\s,]+(?:please|now|right now|for me|quick|quickly|immediately|at once|puck))*", re.I)
_CAN_YOU_HEAR = re.compile(r"(?:can|can'?t|could|do|don'?t|did|didn'?t) you (?:even |still |not )?(?:hear|see) (?:me|him|her|it|that|this|what)\b.*", re.I)
_IN_A_FRIGHT = re.compile(
    rf"(?:(?:the hell|the fuck|on earth|then)[\s,]+)?(?:(?:why|where|what|how|who)(?:'?s| is| was| are| did| does| has| just| didn'?t| don'?t| aren'?t| won'?t| haven'?t| isn'?t)*(?: (?:the hell|the fuck|on earth|in the world))*(?: (?:is|was|are|did|does|has|just))? "
    rf"(?!{_HE_OR_IT} (?:\w+ )*(?:mean|cost|boil|melt|weigh|finish(?:ed)?|done|reach(?:ed)?|called|work|last|expire|stand for|spell(?:ed)?|in (?:fahrenheit|celsius|kelvin|(?:milli|micro|kilo)?(?:grams|liters|litres|meters)|mils|inches|percent|[a-z]+ish))\b)"
    rf"(?:{_HE_OR_IT}|you (?:stop|do|doing|listen|hear|react|answer|help)\w*|happen\w*|going on|wrong|burning|smoking|leaking|dripping|beeping|loaded|started|put|left|programmed|wrote|set)\b(?! you said\b)(?! (?:the|that|this) (?:[\w-]+ )+(?:papers?|articles?|reviews?|books?|songs?)\b).*|"
    rf"(?:is|are|was|were) (?:{_HE_OR_IT}|you) (?:(?:still|really|even|just|already|now|all) )*(?:going|running|moving|printing|on|broken|stuck|dead|alive|drunk|insane|crazy|mad|nuts|blind|stupid|kidding|serious|alright|right|okay|ok|fine|hurt|bleeding|bent|"
    rf"leaking|dripping|smoking|burning|tilting|listening|deaf|awake|stopped|stopping|frozen|supposed|meant|normal|possible|wrong|blood|smoke|jacques|there|in there|(?:the|my|your|his|our|a) [\w-]+|what i think)\b.*|(?:is|are|was|were) {_HE_OR_IT}(?: still)?|"
    rf"(?:did|does|do|has|have|can|could|will|would) (?:{_HE_OR_IT}|you) (?:(?:just|really|always|even|ever|already|still) )*(?:see|hear|feel|smell|hit|miss|skip|drop|crash|look|lost|gone|got|get|be (?:right|the|a|real|serious)|happen|hurt|break|fall|move|stop|stopped|do (?:that|this|it)|want|eat|"
    r"spill|slip|touch|jam|explode)\b.*|where were (?:we|you|i)\b.*|whose [\w ]+ (?:is|are) (?:this|that|these|those)|can (?:i|we) (?:go|leave|call you back|start over|start again)\b.*|how \w+ can (?:you|one|i|it|he) (?:be|get)\b.*|are we (?:insane|crazy|nuts|mad|stupid|blind)\b.*|"
    rf"what (?:the (?:hell|fuck) )?(?:(?:are|were) you (?:doing|up to)|(?:did|do|have) (?:you|i|we) (?:just )?(?:do|done))(?: (?:there|now|again|this time))?|(?:is|was) (?:that|this|it) (?:how|what|where|why) (?:he|she|it|that|this)(?:'?s| is| was)? (?:supposed|meant)\b.*|is it (?:just |only )?me\b.*|(?:is|was|are|were) (?:that|this|those|these) [\w-]+ (?:on|off|open|closed|loose|stuck|broken|cracked|empty))", re.I)

OF_THE_SAME = re.compile(r"(?:is|are|will|has|have|when|how (?:long|much longer|soon)|what time)\b.*\b(?:it|that|they|those|this)\b.*\b(?:done|finish\w*|ready|over|up|left|ring|off|enough|long|soon|late|end|take|go|be)\b|"
                         r"(?:is|are) there (?:any\w*|some\w*|more)(?: \w+){0,2} (?:left|else|more|on it|there|open)\b", re.I)
# What they want to be told, or written down, goes on to its end ("Remind me: when it's nine, call Mira.")
_KEEPS = re.compile(rf"(?:{_DRESSED.pattern})?(?:remind me|note|remember|write|jot|log|tell me|ask me|warn me|alert me|ping me|nudge me)\b", re.I)


# ("Don't let me forget to feed the crickets, and book me a haircut for Saturday.": nobody is to be reminded of that)
_FOR_ME = re.compile(r"(?:find|book|order|hail|read|draw|sing|teach) me \w", re.I)


BETWEEN = _BETWEEN


def _words(s: str) -> str:
    return " ".join(re.findall(r"\w+", s.lower()))


# ("How small are orchid seeds, actually?": that is its mark)
_BEHIND_IT = re.compile(r",? (?:actually|please|anyway|again|by the way|exactly|though|then|do you know|right|puck|roughly|you think|do you think)(?=\?)", re.I)


_NEVER_MIND = re.compile(r"\W*(?:(?:oh|ah|well|actually|no|and|but|wait)\W+)*(?:never ?mind|scratch that|forget (?:it|that)|found (?:it|them)|got it)\b", re.I)


def is_a_sigh(text: str) -> bool:
    """"Why do I even bother.", "Which idiot left the freezer open.": nobody is asked that."""
    return re.fullmatch(rf"\W*(?:(?:and|so|oh|but|god|ugh|now)[\s,]+)*(?:{_OH_WELL})\W*", text, re.I | re.S) is not None


def to_nobody(text: str) -> bool:
    """"Is anybody there?", "What was that?", "How cool is that!": said aloud, and no answer is waited for. ("Would that work?" waits for one.)"""
    bare = (text[m.end():] if (m := _DRESSED.match(text)) is not None else text).replace("’", "'").rstrip(" .!?,;")
    return _TO_ONESELF.fullmatch(bare) is not None


def in_a_fright(text: str) -> bool:
    bare = (text[m.end():] if (m := _DRESSED.match(text)) is not None else text).replace("’", "'").rstrip(" .!?,;")
    return _is_of_the_stop(text, bare)


def _is_of_the_stop(text: str, bare: str) -> bool:
    """("Can you hear me?" with its "can you", and without)"""
    said = text.replace("’", "'").strip(" .!?,;")
    return _STOPS_HIM.fullmatch(said) is not None or _CAN_YOU_HEAR.fullmatch(said) is not None or _IN_A_FRIGHT.fullmatch(bare) is not None


def asked(text: str) -> bool:
    """Does this begin with something that is asked of Puck? "In the meantime, play some music.", "Are orchids poisonous to cats? She ate one."""
    text = _BEHIND_IT.sub("", text.replace("’", "'"))
    bare = text[m.end():] if (m := _DRESSED.match(text)) is not None else text
    end = _BETWEEN.search(bare)
    bare, mark = bare[:end.start()] if end is not None else bare, (end["mark"] or "") if end is not None else ""
    return _TO_ONESELF.fullmatch(bare) is None and (_TO_PUCK.match(bare) is not None or _TO_BE_ANSWERED.match(bare) is not None or
                                                    _OF_WHAT_IS_SAID.search(bare) is None and "?" in mark and _WITH_ITS_MARK.match(bare) is not None)


def is_an_order(text: str) -> bool:
    """Is this, all of it, something that nobody says but to somebody who is to do it for them? "Play some music", "order more filter tips"."""
    bare = (text[m.end():] if (m := _DRESSED.match(text)) is not None else text).replace("’", "'").rstrip(" .!?,;")
    return _TO_PUCK.match(bare) is not None and re.search(r"[.!?;]\s", bare) is None


# ("Text Tom, stop Jacques.", "Translate this, ...": what comes now is what he is told. Only where nothing stands in front of it: "I already told Tom, stop Jacques!", "New
# message arrived, stop Jacques!" and "Turn off the light, text Tom, stop Jacques." are none of that, and 1.47.3 had heard them)
_TAKES_WORDS = re.compile(rf"\W*(?:(?:hey|ok|okay|so|then|please|puck|just|now|also|um+|uh+|oh|well|(?:can|could|would|will) you)[\s,]+)*(?:(?:text|e-?mail|message) (?:(?:my|our|the) )?"
                          rf"(?!{_MACHINE}|(?:me|us|you|yourself|him|her|them|nobody|every\w+|any\w+|some\w+)\b){_NO_NAME}[\w'-]+|"
                          r"(?:translate|say|repeat|spell|type|announce|dictate)(?: (?:this|the following|out|out loud|aloud|after me))+|translate|announce|dictate)\W*", re.I)
# ("Tell Tom we have to ...", "I told Tom that ...", "Ask Tom: ...")
_TELLS_HIM = re.compile(rf"(?:.*[\s,.!?;:])?(?:(?:tell|told|ask|asked|text|texted|e-?mail|e-?mailed|message|messaged|warn|warned|promised|write|wrote) (?:(?:my|our|the|his|her) )?(?!{_MACHINE}|(?:me|us|you|yourself)\b)[\w'-]+|"
                        r"(?:e-?mail|message|text|note|letter|reply) (?:to|for) (?:(?:my|our|the) )?[\w'-]+)\W*", re.I)
_WHAT_HE_IS_TOLD = re.compile(r"[\s,]*(?:that )?(?:i|we|you|he|she|they|it|somebody|someone)(?:'?(?:ve|s|d|re|m|ll))?(?: (?:just|really|also|still|now|both|all|have|has|had|need|needs|want|wants|got|ought|going|must|should|will|would|can|could|may|might|to))*\s*", re.I)


def takes_words(text: str) -> bool:
    """Does this end where somebody's words are to begin, and is it all there is?"""
    return _TAKES_WORDS.fullmatch(text) is not None


def is_told(order: str, between: str, asks: bool = False) -> bool:
    """Is what comes behind these two what somebody is told? "Text Tom, [stop Jacques.]", "Tell Tom we have to [stop Jacques.]", "Ask Tom: [...]". asks: it ends in a
    question mark ("Text Tom, can you [stop Jacques?]")."""
    if asks and re.fullmatch(r"[\s,:]*(?:can|could|would|will) you\s*", between, re.I):
        return takes_words(order) or ":" in between and _TELLS_HIM.fullmatch(order) is not None
    if re.search(r"[.!?;]|\b(?:and|then)\b", between, re.I):
        return False
    if re.fullmatch(r"[\s,:]*(?:if |whether )?(?:can|could|should|may|do|would) (?:i|we|he|she|they)(?: (?:have|need) to)?\s*", between, re.I):
        return _TELLS_HIM.fullmatch(order) is not None   # ("Ask Tom, can we stop Jacques for ten minutes?")
    if ":" in between or _WHAT_HE_IS_TOLD.fullmatch(between) and "," not in between:
        return _TELLS_HIM.fullmatch(order) is not None or takes_words(order)
    return re.search(r"\w", between) is None and takes_words(order)


def is_left(text: str, done: list, read: Callable[[str], object], asks: Callable[[str], bool], told: tuple[str, ...] = (), all_of: Callable[[str], list] | None = None) -> bool:
    """text: all of it. done: the commands it was taken for (commands.parts). read: what one piece of it means by itself, or None (commands.parse_one).
    asks: is that a question, or something to be told (commands._asks_puck)? told: the kinds of command that only tell something. all_of: every command
    in some words."""
    text = _BEHIND_IT.sub("", text.replace("’", "'"))
    seams = list(_BETWEEN.finditer(text))
    if not any(m.start() and m.end() < len(text) for m in seams):
        return False   # (it is one thing)
    kinds, kept = {c.kind for c in done}, [w for c in done if (w := _words(f"{c.text} {c.label}"))]   # (a note, what a reminder is for, the name of a timer)
    at, begins, before = 0, 0, None   # (begins: where the sentence does)
    for end in [*seams, None]:
        piece, sentence, seam, at_first = text[at:end.start() if end is not None else len(text)], text[begins:at], before, at == begins
        start, started, before, at = at, begins, end, end.end() if end is not None else len(text)
        mark = end["mark"] if end is not None and end["mark"] else ""
        if mark:
            begins = at
        bare = piece[m.end():] if (m := _DRESSED.match(piece)) is not None else piece
        for_me = _FOR_ME.match(bare) is not None or m is not None and re.search(r"\b(?:can|could|would|will|chance|need|want) you\b", m[0], re.I) is not None
        question = _TO_ONESELF.fullmatch(bare) is None and (
            _TO_BE_ANSWERED.match(bare) is not None or _OF_WHAT_IS_SAID.search(bare) is None and (
                "?" in mark and _WITH_ITS_MARK.match(bare) is not None or _A_QUESTION.match(bare) is not None and asks(bare + mark)))
        if not question and _TO_PUCK.match(bare) is None or _NEVER_MIND.match(text, at) or kinds & {"machine_freeze", "machine_kill"} and _is_of_the_stop(piece, bare.rstrip(" .!?,;")):
            continue   # ("Now where did I put the, never mind, found it.")
        if "timer_clock" in kinds and re.match(r"tell me when it'?s\b", bare, re.I):
            continue   # ("Set a timer until noon and tell me when it's noon.")
        words = _words(bare)
        clause = re.split(r",\s*(?=\S)", sentence.rstrip(" ,"))[-1]
        theirs = _SOMEBODY_WILL.search(clause if _AN_ORDER.match(clause) else sentence) is not None and not (
            (did := read(clause)) is not None and did.kind in kinds)   # (not "I need to stop Jacques, call Tom.")
        if not at_first and (_SAYS.search(sentence) or theirs or "," not in seam[0] and not _AN_ORDER.match(re.split(r",\s*(?=\S)", sentence)[-1]) and read(sentence) is None or
                             not question and not for_me and _KEEPS.match(sentence) and not ("," in seam[0] and kinds & {"timer_set", "reminder_set", "todo_add"})):
            continue   # ("Tom said call him.", "I'll go and check my email.", "Remind me at six to leave and call Tom.")
        if not for_me and any(words in w or " ".join(words.split()[:3]) in w for w in kept) or question and seam is not None and kinds & set(told) and OF_THE_SAME.match(bare):
            continue   # ("How long is left? Is it nearly done?": of the same)
        one = read(bare + ("?" if "?" in mark else ""))
        if one is not None and (one.kind in kinds or one.kind == "machine_status" and "timer_query" in kinds):   # ("How long is left on the Prusa, okay?": machines.time_left_on)
            continue
        # (what it takes to understand the rest isn't left: "When I'm done, update yourself.", "The timer thing won't compile, what's the message?")
        # (nor is it, if the rest of its sentence makes none without it: "Sweet woodruff, what's the Latin name for it? Then a one minute timer.")
        if all_of is None or any([c.kind for c in all_of(text[:cut] + text[at:] if at < len(text) else text[:cut].rstrip(" ,")) if c.kind != "not_done"] == [c.kind for c in done if c.kind != "not_done"]
                                 for cut in dict.fromkeys((start, started)) if cut == start or question and mark):
            return True
    return False


_AN_ORDER = re.compile(rf"(?:{_DRESSED.pattern})?(?:set|start|make|put|cancel|stop|delete|remove|clear|turn|switch|remind|tell|show|give|note|write|log|record|add|cross|check|remember|forget|"
                       r"volume|pause|resume|print|run|restart|freeze|read|look|search|find|what|how|when|where|who|which|is|are|do|does|did|will|can)\b", re.I)
