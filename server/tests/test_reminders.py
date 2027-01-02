"""Reminders (reminders.py, followup.py): "Remind me on Friday to order agar."

What these hold:
- what is taken for a reminder, for which time, and what stays a timer or a question (a table of sentences, each looked
  at when it was written, 2026-12-24);
- the list beside the notebook, which people may edit by hand;
- one is told once its time has come: in the conversation that is open, in a gap, never over a lab entry; or else by the
  watch's own check, to one device, until somebody has heard it said; after a restart too, and with the printers' alerts
  off; never with its words written anywhere but in that list;
- how it is asked for, changed, read out and taken back in a conversation, by the clock where they are.
"""

import asyncio
import json
import logging
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402
from test_audit_blind_asks import FastTalk  # noqa: E402

from puck_server import commands, notebook, reminders  # noqa: E402
from puck_server.machines import alerts  # noqa: E402
from puck_server.session import Session  # noqa: E402

WATCH = "02:00:00:00:01:01"

SENTENCES = """
Remind me on Friday to order agar. -> reminder_set(place=on Friday, text=order agar, called=to)
Remind me tomorrow at three to call Jen. -> reminder_set(place=tomorrow at three, text=call Jen, called=to)
Remind me to call Jen at 3 PM. -> reminder_set(place=at 3 PM, text=call Jen, called=to)
Remind me to call Jen tomorrow at 3 PM. -> reminder_set(place=tomorrow at 3 PM, text=call Jen, called=to)
Remind me tomorrow to call Jen at three. -> reminder_set(place=tomorrow at three, text=call Jen, called=to)
Hey Puck, can you remind me on Monday morning to check my plates, the ones in the cold room? -> reminder_set(place=on Monday morning, text=check my plates, the ones in the cold room, called=to)
Remind me to flip the plates at 3 PM -> reminder_set(place=at 3 PM, text=flip the plates, called=to)
On Friday, remind me to order agar. -> reminder_set(place=On Friday, text=order agar, called=to)
Tomorrow at nine remind me to pour plates. -> reminder_set(place=Tomorrow at nine, text=pour plates, called=to)
Set a reminder for Friday to order agar. -> reminder_set(place=for Friday, text=order agar, called=to)
Set a reminder to order agar on Friday. -> reminder_set(place=on Friday, text=order agar, called=to)
Set a reminder for tomorrow at 9 AM: check the shaker. -> reminder_set(place=for tomorrow at 9 AM, text=check the shaker, called=to)
Create a reminder for the plates on Friday. -> reminder_set(place=on Friday, text=the plates, called=about)
Remind me about the seminar on Monday at 2. -> reminder_set(place=on Monday at 2, text=the seminar, called=about)
Remind me that the seminar is at three. -> reminder_ask(text=the seminar is at three, called=that)
Remind me tomorrow that the seminar is at three. -> reminder_set(place=tomorrow, text=the seminar is at three, called=that)
Remind me in three days to check the plates. -> reminder_set(place=in three days, text=check the plates, called=to)
Remind me in ten minutes to check the gel. -> timer_set(seconds=600, label=check the gel)
Remind me in two hours to take the plates out. -> timer_set(seconds=7200, label=take the plates out)
Remind me in 36 hours to spin down the culture. -> reminder_set(place=in 36 hours, text=spin down the culture, called=to)
Remind me to order tips. -> timer_ask(label=order tips, text=In how long?, called=order tips)
Remind me tomorrow. -> reminder_ask(place=tomorrow, called=to)
Remind me tomorrow at nine. -> reminder_ask(place=tomorrow at nine, called=to)
Remind me. -> timer_ask(text=In how long?)
Remind me of that tomorrow. -> reminder_ask(place=tomorrow, called=about)
Remind me again tomorrow. -> reminder_again(place=tomorrow)
Remind me again in an hour. -> timer_set(seconds=3600)
Remind me what EDTA is. -> None
Remind me again how to pour plates. -> None
Remind me, do I heat shock for 45 seconds? -> None
Remind me why we use sorbitol. -> None
Remind me when the gel is done. -> None
Remind me every Friday to order agar. -> reminder_once(text=order agar, called=to)
Remind me every morning at nine to water the plants. -> reminder_once(text=water the plants, called=to)
Remind me to water the plants every morning. -> reminder_once(text=water the plants, called=to)
Don't let me forget to order tips on Monday. -> reminder_set(place=on Monday, text=order tips, called=to)
Don't let me forget my coat. -> None
Make sure I remember to feed the cells on Saturday. -> reminder_set(place=on Saturday, text=feed the cells, called=to)
Tell me tomorrow to order agar. -> reminder_set(place=tomorrow, text=order agar, called=to)
Tell me tomorrow's date. -> None
Tell me about the weather tomorrow. -> None
Ping me at four to stop the digest. -> reminder_set(place=at four, text=stop the digest, called=to)
I need a reminder for Thursday to call the vendor. -> reminder_set(place=for Thursday, text=call the vendor, called=to)
Remind me today to call Jen. -> reminder_ask(label=unsure, text=call Jen, called=to)
Remind me before Friday to order agar. -> reminder_ask(label=unsure, text=order agar, called=to)
Remind me this afternoon to call Jen. -> reminder_ask(label=past, text=call Jen, called=to)
Remind me to store the plates at four. -> timer_ask(text=In how long?, called=store the plates at four)
Remind me tomorrow to spin the samples at four. -> reminder_set(place=tomorrow, text=spin the samples at four, called=to)
Remind me to order agar and tips on Friday. -> reminder_set(place=on Friday, text=order agar and tips, called=to)
Remind me on Friday to order agar and tips. -> reminder_set(place=on Friday, text=order agar and tips, called=to)
Remind me tomorrow I need to order agar. -> reminder_set(place=tomorrow, text=order agar, called=to)
Remind me I need to order agar tomorrow. -> reminder_set(place=tomorrow, text=order agar, called=to)
Remind me tomorrow order agar. -> reminder_set(place=tomorrow, text=order agar, called=to)
What are my reminders? -> reminder_list()
Do I have any reminders? -> reminder_list()
What reminders do I have for tomorrow? -> reminder_list()
Read me my reminders. -> reminder_list()
Any reminders? -> reminder_list()
When's my next reminder? -> reminder_list()
My reminders. -> reminder_list()
What's a good reminder app? -> None
How do reminders work? -> None
What are you going to remind me about? -> reminder_list()
Did I already ask you to nag me about anything later? -> reminder_list()
Did I tell you to remind me about the gel? -> reminder_list()
Is there anything you're supposed to remind me of? -> reminder_list()
is there anything youre meant to remind me about -> reminder_list()
Were you going to remind me about something? -> reminder_list()
Anything you need to remind me about? -> reminder_list()
Did I ask you to remind me about the gel? If not remind me to check it at four. -> reminder_list() + reminder_set(place=at four, text=check it, called=to)
Do I have any reminders? If not, remind me at four to feed the cells. -> reminder_list() + reminder_set(place=at four, text=feed the cells, called=to)
Reminder. -> None
Cancel the reminder about the plates. -> reminder_cancel(label=plates, text=the plates)
Cancel my reminder to order agar. -> reminder_cancel(label=order agar, text=order agar)
Delete the agar reminder. -> reminder_cancel(label=agar, text=agar)
Cancel all my reminders. -> reminder_cancel( every)
Cancel my reminders. -> reminder_cancel( every)
Cancel that reminder. -> reminder_cancel()
Cancel the last reminder. -> reminder_cancel()
Cancel the reminder for Friday. -> reminder_cancel(place=Friday)
Cancel the gel reminder. -> reminder_cancel(label=gel, text=gel)
Don't remind me about the plates. -> reminder_cancel(text=the plates)
You don't need to remind me to order agar. -> reminder_cancel(text=order agar)
Stop reminding me about the plates. -> reminder_cancel(text=the plates)
Forget the reminder about the agar. -> reminder_cancel(label=agar, text=the agar)
Never mind the reminder. -> reminder_cancel()
Move the agar reminder to Monday. -> reminder_move(place=Monday, text=agar)
Move my reminder to 3 PM. -> reminder_move(place=3 PM)
Change the reminder about the plates to tomorrow at noon. -> reminder_move(place=tomorrow at noon, text=the plates)
Postpone the reminder until next week. -> reminder_move(place=next week)
Remind me at the end of the day to turn off the shaker. -> reminder_set(place=at the end of the day, text=turn off the shaker, called=to)
Remind me next week to email the core facility about the sequencing run on Friday. -> reminder_set(place=next week, text=email the core facility about the sequencing run on Friday, called=to)
Remind me on January 5th at 10 to call the supplier. -> reminder_set(place=on January 5th at 10, text=call the supplier, called=to)
Remind me at half past three to take the gel out. -> reminder_set(place=at half past three, text=take the gel out, called=to)
Please remind me to buy milk tonight. -> reminder_set(place=tonight, text=buy milk, called=to)
Remind me to take my pills at 8 in the evening. -> reminder_set(place=at 8 in the evening, text=take my pills, called=to)
Wake me up at 6. -> timer_clock()
Set an alarm for 7. -> timer_ask()
Remind me in 5 minutes. -> timer_set(seconds=300)
Remind me to check on the shaker in the morning. -> reminder_set(place=in the morning, text=check on the shaker, called=to)
I told Dave to remind me on Friday to order agar. -> None
Can you remind me what I said about the plates on Friday? -> None
Could you remind me on Friday, please? -> reminder_ask(place=on Friday, called=to)
Remember to remind me tomorrow to pour plates. -> reminder_set(place=tomorrow, text=pour plates, called=to)
Remind me tomorrow to pause the Prusa. -> reminder_set(place=tomorrow, text=pause the Prusa, called=to)
Remind me tomorrow again. -> reminder_again(place=tomorrow)
Set a timer for 10 minutes and remind me tomorrow to check the plates. -> timer_set(seconds=600) + reminder_set(place=tomorrow, text=check the plates, called=to)
Remind me tomorrow to check the plates and set a timer for 10 minutes. -> reminder_set(place=tomorrow, text=check the plates, called=to) + timer_set(seconds=600)
Remind me tomorrow to check the plates. Set a timer for 10 minutes. -> reminder_set(place=tomorrow, text=check the plates, called=to) + timer_set(seconds=600)
Note that the gel ran well. Remind me on Friday to repeat it. -> note(text=The gel ran well) + reminder_set(place=on Friday, text=repeat it, called=to)
Note that I should remind Dave on Friday about the gel. -> note(text=I should remind Dave on Friday about the gel)
Add tips to my list and remind me tomorrow to order them. -> todo_add(text=tips) + reminder_set(place=tomorrow, text=order them, called=to)
Remind me tomorrow to order agar and on Friday to pour plates. -> reminder_set(place=tomorrow, text=order agar, called=to) + reminder_set(place=on Friday, text=pour plates, called=to)
Remind me tomorrow to order agar and remind me on Friday to pour plates. -> reminder_set(place=tomorrow, text=order agar, called=to) + reminder_set(place=on Friday, text=pour plates, called=to)
What time is it, and remind me tomorrow to call Jen. -> time() + reminder_set(place=tomorrow, text=call Jen, called=to)
Remind me to order agar, and what time is it? -> time() + timer_ask(label=order agar, text=In how long?, called=order agar)
Remind me to order agar and add tips to my list. -> todo_add(text=tips) + timer_ask(label=order agar, text=In how long?, called=order agar)
Remind me on Friday to order agar and check the plates. -> reminder_set(place=on Friday, text=order agar and check the plates, called=to)
Remind me on Friday to check the plates, take a photo and write it down. -> reminder_set(place=on Friday, text=check the plates, take a photo and write it down, called=to)
Remind me on Friday to order agar. What's on my to-do list? -> reminder_set(place=on Friday, text=order agar, called=to) + todo_read()
What are my reminders and timers? -> reminder_list() + timer_query()
Cancel the agar reminder and set one for Friday to order tips. -> reminder_cancel(label=agar, text=agar) + reminder_set(place=for Friday, text=order tips, called=to)
Cancel the reminder about the plates and remind me on Monday to check them. -> reminder_cancel(label=plates, text=the plates) + reminder_set(place=on Monday, text=check them, called=to)
Remind me tomorrow to turn off the shaker and turn on the flashlight. -> reminder_set(place=tomorrow, text=turn off the shaker and turn on the flashlight, called=to)
Remind me in 10 minutes to check the gel and tomorrow to check the plates. -> timer_set(seconds=600, label=check the gel) + reminder_set(place=tomorrow, text=check the plates, called=to)
How long is left, and what are my reminders? -> timer_query() + reminder_list()
Remind me on Friday to order agar. Never mind. -> None
Remind me to call Jen, um, tomorrow at three. -> reminder_set(place=tomorrow at three, text=call Jen, called=to)
We need to autoclave the flasks. Can you remind me in ten minutes? -> timer_set(seconds=600, label=autoclave the flasks)
What was that reminder? -> reminder_list(label=told)
Say that reminder again. -> reminder_list(label=told)
"""


def shown(cmd):
    if cmd is None:
        return "None"
    said = ", ".join(f"{k}={v}" for k, v in vars(cmd).items() if k not in ("kind", "then") and v and v is not True)
    return f"{cmd.kind}({said}{' every' if cmd.every else ''})" + (f" + {shown(cmd.then)}" if cmd.then else "")


class Then(datetime):
    """Twenty to six in the evening, whenever it is looked at: "this afternoon" is over by then, and isn't at midnight."""
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 24, 17, 40)


class Sentences(unittest.TestCase):
    @mock.patch.object(reminders, "datetime", Then)
    def test_each_is_what_it_was_when_it_was_looked_at(self):
        for line in SENTENCES.strip().splitlines():
            said, _, want = line.rpartition(" -> ")
            with self.subTest(said):
                self.assertEqual(shown(commands.parse(said)), want)

    def test_no_amount_of_them_holds_anything_up(self):
        for text in ("remind me " * 180, "remind me to " + "um, " * 400, "I need to " * 150 + ". Remind me tomorrow.",
                     "cancel the reminder " * 90, "no, sorry, wait, " * 100 + "remind me at three",
                     "Remind me tomorrow to " + "call Jen and tomorrow " * 80):
            with quick.at_most(0.8, text[:30]):
                commands.parse(text)


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.now = datetime(2026, 12, 24, 17, 40)

    def text(self):
        return reminders.path().read_text(encoding="utf-8")


class TheList(Folder):
    def test_it_is_a_plain_list(self):
        r, new = reminders.add("order agar.", datetime(2026, 12, 26, 9, 0), self.now)
        self.assertTrue(new)
        self.assertEqual(self.text(), "# Reminders\n\n- [ ] order agar (set 2026-12-24, for 2026-12-26 09:00)\n")
        self.assertEqual(reminders.waiting(), [r])

    def test_the_same_one_is_written_once(self):
        for _ in range(2):
            r, new = reminders.add("Order agar", datetime(2026, 12, 26, 9, 0), self.now)
        self.assertFalse(new)
        self.assertEqual(len(reminders.items()), 1)
        reminders.cancel(r)
        self.assertTrue(reminders.add("Order agar", datetime(2026, 12, 26, 9, 0), self.now)[1], "a cancelled one is gone")

    def test_told_cancelled_and_moved(self):
        a, b, c = (reminders.add(x, datetime(2026, 12, 26, 9, 0), self.now)[0] for x in ("a one", "b one", "c one"))
        reminders.told(a, datetime(2026, 12, 26, 9, 1))
        reminders.cancel(b, self.now)
        reminders.move(c, datetime(2026, 12, 28, 14, 30))
        self.assertEqual(self.text().splitlines()[2:], [
            "- [x] a one (set 2026-12-24, for 2026-12-26 09:00, told 2026-12-26 09:01)",
            "- [x] b one (set 2026-12-24, for 2026-12-26 09:00, cancelled 2026-12-24)",
            "- [ ] c one (set 2026-12-24, for 2026-12-28 14:30)"])
        self.assertEqual([r.text for r in reminders.waiting()], ["c one"])
        self.assertEqual(reminders.last_told(datetime(2026, 12, 26, 10, 0)).text, "a one")

    def test_a_hand_may_have_been_at_it(self):
        reminders.path().parent.mkdir(parents=True, exist_ok=True)
        reminders.path().write_text("# Reminders\n\nmine, all mine\n- [ ] call Jen (for 2026-12-30)\n- [ ] no date at all\n"
                                    "* [ ] pour plates (24 of them) (for 2026-12-29 14:00)\n- [X] done by hand (for 2026-12-29)\n"
                                    "- [ ] never (for 2026-02-31)\n", encoding="utf-8")
        self.assertEqual([(r.text, f"{r.at:%d %H:%M}") for r in reminders.waiting()],
                         [("pour plates (24 of them)", "29 14:00"), ("call Jen", "30 09:00")])
        reminders.cancel(reminders.waiting()[0], self.now)
        self.assertIn("mine, all mine", self.text())
        self.assertIn("* [x] pour plates (24 of them) (for 2026-12-29 14:00, cancelled 2026-12-24)", self.text())

    def test_which_one_is_meant(self):
        for text in ("check the plates", "order agar plates", "call Jen"):
            reminders.add(text, datetime(2026, 12, 26, 9, 0), self.now)
        self.assertEqual([r.text for r in reminders.find("the call to Jen")[1]], ["call Jen"])
        self.assertEqual(reminders.find("plates")[0], "several")
        self.assertEqual(reminders.find("centrifuge"), ("none", []))

    def test_their_words_are_said_to_them(self):
        r, _ = reminders.add("check my plates, and I'm to call Jen", datetime(2026, 12, 26, 9, 0), self.now)
        self.assertEqual(reminders.said(r), "Reminder: check your plates, and you're to call Jen.")


class WhoIsTold(Folder):
    """The alerts' side of it (machines/alerts.py)."""

    def setUp(self):
        super().setUp()
        self.w = alerts.Watcher()
        self.w.starting = True   # (Puck has just started, and no printer has been looked at)
        self.r, _ = reminders.add("order agar", datetime.now() - timedelta(minutes=1))
        self.look()

    def look(self):
        self.w.remind(*reminders.look())

    def test_one_device_and_only_until_it_has_it(self):
        self.assertEqual([a.said() for a in self.w.give(WATCH, names=True)], ["Reminder: order agar."])
        self.assertEqual(len(self.w.give(WATCH, names=True)), 1, "again: it may never have arrived")
        (a,) = self.w.alerts
        self.assertEqual(self.w.has(WATCH, [a.id]), [a.id], "...and it stays on that watch until it is said")
        self.assertEqual(self.w.give(WATCH, names=True) + self.w.give("another", names=True), [])
        self.assertEqual(self.w.reminded(), {self.r.key})
        self.assertEqual(self.w.unheard(), [a])
        self.w.told(WATCH, [a], True)
        self.assertEqual((self.w.unheard(), self.w.has(WATCH, [a.id])), ([], []))

    def test_none_over_a_conversation_that_is_open(self):
        self.assertEqual(self.w.give(WATCH, names=True, talking=True), [])

    def test_also_with_the_printers_alerts_off(self):
        self.w.add("prusa", "done", "The Prusa finished the P4 case.")
        self.w.starting = False
        with mock.patch.dict("os.environ", {alerts.ON_KEY: "0"}):
            self.assertEqual([a.kind for a in self.w.give(WATCH, names=True, printers=False)], ["reminder"])
            self.assertEqual(self.w.every(WATCH), 20)
            self.w.forget()
            self.assertEqual([a.kind for a in self.w.alerts], ["reminder"])

    def test_told_late_it_says_since_when(self):
        r, _ = reminders.add("call Jen", datetime.now() - timedelta(hours=2))
        self.look()
        self.assertEqual(next(a for a in self.w.alerts if a.job == r.key).said(), "Two hours ago, you wanted a reminder: call Jen.")

    def test_a_line_that_is_gone_takes_it_along(self):
        self.w.give(WATCH, names=True)
        reminders.cancel(self.r)
        self.look()
        self.assertEqual(list(self.w.alerts), [])

    def test_a_restart_loses_none_and_writes_no_word_of_it(self):
        self.w.give(WATCH)
        kept = json.dumps(self.w.kept())
        self.assertNotIn("agar", kept)
        again = alerts.Watcher()
        again.take(json.loads(kept))
        self.assertEqual(again.unheard(), [], "not before its words are there")
        reminders.told(self.r)
        again.remind(*reminders.look())
        self.assertEqual([a.said() for a in again.unheard()], ["Reminder: order agar."])
        self.assertEqual(again.give(WATCH), [], "it has it")

    def test_the_watch_asks_more_often_as_one_comes_near(self):
        self.w.told(WATCH, list(self.w.alerts), True)
        self.w.starting = False
        for ahead, every in ((3600 * 5, 300), (900, 60), (40, 42), (3, 10)):
            with self.subTest(ahead), mock.patch.object(reminders, "next_due", lambda now=None: ahead):
                self.assertEqual(self.w.every(WATCH), every)
                with mock.patch.dict("os.environ", {alerts.ON_KEY: "0"}):
                    self.assertEqual(self.w.every(WATCH), every)
        with mock.patch.object(reminders, "next_due", lambda now=None: None), \
                mock.patch.dict("os.environ", {alerts.ON_KEY: "0"}):
            self.assertEqual(self.w.every(WATCH), 0)


class Talk(FastTalk):
    """A conversation on their own watch, or on the puck, with a list of its own."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.w = alerts.Watcher()
        patch = mock.patch.object(alerts, "WATCHER", self.w)
        patch.start()
        self.addCleanup(patch.stop)
        kept = mock.patch.object(alerts, "keep", mock.AsyncMock())
        kept.start()
        self.addCleanup(kept.stop)

    def begin(self, **kw):
        super().begin(**kw)
        self.s.own_key, self.s._mentioned = True, True
        self.ctx.live_sessions = {"test": self.s}

    def listed(self):
        return [r.text for r in reminders.waiting()]

    def times(self):
        return [f"{r.at:%Y-%m-%d %H:%M}" for r in reminders.waiting()]


class InAConversation(Talk):
    async def test_one_is_set_and_its_day_said_back(self):
        said = await self.say("Remind me tomorrow at three to check my plates.")
        self.assertEqual(said, "I'll remind you tomorrow at 3 PM to check your plates.")
        tomorrow = datetime.now() + timedelta(days=1)
        self.assertEqual((self.listed(), self.times()), (["check my plates"], [f"{tomorrow:%Y-%m-%d} 15:00"]))
        self.assertEqual(self.ctx.asked, [], "no model")

    async def test_taken_back_or_put_right_at_once(self):
        await self.say("Remind me tomorrow at three to call Jen.")
        self.assertEqual(await self.say("No, make it four."), "I'll remind you tomorrow at 4 PM to call Jen.")
        self.assertEqual(len(self.listed()), 1)
        self.assertEqual(await self.say("Cancel that."), "Cancelled: call Jen.")
        self.assertEqual(self.listed(), [])

    async def test_when_is_asked_and_a_length_is_a_timer(self):
        self.assertEqual(await self.say("Remind me to order tips and gloves for the hood."), "When?")
        self.assertIn("tomorrow at 9 AM to order tips and gloves for the hood", await self.say("Tomorrow."))
        self.assertEqual(self.listed(), ["order tips and gloves for the hood"])
        self.assertEqual(await self.say("Remind me to flip the gel."), "When?")
        self.assertIn("Timer set for 10 minutes", await self.say("In ten minutes."))
        self.assertEqual(self.running(), [(600, "flip the gel")])
        self.assertEqual(len(self.listed()), 1)

    async def test_what_for_is_asked(self):
        self.assertEqual(await self.say("Remind me tomorrow at noon."), "What should I remind you of?")
        self.assertEqual(await self.say("To order agar, please."), "I'll remind you tomorrow at noon to order agar.")
        await self.say("What time is it?")   # (right behind it, "Remind me tomorrow." would move that one)
        self.assertEqual(await self.say("Remind me tomorrow."), "What should I remind you of?")
        self.assertEqual(await self.say("Never mind."), "Okay, no reminder.")
        self.assertEqual(self.listed(), ["order agar"])

    async def test_a_time_that_is_over_or_not_one(self):
        with mock.patch.object(self.s, "_their_now", lambda: datetime(2026, 12, 24, 17, 40)):
            self.assertEqual(await self.say("Remind me today at 9 AM to call Jen."), "That's already past. When should I remind you?")
            self.assertEqual(await self.say("Never mind."), "Okay, no reminder.")
        self.assertEqual(await self.say("Remind me today to call Jen."), "When exactly?")
        self.assertEqual(await self.say("What time is it?") != "", True)
        self.assertEqual(self.listed(), [])

    async def test_more_than_once_it_cannot(self):
        self.assertEqual(await self.say("Remind me every Friday to order agar."),
                         "I can only remind you once at a time. When first?")
        self.assertIn("to order agar", await self.say("On Friday."))
        self.assertEqual(self.listed(), ["order agar"])

    async def test_read_out(self):
        self.assertEqual(await self.say("What are my reminders?"), "You have no reminders.")
        await self.say("Remind me tomorrow to order agar.")
        self.assertEqual(await self.say("What are my reminders?"), "You have one reminder. Tomorrow at 9 AM: order agar.")
        await self.say("Remind me tomorrow at two to call Jen.")
        await self.say("Set a timer for 10 minutes for the gel.")
        said = await self.say("What are my reminders?")
        self.assertTrue(said.startswith("You have 2 reminders. Tomorrow at 9 AM: order agar. Tomorrow at 2 PM: call Jen."), said)
        self.assertIn("gel", said)

    async def test_which_one(self):
        for what in ("check the plates", "pour the plates", "call Jen"):
            await self.say(f"Remind me tomorrow to {what}.")
        self.assertEqual(await self.say("Cancel the reminder about the plates."), "Which one: check the plates, or pour the plates?")
        self.assertEqual(await self.say("Pour the plates."), "Cancelled: pour the plates.")
        self.assertEqual(await self.say("Move the Jen reminder to noon."), "I'll remind you tomorrow at noon to call Jen.")
        self.assertEqual(await self.say("Cancel all my reminders."), "Cancelled all 2 reminders.")
        self.assertEqual(self.listed(), [])

    async def test_a_timer_may_be_what_they_call_a_reminder(self):
        await self.say("Set a timer for ten minutes for the gel.")
        self.assertIn("ancelled", await self.say("Cancel the gel reminder."))
        self.assertEqual(self.running(), [])
        self.assertEqual(await self.say("Cancel the gel reminder."), "You have no reminders.")

    async def test_in_one_breath_with_something_else(self):
        said = await self.say("Set a timer for 10 minutes and remind me tomorrow to check the plates.")
        self.assertIn("Timer set for 10 minutes", said)
        self.assertIn("I'll remind you tomorrow at 9 AM to check the plates.", said)

    async def test_by_the_clock_where_they_are(self):
        """Three hours behind the box, "at three" is their three."""
        zone = ZoneInfo("Pacific/Honolulu")
        self.s.place = types.SimpleNamespace(zone=lambda: zone)
        said = await self.say("Remind me tomorrow at three to call Jen.")
        self.assertEqual(said, "I'll remind you tomorrow at 3 PM to call Jen.")
        (r,) = reminders.waiting()
        self.assertEqual(r.at.astimezone().astimezone(zone).strftime("%H:%M"), "15:00")
        self.assertEqual(await self.say("What are my reminders?"), "You have one reminder. Tomorrow at 3 PM: call Jen.")

    async def test_the_list_that_cannot_be_written_is_said(self):
        with mock.patch.object(reminders, "_write", side_effect=OSError("full")), self.assertLogs("puck_server", logging.ERROR):
            self.assertEqual(await self.say("Remind me tomorrow to call Jen."), "Sorry, I couldn't get at your reminders.")

    async def test_an_alarm_clock_it_is_not(self):
        self.assertIn("I can't ring at a time of day, but I can remind you then", await self.say("Wake me up at 6."))


class NoReminder(unittest.TestCase):
    def test_what_is_only_a_question(self):
        """"Remind me, what's the date?" was told the date, and then asked "In how long?" (2026-12-31)."""
        for said, kinds in (("Remind me, what's the date?", ["date"]), ("Remind me: what time is it in Tokyo?", ["time"]),
                            ("Hey Puck, remind me, what's on my to-do list?", ["todo_read"]), ("Remind me, how long do I spin plasmids?", []),
                            ("Remind me, how's the weather tomorrow?", ["weather"]), ("Remind me, is there anything waiting for me?", ["fix_list"]),
                            ("Remind me, order agar.", ["timer_ask"]), ("Remind me, tomorrow, to call Jen.", ["reminder_set"]),
                            ("Remind me: when it's nine, call Mira.", ["timer_ask"]), ("Remind me, when did I feed the cells?", ["lookup_own"]),
                            ("Remind me, when the gel is done, to stain it.", None)):
            got = [c.kind for c in commands.parts(commands.parse(said))]
            self.assertEqual(got, got if kinds is None else kinds, said)
            self.assertNotIn("not_done", got, said)


class Told(Talk):
    async def due(self, what="order agar", ago=timedelta(seconds=5)):
        r, _ = reminders.add(what, datetime.now() - ago)
        self.w.remind(*reminders.look())
        return r

    def said(self, s=None, since=0):
        return " ".join(o["text"] for _, k, o in (s or self.s).ws.sent[since:] if k == "json" and o.get("state") == "sentence_start")

    async def settled(self, s=None):
        s = s or self.s
        for _ in range(300):
            await asyncio.sleep(0.01)
            if not s.busy and not s._background:
                return

    async def test_in_the_conversation_that_is_open_once_there_is_a_gap(self):
        await self.due()
        await self.say("What time is it?")
        since = len(self.ws.sent)
        await alerts.tell_open(self.ctx, reminders=True)
        self.assertEqual(self.said(since=since), "", "not right on the heels of an answer")
        self.s._last_words = self.s._last_activity = time.monotonic() - 2
        await alerts.tell_open(self.ctx, reminders=True)
        await self.settled()
        self.assertEqual(self.said(since=since), "Reminder: order agar.")
        self.assertEqual(self.w.unheard(), [])
        self.assertEqual(self.w.give(WATCH), [], "and the watch isn't given it any more")

    async def test_never_over_a_lab_entry_or_a_question(self):
        await self.due()
        await self.say("Start a lab entry.")
        self.s._last_words = self.s._last_activity = time.monotonic() - 30
        self.assertFalse(await self.s.remind(["Reminder: order agar."]))
        await self.s._finish_entry(1, "test")
        await self.say("Set a timer.")   # ("For how long?")
        self.s._last_words = self.s._last_activity = time.monotonic() - 10
        self.assertFalse(await self.s.remind(["Reminder: order agar."]))

    async def test_again_tomorrow_or_in_ten_minutes(self):
        reminders.told(await self.due())
        self.assertEqual(await self.say("Remind me again tomorrow."), "I'll remind you tomorrow at 9 AM to order agar.")
        self.assertIn("Timer set for 10 minutes", await self.say("Remind me again in ten minutes."))
        self.assertEqual(self.running(), [(600, "order agar")])
        self.assertEqual(await self.say("What was that reminder?"), "It was: order agar.")

    async def opened(self, locked=False):
        """The conversation the watch opens for what its check was given."""
        from test_commands import PuckWS
        ids = [a.id for a in self.w.give("test", names=True)]
        ws = PuckWS()
        s = ws.session = Session(ws, self.ctx, "test", own_key=True)
        self.addAsyncCleanup(s.close)
        await s.handle_text(json.dumps({"type": "listen", "state": "start", "mode": "auto", "alert": ids, "locked": locked}))
        await self.settled(s)
        return s

    async def test_the_watch_opens_one_for_it(self):
        await self.due()
        self.ctx.live_sessions = {}
        s = await self.opened()
        self.assertEqual(self.said(s), "Reminder: order agar.")
        self.assertEqual(self.w.unheard(), [], "said: nowhere again")

    async def test_locked_it_keeps_the_words_back_until_the_next(self):
        await self.due()
        s = await self.opened(locked=True)
        self.assertEqual(self.said(s), "You have a reminder. Unlock your watch, and ask me what it was.")
        self.assertEqual(len(self.w.unheard()), 1)
        self.assertNotIn("agar", json.dumps([o for _, k, o in s.ws.sent if k == "json"]))

    async def test_the_loop_ticks_it_off_once_a_device_has_it(self):
        self.ctx.live_sessions = {}
        reminders.add("order agar", datetime.now() + timedelta(seconds=0.2))
        r, _ = reminders.add("call Jen", datetime.now() + timedelta(days=2))
        with mock.patch.object(reminders, "LOOK_EVERY_S", 0.2):
            task = asyncio.create_task(reminders.tend(self.ctx))
            try:
                for _ in range(400):
                    await asyncio.sleep(0.01)
                    quick.real_sleep(0.001)   # (it is due by the real clock, which these waits skip past)
                    if self.w.give("test"):
                        break
                else:
                    self.fail("never given")
                for _ in range(400):
                    await asyncio.sleep(0.01)
                    if [x.text for x in reminders.waiting()] == ["call Jen"]:
                        break
                else:
                    self.fail("never ticked off")
            finally:
                task.cancel()
        self.assertIsNotNone(reminders.last_told())
        reminders.look()
        self.assertAlmostEqual(reminders.next_due(), 2 * 86400, delta=90)

    async def test_no_word_of_it_goes_into_the_journal(self):
        with self.assertLogs("puck_server.machines.alerts", logging.DEBUG) as got, \
                self.assertLogs("puck_server.reminders", logging.DEBUG) as more:
            logging.getLogger("puck_server.machines.alerts").info("x")
            logging.getLogger("puck_server.reminders").info("x")
            await self.due("order the secret agar")
            self.s._last_words = self.s._last_activity = time.monotonic() - 20
            await alerts.tell_open(self.ctx, reminders=True)
            await self.settled()
        self.assertNotIn("secret", " ".join(got.output + more.output))


if __name__ == "__main__":
    unittest.main()
