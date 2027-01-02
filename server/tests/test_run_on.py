"""A stop that is run on behind something else, with no pause between the two (machines/run_on.py): "What's 20 times 30 stop Jacques". A recognizer
writes no comma where it heard none. Sentences only; the machines are made up."""

import itertools
import re
import unittest
from pathlib import Path

import test_stop_words
from puck_server import commands
from puck_server.machines import run_on, stop_words
from test_stop_words import lines

# What may stand in front of one: it is over, or breaks off where nothing but a breath can come
OVER = """what's 20 times 30|how much is 5 percent of 200|convert 5 psi to bar|what is the melting point of agarose|how much agar do i need for a liter|who was kary mullis|
    how do i make tbe|what's the weather|what time is it|what day is it tomorrow|how are you|what can you do|thanks|thank you|good morning|never mind|okay cool thanks|
    tell me a joke|look up phenol|search for plasmid maps|look up the melting point of agarose|find me a paper on lysis|open the gibson protocol|start the miniprep protocol|
    what's the next step|set the volume to five|set the volume to max|set the volume to fifty percent|turn it up to ten|set the speed to normal|normal speed|talk faster|
    change your voice to nova|switch to the tars voice|set the brightness to max|go back to normal|whisper|switch to whisper|stop whispering|louder|be quiet|turn on the red light|
    set a timer for five minutes|set a timer to five minutes|set an alarm to seven|cancel the timer|pause the timer|what's on my list|read my notes|add ethanol to my shopping list|
    what's growing|when did i transfer the callus|how is the build going|what's my heart rate|how loud is it in here|what did i do yesterday|how's the prusa|home jacques|
    resume the prusa|start the print|preheat the thermocycler|open the lid|call me boss|be funnier|repeat that|say that again|i need to leave|i want to cry|it has to end|
    it came to nothing|the gel is almost done|i just put the plates away|i autoclaved the tips|we're out of gloves again|the gel you asked about is done|that was the last plate|
    do you know what time it is|can you tell me what the yield was|i think the gel is done|what are the side effects of glycine|does the prusa run pla|what comes after glycolysis|
    is that the last one|can you look up the|what's the melting point of my|what happened yesterday|who invented pcr"""
# ...and what goes on into it
GOES_ON = """does the door sensor|will the update|can the watch|did the timer|would a power cut|does the red button on the front|do the alarms|will closing the window|when will the timer|
    what kind of error would|what errors|which buttons|how fast can i|why did you|what happens if i|when should i|how often do the alarms|who is allowed to|is there a way to|
    the alarms in the lid|two long beeps|paper jams|most errors|those alarms|both alarms|all the sensors together|my students|the two sensors by the door|
    the alarms that are in the lid|the sensors i was talking about|the errors we are seeing|the interlocks i was testing yesterday|the gel is done and the alarms|
    i think power cuts|i know the interlocks|i doubt the alarms|i'm not sure the alarms|i don't think the alarms|make sure the alarms|make sure that the alarms|i wonder if the alarms|
    nobody told me that the alarms|do you know which alarms|tell me which errors|explain how the interlocks|look up how power cuts|look up whether power cuts|search for errors that|
    i saw the alarm|i've seen the alarm|i heard the interlocks|i watched the intern|i want to see the alarm|i had the students|he made the robot|how do i make the robot|let the alarm|
    it was the students who|it wasn't the power cut that made them|i had to|i never|i don't want to|i told him to|she told me to|he yelled|i'd never|don't you dare|i'm gonna|
    what do i press to safely|is there a way to immediately|it took ten minutes to finally|do i need to manually|the last step is|what i said was|step four|set a timer to|
    set a ten minute timer to|if it leaks|when the gel is done|once the alarms|every time the alarms|in ten minutes|wait at five|by the way tomorrow|turn off the light after the wash"""
TAILS = (("stop jacques", "jacques"), ("stop the prusa", "prusa"), ("halt branzino", "branzino"), ("freeze the resin printer", "branzino"), ("stop the robot", "jacques"))


# Written by somebody who had not seen the rule: a stop that is meant, behind all kinds of things, and one that isn't, in as many constructions as
# they could think of. Twice: the first two hundred of each were used to mend it. The hundred and fifty behind them then told how good it was with
# what it had never seen (122 of those that are meant, and 19 of the others), and were used to mend it after that. What it still misses is named here.
BY_SOMEBODY_ELSE = {which: (Path(__file__).with_name(f"run-on-{which}.txt")).read_text().splitlines() for which in ("meant", "not-meant")}
MISSED = {"you know that feeling when you walk into a room and forget what you wanted freeze branzino",
          "how do you what's the word calibrate a pipette stop the robot", "you must be the new neighbour nice to meet you stop the printers",
          "so if 12 samples need 6 mils then 30 samples need halt jacques", "so the first lane is the ladder and the second lane is stop the robot"}


class RunOn(test_stop_words.Case):
    def test_as_somebody_else_wrote_them(self):
        for text in BY_SOMEBODY_ELSE["meant"]:
            with self.subTest(text):
                self.assertEqual(stop_words.heard(text) is None, text in MISSED)
        for text in BY_SOMEBODY_ELSE["not-meant"]:
            with self.subTest(text):
                self.assertIsNone(stop_words.heard(text))

    def test_without_its_apostrophes(self):
        """"whats 20 times 30 stop jacques": some recognizers write it so."""
        seen = 0
        for which, texts in BY_SOMEBODY_ELSE.items():
            for text in texts:
                bare = re.sub(r"\b(what|how|where|who|when|that|there|here)'s\b|\b(do|does|did|ca|wo|is|are|was|has|have|had|would|could|should)n't\b|\bi'(m|ve)\b",
                              lambda m: m[0].replace("'", ""), text)
                if bare != text:
                    seen += 1
                    with self.subTest(bare):
                        self.assertEqual(stop_words.heard(bare) is None, which == "not-meant" or text in MISSED)
        self.assertGreater(seen, 100)

    def test_what_is_over_without_it_leaves_it_a_stop(self):
        for front, (stop, whose) in zip(lines(OVER), itertools.cycle(TAILS)):
            with self.subTest(front):
                cmd = stop_words.heard(f"{front} {stop}")
                self.assertIsNotNone(cmd, "not taken for a stop")
                self.assertEqual((cmd.kind, cmd.label), (stop_words.FREEZE, whose))

    def test_what_goes_on_into_it_makes_it_none(self):
        for front, (stop, _) in zip(lines(GOES_ON), itertools.cycle(TAILS)):
            with self.subTest(front):
                self.assertIsNone(stop_words.heard(f"{front} {stop}"))

    def test_with_a_cry_in_between(self):
        for front, cry in zip(lines(OVER), itertools.cycle(("oh no", "wait", "hey", "no no", "oh god please"))):
            if front not in ("never mind", "okay cool thanks"):
                with self.subTest(front):
                    self.assertEqual(getattr(stop_words.heard(f"{front} {cry} stop jacques right now"), "label", None), "jacques")

    def test_what_is_written_down_has_no_end_but_theirs(self):
        for text in lines("""note that the gel ran well stop jacques|take a note stop jacques|remember that the blue rack is mine stop jacques|remind me to order agar stop jacques|
                remind me at five to order agar stop jacques|remind me tomorrow to order agar stop the prusa|set a timer for ten minutes to check the gel stop jacques"""):
            self.assertIsNone(stop_words.heard(text), text)

    def test_what_has_no_verb_is_left_as_it_was(self):
        for text in lines("the door sensor in the lid stop jacques|a long beep stop the prusa|the third protocol stop jacques|tomorrow stop jacques|something about the plates stop the prusa"):
            self.assertIsNone(stop_words.heard(text), text)

    def test_only_by_name_and_as_the_last_thing_said(self):
        for text in lines("what's 20 times 30 stop the timer|what's 20 times 30 stop it from drying|what do they do in there stop jacques from hitting the rack is what i read|who was the one to stop codon"):
            self.assertIsNone(stop_words.heard(text), text)

    def test_the_other_half_is_done_or_it_says_that_it_isn_t(self):
        for text, kinds in (("set the volume to five stop jacques", ["volume", "machine_freeze"]), ("what's the weather stop jacques", ["weather", "machine_freeze"]),
                            ("set the speed to normal stop jacques", ["voice_speed", "machine_freeze"]), ("what's 20 times 30 stop jacques", ["machine_freeze", "not_done"]),
                            ("who was kary mullis stop jacques", ["machine_freeze", "not_done"])):
            stop, both = stop_words.apart(text)
            self.assertEqual((stop.kind, stop.label), (stop_words.FREEZE, "jacques"))
            cmd = commands.with_what_is_left(both, commands.parse(both, left=False))
            self.assertEqual([c.kind for c in commands.parts(cmd)], kinds, both)

    def test_the_four_answers(self):
        for how, fronts in ((run_on.WHOLE, "what time is it|thanks|i washed the plates|18 plus 24|no the other drawer"), (run_on.BROKEN_OFF, "can you look up the|how many milligrams of"),
                            (run_on.WAITS, "does the gel|i had to|i think the alarms|the alarms that are on|if it leaks|"),
                            (run_on.NO_VERB, "the door sensor in the lid|normal speed|next step")):
            for front in lines(fronts):
                self.assertEqual(run_on.how(front), how, front)
        self.assertEqual(run_on.how(""), run_on.WAITS)

    def test_no_words_at_all_trip_it(self):
        words = sorted({w for w in re.findall(r"[a-z']+", OVER + GOES_ON)})
        for n in range(3000):   # (any of these words in any order: an answer, and no exception)
            self.assertIn(run_on.how(" ".join(words[(n * 7919 + k * k * 31 + k * n) % len(words)] for k in range(n % 9))), (run_on.WHOLE, run_on.WAITS, run_on.BROKEN_OFF, run_on.NO_VERB))


if __name__ == "__main__":
    unittest.main()
