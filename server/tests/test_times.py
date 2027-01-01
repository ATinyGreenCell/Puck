"""times.py: the days and hours in a sentence, read by rule. Every phrase here was looked at when it was written (2026-12-24)."""

import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import times  # noqa: E402

import quick  # noqa: E402

THURSDAY = datetime(2026, 12, 24, 17, 40)
SAID_ON_THURSDAY = """
tomorrow -> Fri 2026-12-25 09:00
tomorrow at three -> Fri 2026-12-25 15:00
tomorrow at nine thirty -> Fri 2026-12-25 09:30
tomorrow morning at ten -> Fri 2026-12-25 10:00
tomorrow at 3 PM -> Fri 2026-12-25 15:00
tomorrow at 3 p.m. to call -> Fri 2026-12-25 15:00
the day after tomorrow -> Sat 2026-12-26 09:00
the day after tomorrow at half past nine -> Sat 2026-12-26 09:30
on Friday -> Fri 2026-12-25 09:00
on Friday at 9 a.m. -> Fri 2026-12-25 09:00
Friday morning -> Fri 2026-12-25 09:00
next Friday -> Fri 2027-01-01 09:00
next Monday at noon -> Mon 2026-12-28 12:00
Monday next week -> Mon 2026-12-28 09:00
this Friday -> Fri 2026-12-25 09:00
on Thursday -> Thu 2026-12-31 09:00
on Thursday at 8 PM -> Thu 2026-12-24 20:00
on Thursday at 5 PM -> Thu 2026-12-31 17:00
in three days -> Sun 2026-12-27 09:00
in 3 days at noon -> Sun 2026-12-27 12:00
in a week -> Thu 2026-12-31 09:00
in two weeks -> Thu 2027-01-07 09:00
in two and a half weeks -> Mon 2027-01-11 09:00
in a week and a half -> Mon 2027-01-04 09:00
in a couple of days -> Sat 2026-12-26 09:00
in a few days -> Sun 2026-12-27 09:00
in 2 to 3 days -> Sat 2026-12-26 09:00
two weeks from now -> Thu 2027-01-07 09:00
a week from Friday -> Fri 2027-01-01 09:00
a week from tomorrow -> Fri 2027-01-01 09:00
in a month -> Sun 2027-01-24 09:00
in two months -> Wed 2027-02-24 09:00
next week -> Mon 2026-12-28 09:00
early next week -> Mon 2026-12-28 09:00
next week Wednesday -> Wed 2026-12-30 09:00
next month -> Fri 2027-01-01 09:00
this weekend -> Sat 2026-12-26 09:00
on the weekend -> Sat 2026-12-26 09:00
after the weekend -> Mon 2026-12-28 09:00
end of the week -> Fri 2026-12-25 09:00
at the end of the month -> Thu 2026-12-31 09:00
on the 30th -> Wed 2026-12-30 09:00
on the 23rd -> Sat 2027-01-23 09:00
on the thirtieth at noon -> Wed 2026-12-30 12:00
on December 30th -> Wed 2026-12-30 09:00
December thirtieth at quarter to four -> Wed 2026-12-30 15:45
on the 3rd of January at ten a.m. -> Sun 2027-01-03 10:00
January 5th, 2027 -> Tue 2027-01-05 09:00
on 12/30 -> Wed 2026-12-30 09:00
at 3 -> Fri 2026-12-25 15:00
at eight -> Thu 2026-12-24 20:00
at 9 -> Thu 2026-12-24 21:00
at 7:15 -> Thu 2026-12-24 19:15
at 15:30 -> Fri 2026-12-25 15:30
at half past seven -> Thu 2026-12-24 19:30
at quarter past nine -> Thu 2026-12-24 21:15
at ten to nine -> Thu 2026-12-24 20:50
at twenty five past eight -> Thu 2026-12-24 20:25
at nine fifteen -> Thu 2026-12-24 21:15
at noon -> Fri 2026-12-25 12:00
at midnight -> Fri 2026-12-25 00:00
tonight -> Thu 2026-12-24 20:00
tonight at nine -> Thu 2026-12-24 21:00
tonight at midnight -> Fri 2026-12-25 00:00
this evening -> Thu 2026-12-24 18:00
this afternoon -> past
this morning -> past
today -> unsure
later today -> unsure
today at 6 -> Thu 2026-12-24 18:00
today at 5 -> past
today at 5 PM -> past
on December 24th at 5 PM -> past
on the 24th at three -> past
on 12/24 at noon -> past
Christmas Eve at 4 PM -> past
on December 24th at 8 PM -> Thu 2026-12-24 20:00
on the 24th at seven -> Thu 2026-12-24 19:00
on December 23rd at 5 PM -> Thu 2027-12-23 17:00
in the morning -> Fri 2026-12-25 09:00
first thing in the morning -> Fri 2026-12-25 09:00
first thing tomorrow -> Fri 2026-12-25 09:00
after lunch -> Fri 2026-12-25 13:00
at the end of the day -> Thu 2026-12-24 18:00
tomorrow after lunch -> Fri 2026-12-25 13:00
in 36 hours -> Sat 2026-12-26 05:40
in 48 hours -> Sat 2026-12-26 17:40
in half an hour -> Thu 2026-12-24 18:10
in an hour and a half -> Thu 2026-12-24 19:10
in 10 minutes -> Thu 2026-12-24 17:50
before Friday -> unsure
later this week -> unsure
on New Year's Day -> Fri 2027-01-01 09:00
after Christmas -> unsure
at 37 degrees -> none
at 4000 rpm -> none
at 4 C -> none
the fifth tube -> none
on the fifth plate -> none
second wash -> none
May 3rd -> Mon 2027-05-03 09:00
may I ask -> none
in the fridge -> none
one of two -> none
for 2 to 3 days -> none
three of them -> none
2026-12-30 09:00 -> Wed 2026-12-30 09:00
"""
TUESDAY = datetime(2026, 12, 22, 10, 5)
SAID_ON_TUESDAY = """
on the following Monday -> Mon 2026-12-28 09:00
by Friday -> Fri 2026-12-25 09:00
by the end of the day -> Tue 2026-12-22 17:00
for Friday at 2 -> Fri 2026-12-25 14:00
until Friday -> Fri 2026-12-25 09:00
the coming Friday -> Fri 2026-12-25 09:00
this coming Friday at 8 -> Fri 2026-12-25 08:00
next weekend -> Sat 2027-01-02 09:00
come Friday -> Fri 2026-12-25 09:00
at three this afternoon -> Tue 2026-12-22 15:00
at 3 tomorrow -> Wed 2026-12-23 15:00
at nine on Friday -> Fri 2026-12-25 09:00
at 9 on the 30th -> Wed 2026-12-30 09:00
Friday at noon -> Fri 2026-12-25 12:00
tomorrow, at three, -> Wed 2026-12-23 15:00
tomorrow night -> Wed 2026-12-23 20:00
Friday night at nine -> Fri 2026-12-25 21:00
at 11 -> Tue 2026-12-22 11:00
at 12 -> Tue 2026-12-22 12:00
at 12 tomorrow -> Wed 2026-12-23 12:00
at 1 -> Tue 2026-12-22 13:00
at 7 -> Tue 2026-12-22 19:00
at 7 tomorrow -> Wed 2026-12-23 07:00
at 6 tomorrow -> Wed 2026-12-23 18:00
at 6 in the morning -> Wed 2026-12-23 06:00
at 6 in the evening -> Tue 2026-12-22 18:00
at 6 o'clock in the evening -> Tue 2026-12-22 18:00
at six o'clock -> Tue 2026-12-22 18:00
six o'clock -> Tue 2026-12-22 18:00
at 9:05 -> Tue 2026-12-22 21:05
at 9 05 -> Tue 2026-12-22 21:05
at nine oh five -> Tue 2026-12-22 21:05
at 14:00 -> Tue 2026-12-22 14:00
at 09:30 -> Wed 2026-12-23 09:30
this afternoon at four -> Tue 2026-12-22 16:00
Remind me on Friday to order agar -> Fri 2026-12-25 09:00
tell Dave about the meeting on Monday -> Mon 2026-12-28 09:00
I put 5 mL in at 3 PM and will check in 2 days -> Tue 2026-12-22 15:00 | Thu 2026-12-24 09:00
We will transform next Tuesday and select one week after that -> Tue 2026-12-29 09:00
I'll pour more plates on the 28th or the 29th -> Mon 2026-12-28 09:00
incubate for 3 days at 28 degrees -> none
stored at 4 -> Tue 2026-12-22 16:00
twenty-first of January -> Thu 2027-01-21 09:00
on the 1st -> Fri 2027-01-01 09:00
on the 31st -> Thu 2026-12-31 09:00
Friday the 1st -> Fri 2027-01-01 09:00
Tuesday, January 5th at 10 -> Tue 2027-01-05 10:00
in 10 days -> Fri 2027-01-01 09:00
10 days -> none
in fourteen days -> Tue 2027-01-05 09:00
a fortnight from now -> Tue 2027-01-05 09:00
in a fortnight -> Tue 2027-01-05 09:00
in 24 hours -> Wed 2026-12-23 10:05
in 72 hours -> Fri 2026-12-25 10:05
in 1 hour -> Tue 2026-12-22 11:05
after work -> unsure
at lunch -> Tue 2026-12-22 13:00
around lunchtime -> Tue 2026-12-22 13:00
around noon -> Tue 2026-12-22 12:00
about 3 PM -> Tue 2026-12-22 15:00
at about three -> Tue 2026-12-22 15:00
at around 3:30 -> Tue 2026-12-22 15:30
3ish -> none
Monday -> Mon 2026-12-28 09:00
Mondays -> every
Monday's plates -> none
every Monday -> every
in the new year -> unsure
sometime next week -> Mon 2026-12-28 09:00
later this month -> unsure
the week after next -> Mon 2027-01-04 09:00
in the next few days -> unsure
tomorrow's gel -> none
"""


class Phrases(unittest.TestCase):
    def each(self, table, now):
        for line in table.strip().splitlines():
            phrase, _, want = line.partition(" -> ")
            with self.subTest(phrase):
                got = [f"{w.at:%a %Y-%m-%d %H:%M}" if w.at else w.why for w in times.every(phrase, now)]
                self.assertEqual(" | ".join(got) or "none", want)

    def test_on_a_thursday_evening(self):
        self.each(SAID_ON_THURSDAY, THURSDAY)

    def test_on_a_tuesday_morning(self):
        self.each(SAID_ON_TUESDAY, TUESDAY)

    def test_where_it_stands_is_told(self):
        text = "Then, tomorrow at three, call Jen."
        (when,) = times.every(text, TUESDAY)
        self.assertEqual(text[when.start:when.end], "tomorrow at three")

    def test_nothing_is_read_out_of_no_time_at_all(self):
        for text in ("", "   ", "The gel ran at 120 volts for 40 minutes.", "I added 5 of the 7 tubes to the second rack.",
                     "It's about a third of the plate.", "Sunday's plates are contaminated.", "Mark the first lane."):
            with self.subTest(text):
                self.assertEqual([w for w in times.every(text, TUESDAY) if w.at], [])


class TheLastOfTheMonth(unittest.TestCase):
    """An hour that is over on the day they name is not one a week later, as it was until 2026-12-31: only a weekday comes round so soon."""

    def test_late_on_new_years_eve(self):
        late = datetime(2026, 12, 31, 23, 58)
        for phrase, want in (("on December 31st at 11 PM", "past"), ("on the 31st at 3 PM", "past"), ("New Year's Eve at ten", "past"), ("at the end of the month at noon", "past"),
                             ("on Thursday at 11 PM", "2027-01-07 23:00"), ("on the 1st at 10 AM", "2027-01-01 10:00"), ("New Year's Day at noon", "2027-01-01 12:00"),
                             ("on January 2nd at noon", "2027-01-02 12:00"), ("tomorrow at nine", "2027-01-01 09:00"), ("in an hour", "2027-01-01 00:58")):
            with self.subTest(phrase):
                (when,) = times.every(phrase, late)
                self.assertEqual(f"{when.at:%Y-%m-%d %H:%M}" if when.at else when.why, want)


class SaidBack(unittest.TestCase):
    def test_a_time_is_said_as_people_say_it(self):
        for at, said in ((datetime(2026, 12, 24, 20, 0), "today at 8 PM"), (datetime(2026, 12, 25, 9, 0), "tomorrow at 9 AM"),
                         (datetime(2026, 12, 25, 12, 0), "tomorrow at noon"), (datetime(2026, 12, 28, 9, 30), "on Monday at 9:30 AM"),
                         (datetime(2027, 1, 5, 15, 0), "on Tuesday, January 5th at 3 PM")):
            with self.subTest(said):
                self.assertEqual(times.aloud(at, THURSDAY), said)

    def test_what_is_said_is_read_as_the_same_time(self):
        """ "I'll remind you ...", heard back and repeated, is the time it was."""
        for day in range(1, 40):
            for hour, minute in ((7, 0), (9, 30), (12, 0), (15, 0), (20, 45)):
                at = datetime(2026, 12, 24).replace(hour=hour, minute=minute) + (datetime(2026, 1, 2) - datetime(2026, 1, 1)) * day
                (when,) = times.every(times.aloud(at, THURSDAY), THURSDAY)
                self.assertEqual(when.at, at, times.aloud(at, THURSDAY))


class NoAmountOfIt(unittest.TestCase):
    def test_holds_anything_up(self):
        for text in ("at three " * 300, "in two and a half " * 200, "on Friday, " * 300, "the first of the " * 200, "1 " * 1500,
                     "tomorrow at " * 200, "twenty " * 400):
            with quick.at_most(0.6, text[:30]):
                times.every(text, TUESDAY)


if __name__ == "__main__":
    unittest.main()
