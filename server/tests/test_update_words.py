"""What people say about the watch app's own update (puck_server/update_words.py), out of the blue and right after the watch has
said that it updates."""
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from puck_server import commands, times, update_words, updating

NOW, LATER = commands.Command("update_now"), commands.Command("update_later")
SATURDAY = datetime(2026, 12, 26, 15, 40)
NIGHT, NEW_YEAR = datetime(2026, 12, 26, 23, 40), datetime(2027, 1, 1, 1, 20)


def till(cmd, now=SATURDAY) -> str:
    """When it goes in at the earliest: "Sat 17:00"."""
    at, said = updating.put_off(cmd, now)
    return f"{at:%a %H:%M}" if at is not None else said


class OutOfTheBlue(unittest.TestCase):
    """...where it has to be named."""
    NOW = ("Update yourself.", "Update.", "Update Puck.", "Self-update.", "Puck, update now.", "Can you update yourself?", "Install the update.",
           "Do the update now, please.", "Go ahead and update.", "Okay, update.", "Put the update in.", "Get the update.", "Download the update.",
           "Update your software.", "Update my watch app.", "Hey Puck, update yourself.", "Update to the latest version.", "Do an update.",
           "Install the new version.", "Upgrade yourself.", "Start updating.", "Go update yourself.", "It's okay to update.", "Update the app.",
           "Update to version 1.13.", "Update to 1.13.0.", "Would you please update your software now?", "You should update.", "No, update now.",
           "I want you to update yourself.", "Update yourself as soon as you can.", "Update today.", "Don't skip the update.", "I'm done, update now.",
           "I want the update now.", "Let the update go in.", "Try the update again.", "Resume the update.", "Restart and update.", "I changed my mind, update now.",
           "Now's a good time to update.", "I don't need you right now, update yourself.")
    LATER = ("Skip the update.", "Don't update now.", "No updates now.", "Not the update now.", "Update later.", "The update can wait.",
             "Can you update later?", "I don't want to update now.", "Update when I'm done.", "Stop updating.", "Cancel the update.",
             "Hold off on the update, I need you now.", "Let's update later.", "Don't update yourself.", "Postpone the update.",
             "Update later today.", "Update when I leave.", "Update when I'm not using you.", "When I'm done, update yourself.", "Can the update wait?",
             "Ignore the update.", "Don't update until I'm done.", "Don't update right now, I'm busy.", "Wait with the update.", "Put the update off.",
             "Don't update while I'm working.", "Update after work.", "Update after this protocol.", "Update before I leave.", "Don't forget to update.", "Turn off the updates.",
             "Update before five.", "Update in a bit.", "Can you update when I go to bed?", "Skip the update and go on.", "This is not a good time to update.",
             "I don't need the update.", "Don't update yet.", "Don't do the update yet.")
    AT = {"Update tonight.": "Sat 20:00", "Update yourself tonight at nine.": "Sat 21:00", "Don't update until tomorrow.": "Sun 09:00",
          "Postpone the update until 8 PM.": "Sat 20:00", "Do the update in an hour.": "Sat 16:40", "Update after 5 PM.": "Sat 17:00",
          "Update after five.": "Sat 17:00", "Don't update until after five.": "Sat 17:00", "Postpone the update for an hour.": "Sat 16:40",
          "Delay the update by two hours.": "Sat 17:40", "Delay the update an hour.": "Sat 16:40", "Update overnight.": "Sat 23:00",
          "Not tonight, update tomorrow morning.": "Sun 09:00", "Save the update for tonight.": "Sat 20:00", "Don't update before Monday.": "Mon 09:00",
          "Don't update for two hours.": "Sat 17:40", "Update on Monday at 7 AM.": "Mon 07:00"}
    NOT_THEN = {"Don't update tonight.": "Sun 06:00", "Don't update today.": "Sun 06:00", "Skip the update for today.": "Sun 06:00",
                "No updates tomorrow.": "Mon 06:00", "Skip the update tonight.": "Sun 06:00", "Never update at night.": "Sun 06:00",
                "Don't update this afternoon.": "Sat 18:00", "Don't update tomorrow morning.": "Sun 12:00", "Don't update this evening.": "Sun 06:00",
                "I don't want to update on Monday.": "Tue 06:00", "No update this weekend.": "Mon 06:00", "Update, but not tonight.": "Sun 06:00",
                "Don't update at eight.": "Sat 21:00",
                # (of more than one, the last)
                "Don't update today or tomorrow.": "Mon 06:00", "Don't update today and tomorrow.": "Mon 06:00", "Don't update tomorrow or today.": "Mon 06:00",
                "Don't update this afternoon or tonight.": "Sun 06:00", "Update, but not today or tomorrow.": "Mon 06:00",
                "Don't update now or tonight.": "Sun 06:00"}
    OTHERS = ("Update the notebook.", "Update me on the print.", "Update the note.", "The update.", "Update the protocol.", "I'll update you later.",
              "Any updates on the callus experiment?", "Is there an update for the OT-2?", "Update the timer to ten minutes.", "Make the updates.",
              "Update my to-do list.", "Don't forget to update the freezer list.", "Update the firmware on the printer.", "Not now.", "Tonight.",
              "Any updates?", "Is there an update?", "Do you update yourself?", "I updated the protocol yesterday.", "Update?", "Updates?",
              "I need to update the software.", "Let's update the system.", "We should update the firmware.", "Get the new version of the protocol.",
              "Should I update you?", "Did the update go in?", "When will you update?", "What's in the update?", "Can you download updates by yourself?",
              "Don't update after five.", "Don't update today or after five.", "Update every Friday.", "What does the update do?", "Install the new pump.", "Is this the latest version?", "I want an update.", "I want the update on the gel.",
              "Restart and update the notebook.", "Try the update on the other robot.", "Is this a good time to update?")
    ASKED = {"Should I update you?": "about_firmware", "Did the update go in?": "about_firmware", "Did the update work?": "about_firmware",
             "Has the update worked?": "about_firmware", "When will you update?": "about_firmware",
             "Update?": "about_firmware", "Update the software.": "about_firmware", "Have you updated yourself?": "about_firmware", "What's in the update?": "whats_new",
             "What does the update do?": "whats_new", "Do I need to update you?": "about_firmware", "What is in the new version?": "whats_new"}

    def test_an_order_that_names_it(self):
        for want, texts in ((NOW, self.NOW), (LATER, self.LATER)):
            for text in texts:
                with self.subTest(text):
                    self.assertEqual(commands.parse(text), want)

    def test_with_a_time(self):
        for want, label in ((self.AT, ""), (self.NOT_THEN, update_words.NOT_THEN)):
            for text, when in want.items():
                with self.subTest(text):
                    cmd = update_words.parse(text, text, SATURDAY)
                    self.assertEqual((cmd.kind, cmd.label, till(cmd)), ("update_later", label, when))

    def test_what_is_no_order_of_that_kind(self):
        for text in self.OTHERS:
            with self.subTest(text):
                self.assertFalse(getattr(commands.parse(text), "kind", "").startswith("update_"), commands.parse(text))
        for text, kind in self.ASKED.items():
            with self.subTest(text):
                self.assertEqual(getattr(commands.parse(text), "kind", ""), kind)

    def test_what_else_they_want_with_it(self):
        self.assertEqual([c.kind for c in commands.parts(commands.parse("Update later, and set a timer for five minutes."))], ["update_later", "timer_set"])


class RightBehindIt(unittest.TestCase):
    """...where it needn't."""
    YES = ("Okay.", "Yes, go ahead.", "Do it.", "Okay, thanks.", "Sure.", "Yes please.", "Oh, okay.", "Okay then.", "Go for it.", "Yes, you can.",
           "That's fine.", "No problem.", "Okay, quickly.", "Yes, do it now.", "Hey Puck, okay.", "I guess so.", "Fine by me.", "Okay, update.",
           # (it is what they settle on that counts)
           "No, do it now.", "No, go ahead.", "Never mind, go ahead.", "Not now... okay, do it.", "Don't wait.", "Don't cancel it.", "Can you do it now?")
    NO = ("Not now.", "No, not now.", "Later.", "Maybe later.", "I need you now.", "I need you right now!", "Wait.", "No.",
          "Hold on, I need to ask you something.", "I have a question.", "Not now, I'm busy.", "Do it later.", "Stop.", "Skip it.",
          "I need Puck now.", "I need you for something.", "No no no.", "Okay, not now.", "Never mind.", "In a minute.", "That can wait.",
          "Give me a minute.", "Wait a minute.", "I'm working.", "Can it wait?", "Hold on a second.", "Let me finish this first.", "No thank you.",
          "Okay, forget it.", "Okay, cancel.", "Okay, cancel that.", "Okay, stop.", "Okay, do it later.", "Okay, do it when I'm done.", "When I'm done.",
          "Yes, but not now.", "Yes, but later.", "Yeah, no.", "Sure, later.", "No, don't do it.", "Not until I'm done.", "When I'm done, do it.",
          "Not while I'm pipetting.", "I'm in the middle of something.", "Just a second.", "Remind me later.", "Do it after this.", "Not know.",
          "Not yet.", "Don't do it yet.", "Don't update yet.")
    AT = {"Tonight.": "Sat 20:00", "In an hour.": "Sat 16:40", "Not now, tonight.": "Sat 20:00", "No, do it tomorrow morning.": "Sun 09:00",
          "Not now but tonight.": "Sat 20:00", "Don't do it now, do it tonight.": "Sat 20:00", "Not today, but tomorrow.": "Sun 09:00",
          "Not today or tomorrow, on Monday.": "Mon 09:00",
          "Later tonight.": "Sat 20:00", "Okay, do it tonight.": "Sat 20:00", "Not before five.": "Sat 17:00", "Not until tonight.": "Sat 20:00",
          "Give me ten minutes.": "Sat 15:50", "Not for another hour.": "Sat 16:40", "Yes, but tonight.": "Sat 20:00", "Remind me tomorrow.": "Sun 09:00",
          "No, tonight.": "Sat 20:00", "Don't. Tonight.": "Sat 20:00", "Skip it, tomorrow.": "Sun 09:00", "After five.": "Sat 17:00", "Can you do it tonight?": "Sat 20:00"}
    NOT_THEN = {"Not tonight.": "Sun 06:00", "Not today.": "Sun 06:00", "Okay, but not today.": "Sun 06:00", "Don't do it tonight.": "Sun 06:00",
                "Skip it for today.": "Sun 06:00", "Not on Monday.": "Tue 06:00", "Not today or tomorrow.": "Mon 06:00", "Not tonight or tomorrow.": "Mon 06:00",
                "No, not today and not tomorrow.": "Mon 06:00", "Not now or tonight.": "Sun 06:00", "Don't do it now or tonight.": "Sun 06:00",
                "Not right now, or tomorrow.": "Mon 06:00", "Not now and not tonight.": "Sun 06:00"}
    NOTHING = ("What time is it?", "No, in London.", "I need you to set a timer.", "Set a timer for five minutes.", "Puck.", "Thank you.",
               "Now.", "Wait, what?", "I need the pressure.", "Start the gel timer.", "I want tips on the list.", "", "Okay?", "Yes?", "Yes, but...",
               "Okay, so...", "No, the gel one.", "Fifteen minutes.", "And after that?", "Not.", "Yes, 4.26.", "I need to go now.", "Start it again.",
               "Okay, forget what I just said.", "Don't forget what I said.", "I need a timer.", "Do this first.", "Never mind. How do I make TAE?", "For half an hour.", "You can just", "Tomorrow or Monday?",
               # (before, then? The model asks)
               "Not after five.", "Not today or after five.")

    def test_yes_and_no(self):
        for want, texts in ((NOW, self.YES), (LATER, self.NO), (None, self.NOTHING)):
            for text in texts:
                with self.subTest(text):
                    self.assertEqual(update_words.answer(text), want)

    def test_with_a_time(self):
        for want, label in ((self.AT, ""), (self.NOT_THEN, update_words.NOT_THEN)):
            for text, when in want.items():
                with self.subTest(text):
                    cmd = update_words.answer(text, SATURDAY)
                    self.assertEqual((cmd.kind, cmd.label, till(cmd)), ("update_later", label, when))

    def test_late_at_night(self):
        for now, text, when in ((NIGHT, "Not tonight.", "Sun 06:00"), (NEW_YEAR, "Not tonight.", "Fri 06:00"), (NEW_YEAR, "Not today.", "Fri 06:00"),
                                (NIGHT, "Tonight.", ""), (NIGHT, "Overnight.", ""), (NIGHT, "Not this afternoon.", ""),
                                (NEW_YEAR, "Not tomorrow.", "Sun 06:00")):
            with self.subTest(text, now=now):
                cmd = update_words.answer(text, now)
                self.assertEqual((cmd.kind, till(cmd, now)), ("update_later", when))


class NotThat(unittest.TestCase):
    """"I don't want to do it now." was read as "I don't want to" and "do it now", and the second counted: it went in."""
    NOTS = ("Don't", "Do not", "Please don't", "No, don't", "I don't want to", "I don't want you to", "Let's not", "You don't have to", "You don't need to",
            "No need to", "I'd rather not", "I'd rather you didn't", "Can you not", "Could you not", "Never", "Not", "You shouldn't", "Don't you dare")
    ORDERS = ("do it", "do it now", "do that right now", "install it", "download it", "get it", "go ahead", "go on", "start", "put it in", "continue",
              "download the latest", "install the new version", "update", "update now", "do the update", "install the update now", "go ahead with the update",
              "update yourself")

    def test_no_order_with_a_not_in_front_is_a_yes(self):
        for no in self.NOTS:
            for order in self.ORDERS:
                for text in (f"{no} {order}.", f"{no} {order}, please.", f"Okay, {no[0].lower() + no[1:]} {order}."):
                    for read in (update_words.answer, update_words.follows, *([commands.parse] if "update" in order else [])):
                        self.assertNotEqual(getattr(read(text), "kind", ""), "update_now", f"{text} {read.__name__}")
                self.assertEqual(update_words.answer(f"{no} {order}."), LATER, f"{no} {order}")

    def test_nor_an_okay(self):
        for text in ("Not okay.", "Not sure.", "Not good.", "Not fine.", "Can you not?", "Don't you dare.", "Absolutely not.", "Of course not.",
                     "Definitely not, thanks.", "Okay, not.", "No go.", "No chance.", "You cannot do that now.", "This is not a good time.", "Not a good time.",
                     "This is not a good time to do it.", "It isn't the right moment.", "Bad timing."):
            with self.subTest(text):
                self.assertEqual(update_words.answer(text), LATER)

    def test_a_no_and_what_puck_is_to_go_on_with(self):
        """"Skip the update and continue." put it in."""
        noes = ("Skip the update", "Cancel the update", "Don't update", "The update can wait", "Not now", "Skip it", "Forget that", "That can wait",
                "I need you now", "I have a question", "I'm busy", "Wait", "Hold on", "Leave it")
        for no in noes:
            for on in ("go on", "continue", "carry on", "let's go", "hurry up", "be quick", "go ahead", "go", "okay", "start"):
                for text in (f"{no}, {on}.", f"{no}. {on.capitalize()}.", f"{no} and {on}."):
                    self.assertEqual(update_words.answer(text), LATER, text)
        for text in ("No, go on.", "Never mind, continue.", "No, let's go.", "No. Go!", "Not now! Go!"):
            self.assertEqual(update_words.answer(text), LATER, text)

    def test_need_me_now(self):
        """...stands on the screen."""
        for text in ("No, go ahead.", "Never mind, go ahead.", "No, I don't need you.", "I don't need you right now.", "I'm not using you.",
                     "I'm free now, you can update.", "Go ahead.", "Go on.", "Let's go."):
            self.assertEqual(update_words.answer(text), NOW, text)

    def test_what_they_settle_on_still_counts(self):
        for text in ("No, don't. Okay, do it.", "Don't wait, do it.", "Don't stop.", "No, do it now."):
            with self.subTest(text):
                self.assertEqual(update_words.answer(text), NOW)
        for text in ("Don't do it now, do it tonight.", "I don't want to do it now, do it tonight."):
            with self.subTest(text):
                self.assertEqual(till(update_words.answer(text, SATURDAY)), "Sat 20:00")


class RightBehindPucksOwn(unittest.TestCase):
    """..."A newer one, 1.13.0, goes in by itself when you aren't using me.": nobody has asked them anything."""
    NOW = ("Download latest.", "Download it.", "Download the latest one.", "Install it.", "Go get it.", "Get the latest version.", "Put the new one in.",
           "Can you install it now?", "Yes, download it.", "Do it now.", "Go ahead.", "Okay, do it.", "Let's do it.", "Update.")
    LATER = ("Later.", "Skip it.", "Do it later.", "When I'm done.")
    NOTHING = ("Okay.", "Okay, thanks.", "Good.", "Yes.", "No.", "Never mind.", "Stop.", "Go on.", "Continue.", "Start.", "Wait.", "I have a question.",
               "I'm busy.", "Tonight.", "Get the gel.", "Get it out of the freezer.", "Install the new column.", "Download the paper.",
               "Get the latest version of the protocol.", "Download it to the notebook.", "What's new in it?")

    def test_only_what_is_an_order(self):
        for want, texts in ((NOW, self.NOW), (LATER, self.LATER), (None, self.NOTHING)):
            for text in texts:
                with self.subTest(text):
                    self.assertEqual(update_words.follows(text), want)
                    if want is not None:
                        self.assertEqual(update_words.answer(text), want, "it is one to the watch's as well")
        self.assertEqual(till(update_words.follows("Not tonight.", SATURDAY)), "Sun 06:00")
        self.assertEqual(till(update_words.follows("Do it tonight.", SATURDAY)), "Sat 20:00")


class HowThatIsSaid(unittest.TestCase):
    def test_a_time_comes_back_with_its_day(self):
        for text, line in (("Tonight.", "Okay. I'll update today at 8 PM, or later, when you aren't using me."),
                           ("Not tonight.", "Okay, not tonight. I'll update tomorrow at 6 AM, or later, when you aren't using me."),
                           ("Not on Monday.", "Okay, not on Monday. I'll update on Tuesday at 6 AM, or later, when you aren't using me."),
                           ("Not today or tomorrow.", "Okay, not today or tomorrow. I'll update on Monday at 6 AM, or later, when you aren't using me."),
                           # (a watch puts it off for no longer than that)
                           ("In two weeks.", "I can't put it off for longer than a week. I'll update on Saturday, January 2nd at 2 PM, or later, "
                                             "when you aren't using me.")):
            with self.subTest(text):
                self.assertEqual(updating.put_off(update_words.answer(text, SATURDAY), SATURDAY)[1], line)
        self.assertEqual(updating.put_off(LATER, SATURDAY), (None, ""))

    def test_every_time_it_reads_is_one_that_can_be_read_again(self):
        """(the words are what the command keeps of it)"""
        for text in (*OutOfTheBlue.AT, *RightBehindIt.AT):
            cmd = update_words.answer(text, SATURDAY)
            self.assertTrue([w for w in times.every(cmd.text, SATURDAY) if w.at is not None], text)


class HowLongItTakes(unittest.TestCase):
    def test_long_and_odd_sentences_take_no_time(self):
        for text in ("no " * 39 + "x", "okay, okay, " * 9 + "x", "not now " * 14 + "?!x", "update " * 17, "the update " * 10 + "x", "i need you " * 10 + "to",
                     "wait a minute " * 8 + "x", "don't " * 19 + "x", "\u231a" * 119, "\u231b" * 119, "in an hour " * 10 + "x", "." * 119 + "x", "tonight " * 14 + "x",
                     "when i'm done with the " * 5 + "x", "a " * 59 + "x"):
            with self.subTest(text[:20]):
                self.assertLessEqual(len(text), update_words.LONGEST)
                began = time.perf_counter()
                update_words.answer(text), update_words.parse(text, text)
                self.assertLess(time.perf_counter() - began, 0.5)


if __name__ == "__main__":
    unittest.main()
