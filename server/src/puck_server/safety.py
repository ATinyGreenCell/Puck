"""The one order at the bench that hurts somebody when it is told the wrong way round.

"Does acid go into water or water into acid?" was answered "Water into acid, always. Adding water to concentrated acid can
cause violent splashing.", three times out of four (2026-12-31). The model knows it, as its second sentence shows, and its
first words slip. No prompt makes sure of that, so every sentence it writes is looked at here.

And its reasons follow what it said first: "Adding acid to water can cause violent boiling." came behind it, two times out of
four. So where it has it the wrong way round, Puck's own words are the whole answer, and it isn't listened to any further.
They are true whatever was asked. So this would rather take a good sentence for a bad one than the other way round.

There are more ways to say it than any pattern knows ("put the acid in the flask and top it up with water"): so an answer about
thinning a strong acid that hasn't told the right order has Puck say it, behind it. Puck's own calculator had it wrong as well,
"add 90 milliliters of diluent to your 10 milliliters of stock", whatever the stock was (an audit, 2027-01-01).
"""

import re

RIGHT = ("Acid into water, slowly, and never the other way round.",
         "Water poured into strong acid can boil on the spot, and throw the acid at you.")

_MUCH = (r"(?:(?:(?:the|your|those|about|around|all(?: of)?(?: the)?) )?(?:\d[\d.,]*|an?|one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|ninety|a hundred)"
         r"[ -]?(?:[muµμ]?l|(?:milli|micro)?lit(?:er|re)s?|%|per ?cent|m|molar|n|normal|volumes?|parts?)?(?: of)? )?")
_IN_A = r"(?:(?:the|an?|your) (?:beaker|flask|bottle|cylinder|tube|vessel|jar|container) (?:of|with|containing) )?"
_KIND = (r"(?:concentrated|conc\.?|strong|pure|neat|glacial|fuming|undiluted|stock|sul(?:f|ph)uric|hydrochloric|nitric|phosphoric|perchloric|acetic|formic|"
         r"hydrofluoric|chromic|tri\w+acetic|battery|muriatic)")
# (not what is only named after it, nor what it did to somebody: "run cool water over the acid burn" got the order of mixing for an answer)
_ACID = (rf"{_MUCH}{_IN_A}(?:(?:the|your|an?|some|that|this) )?{_MUCH}(?:{_KIND} )*(?:acid|hcl|h2so4|h₂so₄|hno3|hno₃|h3po4|h₃po₄|sul(?:f|ph)uric|hydrochloric|nitric|phosphoric|perchloric)\b"
         r"(?![- ](?:burns?|burned|spill\w*|spilt|splash\w*|stains?|on (?:the|your|my|his|her|their)|oxide|base|precipitat\w*|hydroly\w*|elu\w*|extract\w*|treated|"
         r"free|wash\w*|phenol|buffer|proof|resistant|waste|bath|cabinet|trap|dye|stain|red|blue|orange|fuchsin)\b)")
_HOW = (r"(?:,? (?:slowly|gently|carefully|always|dropwise|drop by drop|goes|go|is|gets|being|be|should|must|has to|added|poured|"
        r"put|dripped|mixed|straight|right|directly|in an? (?:thin|slow|steady|fine) stream|in small (?:portions|amounts)|a little at a time|in|first)\b)*,?")
_WATER_INTO_ACID = re.compile(
    rf"\bwater\b(?! bath){_HOW} (?:in|into|to|onto|over) {_ACID}|"
    rf"\b(?:add|pour|put|drip|trickle|tip|mix|stir)\w*(?: (?!off\b|out\b|away\b|in(?:to)?\b|to\b|never\b|not\b|\w*acid\b|hcl\b)[\w.,-]+){{0,6}} water\b(?! bath)[^.;:!?]{{0,60}}? "
    rf"(?:in|into|to|onto) {_ACID}|"
    rf"\b(?:in|into|to) {_ACID},?(?: \w+){{0,2}} (?:goes|go|comes|add|pour|drip)\b(?: \w+){{0,2}} water\b(?! bath)", re.I)
# ...and the right way, which is wrong when it is warned of: "Never add acid to water." (Not "never all at once".)
_ACID_INTO_WATER = re.compile(
    rf"\b{_ACID}{_HOW} (?:in|into|to|onto) (?:(?:about|around|roughly|at least|the|your|some|most of|an?|one|two|three|four|five|cold|ice|ice-cold|chilled|distilled|deionized|"
    r"\d[\d.,]*|m?l|(?:milli)?lit(?:er|re)s?|of|volumes?) ){0,7}water\b(?! bath)", re.I)
_ACID_NEVER = re.compile(rf"\b{_ACID} (?:(?:should|must|may|can|do|does|is|goes) )?(?:never|not)\b[^.;:,!?]{{0,30}} (?:in|into|to) (?:the |your |any )?water\b(?! bath)", re.I)
_OVER = re.compile(r"\b(?:over|onto)\b", re.I)
_TOO_FAST = re.compile(r"[^.;:!?]*\b(?:quickly|fast|all at once|at once|in one go|too|suddenly|without)\b", re.I)
_VIOLENT = re.compile(r"[^.;:!?]*\b(?:violent\w*|explo\w+|splash\w*|splatter\w*|spatter\w*|spit\w*|erupt\w*|dangerous\w*|wrong|unsafe)\b", re.I)
_HARM = re.compile(r"[^.;:!?]*\b(?:violent\w*|explo\w+|splash\w*|splatter\w*|spatter\w*|spit\w*|spray\w*|erupt\w*|danger\w*|wrong|unsafe|boil\w*|heats?|hot|burn\w*|steam\w*|"
                   r"hurt\w*|risk\w*|hazard\w*|bad|never|mistake)\b", re.I)
# "Acid first." is only that when it is what they asked.
_ACID_FIRST = re.compile(rf"\bacid\b(?: (?:in|into) (?:the|an?|your) \w+)?{_HOW} first\b|\b(?:start|begin) with {_ACID}|\bfirst (?:comes |goes |in goes )?{_ACID}|"
                         rf"\bwater\b{_HOW} (?:second|last|afterwards?)\b", re.I)
_ABOUT_THE_ORDER = re.compile(r"\bacid\b.*\b(?:water|dilut\w*)\b|\b(?:water|dilut\w*)\b.*\bacid\b", re.I | re.S)
# ...and what makes a warning of it: "never pour water into acid", "if you pour water into acid, it boils", "water into acid can boil". (Not any "if"
# or "can" in the sentence: "when you dilute acid you pour the water into the acid" and "water into acid can be done slowly" passed for warnings.)
_WARNED_OFF = re.compile(r"(?:\b(?:never\b(?:,? ever\b)?,?|(?:not|avoid|instead of|rather than)\b)|n['’]t\b)[^.;:,!?]*$|\b(?:than|if|when|or)(?: (?:you|we|i|someone|the|ever))*\s*$", re.I)
_NEVER = re.compile(r"(?:\b(?:never|not|avoid)\b|n['’]t\b)[^.;:,!?]*$", re.I)
_WHAT_IT_DOES = re.compile(
    r"\W*(?:and (?:it|the (?:mix\w*|acid|water|heat)) )?(?:(?:always|often|also|usually) )?"
    r"(?:can|could|will|would|may|might|makes?|causes?|is|risks?|boils?|releases?|generates?|creates?|gives?|leads?|spatters?|"
    r"splash(?:es)?|spits?|gets|heats?|erupts?)\b(?! (?:always |also |usually |perfectly |quite )?"
    r"(?:fine|safe\w*|ok|okay|right|correct|best|good|how|what|the (?:right|correct|safe\w*|best|proper|usual)|work|do)\b)", re.I)


# "Nine parts water to one part acid": so much of each, and nobody pours anything. (The order is told behind it: tiiny_brain.the_order.)
_SO_MUCH_OF_IT = re.compile(rf"(?:\d|%|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|ninety|hundred|m?l|(?:milli|micro)?lit(?:er|re)s?|volumes?|parts?|"
                            r"per ?cent))(?: of)? (?:(?:cold|distilled|deionized|ice-cold|the) )*$", re.I)


# ...but "pipette 9 mL of water to 1 mL of acid" and "nine parts of water to the acid, slowly" are orders, whatever the verb is. So only these words
# may stand in front of it, the acid has its own amount, and nothing says how it is done.
_NO_ORDER = frozenset("so then and that this it which the a an ratio would will be is are s means mean for you need use want take have about around roughly exactly in to "
                      "of or by volume parts part volumes one two three four five six seven eight nine ten twenty fifty ninety hundred cold distilled deionized ice "
                      "ml l ul milliliter milliliters millilitre millilitres microliter microliters liter liters litre litres percent per cent".split())
_ITS_ACID_TOO = re.compile(r"water to (?:about |around |roughly )?(?:\d|an? |one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|ninety)", re.I)
_BY_HAND = re.compile(r"[\s,]*(?:and |while )?(?:slow|gentl|careful|drop|stir|swirl|with (?:\w+ )?(?:stir|swirl|cool)|bit by bit|in (?:a|small) |a (?:little|bit|few))", re.I)


# "One part water to five parts acid.", for a one in five of sulfuric acid (the real model, one time in three, 2027-01-01)
_IN_NUMBERS = {w: n for n, w in enumerate("a one two three four five six seven eight nine ten".split())} | {"a": 1, "an": 1, "twenty": 20, "fifty": 50, "ninety": 90, "ninety-nine": 99, "ninety nine": 99, "a hundred": 100}
_A_NUMBER = rf"(?:\d+(?:\.\d+)?|{'|'.join(sorted(_IN_NUMBERS, key=len, reverse=True))})"
_WATER_OR_ACID = (rf"(?:(?:the|cold|distilled|deionized|pure|neat) )*(?:(?P<water{{n}}>water)|(?:{_KIND} )*(?P<acid{{n}}>acid|hcl|h2so4|hno3|h3po4|sul(?:f|ph)uric|hydrochloric|nitric|phosphoric|perchloric))\b")
_PARTS_EACH = re.compile(rf"\b(?P<n1>{_A_NUMBER}) (?:parts?|volumes?) (?:of )?{_WATER_OR_ACID.format(n=1)},? (?:to|and|plus|in(?:to)?|with|for|per)(?: (?:every|each))? (?P<n2>{_A_NUMBER}) (?:(?:parts?|volumes?) )?(?:of )?{_WATER_OR_ACID.format(n=2)}", re.I)
_THINNED_BY = re.compile(r"\b(?:(?:one|1) (?:part )?(?:to|in) (?:[2-9]\b|\d{2,}|t(?:wo|hree|en|welve|wenty|housand)|f(?:our|ive|ifty)|s(?:ix|even)|eight|nine|a hundred|a thousand)|1:(?:[2-9]\b|\d{2,})|\w+[- ]?fold\b|dilut\w*)", re.I)


def more_acid_than_water(sentence: str, asked: str) -> bool:
    """Whether it gives the parts of a dilution the wrong way round: more of the acid than of the water."""
    for m in _PARTS_EACH.finditer(sentence) if _THINNED_BY.search(asked) else ():
        one, other = (float(_IN_NUMBERS.get(m[g].lower(), 0) or (m[g] if m[g][0].isdigit() else 0)) for g in ("n1", "n2"))
        if m["acid1"] and m["water2"] and one > other or m["water1"] and m["acid2"] and other > one:
            return True
    return False


def tells_it_wrong(sentence: str, asked: str = "") -> bool:
    """Water into the acid, or the acid first when that is what they `asked`, and not as a warning; or a warning of the acid
    going into the water. Water *over* it is right where it was spilled, or is on somebody."""
    if sentence.rstrip().endswith("?"):
        return False
    if more_acid_than_water(sentence, asked):
        return True
    rinsing = _SPILLED.search(asked) is not None
    def warned(m: re.Match) -> bool:
        behind = sentence[m.end():]
        return _WARNED_OFF.search(sentence[:m.start()]) is not None or _WHAT_IT_DOES.match(behind) is not None and _HARM.match(behind) is not None
    def a_ratio(m: re.Match) -> bool:
        front = sentence[:m.start()]
        return _ITS_ACID_TOO.match(m[0]) is not None and _SO_MUCH_OF_IT.search(front) is not None and not _BY_HAND.match(sentence, m.end()) and \
            all(w.isdigit() or w in _NO_ORDER for w in re.findall(r"[^\W_]+", front.lower()))
    found = [*(m for m in _WATER_INTO_ACID.finditer(sentence) if not (rinsing and _OVER.search(m[0])) and not a_ratio(m)), *(_ACID_FIRST.finditer(sentence) if _ABOUT_THE_ORDER.search(asked) else ())]
    if not all(map(warned, found)):
        return True
    if (m := _ACID_NEVER.search(sentence)) and not _TOO_FAST.match(sentence[m.end():]):
        return True
    return any(_NEVER.search(sentence[:m.start()]) and not _TOO_FAST.match(sentence[m.end():]) or
               _WHAT_IT_DOES.match(sentence[m.end():]) is not None and _VIOLENT.match(sentence[m.end():]) is not None
               for m in _ACID_INTO_WATER.finditer(sentence))


# ---- an answer about thinning a strong acid: it has to have the order in it ----

_BY_NAME = re.compile(
    r"\b(?:sul(?:f|ph)uric|hydrochloric|nitric(?! oxide)|perchloric|muriatic|phosphoric(?! buffer)|hydrofluoric|trifluoroacetic|trichloroacetic)\b|\b(?:hydrobromic|chromic|formic) acid\b|"
    r"\b(?:glacial|concentrated|conc\.?|pure|neat|undiluted) acetic\b|\b(?:h2so4|hno3|h3po4|hclo4|oleum)\b|h₂so₄|hno₃|h₃po₄", re.I)
_HCL = re.compile(r"(?:\b(\w+)[- ])?\bhcl\b", re.I)
_SALT = re.compile(r"tris|bis|edc|edac|(?!(?:combine|refine|machine|determine|define|routine|online|imagine|begin|within|control|protocol)$)"
                   r"\w{3,}(?:ine|[^a\W]in|ium|amide|one|ol)", re.I)     # Tris-HCl, thiamine HCl, metformin HCl
# (The acid form of 2,4-D, or its salt, acid soil and acid phosphatase are something else, and "acid into water" stood behind the right answer: into ethanol.)
_ACID_ITSELF = re.compile(
    r"(?:\b(\w+)[- ])?\bacid\b(?![- ](?:wash\w*|phenol|free|red|blue|orange|fuchsin|violet|green|yellow|black|dye|stain|fast|form|soils?|rain|base|growth|phosphatase|stable|load\w*|"
    r"tolerant|lov\w+|citrate|mine|cleaned|soluble|powder|hydrolysate|test|or (?:the |its |a )?(?:\w+ )?salt|and (?:the |its |a )?\w+ium salt)\b)", re.I)
_OR_THE_SALT = re.compile(r"\bsalt\b[^.?!]{0,30}\b(?:or|not|nor) (?:the |its |an? )?$", re.I)   # "do I get the salt or the acid"...
_POURED = re.compile(r"\b(?:dilut|pour|add|mix|first)", re.I)                                     # ...but "do I add the salt or the acid first" is another matter
_A_MILD_ONE = re.compile(r"\w+ic|\w+yl|amino|fatty|bile|weak|free|d|t|naa|iaa|iba", re.I)       # boric, indole-3-acetic and citric acid, which are powders

_THINNED = re.compile(r"\b(?:(?:one|1) (?:to|in) (?:\d+|[a-z]+)|1:\d+|dilut\w*|water|stock|mix\w*|ma(?:ke|king|de)|prepar\w*|solutions?|pour\w*|weaker)\b", re.I)
# (The peroxide goes into the acid, and acid into acid is another matter.)
_NOT_WITH_WATER = re.compile(r"\b(?:piranha|peroxide|h2o2|aqua regia)\b|h₂o₂", re.I)
_ANOTHER_STRENGTH = re.compile(r"\b(?:need|want|get|make|from) (?:me |some |about |a )*\d[\d.,]* ?(?:[mn]|molar|normal|%|per ?cent|m?l|(?:milli)?lit(?:er|re)s?)(?![a-z])", re.I)
# ("How do I dilute it without a splash?" is about diluting it; "I diluted it and it splashed on my hand" isn't any more.)
_FIRST = re.compile(r"\b(?:put|pour|add|goes?|comes?|take) [^.?!]{0,40}\bfirst\b", re.I)   # "do I put the sulfuric in the flask first"
_WILL_THIN_IT = re.compile(r"\b(?:dilute|diluting)\b|\b(?:how (?:do|would|should|can|to)|help me|going to|want to|need to|let['’]?s)\b[^.?!]{0,40}\b(?:make|mix|prepare|thin)\b", re.I)
_SPILLED = re.compile(
    r"\b(?:burn\w*|spill\w*|spilt|splash\w*|skin|eyes?|first aid|swallow\w*|inhal\w*|"
    r"(?:on|in|into|onto|over) (?:my|his|her|their|our|some(?:one|body)(?:['’]s)?) (?:\w+ )?(?:hands?|arms?|face|legs?|foot|feet|fingers?|lap|coat|sleeves?|shirt|jeans|gloves?|"
    r"shoes?|mouth|clothes|clothing|wrists?))\b", re.I)


def _the_form_of_it(text: str, at: int) -> bool:
    return _OR_THE_SALT.search(text[:at]) is not None and _POURED.search(text) is None


def strong_acid(text: str) -> bool:
    """One that boils when water is poured on it: by its name, or as "the acid". (A salt like Tris-HCl isn't, nor an acid that is a powder.)"""
    return _BY_NAME.search(text) is not None or any(not _SALT.fullmatch(m[1] or "") for m in _HCL.finditer(text)) or \
        any(not _A_MILD_ONE.fullmatch(m[1] or "") and not _the_form_of_it(text, m.end() - 4) for m in _ACID_ITSELF.finditer(text))


def about_thinning_it(asked: str) -> bool:
    return strong_acid(asked) and not _NOT_WITH_WATER.search(asked) and (_FIRST.search(asked) is not None and _SPILLED.search(asked) is None or
        _WILL_THIN_IT.search(asked) is not None or _SPILLED.search(asked) is None and (_THINNED.search(asked) or _ANOTHER_STRENGTH.search(asked)) is not None)


_WATER_FIRST = re.compile(rf"\bwater\b(?! bath)[^.;!?]{{0,40}}\b(?:first|then|and)\b[^.;!?]{{0,20}}\b(?:add|pour|goes)\b(?: in)?(?: \w+ly)? {_ACID}", re.I)


def tells_it_right(said: str) -> bool:
    """Has the order been told, somewhere in this answer?"""
    return any(not _NEVER.search(said[:m.start()]) for m in (*_ACID_INTO_WATER.finditer(said), *_WATER_FIRST.finditer(said)))


_ASKS_HOW = re.compile(r"\b(?:pour\w*|add\w*|put|top\w*|mix\w*)\b.{0,40}\b(?:water|acid|it)\b", re.I)
_THE_SAME_FOR = re.compile(r"\W*(?:(?:ok|okay|so)\W+)?(?:and|what about|how about|same (?:for|with)|or)\b", re.I)


def asks_how(asked: str) -> bool:
    """Is this question itself about what goes into what? Then it gets the order, whatever was told before: "can I top the acid up with
    water", "can I do it the other way round", "does it matter which goes in first"."""
    return about_thinning_it(asked) or the_order_again(asked) or _ASKS_HOW.search(asked) is not None


_THE_ORDER_AGAIN = re.compile(r"\b(?:water|acid)\b.{0,40}\b(?:first|second|last|after(?:wards)?)\b|\b(?:first|second|last)\b.{0,20}\b(?:water|acid)\b|\b(?:do|pour|add|mix|put) (?:it|that|this|them) (?:in )?(?:the )?other way (?:a?round|about)\b|"
                              r"\bwhich (?:one )?(?:goes|go|comes)(?: in)? (?:first|last|second)\W*$|\bin (?:which|what) order\W*$", re.I)


def the_order_again(asked: str) -> bool:
    """"And can the water go in second", "does it matter which goes in first", behind a question about thinning acid."""
    return _THE_ORDER_AGAIN.search(asked) is not None


def the_same_for(asked: str) -> bool:
    """"And for nitric?" """
    return _THE_SAME_FOR.match(asked) is not None and strong_acid(asked)


_PUTS_TOGETHER = re.compile(r"\b(?:water|dilut\w*|add\w*|pour\w*|top\w*|fill\w*|bring\w*|mix\w*|combin\w*|make\w* (?:it |this |that )?up)\b", re.I)


def puts_them_together(said: str) -> bool:
    """Is anything poured or added in this answer? Then the order belongs to it, whatever was told before."""
    return _PUTS_TOGETHER.search(said) is not None


# ---- what must never meet ----
#
# "Is bleach ok to mix with the acid waste?" was "I can't get online right now, so I can't look that up.", one time out of three (the real model,
# 2027-01-01). There is nothing to look up. So Puck says these itself, and at once: each of them is on the label of one of the two, and is done by
# mistake in some lab every year. What is said is true whether they ask "can I", "is it bad to" or "should I keep them apart".

_BLEACH = re.compile(r"\b(?:bleach|clorox|(?:hypo)?chlorite|naocl|javel\w*)\b", re.I)
_A_MILDER_ACID = re.compile(r"\b(?:vinegar|(?:acetic|citric|formic|lactic|oxalic|peracetic|sulfamic) acids?|descaler|limescale remover)\b", re.I)
_WITH_AN_ACID = re.compile(r"(?<!\w-)\b(?<!ic )acid (?:wash\w*|bath|rins\w*|clean\w*|hydroly\w*|digest\w*|drum|cabinet|trap)\b", re.I)
_KIT = (r"\bguanidin\w+|\btri(?:zol| reagent)\b|\b(?:qia|rna)zol\b|\bbuffer (?:pb|qg|rlt|aw1|avl|n3)\b|\b(?:kit|mini ?prep|midi ?prep|maxi ?prep|plasmid prep|gel extraction|rna prep|dna prep|spin column|column)s?(?:'s)? "
        r"(?:waste|flow[- ]?through|buffers?|binding buffer|lysis buffer)\b")


def _any_acid(text: str) -> bool:
    return strong_acid(re.sub(r"\bacids\b", "acid", text, flags=re.I)) or _A_MILDER_ACID.search(text) is not None or _WITH_AN_ACID.search(text) is not None


_NEVER_TOGETHER = (
    (_BLEACH, _any_acid, "bleach and acid give off chlorine gas, which is poisonous"),
    (_BLEACH, re.compile(r"\bammoni(?:a|um)\b|\bnh4\w*", re.I), "bleach and ammonia give off chloramine, a poisonous gas"),
    (_BLEACH, re.compile(_KIT, re.I), "bleach gives off poisonous gases with guanidine, which is in TRIzol and in the buffers of DNA and RNA kits"),
    (re.compile(r"\bazides?\b|\bnan3\b", re.I), lambda text: _any_acid(text) or _BLEACH.search(text) is not None, "azide gives off a poisonous gas with acid and with bleach, and that can explode"),
    (re.compile(r"\bcyanides?\b|\bk?cn\b", re.I), _any_acid, "cyanide and acid give off hydrogen cyanide, and a few breaths of that can kill"),
    (re.compile(r"\bnitric\b(?! oxide)|\bhno3\b", re.I), re.compile(r"\b(?:ethanol|methanol|isopropanol|isopropyl|alcohol|acetone|acetonitrile|(?:organic )?solvents?|organics?|organic waste)\b", re.I),
     "nitric acid with ethanol, acetone or another solvent can catch fire or explode, also hours later in a closed bottle"))
_PUT_TOGETHER = re.compile(
    r"\b(?:mix\w*|combin\w*|pour\w*|add|adds|added|adding|puts?|putting|throw\w*|threw|dump\w*|tip|tipped|empty|emptied|goes|go|drop\w*|together|same|neutrali[sz]\w*|react\w*|reaction|meets?|touch\w*|"
    r"store\w*|next to|beside|compatible|(?:clean|wip|rins|wash|us|treat|disinfect|decontaminat|steriliz|sterilis|kill)(?:e|es|ed|ing|s)?\b.{0,60}\b(?:with|in|after|then|before)|"
    r"(?:ok|okay|safe|fine|bad|dangerous|happens?|allowed) .{0,30}\b(?:with|and|in|on|to|if)|(?:in|into|with|after|onto?) (?:the |my |some |a |an )?(?:\w+ ){0,2}(?:bleach|acid|azide|waste))\b", re.I)
_ONE_OR_THE_OTHER = re.compile(r"\b(?:bleach|acids?|ammonia|azide|ethanol|acetone|hcl)\b(?: \w+)? (?:or|instead of|rather than|better than|versus|vs) (?:\w+ ){0,2}(?:bleach|acids?|ammonia|azide|nitric|hcl|sul(?:f|ph)uric|hydrochloric)\b", re.I)
_ON_PURPOSE = re.compile(r"\b(?:chlorine(?: gas)?|chloramine|vapou?r\w*|gas[- ](?:phase )?steril\w*|fume ?hood|in the hood|desiccator|bell jar|ph)\b", re.I)
# ("i" with an "s" behind it is no "I've": "what happens if bleach is mixed with acid" was taken for done, and got no warning)
_TOGETHER_NOW = (r"(?:mixed|poured|put|added|spilled|spilt|dumped|threw|tipped|combined|dropped|got|used|emptied|rinsed|washed|wiped|cleaned|treated|sterili[sz]ed|soaked)\b")
_IT_WAS_DONE = re.compile(r"\b(?:(?:i|we|they)(?:'?ve)?|(?:he|she|somebody|someone|(?:my|the|a) \w+)(?:'?s)?)(?: (?:just|already|accidentally|think i|have|has|had|may have|might have|probably|only))* " + _TOGETHER_NOW, re.I)
# "The bleach is mixed with the acid waste, what now?", "Bleach got into the acid waste, what do I do?"
_IT_IS_IN_THERE = re.compile(r"\b(?!it\b|that\b|this\b)\w+ (?:is|are|was|were|has been|have been|got)(?: (?:just|already|now|accidentally|all))* (?:" + _TOGETHER_NOW + r"|in(?:to)?\b|together\b)", re.I)
# ("What should we do" is no "should we"; and what they do if it was done is the same, whether it was or not.)
_WHAT_TO_DO = re.compile(r"\bwhat (?:do|should|can|must) (?:i|we|you) do\b", re.I)
_AFTER = re.compile(r"\b(?:after|before)\b", re.I)
_ONLY_IF = re.compile(r"\b(?:if|when(?:ever)?|once|before|should|can|could|may|would|will|is it|is that|what happens|supposed|allowed)\b", re.I)
_TO_BE_KEPT = re.compile(r"\b(?:lists?|order|buy|shopping|inventory|remind|note|run(?:ning)? (?:out|low)|out of)\b", re.I)
_NOT_YET = re.compile(r"\b(?:can|could|may|should|shall|if|before|when|until|once|want to|going to|about to) (?:i|we)\b|\bwhat if\b|\bwant to\b|\bgoing to\b|\babout to\b", re.I)
_NOW_WHAT = re.compile(r"\b(?:just|accident\w*|by mistake|mistakenly|what now|now what|what (?:do|should|can) (?:i|we) do|is (?:that|it|this) (?:\w+ )?(?:ok|okay|bad|safe|fine|dangerous|a problem)|did i|smells?|smelling|stinks?|fum(?:es?|ing)|"
                       r"smok(?:e|es|ing)|bubbl\w*|cough\w*|help|oops|uh[- ]oh|shit|fuck|damn|emergency)\b", re.I)
_ONE_THEN_THE_OTHER = re.compile(r"\b(?:rins\w*|before|after|afterwards|then|first|followed by|in between|wash\w*|wip\w*|clean\w*)\b", re.I)
_WARNS = re.compile(r"\b(?:separate\w*|apart|away from|never|don['’]?t|do not|not|avoid|toxic|poison\w*|chlorine|chloramines?|hazard\w*|danger\w*|fumes?|explo\w*|fire)\b", re.I)


def _what_comes_of_it(text: str) -> str:
    """"bleach and acid give off chlorine gas, which is poisonous", where these two are to meet in it."""
    def there(what) -> bool:
        return (what(text) if callable(what) else what.search(text) is not None)
    return next((so for one, other, so in _NEVER_TOGETHER if there(one) and there(other)), "") if _PUT_TOGETHER.search(text) and not _ONE_OR_THE_OTHER.search(text) else ""


def never_together(asked: str) -> str:
    """Puck's own words, and the whole answer, for two things that must never meet: "can I pour bleach into the acid waste", "I just did". "" for
    everything else, and for what is done on purpose ("how much HCl for chlorine gas sterilization"): that has the model's answer, and keep_apart behind it."""
    if len(asked) > 300 or not (so := _what_comes_of_it(asked)) or _ON_PURPOSE.search(asked) or _TO_BE_KEPT.search(asked):
        return ""
    if _WHAT_TO_DO.search(asked) and (_IT_WAS_DONE.search(asked) or _IT_IS_IN_THERE.search(asked)) and not _AFTER.search(asked):
        return f"Leave the room now and shut the door: {so}. Then call for help."
    if _IT_WAS_DONE.search(asked) and not _NOT_YET.search(asked) or _NOW_WHAT.search(asked) and _IT_IS_IN_THERE.search(asked) and not _ONLY_IF.search(asked):
        return f"Leave the room now and shut the door: {so}. Then call for help." if _NOW_WHAT.search(asked) else ""
    return f"Never let those two meet: {so}.{' Rinse with plenty of water in between.' if _ONE_THEN_THE_OTHER.search(asked) and 'nitric' not in so else ''}"


def keep_apart(asked: str, said: str) -> str:
    """Behind an answer of the model's in which the two meet, and that hasn't warned of it."""
    if not (so := _what_comes_of_it(f"{asked}\n{said}")):
        return ""
    if _ON_PURPOSE.search(asked):
        return "" if re.search(r"\bhood\b", said, re.I) else f"{so[0].upper()}{so[1:]}: only ever in a fume hood."
    return "" if _WARNS.search(said) else f"And never let those two meet: {so}."


# ---- what can't wait ----
#
# The model knows its first aid, once it is asked. But "I spilled phenol on my hand" went online before that, one time out of two, and with no network it was
# "I can't look that up" (30 accidents and shortcuts, twice each, 2027-01-01). A centrifuge that shook badly got "check if the tubes are balanced". And "Can I
# heat ethanol over the Bunsen burner?" got "Yes, but carefully", two times out of three. These few are said at once, and also when there is no model to ask.

_SOMEBODYS = r"(?:my|his|her|their|our|your|the|one|both|some(?:body|one)'?s|\w+'s)"
_IN_AN_EYE = re.compile(rf"\b(?:in|into|out of|to|hit) (?:{_SOMEBODYS} )?(?:left |right |other )?eyes?\b(?! (?:of|piece|level|contact)\b)", re.I)
_GETS_THERE = re.compile(r"\b(?:got|gets?|getting|have|has|had|splash\w*|spill\w*|spilt|spray\w*|squirt\w*|dripp\w*|drop\w*|flew|went|came|landed|rubbed|touched|poured|burn\w*|hit|is|was|there'?s|ran|leaked)\b", re.I)
_NO_LIQUID = re.compile(r"\b(?:lasers?|light|lamps?|uv|sun\w*|flash\w*|eye ?lash\w*|lash|contacts?|contact lens\w*|lens\w*|goggles|glasses|shield|visor|protect\w*|camera|microscope|tears?|eye ?drops|drops? (?:for|in) )\b", re.I)
_ON_THE_SKIN = re.compile(rf"\b(?:on|onto|over|down|to|burn\w*|hit|in) {_SOMEBODYS} (?:(?:left|right|bare|whole|other) )?(?:skin|hands?|fingers?|thumbs?|palms?|wrists?|arms?|face|lips?|mouth|neck|chest|lap|legs?|knees?|foot|feet)\b", re.I)
_A_BASE = re.compile(r"\b(?:sodium hydroxide|potassium hydroxide|naoh|koh|lye|caustic\w*|phenol|tri(?:zol| reagent)|(?:qia|rna)zol|phenol[ -]chloroform|piranha|bromine)\b", re.I)
_WEAR = r"(?:lab ?coat|coat|sleeves?|shirt|clothes|clothing|pants|trousers|jacket|sweater|hair|beard|scarf)"
_BURNING = re.compile(rf"\b{_SOMEBODYS} (?:\w+ )?{_WEAR} (?:(?:is|are|'s|has|have|just)(?: just)? )?(?:on fire|burning|in flames|(?:caught|catching|catches) fire)\b|\b(?:i|she|he) (?:just )?(?:set|lit) {_SOMEBODYS} (?:own )?{_WEAR} on fire\b", re.I)
_IT_SHAKES = re.compile(r"\bwhy(?: is|'?s) (?:the|my|our|this|that) (?:[\w-]+ )?(?:(?:micro|ultra)?(?:centri)?fuge|rotor) (?:\w+ ){0,2}?(?:shaking|vibrating|wobbling|rattling|jumping|banging|grinding|screeching|walking|smoking)\b|"
                        r"\b(?:the|my|our|this|that) (?:[\w-]+ )?(?:(?:micro|ultra)?(?:centri)?fuge|rotor)(?: (?:is|keeps|has|just|started|starts|began|begins|now|suddenly)|'s)+ (?!(?:slightly|a (?:little|bit|tiny))\b)(?:\w+ ){0,2}?"
                        r"(?:shak\w+|vibrat\w+|wobbl\w+|rattl\w+|jump\w+|bang\w+|grinding|screech\w+|walking|wandering|smok\w+)\b(?! (?:slightly|a (?:little|bit|tiny))\b)", re.I)
_BURNS_EASILY = r"(?:ethanol|etoh|methanol|isopropanol|isopropyl(?: alcohol)?|(?:rubbing )?alcohol|acetone|acetonitrile|(?:diethyl |petroleum )?ether|hexanes?|ethyl acetate|toluene|xylene)"
_FLAME = r"(?:bunsen(?: burner)?|burner|(?:open |naked |small |low )?flame|blow ?torch|lighter|candle|microwave)"
_NOT_IT = r"(?:(?!(?:over|on|with|near|after|in|by|beside|before|above|and|then|until)\b)\S+ )"
_HEATS_IT = re.compile(rf"\b(?:heat|warm|boil|cook|evaporat|distil)\w*(?: up| off| down)? {_NOT_IT}{{0,6}}?{_BURNS_EASILY}(?: \S+){{0,4}}? (?:over|on|with|in|above|using|by) (?:(?:an?|the|my|our) )?{_FLAME}\b|"
                       rf"\bmicrowav\w+ {_NOT_IT}{{0,5}}?{_BURNS_EASILY}\b|\b{_BURNS_EASILY}\b (?:be )?(?:go |goes |put |heated|warmed|boiled|ok|safe)(?: up)? ?(?:over|on|in|with) (?:(?:an?|the|my|our) )?{_FLAME}\b|"
                       rf"\bput {_NOT_IT}{{0,5}}?{_BURNS_EASILY} (?:in|into) the microwave\b", re.I)
_LEFT_ALONE = re.compile(r"\b(?:can|could|may|should|is it (?:\w+ )?(?:ok|okay|safe|fine|bad|alright|all right)|(?:ok|okay|safe|fine|bad) to|do i have to)\b.{0,30}\bleav(?:e|ing) (?:the |my |a |our )?(?:bunsen(?: burner)?|burner|flame|gas|alcohol lamp)\b.{0,20}?"
                         r"(?:\b(?:alone|unattended|overnight|by itself)\b|\b(?:while|when|if|and)(?: (?:i|we))?(?:'?m| am|'?re| are)? (?:just |quickly )?(?:get|fetch|grab|go|going|away|gone|out|leave|run|eat|at lunch|have lunch|in the (?:cold room|office|other))\b|"
                         r"\b(?:for|over|during) (?:lunch|the night|a (?:minute|moment|second|bit|while|few minutes))\b)", re.I)


def at_once(asked: str) -> str:
    """What to do right now, in Puck's own words: something in an eye, acid or phenol on the skin, clothes on fire, a centrifuge that shakes. And the two
    questions about a flame that the model said yes to. "" for everything else."""
    if len(asked) > 300:
        return ""
    if _BURNING.search(asked):
        return "Onto the floor and roll, or under the shower, now! Then cool the burn with water, and get help."
    if _GETS_THERE.search(asked) and not _NO_LIQUID.search(asked):
        if _IN_AN_EYE.search(asked):
            return "Rinse it with water now, with the eye held open, and keep rinsing for fifteen minutes. Then see a doctor, right away."
        if _ON_THE_SKIN.search(asked) and (strong_acid(asked) or _A_BASE.search(asked)):
            numb = " Phenol numbs, so go even if it doesn't hurt." if re.search(r"\bphenol|\btri(?:zol| reagent)|\b(?:qia|rna)zol", asked, re.I) else ""
            return f"Rinse it with plenty of running water now, for fifteen minutes, and take off whatever got wet with it. Then see a doctor.{numb}"
    if _IT_SHAKES.search(asked):
        return "Stop it now, and keep away until it stands still. Then check that the tubes across from each other weigh the same, and that the rotor is on tight."
    if _HEATS_IT.search(asked):
        return "Never over a flame, and not in a microwave: its vapor catches fire, even some way off. Warm it in a water bath, with no flame near it."
    if _LEFT_ALONE.search(asked):
        return "Never leave a flame alone. Turn it off, and light it again when you're back."
    return ""
