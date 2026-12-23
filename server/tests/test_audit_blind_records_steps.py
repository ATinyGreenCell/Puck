"""What the full audit of 2026-12-22 found in what Puck keeps of an open protocol: its step, that step's timer, and
where it was stopped (data/protocol-runs.json). Each fault's test failed on the code of that morning; the ones named
"but ..." hold the fixes back. (test_audit_blind_records has the rest of what is kept.)"""

import unittest
from datetime import datetime, timedelta

import test_protocol_session
from test_realtime import setUpModule, tearDownModule  # noqa: F401

from puck_server import bodies


class AtTheBench(test_protocol_session.Walking):
    """A protocol walked through as in test_protocol_session, with a device that has timers: `on_it`."""
    for _name in [n for n in dir(test_protocol_session.Walking) if n.startswith("test_")]:   # those run there
        locals()[_name] = None
    del _name

    def puck(self):
        s = super().puck()
        self.on_it: list[dict] = []
        self.silent = False   # (it doesn't answer in time)

        async def device_tool(name, arguments, wait_s=None):
            self.calls.append((name, arguments))
            if self.silent and name.startswith("self.timer."):
                return "none", None
            if name == "self.timer.set":
                self.on_it.append({"label": arguments["label"], "remaining_seconds": arguments["seconds"]})
            elif name == "self.timer.cancel":
                gone = [t for t in self.on_it if arguments["all"] or not arguments["label"] or
                        arguments["label"].lower() in t["label"].lower()]
                self.on_it = [t for t in self.on_it if t not in gone]
                return "ok", {"cancelled": gone, "remaining": len(self.on_it)}
            elif name == "self.timer.list":
                return "ok", {"timers": self.on_it}
            return "ok", True
        s.device_tool = device_tool
        return s

    async def at_the_timed_step(self):
        s = self.puck()
        await self.say(s, "Run the colony cracking protocol")
        await self.say(s, "next")
        return s


class AStepsTimer(AtTheBench):
    """"Start the timer": "That timer is already running.", and none was: started once was taken for running."""
    SET = "Timer set for 3 minutes: Colony Cracking step 2."
    OFFER = "Say start when you want the timer: 3 minutes."

    async def test_cancelled_it_can_be_started_again(self):
        s = await self.at_the_timed_step()
        self.assertIn(self.SET, await self.say(s, "start"))
        await self.say(s, "cancel the timer")
        self.assertEqual(self.on_it, [])
        self.assertIn(self.SET, await self.say(s, "start the timer"))
        self.assertEqual(len(self.on_it), 1)

    async def test_rung_and_turned_off_on_the_wrist_it_is_offered_again(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start")
        self.on_it.clear()   # (nobody told the server)
        self.assertIn(self.OFFER, await self.say(s, "repeat"))
        self.assertIn(self.SET, await self.say(s, "start"))

    async def test_but_one_that_runs_is_never_started_twice_nor_offered(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start")
        self.assertEqual(await self.say(s, "start the timer"),
                         ["That timer is already running. Say how long is left to hear it."])
        self.assertNotIn(self.OFFER, await self.say(s, "repeat"))
        self.assertEqual(len(self.timers()), 1)

    async def test_one_that_is_ringing_is_done_not_running(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start")
        self.on_it[0]["ringing"] = True
        self.assertEqual(await self.say(s, "start the timer"),
                         ["The Colony Cracking step 2 timer is done. Say stop to turn it off."])

    async def test_when_the_device_does_not_say_puck_says_that_and_sets_no_second_one(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start")
        self.silent = True
        said = " ".join(await self.say(s, "start the timer"))
        self.assertIn("I can't see whether that timer is already running", said)
        self.assertIn("set a timer for 3 minutes", said, "and how to have one all the same")
        self.assertEqual(len(self.timers()), 1)

    async def test_the_device_is_not_asked_where_no_timer_was_started(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start the timer")
        self.assertNotIn("self.timer.list", [name for name, _ in self.calls])



class WhereItWasStopped(AtTheBench):
    """Stopped at step 2 one day, picked up and finished: from then on every run began at step 2, with "You stopped at
    step 2 last time" and step 1 passed over. And asked for by its name while it was open, a protocol lost its place."""
    RUN = "Run the colony cracking protocol"

    async def test_a_finished_protocol_begins_at_its_first_step(self):
        s = await self.at_the_timed_step()
        await self.say(s, "stop the protocol")
        self.assertIn("You stopped at step 2 last time", " ".join(await self.say(s, self.RUN)))
        await self.say(s, "next")
        self.assertIn("done", " ".join(await self.say(s, "next")))
        again = await self.say(s, self.RUN)
        self.assertNotIn("You stopped", " ".join(again))
        self.assertTrue(again[-1].startswith("Step 1."), again)

    async def test_open_already_it_stays_where_it_is(self):
        s = await self.at_the_timed_step()
        await self.say(s, "start")   # (the step's timer)
        said = await self.say(s, self.RUN)
        self.assertIn("You're at step 2 already, so I'll pick up there. Say step one to start over.", said)
        self.assertTrue(said[-1].startswith("Step 2."), said)
        self.assertEqual((await self.say(s, "start the timer"))[0].split(".")[0], "That timer is already running")
        self.assertTrue((await self.say(s, "step one"))[0].startswith("Step 1."))

    async def test_left_open_for_days_puck_says_since_when(self):
        s = await self.at_the_timed_step()
        s.ctx.protocols._state["open"][s.device_id]["touched"] = (datetime.now() - timedelta(days=6)).isoformat()
        said = await self.say(s, self.RUN)
        self.assertIn("You left it on step 2, 6 days ago, so I'll pick up there. Say step one to start over.", said)
        self.assertTrue((await self.say(s, "next"))[0].startswith("Last step."), "it was just told where it is")

    async def test_left_on_its_last_step_it_starts_over(self):
        """Few say "next" after the last step: next week's run is a new one, whatever it was stopped at before."""
        s = await self.at_the_timed_step()
        await self.say(s, "stop the protocol")
        await self.say(s, self.RUN)
        await self.say(s, "next")
        said = await self.say(s, self.RUN)
        self.assertEqual(said[-2], "You were on its last step, so this is from the start.")
        self.assertTrue(said[-1].startswith("Step 1."), said)

    async def test_but_stopped_again_on_the_way_it_is_picked_up_at_the_later_place(self):
        s = await self.at_the_timed_step()
        await self.say(s, "stop the protocol")
        await self.say(s, self.RUN)
        await self.say(s, "next")
        await self.say(s, "stop the protocol")
        self.assertIn("You stopped at step 3 last time", " ".join(await self.say(s, self.RUN)))

    async def test_but_finishing_one_protocol_forgets_nothing_of_another(self):
        s = await self.at_the_timed_step()
        (self.root / "other.md").write_text("# Other One\n\n## Steps\n\n### Do this\nThis.\n", encoding="utf-8")
        await self.say(s, "Run the other one protocol")
        await self.say(s, "next")
        self.assertIn("You stopped at step 2 last time", " ".join(await self.say(s, self.RUN)))


class EditedByHandMeanwhile(AtTheBench):
    """The files are meant to be edited, also while one is open. The place in it was a number alone: at step 2, with
    step 1 taken out of the file, "next" went to what is step 3 now, and the one between was never said."""
    CUES = ("Spin the cells", "Add buffer P1", "Incubate", "Add buffer N3", "Elute")

    def write(self, *cues: str) -> None:
        text = "# Miniprep\n\n## Steps\n\n" + "".join(f"### {cue}\nAs ever.\n\n" for cue in cues)
        (self.root / "miniprep.md").write_text(text, encoding="utf-8")

    async def at(self, step: int, s=None):
        """Walked to this step, by voice."""
        s = s or self.puck()
        self.write(*self.CUES)
        await self.say(s, "Run the miniprep protocol")
        for _ in range(step - 1):
            await self.say(s, "next")
        self.assertEqual(s.ctx.protocols.open(s.device_id).step, step)
        return s

    async def test_next_is_the_one_after_the_step_they_heard(self):
        spin, p1, incubate, n3, elute = self.CUES
        for now, said in (((p1, incubate, n3, elute), "Step 2. Incubate."),               # the first, done, taken out
                          (("Label the tubes", *self.CUES), "Step 4. Incubate."),         # one put in front
                          ((spin, p1, "Mix it", incubate, n3, elute), "Step 3. Mix it."),   # and right after
                          ((spin, p1, incubate, "Add N3, and spin"), "Step 3. Incubate."),  # what comes later, joined
                          ((spin, p1, n3, elute), "Step 3. Add buffer N3."),              # what came next, taken out
                          (self.CUES, "Step 3. Incubate.")):                              # saved again as it was
            with self.subTest(now):
                s = await self.at(2)
                self.write(*now)
                self.assertEqual((await self.say(s, "next"))[0], said)

    async def test_the_step_they_were_on_changed_what_is_there_is_said_first(self):
        spin, p1, incubate, n3, elute = self.CUES
        for now, there, then in (((spin, incubate, n3, elute), incubate, n3),                         # taken out
                                 ((spin, "Add 300 microliters of P1", incubate, n3, elute),
                                  "Add 300 microliters of P1", incubate),                              # written anew
                                 ((spin, "Add P1", "Mix it", incubate, n3, elute), "Add P1", "Mix it"),   # in two now
                                 ((spin, "Add P1 and incubate", n3, elute), "Add P1 and incubate", n3)):  # in one
            with self.subTest(now):
                s = await self.at(2)
                self.write(*now)
                self.assertEqual(await self.say(s, "next"), [
                    "Miniprep was edited since, and the step you were on isn't there as it was.",
                    f"Step 2. {there}.", "Say next again to move on."])
                self.assertEqual((await self.say(s, "next"))[0], f"Step 3. {then}.")

    async def test_whatever_is_edited_no_step_is_passed_over_unheard(self):
        """Any run of its steps, or none, replaced by up to three new ones, from every place: "next" to the end says all
        that comes after what they had heard."""
        cues = [*self.CUES]
        n = len(cues)
        for place in range(1, n + 1):
            for i, j, put in ((i, j, put) for i in range(n + 1) for j in range(i, n + 1) for put in range(4)):
                new = [f"New {k}" for k in range(put)]
                now = cues[:i] + new + cues[j:]
                if not now:
                    continue
                with self.subTest(place=place, now=now):
                    s = await self.at(place)
                    heard = [*cues[:place]]
                    if put == j - i:   # (as many as there were: each is one of those, in other words)
                        heard += new[:max(0, place - 1 - i)]
                    self.write(*now)
                    for _ in range(12):
                        said = " ".join(await self.say(s, "next"))
                        heard += [cue for cue in now if f". {cue}." in said]
                        if "done" in said:
                            break
                    self.assertIn("done", said)
                    # (what stands before the last step they had heard, of those still there, was put in there since)
                    before = max((k for k, cue in enumerate(now) if cue in cues[:place]), default=-1)
                    self.assertEqual([cue for cue in now[before + 1:] if cue not in heard], [])

    async def test_asked_where_they_are_they_hear_that_too(self):
        s = await self.at(3)
        self.write(*(c for c in self.CUES if c != "Incubate"))
        said = await self.say(s, "what step am I on")
        self.assertIn("was edited since", said[0])
        self.assertIn("Step 3 of 4, Miniprep. Add buffer N3.", said[1])
        self.assertTrue((await self.say(s, "next"))[0].startswith("Last step. Elute"), "and it is told once")

    async def test_picked_up_another_day_it_is_the_same_step(self):
        s = await self.at(4)
        await self.say(s, "stop the protocol")
        self.write(*self.CUES[1:])
        said = await self.say(s, "Run the miniprep protocol")
        self.assertIn("You stopped at step 3 last time, so I'll pick up there. Say step one to start over.", said)
        self.assertEqual(said[-1], "Step 3. Add buffer N3.")
        await self.say(s, "stop the protocol")
        self.write("Spin the cells", "Add buffer P1", "Elute")
        said = await self.say(s, "Run the miniprep protocol")
        self.assertIn("isn't there as it was", " ".join(said))
        self.assertEqual(said[-1], "Last step. Elute.")

    async def test_a_file_that_got_shorter_than_where_it_was_stopped_can_still_be_run(self):
        s = await self.at(4)
        await self.say(s, "stop the protocol")
        self.write("Spin the cells", "Add buffer P1")
        self.assertEqual((await self.say(s, "Run the miniprep protocol"))[-1], "Last step. Add buffer P1.")

    def on_the_wrist(self):
        s = self.puck()
        s.body = bodies.Body(kind="watch", model="Pixel Watch 4")
        self.sent = []

        async def send_json(msg):
            self.sent.append(msg)
        s.send_json = send_json
        return s

    async def test_a_step_turned_on_the_wrist_is_one_of_those_it_shows(self):
        """It has the steps as they were sent, and says a number of those: turned out of reach, the file edited
        meanwhile."""
        s = await self.at(1, self.on_the_wrist())
        self.write(*self.CUES[1:])
        s._steps_sent = None   # (another conversation)
        await s._protocol_on_connecting({"protocol": "miniprep", "protocol_step": 0})   # (it has news, on its way)
        await s._protocol_from_watch({"type": "protocol", "slug": "miniprep", "step": 3, "ago_s": 0, "timer_at": 0})
        self.assertEqual([x["cue"] for x in self.screens()[-1]["steps"]], [*self.CUES[1:]], "it gets them as they are")
        self.assertEqual((self.screens()[-1]["step"], self.screens()[-1]["text"]), (2, "Incubate"))
        self.assertEqual((await self.say(s, "next"))[0], "Step 3. Add buffer N3.")

    async def test_connecting_the_wrist_gets_the_steps_as_they_are_now(self):
        s = await self.at(3, self.on_the_wrist())
        self.write("Spin the cells", "Add buffer P1", "Add buffer N3", "Elute")
        s._steps_sent = None
        self.calls.clear()
        await s._protocol_on_connecting({"protocol": "miniprep", "protocol_step": 3})
        self.assertEqual(len(self.screens()[-1]["steps"]), 4)
        self.assertIn("isn't there as it was", (await self.say(s, "next"))[0], "shown, but not yet said")

    async def test_but_a_place_kept_by_an_older_puck_goes_by_its_number(self):
        s = await self.at(3)
        run = s.ctx.protocols._state["open"][s.device_id]
        del run["marks"], run["lost"]
        self.assertEqual((await self.say(s, "next"))[0], "Step 4. Add buffer N3.")
        await self.say(s, "stop the protocol")
        s.ctx.protocols._state["last"][s.device_id] = {"miniprep": 3}
        self.assertEqual((await self.say(s, "Run the miniprep protocol"))[-1], "Step 3. Incubate.")

    async def test_and_none_of_its_words_are_kept_beside_the_place(self):
        """What was said is looked for in every file after a deletion, and a step is said out loud."""
        s = await self.at(3)
        await self.say(s, "stop the protocol")
        await self.say(s, "Run the miniprep protocol")
        kept = (self.root / "runs.json").read_text(encoding="utf-8")
        self.assertIn('"miniprep"', kept)
        for cue in self.CUES:
            self.assertNotIn(cue, kept)


if __name__ == "__main__":
    unittest.main()
