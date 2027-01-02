"""How much of all of it something is, in percent: which of the model's percentages may be said.

A sum vouches for no percentage (tiiny_brain.NOT_VOUCHED_BY_A_SUM): 0.818 over 0.786 is good division and bad chemistry. So "45 of
60 seeds came up, what percentage is that?" was refused its 75. Then whatever was made of two counts of theirs was let through, and
of "45 came up and 15 didn't" Puck would have said 33 percent, and held back the 75: one part by the other, and not by all of them
(a review, 2027-01-01). So what counts is what it is divided by:

- all of them, as they said it: "45 of 60", "I sowed 60 and 45 came up";
- or what the parts come to together: 45 / (45 + 15), and 30 mL of glycerol in 30 + 70;
- and grams in milliliters are a percentage by definition: 3 g in 250 mL are 1.2;
- or what was there before, for "it went from 40 to 50, how many percent more is that?": 10 of the 40, and not of the 50.

And it has to be the part they ask for: who used 20 of 50 and asks what is left has 60. Where that can't be told it isn't said.
"""

import itertools
import re

from . import quickparse, sums

_SOME = r"(?: (?:about|around|roughly|only|just|exactly|at|my|the|our|its|their|your|those|these|all|another|a total of|out|in|down|up|on|off))*"
# What stands in front of all of them, whatever else there is...
_UNIT = r"(?:(?:milli|micro|nano)?(?:lit(?:er|re)s?|grams?)|mils?|m?l|[uµμ]l|[mnuµμ]?g)"
_ALL = re.compile(rf"(?:\b(?:(?<!mix )(?<!mixture )(?<!solution )of|from|total|all|altogether|over|expect(?:ed|ing)?|theoretical(?: \w+)?(?: is| was| of)?|should (?:be|have been|have|get)|supposed to be|"
                  rf"(?:start|begin)\w* (?:out |off )?with|began with|sow(?:ed|n)|seeded|planted|plated|up to|"
                  rf"final(?: volume)?(?: is| was)?|originally|initially|fresh(?: weight)?(?: is| was)?)|/|(?<![\d.])\d+(?: (?!{_UNIT}\b)[a-z]+){{0,2}} in){_SOME} ?$")
_ALL_BEHIND = re.compile(r"(?: ?[a-zµμ%]+){1,2},? (?:with|including|of which) (?:only |just )?\d+|(?: ?[a-zµμ%]+){0,2},? (?:in )?(?:total|all|altogether|final|overall|fresh|originally|to (?:start|begin) with|at the start)\b")
# ...and what stands there as well in front of one part of them: "I have 48 plants and 12 are green", "I have 36 white ones and 12 green ones".
_PERHAPS = re.compile(rf"(?:\b(?:have|has|had|got|there (?:are|were|is|was)|put|took|weighed|loaded|ran|poured|made|bought|ordered|used|picked|tested|screened|"
                      rf"checked|counted|inoculated|transformed|transformed|transferred|set|moved|cut|injected|thawed|froze|spun)|['’]ve){_SOME} ?$")
_A_VERB = r"(?:came|come|grew|died|were|was|are|is|did|didn|made|took|have|has|had|went|got|fell|look\w*|\w{2,}ed)\b"
_OF_THEM = re.compile(r"(?: \w+)? of (?:them|those|these|it|which|that)\b")
_SO_MUCH_OF = re.compile(r"\d ?[a-zµμ]+ of (?:the |my |our |this |that )?(?!(?:it|them|that|this|those|which|the|my|what)\b)(\w+)")
# They ask for what is gone, or for what is there: "what percent is left", "what's my germination rate", "how many percent did I lose".
_GONE = re.compile(r"\b(?:used?|lost|los[es]|losing|spill(?:ed)?|spilt|leak(?:ed)?|died?|dead|dying|gone|fail\w*|contaminat\w*|evaporat\w*|broke\w*|threw|tossed|discard\w*|bad|no good|sick|wilted|browned|yellowed|bleached|turned (?:brown|yellow|black)|"
                   r"water content|water loss|moisture|(?<=percent )water|none|never)\b")
_THERE = re.compile(r"\b(?:left|still|now (?:i|we|there)(?:['’]ve| have| are| is)?|stay(?:s|ed)?|remain\w*|surviv\w*|germinat\w*|(?:came|come|coming) up|recover\w*|alive|lived?|living|viab\w*|fine|good|ok|okay|clean|usable|dry|dried (?:down )?to|gr[eo]w(?:s|n|th|ing)?|empty|free|"
                    r"work(?:s|ed)?|made it|healthy|passed|rooted|sprouted)\b")
_NOT = re.compile(r"\bnot\b|(?:\b(?:did|do|does|was|were|is|are|have|has|had|could|ca|wo)n['’]?t|n['’]t)\b")
_ASKS = re.compile(r"\b(?:what\w*|how)\b")
_WHICH_ARE = re.compile(r"\bpercent(?:age)? (?:of (?:them|those|these|it|(?:the|my|our) \w+) )?(?:is|are|was|were) (?:still |actually |really )?"
                        r"(?!(?:that|this|it|those|these|they|there|the|my|left|in|of|a|an)\b)(?P<so>[a-z]{3,})\b")
# The change, and what was there before it. ("What percent did I lose?" is no change: it is what they count.)
_BY_SO_MUCH = r"(?:more|less|fewer|higher|lower|bigger|smaller|larger|heavier|lighter|faster|slower|longer|shorter|taller|better|worse|increase|decrease|growth|" \
              r"improvement|change|difference)"
_ASKS_FOR_A_CHANGE = re.compile(
    rf"\bpercent(?:age)? (?:\w+ )?{_BY_SO_MUCH}\b|\b{_BY_SO_MUCH} (?:\w+ ){{0,4}}(?:in|as an?|by) (?:(?:how|what|many) )*percent|\bby (?:how many|what) percent|"
    r"\bpercent(?:age)? (?:did|has|have|does|do|is|are) (?:\w+ ){1,3}(?:increas\w*|decreas\w*|gr[eo]w\w*|go(?:ne|ing)? (?:up|down)|chang\w*|improv\w*|dropp?\w*|shr\w*|fall\w*|ris\w*)\b")
_CHANGED = re.compile(r"\b(?:more|less|fewer|increas\w*|decreas\w*|gain\w*|gr[eo]w\w*|growth|los[est]\w*|loss|dropp?\w*|fell|fall\w*|r(?:isen?|ises|ose)|"
                      r"shr[aiu]nk\w*|higher|lower|bigger|smaller|larger|heavier|lighter|faster|slower|longer|shorter|taller|better|worse|improv\w*|chang\w*|"
                      r"up|down|reduc\w*|differ\w*|(?:went|go|goes|going|gone|came|moved?) from)\b")
_BEFORE = re.compile(rf"\b(?:from|than|instead of|was|were|had|before|used to be|start(?:ed|ing) (?:out )?(?:at|with)|initially|originally|at first|"
                     rf"compared (?:to|with)){_SOME} ?$")
_BEFORE_BEHIND = re.compile(r"(?: ?[a-zµμ%]+){0,3},? (?:before|yesterday|at first|to (?:start|begin) with|at the start|initially|originally|last (?:week|time|month|year|night))\b")
_A_GRAM = re.compile(r"(?<!\bper )\ban? (?=(?:milli|micro|nano)?grams?\b)")
_KEPT_IN = re.compile(r"(?<!\d )\b(?:on|in|over|across|onto|into) (\d+) (?:plates?|trays?|dish(?:es)?|pots?|flats?|boxes|tubes?|jars?|bags?|wells?|rows?|days?|weeks?|hours?)\b")
_ON_A_CONDITION = re.compile(r"\b(?:if|when|once|after|because|since|given)\b")   # "what percent is left if I used 20 of my 50"
_THE_ONE = re.compile(r"\b(?:is|are) (?:that|it|this|those|they)\b|\bis it\b")
_SO_MANY_OF_SO_MANY = re.compile(r"(?<![\d.])(?P<a>\d+) (?P<what>trays|plates|dishes|pots|racks|boxes|flats|rows|tubes|jars|bags|strips|packs|bottles|magentas|blocks) (?:of|with|at) (?P<b>\d+)(?! ?(?:m?l|[uµμ]l|milli|micro|mils?|percent|%|x\b))(?= [a-z]+| ?$)")
_IN_ALL = re.compile(r"(?:total|all|altogether|overall)\b")
_PERCENT_OF = re.compile(r"\bpercent(?:age)? of (?:the |my |our |all |those |these )+(?!(?:them|it|time|total|whole|volume|weight)\b)(?P<what>[a-z]{4,})")
_A_ROW = re.compile(r"(?<![\w.])\d+ [a-z]+,? (?:and )?\d+ [a-z]+,? (?:and )?\d+ [a-z]+")   # "3 red 4 blue and 5 green": all of them are all three
# What kind of them it is, said of all of one part: "45 white and 15 were blue"
_EMPTY = re.compile(r"\b(?:empty|free|unused|vacant)\b")
_TRYPAN = re.compile(r"\btrypan\b")   # (what it stains is dead)
_A_KIND = re.compile(r"\b(?:white|blue|green|red|yellow|pink|purple|brown|clear|dark|pale|positives?|negatives?|wild[ -]types?|mutants?|big|small|large|old|new|males?|females?|live|dead)\b")
_MOST = 12   # numbers in one question: past that nobody asks what percentage one of them is
_NEXT = re.compile(r"\b(?:and|but|while|if|when|what\w*|how)\b|[,;.!?](?!\d)|\d")


def vouched(values: list[float], written: list[str], *texts: str) -> set[float]:
    """Those of the sums' `values` (`written`: the sums) that are a percentage they gave the numbers for. `texts`: the question,
    and that with what was said before it."""
    found = set()
    for text in dict.fromkeys(texts):
        text = plain = _A_GRAM.sub("1 ", quickparse.normalize(quickparse.as_units(text)).lower())
        # ("2 trays of 30 seeds": 60 of them, in the question and in the sums)
        if many := _SO_MANY_OF_SO_MANY.search(plain):
            whole = str(int(many["a"]) * int(many["b"]))
            text = plain = f"{plain[:many.start()]}{whole}{plain[many.end():]}"
            written = [re.sub(rf"\(?\b{many['a']} ?[×x*] ?{many['b']}\b\)?", whole, made) for made in written]
        if _TRYPAN.search(plain):
            text = plain = re.sub(r"\b(?:clear|bright|white|unstained)\b", "live", re.sub(r"(?<!trypan )\b(?:blue|stained)\b", "dead", plain))
        amounts = quickparse.lab_quantities(text)
        counted = [{n for n in quickparse.bare_numbers(text) if n >= 1 and n == int(n)}]
        if len(units := {code for _, code in amounts}) == 1 and quickparse.measure(*units)[0] in ("mass", "vol"):
            counted.append({n for n in quickparse.numbers_in(text) if n > 0})
        in_one = _in_one_unit(plain, units)   # ("320 nanograms out of half a microgram": of 500, or 0.32 of 0.5)
        # ("80 seeds on 4 plates and 68 came up": what they stand in is no part of them)
        kept_in = {float(m[1]) for m in _KEPT_IN.finditer(plain)}
        counted = [given - kept_in if len(given - kept_in) > 1 else given for given in counted]
        # (in one unit or none: "from 500 milligrams to 2 grams" is no matter of 500 and 2)
        alike = {n for n in quickparse.numbers_in(text) if n > 0} if len(units) <= 1 else set()
        for v, made in zip(values, written):
            if len(alike) <= _MOST and _a_change(v, made, plain, alike) or 0 < v <= 100 and not _ASKS_FOR_A_CHANGE.search(plain) and (
                    any(_of_all(v, made, plain, given) for given in counted if len(given) <= _MOST) or _in_solution(v, amounts, plain) or
                    any(_of_all(v, made, its, {n for n in quickparse.numbers_in(its) if n > 0}) for its in in_one)):
                found.add(v)
    return found


def _a_change(v: float, made: str, text: str, given: set[float]) -> bool:
    """Is it what something they gave has changed by, of what it was before?"""
    numbers = {*map(abs, sums.made_of(made) or [])} - {100.0} - ({1.0} - given)
    if not numbers & given or not _CHANGED.search(text):
        return False
    before = {n for n in given if any(_BEFORE.search(front) or _BEFORE_BEHIND.match(behind) for front, behind in _around(n, text))} \
        if _ASKS_FOR_A_CHANGE.search(text) else set()
    pairs = [(was, now) for was in before for now in given - before]
    pairs += [(a, b) for a, b in itertools.permutations(given, 2) if re.search(   # ("what's the increase, 40 to 50?")
        rf"(?<![\w.]){re.escape(f'{a:.12g}')}(?: [a-zµμ%]+){{0,2}} to{_SOME} {re.escape(f'{b:.12g}')}(?![\w.]*\d)", text)]
    return any(was in numbers and all(any(abs(n - its) < 1e-9 * (1 + n) for its in (was, now, abs(now - was))) for n in numbers) and
               abs(abs(v) - (right := 100 * abs(now - was) / was)) <= max(0.005 * right, 0.5 * _last_place(v)) for was, now in pairs if was)


def _of_all(v: float, made: str, text: str, given: set[float]) -> bool:
    parts = [*map(abs, sums.made_of(made) or [])]
    if 100.0 in parts:
        parts.remove(100.0)   # (what makes a percentage of it; any other is a number of theirs)
    if re.search(r"(?<![\d.])1(?:\.0+)? ?[-−–]", made) and 1.0 in parts:
        parts.remove(1.0)     # ("1 - 20/200")
    numbers = {*parts}
    if not numbers:
        return False
    most = max(numbers)
    known = {n for n in given if n >= max(numbers & given, default=0) and _is_all(n, text, given)}   # (nothing is more than all of them: "3 fresh plates and 5 old ones")
    if (of := _PERCENT_OF.search(text)) and (named := {n for n in given if any(re.match(rf"(?: [a-z]+){{0,2}} {re.escape(of['what'][:5])}", behind) for _, behind in _around(n, text))}):
        known &= named   # ("I plated 200 cells and got 80 white and 20 blue colonies, what percent of the colonies is blue")
    elif its_own := {whole for p in numbers & given if (whole := _out_of(p, text, given))}:
        known &= its_own   # ("200 seeds, 120 came up and 30 of those died": of the 120)
    if numbers <= given and (most in known or not known and "+" in made):
        # (and it is a part by all of them: 45 of 60 isn't 45 / (45 + 60), and "what came up" isn't those that didn't)
        whole = most if most in known else _put_together(made) or sum(numbers)
        if most not in known and "(" in made and not numbers <= _in_the_brackets(made):
            return False   # ("5 / (3 + 4)" of 3 red, 4 blue and 5 green ones: by all the others)
        its = [p for p in numbers - ({most} if most in known else set()) if _about(v, 100 * p / whole) or _about(v, 100 - 100 * p / whole)]
        if its:
            return any(_is_asked_for(v, p, whole, text) for p in its)
        others = [p for p in numbers if p != most or most not in known]
        return len(numbers) > 3 or len(numbers) > 2 and any(_about(v, x) for n in range(2, len(others) + 1) for some in itertools.combinations(others, n)
                                        for x in (100 * sum(some) / whole, 100 - 100 * sum(some) / whole))
    others = numbers - {most}
    if most in known and len(others) == 1 and others.isdisjoint(given) and most - [*others][0] in given:   # (what is left, in its head: 17 / 20, of 3 in 20)
        return _is_asked_for(v, most - [*others][0], most, text, sure=True) or _asks_for_the_others(text)
    # (the total, in its head: 45 / 60 of 45 and 15)
    return bool(others) and others <= given and most not in given and not known and any(
        abs(sum(some) - most) < 1e-9 * most and others <= {*some} for some in (*(() if _A_ROW.search(text) else itertools.combinations(given, 2)), tuple(given)) if len(some) > 1) and \
        (len(others) > 1 or _is_asked_for(v, *others, most, text))


def _last_place(n: float) -> float:
    """What one more in the last place is: 0.1 of 33.3, 1 of 33. (A sum's own value is exact, and has nine places.)"""
    return 10.0 ** -len(f"{n:.9g}".partition(".")[2])


def _is_all(n: float, text: str, given: set[float]) -> bool:
    """Is that all of them, by the words around it?"""
    parallel = None
    for front, behind in _around(n, text):
        if (m := _ALL.search(front)) and not (_IN_ALL.match(m[0].strip()) and re.match(rf"(?: [a-z]+)? {_A_VERB}", behind)) or _ALL_BEHIND.match(behind):
            return True   # ("in total 45 came up and 15 didn't": all of those, and not of the seeds)
        for other in given - {n}:
            if other < n and any(_OF_THEM.match(b) for _, b in _around(other, text)):
                return True   # ("48 plants, 12 of them green")
        # "60 seeds and 45 came up", "80 seeds on 4 plates and 68 came up"
        if (m := re.match(rf"(?P<its>(?: (?!{_A_VERB})[a-z]+){{1,2}}?)(?: (?:on|in|over|across|onto|into) (?:\d+|an?|the|my) [a-z]+)?,? (?:(?:and|but|only|just) )*\d+(?: of them)?(?: [a-z]+)? {_A_VERB}", behind)) and \
                not _gone_or_there(m["its"]) and not _A_KIND.search(m["its"]) and \
                not re.match(rf"(?: [a-z]+){{1,2}},? (?:and |but )?\d+ (?:did not|didn|were not|weren|are not|aren)", behind):
            return True
        if n == max(given) and _PERHAPS.search(front):
            parallel = _side_by_side(n, text) if parallel is None else parallel
            if not parallel:
                return True
    return False


def _side_by_side(n: float, text: str) -> bool:
    """"36 white ones and 12 green ones", "95 grams of sand and 5 of agar": one part, and the other."""
    if len({*_SO_MUCH_OF.findall(text)}) > 1:
        return True
    its = re.escape(f"{n:.12g}")
    same = re.search(rf"(?<![\w.]){its} (?:\w+ ){{0,2}}(?P<it>\w+),? (?:(?:and|with|plus|or) )?\d[\d.]* (?:\w+ ){{0,2}}(?P=it)\b", text)
    bare = re.search(rf"(?<![\w.]){its} \w+,? (?:(?:and|with|plus|or) )?\d[\d.]* (?!{_A_VERB})\w+(?=$|[.,;?!]| (?:what\w*|how|so|in)\b)", text)
    # "70 milliliters lb and 30 milliliters glycerol", "36 white colonies and 12 blue ones", "20 live cells and 5 were dead"
    words = rf"(?:(?!(?:{_A_VERB}|(?:and|with|plus|or|what|how|in|to|into|from|gave|gives?|carr(?:y|ies)|show)\b|of (?:them|those|these|it|which|that)\b))[a-zµμ]+,? )"
    both = re.search(rf"(?<![\w.]){its} {words}{{2,4}}(?:(?:and|with|plus|or) )\d[\d.]* {words}{{0,3}}(?!{_A_VERB}|gave|gives?|carr|show)[a-zµμ]+(?=$|[.,;?!]| (?:what\w*|how|so|in|of|is)\b)", text)
    its_side = re.search(rf"(?<![\w.]){its} (?P<a>{words}{{1,3}})(?:(?:and|but) )?\d", text)
    return same is not None or bare is not None or both is not None or its_side is not None and (_gone_or_there(its_side["a"]) != "" or _A_KIND.search(its_side["a"]) is not None)


def _is_asked_for(v: float, part: float, of: float, text: str, sure: bool = False) -> bool:
    """Is it this part they ask for, and not the other one: 40 percent of "I used 20 of my 50 mL, what percent is left"? (sure:
    where their words don't say, it isn't.)"""
    asks = [*_ASKS.finditer(text)]
    its, itself = next((side for front, behind in _around(part, text) if (side := _its_side(front, behind, of))), ""), abs(v - 100 * part / of) <= abs(v - 100 * (1 - part / of))
    asking = _ON_A_CONDITION.split(text[asks[-1].start():])[0] if asks else ""
    asked, denied = _gone_or_there(asking), _NOT.search(asking) is not None
    if part * 2 == of:
        return True
    its_denied = any(_NOT.search(_said_of_it(behind, of)) for _, behind in _around(part, text))
    if asked and its_denied and not its:   # ("45 came up and 15 didn't, what percentage came up"; "12 died and 36 didn't", "what percent came up if 12 of my 48 didn't")
        what = next((side for front, _ in _around(part, text) if (side := _gone_or_there(_ASKS.split(front)[0]))), "") or _gone_or_there(_NOT.sub(" ", asking))
        its = {"gone": "there", "there": "gone"}[what]
    if asked and its:
        return (asked == its) == itself
    if denied and not asked:   # ("18 of my 24 rooted, what percent didn't", "3 are contaminated, what percent isn't"; but "15 didn't, what percent didn't")
        return itself == its_denied
    if _EMPTY.search(asking) and not its and not _EMPTY.search(" ".join(_said_of_it(behind, of) for _, behind in _around(part, text))):
        return not itself   # ("72 cells and 54 have a seedling, what percent is empty")
    if not asked and _THE_ONE.search(asking):
        return itself   # ("45 came up, what percent is that")
    return not sure


def _asks_for_the_others(text: str) -> bool:
    """"3 of 40 colonies are blue, what percentage is white?": what they ask for they haven't counted."""
    asked = _WHICH_ARE.search(text)
    return asked is not None and asked["so"][:4] not in text[:asked.start()] and not _gone_or_there(asked["so"])


def _its_side(front: str, behind: str, of: float) -> str:
    """Whether that part is what is gone or what is there, by the words that go with it."""
    return _gone_or_there(_said_of_it(behind, of)) or _gone_or_there(front[max((m.end() for m in _NEXT.finditer(front)), default=0):])


def _said_of_it(behind: str, of: float) -> str:
    """The words behind a number, up to the next thing that is said: " plates are contaminated", of "3 of my 20 plates are contaminated"."""
    if whole := re.match(rf"(?: \w+)?(?: out)? of (?:\w+ ){{0,2}}{re.escape(f'{of:.12g}')}", behind):
        behind = behind[whole.end():]
    return behind[:m.start()] if (m := _NEXT.search(behind)) else behind


def _gone_or_there(words: str) -> str:
    """"Didn't survive" is gone, and "didn't die" is there. ("Didn't", by itself, is neither: that depends on what they said before.)"""
    side = "gone" if _GONE.search(words) else "there" if _THERE.search(words) else ""
    return {"gone": "there", "there": "gone"}[side] if side and _NOT.search(words) else side


def _about(a: float, b: float) -> bool:
    """Is a that, rounded, or cut off where it ends? (Whether the sum adds up is another question: working.py.)"""
    return abs(a - b) <= _last_place(a) + 1e-9


def _out_of(part: float, text: str, given: set[float]) -> float:
    """120, for the 30 of "120 came up and 30 of those died"."""
    for front, behind in _around(part, text):
        if _OF_THEM.match(behind) and (before := [n for m in re.finditer(r"(?<![\w.])\d+(?:\.\d+)?", front) if (n := float(m[0])) in given and n > part]):
            return before[-1]
    return 0.0


def _in_the_brackets(made: str) -> set[float]:
    return {float(n) for inside in re.findall(r"\(([^()]*)\)", made) for n in re.findall(r"\d+(?:\.\d+)?", inside)}


def _put_together(made: str) -> float:
    """What all the parts come to in it: 100, of "30 / (30 + 70)", and 20 of "10 / (10 + 10)"."""
    return next((v for inside in re.findall(r"[/÷]\s*\(([^()]*\+[^()]*)\)", made) if (v := sums.evaluate(inside))), 0.0)


def _around(n: float, text: str) -> list[tuple[str, str]]:
    return [(text[:m.start()], text[m.end():]) for m in re.finditer(rf"(?<![\w.,]){re.escape(f'{n:.12g}')}(?![\w,]*\d|\.\d)", text)]


def _in_one_unit(text: str, units: set[str]) -> list[str]:
    """The text with its masses, or its volumes, all in the one unit, and all in the other, where there are two."""
    if len(units) != 2 or len({quickparse.measure(u)[0] for u in units}) != 1 or quickparse.measure(next(iter(units)))[0] not in ("mass", "vol"):
        return []
    found = []
    for size in (quickparse.measure(u)[1] for u in units):
        its = text
        for value, code, at in sorted(quickparse._located(text), key=lambda q: -q[2]):
            if at >= 0 and (m := re.match(r"\d+(?:\.\d+)?", its[at:])):
                its = f"{its[:at]}{value * quickparse.measure(code)[1] / size:.9g}{its[at + m.end():]}"
        found.append(its)
    return found


def _in_solution(v: float, amounts: set[tuple[float, str]], text: str = "") -> bool:
    """Grams in 100 milliliters are a percentage: 3 grams in 250 milliliters are 1.2 percent. Of one mass and one volume (the one it is brought up to)."""
    if up_to := {(value, code) for value, code, at in quickparse._located(text) if at >= 0 and quickparse.measure(code)[0] == "vol" and quickparse.is_the_whole(text, at)}:
        amounts = {q for q in amounts if quickparse.measure(q[1])[0] != "vol"} | up_to
    by_kind: dict[str, list[float]] = {}
    for value, code in amounts:
        kind, size = quickparse.measure(code)
        by_kind.setdefault(kind, []).append(value * size)
    if len(mass := by_kind.get("mass", [])) != 1 or len(volume := by_kind.get("vol", [])) != 1 or not volume[0]:
        return False
    right = mass[0] / (volume[0] * 1000) * 100
    return abs(v - right) <= 0.005 * right
