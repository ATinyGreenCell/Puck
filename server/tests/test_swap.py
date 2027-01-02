"""Another model on the box for a while (swap.py): what Puck does without its brain, what has to make room, and that it
always comes back."""

import asyncio
import contextlib
import dataclasses
import errno
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

import quick
from test_brain import FakeBridge, chunk

from puck_server import boxcheck, builds, commands, config, health, memory, situation, swap, talking, tiiny_brain
from puck_server.brain import Conversation

OWN, CODER, SMALL, EAR = "Qwen/Qwen4-35B-A3B", "Qwen/Qwen3.8-27B", "nvidia/Nemotron-3-Nano-30B-A3B", "Qwen/Qwen3-ASR-1.7B"
SHARES = {OWN: 48, CODER: 52, SMALL: 38, EAR: 24, "someone/coder-qwen3.5-9b-v10": 29, "Qwen/Qwen3.5-9B": 29, "big/Huge-120B": 101}


def model(name, loaded=True):
    return swap.Model(name, SHARES[name], loaded, name != EAR)


def running(pid):
    return builds._stat(pid)[:1] not in ([], ["Z"])


class FakeKit:
    """The box: what is loaded, what it is told, and what it won't do."""

    def __init__(self, loaded=(OWN, EAR), wont=()):
        self.loaded, self.wont, self.told, self.answering = list(loaded), set(wont), [], 0

    def models(self):
        return [model(n, n in self.loaded) for n in SHARES]

    def load(self, name):
        self.told.append(f"load {swap.short(name)}")
        if name in self.wont or sum(SHARES[n] for n in self.loaded) + SHARES[name] + swap.VOICE_AND_EAR > 100:
            raise swap.CantSwap("no room")
        self.loaded.append(name)

    def unload(self, name):
        self.told.append(f"unload {swap.short(name)}")
        self.loaded.remove(name)

    def busy(self, _name=""):
        self.answering -= 1
        return self.answering >= 0


class Case(quick.Case):
    """With a place of its own to write the loan down (nothing here is on any box)."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        swapped = mock.patch.object(swap, "FILE", Path(folder.name) / "brain-lent.json")
        swapped.start()
        self.addCleanup(swapped.stop)
        self.said = []

    def lent(self, name=CODER, how=swap.OUT, **more):
        return swap._note(swap.Loan(name, how, **{"since": time.time() - 600, **more}))

    def lend(self, name, kit, **more):
        return swap.lend(name, kit, self.said.append, own=OWN, **more)

    def back(self, kit, **more):
        return swap.give_back(kit, self.said.append, own=OWN, **more)

    def no_room_on_the_disk(self):
        """...from now on."""
        full = mock.patch.object(swap, "write_private", side_effect=OSError(errno.ENOSPC, "No space left on device"))
        full.start()
        self.addCleanup(full.stop)

    def for_a_command(self, name, kit, pid=0):
        """...that runs: this process, if it isn't said which."""
        pid = pid or os.getpid()
        return swap._note(dataclasses.replace(self.lend(name, kit, command=True), pid=pid, born=builds._born(pid)))

    def gone(self):
        """A process that has ended: its number, and when it began."""
        child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        born = builds._born(child.pid)
        child.communicate(b"\n")
        return {"pid": child.pid, "born": born}


class Words(Case):
    def kind(self, text):
        cmd = commands.parse(text)
        return getattr(cmd, "kind", None), getattr(cmd, "text", "")

    def test_take_your_brain_back(self):
        for text in ("Take your brain back.", "Hey Puck, take your brain back please.", "You can have your brain back now.", "End the brain swap.",
                     "Put your brain back in.", "Load your own brain again.", "Go back to your own brain.", "Switch back to your own model.",
                     "Ok, take back your brain.", "Give yourself your brain again.", "Take your brain back, I'm done coding.", "I'm done with the coder, so get your brain back."):
            self.assertEqual(self.kind(text)[0], "brain_back", text)

    def test_where_is_it_and_how_is_it_lent(self):
        for text in ("Where's your brain?", "Who has your brain?", "Is your brain available?", "Is your brain back yet?", "Do you have your brain back?", "Who's using your brain right now?"):
            self.assertEqual(self.kind(text), ("brain_ask", ""), text)
        for text in ("Can I borrow your brain?", "Brain swap.", "How do I swap your brain?", "Load the coder.", "I want to lend your brain to Qwen",
                     "How do I put a coding model on you?", "I want to run a coder on the Tiiny.", "Can I try a different model on the box?",
                     "How can I run another language model on you for a while?"):
            self.assertEqual(self.kind(text), ("brain_ask", "lend"), text)

    def test_how_to_get_a_coder_onto_it_in_any_words(self):
        for text in ("If I ssh into you how do I swap in a coding model?", "What's the quickest way to get a coder running on you?",
                     "Can you make room for a coding model?", "How would I try Qwen 3.8 on the Tiiny box?",
                     "I'd like to have some coding model running on this box tonight."):
            self.assertEqual(self.kind(text), ("brain_ask", "lend"), text)
        for text, kind in (("Take a note: I want to try a coding model on the box.", "note"), ("Remind me tomorrow at nine to put a coding model on the box.", "reminder_set"),
                           ("Add try a coder on the box to my to-do list.", "todo_add"), ("Remember that I want to run a coder on the box.", "remember"),
                           ("How does Qwen on the Tiiny compare with others?", None), ("What's a good coding model?", None), ("Can I leave the gel in the box?", None),
                           ("Can you help me write a Python script?", None), ("How do I get tips into the box?", None), ("Is a language model in you?", None)):
            self.assertEqual(self.kind(text)[0], kind, text)

    def test_and_what_is_none_of_it(self):
        for text in ("Use your brain.", "How big is your brain?", "Put the brain back in the freezer.", "Where is the brain tissue?", "My brain is fried.",
                     "Swap the lanes.", "Swap back the buffers.", "Put the model on the printer.", "Can I print the model with the box lid?",
                     "Load the model on the bed.", "Can I put a different label on the box?", "Get the coder on the phone.", "Take your time.", "Get your brain.", "Is your brain any good?"):
            self.assertNotIn(self.kind(text)[0], ("brain_back", "brain_ask"), text)

    def test_done_coding_means_it_only_while_it_is_lent(self):
        said = ("I'm done coding.", "We're finished with the coder.", "I'm done with the box.", "I don't need the coding model any more.", "Done with it.",
                "Swap back.", "End the loan.", "I'm finished with that other model, you can have the box again.")
        for text in said:
            self.assertNotEqual(self.kind(text)[0], "brain_back", text)
        self.lent()
        for text in said:
            self.assertEqual(self.kind(text)[0], "brain_back", text)


class WrittenDown(Case):
    def test_as_it_was_written(self):
        self.assertIsNone(swap.now())
        there = self.lent(moved=(EAR,), idle_min=5.0)
        self.assertEqual(swap.now(), there)
        self.assertEqual(swap.FILE.stat().st_mode & 0o777, 0o600)
        swap.FILE.unlink()
        self.assertIsNone(swap.now(), "it was remembered, not looked at")

    def test_what_cannot_be_read_is_nobody_s(self):
        for text in ("", "{", "[]", "null", '{"how": "out"}', '{"model": "x", "since": "soon"}', '{"model": "x", "pid": 1e999}'):
            swap.FILE.write_text(text)
            with self.assertLogs("puck_server.swap", "WARNING"):
                self.assertIsNone(swap.now(), text)

    def test_whose_it_is(self):
        """One that an older `swap` wrote down says nothing of that, and is as good. What others read of one (bench/20261220-puckcoder)
        is called what it was called."""
        swap.FILE.write_text(json.dumps({"model": CODER, "how": "out", "since": 1.0, "moved": [EAR], "idle_min": 12.0, "moving": ""}))
        loan = swap.now()
        self.assertEqual(loan, swap.Loan(CODER, swap.OUT, 1.0, (EAR,), 12.0))
        self.assertEqual((loan.pid, loan.over), (0, ""))
        kit = FakeKit()
        self.assertTrue(self.back(kit))
        self.for_a_command("qwen3.8", kit)
        d = json.loads(swap.FILE.read_text())
        self.assertEqual((d["model"], d["how"], d["moving"], d["pid"]), (CODER, "out", "", os.getpid()))

    def test_and_when_nobody_can_have_it_any_more(self):
        """The power was cut, or the command killed: with --idle 0 Puck's brain stayed out for good."""
        me, boot = builds._born(os.getpid()), builds._born(os.getpid()).split("/")[0]
        for more, over in (({}, ""), ({"born": me}, ""), ({"born": f"{boot}/1"}, ""), ({"born": "01234567/1"}, "started anew"),
                           ({"pid": os.getpid(), "born": me}, ""), ({"pid": os.getpid(), "born": f"{boot}/1"}, "has ended"), (self.gone(), "has ended")):
            self.assertRegex(self.lent(**more).over, f"{over}$" if over else "^$", more)

    def test_only_a_brain_that_is_out_is_missed(self):
        for how, moving, missed in ((swap.OUT, "", True), (swap.BESIDE, "", False), (swap.SHARED, "", False), (swap.OUT, "back", True), (swap.BESIDE, "in", True)):
            self.lent(how=how, moving=moving)
            self.assertEqual(swap.out() is not None, missed, (how, moving))

    def test_the_suite_looks_at_no_real_loan(self):
        with mock.patch.object(swap, "FILE", swap._REAL), mock.patch.object(swap.Path, "stat", side_effect=AssertionError("it looked")):
            self.assertIsNone(swap.now())


class Room(unittest.TestCase):
    def go(self, want, *loaded):
        go = swap.make_room([model(n) for n in loaded], model(want, False), OWN)
        return None if go is None else [m.id for m in go]

    def test_as_little_as_will_do_and_puck_s_brain_last(self):
        self.assertEqual(self.go(SMALL, OWN), [], "it fits beside")
        self.assertEqual(self.go(SMALL, OWN, EAR), [EAR], "...once the ear nobody of Puck's uses is out")
        self.assertEqual(self.go(CODER, OWN, EAR), [OWN], "the ear can stay")
        self.assertEqual(self.go(CODER, OWN), [OWN], "by the list they fit, to the last percent; with Puck's voice and ear they didn't")
        self.assertEqual(self.go(CODER, CODER, EAR), [], "it is in already")
        self.assertIsNone(self.go("big/Huge-120B", OWN, EAR))

    def test_a_part_of_the_name_will_do(self):
        models = FakeKit().models()
        for said, name in (("qwen3.8", CODER), ("Qwen3.8-27B", CODER), ("tiiny/Qwen/Qwen3.8-27B", CODER), ("nemotron", SMALL), ("qwen3.8 27b", CODER)):
            self.assertEqual(swap.pick(said, models).id, name)
        self.assertEqual(swap.pick("qwen3.5-9b", models).id, "Qwen/Qwen3.5-9B", "a whole name goes before a part of another")
        for said, why in (("qwen3", "any of these"), ("llama", "no language model called llama"), ("asr", "no language model"), ("", "no language model")):
            with self.assertRaisesRegex(swap.CantSwap, why):
                swap.pick(said, models)


class ThereAndBack(Case):
    def test_in_its_place(self):
        kit = FakeKit()
        loan = self.lend("qwen3.8", kit)
        self.assertEqual((loan.model, loan.how, loan.moving, loan.moved), (CODER, swap.OUT, "", ()))
        self.assertEqual(kit.told, ["unload Qwen4-35B-A3B", "load Qwen3.8-27B"])
        self.assertEqual(swap.now(), loan)
        self.assertTrue(self.back(kit))
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_it_is_written_down_before_anything_goes(self):
        kit = FakeKit()
        unload = kit.unload
        kit.unload = lambda name: (self.assertIsNotNone(swap.out(), "Puck didn't know yet"), unload(name))
        self.lend("qwen3.8", kit)

    def test_an_answer_half_said_is_let_finish(self):
        kit = FakeKit()
        kit.answering = 3
        began = time.monotonic()
        self.lend("qwen3.8", kit)
        self.assertGreater(time.monotonic() - began, 0.7)
        self.back(kit)
        kit.answering, began = 10_000, time.monotonic()
        self.lend("qwen3.8", kit)
        self.assertLess(time.monotonic() - began, swap.FINISH_S + 2, "it waited for ever")

    def test_beside_it(self):
        kit = FakeKit()
        loan = self.lend("nemotron", kit)
        self.assertEqual((loan.how, loan.moved, kit.told), (swap.BESIDE, (EAR,), ["unload Qwen3-ASR-1.7B", "load Nemotron-3-Nano-30B-A3B"]))
        self.assertIsNone(swap.out(), "Puck has its brain")
        self.back(kit)
        self.assertEqual(sorted(kit.loaded), sorted((OWN, EAR)), "what had to go for it comes back too")

    def test_what_does_not_fit_beside_after_all_goes_in_its_place(self):
        kit = FakeKit(loaded=(OWN,))
        load, tries = kit.load, []

        def once(name):
            tries.append(name)
            if tries == [SMALL]:
                raise swap.CantSwap("cannot allocate")
            load(name)
        kit.load = once
        loan = self.lend("nemotron", kit)
        self.assertEqual((loan.how, kit.loaded), (swap.OUT, [SMALL]))

    def test_one_after_another(self):
        kit = FakeKit()
        self.lend("qwen3.8", kit)
        kit.told.clear()
        loan = self.lend("nemotron", kit)
        self.assertEqual((loan.model, kit.told[0]), (SMALL, "unload Qwen3.8-27B"))
        self.back(kit)
        self.assertEqual(sorted(kit.loaded), sorted((OWN, EAR)), "the first of them was done with")

    def test_the_second_can_t_be_had_and_the_first_stays(self):
        kit = FakeKit()
        first = self.lend("qwen3.8", kit)
        for wrong in (swap.CantSwap("no room"), KeyboardInterrupt()):
            with mock.patch.object(kit, "load", side_effect=lambda name: kit.loaded.append(name) if name == CODER else self.fail_with(wrong)):
                with self.assertRaises(type(wrong)):
                    self.lend("nemotron", kit)
            self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((CODER, EAR)), first), "the first was over, and Puck's brain over it")
        kit.wont = {SMALL, CODER}
        with self.assertRaises(swap.CantSwap):
            self.lend("nemotron", kit)
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None), "nor can the first: then Puck's own")

    def fail_with(self, wrong):
        raise wrong

    def test_what_a_command_has_is_not_taken_from_under_it(self):
        """Typed beside the night's work, `swap nemotron` took its coder away; and the end of the one was the end of the other's."""
        kit = FakeKit()
        first = self.for_a_command("qwen3.8", kit)
        kit.told.clear()
        for name, more in (("nemotron", {}), ("nemotron", {"command": True}), ("share", {}), ("qwen3.8", {})):
            with self.assertRaisesRegex(swap.CantSwap, rf"^Qwen3\.8-27B has had the box for 1 minute, for a command .*{os.getpid()}.*swap back ends that$"):
                self.lend(name, kit, **more)
            self.assertEqual((kit.told, swap.now()), ([], first))
        self.back(kit)
        first = self.lend("qwen3.8", kit)
        with self.assertRaisesRegex(swap.CantSwap, "lent by hand"):
            self.lend("nemotron", kit, command=True)
        self.assertEqual(swap.now(), first)

    def test_but_what_is_over_is_nobody_s(self):
        kit = FakeKit(loaded=(CODER,))
        self.lent(moved=(EAR,), **self.gone())
        self.lend("nemotron", kit, command=True)
        self.assertEqual(kit.loaded, [SMALL])
        self.back(kit)
        self.assertEqual(sorted(kit.loaded), sorted((OWN, EAR)), "the ear that had to go for the first one was forgotten")

    def test_each_ends_its_own(self):
        """A tool on Puck's own brain was left open. Closed later, it ended the loan of the night's work."""
        kit = FakeKit()
        tool = self.for_a_command("share", kit)
        self.back(kit)
        night = self.lend("qwen3.8", kit)
        self.assertTrue(self.back(kit, mine=tool))
        self.assertEqual((swap.now(), sorted(kit.loaded)), (night, sorted((CODER, EAR))))
        self.assertTrue(self.back(kit, mine=night))
        self.assertEqual((swap.now(), sorted(kit.loaded)), (None, sorted((OWN, EAR))))

    def test_taken_back_already_and_asked_for_once_more(self):
        """The bridge loads what is asked for by name. "Puck has its brain back", it said, and the coder was in its place again."""
        kit = FakeKit()
        mine = self.lend("qwen3.8", kit)
        self.back(kit)
        kit.loaded = [CODER, EAR]
        self.assertTrue(self.back(kit, mine=mine))
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_two_tools_share(self):
        kit = FakeKit()
        first = self.for_a_command("share", kit)
        self.assertEqual(self.lend("share", kit, command=True), first, "the second is under the first one's loan, and ends nothing")
        self.assertEqual((swap.now(), kit.told), (first, []))

    def test_a_full_disk(self):
        """What the benchmark had written filled it, and then Puck's brain couldn't come back: that it was on its way had to be written
        down first."""
        kit = FakeKit()
        self.lend("qwen3.8", kit)
        self.no_room_on_the_disk()
        self.assertTrue(self.back(kit))
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_full_by_the_time_it_is_in(self):
        kit, load = FakeKit(), FakeKit.load
        with mock.patch.object(kit, "load", side_effect=lambda name: (load(kit, name), name == CODER and self.no_room_on_the_disk())):
            with self.assertRaises(OSError):
                self.lend("qwen3.8", kit)
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_root_s_note_is_one_that_puck_can_t_read(self):
        kit = FakeKit()
        with mock.patch.object(swap.os, "geteuid", lambda: os.getuid() + 1), self.assertRaisesRegex(swap.CantSwap, "without sudo"):
            self.lend("qwen3.8", kit)
        self.assertEqual((kit.told, swap.now()), ([], None))

    def test_shared(self):
        kit = FakeKit()
        loan = self.lend("share", kit)
        self.assertEqual((loan.model, loan.how, kit.told), (OWN, swap.SHARED, []))
        self.assertTrue(self.back(None), "and nothing has to be asked of the box for it")
        self.assertIsNone(swap.now())

    def test_from_the_coder_to_sharing(self):
        kit = FakeKit()
        self.lend("qwen3.8", kit)
        self.assertEqual((self.lend("share", kit).how, sorted(kit.loaded)), (swap.SHARED, sorted((OWN, EAR))))

    def test_from_one_beside_it_to_sharing_and_the_ear_still_comes_back(self):
        kit = FakeKit()
        self.lend("nemotron", kit)
        self.lend("share", kit)
        self.assertEqual(kit.loaded, [OWN])
        self.back(kit)
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_what_goes_wrong_leaves_everything_as_it_was(self):
        kit = FakeKit(wont={CODER})
        with self.assertRaises(swap.CantSwap):
            self.lend("qwen3.8", kit)
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))
        for bad in ("llama", "huge"):
            kit.told.clear()
            with self.assertRaises(swap.CantSwap):
                self.lend(bad, kit)
            self.assertEqual((kit.told, swap.now()), ([], None), bad)

    def test_nor_does_a_ctrl_c_in_the_middle(self):
        kit = FakeKit()
        load = kit.load
        kit.load = lambda name: load(name) if name != CODER else (_ for _ in ()).throw(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.lend("qwen3.8", kit)
        self.assertEqual((sorted(kit.loaded), swap.now()), (sorted((OWN, EAR)), None))

    def test_a_brain_that_will_not_load_is_left_to_puck_s_own_guard(self):
        kit = FakeKit()
        self.lend("qwen3.8", kit)
        kit.wont = {OWN}
        self.assertFalse(self.back(kit))
        self.assertIsNone(swap.now(), "with the loan still written down nothing would ever mend it")

    def test_an_ear_that_does_not_come_back_is_no_reason_to_call_it_failed(self):
        kit = FakeKit()
        self.lend("nemotron", kit)
        kit.wont = {EAR}
        self.assertTrue(self.back(kit))


class WithoutIt(Case):
    async def asyncSetUp(self):
        self.bridge = FakeBridge()
        self.bridge.lines = [chunk("At four degrees. "), chunk("", True, "stop")]
        app = web.Application()
        app.router.add_post("/api/chat", self.bridge.chat)
        app.router.add_get("/api/ps", self.ps)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.brain = tiiny_brain.TiinyBrain(types.SimpleNamespace(tiiny_url=str(server.make_url("")), tiiny_model=OWN))
        self.addAsyncCleanup(self.brain.close)

    async def ps(self, _request):
        return web.json_response({"models": [{"name": f"tiiny/{CODER}"}]})

    async def ask(self, text="How do I store competent cells?"):
        return [s async for s in self.brain.reply(Conversation(), text)]

    async def test_a_question_is_told_whose_turn_it_is_and_the_box_is_asked_nothing(self):
        self.lent()
        self.assertIn("Qwen3.8-27B has my brain's place", (await self.ask())[0])
        self.assertIn("29.2 grams", (await self.ask("How much NaCl for 500 mL of a 1 M solution?"))[0], "that takes no brain")
        with self.assertRaises(swap.Lent):
            await self.brain._extract("dilution", "Dilute 5 molar to 1 molar", [])
        await self.brain.warm()
        self.assertEqual(self.bridge.requests, [], "read ahead, over the model they are working with")
        with self.assertRaises(swap.Lent):
            await self.brain.one_off("s", "q")
        with self.assertRaises(talking.GaveWay):   # (a lab entry's check: another time, however long that takes)
            await self.brain.listed("s", "q", {}, most=10)
        self.assertIsNone(self.brain.last_failure_at, "nothing failed")

    async def test_and_that_is_no_error(self):
        """It stood among the errors of the nightly review. What fails for another reason still does."""
        self.lent()
        for asked in ("How do I store competent cells?", "What can you do?", "Who made you?"):
            with self.subTest(asked), self.assertNoLogs("puck_server", "WARNING"):
                await self.ask(asked)
        swap.FILE.unlink()
        self.bridge.status = 500
        with self.assertLogs("puck_server.tiiny_brain", "ERROR"):
            await self.ask()

    async def test_and_answered_again_once_it_is_back(self):
        self.lent()
        await self.ask()
        swap.FILE.unlink()
        self.assertEqual(await self.ask(), ["At four degrees."])

    async def test_shared_it_answers_and_reads_nothing_ahead(self):
        self.lent(OWN, swap.SHARED)
        await self.brain.warm()
        self.assertEqual(self.bridge.requests, [])
        self.assertEqual(await self.ask(), ["At four degrees."])

    async def test_beside_it_everything_is_as_ever(self):
        self.lent(SMALL, swap.BESIDE)
        await self.brain.warm()
        self.assertEqual(len(self.bridge.requests), 1)
        self.assertEqual(await self.ask(), ["At four degrees."])

    async def test_what_the_box_had_read_is_gone_after_and_beside_it_goes_on_being_read(self):
        from puck_server import app
        asked, gone = [], []
        ctx = types.SimpleNamespace(brain=types.SimpleNamespace(keep_read=asked.append, nothing_read=lambda: gone.append(1)),
                                    likely_next=Conversation)
        with mock.patch.object(app, "KEEP_READ_EVERY_S", 0.001), mock.patch.object(swap, "tend", mock.AsyncMock()), \
             mock.patch.object(talking, "PATH", swap.FILE.with_name("talking")):
            for how, reads in ((swap.OUT, False), (swap.SHARED, False), (swap.BESIDE, True)):
                self.lent(SMALL, how)
                asked.clear(), gone.clear()
                task = asyncio.create_task(app._keep_read(ctx))
                try:
                    for _ in range(2000):
                        if len(asked) + len(gone) > 2:
                            break
                        await asyncio.sleep(0.001)
                finally:
                    task.cancel()
                self.assertEqual((bool(asked), bool(gone)), (reads, not reads), how)
        self.brain._read = (time.monotonic(), ["a prompt"])
        self.brain.nothing_read()
        self.assertEqual(self.brain._read[1], [])

    def test_the_model_can_hand_it_back_while_there_is_something_to_give_back(self):
        from puck_server import handback
        self.assertIn("PUCK: how do I lend your brain", handback.briefing())
        self.assertNotIn("take your brain back", handback.briefing())
        self.lent(SMALL, swap.BESIDE)
        self.assertIn("PUCK: take your brain back", handback.briefing())
        got = handback.take("take your brain back")
        self.assertEqual((got.does.kind, got.offer, got.tells), ("brain_back", "take your brain back", []), "it is asked about first")

    async def test_nobody_is_thrown_off_the_box(self):
        self.lent()
        async with __import__("aiohttp").ClientSession() as http:
            self.assertFalse(await self.brain.box.look(http, None))
        self.assertIsNone(self.brain.box.took_it_back_at)
        self.assertEqual(self.bridge.requests, [])

    async def test_lent_under_the_very_question(self):
        self.bridge.status = 500
        chat = self.bridge.chat

        async def taken(request):
            self.lent()
            return await chat(request)
        with mock.patch.object(self.brain, "_is_it_here"):
            self.bridge.chat = taken
            self.lent()
            self.assertIn("has my brain's place", (await self.ask())[0])
        self.assertIsNone(self.brain.last_failure_at)

    async def test_another_model_server_has_nothing_to_do_with_it(self):
        self.lent()
        self.brain.on_box = False
        self.assertEqual(await self.ask(), ["At four degrees."])

    async def test_what_puck_says_is_wrong_with_it(self):
        self.lent()
        ctx = types.SimpleNamespace(brain=self.brain, voice_ready=True, stt=None, settings=None)
        self.assertIn("my brain is lent to Qwen3.8-27B", health.say_server_health(health.server_checks(ctx)))
        self.assertIn("lent to Qwen3.8-27B", situation._brain(ctx)[2])
        swap.FILE.unlink()
        self.assertNotIn("lent", health.say_server_health(health.server_checks(ctx)))
        self.assertEqual(situation._brain(ctx)[2], "")

    async def test_the_night_waits(self):
        self.assertFalse(talking.now())
        self.lent()
        self.assertTrue(talking.now())
        with self.assertRaises(talking.GaveWay):
            talking.Watch().check()
        with self.assertRaises(swap.Lent):
            memory.box(types.SimpleNamespace(tiiny_url="http://127.0.0.1:9", tiiny_model="m"), "s", "u", {})


class Forgotten(Case):
    """A loan nobody uses any more ends by itself."""

    def setUp(self):
        super().setUp()
        self.ended = []
        for name, value in (("_looked_at", float("-inf")), ("_used_at", 0.0), ("_coming_back", set())):
            p = mock.patch.object(swap, name, value)
            p.start()
            self.addCleanup(p.stop)

    async def tend(self, used=0.0):
        swap._looked_at = float("-inf")
        return await swap.tend(lambda: used, lambda: self.ended.append(1))

    async def test_after_half_an_hour_without_a_question(self):
        self.assertFalse(await self.tend(), "there is none")
        self.lent(since=time.time() - 3600)
        self.assertFalse(await self.tend(time.time() - 60))
        self.assertFalse(await self.tend(0.0), "it was used a minute ago, whatever the log says now")
        swap._used_at = 0.0
        self.assertTrue(await self.tend(time.time() - 31 * 60))
        self.assertEqual(self.ended, [1])

    async def test_not_right_after_it_began(self):
        self.lent(since=time.time() - 60)
        self.assertFalse(await self.tend(time.time() - 9000))

    async def test_never_when_they_said_so(self):
        self.lent(since=time.time() - 90000, idle_min=0.0)
        self.assertFalse(await self.tend())

    async def test_a_swap_left_half_way_is_undone(self):
        for moving in ("in", "back"):
            self.lent(moving=moving, since=time.time() - 5)
            with swap._alone():
                self.assertFalse(await self.tend(), "somebody is at it")
            with self.assertLogs("puck_server.swap", "WARNING"):
                self.assertTrue(await self.tend(), "it was killed, and Puck left without a brain")

    async def test_what_it_was_for_is_gone(self):
        """`swap` and its command were killed, or the box had no power for a moment: nobody was going to give it back."""
        self.lent(idle_min=0.0, pid=os.getpid(), born=builds._born(os.getpid()))
        self.assertFalse(await self.tend(), "the command runs")
        for more in (self.gone(), {"born": "01234567/1"}):
            self.ended.clear()
            self.lent(idle_min=0.0, **more)
            with self.assertLogs("puck_server.swap", "INFO") as logged:
                self.assertTrue(await self.tend(time.time()), more)
            self.assertIn("is over", logged.output[0])
            self.assertEqual(self.ended, [1])

    async def test_the_clock_was_set_back(self):
        """Lent at six by a clock that was three hours ahead, it was in use until it was six again."""
        self.lent(since=time.time() + 3 * 3600)
        self.assertFalse(await self.tend(time.time() + 3 * 3600), "it has been idle for as long as anybody can tell: not at all")
        swap._used_at -= 31 * 60
        self.assertTrue(await self.tend(time.time() + 3 * 3600))

    async def test_beside_it_only_the_other_one_counts(self):
        """Puck reads ahead every five minutes: by that the loan was in use for ever, and the night's work waited for it."""
        log = ("1700000000.5 tiinyhost python[1]: INFO POST /v1/chat/completions [tiiny] 200 1.88s\n"
               "1700000065.0 tiinyhost python[1]: INFO POST /api/chat [tiiny] 200 3.05s\n")
        asked = []
        kit = types.SimpleNamespace(busy=lambda model: asked.append(model))
        with mock.patch.object(swap.subprocess, "run", return_value=types.SimpleNamespace(stdout=log)):
            self.lent(SMALL, swap.BESIDE)
            self.assertEqual(swap.used_lately(kit), 1700000000.5)
            self.lent(CODER)
            self.assertEqual(swap.used_lately(kit), 1700000065.0)
        self.assertEqual(asked, [SMALL, ""])
        kit = types.SimpleNamespace(busy=lambda _model: True)
        self.assertAlmostEqual(swap.used_lately(kit), time.time(), delta=5)

    async def test_it_looks_no_oftener_than_it_has_to(self):
        self.lent(since=time.time() - 3600)
        looks = []
        for _ in range(4):
            await swap.tend(lambda: looks.append(1) or time.time(), lambda: None)
            await asyncio.sleep(swap.LOOK_EVERY_S / 2 + 0.1)
        self.assertEqual(len(looks), 2)

    def test_when_the_bridge_was_last_asked(self):
        log = ("1700000000.5 tiinyhost python[1]: 22:13:20 INFO POST /v1/chat/completions [tiiny] 200 1.88s\n"
               "1700000004.25 tiinyhost python[1]: 22:13:24 INFO POST /api/chat [tiiny] 200 3.05s\n"
               "1700000065.0 tiinyhost python[1]: 22:14:25 INFO GET /api/ps [local] 200 0.05s\n")
        with mock.patch.object(swap.subprocess, "run", return_value=types.SimpleNamespace(stdout=log)):
            self.assertEqual(swap.last_asked(), 1700000004.25)
        with mock.patch.object(swap.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(swap.last_asked(), 0.0)


class WhatItSays(Case):
    async def say(self, kind, text="", on_box=True):
        return " ".join([line async for line in swap.speak(commands.Command(kind, text=text), on_box)])

    async def test_with_its_brain(self):
        self.assertIn("I have it", await self.say("brain_back"))
        self.assertEqual(await self.say("brain_ask"), "Right here, and nobody else is using it.")
        self.assertIn("type swap", await self.say("brain_ask", "lend"))
        self.assertIn("runs on a Tiiny box", await self.say("brain_ask", "lend", on_box=False))

    async def test_without_it(self):
        self.lent()
        self.assertIn("Qwen3.8-27B has had its place on the box for 10 minutes", await self.say("brain_ask"))
        with mock.patch.object(swap, "give_back", return_value=True) as back:
            self.assertIn("Taking it back from Qwen3.8-27B", await self.say("brain_back"))
            self.assertIn("on its way back already", await self.say("brain_back"), "asked twice in a row")
            await asyncio.gather(*swap._coming_back)
        back.assert_called_once()

    async def test_that_they_asked_for_it_is_kept(self):
        """Whoever talks to Puck in the night has its brain back by their second word, so this finds nothing to take back. The night's
        work (bench/20261220-puckcoder/night.py) looks here before it lends it once more."""
        asked = swap.FILE.with_name(swap.ASKED_BACK)
        await self.say("brain_ask")
        self.assertFalse(asked.exists())
        await self.say("brain_back")
        self.assertTrue(asked.exists() and time.time() - asked.stat().st_mtime < 5)

    async def test_shared_and_beside(self):
        self.lent(OWN, swap.SHARED)
        self.assertIn("shared", await self.say("brain_ask"))
        self.assertEqual(await self.say("brain_back"), "All mine again.")
        self.assertIsNone(swap.now())
        self.lent(SMALL, swap.BESIDE)
        self.assertIn("Nemotron-3-Nano-30B-A3B is loaded beside it", await self.say("brain_ask"))


class Typed(Case):
    """The command on the box."""

    def setUp(self):
        super().setUp()
        for name, value in (("own_model", lambda: OWN), ("_try_out", lambda _model: 0.4), ("_bridge", lambda: "http://127.0.0.1:11435")):
            p = mock.patch.object(swap, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.kit = FakeKit()

    def typed(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = swap.main(list(argv), self.kit)
        return code, out.getvalue() + err.getvalue()

    def test_what_there_is(self):
        code, said = self.typed()
        self.assertEqual(code, 0)
        self.assertRegex(said, r"On the box now: Qwen4-35B-A3B \(Puck's brain, 48%\), Qwen3-ASR-1\.7B \(24%\)")
        self.assertRegex(said, r"Qwen3\.8-27B +52% +in the place of Puck's brain")
        self.assertRegex(said, r"Nemotron-3-Nano-30B-A3B +38% +beside Puck's brain")
        self.assertRegex(said, r"Huge-120B +101% +doesn't fit")

    def test_in_and_back(self):
        code, said = self.typed("qwen3.8")
        self.assertEqual(code, 0)
        for part in ("http://127.0.0.1:11435/v1", "tiiny/Qwen/Qwen3.8-27B", "take your brain back", "30 minutes"):
            self.assertIn(part, said)
        self.assertIn("lent to Qwen3.8-27B", self.typed()[1])
        code, said = self.typed("back")
        self.assertEqual((code, swap.now()), (0, None))
        self.assertIn("Puck has its brain back", said)
        self.assertIn("Nothing to put back", self.typed("back")[1])

    def test_typed_it_holds_for_the_night_too(self):
        """Typed between the two goes of a night's work, the coder went in again after it. That work tidies up with the same command,
        and ends nothing by that (a second review, 2027-01-01)."""
        asked = swap.FILE.with_name(swap.ASKED_BACK)
        with mock.patch.dict("os.environ", {"PUCK_NIGHT": "1"}):
            self.typed("back")
            self.assertFalse(asked.exists())
        with mock.patch.dict("os.environ"):
            os.environ.pop("PUCK_NIGHT", None)
            self.typed("back")
        self.assertTrue(asked.exists())

    def test_back_with_nothing_lent_and_its_brain_out(self):
        """The box didn't answer for a moment as the coder was to go, and that loan was over. "Nothing to put back: Puck has its brain."
        was said to this, with the coder in, or nothing (a second review, 2027-01-01)."""
        for there, goes in (((CODER, EAR), ["unload Qwen3.8-27B"]), ((CODER,), ["unload Qwen3.8-27B"]), ((), []), ((EAR,), []), ((SMALL, EAR), ["unload Nemotron-3-Nano-30B-A3B"])):
            self.kit.loaded[:], self.kit.told[:] = there, []
            code, said = self.typed("back")
            self.assertEqual((code, self.kit.told, swap.now()), (0, [*goes, "load Qwen4-35B-A3B"], None), there)
            self.assertIn("Puck has its brain back", said)
            self.assertNotIn("Nothing to put back", said)
        self.kit.loaded[:], self.kit.wont = [CODER], {OWN}
        code, said = self.typed("back")
        self.assertEqual((code, swap.now()), (1, None))
        self.assertIn("isn't back yet", said)

    def test_the_box_was_away_as_it_was_to_go(self):
        """...and `swap back` a little later finds it, and mends it."""
        models, asked = self.kit.models, []

        def away():
            asked.append(1)
            if len(asked) == 2:   # (the first is as it is lent)
                raise swap.CantSwap("the box said: connection refused")
            return models()
        with mock.patch.object(self.kit, "models", away):
            code, said = self.typed("qwen3.8", "--", sys.executable, "-c", "")
            self.assertEqual((code, swap.now(), CODER in self.kit.loaded), (1, None, True), said)
            self.assertEqual(self.typed("back")[0], 0)
        self.assertEqual(sorted(self.kit.loaded), sorted((OWN, EAR)))

    def test_a_name_there_is_not(self):
        code, said = self.typed("llama")
        self.assertEqual((code, self.kit.told), (1, []))
        self.assertIn("There are: Qwen4-35B-A3B", said)

    def test_for_as_long_as_a_command_runs(self):
        seen = Path(swap.FILE).with_name("seen")
        code, said = self.typed("qwen3.8", "--", sys.executable, "-c",
                                f"import os, sys; open({str(seen)!r}, 'w').write(os.environ['OPENAI_BASE_URL'] + ' ' + os.environ['SWAP_MODEL']); sys.exit(3)")
        self.assertEqual((code, seen.read_text()), (3, "http://127.0.0.1:11435/v1 tiiny/Qwen/Qwen3.8-27B"), "its own answer is handed on")
        self.assertEqual((sorted(self.kit.loaded), swap.now()), (sorted((OWN, EAR)), None))
        self.assertIn("Puck has its brain back", said)

    def test_one_that_is_not_there(self):
        code, said = self.typed("qwen3.8", "--", "no-such-coder")
        self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (127, None, sorted((OWN, EAR))))
        self.assertIn("couldn't run no-such-coder", said)

    def test_a_ctrl_c_is_the_command_s_own(self):
        """Pressed in a coding tool it stops the model's answer. It came to `swap` too, which would have killed the tool."""
        code, _ = self.typed("qwen3.8", "--", sys.executable, "-c",
                             "import os, signal, sys, time\n"
                             "signal.signal(signal.SIGINT, lambda *_: None)\n"
                             "os.kill(os.getppid(), signal.SIGINT); time.sleep(0.2); sys.exit(7)")
        self.assertEqual(code, 7, "the tool was ended with it")
        self.assertIsNone(swap.now())

    def test_nor_is_it_deaf_to_one(self):
        code, _ = self.typed("qwen3.8", "--", sys.executable, "-c",
                             "import signal, sys; sys.exit(0 if signal.getsignal(signal.SIGINT) is signal.default_int_handler else 9)")
        self.assertEqual(code, 0, "it was started with Ctrl-C switched off")

    def test_taken_back_while_it_runs(self):
        """Told "take your brain back", Puck did; the benchmark went on, and each of its questions put Puck's brain out again."""
        for ends, how in ((f"os.unlink({str(swap.FILE)!r})", "it is over"),
                          (f"d = json.load(open({str(swap.FILE)!r})); d['moving'] = 'back'; open({str(swap.FILE)!r}, 'w').write(json.dumps(d))", "on its way")):
            with mock.patch.object(swap, "WATCH_S", 0.02):   # (the kit has the coder in all the while: as if it were asked for once more)
                code, said = self.typed("qwen3.8", "--idle", "12", "--", sys.executable, "-c", f"import json, os, time; time.sleep(0.2); {ends}; time.sleep(6)")
            self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (swap.TAKEN_BACK, None, sorted((OWN, EAR))), how)
            self.assertRegex(said, r"stopped .*python.*: Qwen3\.8-27B isn't lent any more.*take its brain back, or nothing was asked for 12 minutes\.")
            self.assertIn("Puck has its brain back.", said)

    def test_the_command_goes_first_and_the_model_then(self):
        """The other way round its last question came after the model had gone, and the bridge loaded it again in the middle of that."""
        pid, over, unload = swap.FILE.with_name("pid"), [], self.kit.unload

        def take_it_back():
            while not pid.exists() or not pid.read_text():
                quick.real_sleep(0.01)
            swap.give_back(self.kit, self.said.append, own=OWN)
        taken = threading.Thread(target=take_it_back, daemon=True)
        with mock.patch.object(self.kit, "unload", side_effect=lambda name: (name == CODER and over.append(not running(int(pid.read_text()))), unload(name))):
            taken.start()
            code, said = self.typed("qwen3.8", "--", "sh", "-c", f"trap 'sleep 0.3; exit 1' TERM; echo $$ > {pid}; sleep 20 & wait")
            taken.join()
        self.assertEqual((code, over, swap.now(), sorted(self.kit.loaded)), (swap.TAKEN_BACK, [True], None, sorted((OWN, EAR))))
        self.assertIn("Puck has its brain back.", said)

    def test_but_not_what_codes_with_puck_s_own(self):
        with mock.patch.object(swap, "WATCH_S", 0.02):   # (or it has ended before anybody looks)
            code, _ = self.typed("share", "--", sys.executable, "-c", f"import os, sys, time; os.unlink({str(swap.FILE)!r}); time.sleep(0.3); sys.exit(7)")
        self.assertEqual((code, self.kit.told), (7, []), "Puck's own brain can be asked by anybody")

    def test_it_is_lent_for_as_long_as_the_command_is_there(self):
        """...should `swap` be killed before it: then nobody else may have the box yet, and Puck sees when that ends."""
        code, _ = self.typed("qwen3.8", "--", sys.executable, "-c",
                             "import json, os, sys, time\n"
                             "for _ in range(100):\n"
                             f"    if json.load(open({str(swap.FILE)!r})).get('pid') == os.getpid(): sys.exit(5)\n"
                             "    time.sleep(0.02)")
        self.assertEqual(code, 5)

    def stopped(self, *command):
        """`swap` is hung up on once the command has written down the numbers of its processes: (how it ended, who was left when Puck's
        brain went in again)."""
        pids, left = swap.FILE.with_name("pids"), []

        def there():
            return [int(p) for p in pids.read_text().split()] if pids.exists() else []

        def alive():
            return [p for p in there() if running(p)]

        def hang_up():
            while len(there()) < 2:
                quick.real_sleep(0.01)
            os.kill(os.getpid(), signal.SIGHUP)
        self.addCleanup(lambda: [os.kill(p, signal.SIGKILL) for p in alive()])
        load = self.kit.load
        with mock.patch.object(self.kit, "load", side_effect=lambda name: (name == OWN and left.extend(alive()), load(name))):
            threading.Thread(target=hang_up, daemon=True).start()
            code, said = self.typed("qwen3.8", "--", *(c.replace("PIDS", str(pids)) for c in command))
        self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (130, None, sorted((OWN, EAR))), said)
        return left

    def test_what_it_has_started_ends_with_it(self):
        """Of `swap coder -- sh -c "..."` only the shell was stopped, and its script went on asking for the coder."""
        self.assertEqual(self.stopped("sh", "-c", "echo $$ > PIDS; sleep 20 & echo $! >> PIDS; wait; true"), [])

    def test_hung_up_on_while_it_is_being_started(self):
        """The command ran on then, and its next question would have put Puck's brain out again."""
        start, its = subprocess.Popen, []

        def then_hung_up(*args, **kw):
            its.append(start(*args, **kw))
            self.addCleanup(lambda: its[0].poll() is None and (its[0].kill(), its[0].wait()))
            os.kill(os.getpid(), signal.SIGTERM)
            return its[0]
        with mock.patch.object(subprocess, "Popen", then_hung_up):
            code, _ = self.typed("qwen3.8", "--", "sleep", "20")
        self.assertEqual((code, its[0].poll(), swap.now(), sorted(self.kit.loaded)), (130, -signal.SIGTERM, None, sorted((OWN, EAR))))

    def test_what_rests_hears_it_too(self):
        """A Ctrl-Z in the coding tool: it is woken to hear that it is over, and has its time to end well."""
        ended = swap.FILE.with_name("ended")
        began = time.monotonic()
        self.assertEqual(self.stopped("sh", "-c", f"trap 'echo well > {ended}; exit' TERM; echo $$ > PIDS; echo $$ >> PIDS; kill -STOP $$; sleep 0.01"), [])
        self.assertTrue(ended.exists() and time.monotonic() - began < swap.LETS_GO_S / 2, "it was killed")

    def test_and_what_doesn_t_listen(self):
        with mock.patch.object(swap, "LETS_GO_S", 0.3):
            self.assertEqual(self.stopped("sh", "-c", "trap '' TERM HUP; echo $$ > PIDS; (sleep 20; sleep 20) & echo $! >> PIDS; wait; sleep 20"), [])

    def test_a_signal_with_the_command_over(self):
        """It came while Puck's brain was being loaded again, and that was the end of it."""
        load = self.kit.load
        with mock.patch.object(self.kit, "load", side_effect=lambda name: (name == OWN and os.kill(os.getpid(), signal.SIGTERM), load(name))):
            code, said = self.typed("qwen3.8", "--", sys.executable, "-c", "raise SystemExit(4)")
        self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (4, None, sorted((OWN, EAR))))
        self.assertIn("Puck has its brain back.", said)

    def test_a_signal_just_as_it_is_in(self):
        note = swap._note

        def then_stopped(loan):
            note(loan)
            if not loan.moving:
                os.kill(os.getpid(), signal.SIGTERM)
            return loan
        with mock.patch.object(swap, "_note", then_stopped):
            code, _ = self.typed("qwen3.8", "--", sys.executable, "-c", "")
        self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (130, None, sorted((OWN, EAR))))

    def test_when_it_doesn_t_come_back(self):
        self.kit.wont = {OWN}
        code, said = self.typed("qwen3.8", "--", sys.executable, "-c", "")
        self.assertEqual((code, swap.now()), (1, None))
        self.assertIn("Puck will try for itself", said)
        self.assertNotIn("has its brain back", said)

    def test_no_room_on_the_disk(self):
        self.no_room_on_the_disk()
        code, said = self.typed("qwen3.8", "--", sys.executable, "-c", "")
        self.assertEqual((code, self.kit.told), (1, []))
        self.assertRegex(said, "^swap: .*No space left on device")

    def test_how_long_is_idle(self):
        for text in ("nan", "-5", "inf", "half an hour"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as said:
                swap.main(["qwen3.8", f"--idle={text}"], self.kit)
            self.assertIn("argument --idle", said.getvalue())
        self.assertEqual((self.kit.told, swap.now()), ([], None))

    def test_a_dropped_connection_puts_it_back(self):
        before = signal.getsignal(signal.SIGHUP)
        code, _ = self.typed("qwen3.8", "--", sys.executable, "-c", "import os, signal, time; os.kill(os.getppid(), signal.SIGHUP); time.sleep(20)")
        self.assertEqual((code, swap.now(), sorted(self.kit.loaded)), (130, None, sorted((OWN, EAR))))
        self.assertEqual(signal.getsignal(signal.SIGHUP), before)


class TheKit(Case):
    """What the box's own library says, read as it says it (looked at on the box, 2026-12-31)."""

    def kit(self, **box):
        kit = swap.Kit.__new__(swap.Kit)
        kit._client = types.SimpleNamespace(TiinyError=RuntimeError, model_id=lambda raw: raw.get("id", ""), kind_of=lambda raw: raw["kind"])
        kit._box = types.SimpleNamespace(**box)
        return kit

    def test_the_models(self):
        kit = self.kit(models=lambda context: [types.SimpleNamespace(id=OWN, loaded=True), types.SimpleNamespace(id=EAR, loaded=False)],
                       models_raw=lambda which: [{"id": OWN, "kind": "chat", "npu_usage": 48}, {"id": EAR, "kind": "asr", "npu_usage": None}, {"kind": "chat"}])
        self.assertEqual(kit.models(), [swap.Model(OWN, 48, True, True), swap.Model(EAR, 0, False, False)])

    def test_settings_that_can_t_be_read(self):
        """tiinykit ends the program over them: asked to take its brain back, Puck's server was that program."""
        client = types.SimpleNamespace(Tiiny=mock.Mock(side_effect=SystemExit("tiinykit.json: line 3")))
        with mock.patch.dict(sys.modules, {"tiinykit": types.SimpleNamespace(client=client), "tiinykit.client": client}), \
             mock.patch.dict(os.environ), mock.patch.object(sys, "path", list(sys.path)):
            with self.assertRaisesRegex(swap.CantSwap, "tiinykit doesn't start: tiinykit.json: line 3"):
                swap.Kit()
            self.lent()
            self.assertFalse(swap.give_back(say=self.said.append, own=OWN))

    def test_busy(self):
        def status(n):
            return {"occupants": [{"app_id": "API", "activate_model": [{"model_name": OWN, "active_request_count": n}]}]}
        self.assertTrue(self.kit(npu_status=lambda: status(1)).busy())
        self.assertTrue(self.kit(npu_status=lambda: status(1)).busy(OWN))
        self.assertFalse(self.kit(npu_status=lambda: status(1)).busy(CODER))
        self.assertFalse(self.kit(npu_status=lambda: status(0)).busy())
        self.assertFalse(self.kit(npu_status=lambda: {}).busy())

    def test_what_it_refuses_is_said(self):
        def refuse(*_a, **_k):
            raise RuntimeError("the box is locked; container log: [2026-12-31]\nthree pages of it")
        with self.assertRaisesRegex(swap.CantSwap, "^the box said: the box is locked$"):
            self.kit(load=refuse).load(CODER)

    def test_gone_only_once_it_is(self):
        left = [True, True, False]
        kit = self.kit(unload=lambda name: None, models=lambda context: [types.SimpleNamespace(id=CODER, loaded=left.pop(0))],
                       models_raw=lambda which: [{"id": CODER, "kind": "chat", "npu_usage": 52}])
        kit.unload(CODER)
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()
