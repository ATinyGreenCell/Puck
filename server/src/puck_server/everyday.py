"""What is asked between two experiments and leaves nothing to choose: how many weeks old something is, a percentage of a number, meters of filament
on a spool, the particles of a sugar and a salt, three volumes of buffer for so many grams of tissue, cuttings over eight weeks.

The model gets these right nearly always, and that isn't enough (150 answers, 2027-01-01): a plant from October 1 was 17 weeks old and not 13, a
kilo of PLA 3,353 meters and not 335, and 3 cuts from each of 10 plants every 2 weeks were 40 in 8 weeks, three times out of three, and not 120. As in
formulas.py: every number in the question has to have its place, or it is left to the model.
"""

from __future__ import annotations

import math
import re
import statistics
from datetime import date, datetime, timedelta

from . import convert, figures, formulas, labcalc, molar_masses, quickparse, times

_ASKS = r"(?:what(?:'?s| is| are| would| does| do)?(?: be)?|how (?:much|many)(?:'?s| is| are| would be)?|calculate|work out|give me|tell me)"
_LEAD = r"(?:(?:and|so|ok|okay|hey|puck|now|then|um|uh)[, ]+)*"


# ── how long since, and how long until ──

_HOW_LONG = re.compile(r"\bhow (?:many (?P<unit>days|weeks|months)|(?P<old>old|far along)|long)\b")
_BEHIND_US = re.compile(r"\b(?:since|old|ago|from|sow(?:n|ed)|seeded|planted|started|began|germinated|born|made|poured|plated|been)\b")
_AHEAD = re.compile(r"\b(?:until|till?|to go|left|before|away|to)\b")
_BEGINS = re.compile(r"\b(?:since|from|between|sow(?:n|ed)|seeded|planted|started|began|germinated|born|made|poured|plated)(?: \w+){0,4}? ?$")
_NOT_PLAIN = re.compile(r"\b(?:every|each|times|per|passag\w*|sub ?cultur\w*|transferr?\w*|business|working|week ?days|weekends?|without|except|excluding|half|again)\b")
_TODAY = re.compile(r"\b(?:(?P<from>(?:from|between) )|(?:to|until|till?|as of|by|up to|and) )?(?:today|now|this day)\b")
_ITS_LITTLE_WORD = re.compile(r"(?:on|by|before|after|over|for|until|till|from|since)\b")   # (times.every reads it with the date)


def _ago(day: date, now: datetime, said_its_year: bool) -> date | None:
    """The last one of that date, for what is over. (times.every gives the next one ahead.)"""
    if day <= now.date() or said_its_year:
        return day
    try:
        return day.replace(year=day.year - 1)
    except ValueError:   # (February 29)
        return None


def _in_weeks(days: int) -> str:
    weeks, rest = divmod(days, 7)
    return " and ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((weeks, "week"), (rest, "day")) if n)


def _in_months(one: date, other: date) -> str:
    months = (other.year - one.year) * 12 + other.month - one.month - (other.day < one.day)
    year, month = divmod(one.year * 12 + one.month - 1 + months, 12)
    try:
        rest = (other - date(year, month + 1, one.day)).days
    except ValueError:   # (a month from the 31st)
        return ""
    return " and ".join(f"{n} {word}{'' if n == 1 else 's'}" for n, word in ((months, "month"), (rest, "day")) if n)


def since(text: str, now: datetime | None = None) -> str:
    """"13 weeks and 1 day, since October 1st.": "how many weeks old is a plant from October 1". The same until a date, and between two."""
    low, now = re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip(), now or datetime.now()
    asks = _HOW_LONG.search(low)
    if asks is None or len(low) > 160 or _NOT_PLAIN.search(low):
        return ""
    todays = [*_TODAY.finditer(low)]
    low = _TODAY.sub(" ", low)
    from_now, to_now = any(m["from"] for m in todays), any(not m["from"] for m in todays)
    found = times.every(low, now)
    if not 1 <= len(found) <= 2 or any(set(w.pieces) != {"day"} or not getattr(w.pieces["day"], "dated", False) for w in found) or \
            re.search(r"\d", quickparse.normalize(formulas._taken_out(low, *((w.start, w.end) for w in found)))):
        return ""
    days, years = [w.pieces["day"].day for w in found], [re.search(r"\b(?:19|20)\d\d\b", low[w.start:w.end]) is not None for w in found]
    front = [low[a:w.start] + (m[0] if (m := _ITS_LITTLE_WORD.match(low[w.start:w.end])) else "") for a, w in zip([0, *(w.end for w in found)], found)]
    if len(found) == 2:   # "from October 1 to December 24"; "how old are they on February 1 if I sowed them on November 3"
        begins = [_BEGINS.search(f) is not None for f in front]
        if sum(begins) != 1 or todays:
            return ""
        first, last = (0, 1) if begins[0] else (1, 0)
        one, other = _ago(days[first], now, years[first]), days[last]
        if one is not None and not years[last]:
            while other.year > one.year and other.replace(year=other.year - 1) > one:
                other = other.replace(year=other.year - 1)
        behind = f"from {_named(one, now)} to {_named(other, now)}" if one is not None else ""
    else:
        ahead = from_now or not to_now and _AHEAD.search(_BEFORE_IT.sub(r"\1", front[0])) is not None
        if from_now and to_now or not ahead and not to_now and _BEHIND_US.search(f"{front[0]} {low}") is None:
            return ""
        one, other = (now.date(), days[0]) if ahead else (_ago(days[0], now, years[0]), now.date())
        behind = (f"until {_named(other, now)}" if ahead else f"since {_named(one, now)}") if one is not None else ""
    if one is None or not 0 < (n := (other - one).days) < 36525:
        return ""
    so_many = f"{n:,} day{'' if n == 1 else 's'}"
    its = so_many if asks["unit"] == "days" or n < 14 and asks["unit"] != "weeks" else _in_weeks(n) if asks["unit"] == "weeks" else \
        _in_months(one, other) if asks["unit"] == "months" else f"{so_many}, {_in_weeks(n)}"
    return f"{its}, {behind}." if its else ""


_BEFORE_IT = re.compile(r"^.*?\bhow (?:many \w+|old|long)\b(.*)$")


def _named(day: date, now: datetime) -> str:
    return f"{day:%B} {times.nth(day.day)}{'' if abs((day - now.date()).days) < 330 else f', {day.year}'}"


# ── a percentage of a number ──

_MONEY = r"(?:dollars?|bucks?|euros?|cents?)"
_PERCENT = r"(?P<p>\d+(?:\.\d+)?) ?(?:percent|%)"
_OF_WHAT = rf"(?:\$ ?)?(?P<n>\d+(?:\.\d+)?)(?: ?(?P<unit>[a-zµμ]+))?(?: and (?P<cents>\d{{1,2}}) cents)?(?: (?:bill|check|tab|meal|dinner|lunch|bottle|flask|batch|solution|tube))?"
_END = r"(?: (?:be|come to|equal|in all|altogether))?$"
_SHARES = (
    (re.compile(rf"^{_LEAD}(?:{_ASKS} )?{_PERCENT} of (?:my |the |a |an |all )?{_OF_WHAT}{_END}"), lambda n, p: n * p / 100),
    (re.compile(rf"^{_LEAD}(?:{_ASKS} )?(?:an? )?{_PERCENT} (?:off(?: of)?|discount (?:on|off)|less than) (?:an? |the )?{_OF_WHAT}{_END}"), lambda n, p: n * (1 - p / 100)),
    (re.compile(rf"^{_LEAD}(?:{_ASKS} )?{_OF_WHAT} (?:with|at|minus|less|reduced by)(?: an?)? {_PERCENT}(?: off| discount)?{_END}"), lambda n, p: n * (1 - p / 100)),
    (re.compile(rf"^{_LEAD}(?:{_ASKS} )?{_OF_WHAT} (?:plus|increased by|and another)(?: an?)? {_PERCENT}(?: more| tax| extra)?{_END}"), lambda n, p: n * (1 + p / 100)),
    (re.compile(rf"^{_LEAD}(?:{_ASKS} |add )?{_PERCENT} (?:more than|on top of|to) (?:my |the )?{_OF_WHAT}{_END}"), lambda n, p: n * (1 + p / 100)))
_TIP = re.compile(r"\bpercent tip\b|\btip (?:of |on |for |is )?\d|\btip (?:on|for) (?:a|the|my)\b|\bgratuity\b")
_SHARED_OUT = re.compile(r"\b(?:split|each|people|persons?|ways|between|per|friends|of us|tax|after|already|included?|includes|without)\b")


_NO_UNIT = frozenset("x fold percent degrees c f ph cells volts each every a an per twice double half both overnight daily weekly for in on at of or and but if when with without".split())
_ONLY_SAID = frozenset("please now then exactly roughly thanks puck total really again".split())


def _exactly(x: float) -> str:
    return f"{round(x, 6):,.12g}"


def _money(x: float) -> str:
    """"11 dollars and 52 cents"."""
    whole, cents = divmod(round(x * 100), 100)
    return " and ".join(f"{n:,} {word}{'' if n == 1 else 's'}" for n, word in ((whole, "dollar"), (cents, "cent")) if n) or "nothing"


def percent_of(text: str) -> str:
    """"36.": 15 percent of 240. "11 dollars and 52 cents, so 75 dollars and 52 cents in all.": a tip."""
    t = formulas._plain(text).strip(" .?!")
    t = re.sub(r"(?<=\d)%", " percent", t)
    if len(t) > 120 or "percent" not in t:
        return ""
    if _TIP.search(t):
        p, left = re.search(_PERCENT, t), t
        if p is None or _SHARED_OUT.search(t) or any(q.family == "vol" for q in quickparse._quantities(t)):
            return ""
        left = formulas._taken_out(t, p)
        bill = re.search(rf"(?:\$ ?)?(?<![\w.])(?P<n>\d+(?:\.\d+)?)(?: ?{_MONEY})?(?: and (?P<cents>\d{{1,2}}) cents)?\b", left)
        if bill is None or formulas._ANY.search(formulas._taken_out(left, bill)) or not 0 < float(p["p"]) <= 100:
            return ""
        n = float(bill["n"]) + int(bill["cents"] or 0) / 100
        return f"{_money(tip := round(n * float(p['p']) / 100, 2))}, so {_money(n + tip)} in all."
    for asks, makes in _SHARES:
        if (m := asks.fullmatch(t)) is None:
            continue
        n, unit, p = float(m["n"]) + int(m["cents"] or 0) / 100, m["unit"] or "", float(m["p"])
        if p > 100 and makes(1, p) < 0 or m["cents"] and re.fullmatch(_MONEY, unit) is None or unit in _NO_UNIT:
            return ""
        unit = "" if unit in _ONLY_SAID else unit
        out = makes(n, p)
        if re.fullmatch(_MONEY, unit) and not unit.startswith(("euro", "cent")) or "$" in t:
            return f"{_money(out)}."
        if its := quickparse._quantities(f"{m['n']} {unit}") if unit else []:
            return f"{labcalc._volume_phrase(out, its[0].code) if its[0].family == 'vol' else formulas._strength(out, its[0].code)}."
        if (long := {"s": 1, "m": 60, "h": 3600}.get(unit[:1])) and re.fullmatch(r"seconds?|minutes?|hours?|mins?|secs?|hrs?", unit):
            from . import commands
            return f"{commands.say_duration(round(out * long))}."
        if unit and (heavy := formulas._SO_HEAVY.fullmatch(f"{m['n']} {unit}")):
            return f"{formulas._so_heavy(out * formulas._GRAMS[heavy['unit'][0]])}."
        return f"{_exactly(out)}{' ' + unit if unit else ''}."
    return ""


# ── a spool of filament ──

_DENSITY = {"pla": 1.24, "petg": 1.27, "abs": 1.04, "asa": 1.07, "tpu": 1.21}   # grams per cubic centimeter, as the makers give them
_PLASTIC = re.compile(r"\b(pla|petg|abs|asa|tpu)\b(?:[ -]?(?:\+|plus))?")
_SPOOL = re.compile(r"\b(?:filament|spools?|pla|petg|abs|asa|tpu)\b")
_THICK = re.compile(r"(?<![\w.])(?P<n>1\.75|2\.85|3(?:\.0)?(?= ?(?:mm|millimet)))(?: ?(?:mm|millimet(?:er|re)s?))?\b(?! ?(?:kilo|kg|g\b|grams?|met(?:er|re)s|m\b))")
_ITS_DENSITY = re.compile(r"\b(?:at|density(?: of| is)?|of) (?P<n>1\.[0-4]\d?)\b(?: ?(?:grams? per (?:cubic centimeter|milliliter|cc|ml)|g ?/ ?(?:cm3|cc|ml)))?")
_LONG = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?P<unit>met(?:er|re)s?|m|centimet(?:er|re)s?|cm)\b")
_A_KILO = re.compile(r"\b(?:an?|one|1|per|each) (?:kilo(?:gram)?s?|kg)\b|\bkilo (?=spool|roll|of)")


def filament(text: str) -> str:
    """"About 335 meters of PLA, at 1.75 millimeters.": a kilo of it. And how heavy so many meters are."""
    t = formulas._plain(text)
    plastic, density = {*(m[1] for m in _PLASTIC.finditer(t))}, _ITS_DENSITY.search(t)
    if not _SPOOL.search(t) or len(plastic) > 1 or not (asks := re.search(r"\bhow (?:many (?P<unit>met(?:er|re)s|grams)|much (?P<much>length|does|do)|(?P<long>long) (?:is|are|would|of)|(?P<heavy>heavy))\b", t)):
        return ""
    if asks["long"] and re.search(r"\bprint\w*|\btakes?\b|\blasts?\b|\bhours?\b|\bminutes?\b", t):
        return ""   # (they ask for the time)
    t = re.sub(r"\bhalf an? kilo(?:gram)?\b", "500 grams", t)
    kilo = _A_KILO.search(t)
    rest = formulas._taken_out(t, density, kilo)
    thick = _THICK.search(rest)
    rest = formulas._taken_out(rest, thick)
    heavy, long = [*formulas._SO_HEAVY.finditer(rest)], [*_LONG.finditer(rest)]
    if len(heavy) + len(long) + bool(kilo) != 1 or figures.left_over(formulas._taken_out(rest, *heavy, *long)):
        return ""
    name = next(iter(plastic), "pla")
    its = (float(density["n"]) if density else _DENSITY[name]) * math.pi * (float(thick["n"]) if thick else 1.75) ** 2 / 4   # grams in a meter
    what = f"{name.upper()}, at {thick['n'] if thick else '1.75'} millimeters"
    if (kilo or heavy) and (asks["long"] or asks["much"] == "length" or (asks["unit"] or "").startswith("met")):
        grams = 1000.0 if kilo else float(heavy[0]["n"]) * formulas._GRAMS[heavy[0]["unit"][0]]
        return f"About {labcalc.fmt(float(f'{grams / its:.3g}'))} meters of {what}."
    if long and (asks["heavy"] or asks["much"] in ("does", "do") and "weigh" in t or asks["unit"] == "grams"):
        meters = float(long[0]["n"]) * (0.01 if long[0]["unit"].startswith("c") else 1)
        return f"About {formulas._so_heavy(float(f'{meters * its:.3g}'))} of {what}."
    return ""


# ── what pulls at the water ──

_PARTICLES = {**dict.fromkeys("mannitol sorbitol sucrose glucose dextrose fructose maltose trehalose galactose raffinose glycerol urea xylitol inositol myo-inositol sugar".split(), 1),
              **dict.fromkeys(("sodium chloride", "nacl", "salt", "table salt", "potassium chloride", "kcl", "potassium nitrate", "kno3", "magnesium sulfate", "mgso4", "sodium nitrate", "nano3",
                               "ammonium nitrate", "nh4no3", "lithium chloride", "licl"), 2),
              **dict.fromkeys(("calcium chloride", "cacl2", "magnesium chloride", "mgcl2", "potassium sulfate", "k2so4", "ammonium sulfate", "sodium sulfate", "calcium nitrate"), 3)}
_SO_STRONG_OF = re.compile(rf"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?P<unit>molar|millimolar|mm|m)\b(?: of)? (?P<name>{'|'.join(sorted(_PARTICLES, key=len, reverse=True))})\b")
_OSMOLAR = re.compile(r"\b(?:osmolarity|osmolality|osmotic (?:strength|concentration)|(?:milli)?osmol\w*|(?:milli)?osmoles?|mosm)\b")


def osmolarity(text: str) -> str:
    """"400 milliosmoles per liter.": 0.2 molar sucrose with 0.2 molar glucose."""
    t = formulas._plain(text)
    its = [*_SO_STRONG_OF.finditer(t)]
    if not _OSMOLAR.search(t) or not its or not re.search(r"\b(?:what|how)", t) or figures.left_over(formulas._taken_out(t, *its)) or len({m["name"] for m in its}) != len(its) or \
            re.search(r"\bdilut\w*|\bhalf\b|\bmore\b|\bmake\b|\bget\b|\breach\b|\bwant\b|\bneed\b", t):
        return ""
    much = sum(float(m["n"]) * (1000 if m["unit"] in ("molar", "m") else 1) * _PARTICLES[m["name"]] for m in its)
    salts = any(_PARTICLES[m["name"]] > 1 for m in its)
    return f"{'About ' if salts else ''}{labcalc.fmt(much)} milliosmoles per liter{', with every ion counted' if salts else ''}."


# ── so many volumes ──

_VOLUMES = re.compile(r"(?<![\w.])(?:(?P<part>1 ?/ ?\d{1,2}|(?:an? |1 )?(?:tenth|fifth|half)(?: an?| of an?)?)|(?P<n>\d+(?:\.\d+)?))(?:th)? (?:volumes?|vols?)\b"
                      r"(?: of (?:(?:an? |my |the )?\d+(?:\.\d+)? ?(?:molar|m|millimolar|mm|percent|%|x) )?(?!(?:the|my|this|that|it)\b)[a-z]+)?")
_TISSUE = re.compile(r"\b(?:tissue|leaf|leaves|pellet|cells|callus|calli|powder|material|samples?|roots?|seedlings?|plants?|biomass|mycelium|needles|wet weight|fresh weight)\b")
_PART = {"tenth": 0.1, "fifth": 0.2, "half": 0.5}


def volumes(text: str) -> str:
    """"3.6 milliliters, 3 for each gram.": three volumes of buffer for 1.2 grams of tissue. (A gram counts as a milliliter there.)"""
    t = formulas._plain(text)
    found = [*_VOLUMES.finditer(t)]
    if len(found) != 1 or not re.search(r"\bhow (?:much|many)\b|\bwhat\b", t) or re.search(r"\b(?:total|final|each|per|twice|times|more|then)\b", t):
        return ""
    if found[0]["part"]:
        part = found[0]["part"]
        n = 1 / float(part.split("/")[1]) if "/" in part else next(x for word, x in _PART.items() if word in part)
    else:
        n = float(found[0]["n"])
    rest = formulas._taken_out(t, found[0])
    heavy, much = [*formulas._SO_HEAVY.finditer(rest)], [q for q in quickparse._quantities(rest) if q.family == "vol"]
    if len(heavy) + len(much) != 1 or figures.left_over(formulas._taken_out(rest, *heavy, *((q.start, q.end) for q in much))) or not 0 < n <= 100:
        return ""
    if much:
        return f"{labcalc._volume_phrase(much[0].value * n, much[0].code)}."
    if not _TISSUE.search(t):
        return ""
    grams = float(heavy[0]["n"]) * formulas._GRAMS[heavy[0]["unit"][0]]
    return f"{labcalc._volume_phrase(grams * n, 'mL')}, at {labcalc._volume_phrase(n, 'mL')} for each gram."


# ── how many of it there are in so much ──

_HOW_MANY = re.compile(r"\bhow many (?:(?:whole|full|such|of (?:the|my|those|these)) )*(?P<size>\d+(?:\.\d+)?[ -]?[a-zµμ]+[ -])?(?P<what>[a-z]+?)(?:(?<=x)es|(?<=sh)es|(?<=ch)es|s)?\b"
                       r"(?P<of> of \d+(?:\.\d+)? ?[a-zµμ]+\b)?(?! (?:is|are) (?:left|full|empty|there)\b)")
_NO_THING = re.compile(r"(?:(?:micro|milli|nano|pico|centi|kilo|deci)?(?:gram|liter|litre|meter|metre|molar|mole|unit)|ml|ul|µl|mg|µg|ug|ng|kg|g|l|m|mic|mike|mil|time|minute|hour|day|week|month|second|"
                       r"percent|cell|colon\w+|cop\w+|molecule|degree|x|people|person)$")
_ONE_OF_THEM = r"(?:(?:each|every|one|an?|1|the|per) )(?:\w+ )?{what}s?(?: (?:is|are|weighs?|gets?|takes?|needs?|uses?|holds?|has|wants?|should (?:get|have)|comes? to))?(?: (?:about|exactly|around))? $"
_OTHER_SUM = re.compile(r"\b(?:left|used|already|plus|minus|extra|spare|more than|less|dead volume|percent|lost|gone|another|add(?:ed|ing)?|times|dilut\w*|stock|each of|between|and then|twice|both|density|"
                        r"first|second|third|other|next|last|fits?)\b")
_AND_HAVE = re.compile(r"\b(?:want|need|pour|put|use|using|pouring)(?: (?:about|only|just))* (?P<each>\d+(?:\.\d+)?)(?= (?:in(?:to)?|per|for|to|an?) (?:(?:each|every|one|an?) )?[a-z]+\b)|\b(?:have|got|there(?:'?s| is| are)|from|out of)(?: (?:about|only|just))* (?P<n>\d+(?:\.\d+)?)(?=,? (?:so |and |then )*how many\b|[ .?!]*$)")
_SO_MANY_BOTTLES = re.compile(r"(?<![\w.,/-])(?:(?P<n>\d{1,4}) (?:(?:full|whole|big|small|more) )?(?P<what>bottle|flask|tube|carboy|jug|bag|beaker|aliquot|cylinder|tank|falcon)s? (?:of|with|at|holding|each with|that hold) \d+(?:\.\d+)? ?[a-zµμ]+\b(?: each)?|"
                              r"(?P<n2>\d{1,4}) \d+(?:\.\d+)?[ -]?[a-zµμ]+ (?P<what2>bottle|flask|tube|carboy|jug|bag|beaker|aliquot|cylinder|tank|falcon)s?\b)")
_IT_TAKES = re.compile(r"\bhow many .*\b(?:(?:do|will|would|should|must) (?:i|we) (?:need|have to|want|order|buy|open)|to (?:hold|store|take|keep|get|make|reach|have)|needed|(?:does|do|will|would) (?:it|that|this|they) take)\b")
_FOR_ALL_THAT = re.compile(r"\bhow many [^,]*\bfor(?: (?:my|the|about|around|all|these|those|this|that))* $|\b(?:i|we) (?:need|want)(?: to (?:hold|store|keep|make|have|reach|fill|pour|load|run|plate))?(?: (?:about|around|at least|a total of|all))* $")


def _to_hold(t: str, begins: int) -> bool:
    """Whether all that, which stands at `begins`, has to go into them, so that one that is only partly full counts: "how many 50 milliliter tubes for 1.18 liters", "I need 400
    tips, how many boxes of 96". Not where they come out of it: "I need 20 milliliters a plate and have 510" are 25 plates, and not 26 (2027-01-01)."""
    return _IT_TAKES.search(t) is not None or _FOR_ALL_THAT.search(t[:begins]) is not None and re.search(r"\bdo (?:i|we) get\b", t) is None




def how_many(text: str) -> str:
    """"27, with 1 gram left over.": how many parts of 37 grams a kilo of filament makes. (28, said the model of it, one time out of three.)"""
    t = formulas._plain(text)
    asks = [*_HOW_MANY.finditer(t)]
    if len(asks) != 1 or len(t) > 160 or _OTHER_SUM.search(t) or _NO_THING.match(what := asks[0]["what"]):
        return ""
    heavy = [(m.start(), m.end(), float(m["n"]) * formulas._GRAMS[m["unit"][0]]) for m in formulas._SO_HEAVY.finditer(t)]
    liquid = [(q.start, q.end, q.value * labcalc._VOLUME[q.code]) for q in quickparse._quantities(t) if q.family == "vol"]
    if not heavy and len(liquid) == 1 and (bare := _AND_HAVE.search(t)) is not None:   # ("I need 20 milliliters for each plate and I have 550")
        liquid.append((*bare.span("n" if bare["n"] else "each"), float(bare["n"] or bare["each"]) * labcalc._VOLUME[next(q.code for q in quickparse._quantities(t) if q.family == "vol")]))
    its, bottles = sorted(heavy or liquid), None
    if len(its) == 2 and (bottles := _SO_MANY_BOTTLES.search(t)) is not None:   # ("12 bottles of 750 milliliters": all that is in them)
        at = next((n for n, (a, b, _) in enumerate(its) if bottles.start() < a and b <= bottles.end()), None)
        if at is None or re.match(what, bottles["what"] or bottles["what2"]) or _SO_MANY_BOTTLES.search(t, bottles.end()):
            return ""
        its[at] = (*bottles.span(), its[at][2] * int(bottles["n"] or bottles["n2"]))
    size = next((m for m in (asks[0].span("size"), asks[0].span("of")) if m[0] >= 0), None)   # ("how many 500 mil bottles", "how many doses of 250 milligrams")
    if bool(heavy) == bool(liquid) or len(its) != 2 or figures.left_over(formulas._taken_out(t, *((a, b) for a, b, _ in its))):
        return ""
    # which of the two is one of them: "each plate gets 25", "3.5 per reaction", "a 50 mil tube"
    named = re.escape(what)
    ones = [n for n, (a, b, _) in enumerate(its) if re.search(_ONE_OF_THEM.format(what=named), t[:a] if t[:a].endswith(" ") else t[:a] + " ") or
            re.match(rf"(?: of \w+)? (?:per|an?|each|for (?:each|every|one|an?)|in (?:each|every|an?)) (?:\w+ )?{named}(?:e?s)?\b|[ -]{named}(?:e?s)?\b|(?: in)? (?:each|apiece)(?: one)?(?: [.?!]*)?$", t[b:]) or
            size is not None and size[0] <= a < size[1]]
    if len(ones) != 1:
        return ""
    (_, _, one), (begins, _, much) = its[ones[0]], its[1 - ones[0]]
    if one <= 0 or not 1 <= (n := much / one * (1 + 1e-9)) <= 100_000:
        return ""
    whole = int(n)
    if whole > 200 and (heavy or much - whole * one > 1e-6 * one):   # (seeds by their weight)
        return f"About {labcalc.fmt(n)}."
    if (rest := much - whole * one) <= 1e-6 * one:
        return f"{whole:,}."
    say = (lambda x: formulas._so_heavy(x)) if heavy else (lambda x: labcalc._volume_phrase(x, "L"))
    if _to_hold(t, begins):
        return f"{whole + 1:,}, since {whole:,} {'is' if whole == 1 else 'are'} {say(rest)} short."
    return f"{whole:,}, with {say(rest)} left over."


_PER_ONE = re.compile(r"(?<![\w.])(?P<n>\d{1,6})(?: (?!per\b|an?\b|in\b|on\b|for\b|to\b|and\b)[a-z]+){0,2} (?:per|an?|each|every|(?:in|on|to|for|into|onto) (?:an?|each|every|one)) (?P<what>[a-z]+?)(?:e?s)?\b")
_ONE_HAS = re.compile(r"\b(?:each|every|an?|one|1|the|per) (?:\w+ )?(?P<what>[a-z]+?) (?:gets|takes|holds|has|fits|needs|contains|carries|comes with|is for|of|with|for) (?P<n>\d{1,6})\b")
_THE_SIZE_OF = re.compile(r"\bhow many (?:(?:whole|full|such|of (?:the|my|those|these)) )*(?:(?P<n>\d{1,5})[ -]?(?:(?:well|place|tube|hole|position|cell|pot|slot|sample|plug|count)s?[ -])?(?P<what>[a-z]+?)(?:e?s)?|(?P<what2>[a-z]+?)(?:e?s)? of (?P<n2>\d{1,5}))\b")
_FIT_IN_ONE = re.compile(r"(?<=\d) (?:of them )?(?:will )?fits? (?=(?:in(?:to)?|on(?:to)?) (?:an?|each|every|one|the)\b)")
_WITH_IN_EACH = re.compile(r"\b(with|at|and) (?P<n>\d{1,6}) (?:(?:go|fit|goes|fits) )?in(?:to)? each(?: one)?(?=[ .?!]*$|,)")
_SO_MANY_TIMES = {"duplicate": 2, "duplicates": 2, "triplicate": 3, "triplicates": 3, "quadruplicate": 4, "quadruplicates": 4}
_IN_SO_MANY = re.compile(rf"\b(?:in|as|with|run in) ({'|'.join(_SO_MANY_TIMES)})\b")
_ONE_TAKEN = re.compile(r"\b(?:ladders?|controls?|markers?|blanks?|standards?|empty|and (?:an?|one|1)(?! (?:\w+ )?\w+ (?:has|have|holds?|takes?|fits?|is for|gets?|comes with)\b)|with (?:an?|one|1)|without)\b")   # ("and a ladder on each")
_THEM_ALL = re.compile(r"(?<![\w.])(?P<n>\d{1,7}) (?P<noun>(?:[a-z]+[ -])?[a-z]{3,}s|[a-z]{3,}s?)\b")
_NOT_COUNTED = re.compile(r"\b(?:times|percent|degrees?|(?:milli|micro|nano|pico|kilo|centi)?(?:grams?|lit(?:er|re)s?|met(?:er|re)s?|molar|moles?)|units?|minutes?|hours?|days?|weeks?|months?|years?|seconds?|dollars?|euros?|cents?|volts?|x|od)\b|%|\$")


def how_many_hold(text: str) -> str:
    """"5, since 4 are 16 short.": boxes of 96 tips for 400 samples. ("Four boxes.", said the model, behind a 4.17, and said it again when it was asked
    once more, 2027-01-01.) "30, with 5 left over.": 245 explants at 8 a plate."""
    t = formulas._plain(text)
    asks = [*_HOW_MANY.finditer(t)]
    t = _WITH_IN_EACH.sub(lambda m: f"{m[1]} {m['n']} in each {asks[0]['what'] if asks else ''}", t) if len(asks) == 1 else t
    asks = [*_HOW_MANY.finditer(t)]
    if len(asks) != 1 or len(t) > 160 or _OTHER_SUM.search(_FIT_IN_ONE.sub(" ", t)) or _NOT_COUNTED.search(t) or _ONE_TAKEN.search(t) or _NO_THING.match(what := asks[0]["what"]):
        return ""
    ones = {m.span("n") if m["n"] else m.span("n2"): (m["n"] or m["n2"], m["what"] or m["what2"]) for m in _THE_SIZE_OF.finditer(t)} | \
        {m.span("n"): (m["n"], m["what"]) for p in (_PER_ONE, _ONE_HAS) for m in p.finditer(t)}
    ones = {at: int(n) for at, (n, of) in ones.items() if of.rstrip("s")[:4] == (asks[0]["size"] or asks[0]["what"]).split()[0].rstrip("s")[:4] or of.rstrip("s")[:4] == what.rstrip("s")[:4] or at[0] >= asks[0].start() and at[1] <= asks[0].end() + 8}
    if len(ones) != 1:
        return ""
    [(at, one)] = ones.items()
    rest = f"{t[:at[0]]}{' ' * (at[1] - at[0])}{t[at[1]:]}"
    many, often = [*_THEM_ALL.finditer(rest)], _IN_SO_MANY.search(rest)
    if len(many) != 1 or len(formulas._ANY.findall(rest)) != 1 or figures.words_left(formulas._taken_out(rest, often)) or not one or not (all_ := int(many[0]["n"]) * (_SO_MANY_TIMES[often[1]] if often else 1)):
        return ""
    whole, rest_of_them = divmod(all_, one)
    of_all = f"{all_:,} in all, so " if often else ""
    if not rest_of_them:
        return f"{of_all}{whole:,}."
    if often or _to_hold(t, many[0].start()):
        return f"{of_all}{whole + 1:,}{f", since {whole:,} {'is' if whole == 1 else 'are'} {rest_of_them:,} short" if whole else ''}."
    return f"{whole:,}, with {rest_of_them:,} left over." if whole else ""


_A_SHARE = re.compile(r"\bhow much (?:(?:is|goes|went|was|will be|do i (?:put|get|pour|give)|does|should|can) )*(?:\w+ )?(?:(?:in|into|to|for|on) )?(?:each|every|apiece|per|an?)(?: (?:one|of them|get|(?P<one>[a-z]+)))*[ .?!]*$|\bhow much (?:\w+ )?(?:each|apiece)\b")


def a_share(text: str) -> str:
    """"28.6 milliliters each.": 35 plates from a liter."""
    t = formulas._plain(text)
    if not _A_SHARE.search(t) or len(t) > 160 or _OTHER_SUM.search(re.sub(r"\beach of\b", " ", t)) or re.search(r"\bdollars?\b|\beuros?\b|\$|\bcosts?\b|\bkeep\b|\bhalf\b|\bthirds?\b|\bquarters?\b|\bthen\b|\brest\b|\bdead\b", t):
        return ""
    heavy = [(m.start(), m.end(), float(m["n"]) * formulas._GRAMS[m["unit"][0]]) for m in formulas._SO_HEAVY.finditer(t)]
    liquid = [(q.start, q.end, q.value * labcalc._VOLUME[q.code]) for q in quickparse._quantities(t) if q.family == "vol"]
    if len(its := heavy + liquid) != 1:
        return ""
    rest = formulas._taken_out(t, its[0][:2])
    many = [m for m in _THEM_ALL.finditer(rest) if not _NOT_COUNTED.search(m["noun"])]
    if len(many) != 1 or len(formulas._ANY.findall(rest)) != 1 or not 2 <= int(many[0]["n"]) <= 10_000 or figures.words_left(rest) or re.search(r"\beach\b.*\beach\b|\band (?:an?|one|the) ", t):
        return ""
    share = its[0][2] / int(many[0]["n"])
    return f"{formulas._so_heavy(share) if heavy else labcalc._volume_phrase(share, 'L')} each."


# ── so many of them, with so much in each ──

_IN_ALL = r"(?:in (?:all|total)|altogether|(?:in )?total)"
_ASKS_IN_ALL = re.compile(rf"\bhow (?:much|many (?P<unit>(?:milli|micro)?(?:lit(?:er|re)|gram)s?)(?: of)?)(?: {_IN_ALL})?(?P<what>(?: (?!(?:do|does|did|will|would|should|must|is|are|was|were|in|for|to|i|we|you|it|that|this|they|total|altogether|goes|and|if|have|has|can|could|the|my)\b)[a-z]+){{0,2}})"
                          r"(?P<then>[^.?!]*)")
_POURED = re.compile(r"(?:(?!(?:loading|sample|reaction|stock|running|transfer|blocking|powdered|dry|dried|agar|concentrated)\b)[a-z]+ )?(?:medium|media|buffer|solution|liquid|broth|lb|pbs|volume|water)$|(?:(?:master|reaction|pcr|total) ?)?mix$")
_ONLY_A_MIX = re.compile(r"^(?:reaction|pcr|digest|ligation|prep|sample|lane|assay|gel|transformation)")   # (the buffer of a reaction is a part of it)
_THAT_IT_TAKES = re.compile(rf" ?(?:(?:{_IN_ALL}|(?:do|will|would|did) (?:i|we|they|that) (?:all )?(?:need|use|take|make|come to)|(?:is|are|was|would) (?:that|it|this|they)(?: be)?|should (?:i|we) (?:make|mix|prepare|pour|order)|to (?:make|mix|prepare|order)|it takes?|goes in) ?){{1,3}}$")
_A_MIX_FOR = re.compile(r"^(?:(?:i need|make|give me|i want|and|so|ok|okay|a|the|what'?s the|what is the|total volume (?:of|for)) )*(?:master ?mix|total volume) (?:for|of) ")
_EXTRA = re.compile(r",? ?\b(?:(?:and|plus|with|including|add) )?(?:(?:about|an?|another) )?(?:(?P<percent>\d{1,2}(?:\.\d+)?) ?(?:percent|%)(?: (?:extra|more|spare|on top|overage|excess|surplus|over)\b)|(?<=plus )(?P<percent2>\d{1,2}(?:\.\d+)?) ?(?:percent|%)|"
                    r"(?P<more>\d|an?|one) (?:extra|spare)\b)(?: (?:to be safe|for (?:pipetting|safety|loss(?:es)?)(?: \w+)?))?(?: (?P<of>[a-z]+))?|\b(?P<factor>1\.\d{1,2}) (?:times|x)\b|\b(?:times|x) (?P<factor2>1\.\d{1,2})\b")
_GOES_ON = r"(?:how|what|i|we|do|does|for|to|in|please|and|so|is|that|should|plus|with|including|altogether|total|at|each|per)"
_WELLS = re.compile(r"(?<![\w.])(?:(?P<many>\d{1,3}|an?|one|the|my|this) )?(?P<wells>6|12|24|48|96|384)[ -]wells?(?: (?P<plates>plates?))?\b")
_SO_MANY_THINGS = re.compile(r"(?<![\w.])(?P<n>\d{1,5}) (?P<what>(?:(?!(?:at|of|with|and|or|in|on|for|to|per|each|well|lane|place|hole|slot|channel|day|hour|x)\b)[a-z]+[ -])?[a-z]{2,}(?:s|ice|ish))\b")
_WITH_SO_MANY = re.compile(r",? (?:each )?(?:with|of|holding|containing|has|have|having|that (?:each )?(?:hold|have)|x|times) $")
_IN_EACH_OF = re.compile(r" (?:per|an?|(?:in|on|for) (?:each|every|an?))(?: (?:of|(?P<one>[a-z]+)))?,?(?: (?:and|in|on|for|with|i have|there are))? ?$")
_AT_SO_MUCH = re.compile(r"(?:^| )(?:(?P<at>at|of|@)|(?:each|every|an?|one|1) (?P<one>[a-z]+) (?:gets|takes|needs|holds|wants|has|receives)|(?:which |that |who )?each (?:gets?|takes?|needs?|holds?|wants?|getting|taking|holding|with))(?: (?:about|around|exactly))? $")
_SO_MUCH_EACH = re.compile(r"(?: of (?:(?:the|my) )?(?:[a-z]+ ){0,2}?[a-z]+?)??(?:,? (?P<each>each|apiece|a ?piece)\b(?! of\b)| (?:per|an?|(?:in|into|to|for|on) (?:each|every|one|1|an?)|each|every) (?P<one>of(?= (?:(?:the|my|these|those) )?\d)|(?!of\b)[a-z]+)\b)")
_NOT_ALL_OF_THEM = re.compile(r"\b(?:only|except|but not|without|half of|some of|one of|the other|the rest|left|already|contaminated|instead)\b")
_NOT_JUST_THAT = re.compile(r"\b(?:left|used|already|minus|less|fewer|more|than|lost|lose|gone|another|add(?:ed|ing)?|dilut\w*|stocks?|between|then|twice|half|third|quarter|double|triple|both|first|second|other|next|last|from|can|cost\w*|price|dollars?|"
                            r"days?|weeks?|months?|hours?|minutes?|daily|weekly|every|except|but|instead|without|only|percent|final|powder|dead|broke\w*|threw|spilled|bad|if|or|(?:of|for) each|enough|fits?|changes?)\b|%|\$")


def _said_so_much(value: float, sizes: dict[str, float], unit: str = "") -> str:
    """"412.5 milliliters": with four digits, as 412.5 is not 412; and in the unit they ask for."""
    unit = unit.replace("litre", "liter").rstrip("s") or next((u for u, size in sizes.items() if value >= 0.99995 * size), [*sizes][-1])
    x = float(f"{value / sizes[unit]:.4g}")
    n = f"{x:,.0f}" if x >= 1000 else f"{x:.6f}".rstrip("0").rstrip(".")
    return f"{n} {unit}{'' if n == '1' else 's'}"


def _the_same(one: str, other: str) -> bool:
    """A plate and plates, a dish and dishes."""
    return one.rstrip("s")[:4] == other.split()[-1].rstrip("s")[:4]


def _blanked(t: str, *spans: tuple[int, int]) -> str:
    """The same text with commas where those stood: it stays as long as it was."""
    for a, b in spans:
        t = f"{t[:a]}{',' * (b - a)}{t[b:]}"
    return t


def _so_many(rest: str, begins: int, ends: int) -> tuple[int, str, str, list[tuple[int, int]]] | None:
    """Where the amount from `begins` to `ends` is what each of them gets ("at 25 milliliters", "25 milliliters a plate", "each plate gets 25 milliliters"): how
    many there are, what one of them is called, and if they stand in something, what is counted ("96 tubes", of four racks); and where all that is said."""
    behind, before = _SO_MUCH_EACH.match(rest, ends), _AT_SO_MUCH.search(rest[:begins])
    if behind is None and (before is None or not re.match(rf"$|[.?!]| ?,| (?!each of\b){_GOES_ON}\b", rest[ends:])):
        return None
    its = [(begins, ends), *([behind.span()] if behind else []), *([before.span()] if before else [])]
    rest = _blanked(rest, *(its if before is None or not before["at"] else its[:-1]))
    wells = [*_WELLS.finditer(rest)]
    counted = [m for m in _SO_MANY_THINGS.finditer(_blanked(rest, *(m.span() for m in wells))) if not _NOT_COUNTED.search(m["what"])]
    if wells:
        if len(wells) > 1 or counted or wells[0]["many"] is None and (wells[0]["plates"] or "") != "plate":
            return None
        many, one, of_them = int(wells[0]["wells"]) * (int(n) if (n := wells[0]["many"] or "1").isdigit() else 1), "wells", "wells"
    elif len(counted) == 1:
        many, one, of_them = int(counted[0]["n"]), counted[0]["what"], ""
    elif len(counted) == 2:   # "four racks with 24 tubes each", "24 tubes in each of 4 racks"
        a, b = counted
        between = rest[a.end():b.start()]
        if _WITH_SO_MANY.fullmatch(between):
            inner = b
        elif (m := _IN_EACH_OF.fullmatch(between)) and (m["one"] is None or _the_same(m["one"], b["what"])):
            inner = a
        else:
            return None
        many, one, of_them = int(a["n"]) * int(b["n"]), inner["what"], inner["what"]
    else:
        return None
    named = [m[g] for m, g in ((behind, "one"), (before, "one")) if m and m[g] and m[g] not in ("one", "of")]
    if not 1 < many <= 100_000 or any(not _the_same(n, one) for n in named) or wells and not named:
        return None
    return many, one, of_them, [*its, *(m.span() for m in (*wells, *counted))]


def _with_some_more(extra: re.Match | None, one: str) -> tuple[int, float] | None:
    """(how many more of them, how many percent more). None where it is more of something else: "5 percent more agar"."""
    if extra is None:
        return 0, 0.0
    if (of := extra["of"]) and not (re.fullmatch(_GOES_ON, of) or _the_same(of, one) or of == "one" or extra["percent"] and _POURED.match(of)):
        return None
    return (1 if extra["more"] in ("a", "an", "one") else int(extra["more"])) if extra["more"] else 0, \
        float(extra["percent"] or extra["percent2"] or 0) or 100 * (float(extra["factor"] or extra["factor2"] or 1) - 1)


_IN_LITERS = {"liter": 1.0, "milliliter": 1e-3, "microliter": 1e-6}
_OF_ONE_BATCH = re.compile(r"(?:plate|dish|jar|gel|well|reaction|rxn|pcr|box|magenta|vessel|slant|tray|pot|slab|wash)")   # (bottles and flasks are made up one by one, and a dye goes into each sample)


def for_all(text: str) -> tuple[str, str] | None:
    """A question about so many plates with so much in each, as one about all of it, and what that is: "how much agar for 375 milliliters at 8 grams per liter",
    "For all 15, 375 milliliters". ("For 25 milliliters: weigh out 200 milligrams." was true of one plate, and they had asked for fifteen, 2027-01-01.)"""
    plain = re.sub(r"\s+", " ", quickparse.normalize(quickparse._apart(quickparse.sane(text))))
    t = plain.lower()
    if len(t) != len(plain) or not 12 < len(t) <= 400:
        return None
    extra = [*_EXTRA.finditer(t)]
    more_of_it = (extra[0].start(), extra[0].start("of") if extra[0]["of"] else extra[0].end()) if extra else (0, 0)
    found = quickparse._quantities(t)
    much = [q for q in found if q.family == "vol"]
    if len(extra) > 1 or len(much) != 1:
        return None
    its = _so_many(_blanked(t, more_of_it, *((q.start, q.end) for q in found if q is not much[0])), much[0].start, much[0].end)
    if its is None or not _OF_ONE_BATCH.match(its[1].split()[-1]) or (more := _with_some_more(extra[0] if extra else None, its[1])) is None:
        return None
    many, one, _, where = its
    left = _blanked(t, more_of_it, *where)
    if re.search(rf"\b(?:per|an?|each|every|single|one|1) (?:\w+ )?{re.escape(one.split()[-1].rstrip('s')[:4])}|\b(?:for|in|into|to|of) each\b|\bapiece\b|\bmuch each\b", left) or _NOT_ALL_OF_THEM.search(left):
        return None   # ("how much kanamycin per plate")
    size = much[0].value * labcalc._VOLUME[much[0].code] * (many + more[0]) * (1 + more[1] / 100)
    volume = _said_so_much(size, _IN_LITERS)
    for a, b in sorted({*where, *([more_of_it] if extra else [])}, reverse=True):
        plain = f"{plain[:a]} {volume if (a, b) == where[0] else ''} {plain[b:]}"
    so = f" and {labcalc.fmt(more[1])} percent extra" if more[1] else f" and {more[0]} extra" if more[0] else ""
    plain = re.sub(r"\b(for|in|into|of) +with\b", r"\1", plain)   # ("for 20 plates with 25 mils each")
    return re.sub(r" {2,}", " ", plain).strip(), f"For all {many:,}{so}, {volume}"


def in_all(text: str) -> str:
    """"412.5 milliliters, with 10 percent extra.": medium for 15 plates at 25 milliliters. "144 milliliters, for 96 tubes.": four racks with 24 tubes each at 1.5. (The
    model asked "How much buffer per tube?" of that one, two times out of three, 2027-01-01.)"""
    t = re.sub(r"[ .?!]+$", "", formulas._plain(quickparse._apart(text)))
    asks = _ASKS_IN_ALL.search(t)
    if len(t) > 180 or len(re.findall(r"\bhow (?:much|many)\b", t)) > 1 or asks is None and not _A_MIX_FOR.match(t):
        return ""
    what, then, unit = (asks["what"].strip(), asks["then"].strip(), asks["unit"] or "") if asks else ("mix", "", "")
    rest = _blanked(t, asks.span("unit")) if unit else t
    extra = [*_EXTRA.finditer(rest)]
    if len(extra) > 1:
        return ""
    rest = _blanked(rest, *((m.start(), m.start("of") if m["of"] else m.end()) for m in extra))
    heavy = [(m.start(), m.end(), float(m["n"]) * formulas._GRAMS[m["unit"][0]]) for m in formulas._SO_HEAVY.finditer(rest)]
    heavy += [(m.start(), m.end(), float(m["n"]) * 1e-6) for m in re.finditer(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) ?(?:micrograms?|[uµμ]g)\b(?! ?(?:/|per (?:milli|micro|lit)))", rest)]
    liquid = [(q.start, q.end, q.value * labcalc._VOLUME[q.code]) for q in quickparse._quantities(rest) if q.family == "vol"]
    if len(heavy) + len(liquid) != 1:
        return ""
    begins, ends, each = (heavy or liquid)[0]
    if (its := _so_many(rest, begins, ends)) is None or (some_more := _with_some_more(extra[0] if extra else None, its[1])) is None:
        return ""
    (many, one, of_them, where), (more, percent) = its, some_more
    left = _blanked(rest, *where)
    if figures.left_over(left) or _NOT_JUST_THAT.search(left):
        return ""
    # what they ask for: what is poured, or the very thing that each of them gets so much of
    if what and not (liquid and _POURED.match(what) and (what.endswith(("mix", "volume")) or not _ONLY_A_MIX.match(one.split()[-1])) or re.match(rf" of (?:the |my )?{re.escape(what)}\b", t[ends:])) or \
            asks and not what and not (_THAT_IT_TAKES.match(then) or re.match(r"for \d", then) or re.search(rf"\b{_IN_ALL}\b", t) or unit and re.match(r"(?:for|do|does|in)\b", then)):
        return ""
    much = each * (many + more) * (1 + percent / 100)
    said = _said_so_much(much, _IN_LITERS if liquid else {"kilogram": 1e3, "gram": 1.0, "milligram": 1e-3, "microgram": 1e-6}, unit if liquid or "gram" in unit else "")
    so = [f"for {many:,} {of_them}" if of_them else "", f"with {labcalc.fmt(percent)} percent extra" if percent else f"with {more} extra" if more else ""]
    return ", ".join([said, *filter(None, so)]) + "."


# ── the middle of a row of numbers ──

_MIDDLE = re.compile(r"\b(?P<what>averages?|mean|median)\b(?! (?:of|for) (?:the|my|these|those|all)? ?(?:averages|means|last)\b)")
_WITH_A_UNIT = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?= ?(?P<unit>percent|%|(?:milli|micro|nano|centi|kilo)?(?:grams?|lit(?:er|re)s?|met(?:er|re)s?)|[munµ]?[gl]|cm|mm|colonies|cells|days|hours|minutes|seconds|degrees|plants|seeds)?\b)")


def middle(text: str) -> str:
    """"15.": the average of 12, 15 and 18."""
    t = formulas._plain(text)
    asks = [*_MIDDLE.finditer(t)]
    rows = [m for m in formulas._IN_A_ROW.finditer(t) if len(formulas._ANY.findall(m[0])) > 1]
    if len(asks) != 1 or len(rows) != 1 or len(t) > 300 or re.search(r"\b(?:weighted|moving|geometric|harmonic|without|except|more|less|than|off|sowed|per|and then|times|every|from|to)\b", t):
        return ""
    values = [float(n) for n in re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", rows[0][0])]
    others = formulas._ANY.findall(formulas._taken_out(t, rows[0]))
    if not 2 <= len(values) <= 40 or others and [float(n) for n in others] != [len(values)]:   # ("4 plates have 31, 28, 35 and 30 colonies")
        return ""
    its = statistics.median(values) if asks[0]["what"] == "median" else statistics.fmean(values)
    unit = next(iter({u for m in _WITH_A_UNIT.finditer(f"{rows[0][0]}{t[rows[0].end():][:14]}") if (u := m["unit"])}), "")
    return f"{labcalc.fmt(its)}{f' {unit}' if unit else ''}."


# ── a day so long after another ──

_SO_LONG = re.compile(r"(?<![\w.])(?P<n>\d{1,4}|an?)[ -](?P<unit>day|week|month|fortnight)s?\b")
_ASKS_THE_DAY = re.compile(r"\bwhen(?:'?s| is| are| was| were| do| does| did| will| would| should| can| could)\b|\b(?:what|which) (?:day|date|weekday)\b|\bwhat(?:'?s| is| was| will be) the date\b")
_JUST_THAT_DAY = re.compile(r"\b(?:what|which) (?:day|date|weekday)\b|\bwhat(?:'?s| is| was) the date\b")
_FROM_THERE = re.compile(r" (?P<back>ago|before|earlier than|prior to|ahead of)\b| (?:after|from|since|past)\b")
_IT_WAS_THEN = re.compile(r"\b(?:started|took|sowed|sown|seeded|planted|plated|poured|subcultured|transferred|began|made|inoculated|transformed|went|moved|infected|transformed|fed|was|were|did|got)\b")
_IT_WILL_BE = re.compile(r"\b(?:will|i'?ll|going to|want to|plan\w*|(?:if|when) (?:i|we) (?:start|sow|plate|pour|begin|plant|make|do|infect|transfer|subculture|feed|move|take)|"
                         r"i (?:start|sow|plate|pour|begin|plant|infect|transfer|move) (?:it |them |on |this |that |next ))\b")
_AGAIN = re.compile(r"\bevery\b|\bnext (?:one|time|round|sub ?culture|transfer|passage|feeding)\b|\bdo (?:i|we) \w+ (?:it |them )?next\b")
_TIME_OF_DAY = re.compile(r"\b(?:hours?|minutes?|o'?clock|noon|midnight|[ap]\.?m\.?|morning|evening|tonight|night|half past|quarter)\b|\d:\d")
_NO_SUCH_DAY = re.compile(r"\bhow (?:many|long|old)\b|\bhalf\b|\btwice\b|\bbusiness\b|\bworking\b|\bweekdays\b|\bexcept\b|\bremind\b|\bexpire\w*\b")


def on_what_day(text: str, now: datetime | None = None) -> str:
    """"Monday, January 25th.": a selection of 3 weeks, from Monday. ("It ends on a Monday, three weeks later.", three times out of three, 2027-01-01.)"""
    low, now = formulas._plain(text).strip(), now or datetime.now()
    today, long = now.date(), [*_SO_LONG.finditer(low)]
    if not _ASKS_THE_DAY.search(low) or len(low) > 160 or _TIME_OF_DAY.search(low) or len(long) != 1 or _NO_SUCH_DAY.search(low):
        return ""
    n, unit = 1 if long[0]["n"] in ("a", "an") else int(long[0]["n"]), long[0]["unit"]
    from_there = _FROM_THERE.match(low, long[0].end())
    back = from_there is not None and from_there["back"] is not None
    if not 1 <= n <= 3000 or back and from_there["back"] == "ago" and not _JUST_THAT_DAY.search(low):
        return ""   # ("I started 2 weeks ago, when is it done?")
    rest = formulas._taken_out(low, (long[0].start(), from_there.end() if from_there else long[0].end()))
    todays = re.search(r"\b(?:today|now|this day)\b|\bin $", re.sub(r"\bin +", "in ", rest[:long[0].start()] + " " + rest[long[0].start():]) if not from_there else rest)
    yesterday = re.search(r"\byesterday\b", rest)
    bare = re.sub(r"\b(?:today|now|this day|yesterday|every)\b", " ", rest)
    found = [w for w in times.every(bare, now) if "day" in w.pieces]
    if len(found) + bool(yesterday) > 1 or any(set(w.pieces) != {"day"} or not isinstance(getattr(w.pieces["day"], "day", None), date) for w in found) or \
            formulas._ANY.search(formulas._taken_out(bare, *((w.start, w.end) for w in found))):
        return ""

    def moved(day: date, rounds: int = 1) -> date | None:
        if unit != "month":
            return day + timedelta(days=(-1 if back else 1) * rounds * n * {"day": 1, "week": 7, "fortnight": 14}[unit])
        year, month = divmod(day.year * 12 + day.month - 1 + (-1 if back else 1) * rounds * n, 12)
        try:
            return day.replace(year=year, month=month + 1)
        except ValueError:   # (a month after January 31)
            return None

    if found:
        its, was, will = found[0].pieces["day"], _IT_WAS_THEN.search(rest) is not None, _IT_WILL_BE.search(rest) is not None
        if not its.dated:   # (a day of the week, or "tomorrow")
            if its.day == today and re.search(r"day\b", bare[found[0].start:found[0].end]):
                return ""   # ("On Friday", said on a Friday)
            day = its.day - timedelta(days=7) if was and not will and its.day > today and "tomorrow" not in bare else its.day
        else:   # of this year's and last year's, the one they can mean: what comes of it is near
            days = [d for d in (its.day, None if re.search(r"\b(?:19|20)\d\d\b", bare) else _ago(its.day, now, False)) if d is not None]
            days = [d for d in days if moved(d) is not None and (d <= today or not was or will) and (d >= today or not will or was)]
            if not days:
                return ""
            day = min(days, key=lambda d: abs((moved(d) - today).days) + abs((d - today).days))   # ("21 weeks from February 6th", on January 1: this year's)
    elif yesterday:
        day = today - timedelta(days=1)
    elif todays or from_there and back and from_there["back"] == "ago" or re.search(r"\bin $", low[:long[0].start()]):
        day = today
    else:
        return ""
    rounds, then = 1, moved(day)
    while then is not None and _AGAIN.search(low) and then < today and rounds < 500:
        rounds += 1   # ("every 4 weeks, when is the next one")
        then = moved(day, rounds)
    return f"{then:%A}, {then:%B} {times.nth(then.day)}{'' if abs((then - today).days) < 330 else f', {then.year}'}." if then is not None else ""


# ── what a spectrometer's three numbers say ──

_READ_AT = r"\b(?:a|abs(?:orbance)?|od)[ _-]?(?:at )?{nm}\b(?: ?(?:nm|nanometers?))?(?: (?:is|of|was|at|reads?|=))*[ =:]*(?P<v{nm}>\d+(?:\.\d+)?)(?![\d.]*\d| ?(?:nm|nanom))"


def purity(text: str) -> str:
    """"1.88, 260 over 280.": asked for the ratio, the model said "That's a clean ratio, looks like pure DNA." and not what it is."""
    t = formulas._plain(text)
    if not re.search(r"\bratio\b|\bhow (?:pure|clean)\b|\bpurity\b|\bis (?:it|that|this|my \w+) (?:pure|clean)\b", t):
        return ""
    found = {nm: m for nm in (230, 260, 280) if (m := re.search(_READ_AT.format(nm=nm), t)) is not None}
    if 260 not in found or len(found) < 2 or formulas._ANY.search(re.sub(r"\b260 ?(?:/|over|to|by) ?2[38]0\b", " ", formulas._taken_out(t, *found.values()))):
        return ""
    of = {nm: float(m[f"v{nm}"]) for nm, m in found.items()}
    if min(of.values()) <= 0:
        return ""
    said = " and ".join(f"{labcalc.fmt(of[260] / of[nm])}, 260 over {nm}" for nm in (280, 230) if nm in of)
    return f"{said}. Pure DNA is about 1.8 and pure RNA about 2." if 280 in of else f"{said}. Clean is about 2 or more."


# ── so many from each, so often ──

_A_PERIOD = {"day": 1, "week": 7, "month": 30.4375}
_SO_OFTEN = re.compile(r"(?<![\w.])(?P<n>\d+(?:\.\d+)?) (?P<what>[a-z]+)(?: (?:off|from|of|for|on))? (?:per|an?|each|every|from each|off each) (?P<one>[a-z]+?) (?:every|each|per|an?) "
                       r"(?:(?P<t>\d+) )?(?P<unit>day|week|month)s?\b")
_SO_MANY = re.compile(r"(?<![\w.])(?P<n>\d+) (?P<what>[a-z]+)\b")
_FOR_SO_LONG = re.compile(r"\b(?:in|over|for|after|within|during) (?P<n>\d+) (?P<unit>day|week|month)s?\b")


def so_often(text: str) -> str:
    """"120 cuts: 30 every 2 weeks, 4 times.": 3 from each of 10 plants, over 8 weeks."""
    t = formulas._plain(text)
    rates = [*_SO_OFTEN.finditer(t)]
    if len(rates) != 1 or not re.search(rf"\bhow many(?: \w+)? {re.escape(rates[0]['what'][:-1] or rates[0]['what'])}|\bhow many\b(?! (?:days|weeks|months|times))", t):
        return ""
    rate = rates[0]
    rest = formulas._taken_out(t, rate)
    long = [*_FOR_SO_LONG.finditer(rest)]
    if len(long) != 1:
        return ""
    rest = formulas._taken_out(rest, long[0])
    of_them = [m for m in _SO_MANY.finditer(rest) if m["what"].rstrip("s").startswith(rate["one"].rstrip("s")[:4])]
    if len(of_them) != 1 or formulas._ANY.search(formulas._taken_out(rest, of_them[0])):
        return ""
    each, ours = int(rate["t"] or 1) * _A_PERIOD[rate["unit"]], int(long[0]["n"]) * _A_PERIOD[long[0]["unit"]]
    if rate["unit"] != long[0]["unit"] and "month" in (rate["unit"], long[0]["unit"]) or not each or abs((rounds := ours / each) - round(rounds)) > 1e-9 or rounds < 1:
        return ""   # (five weeks of every two: twice, or three times?)
    at_once, what = float(rate["n"]) * int(of_them[0]["n"]), rate["what"]
    period = f"every {rate['t']} {rate['unit']}s" if int(rate["t"] or 1) > 1 else f"a {rate['unit']}"
    return f"{_exactly(at_once * round(rounds))} {what}: {_exactly(at_once)} {period}, {round(rounds)} times."


# ── the same question, in words a calculator reads ──

_ITS_STOCK_FIRST = re.compile(r"^(?:(?:i have|i've got|my|with|from|a|the) )*(?P<x>\d{1,5}) ?x (?P<name>[a-z][a-z' -]{1,30}?)(?: stock)?(?: solution)?,? how (?:much|many \w+)(?: of (?:it|that))?"
                              r"(?: do (?:i|we) (?:need|add|use|take|put)| to (?:add|use|take|put))?(?: (?:for|in|into|to make|per))+ (?P<much>.+?)[ .?!]*$")
_TWO_FOUR_D = re.compile(r"\b2[ ,.-]*4[ -]*d\b", re.I)


def in_other_words(text: str) -> tuple[str, str]:
    """(the question as the calculators read it, what has to be said before the answer), or "", "".

    "1000x vitamins, how much for 3 liters" as "how much 1000x vitamins for 3 liters". And a stock by weight with a wish in molar, "my NAA stock is 1
    milligram per mil and I want 5 micromolar in a liter", with the stock in molar: of a reagent whose molar mass is in the table."""
    t = formulas._plain(text)
    if len(t) > 200:
        return "", ""
    if m := _ITS_STOCK_FIRST.match(t):
        its = [q for q in quickparse._quantities(m["much"]) if q.family == "vol"]
        if len(its) == 1 and not formulas._ANY.search(formulas._taken_out(m["much"], (its[0].start, its[0].end))):
            return f"how much {m['x']}x {m['name']} for {m['much']}", ""
        return "", ""
    t = _TWO_FOUR_D.sub("2,4-D", t)
    found = quickparse._quantities(t)
    weight, molar, much = ([q for q in found if q.family == family] for family in ("conc_mass", "conc", "vol"))
    if [len(weight), len(molar), len(much)] != [1, 1, 1] or len(found) != 3 or (known := molar_masses.lookup(t)) is None or not known.mw:
        return "", ""
    (_, by_weight), (_, in_molar) = quickparse.measure(weight[0].code), quickparse.measure("mM")
    strong = weight[0].value * by_weight / known.mw / in_molar
    said = f"At {molar_masses.spoken(known)}, {convert._said(weight[0].value, labcalc._word(weight[0].code))} is {formulas._strength(strong, 'mM')}."
    return f"{t[:weight[0].start]}{strong:.9g} millimolar{t[weight[0].end:]}", said


def answer(text: str) -> str:
    """What one of these makes of their numbers, or ""."""
    if len(text) > 300:
        return ""
    from . import counting, third   # (which read with formulas.py, as this does)
    return next((said for one in (since, on_what_day, percent_of, filament, osmolarity, volumes, so_often, how_many, how_many_hold, a_share, in_all, middle, purity, counting.answer, third.answer) if (said := one(text))), "")
