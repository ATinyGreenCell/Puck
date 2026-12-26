"""The red button (red_button.py, app.freeze_from_device), asked over HTTP as the watch asks: at home and from away, to
machines that are nowhere but here (fake_machines.py).

What these hold:
- a stop is on its way before it is answered, from anybody at home, and from away only with the paired key;
- the same press by two roads is one, and one that comes late doesn't undo what was let go since;
- nothing goes on, or ends, without the key, a fresh ticket, and nobody having pressed again meanwhile;
- what goes on is what they saw would: not what has only come to stand since;
- the answer is signed for the number asked with, so nobody else can say "Frozen".
"""

import asyncio
import hashlib
import hmac
import json
import logging
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import quick  # noqa: E402,F401
from test_away import HOST, KEY, OTHER_KEY, away_ctx  # noqa: E402
from test_freeze import Bench  # noqa: E402
from test_updates import ReleaseDir  # noqa: E402

from puck_server import app as app_mod  # noqa: E402
from puck_server import machines, red_button  # noqa: E402
from puck_server.machines import freeze  # noqa: E402

WATCH = "02:00:00:00:be:ef"   # (with letters in it: written in capitals it is somebody else's)
logging.getLogger("puck.away").setLevel(logging.ERROR)


class Button(Bench):
    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.release = ReleaseDir()
        self.addCleanup(self.release.close)
        self.ctx = away_ctx(self.release.root / "away")
        self.away = self.ctx.away
        self.away.check_key(WATCH, KEY)
        self.away.approve(self.away.code_for(WATCH, KEY))
        self.home = TestClient(TestServer(app_mod.build_app(self.ctx, warm_up=False)))
        self.far = TestClient(TestServer(app_mod.build_away_app(self.ctx)))
        for client in (self.home, self.far):
            await client.start_server()
            self.addAsyncCleanup(client.close)
        self.last = {}
        self.count = 0

    async def ask(self, do, far=False, key=KEY, device=WATCH, status=200, headers=None, sign=None, **more) -> dict:
        """As the watch asks (Red.kt): the ticket of its last answer goes along by itself."""
        self.count += 1
        nonce = "%032x" % self.count
        body = json.dumps({"do": do, "ticket": self.last.get("ticket"), **more}).encode()
        given = {"Device-Id": device, "X-Puck-Nonce": nonce, "Content-Type": "application/json", "Host": HOST, **(headers or {})}
        if key and far:
            given["X-Puck-Key"] = key
        if sign or key and sign is None:
            given["X-Puck-Proof"] = hmac.new(bytes.fromhex(sign or key), b"red:" + device.encode() + b"\n" + body, hashlib.sha256).hexdigest()
        resp = await (self.far if far else self.home).post("/puck/freeze", data=body, headers=given)
        raw = await resp.read()
        self.assertEqual(resp.status, status, raw)
        self.sig = resp.headers.get("X-Puck-Sig", "")
        self.signed = hmac.new(bytes.fromhex(KEY), b"nonce:red:" + nonce.encode() + b"\n" + raw, hashlib.sha256).hexdigest()
        try:
            told = json.loads(raw)
        except ValueError:
            return {}
        if status == 200:
            self.last = told
        return told


class Pressed(Button):
    async def test_it_stops_them_and_lets_them_go_on(self):
        robot, prusa, resin = await self.all_three()
        for far in (False, True):
            with self.subTest(far=far):
                before = [len(s.told) for s in (robot, prusa, resin)]
                pressed = time.monotonic()
                told = await self.ask("freeze", far, press=f"press-{far}")
                self.assertLess(time.monotonic() - pressed, 0.3, "the answer waits for no machine")
                self.assertEqual((told["on"], told["own"], told["title"]), (True, True, "Freezing"))
                self.assertEqual(self.sig, self.signed)
                while self.last["going"]:
                    self.last = await self.ask("look", far, seen=self.last["n"])
                    self.assertLess(time.monotonic() - pressed, 20)
                self.assertEqual(self.last["title"], "Frozen")
                self.assertEqual({m["id"]: m["how"] for m in self.last["machines"]}, dict.fromkeys(("jacques", "prusa", "branzino"), "paused"))
                self.assertEqual(self.last["can"], {"resume": True, "kill": True, "release": True})
                await asyncio.sleep(8)
                await self.ask("look", far)
                told = await self.ask("resume", far)
                self.assertFalse(told["on"])
                await self.until(lambda: robot.moving and prusa.moving and resin.moving, 60)
                self.assertEqual([[order for _, order, _ in s.told[n:]] for s, n in zip((robot, prusa, resin), before)], [["pause", "go on"]] * 3)
                await self.until(lambda: set(self.how().values()) == {"running"}, 60)
        self.no_stop(robot, prusa, resin)

    async def test_by_both_roads_at_once_it_is_one_press(self):
        robot = await self.robot()
        await asyncio.gather(self.ask("freeze", press="p"), self.ask("freeze", True, press="p"))
        await self.until(lambda: self.how() == {"jacques": "paused"})
        await asyncio.sleep(3)
        await self.ask("look")
        await self.ask("resume")
        await self.until(lambda: robot.moving, 10)
        await self.ask("freeze", True, press="p")   # (a third time, late: a connection that hung)
        await asyncio.sleep(3)
        self.assertEqual(robot.said(), ["pause", "go on"])
        await self.ask("freeze", press="q")
        await self.until(lambda: not robot.moving, 10)

    async def test_one_machine_can_go_on_alone(self):
        robot, prusa, resin = await self.all_three()
        await self.ask("freeze")
        await self.until(lambda: set(self.how().values()) == {"paused"})
        await self.ask("look")
        await self.ask("resume", machines=["prusa"])
        await self.until(lambda: prusa.moving, 60)
        await asyncio.sleep(5)
        self.assertEqual((robot.said(), resin.said()), (["pause"], ["pause"]))
        self.assertTrue(machines.frozen("jacques") and machines.frozen("branzino") and not machines.frozen("prusa"))
        await self.ask("look")
        await self.ask("kill", machines=["jacques"])
        await self.until(lambda: self.how()["jacques"] == "ended", 30)
        self.assertEqual((prusa.said("stop"), resin.said("stop")), ([], []))
        self.assertTrue(robot.said("stop"))

    async def test_kill_ends_what_is_frozen_and_nothing_that_was_let_go_since(self):
        """Jacques crashed: the prints may go on, and then "Kill", held down with nothing chosen, is about Jacques."""
        robot, prusa, resin = await self.all_three()
        await self.ask("freeze")
        await self.until(lambda: set(self.how().values()) == {"paused"})
        await self.ask("look")
        await self.ask("resume", machines=["prusa", "branzino"])
        await self.until(lambda: prusa.moving and resin.moving, 60)
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "running", "branzino": "running"}, 60)
        await self.ask("look")
        self.assertEqual({m["id"]: m["can"]["kill"] for m in self.last["machines"]}, {"jacques": True, "prusa": False, "branzino": False})
        await self.ask("kill", machines=["prusa"], status=409)
        await self.ask("look")
        await self.ask("kill")
        await self.until(lambda: self.how()["jacques"] == "ended", 30)
        await asyncio.sleep(5)
        self.no_stop(prusa, resin)
        self.assertTrue(prusa.moving and resin.moving)
        await self.ask("look")
        await self.ask("kill", status=409)

    async def test_a_list_that_is_out_of_date_or_makes_no_sense_stops_everything(self):
        for only in (["zebra"], ["jacques", "zebra"], "jacques", {"a": 1}, [1], [""], 7, ["jacques"] * 50):
            with self.subTest(only=only):
                robot, prusa = await self.robot(), await self.prusa()
                await self.ask("freeze", machines=only)
                await self.until(lambda: robot.said() == ["pause"] and prusa.said() == ["pause"], 5)
                self.f.release("this test")
                self.f.items.clear()

    async def test_with_no_machine_that_can_be_stopped_it_says_so_and_holds_nothing(self):
        told = await self.ask("freeze")
        self.assertEqual((told["on"], told["none"], told["machines"]), (False, True, []))

    async def test_a_look_waits_for_news_and_no_longer(self):
        robot = await self.robot()
        await self.ask("look")
        began = time.monotonic()
        await self.ask("look", seen=self.last["n"])
        self.assertGreater(time.monotonic() - began, 0.8 * red_button.NEWS_S)
        self.assertLess(time.monotonic() - began, 2 * red_button.NEWS_S)
        seen = self.last["n"]
        waiting = asyncio.create_task(self.ask("look", seen=seen))
        await asyncio.sleep(0.2)
        began = time.monotonic()
        self.f.freeze("the dashboard")
        self.assertTrue((await waiting)["on"])
        self.assertLess(time.monotonic() - began, 0.3)
        self.assertGreater(self.last["n"], seen)
        await self.until(lambda: not robot.moving)

    async def test_what_somebody_did_at_the_machine_is_seen(self):
        robot = await self.robot()
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused"})
        await asyncio.sleep(15)
        robot.goes("running")
        for _ in range(4):
            await self.ask("look", seen=self.last["n"])
        self.assertEqual(self.last["machines"][0]["how"], "went on")
        self.assertEqual(robot.said(), ["pause"], "somebody who starts it at its own screen has the say")


class FirstLook(Button):
    async def test_a_screen_that_comes_up_shows_how_it_is_and_not_how_it_was(self):
        """A print paused calmly, and gone on hours later at its own screen: nobody has looked in between."""
        prusa = await self.prusa()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        await asyncio.sleep(150)
        prusa.goes("printing")
        told = await self.ask("look")
        self.assertEqual((told["title"], [m["how"] for m in told["machines"]], told["can"]["resume"]), ("", ["running"], False))

    async def test_one_that_doesn_t_answer_holds_no_screen_up(self):
        prusa = await self.prusa()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        await asyncio.sleep(150)
        prusa.switch_off()
        asked = time.monotonic()
        told = await self.ask("look")
        self.assertLess(time.monotonic() - asked, 0.8)
        self.assertEqual((told["title"], told["machines"][0]["words"], told["machines"][0]["still"]),
                         ("No answer", "no answer, was paused at 41%", False))


class Whose(Button):
    async def frozen(self):
        self.robot_, self.prusa_ = await self.robot(), await self.prusa()
        await self.ask("freeze")
        await self.until(lambda: set(self.how().values()) == {"paused"})
        await self.ask("look")

    async def stays(self):
        await asyncio.sleep(4)
        self.assertEqual((self.robot_.said(), self.prusa_.said()), (["pause"], ["pause"]))
        self.assertTrue(self.f.on)

    async def test_at_home_a_stop_is_anybody_s_and_nothing_else_is(self):
        self.robot_, self.prusa_ = await self.robot(), await self.prusa()
        told = await self.ask("freeze", key="", device="somebody")
        self.assertEqual((told["on"], told["own"]), (True, False))
        self.assertEqual(self.sig, "")
        await self.until(lambda: set(self.how().values()) == {"paused"})
        for device, sign in (("somebody", ""), (WATCH, ""), (WATCH, OTHER_KEY), (WATCH.upper(), KEY)):
            for do in ("resume", "kill", "release"):
                with self.subTest(device=device, do=do, sign=bool(sign)):
                    await self.ask("look", key="", device=device)
                    refused = await self.ask(do, key="", device=device, sign=sign or None, status=403)
                    self.assertEqual(refused["error"], red_button.ONLY_YOURS)
        await self.stays()

    async def test_from_away_even_a_stop_needs_the_key(self):
        robot = await self.robot()
        for key, status in (("", 401), (OTHER_KEY, 403), ("nonsense", 401)):
            await self.ask("freeze", True, key=key, sign="", status=status)
        await asyncio.sleep(2)
        self.assertEqual((robot.said(), self.f.on), ([], False))

    async def test_off_home_too(self):
        robot = await self.robot()
        self.ctx.at_home = False
        with mock.patch.object(app_mod, "_home_or_here", return_value=False):
            await self.ask("freeze", key="", device="somebody", status=403)
            await self.ask("freeze", key="", status=403)
            self.assertEqual(robot.said(), [])
            await self.ask("freeze")
        await self.until(lambda: robot.said() == ["pause"])

    async def test_a_web_page_can_t(self):
        robot = await self.robot()
        await self.ask("freeze", headers={"Origin": "https://example.com"}, status=403)
        await asyncio.sleep(1)
        self.assertEqual(robot.said(), [])

    async def test_a_ticket_counts_once(self):
        await self.frozen()
        ticket = self.last["ticket"]
        await self.ask("resume", ticket=ticket, machines=["jacques"])
        await self.until(lambda: self.robot_.moving, 60)
        for do, only in (("resume", []), ("resume", ["prusa"]), ("kill", ["jacques"]), ("kill", []), ("release", [])):
            await self.ask(do, ticket=ticket, machines=only, status=409)
        await asyncio.sleep(3)
        self.assertEqual((self.robot_.said(), self.prusa_.said()), (["pause", "go on"], ["pause"]))

    async def test_the_very_same_order_twice_is_done_once_and_isn_t_said_to_have_failed(self):
        """Its answer got lost, and what carries it sends it again: "so nothing was done" was said of an arm that moved."""
        await self.frozen()
        ticket = self.last["ticket"]
        await self.ask("resume", ticket=ticket)
        self.assertFalse((await self.ask("resume", ticket=ticket))["on"])
        await self.until(lambda: self.robot_.moving and self.prusa_.moving, 60)
        await self.ask("freeze", press="again")
        await self.until(lambda: set(self.how().values()) == {"paused"})
        said = self.robot_.said(), self.prusa_.said()
        self.assertTrue((await self.ask("resume", ticket=ticket))["on"], "how it stands now, and nothing done about it")
        await self.ask("resume", ticket=ticket, device="02:00:00:00:be:99", key="", status=403)
        await asyncio.sleep(3)
        self.assertEqual((self.robot_.said(), self.prusa_.said()), said)

    async def test_what_has_only_come_to_stand_since_stays(self):
        """They see that the Prusa can't be reached, and that Jacques is paused. As the finger is on "Resume" the Prusa is
        reached, and paused: both went on."""
        robot, prusa = await self.robot(), await self.prusa(warm_s=2)
        prusa.switch_off()
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 5)
        told = await self.ask("look")
        self.assertEqual({m["id"]: m["can"]["resume"] for m in told["machines"]}, {"jacques": True, "prusa": False})
        for only in ([], ["prusa"]):
            prusa.switch_on()
            await self.until(lambda: self.how()["prusa"] == "paused", 5)
            told = await self.ask("resume", machines=only, ticket=told["ticket"])
            self.assertTrue(told["on"])
            await asyncio.sleep(5)
            self.assertEqual((robot.said("go on"), prusa.said(), prusa.moving), ([] if only else ["taken"], ["pause"], False))
            self.assertTrue(machines.frozen("prusa"))
            if only:
                break
            # (and the same for one machine by its own button: that wasn't there to press either)
            self.f.release("the test")
            for sim in (robot, prusa):
                sim.told.clear()
                sim.goes("running" if sim is robot else "printing")
            prusa.switch_off()
            await self.ask("freeze", press="once more")
            await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 5)
            told = await self.ask("look")
        # (asked for once more, seeing that both stand: not the one they had been sent to, to stop it by hand)
        await self.ask("look")
        await self.ask("resume")
        await self.until(lambda: robot.moving, 30)
        await asyncio.sleep(5)
        self.assertEqual((prusa.said(), prusa.moving, self.f.items["prusa"].latched), (["pause"], False, True))
        # ...which by now is the only one there is, and so it's by its name that it is let go
        told = await self.ask("look")
        self.assertEqual([m["id"] for m in told["machines"] if m["can"]["resume"]], ["prusa"])
        await self.ask("resume")
        await self.until(lambda: prusa.moving, 30)
        self.assertFalse(self.f.on)

    async def test_one_paused_on_purpose_goes_on_by_its_own_button(self):
        robot, prusa = await self.robot(), await self.prusa(warm_s=2)
        prusa.goes("paused")
        self.f.paused("prusa", "7", "a voice")
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused before"}, 10)
        await self.ask("look")
        await self.ask("resume")
        await self.until(lambda: robot.moving, 10)
        await asyncio.sleep(5)
        self.assertEqual(prusa.said(), [])
        await self.ask("look")
        await self.ask("resume", machines=["prusa"])
        await self.until(lambda: prusa.moving, 30)

    async def test_the_button_names_whom_it_is_for(self):
        """"Resume · Jacques" stood on it, and with that the Prusa, which nobody had reached, wasn't told to pause any more either:
        back on the network it printed on."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.switch_off()
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away"}, 5)
        await self.ask("look")
        told = await self.ask("resume", machines=["jacques"])
        self.assertTrue(told["on"])
        await self.until(lambda: robot.moving, 10)
        prusa.switch_on()
        await self.until(lambda: self.how()["prusa"] == "paused" and not prusa.moving, 15)
        self.assertEqual((robot.said(), prusa.said()), (["pause", "go on"], ["pause"]))

    async def test_nor_does_a_resume_of_all_that_stand_let_go_of_one_that_isn_t_reached(self):
        """(Without names: what an agent asks. The watch and the dashboard name them.)"""
        robot, prusa, resin = await self.robot(), await self.prusa(), await self.resin(job="")
        prusa.switch_off()
        resin.switch_off()     # (and that one was idle when it was last heard from: nobody waits for it)
        with mock.patch.object(freeze, "_last_heard", lambda mid: (mid != "branzino", time.time() - 60)):
            await self.ask("freeze")
            await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "away", "branzino": "quiet"}, 5)
            await self.ask("look")
            self.assertTrue((await self.ask("resume"))["on"])
            await self.until(lambda: robot.moving, 10)
            self.assertEqual((self.f.holds("jacques"), self.f.holds("prusa"), self.f.holds("branzino")), (False, True, False))
            prusa.switch_on()
            await self.until(lambda: self.how()["prusa"] == "paused", 15)
            # With nothing else that could go on, a resume is about those: Puck gives them up
            await asyncio.sleep(12)
            prusa.switch_off()
            self.f._drop(self.f.items["prusa"])
            self.f = freeze.FREEZER = freeze.Freezer()
            await self.ask("freeze", press="another", machines=["prusa"])
            await self.until(lambda: self.how() == {"prusa": "away"}, 5)
            await self.ask("look")
            self.assertFalse((await self.ask("resume"))["on"])

    async def test_what_is_only_for_its_own_button_goes_on_by_that(self):
        robot, prusa = await self.robot(), await self.prusa()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused before"}, 5)
        await self.ask("look")
        await self.ask("resume", machines=["prusa"])
        await self.until(lambda: prusa.moving, 60)
        self.assertEqual((robot.said(), self.f.holds("jacques")), (["pause"], True))

    async def test_nor_of_one_that_only_its_own_button_was_for(self):
        """(Without names.) On the screen: Jacques, and a print that was paused on purpose, which goes on by its own button only.
        Then Jacques' run is ended in his app, and that print is the only one left. "All" wasn't about it."""
        robot, prusa = await self.robot(), await self.prusa()
        prusa.goes("paused")
        self.f.paused("prusa", str(prusa.id), "a voice")
        await self.ask("freeze")
        await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "paused before"}, 5)
        await asyncio.sleep(12)
        ticket = (await self.ask("look"))["ticket"]
        robot.ends("stopped")
        await self.until(lambda: self.f.look_in() is not None and [it.id for it in self.f.would_go()] == ["prusa"], 5)
        await self.ask("resume", ticket=ticket)
        await asyncio.sleep(4)
        self.assertEqual((robot.said(), prusa.said(), self.f.on), (["pause"], [], False))   # (paused, as before the freeze)
        await self.ask("look")
        await self.ask("resume")    # (seen as it is now, it is)
        await self.until(lambda: prusa.moving, 60)

    async def test_a_kill_is_for_the_jobs_that_were_on_the_screen(self):
        """With Jacques the only one that could be ended a print began, and was frozen; the button that was being held down
        ended both."""
        for only in ([], ["jacques", "prusa"]):
            with self.subTest(only=only):
                self.f = freeze.FREEZER = freeze.Freezer()
                robot, prusa = await self.robot(), await self.prusa(job="")
                prusa.start("cable_clip", after_s=9)     # (getting ready: it says that it is idle)
                await self.ask("freeze", press=f"press {only}")
                await self.until(lambda: self.how() == {"jacques": "paused", "prusa": "nothing"}, 5)
                await asyncio.sleep(7)
                await self.ask("look")
                await self.until(lambda: self.how()["prusa"] == "paused", 5)
                await self.ask("kill", machines=only)
                await self.until(lambda: self.how() == {"jacques": "ended", "prusa": "paused"}, 30)
                self.no_stop(prusa)
                for mid in ("jacques", "prusa"):
                    self.f._drop(self.f.items[mid])
                    machines.remove(mid)

    async def test_nor_for_the_next_one_on_the_same_machine(self):
        """...whether Puck has seen by then that it is another one, or not yet."""
        for looked in (True, False):
            with self.subTest(looked=looked):
                self.f = freeze.FREEZER = freeze.Freezer()
                prusa = await self.prusa()
                await self.ask("freeze", press=f"press {looked}")
                await self.until(lambda: self.how() == {"prusa": "paused"}, 5)
                await asyncio.sleep(12)
                await self.ask("look")
                prusa.goes("stopped")
                prusa.start("the next one")
                prusa.goes("paused")
                if looked:
                    await asyncio.sleep(freeze.LOOK_IN_S)
                    await self.f.looked(1)
                    self.assertEqual((await self.ask("kill", status=409))["error"], red_button.NOTHING_TO_END)
                else:
                    await self.ask("kill")
                await asyncio.sleep(5)
                self.no_stop(prusa)

    async def test_the_ticket_of_the_longest_list_there_can_be(self):
        for n in range(red_button.MOST_MACHINES):
            self.enrol(id=f"machine-number-{n:02}-of-the-lab", called=f"number {n}", kind="opentrons", address="127.0.0.1:1", aliases=())
        its = {f"machine-number-{n:02}-of-the-lab": n for n in range(red_button.MOST_MACHINES)}
        self.f.items = {mid: freeze.Held(mid, f"number {n}", "opentrons", want="hold", done=True, how="paused", ours=True, job=f"run-{n}",
                                         sent_there=n % 2 > 0) for mid, n in its.items()}
        self.f.all = True
        ticket = red_button.TICKETS.new("somebody")
        self.assertLess(len(ticket), red_button.LONGEST_TICKET)
        shown = red_button.TICKETS.take("somebody", ticket)
        self.assertEqual((shown.goes, shown.alone), (tuple(its)[::2], tuple(its)[1::2]))
        self.assertEqual(shown.ends, self.f.can_end())
        self.assertEqual((len(shown.ends), len(set(shown.ends.values()))), (len(its), len(its)))

    async def test_one_that_is_late_lets_nothing_go_on(self):
        await self.frozen()
        ticket = self.last["ticket"]
        await asyncio.sleep(red_button.TICKET_S + 1)
        self.assertEqual((await self.ask("resume", ticket=ticket, status=409))["error"], red_button.TOO_LATE)
        await self.ask("kill", ticket=ticket, status=409)
        await self.stays()

    async def test_one_from_before_somebody_pressed_again(self):
        """The hand is on "Resume" as somebody else sees the danger, and presses."""
        await self.frozen()
        ticket = self.last["ticket"]
        self.f.freeze("the dashboard")
        await self.ask("resume", ticket=ticket, status=409)
        await self.stays()

    async def test_somebody_else_s_or_one_made_up(self):
        await self.frozen()
        await self.ask("look", key="", device="somebody")
        theirs = self.last["ticket"]
        for ticket in (theirs, "", None, 7, "a-b-c", "0-0-0", "é-1-2", theirs + "0", "x" * 5000, ["a"], "zz-zz-" + "0" * 32):
            with self.subTest(ticket=str(ticket)[:20]):
                await self.ask("resume", ticket=ticket, status=409 if len(str(ticket)) < 4000 else 413)
        await self.stays()

    async def test_a_locked_watch_only_stops(self):
        await self.frozen()
        self.assertEqual((await self.ask("resume", locked=True, status=403))["error"], red_button.LOCKED)
        await self.ask("kill", locked=True, status=403)
        await self.stays()
        await self.ask("freeze", locked=True, press="more")
        self.assertTrue(self.f.on)

    async def test_what_was_signed_for_something_else_isn_t_a_yes(self):
        """What is overheard at home can be sent again, and not made into anything else."""
        await self.frozen()
        body = json.dumps({"do": "look"}).encode()
        proof = hmac.new(bytes.fromhex(KEY), b"red:" + WATCH.encode() + b"\n" + body, hashlib.sha256).hexdigest()
        await self.ask("resume", key="", headers={"X-Puck-Proof": proof}, status=403)
        await self.stays()

    async def test_the_answer_is_signed_for_this_question(self):
        await self.robot()
        for far in (False, True):
            await self.ask("look", far)
            self.assertEqual(self.sig, self.signed)
        await self.ask("look", headers={"X-Puck-Nonce": "short"})
        self.assertEqual(self.sig, "")
        await self.ask("resume", ticket="none", status=409)
        self.assertEqual(self.sig, self.signed, "a refusal is Puck's word too")

    async def test_what_makes_no_sense_is_refused_and_does_nothing(self):
        await self.frozen()
        for asked in ({"do": "melt"}, {"do": None}, {"do": ["freeze"]}, {"do": "resume", "machines": "prusa"}, {"do": "kill", "machines": [1]}):
            with self.subTest(asked=asked):
                await self.ask(status=400, **asked)
        for raw in (b"", b"[]", b"not json", b'"freeze"'):
            resp = await self.home.post("/puck/freeze", data=raw, headers={"Device-Id": WATCH})
            self.assertEqual(resp.status, 400)
        await self.stays()


class Starting(Button):
    async def test_puck_takes_up_what_was_frozen_and_leaves_no_press_behind(self):
        """The start and the end of the server itself, with everything else it does then left out."""
        robot = await self.robot()
        self.f.freeze("the watch")
        await self.until(lambda: self.how() == {"jacques": "paused"})
        await asyncio.sleep(0.5)
        with mock.patch.object(freeze, "FREEZER", freeze.Freezer()):
            app = app_mod.build_app(self.ctx, warm_up=False)
            freeze.FREEZER.take_up()
            self.assertTrue(machines.frozen("jacques"))
            self.assertEqual((await red_button.carried_out({"do": "look"}, "the watch", WATCH, True))["title"], "Freezing", "its arm ends the move")
            # (Kept by the clock on the wall, which stands still beside this one: so it isn't ten seconds sharp.)
            await self.until(lambda: freeze.FREEZER.told()["title"] == "Frozen", 40)
            self.assertEqual((await red_button.carried_out({"do": "look"}, "the watch", WATCH, True))["title"], "Frozen")
            prusa = await self.prusa()
            prusa.delay = 0.4
            freeze.FREEZER.freeze("the watch")   # ...and Puck is told to end in the same moment
            for ended in app.on_shutdown:
                await ended(app)
            self.assertEqual(prusa.said(), ["pause"])
            self.assertEqual(robot.said(), ["pause"])


if __name__ == "__main__":
    unittest.main()
