"""Counting, as it comes up between two plates: what percent came up, is that enough, how many after three months of doubling, how many are left.

All of it is arithmetic for a child, and all of it went to the model, which says another number than it worked out now and then, and says it again
when it is asked once more (2027-01-01). Each of these answers only where every number of theirs has its place (figures.left_over).
"""

from __future__ import annotations

import re

from . import everyday, figures, formulas, labcalc, quickparse

# ── what percent of them ──

# (what may become of them: how it is said of those it happened to, and of the others)
_FATES = [(re.compile(rf"\b(?:{yes})\b"), re.compile(rf"\b(?:{no})\b")) for yes, no in (
    (r"c[ao]me up|germinat\w*|sprout\w*|emerged?", r"(?:did ?n[o']?t|did not|never|failed to|not) (?:come up|germinate|sprout|emerge)|ungerminated"),
    (r"surviv\w*|alive|(?:still )?liv(?:e|ed|ing)|made it|pulled through", r"died|dead|die|lost|killed|mortality|death|(?:did ?n[o']?t|did not|never) (?:make it|survive|live)"),
    (r"clean|sterile|uncontaminated|(?:not|never) contaminated", r"(?<!not )(?<!never )contaminat\w*|dirty"),
    (r"root(?:ed|s|ing)?", r"(?:did ?n[o']?t|did not|never|failed to|not) root|unrooted"),
    (r"regenerat\w*", r"(?:did ?n[o']?t|did not|never|failed to|not) regenerate"),
    (r"flower(?:ed|ing)?|bloom(?:ed|ing)?", r"(?:did ?n[o']?t|did not|never|not) (?:flower|bloom)"),
    (r"positive", r"negative"), (r"fertile", r"(?<!in)sterile plants|infertile"),
    (r"worked|successful|success|took", r"failed|failure|(?:did ?n[o']?t|did not|never) (?:work|take)"))]
_THINGS = r"(?: (?!of\b|and\b|but\b|what\b|how\b|which\b)[a-z]+){0,2}"
_OUT_OF = re.compile(rf"(?<![\w.,/-])(?P<part>\d{{1,7}})(?P<its>{_THINGS}) (?:out )?of (?:(?:the|my|our|these|those|all|them) )*(?P<all>\d{{1,7}})\b(?![.,/-]\d)")
_SOWED = re.compile(rf"\b(?:sowed|sown|planted|plated|put (?:out|down|in|up)|started with|started|had|have|there were|transformed|infected|inoculated|explanted|subcultured|potted|transplanted|transferred|counted|tested|screened|picked|made|from|of) "
                    rf"(?:about |my |the )?(?P<all>\d{{1,7}})(?P<its>{_THINGS}),? (?:(?:and|but|of which|so far|now|only|just|then) ?,? ?)*(?P<part>\d{{1,7}})(?: of (?:them|those|these))?(?= [a-z])")
_WHAT_PERCENT = re.compile(r"\bwhat(?:'?s| is| was| are)?(?: (?:the|my|our|that|this|it))*(?: as a| in)? (?:percent(?:age)?|germination rate|survival rate|success rate|rate of \w+|contamination rate|mortality(?: rate)?|death rate|regeneration (?:rate|efficiency)|rooting rate)\b|"
                           r"\bhow (?:many|much) percent\b|\bwhat(?:'?s| is) (?:that|this|it) in percent\b|\bin percent\b|\bas a percentage\b|\bwhat (?:percent|percentage)\b")
_ONLY_ASKS = set("is are was were that this it of them the those these my our have has had got do did does so then what which how many much in as an and me tell would be come to made out we".split())
_AMOUNTS = re.compile(r"\b(?:(?:milli|micro|nano|pico|centi|kilo)?(?:grams?|lit(?:er|re)s?|met(?:er|re)s?|molar|moles?)|units?|minutes?|hours?|days?|weeks?|months?|seconds?|degrees?|dollars?|ml|ul|mg|ug|ng|kg|mm|cm|base ?pairs?|bp|kb|stock|ethanol|glycerol|bleach|x)\b|%|\$|\bpercent (?:more|less|of (?:a|the)|extra|solution)\b")


def _fate(words: str) -> tuple[int, bool] | None:
    """Which of those is meant, and whether it is the good one. None: nothing of the kind, or more than one of them."""
    found = {(n, False) for n, (_, no) in enumerate(_FATES) if no.search(words)}
    for n, (yes, no) in enumerate(_FATES):
        if yes.search(no.sub(" ", words)):
            found.add((n, True))
    return next(iter(found)) if len(found) == 1 else None


def what_percent(text: str) -> str:
    """"95 percent, 38 of the 40.": two of my 40 plants died, what percent survived? "52.1 percent.": I sowed 96 and 50 germinated."""
    t = formulas._plain(text).strip(" .?!")
    asks = [*_WHAT_PERCENT.finditer(t)]
    if len(t) > 160 or not asks or _AMOUNTS.search(t):
        return ""
    found = [m for p in (_OUT_OF, _SOWED) for m in p.finditer(t)]
    if len(found) != 1 or figures.left_over(formulas._taken_out(t, found[0])) or re.search(r"\b(?:how many|then|more|another|each|every|if|than|last|first|second)\b", t.replace("how many percent", "")):
        return ""
    part, all_ = int(found[0]["part"]), int(found[0]["all"])
    if not 0 <= part <= all_ or not all_:
        return ""
    # what is said of those, and what they ask: "what percent survived", or only "what percent is that"
    asked = t[asks[0].start():] if asks[0].start() > found[0].start() else t[:found[0].start()]
    told = t[found[0].end():asks[0].start()] if asks[0].start() > found[0].start() else t[found[0].end():]
    told = f"{told} {found[0]['its']}" if found[0].re is _OUT_OF else told
    so, wanted = _fate(told), _fate(asked)
    if wanted is None:   # ("3 of 40 colonies are blue, what percentage is white": that is the other 37, and no list has every color)
        if set(re.findall(r"[a-z]{2,}", _WHAT_PERCENT.sub(" ", asked))) - _ONLY_ASKS - set(re.findall(r"[a-z]{2,}", f"{told} {found[0]['its']}")):
            return ""
    elif so is None and told.strip(" ,") or so is not None and so[0] != wanted[0]:
        return ""   # ("48 of 60 germinated, what percent survived")
    if wanted is not None and so is not None and so[1] != wanted[1]:
        return f"{labcalc.fmt(100 * (all_ - part) / all_)} percent, {all_ - part:,} of the {all_:,}."
    return f"{labcalc.fmt(100 * part / all_)} percent."


# ── is that enough ──

_ENOUGH = re.compile(r"\benough\b")
_THAT_THEY_HAVE = re.compile(r"(?:\b(?:have|got|has|is|are|with|only|there'?s|there is|there are|if there'?s|will|of)|^)(?: (?:about|only|just|exactly|a|my|the))* $")
_NOT_ONLY_THAT = re.compile(r"\b(?:left|used|already|minus|less|fewer|more|than|lost|gone|another|add(?:ed|ing)?|dilut\w*|stocks?|then|twice|first|second|other|last|days?|weeks?|months?|hours?|minutes?|extra|spare|percent|dead|spilled|or|half)\b|%|\$")


def is_it_enough(text: str) -> str:
    """"No: that takes 450 milliliters, 25 milliliters more than you have.": 18 plates at 25 milliliters, out of 425."""
    t = formulas._plain(quickparse._apart(text)).strip(" .?!")
    if len(t) > 180 or not _ENOUGH.search(t) or re.search(r"\bhow (?:many|much)\b", t) or _NOT_ONLY_THAT.search(t):
        return ""
    liquid = [(q.start, q.end, q.value * labcalc._VOLUME[q.code]) for q in quickparse._quantities(t) if q.family == "vol"]
    heavy = [(m.start(), m.end(), float(m["n"]) * formulas._GRAMS[m["unit"][0]]) for m in formulas._SO_HEAVY.finditer(t)]
    its = liquid or heavy
    if bool(liquid) == bool(heavy) or len(its) != 2:
        return ""
    fits = []
    for (begins, ends, each), (a, b, have) in (its, its[::-1]):
        rest = everyday._blanked(t, (a, b))
        if _THAT_THEY_HAVE.search(t[:a]) and (so := everyday._so_many(rest, begins, ends)) is not None and not figures.left_over(everyday._blanked(rest, *so[3])):
            fits.append((each * so[0], have))
    if len(fits) != 1:
        return ""
    [(need, have)] = fits
    say = (lambda x: labcalc._volume_phrase(x, "L")) if liquid else formulas._so_heavy
    if abs(need - have) <= 1e-6 * need:
        return f"Just enough: it takes all {say(need)}."
    takes = everyday._said_so_much(need, everyday._IN_LITERS) if liquid else say(need)
    return f"Yes, it takes {takes}, so {say(have - need)} are left over." if have > need else f"No, it takes {takes}, {say(need - have)} more than you have."


# ── they double every month ──

_EACH_TIME = re.compile(r"\b(?P<how>double|doubles|doubling|triple|triples|tripling|quadruple|quadruples|quadrupling) (?:in number |themselves )?(?:(?:every|each|per|an?|once an?|once every) (?:(?P<n>\d+(?:\.\d+)?) )?(?P<unit>hour|day|week|month|year|minute)s?|(?P<ly>hourly|daily|weekly|monthly|yearly))\b")
_AFTER = re.compile(r"\b(?:after|in|within|at the end of|over) (?P<n>\d+(?:\.\d+)?) (?P<unit>hour|day|week|month|year|minute)s?\b(?: from now)?")
_TO_BEGIN = re.compile(r"(?<![\w.,/-])(?P<n>\d{1,9}(?:\.\d+)?)(?: (?P<by>thousand|million|billion))?(?: (?P<what>(?!and\b|that\b|which\b|they\b|it\b|percent\b)[a-z]+(?: (?:cells|plants|cultures|plantlets|shoots))?))?\b")
_SECONDS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800}
_MONTHS = {"month": 1, "year": 12}


def they_double(text: str) -> str:
    """"405 shoots.": five of them that triple every month, after four months."""
    t = formulas._plain(text).strip(" .?!")
    each, after = [*_EACH_TIME.finditer(t)], [*_AFTER.finditer(t)]
    if len(t) > 180 or len(each) != 1 or len(after) != 1 or not re.search(r"\bhow many\b", t):
        return ""
    unit = each[0]["unit"] or {"hourly": "hour", "daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}[each[0]["ly"]]
    size = next((s for s in (_SECONDS, _MONTHS) if unit in s and after[0]["unit"] in s), None)
    if size is None or not (every := float(each[0]["n"] or 1) * size[unit]):
        return ""
    rest = formulas._taken_out(t, each[0], after[0])
    first = [*_TO_BEGIN.finditer(rest)]
    times = float(after[0]["n"]) * size[after[0]["unit"]] / every
    if len(first) != 1 or figures.left_over(formulas._taken_out(rest, first[0])) or abs(times - round(times)) > 1e-9 or not 0 < times <= 60 or \
            re.search(r"\b(?:lose|lost|die|dies|minus|throw|sell|remove|take|keep|discard|each|per|until|only)\b", rest):
        return ""
    by = {"d": 2, "t": 3, "q": 4}[each[0]["how"][0]]
    begins = float(first[0]["n"]) * {"thousand": 1e3, "million": 1e6, "billion": 1e9}.get(first[0]["by"] or "", 1)
    n, what = begins * by ** round(times), (first[0]["what"] or "").strip()
    if not 1 <= n < 1e15:
        return ""
    what = f" {what}{'' if what.endswith('s') else 's'}" if re.fullmatch(r"(?:shoot|plant|cell|plantlet|bud|node|explant|culture|jar|plate|tube|colon(?:y|ie)|bacteri|seedling|embryo|[a-z]+ (?:cell|plant|culture|plantlet|shoot))s?", what) and not what.startswith("colony") else ""
    return f"{f'{round(n):,}' if n < 1e6 and n == round(n) else formulas._so_many(n)}{what}."


# ── how many are left ──

_THERE_WERE = re.compile(r"\b(?:had|have|froze|made|started (?:out )?with|start with|got|poured|bought|ordered|prepared|cast|there were|there are|put (?:away|by|up)|stored|sowed|potted|autoclaved|aliquoted) (?:up |out |about |my |the )?(?P<n>\d{1,6})(?P<its> (?!and\b|of\b|used\b|took\b|gave\b)[a-z]+(?: (?!and\b|used\b|took\b|gave\b|threw\b|lost\b|broke\b)[a-z]+)?)?\b")
_WENT = (r"(?:used(?: up)?|took(?: out)?|taken(?: out)?|threw (?:out|away)|thrown (?:out|away)|lost|gave (?:away|out)|given (?:away|out)|broke|dropped|thawed|discarded|tossed|removed|pulled(?: out)?|loaded|died|sold|contaminated|opened|finished|wasted|spilled)")
_GONE = re.compile(rf"\b(?:{_WENT} (?:about |another |only )?(?P<n>\d{{1,6}})|(?:and|then|,|plus) (?:then )?(?:another |later )?(?P<n2>\d{{1,6}})(?: {_WENT})?)(?: (?:of (?:them|those)|more))?(?: (?:{_WENT}))?"
                   r"(?: (?:on |last |this )?(?:mon|tues|wednes|thurs|fri|satur|sun)day| (?:today|yesterday|this morning|last night|this week|last week|earlier|after that|later|just now|already|so far))*\b")
_NOTHING_ELSE = re.compile(r"(?:[ ,]|\b(?:i|we|i've|we've|and|then|so|but|now|have|had|the|my|our|of|them|those|it|out|from|in|for|to|a|gels?|experiments?|transformations?|preps?|pcrs?|assays?|freezer|fridge|box|rack|batch|just|also|well|ok|today|yesterday|colleagues?|students?|friends?)\b)*")
_HOW_MANY_LEFT = re.compile(r"\bhow many(?: of them| (?!of\b|did\b|have\b|are\b|do\b)[a-z]+(?: [a-z]+)?)? (?:(?:are|do i have|have i got|have i|do we have|have we got|should be|should i have|is that|will be|would be)(?: (?:still|now))?(?: (?:left|remaining|there|over|in (?:there|the freezer)))?(?: (?:now|still))?|left|remain)$")


def how_many_left(text: str) -> str:
    """"33 plates.": froze 50, took out 10 and then 7."""
    t = re.sub(r"[.;] ", ", ", formulas._plain(text).strip(" .?!")).replace(",,", ",")
    asks = _HOW_MANY_LEFT.search(t)
    if len(t) > 200 or asks is None or len(re.findall(r"\bhow\b", t)) != 1 or _AMOUNTS.search(t) or \
            re.search(r"\b(?:back|added|add|made \d+ more|got \d+ more|bought \d+ more|each|every|per|both|half|if|or|boxes? of|racks? of|bags? of|packs? of|except|broke even|x|times|than|need|needs|want)\b", t[:asks.start()]):
        return ""
    front = t[:asks.start()]
    first = _THERE_WERE.search(front)
    gone = [*_GONE.finditer(front, first.end())] if first else []
    if not gone or _THERE_WERE.search(front, first.end()) or not _NOTHING_ELSE.fullmatch(formulas._taken_out(front, first, *gone)):
        return ""   # ("used 9 and 11 are empty")
    left = int(first["n"]) - sum(int(m["n"] or m["n2"]) for m in gone)
    what = (first["its"] or "").split()
    return f"{left:,}{' ' + ' '.join(what) if what and what[-1].endswith('s') else ''}." if left >= 0 else ""


# ── how much is left ──

_HOW_MUCH_LEFT = re.compile(r"\bhow much(?: of (?:it|that|them)| (?!is\b|are\b|do\b|will\b|would\b|have\b|should\b|time\b|longer\b)[a-z]+(?: [a-z]+)?)?(?: (?:is|are|do i have|have i got|have i|do we have|have we got|should be|should i have|will be|will i have|would be|would i have|is there)(?: (?:still|now|then))?)? (?:left|remaining|left over)\b"
                            r"(?: (?:over|now|then|in (?:it|there|the (?:bottle|tube|flask|jar|bag|beaker))))*")
_THAT_THEY_HAD = re.compile(r"(?:\b(?:from|out of|of|have|had|got|made|there(?:'?s| is| was| were| are)|with|in|is|was)|^)(?: (?:about|only|just|exactly|an?|1|my|the|full|new))* $")
_THAT_IS_GONE = re.compile(r"\b(?:take|taking|took|taken|use|using|used|pour|pouring|poured|remove|removed|lost|lose|spill|spilled|spilt|threw|throw|gave|give|put|pipette|pipetted|load|loaded|minus|after|away|out|need)(?: (?:about|only|just|exactly|an?|out|away|up|another|up to))* $")
_SO_MANY_TIMES = re.compile(r"(?<![\w.])(?:(?P<n>\d{1,4}) times|(?P<word>twice))\b")
_NOT_ONLY_TAKEN = re.compile(r"\b(?:left|already has|more|another|then|again|half|percent|dilut\w*|stock|days?|weeks?|months?|hours?|minutes?|evaporat\w*|fill(?:ed)?|topped?|back|extra|spare|first|second|other|or|unless|thirds?|quarters?)\b|%")


def how_much_is_left(text: str) -> str:
    """"500 microliters.": a 2 milliliter tube, and 250 microliters out of it six times. ("No timers running.", said the grammar.)"""
    t = formulas._plain(quickparse._apart(text)).strip(" .?!")
    asks = [*_HOW_MUCH_LEFT.finditer(t)]
    if len(t) > 180 or len(asks) != 1:
        return ""
    t = everyday._blanked(t, asks[0].span())
    if _NOT_ONLY_TAKEN.search(t):
        return ""
    liquid = [(q.start, q.end, q.value * labcalc._VOLUME[q.code]) for q in quickparse._quantities(t) if q.family == "vol"]
    heavy = [(m.start(), m.end(), float(m["n"]) * formulas._GRAMS[m["unit"][0]]) for m in formulas._SO_HEAVY.finditer(t)]
    its = liquid or heavy
    if bool(liquid) == bool(heavy) or len(its) != 2:
        return ""
    fits = []
    for (begins, ends, each), (a, b, have) in (its, its[::-1]):
        rest, times = everyday._blanked(t, (a, b)), [*_SO_MANY_TIMES.finditer(t)]
        if not _THAT_THEY_HAD.search(t[:a]) or _THAT_IS_GONE.search(t[:a]):
            continue
        if len(times) == 1 and _THAT_IS_GONE.search(t[:begins]):
            if not figures.left_over(everyday._blanked(rest, (begins, ends), times[0].span())):
                fits.append((each * int(times[0]["n"] or 2), have))
        elif not times and (so := everyday._so_many(rest, begins, ends)) is not None:
            if not figures.left_over(everyday._blanked(rest, *so[3])):
                fits.append((each * so[0], have))
        elif not times and _THAT_IS_GONE.search(t[:begins]) and not figures.left_over(everyday._blanked(rest, (begins, ends))) and not re.search(r"\b(?:each|per|every|a (?:plate|tube|well|day)|plates|tubes|wells|samples|reactions)\b", rest):
            fits.append((each, have))
    if len(fits) != 1:
        return ""
    [(gone, have)] = fits
    say = (lambda x: labcalc._volume_phrase(x, "L")) if liquid else formulas._so_heavy
    if abs(gone - have) <= 1e-6 * have:
        return "Nothing: that is all of it."
    return f"{say(have - gone)}." if gone < have else f"Nothing: that takes {say(gone)}, {say(gone - have)} more than there is."


# ── is one in ten tenfold ──

_A_DILUTION = r"(?:an? |the )?(?:(?:1|one)(?: part)? ?(?:to|in|:) ?(?P<in{n}>\d{{1,7}})(?: dilution)?|(?P<fold{n}>\d{{1,7}})[ -]?fold(?: dilution)?|(?P<percent{n}>\d{{1,2}}(?:\.\d+)?) percent)"
_THE_SAME_AS = re.compile(rf"(?:(?:so|and|ok|okay|wait|hey) )*(?:is|does|are) {_A_DILUTION.format(n=1)} (?:(?:really |exactly |also )?(?:the same(?: thing)?(?: as)?|equal to|equals?|equivalent to|mean|just)) {_A_DILUTION.format(n=2)}(?: (?:or not|then|right))?")


def is_the_same(text: str) -> str:
    """"Yes, both are a tenth.": is one in ten the same as tenfold? ("No, one in ten is a tenfold dilution.", said the model, twice.)"""
    m = _THE_SAME_AS.fullmatch(formulas._plain(text).strip(" .?!"))
    if m is None:
        return ""
    one, two = ((float(n) if (n := m[f"in{k}"] or m[f"fold{k}"]) else 100 / p if (p := float(m[f"percent{k}"])) else 0.0) for k in (1, 2))
    if min(one, two) < 2 or any(m[f"in{k}"] and abs(a + 1 - b) < 1e-9 for k, a, b in ((1, one, two), (2, two, one))):
        return ""   # ("one to four" and "fivefold": some mean one part and four others)
    if abs(one - two) <= 1e-9 * one:
        return f"Yes, both are 1 in {labcalc.fmt(one)}."
    return f"No, {'the first' if m['percent1'] else m[0].split(' the same')[0].split(' equal')[0].split(' is ')[-1].removeprefix('is ')} is {labcalc.fmt(100 / one)} percent, and the other one {labcalc.fmt(100 / two)} percent."


# ── every three days, in four weeks ──

_EVERY = re.compile(r"\b(?:every|once every|each) (?:(?P<n>\d{1,3}) )?(?P<unit>hour|day|week|month)s?\b")
_IN_SO_LONG = re.compile(r"\b(?:in|over|for|within|during) (?:(?P<n>\d{1,3}|an?|1|one) )(?P<unit>hour|day|week|month|year)s?\b")
_HOW_OFTEN = re.compile(r"\bhow (?:often|many times)(?: (?:is|are|do|does|will|would|should|must|have) (?:that|it|i|we|you|they)(?: (?:to|have to|need to))?)?\b")
_IN_HOURS = {"hour": 1, "day": 24, "week": 168, "month": 730.5, "year": 8766}


def how_often(text: str) -> str:
    """"About 9 times.": every 3 days, in 4 weeks."""
    t = formulas._plain(text).strip(" .?!")
    each, long, asks = [*_EVERY.finditer(t)], [*_IN_SO_LONG.finditer(t)], [*_HOW_OFTEN.finditer(t)]
    if len(t) > 140 or len(each) != 1 or len(long) != 1 or len(asks) != 1 or figures.left_over(formulas._taken_out(t, each[0], long[0], asks[0])) or \
            re.search(r"\b(?:double|doubles|triple|split|times as|cost|costs|each time|how much)\b", t):
        return ""
    n = (1 if (many := long[0]["n"]) in ("a", "an", "one") else int(many)) * _IN_HOURS[long[0]["unit"]] / (int(each[0]["n"] or 1) * _IN_HOURS[each[0]["unit"]])
    exact = abs(n - round(n)) < 1e-9 and "month" not in (each[0]["unit"], long[0]["unit"]) and long[0]["unit"] != "year"
    return f"{round(n):,} times." if exact and n >= 2 else f"About {round(n) if long[0]['unit'] in ('month', 'year') else int(n):,} times." if n >= 2 else ""


# ── what they call it ──

_WHAT_THEY_CALL_IT = re.compile(r"(?:(?:so|and|ok|okay|hey|wait) )*(?:(?:when|if) i say (?:an? )?(?P<a>mikes?|mics?|mils?)(?: of \w+)?,? what do i mean(?: by (?:it|that))?|what do i mean (?:by|with|when i say) (?:an? )?(?P<b>mikes?|mics?|mils?)|"
                                r"(?:what(?:'?s| is| are)|how much (?:is|are)|do you know what) (?:an? )?(?P<c>mikes?|mics?|mils?)(?: (?:is|are|again|actually|exactly|supposed to be|mean))*|what does (?:an? )?(?P<d>mikes?|mics?|mils?) mean)", re.I)


def what_is_a_mike(text: str) -> str:
    """("You mean me.", "Is that a person?", said the model.)"""
    m = _WHAT_THEY_CALL_IT.fullmatch(re.sub(r"[\"'\u201c\u201d]+(?=\w)|(?<=\w)[\"\u201c\u201d]+", "", text.strip().lower()).strip(" .?!"))
    if m is None:
        return ""
    return "A mike is a microliter: a thousand of them are a milliliter." if (m["a"] or m["b"] or m["c"] or m["d"]).startswith(("mike", "mic")) else "A mil is a milliliter: a thousand of them are a liter."


# ── what one of them costs, and what so many cost ──

_MUCH_MONEY = r"(?:(?P<sign>[$€£]) ?)?(?<![\w.])(?P<n>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d{1,7}(?:\.\d{1,2})?)(?: ?(?P<of>dollars?|bucks?|euros?|pounds?))?(?:,? and (?P<cents>\d{1,2}) (?:cents?|pence))?(?![\w.,]*\d)"
_WITH_A_SIGN = re.compile(rf"(?=[$€£]|[\d.,]+ ?(?:dollars?|bucks?|euros?|pounds?)\b){_MUCH_MONEY}")
_WHATS_EACH = (r"(?:what(?:'?s| is| does| would| did)?|how much(?: is| does| would| did)?|that(?:'?s| is) how much) (?:(?:that|it|this|one|1|each|come|comes|out|to|is|cost|does|do|i|we|pay|in|dollars|euros|for|the (?:price|cost)|a) ?)*"
               r"(?:(?:per|a|an|for (?:one|1|each|every|a single|a|an)|each|every|apiece|one|1)(?: (?P<one>[a-z]+))?|apiece|each)")
_ONE_OF_SO_MANY = re.compile(rf"(?:for|on|gives?(?: me| us)?|has|with|makes?|does|covers?|is enough for|and (?:has|does|makes|gives)) (?P<m>\d{{1,6}}) (?P<what>[a-z]+(?: [a-z]+)?),? ?(?:and |so |then )?{_WHATS_EACH}$")
_SO_MANY_FOR_IT = re.compile(r"(?:^|\b(?:box|bag|pack|package|packet|case|carton|sleeve|roll|set|kit|crate|bundle|bought|got|paid for|get|buy) (?:of |with |for |has |had |holds )?|^i have )(?P<m>\d{1,6}) (?P<what>[a-z]+(?: of [a-z]+| [a-z]+)?),? (?:and )?(?:it )?(?:for|is|are|was|were|costs?|at)(?: about| only)? ?$")
_ASKS_WHATS_EACH = re.compile(rf"^,? ?(?:and |so |then )?{_WHATS_EACH}$")
_SPLIT = re.compile(r"\b(?:split|divided?|shared?)\b")
_SO_MANY_WAYS = re.compile(r"(?:\b(?:between|among|amongst|by|for|into|in|across|over)(?: the)? (?P<m>\d{1,4})(?: of us| (?!percent\b)[a-z]+)?|(?P<m2>\d{1,4}) ways)$")
_AT_SO_MUCH_EACH = re.compile(rf"(?<![\w.])(?P<m>\d{{1,5}}) (?P<what>(?!percent\b|times\b|x\b)[a-z]+(?: of [a-z]+| [a-z]+)?) (?:(?:cost )?(?:at|for)|that (?:cost|are)|cost(?:ing)?) {_MUCH_MONEY} (?:each|apiece|a piece|per (?P<one>[a-z]+)|an? (?P<one2>[a-z]+))\b")
_WHAT_IT_COMES_TO = re.compile(r"(?:(?:and|so|then) )?(?:what|how much)(?:'?s| is| does| do| would| will| did)? ?(?:(?:that|it|this|they|all|of|them|the|total|cost|costs|come|comes|to|be|i|we|pay|owe|have|need|in|altogether|together|price|is|do|does|for|dollars|euros|everything) ?)*$")
_NOT_ONLY_THE_PRICE = re.compile(r"\b(?:tax|vat|shipping|discount|off|percent|extra|more|less|plus|minus|left|budget|already|paid back|change|half|first|second|another|another one|free|tip)\b|%")
_MANY_OF_ONE = {"people": "person", "mice": "mouse", "assays": "assay", "boxes": "box", "batches": "batch", "dishes": "dish", "flasks": "flask", "leaves": "leaf"}


def _so_much_money(m: re.Match) -> tuple[float, str]:
    of = {"$": "dollar", "€": "euro", "£": "pound"}.get(m["sign"] or "", "") or {"b": "dollar"}.get((m["of"] or " ")[0], (m["of"] or "").rstrip("s"))
    return float(m["n"].replace(",", "")) + int(m["cents"] or 0) / 100, of


def _in_money(x: float, of: str) -> str:
    """"8 dollars and 40 cents", and "137.70" where nobody said of what."""
    whole, cents = divmod(round(x * 100), 100)
    if not of:
        return f"{whole:,}" + (f".{cents:02d}" if cents else "")
    small = "pence" if of == "pound" else "cent" if cents == 1 else "cents"
    return " and ".join([*([f"{whole:,} {of}{'' if whole == 1 else 's'}"] if whole or not cents else []), *([f"{cents} {small}"] if cents else [])])


def _one_of(what: str, one: str) -> bool:
    return one in ("", "one", "piece", "each", "unit") or any(one in (w, w.removesuffix("s"), w.removesuffix("es"), _MANY_OF_ONE.get(w)) for w in (what.split()[0], what.split()[-1]))


def what_it_costs(text: str) -> str:
    """"8 dollars and 40 cents.": a kit for 420 dollars that does 50 preps. "137.70.": three boxes at 45.90 each. (The model had 8.40 worked out,
    said "eight dollars and forty cents", and that was taken for another number and held back: 2027-01-01.)"""
    t = re.sub(r"(\d) (?=[$€£])", r"\1 ", formulas._plain(text)).strip(" .?!")
    if len(t) > 160 or _NOT_ONLY_THE_PRICE.search(t):
        return ""
    if (m := _AT_SO_MUCH_EACH.search(t)) is not None:
        (each, of), rest = _so_much_money(m), formulas._taken_out(t, m)
        asks = _WHAT_IT_COMES_TO.search(t[m.end():].lstrip(" ,")) or re.search(r"^(?:what|how much)(?: (?:do|does|would|will|is|are|did|i|we|pay|for|it|the (?:price|cost) (?:of|for)))*$", t[:m.start()].strip())
        about_money = of or re.search(r"\b(?:cost\w*|pay|price|owe|spend)\b", t)
        if asks is None or not about_money or figures.left_over(rest) or not _one_of(m["what"].split(" of ")[0], m["one"] or m["one2"] or ""):
            return ""
        return f"{_in_money(int(m['m']) * each, of)}."
    found = [*_WITH_A_SIGN.finditer(t)]
    if len(found) != 1:
        return ""
    (much, of), behind, front = _so_much_money(found[0]), t[found[0].end():].strip(" ,"), re.sub(r"^(?:an?|1|one) (?=[a-z])", "", t[:found[0].start()])
    if (m := _ONE_OF_SO_MANY.search(behind)) is not None and _one_of(m["what"], m["one"] or "") and not figures.left_over(f"{front} {behind[:m.start()]}") and \
            re.search(r"\b(?:costs?|paid|pay|bought|is|was|are|were|for|got|price|spen[dt])\b|^$", front):
        many = int(m["m"])
    elif (m := _SO_MANY_FOR_IT.search(front)) is not None and (asks := _ASKS_WHATS_EACH.search(behind)) is not None and _one_of(m["what"], asks["one"] or "") and not figures.left_over(front[:m.start()]):
        many = int(m["m"])
    elif _SPLIT.search(t) and (m := _SO_MANY_WAYS.search(re.sub(r" (?:how much|what)(?:'?s| is| does| do)?(?: (?:that|it|each|everyone|everybody|a|one|person|we|i|pay|get|gets|pays|owe|owes|per|for))*$", "", behind))) is not None and \
            not figures.left_over(f"{front} {behind[:m.start()]}"):
        many = int(m["m"] or m["m2"])
    else:
        return ""
    if not many or much <= 0:
        return ""
    each = much / many
    if 0.0005 <= each < 1 and of:
        return f"{labcalc.fmt(100 * each)} {'pence' if of == 'pound' else 'cents'} each."
    exact = abs(each * 100 - round(each * 100)) < 1e-6
    return f"{_in_money(each, of)} each." if exact else f"About {_in_money(each, of)} each." if each >= 0.1 else ""


# ── copies, after so many cycles ──

_SO_MANY_CYCLES = re.compile(r"(?<![\w.])(?P<n>\d{1,2}) (?:pcr |more |perfect |full )*(?:cycles?|rounds?)(?: of (?:pcr|amplification|doubling))?\b")
_BEGINS_WITH = re.compile(r"\b(?:from|with|of|off) (?:(?:only|just|about|exactly|(?:(?:an?|1|one) )?single) )?(?P<n>\d{1,9})?(?: ?(?P<by>thousand|million|billion))?(?: ?\b(?:copy|copies|templates?|molecules?|strands?|template (?:molecules?|copies)|starting copies))?(?= |,|$)")
_HOW_MANY_COPIES = re.compile(r"\bhow many (?:copies|molecules|amplicons|strands)\b|\b(?:copy|copies|templates?|molecules?|amplicons?)\b.*\bhow many (?:is|are|will|would|do|does) (?:that|it|there|this|i|we)\b|"
                              r"\bhow many (?:is|are|will|would|do|does) (?:that|it|there|this|i|we)\b.*\b(?:copy|copies|templates?|molecules?|amplicons?)\b")
_SO_EFFICIENT = re.compile(r"\b(?:at|with)(?: an?)? (?P<p>\d{2,3}(?:\.\d+)?) percent(?: efficien(?:cy|t))?\b|\befficiency (?:of|is) (?P<p2>\d{2,3}(?:\.\d+)?) percent\b")


def after_cycles(text: str) -> str:
    """"About 1.07 billion, if every cycle doubles them.": 30 cycles from one copy."""
    t = formulas._plain(text).strip(" .?!")
    cycles, well = [*_SO_MANY_CYCLES.finditer(t)], [*_SO_EFFICIENT.finditer(t)]
    if len(t) > 160 or len(cycles) != 1 or len(well) > 1 or not _HOW_MANY_COPIES.search(t):
        return ""
    rest = formulas._taken_out(t, cycles[0], *well)
    begins = [m for m in _BEGINS_WITH.finditer(rest) if m["n"] or " single" in m[0]]
    n, by = int(cycles[0]["n"]), 1 + float((well[0]["p"] or well[0]["p2"]) if well else 100) / 100
    if len(begins) != 1 or figures.left_over(formulas._taken_out(rest, begins[0])) or not 1 <= n <= 60 or not 1.5 <= by <= 2 or \
            re.search(r"\b(?:micrograms?|nanograms?|picograms?|grams?|kb|bp|base|bases|microliters?|ct|cq|minutes?|seconds?|then|each|per|half|until|need|how long)\b", rest):
        return ""
    copies = int(begins[0]["n"] or 1) * {"thousand": 1e3, "million": 1e6, "billion": 1e9}.get(begins[0]["by"] or "", 1) * by ** n
    if not 1 <= copies < 1e24:
        return ""
    exact = not well and copies < 1e6
    return (f"{round(copies):,}" if exact else f"About {formulas._so_many(copies)}") + (", if every cycle doubles them." if not well else f", at {labcalc.fmt(100 * (by - 1))} percent efficiency.")


def answer(text: str) -> str:
    """What one of these makes of their numbers, or ""."""
    return next((said for one in (what_percent, is_it_enough, they_double, how_many_left, how_much_is_left, is_the_same, how_often, what_it_costs, after_cycles) if (said := one(text))), "")
