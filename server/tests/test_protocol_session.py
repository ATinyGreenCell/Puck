"""Walking through a protocol in a real session: what Puck says, what reaches the puck's screen,
and the two things that must never happen -- a step skipped without being seen, and a timer that
starts itself.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

import test_realtime
from test_realtime import Recorder, setUpModule, tearDownModule  # noqa: F401

from puck_server import commands, protocols

SAMPLE = """\
# Colony Cracking

A quick and dirty way of telling whether a colony carries a plasmid.

- warning: Ethidium bromide is a mutagen. Gloves, and the gel waste bin.

## Materials

- Cracking buffer
- Sterile tips

## Steps

### Touch a colony with a tip and swirl it into 20 microlitres of cracking buffer
Touch a single colony with a sterile tip and swirl it into 20uL of cracking buffer in a tube.

### Leave the tubes at room temperature  [3 min]
Set a timer for 3 minutes and leave the tubes at room temperature to lyse.

### Load 10 microlitres on a 1 percent gel
Load 10uL of each on a 1% agarose gel beside an uncut control.
"""


class Walking(test_realtime.Realtime):
    for _name in [n for n in dir(test_realtime.Realtime) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.kept_dir = protocols.PROTOCOLS_DIR

    def tearDown(self):
        protocols.PROTOCOLS_DIR = self.kept_dir  # never leave the real folder redirected
        super().tearDown()

    def puck(self):
        """A session with one protocol on disk and a puck that answers its tools."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "colony-cracking.md").write_text(SAMPLE, encoding="utf-8")
        self.root = root
        protocols.PROTOCOLS_DIR = root          # where all_protocols() looks
        s = self.session(Recorder())
        s.ctx.protocols = protocols.Runs(root / "runs.json")
        self.calls = []

        async def device_tool(name, arguments, wait_s=None):
            self.calls.append((name, arguments))
            return "ok", True

        async def call_device_tool(name, arguments, wait_s=None):
            self.calls.append((name, arguments))
            return {"result": True}

        s.device_tool = device_tool
        s.call_device_tool = call_device_tool
        return s

    async def say(self, s, text):
        cmd = s.command_for(text)
        if cmd is None:
            s._protocol_turn = False
            return []
        lines = [line async for line in s.run_command(cmd)]
        s._protocol_turn = cmd.kind.startswith("protocol_")   # as the session's own loop does
        return lines

    def screens(self):
        return [a for n, a in self.calls if n == "self.screen.protocol"]

    def timers(self):
        return [a for n, a in self.calls if n == "self.timer.set"]

    async def test_starting_says_the_warning_and_the_first_step(self):
        s = self.puck()
        said = await self.say(s, "Run the colony cracking protocol")
        self.assertEqual(said[0], "Colony Cracking: 3 steps.")
        self.assertIn("Ethidium bromide is a mutagen", said[1])
        self.assertTrue(said[2].startswith("Step 1."), said[2])
        self.assertIn("20 microlitres", said[2])

    async def test_the_step_reaches_the_screen(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        self.assertEqual(self.screens()[-1]["step"], 1)
        self.assertEqual(self.screens()[-1]["of"], 3)
        self.assertIn("Touch a colony", self.screens()[-1]["text"])

    async def test_next_and_back(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        self.assertTrue((await self.say(s, "next"))[0].startswith("Step 2."))
        self.assertTrue((await self.say(s, "back"))[0].startswith("Step 1."))
        self.assertEqual(await self.say(s, "back"), ["You're on the first step."])

    async def test_a_timed_step_offers_its_timer_and_does_not_start_it(self):
        """The clock should start when the tubes are actually down, not when the step is heard."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        said = await self.say(s, "next")
        self.assertIn("Say start when you want the timer: 3 minutes.", said)
        self.assertEqual(self.timers(), [])
        said = await self.say(s, "start")          # a bare "start", because one was just offered
        self.assertEqual(self.timers(), [{"seconds": 180, "label": "Colony Cracking step 2"}])
        self.assertIn("Timer set for 3 minutes: Colony Cracking step 2.", said)

    async def test_the_timer_is_not_offered_twice_for_the_same_step(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        await self.say(s, "start the timer")
        self.assertNotIn("Say start when you want the timer: 3 minutes.", await self.say(s, "repeat"))

    async def test_a_bare_start_does_nothing_without_an_offer(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")   # step 1 has no timer
        self.assertIsNone(s.command_for("start"))

    async def test_more_reads_the_step_as_written(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        self.assertEqual(await self.say(s, "more"),
                         ["Touch a single colony with a sterile tip and swirl it into 20uL of "
                          "cracking buffer in a tube."])

    async def test_where_am_i(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        said = " ".join(await self.say(s, "what step am I on"))
        self.assertIn("Step 2 of 3", said)
        self.assertIn("One more after this.", said)

    async def test_the_end_closes_it(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "go to step 3")
        self.assertEqual(await self.say(s, "next"), ["That was the last step. Colony Cracking, done."])
        self.assertIsNone(s.ctx.protocols.open(s.device_id))
        self.assertEqual(self.screens()[-1]["step"], 0, "the screen is cleared")

    async def test_stopping_remembers_where_you_were(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        self.assertEqual(await self.say(s, "stop the protocol"),
                         ["Stopped Colony Cracking at step 2. I'll remember where you were."])
        said = await self.say(s, "Run the colony cracking protocol")
        self.assertIn("You stopped at step 2 last time, so I'll pick up there. "
                      "Say step one to start over.", said)

    async def test_coming_back_hours_later_does_not_skip_the_step_you_never_saw(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        run = s.ctx.protocols.open(s.device_id)
        run.touched = "2026-01-01T09:00:00"       # long ago
        s.ctx.protocols._state["open"][s.device_id]["touched"] = run.touched
        said = await self.say(s, "next")
        self.assertIn("You left Colony Cracking on step 1 of 3", said[0])
        self.assertTrue(said[1].startswith("Step 1."), said[1])
        self.assertEqual(said[-1], "Say next again to move on.")
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 1, "it did not move")
        self.assertTrue((await self.say(s, "next"))[0].startswith("Step 2."), "now it moves")

    async def test_nothing_open_says_so(self):
        """"next" is only ever read as a step while a protocol is open, so getting here at all
        takes a command from somewhere else; it still has to answer rather than fall over."""
        s = self.puck()
        self.assertIsNone(s.command_for("next"), "with nothing open, 'next' is not a command")
        said = [line async for line in s.run_command(commands.Command("protocol_next"))]
        self.assertEqual(said, ["No protocol is open. Say run, and the name of one, to start it."])

    async def test_a_protocol_whose_file_has_gone_is_closed(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        (self.root / "colony-cracking.md").unlink()
        self.assertEqual((await self.say(s, "next"))[0],
                         "No protocol is open. Say run, and the name of one, to start it.")
        self.assertIsNone(s.ctx.protocols.open(s.device_id))

    async def test_an_open_protocol_does_not_swallow_the_ordinary_commands(self):
        """While a protocol is open its words are checked first, so everything else said at the
        bench has to come through untouched -- above all the one that ends a conversation."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        for said, kind in (("Stop listening.", "stop"), ("stop", "stop"),
                           ("set a timer for 5 minutes", "timer_set"),
                           ("note that the gel ran at 120 volts", "note"),
                           ("what time is it", "time"), ("louder", "volume"),
                           ("add tips to my to-do list", "todo_add")):
            with self.subTest(said=said):
                self.assertEqual(s.command_for(said).kind, kind)

    async def test_asking_what_there_is(self):
        s = self.puck()
        said = await self.say(s, "What protocols do I have")
        self.assertEqual(said[0], "I have 1: Colony Cracking.")

    async def test_materials(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        said = " ".join(await self.say(s, "what do I need"))
        self.assertIn("Cracking buffer; Sterile tips", said)


if __name__ == "__main__":
    unittest.main()


class WhatAnAuditFound(Walking):
    """One test per finding from the adversarial review of 2026-12-14. Each of these was real,
    and each was reproduced through a session before it was fixed."""

    for _name in [n for n in dir(Walking) if n.startswith("test_")]:   # those run in Walking
        locals()[_name] = None
    del _name

    async def test_a_step_past_the_end_does_not_wedge_the_protocol(self):
        """Shortening the file under a live run made EVERY command raise, including the "stop the
        protocol" that would have got you out of it -- and it was on disk, so a restart kept it."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "go to step 3")
        (self.root / "colony-cracking.md").write_text(
            SAMPLE.split("### Load 10 microlitres")[0], encoding="utf-8")
        said = await self.say(s, "what step am I on")      # must not raise
        self.assertIn("Step 2 of 2", " ".join(said))
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 2, "held inside the protocol")

    async def test_finishing_then_running_it_again_starts_at_the_beginning(self):
        """Finishing bookmarked the last step, so the next run opened on it and skipped the lot,
        while saying they had "stopped" at a protocol they had completed."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "go to step 3")
        await self.say(s, "next")                          # finishes it
        said = await self.say(s, "Run the colony cracking protocol")
        self.assertNotIn("You stopped at step 3 last time, so I'll pick up there. "
                         "Say step one to start over.", said)
        self.assertTrue(said[-1].startswith("Step 1."), said)

    async def test_a_yes_for_the_timer_does_not_restart_the_protocol(self):
        """"Run it" and the step-timer's "start" share words, and the describe-a-protocol offer
        outlived its use, so a "yes" meant for the timer went back to step 1 with no timer set."""
        s = self.puck()
        await self.say(s, "what's the protocol for colony cracking")   # arms "run it"
        await self.say(s, "run it")
        await self.say(s, "next")                                      # step 2 offers its timer
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 2)
        self.assertIsNone(s.command_for("yes"), "plain assent is not a command")
        said = await self.say(s, "start")
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 2, "still on step 2")
        self.assertIn("Timer set for 3 minutes", " ".join(said))

    async def test_a_timer_that_failed_is_not_recorded_as_started(self):
        """It was, and that took away the offer -- the one honest cue left -- so "repeat" showed a
        timed step with no mention of its timer and the user assumed the clock was running."""
        s = self.puck()

        async def failing(name, arguments, wait_s=None):
            self.calls.append((name, arguments))
            return ("error", "no") if name == "self.timer.set" else ("ok", True)

        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        s.device_tool = failing
        said = await self.say(s, "start the timer")
        self.assertIn("Sorry, I couldn't set that timer. Please use another timer for now.", said)
        self.assertEqual(s.ctx.protocols.open(s.device_id).timer_at, 0, "not recorded as started")
        self.assertIn("Say start when you want the timer: 3 minutes.", await self.say(s, "repeat"))

    async def test_the_timer_offer_says_the_same_number_the_timer_is_set_for(self):
        """duration_label renders anything but whole minutes or hours as seconds, so a 5 min 10 s
        step was offered as "the 310 second timer" and then set as "5 minutes 10 seconds"."""
        s = self.puck()
        (self.root / "odd.md").write_text(
            "# Odd One\n\n## Steps\n\n### Heat shock it  [5 min 10 s]\nHeat it.\n", encoding="utf-8")
        said = await self.say(s, "Run the odd one protocol")
        self.assertIn("Say start when you want the timer: 5 minutes 10 seconds.", said)
        self.assertIn("Timer set for 5 minutes 10 seconds", " ".join(await self.say(s, "start")))

    async def test_starting_another_protocol_keeps_your_place_in_the_first(self):
        s = self.puck()
        (self.root / "other.md").write_text(
            "# Other Thing\n\n## Steps\n\n### Do a thing\nBody.\n", encoding="utf-8")
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        said = await self.say(s, "Run the other thing protocol")
        self.assertIn("Leaving Colony Cracking at step 2; I'll remember it.", said)
        back = await self.say(s, "Run the colony cracking protocol")
        self.assertIn("You stopped at step 2 last time, so I'll pick up there. "
                      "Say step one to start over.", back)

    async def test_a_file_being_saved_does_not_lose_the_protocol(self):
        """An editor truncating before writing made Puck say no protocol was open, and the run was
        closed, so "next" was no longer even a command."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        (self.root / "colony-cracking.md").write_text("# Colony Cracking\n\n## Steps\n", "utf-8")
        said = await self.say(s, "next")
        self.assertIn("hold you at step 2", " ".join(said))
        self.assertIsNotNone(s.ctx.protocols.open(s.device_id), "the run is kept")
        (self.root / "colony-cracking.md").write_text(SAMPLE, encoding="utf-8")
        self.assertTrue((await self.say(s, "repeat"))[0].startswith("Step 2."), "and comes back")

    async def test_the_same_timer_is_not_set_twice(self):
        s = self.puck()
        answers = s.device_tool

        async def device_tool(name, arguments, wait_s=None):   # (it is asked for its timers: the one set is there)
            answer = await answers(name, arguments, wait_s)
            return ("ok", {"timers": self.timers()}) if name == "self.timer.list" else answer
        s.device_tool = device_tool
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        await self.say(s, "start")
        said = await self.say(s, "start the timer")
        self.assertEqual(said, ["That timer is already running. Say how long is left to hear it."])
        self.assertEqual(len(self.timers()), 1)

    async def test_a_step_timer_is_labelled_with_its_protocol(self):
        """"step 2" alone collided with step 2 of any other protocol when it rang."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        await self.say(s, "start")
        self.assertEqual(self.timers()[0]["label"], "Colony Cracking step 2")

    async def test_do_the_protocol_starts_it(self):
        """"do" is _QUESTION's first alternative, which made this match nothing at all."""
        s = self.puck()
        self.assertEqual(s.command_for("do the colony cracking protocol").kind, "protocol_start")

    async def test_asking_where_you_are_is_not_asking_for_the_list(self):
        """"what protocol step am I on" listed all twenty-four titles."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        said = " ".join(await self.say(s, "what protocol step am I on"))
        self.assertIn("Step 1 of 3", said)

    async def test_finish_the_protocol_does_not_stop_it(self):
        """It did exactly the opposite of what was asked, and cleared the screen."""
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        self.assertIsNone(s.command_for("let's finish the protocol"))
        self.assertIsNotNone(s.ctx.protocols.open(s.device_id))

    # ---- on the wrist: the watch has every step and turns the pages itself ----

    def watch(self):
        from puck_server import bodies
        s = self.puck()
        s.body = bodies.Body(kind="watch", model="Pixel Watch 4")
        self.sent = []

        async def send_json(msg):
            self.sent.append(msg)
        s.send_json = send_json
        return s

    def turned(self, step, ago=0, timer_at=0, slug="colony-cracking"):
        return {"type": "protocol", "slug": slug, "step": step, "ago_s": ago, "timer_at": timer_at}

    async def test_the_watch_gets_every_step_once(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        self.assertEqual([x["seconds"] for x in self.screens()[0]["steps"]], [0, 180, 0])
        self.assertEqual(self.screens()[0]["slug"], "colony-cracking")
        await self.say(s, "next")
        self.assertNotIn("steps", self.screens()[-1])
        # edited meanwhile: sent again
        path = self.root / "colony-cracking.md"
        path.write_text(path.read_text(encoding="utf-8").replace("[3 min]", "[4 min]"), encoding="utf-8")
        await self.say(s, "back")
        self.assertEqual(self.screens()[-1]["steps"][1]["seconds"], 240)

    async def test_the_puck_gets_what_it_always_got(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        self.assertEqual(set(self.screens()[0]), {"step", "of", "title", "text"})

    async def test_a_flick_moves_the_protocol_for_the_voice_too(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        await s._protocol_from_watch(self.turned(2))
        self.assertEqual(self.sent[-1], {"type": "protocol", "slug": "colony-cracking", "was": 2, "step": 2})
        self.assertIn("Step 2 of 3", " ".join(await self.say(s, "what step am I on")))
        self.assertTrue((await self.say(s, "next"))[0].startswith("Last step."))

    async def test_a_timer_started_on_the_wrist_is_not_started_twice(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        await s._protocol_from_watch(self.turned(2, timer_at=2))
        self.assertIn("already running", (await self.say(s, "start the timer"))[0])
        self.assertEqual(self.timers(), [])

    async def test_moved_by_voice_since_the_flick_the_voice_wins(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        await self.say(s, "next")
        await s._protocol_from_watch(self.turned(1, ago=600))   # out of reach ten minutes ago
        self.assertEqual(self.sent[-1]["step"], 3)
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 3)

    async def test_a_protocol_stopped_here_goes_from_the_wrist(self):
        s = self.watch()
        await s._protocol_from_watch(self.turned(2))
        self.assertEqual(self.sent[-1], {"type": "protocol", "slug": "", "was": "colony-cracking", "step": 0})

    async def test_nonsense_from_the_wrist_changes_nothing(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        for bad in ({}, self.turned("2"), self.turned(True), self.turned(-1), self.turned(99), self.turned(0),
                    {**self.turned(2), "slug": ["x"]}, {**self.turned(2), "ago_s": None}):
            await s._protocol_from_watch(bad)
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, 1)

    async def test_connecting_the_watch_is_shown_the_open_one_only_if_it_has_another(self):
        s = self.watch()
        await self.say(s, "Run the colony cracking protocol")
        self.calls.clear()
        await s._protocol_on_connecting({"protocol": "colony-cracking", "protocol_step": 1})
        await s._protocol_on_connecting({"protocol": "colony-cracking", "protocol_step": 0})   # it has news: on its way
        await s._protocol_on_connecting({})          # an app that doesn't know protocols
        self.assertEqual(self.screens(), [])
        await s._protocol_on_connecting({"protocol": "", "protocol_step": 0})
        self.assertEqual(self.screens()[-1]["step"], 1)
        await self.say(s, "stop the protocol")
        self.calls.clear()
        await s._protocol_on_connecting({"protocol": "colony-cracking", "protocol_step": 1})
        self.assertEqual(self.screens()[-1]["step"], 0)

    def test_a_long_title_keeps_its_step_number(self):
        names = {protocols.timer_name("Stable Transformation of Lettuce Leaf Disks", k, 32) for k in (1, 2, 12)}
        self.assertEqual(len(names), 3)
        self.assertTrue(all(len(n) <= 32 for n in names))
        self.assertIn("Stable Transformation of step 12", names)   # what the watch calls it (PuckClient.stepLabel)
