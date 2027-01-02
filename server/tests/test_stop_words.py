"""The words of the emergency stop (machines/stop_words.py): what is one, what asks first, and what never is.

Parses sentences and nothing else; the machines are made up, at an address nobody has. (What a stop does: test_freeze.py.)"""

import functools
import re
import time
import unittest
from unittest import mock

import quick
from fake_machines import only_here
from puck_server import commands, machines
from puck_server.machines import Machine, alerts, freeze, stop_words
from test_machines import Folder

NOWHERE = "192.0.2.1:9"
THEIRS = (Machine("jacques", "Jacques", "opentrons", NOWHERE, ("read", "act"), ("Jaques", "Jack", "the OT-2", "the OT2", "the robot")),
          Machine("prusa", "the Prusa", "prusalink", NOWHERE, ("read", "act", "start"), ("the MK4", "the 3D printer")),
          Machine("branzino", "Branzino", "elegoo", NOWHERE, ("read", "act"), ("the resin printer", "the Elegoo")),
          Machine("nanodrop", "the NanoDrop", "nanodrop", "stick:nowhere", ("read", "act")),
          Machine("lab-pc", "the lab PC", "computer", "192.0.2.1", ("read",)))
ALL, BOTH_PRINTERS = "", "branzino,prusa"

STOPS = {
    ALL: """Freeze everything!|Freeze all the machines.|Emergency stop!|E-stop!|E stop.|Emergency!|Stop everything!|Stop everything now!|
        Stop all the machines.|Stop the machines.|Pause everything.|Shut everything down!|Everything stop!|Hey Puck, freeze everything!|
        Please stop everything.|Stop, stop, freeze everything!|Freeze, it's crashing!|Freeze! The arm is hitting the rack.|Stop it all!|
        Turn everything off!|Shut it down!|Hold everything!|Cut the power!|Turn off the power!|Stop both of them!|Stop moving!|
        Stop everything it's on fire|Stop everything that's running.|Oh my god stop everything|All machines stop!|Machines, stop!|
        Emergency shutdown!|Emergency off!|Shut off everything!|Stop everything stop everything!|Stop the machine!|Freeze the machine!|
        Stop the motors!|Stop everything and help me!|Stop everything and get out!|Hit the emergency stop!|Press the red button!|
        My hand is stuck!|My finger is caught in the rack!|Stop! My hand is in there!|Stop it, my hand is in there!|
        Oh god my hand is stuck|He's got my hand!|It's got my finger!|The robot has my sleeve!|I'm caught in the robot!|It just hit me!|
        Stop everything right this second!|Stop all three machines!|Pull the plug!|Stop the job!""",
    "jacques": """Stop Jacques!|Jacques, stop!|Jacques, stop, stop!|No! Jacques, stop!|Stop the robot!|Stop the OT-2.|Freeze the OT2.|
        Halt Jacques.|Pause Jacques.|Stop the run on Jacques.|Stop Jacques' arm.|Stop Jack!|Tell Jacques to stop.|Can you stop Jacques?|
        Make the robot stop!|Stop the run.|Stop the arm!|Stop Jacques he's crashing into the tip rack|Oh no stop Jacques|
        Stop Jacques, he's going to hit the rack!|I need you to stop the robot now.|Can somebody stop the robot?|
        Stop the robot it's going the wrong way|Quick, stop Jacques!|Stop Jacques right now!|Jacques is crashing, stop him!|
        Jacques is crashing. Stop him!|Stop Jacques from moving.|Stop the protocol!|Jacques is crashing!|He's crashing!|
        He's hitting the rack!|The robot is crashing. Stop!|Jacques is crashing, stop!|The arm is hitting the rack, stop it!|
        The arm is crashing into the rack stop it|Stop the damn robot!|Stop that robot!|Stop it, Jacques!|Jacques! Stop!|
        Jacques, no, stop!|Jacques no stop!|Jacques, please stop!|Stop Jacques stop Jacques!|Stop the pipette!|Stop Jacques and help me!|
        Stop Jacques and call Dave!|Turn off the robot!|Turn Jacques off!|Shut Jacques down!|Cut the power to Jacques!|
        Stop Jacques he's crashing into slot 3|Jacques is crashing into slot 3!|Jacques is hitting the 96 well plate!|
        Stop Jacques he's hitting the 96 well plate|Stop the robot it's crashing into the 1.5 ml tubes|Stop Jacques the P300 is stuck|
        Stop Jacques he's dropping the tips next to the trash|Stop Jacques right this second|Stop Jacques this minute|Jacques stop moving|
        Jacques, don't move!|Jacques, hold on!|Jacques, no!|Hold still, Jacques!|I said stop Jacques!|Stop pipetting!|Stop his arm!|
        Jacques is grinding!|Jacques is out of control!|Jacques is making a terrible noise!|Jacques has my finger!|Jacques is on my hand!|
        Jacques hit me!|Jacques isn't stopping!|Jacques won't stop!|Stop everything but the printers!""",
    "prusa": """Stop the Prusa!|Freeze the Prusa.|Emergency stop on the Prusa.|Stop the 3D printer!|Stop the pressa!|Freeze the pressa!|
        Stop the Prusa the print came off the bed|Please stop the Prusa, it's printing spaghetti.|Stop the Prusa now it's smoking|
        Turn off the Prusa!|The Prusa is on fire!|Stop the Prusa and get the extinguisher!|There's smoke coming out of the Prusa!|
        Stop the Prusa the first layer came off|Stop the Prusa at once!""",
    "branzino": "Stop Branzino!|Stop the resin printer.|Stop Bronzino!|Freeze the Elegoo!",
    BOTH_PRINTERS: """Stop the print!|Stop printing.|Stop the printers!|Stop both printers!|Stop the print, it came loose!|
        Stop the print it's not sticking|We have to stop the print|Stop the print it's a mess|The nozzle is crashing, stop, stop it!|
        The printer is on fire!|The printer is smoking!|Stop the nozzle!|Stop the bed!|Printer, stop!|Stop the stupid printer!|Turn the printer off!|
        Stop the print the first layer isn't sticking|Stop the print the layers are shifting|There's smoke coming from the printer!|
        The printer is leaking!|Stop everything except Jacques!""",
    "branzino,jacques": "Stop everything but the Prusa!|Pause everything except for the Prusa.",
    "jacques,prusa": """Stop Jacques and the Prusa!|Stop Jacques, the Prusa!|Freeze Jacques and the Prusa.|Stop Jacques and stop the Prusa!"""}
# ...and as it is really said: with a word that is only yelled, or what is the matter and no mark between (a recognizer writes none), with a name as
# it was heard, or mistyped (a review, 2027-01-01: of 6,500 such stops, made by rule and by hand, one in four was none, or another machine's)
YELLED = {
    "jacques": """Crap, stop Jacques!|crap stop jacques|ow ow stop the robot|Uh oh, stop Jacques.|ugh jacques stop|hold on stop jacques|Damn it, stop Jacques!|god damn it just stop jacques|
        stop jacques dammit|stop jacques damn it|stop jacques you idiot|Stop Jacques, you stupid robot!|stop jacques shit|stop jacques for god's sake|stop jacques ow|jacques stop jacques stop|
        freeze jacques freeze|Jacques! Jacques! Stop!|stop - jacques|jacques emergency stop|hit the emergency stop on jacques|Emergency! Jacques!|Emergency! Stop Jacques!|emergency can you stop jacques|
        i need jacques stopped|what are you doing stop jacques|
        it's hitting the rack stop jacques|there's no tip stop jacques|no tips stop jacques|wrong plate stop jacques|that's the wrong plate stop jacques|i forgot the tips stop jacques|
        he dropped the tip we have to stop jacques|he missed the well stop jacques|the lid is still on stop jacques|the plate isn't there stop jacques|i messed up stop jacques|
        stop jacques that isn't right|stop jacques there's no tip|stop jacques wrong plate|the robot freeze he missed the plate|i forgot the tips, jacques freeze|Jacques just crashed!""",
    "prusa": """the print came loose stop the prusa|the bed isn't clear stop the prusa|it isn't sticking stop the prusa|it ran out of filament the prusa freeze|stop the prusa damn|uh oh stop the prusa|
        the prusa the prusa stop|The Prusa caught fire!""",
    "branzino": "the vat is leaking, stop Branzino!|the vat is leaking stop branzino|the vat is empty stop branzino|there's resin everywhere stop branzino",
    "jacques,prusa": "the arm is crashing into the rack stop the prusa",
    BOTH_PRINTERS: "the printer, no, stop!|the printer please stop|print stop|make it stop printing|tell the printer to stop|stop the print wrong file|emergency stop printing"}
MISHEARD = {
    "jacques": """stop jock|stop jock he's crashing|oh no stop jax|can you stop zhak please|stop the oh tee two|stpo jacques|sotp the robot|stop teh robot|stop the robto|stop jaqcues|freez jacques|
        please stop the oh tee two he's crashing""",
    "prusa": "stop the pressa|stop the pruza|please stop the pressa it's smoking|the bed isn't clear stop the pruza|stop the mark 4|stop the mark four it's spaghetti|stop the prsua|stop teh pressa",
    "branzino": "stop bronzino|please stop bronzino the vat is empty|stop bronzino the vat is leaking|the vat is empty stop bronzino|stop bronzino's print|i need bronzino stopped",
    "jacques,prusa": "stop jax and the pressa", BOTH_PRINTERS: "stop the pirnt|stop teh printers", ALL: "stop everthing|stop all machiens"}
SEVERAL = {
    "jacques,prusa": """stop jacques stop the prusa|stop both jacques and the prusa|stop jacques and also the prusa|stop jacques plus the prusa|jacques and the prusa stop|tell jacques and the prusa to stop|
        oh no stop jacques and the prusa|stop jacques and the prusa you idiot|stop jacques the prusa|stop the prusa jacques|i need jacques and the prusa to stop""",
    "branzino,jacques,prusa": "stop jacques branzino and the prusa|stop jacques, branzino and the prusa|jacques branzino and the prusa stop|stop jacques and both printers"}
EVERYTHING = """stop all|stop everything emergency|stop it my hand is in there|stop stop my hand|ow my hand|help my hand|my arm is stuck|my arm is in there|My wrist is caught!|stop my arm is stuck|
    make the machines stop|the machines please stop|everything, no, stop!|all machines halt something's burning"""
BARE = "Freeze!|Freeze.|Freeze, freeze!|Halt!|Abort!|Puck, freeze!|No, no, stop! Freeze!|Freeze, everybody!|Everybody freeze!|I said freeze!|Fire!|Fire! Fire!|Smoke!|There's a fire!|there's a fire in the lab"
STOP_IT = """Stop it!|Stop, stop!|Stop! Stop! Stop!|No, no, stop, stop!|Stop him!|Stop that!|Make it stop!|Stop it, stop it!|Stop that thing!|
    Stop right now!|Stop now!|No no no stop!|Oh no, stop!|Oh my god, stop!|Stop whatever you're doing!|I said stop!|Everybody stop!|
    Don't move!|Stand still!|shit shit stop|ow ow stop|crap stop|nobody move|no one move|nobody move freeze"""
# Nothing but pronouns: what is said of tubes, too, and of whatever rings
IT = "Stop both!|Stop all three!|Stop them all!|Freeze both.|Freeze them all.|Pause it all.|Shut it off!|Shut them down.|Turn them both off.|Power it down."
ENDS = {
    ALL: "Kill everything.|Abort everything!|Cancel everything for good.|Stop everything for good.",
    "jacques": "Cancel the run on Jacques.|Abort the run on the robot.|Kill Jacques.|Abort the run!|Kill Jacques he's broken",
    "prusa": "End the print on the Prusa.|Cancel the print on the Prusa, it failed.",
    BOTH_PRINTERS: "Kill the print.|Cancel the print.|Stop the print for good.|Cancel the print it failed",
    "branzino": "Kill Bronzino!"}
RESUMES = {ALL: "Resume everything.|Unfreeze the machines.", "jacques": "Resume Jacques.|Let Jacques go on.|Resume the run on Jacques.|Continue Jacques.",
           BOTH_PRINTERS: "Resume the print.|Unpause the print.|Continue the print.|Continue with the print.|Continue printing.", "jacques,prusa": "Resume Jacques and the Prusa."}
# What is said once something is frozen, about that; anything else, or nothing, as long as nothing is
WHILE_FROZEN = {"machine_resume": """Resume.|Unfreeze.|Let them go on.|Carry on with the machines.|False alarm.|It was a false alarm.|
        Never mind.|That was an accident.|I didn't mean that.|Continue.|Go on.|Carry on.|Continue with the run.""",
                "machine_kill": "Kill it.|Kill it for good.|End it for good.|Cancel it.|Stop them for good."}
NEVER = """Stop.|Stop listening.|Stop whistling.|Stop pushing.|Stop talking.|Stop the timer.|Stop the gel timer.|Stop the NanoDrop.|Pause the print.|Pause the Prusa.|
    Freeze the samples at minus eighty.|Freeze it.|Freeze them.|How do I freeze competent cells?|Freeze, thaw cycles are bad for enzymes.|
    Freeze thaw cycles.|Freeze three aliquots.|Did it freeze?|The water might freeze.|Halt the reaction with EDTA.|Stop the reaction.|
    Stop the gel.|Stop the centrifuge.|Stand down.|Cancel the timer.|Cancel that.|Kill the bacteria.|End entry.|End the entry.|
    Everything is fine.|Stop everything in tube four from growing.|What's the emergency stop for?|Pause the protocol.|Shut up.|Stop the music.|
    Kill the lights.|Emergency exit.|Note that I stopped everything at five.|Don't stop the print.|Do not stop Jacques.|
    Why did the Prusa stop?|Did Jacques stop?|When will the print stop?|Is the print stuck?|Stop the print at layer fifty.|
    Stop the print when it's done.|Stop Jacques after the next step.|If Jacques crashes, freeze everything.|Remind me to stop the Prusa at five.|
    Set a timer to stop the gel.|Freeze everything in the box at minus eighty.|Freeze the broken cells that came off the plate.|
    Jacques, freeze the samples.|Kill everything that grows in that flask.|What kills everything in the flask?|
    What happens if I say stop everything?|When I say freeze, set a timer.|How do I stop the robot?|Should I stop the print?|
    Jacques stopped.|The Prusa stopped by itself.|Turn off the flashlight.|Turn off the light.|Turn it off.|The gel is leaking, stop it.|
    Pause.|Resume.|Unfreeze.|Kill it.|Cancel it.|End it.|Continue.|Go on.|Never mind.|False alarm.|Continue the entry.|
    Continue the protocol.|Continue with the next step.|Continue the timer.|Continue the run.|
    What's an emergency stop?|Stop codons end translation.|The stop solution is on the shelf.|Halt and catch fire is a show.|
    Abort the mission is what they said.|Turn on the lights on Jacques.|How are my machines?|Is the power off?|Stop the bleeding.|
    Put a stop codon in the primer.|Cross off stop the gel.|Search for emergency stop buttons.|Remember that Jacques stops at slot seven.|
    Please stop.|No, stop.|Wait, stop.|Hold on.|Turn off the heat block.|Shut the lid.|Turn off the lights on the robot.|
    Where is the kill switch?|What does the red button do?|Press the red button on the centrifuge.|
    Jacques is hitting the rack every time I run this protocol.|Jacques is crashing?|Is Jacques crashing?|Jacques was crashing into the rack.|
    Why is Jacques crashing?|The printer isn't on fire.|Is the printer on fire?|What do I do when the printer is on fire?|
    The printer was on fire yesterday.|The Prusa is hitting its target temperature.|The printer is burning through filament.|
    The nozzle hit the bed, so I had to stop it.|The arm hit the rack and I couldn't stop it.|My computer is crashing.|
    The cells are crashing.|The gel is burning.|My hand hurts.|My hands are in the hood.|My hand is cold.|I caught my finger in the door yesterday.|
    The lid is stuck.|The tip is stuck on the pipette.|My sample is stuck in the tube.|He's hitting the gym.|The robot is on the Wi-Fi.|
    Stop Jacques and the print when it's done.|Stop Jacques when he crashes.|Cancel both.|Cancel all of them.|
    Stop the print at layer 50.|Stop the print at 50 percent.|Stop the Prusa at 5.|Stop Jacques in 5 minutes.|Stop the print after the first layer.|
    Stop the print at the first layer.|Stop Jacques before 3 o'clock.|Stop the Prusa next time.|The pipette is leaking.|The column is leaking.|
    The gel is still running.|It's still running.|It's still moving.|It's not stopping.|Jacques is still running.|Jacques is still running?|I'm stuck.|
    I'm stuck on this problem.|I've got my hands full.|I hit my hand.|She's got my pipette.|Is there smoke coming from the printer?|
    There's smoke in the bottle.|Fire up the centrifuge.|Hold the door.|Hold it.|Freeze everything but the enzymes.|Jacques is making noise.|
    What if Jacques hits me?|It just hit me that I forgot the primers.|Jacques is still moving.|The robot is still moving.|The centrifuge is making a terrible noise.|Pull the plug on that project.|I said stop at five.|
    My gloves are on the printer.|Jacques is on the left.|He's holding my beer."""
# The near misses of YELLED and the others: what is told of a stop, with something the matter in it, or sounds like one
SPOKEN_OF = """I can't reach Jacques! Stop it by hand. I keep trying.|I can't reach the Prusa! Stop it by hand.|the Prusa: stop it by hand|he told me stop jacques|the manual says stop the printer|the crash made me stop the prusa|a jam forced me to stop the print|the error didn't stop jacques|the crash won't stop jacques|
    something broke so i had to stop jacques|it came loose so i stop the prusa|the fire alarm will stop the machines|a clog can stop the printer|in case of fire stop the machines|after the crash they stop jacques|
    if it's broken you stop jacques|i mean if it crashes, stop branzino|by the way if it crashes, stop jack|when it's stuck stop the prusa|no, in ten minutes stop jacques|no, did anyone stop jacques|no i'm not sure we should stop jacques|i don't think we should stop jacques|
    not sure we should stop the prusa|there's no need to stop jacques|there's no button to stop the prusa|i saw dana stop the prusa|i had dana stop the prusa|he won't let me stop jacques|nobody stop jacques|
    it's dangerous to open the door and stop the print|it's wrong to stop jacques|the wrong button will stop the prusa|i forgot to stop jacques|i forgot how to stop the prusa|i missed my stop|
    there's no stop codon in it|the print came loose and dana will stop the prusa|it's stringy but don't stop the print|make a note there's no tip stop jacques|note that there was no tip so we stop jacques|
    the emergency stop on jacques is broken|does jacques have an emergency stop|who hit the emergency stop on the prusa|you have to stop jacques by hand|i need jacques stopped by five|i need jacques fixed|
    i washed the cells freeze everything|i lost the cells freeze everything|the cells are empty freeze all of them|freeze everything that isn't labeled|freeze everything that fell over|jacques freeze the samples|
    freeze all|stop all the timers|stop all alarms|my arm hurts|his arm is stuck|help me with my hand cream|nobody moves the plates without asking|there's a fire extinguisher by the door|there's a fire drill at noon|
    the prusa caught fire last year|did the prusa catch fire|what if jacques just crashed|the server just crashed|
    stop the press|stop the pressure|stop the process|stop the brush|stop check|stop at two|stop the joke|stop the jock|stop the jacuzzi|stop the sprint|stop the prince|stop jake it's not funny|jake stop it that's gross|
    the robto is cute|is the robto ok|stopp codon|a stpo codon is uag|
    jacques and dana stop for lunch|jacques and the prusa stopped|did jacques and the prusa stop|when jacques and the prusa stop tell me|tell dana and raj to stop|get the students to stop talking|
    paper jams stop the print|smoke detectors stop the prusa|leaks stop the resin printer|the prusa stop button is broken|the print stop function is broken|it crashed when did jacques stop|it's stuck will jacques stop|
    print stop signs|ask the printer to stop by at noon|make it stop printing at layer ten when it's done"""


def lines(text: str) -> list[str]:
    return [s for s in (s.strip() for s in text.replace("\n", " ").split("|")) if s]


class Case(Folder, quick.Case):
    def setUp(self):
        super().setUp()
        here = only_here()   # (nothing here is to talk to anybody)
        here.__enter__()
        self.addCleanup(here.__exit__, None, None, None)
        for m in THEIRS:
            machines.save(m)
        patch = mock.patch.object(alerts, "WATCHER", alerts.Watcher())
        patch.start()
        self.addCleanup(patch.stop)

    def sorted(self, cmd):
        return ",".join(sorted(cmd.label.lower().split(","))) if cmd is not None else None


class Words(Case):
    def test_every_way_to_shout_it_is_a_stop_at_once(self):
        for label, said in STOPS.items():
            for text in lines(said):
                with self.subTest(text):
                    cmd = stop_words.heard(text)
                    self.assertIsNotNone(cmd, "not taken for a stop")
                    self.assertEqual((cmd.kind, self.sorted(cmd)), (stop_words.FREEZE, ",".join(sorted(label.split(",")))))
                    self.assertNotEqual(cmd.text, "bare", "it would wait to hear whether more comes")

    def test_yelled_misheard_mistyped_and_several_at_once(self):
        for said in (YELLED, MISHEARD, SEVERAL, {ALL: EVERYTHING}):
            for label, texts in said.items():
                for text in lines(texts):
                    with self.subTest(text):
                        cmd = stop_words.heard(text)
                        self.assertIsNotNone(cmd, "not taken for a stop")
                        self.assertEqual((cmd.kind, self.sorted(cmd)), (stop_words.FREEZE, label))
                        self.assertNotEqual(cmd.text, "bare", "it would wait to hear whether more comes")

    def test_what_is_only_told_of_a_stop_is_none(self):
        for text in lines(SPOKEN_OF):
            with self.subTest(text):
                self.assertIsNone(stop_words.heard(text))
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind in stop_words.KINDS, cmd)

    def test_two_that_sound_alike_both_stand_still(self):
        machines.save(Machine("jacky", "Jaxx", "opentrons", NOWHERE, ("read", "act")))
        for text in ("Stop Jocques!", "Please stop Jocques, he's crashing!"):
            self.assertIn("jacques", self.sorted(stop_words.heard(text)) or "", text)

    def test_no_sentence_takes_long(self):
        """("Now" twenty-six times and "they stop it" was looked at for a minute, and the whole server with it.)"""
        for word in ("now", "no", "help", "damn it", "oh no", "right now", "stop", "stop it", "jacques", "stop jacques", "it's wrong", "no tip", "there's no tip", "jacques and", "stop the prusa and", "emergency", "ow"):
            for longest in (96, stop_words.LONGEST - 1):   # (what is longer isn't read at all. The short one first: what doubles with each word fails there, and doesn't hang)
                for end in (" they stop it", " stop jacques", " stop jacques he's crashing"):
                    text = (f"{word} " * longest)[:longest - len(end)].rstrip() + end
                    at = time.process_time()
                    stop_words.heard(text)
                    self.assertLess(time.process_time() - at, 1.0, text)

    def test_one_alone_is_no_list(self):
        """("Kill Jacques freeze the Prusa for good": a list of one, and made into a sentence again it was this one, without an end.)"""
        for verb in ("kill", "end", "cancel", "stop", "freeze", "resume", "continue"):
            for other in ("stop", "freeze", "halt", "kill"):
                for end in ("", " for good", " for good now"):
                    stop_words.heard(f"{verb} jacques {other} the prusa{end}")   # (RecursionError)
        self.assertEqual(self.sorted(stop_words.heard("stop jacques stop the prusa for good")), self.sorted(stop_words.heard("stop jacques and the prusa for good")))

    def test_the_words_that_may_be_the_beginning_of_something_else_wait_a_moment(self):
        for text in lines(BARE):
            with self.subTest(text):
                cmd = stop_words.heard(text)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, "", "bare"))

    def test_stop_it_is_one_too_and_says_which_words_it_was(self):
        for text in lines(STOP_IT):
            with self.subTest(text):
                cmd = stop_words.heard(text)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, "", "it"))

    def test_nothing_but_pronouns(self):
        """"Freeze them all.", in a lab entry, and "Shut them off!", as two timers ring: both had the machines stop."""
        for text in lines(IT):
            with self.subTest(text):
                cmd = stop_words.heard(text)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, "", "it"))
                self.assertFalse(stop_words.said_plainly(cmd))
        self.assertEqual(stop_words.heard("Kill them all.").text, "it")

    def test_ending_a_job_is_a_stop_first(self):
        for label, said in ENDS.items():
            for text in lines(said):
                with self.subTest(text):
                    cmd = stop_words.heard(text)
                    self.assertIsNotNone(cmd)
                    self.assertEqual((cmd.kind, self.sorted(cmd)), (stop_words.KILL, label))

    def test_letting_go_on_is_never_done_at_once(self):
        for label, said in RESUMES.items():
            for text in lines(said):
                with self.subTest(text):
                    self.assertIsNone(stop_words.heard(text))
                    cmd = commands.parse(text)
                    self.assertIsNotNone(cmd)
                    self.assertEqual((cmd.kind, self.sorted(cmd)), (stop_words.RESUME, label))

    def test_ordinary_talk_never_stops_a_machine(self):
        for text in lines(NEVER):
            with self.subTest(text):
                self.assertIsNone(stop_words.heard(text))
                cmd = commands.parse(text)
                self.assertFalse(cmd is not None and cmd.kind in stop_words.KINDS, cmd)

    def test_what_is_said_of_what_is_frozen(self):
        freeze.FREEZER.all, freeze.FREEZER.changed = True, freeze.time.time()
        for kind, said in WHILE_FROZEN.items():
            for text in lines(said):
                with self.subTest(text):
                    cmd = commands.parse(text)
                    self.assertIsNotNone(cmd)
                    self.assertEqual((cmd.kind, cmd.label), (kind, ""))

    def test_it_is_still_moving(self):
        """What is shouted when a stop hasn't helped: once more then, and Puck says where the real switch is. Of a gel, the rest
        of the day. (NEVER)"""
        shouts = ("It's still moving!", "It's not stopping!", "He's not stopping!", "It won't stop!", "Why isn't it stopping!",
                  "But it's still running!", "It's still printing!", "They're still moving!")
        freeze.FREEZER.all, freeze.FREEZER.changed = True, freeze.time.time()
        for text in shouts:
            with self.subTest(text):
                cmd = stop_words.heard(text)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, "", "still"))
        for text, which in (("Jacques is still moving!", "jacques"), ("The Prusa hasn't stopped!", "prusa"), ("Jacques didn't stop!", "jacques")):
            self.assertEqual((cmd := stop_words.heard(text)) and (cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, which, "still"), text)
        for text in ("The gel is still running.", "Is Jacques still moving?", "Is it still moving?"):
            self.assertIsNone(stop_words.heard(text), text)
        freeze.FREEZER.changed -= 600
        for text in (*shouts, "Jacques is still moving."):
            self.assertIsNone(stop_words.heard(text), "long after it")

    def test_the_run_is_the_robot_s_while_that_one_runs(self):
        """(With a print paused, "Abort the run!" was about the print: and a yes, as Puck had just asked whether to end it.)"""
        freeze.FREEZER.items["prusa"] = freeze.Held("prusa", "the Prusa", "prusalink", want="hold", done=True, how="paused")
        freeze.FREEZER.changed = freeze.time.time()
        for text in ("Abort the run!", "End the run.", "Kill the run!"):
            self.assertEqual((cmd := stop_words.heard(text)) and (cmd.kind, cmd.label), (stop_words.KILL, "jacques"), text)
        self.assertEqual(commands.parse("Kill it.").label, "prusa")
        freeze.FREEZER.items["jacques"] = freeze.Held("jacques", "Jacques", "opentrons", want="hold", done=True, how="paused")
        self.assertEqual(self.sorted(commands.parse("Abort the run!")), "jacques,prusa", "what is frozen, then")

    def test_asked_whether_it_stopped(self):
        for text in ("Is Jacques paused?", "Did Jacques stop?", "Has the Prusa stopped?", "Is the robot still moving?", "Is Jacques frozen?"):
            cmd = commands.parse(text)
            self.assertEqual(getattr(cmd, "kind", None), "machine_status", text)
        for text in ("What's frozen?", "Is everything frozen?", "Did everything stop?", "Are the machines paused?", "Have all the machines stopped?"):
            cmd = commands.parse(text)
            self.assertEqual((getattr(cmd, "kind", None), cmd and cmd.text), ("machine_all", "frozen"), text)
        self.assertIsNone(commands.parse("Did it stop?"))
        freeze.FREEZER.all, freeze.FREEZER.changed = True, freeze.time.time()
        for text in ("Did it stop?", "Are they all paused?", "What did you freeze?", "Did you stop everything?"):
            self.assertEqual(getattr(commands.parse(text), "text", None), "frozen", text)

    def test_go_on_is_about_the_machines_only_right_after_it(self):
        freeze.FREEZER.all, freeze.FREEZER.changed = True, freeze.time.time() - 600
        for text in ("Go on.", "Continue.", "Never mind.", "False alarm."):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), stop_words.RESUME, text)
        self.assertEqual(commands.parse("Resume.").kind, stop_words.RESUME)

    def test_the_run_that_goes_on_is_the_robot_s(self):
        for mid, kind in (("prusa", "prusalink"), ("jacques", "opentrons")):
            freeze.FREEZER.items[mid] = freeze.Held(mid, mid, kind, want="hold", done=True, how="paused", ours=True, job="7", asked="7")
            for text in ("Resume the run.", "Continue the run."):
                self.assertEqual((cmd := commands.parse(text)) and (cmd.kind, cmd.label), (stop_words.RESUME, "" if mid == "prusa" else "jacques"), text)

    def test_the_words_nobody_dictates(self):
        for text in ("Stop everything!", "Emergency stop!", "Stop Jacques!", "Stop the Prusa!", "Freeze everything.", "My hand is stuck!",
                     "Jacques is crashing!", "The printer is on fire!", "Stop Jacques he's crashing into the rack", "The arm is hitting the rack, stop it!"):
            self.assertTrue(stop_words.said_plainly(stop_words.heard(text)), text)
        for text in ("Freeze.", "Halt.", "Pause the robot.", "Stop the run.", "Abort the run.", "Stop the protocol.", "Stop it.", "Cut the power.",
                     "Turn everything off.", "Turn off the robot.", "Stop the motor.", "Stop the machine.", "Stop Jacques and wipe the deck."):
            self.assertFalse(stop_words.said_plainly(stop_words.heard(text)), text)

    def test_the_first_stop_isn_t_the_one_that_makes_the_patterns(self):
        """(It cost that one a quarter of a second.)"""
        compiled = functools.lru_cache(maxsize=None)(re.compile)
        with mock.patch.object(machines, "_compiled", compiled), mock.patch.object(stop_words, "_compiled", compiled):
            stop_words.warm()
            made = compiled.cache_info().misses
            self.assertGreater(made, 5)
            for text in ("Stop Jacques!", "Kill the Prusa!", "Turn Branzino off!", "Oh no stop Jacques he's crashing", "Jacques is crashing!"):
                stop_words.heard(text)
            self.assertEqual(compiled.cache_info().misses, made, "made for the shout itself")

    def test_a_shout_behind_a_question_is_one(self):
        for text, label in (("What's the melting temperature of my primer? Stop everything!", ""), ("Tell me the time. Stop Jacques!", "jacques"),
                            ("How long do I spin it? Stop the Prusa! What was that?", "prusa"),
                            ("Stop Jacques. And set a timer for five minutes.", "jacques")):
            cmd = stop_words.heard(text)
            self.assertIsNotNone(cmd, text)
            self.assertEqual((cmd.kind, cmd.label, cmd.text), (stop_words.FREEZE, label, "more"), text)
        self.assertEqual(stop_words.heard("What's in the box? Freeze!").text, "bare")
        for text in ("Freeze. What was that?", "The sign says: stop everything. Isn't that odd?", "Is it cold? Freeze the samples."):
            self.assertIsNone(stop_words.heard(text), text)

    def test_however_long_the_question_in_front_of_it_was(self):
        question = ("I have a lysate that went through three rounds of freezing and thawing over the weekend, because somebody left "
                    "the door of the freezer open, and I wonder how much of the enzyme is still active in there. ")
        self.assertGreater(len(question), stop_words.LONGEST)
        self.assertIsNone(stop_words.heard(question))
        for shout, which in (("Stop everything!", ""), ("Stop Jacques!", "jacques"), ("Oh no stop Jacques he's crashing into the rack", "jacques")):
            cmd = stop_words.heard(question + shout)
            self.assertEqual((cmd.kind, cmd.label), (stop_words.FREEZE, which), shout)
        self.assertIsNone(stop_words.heard(question.replace(". ", ", ") + "and stop everything"), "one sentence without an end")

    def test_what_else_was_asked_for_is_done_as_well(self):
        every = [c.kind for c in commands.parts(commands.parse("Set a timer for ten minutes. Stop Jacques."))]
        self.assertEqual(every, ["timer_set", "machine_freeze"])
        every = [c.kind for c in commands.parts(commands.parse("Stop Jacques and set a timer for ten minutes."))]
        self.assertEqual(every, ["machine_freeze", "timer_set"])

    def test_without_machines_that_can_be_stopped_these_are_ordinary_words(self):
        for m in THEIRS:
            machines.remove(m.id)
        machines.save(THEIRS[-1])
        for said in (*STOPS.values(), BARE, STOP_IT, *ENDS.values()):
            for text in lines(said):
                self.assertIsNone(stop_words.heard(text), text)

    def test_the_print_is_on_the_printer_that_prints(self):
        with mock.patch.object(alerts.WATCHER, "last", lambda mid: object() if mid == "prusa" else None):
            self.assertEqual(stop_words.heard("Stop the print!").label, "prusa")


if __name__ == "__main__":
    unittest.main()
