"""Days and times of day as people say them, read out of a sentence: "tomorrow at three", "on Friday morning", "in two
weeks", "the day after tomorrow at half past nine", "on the 30th". For reminders (reminders.py), and for what a lab entry
says will be done later (entrycheck.py).

By rule, and never by the model, which is no calendar. What can't be told from the words ("before Friday", "later this
week", "today") is no time here, and Puck asks. Whatever is read is said back with its day and AM or PM before anybody
relies on it, so where people mean two things by the same words one reading is taken: "Friday" is the next one ahead,
"next Friday" the one of next week, "at three" is in the afternoon, and "at nine" on another day in the morning.
"""

import re
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

MORNING = time(9)    # a day without a time of day is this hour, or the one they usually make of it (morning)
EARLIEST, LATEST = 7, 23   # "at eight" without AM or PM, today: between these
OF_THE_DAY = {"morning": 9, "early": 9, "lunch": 13, "afternoon": 14, "end": 17, "evening": 18, "night": 20}
_PART_ENDS = {"morning": 12, "early": 12, "lunch": 15, "afternoon": 18, "end": 19, "evening": 22, "night": 24}

_ONES = "one two three four five six seven eight nine".split()
_TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_CARDINAL = {w: n for n, w in enumerate(_ONES + _TEENS, 1)} | _TENS
_NTH_ONES = "first second third fourth fifth sixth seventh eighth ninth".split()
_ORDINAL = {w: n for n, w in enumerate(_NTH_ONES + "tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth "
                                       "seventeenth eighteenth nineteenth".split(), 1)} | {"twentieth": 20, "thirtieth": 30}
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = "january february march april may june july august september october november december".split()


def _any(words) -> str:
    return "(?:" + "|".join(sorted(words, key=len, reverse=True)) + ")"


# 1 to 59, in figures or in words; the 1st to the 31st likewise
_N = rf"(?:\d{{1,2}}(?!\d)|{_any(_TENS)}(?:[ -]{_any(_ONES)})?|{_any(_ONES + _TEENS)})"
_NTH = rf"(?:\d{{1,2}}(?:st|nd|rd|th)|(?:twenty|thirty)[ -]{_any(_NTH_ONES)}|{_any(_ORDINAL)})"
_DAY = _any(_DAYS)
_MONTH = _any(_MONTHS)
_UNIT = r"(?P<unit>day|week|month|fortnight)s?"
_AM_PM = r"(?P<half>[ap])\.?\s?m\b\.?"
# What a bare hour may be followed by. "At 37 degrees", "at 4000 rpm" and "at 4 C" are hours of nothing.
_BEHIND_AN_HOUR = (r"(?=\s*(?:$|[.,;:!?]|(?:to|and|or|for|on|in the|in case|so|that|because|when|if|i|we|today|tomorrow|tonight|this|"
                   r"next|sharp|exactly|please|puck|thanks|thank|about|with|before|after|again|instead|then|remind|can|could|will|"
                   r"would|let|"
                   rf"{_DAY})\b))")


_BEHIND_A_DATE = rf"(?:(?= at )|{_BEHIND_AN_HOUR})"


def _n(words: str) -> int:
    """"twenty-five", "25", "25th", "twenty-fifth" -> 25."""
    w = words.lower()
    if m := re.match(r"\d+", w):
        return int(m[0])
    return sum(_CARDINAL.get(x) or _ORDINAL.get(x) or 0 for x in re.split(r"[ -]", w))


# ---- the pieces a time is made of -------------------------------------------------------------

class _Day(NamedTuple):
    day: date
    part: str = ""
    dated: bool = False   # said as a date ("the 31st", "New Year's Eve"), and not as a day of the week


class _Part(NamedTuple):
    part: str


class _Clock(NamedTuple):
    hour: int
    minute: int
    half: str       # "a", "p", or "" when neither was said; "24" for an hour that needs neither


class _Exactly(NamedTuple):
    after: timedelta


class _Nobody(NamedTuple):
    """A time that can't be told from the words."""


class _Again(NamedTuple):
    """Not one time but many: "every Friday"."""


_NOBODY_KNOWS, _AGAIN = _Nobody(), _Again()


def _next_week(now: datetime) -> date:
    return now.date() + timedelta(days=7 - now.weekday())


def _weekday(m: re.Match, now: datetime) -> "_Day | _Nobody | None":
    if (m["how"] or "").lower().startswith(("before", "after")):
        return _NOBODY_KNOWS
    want = _DAYS.index(m["day"].lower())
    if (m["how"] or "").lower().endswith("next ") or m["later"]:
        return _Day(_next_week(now) + timedelta(days=want))
    return _Day(now.date() + timedelta(days=(want - now.weekday()) % 7))   # (today's own name: _settled looks at the time)


def _in_so_long(m: re.Match, now: datetime) -> "_Day | _Exactly | _Nobody | None":
    unit = m["unit"].lower()
    many = (m["n"] or "").lower()
    if many == "a few":
        n = 3.0
    elif many.startswith("a couple"):
        n = 2.0
    else:
        n = 1.0 if many in ("a", "an", "another") else float(_n(many))
    n += 0.5 if m["and_half"] or m["half_more"] else 0.0
    start = now.date()
    if m["from"] and (name := m["from"].lower()) not in ("now", "today"):
        start += timedelta(days=1 if name == "tomorrow" else (_DAYS.index(name) - now.weekday()) % 7 or 7)
    if unit == "month":
        month = start.month - 1 + int(n)
        year, month = start.year + month // 12, month % 12 + 1
        return _Day(date(year, month, min(start.day, monthrange(year, month)[1])))
    return _Day(start + timedelta(days=round(n * {"day": 1, "week": 7, "fortnight": 14}[unit] + 0.01)))


def _so_many_hours(m: re.Match, now: datetime) -> _Exactly | None:
    many = (m["n"] or "").lower()
    if m["half"]:
        n = 0.5
    else:
        n = 1.0 if many in ("a", "an", "another") else 2.0 if many.startswith("a couple") else float(_n(many))
    n += 0.5 if m["and_half"] or m["half_more"] else 0.0
    after = timedelta(hours=n) if m["unit"].lower().startswith("h") else timedelta(minutes=n)
    return _Exactly(after) if after else None


def _next_weeks(m: re.Match, now: datetime) -> _Day:
    start = _next_week(now)
    if m["day"]:
        return _Day(start + timedelta(days=_DAYS.index(m["day"].lower())))
    where = (m["where"] or "").lower()
    return _Day(start + timedelta(days=4 if "end" in where else 2 if "middle" in where else 0))


def _next_month(m: re.Match, now: datetime) -> _Day:
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return _Day(date(year, month, monthrange(year, month)[1] if "end" in (m["where"] or "").lower() else 1))


def _weekend(m: re.Match, now: datetime) -> "_Day | _Nobody":
    if (m["how"] or "").lower().startswith("after"):
        return _Day(_next_week(now))
    if (m["how"] or "").lower().startswith("before"):
        return _NOBODY_KNOWS
    if (m["how"] or "").lower().endswith("next"):
        return _Day(_next_week(now) + timedelta(days=5))
    return _Day(now.date() + timedelta(days=1 if now.weekday() == 5 else (5 - now.weekday()) % 7))


def _end_of(m: re.Match, now: datetime) -> "_Day | _Nobody":
    if m["what"].lower() == "month":
        return _Day(date(now.year, now.month, monthrange(now.year, now.month)[1]), dated=True)
    return _Day(now.date() + timedelta(days=4 - now.weekday())) if now.weekday() < 4 else _NOBODY_KNOWS


def _of_the_month(m: re.Match, now: datetime) -> "_Day | _Nobody | None":
    """"On the 30th", "December 30th", "the 3rd of January": the next one ahead (today's too: _settled)."""
    n = _n(m["n"])
    if (m["how"] or "").lower().startswith(("before", "after")):
        return _NOBODY_KNOWS
    year, month = now.year, now.month
    if name := m["month"]:
        month = _MONTHS.index(name.lower()) + 1
        if m["year"]:
            year = int(m["year"])
        elif (month, n) < (now.month, now.day):
            year += 1
        return _Day(date(year, month, n), dated=True) if 1 <= n <= monthrange(year, month)[1] else None
    for _ in range(3):   # (the 31st: of the next month that has one)
        if 1 <= n <= monthrange(year, month)[1] and date(year, month, n) >= now.date():
            return _Day(date(year, month, n), dated=True)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return None


def _in_figures(m: re.Match, now: datetime) -> _Day | None:
    """"On 12/30", as it is written where Puck was made: the month first, unless it can't be one."""
    month, n = int(m["a"]), int(m["b"])
    if month > 12:
        month, n = n, month
    if not 1 <= month <= 12:
        return None
    year = now.year + ((month, n) < (now.month, now.day))
    return _Day(date(year, month, n), dated=True) if 1 <= n <= monthrange(year, month)[1] else None


_FEASTS = {"christmas eve": (12, 24), "christmas day": (12, 25), "christmas": (12, 25), "boxing day": (12, 26),
           "new year's eve": (12, 31), "new years eve": (12, 31), "new year's day": (1, 1), "new years day": (1, 1)}


def _feast(m: re.Match, now: datetime) -> "_Day | _Nobody":
    if (m["how"] or "").lower().startswith(("before", "after")):
        return _NOBODY_KNOWS
    month, n = _FEASTS[m["name"].lower().replace("\u2019", "'")]
    return _Day(date(now.year + ((month, n) < (now.month, now.day)), month, n), dated=True)


def _o_clock(m: re.Match, now: datetime) -> _Clock | None:
    hour, minute = _n(m["h"]), _n(m["m"]) if m["m"] else 0
    half = (m["half"] or "").lower()
    if minute > 59 or hour > (12 if half else 24) or half and not hour:
        return None
    return _Clock(hour % 24, minute, half or ("24" if hour > 12 or not hour or re.match(r"0\d", m["h"]) else ""))


def _past_or_to(m: re.Match, now: datetime) -> _Clock | None:
    by = {"half": 30, "quarter": 15}.get(m["by"].lower()) or _n(m["by"])
    hour = _n(m["h"])
    if not 1 <= hour <= 12 or not 1 <= by <= 30 or by == 30 and m["side"].lower() not in ("past", "after"):
        return None
    if by % 5 and not m["minutes"] or not (m["about"] or m["half"]):
        return None   # ("one of two", "2 to 3 days")
    if m["side"].lower() in ("to", "till", "before"):
        hour, by = hour - 1 or 12, 60 - by
    return _Clock(hour, by, (m["half"] or "").lower())


_HOW = (r"(?P<how>(?:(?:on|by|for|until|till|from|before|after|come|around|about) )?(?:the )?"
        r"(?:(?:this )?(?:coming|following) |this |next )?)")
_ABOUT = r"(?:(?:at|by|around|about|for|before|until|till|from|maybe|say|like|exactly|roughly) ){0,2}"
_LEN = (r"(?P<n>a few|a couple(?: of)?|an?|another|" + _N + r")(?P<half_more> and a half)?(?: (?:to|or) (?:an? |" + _N +
        r"))? ?(?:more )?")

# (the longer wording of two that begin alike comes first)
_PIECES: list[tuple[re.Pattern, object]] = [(re.compile(p, re.I), read) for p, read in (
    (r"(?P<n>)(?P<at>\d{4}-\d\d-\d\d[ T]\d\d:\d\d)\b", lambda m, now: datetime.fromisoformat(m["at"])),   # (Puck's own)
    (r"(?:on |by )?the day after tomorrow\b(?!')", lambda m, now: _Day(now.date() + timedelta(days=2))),
    (r"(?:by |for |until |from )?tomorrow\b(?!')", lambda m, now: _Day(now.date() + timedelta(days=1))),
    (r"(?:later )?(?:on )?tonight\b(?!')", lambda m, now: _Day(now.date(), "night")),
    (r"(?:later |by )?this (?P<part>morning|afternoon|evening)\b(?!')", lambda m, now: _Day(now.date(), m["part"].lower())),
    (r"(?:later )?(?:on )?today\b(?!')", lambda m, now: _Day(now.date(), "today")),
    (r"(?:(?:at |by |before )?(?P<where>(?:the )?(?:beginning|start|middle|end) of |early |late )|(?:some ?time )?)"
     rf"next week(?:,? (?:on )?(?P<day>{_DAY}))?\b(?!')", _next_weeks),
    (r"(?:at |by |before )?(?P<where>(?:the )?(?:beginning|start|middle|end) of )?next month\b(?!')", _next_month),
    (r"(?:every|each) (?:(?:other|second|single|third|\w+) )?(?:hour|day|night|morning|afternoon|evening|week|weekday|weekend|month|"
     rf"year|minute|{_DAY})s?\b(?!')", lambda m, now: _AGAIN),
    (r"(?:(?:once|twice) an? (?:day|week|month|hour)|daily|weekly|monthly)\b", lambda m, now: _AGAIN),
    (r"(?:(?:some ?time |later )(?:this|next) (?:week|month)|in the (?:next|coming) (?:few |couple (?:of )?|\w+ )?(?:days?|weeks?|months?)"
     r"|in the new year|(?:(?:after|before) (?:work|breakfast|dinner|supper)|before (?:lunch|(?:i|we) (?:leave|go home)))|at some point|"
     r"some ?time soon|one of these days)\b", lambda m, now: _NOBODY_KNOWS),
    (r"(?:in )?the week after next\b(?!')", lambda m, now: _Day(_next_week(now) + timedelta(days=7))),
    (r"(?:at |by |before )?(?:the )?end of (?:the|this) (?P<what>week|month)\b(?!')", _end_of),
    (r"(?P<how>(?:(?:on|over|at|before|after|for) )?(?:the|this(?: coming)?|next)) weekend\b(?!')", _weekend),
    (rf"{_HOW}{_DAY},? (?:the )?(?P<month>{_MONTH}) (?:the )?(?P<n>{_NTH}|{_N})\b(?:,? (?P<year>20\d\d)\b)?", _of_the_month),
    (rf"{_HOW}{_DAY},? (?:the )?(?P<n>{_NTH})(?: (?:of )?(?P<month>{_MONTH})\b)?(?P<year>){_BEHIND_A_DATE}", _of_the_month),
    (rf"(?:on )?{_DAY}s\b", lambda m, now: _AGAIN),
    (rf"{_HOW}(?P<day>{_DAY})\b(?!')(?P<later>,? next week\b)?", _weekday),
    # "in three days", "a week from Friday", "two weeks from now"
    (rf"(?:in |after )(?:about |around |roughly |another )?{_LEN}{_UNIT}(?P<and_half> and a half)?(?P<from>)\b(?!')(?! (?:from|of)\b)",
     _in_so_long),
    (rf"(?:in )?{_LEN}{_UNIT}(?P<and_half> and a half)? from (?P<from>now|today|tomorrow|{_DAY})\b(?!')", _in_so_long),
    (r"in (?:about |around |another )?(?:(?P<half>half an )|(?P<n>an?|another|a couple of|\d{1,3}(?!\d)|" + _N + r")"
     r"(?P<half_more> and a half)? ?(?:more )?)(?P<unit>hour|minute|min)s?\b(?!')(?P<and_half> and a half)?(?: from now)?",
     _so_many_hours),
    # "on the 30th of December at nine", "December 30th, 2027", "30 December"
    (rf"{_HOW}(?P<n>{_NTH}|{_N}) (?:of )?(?P<month>{_MONTH})\b(?:,? (?P<year>20\d\d)\b)?", _of_the_month),
    (rf"{_HOW}(?P<month>{_MONTH}) (?:the )?(?P<n>{_NTH}|{_N})\b(?:,? (?P<year>20\d\d)\b)?", _of_the_month),
    (rf"(?P<how>(?:on|by|before|after|until|till)) the (?P<n>{_NTH})(?P<month>)(?P<year>){_BEHIND_A_DATE}", _of_the_month),
    (r"(?:on|by|for) (?P<a>\d{1,2})/(?P<b>\d{1,2})\b(?!/)", _in_figures),
    (rf"(?:(?P<how>on|by|before|after|over|for) )?(?P<name>{_any(_FEASTS)})\b", _feast),
    # "at 3:30 PM", "at half past three", "at nine fifteen", "at noon"
    (rf"{_ABOUT}(?P<h>\d{{1,2}})[:.](?P<m>[0-5]\d)(?!\d)(?: ?{_AM_PM}| o'?clock)?", _o_clock),
    (rf"(?P<about>{_ABOUT})(?:a )?(?P<by>half|quarter|{_N})(?P<minutes> minutes?)? (?P<side>past|after|to|till|before) "
     rf"(?P<h>{_N})(?: ?{_AM_PM}| o'?clock\b|{_BEHIND_AN_HOUR})", _past_or_to),
    (rf"{_ABOUT}(?P<h>{_N})[ -](?P<m>{_any(_TENS)}(?:[ -]{_any(_ONES)})?|{_any(_TEENS)}|(?:oh?[ -]){_any(_ONES)}|0[1-9](?!\d)|"
     rf"[1-5]\d(?!\d))(?: ?{_AM_PM}|{_BEHIND_AN_HOUR})", _o_clock),
    (rf"{_ABOUT}(?P<h>{_N})(?P<m>)(?: ?{_AM_PM}| o'?clock\b(?P<h_half>)(?: in the (?P<of>morning|afternoon|evening)|))",
     lambda m, now: _o_clock(m, now) if m["of"] is None else _with_part(m, now)),
    (rf"(?:at|by|around|about|before|until|till) (?:(?:about|around|maybe|like|say|exactly) )?(?P<h>{_N})(?P<m>)(?P<half>){_BEHIND_AN_HOUR}",
     _o_clock),
    (r"(?:at |by |around |before |until )?(?:12 )?(?:noon|midday)\b(?!')", lambda m, now: _Clock(12, 0, "24")),
    (r"(?:at |by |around |before |until )?(?:12 )?midnight\b(?!')", lambda m, now: _Clock(0, 0, "24")),
    # "in the morning", "first thing", "after lunch", "at the end of the day"
    (r"(?:(?:at |by |before )?(?:the )?end of (?:the|my|today's|this)?\s?(?:work(?:ing)? ?)?day|end of day)\b", lambda m, now: _Part("end")),
    (r"(?:right |just )?(?:after|at|around) (?:my |the )?lunch(?: ?time| break)?\b", lambda m, now: _Part("lunch")),
    (r"(?:first thing|bright and early|early)(?: in the morning)?\b", lambda m, now: _Part("early")),
    (r"(?:(?:early|late|later) )?in the (?P<part>morning|afternoon|evening)\b(?!')", lambda m, now: _Part(m["part"].lower())),
    (r"at night\b", lambda m, now: _Part("night")),
)]
# ...and only right behind a day: "tomorrow morning", "Friday night"
_PART_BEHIND = re.compile(r"(?:early |late )?(?P<part>morning|afternoon|evening|night|lunch(?: ?time)?)\b(?!')", re.I)
_WORD = re.compile(r"(?<![\w'\u2019-])[\w][\w'\u2019]*")
_GAP = re.compile(r"[\s,]*(?:(?:on|at)\s+)?")


def _with_part(m: re.Match, now: datetime) -> _Clock | None:
    clock = _o_clock(m, now)
    return clock and clock._replace(half="a" if m["of"].lower() == "morning" else "p")


# ---- a whole time -----------------------------------------------------------------------------

class When(NamedTuple):
    at: datetime | None   # None: they named a time, but which one can't be told (why says how)
    start: int            # where it stands in what was read
    end: int
    why: str = ""         # "past": it is over already. "unsure": "today", "before Friday". "every": "every Friday"
    exact: bool = False   # a length of time ("in 36 hours"), not a day or a time of day
    pieces: dict = {}     # what it was made of ("day", "part", "clock"): never changed, only read

    def seconds(self, now: datetime) -> float:
        """How long until then: the length itself where they named one ("in ten minutes" are 600 seconds, whatever the
        minute it is), for `at` is to the minute."""
        day = self.pieces.get("day")
        return day.after.total_seconds() if isinstance(day, _Exactly) else (self.at - now).total_seconds()


def _read_at(text: str, pos: int, now: datetime, after_a_day: bool):
    if after_a_day and (m := _PART_BEHIND.match(text, pos)):
        part = m["part"].lower()
        return _Part("lunch" if part.startswith("lunch") else part), m.end()
    for pattern, read in _PIECES:
        if (m := pattern.match(text, pos)) and m.end() > pos:
            try:
                piece = read(m, now)
            except (ValueError, OverflowError):   # (the year 99999; there is no such day)
                piece = None
            if piece is not None:
                return piece, m.end()
    return None


def _kind(piece) -> str:
    return {_Part: "part", _Clock: "clock"}.get(type(piece), "day")


def every(text: str, now: datetime) -> list[When]:
    """Every time named in this text, in order."""
    found, at = [], 0
    while m := _WORD.search(text, at):
        first = _read_at(text, m.start(), now, False)
        if first is None:
            at = m.end()
            continue
        pieces, (piece, end) = {_kind(first[0]): first[0]}, first
        while True:   # what stands right behind it belongs to it: "tomorrow" "at three", "Friday" "morning" "at ten"
            behind = _GAP.match(text, end).end()
            if behind == end and end < len(text) or (more := _read_at(text, behind, now, "day" in pieces) or
                                                     _read_at(text, re.match(r"[\s,]*", text[end:]).end() + end, now, False)) is None \
                    or _kind(more[0]) in pieces:
                break
            pieces[_kind(more[0])], end = more[0], more[1]
        found.append(_settled(pieces, m.start(), end, now))
        at = end
    return found


def joined(one: When, other: When, now: datetime) -> When | None:
    """Two that stand apart, "Remind me tomorrow to call Jen at three": the day of one and the hour of the other. None
    when both name a day, or both an hour. (It stands where the first one does.)"""
    if not one.pieces or not other.pieces or {*one.pieces} & {*other.pieces} or one.exact or other.exact:
        return None
    return _settled(one.pieces | other.pieces, one.start, one.end, now)


def on_the_day(when: When, day: date, now: datetime) -> When:
    """Its time of day, on another day."""
    return _settled({**when.pieces, "day": _Day(day)}, when.start, when.end, now)


def _settled(pieces: dict, start: int, end: int, now: datetime) -> When:
    at, why, exact = _worked_out(pieces.get("day"), pieces.get("part"), pieces.get("clock"), now)
    return When(at, start, end, why, exact, pieces)


def morning() -> time:
    from . import usual   # (which reads what they have made of it, with the amounts of their entries: and those read days)
    return usual.known().hour() or MORNING


def _worked_out(day, part: "_Part | None", clock: "_Clock | None", now: datetime) -> tuple[datetime | None, str, bool]:
    """(when it is, why nobody can tell, is it a length of time)"""
    if isinstance(day, datetime):
        return day, "", True
    if isinstance(day, _Exactly):
        # (by the clock that no change of the clocks touches: 36 hours are 36 hours)
        at = datetime.fromtimestamp(now.timestamp() + day.after.total_seconds() + 30).replace(second=0, microsecond=0)
        return at, "", True
    if isinstance(day, (_Nobody, _Again)):
        return None, "unsure" if isinstance(day, _Nobody) else "every", False
    of = part.part if part else day.part if day and day.part != "today" else ""
    if day and not clock and not of and day.part == "today":
        return None, "unsure", False
    on = day.day if day else now.date()
    a_day_ahead = on > now.date()
    if clock is None:
        at = datetime.combine(on, time(OF_THE_DAY[of]) if of else morning())
        if at <= now and on == now.date():
            soon = (now + timedelta(minutes=60)).replace(minute=0, second=0, microsecond=0)
            if of and soon > now and soon.hour < _PART_ENDS[of] and soon.date() == on and (day or of != "morning"):
                at = soon   # ("this afternoon", said at half past two)
        return _ahead(at, now, day)
    hours = _hours(clock, of, a_day_ahead)
    options = [datetime.combine(on, time(h, clock.minute)) + timedelta(days=over) for h, over in hours]
    if len(options) > 1 and not a_day_ahead:
        options = [o for o in options if o > now and EARLIEST <= o.hour <= LATEST] or \
            ([] if day and not _by_its_name(day, now) else
             [datetime.combine(on + timedelta(days=7 if day else 1), time(_hours(clock, of, True)[0][0], clock.minute))])
        if not options:
            return None, "past", False
    return _ahead(options[0], now, day)


def _hours(clock: _Clock, of: str, a_day_ahead: bool) -> list[tuple[int, int]]:
    """The hours of the day this can be, the likeliest first, each with the days it lies over ("tonight at midnight")."""
    h = clock.hour
    if clock.half == "24":
        return [(h, 1 if h < 5 and of in ("night", "evening") else 0)]
    half = clock.half or ("a" if of in ("morning", "early") else "p" if of else "")
    if half:
        if h == 12 and not clock.half and of == "night":
            return [(0, 1)]
        return [(h % 12 + (12 if half == "p" else 0), 0)]
    morning_first = 7 <= h <= 11
    both = [(h % 12, 0), (h % 12 + 12, 0)]
    return (both if morning_first else both[::-1])[:1] if a_day_ahead else sorted(both)


def _by_its_name(day: _Day, now: datetime) -> bool:
    """Is that today only because today is a Thursday, and they said "Thursday"? (Not "on the 31st": what is over on that day isn't
    a week later, as "on December 31st at 11 PM" was, said two minutes to midnight, 2026-12-31.)"""
    return day.day == now.date() and day.part == "" and not day.dated


def _ahead(at: datetime, now: datetime, day: "_Day | None") -> tuple[datetime | None, str, bool]:
    if at <= now:
        if day is None:
            at += timedelta(days=1)
        elif _by_its_name(day, now):
            at += timedelta(days=7)
        else:
            return None, "past", False
    return at, "", False


# ---- said back --------------------------------------------------------------------------------

def nth(n: int) -> str:
    return f"{n}" + ("th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def the_hour(at: datetime) -> str:
    """3 PM, 3:30 PM, noon."""
    if (at.hour, at.minute) == (12, 0):
        return "noon"
    return f"{at.hour % 12 or 12}{f':{at.minute:02d}' if at.minute else ''} {'AM' if at.hour < 12 else 'PM'}"


def aloud(at: datetime, now: datetime) -> str:
    """A time ahead, as it is said: "today at 3 PM", "tomorrow at 9 AM", "on Friday at 9 AM", "on Friday, January 1st at
    9 AM"."""
    days = (at.date() - now.date()).days
    if days in (0, 1):
        return f"{'tomorrow' if days else 'today'} at {the_hour(at)}"
    on = f"on {at:%A}" + (f", {at:%B} {nth(at.day)}" if not 0 <= days <= 6 else "")
    return f"{on}{f', {at.year}' if abs(days) > 300 else ''} at {the_hour(at)}"
