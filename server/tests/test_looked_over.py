"""What a reviewer found who said 17,400 sentences to 1.47.3 and to what was to become 1.47.4 (2027-01-02), and then 3,100, 8,100, 6,300 and 2,800 more, each time to what had been mended;
and with what each should have come to.

A change that hears more stops has three ways to go wrong: a stop that was heard before isn't any more, something that is only told, planned or dictated is one
now, and an order beside it goes without a word. All three had happened."""

from puck_server import commands
from puck_server.machines import stop_words
from puck_server.session import Session
from test_session import FakeCtx, FakeWS
from test_stop_words import lines
from test_taken_for_a_command import BOTH, Taken

LEFT = "not_done"


def behind(front: str, tails: str) -> list[str]:
    return [front + ("" if tail[0] == "," else " ") + tail for tail in lines(tails)]


class LookedOver(Taken):
    def outcome(self, text: str) -> tuple[str, str]:
        """(which machines stand still, at once or in the end, and "-" for none; what it is taken for)"""
        taken, heard = self.taken(text), stop_words.heard(text)
        each = [p.removeprefix("stop").removeprefix("end").strip() or "all" for p in taken.split(", ") if p.split(" ")[0] in ("stop", "end")]
        if heard is not None:
            each.append(",".join(sorted(heard.label.split(","))) or "all")
        return ", ".join(sorted({*each})) or "-", taken

    def stops(self, which: str, said: str):
        for text in lines(said):
            with self.subTest(text):
                self.assertEqual(self.outcome(text)[0], which)

    def stops_none(self, said: str):
        for text in lines(said):
            with self.subTest(text):
                self.assertEqual(self.outcome(text)[0], "-", self.outcome(text))
                self.assertNotRegex(self.outcome(text)[1], r"machine_act .*(?:pause|cancel)")

    def nothing_is_left(self, said: str):
        for text in lines(said):
            with self.subTest(text):
                self.assertNotIn(LEFT, self.taken(text))

    def something_is_left(self, said: str):
        for text in lines(said):
            with self.subTest(text):
                self.assertIn(LEFT, self.taken(text))


class AStopIsAStop(LookedOver):
    def test_beside_what_somebody_says_to_himself(self):
        self.stops("all", """Stop everything, what was I thinking!|Stop everything, which idiot left the lid open!|Stop everything, why do I always forget the lid?|Emergency stop, what was I thinking!|
            Stop the machine, what was I thinking!""")
        self.stops("jacques", """Stop Jacques, what was I thinking!|Pause Jacques, what was I thinking.|What was I thinking, stop Jacques!|Why do I keep doing this, stop the robot.|Which idiot put that there, stop Jacques!""")
        self.check({"machine_act pause": "Pause the print, why do I always forget the magnets."})
        self.nothing_is_left("Stop everything, what was I thinking!|Pause Jacques, what was I thinking.|Why do I keep doing this, stop the robot.")
        # (a real question is none of that)
        self.something_is_left("""Set a timer for five minutes. Why do we always keep enzymes on ice?|Why do we still use ethidium bromide? Set a timer for five minutes.|What was I doing yesterday? Set a timer for five minutes.""")

    def test_can_you_also_with_no_mark_in_front(self):
        self.check({
            "timer_set 600, stop jacques": "Set a timer for ten minutes can you also stop Jacques|Set a timer for ten minutes could you also stop Jacques",
            "timer_set 1200, stop": "start a timer for twenty minutes can you also stop everything",
            "machine_act pause, stop jacques": "pause the print could you also stop jacques",
            "flashlight white, stop jacques": "turn on the flashlight can you also stop jacques",
            "time, stop jacques": "what time is it can you also stop jacques",
            "timer_set 600 gel, stop jacques": "Set a ten minute timer for the gel can you also stop Jacques",
            "timer_set 600, todo_add gloves": "Set a timer for ten minutes can you also add gloves to my list",
            "timer_set 600, flashlight white": "Set a timer for ten minutes can you also turn on the flashlight",
            "timer_set 600, machine_act pause": "Set a timer for ten minutes can you also pause the print",
            "todo_add gloves, timer_set 600": "add gloves to my list could you also set a timer for ten minutes",
            "todo_add foil": "Could you also put foil on my list?|Can you also put foil on my list"})

    def test_not_only_by_name(self):
        """"Stop everything, call an ambulance!" stopped nothing, in every version."""
        self.stops("all", """Stop everything, call an ambulance!|Stop all the machines, call Tom.|Stop the machines, call Tom.|Stop the machine, call Tom.|Stop everything, play some music.|Freeze everything, call an ambulance!|
            Oh my god, stop everything, call an ambulance!|Stop everything, get me a bandage!""")
        self.stops("jacques", "Pause Jacques, call Tom.|Pause the robot, call Tom.")
        self.stops("branzino,prusa", "Kill the print, call Tom.|Stop the print, call Tom.")
        self.check({"machine_act pause, not_done": "Pause the print, play some music.|Pause the print, call Tom."})

    def test_with_words_in_front(self):
        self.stops("jacques", """We need to stop Jacques, call Tom.|First stop Jacques, then call Tom.|Somebody stop Jacques, call an ambulance!|Tom, stop Jacques, call an ambulance!|Ouch, stop Jacques, get me a bandage!|
            There's no tip, stop Jacques, call Tom.|Somebody stop Jacques!|Help me stop Jacques!|Do you think you could stop Jacques?|Jacques dropped a tip again, stop him please.|Hannah, could you stop Jacques?|Hannah, can you stop Jacques for me?|Stop Jacques please and thank you""")

    def test_what_only_looks_as_if_it_took_it_back(self):
        self.stops("jacques", """Stop Jacques, for the last time!|Stop Jacques, when's lunch?|Stop Jacques, looks like a bad tip.|Stop Jacques, every other tip is missing.|Stop Jacques, did that work?|
            Stop Jacques, in a minute there's going to be a mess.|Stop Jacques, before the next plate is ruined.|Stop Jacques, before he ruins the next plate.""")

    def test_these_take_nothing_back(self):
        for tail in lines("""one more time!|one more thing.|one more crash and he's done.|let him cool down.|let him be.|wait until I'm back.|wait until I say so.|last thing he did was hit the rack.|cancel it!|cancel that!|forget the rest.|
                this evening is a mess.|right now!|right away!|right there!|I said stop!|wait for me!|one of the tips is loose.|first the tips fell, now this.|let me see.|let's look.|let Tom in."""):
            with self.subTest(tail):
                self.assertIsNotNone(stop_words.heard(f"Stop Jacques, {tail}"), tail)
        self.stops("-", "Dave, pause the print, it's failing.|Stop, not the Prusa! Pause the other one.|Stop, not Jacques!")
        self.stops("jacques", """I told you, stop Jacques!|I told you to stop Jacques!|Repeat that, stop Jacques.|Say that again, stop Jacques.|I asked you to stop Jacques!|I already told you to stop Jacques!|I said, stop Jacques!|I keep telling you to stop Jacques!|Tell me the time, stop Jacques.|
            Spell it, stop Jacques!""")

    def test_without_a_mark(self):
        self.stops("jacques", "stop jacques call an ambulance|stop jacques too fast|stop jacques is that blood|stop jacques call tom|stop jacques play some music")

    def test_for_how_long_and_why(self):
        self.stops("jacques", """Stop Jacques for twenty-five minutes.|Stop Jacques for twenty five minutes.|Stop Jacques for 25 minutes.|Stop Jacques for a couple minutes.|Stop Jacques for a quarter of an hour.|Stop Jacques until it's safe.|
            Stop Jacques until the plate is in.|Stop Jacques while the plate is out.|Stop Jacques so Tom can get in there.|Stop Jacques overnight.|Stop Jacques for the night.""")


class ItIsNoStop(LookedOver):
    def test_later_or_told_to_somebody_else(self):
        self.stops_none("""Stop Jacques for ten minutes when he's done with this plate.|Stop the Prusa for ten minutes at five.|Stop Jacques for an hour tomorrow.|Stop Jacques for ten minutes, not now, at five.|
            Pause the print for ten minutes after the first layer.|Tell Marta we have to stop the print until Monday.|I told Tom we need to stop Jacques while I load the tips.|Tell Tom we have to stop Jacques.""")

    def test_how_it_is_done_while_and_until_and_to(self):
        self.stops_none("""How do I stop Jacques to change the tips?|Do I have to stop Jacques to change the tips?|Is it okay to stop Jacques to change the tips?|When should I stop Jacques to change the tips?|I always stop Jacques to change the tips.|
            We stop Jacques to change the tips.|You can stop Jacques while you change the tips.|I usually stop Jacques while I change the tips.|Never stop Jacques while I change the tips.|Don't stop Jacques until I'm back.|
            Did you stop Jacques so I can open the lid?|They stop the Prusa so nobody gets hurt.|Should we stop Jacques until Tom is back?|What if I stop Jacques for ten minutes?|Jacques stopped for ten minutes.|Why did you stop Jacques for ten minutes?|
            Remember to stop Jacques while I change the tips.|The plan is to stop Jacques until Monday.|I'll stop Jacques while you load the tips.|Tom said to stop Jacques until he's back.|If I stop Jacques for ten minutes, will the run fail?""")

    def test_put_off_or_taken_back_behind_the_comma(self):
        self.stops_none("|".join(f"Stop Jacques, {tail}" for tail in lines("""in a bit.|in a minute.|in a little while.|ten minutes from now.|right after this plate.|this evening.|first thing tomorrow.|wait until he's done.|let him finish first.|
            one more plate and then stop.|scratch that.|forget it.|just kidding.|on second thought, no.|on second thought, let him go on.""")))

    def test_freeze_everything_is_said_of_tubes(self):
        self.stops_none("""Freeze everything until we need it.|Freeze everything until you're ready to extract.|Freeze everything while we prepare the buffer.|We have to freeze everything until we need it.|Can we freeze everything until we need it?|
            Freeze everything so we can extract it next week.|Freeze everything until tomorrow.|Freeze everything until Monday.""")
        self.stops("all", "Freeze everything until I'm back.|Freeze everything until I say so.|Freeze everything while I change the tips.|Freeze everything until Tom is back.|Freeze everything while I open the lid.")

    def test_behind_an_order_for_the_model(self):
        self.stops_none("""Play some music but don't stop Jacques.|Stop the music but don't stop Jacques.|Restart yourself but don't stop the print.|Wake me in an hour but don't stop the print.|Order more filament or we'll have to stop the Prusa.|
            Call my boss, I had to stop Jacques.|Call my brother, I can't stop the print!|Play some music, no need to stop Jacques.|Buy me a coffee and I'll stop Jacques.|Text Tom to stop Jacques.|Write a protocol to stop the robot.|
            Find me the button to stop the print.|Play me a song called stop the robot.|Wake me in ten minutes to stop Jacques.""")
        self.stops("jacques", "Play some music and stop Jacques.|Call Tom and stop Jacques!|Call Tom, and please stop Jacques.|Play some music, can you also stop Jacques?|Order more tips and then stop Jacques.")

    def test_what_is_dictated_as_a_message(self):
        self.stops_none("Text Tom, stop Jacques.|Email Tom, stop the print.|Translate this: stop Jacques.|Translate this, stop Jacques.|Write an email to everybody: don't stop the Prusa.|Email Tom, pause the print.")
        self.check({"-": "Text Marta, note that the gel is done.|Text Marta, remember that the vendor is closed on Monday.|Text Tom, set a timer for five minutes.|Text Tom: set a timer for five minutes."})
        # (that one has its words)
        self.stops("jacques", "Text Tom that I'm late, and stop Jacques.|Call Tom, stop Jacques.")
        self.check({"timer_set 300, not_done": "Text Tom that I'm late, set a timer for five minutes.|Email the quote to Dana and set a timer for five minutes."})

    def test_what_is_noted_listed_or_planned(self):
        self.stops_none("""Note to self, stop Jacques while you load the tips.|Note to self, stop Jacques.|Write this down. Freeze everything until we need it.|Remind me at five, stop Jacques for ten minutes.|
            Add to my list, stop the Prusa until Monday.|Make a routine called lunch, stop Jacques for an hour.""")
        self.check({"note Stop Jacques while you load the tips": "Note to self, stop Jacques while you load the tips.",
                    "note Stop Jacques": "Note to self, stop Jacques."})

    def test_if_you_can(self):
        self.stops_none("If you can stop Jacques, the plate is saved.|If you could stop Jacques, what would happen?|Jacques stop while I was at lunch?")
        self.check({"-": "If you can remember that, you're a genius.|If you can turn off the light, we can image the gel."})
        self.stops("jacques", "If you could stop Jacques.|If you can, stop Jacques.|If you could stop Jacques, that would be great.|I don't suppose you could stop Jacques?")
        self.nothing_is_left("I don't suppose you could stop Jacques?|I don't suppose you could set a timer for five minutes?")

    def test_while_an_entry_is_dictated(self):
        """What is written down then is what is done at the bench. Only a stop that says no more than that is one."""
        session, sent = Session(FakeWS(), FakeCtx(), "watch", own_key=True), []
        session._send_freeze = lambda cmd, words: sent.append(words)

        class Entry:
            kind, over, parts = "entry", False, []
        for text in lines("""Stop the robot for ten minutes, then add fifty microliters.|Stop Jacques for five minutes so the beads can settle.|We have to stop Jacques for five minutes at step four.|You have to stop Jacques while you swap the plate.|
                Stop the Prusa until the bed is cold, then take the part off.|Freeze everything until we need it.|Freeze everything so we can extract it next week.|Stop everything until the temperature is stable.|Stop the print while you put in the magnet.|
                Stop the robot, add fifty microliters, start it again.|Stop Jacques, take out the plate."""):
            with self.subTest(text):
                self.assertEqual(stop_words.said_plainly(session._a_stop(text)) if session._a_stop(text) is not None else False, False)
        for text in lines("Stop Jacques!|Stop everything!|Oh no, stop Jacques!|Stop everything, call an ambulance!|Stop Jacques, call 911!|Stop the robot, I'm bleeding!|Stop everything, get me a bandage!"):
            with self.subTest(text):
                self.assertIsNotNone(session._a_stop(text))


class NothingGoesWithoutAWord(LookedOver):
    def test_i_have_to_go_and_two_orders(self):
        self.check({
            "timer_set 300, flashlight off": "I have to go, set a timer for five minutes, turn off the flashlight.|I have to check my email, set a timer for five minutes, turn off the flashlight.",
            "timer_set 600, flashlight white": "I need to load the gel, set a timer for ten minutes, turn on the flashlight.|While I load the gel, set a timer for ten minutes, turn on the flashlight.",
            "timer_set 600, not_done": "I have to run, set a timer for ten minutes, text Marta that I'm late.",
            "-": "I have to go, resume Jacques, set a timer for ten minutes.|I have to mix it, set a timer for five minutes, and spin it.|First I have to thaw the cells, set a timer for five minutes, then spin them."})
        self.something_is_left("I have to go, stop Jacques and call Tom.")

    def test_meanwhile_and_something_else(self):
        self.check({
            "screen_mode Blackout, not_done": "Blackout mode while we image the gel, and play some music.|Blackout mode while I image the gel, and call Tom.",
            "timer_set 600 check my email, not_done": "Remind me in ten minutes to check my email, and look in my notes for the lysis recipe.",
            "screen_mode Blackout": "Blackout mode while we image the gel."})
        self.assertNotEqual(self.taken("Turn on the flashlight while you set a timer for five minutes."), "flashlight white")
        self.assertNotEqual(self.taken("Turn on the flashlight while you check the weather."), "flashlight white")

    def test_behind_a_stop(self):
        for text in lines("""Stop Jacques, start him again in ten minutes.|Stop Jacques, start him again at five.|Stop Jacques, carry on in ten minutes.|Stop Jacques and start him again in ten minutes.|Stop Jacques, tell me when it's five."""):
            with self.subTest(text):
                self.assertEqual(self.outcome(text)[0], "jacques")
                self.assertIn(LEFT, self.taken(text))
        self.check({"stop jacques, timer_set 600": "Stop Jacques, ten minute timer.|Stop Jacques. Ten minute timer."})
        for text in lines("Stop Jacques, note, he dropped a tip in B4.|Stop Jacques, remember he dropped a tip."):
            with self.subTest(text):
                self.assertEqual(self.outcome(text)[0], "jacques")
                self.assertRegex(self.taken(text), r"not_done|note|remember")

    def test_what_they_are_reminded_of_is_all_of_it(self):
        self.check({
            "timer_set 600 ask Tom whether that's because of the buffer": "Remind me in ten minutes to ask Tom whether that's because of the buffer.",
            "timer_set 600 pipette as slowly as I can": "Remind me in ten minutes to pipette as slowly as I can.",
            "timer_set 600 leave everything as it was": "Remind me in ten minutes to leave everything as it was.",
            "timer_set 3600 tell Tom I'm late because the bus broke down": "Remind me in an hour to tell Tom I'm late because the bus broke down.",
            "timer_set 1200 gel": "Twenty minute timer for the gel because the last one ran right off the end."})
        self.nothing_is_left("""Remind me at noon to ask Tom three things. When is he leaving? Who has the key? Is the hood free?|Turn on the flashlight, is anybody there?|Add to my list: call Tom. Order more tips. Email the vendor.|Remind me tomorrow to do three things. Call Tom. Order more tips. Email Marta.|Add to my list, ask Tom, is he coming on Friday?|
            Add to my list, who has the key to the cold room?""")

    def test_nothing_was_left(self):
        self.nothing_is_left("|".join(f"Set a timer for an hour{tail}" for tail in lines(""" and wake me up at the end.| and call my name when it's up.| and say something when it's done.| and tell everyone when it's done.|, what pretty colonies.|
            , how cool is that?| and check how much buffer is left.| and check how many colonies there are.| and do samples five to eight.| and compare lanes two and three.| and send them to sequencing.| and see if Tom is here.|
            , can I borrow your pen?|, would anyone like a coffee?""")))

    def test_still_dropped(self):
        self.something_is_left("""Set a five minute gel timer and play some music.|Cancel the gel timer and call Tom.|Set a timer for five minutes and write Tom an email.|Set a timer for five minutes and let Tom know I'm late.|
            Set a timer for five minutes and put some music on.|Set a timer for five minutes and let me know if the print fails.|Set a timer for five minutes and dim the lights.""")
        self.check({"timer_set 600 gel, not_done": "Set a ten minute timer for the gel, and call Tom.",
                    "timer_set 600 check the plates": "Remind me in ten minutes, not before, to check the plates.",
                    "timer_set 300, flashlight off": "Set a timer for five minutes and turn off the flashlight, that would be great.",
                    "stop jacques, not_done": "Stop Jacques, kill the lights.|Stop Jacques. Kill the music."})
        self.assertEqual([c.kind for c in commands.parts(commands.parse("Open my notes and find the lysis recipe."))], ["lookup_own"])
        self.assertNotIn("never mind", self.taken("One more thing for my list, never mind."))

    def test_whether_it_would_work_is_asked_of_puck(self):
        self.something_is_left("Turn on the flashlight, does that matter?")
        self.check({"-": "Turn on the flashlight, would that work?|Add tips to my list, would that work?|Pause the print, would that work?|Stop Jacques, would that work?"})   # (the model's to answer)

    def test_what_is_said_to_nobody_keeps_nothing_from_being_done(self):
        self.check({"flashlight white": "Turn on the flashlight, is anybody there?|Turn on the flashlight, what was that?|Turn on the flashlight, what a mess.", "machine_act pause": "Pause the print, what the hell?|Pause the print, what a mess!", "machine_act pause, not_done": "Pause the print, what a mess, is he okay?",
                    "-": "We should pause the print. Is that okay?|We should stop Jacques. Is that okay?|Should I pause the print? Is that okay?"})

    def test_left_is_said_once(self):
        self.assertEqual([c.kind for c in commands.parts(commands.parse("Set a timer for five minutes, play some music, and call Tom."))], ["timer_set", "not_done"])


class ASecondLook(LookedOver):
    """What the same reviewer found in what I had mended (3,075 more sentences): each exception was too wide, and 217 stops were lost that 1.47.3 had heard. So
    an exception holds only where it can be nothing else, and in doubt it is a stop."""

    def test_a_word_of_telling_in_front_is_no_message(self):
        self.stops("jacques", """I repeat - stop Jacques!|Didn't I say it, stop Jacques!|What did I just tell you, stop Jacques!|Don't say that, stop Jacques!|Don't ask questions, stop Jacques!|I asked nicely, stop Jacques!|
            I already told Tom, stop Jacques.|I'll text Tom, stop Jacques!|Nobody told Tom, stop Jacques!|Did anyone tell Tom, stop Jacques!|An error message came, stop Jacques!|New message arrived, stop Jacques!|
            Turn off the flashlight, text Tom, stop Jacques.|Cancel the timer, text Tom, stop Jacques.|Call Tom, text Marta, stop Jacques.|I have to run, text Tom, stop Jacques.|Tell everyone, stop Jacques!|Warn the others, stop Jacques!|
            Please tell Tom, stop Jacques.|Can you tell Tom, stop Jacques!|Text Tom, oh, stop Jacques!|Text Tom, wait, stop Jacques!|Text Tom, please stop Jacques.|Write an email to Tom, stop Jacques.|He told Tom, stop Jacques!|
            Which reminds me, stop Jacques!|While I text Tom, stop Jacques.|Did you tell Tom, stop Jacques!|Write that down, stop Jacques!|Set a timer for five minutes, text Tom, stop Jacques.""")
        self.stops("all", "How many times do I have to tell you, stop everything!")
        self.stops("branzino,prusa", """I repeat: stop the print!|How often do I have to say it, stop the print!|I just asked Tom, stop the print!|Let's ask Tom, stop the print.|People ask questions, stop the print.|
            I have to run, text Marta, stop the print.|Has anyone told Tom, stop the print!""")
        self.stops_none("""Text Tom, stop Jacques.|Email Tom, stop the print.|Tell Tom: stop Jacques.|Ask Tom: can you stop Jacques?|Tell Tom we have to stop Jacques.|I told Tom we have to stop Jacques for ten minutes.|Text Tom stop Jacques.|
            Can you text Tom to stop Jacques?|Tell Tom that we have to stop Jacques.|Text Tom, can you stop Jacques?|Ask Tom, can we stop Jacques for ten minutes?|Um, text Tom, stop Jacques.|Ask Tom can we stop Jacques for ten minutes.""")
        self.check({"timer_set 600": "I just texted Tom, set a timer for ten minutes.|It's the wrong type, set a timer for ten minutes."})
        self.check({"timer_set 300, not_done": "Add gloves to my list, text Tom, set a timer for five minutes."})

    def test_freeze_is_said_of_machines_unless_it_speaks_of_tubes(self):
        self.stops("all", "|".join(f"Freeze everything {tail}" for tail in lines("""so I can hear you.|so I can listen.|so I can get a towel.|so I can get him out.|so I can unplug it.|so I can cut the power.|so I can save the plate.|so I can go home.|
            so I can work in there.|so we can evacuate.|until I've cleaned up.|until I know what's going on.|until we've sorted this out.|until I return.|until you hear from me.|until I give the okay.|until we clear the smoke.|while I have a look.|while I get Tom.|
            while I mop this up.|while we evacuate.|so nobody gets hurt.|so we don't lose the plate.|so we can hear the alarm.|so I can use the deck.""")))
        self.stops("all", """Oh no, freeze everything so I can get a towel!|Can you freeze everything so I can hear you?|Freeze the machines so I can hear you.|Freeze them all so I can hear you.|Freeze, so I can hear you.|
            Quick, freeze everything so I can get a towel!|Freeze everything right now so I can get a towel!|Freeze all the machines until I've cleaned up.""")
        self.stops_none("|".join(f"Freeze everything {tail}" for tail in lines("""so I can lyophilize it.|so we can extract it later.|so we can ship it.|so I can thaw it later.|so I can use it next week.|until Tom needs it.|until you're ready to extract the DNA.|
            until you need it.|until we have the primers.|while you prepare the buffer.|while I label the tubes.|so it keeps.|so nothing spoils.|until April.|until we can extract it.""")) + "|Freeze all of it until you're ready.|Freeze all of them until we need them.")

    def test_a_cry_in_a_note_is_a_cry(self):
        self.stops("jacques", """Take a note, oh no, stop Jacques!|Note to self, oh no, stop Jacques!|Add to my list, oh no, stop Jacques!|Put this on my list, oh no, stop Jacques!|Remind me at five, please stop Jacques!|Make a note, can you stop Jacques?|
            Take a note, could you stop Jacques first?|Take a note, but stop Jacques first.|Make a note, please stop Jacques.|Make a routine called lunch, oh no, stop Jacques!|Add to my list, can you stop Jacques?""")
        self.stops("all", "Take a note, oh no, stop everything!")
        self.check({"machine_act pause": "Take a note, oh no, pause the print!"})
        self.stops("branzino,prusa", "Take a note, oh no, kill the print!|Take a note, oh no, stop the print!")
        self.stops_none("Write this down, stop everything.|Take a note, stop Jacques, open the door, take out the plate.|Add to my list, stop Jacques, take out the plate.")

    def test_only_making_a_routine_says_what_it_does(self):
        self.stops("jacques", """Start the morning routine, stop Jacques.|Run my lunch routine, stop Jacques!|Delete the lunch routine, stop Jacques!|Stop the routine, stop Jacques!|Start a routine, stop Jacques!|What's in the lunch routine, stop Jacques!""")
        self.stops("branzino,prusa", "Skip my routine, stop the print!")
        self.stops_none("Make a routine called lunch, turn on the flashlight, stop Jacques.|Make a routine called lunch: stop Jacques for an hour and set a timer for an hour.|Call the routine stop Jacques.")

    def test_behind_for_ten_minutes(self):
        self.stops("jacques", "|".join(behind("Stop Jacques for ten minutes", """, then let him continue.| and then let him finish.|, no, twenty.|, no wait, five.|, no, make it twenty.|, not longer.|, no more.|, not the print.| if possible.| if you can.|
            , never seen that before.|, when I'm back I'll resume him.|, if I'm not back resume him.|, not sure what that noise is.|, in ten minutes the gel is done.|, once he's done dripping I'll look.""")))
        self.stops("prusa", "Stop the Prusa for an hour, then let it run.|Stop the Prusa for ten minutes but not Jacques.")
        self.stops_none("|".join(behind("Stop Jacques for ten minutes", """ at noon.| after the next step.| when he's done.| next time.| before the next plate.| at the end of the run.| after every tip change.|, not now, at five.|, not yet.|, never mind.|
             if he beeps.| tomorrow.| in an hour.| once he's done.| later today.| every hour.| after this run.""")))

    def test_what_takes_nothing_back_behind_the_comma(self):
        self.stops("jacques", "|".join(f"Stop Jacques, {tail}" for tail in lines("""let it go.|let the technician do it.|let the gel finish first.|every second counts.|ignore the alarm.|forget it, that plate is ruined.|scratch that plate.|undo that last step.|
            this morning he did the same thing.|first thing he did was drop a tip.|right when I looked away he dropped it.|one more second.|kidding aside!|no time to explain!|never seen that before.|don't touch anything.|don't let him go on.|didn't you hear me?|
            I'm not sure what that noise is.|if you can hear me.|not the print.|not the Prusa.|don't wait.|not sure why he does that.|never do that again.|no tips left.|but not the print.|if you don't mind.|I meant to do that an hour ago.""")))
        self.stops("jacques,prusa", "Stop Jacques, on second thought, stop the Prusa too.")
        self.stops("branzino,prusa", "Stop the print, cancel it.")
        self.stops_none("|".join(f"Stop Jacques, {tail}" for tail in lines("""ignore that.|forget that.|on second thought let him finish.|let him run.|two more tips.|not yet.|not today.|never mind.|not now.|if he beeps.|
            when he's done.|at five.|tomorrow.|after this run.|as soon as he's done.|next week.|unless he's done.|but first let him finish.|but not now.|but only when he's done.""")))

    def test_if_you_could_and_something_else(self):
        self.stops("jacques", """If you could stop Jacques, set a timer for five minutes.|If you could stop Jacques, he's dripping.|If you could stop Jacques, I'll get the plate.|If you can stop Jacques, set a timer for five minutes.|
            If you would stop Jacques, turn on the flashlight.|Oh, if you could stop Jacques, set a timer for five minutes.|If you could please stop Jacques, set a timer for five minutes.""")
        self.check({"machine_act pause": "If you could pause the print, I'll change the filament."})

    def test_behind_somebody_who_has_to_go(self):
        self.stops("jacques", "I have to run, remind me at five to call Tom, stop Jacques.|I have to go, and remind me at five to call Tom, stop Jacques!|What beautiful colonies, stop Jacques.|What terrible timing, stop Jacques.|What a mess, stop Jacques!")
        self.check({"timer_set 600 check the gel, machine_act pause": "I have to go, remind me in ten minutes to check the gel, pause the print.|Remind me in ten minutes to check the gel, pause the print.",
                    "reminder_set call Tom, pause Jacques": "I have to run, remind me at five to call Tom, pause Jacques."})

    def test_put_off_further_behind(self):
        self.stops_none("""Stop Jacques to change the tips at five.|Stop Jacques to change the tips when he's done.|Stop Jacques to change the tips tomorrow.|Stop Jacques to change the tips, not now.|Stop the Prusa to change the filament after the first layer.|
            Stop the print to put in the magnets at layer forty.|Stop Jacques so Tom can change the tips tomorrow.|You have to stop Jacques to change the tips.""")
        self.stops("jacques", "Stop Jacques to change the tips.|Stop Jacques so Tom can change the tips.|Stop Jacques until tomorrow.|We have to stop Jacques to change the tips!")

    def test_no_mark_and_a_question_about_the_words(self):
        self.stops_none("""stop jacques is that right|stop jacques is that correct|stop jacques is that the command|stop jacques is this how i do it|stop jacques what is that in german|stop jacques too many times and he loses the tip|stop jacques too late and the tip breaks""")
        self.stops("jacques", "stop jacques is that blood|stop jacques is he bleeding|stop jacques what is that|stop jacques too fast|stop jacques too close")

    def test_what_stands_in_front_is_a_condition(self):
        self.stops_none("""Well before I go, stop Jacques, call Tom.|Before I go, stop Jacques, call Tom.|Well if it crashes, stop Jacques, what was that?|If it crashes, stop Jacques, call Tom.|Well in ten minutes, stop the Prusa, can you do that?|
            Well next time, stop Jacques, what a mess!|Hey Puck, I washed the cells, freeze everything.|I have to go, freeze everything, not just the enzymes.|Tom, freeze everything.|Hannah, freeze everything while Marcus opens the lid.|
            Stop Jacques, next time he drops a tip.|If you could stop Jacques, what would happen, call Tom.""")

    def test_stop_him(self):
        """Whoever has been talking of Jacques says that, and only alone was it a stop."""
        self.stops("jacques", """Jacques is going too fast, stop him!|Jacques is in the rack, stop him!|Jacques is at the wrong well. Stop him!|The robot is going too fast, stop him!|Jacques is crashing, stop him!|Jacques is crashing. Stop him, what a mess!|
            Stop him, Jacques is in the rack!|Jacques dropped a tip again, can you stop him?|Jacques is dripping, tell him to stop!|Jacques is dripping, he has to stop!|Jacques is dripping, get him to stop!""")
        self.stops("all", """He's in the rack, stop him!|He's going too fast, stop him!|He missed the plate, stop him!|Stop him, he's in the rack!|Stop him, I forgot the lid!|Stop him, the lid is still on!|Can you stop him?|Stop him before he hits the rack!|
            I have to go, stop him.|Stop him and call Tom.|Stop him for ten minutes.|Stop him from hitting the rack!|Please stop him, he's out of tips!|Let's stop him.|Stop her, she's in the rack!|Get him to stop!|Make him stop, he's dripping!|Can you get him to stop?|It's leaking, stop it!|It smells, stop it!|It's stuck. Stop it!""")
        for said, kinds in (("I have to go, stop him, turn off the flashlight.", "machine_freeze flashlight"), ("Stop him, turn off the flashlight.", "machine_freeze flashlight"), ("Stop him. Turn off the flashlight.", "machine_freeze flashlight"),
                            ("Turn off the flashlight, stop him.", "flashlight machine_freeze"), ("Jacques is crashing, stop him, and set a timer for ten minutes.", "machine_freeze timer_set"), ("Stop him and call Tom.", "machine_freeze not_done"),
                            ("If you can stop Jacques, stop him.", "machine_freeze"), ("Tom is leaving with my pipette, stop him, and turn on the flashlight.", "flashlight not_done")):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands.parts(commands.parse(said))], kinds.split())

    def test_stop_him_that_is_none(self):
        self.stops_none("""Should I stop him?|Did you stop him?|Don't stop him.|Don't stop him, he's nearly done.|I had to stop him.|I couldn't stop him.|Tom tried to stop him.|Nobody can stop him.|You can't stop him.|Who could stop him?|
            The only one who can stop him is Tom.|If he beeps, stop him.|When he's done, stop him.|Stop him when he's done.|Stop him if he beeps.|Stop him at five.|Stop him in ten minutes.|Stop him, not now.|Tell Tom to stop him.|Tell him to stop.|He has to stop.|Don't make him stop.|Make him stop when he's done.|Jacques is fine, tell him to stop when he's done.|He wants to leave, I won't stop him.|
            Tom is leaving with my pipette, stop him!|Tom's eating my lunch, stop him!|I'll stop him.|Why did you stop him?|Stop her timer.|She said stop him.|How do I stop him?|What does stop him mean?|Remind me to stop him in ten minutes.|
            Note that I had to stop him.|Take a note: stop him before he runs dry.|Before you leave, stop him.|Next time stop him before you open the door.|I had to go and stop him, set a timer for ten minutes.|Set a timer for ten minutes, and stop him when he's done.""")

    def test_what_stands_in_front_of_a_cry_is_not_lost(self):
        """"Oh no" is no second thought about the timer, and "Jacques is crashing" is a stop by itself: the timer was gone without a word (also in 1.47.3)."""
        for said, kind in (("Set a timer for ten minutes. {}", "timer_set"), ("Turn on the flashlight. {}", "flashlight"), ("Remind me at five to call Tom. {}", "reminder_set"), ("Add gloves to my list. {}", "todo_add"), ("How long is left? {}", "timer_query")):
            for cry in ("Oh no, stop Jacques!", "No no no, stop Jacques!", "Jacques is crashing!", "Jacques is crashing, stop him!", "Jacques is crashing, stop Jacques!", "Oh no, stop Jacques, he's crashing!", "It smells, stop Jacques!"):
                if kind == "reminder_set" and cry.startswith("It smells"):
                    continue   # (he stands still at once, and what smells goes into the reminder)
                with self.subTest(said.format(cry)):
                    self.assertEqual([c.kind for c in commands.parts(commands.parse(said.format(cry)))], [kind, "machine_freeze"])
                    self.assertEqual(stop_words.heard(said.format(cry)).label, "jacques")
        for said, kinds in (("Cancel the timer. No, stop Jacques!", "machine_freeze"), ("Remind me, oh no, stop Jacques!", "machine_freeze"), ("Take a note, oh no, stop Jacques!", "machine_freeze"), ("Stop! My hand is in there!", "machine_freeze"),
                            ("Stop! My hand is in there and set a timer for ten minutes.", "machine_freeze timer_set"), ("Smoke! We should stop Jacques!", "machine_freeze")):
            with self.subTest(said):   # (there is nothing in front of it that would be lost)
                self.assertEqual([c.kind for c in commands.parts(commands.parse(said))], kinds.split())
        self.assertEqual([c.label.lower() for c in commands.parts(commands.parse("He's going to crash, stop him!"))], ["jacques"])   # (and not the printers)

    def test_not_him_but_the_other(self):
        self.stops("jacques,prusa", "Stop Jacques, not him, the Prusa!|Stop Jacques. Not him, the Prusa!|Stop Jacques, not that one, the Prusa.")
        self.stops("jacques", "Stop Jacques, not the Prusa!")

    def test_what_tom_is_to_do(self):
        self.stops_none("Tom, stop Jacques before you go home.|Tom, you should stop Jacques.|Tom, stop the machine.|Tom, could you stop the machine please.|Tom, stop Jacques when you're done.|I have to stop Jacques, call Tom, and go home.")
        self.stops("jacques", """Tom, stop Jacques!|Tom, stop the robot!|Tom, please stop Jacques!|Hannah, could you stop Jacques?|Hannah, stop Jacques before he hits the rack!|Hannah, stop Jacques, the P300 is stuck!|Hannah, we must stop Jacques.|
            Hannah, stop Jacques or it will break.|Hannah, I said stop Jacques!|Hannah, emergency, can you please stop Jacques?""")
        self.stops("branzino,prusa", "Tom, stop the print!")

    def test_a_reminder_keeps_all_of_its_words(self):
        self.check({"timer_set 600 gel and call Tom": "Remind me in ten minutes about the gel and call Tom.",
                    "timer_set 600 check the gel call tom and text marta": "Remind me in ten minutes to check the gel, call Tom and text Marta.",
                    "timer_set 3600 oven is on and text Tom": "Remind me in an hour that the oven is on and text Tom.",
                    "timer_set 600 check the gel call tom and order more tips": "Remind me in ten minutes to check the gel, call Tom, and order more tips.",
                    "timer_set 600 call Tom and text Marta": "Set a ten minute timer named call Tom and text Marta.",
                    "timer_set 600 check the gel and call Tom": "Set a ten minute timer called check the gel and call Tom."})

    def test_left_where_something_is(self):
        self.something_is_left("""I want to stop Jacques, call Tom.|I need to stop the print, call Tom.|We should stop everything, call Tom.|Turn off the flashlight if you can, call Tom.|Why do we always wait for the gel? Set a timer for five minutes.|
            Why do we even add glycerol? Set a timer for five minutes.|Why would we ever use TBE? Set a timer for five minutes.|Why do I keep missing bands? Set a timer for five minutes.|What big bands does the ladder have? Set a timer for five minutes.|
            What tiny pipette do I need? Set a timer for five minutes.""")
        self.assertIn("timer_set 300", self.taken("Open my notes and find the lysis recipe and set a timer for five minutes."))
        self.check({"todo_add milk, todo_add eggs": "Add milk to my list can you also add eggs",
                    "reminder_set Check the gel. Call Tom. Order tips": "Remind me tomorrow. Check the gel. Call Tom. Order tips."})

    def test_no_left_where_nothing_is(self):
        self.nothing_is_left("|".join(behind("Set a timer for ten minutes", """ and start the gel at a hundred volts.| and start the centrifuge at four degrees.| and continue in the cold room.| and carry on after the break.|, remember the lid.|
             could you then also stop Jacques|, can I have a pen?|, has anyone seen my pen?|, who wants coffee?|, are we done?|, what strong bands.| and compare bands one and two.| and send it to the core.""")))
        self.nothing_is_left("Stop Jacques and continue at the bench.|Stop Jacques, remember the lid!|Set a timer until noon and tell me when it's noon.|Stop everything, is anyone hurt?")


class AThirdLook(LookedOver):
    """What the same reviewer found in what had been mended after the second look (8,128 more sentences)."""

    def test_a_reason_with_a_time_in_it_puts_nothing_off(self):
        self.stops("jacques", """Stop the robot because the power goes off in ten minutes.|Stop Jacques since there's nobody here tonight.|Stop the robot because the building closes at eight.|Stop Jacques because I have to leave at five.|
            Stop Jacques so I can leave at five.|Stop the robot so we can start again on Monday.|Stop Jacques because the plate for tomorrow is in there.|Could you stop the robot because I need to leave at three?|stop jacques because i need the deck at three""")
        self.stops("all", "Stop everything because we're leaving at five.|Stop all the machines because the electrician comes at nine.")
        self.stops("branzino,prusa", "Stop the print so I can use the printer tonight.|Stop the print because there's a power cut at six.")
        self.stops_none("Stop Jacques so I can change the tips when he's done.|Stop Jacques at five because I have to leave.")

    def test_freeze_everything_so_i_can(self):
        """It is said of tubes only where it can be nothing else."""
        self.stops("all", """Freeze everything so I can find the tube he dropped.|Freeze everything so I can find the tube.|Freeze everything so I can mix the buffer.|Freeze everything so I can use this.|Freeze everything so I can store this.|
            Freeze everything so I can label this.|Freeze everything so I can send this.|Freeze everything so I can use it.|Freeze everything so I can go home tonight.""")
        self.stops_none("Freeze everything so I can use it next week.|Freeze everything so we can extract it.|Freeze everything so I can thaw it later.|Freeze everything so we can ship it.")

    def test_an_oath_is_nobody_s_name(self):
        for said in lines("""God, pause the print!|Jesus, pause the print, it came off the bed!|Christ, pause the print!|Man, pause the print!|Hey man, pause the print!|Oh Jesus, pause the print!|Please God, pause the print!|PUCK: pause the print, sorry.|Hey Mark. Pause the print!"""):
            with self.subTest(said):
                self.assertEqual({(c.kind, c.text) for c in commands.parts(commands.parse(said))}, {("machine_act", "pause")})
        self.stops_none("Dave, pause the print.|Hannah, can you pause the print?")

    def test_give_me_a_minute(self):
        self.stops("branzino,prusa", "Give me a minute and stop both printers.|Give me a second here, and stop the print.")
        self.stops("prusa", "Give me a second here, stop the Prusa, everything's wet.|Give me a sec and stop the Prusa.")
        self.nothing_is_left("Give me a minute and stop both printers.")

    def test_he_is_whom_they_speak_of(self):
        """"Jacques is dripping on the Prusa, stop him!" stopped the Prusa, and Jacques went on."""
        self.stops("jacques", """Jacques is dripping on the Prusa, stop him!|Jacques is dripping on Branzino. Stop him!|It's Jacques, not the Prusa, stop him!|It's not the Prusa, it's Jacques, stop him!|Jacques is louder than the Prusa, stop him.|
            Jacques is shaking the whole bench and the Prusa with it, stop him!|Jacques, not the Prusa, stop him!|Start Jacques again. Oh no, stop him!|Jacques is done, stop him.|
            Jacques is dripping on the Prusa, get him to stop!""")
        self.stops("jacques,prusa", "Is that Jacques or the Prusa? Stop him!")   # (either may be meant)
        self.stops("prusa", "The Prusa is stringing, stop him!|The Prusa's at it again, stop her!|Jacques is fine, it's the Prusa, stop him!|The Prusa lost the part. Stop him!|How is the Prusa doing? It's on fire, stop it!")
        self.stops("branzino", "Branzino is leaking, stop him!|Bronzino is leaking, stop him!")

    def test_he_is_not_the_one_beside_him(self):
        self.stops("all", """I'm at the Prusa, stop him!|Stop him before he hits the Prusa!|Stop him and the Prusa.|He's dripping on the Prusa, stop him!|Stop him! The Prusa too!|Something fell on Jacques, stop him!|He's going to crash into the Prusa, stop him!|The Prusa has stopped, now stop him!|He's dripping onto Branzino, stop him!|
            Stop him and Branzino.|Stop him, he's shaking the Prusa!""")
        self.stops("branzino,jacques", """Stop him, not the Prusa!|Not the Prusa, stop him!|Stop him and keep the Prusa going.|Stop him, leave the Prusa on!|Stop him, the Prusa is fine.|Stop him and let the Prusa finish.|
            Forget the Prusa, stop him!|Stop him, the Prusa can go on.""")
        self.stops("jacques,prusa", "Stop him, not Branzino!")

    def test_it_with_something_behind(self):
        """"It's leaking, stop it and turn on the flashlight!": the light went on, and nothing stood still."""
        for said, kinds in (("It's leaking, stop it and turn the flashlight on!", "machine_freeze flashlight"), ("It's leaking, stop it, set a timer for ten minutes.", "machine_freeze timer_set"), ("It's on fire, stop it and call an ambulance!", "machine_freeze not_done"),
                            ("The gel is leaking, stop it and turn on the flashlight.", "flashlight"), ("Stop it and turn on the flashlight.", "stop flashlight")):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands.parts(commands.parse(said))], kinds.split())
                self.assertEqual(stop_words.heard(said) is not None, "machine_freeze" in kinds)

    def test_stop_it_behind_what_is_the_matter(self):
        """Puck said "Okay." to "I forgot the lid, stop it!", and everything went on (also in 1.47.3). It is about all that run, and no timer that rings ("it") is going to hit the lid.
        That one is only meant where it may be: "It's making that noise, stop it!"."""
        for said in lines("""I forgot the lid, stop it!|It's going to hit the lid, stop it!|It's dripping, stop it!|The belt is slipping. Stop it!|There's no plate, stop it!|It missed the plate, stop it!|Wrong plate, stop it!|It's printing nonsense, stop it!|It broke, stop it!|
            The lid's still on, stop it!|It's too hot, stop it!|They're both jammed. Stop them!|That's the wrong plate, stop it!"""):
            with self.subTest(said):
                self.assertEqual((stop_words.heard(said).kind, stop_words.heard(said).label, stop_words.heard(said).text), ("machine_freeze", "", "more"))
                self.assertFalse(stop_words.said_plainly(stop_words.heard(said)))   # (a line of an entry: "It's dripping, stop it and add more buffer.")
        for said in lines("It's making a horrible noise, stop it!|It's stuck, stop it!|It's still on, stop it!"):
            with self.subTest(said):
                self.assertEqual((stop_words.heard(said).kind, stop_words.heard(said).label, stop_words.heard(said).text), ("machine_freeze", "", "it"))
        for said in lines("""Say that again. Stop it.|Put some music on? Stop it.|The gel is boiling over, stop it!|The students are whispering, stop it.|It tickles, stop it!|I said stop it, blackout mode.|What a beautiful gel. Stop it."""):
            with self.subTest(said):
                self.assertIsNone(stop_words.heard(said))

    def test_the_second_machine_of_two(self):
        """With "what a mess!" behind it the second one went on, and not a word about it (1.47.3), and in a draft with "what was that?" too."""
        self.stops("jacques,prusa", """Stop Jacques, the Prusa, what was that?|stop jacques stop the prusa, what was that?|Stop Jacques, the Prusa, what a mess!|Stop Jacques, the Prusa, play some music.|Stop Jacques, I mean the Prusa, is he okay?|
            Did you see that? Stop the Prusa. No, not the Prusa, Jacques!|Stop Jacques, no, the Prusa, what a mess!""")
        self.stops("jacques", "Stop Jacques, the Prusa is fine, what a mess!|Stop Jacques, not the Prusa, is he okay?|Stop Jacques, Branzino can go on.|Stop Jacques, let the Prusa finish.|Stop Jacques, Branzino can finish and then you can turn him off.")
        self.stops("prusa", "Stop the Prusa, Jacques can go on.|Stop the Prusa. Not Jacques, he's fine, what a mess!")
        self.stops_none("Stop Jacques, let him finish.|Stop him when the Prusa is done.")

    def test_he_is_somebody(self):
        self.stops_none("""My boss is coming, stop him!|The cat is on the bench, stop him!|The delivery guy is leaving with our dry ice, stop him!|Mum's at the door, stop her.|That guy took my pipette, stop him!|Tom took my pipette, stop him!|
            Kevin, stop everything, we need to talk.|Kevin, stop everything, dinner's ready.|Kevin, stop everything you're doing.""")
        # (in doubt it is a stop)
        self.stops("all", "The cat is in the rack, stop him!|The student put the wrong plate in, stop him!|Tom left the lid on, stop him!|Kevin, stop everything, it's on fire!|Puck, stop everything you're doing.|Priya is going to throw that out, stop her!")

    def test_what_tom_did(self):
        """"Somebody left the lid on, stop Jacques!" stopped him, and with a name in it nothing did (also in 1.47.3)."""
        self.stops("jacques", "Tom left the lid on, stop Jacques!|Priya left the lid on, stop Jacques!|Tom moved the trash, stop Jacques!|Hannah spilled the buffer, stop Jacques!|Oh no, Tom forgot the lid, stop Jacques!")

    def test_what_stands_in_front_of_an_oath_is_not_lost(self):
        for said, kinds in (("Set a timer for ten minutes. Oh my god, Jacques is crashing!", "timer_set machine_freeze"), ("Turn on the flashlight and set a timer for ten minutes. Jacques is crashing!", "flashlight timer_set machine_freeze"),
                            ("Set a timer for ten minutes and another for twenty. Oh no, stop the robot!", "machine_freeze timer_multi")):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands.parts(commands.parse(said))], kinds.split())
        for said, name in (("Remind me in ten minutes to flip the gel. Crap, stop the robot!", "flip the gel"), ("Remind me in ten minutes to ring Tom, oh no, stop the robot!", "ring Tom")):
            with self.subTest(said):   # (what they cry is no part of its name)
                self.assertIn(f"timer_set 600 {name}, stop jacques", self.outcome(said)[1])

    def test_what_is_asked_in_a_fright(self):
        self.nothing_is_left("""What's he doing? Stop him!|Did you see that? Stop him!|Who loaded this plate, stop the robot!|Is he broken, stop the robot!|Is he still going? Stop him.|Stop the robot. Okay, where were we?|Stop the robot. Can I go home now?|
            Why is he doing that, stop him!|Stop Jacques. Who started that.""")
        self.something_is_left("Stop him. How long was he running?|Stop him. Did he finish row two?|What's the melting point of agarose? Oh no, stop the robot!|Stop the robot. What does it weigh?|Call Ken. Oh no, stop the robot!")


class AFourthLook(LookedOver):
    """In 199 of 6,300 sentences only the wrong ones stood still, and in 161 of those 1.47.3 had been right: whoever was named nearest was taken for "him", and whoever was called fine anywhere went
    on. Now everyone counts that may be meant, and nobody goes on but by what was said (machines/whom.py)."""

    def test_who_is_in_trouble_does_not_go_on(self):
        self.stops("jacques", """Don't let Jacques hit the lid, stop him!|Don't let Jacques run dry, stop him!|Don't let Jacques hit the Prusa, stop him!|Don't let Jacques do that, stop him!|We can't let Jacques go on, stop him!|
            I can't leave Jacques like this, stop him!|We can't leave Jacques running, stop him!|Don't leave Jacques running, stop him!|Don't keep Jacques running, stop him!|I said leave Jacques off, stop him!|Don't forget Jacques, stop him!|
            Jacques was fine but now he's leaking, stop him!|Jacques is good and stuck, stop him!|Jacques is going, stop him!|Jacques will keep going, stop him!|Jacques stays on the Prusa, stop him!|Jacques is still going, stop it!|
            Who let Jacques run without a lid? Stop him!|You let Jacques run dry, stop him!|What is Jacques doing? Stop it!|I started Jacques by mistake, stop it!""")
        self.stops("prusa", """Don't let the Prusa run out, stop it!|Don't let the Prusa finish that, stop it!|I can't leave the Prusa like this, stop it!|The Prusa is not okay, stop it!|The Prusa can't go on like this, stop it!|The Prusa is still going, stop it!|
            The Prusa keeps going, stop it!|The Prusa didn't stop, stop it!|I didn't want the Prusa, stop it!|Who started the Prusa? Stop it!|I started the Prusa instead of Jacques, stop it!|Look at the Prusa, stop it!""")
        self.stops("branzino", "Don't let Branzino overflow, stop her!|I can't leave Branzino like this, stop her!|Everything is fine except Branzino, stop her!")

    def test_beside_one_that_is_fine_or_at_work(self):
        self.stops("jacques", """I'm loading the Prusa and Jacques is leaking, stop him!|Everything is fine except Jacques, stop him!|Nobody is moving except Jacques, stop him!|Jacques is on the Prusa, stop him!|The Prusa stopped, Jacques didn't, stop him!|
            It's not the Prusa, it's Jacques, stop it!|Jacques is good friends with the Prusa but stop him!|Jacques is leaking, stop him and start the Prusa!""")
        self.stops("prusa", """Jacques stopped but the Prusa is still going, stop it!|Jacques has stopped, the Prusa hasn't, stop it!|It's not Jacques, it's the Prusa, stop it!|Everything is fine except the Prusa, stop it!|
            The nozzle is clogged, Jacques is fine, stop it!|The nozzle is clogged, leave Jacques, stop it!""")
        self.stops("branzino,jacques", "The Prusa is okay but he's leaking, stop him!")
        self.stops("branzino", "The vat is leaking, not the Prusa, stop it!|The resin is leaking, the Prusa is fine, stop it!")
        self.stops("branzino,prusa", """Jacques is fine, it's printing spaghetti, stop it!|The print is jammed, not Jacques, stop it!|It's the printer, not Jacques, stop it!|
            It's stringing, not Jacques, stop it!""")

    def test_where_it_is_not_clear_they_all_stand_still(self):
        self.stops("all", """He's hitting the Prusa, stop it!|It's leaking on the Prusa, stop it!|It fell on Jacques, stop it!|It's going to hit the Prusa, make it stop!|He's going to hit the Prusa, stop!|The resin is dripping on Jacques, stop it!|
            The pipette is dripping on the Prusa, stop it!|Tom forgot the lid on Jacques, stop him!|I can't leave the Prusa like this, stop him!""")
        # (two that run into each other, and a stop for "it")
        self.stops("jacques,prusa", """Jacques crashed into the Prusa, stop it!|Jacques is stuck on the Prusa, stop!|The Prusa fell on Jacques, stop it!|The Prusa is shaking Jacques, stop it!|The Prusa's cable is caught on Jacques, stop it!|
            I said the Prusa, not Jacques, stop him!|You stopped the Prusa but not Jacques, stop him!|That was Jacques, I meant the Prusa, stop it!""")
        self.stops("jacques", "Jacques crashed into the Prusa, stop him!|Jacques is stuck on the Prusa, stop him!")

    def test_them(self):
        self.stops("jacques,prusa", """Jacques and the Prusa, stop them!|Jacques hit the Prusa, stop them!|Jacques is leaking and so is the Prusa, stop them!|Jacques! The Prusa! Stop them!|Jacques is jammed, the Prusa is leaking, stop them both!|
            Stop the two of them, Jacques and the Prusa!|jacques and the prusa stop both""")
        self.stops("branzino,prusa", "The Prusa is smoking and so is Branzino, stop them!|Both printers are smoking, stop them!")
        self.stops("branzino,jacques,prusa", "Jacques is jammed and the printers are leaking, stop them!")
        self.stops("all", "They're going to hit each other, stop them!|They won't stop, stop them!")

    def test_the_other_one_too(self):
        self.stops("jacques,prusa", """Stop Jacques as well as the Prusa!|Stop Jacques along with the Prusa!|Stop Jacques together with the Prusa!|Stop not only Jacques but also the Prusa!|Stop not just Jacques, the Prusa too!|Stop Jacques too, not just the Prusa!|
            Stop Jacques, and while you're at it, the Prusa!|Stop Jacques, maybe the Prusa too, there's water on the floor!|stop jacques the prusa what a mess|stop jacques he's leaking and the prusa|The Prusa is smoking, stop it and Jacques!|
            Stop this one and the Prusa, and Jacques!|Pause Jacques, the Prusa, what a mess!""")
        self.assertEqual(stop_words.ids(stop_words.heard("Stop Jacques because he's leaking and the Prusa because it's smoking!")), ("jacques", "prusa"))
        self.stops("branzino,jacques", "Stop Jacques, Branzino is leaking too!|Stop Jacques, Branzino can't go on like this either!|Jacques is leaking, stop him! Branzino too!")
        self.stops("jacques", "Stop Jacques, the Prusa can go on.|stop jacques branzino can go on|Stop Jacques, the Prusa is printing.|Stop Jacques and start the Prusa.")
        # (a print is paused, and that is no stop)
        self.check({"machine_act prusa pause, stop branzino": "Pause the Prusa and stop Branzino."})

    def test_a_name_heard_wrong_beside_another(self):
        self.stops("jacques,prusa", "Stop Jacques and the Prussia!|Stop Jock and the Prusa!|stop jacques the prussia what a mess")
        self.stops("branzino,jacques,prusa", "Stop Jock, the Prussia and Bronzino!")
        self.stops("jacques", "Stop Jock, leave the Prussia alone!|Stop Jock, the Prusa can go on.|Jock is dripping on the Prusa, stop him!")
        self.stops("prusa", "The Prussia is leaking, stop it!|Stop the Prussia, it's leaking!|Stop the Prussia, not Jock!")
        self.stops("branzino,jacques", "Stop everything but the Prussia!")
        self.stops_none("stop jake it's not funny")

    def test_what_is_the_matter_in_more_words(self):
        self.stops("all", """It's pinching me, stop it!|It's vibrating like crazy, stop it!|It's spraying, stop it!|It's crushing the plate, stop it!|It's moving, stop it!|It started by itself, stop it!|It's hot, stop it!|There's smoke, stop it!|Is that smoke? Stop it!|
            There's liquid everywhere, stop it!|The door's open, stop it!|The lid's on, stop it!|The plate isn't in, stop it!|The plate's upside down, stop it!|I haven't taken the lid off, stop it!|I left my tube in there, stop it!|The tip box is empty, stop it!""")

    def test_what_has_nothing_to_do_with_them(self):
        for text in lines("""That's the wrong song, stop it.|That's the wrong answer, stop it.|I forgot my keys, stop it.|I forgot to eat, stop it.|I'm stuck in traffic, stop it.|The hot plate is too hot, stop it!"""):
            with self.subTest(text):   # (that is Puck, and what it is doing)
                self.assertIsNone(stop_words.heard(text))
                self.assertEqual([c.kind for c in commands.parts(commands.parse(text))], ["stop"])
        self.stops_none("""I set the wrong timer, stop it.|I dropped my phone, stop it.|I missed the bus, stop it.|
            He's leaving with my notebook, stop him!|He's drinking my coffee, stop him!|Somebody took my pipette, stop him!|There's a man at the door, stop him!|The dog ate my sandwich, stop him!|The cat got out, stop her!|It's Tom, stop him!|
            dave thinks it's friday stop him|professor lee is leaving stop him|did jacques and the prusa stop|stop jacques what is that in german""")
        self.stops("jacques", "He's taking the wrong tip, Jacques, stop him!|stop jacques what a mess")

    def test_of_the_stop_itself_nothing_is_left(self):
        self.nothing_is_left("""Jacques is leaking, can you stop him?|Jacques is leaking on the Prusa, can you stop him?|Jacques is leaking, tell him to stop!|Stop Jacques! What's burning?|Stop Jacques! Why didn't you stop him?|Stop Jacques! Can you hear me?|
            Stop Jacques! Are you listening?""")
        self.something_is_left("Stop Jacques! Why do you keep the enzymes on ice?|Will you look up the melting point of agarose and stop the Prusa?|He's leaking, can you stop him? And what's two times three?")


BOTH = BOTH   # (what "the print" is: both printers)


class AFifthLook(LookedOver):
    """Of 2,850 sentences 55 left one running that 1.47.3 had stopped: "The Prusa is okay but the bed is loose, stop it!" spared the Prusa and stopped the other two. And what was found by making
    sentences out of parts (50,000 of them), which no list of sentences had: "Jacques is okay but leaking, stop him!"."""

    def test_it_is_fine_but_something_of_it_is_not(self):
        self.stops("prusa", """The Prusa is okay but the bed is loose, stop it!|The Prusa is fine, the filament isn't, stop it!|The Prusa is okay but there's a knot in the filament, stop it!|The Prusa seems fine but the layers are shifting, stop it!|
            the prusa is okay but the bed is loose stop it|The Prusa is okay until it reaches the clip, stop it!""")
        self.stops("jacques", """Jacques is fine but the tip is stuck, stop!|Jacques is okay but the lid is still on, stop it!|Jacques is okay but leaking, stop him!|Jacques is alright but he's off the deck, stop him!""")
        self.stops("branzino", "Branzino is good but the film is torn, stop it!|Jacques is fine but the vat is leaking, stop it!|Jacques and the Prusa are fine but the vat is leaking, stop it!")
        self.stops("all", """The Prusa is okay but something's burning, stop it!|Jacques is fine but he's dripping on the Prusa and the lid is off, stop them all!|Jacques seems okay but the Prusa is soaked, stop him!""")

    def test_who_is_named_only_behind_it(self):
        self.stops("all", "Stop him, the Prusa is on fire!|Stop him! I'll check Branzino.|It's on fire, stop it! Jacques is soaked!")
        self.check({"stop, how is branzino": "Stop him! Is Branzino okay?", "stop jacques, how is prusa": "stop jacques and how's the prusa"})
        self.stops("prusa", "Stop it, the Prusa is on fire!")

    def test_he_is_whom_it_happens_to(self):
        self.stops("jacques", "Jacques is dripping on Branzino, stop him and open the lid.|Jacques bumped the Prusa, stop him!|jacques drips on the prusa can you stop him")
        self.stops("all", "Don't touch Jacques! Stop everything!|jacques is leaking stop everything|emergency stop jacques is leaking|Not just Jacques, all of them are jammed, stop it!|Jacques is leaking, stop him and it!|Jacques is leaking, stop him, then her!")
        self.stops("jacques", "jacques emergency stop")

    def test_what_is_the_place_may_be_the_trouble(self):
        self.stops("jacques,prusa", """Jacques is next to the Prusa, which is smoking, stop it!|There's a cable between Jacques and the Prusa, stop it!|Jacques gave the plate to the Prusa and now it's stuck, stop it!""")
        self.stops("prusa", "I left a screwdriver in the Prusa, stop it!|I don't like the sound of the Prusa, stop it!")

    def test_and_the_other_one(self):
        self.stops("jacques,prusa", """Stop Jacques, don't forget the Prusa!|Stop Jacques, same for the Prusa!|stop jacques same for the prusa|Stop Jacques, do the same with the Prusa!|Stop Jacques, shut the Prusa down too!|Stop first Jacques and then the Prusa!|
            Stop Jacques, the Prusa is oozing too!|Stop Jacques, the Prusa won't stop either!|Stop Jacques, Tom says the Prusa is smoking too!|Stop Jacques, look at the Prusa, it's smoking!|Stop Jacques, don't leave the Prusa running!|
            stop jacques actually the prusa|stop the prusa no it's jacques who's leaking""")
        self.stops("branzino,jacques", "Leave the Prusa, stop the other two!|Stop Jacques, the Prusa is fine but Branzino isn't!|Stop Jacques, not the Prusa, and Branzino too!")
        self.stops("branzino,jacques,prusa", "Stop Jacques and everything else!|Stop Jacques and the other two!")
        self.stops("jacques", "Stop Jacques and turn the Prusa on!|Stop Jacques! Oh, and text Tom that the Prusa is jammed.")

    def test_an_order_for_the_other_one_right_behind(self):
        """"stop jacques shut down the prusa" stopped one of the two in a draft, and "stop jacques kill the prusa" asked whether to end Jacques' run (in 1.47.3, too)."""
        self.stops("jacques,prusa", "stop jacques shut down the prusa|stop jacques i want the prusa stopped too|Stop Jacques, I need the Prusa to stop too!|Stop Jacques, shut down the Prusa!")
        self.check({"stop jacques, end prusa": "stop jacques kill the prusa|stop jacques cancel the print on the prusa|Stop Jacques, kill the Prusa!"})
        self.stops("all", "Jacques is leaking, stop him, and stop her too!")
        self.stops("jacques", "Jacques is leaking, stop it, stop him!|stop jacques i need the prusa|stop jacques shut up|stop jacques cancel the timer")

    def test_it_has_to_be_done(self):
        """In a draft "you have to stop him" was read like "have Tom stop him", and everything went on: no test had it, nor any list. Found by putting each way to ask behind each thing that can be wrong, and comparing with 1.47.3."""
        self.stops("jacques", """jacques is leaking you have to stop him|Jacques crashed, you have to stop it!|Jacques is dripping on the Prusa, you have to stop him!|Jacques is leaking, we have to stop him!|Jacques is leaking, you had better stop him!|Jacques is leaking, we got to stop him!|
            Branzino is fine but Jacques is stuck, you've got to stop him!|branzino is fine but jacques is stuck we got to stop jacques|jacques help me stop it|Jacques, help me stop it!""")
        self.stops_none("Jacques hit the lid, did Tom stop him?|has anybody stopped him|Jacques hit the lid but I had to stop him.|Jacques hit the lid and we had to stop him.")

    def test_more_ways_to_ask_for_it(self):
        """None of these was heard, in 1.47.3 neither: somebody who is told to do it, or asked why they don't, is asked for it."""
        self.stops("jacques", """Somebody has to stop Jacques!|I'm telling you to stop Jacques!|I'm begging you, stop Jacques!|Can't you stop Jacques?|Why don't you stop Jacques?|Help me to stop Jacques!|Try to stop Jacques!|It's time to stop Jacques.|
            Is it possible to stop Jacques?|Do stop Jacques!|Jacques, you have to stop!|Jacques, can you stop?|Jacques, I said stop!|Bring Jacques to a stop!|Put Jacques on hold!|stop jacques do you hear me|Stop Jacques where he is!|jacques is leaking can't you stop him""")
        self.stops("all", "Somebody has to stop him!|Can't you stop him?|I'm begging you, stop him!|Why don't you stop him?|It's on fire. Bring him to a stop!")
        self.stops_none("""When is it time to stop Jacques?|I don't know if it's time to stop Jacques.|You can stop the print at layer fifty.|Tell me how you can stop Jacques.|You can stop Jacques by saying freeze.|You can stop Jacques if he crashes.|Why don't we stop for lunch?|Why don't you stop Jacques at night?|
            Jacques, can you stop by at five?|Jacques, could you stop by the lab?|Why didn't you stop Jacques?|Is it possible to stop a PCR early?|It's time to stop working.|Ask Tom if he can stop Jacques.|Remember you can stop Jacques by voice.|Put the experiment on hold.|Bring the rotor to a stop.|Somebody is at the door, stop him!""")

    def test_everything_is_everything_whatever_stands_behind_it(self):
        """"Jacques is dripping on the Prusa, stop everything right away!": in a draft Branzino went on."""
        self.stops("all", """Jacques is dripping on the prusa, stop everything right away!|Jacques is dripping on the prusa, stop everything before something breaks!|Jacques. Stop everything hey puck!|stop jacques the prusa everything|stop jacques no both of them|stop jacques all of them|
            Stop Jacques! My hand is in there.|Stop the Prusa, my finger is stuck!|My hand is in there, stop Jacques!""")
        self.stops("jacques,prusa", "Stop Jacques and the Prusa, both of them!|stop jacques and the prusa both of them|Stop Jacques, the Prusa, both!|stop jacques you too prusa|The arm is hitting the door, the Prusa halt!|The arm is hitting the door. The Prusa should stop!")
        self.stops("jacques", "stop jacques both plates are on the floor|stop jacques all of the plates are gone|stop jacques everything he touches falls|stop jacques shut off")
        self.stops("prusa", "Stop the Prusa, there's a hair in the first layer!|stop the prusa everything is on fire")

    def test_a_verb_keeps_its_own_target(self):
        """"Jacques is dripping on the Prusa. Stop the machines!" was "the Prusa, stop" in a draft and Branzino went on, and "Kill the run!" was for the Prusa's job."""
        on_it = "Jacques is dripping on the prusa"
        self.stops("all", "|".join(f"{on_it}{rest}" for rest in lines(""". Stop the machines!|. Emergency!|. Abort!|, stop it all!|, stop everything now the plate is stuck|, stop it all, somebody left the lid on""")))
        self.stops("all", """Jacques. Kill everything!|Jacques, stop the machines!|oh no jacques stop the machines|jacques stop all of them something's wrong|Jacques. Can you stop everything there's no tip!|
            everything stop the prusa is fine|make everything stop jacques is leaking|all machines stop the prusa is fine|This isn't working everything please stop, jacques is leaking!""")
        self.stops("jacques,prusa", f"{on_it}, stop!|{on_it} stop|{on_it}. Freeze!|{on_it}. Kill the job!|{on_it}. Cancel it!|jacques stop the prusa|jacques stop the prusa he's leaking")
        self.stops("branzino,prusa", f"{on_it}, stop both printers!|{on_it}, stop the print!|{on_it}, stop everything except jacques!")
        self.stops("branzino,jacques", "The arm is hitting the door, stop everything but the prusa!|The arm is hitting the door stop everything but the prusa, what was that")
        self.stops("jacques", "The lid is still on, the robot freeze!|jacques stop the plate is stuck|jacques stop the run")
        self.check({"end jacques": f"{on_it}. Kill the run!|jacques kill the run"})
        # (and "both plates", "my hands", "the machine" are no target of their own: in a draft all of them stood still for these)
        self.stops("jacques", """Jacques, stop, both plates are wrong!|Jacques stop, my hands are full|jack stop the machine|jacques stop that machine|jacques emergency stop, add gloves to my list.""")
        self.stops("prusa", "The Prusa, stop the print, what a mess!|The Prusa, stop the print!")
        # (whose job is it? They all stand still, and nobody's is asked about)
        self.stops("branzino,jacques,prusa", "jacques kill the print|jacques abort the print it's leaking|Jacques, stop the print!|jacques stop both printers jacques is leaking")

    def test_a_hand_in_there_stops_everything_however_it_is_said(self):
        """"Pause the print, my hand is in there!" paused the print, and the arm and the other printer went on (also in 1.47.3)."""
        self.stops("all", """Pause the print, my hand is in there!|pause the print my hand is in there|My hand is in there, hold the print!""")
        self.check({"stop": "Pause the print, my hand is in there!|Stop everything, pause the print!"})   # (and the print isn't paused once more)
        self.check({"stop, end jacques": "Cancel the run, my finger is stuck!", "stop, end branzino,prusa": "Kill the print, my hand is in there!"})
        # (but for one that they say is to go on: they can see where the hand is)
        self.stops("branzino,jacques", "My hair is caught, stop the robot, leave the Prusa on!")
        self.stops("branzino,prusa", "My thumb is in there! Stop him, leave Jacques alone!|my hair is caught stop both leave jacques alone")
        self.stops("jacques,prusa", "my glove is caught stop stop stop but not branzino")
        self.stops_none("Can I pause the print with my hand in there?|Does he stop when my hand is in there?|Did it pause when my hand was in there?|Note that I paused the print, my hand was in there.")

    def test_a_stop_beside_the_end_of_another_ones_job(self):
        """"Freeze Jacques and end the run. Cancel the print!" asked about the print, and he went on (also in 1.47.3)."""
        for text in lines("Freeze Jacques and end the run. Cancel the print!|Please freeze Jacques and then end the run? Cancel the print, what was that?|Freeze Jacques. Cancel the print!"):
            with self.subTest(text):
                self.assertEqual(stop_words.heard(text).label.lower(), "jacques")
                self.assertIn("end branzino,prusa", self.taken(text))

    def test_it_is_for_tom_without_a_mark(self):
        self.stops_none("look at tom stop him|i see tom stop him|it's tom stop him|Look at Tom, stop him!")
        self.stops("jacques", "look at jacques stop him|it's jacques stop him")

    def test_no_mark_between_what_is_wrong_and_the_order(self):
        """"I left the lid on stop Jacques" was one, and "I left the lid on stop everything" nothing, nor was "... stop Jacques he's crashing" (also in 1.47.3)."""
        self.stops("all", "i left the lid on stop everything|the tips are gone stop everything|i left the lid on make everything stop|the tips are gone stop all the machines")
        self.stops("jacques", "i left the lid on stop jacques|i left the lid on make jacques stop|i left the lid on stop jacques he's crashing")
        self.stops("prusa", "the tips are gone stop the prusa it's leaking|The tips are gone bring the Prusa to a stop, it's leaking!")
        self.stops("all", "jacques has no tips hit the emergency stop|jacques hit the emergency stop|Jacques, hit the emergency stop!|the tips are gone hit the emergency stop|He's going the wrong way hit the emergency stop! The prusa is fine.")
        self.check({"timer_set 300, stop": "Set a timer for five minutes, hit the emergency stop! The prusa is fine.|set a timer for five minutes make everything stop|set a timer for five minutes stop everything", "flashlight white, stop": "turn on the flashlight stop all the machines"})
        self.stops_none("""i hit the emergency stop|he hit the emergency stop|it's fine tom hit the emergency stop|the gel is done and somebody hit the emergency stop|Jacques crashed, I hit the emergency stop.|yesterday jacques hit the emergency stop|Did Jacques hit the emergency stop?|clean the deck and stop everything|if it leaks stop everything|
            tell me how to stop everything|the protocol says stop everything|we never stop everything|the button stops everything|the plan is to stop everything|i lost the cells freeze everything|
            the manual says stop jacques he's leaking|they told me to stop jacques he's leaking""")

    def test_one_goes_on_and_no_mark_between(self):
        self.stops("prusa", "jacques is fine freeze the prusa it's leaking|branzino is done stop the prusa it's leaking|stop the prusa is stringing")
        self.stops_none("Let Jacques finish, then stop the Prusa.")
        self.check({"machine_act prusa pause": "jacques dropped the plate pause the prusa it's leaking"})

    def test_it_does_not_stop_by_itself(self):
        """With "is leaking" in front of it "he won't stop" was a stop, and with "crashed" it was none."""
        for front in lines("Jacques crashed|Jacques dropped the plate|Jacques hit the lid|Jacques ran into the rack|Jacques was leaking"):
            self.stops("jacques", "|".join(f"{front}{tail}" for tail in lines(""" and he won't stop!| and he hasn't stopped!|, I want him stopped!|, he has to be stopped!| and I can't stop him!|, get him stopped!| and nobody can stop him!| and he keeps going!""")))
        self.stops("prusa", "The Prusa jammed and it won't stop!|The Prusa jammed, I can't get it to stop!|the prusa jammed and it wont stop")
        self.stops("jacques", "Jacques has to be stopped!|Get Jacques stopped!|jacques crashed i want him stopped")
        self.stops("all", "Everything has to be stopped!|I want everything stopped!|The machines need to stop!")
        self.stops_none("""Note that Jacques crashed and he won't stop.|Tell Tom that Jacques crashed and he won't stop.|Yesterday Jacques crashed and he didn't stop.|If Jacques crashes, he has to be stopped.|Jacques crashed, I can stop him.|
            Jacques is fine, but my phone is ringing and it won't stop!|Jacques has to be stopped before I leave.|Everything has to be stopped by five.|Jacques has to be stopped?|The gel is running and it won't stop!""")

    def test_whose_part_it_is_where_only_another_is_named(self):
        """"Jacques is waiting and the resin is leaking, stop it!" stopped him, and it went on leaking (in 1.47.3, too)."""
        self.stops("branzino", "Jacques is waiting and the resin is leaking, stop it!|Jacques is done, the vat is cracked, stop it!|jacques is waiting and the resin is leaking stop it")
        self.stops("prusa", "Jacques is waiting, the spool is tangled, stop it!|Branzino is done and the filament is jammed, stop it!")
        self.stops("jacques,prusa", "Jacques is pipetting and the filament is jammed, stop it!|The Prusa is printing and the tips ran out, stop it!")
        self.stops("branzino,jacques", "Jacques hit the rack and the film broke, stop it!")
        self.stops("jacques", "Jacques is leaking and my pipette is broken, stop him!|Jacques is leaking and the deck is wet, stop him!")
        self.stops("prusa", "The Prusa is printing and the bed is loose, stop it!")

    def test_a_cry_in_front_of_an_order_is_not_the_order(self):
        """A draft took the first "stop" for it, and stopped all of them, or one of the two that were named."""
        for which, said in {"jacques": """stop, stop jack.|Stop stop stop. Stop stop jacques. He's out of tips.|god damn it stop stop jacques|Stop it! Stop Jacques!|Stop stop stop. You have to stop the OT two.|Stop, not the Prusa, stop Jacques!""",
                            "prusa": "stop stop stop, stop the Prusa.|Stop! The Prusa is on fire!|stop stop, somebody stop the pressa, please.", "branzino": "Stop stop stop! Halt Branzino! At once!",
                            "jacques,prusa": "stop, get the robot and the 3D printer to stop!|stop, stop the prusa and the robot, please"}.items():
            for text in lines(said):
                with self.subTest(text):   # (the first "stop" is for Puck itself, and is done as well)
                    self.assertEqual(",".join(sorted(stop_words.ids(stop_words.heard(text)))), which)
                    self.assertIn(self.taken(text), (f"stop, stop {which}", f"stop {which}"))
        for text in lines("Stop, don't stop Jacques!|Stop, print the case on the Prusa.|Stop, tell Tom to stop Jacques.|Stop, remind me to stop Jacques at five."):
            with self.subTest(text):
                self.assertIsNone(stop_words.heard(text))
                self.assertNotIn("stop jacques,", f"{self.taken(text)},")

    def test_no_other_one_stands_still_for_it(self):
        """In a draft, for a word that was there for something else. A print that is paused for nothing has a mark on it."""
        self.stops("jacques", """Can you stop Jacques, I'll do the rest.|Stop the robot, we'll do the rest on Monday.|Stop the robot. Everybody okay?|Stop, the robot please?|Keep an eye on Jacques, and if he leaks, stop him.|Resume the Prusa. Jacques stop.|
            Stop Jacques, no, not the Prusa.|what time is it stop jacques please.|Stop Jacques, the rest is fine.|Stop, stop Jacques, call Tom.|What a day, emergency! Stop Jacques!|
            Stop Jacques, keep an eye on the Prusa.|Hannah, stop jacques, print on prusa|Keep an eye on the Prusa, stop Jacques!|I have to go, stop Jacques, no, not the Prusa.""")
        self.stops("prusa", "stop, print on prusa|What a day, stop, print on prusa|Stop the Prusa. Oh no save the rest!|Resume the Prusa, no, stop it!|Start the Prusa! No, stop it!")
        self.stops("branzino,jacques", "Stop him and start the Prusa!|Stop him, then start the Prusa.")
        self.stops("branzino,jacques,prusa", "Stop Jacques and the rest!|Stop Jacques and everybody else!")

    def test_only_a_part_of_it_is_wrong(self):
        self.stops("prusa", "The Prusa is fine, it's just that the bed is loose, stop it!|The Prusa is okay except that the nozzle is clogged, stop it!|The Prusa is fine only the filament is stuck, stop it!|The Prusa was fine but the bed came off, stop it!")
        self.stops("branzino", "The Prusa is fine, it's just that the resin is leaking, stop it!|Jacques looks good except that the vat is loose, stop it!")
        self.stops("jacques", "Jacques was fine but now he's leaking, stop him!|Jacques was fine, the gantry is stuck, stop!")
        self.stops("prusa", "Everything is fine except the Prusa, stop him!")

    def test_it_is_over_or_only_asked(self):
        self.stops_none("""Jacques hit the lid and stopped.|Jacques hit the lid, luckily Tom stopped him.|Jacques hit the lid but I managed to stop him.|Jacques hit the lid, did Tom stop him?|Yeah, where did the 3D printer stop?|
            No, I asked about Jacques, not the Prusa, stop.""")
        self.stops("jacques", "Jacques is leaking and I want him stopped!|Jacques hit the lid, can you stop him?|Jacques stopped and now he's leaking, stop him!")

    def test_something_is_wrong_in_the_room(self):
        self.stops("all", """I smell gas, freeze everything!|i smell gas freeze everything|There's a puddle, freeze everything!|I heard a crack, freeze everything!|I smell gas, stop it!|My watch fell in, stop it!|Mia is caught, stop it!""")
        self.stops("jacques", "The lid popped off, stop Jacques and get me a towel!|Mia is caught, stop the robot and get me a towel!")
        self.stops_none("The samples are ready, freeze everything!|I have a problem with my gel, stop it.")
