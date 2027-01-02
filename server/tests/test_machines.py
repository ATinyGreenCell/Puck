"""Your machines (machines/): enrolled by you, read through the interface each already has, acted on only where you
said so, and never reached at all when none is enrolled.

What these hold:
- only enrolled names are listened for, and nothing of Puck's own commands is taken by a machine;
- a secret is kept readable by Puck's user only, and never said;
- each instrument is read the way it speaks (an OT-2's API, PrusaLink behind HTTP Digest, an Elegoo's SDCP over a
  websocket, reShape's cloud with a bearer key), and a machine in trouble costs one sentence;
- an act needs the act scope, is said before it is done, and "stand down" stops every act;
- the agent on a computer answers its named action and refuses anything else, writing down only how long that was.
"""

import asyncio
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from puck_server import claims, commands, homenet, machines
from puck_server.machines import Machine, Reading, computers, freeze, instruments, stop_words

import quick

AGENT = Path(machines.__file__).with_name("agent.py")


class Folder(unittest.TestCase):
    """A machines file of its own for each test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="puck-machines-")
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict("os.environ", {"PUCK_MACHINES": str(Path(self.tmp.name) / "machines.json")})
        patch.start()
        self.addCleanup(patch.stop)
        machines._STARTED.clear()   # (the prints another test has started a moment ago)
        fresh = mock.patch.object(freeze, "FREEZER", freeze.Freezer())   # (what one test froze isn't frozen in the next)
        fresh.start()
        self.addCleanup(fresh.stop)

    def enrol(self, **kw) -> Machine:
        m = Machine(**{"id": "jacques", "called": "Jacques", "kind": "opentrons", "address": "192.0.2.5",
                       "scopes": ("read", "act"), "aliases": ("the OT-2", "the robot"), **kw})
        machines.save(m)
        return m


class Records(Folder):
    def test_kept_found_by_any_name_and_forgotten_with_its_secrets(self):
        self.enrol()
        machines.set_secret("jacques", {"password": "s3cret"})
        self.assertEqual(machines.find("the OT-2").id, "jacques")
        self.assertEqual(machines.find("Jacques").id, "jacques")
        self.assertEqual(stat.S_IMODE(machines.keys_file().stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(machines.machines_file().stat().st_mode), 0o600)
        self.assertNotIn("s3cret", machines.machines_file().read_text())
        self.assertTrue(machines.remove("jacques"))
        self.assertEqual((machines.read(), machines.secret("jacques")), ([], {}))

    def test_a_record_it_can_t_reach_is_left_out(self):
        machines.machines_file().write_text(json.dumps({"x": {"called": "X", "kind": "teleporter"},
                                                        "Bad Id": {"called": "Y", "kind": "box"}}))
        with self.assertLogs("puck_server.machines", "ERROR"):
            self.assertEqual(machines.read(), [])


class Saying(Folder):
    def test_nothing_is_taken_when_none_is_enrolled(self):
        for said in ("How's Jacques?", "Pause the print.", "How's the print going?", "Turn on Jacques' lights."):
            self.assertNotIn(getattr(commands.parse(said), "kind", ""), ("machine_status", "machine_act"), said)
        self.assertEqual(commands.parse("How are my machines?").kind, "machine_all")
        self.assertEqual(commands.parse("Stand down.").kind, "stand_down")

    def test_the_ways_a_machine_is_asked_about_and_acted_on(self):
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=("the MK4",))
        cases = {"How's Jacques doing?": ("machine_status", "jacques"), "Is the OT-2 running?": ("machine_status", "jacques"),
                 "What's the Prusa printing?": ("machine_status", "prusa"),
                 "How long left on the MK4?": ("machine_status", "prusa"),
                 "Turn on Jacques' lights.": ("machine_act", "jacques"), "Pause the Prusa.": ("machine_act", "prusa"),
                 "Pause the print.": ("machine_act", ""), "How's the print going?": ("machine_all", ""),
                 "How are my printers?": ("machine_all", "")}
        for said, (kind, which) in cases.items():
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, cmd.label.lower()), (kind, which), said)
        for said, kind in {"Pause the timer.": "timer_extend", "Turn on the flashlight.": "flashlight",
                           "Set a timer for 5 minutes.": "timer_set"}.items():
            self.assertEqual(commands.parse(said).kind, kind, said)


    def test_the_puck_net_is_all_the_sticks(self):
        """What their owner calls them, 2026-12-23."""
        for said in ("How's the Puck net?", "Hey Puck, how's the Puck net doing?", "How is my puck-net?", "Check the PuckNet.",
                     "What's on the Puck net?", "Which sticks are on the Puck net right now?", "Is the Puck network okay?",
                     "Status of the Puck net.", "Who's on the Puck net?", "What machines are connected to the puck net?",
                     "Is anything wrong with the Puck net?", "Which sticks are connected?", "How are the Puck sticks?"):
            with self.subTest(said=said):
                self.assertEqual(commands.parse(said), commands.Command("machine_all", text="puck net"))
        self.assertEqual(commands.parse("What is the Puck net?"), commands.Command("machine_all", text="what the puck net is"))
        for said in ("How's the net?", "What's on the net?", "How do neural nets work?", "Is the network okay?",
                     "What is a mist net?", "Which sticks are best for grafting?"):
            with self.subTest(said=said):
                self.assertNotIn("puck net", getattr(commands.parse(said), "text", None) or "")

    def test_its_lights_and_a_pause_in_the_other_common_words(self):
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=())
        for said, (which, act) in {"Turn off the lights on Jacques.": ("jacques", "lights_off"),
                                   "Turn the lights on Jacques off.": ("jacques", "lights_off"),
                                   "Switch on the deck lights in the OT-2.": ("jacques", "lights_on"),
                                   "Pause printing on the Prusa.": ("prusa", "pause"),
                                   "Pause the job on the Prusa.": ("prusa", "pause")}.items():
            cmd = commands.parse(said)
            self.assertEqual((cmd.kind, machines.find(cmd.label).id, cmd.text), ("machine_act", which, act), said)

    def test_something_puck_has_no_way_to_do_on_a_machine_is_known_as_that(self):
        """ "Home Jacques Axes." (live, 2026-12-21) went to the model: "I can't control Jacques from here", when Puck
        can switch its lights. (The last one is an act Puck has, in words it doesn't know: not "I can't".)"""
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=())
        self.enrol(id="incubator", called="the incubator", kind="reshape", aliases=())
        self.enrol(id="nanodrop", called="the NanoDrop", kind="nanodrop", aliases=())
        for said, which in {"Home Jacques Axes.": "jacques", "Can you home the robot, please?": "jacques",
                            "Start the PCR protocol on Jacques.": "jacques",
                            "Heat the Prusa's bed to 60.": "prusa", "Set the incubator to 37 degrees.": "incubator",
                            "Set the temperature to 30 in the incubator.": "incubator"}.items():
            with self.subTest(said=said):
                self.assertIsNone(commands.parse(said))
                self.assertEqual(machines.cannot(said), commands.Command("machine_can", label=which, text="asked"))
        # (It can't do that either, but it can have it stand meanwhile, and says where the power is: stop_words, "off")
        self.assertEqual(commands.parse("turn off the prusa"), commands.Command("machine_freeze", label="prusa", text="off"))
        for said in ("How do I home Jacques?", "Don't home Jacques.", "Why can't you home Jacques?", "Home the axes.",
                     "Cool the Prusa is done.", "Cool, the Prusa is done.", "Put the plate in the incubator.",
                     "Run me through calibrating the pipette on Jacques.", "Open the paper on the OT-2.",
                     "Start with the samples in the incubator.", "Stop calling it the robot.", "Tell me about Jacques.",
                     "Continue the story of the robot.", "Run a blank on the NanoDrop."):
            with self.subTest(said=said):
                self.assertIsNone(machines.cannot(said))

    def test_no_sentence_takes_long_to_be_seen_not_to_be_one(self):
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=())
        for said in ("start " + "on the " * 21 + "jacque", "home " + "in jacques " * 13 + "is", "run" + " a" * 70,
                     "turn on the lights on " * 6 + "x", "set " + "1" * 60 + " on jacques" + " on" * 9 + " is"):
            with quick.at_most(0.5, said[:30]):
                self.assertIsNone(machines.cannot(said))
                commands.parse(said)


class AskedLive(Folder, quick.Case):
    async def test_what_is_on_the_puck_net(self):
        from puck_server.machines import sticks

        async def said(words="What's on the Puck net?"):
            return [x async for x in machines.speak(commands.parse(words))]
        nd = {"dev": "2457:1002", "product": "NanoDrop Device"}
        there = [{"stick": "bench", "devices": [nd], "wire": None}]
        with mock.patch.object(sticks, "status", lambda: there):
            self.assertEqual(await said(), ["There's no stick on the Puck net yet."])
            sticks.set_stick_key("bench", "7c" * 32)
            self.enrol(id="nanodrop", called="the NanoDrop", kind="nanodrop", address="stick:bench", aliases=(),
                       extra={"usb": "2457:1002"})
            self.assertEqual(await said(), ["The bench stick has the NanoDrop on it."])
            what = await said("What's the Puck net?")
            self.assertEqual((len(what), what[1]), (2, "The bench stick has the NanoDrop on it."))
            self.assertIn("The Puck net is my sticks", what[0])
            sticks.set_stick_key("attic", "8d" * 32)
            sticks.set_stick_key("shelf", "9e" * 32)
            there.append({"stick": "shelf", "devices": [], "wire": None})
            self.assertEqual(await said(), ["The Puck net has 3 sticks, and 1 of them is away.",
                                            "The bench stick has the NanoDrop on it.",
                                            "The shelf stick is connected, with nothing plugged into it.",
                                            "The attic stick isn't connected."])
            for n in range(9):
                sticks.set_stick_key(f"z{n}", "9e" * 32)
            many = await said()
            self.assertEqual((len(many), many[0], many[-1]), (9, "The Puck net has 12 sticks, and 10 of them are away.",
                                                              "And 5 more."))

    async def test_a_list_it_can_t_read_isn_t_an_empty_one(self):
        for kind, none in (("machine_all", "none is enrolled"), ("machine_can", "None of your machines is enrolled")):
            for wrong in ("", '{"jacques" {}}'):
                machines.machines_file().unlink(missing_ok=True)
                if wrong:
                    machines.machines_file().write_text(wrong)
                said = [x async for x in machines.speak(commands.Command(kind, text="machines"))]
                self.assertIn("I can't read the list of your machines" if wrong else none, said[0])

    """Asked on the watch (2026-12-21), and answered by the model with "I can't see Jacques from here", or "No, I
    don't have control of your Opentrons"."""

    def setUp(self):
        super().setUp()
        self.enrol()   # Jacques, the OT-2
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address="192.0.2.6", aliases=("the MK4",))
        self.enrol(id="branzino", called="Branzino", kind="elegoo", address="192.0.2.7", scopes=("read",),
                   aliases=("the resin printer",))

    def test_a_dropped_apostrophe_still_reaches_the_machine(self):
        # 2026-12-30, live from the dashboard chat: "Hows the pcr machine" fell through the matcher to the
        # no-reasoning model, which then searched online. The matcher took "how's" and "how is" but not the
        # apostrophe-less "hows" -- one missing '?' in the regex. Every way of asking must reach the same place.
        self.enrol(id="simpliamp", called="the SimpliAmp", kind="simpliamp", address="192.0.2.9", aliases=())
        cases = {
            "Hows the pcr machine": ("machine_status", "simpliamp"),        # the exact message that failed
            "How's the pcr machine?": ("machine_status", "simpliamp"),
            "How is the pcr machine?": ("machine_status", "simpliamp"),
            "Hows the thermal cycler": ("machine_status", "simpliamp"),
            "Whats the cycler doing": ("machine_status", "simpliamp"),
            "What's the cycler doing?": ("machine_status", "simpliamp"),
            "Hows Jacques doing": ("machine_status", "jacques"),
            "Whats the Prusa printing": ("machine_status", "prusa"),
        }
        for said, (kind, which) in cases.items():
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertIsNotNone(cmd, f"{said!r} fell through the matcher")
                self.assertEqual((cmd.kind, cmd.label.lower()), (kind, which), said)

    def test_the_status_on_a_machine(self):
        for said, which in [("What's the status on Jacques?", "jacques"), ("What's the status on the Prusa printer?", "prusa"),
                            ("Status of the resin printer.", "branzino"), ("What's going on with Jacques?", "jacques"),
                            ("How's the Prusa looking?", "prusa")]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd.kind, cmd.label.lower()), ("machine_status", which))

    def test_how_long_it_still_takes(self):
        """Asked with "left" it was a timer's question ("No timers running.", of a printer at work), and in other words the model's (2027-01-01)."""
        for said, which in (("when is the branzino done", "branzino"), ("When's Jacques finished?", "jacques"), ("when will the Prusa be free", "prusa"), ("When will Jacques be done with it?", "jacques"),
                            ("when does the Prusa finish", "prusa"), ("is the branzino nearly done", "branzino"), ("Is the Prusa almost there?", "prusa"), ("how much longer does the branzino need", "branzino"),
                            ("how much longer on the branzino", "branzino"), ("how long will the branzino take", "branzino"), ("how much time does jacques need still", "jacques"), ("how long does the Prusa still need", "prusa"),
                            ("how long until the print on the branzino is done", "branzino"), ("is the print on the Prusa done", "prusa"), ("how long is left on the print on the Prusa", "prusa"), ("when is the run on Jacques over", "jacques")):
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd and cmd.kind, cmd and cmd.label.lower()), ("machine_status", which))
        for said in ("how long does Jacques take", "how long does the Prusa take for a benchy", "how long will Jacques take to fill a plate", "when is the Prusa done in the other lab", "when is Jacques coming back",
                     "how much longer is the Prusa than the Branzino", "how much does the print on the Prusa cost", "is the Prusa about to be sold", "when the Prusa is done remind me to take it off", "how long will the resin take"):
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertNotEqual(cmd and cmd.kind, "machine_status")
        # (and with a name for what is running: the timer of that name)
        self.assertEqual(commands.parse("How long has the Branzino got left?").kind, "timer_query")
        self.assertEqual(machines.time_left_on("How long has the Branzino got left?", []), commands.Command("machine_status", label="branzino"))
        self.assertIsNone(machines.time_left_on("How long has the Branzino got left?", ["branzino wash"]))

    def test_a_name_heard_wrong_in_a_status_question(self):
        cmd, _ = machines.sounds_like("What's the status on Bronzino?")
        self.assertEqual((cmd.kind, cmd.label), ("machine_status", "branzino"))

    def test_what_puck_can_do_with_one_by_its_kind_too(self):
        for said, which in [("Do you have control of my OpenTrons?", "jacques"), ("Can you control the OT-2?", "jacques"),
                            ("What can you do with the Prusa?", "prusa"), ("Are you connected to the resin printer?", "branzino")]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd.kind, cmd.label.lower()), ("machine_can", which))
        self.assertEqual(commands.parse("What machines do you have?").kind, "machine_can")
        # "What can we do with the new nanodrop driver?" was looked up online (2026-12-31 22:36)
        for said, which in [("What can we do with the new Prusa driver?", "prusa"), ("No, I mean the driver we wrote for the Prusa", "prusa"),
                            ("What can I do with Jacques now?", "jacques"), ("What does our OT-2 integration do?", "jacques"),
                            ("What's the resin printer driver good for?", "branzino"), ("Tell me about the code you wrote for Jacques", "jacques"),
                            ("What does our Prusa software do?", "prusa"), ("Remind me what the driver we wrote for the Prusa lets me do", "prusa"),
                            ("Tell me what you can do with the resin printer", "branzino")]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd.kind, cmd.label.lower()), ("machine_can", which))
        for said in ("What does the Prusa software do?", "Where do I get the Prusa driver?", "What can we do about the Prusa?",
                     "Is there a Windows driver for the Prusa?", "How do I update the Prusa driver?", "What can I do with the gel?",
                     "What can we do with the box?", "Which stepper driver is in the Prusa?", "What's the Prusa good for?"):
            with self.subTest(said):
                self.assertNotEqual(getattr(commands.parse(said), "kind", None), "machine_can")
        self.assertNotEqual(getattr(commands.parse("Do you have control of the experiment?"), "kind", None), "machine_can")

    def test_the_names_the_scientist_uses(self):
        # (each machine by its own name or by what it is: the resin printer; the open trons or the OT2; the Prusa
        # printer or the filament printer)
        for said, which in [("How's the resin printer doing?", "branzino"), ("What's the status on the open trons?", "jacques"),
                            ("Is the OT2 running?", "jacques"), ("How's the OT two doing?", "jacques"),
                            ("What's the status on the Prusa printer?", "prusa"), ("How's the filament printer doing?", "prusa")]:
            with self.subTest(said):
                cmd = commands.parse(said)
                self.assertEqual((cmd.kind, cmd.label.lower()), ("machine_status", which))

    def test_a_kind_is_a_name_only_for_the_one_of_it(self):
        self.enrol(id="gus", called="Gus", kind="opentrons", address="192.0.2.8", aliases=())
        self.assertNotEqual(getattr(commands.parse("Do you have control of my OpenTrons?"), "kind", None), "machine_can",
                            "two of them: which one isn't guessed")

    async def test_said_as_it_is(self):
        said = [line async for line in machines.speak(commands.parse("Do you have control of my OpenTrons?"))]
        self.assertEqual(said, ["Jacques is your OT-2: I can check how it is and what it ran last, and stop a run or switch its "
                                "deck lights. I don't start runs on it."])
        said = [line async for line in machines.speak(commands.parse("What can you do with the resin printer?"))]
        self.assertEqual(said, ["Branzino is your resin printer: I can check how it is and how far along a print is. "
                                "I don't start prints."], "read only: no pause")
        said = [line async for line in machines.speak(commands.parse("What machines do you have?"))]
        self.assertEqual(len(said), 3)
        # (the NanoDrop: "is your NanoDrop" twice over, and half of what it can do was left out, 2026-12-31)
        self.enrol(id="nano", called="the NanoDrop", kind="nanodrop", address="192.0.2.9", aliases=(), scopes=("read", "act"))
        said = [line async for line in machines.speak(commands.parse("What can we do with the new nanodrop driver?"))]
        self.assertEqual(len(said), 2)
        self.assertTrue(said[0].startswith("With the NanoDrop I can check that it's plugged in"), said[0])
        self.assertIn("whether it's clean", said[0])
        self.assertIn("Protein, cells and whole spectra are on its tab", said[1])
        for words in re.findall('"(.+?)"', said[1]):
            self.assertEqual(getattr(commands.parse(words), "kind", None), "machine_act", f"it tells them to say {words!r}")
        self.assertEqual(len([line async for line in machines.speak(commands.parse("What machines do you have?"))]), 4, "no more than a line each")
        machines.stand_down(True)
        said = [line async for line in machines.speak(commands.parse("Can you control the OT-2?"))]
        self.assertIn("standing down", said[-1])


class FakeAdapter:
    ACTS = {"pause", "lights_on", "lights_off"}

    def __init__(self, busy=False, ok=True):
        self.busy, self.ok, self.did = busy, ok, []

    async def status(self, m, secret):
        self.asked = getattr(self, "asked", 0) + 1
        return Reading([f"{m.said} is {'printing' if self.busy else 'idle'}."], ok=self.ok, busy=self.busy,
                       printing=self.busy)

    async def act(self, m, secret, action):
        self.did.append((m.id, action))
        return Reading(["Paused."])


class Speaking(Folder, quick.Case):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(machines, "ACT_GRACE_S", 0.0)
        patch.start()
        self.addCleanup(patch.stop)

    async def said(self, text: str, adapters: dict) -> list[str]:
        cmd = commands.parse(text)
        with mock.patch.object(machines, "_adapter", lambda kind: adapters[kind]):
            return [line async for line in machines.speak(cmd)]

    async def test_an_act_is_said_before_it_is_done(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        fake = FakeAdapter(busy=True)
        self.assertEqual(await self.said("Pause the Prusa.", {"prusalink": fake}),
                         ["Pausing the print on the Prusa.", "Paused."])
        self.assertEqual(fake.did, [("prusa", "pause")])

    async def test_no_act_without_the_scope_or_while_standing_down(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", scopes=("read",))
        fake = FakeAdapter(busy=True)
        self.assertIn("may only look at", " ".join(await self.said("Pause the Prusa.", {"prusalink": fake})))
        machines.save(Machine(id="prusa", called="the Prusa", kind="prusalink", address="192.0.2.6",
                              scopes=("read", "act")))
        await self.said("Stand down.", {})
        self.assertIn("standing down", " ".join(await self.said("Pause the Prusa.", {"prusalink": fake})))
        self.assertEqual(fake.did, [])
        await self.said("Stand up.", {})
        await self.said("Pause the Prusa.", {"prusalink": fake})
        self.assertEqual(fake.did, [("prusa", "pause")])

    async def test_pause_the_print_finds_the_one_printing_or_asks(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        self.enrol(id="branzino", called="Branzino", kind="elegoo")
        busy, idle = FakeAdapter(busy=True), FakeAdapter()
        out = await self.said("Pause the print.", {"prusalink": idle, "elegoo": busy})
        self.assertEqual(out, ["Pausing the print on Branzino.", "Paused."])
        out = await self.said("Pause the print.", {"prusalink": busy, "elegoo": busy})
        self.assertIn("which one", out[0])
        out = await self.said("Pause the print.", {"prusalink": idle, "elegoo": idle})
        self.assertEqual(out, ["Nothing is printing, so there's nothing to pause."])

    async def test_how_warm_a_part_of_a_machine_is(self):
        """"Whats the lid temperature", typed, was looked up online (2026-12-31). Only one machine here has a lid."""
        about = lambda said: (cmd := commands.parse(said)) and cmd.kind == "machine_status" and (cmd.label.lower(), cmd.text)   # noqa: E731
        self.enrol()
        self.assertFalse(about("How hot is the lid right now?"), "none of them has one")
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        self.enrol(id="cycler", called="the SimpliAmp", kind="simpliamp")
        for its, *said in ((("cycler", "lid"), "How hot is the lid right now?", "whats the lid temperature", "What's the SimpliAmp's lid at?",
                            "is the heated lid up to temperature yet", "what temperature's the lid", "how hot is the cycler's lid"),
                           (("cycler", "block"), "what temp is the block sitting at", "Is the block still cold?", "Has the block cooled down yet?",
                            "How's the block?", "what is the temperature of the block", "how hot is the pcr block"),
                           (("prusa", "bed"), "How warm is the bed on the Prusa?", "is the bed still hot", "what's the temperature of the bed"),
                           (("prusa", "nozzle"), "temp of the nozzle", "Is the nozzle hot?")):
            for one in said:
                self.assertEqual(about(one), its, one)
        for said in ("how hot should the lid be", "what temp should the block be at for Q5", "is the lid closed", "is the heat block hot", "why is the lid heated",
                     "how hot is the nozzle supposed to be for PETG", "is the ice block cold", "take the lid off", "how hot is the water bath",
                     "put the tubes on the block", "how's the bed of tomatoes"):
            self.assertFalse(about(said), said)

        class Warm(FakeAdapter):
            async def status(self, m, secret):
                return machines.Reading(["It is idle, the block at 38 degrees."], parts={"lid": "Its lid is at 104 degrees."})
        self.assertEqual(await self.said("How hot is the lid?", {"simpliamp": Warm()}), ["Its lid is at 104 degrees."])
        self.assertEqual(await self.said("How hot is the block?", {"simpliamp": Warm()}), ["It is idle, the block at 38 degrees."])
        self.enrol(id="other", called="the old one", kind="simpliamp")   # (two of them have one: then it takes a name)
        self.assertEqual((about("How hot is the lid?"), about("How hot is the SimpliAmp's lid?")), (None, ("cycler", "lid")))

    async def test_how_one_is_right_now_in_words_no_command_took(self):
        """What the model would ask the web for (2026-12-31). PCR is a technique as well as a machine."""
        for mid, called, kind in (("jacques", "Jacques", "opentrons"), ("prusa", "the Prusa", "prusalink"), ("resin", "Branzino", "elegoo"),
                                  ("cycler", "the SimpliAmp", "simpliamp"), ("labpc", "labpc", "computer")):
            self.enrol(id=mid, called=called, kind=kind, aliases=())
        for said, its in (("pcr thing free?", "the SimpliAmp"), ("is my pcr done yet", "the SimpliAmp"), ("what cycle is the simpliamp up to", "the SimpliAmp"),
                          ("is the pcr thing still going or has it finished its cycling", "the SimpliAmp"), ("Robot still pipetting??", "Jacques"),
                          ("jacques done moving those plates yet or what", "Jacques"), ("labpc wont let me ssh in, is it down", "labpc"), ("branzino eta", "Branzino"),
                          ("branzino?? hows it lookin", "Branzino"), ("how's the prusa coming along", "the Prusa"), ("prusa stuck again?", "the Prusa"), ("is the prusa still on", "the Prusa")):
            self.assertEqual(machines.how_one_is(said), its, said)
        for said in ("put branzino on hold a sec, need to top up resin", "is PCR still the best way to genotype these", "is running a PCR at 60 degrees ok",
                     "Can PCR products be left in the cycler overnight?", "smear instead of a band after pcr, what usually causes that", "how do i know when a pcr is done",
                     "do i close the lid on the thermocycler before I press start", "is my pcr mix still good after two days in the fridge", "PCR running for 35 cycles or 40, which is better",
                     "why is the prusa not printing", "what bed temp for PETG on the prusa", "tell me when the prusa is done", "note that the pcr is done", "is the prusa good for PETG",
                     "how is the SimpliAmp different from the ProFlex", "are jacques and the prusa done", "is the gel done"):
            self.assertEqual(machines.how_one_is(said), "", said)
        for said in ("Is the PCR box free?", "How's the labpc box?", "is the pcr thing done"):
            self.assertEqual(commands.parse(said).kind, "machine_status", said)

    async def test_how_are_my_machines_is_one_line_each_and_trouble_is_one_sentence(self):
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")

        class Broken:
            ACTS = set()

            async def status(self, m, secret):
                raise OSError("no route to host")
        with self.assertLogs("puck_server.machines", "WARNING"):
            out = await self.said("How are my machines?", {"opentrons": FakeAdapter(), "prusalink": Broken()})
        self.assertEqual(out, ["Jacques is idle.", "I couldn't reach the Prusa just now."])
        self.assertEqual(await self.said("How's the print going?", {"opentrons": FakeAdapter(), "prusalink":
                                                                    FakeAdapter()}), ["Nothing is printing right now."])


class WhatTheReviewFound(Speaking):
    """The review of the machines, 2026-12-20: each case it found, kept found."""

    async def test_a_printer_that_can_t_be_read_is_never_said_to_be_idle(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        down = FakeAdapter(ok=False)
        out = await self.said("Pause the print.", {"prusalink": down})
        self.assertIn("couldn't reach the Prusa", out[0])
        out = await self.said("How's the print going?", {"prusalink": down})
        self.assertIn("can't say whether anything is printing", out[0])

    async def test_how_s_the_print_going_asks_only_the_printers(self):
        self.enrol()
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        robot, printer = FakeAdapter(), FakeAdapter(busy=True)
        await self.said("How's the print going?", {"opentrons": robot, "prusalink": printer})
        self.assertEqual((getattr(robot, "asked", 0), printer.asked), (0, 1))

    async def test_what_is_wrong_is_said_even_in_the_one_line_a_machine_gets(self):
        self.enrol()

        class Troubled(FakeAdapter):
            async def status(self, m, secret):
                return Reading(["Jacques is idle.", "Its deck lights are off."],
                               trouble="Jacques's own health check is failing right now.")
        out = await self.said("How are my machines?", {"opentrons": Troubled()})
        self.assertEqual(out, ["Jacques is idle. Jacques's own health check is failing right now."])

    async def test_an_act_waits_a_moment_after_saying_so_and_stop_cancels_it(self):
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        fake = FakeAdapter(busy=True)
        with mock.patch.object(machines, "ACT_GRACE_S", 5.0), \
                mock.patch.object(machines, "_adapter", lambda kind: fake):
            gen = machines.speak(commands.parse("Pause the Prusa."))
            self.assertEqual(await gen.__anext__(), "Pausing the print on the Prusa.")
            task = asyncio.ensure_future(gen.__anext__())
            await asyncio.sleep(0.2)
            task.cancel()   # ("stop", said while it is being announced)
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(fake.did, [])

    def test_names_are_never_taken_bare_and_timers_keep_their_questions(self):
        self.enrol(id="incubator", called="the incubator", kind="reshape")
        self.enrol(id="kernel", called="kernel", kind="computer", address="someone@kernel", aliases=())
        self.enrol(id="prusa", called="the Prusa", kind="prusalink")
        for said, kind in {"How long left on the incubator?": "timer_query", "How long left on the print?": "timer_query",
                           "How long left on the Prusa?": "machine_status"}.items():
            self.assertEqual(getattr(commands.parse(said), "kind", None), kind, said)
        self.assertNotEqual(getattr(commands.parse("What is kernel?"), "kind", None), "machine_status")
        for said in ("What are the instruments?", "Check the computers.", "How are the printers?"):
            self.assertNotEqual(getattr(commands.parse(said), "kind", None), "machine_all", said)

    def test_the_ssh_call_brings_none_of_the_user_s_own_settings(self):
        m = Machine(id="labpc", called="labpc", kind="computer", address="someone@labpc")
        args = computers.COMPUTER.ssh_args(m, "status")
        self.assertEqual(args[1:3], ["-F", "/dev/null"])
        self.assertEqual(args[-3:], ["--", "someone@labpc", "status"])
        self.assertIn("ControlMaster=no", args)


class HeardWrong(Folder, quick.Case):
    """A machine's name heard wrong: "Jacques" is written "Jack" by the recognizer on the box (2026-12-20), and the
    model, asked how "Jack" was, answered with another machine's numbers."""

    def setUp(self):
        super().setUp()
        self.enrol()   # Jacques, also "the OT-2" and "the robot"
        self.enrol(id="branzino", called="Branzino", kind="elegoo", aliases=("the resin printer",))
        self.enrol(id="zintavio", called="zintavio", kind="computer", address="someone@zintavio", scopes=("read",),
                   aliases=())

    def test_how_names_sound(self):
        same = [("Jacques", "Jack"), ("Jacques", "Jock"), ("Branzino", "Bronzino"), ("zintavio", "zin tavio"),
                ("Prusa", "Brusa")]
        for a, b in same:
            self.assertEqual(machines.sounds(a), machines.sounds(b), (a, b))
        for a, b in [("Jacques", "Robin"), ("Prusa", "pressure"), ("Jacques", "Mitch")]:
            self.assertNotEqual(machines.sounds(a), machines.sounds(b), (a, b))

    def test_a_question_is_matched_and_an_act_is_only_offered(self):
        cmd, offer = machines.sounds_like("How's Jacq doing?")
        self.assertEqual((cmd.kind, cmd.label), ("machine_status", "jacques"))
        cmd, offer = machines.sounds_like("Turn on Jacq's lights.")
        self.assertEqual((cmd.kind, cmd.label, cmd.text, offer),
                         ("machine_act", "jacques", "lights_on", "turn on Jacques's lights"))
        self.assertEqual(machines.sounds_like("Is Bronzino printing?")[0].label, "branzino")
        self.assertEqual(machines.sounds_like("How is zin tavio?")[0].label, "zintavio")
        self.assertEqual(machines.sounds_like("How is zinta-vio doing?")[0].label, "zintavio")
        self.assertIsNone(machines.sounds_like("How is the cent of ya?"))   # (words it knows: taken at their word)
        self.assertIsNone(machines.sounds_like("How is the cent of via?"))

    def test_nothing_is_guessed_for_a_name_that_doesn_t_sound_like_one(self):
        for said in ("How's Robin doing?", "How is the weather?", "How are you?", "Is the rabbit running?",
                     "How's the rowboat doing?", "How's day 2 going?"):
            self.assertIsNone(machines.sounds_like(said), said)

    def test_an_ordinary_word_is_what_was_said_whatever_it_sounds_like(self):
        """Lab talk that sounds like a machine's name: "strain" like the Saturn, "mix" like the MK4S, "algae" like
        the Elegoo, "press" like the Prusa, "bugs" like the box's id. And a machine named with an ordinary word
        ("kernel") is found by its name only: a recognizer gets those right."""
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=("the MK4", "the MK4S", "the 3D printer"))
        machines.save(Machine(id="branzino", called="Branzino", kind="elegoo", address="192.0.2.7", scopes=("read",),
                              aliases=("the resin printer", "the Elegoo", "the Saturn")))
        self.enrol(id="box", called="the box", kind="box", address="", scopes=("read",), aliases=())
        self.enrol(id="kernel", called="kernel", kind="computer", address="someone@kernel", scopes=("read",),
                   aliases=())
        for said in ("How's the strain doing?", "How's the mix going?", "How are the algae doing?",
                     "Is the press free?", "How are the bugs doing?", "How are bugs doing?", "How's a strain doing?",
                     "How's kernal doing?", "How's the colonel doing?",
                     "Is the jug done?", "How's the joke going?", "How's the habit going?", "Is the stern up?",
                     "How's the plasmid prep going?", "Check on the aliquots.", "Is the oligo done?",
                     "How's the oligo order going?", "Is the miniprep done?", "How's the pipette?"):
            self.assertIsNone(machines.sounds_like(said), said)
        self.assertIsNone(machines.sounds_like("How's the Prussia doing?"))   # (a place a recognizer knows)
        self.assertEqual(machines.sounds_like("How's the Prusah doing?")[0].label, "prusa")
        self.assertEqual(machines.sounds_like("Is the MK 4 printing?")[0].label, "prusa")

    def test_a_long_name_written_as_words_the_recognizer_knows(self):
        """"How's the SimpliAmp?", said aloud, comes out as "Simply Amp" (2026-12-31): Puck looked in the notes for it."""
        self.enrol(id="simpliamp", called="the SimpliAmp", kind="simpliamp", aliases=())
        for said in ("How's the Simply Amp?", "how is the simple amp doing", "Check on the Simpli Amp.", "What's the Simply Amp doing?"):
            cmd, _ = machines.sounds_like(said) or (None, "")
            self.assertEqual((getattr(cmd, "kind", None), getattr(cmd, "label", None)), ("machine_status", "simpliamp"), said)
        for said in ("How's the sample map?", "Is the sample map done?", "How's the simple lamp doing?", "How's the sample amp doing?",
                     "How are the simply amps doing?", "How's the simple map doing?"):
            self.assertIsNone(machines.sounds_like(said), said)

    def test_a_stop_reaches_the_machine_whose_name_was_written_in_two_words(self):
        """It is asked for by name first, and stops what Puck does there. For the machines that move, a stop is done at once."""
        self.enrol(id="simpliamp", called="the SimpliAmp", kind="simpliamp", aliases=())
        rightly = commands.parse("Stop the SimpliAmp!")
        for said in ("Stop the Simply Amp!", "Abort the run on the Simply Amp.", "Simply Amp, stop."):
            cmd, offer = machines.sounds_like(said) or (None, "")
            self.assertEqual((getattr(cmd, "kind", None), getattr(cmd, "text", None), getattr(cmd, "label", "").lower(), offer),
                             (rightly.kind, rightly.text, rightly.label.lower(), "stop the SimpliAmp"), said)
        self.assertIsNone(machines.sounds_like("Stop the sample map."))
        self.assertEqual(machines.sounds_like("Stop Jacq!")[0].kind, stop_words.FREEZE)

        async def told():
            return [line async for line in machines.speak(rightly)]
        # (it said "I'm not doing anything on the SimpliAmp just now, so there's nothing to stop", while a run may be on)
        self.assertEqual(asyncio.run(told()), ["I don't stop a run on the SimpliAmp by voice. Stop it in its tab, or on its own screen."])

    def test_a_machine_s_id_is_never_matched_by_its_sound(self):
        self.enrol(id="box", called="the box", kind="box", address="", scopes=("read",), aliases=())
        self.assertEqual(machines._spoken_names(machines.find("box")), [])
        self.assertEqual(machines._spoken_names(machines.find("jacques")), ["jacques", "ot-2"])

    def test_without_its_word_lists_nothing_is_matched_by_sound(self):
        for name in ("_WORDS_FILE", "_NAMES_FILE"):
            with mock.patch.object(machines, name, Path(self.tmp.name) / "missing.gz"), \
                    mock.patch.object(machines, "_ordinary", None), mock.patch.object(machines, "_known", None), \
                    self.assertLogs("puck_server.machines", "ERROR"):
                self.assertIsNone(machines.sounds_like("Is Bronzino printing?"), name)
                self.assertEqual(machines.known_words(), frozenset())
        self.assertGreater(len(machines.known_words()), 70_000)   # (the real lists, read again once restored)

    def test_a_name_a_recognizer_knows_is_who_was_meant(self):
        """"How's Jake doing?" is about Jake, though Jake sounds like Jacques; "Saturday" isn't the Saturn."""
        machines.save(Machine(id="branzino", called="Branzino", kind="elegoo", address="192.0.2.7", scopes=("read",),
                              aliases=("the Saturn",)))
        for said in ("How's Jake doing?", "Is Jackie done?", "How's Alec doing?", "Is Saturday free?",
                     "Check on the Saturday."):
            self.assertIsNone(machines.sounds_like(said), said)
        self.assertEqual(machines.sounds_like("How's Saturn doing?")[0].label, "branzino")   # (its own name)
        self.assertEqual(machines.sounds_like("Is the Saturne printing?")[0].label, "branzino")

    def test_the_whole_word_said_counts_not_what_the_forms_leave(self):
        """"Pause the process": the forms let a plural end follow a name, which left "proces" -- no word -- in the
        name's place, and that sounds like the Prusa (the review)."""
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", aliases=())
        for said in ("Pause the process.", "Pause the oligos.", "Pause the presses."):
            self.assertIsNone(machines.sounds_like(said), said)
        self.assertEqual(machines.sounds_like("Pause the Prusah's print.")[0].kind, "machine_act")

    def test_check_on_a_name_heard_wrong(self):
        self.assertEqual(machines.sounds_like("Check on Bronzino.")[0].label, "branzino")
        self.assertEqual(machines.sounds_like("Check Bronzino.")[0].label, "branzino")
        self.assertEqual(commands.parse("Check on Jacques.").kind, "machine_status")   # (the name itself, as before)

    def test_no_act_is_offered_that_a_yes_wouldn_t_get_done(self):
        """Offered, then refused after the yes (the review): on a machine Puck may only look at, or standing down."""
        self.assertIsNotNone(machines.sounds_like("Turn on Jacq's lights."))
        machines.stand_down(True)
        self.assertIsNone(machines.sounds_like("Turn on Jacq's lights."))
        self.assertEqual(machines.sounds_like("How's Jacq doing?")[0].kind, "machine_status")   # (looking is fine)
        machines.stand_down(False)
        self.enrol(scopes=("read",))
        self.assertIsNone(machines.sounds_like("Turn on Jacq's lights."))

    def test_ch_is_a_sound_of_its_own(self):
        """It was turned into c's own sounds, so "Chester" was "sister" and "Mitch" was "Mick" (the review)."""
        for a, b in [("Chester", "sister"), ("Mitch", "Mick"), ("Chase", "case"), ("Chuck", "cook")]:
            self.assertNotEqual(machines.sounds(a), machines.sounds(b), (a, b))
        self.assertEqual(machines.sounds("Chroma"), machines.sounds("Kroma"))   # (Greek "ch" before r or l is a k)

    def test_a_machine_without_a_name_is_left_out_of_the_model_s_rule(self):
        from puck_server import tiiny_brain
        records = json.loads(machines.machines_file().read_text())
        records["nameless"] = {"called": " ", "kind": "box", "address": "", "scopes": ["read"]}
        machines.machines_file().write_text(json.dumps(records))
        rule = tiiny_brain._machines_rule()
        self.assertNotIn(",  ", rule)
        self.assertNotIn(", and", rule)

    def test_two_machines_that_sound_alike_are_never_guessed_between(self):
        self.enrol(id="jacquo", called="Jacquo", kind="opentrons")
        self.assertIsNone(machines.sounds_like("How's Jacq doing?"))

    def test_the_model_is_told_it_can_t_see_them_and_only_then(self):
        from puck_server import tiiny_brain
        rule = tiiny_brain._machines_rule()
        for name in ("Jacques", "Branzino", "zintavio"):
            self.assertIn(name, rule)
        for i in range(20):
            self.enrol(id=f"m{i}", called=f"Machine {i}", kind="computer", address=f"someone@m{i}", scopes=("read",))
        crowded = tiiny_brain._machines_rule()
        self.assertIn("and others", crowded)
        self.assertLessEqual(crowded.count("Machine "), machines.MOST_IN_PROMPT)
        self.assertIn("never say how one of them is", rule)
        self.assertNotIn("which machine", rule)   # (other names are people and things, not machines)
        self.assertIn("Any other name is someone or something else", rule)
        for m in machines.read():
            machines.remove(m.id)
        self.assertEqual(tiiny_brain._machines_rule(), "")


class InAConversation(Folder, quick.Case):
    async def asyncSetUp(self):
        import numpy as np
        from test_session import FakeCtx, FakeWS
        from puck_server import session as session_mod
        from puck_server.session import Session
        self.np, self.session_mod = np, session_mod
        self.enrol()
        self.fake = FakeAdapter()
        patch = mock.patch.object(machines, "_adapter", lambda kind: self.fake)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(machines, "ACT_GRACE_S", 0.0)
        patch.start()
        self.addCleanup(patch.stop)
        self._tail = session_mod.TAIL_MARGIN_S
        session_mod.TAIL_MARGIN_S = 0.0
        self.addCleanup(setattr, session_mod, "TAIL_MARGIN_S", self._tail)
        self.s = Session(FakeWS(), FakeCtx(), "test")

    async def turn(self, text: str) -> list[str]:
        s = self.s
        s.ctx.stt = types.SimpleNamespace(transcribe=lambda audio: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(self.np.zeros(16000, self.np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return [o["text"] for _, kind, o in s.ws.sent[before:]
                if kind == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]


class TheLightsSwitchedLast(InAConversation):
    """"Turn on the lights on the OT two." "Turn off the lights." -- "I haven't switched anything: say flashlight on, or
    flashlight off." (Said to Puck on 2026-12-23.)"""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.shone = []

        async def device_tool(name, arguments, **kw):
            self.shone.append(arguments.get("color"))
            return "ok", {}
        self.s.device_tool = device_tool

    async def ways(self, *said: str) -> list[str]:
        """What was switched, by each of these."""
        out = []
        for words in said:
            self.fake.did.clear()
            self.shone.clear()
            await self.turn(words)
            out.append(" ".join([act for _, act in self.fake.did] + [f"flashlight {c}" for c in self.shone]))
        return out

    async def test_are_the_ones_meant(self):
        self.assertEqual(await self.turn("Turn on the lights on the OT two."), ["Turning on Jacques's lights.", "Paused."])
        self.assertEqual(await self.turn("Turn off the lights."), ["Turning off Jacques's lights.", "Paused."])
        self.assertEqual(await self.ways("Turn them back on.", "Okay, now turn it off.", "Can you turn the lights on again?",
                                         "Lights off, please.", "Great. Turn the light back on.", "Kill the lights."),
                         ["lights_on", "lights_off", "lights_on", "lights_off", "lights_on", "lights_off"])

    async def test_also_with_something_else_in_the_same_breath_and_in_the_next_conversation(self):
        await self.turn("Turn on the lights on the OT two.")
        self.s.device_tool = mock.AsyncMock(return_value=("ok", {"timers": [], "id": 1}))
        self.assertEqual([c.kind for c in commands.parts(self.s.command_for("Turn off the lights and set a timer for ten minutes."))],
                         ["machine_act", "timer_set"])
        again = self.session_mod.Session(self.s.ws, self.s.ctx, "test")   # (the watch, tapped once more)
        self.assertEqual(again.command_for("Turn them off."), commands.Command("machine_act", label="jacques", text="lights_off"))

    async def test_but_it_and_them_only_right_after(self):
        await self.ways("Turn on the lights on the OT two.")
        self.assertEqual(await self.ways("What time is it?", "How are you?", "Turn it off.", "Turn off the lights."),
                         ["", "", "", "lights_off"])

    async def test_a_flashlight_switched_on_since_is_the_one(self):
        self.assertEqual(await self.ways("Turn on the lights on the OT two.", "Red flashlight.", "Turn it off.", "Turn it back on.",
                                         "Turn off the lights.", "Turn on Jacques' lights.", "Turn off the light.",
                                         "Flashlight off.", "Turn the lights back on."),
                         ["lights_on", "flashlight red", "flashlight off", "flashlight red", "flashlight off", "lights_on",
                          "lights_off", "flashlight off", "flashlight white"])

    async def test_and_with_none_switched_or_long_ago_it_is_said_to_somebody_else(self):
        for words in ("Turn off the lights.", "Turn it off.", "Lights on."):
            self.assertIsNone(self.s.command_for(words), words)
        await self.ways("Turn on the lights on the OT two.")
        self.assertIsNotNone(self.s.command_for("Turn off the lights."))
        self.s.conversation.light = (*self.s.conversation.light[:2], time.monotonic() - 3700)
        self.assertIsNone(self.s.command_for("Turn off the lights."))

    def test_what_is_no_word_about_a_light(self):
        for words in ("Turn off the hood.", "Turn off the light on the microscope.", "Turn off the red light.", "On it.",
                      "Is the light on?", "The lights are off.", "It's off.", "Come on.", "Hold on.", "Take it off.",
                      "Put it on.", "Turn off the flashlight.", "Light.", "Put that on the list."):
            self.assertIsNone(commands.switches_a_light(words), words)

    def test_asked_of_the_model_puck_says_how_to_ask(self):
        self.assertEqual(claims.instead("Turn on the lights."),
                         "I haven't switched anything: say flashlight on, or turn on Jacques's lights.")
        self.assertEqual(commands.parse("Turn on Jacques's lights.").text, "lights_on")
        machines.remove("jacques")
        self.assertEqual(claims.instead("Turn on the lights."), "I haven't switched anything: say flashlight on, or flashlight off.")


class HeardWrongInTheConversation(InAConversation):
    async def test_a_machine_gone_before_the_yes_is_never_another_s_act(self):
        """Offered, then the machine removed before the yes: the yes did the unnamed "pause the print" -- on whichever
        printer was printing (the review). Now it is said to be gone, and nothing is done."""
        out = " ".join(await self.turn("Turn on Jacq lights."))
        self.assertIn("Did you mean: turn on Jacques's lights?", out)
        machines.remove("jacques")
        out = " ".join(await self.turn("Yes."))
        self.assertIn("I don't know that machine any more.", out)
        self.assertEqual(self.fake.did, [])

    async def test_asked_for_something_it_can_t_do_there_puck_says_what_it_can(self):
        self.assertEqual(" ".join(await self.turn("Home Jacques Axes.")),
                         "I can't do that on Jacques. Jacques is your OT-2: I can check how it is and what it ran "
                         "last, and stop a run or switch its deck lights. I don't start runs on it.")
        self.assertEqual(self.fake.did, [])

    async def test_a_misheard_name_is_answered_and_an_act_waits_for_a_yes(self):
        self.assertEqual(" ".join(await self.turn("How's Jacq doing?")), "Jacques is idle.")
        out = " ".join(await self.turn("Turn on Jacq lights."))
        self.assertIn("Did you mean: turn on Jacques's lights?", out)
        self.assertEqual(self.fake.did, [])
        out = " ".join(await self.turn("Yes."))
        self.assertIn("Turning on Jacques's lights.", out)
        self.assertEqual(self.fake.did, [("jacques", "lights_on")])


class LookingIn(Folder, quick.Case):
    """An OT-2 left alone ten days loses the folder its health check reads, and the check fails from then on (Jacques,
    2026-12-21): Puck reads its health every few hours (machines.tend), and asks nothing else of anything."""

    def setUp(self):
        super().setUp()
        patch = mock.patch("puck_server.homenet.always", lambda: True)
        patch.start()
        self.addCleanup(patch.stop)

    def serve(self, handle) -> "Server":
        server = Server(handle)
        self.addCleanup(server.close)
        return server

    def test_only_an_ot2_s_health_is_read(self):
        asked, answer = [], {"status": 200}

        def handle(h):
            asked.append((h.command, h.path))
            return answer["status"], {"name": "Jacques"}, {}
        server = self.serve(handle)
        self.enrol(address=f"127.0.0.1:{server.port}")
        self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{server.port}")
        self.enrol(id="zintavio", called="zintavio", kind="computer", address="someone@zintavio", scopes=("read",),
                   aliases=())
        self.assertEqual(machines.tend(), {"jacques": True})
        self.assertEqual(asked, [("GET", "/health")])
        answer["status"] = 500
        self.assertEqual(machines.tend(), {"jacques": False})

    def test_one_it_can_t_reach_is_no_reason_to_stop(self):
        self.enrol(address="127.0.0.1:9")   # (nothing listens there)
        self.enrol(id="jock", called="Jock", address="127.0.0.1:9")
        with self.assertNoLogs("puck_server.machines", "INFO"):
            self.assertEqual(machines.tend(), {"jacques": None, "jock": None})

    def test_off_the_box_home_is_what_the_server_says_it_is(self):
        """No router to tell the network by, and no home recorded yet: the server takes it for home, so Puck looks in
        (it stopped silently -- the review)."""
        asked = []
        server = self.serve(lambda h: asked.append(h.path) or (200, {}, {}))
        self.enrol(address=f"127.0.0.1:{server.port}")
        with mock.patch("puck_server.homenet.always", lambda: False), mock.patch.object(machines, "_home", None), \
                mock.patch("puck_server.homenet.FILE", Path(self.tmp.name) / "home_net.json"), \
                mock.patch("puck_server.homenet.current", lambda: homenet.Network()):
            with self.assertLogs("puck_server.homenet", "WARNING"):
                self.assertEqual(machines.tend(), {"jacques": True})
        self.assertEqual(asked, ["/health"])

    def test_never_from_another_network(self):
        self.enrol(address="127.0.0.1:9")
        with mock.patch("puck_server.homenet.always", lambda: False), mock.patch.object(machines, "_home", None), \
                mock.patch("puck_server.homenet.current", lambda: homenet.Network("192.0.2.1",
                                                                                  "02:00:00:00:00:01")), \
                mock.patch("puck_server.homenet.known", lambda: [{"mac": "02:00:00:00:00:99"}]), \
                mock.patch("puck_server.homenet.FILE", Path(self.tmp.name) / "home_net.json"), \
                mock.patch.object(instruments.OT2, "tend", side_effect=AssertionError("asked")):
            (Path(self.tmp.name) / "home_net.json").write_text("{}")
            self.assertEqual(machines.tend(), {})

    async def test_after_a_start_and_then_every_few_hours_saying_only_what_changed(self):
        self.assertLess(machines.TEND_EVERY_S, 5 * 86400)   # (an OT-2 loses its folder after ten days unread)
        found = iter([{"jacques": True}, {"jacques": False}, {"jacques": False}, {"jacques": False},
                      {"jacques": None}, {"jacques": True}] + [{"jacques": True}] * 50)
        calls = []
        with mock.patch.object(machines, "TEND_FIRST_S", 0.0), mock.patch.object(machines, "TEND_EVERY_S", 0.02), \
                mock.patch.object(machines, "tend", lambda: calls.append(1) or next(found)):
            with self.assertLogs("puck_server.machines", "INFO") as said:
                task = asyncio.create_task(machines.tend_forever())
                while len(calls) < 8:
                    await asyncio.sleep(0.01)
                task.cancel()
        self.assertEqual([line.split(":", 2)[2].split(" (")[0] for line in said.output],
                         ["machine jacques: its health check is failing", "machine jacques: it isn't answering",
                          "machine jacques: its health check answers"])
        self.assertTrue(said.output[0].startswith("WARNING"))


# ---- each instrument, the way it speaks ----

class Server:
    """A small HTTP server in a thread, answering with `handle(handler) -> (status, body, headers)`."""

    def __init__(self, handle):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.body = self.rfile.read(length) if length else b""
                status, body, headers = handle(self)
                data = json.dumps(body).encode() if body is not None else b""
                self.send_response(status)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PUT = _go
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Instruments(Folder, quick.Case):
    def serve(self, handle) -> Server:
        server = Server(handle)
        self.addCleanup(server.close)
        return server

    async def test_an_ot2_its_last_run_its_failing_health_check_and_its_lights(self):
        lights = {"on": False}

        def handle(h):
            assert h.headers.get("Opentrons-Version")
            if h.path == "/health":
                return 500, {"message": "ExceptionGroup", "errorCode": "4000"}, {}
            if h.path.startswith("/runs"):
                return 200, {"data": [{"id": "r1", "status": "succeeded", "current": False, "protocolId": "p1",
                                       "completedAt": "2026-12-20T10:00:00Z"}]}, {}
            if h.path == "/protocols/p1":
                return 200, {"data": {"metadata": {"protocolName": "PCR setup"}}}, {}
            if h.path == "/robot/lights":
                if h.command == "POST":
                    lights.update(json.loads(h.body))
                return 200, lights, {}
            return 404, None, {}
        server = self.serve(handle)
        m = self.enrol(address=f"127.0.0.1:{server.port}")
        reading = await instruments.OT2.status(m, {})
        self.assertTrue(reading.lines[0].startswith("Jacques's last run, PCR setup, finished,"), reading.lines)
        self.assertIn("health check is failing", reading.lines[1])
        self.assertEqual(reading.lines[2], "Its deck lights are off.")
        done = await instruments.OT2.act(m, {}, "lights_on")
        self.assertEqual((done.lines, lights), (["Jacques's lights are on."], {"on": True}))

    async def test_a_prusa_behind_digest_with_the_password_prusalink_keeps(self):
        realm, nonce, paused = "Printer API", "abc123", []

        def handle(h):
            auth = h.headers.get("Authorization", "")
            if not auth.startswith("Digest "):
                return 401, None, {"WWW-Authenticate": f'Digest realm="{realm}", nonce="{nonce}", qop="auth"'}
            f = dict(part.strip().split("=", 1) for part in auth[7:].split(","))
            f = {k: v.strip('"') for k, v in f.items()}
            ha1 = hashlib.md5(f"maker:{realm}:pw".encode()).hexdigest()
            ha2 = hashlib.md5(f"{h.command}:{f['uri']}".encode()).hexdigest()
            want = hashlib.md5(f"{ha1}:{nonce}:{f['nc']}:{f['cnonce']}:{f['qop']}:{ha2}".encode()).hexdigest()
            if f.get("username") != "maker" or f.get("response") != want:
                return 401, None, {"WWW-Authenticate": f'Digest realm="{realm}", nonce="{nonce}", qop="auth"'}
            if h.path == "/api/v1/status":
                return 200, {"printer": {"state": "PRINTING", "temp_nozzle": 215.2, "temp_bed": 60.1},
                             "job": {"id": 7, "progress": 42.4, "time_remaining": 4200}}, {}
            if h.path == "/api/v1/job":
                return 200, {"id": 7, "file": {"display_name": "bracket v3.bgcode"}}, {}
            if h.path == "/api/v1/job/7/pause" and h.command == "PUT":
                paused.append(7)
                return 204, None, {}
            return 404, None, {}
        server = self.serve(handle)
        m = self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{server.port}")
        reading = await instruments.PRUSA.status(m, {"user": "maker", "password": "pw"})
        self.assertEqual(reading.lines, ["The Prusa is printing bracket v3: 42 percent, 1 hour 10 minutes left.",
                                         "Nozzle 215 degrees, bed 60."])
        self.assertTrue(reading.busy)
        self.assertEqual((await instruments.PRUSA.act(m, {"password": "pw"}, "pause")).lines[0][:7], "Paused.")
        self.assertEqual(paused, [7])
        wrong = await instruments.PRUSA.status(m, {"password": "nope"})
        self.assertIn("turned my password away", wrong.lines[0])

    async def test_an_elegoo_over_its_websocket(self):
        from aiohttp import web
        seen = []

        async def ws(request):
            sock = web.WebSocketResponse()
            await sock.prepare(request)
            async for msg in sock:
                req = json.loads(msg.data)
                seen.append(req["Data"]["Cmd"])
                board = req["Data"]["MainboardID"]
                if req["Data"]["Cmd"] == 0:
                    await sock.send_str(json.dumps({"Status": {"CurrentStatus": [1], "PrintInfo": {
                        "Status": 3, "CurrentLayer": 120, "TotalLayer": 800, "CurrentTicks": 600_000,
                        "TotalTicks": 6_600_000, "Filename": "tray.ctb", "ErrorNumber": 0}},
                        "MainboardID": board, "Topic": f"sdcp/status/{board}"}))
                else:
                    await sock.send_str(json.dumps({"Data": {"Cmd": 129, "Data": {"Ack": 0}},
                                                    "Topic": f"sdcp/response/{board}"}))
            return sock
        app = web.Application()
        app.router.add_get("/websocket", ws)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        self.addAsyncCleanup(runner.cleanup)
        port = site._server.sockets[0].getsockname()[1]
        m = self.enrol(id="branzino", called="Branzino", kind="elegoo", address=f"127.0.0.1:{port}",
                       extra={"mainboard": "0000000000000001", "brand_id": "x"})
        reading = await instruments.ELEGOO.status(m, {})
        self.assertEqual(reading.lines, ["Branzino is exposing tray: layer 120 of 800, about 1 hour 40 minutes left."])
        self.assertEqual((await instruments.ELEGOO.act(m, {}, "pause")).lines, ["Paused. Resume it on the printer's "
                                                                              "screen."])
        self.assertEqual(seen, [0, 0, 129])

    async def test_an_error_is_an_error_and_a_redirect_is_never_followed(self):
        caught = []

        def elsewhere(h):
            caught.append(h.headers.get("Authorization"))
            return 200, {"data": []}, {}
        other = self.serve(elsewhere)

        def handle(h):
            if h.path.startswith("/runs") or h.path == "/api/v1/status":
                return 503, {"message": "busy"}, {}
            if h.path == "/v2/groups":
                return 302, None, {"Location": f"http://127.0.0.1:{other.port}/v2/groups"}
            return 500, {"detail": "boom"}, {}
        server = self.serve(handle)
        jacques = self.enrol(address=f"127.0.0.1:{server.port}")
        self.assertIn("answered with an error (503)", (await instruments.OT2.status(jacques, {})).lines[0])
        prusa = self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{server.port}")
        reading = await instruments.PRUSA.status(prusa, {"password": "pw"})
        self.assertFalse(reading.ok)
        cloud = self.enrol(id="incubator", called="the incubator", kind="reshape",
                           extra={"base": f"http://127.0.0.1:{server.port}/v2"})
        reading = await instruments.RESHAPE.status(cloud, {"token": "SECRET"})
        self.assertFalse(reading.ok)
        self.assertEqual(caught, [], "the key went where a redirect pointed")
        remote = self.enrol(id="cloud2", called="the incubator", kind="reshape", extra={"base": "http://192.0.2.1/v2"})
        self.assertIn("encrypted connection", (await instruments.RESHAPE.status(remote, {"token": "x"})).lines[0])

    async def test_a_paused_prusa_is_said_as_paused_and_not_paused_again(self):
        def handle(h):
            if h.path == "/api/v1/status":
                return 200, {"printer": {"state": "PAUSED"}, "job": {"id": 3, "progress": 40}}, {}
            if h.path == "/api/v1/job":
                return 200, {"id": 3, "file": {"display_name": "bracket.bgcode"}}, {}
            return 404, None, {}

        def no_digest(m, secret):
            return instruments.opener()
        server = self.serve(handle)
        m = self.enrol(id="prusa", called="the Prusa", kind="prusalink", address=f"127.0.0.1:{server.port}")
        with mock.patch.object(instruments.PRUSA, "_opener", no_digest):
            reading = await instruments.PRUSA.status(m, {})
            self.assertEqual(reading.lines[0], "The Prusa's print, bracket, is paused at 40 percent.")
            self.assertEqual((reading.busy, reading.printing), (True, False))
            self.assertIn("isn't printing", (await instruments.PRUSA.act(m, {}, "pause")).lines[0])

    async def test_the_reshape_cloud_with_a_bearer_key_and_without_one(self):
        def handle(h):
            if h.headers.get("Authorization") != "Bearer t0k":
                return 401, {"detail": "no"}, {}
            if h.path == "/v2/groups":
                return 200, {"data": [{"id": "g1"}]}, {}
            if h.path.startswith("/v2/groups/g1/jobs"):
                return 200, {"data": [{"name": "Phage plates", "status": "Started", "analysis_status": "Processing"}]}, {}
            return 404, None, {}
        server = self.serve(handle)
        m = self.enrol(id="incubator", called="the incubator", kind="reshape", address="",
                       extra={"base": f"http://127.0.0.1:{server.port}/v2"})
        reading = await instruments.RESHAPE.status(m, {"token": "t0k"})
        self.assertEqual(reading.lines, ["The incubator's latest job, Phage plates, is imaging.",
                                         "Its analysis is still running."])
        self.assertIn("turned my key away", (await instruments.RESHAPE.status(m, {"token": "wrong"})).lines[0])
        self.assertIn("don't have a key", (await instruments.RESHAPE.status(m, {})).lines[0])


class Computers(Folder, quick.Case):
    def agent(self, asked: str, scopes: str = "read") -> tuple[int, dict, str]:
        home = self.tmp.name
        done = subprocess.run([sys.executable, "-I", str(AGENT), "--name", "labpc", "--scopes", scopes],
                              env={"SSH_ORIGINAL_COMMAND": asked, "HOME": home, "PATH": os.environ["PATH"]},
                              capture_output=True, text=True, timeout=30)
        log = Path(home, ".local/share/puck-agent/calls.log")
        return done.returncode, json.loads(done.stdout), log.read_text() if log.exists() else ""

    def test_the_agent_answers_its_action_and_refuses_anything_else(self):
        code, out, _ = self.agent("status")
        self.assertEqual((code, out["ok"], out["name"]), (0, True, "labpc"))
        self.assertIn("uptime_s", out)
        for asked in ("sh -c id", "bash", "status; id", "STATUS", "cat ~/.ssh/id_ed25519", ""):
            code, out, log = self.agent(asked)
            self.assertEqual((code, out["ok"]), (2, False), asked)
        self.assertNotIn("id_ed25519", log)
        self.assertIn(f"refused ({len('cat ~/.ssh/id_ed25519')} characters)", log)
        self.assertEqual(self.agent("status", scopes="act")[0], 2)

    def test_a_call_that_can_t_be_written_down_is_refused_and_nothing_is_run(self):
        """The decision, 2026-12-21: "every call written down" is what the agent promises. A calls.log it couldn't write
        (a full disk, a log that isn't a file any more) had it answer anyway, unlogged. It refuses, and runs nothing."""
        home = Path(self.tmp.name)
        fake, ran = home / "bin", home / "ran"
        fake.mkdir()
        for tool in ("systemctl", "nvidia-smi"):   # (status() runs these: written down here if it does)
            (fake / tool).write_text(f"#!/bin/sh\necho {tool} >> '{ran}'\n")
            (fake / tool).chmod(0o755)
        log = home / ".local/share/puck-agent/calls.log"
        log.parent.mkdir(parents=True)
        ways = [("a log that isn't a file", lambda: log.mkdir())]
        if Path("/dev/full").exists():   # (writes to it fail as a full disk does: ENOSPC, once it is flushed)
            ways.append(("a full disk", lambda: log.symlink_to("/dev/full")))
        for way, make in ways:
            with self.subTest(way):
                make()
                try:
                    done = subprocess.run([sys.executable, "-I", str(AGENT), "--name", "labpc"],
                                          env={"SSH_ORIGINAL_COMMAND": "status", "HOME": str(home),
                                               "PATH": f"{fake}:{os.environ['PATH']}"},
                                          capture_output=True, text=True, timeout=30)
                    out = json.loads(done.stdout)
                    self.assertEqual((done.returncode, out["ok"]), (3, False))
                    self.assertIn("couldn't write the call down", out["why"])
                    self.assertNotIn("uptime_s", out)
                    self.assertFalse(ran.exists(), "nothing run")
                finally:
                    log.unlink() if log.is_symlink() else log.rmdir()
                    ran.unlink(missing_ok=True)
        code, out, written = self.agent("status")   # (and once it can be written, as before)
        self.assertEqual((code, out["ok"]), (0, True))
        self.assertIn(" status\n", written)

    def test_only_services_count_as_failed_never_one_off_commands(self):
        fake = Path(self.tmp.name) / "bin"
        fake.mkdir()
        (fake / "systemctl").write_text("#!/bin/sh\necho 'run-p1022-i1041.scope loaded failed failed [systemd-run] secret'\n"
                                        "echo 'run-r3f2a.service loaded failed failed [systemd-run]'\n"
                                        "echo 'backup.service loaded failed failed Nightly backup'\n")
        (fake / "systemctl").chmod(0o755)
        done = subprocess.run([sys.executable, "-I", str(AGENT), "--name", "labpc"],
                              env={"SSH_ORIGINAL_COMMAND": "status", "HOME": self.tmp.name,
                                   "PATH": f"{fake}:{os.environ['PATH']}"}, capture_output=True, text=True, timeout=30)
        out = json.loads(done.stdout)
        self.assertEqual(out["failed"], ["backup.service", "backup.service"])   # (system and user, from the fake)
        self.assertNotIn("secret", done.stdout)

    async def test_a_computer_said_from_what_its_agent_reports(self):
        m = self.enrol(id="labpc", called="labpc", kind="computer", address="someone@labpc", scopes=("read",))

        def ssh_args(machine, action):
            return ["env", f"SSH_ORIGINAL_COMMAND={action}", f"HOME={self.tmp.name}", sys.executable, "-I",
                    str(AGENT), "--name", machine.id]
        with mock.patch.object(computers.COMPUTER, "ssh_args", ssh_args):
            reading = await computers.COMPUTER.status(m, {})
            self.assertTrue(reading.lines[0].startswith("Labpc has been up"), reading.lines)
            # Somewhere among them, not last: where something really has failed, that sentence comes second and the
            # numbers after it. (And where there is no systemd to ask, as in a container, it says that: GitHub, 2026-12-23.)
            self.assertTrue(any(line in ("Nothing has failed.", "I can't tell whether a service has failed there.")
                                or "failed:" in line for line in reading.lines), reading.lines)
            log = Path(self.tmp.name, ".local/share/puck-agent/calls.log")
            log.unlink()
            log.mkdir()   # (a call it can't write down: refused, and said as that -- not "it may be off")
            reading = await computers.COMPUTER.status(m, {})
        self.assertEqual(reading.lines, ["Labpc turned me away: it couldn't write my call down in its log. Its disk "
                                         "may be full."])

    async def test_the_box_reads_itself(self):
        m = self.enrol(id="box", called="the box", kind="box", address="", scopes=("read",))
        reading = await computers.BOX.status(m, {})
        self.assertTrue(reading.lines[0].startswith("The box has been up"), reading.lines)


class TheCommandLine(Folder):
    def run_cli(self, *args, stdin: str = "") -> tuple[int, str]:
        from puck_server.machines.__main__ import main
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(stdin)), mock.patch("sys.stdout", out), mock.patch("sys.stderr", out), \
                mock.patch.object(machines.__main__ if hasattr(machines, "__main__") else machines, "status",
                                  create=True), \
                mock.patch("puck_server.machines.__main__._try", return_value=0):
            code = main(list(args))
        return code, out.getvalue()

    def test_a_prusa_enrolled_with_prusalink_s_own_netrc_and_its_password_never_shown(self):
        code, out = self.run_cli("add", "prusa", "--kind", "prusalink", "--called", "the Prusa", "--act",
                                 "--netrc", "-", stdin="machine 192.0.2.9 login maker password hunter2\n")
        self.assertEqual(code, 0, out)
        self.assertNotIn("hunter2", out)
        self.assertEqual(machines.find("prusa").address, "192.0.2.9")
        self.assertEqual(machines.secret("prusa"), {"user": "maker", "password": "hunter2"})
        code, out = self.run_cli("add", "incubator", "--kind", "reshape", "--called", "the incubator",
                                 "--token-stdin", stdin="t0k\n")
        self.assertEqual((code, machines.secret("incubator")), (0, {"token": "t0k"}))
        self.assertEqual(self.run_cli("scopes", "incubator", "read")[0], 0)
        code, out = self.run_cli("list")
        self.assertIn("the Prusa", out)
        self.assertNotIn("hunter2", out)
        self.assertEqual(self.run_cli("remove", "prusa")[0], 0)
        self.assertEqual(machines.secret("prusa"), {})


    def test_a_file_with_a_slip_in_it_is_said_and_never_written_over(self):
        """A review, 2026-12-22: with a comma missing in machines.json, edited by hand, the next "machines add" wrote it
        without every other machine; the same with the machines' secrets, and the sticks' keys."""
        from puck_server.machines import sticks
        self.enrol()
        machines.set_secret("jacques", {"password": "s3cret"})
        sticks.set_stick_key("bench", "7c" * 32)
        folder, netrc = Path(self.tmp.name), "machine 192.0.2.9 login maker password hunter2\n"
        add = ("add", "prusa", "--kind", "prusalink", "--called", "the Prusa", "--netrc", "-")
        for path, calls in ((machines.machines_file(), (add, ("list",), ("scopes", "jacques", "read"),
                                                        ("try", "jacques"), ("remove", "jacques"))),
                            (machines.keys_file(), (add, ("remove", "jacques"))),
                            (sticks.keys_file(), (("stick-key", "laptop"), ("stick-remove", "bench"), ("sticks",)))):
            right = path.read_text()
            for wrong, why in ((right.replace(":", "", 1), "line 2: "), ("", "line 1: "), ("[]", "it isn't")):
                path.write_text(wrong)
                before = {p.name: p.read_text() for p in folder.iterdir()}
                for call in calls:
                    with self.subTest(file=path.name, wrong=wrong[:20], call=call[0]):
                        code, out = self.run_cli(*call, stdin=netrc if call == add else "8d" * 32 + "\n")
                        self.assertNotEqual(code, 0, out)
                        self.assertIn(f"{path} can't be read ({why}", out)
                        self.assertEqual({p.name: p.read_text() for p in folder.iterdir()}, before)
            path.write_text(right)
        self.assertEqual(self.run_cli(*add, stdin=netrc)[0], 0)
        self.assertEqual(sorted(m.id for m in machines.read()), ["jacques", "prusa"])

    def test_one_driver_that_doesn_t_load_costs_only_its_own_machines(self):
        """A slip in the newest driver, and Puck knew no machine at all: every sentence about any of them raised."""
        from puck_server.machines import kinds
        self.addCleanup(kinds.known_kinds.cache_clear)
        self.enrol()
        Path(self.tmp.name, "zz_broken_driver.py").write_text("raise RuntimeError('a slip in it')\n")
        with mock.patch.object(kinds, "DRIVERS", (*kinds.DRIVERS, "zz_broken_driver", "zz_no_such_driver")), \
                mock.patch.object(machines, "__path__", [*machines.__path__, self.tmp.name]), \
                self.assertLogs(kinds.log, "ERROR") as logged:
            kinds.known_kinds.cache_clear()
            self.assertIn("nanodrop", kinds.known_kinds())
            self.assertEqual([m.id for m in machines.read()], ["jacques"])
        self.assertEqual([line.split("ERROR:", 1)[1].splitlines()[0].split(":", 1)[1] for line in logged.output],
                         ["the driver zz_broken_driver can't be used", "the driver zz_no_such_driver can't be used"])

    def test_every_driver_there_is_loads(self):
        """(Now that one that doesn't is only written down, nothing else would say so.)"""
        import importlib

        from puck_server.machines import kinds
        for name in kinds.DRIVERS:
            with self.subTest(name=name):
                its = importlib.import_module(f"puck_server.machines.{name}").KINDS
                self.assertTrue(its)
                self.assertLessEqual({k.id for k in its}, set(kinds.known_kinds()))

    def test_what_lets_puck_in_is_asked_for_kept_and_never_shown(self):
        """For any kind that says it wants something (Kind.secret), as for the reShape; and one that doesn't isn't given
        it for nothing: it was dropped without a word, and they thought that Puck had it."""
        from dataclasses import replace

        from puck_server.machines import kinds
        cycler = replace(kinds.known_kinds()["nanodrop"], id="cycler", said="your cycler", names=("cycler",), usb="",
                         address="HOST", port=7000, secret="its access code")
        with mock.patch.dict(kinds.known_kinds(), {"cycler": cycler}):
            add = ("add", "cycler", "--kind", "cycler", "--called", "the cycler", "--address", "192.0.2.7")
            code, out = self.run_cli(*add)
            self.assertEqual((code, out), (2, "its access code? Give it with --token-stdin, or at the prompt (PUCK_TTY=1 "
                                              "over ssh)\n"))
            self.assertIsNone(machines.find("cycler"))
            code, out = self.run_cli(*add, "--token-stdin", stdin="0p3n-s3same\n")
            self.assertEqual((code, machines.secret("cycler")), (0, {"token": "0p3n-s3same"}), out)
            self.assertNotIn("s3same", out + machines.machines_file().read_text())
        code, out = self.run_cli("add", "nd", "--kind", "nanodrop", "--called", "x", "--address", "local", "--token-stdin",
                                 stdin="0p3n\n")
        self.assertEqual((code, out), (2, "a nanodrop is reached without a key: Puck has no use for that one\n"))
        self.assertIsNone(machines.find("nd"))

    def test_an_entry_puck_can_t_use_stays_in_its_file(self):
        from puck_server.machines import sticks
        machines.machines_file().write_text(json.dumps({"x": {"called": "X", "kind": "telporter"}}))
        sticks.keys_file().write_text(json.dumps({"bench": "7c" * 31}))   # (a digit lost, by hand)
        self.enrol()
        sticks.set_stick_key("laptop", "8d" * 32)
        self.assertEqual(sorted(json.loads(machines.machines_file().read_text())), ["jacques", "x"])
        self.assertEqual(sorted(json.loads(sticks.keys_file().read_text())), ["bench", "laptop"])


class TheSituation(Folder):
    def test_what_can_you_reach_names_them_and_a_skill_s_need_is_checked(self):
        from puck_server import situation
        self.enrol()
        sit = situation.Situation(**situation._machines())
        self.assertEqual((sit.machines, sit.machine_ids), (("Jacques",), ("jacques",)))
        self.assertIn("I can also reach Jacques.", sit.reach())
        self.assertEqual(sit.lacks(("machine:jacques",)), "")
        self.assertIn("isn't enrolled", sit.lacks(("machine:labpc",)))


if __name__ == "__main__":
    unittest.main()
