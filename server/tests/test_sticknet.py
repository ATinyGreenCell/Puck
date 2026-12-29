"""What all the sticks are to run, and how each comes to run it with nobody seeing to that one (machines/sticknet.py): several
of each type of board, and several types. Against sticks that are a few lines of Python (test_stickware.py); the real one's
program is updated this way in stick/test/test_stick_update.py."""

import asyncio
import itertools
import json
import os
import threading
import time
from unittest import mock

import test_stickware
from puck_server import machines
from puck_server.machines import sticknet, sticks, stickware
from puck_server.machines.stickware import NoUpdate, read_image
from test_stickware import program

OTHER = "p4-other"


class Net(test_stickware.Sticks):
    async def asyncSetUp(self):
        for where, what, value in ((sticknet, "SETTLE_S", 0.0), (sticknet, "QUIET_S", 0.05), (sticknet, "LOOK_S", 0.01),
                                   (sticknet, "FOLLOW_S", 0.4), (sticknet, "AGAIN_S", 0.2), (sticknet, "AWAY_S", 1.0),
                                   (sticks, "TELL_AGAIN_S", 0.3)):
            p = mock.patch.object(where, what, value)
            p.start()
            self.addCleanup(p.stop)
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await self.hub.let_go()
        await super().asyncTearDown()

    @property
    def net(self):
        return sticknet.of(self.hub)

    async def send(self, *images):
        for image in images:
            await sticknet.take(image.data, self.told.append, self.hub)

    async def put(self, *images):
        """As tools/puck machines sticks-update does."""
        await self.send(*images)
        return await sticknet.take(json.dumps({"builds": [i.build for i in images]}).encode(), self.told.append, self.hub)

    async def off(self, stick):
        """Its power."""
        i = next(i for i, t in enumerate(self.lives) if t.get_name() == stick.name)
        self.lives.pop(i).cancel()
        await self.until(lambda: stick.name not in self.hub.conns)

    def on(self, stick, started="power", **why):
        """Its power, and why it started last, if it has gone on without Puck since."""
        if stick.trial:                                    # (one on trial makes way at the next start, whatever that is from)
            stick.trial, stick.not_kept, stick.runs = False, stick.runs.build, stick.before
        stick.starts_for(started, **why)
        self.lives.append(asyncio.create_task(stick.live(), name=stick.name))

    async def another(self, name, **kw):
        stick = await super().another(name, **kw)
        self.lives[-1].set_name(name)
        return stick

    async def puck_starts_again(self):
        port = int(self.url.split(":")[2].split("/")[0])
        await self.hub.let_go()
        await self.runner.cleanup()
        self.hub = sticks.Hub()
        await self.serve(port)

    async def there(self, *sticks):
        """Until each is connected, and has said how it is."""
        await self.until(lambda: all((c := self.hub.conns.get(s.name)) and c.about for s in sticks))

    def said(self, name):
        conn = self.hub.conns.get(name)
        return sticknet.said(sticknet.read(), name, conn and conn.about, self.net.here())

    def counted(self, name, image=None):
        """How often that program is held to have failed on this one."""
        return sticknet.read()["not_kept"].get((image or self.new).build, {}).get(name, {"times": 0})["times"]

    async def quiet(self, seconds=0.5):
        """Long enough for whatever would be given to be given."""
        await asyncio.sleep(seconds)


class ForAllOfThem(Net):
    async def test_each_is_given_its_own_one_after_another(self):
        shelf = await self.another("shelf")
        attic, old_one = await self.another("attic", rev=103), await self.another("attic-2", rev=103)
        cellar = await self.another("cellar", more={"board": OTHER})
        nobodys = await self.another("shed", more={"board": "p4-third"})
        new = read_image(program("1.2.0"))
        early = read_image(program("1.2.0", revisions=(100, 199)))
        other = read_image(program("1.2.0", board=OTHER))
        how = await self.put(new, early, other)
        self.assertEqual([s.runs for s in (self.stick, shelf, attic, old_one, cellar)], [new, new, early, early, other])
        self.assertEqual((nobodys.runs.version, nobodys.asked), ("1.1.0", []))
        self.assertEqual(how, "attic: it runs 1.2.0; attic-2: it runs 1.2.0; bench: it runs 1.2.0; cellar: it runs 1.2.0; "
                              "shed: there is no program for a p4-third with an esp32p4 v3.2 among the net's: "
                              "tools/puck-stick update --all makes one; shelf: it runs 1.2.0")
        self.assertEqual(sorted(k for k, _ in itertools.groupby(line.split(":")[0] for line in self.told)),
                         ["attic", "attic-2", "bench", "cellar", "shelf"])       # (none began before another was through)
        for s in (self.stick, shelf, attic, old_one, cellar):
            self.assertEqual((s.asked.count("install"), s.asked[-1]), (1, "keep"))

    async def test_one_that_is_off_is_given_it_when_it_is_back(self):
        """However long that is, and whether or not Puck was started again meanwhile."""
        shelf = await self.another("shelf")
        await self.off(shelf)
        how = await self.put(self.new)
        self.assertIn("bench: it runs 1.2.0", how)
        self.assertIn("shelf: it gets 1.2.0 by itself, as soon as it is there again", how)
        await self.puck_starts_again()
        self.on(shelf)
        await self.until(lambda: shelf.asked[-1:] == ["keep"])
        self.assertEqual(shelf.runs, self.new)
        late = await self.another("late")                  # (and one that nobody knew of then)
        await self.until(lambda: late.asked[-1:] == ["keep"])
        self.assertEqual((late.runs, self.stick.asked.count("install")), (self.new, 1))

    async def test_a_program_that_one_does_not_keep_is_given_to_no_other(self):
        shelf = await self.another("shelf")
        self.stick.becomes = shelf.becomes = {"1.2.0": "crash"}
        with self.assertRaisesRegex(NoUpdate, r"bench: it didn't keep 1\.2\.0: it crashed .*; shelf: 1\.2\.0 is given to nobody "
                                              r"else, because bench didn't keep it: it crashed"):
            await self.put(self.new)
        for again in (False, True):
            if again:
                await self.puck_starts_again()
                await self.until(lambda: len(self.hub.conns) == 2 and all(c.about for c in self.hub.conns.values()))
            await self.quiet()
            self.assertEqual((self.stick.runs, shelf.runs, self.stick.asked.count("install"), shelf.asked),
                             (self.old, shelf.before, 1, []))
        better = read_image(program("1.2.1"))              # (it stands against that one alone)
        await self.put(better)
        self.assertEqual((self.stick.runs, shelf.runs), (better, better))

    async def test_one_that_did_not_get_through_to_puck_is_given_it_again(self):
        """The router was off just then, say: that would have ended it for every stick, and for good."""
        shelf = await self.another("shelf")
        self.stick.becomes = {"1.2.0": ["restart", ""]}
        with self.assertRaisesRegex(NoUpdate, r"bench: it didn't keep 1\.2\.0: it didn't get through to Puck for long enough\. "
                                              r"it gets 1\.2\.0 by itself, .*; shelf: it runs 1\.2\.0"), \
                mock.patch.object(sticknet, "AGAIN_S", 1.0):
            await self.put(self.new)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        await self.until(lambda: not any(sticknet.read()["not_kept"].values()))
        self.assertEqual((self.stick.runs, shelf.runs, self.stick.asked.count("install")), (self.new, self.new, 2))

    async def test_and_no_more_than_three_times_nor_by_a_third_stick(self):
        shelf, attic = await self.another("shelf"), await self.another("attic")
        self.stick.becomes = shelf.becomes = {"1.2.0": "restart"}
        with self.assertRaises(NoUpdate):
            await self.put(self.new)
        await self.until(lambda: 3 in (self.stick.asked.count("install"), shelf.asked.count("install")))
        await self.quiet(1.0)
        self.assertEqual((sorted((self.stick.asked.count("install"), shelf.asked.count("install"))), attic.asked), ([2, 3], []))
        self.assertRegex(sticknet.said(sticknet.read(), "attic", one_about(self, "attic")),
                         "1.2.0 is given to nobody else, because (bench|shelf) didn't keep it: it didn't get through")

    async def test_one_that_crashes_after_it_was_kept_is_not_given_it_over_and_over(self):
        """The stick goes back by itself after three crashes in a row, and says that it restarted, or, later, that it had
        no power."""
        for name, started, puck_away in (("bench", "restart", False), ("shelf", "power", True)):
            with self.subTest(started):
                one = self.stick if name == "bench" else await self.another(name)
                new = read_image(program("1.2.0" if name == "bench" else "1.3.0"))
                await self.put(new)
                self.assertEqual(one.runs, new)
                if puck_away:
                    await self.off(self.stick)
                    await self.off(one)
                one.runs, one.not_kept = self.old, new.build
                if puck_away:
                    self.on(one)
                else:
                    one.starts_for(started, "the program before crashed or hung 3 times in a row", ran=new)
                    await self.hub.conns[name].ws.close()
                await self.until(lambda name=name: name in self.hub.conns and (one_about(self, name) or {}).get("not_kept"))
                await self.quiet()
                self.assertEqual((one.runs, one.asked.count("install")), (self.old, 1))
                self.assertIn(f"it didn't keep {new.version}: ", sticknet.said(sticknet.read(), name, one_about(self, name)))

    async def test_one_with_nothing_on_it_is_the_first_to_try_it(self):
        """And not the one with a lamp in its machine that nobody makes any more."""
        spare = await self.another("spare", devices=[], becomes={"1.2.0": "crash"})
        with self.assertRaisesRegex(NoUpdate, "bench: 1.2.0 is given to nobody else, because spare didn't keep it"):
            await self.put(self.new)
        self.assertEqual((self.stick.asked, spare.asked.count("install")), ([], 1))

    async def test_where_another_keeps_it_the_one_that_does_not_is_left_alone(self):
        shelf, attic = await self.another("shelf", becomes={"1.2.0": "hang"}), await self.another("attic")
        with self.assertRaisesRegex(NoUpdate, "attic: it runs 1.2.0; bench: it runs 1.2.0; shelf: it didn't keep 1.2.0: it hung"):
            await self.put(self.new)
        await self.quiet()
        self.assertEqual((self.stick.runs, shelf.runs.version, attic.runs), (self.new, "1.1.0", self.new))
        self.assertEqual(shelf.asked.count("install"), 1)

    async def test_a_dip_in_the_power_of_one_is_not_held_against_the_program(self):
        shelf = await self.another("shelf")
        await self.off(shelf)
        self.stick.becomes = {"1.2.0": "low power"}
        with self.assertRaisesRegex(NoUpdate, "bench: it didn't keep 1.2.0: the stick's power dipped.*shelf: it gets 1.2.0"):
            await self.put(self.new)
        await self.until(lambda: sticknet.read()["not_kept"][self.new.build]["bench"]["times"] == 3)
        self.stick.becomes = {}                            # (its supply is a better one by now, and that is a bit late)
        await self.quiet(1.0)
        self.on(shelf)
        await self.until(lambda: shelf.asked[-1:] == ["keep"])
        self.assertEqual((self.stick.runs, shelf.runs, self.stick.asked.count("install")), (self.old, self.new, 3))

    async def test_what_did_not_get_through_is_tried_again_by_itself(self):
        self.stick.cut_at = [0] * 4                        # (three tries make one)
        how = await self.put(self.new)
        self.assertIn("bench: it gets 1.2.0 by itself", how)
        self.assertTrue(any("not now: it didn't get through, 3 times" in t for t in self.told), self.told)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        self.assertEqual(self.stick.runs, self.new)

    async def test_nor_does_a_power_cut_stand_against_it_whenever_it_comes(self):
        """On trial, with Puck away as well: they were both without power."""
        with mock.patch.object(sticks, "KEEP_AFTER_S", 5.0):
            asked = asyncio.create_task(self.put(self.new))
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            asked.cancel()
            await self.off(self.stick)
            await self.puck_starts_again()
        self.on(self.stick)
        self.assertEqual((self.stick.not_kept, self.stick.runs), (self.new.build, self.old))
        await self.until(lambda: self.stick.asked.count("begin") == 2)
        self.assertEqual(self.counted("bench"), 0)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        self.assertEqual((self.stick.runs, self.stick.asked.count("install")), (self.new, 2))

    async def test_one_that_went_back_while_puck_was_away_is_not_given_it_again(self):
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])        # (not the first to try it)
        await self.off(self.stick)
        await self.off(shelf)
        await self.put(self.new)
        self.stick.not_kept = self.new.build
        self.on(self.stick, "crash", ran=self.new)
        await self.until(lambda: self.counted("bench"))    # (all come back at about the same time, and SETTLE_S is for that)
        self.on(shelf)
        await self.there(self.stick, shelf)
        await self.quiet()
        self.assertEqual((self.stick.asked, shelf.asked, self.counted("bench")), ([], [], 3))
        self.assertIn("because bench didn't keep it: it crashed", self.said("shelf"))


def one_about(case, name):
    return case.hub.conns[name].about


class WhoseDoingItWas(Net):
    """The program from before runs again, for weeks maybe, and says at each start which one it is there instead of. (What it
    did in that time was held against the new one, and then nobody was given that any more: the review of 2026-12-28.)"""

    async def cut_on_trial(self, new):
        """The power goes, for the stick and for Puck, as the stick tries the new one."""
        with mock.patch.object(sticks, "KEEP_AFTER_S", 5.0):
            asked = asyncio.create_task(self.put(new))
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            asked.cancel()
            await asyncio.gather(asked, return_exceptions=True)
            await self.off(self.stick)
            await self.puck_starts_again()

    async def test_nothing_that_the_old_one_does_until_puck_is_back(self):
        """Puck's disk is unlocked by hand after a power cut, and that can be the next morning."""
        shelf = await self.another("shelf")
        ways = [(says, how) for says in (True, False) for how in (
            ("power", ""), ("restart", "half an hour without Puck"), ("restart", "ten minutes off the network"), ("crash", ""),
            ("hang", "a cancelled USB transfer never came back"), ("low power", ""))]
        for n, (says, (started, why)) in enumerate(ways):
            with self.subTest(started=started, why=why, says_what_ran=says):
                new = read_image(program(f"1.{n + 2}.0"))
                self.stick.says_ran = says                 # (one from before 1.5.0 doesn't)
                await self.off(shelf)
                await self.cut_on_trial(new)
                with mock.patch.object(sticknet, "SETTLE_S", 60):              # (nothing is given meanwhile)
                    for _ in range(3):                     # (what it says at each start isn't news each time)
                        self.on(self.stick, started, why=why)
                        await self.there(self.stick)
                        self.assertLess(self.counted("bench", new), 2)
                        await self.off(self.stick)
                self.on(self.stick, started, why=why)
                self.on(shelf)
                await self.until(lambda new=new: self.stick.runs == shelf.runs == new and not self.stick.trial and not shelf.trial)

    async def test_what_the_new_one_did_counts_once_for_each_start(self):
        """And not each time that its connection comes and goes."""
        await self.off(self.stick)
        await self.put(self.new)
        with mock.patch.object(sticknet, "SETTLE_S", 60):  # (nothing is given meanwhile)
            for ran, why, counted in ((self.new, "it didn't get through to Puck for long enough", 1),
                                      (self.old, "half an hour without Puck", 1),
                                      (self.new, "it didn't get through to Puck for long enough", 2),
                                      (self.old, "the USB is stuck", 2)):
                self.stick.not_kept = self.new.build
                self.on(self.stick, "restart", why=why, ran=ran)
                for _ in range(3):
                    await self.there(self.stick)
                    conn = self.hub.conns["bench"]
                    self.assertEqual(self.counted("bench"), counted, why)
                    await conn.ws.close()
                    await self.until(lambda conn=conn: self.hub.conns.get("bench") is not conn)
                await self.there(self.stick)
                await self.off(self.stick)
            self.on(self.stick, "hang", why="the USB is stuck", ran=self.new)
            await self.there(self.stick)
            self.assertEqual(self.counted("bench"), 3)

    async def test_nor_what_the_old_one_does_as_it_is_given_it_again(self):
        """One from before 1.5.0 can't say who hung. Taken for the new one, that was refused for good, by all of them."""
        connection, do = self.stick.connection, self.stick.do
        news = (read_image(program(f"1.{n}.0")) for n in range(2, 99))
        for started, trouble in (("hang", "it hung"), ("restart", "the USB is stuck"), ("low power", "power dipped")):
            for says in (False, True):
                with self.subTest(started=started, says_what_ran=says):
                    new = next(news)
                    self.stick.says_ran, hangs = says, [True]

                    async def once(o, started=started, new=new, hangs=hangs):
                        if o["op"] == "install" and hangs:                     # (it told of an earlier trial all along)
                            hangs.clear()
                            self.stick.not_kept = new.build
                            self.stick.starts_for(started, "the USB is stuck" if started == "restart" else "", ran=self.stick.runs)
                            raise ConnectionError
                        return await do(o)

                    async def lost():
                        try:
                            return await connection()
                        except ConnectionError:
                            return None
                    self.stick.do, self.stick.connection = once, lost
                    self.told.clear()
                    asked = asyncio.create_task(self.put(new))
                    await self.until(lambda new=new: self.stick.runs == new and not self.stick.trial, 30)
                    await asyncio.gather(asked, return_exceptions=True)
                    self.assertEqual(any(trouble in t for t in self.told), not says or started == "low power", self.told)

    async def test_one_that_is_slow_to_come_back_from_its_trial_is_given_it_three_times_at_most(self):
        """It went back by itself, and Puck had stopped waiting for it by then: that counted for nothing, and it was given it
        again and again."""
        connection = self.stick.connection

        async def slowly():
            if self.stick.not_kept and not self.stick.trial:
                await asyncio.sleep(0.8)                   # (longer than Puck waits, below)
            return await connection()
        self.stick.connection, self.stick.becomes = slowly, {"1.2.0": "restart"}
        with mock.patch.object(stickware, "TRIAL_S", 0.4), mock.patch.object(sticknet, "AT_MOST_S", 0.4):
            await self.put(self.new)
            await self.until(lambda: self.counted("bench") == 3, 30)
            await self.quiet(5)
        self.assertEqual((self.stick.asked.count("install"), self.stick.runs), (3, self.old))

    async def test_a_reason_from_another_time_is_not_told_again(self):
        """Puck wanted it back and lost its connection at that moment, and then it was kept after all."""
        do, connection, self.stick.becomes = self.stick.do, self.stick.connection, {"1.2.0": "blind"}

        async def lost():
            try:
                return await connection()
            except ConnectionError:
                return "cut"

        async def cut(o):
            if o["op"] == "back":
                self.stick.becomes = {}                    # (it sees its machine, from now on)
                raise ConnectionError
            return await do(o)
        self.stick.do, self.stick.connection = cut, lost
        await self.put(self.new)
        self.assertEqual((self.stick.runs, self.hub.sent_back), (self.new, {}))


class OneAtATime(Net):
    async def on_trial(self):
        with mock.patch.object(sticks, "KEEP_AFTER_S", 5.0):
            asked = asyncio.create_task(self.put(self.new))
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            asked.cancel()
            await asyncio.gather(asked, return_exceptions=True)

    async def test_also_when_puck_starts_again_in_the_middle(self):
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])        # (not the first)
        await self.on_trial()
        with mock.patch.object(sticks, "KEEP_AFTER_S", 1.5):
            await self.puck_starts_again()
            await self.there(self.stick, shelf)
            await self.quiet(1.0)
            self.assertEqual((self.stick.trial, shelf.asked), (True, []))
            self.stick.trial, self.stick.not_kept, self.stick.runs = False, self.new.build, self.old
            self.stick.starts_for("crash", ran=self.new)   # (after a minute, say)
            await self.hub.conns["bench"].ws.close()
            await self.quiet(3)
        self.assertEqual((shelf.asked, self.stick.asked.count("install")), ([], 1))
        self.assertIn("because bench didn't keep it: it crashed", self.said("shelf"))

    async def test_nor_before_the_one_that_was_given_it_is_back(self):
        """The new Puck has never seen that one."""
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])
        await self.on_trial()
        await self.off(self.stick)
        await self.puck_starts_again()
        await self.there(shelf)
        await self.quiet(3)
        self.assertEqual(shelf.asked, [])
        self.assertIn("bench hasn't come back from its new program", self.said("shelf"))
        self.on(self.stick)                                # (its power was off: that is nothing against it)
        await self.until(lambda: self.stick.asked[-1:] == shelf.asked[-1:] == ["keep"])

    async def test_one_that_never_comes_back_holds_the_others_up_for_a_day_at_most(self):
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])
        self.stick.becomes = {"1.2.0": "never"}
        with mock.patch.object(stickware, "TRIAL_S", 0.5):
            how = await self.put(self.new)
            self.assertTrue(any("it hasn't come back" in t for t in self.told), self.told)
            await self.quiet(3)
        self.assertEqual(shelf.asked, [])
        self.assertIn("shelf: ", how)
        self.assertIn("bench hasn't come back from its new program, and until it does no other is given one", self.said("shelf"))
        with mock.patch.object(sticknet, "NOT_BACK_S", 0.0):                   # (the day is over)
            await self.until(lambda: shelf.asked[-1:] == ["keep"])

    async def test_unless_another_has_kept_it_or_there_is_a_new_set(self):
        shelf, attic = [await self.another(n, devices=[test_stickware.ND, test_stickware.ND]) for n in ("shelf", "attic")]
        await self.off(attic)
        shelf.becomes = {"1.2.0": "never"}
        with mock.patch.object(stickware, "TRIAL_S", 0.5):
            await self.put(self.new)
        self.assertEqual(sticknet.read()["giving"]["stick"], "shelf")
        self.net.net["giving"]["at"] -= 3600               # (an hour later, and bench works with it)
        self.on(attic)
        await self.until(lambda: attic.asked[-1:] == ["keep"])

    async def test_nor_with_a_new_set(self):
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])
        self.stick.becomes = {"1.2.0": "never"}
        with mock.patch.object(stickware, "TRIAL_S", 0.5):
            await self.put(self.new)
        self.assertEqual(shelf.asked, [])
        await self.put(self.new)                           # (the same once more: somebody wants it now)
        self.assertEqual(shelf.runs, self.new)
        after = read_image(program("1.3.0"))
        await self.put(after)
        self.assertEqual(shelf.runs, after)

    async def test_nor_when_that_comes_in_the_middle_and_puck_starts_again(self):
        """Forgotten with the old set, nobody waited any more for the one that was trying it."""
        shelf = await self.another("shelf", devices=[test_stickware.ND, test_stickware.ND])
        with mock.patch.object(sticks, "KEEP_AFTER_S", 5.0):
            asked = [asyncio.create_task(self.put(self.new))]
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            asked.append(asyncio.create_task(self.put(self.new)))
            await asyncio.sleep(0.1)
            for a in asked:
                a.cancel()
            await asyncio.gather(*asked, return_exceptions=True)
        await self.off(self.stick)
        await self.puck_starts_again()
        await self.there(shelf)
        await self.quiet(3)
        self.assertEqual(shelf.asked, [])
        self.on(self.stick)
        await self.until(lambda: self.stick.asked[-1:] == shelf.asked[-1:] == ["keep"])

    async def test_nor_while_one_tries_what_it_was_given_by_the_puck_before(self):
        """By hand: that isn't written down."""
        shelf, mine = await self.another("shelf"), program("1.3.0")
        await self.off(shelf)
        with mock.patch.object(sticks, "KEEP_AFTER_S", 1e6), mock.patch.object(stickware, "TRIAL_S", 1e6):
            asked = asyncio.create_task(stickware.update_with(mine)("bench", self.told.append, self.hub))
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            asked.cancel()
            await asyncio.gather(asked, return_exceptions=True)
            await self.puck_starts_again()
            await self.there(self.stick)
            self.on(shelf)
            await self.there(shelf)
            asked = asyncio.create_task(self.put(self.new))
            await self.quiet(3)
            self.assertEqual((self.stick.trial, shelf.asked), (True, []))
            with mock.patch.object(stickware, "TRIAL_S", 3.0):                 # (no trial takes longer: it hangs there)
                await self.until(lambda: shelf.asked[-1:] == ["keep"] or shelf.trial)
            asked.cancel()
            await asyncio.gather(asked, return_exceptions=True)

    async def test_nor_while_one_is_given_another_by_hand(self):
        shelf = await self.another("shelf")
        both, asked = [], asyncio.create_task(stickware.update_with(program("1.3.0"))("bench", self.told.append, self.hub))
        await self.until(lambda: "begin" in self.stick.asked)
        do = shelf.do

        async def when(o):
            both.append(self.stick.asked[-1:] != ["keep"])
            return await do(o)
        shelf.do = when
        await self.put(self.new)
        await asked
        await self.until(lambda: shelf.asked[-1:] == ["keep"])
        self.assertEqual((self.stick.runs.version, shelf.runs, any(both)), ("1.3.0", self.new, False))


class NobodyIsDisturbed(Net):
    async def test_it_waits_until_nobody_needs_the_machine(self):
        conn = self.hub.conns["bench"]
        conn.used = time.monotonic() + 60
        self.assertEqual(await self.put(self.new),
                         "bench: it gets 1.2.0 by itself, as soon as its machine isn't needed for a moment")
        self.assertEqual(self.stick.asked, [])
        conn.used = 0.0
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])

    async def test_nor_while_everything_is_frozen_or_puck_stands_down(self):
        for what in ("frozen", "standing_down"):
            with self.subTest(what):
                new = read_image(program("1.2.0" if what == "frozen" else "1.3.0"))
                with mock.patch.object(machines, what, lambda *a: True), mock.patch.object(sticknet, "FOLLOW_S", 60):
                    before = time.monotonic()
                    self.assertIn("by itself", await self.put(new))         # (and that is said at once)
                    self.assertLess(time.monotonic() - before, 10)
                    await self.quiet(0.3)
                    self.assertNotEqual(self.stick.runs, new)
                await self.until(lambda new=new: self.stick.runs == new and self.stick.asked[-1:] == ["keep"])

    async def test_nor_in_the_middle_of_a_run(self):
        cycler = machines.Machine(id="cycler", called="the cycler", kind="nanodrop", address="stick:bench/192.168.77.2:7000")
        busy = [True]

        async def how(m, quiet=False):
            return machines.Reading([], busy=busy[0])
        with mock.patch.object(machines, "read", lambda: [cycler]), mock.patch.object(machines, "status", how):
            self.assertIn("by itself", await self.put(self.new))
            self.assertIn("bench: not now: the cycler is in the middle of something. It is tried again by itself", self.told)
            self.assertEqual(self.stick.asked, [])         # (not even sent: the flash of a stick is written to for that)
            busy[0] = False
            await self.until(lambda: self.stick.asked[-1:] == ["keep"])

    async def test_nor_when_that_begins_as_the_program_is_on_its_way(self):
        """It takes a minute or two to get there, and then the stick starts again: somebody pressed the red button in that time,
        or measured a blank, and the sample is next."""
        do, at = self.stick.do, {}

        async def when(o):
            at.setdefault(o["op"], time.monotonic())
            return await do(o)
        self.stick.do = when
        for n, what in enumerate(("frozen", "standing_down", "used")):
            with self.subTest(what), mock.patch.object(sticknet, "QUIET_S", 2.0):
                new, over = read_image(program(f"1.{n + 2}.0")), []

                def tell(text, what=what, over=over):
                    if "100% of it is there" in text:
                        over.append(time.monotonic() + 2.0)
                        if what == "used" and len(over) == 1:
                            self.hub.conns["bench"].used = time.monotonic()
                self.hub.conns["bench"].used = float("-inf")
                at.clear()
                self.net.tellers.add(tell)
                held = mock.patch.object(machines, what, lambda *a, over=over: bool(over) and time.monotonic() < over[0]) \
                    if what != "used" else mock.patch.object(sticknet, "AGAIN_S", 0.2)
                with held:
                    asked = asyncio.create_task(self.put(new))
                    await self.until(lambda new=new: self.stick.runs == new and self.stick.asked[-1:] == ["keep"], 10)
                    await asked
                self.net.tellers.discard(tell)
                self.assertGreaterEqual(at["install"], over[0])

    async def test_pucks_own_look_at_the_machine_there_does_not_count_as_using_it(self):
        """It asks how that is before every update: "just used", said that."""
        conn, m = self.hub.conns["bench"], machines.Machine(id="nd", called="the NanoDrop", kind="nanodrop", address="stick:bench")

        class Asks:
            async def status(_, m, secret):
                await asyncio.to_thread(sticks._asked, self.hub, conn, "bench", "usb", "open", 100)
                return machines.Reading([])
        with mock.patch.object(machines, "_adapter", lambda kind: Asks()), \
                mock.patch.object(sticks.Conn, "request", mock.AsyncMock(return_value={"ok": True})):
            for quiet in (True, False):
                before = conn.used
                self.assertTrue((await machines.status(m, quiet=quiet)).ok)
                self.assertEqual(conn.used == before, quiet)

    async def test_one_that_has_just_come_is_let_be_for_a_while(self):
        with mock.patch.object(sticknet, "SETTLE_S", 0.6):
            await self.off(self.stick)
            await self.put(self.new)
            self.on(self.stick)
            await self.until(lambda: "bench" in self.hub.conns)
            await asyncio.sleep(0.3)
            self.assertEqual(self.stick.asked, [])
            await self.until(lambda: self.stick.asked[-1:] == ["keep"])

    async def test_what_puck_does_there_counts_as_using_it(self):
        self.stick.devices = [test_stickware.ND]
        before = time.monotonic()
        conn = self.hub.conns["bench"]
        self.assertLess(conn.used, before)
        with mock.patch.object(sticks.Conn, "request", mock.AsyncMock(return_value={"ok": True})):
            await asyncio.to_thread(sticks._asked, self.hub, conn, "bench", "usb", "open", 100)
        self.assertGreaterEqual(conn.used, before)


class ForwardOnly(Net):
    async def test_one_with_something_newer_keeps_it(self):
        newer, same = read_image(program("1.10.0")), read_image(program("1.2.0", revisions=(300, 398)))
        shelf, attic = await self.another("shelf", runs=newer), await self.another("attic", runs=same)
        odd = await self.another("odd", runs=read_image(program("my own")))
        self.assertEqual(await self.put(self.new),
                         "attic: it runs 1.2.0, which is another than the net's by that number, and keeps it; bench: it runs "
                         "1.2.0; odd: it runs my own, which is one of its own, and keeps it; shelf: it runs 1.10.0, which is "
                         "newer than the net's, and keeps it")
        self.assertEqual([s.runs for s in (self.stick, shelf, attic)], [self.new, newer, same])
        self.assertEqual((shelf.asked, attic.asked, odd.asked), ([], [], []))

    async def test_one_that_was_given_another_by_name_keeps_that_until_the_next_of_all(self):
        mine = read_image(program("1.1.5"))
        await self.put(self.new)
        await stickware.update_with(mine.data)("bench", self.told.append, self.hub)
        self.assertEqual(self.stick.runs, mine)
        for _ in range(2):
            await self.quiet()
            self.assertEqual(self.stick.runs, mine)
            self.assertIn("1.1.5 was chosen for it by hand, and it keeps that until",
                          sticknet.said(sticknet.read(), "bench", one_about(self, "bench")))
            await self.puck_starts_again()
            await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].about)
        self.stick.becomes = {"1.1.7": "crash"}            # (nor is it given the net's when it doesn't keep another)
        with self.assertRaises(NoUpdate):
            await stickware.update_with(program("1.1.7"))("bench", self.told.append, self.hub)
        await self.quiet()
        self.assertEqual(self.stick.runs, mine)
        after = read_image(program("1.3.0"))
        await self.put(after)
        self.assertEqual(self.stick.runs, after)

    async def test_whatever_else_is_tried_on_it_by_name(self):
        """It keeps the one that was chosen for it before, and isn't given the net's instead."""
        mine, bad, other = (read_image(program(v, board=b)) for v, b in (("1.1.5", "p4-nano"), ("1.1.7", "p4-nano"), ("1.1.8", OTHER)))
        await self.put(self.new)
        await stickware.update_with(mine.data)("bench", self.told.append, self.hub)
        self.stick.becomes = {"1.1.7": "crash", "1.1.9": "crash"}
        for one in (bad, bad, read_image(program("1.1.9")), other, other):     # (the last is for another board, and isn't sent)
            with self.assertRaises(NoUpdate):
                await stickware.update_with(one.data)("bench", self.told.append, self.hub)
            await self.hub.conns["bench"].ws.close()       # (whatever has the net look again)
            await self.quiet()
            self.assertEqual(self.stick.runs, mine)

    async def test_nor_is_one_given_the_nets_that_was_sent_back_from_another(self):
        with mock.patch.object(sticknet, "QUIET_S", 1.0):
            self.hub.conns["bench"].used = time.monotonic() + 1000
            await self.put(self.new)                       # (its machine is in use all that time)
            await stickware.update_with(program("1.2.5"))("bench", self.told.append, self.hub)
            await stickware.back("bench", self.told.append, self.hub)
        await self.quiet(2)
        self.assertEqual(self.stick.runs, self.old)
        self.assertIn("1.1.0 was chosen for it by hand", self.said("bench"))

    async def test_one_that_was_sent_back_by_hand_stays_there(self):
        await self.put(self.new)
        await stickware.back("bench", self.told.append, self.hub)
        shelf = await self.another("shelf")
        await self.quiet()
        self.assertEqual((self.stick.runs, shelf.runs.version), (self.old, "1.1.0"))
        self.assertIn("didn't keep 1.2.0: it was sent back by hand",
                      sticknet.said(sticknet.read(), "bench", one_about(self, "bench")))
        self.assertIn("because bench didn't keep it", sticknet.said(sticknet.read(), "shelf", one_about(self, "shelf")))


class NoLongerThere(Net):
    """One stick's trouble holds the others up while it is there, and is given that program again. Then it is in nobody's way."""

    async def test_one_that_was_switched_off_since(self):
        shelf = await self.another("shelf")
        await self.off(shelf)
        self.stick.becomes = {"1.2.0": "blind"}            # (somebody has its plug out)
        with mock.patch.object(sticknet, "AGAIN_S", 5.0), mock.patch.object(sticknet, "AWAY_S", 2.0):
            with self.assertRaises(NoUpdate):
                await self.put(self.new)
            await self.until(lambda: self.counted("bench") == 2, 10)           # (and the third time is ten seconds from now)
            self.on(shelf)
            await self.there(shelf)
            await self.quiet()
            self.assertEqual(shelf.asked, [])
            self.assertIn("bench didn't keep 1.2.0, and is given it again before any other: it didn't see", self.said("shelf"))
            await self.off(self.stick)
            await self.until(lambda: shelf.asked[-1:] == ["keep"], 10)

    async def test_one_that_was_taken_off_the_net(self):
        shelf = await self.another("shelf")
        await self.off(shelf)
        self.stick.becomes = {"1.2.0": "crash"}
        with self.assertRaises(NoUpdate):
            await self.put(self.new)
        await self.off(self.stick)
        self.on(shelf)
        await self.there(shelf)
        await self.quiet()
        self.assertEqual(shelf.asked, [])
        sticks.set_stick_key("bench", None)                # (it broke)
        self.net.look()                                    # (as machines stick-remove has it done)
        await self.until(lambda: shelf.asked[-1:] == ["keep"])
        self.assertEqual(sticknet.read()["not_kept"], {self.new.build: {}})

    async def test_nor_is_another_board_by_that_name_what_the_first_one_was(self):
        self.stick.becomes = {"1.2.0": "crash"}
        with self.assertRaises(NoUpdate):
            await self.put(self.new)
        await self.off(self.stick)
        another = await self.another("bench")              # (its key is another one)
        await self.until(lambda: another.asked[-1:] == ["keep"])
        self.assertEqual(another.runs, self.new)

    async def test_nobody_is_taken_for_gone_because_of_a_slip_in_the_keys(self):
        shelf, mine = await self.another("shelf"), read_image(program("1.1.5"))
        await self.off(shelf)
        await stickware.update_with(mine.data)("bench", self.told.append, self.hub)
        before, keys = sticknet.read(), self.folder / "stick-keys.json"
        good = keys.read_text()
        for slip in (good.replace(",", "", 1), "", "[]"):
            with self.subTest(slip[:10]):
                keys.write_text(slip)
                self.net.look()
                self.assertEqual((sticknet.read(), self.net.net["by_name"]), (before, before["by_name"]))
        keys.write_text(good)


class AllOfItOrNone(Net):
    def files(self):
        folder = self.folder / "stick-programs"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    async def test_a_set_that_is_not_all_there_changes_nothing(self):
        await self.off(self.stick)
        await self.put(self.new)
        after, other = read_image(program("1.3.0")), read_image(program("1.3.0", board=OTHER))
        await self.send(after)                             # (and then the connection went)
        for builds in ([after.build, other.build], [], [after.build, after.build], ["../" + "a" * 13], [7], "x", None):
            with self.subTest(builds), self.assertRaises(ValueError):
                await sticknet.take(json.dumps({"builds": builds}).encode(), self.told.append, self.hub)
        for halfway in ("write_whole", "read_image"):      # (the power goes just before that)
            with self.subTest(halfway), mock.patch.object(sticknet, halfway, side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):
                self.net.put([after.build])
        await self.puck_starts_again()
        self.assertEqual([p.build for p in sticknet.programs(self.net.net)], [self.new.build])
        self.assertEqual(self.net.load(self.new.build).data, self.new.data)
        self.on(self.stick)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        self.assertEqual(self.stick.runs, self.new)

    async def test_what_is_no_longer_of_the_set_is_not_kept(self):
        await self.off(self.stick)
        await self.put(self.new)
        folder = self.folder / "stick-programs"
        (folder / "somebody's own.bin").write_bytes(b"x")
        (folder / ("0" * 16 + ".new")).write_bytes(b"half of one")
        after = read_image(program("1.3.0"))
        await self.put(after)
        self.assertEqual(self.files(), sorted([f"{after.build}.bin", "somebody's own.bin"]))
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    async def test_two_for_the_same_boards_are_no_set(self):
        one, two = read_image(program("1.2.0", revisions=(300, 399))), read_image(program("1.2.0", revisions=(0, 300)))
        with self.assertRaisesRegex(ValueError, "two programs for the same boards"):
            await self.put(one, two)

    async def test_one_that_went_bad_on_the_disk_is_sent_to_nobody(self):
        await self.off(self.stick)
        await self.put(self.new)
        path = self.folder / "stick-programs" / f"{self.new.build}.bin"
        data = bytearray(path.read_bytes())
        for what, wrong in (("a byte", bytes(data[:9000]) + b"\0\0\0" + bytes(data[9003:])), ("another's", self.old.data), ("gone", None)):
            with self.subTest(what):
                path.write_bytes(wrong) if wrong else path.unlink()
                self.told.clear()
                self.net.tellers.add(self.told.append)
                self.on(self.stick)
                await self.until(lambda: any("not now: " in t for t in self.told))
                self.assertEqual(self.stick.asked, [])
                await self.off(self.stick)
        await self.put(self.new)
        self.on(self.stick)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])

    async def test_what_is_kept_of_it_may_be_anything(self):
        """The file is read by the Puck after this one, and by a command. Neither stumbles, and the stick stays connected."""
        for text in ("", "[]", "7", '{"programs": 7, "seen": []}', '{"programs": [{"build": "x"}]}', "[" * 100_000,
                     '{"seen": {"bench": 7, "shelf": {"fw": "1"}}, "programs": [7]}'):
            with self.subTest(text[:40]):
                await self.off(self.stick)
                (self.folder / "stick-net.json").write_text(text)
                await self.puck_starts_again()
                self.on(self.stick)
                await self.until(lambda: "bench" in self.hub.conns and self.hub.conns["bench"].about)
                await self.quiet(0.1)
                self.assertIn("bench", self.hub.conns)
                self.assertEqual(sticknet.read()["seen"]["bench"]["build"], self.old.build)     # (and it is put right)

    async def test_nor_what_is_inside_it(self):
        await self.off(self.stick)
        await self.put(self.new)
        file = self.folder / "stick-net.json"
        for n, (what, value) in enumerate((
                ("not_kept", {self.new.build: {"bench": {"why": "x"}}}), ("not_kept", {self.new.build: ["bench"]}), ("not_kept", {"x": 7}),
                ("by_name", {"bench": 5}), ("by_name", {"bench": [7, None]}), ("giving", {"stick": 5}), ("giving", ["bench"]),
                ("giving", {"stick": "gone", "build": "x", "at": 0}), ("seen", {"bench": {**dict.fromkeys(sticknet.SEEN), "at": 0}}))):
            with self.subTest(what=what, value=value):
                self.hub.net = None
                file.write_text(json.dumps({**json.loads(file.read_text()), "seen": {}, what: value}))
                self.stick.runs, before = self.old, self.stick.asked.count("keep")
                self.on(self.stick)
                await self.until(lambda before=before: self.stick.asked.count("keep") > before)
                self.assertEqual(self.stick.runs, self.new)
                await self.off(self.stick)

    async def test_nor_is_it_begun_anew_when_it_cannot_be_read_just_now(self):
        """Taken for empty, it was written over with that, and what the sticks are to run was gone."""
        await self.off(self.stick)
        await self.put(self.new)
        await self.puck_starts_again()
        with mock.patch("pathlib.Path.read_text", side_effect=OSError(24, "Too many open files")), \
                self.assertRaises(OSError):
            sticknet.read()
        with mock.patch.object(sticknet, "read", side_effect=OSError(24, "Too many open files")), \
                self.assertLogs(sticks.log, "ERROR"):
            self.on(self.stick)
            await self.there(self.stick)
            await self.quiet(0.1)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])            # (looked at again by itself)
        self.assertEqual(self.stick.runs, self.new)

    async def test_the_same_one_sent_by_two_at_once(self):
        """Both wrote one file, and the first put it in its place half written by the second."""
        real, first, inside = os.fsync, threading.Event(), threading.Event()

        def fsync(fd):
            if not inside.is_set():
                inside.set()
                first.wait(2)
            real(fd)
        with mock.patch.object(os, "fsync", fsync):
            one = asyncio.create_task(asyncio.to_thread(self.net.stage, self.new))
            await asyncio.to_thread(inside.wait, 2)
            two = asyncio.create_task(asyncio.to_thread(self.net.stage, self.new))
            await asyncio.sleep(0.05)
            first.set()
            await asyncio.gather(one, two)
        self.assertEqual(self.files(), [f"{self.new.build}.bin"])
        self.assertEqual(self.net.load(self.new.build).data, self.new.data)

    async def test_what_became_of_another_set_is_not_told_of_this_one(self):
        """The next is there while a stick tries the one before, and doesn't keep that."""
        better = read_image(program("1.3.0"))
        with mock.patch.object(sticks, "KEEP_AFTER_S", 1.0):
            first = asyncio.create_task(self.put(self.new))
            await self.until(lambda: self.stick.trial and "bench" in self.hub.conns and self.hub.conns["bench"].about)
            second = asyncio.create_task(self.put(better))
            await asyncio.sleep(0.2)
            self.stick.trial, self.stick.not_kept, self.stick.runs = False, self.new.build, self.old
            self.stick.starts_for("crash", ran=self.new)
            await self.hub.conns["bench"].ws.close()
            done = await asyncio.gather(first, second, return_exceptions=True)
        self.assertEqual(self.stick.runs, better)
        self.assertEqual(done[1], "bench: it runs 1.3.0")

    async def test_the_same_set_once_more_is_tried_once_more(self):
        """Its supply is another one now, say. What it says of its last start is known, and doesn't count again."""
        self.stick.becomes = {"1.2.0": "crash"}
        with self.assertRaises(NoUpdate):
            await self.put(self.new)
        self.stick.becomes = {}
        self.hub.conns["bench"].used = time.monotonic() + 1000
        self.assertIn("by itself", await self.put(self.new))
        await self.hub.conns["bench"].ws.close()           # (and connects again, as it has been running all along)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        self.assertEqual(self.stick.runs, self.new)

    async def test_a_disk_that_is_full_as_one_connects_only_puts_it_off(self):
        """Nothing had Puck look again, for as long as that stick was connected and no other came."""
        await self.off(self.stick)
        await self.put(self.new)
        self.net.net["seen"]["bench"]["at"] -= 30 * 86400  # (a month later: when it was last there is to be written down)
        with mock.patch.object(sticknet, "write_whole", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs(sticks.log, "ERROR"):
            self.on(self.stick)
            await self.there(self.stick)
            await self.quiet(0.2)
            self.assertEqual(self.stick.asked, [])         # (nor is anything begun that couldn't be written down)
        await self.until(lambda: self.stick.asked[-1:] == ["keep"])
        await self.until(lambda: sticknet.read()["seen"]["bench"]["build"] == self.new.build)

    async def test_a_disk_that_is_full_costs_nobody_their_stick(self):
        """What the net has to write down is less than the connection it hears it over."""
        with mock.patch.object(sticknet, "write_whole", side_effect=OSError(28, "No space left on device")), \
                self.assertLogs(sticks.log, "ERROR"):
            shelf = await self.another("shelf")
            self.assertEqual(self.hub.conns["shelf"].devices, shelf.devices)
            await self.off(shelf)
        self.on(shelf)
        await self.until(lambda: "shelf" in sticknet.read()["seen"])

    async def test_nor_is_a_set_that_could_not_be_written_down_given_to_anybody(self):
        for where, what in (("write_whole", "OSError"), ("os.fsync", "OSError")):
            with self.subTest(where), mock.patch.object(*((sticknet, where) if where == "write_whole" else (os, "fsync")),
                                                        side_effect=OSError(28, "No space left on device")), \
                    self.assertRaises(OSError):
                await self.put(self.new)
        shelf = await self.another("shelf")                # (whose coming would have set it going)
        await self.quiet()
        self.assertEqual((self.stick.asked, shelf.asked, sticknet.programs(self.net.net)), ([], [], []))
        self.assertEqual(self.files(), [f"{self.new.build}.bin"])      # (whole, from the first try, and no half of one)
        await self.put(self.new)
        self.assertEqual((self.stick.runs, shelf.runs), (self.new, self.new))


class PucksName(Net):
    async def test_a_stick_is_told_what_pucks_machine_is_called(self):
        """So that it finds Puck should the router give that machine another address."""
        with mock.patch.object(sticks, "MY_NAME", "tiinyhost"):
            shelf = await self.another("shelf", more={"called": ""})
            await self.until(lambda: shelf.asked)
            knows = await self.another("knows", more={"called": "tiinyhost"})
            await self.quiet(0.2)
        self.assertEqual((shelf.asked, knows.asked, self.stick.asked), (["called"], [], []))    # (the last can't be told)

    def test_the_name_is_one_that_can_be_looked_for(self):
        for host, name in (("tiinyhost", "tiinyhost"), ("Tiiny.lan", "tiiny"), ("localhost", ""), ("localhost.localdomain", ""),
                           ("my_box", ""), ("-x", ""), ("", ""), ("x" * 64, "")):
            with mock.patch("socket.gethostname", lambda host=host: host):
                self.assertEqual(sticks._my_name(), name, host)
