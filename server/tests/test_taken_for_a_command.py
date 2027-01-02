"""Which sentences are taken for a command, and which are the model's: what a review found in some hundred thousand of them,
made by rule (2027-01-01), each with its near misses.

Four kinds of fault came again and again. A name with one more word behind it sounded like another machine ("Stop the Prusa
soon." stopped Branzino). A sentence about a stop was one ("Will Jacques stop?" stopped him). What was to be noted, looked up
or done later was done as well, and at once. And a stop with a small word too many was no stop: "I can't do that on Jacques."
"""

import functools
import re
import time
import unittest
from unittest import mock

import quick
from test_projects import GCC, Theirs
from test_session import FakeCtx, FakeWS
from test_stop_words import NOWHERE, Case, lines

from puck_server import ask, commands, machines
from puck_server.machines import Machine, freeze, stop_words
from puck_server.session import Session

CALLED = {"machine_freeze": "stop", "machine_kill": "end", "machine_resume": "resume", "machine_status": "how is", "machine_can": "what can",
          "machine_print": "print on"}
BOTH = "stop branzino,prusa"


class Taken(Case):
    def setUp(self):
        super().setUp()
        machines.save(Machine("simpliamp", "the SimpliAmp", "simpliamp", NOWHERE, ("read", "act")))

    def taken(self, text: str) -> str:
        """What the session takes it for: "stop jacques", "timer_set 300, stop prusa", "-" when it is the model's."""
        cmd = Session(FakeWS(), FakeCtx(), "watch", own_key=True).command_for(text)
        if cmd is None and (guess := machines.sounds_like(text)) is not None:
            cmd = guess[0]
        each = []
        for c in commands.parts(cmd) if cmd is not None else ():
            which = ",".join(sorted(c.label.lower().split(","))) if c.kind.startswith("machine_") else c.label
            does = c.text if c.kind in ("machine_act", "note", "reminder_set", "todo_add", "note_start") else ""
            each.append(" ".join(filter(None, (CALLED.get(c.kind, c.kind), str(c.seconds or ""), which, does))))
        return ", ".join(each) or "-"

    def check(self, comes_to: dict[str, str]):
        for what, said in comes_to.items():
            for text in lines(said):
                with self.subTest(text):
                    self.assertEqual(self.taken(text), what)


class AStop(Taken):
    def test_it_is_for_the_machine_they_named_and_for_no_other(self):
        """"The Prusa soon" has the sounds of Branzino, and that one stood still."""
        self.check({
            "stop prusa": "Stop the Prusa anyway.|Freeze the Prusa anyway.|Stop the pressa!",
            "end prusa": "Cancel the Prusa anyway.|Kill the Prusa anyway.",
            "-": """Stop the Prusa soon.|Stop the Prusa as soon as he's in.|Cancel the Prusa soon.|Freeze the Prusa soon.|Pause the Prusa soon.|
                How's the Prusa anyway?|What can you do with the Prusa anyway?|Stop Branzino in an hour.|Stop Branzino when I say so.|
                Stop Branzino, not now.|Stop Branzino, not yet.|Cancel Branzino in an hour.|Stop Bronzino in an hour.|Stop Branzino in a minute.""",
            "machine_act prusa pause": "Pause the Prusa anyway.",
            "how is branzino": "Did Branzino stop?|Did Branzino freeze?|Did Bronzino stop?",
            "what can prusa": "What can we do with the Prusa's new driver?",
            "stop branzino": "Stop Bronzino!|Stop Bronzino, no, no!|Stop the Bronzino printer!"})
        for text in lines("Did Branzino stop?|Stop Branzino in an hour.|Stop Branzino, not now.|Stop the Prusa soon."):
            self.assertIsNone(stop_words.heard(text), text)
        # (and a machine that is called like another one and a word more is that one)
        machines.save(Machine("mini", "the Prusa Mini", "prusalink", NOWHERE, ("read", "act")))
        self.check({"stop mini": "Stop the Prusa Mini!|Stop the pressa mini!", "stop prusa": "Stop the Prusa!"})

    def test_printing_on_a_printer_is_stopped_at_once(self):
        """(It was an act that is said first, as a pause is, while "Stop the print on the Prusa." was the emergency stop.)"""
        for label, said in (("prusa", "Stop printing on the Prusa.|Stop the printing on the Prusa.|Freeze printing on the Prusa.|Halt printing on the Prusa."),
                            ("branzino", "Stop printing on Branzino.")):
            for text in lines(said):
                with self.subTest(text):
                    self.assertEqual((cmd := stop_words.heard(text)) and (cmd.kind, cmd.label), (stop_words.FREEZE, label))
        for text in lines("Cancel printing on the Prusa.|Abort printing on the Prusa.|Kill the printing on the Prusa."):
            self.assertEqual((cmd := stop_words.heard(text)) and (cmd.kind, cmd.label), (stop_words.KILL, "prusa"), text)

    def test_asked_whether_it_will_is_none(self):
        self.check({"-": """Will Jacques stop?|Would Jacques stop?|Could Jacques stop?|Can Jacques stop?|Will the Prusa freeze?|Would Branzino halt?|
                        Will the robot stop?|Will Jacques stop now?|We should stop the print?|Jacques needs to stop?|I should stop Jacques.""",
                    "stop jacques": "Can we stop Jacques?|Can you stop Jacques?|Could somebody stop Jacques?|We should stop Jacques."})

    def test_whether_they_should_stop_one_is_only_asked(self):
        self.check({
            "-": """We should stop Jacques. Do you agree?|We should stop Jacques, what do you think?|I think we should stop Jacques. What do you think?|
                It's almost done. We should stop the print. What do you think?|We should stop Jacques. Is that okay?|It's almost done. We should stop Jacques, okay?|
                I think we should pause the Prusa. What do you think?|We have to pause the Prusa, or should we wait?|I want to pause the Prusa. What do you think?""",
            # (the mark is another sentence's, and "I need to" is no "we should")
            "stop jacques": "We should check the run. Jacques, stop?|We need to stop Jacques, right?|We have to stop Jacques. What do you think?",
            "machine_act prusa pause": "We have to pause the Prusa, okay?|We need to pause the Prusa. Can you do that?",
            "timer_set 300": "We should stop Jacques. Set a timer for five minutes?",
            "stop jacques, timer_set 600 gel": "Stop Jacques, and the gel is done! Start a ten minute timer for the gel?",
            "flashlight white, stop jacques": "Can you turn on the flashlight, so stop Jacques, and I changed my mind?",
            "machine_act pause, timer_set 600 gel": "I want to pause the print! It smells and start a ten minute timer for the gel?"})

    def test_what_has_to_be_done_before_something_else_is_a_plan(self):
        self.check({
            "-": """You have to stop Jacques before you open it.|You need to stop the Prusa before you clean it.|We have to stop Jacques before we can clean it.|
                I need to stop Jacques before I leave today.|I need to cancel the Prusa before I leave today.|I need to pause the Prusa before I leave today.|
                You have to stop Jacques before opening the door.|You should stop the print before every filament change.|We need to stop Jacques first.""",
            "stop jacques": """Stop Jacques before he hits the rack!|We have to stop Jacques before he hits the rack!|I need to stop Jacques before I lose the plate.|
                You have to stop Jacques before it crashes into my hand.|Stop Jacques before I open the door.|I need to stop Jacques.|
                I need you to stop Jacques before I open the door.|I need you to stop Jacques first.|Stop Jacques! I need to open it before I leave."""})

    def test_what_is_wrong_outweighs_a_plan_and_a_question(self):
        self.check({
            "stop jacques": """You have to stop Jacques before you open it, it smells!|Something's burning! You have to stop Jacques before you open it.|
                It smells. You have to stop Jacques before you open it.|We have to stop Jacques before opening it, something's burning!|Smoke! We should stop Jacques! Can you hear me?""",
            BOTH: "The first layer came loose. I need to stop the print before I leave.|I need to stop the print before I leave, it's stringing!|We should stop the print, it's on fire! Can you hear me?",
            "-": "He's fine. I need to stop Jacques before I leave today.|Nothing is stuck. We should stop the print. What do you think?"})

    def test_which_one_they_don_t_mean(self):
        """"The Prusa? No." had it frozen. ("Jacques, no!" is a shout.)"""
        self.check({"-": "The Prusa? No.|Jacques? No.|The Prusa? No, no.", "stop prusa": "The Prusa? No!|The Prusa, no!", "stop jacques": "Jacques, no!|Stop Jacques? No."})
        self.assertIsNone(stop_words.heard("The Prusa? No."))

    def test_small_words_behind_it_change_nothing(self):
        """It was said of the one thing that Puck can always do that it can't: "I can't do that on Jacques."."""
        self.check({
            "stop jacques": """Stop Jacques for a second.|Stop Jacques for now.|Stop Jacques as soon as possible.|Stop Jacques right away, man.|Stop Jacques asap.|
                Stop the robot, hold on a second.|Stop the robot, I need a minute.|Jacques, stop for a moment.|Stop Jacques first.|Stop Jacques too.""",
            BOTH: "Stop the print for a minute.|Stop the print instantly.|Stop printing for now.",
            "stop": "Stop everything for a second.",
            "-": """Stop Jacques in five minutes.|Resume Jacques in an hour.|Stop the print for a second time.|Cancel Jacques tomorrow.|
                Stop Jacques at noon.|Stop Jacques at the next tip."""})
        for text in lines("Stop Jacques for now.|Stop Jacques for a second.|Stop the print for a minute."):
            self.assertIsNotNone(stop_words.heard(text), text)
        self.assertIsNone(stop_words.heard("Freeze for a minute."), "a tube")

    def test_a_comma_behind_it_is_as_good_as_a_full_stop(self):
        """"Stop Jacques. Play some music." stopped him, and with a comma in between, which a recognizer puts as it likes, he went on."""
        for tail in lines("""play some music.|call Tom.|call an ambulance!|get the door.|come here.|go home.|the gel is done.|Tom is here.|lunch is here.|somebody's at the door.|good job.|great.|too fast!|too much!|blood!|
                change of plan.|next question.|what a mess.|what the hell?|what do I do now?|what did he do?|what was that?|is that blood?|is it still moving?|is this the right plate?|are these plates still good?|did you see that?|who did that?|
                how do I open the door?|can I open the door?|should I open the door?|can we talk?|can you hear me?|can you call Tom?|would you?|when is lunch?|why is he moving?|any news?|set a timer for five minutes.|turn on the flashlight.|
                save the file.|read that back.|translate good morning.|put the tubes on ice.|spin it down.|check the deck.|order more tips.|email the vendor.|he goes too fast.|the display says there's a crash!|Tom said he's out of tips.|
                nobody put the lid on.|every tube is dry!|each well is empty!|soon he'll be in the rack!|once and for all!|on the double!|in the name of god!|for the love of god!|as soon as you can.|by the way the gel is done.|
                in case you didn't hear me!|after that call Tom.|tomorrow we'll go on.|tonight's run is wrong.|note that he missed a tip.|sorry I bumped the table.|looks like he's stuck.|sounds wrong.|cancel my meeting."""):
            for front, label in (("Stop Jacques", "jacques"), ("Oh no, stop Jacques", "jacques"), ("Can you stop the Prusa", "prusa"), ("Halt both printers", "branzino,prusa")):
                cmd = stop_words.heard(f"{front}, {tail}")
                self.assertEqual((cmd and cmd.kind, cmd and cmd.label), ("machine_freeze", label), f"{front}, {tail}")

    def test_but_not_where_it_is_taken_back_put_off_or_asked_about(self):
        for tail in lines("""not now.|not yet.|never mind.|when he's done.|once the tip is off.|after this run.|after that plate.|if he beeps.|unless he's done.|as soon as he's done.|in ten minutes.|at five.|at the end of the run.|on Friday.|
                tomorrow.|later.|later, please.|next week.|every time he beeps.|every Friday.|is what he said.|is step four.|was on the list.|would be a mistake.|says the manual.|Tom said.|what does that do?|what does that mean?|what would happen?|
                how does that work?|how do I say that?|is that how I say it?|is that right?|would that work?|should I?|should we?|what?|sounds like a good name for a song."""):
            self.assertIsNone(stop_words.heard(f"Stop Jacques, {tail}"), tail)
        for said in lines("""The instructions are: stop Jacques, open the door, remove the plate.|Step four: stop the robot, open the door.|Don't stop Jacques, play some music.|He said stop Jacques, call Tom.|Did you stop Jacques, or is he done?|
                Stop the gel timer, call Tom.|Stop the vortex, take the tube out."""):
            self.assertIsNone(stop_words.heard(said), said)

    def test_behind_what_nobody_does_himself_at_a_bench(self):
        """"Clean the deck and stop the robot." is one job of theirs. "Play some music and stop Jacques." is two things asked of Puck."""
        for front in lines("""Play some music|Put on some music|Call Tom|Call an ambulance|Text my brother|Email the vendor|Order more filter tips|Translate good morning into German|Check the weather|Add milk to the grocery list"""):
            # ("Text my brother, stop Jacques.": that is what he is to be told)
            for seam in (" and ", ", and ", " and then ", ". ", *(() if front.startswith(("Text", "Email")) else (", ",))):
                self.assertEqual((cmd := stop_words.heard(f"{front}{seam}stop Jacques.")) and (cmd.kind, cmd.label), ("machine_freeze", "jacques"), f"{front}{seam}stop Jacques.")
        for said in lines("""Clean the deck and stop the robot.|Tell Tom to come over and stop Jacques.|Ask Tom to open the door and stop Jacques.|Call Tom so he can stop Jacques.|Call Tom if you can't stop Jacques.|
                Text my brother that he should come and stop Jacques.|Email Tom how to open the door and stop Jacques.|Remind Tom to check the gel and stop Jacques.|Order the one that can stop Jacques."""):
            self.assertIsNone(stop_words.heard(said), said)

    def test_from_now_on_for_so_long(self):
        """"Pause the print while I change the filament." went to the model, which asked first at best. That they have to say resume then is in the answer."""
        self.check({
            "stop jacques": """Stop Jacques until I'm back.|Stop Jacques till I say go.|Stop Jacques until five.|Stop Jacques until Tom is here.|Stop Jacques while I change the tips.|Stop Jacques, while I change the tips.|Could you stop Jacques while I change the tips?|
                I need you to stop Jacques while I change the tips.|Stop the robot while I open the door.|Stop Jacques so I can open the door.|Stop Jacques so nobody gets hurt.|Stop Jacques for five minutes.|Stop Jacques for another ten minutes.|Stop Jacques for half an hour.|
                Stop Jacques for an hour or two.|Stop Jacques for a few minutes.|Pause Jacques until I'm back.|
                Freeze Jacques until Tom is back.|Freeze Jacques until Hannah is back.|Freeze Jacques until tomorrow.|Freeze the robot for ten minutes.""",
            "stop prusa": "Can you stop the Prusa until I'm back, please?|Stop the Prusa for two to three hours.",
            BOTH: "Stop the print until I'm back.|Stop printing until I'm back.",
            "stop": "Stop everything until I'm back.|Stop everything while I change the tips.|Freeze everything until I say so.|Hold everything while I open the door.|Pause everything until tomorrow.|Freeze everything until Hannah is back.|Freeze everything while Marcus opens the lid.",
            "machine_act prusa pause": "Pause the Prusa until I'm back.|Pause the Prusa for a minute while I change the filament.|Pause the Prusa for twenty minutes.",
            "machine_act pause": "Pause the print while I change the filament.|Pause the print, while I change the filament.|Pause the print so I can change the filament.",
            "stop jacques, timer_set 300": "Stop Jacques until I'm back and set a timer for five minutes.|Stop Jacques while I change the tips. Set a timer for five minutes.",
            "stop jacques, not_done": "Stop Jacques until I'm back. Call Tom.",
            # (nobody stops him for that long: a "don't" got lost there. And what is asked, told, or about tubes is none)
            "-": """Stop Jacques until he's done.|Stop Jacques while he's holding a tip.|Don't stop Jacques until I'm back.|Never stop Jacques while I'm away.|You can't stop Jacques while I'm away.|Can I stop Jacques while I'm away?|
                Is it safe to stop Jacques while I'm away?|What happens if I stop Jacques while I'm away?|I'll stop Jacques until Tom is here.|We had to stop Jacques until Tom was here.|Tom will stop the Prusa while I'm away.|
                Stop the timer until I'm back.|Stop the music while I'm on the phone.|Stop talking while I think.|Freeze until use.|Freeze for ten minutes.|Freeze everything until tomorrow.|Freeze everything until Monday.|Freeze everything until April first.|Freeze everything for ten minutes.|Freeze the cells until I'm back.|
                Stop the reaction while I get the ice.|Stop Jacques for a third time."""})
        for said in lines("Stop Jacques until I'm back.|Stop everything while I change the tips.|Stop Jacques until I'm back. Set a timer for five minutes.|Set a timer for five minutes. Stop Jacques while I change the tips."):
            self.assertIsNotNone(stop_words.heard(said), said)

    def test_one_and_not_the_other(self):
        self.check({
            "stop jacques": """Stop Jacques, not the Prusa.|Stop Jacques, but not the Prusa.|Stop Jacques, but leave the Prusa running.|Stop only Jacques.|Stop just Jacques.|
                Stop Jacques only.|Don't stop the Prusa, stop Jacques.|Don't stop the Prusa. Stop Jacques!|Stop Jacques, don't stop the Prusa.|Stop Jacques and leave the Prusa alone.|
                Keep the Prusa running, stop Jacques.|Let the Prusa finish but stop Jacques.|Stop Jacques, the Prusa can go on.""",
            "stop prusa": "Stop the Prusa, not Jacques.|Stop the Prusa instead of Jacques.|Stop the Prusa and keep Jacques going.",
            "end prusa": "Cancel the Prusa, not Jacques.|Cancel only the Prusa.",
            "stop branzino,prusa": "Stop everything, but leave Jacques running.|Stop everything but Jacques.",
            "stop": "Stop everything, not just Jacques!|Not just Jacques, stop everything!",
            "stop jacques, timer_set 300": "Stop only Jacques and set a timer for five minutes.|Stop Jacques but leave the Prusa running and set a timer for five minutes.",
            "-": "Don't stop Jacques.|Don't stop the Prusa.|Don't stop the Prusa, please.|Leave Jacques running.|Stop Jacques, not now.|Let Jacques finish, then stop the Prusa."})

    def test_the_machine_and_not_the_timer(self):
        """(They were the model's, and "Stop the Prusa, but not the timer." looked for a timer called "prusa but not the".)"""
        self.check({
            "stop jacques": """Stop Jacques, not the timer.|Stop Jacques, but leave the timer on.|Stop Jacques, but keep the timer running.|
                Don't stop the timer, stop Jacques.|Stop Jacques, not my ten minute timer.|Stop Jacques and keep the timer.""",
            "stop prusa": "Stop the Prusa, but not the timer.|Stop the Prusa, not the gel timer.",
            "end prusa": "Cancel the Prusa, but not the timer.",
            BOTH: "Stop the print, not the timer.|Stop the print, but keep the timer running.",
            BOTH.replace("stop", "end"): "Cancel the print but keep the timer.|Don't cancel the timer, cancel the print.",
            "machine_act prusa pause": "Pause the Prusa, not the timer.",
            "-": """Stop the Prusa timer, not the gel timer.|Cancel the print timer, but keep the gel timer.|Stop the timer on Jacques, not the gel timer.|
                Stop Jacques, not until the timer rings.|Stop Jacques, but not when the timer is on.|Freeze everything, but not the timer.|
                I told him to stop the print, not the timer.|Did you stop Jacques, not the timer?|Stop the timer, not Jacques."""})

    def test_whatever_else_is_behind_a_but(self):
        self.check({
            "stop jacques": """Stop Jacques, but don't home him.|Stop Jacques, don't start him again.|Stop Jacques but leave the lights on.|Stop Jacques, but gently.|Stop Jacques but only for a second.|
                Stop Jacques but keep printing.|Keep printing, but stop Jacques.|Stop Jacques, sorry.|Stop Jacques, sorry to bother you.""",
            "stop prusa": "Stop the print on the Prusa, not on Branzino.", "end prusa": "Cancel the print on the Prusa, not on Branzino.",
            BOTH: "Stop the print but keep the bed warm.|Stop the print, don't cancel it.",
            "machine_act prusa pause": "Pause the Prusa, not Branzino.|Pause the Prusa, but don't turn it off.",
            "-": """Stop Jacques, but let him finish.|Stop the print, but let it finish the layer.|Stop Jacques, but not yet.|Stop Jacques, but don't do it now.|
                Stop Jacques, but he can finish.|Pause the Prusa, but not yet.|Freeze everything, but leave the lid on.|Freeze everything and nothing else.|Freeze everything, not just the enzymes.|
                Kill everything, but keep it warm."""})

    def test_they_meant_another_one(self):
        """The first of them stood still, and the one they meant went on."""
        self.check({
            "stop jacques,prusa": """Stop Jacques, no, the Prusa!|Stop Jacques no the Prusa|Stop Jacques, I mean the Prusa.|Stop Jacques, sorry, the Prusa.|Stop the Prusa or rather Jacques|
                Stop the Prusa. No, not the Prusa, Jacques!""",
            "stop prusa": "Stop the timer, I mean the Prusa.", "stop jacques": "Stop Jacques, no, not the Prusa.|Stop Jacques, I mean it!|Freeze Jacques, I mean now!",
            "stop": "Stop everything, no, Jacques.",
            "end branzino": "Cancel the Prusa, I mean Branzino.|Cancel the Prusa. No, Branzino.|Cancel the print on the Prusa, no, on Branzino.",
            "machine_act branzino pause": "Pause the Prusa, I mean Branzino.|Pause the Prusa, no, Branzino.", "machine_act prusa pause": "Pause the Prusa, I mean it.",
            "-": "Cancel the gel timer, no, the PCR one.|Pause the music, no, the podcast.|Pause the Prusa, no, the protocol."})

    def test_the_named_printer_alone(self):
        self.check({
            "stop prusa": "The Prusa, stop the print.|On the Prusa, stop the print.|On the Prusa: stop the print!|Stop the print that's on the Prusa.|Stop the print running on the Prusa.|"
                          "Stop the print that is running on the Prusa.|Stop my print on the Prusa.|Stop our print on the Prusa.|Stop the big print on the Prusa.|"
                          "Stop that failed print on the Prusa.|Stop the print I just started on the Prusa.",
            "stop jacques": "Stop the pipetting run on Jacques.|Stop the pipetting run.",
            "end prusa": "Cancel the print that's on the Prusa.|The Prusa, cancel the print.",
            "end jacques": "Jacques, abort.|Jacques! Abort!|Tell Jacques to abort.|Jacques, cancel the run.",
            "stop branzino,jacques,prusa": "Jacques, stop the print.",   # (his it isn't)
            "-": "Cancel the next print on the Prusa.",
            "stop": "Fire! Jacques!"})

    def test_those_they_named_and_no_others_where_more_is_said(self):
        """"Freeze Jacques and stop the Prusa." had Branzino stand still as well."""
        self.check({
            "stop jacques,prusa": "Freeze Jacques and stop the Prusa.|Stop Jacques and freeze the Prusa.|Could you please freeze Jacques and stop the Prusa?",
            "stop jacques, end branzino,prusa": "Freeze Jacques, and abort the print.",
            "stop jacques, print on prusa": "Stop Jacques and print the case on the Prusa.|Stop the robot and print it on the Prusa.",
            # (and one that was heard is done, whatever the rest of it was taken for)
            "stop jacques, flashlight white, end branzino,prusa": "Turn on the flashlight and then cancel the print? Jacques, stop!"})
        for text in lines("Stop Jacques and print the case on the Prusa.|Halt the robot, and print the case on the Prusa."):
            self.assertEqual(stop_words.ids(stop_words.heard(text)), ("jacques",), text)

    def test_what_is_the_matter_in_front_of_it(self):
        self.check({
            "stop jacques": """It smells, stop Jacques.|He dropped the tip, stop Jacques.|I made a mistake, stop Jacques.|I loaded the gel, stop Jacques.|Something is off, stop the robot.|
                I need to change the plate, stop Jacques.|It smells, so stop Jacques.|I can smell it, stop Jacques.|Look, stop Jacques.|There are no tips, stop Jacques.|
                Let me check something, stop Jacques.|Hold on a second, stop Jacques.|I don't need it anymore, stop Jacques.|We're out of time, stop Jacques.|
                I have a question, stop Jacques.|He hits the rack when he moves, stop Jacques.|I mean it, stop Jacques!""",
            "stop prusa": "The filament ran out, stop the Prusa.|I changed my mind, stop the Prusa.|You dropped it, stop the Prusa.",
            BOTH: "It failed, stop the print.|Nothing is coming out, stop the print.",
            "end jacques": "I smell smoke, cancel Jacques.",
            "-": """Before you open it, stop the robot.|When it smells, stop Jacques.|He told me, stop Jacques.|The rule is, stop Jacques.|I'm not sure, should I stop Jacques?|
                You should open the door, stop the robot.|We always open the door, stop the print.|I opened the door, and stop the print.|They clean the deck, stop the robot.|
                I washed the cells, freeze everything.|Nobody said, stop Jacques.|Look at step four, stop the robot.|You shouldn't, stop Jacques.|I didn't say, stop Jacques.|
                You don't have to, stop Jacques.|The command is, stop Jacques.|We do it when it beeps, stop the robot."""})
        for text in lines("It smells, stop Jacques.|The filament ran out, stop the Prusa."):
            self.assertIsNotNone(stop_words.heard(text), text)
            self.assertFalse(stop_words.said_plainly(stop_words.heard(text)), f"a line of a lab entry: {text}")

    def test_what_is_the_matter_behind_it_without_a_mark(self):
        self.check({"stop jacques": "Stop Jacques someone needs it|Stop Jacques let me look|Stop Jacques I need to add something",
                    "stop prusa": "Stop the Prusa my hair is in it", BOTH: "Stop the print nothing is coming out|Stop the print people are sleeping|Stop print the nozzle is clogged",
                    "stop jacques, timer_set 300": "Stop Jacques he's stuck and set a timer for five minutes",
                    "-": "Stop the print at layer fifty|Stop Jacques when nothing is coming out|Freeze everything people need"})

    def test_an_order_in_other_words(self):
        self.check({
            "stop jacques": """Jacques needs to stop.|Jacques has to stop.|Jacques needs to stop hitting the rack.|Stop Jacques or it will break.|I want Jacques to stop.|I need Jacques to stop.|Get Jacques to stop.|Have Jacques pause.|Jacques, pause.|
                You should stop Jacques.|I think we should stop Jacques.|We must stop Jacques.|I gotta stop Jacques.|We gotta stop Jacques.|For god's sake stop Jacques!|For God's sake, stop Jacques!|Jacques, wait!""",
            BOTH: """Stop our print.|Stop the current print.|Stop the whole print.|Stop print.|Stop printer.|The print needs to stop.|We gotta stop the print.|We should stop the print.""",
            "stop branzino": "Stop the resin print.", "stop prusa": "Stop the filament print.|Stop the 3D print.",   # (so it is called here)
            "end branzino,prusa": "Cancel our print.|Cancel the current print.|Cancel both printers.",
            "how is jacques": "Has Jacques paused?|Have Jacques paused?|Did Jacques stop?",
            "stop, print on prusa": "Stop, print the case on the Prusa.|Stop. Print the case on the Prusa.", "print on prusa": "Stop that, print the case on the Prusa.",
            "-": """We should freeze everything.|I think we should freeze everything.|We must freeze all of them.|We should stop both.|We should freeze.|We gotta kill them all.|
                I don't think we should stop Jacques.|Do you think we should stop Jacques?|Wait for Jacques.|Jacques can wait.|I want Jacques to stop at slot three.|The gel needs to stop.|Stop Jacques or not?|Stop Jacques or don't.|
                Stop our centrifuge.|Stop the current culture.|Jacques should stop now.|Print the stop sign."""})
        # Said as calmly as this, it may be a line of a lab entry
        for text in lines("Jacques needs to stop.|The print needs to stop.|Jacques, wait!|I want Jacques to stop."):
            self.assertFalse(stop_words.said_plainly(stop_words.heard(text)), text)
        for text in lines("Stop our print.|For god's sake stop Jacques!|Get Jacques to stop."):
            self.assertTrue(stop_words.said_plainly(stop_words.heard(text)), text)

    def test_a_printer_is_paused_in_all_those_words_too_and_that_is_no_emergency(self):
        self.check({
            "machine_act prusa pause": "Pause the Prusa.|Pause the Prusa immediately.|Pause the Prusa right away.|Right away, pause the Prusa.|Immediately pause the Prusa.|It smells, pause the Prusa.|Pause the Prusa, it smells.|Pause my print on the Prusa.|Pause the print, the Prusa is making noise.",
            "machine_act pause": "Pause the print.|Something smells, pause the print.|Pause our print.|Pause the print right now.|Pause the print, the filament ran out.|Leave Jacques running and pause the print.",
            "machine_act branzino pause": "Pause the resin print.",
            "machine_act branzino pause, machine_act prusa pause": "Pause both printers.|Pause all prints.",
            # (two things are two)
            "machine_act pause, resume prusa": "Pause the print! Resume the Prusa.",
            "machine_act pause, how is prusa": "Pause the print. How's the Prusa?",
            "machine_act prusa pause, machine_act pause": "Pause the Prusa, pause the print.",
            "machine_act prusa pause, " + BOTH: "Pause the Prusa and stop the print.",
            "machine_act prusa pause, stop branzino": "Pause the Prusa and stop Branzino.|Pause the Prusa. Stop Branzino.",
            "-": """Pause the print at layer fifty.|Pause the print, he said.|He told me to pause the print.|Should I pause the print?|Don't pause the print.|
                Pause the Prusa in an hour.|We have to cancel the gel timer, pause the Prusa.|Help me add tips to my list, pause the Prusa."""})
        for text in lines("Pause the Prusa right away.|Something smells, pause the print.|Pause both printers."):
            self.assertIsNone(stop_words.heard(text), text)

    def test_what_drives_no_machine_by_voice_says_so(self):
        self.check({"machine_act simpliamp cancel": """Stop the SimpliAmp immediately.|Stop the cycler right away.|Stop the run on the cycler.|Cancel the SimpliAmp.|
            Stop the PCR run on the cycler.|Stop the SimpliAmp run."""})


class InOneBreath(Taken):
    def test_what_is_looked_up_noted_or_planned_isn_t_done_as_well(self):
        """"Look up how to change the filament and pause the Prusa." paused it. What stands behind such an "and" is part of it."""
        self.check({
            "-": """Look up how to change the filament and pause the Prusa.|Look up how to clean the deck and stop the robot.|Explain when to open the door and stop the print.|
                Explain why we open the door and stop Jacques.|Search my notes for how to open the door and stop the print.|Tell me how to open the door and stop the print.|
                It's dangerous to open the door and stop the print.|It's too early to open the door and stop the print.|The plan is to open the door and stop the print.|
                It was a mistake to open the door and stop the print.|My list says check the gel and stop the print.""",
            "timer_set 600, not_done": "Set a ten minute timer to check the gel and stop Jacques.",
            "timer_clock, not_done": "Wake me at five to check the gel and stop the print.",
            "not_done, timer_ask": "Set an alarm for five to check the gel and stop the print.",
            "note To clean the deck and stop the robot": "Make a note to clean the deck and stop the robot.",
            "note Clean the deck and stop the robot": "Note to self, clean the deck and stop the robot.",
            "note We always open the door and stop the print": "Note that we always open the door and stop the print.",
            "todo_add to clean the deck and stop the robot": "Add to my list to clean the deck and stop the robot.",
            "reminder_set check the gel and stop the print": "Remind me at five to check the gel and stop the print.",
            "protocol_start how to open the door and stop the print": "Walk me through how to open the door and stop the print.",
            # (and what is an order of its own is done)
            "timer_set 300, stop jacques": """Set a timer for five minutes and stop Jacques.|Set a timer for five minutes, then stop Jacques.|
                I need you to start a timer for five minutes and stop Jacques.|I want to start a timer for five minutes and stop Jacques.""",
            "note The filament ran out, stop prusa": "Note that the filament ran out and stop the Prusa.",
            "note The gel is done, stop jacques": "Note that the gel is done. Stop Jacques.",
            "note To clean the deck. Something broke, " + BOTH: "Make a note to clean the deck. Something broke and stop the print.",
            "protocol_start miniprep, " + BOTH: "Run the miniprep protocol and stop the print.",
            "stop prusa, not_done": """Look up the melting point of agarose and stop the Prusa.|Will you look up the melting point of agarose and stop the Prusa?|
                I want you to look up the melting point of agarose and stop the Prusa.|Look up what the manual says about the lid and stop the Prusa."""})

    def test_what_has_its_trouble_said_behind_it_is_for_now_wherever_it_stands(self):
        self.check({
            "stop jacques, not_done": "Look up how to clean the deck and stop the robot, it's on fire!|Look up how to clean the deck and stop the robot he's stuck",
            "stop prusa, not_done": "Look up how to change the filament and stop the Prusa, it smells!",
            "machine_act prusa pause, not_done": "Look up how to change the filament and pause the Prusa, it smells!",
            "note To clean the deck, stop jacques": "Make a note to clean the deck and stop the robot, he's stuck!",
            "timer_set 600 check the gel, stop jacques": """Remind me in ten minutes to check the gel and stop Jacques, he's stuck!|
                Remind me to check the gel in ten minutes and stop Jacques, he's stuck!""",
            "protocol_start how to open the door, " + BOTH: "Walk me through how to open the door and stop the print, it's coming loose!",
            "-": """Look up how to open the door and stop the print when it's stuck.|Explain how to hold the plate and stop the robot from hitting it.|
                Explain how to open the door and halt the robot before he hits the rack.|
                Look up how to open the door and stop the print that's on the Prusa.""",
            "note To open the door and stop the print if it smells": "Make a note to open the door and stop the print if it smells."})

    def test_a_reminder_keeps_all_its_words(self):
        """("Check the gel and stop", it said ten minutes later.)"""
        self.check({
            "timer_set 600 check the gel and stop the print": "Remind me in ten minutes to check the gel and stop the print.",
            "timer_set 600 take the gel out of the fridge": "Remind me in ten minutes to take the gel out of the fridge.",
            "timer_set 600 check the gel": "Remind me in ten minutes to check the gel.",
            "timer_set 600 plates are still in the warm room": "Remind me in ten minutes that the plates are still in the warm room.",
            "timer_ask order tips and gloves for the hood": "Remind me to order tips and gloves for the hood.",
            # (what is too long for the watch ends where a part of it does, and it stays one reminder)
            "timer_set 600 take the plates out of the incubator": "Remind me in ten minutes to take the plates out of the incubator and put them in the fridge.",
            "timer_set 3600 take the plates out of the incubator": """Set a timer for an hour and remind me to take the plates out of the incubator.|
                Set a timer for an hour and remind me to take the plates out of the incubator and into the fridge.""",
            "timer_set 600 start the build when the PCR is done": "Remind me in ten minutes to start the build when the PCR is done and turn on the flashlight.",
            "timer_set 300 gel": "Set a five minute timer for the gel."})

    def test_a_reminder_with_its_time_behind_it_or_in_the_middle(self):
        """"Remind me to check the gel and note the time in ten minutes." asked in how long, and "... to check the gel in ten minutes and
        wash the membrane." was of the gel alone."""
        self.check({
            "timer_set 600 check the gel and note the time": "Remind me to check the gel and note the time in ten minutes.",
            "timer_set 600 check the gel and stop the print": "Remind me to check the gel and stop the print in ten minutes.",
            "reminder_set check the gel and stop the print": "Remind me to check the gel and stop the print at five.",
            "timer_set 600 check the gel and wash the membrane": "Remind me to check the gel in ten minutes and wash the membrane.",
            "reminder_set check the gel and wash the membrane": "Remind me to check the gel at five and wash the membrane.|Can you remind me to check the gel at five and wash the membrane, please?",
            "timer_set 600 cancel the gel timer": "Remind me in ten minutes to cancel the gel timer.",   # (it was "cancel the gel")
            "timer_set 600 check the gel": """Set a ten minute timer and remind me to check the gel.|Set a timer for ten minutes. Remind me to check the gel.|
                Remind me to check the gel in ten minutes and then we'll see.""",
            # (what is an order of its own is done; what may be either isn't, and they are told)
            "timer_set 600 check the gel, flashlight white": "Remind me to check the gel in ten minutes and turn on the flashlight.",
            "timer_set 600 check the gel, not_done": "Remind me to check the gel in ten minutes and stop Jacques.|Remind me to check the gel in ten minutes and cancel the gel timer.",
            "timer_set 600 check the gel, timer_set 1200 check the gel": "Remind me to check the gel in ten minutes and again in twenty.",
            "timer_set 600, reminder_set order tips": "Set a timer for ten minutes and remind me to order tips tomorrow.",
            "not_done, timer_ask check the gel": "Remind me to check the gel. Stop the print in ten minutes.|Remind me to check the gel and turn on the flashlight for five minutes."})

    def test_freeze_halt_abort_and_end_behind_an_and(self):
        """"Set a timer for five minutes and freeze Jacques." set the timer, and that was all."""
        self.check({
            "timer_set 300, stop jacques": """Set a timer for five minutes and freeze Jacques.|Set a timer for five minutes. Freeze Jacques.|
                Set a timer for five minutes and then halt the robot.|Set a timer for five minutes, freeze Jacques.""",
            "timer_set 300, " + BOTH: "Set a timer for five minutes and halt the print.",
            "timer_set 300, stop": "Set a timer for five minutes and emergency stop.|Set a timer for five minutes and freeze the machines.",
            "timer_set 300, end branzino,prusa": "Set a timer for five minutes and abort the print.|Set a timer for five minutes and end the print.",
            "machine_act jacques lights_off, stop prusa": "Turn off Jacques' lights and freeze the Prusa.",
            "note The gel is done, stop jacques": "Note that the gel is done and freeze Jacques.",
            # (with tubes, or a step of what is written down)
            "timer_set 300": """Set a timer for five minutes and freeze everything.|Set a timer for five minutes, mix it and freeze everything.|Set a timer for five minutes, freeze everything.|
                Set a timer for five minutes and end the protocol.|
                Set a timer for five minutes and freeze the samples.|Set a timer for five minutes and blank the NanoDrop.|Set a timer for five minutes and measure DNA.""",
            "note I washed the cells and froze everything": "Note that I washed the cells and froze everything.",
            "stop, not_done": "Freeze everything, and I loaded the gel, so end the run!",
            "note Freeze Jacques": "Write this down, freeze Jacques.",
            "todo_add freeze Jacques": "Add this to my list, freeze Jacques.",
            "not_done, timer_ask": "Remind me, freeze Jacques.",
            "-": "Look this up, freeze Jacques."})

    def test_a_second_order_behind_a_request_with_a_to_in_it(self):
        """"I need you to cancel the gel timer and stop Jacques." cancelled it, and he went on: that was taken for what the timer is for."""
        self.check({
            "timer_cancel gel, stop jacques": """I need you to cancel the gel timer and stop Jacques.|I need to cancel the gel timer and stop Jacques.|
                I'd like to cancel the gel timer and then stop Jacques.""",
            "timer_cancel gel, machine_act prusa pause": """I need you to cancel the gel timer and then pause the Prusa.|
                I want you to cancel the gel timer and pause the Prusa.""",
            "timer_cancel gel, flashlight white": "I need you to cancel the gel timer and turn on the flashlight.",
            "timer_set 300 gel, stop jacques": "I need you to set a gel timer for five minutes and stop Jacques.",
            "timer_set 600 check the gel and stop Jacques": "I need you to remind me in ten minutes to check the gel and stop Jacques."})

    def test_what_they_do_meanwhile(self):
        """"Blackout mode while I image the gel." went to the model. (Nothing that moves, though: they have a hand in there.)"""
        self.check({
            "screen_mode Blackout": "Blackout mode while I image the gel.",
            "screen_mode blackout": "Go dark while I image the gel.|Go dark so nobody sees the watch.",
            "flashlight white": "Turn on the flashlight while I look for the tube.|Turn on the flashlight while Tom looks for the tube.",
            "flashlight off": "Turn off the flashlight so I don't wake anybody.|Turn off the flashlight so that nobody wakes up.",
            "whisper_on": "Whisper so we don't wake anybody.",
            "machine_act jacques lights_on": "Turn on Jacques' lights while I change the tips.",
            "flashlight white, timer_set 300": "Turn on the flashlight while I look for the tube and set a timer for five minutes.",
            "-": """Home Jacques while I change the tips.|Turn on the centrifuge while I look for the tube.|Should I turn on the flashlight while I look for the tube?|He turned on the flashlight while I looked for the tube."""})

    def test_a_stop_that_isn_t_done_is_said(self):
        """What could not be read was taken for a remark in front of the rest, and nobody heard that their stop was lost."""
        self.check({
            "stop jacques, machine_act prusa pause": """Stop Jacques for a second but he dropped the tip, so pause the Prusa right away.|
                Stop Jacques and the plate isn't there yet? Pause the Prusa.""",
            "machine_act simpliamp cancel, not_done": """Stop the vortex, no, stop Jacques. Halt the PCR.|
                Freeze Jacques but move the arm of the microscope and then halt the PCR.""",
            "not_done, print on prusa": "Only the blue one, halt Jacques right away! Print it again?",
            f"stop jacques, not_done, {BOTH.replace('stop', 'end')}": "Please freeze Jacques and then end the run? Cancel the print.",   # (he went on until 2027-01-02)
            "stop jacques, not_done": "Stop Jacques for a second. End the run.|Stop the robot right away. End the run.",
            # (and not where it is done, kept, taken back, or about tubes)
            "machine_act prusa pause": "Pause the print, the Prusa is making noise.|Don't stop Jacques, pause the Prusa.",
            "end prusa": "Kill Jacques, no, the Prusa.",
            "stop prusa, time": "Stop both printers, but not Branzino. What time is it?",
            "time": "Mix it and freeze everything. What time is it?",
            "note I had to stop Jacques, and stop the print": "Note that I had to stop Jacques, and stop the print.",
            f"stop jacques, flashlight white, {BOTH.replace('stop', 'end')}": "Turn on the flashlight and then cancel the print? Jacques, stop!"})
        # (in a lab entry it is an order about a timer as ever, and the rest is written down)
        self.assertEqual(commands.order_in_an_entry("Set a timer to check the gel, then stop Jacques for a second.")[0].kind, "timer_ask")

    def test_a_stop_is_done_at_once_whatever_else_is_asked_for(self):
        """One of the two was done, the other lost without a word; and "the gel timer and the Prusa" were two timers."""
        comes_to = {
            "timer_set 600, stop jacques": """set a timer for ten minutes and oh no stop jacques|set a timer for ten minutes no wait stop jacques|set a timer for ten minutes stop jacques|
                set a timer for ten minutes and stop jax""",
            "time, stop jacques": "what time is it stop jacques|what time is it, stop jacques", "flashlight white, stop jacques": "turn on the flashlight stop jacques",
            "stop prusa, timer_cancel": "stop the prusa and the timer", "stop jacques, timer_cancel": "stop jacques and the timer", "timer_cancel, stop jacques": "stop the timer and jacques",
            "timer_cancel gel, stop prusa": "stop the gel timer and the prusa", "timer_cancel, stop branzino,prusa": "stop the timer and the print",
            "stop branzino, note The vat is empty": "stop bronzino and note that the vat is empty", "how is prusa, stop jacques": "how is the prusa doing stop jacques",
            "volume, stop branzino": "so turn the volume up oh and stop bronzino", "stop branzino,jacques": "could you please stop bronzino and also stop the robot",
            "stop jacques, timer_set 300": "stop jacques set a timer for five minutes|Stop Jacques, set a timer for five minutes.", "stop jacques, machine_act prusa pause": "stop jacques, pause the prusa"}
        self.check(comes_to)
        for texts in comes_to.values():
            for text in lines(texts):
                self.assertEqual((cmd := stop_words.heard(text)) and cmd.kind, stop_words.FREEZE, text)

    def test_what_is_yelled_or_the_matter_stops_no_other_machine(self):
        """(The stop that was heard was of the one they named, and then the cry beside it was taken for an order of its own: everything stood still.)"""
        self.check({"stop jacques": "Emergency! Stop Jacques!|emergency, can you please stop jacques", "stop prusa": "emergency, stop the MK4 stop the MK4, it's spaghetti!|there's smoke, just stop the pressa",
                    "stop branzino": "The vat is leaking, stop Branzino!|The vat is leaking! I need you to stop Bronzino!|Bronzino stop. The vat is leaking.|the vat is leaking, just stop branzino",
                    "stop branzino,jacques": "There's smoke! Stop Branzino and the robot!|there's smoke, make jacques and branzino stop!", "stop jacques,prusa": "There's smoke. Stop Jacques and the Prusa.",
                    "stop branzino,jacques": "Stop Jacques! It's leaking so stop Branzino too!",   # (and what is an order stays one)
                    "-": "The Prusa caught fire last year.|The Prusa caught fire once.|Jacques just crashed yesterday.|The Prusa is crashing when it's cold."})   # (nor is one offered)
        for text in ("Stop Jacques, and then freeze everything!", "My hand is in there! Stop Jacques!", "Freeze! Stop Jacques!", "Emergency!"):
            stops = [c.label for c in commands.parts(Session(FakeWS(), FakeCtx(), "watch", own_key=True).command_for(text)) if c.kind == stop_words.FREEZE]
            self.assertIn("", stops, text)   # (everything)

    def test_nothing_is_lost_behind_an_oh_or_a_name_heard_wrong(self):
        """("Oh and" was no place where a second order could begin: the first of the two was lost. And the order beside "stop Bronzino" was done alone.)"""
        self.check({"todo_add gloves, weather": "Add gloves to my list oh and what's the weather?", "time, timer_query": "what's the time oh and how much time is left?",
                    "note I added the enzyme, stop branzino": "log that I added the enzyme oh and stop branzino|log that I added the enzyme oh and stop bronzino",
                    "timer_cancel, stop branzino": "Cancel the timer and also stop bronzino.|Cancel the timer. Also, stop bronzino.", "time, stop branzino": "Tell me the time then stop bronzino, thanks.",
                    "todo_add gloves, stop branzino, time": "add gloves to my to-do list and stop bronzino then what time is it", "timer_set 600, stop branzino": "set a ten minute timer then stop bronzino please",
                    "note The gel ran oh and the buffer was old": "note that the gel ran oh and the buffer was old", "-": "Stop Bronzino in an hour.|print the case on bronzino"})

    def test_a_stop_behind_what_is_finished(self):
        """"Add gloves to my list stop the Prusa" did neither, and "Remind me at five to order agar, stop Jacques!" was all of it a reminder: he went on
        (what was left open by the review of 2027-01-01). Behind an "and" or a "then" it may be one more thing to be reminded of, and stays that."""
        self.check({"todo_add gloves, stop prusa": "add gloves to my list stop the prusa|Add gloves to my to-do list, stop the Prusa!",
                    "reminder_set order agar, stop jacques": "Remind me at five to order agar, stop Jacques!|Remind me to order agar tomorrow, stop Jacques!|Remind me at five to order agar, stop Jacques, he's crashing!",
                    "note The gel ran well, stop prusa": "Note that the gel ran well, stop the Prusa!", "timer_set 600 check the gel, stop prusa": "Remind me in ten minutes to check the gel, stop the Prusa!",
                    "timer_set 600 gel, stop jacques": "set a timer for ten minutes called gel, stop jacques!",
                    "reminder_set order agar and stop jacques": "remind me at five to order agar and stop jacques", "reminder_set order agar, then halt the robot": "Remind me at five to order agar, then halt the robot.",
                    "reminder_set check the gel, stop Jacques and pour the plates": "Remind me at five to check the gel, stop Jacques and pour the plates.",
                    "note The gel ran stop jacques": "note that the gel ran stop jacques", "note Dana said, stop the Prusa": "Note that dana said, stop the Prusa.", "todo_add stop jacques": "add stop jacques to my list"})
        for text in ("Remind me at five to order agar, stop Jacques!", "Add gloves to my list stop the Prusa"):
            self.assertEqual((cmd := stop_words.heard(text)) and cmd.kind, stop_words.FREEZE, text)
        for text in ("remind me at five to order agar and stop jacques", "Remind me at five to order agar, then halt the robot.", "Remind me in ten minutes, stop Jacques.", "add stop jacques to my list"):
            self.assertIsNone(stop_words.heard(text), text)

    def test_an_accident_goes_before_everything_else(self):
        """"Stop! I got acid in my eye!" made Puck go quiet, and no more. And "Emergency! ..." stopped the machines, and said nothing of the phenol."""
        eye, skin = "at_once Rinse it with water now, with the eye held open", "at_once Rinse it with plenty of running water now"
        for text, *want in (("Stop! I got acid in my eye!", eye), ("Puck, I've got acid in my eye.", eye), ("help i got acid in my eye", eye), ("Emergency! I spilled phenol on my hand!", "machine_freeze ", skin), ("Stop Jacques! I spilled phenol on my hand!", "machine_freeze ", skin),
                            ("the centrifuge is shaking, stop it", "at_once Stop it now, and keep away"), ("oh no my sleeve is on fire", "at_once Onto the floor and roll")):
            for alarm in (False, True):
                s = Session(FakeWS(), FakeCtx(), "watch", own_key=True)
                s._alarm_session = alarm
                got = [f"{c.kind} {c.text}" for c in commands.parts(s.command_for(text)) if c.kind != "stop"]
                self.assertEqual([g[:len(w)] for g, w in zip(got, want, strict=True)], want, (text, alarm, got))
            s._locked = True
            self.assertTrue(s._may_while_locked(s.command_for(text)), text)
        self.check({"note Dana got acid in her eye at three": "note that dana got acid in her eye at three", "todo_add goggles": "add goggles to my list"})   # (what goes into the notebook goes there)

    def test_have_everything_stop_is_no_question(self):
        self.check({"stop": "have everything stop|Have the machines stop!", "machine_all": "have everything stopped|have the machines stopped|Have the machines stop?|did everything stop|has everything stopped"})

    def test_a_stop_that_belongs_to_the_other_order_is_none(self):
        self.check({"timer_set 600": "set a timer for ten minutes and when it rings stop jacques|remind me in ten minutes stop jacques",
                    "timer_cancel stop jacques": "cancel the timer called stop jacques", "note The gel ran stop jacques": "note that the gel ran stop jacques",
                    "-": """what time did you stop jacques|what time does dana stop jacques|what happens if i stop jacques|turn on the light before you stop jacques|when the timer is done stop jacques|
                        what's the time limit before we stop jacques|in ten minutes stop jacques|how long can you stop jacques"""})
        for text in lines("set a timer for ten minutes to check the gel and stop jacques|remind me to check the gel in ten minutes and stop jacques|set a timer for ten minutes and then stop jacques"):
            self.assertIsNone(stop_words.heard(text), text)

    def test_a_blank_and_a_measurement_behind_a_full_stop_only(self):
        self.check({"timer_set 300, machine_act nanodrop blank": "Set a timer for five minutes. Blank the NanoDrop.",
                    "timer_set 300, machine_act nanodrop measure": "Set a timer for five minutes. Measure DNA.",
                    "-": "Look up how to lyse the cells and measure the DNA."})


class Asked(Taken):
    def test_the_timer_on_the_cycler_is_a_timer(self):
        """What ran on the cycler was to be stopped for it."""
        self.check({"timer_cancel cycler": "Stop the timer on the cycler.|Cancel the timer on the cycler.|Cancel the alarm on the cycler, please.",
                    "timer_cancel NanoDrop": "Stop the timer on the NanoDrop.",
                    "timer_cancel gel": "Stop the gel timer on the cycler.",
                    "-": "Stop the timer on the microwave.|Stop the music on the cycler.|End the note on the cycler.",
                    "machine_act simpliamp cancel": "Stop the run on the cycler.|Stop the heating on the cycler.",
                    "machine_act nanodrop cancel": "Stop the measurement on the NanoDrop."})

    def test_a_timer_is_no_print_of_that_name(self):
        self.check({"timer_ask": "Start a timer on the Prusa.", "note_start On the Prusa.": "Start a lab entry on the Prusa.|Start a note on the Prusa.",
                    "note_start With the Prusa.": "Start a note with the Prusa.", "print on prusa": "Start a print on the Prusa.|Print the case on the Prusa.|Start the calibration cube on the Prusa."})

    def test_a_method_and_a_planet_are_no_machine(self):
        self.check({"-": "What can I do with PCR?|Run PCR.|What can we do on Mars?|What can we do with Saturn?|Can you see Saturn?|Can you see Mars?",
                    "what can simpliamp": "What can I do with the PCR machine?|What can you do with the PCR?|What can I do with the cycler?",
                    "what can branzino": "What can we do with the Saturn?|What can you do with the resin printer?"})
        machines.save(Machine("saturn", "Saturn", "elegoo", NOWHERE, ("read", "act")))
        self.assertEqual(self.taken("What can we do with Saturn?"), "what can saturn", "where it is the name they gave it")

    def test_its_own_drivers_in_more_words(self):
        self.check({
            "what can nanodrop": """What can we do with the new nano drop driver now that it's connected?|What else can the NanoDrop driver do?|What can the NanoDrop do?|
                What are you able to do with the NanoDrop?|What can we do with the NanoDrop through you?|What does our NanoDrop driver support?|What does our NanoDrop driver do for us?|
                What features does our NanoDrop driver have?|What's new in our NanoDrop driver?|How does our NanoDrop driver work?|How do we use our NanoDrop driver?|
                Do we have a driver for the NanoDrop?|Did we write a driver for the NanoDrop?|Explain our NanoDrop driver.|I'm talking about the driver we wrote for the NanoDrop.|
                Our NanoDrop driver, what does it do?|What can it do, our NanoDrop driver?|I want to know what we can do with the NanoDrop.""",
            "what can simpliamp": "What is our cycler integration capable of?|Describe the driver we wrote for the cycler.",
            "-": """Where can I download the NanoDrop driver?|Is there a Windows driver for the NanoDrop?|How do I install the NanoDrop software?|What does the NanoDrop software do?|
                What screwdriver do I need for the NanoDrop?|How does a NanoDrop work?|How does the NanoDrop work?|What's a stepper driver for the Prusa?|Is there a better driver for the NanoDrop?|
                What's new in spectrophotometry?|How do we use the NanoDrop?|What does a driver do?|Explain how the NanoDrop works."""})

    def test_what_it_says_it_can_do_is_what_it_does(self):
        """It said that it runs protocols on the SimpliAmp, which it may not where it has no leave to start, and left out that it stops
        Jacques and the printers."""
        said = quick.run(self.says("machine_can", "simpliamp"))
        self.assertNotIn("protocol", said)
        machines.save(Machine("simpliamp", "the SimpliAmp", "simpliamp", NOWHERE, ("read", "act", "start")))
        self.assertIn("start a protocol from its tab", quick.run(self.says("machine_can", "simpliamp")))
        self.assertIn("stop a run", quick.run(self.says("machine_can", "jacques")))
        self.assertIn("pause or stop a print", quick.run(self.says("machine_can", "prusa")))

    async def says(self, kind: str, label: str) -> str:
        return " ".join([line async for line in machines.speak(commands.Command(kind, label=label))])

    def test_how_long_until_jacques_is_done(self):
        """"No timers running.", it said of a robot at work."""
        for text, timers, comes_to in (("How long until Jacques is done?", [], ("machine_status", "jacques", "")),
                                       ("How much time is left on the Prusa?", ["gel"], ("machine_status", "prusa", "")),
                                       ("How long is left on the PCR?", [], ("machine_status", "simpliamp", "")),
                                       ("How long till the print is done?", ["gel"], ("machine_all", "", "printing")),
                                       # (by its name as it was heard: "How long does Bronzino have left?" was told of the timers)
                                       ("How long does Bronzino have left?", [], ("machine_status", "branzino", "")), ("how long until the pressa is done", ["gel"], ("machine_status", "prusa", "")),
                                       ("How long is left on the resin print?", [], ("machine_status", "branzino", "")), ("How long does Bronzino have left?", ["bronzino wash"], None),
                                       ("How long does Jake have left?", [], None), ("How long is left on the press?", [], None), ("How long until the process is done?", [], None),
                                       # (a timer may go by its name)
                                       ("How long is left on the PCR?", ["PCR"], None), ("How long till the print is done?", ["print"], None),
                                       ("How long until the gel is done?", [], None), ("How much time is left?", [], None),
                                       ("How long until the Prusa timer is done?", [], None), ("How long till Jacques and the Prusa are done?", [], None)):
            with self.subTest(text, timers=timers):
                cmd = machines.time_left_on(text, timers)
                self.assertEqual(cmd and (cmd.kind, cmd.label, cmd.text), comes_to)

    def test_the_time_left_and_another_question_is_about_a_timer(self):
        """"How much time is left, and how's the Prusa?" is about a timer, and then about the Prusa."""
        self.check({"timer_query, how is prusa": "How much time is left, and how's the Prusa?"})
        self.assertEqual(quick.run(self.answered("How much time is left, and how's the Prusa?"))[0], "There's no timer running.")
        self.assertEqual(quick.run(self.answered("How much time is left on the Prusa?")), ["<prusa>"])

    async def answered(self, text: str) -> list[str]:
        async def speak(cmd, *more, **kw):
            yield f"<{cmd.label.lower()}>"
        s = Session(FakeWS(), FakeCtx(), "watch", own_key=True)
        with mock.patch.object(s, "device_tool", mock.AsyncMock(return_value=("unknown", None))), mock.patch.object(machines, "speak", speak):
            s._utterance, cmd = text, s.command_for(text)
            s._understood = tuple(commands.parts(cmd))
            return [line async for line in s.run_command(cmd)]

    def test_typed_it_needs_no_watch_either(self):
        async def speak(cmd, *more, **kw):
            yield f"{cmd.kind} {cmd.label.lower()}{cmd.text}."
        with mock.patch.object(machines, "speak", speak):
            for text, said in (("How long until Jacques is done?", "machine_status jacques."), ("how much time is left on the print", "machine_all printing."),
                               ("How long until the gel is done?", ask.NEEDS_A_BODY_SAID)):
                self.assertEqual(quick.run(ask.answer(FakeCtx(), text, "phone"))["say"], said, text)

    def test_after_the_start_no_pattern_is_made_for_the_first_sentence(self):
        """(Some hundred of them cost it a whole second, whatever it was about.)"""
        compiled = functools.lru_cache(maxsize=None)(re.compile)
        with mock.patch.object(machines, "_compiled", compiled), mock.patch.object(stop_words, "_compiled", compiled):
            stop_words.warm()
            made = compiled.cache_info().misses
            for text in lines("""How's Jacques?|What is the melting point of agarose?|What can we do with our NanoDrop driver?|Pause the Prusa right away.|Stop whispering.|
                              How long is left on the resin printer?|Turn on the robot's lights.|Blank the NanoDrop.|Stop the cycler.|Print the case on the Prusa."""):
                commands.parse(text)
                self.assertEqual(compiled.cache_info().misses, made, text)
            # ...and most of them are left alone by a sentence with no machine in it
            compiled.cache_clear()
            commands.parse("What is the melting point of agarose?")
            self.assertLess(compiled.cache_info().misses, made / 3)


class Tests(Theirs, quick.Case):
    def test_the_tests_of_something_are_a_build_s_where_it_is_a_project(self):
        """"Did the tests for mycoplasma pass?" was told how the last build went."""
        self.make_folders()
        self.built(wrong=[GCC], code=2)
        for text in lines("""Did the tests for mycoplasma pass?|Why did the tests for mycoplasma fail?|Did the tests pass for mycoplasma?|Tell me when the tests for mycoplasma are done.|
                          Let me know if the tests for mycoplasma fail.|Did the tests on the samples work?|Did the tests of the new enzyme work?|Did those tests for lead come back?"""):
            cmd = commands.parse(text)
            self.assertFalse(cmd is not None and cmd.kind.startswith(("build_", "project_")), text)
        for text, which in (("Did the tests pass?", ""), ("Why did the tests fail?", ""), ("Did the tests for the scale driver pass?", "scale-driver"), ("Did the tests on the box pass?", ""),
                            ("Why did the tests fail on the box?", ""), ("Tell me when the tests are done.", "")):
            cmd = commands.parse(text)
            self.assertEqual((cmd is not None and cmd.kind[:6], cmd and cmd.text), ("build_", which), text)


class Whispering(unittest.TestCase):
    def test_a_flask_and_a_stirrer_aren_t_its_voice(self):
        for text in lines("Bring it up to the full volume.|Put it back in normal mode.|Set the motor to normal mode."):
            self.assertFalse(commands.out_loud(text), text)
        for text in lines("Bring your voice back to normal.|Use the normal volume.|Talk in your normal voice.|Back to full volume.|Back to normal mode.|Put your voice back in normal mode."):
            self.assertTrue(commands.out_loud(text), text)

    def test_in_a_normal_voice_again_is_no_hour(self):
        """"You can speak in a normal voice again." asked to be told when, as "... at five" does."""
        for text in lines("You can speak in a normal voice again.|Speak at a normal volume again.|You can talk at your usual volume."):
            self.assertIsNone(commands._LATER.fullmatch(text.rstrip(".")), text)
        for text in lines("Talk normally at five.|Talk normally in ten minutes.|You can speak up in a minute."):
            self.assertIsNotNone(commands._LATER.fullmatch(text.rstrip(".")), text)


if __name__ == "__main__":
    unittest.main()
