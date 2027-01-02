"""What was asked beside something Puck does by itself, and dropped without a word (left_over.py): "What temperature does agarose melt at? Set a timer for
five minutes." set the timer. Nobody notices such a thing at once, least of all a shopping list. Sentences only; the machines are made up."""

import time
import unittest
from pathlib import Path

from puck_server import commands, left_over
from puck_server.machines import stop_words
from test_stop_words import lines
from test_taken_for_a_command import Taken


# Another AI model wrote these before the rule was read by it, 150 with two things asked for and 150 with one: 1.47.3 dropped the second without a word in 32 of the
# first, and said in 4 of the others that something was left. What was wrong with them is mended since, so they show no more than that it stays so.
TWO, ONE = ((Path(__file__).with_name(f"asks-{how_many}.txt")).read_text().splitlines() for how_many in ("two-things", "one-thing"))
KEPT_IN_A_NOTE = {
    "Jot down that tube 12 cracked in the centrifuge, then write to Eppendorf about a replacement bucket.",
    "Note that I switched to the new lot of rooting hormone today and then plot last week's growth numbers.",
    "Write down that plate six is contaminated and then send a picture of it to Marcus."}


class AsSomebodyElseSaysIt(Taken):
    def test_two_things_asked_for(self):
        for said in TWO:
            with self.subTest(said):
                kinds = [c.kind for c in commands.parts(commands.parse(said))]
                self.assertEqual(len(kinds) == 1, said in KEPT_IN_A_NOTE, kinds)

    def test_one_thing_asked_for(self):
        for said in ONE:
            with self.subTest(said):
                self.assertNotIn("not_done", [c.kind for c in commands.parts(commands.parse(said))])


class SaidOtherwise(Taken):
    """What those sentences were misunderstood in besides."""

    def test_an_alarm_at_an_hour(self):
        """"Set an alarm for half past two." got "For how long?". (It can't ring at an hour, and says what it can do instead.)"""
        self.check({
            "timer_clock": """Set an alarm for half past two.|Set an alarm for half past two, I'll be in the library.|Set an alarm for six thirty so I can read the proofs.|Set an alarm for ten to three.|
                Set an alarm for a quarter to four please, the gel needs to come out.|Set an alarm for seven in the morning, I have to catch a train.|Wake me up at half past six.|Set a timer until half past two.""",
            "timer_set 180": "Set an alarm for three minutes.",
            "timer_set 1800": "Wake me up in half an hour.|Set an alarm for half an hour.",
            "timer_set 150": "Set a timer for two minutes thirty.",
            "timer_ask": "Set an alarm for three.",   # (o'clock, or minutes?)
            "timer_ask morning wash": "Set a timer for the morning wash.",
            "timer_ask two thirty": "Set a timer for two thirty."})

    def test_what_a_timer_is_called(self):
        self.check({
            "timer_set 1200 gel": "Twenty minute timer for the gel because the last one ran right off the end.|Twenty minute timer for the gel since it's a thick one.",
            "timer_set 1080": "I'd like 18 minutes on the timer.",
            "timer_set 3600 flip the plates, not_done": "Remind me in an hour to flip the plates. In the meantime, play some music.|Remind me in an hour to flip the plates. What temperature does agarose melt at?",
            "timer_set 3600 flip the plates and call Tom": "Remind me in an hour to flip the plates and call Tom.",
            "timer_set 3600 flip the plates they are in the incubator": "Remind me in an hour to flip the plates. They are in the incubator.",
            "reminder_set call the vet, not_done": "Remind me to call the vet at three. Are orchids poisonous to cats?|Remind me to call the vet at three, and while we're at it, are orchids poisonous to cats?",
            "reminder_set check the plates": "Remind me at four, not before, to check the plates.|Remind me at four sharp to check the plates."})

    def test_the_list_is_no_search(self):
        """"Add gloves to my list and find me a plumber." searched their own notes for all of that, and nothing was on the list."""
        self.check({
            "todo_add gloves, not_done": "Add gloves to my list and find me a plumber.|Add gloves to my list. Find me a plumber.",
            "todo_add foil, not_done": "Is kanamycin light sensitive? And could you also put foil on my list?|Is kanamycin light sensitive, and put foil on my list.",
            "date, not_done": "What's the date, and put the seminar in my calendar for the 14th.",
            "todo_add check the autoclave tape": "One for my to-do list, check the autoclave tape.|Something for my to-do list: check the autoclave tape."})
        self.assertEqual(commands.parse("Look for the plumber in my notes.").kind, "lookup_own")

    def test_their_things_in_passing(self):
        """"Remind me in ten minutes to check my email." searched their notes for all of that, and reminded them of nothing."""
        self.check({
            "timer_set 600 check my email": "Remind me in ten minutes to check my email.|Don't let me forget to check my email in ten minutes.",
            "timer_set 600 call Tom": "Don't let me forget to call Tom in ten minutes.|Don't let me forget in ten minutes to call Tom.",
            "timer_set 3600 look for my primers and my plasmids": "Remind me in an hour to look for my primers and my plasmids.",
            "timer_set 300": """Set a timer for five minutes, I have to check my email.|Set a timer for five minutes. I have to look at my notes.|Set a timer for five minutes while I check my email.|
                Set a timer for five minutes while I look for my primers.|Can you set a timer for five minutes while I look for my primers?|I have to check my email, set a timer for five minutes.|
                I need to check my email, set a timer for five minutes.|While I check my notes, set a timer for five minutes.""",
            "flashlight white": "Turn on the flashlight so I can find my primers.|Turn on the flashlight, I can't find my primers.|Turn on the flashlight, I need to find my notes.",
            "timer_cancel": "Stop the timer, I have to check my notes.|Cancel the timer, I have to look for my notes.",
            "machine_act pause": "Pause the print, I have to check my files.",
            "screen_mode Blackout": "Blackout mode while I look at my results.",
            "time": "What time is it, I have to check my calendar.",
            "timer_set 300, not_done": "Set a timer for five minutes and search my notes for lysis.|Check my calendar and set a timer for five minutes.|I need to check my notes on lysis, set a timer for five minutes.",
            "-": "I have to check my email.|I need to check my email.|I have to check my email and set a timer for five minutes.|After I check my email, remind me to call Tom."})
        for said in lines("""Find my primers.|I can't find my primers.|Check my list, I think tips are on it.|I want to check my notes on lysis.|Can you check my notes for the timer settings?|In my notes, find lysis.|
                Look in my notes for when I set the timer.|I need my notes on lysis, can you find them?|Could you find my protocol for the gel, I need the percentages.|While I check my notes, find my primers."""):
            with self.subTest(said):
                self.assertEqual([c.kind for c in commands.parts(commands.parse(said))], ["lookup_own"])

    def test_what_they_do_themselves_comes_first(self):
        self.check({
            "timer_set 300": """I have to go, set a timer for five minutes.|I have to call Tom, so set a timer for five minutes.|I'll be at the hood, set a timer for five minutes.|Let me think, set a timer for five minutes.|
                While I load the gel, set a timer for five minutes.|I have to thaw the cells, set a timer for five minutes.""",
            "timer_set 4200": "I have to mix it, set a timer for an hour and ten minutes.",
            "flashlight white": "I have to find my keys, turn on the flashlight.|I need to crawl under there, turn on the flashlight.",
            "note The gel is running": "I have to go, note that the gel is running.",
            "todo_add tips": "I have to go, add tips to my list.",
            # (a plan of theirs, what waits for something, and what is said to or of somebody else)
            "-": """I have to thaw the cells and set a timer for five minutes.|I have to mix it, set a timer for five minutes, and spin it.|First I have to thaw the cells, set a timer for five minutes, then spin them.|
                When I have to call Tom, set a timer for five minutes.|He has to check his email, set a timer for five minutes.|I have to ask Tom, set a timer for five minutes.|I have to admit, set a timer is a nice command.|
                Well if it crashes, stop Jacques.|Well in ten minutes, stop the Prusa.|Well next time, stop Jacques.|Well before I go, stop Jacques.|Well tonight, turn on the flashlight.|I will if it crashes, set a timer for five minutes."""})

    def test_if_you_could(self):
        self.check({
            "timer_set 300": "If you could set a timer for five minutes.|If you could set a timer for five minutes, that would be great.|Set a timer for five minutes, that'd be lovely.",
            "flashlight white": "If you can, turn on the flashlight.",
            "stop jacques": "If you could stop Jacques, please.",
            "timer_set 300, todo_add foil": "Set a timer for five minutes, and if you could put foil on my list.",
            "note The lid is loose and if you can turn it, it leaks": "Note that the lid is loose and if you can turn it, it leaks.",
            "note We need a second hood, that would be great": "Note that we need a second hood, that would be great.",
            "-": "If you could stop Jacques, what would happen?|Let me know if you could turn on the flashlight."})

    def test_while_they_think(self):
        self.check({
            "timer_set 420": "Set a timer for, what was it, seven minutes.|Set a timer for, um, what was it again, seven minutes.|Set a timer for, let me see, seven minutes.",
            "note It took, what was it, seven minutes": "Note that it took, what was it, seven minutes."})

    def test_what_is_ticked_off_starts_no_check(self):
        for said in lines("Check.|Check, check.|Check, check, and check."):
            self.assertIsNone(commands.parse(said), said)
        for said in lines("Health check.|Status report.|Is everything working?"):
            self.assertEqual(getattr(commands.parse(said), "kind", None), "health", said)


class WhatNeverEnds(Taken):
    def test_a_recognizer_that_is_stuck(self):
        """It writes the same words a thousand times. ", , , " took the stop 13 s (and "that would be great" made the parser call itself until it broke)."""
        for bit in (", , , ", "that would be great ", "while I check my notes ", "until I'm back ", "and check ", "I have to check my email, ", "for, um, what was it, "):
            with self.subTest(bit):
                said, began = bit * (20000 // len(bit)) + "stop Jacques", time.monotonic()
                commands.parse(said), stop_words.heard(said)
                self.assertLess(time.monotonic() - began, 5)


class Left(Taken):
    def test_a_question_beside_an_order_isn_t_dropped(self):
        self.check({
            "timer_set 300, not_done": """What temperature does agarose melt at? Set a timer for five minutes.|Set a timer for five minutes. What temperature does agarose melt at?|
                Who invented PCR? Set a timer for five minutes.|Set a timer for five minutes, and how often should I water them?|Set a timer for five minutes. Is agarose toxic?|
                Do plasmids replicate? Set a timer for five minutes.|Set a timer for five minutes. Was it raining yesterday?|Set a timer for five minutes. Any news?""",
            "stop jacques, not_done": "Stop Jacques. Are these plates still good?|How come the gel is smiling? Stop Jacques!",
            "timer_query, not_done": "Where are my keys and how long is left?|What's the melting point of agarose and how long is left?|How often should I water them? How long is left?"})

    def test_an_order_it_can_t_do_isn_t_dropped(self):
        self.check({
            "timer_set 300, not_done": """Add ethanol to my shopping list and set a timer for five minutes.|Set a timer for five minutes and add ethanol to my shopping list.|
                Set a timer for five minutes and play some music.|Set a timer for five minutes and call Tom.|Set a timer for five minutes, then email the vendor about the order.|
                Set a timer for five minutes. Text my brother that I'm late.|Set a timer for five minutes and read that back.|Set a timer for five minutes. Order more filter tips.|
                Translate good morning into German. Set a timer for five minutes.|Set a timer for five minutes and tell Tom the gel is done.""",
            "flashlight white, not_done": "Put milk on the grocery list and turn on the flashlight.",
            # (somebody who asks for that has to hear that nobody was called. And the meeting isn't Jacques' run, which was to be ended: "Jacques, cancel")
            "stop jacques, not_done": """Call an ambulance! Stop Jacques!|Stop Jacques! Call the doctor!|Stop Jacques. Cancel my meeting.|Stop Jacques, cancel my dentist appointment.""",
            "reminder_set leave, not_done": "Add ethanol to my shopping list and remind me at six to leave.",
            "todo_add gloves, not_done": "Add ethanol to my shopping list and add gloves to my list."})

    def test_what_is_done_or_kept_isn_t_left(self):
        self.check({
            "timer_set 300": "Set a timer for five minutes.|Can I have a timer for five minutes, please?",
            "reminder_set leave and call Tom": "Remind me at six to leave and call Tom.",
            "note The gel is done and Tom wants to check his email": "Note that the gel is done and Tom wants to check his email.",
            "timer_query": "How long is left? Is it nearly done?|How long is left? When is it over?|How long is left on the Prusa, okay?",
            "flashlight white, time": "Turn on the flashlight oh and what time is it?|Turn on the flashlight. Can you tell me what time it is?",
            "volume": "Turn the volume up. Turn it up.",
            "what can nanodrop": "Our NanoDrop driver, what does it do?",
            "screen_mode normal": "Blackout mode, turn it off."})

    def test_what_isn_t_asked_of_puck_is_passed_over(self):
        """(bench talk, a remark, what somebody does or says, what belongs to the timer)"""
        self.check({
            "timer_set 300": """Spin it down. Set a timer for five minutes.|Add 50 microliters of buffer and set a timer for five minutes.|Put the tubes on ice, set a timer for five minutes.|
                Send the samples to sequencing. Set a timer for five minutes.|Get more tips from the shelf. Set a timer for five minutes.|
                Arrange the tubes in the rack. Set a timer for five minutes.|Write the recipe number on the bottle. Set a timer for five minutes.|My phone is ringing, set a timer for five minutes.|
                Message received. Set a timer for five minutes.|Give me a second. Set a timer for five minutes.|
                I'll go and check my email. Set a timer for five minutes.|We'll call Tom and check the weather. Set a timer for five minutes.|
                Who cares. Set a timer for five minutes.|Who would have thought! Set a timer for five minutes.|Is that it? Set a timer for five minutes.|Did that work? Set a timer for five minutes.|
                Set a timer for five minutes and tell me when it's done.|Set a timer for five minutes and wake me up.|Set a timer for five minutes and text me when it's done.|
                Set a timer for five minutes, which is plenty.|Set a timer for five minutes, while I call Tom.|Set a timer for five minutes, then I'll call Tom.|Set a timer for five minutes. Shut up."""})

    def test_a_cry_for_help_isn_t_a_question_what_it_can_do(self):
        """"Help! Stop Jacques!": he stood still at once, and then it began to say what it can do."""
        self.check({
            "stop jacques": "Help! Stop Jacques!|Help me! Stop Jacques!|Oh god, help, stop Jacques!|Somebody help! Stop Jacques!|Get me out of here! Stop Jacques!|What the hell? Stop Jacques!",
            "timer_cancel": "Help! Cancel the timer.",
            "abilities": "Help.|Help!|Help, what can you do?|What can you do?"})

    def test_what_they_look_at_themselves_isn_t_searched_for(self):
        """"I have to check my email." began a search of all there is of theirs."""
        for said in lines("I have to check my email.|I'll check my notes.|Let me check my email first.|Okay, I'm going to check my email.|I should look at my calendar again."):
            self.assertIsNone(commands.parse(said), said)
        for said in lines("Check my notes on lysis.|I want to check my notes on lysis.|Look in my notes for lysis.|Can you check my notes for the lysis recipe?"):
            self.assertEqual(commands.parse(said).kind, "lookup_own", said)

    def test_it_is_looked_for_only_where_there_is_more_than_one_thing(self):
        """(and never where nothing was taken for a command: then all of it is the model's)"""
        for said in lines("Play some music.|Call Tom.|What temperature does agarose melt at?|Play some music and call Tom.|Call Tom. Who invented PCR?"):
            self.assertIsNone(commands.parse(said), said)
        for said in lines("Call Tom|Call Tom.|Call Tom?|, call Tom|. Call Tom.||.|,|and|and and, and. And?"):
            self.assertFalse(left_over.is_left(said, [], lambda s: None, lambda s: True), said)


if __name__ == "__main__":
    unittest.main()
