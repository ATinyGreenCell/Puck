"""Commands Puck carries out itself (timers, stop, time): parsing, and the session talking to the
puck's own timer tools. The model must never be asked these: it can only claim to have done them."""

import asyncio
import json
import unittest

from puck_server import commands
from puck_server.commands import Command, _clean, parse, parse_duration_answer

import quick
import test_realtime
from test_realtime import ClosableWS, Mic, Recorder

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule

M, H = 60, 3600

CASES = [
    # (said, kind, seconds, label)
    ("Set a timer for thirty seconds.", "timer_set", 30, ""),
    ("Start a timer for thirty seconds.", "timer_set", 30, ""),
    ("Set a 10 minute timer for the gel.", "timer_set", 10 * M, "gel"),
    ("Set a 10-minute timer.", "timer_set", 10 * M, ""),
    ("set a timer for 1 hour 20 minutes", "timer_set", H + 20 * M, ""),
    ("Set a timer for one hour and twenty minutes", "timer_set", H + 20 * M, ""),
    ("Timer for five minutes.", "timer_set", 5 * M, ""),
    ("Five minute timer", "timer_set", 5 * M, ""),
    ("Start a timer for an hour and a half.", "timer_set", H + 30 * M, ""),
    ("Set a timer for two and a half minutes", "timer_set", 150, ""),
    ("Set a timer for a minute and a half", "timer_set", 90, ""),
    ("Set a timer for half an hour", "timer_set", 30 * M, ""),
    ("Set a timer for 2 minutes and 30 seconds", "timer_set", 150, ""),
    ("Set a timer for 1.5 hours", "timer_set", 90 * M, ""),
    ("Remind me in 20 minutes to check the plates.", "timer_set", 20 * M, "check the plates"),
    ("Remind me to flip the plates in 10 minutes.", "timer_set", 10 * M, "flip the plates"),
    ("Can you set a 45 minute timer for the digest?", "timer_set", 45 * M, "digest"),
    ("Please set a timer for 3 minutes", "timer_set", 3 * M, ""),
    ("Set a PCR timer for 2 hours.", "timer_set", 2 * H, "PCR"),
    ("Set a timer for 5 minutes called Gel A", "timer_set", 5 * M, "Gel A"),
    ("Count down from 90 seconds.", "timer_set", 90, ""),
    ("Set an alarm for 10 minutes", "timer_set", 10 * M, ""),
    ("Set a timer.", "timer_ask", 0, ""),
    ("Set a gel timer", "timer_ask", 0, "gel"),
    ("Cancel the timer.", "timer_cancel", 0, ""),
    ("Cancel the gel timer.", "timer_cancel", 0, "gel"),
    ("Stop the timer", "timer_cancel", 0, ""),
    ("How much time is left?", "timer_query", 0, ""),
    ("How long is left on the timer?", "timer_query", 0, ""),
    ("What timers do I have?", "timer_query", 0, ""),
    ("Check my timer.", "timer_query", 0, ""),
    ("Stop listening.", "stop", 0, ""),
    ("Stop whistling.", "stop", 0, ""),  # how the recognizer hears "stop listening" from the puck
    ("Stop.", "stop", 0, ""),
    ("Never mind.", "stop", 0, ""),
    ("Okay thanks, that's all.", "stop", 0, ""),
    ("Go to sleep, Puck.", "stop", 0, ""),
    ("Thank you, bye.", "stop", 0, ""),
    ("What time is it?", "time", 0, ""),
    ("What's the date today?", "date", 0, ""),
]

NOT_COMMANDS = [
    "How do I stop RNase degradation?",
    "How long should I digest for?",
    "How long should I set a timer for 5 minutes or 10?",
    "Should I set a timer for 30 minutes for the digest?",
    "Incubate for 30 minutes at 37 degrees, right?",
    "How many minutes do I spin the column?",
    "Thank you.",
    "Spin for 5 minutes",
    "stop the centrifuge after 10 minutes",
    "How do I record a noise floor?",
    "What's the molar mass of sodium chloride?",
]


class Parsing(unittest.TestCase):
    def test_commands(self):
        for said, kind, seconds, label in CASES:
            with self.subTest(said):
                cmd = parse(said)
                self.assertIsNotNone(cmd)
                self.assertEqual((cmd.kind, cmd.seconds, cmd.label), (kind, seconds, label))

    def test_the_flashlight_however_they_switch_it(self):
        """Five of twelve rewordings weren't understood, in the night's own practice (2027-01-01)."""
        for said in ("Shut off the flashlight.", "Shut the flashlight off.", "Turn that flashlight off.", "Turn off that flashlight.", "Cut the flashlight.",
                     "Off, flashlight.", "Put out the torch.", "Put the flashlight away.", "Can you shut off the red flashlight, please?", "Disable the flashlight."):
            self.assertEqual((parse(said).kind, parse(said).label.lower()), ("flashlight", "off"), said)
        for said, label in (("Turn that flashlight on.", "white"), ("On, flashlight.", "white"), ("Put on the flashlight.", "white"), ("Put the red flashlight on.", "red"),
                            ("Get me the flashlight.", "white")):
            self.assertEqual((parse(said).kind, parse(said).label), ("flashlight", label), said)
        for said in ("Don't shut off the flashlight.", "Did you shut off the flashlight?", "Shut off the flashlight in the microscope room.", "Put the flashlight",
                     "Put the flashlight on my shopping list.", "Write on the flashlight.", "On the flashlight.", "Cut the light exposure in half.", "Shut off the light."):
            self.assertNotEqual(getattr(parse(said), "kind", ""), "flashlight", said)

    def test_a_stutter_is_the_same_word_said_twice(self):
        """"White, white flashlight" could not be read at all, so it was guessed at, and Puck offered the
        red one instead -- to a scientist who had just had the red one on (2026-12-17)."""
        for said, kind, label in (("White, white flashlight.", "flashlight", "White"),
                                  ("Red, red flashlight.", "flashlight", "Red"),
                                  ("White, uh, flashlight.", "flashlight", "White"),
                                  ("White white flashlight.", "flashlight", "White"),
                                  ("Turn on the, the white flashlight.", "flashlight", "white"),
                                  ("Cancel the, the gel timer.", "timer_cancel", "gel")):
            with self.subTest(said):
                cmd = parse(said)
                self.assertIsNotNone(cmd, said)
                self.assertEqual((cmd.kind, cmd.label), (kind, label))
        self.assertEqual(parse("Set a, a timer for ten minutes.").seconds, 600)
        self.assertEqual(parse("Set a timer for for five minutes.").seconds, 300)

    def test_a_stutter_is_never_a_number(self):
        """Collapsing a repeated word turned "nine nine percent" into 9 percent, and "set brightness to
        nine nine" into brightness 9: a dark screen at a bench (2026-12-17 audit)."""
        for said, kept in (("zero point five five grams", "0.55"), ("nine nine percent ethanol", "nine nine"),
                           ("set brightness to nine nine", "nine nine"), ("one one thousand", "one one")):
            with self.subTest(said):
                self.assertIn(kept, _clean(said))
        self.assertIsNone(parse("set brightness to nine nine"), "unreadable, so it gets asked about")
        self.assertIsNone(parse("set the volume to five five"))

    def test_nor_the_words_that_really_are_said_twice(self):
        for said in ("had had enough", "very very cold", "bye bye", "no no", "that that plate"):
            with self.subTest(said):
                self.assertEqual(_clean(said), said)
        self.assertIn("it it's", _clean("that's it, it's a gel"), "the second is a different word")
        self.assertIn("er", _clean("what is Er"), "erbium, and they do ask what elements weigh")

    def test_all_timers(self):
        self.assertTrue(parse("Cancel all timers.").every)
        self.assertTrue(parse("Delete all my timers").every)

    def test_questions_are_left_to_the_model(self):
        for said in NOT_COMMANDS:
            with self.subTest(said):
                self.assertIsNone(parse(said))

    def test_answer_to_for_how_long(self):
        self.assertEqual(parse_duration_answer("5 minutes").seconds, 300)
        self.assertEqual(parse_duration_answer("For half an hour.").seconds, 1800)
        self.assertIsNone(parse_duration_answer("I think 5 minutes but maybe I should check the protocol"))
        self.assertIsNone(parse_duration_answer("What's the Tm of my primer?"))

    def test_spoken_durations(self):
        self.assertEqual(commands.say_duration(90), "1 minute 30 seconds")
        self.assertEqual(commands.say_duration(3600), "1 hour")
        self.assertEqual(commands.say_remaining(3725), "1 hour 2 minutes")
        self.assertEqual(commands.say_remaining(250), "4 minutes 10 seconds")
        self.assertEqual(commands.say_remaining(44.6), "45 seconds")

    def test_time_somewhere_else_is_that_places_time_or_an_honest_no(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 9, 12, 17, tzinfo=ZoneInfo("America/New_York"))
        cmd = parse("What time is it in France right now?")
        self.assertEqual((cmd.kind, cmd.place), ("time", "France"))
        self.assertEqual(commands.say_time(now, cmd.place), "It's 6:17 PM in France.")
        self.assertEqual(commands.say_time(now, parse("What time is it in the UK?").place),
                         "It's 5:17 PM in the UK.")
        self.assertEqual(commands.say_time(now, ""), "It's 12:17 PM.")
        self.assertTrue(commands.say_time(now, "Narnia").startswith("I don't know the time zone for Narnia"))
        self.assertEqual(parse("What time is it right now?").place, "")

    def test_a_city_with_its_country_and_time_lookups_use_our_clock(self):
        # 2026-12-13: "Paris, France" got "I don't know", and "look up the time zone for Paris" (heard
        # as "Paris Van") read 10:13 AM off a crawled web page while it was 7:19 PM in Paris.
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now = datetime(2026, 12, 13, 13, 19, tzinfo=ZoneInfo("America/New_York"))
        cmd = parse("What time is it in Paris, France?")
        self.assertEqual(commands.say_time(now, cmd.place), "It's 7:19 PM in Paris, France.")   # as they wrote it
        # 2026-12-14: "...in Paris, France, again?" took "paris france again" for the place.
        cmd = parse("What time is it in Paris, France, again?")
        self.assertEqual(commands.say_time(now, cmd.place), "It's 7:19 PM in Paris, France.")
        self.assertEqual(commands.say_time(now, parse("what time is it in tokyo japan").place), "It's 3:19 AM in tokyo japan.")
        self.assertEqual(parse("what's the date in Tokyo again").place, "Tokyo")
        for place in ("Tokyo Japan", "London, England", "Berlin Germany"):
            with self.subTest(place):
                self.assertNotIn("don't know", commands.say_time(now, place))
        for place in ("Paris, Texas", "Paris Van", "Springfield"):  # one known half is not enough
            with self.subTest(place):
                self.assertTrue(commands.say_time(now, place).startswith("I don't know the time zone"))
        for said in ("Look up the time zone for Paris Van.", "Look up the time in Tokyo, Japan.",
                     "Can you look up the local time in Berlin?"):
            with self.subTest(said):
                self.assertEqual(parse(said).kind, "time")
        self.assertEqual(parse("Look up the time zone database format.").kind, "lookup")

    def test_battery(self):
        for said in ("How's your battery?", "What's your battery level?", "How much battery do you have left?",
                     "Are you charging?"):
            with self.subTest(said):
                self.assertEqual(parse(said).kind, "battery")
        for said in ("How do I dispose of lithium batteries?", "My pipette battery is low"):
            with self.subTest(said):
                self.assertIsNone(parse(said))
        self.assertEqual(commands.say_power({"battery_present": False, "usb_power": True}),
                         "I don't have a battery: I'm running on USB power.")
        self.assertEqual(commands.say_power({"battery_present": True, "level": 80, "charging": True}),
                         "Battery at 80 percent, charging.")
        self.assertIn("Plug me in", commands.say_power({"battery_present": True, "level": 9}))

    def test_too_long_timers_are_refused_not_shortened(self):
        cmd = parse("Set a timer for 30 hours")
        self.assertEqual((cmd.kind, cmd.seconds), ("timer_too_long", 30 * H))

    def test_ambiguous_cancel_asks_which(self):
        value = {"cancelled": [], "ambiguous": True, "timers": [{"label": "gel"}, {"label": "PCR"}]}
        self.assertIn("Which one", commands.say_cancelled(value, Command("timer_cancel")))


class PuckWS(ClosableWS):
    """A fake puck that runs timer tools: answers tools/call over the same connection."""

    def __init__(self, tools=("self.timer.set", "self.timer.cancel", "self.timer.list"), timers=None):
        super().__init__()
        self.tools, self.timers, self.calls = set(tools), list(timers or []), []
        self.session = None

    async def send_str(self, s):
        await super().send_str(s)
        msg = json.loads(s)
        if msg.get("type") == "mcp" and msg["payload"].get("method") == "tools/call":
            payload = msg["payload"]
            name, args = payload["params"]["name"], payload["params"]["arguments"]
            self.calls.append((name, args))
            if name not in self.tools:
                reply = {"jsonrpc": "2.0", "id": payload["id"],
                         "error": {"code": -32602, "message": f"Unknown tool: {name}"}}
            else:
                if name == "self.timer.set":
                    self.timers.append({"label": args.get("label", ""), "remaining": args["seconds"]})
                    value = {"id": len(self.timers), "seconds": args["seconds"]}
                elif name == "self.timer.cancel":
                    value = self.cancel(args.get("label", ""), args.get("all", False))
                else:
                    value = {"timers": self.timers}
                reply = {"jsonrpc": "2.0", "id": payload["id"], "result": {
                    "content": [{"type": "text", "text": json.dumps(value)}], "isError": False}}
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.session.handle_text(
                    json.dumps({"type": "mcp", "payload": reply}))))


    def cancel(self, label, every):
        """Like puck_timers.cc: by exact label; unnamed = the ringing ones, else the only one."""
        if every:
            hit = self.timers
        elif label:
            hit = [t for t in self.timers if t["label"].lower() == label.lower()]
        else:
            hit = [t for t in self.timers if t.get("ringing")] or (self.timers if len(self.timers) == 1 else [])
            if not hit and len(self.timers) > 1:
                return {"cancelled": [], "ambiguous": True, "timers": self.timers}
        if len(hit) > 1 and label:
            return {"cancelled": [], "ambiguous": True, "timers": hit}
        self.timers = [t for t in self.timers if t not in hit]
        return {"cancelled": hit}


class TimersThroughThePuck(quick.Case):
    """Scripted mic audio through the real Session (loudness stands in for the voice detector)."""

    async def asyncSetUp(self):
        self.ws = PuckWS()
        self.mic = Mic()

    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle

    async def ask(self, said, ws=None, **ctx_kw):
        self.ws = ws or PuckWS()
        ctx = Recorder(text=said, **ctx_kw)
        s = self.session(ctx)
        self.ws.session = s
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        return ctx, s

    def said(self):
        return [o["text"] for _, k, o in self.ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_timer_is_set_on_the_puck_and_confirmed(self):
        ctx, _ = await self.ask("Set a timer for thirty seconds.")
        # an unnamed timer is named by its length, so "cancel the 30 second timer" finds it
        self.assertEqual(self.ws.calls, [("self.timer.set", {"seconds": 30, "label": "30 second"})])
        self.assertEqual(self.said(), ["Timer set for 30 seconds."])
        self.assertEqual(ctx.asked, [], "a timer request must never reach the model")

    async def test_old_firmware_says_it_cannot_rather_than_pretending(self):
        await self.ask("Set a timer for five minutes", ws=PuckWS(tools=()))
        self.assertEqual(self.said(), ["I can't set timers yet. They come with my next update."])

    async def test_no_answer_from_the_puck_is_reported_not_confirmed(self):
        ws = PuckWS()
        ws.send_str = ClosableWS.send_str.__get__(ws)  # swallows the call: no reply ever comes
        saved = test_realtime.session_mod.TOOL_WAIT_S
        test_realtime.session_mod.TOOL_WAIT_S = 0.2
        try:
            await self.ask("Set a timer for five minutes", ws=ws)
        finally:
            test_realtime.session_mod.TOOL_WAIT_S = saved
        self.assertTrue(self.said()[0].startswith("Sorry, I couldn't set that timer"))

    async def test_how_long_is_left(self):
        await self.ask("How much time is left?", ws=PuckWS(timers=[{"label": "gel", "remaining": 250}]))
        self.assertEqual(self.said(), ["The gel timer has 4 minutes 10 seconds left."])

    async def test_stop_listening_ends_the_session(self):
        ctx, s = await self.ask("Stop listening.")
        self.assertEqual(self.said(), ["Okay."])
        self.assertTrue(self.ws.closed, "the puck goes back to standby")
        self.assertEqual(ctx.asked, [])

    async def test_for_how_long_then_a_bare_duration(self):
        self.ws = PuckWS()
        ctx = Recorder(text="Set a gel timer")
        s = self.session(ctx)
        self.ws.session = s
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        ctx.stt.transcribe = lambda audio: "Five minutes."
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        self.assertEqual(self.said(), ["For how long?", "Timer set for 5 minutes: gel."])
        self.assertEqual(self.ws.calls, [("self.timer.set", {"seconds": 300, "label": "gel"})])

    async def test_no_update_reboot_while_a_timer_runs(self):
        ws = PuckWS(timers=[{"label": "", "remaining": 100}])
        ctx_kw = {}
        self.ws = ws
        ctx = Recorder(text="How do I store competent cells?", **ctx_kw)
        ctx.pending = {"app": True, "assets": None}
        s = self.session(ctx)
        ws.session = s
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        reboots = [o for _, k, o in ws.sent if k == "json" and o.get("type") == "system"]
        self.assertEqual(reboots, [], "a reboot could make the timer ring late")
        ws.timers.clear()
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)
        reboots = [o for _, k, o in ws.sent if k == "json" and o.get("type") == "system"]
        self.assertEqual(len(reboots), 1, "with no timer running, the update goes ahead")


if __name__ == "__main__":
    unittest.main()


class TheWakePhraseInFront(unittest.TestCase):
    """People say "Hey Puck" to the watch along with the question, and the recognizer writes it
    many ways. Every form here is from 661 real wake-word transcripts (2026-12-15)."""

    def test_as_it_is_heard(self):
        for said, meant in [
            ("A buck set a timer for ten seconds.", "set a timer for ten seconds."),
            ("Hey Puck, what business I D are you on?", "what business I D are you on?"),
            ("Tuck, look at look up the melting point of tungsten.", "look at look up the melting point of tungsten."),
            ("Hey Park, what time is it?", "what time is it?"),
            ("Yo puck, how many steps today?", "how many steps today?"),
            ("Hay Book, note that pUC19 is done.", "note that pUC19 is done."),
            ("Apak set a timer", "set a timer"),
            ("Puck Staphylococcus.", "Staphylococcus."),
            ("Hey Puck, hey Puck, set a timer", "set a timer"),
            ("A park, set a timer", "set a timer"),
            ("Oh pug what time is it?", "what time is it?"),
            # 2026-12-18: two greetings, and "ayo"
            ("Hey yo, Buck, what's, uh, optical density mean means?",
             "what's, uh, optical density mean means?"),
            ("Ayo Puck, what time is it?", "what time is it?"),
            ("Okay, hey Puck, set a timer", "set a timer"),
        ]:
            self.assertEqual(commands.strip_wake(said), meant, said)

    def test_a_bare_call_is_empty(self):
        for said in ("Hey Buck.", "Haybook.", "A book.", "Hey Puck.", "Ayo Puck.", "Hey Bug.", "Hey, fuck.",
                     "Hey yo, Buck."):
            self.assertEqual(commands.strip_wake(said), "", said)

    def test_ordinary_words_stay(self):
        for said in ("A book I read said to use agarose.", "Book a room for Friday.", "Tuck the tube into the rack.",
                     "Puckering of the leaf discs.", "Pug dogs are cute.", "Parking lot.", "Duck tape.",
                     "A puckered leaf.", "A PAK1 inhibitor, what is it?", "A PAK inhibitor.", "A park near here.",
                     "Oh, park it.", "Buck converter theory.", "A pug is a dog.", "A bookcase.", "Abookcase",
                     "Puck's battery?", "Hey, what's the time?", "Okay so set a timer", "Park the cart",
                     # heard for a bare "Hey Puck", and only a call when they are all that was said
                     "Hey, bug me about the gel at five.", "Hey, fuck this gel.", "A bug in the incubator.",
                     "Hey yo, what's the time?", "Hey, hey, hey.", "Yo yo, set a timer"):
            self.assertEqual(commands.strip_wake(said), said, said)

    def test_what_the_model_is_shown(self):
        """The question without the call; and a call alone as the call, however it was heard: shown "Hey
        Buck." the model has a name to put right, and it does ("It's Puck, not Buck", 2026-12-18)."""
        for said, shown in [("Hey Buck, can you hear me?", "can you hear me?"),
                            ("Hey Buck.", "Hey Puck."), ("Haybook.", "Hey Puck."), ("Hey Puck", "Hey Puck."),
                            ("How do I store competent cells?", "How do I store competent cells?"),
                            ("", ""), ("  ", "")]:
            self.assertEqual(commands.without_the_call(said), shown, said)

    def test_then_the_command_parses(self):
        cmd = parse(commands.strip_wake("A buck, what's my heart rate?"))
        self.assertEqual((cmd.kind, cmd.text), ("body", "heart_rate"))
        for said in ("How fast is my heart beating?", "How fast's my pulse right now?", "How many beats per minute am I at?",
                     "How many beats a minute is my heart doing?"):
            cmd = parse(said)
            self.assertEqual((cmd and cmd.kind, cmd and cmd.text), ("body", "heart_rate"), said)
        for said in ("What is a pulse?", "What is a heart rate?", "What is heart rate?", "Give me a pulse.", "How fast is a heart beating?",
                     "How fast is the mouse's heart beating?", "How fast is my heart rate monitor?", "How many beats per minute is normal?"):
            self.assertIsNone(parse(said), said)
        cmd = parse(commands.strip_wake("Haybook, add agarose to my to-do list."))
        self.assertEqual(cmd.kind, "todo_add")


class TheWakePhraseThroughTheSession(quick.Case):
    async def test_a_buck_sets_the_timer(self):
        from test_realtime import setUpModule as quiet_vad
        quiet_vad()
        ws, mic = ClosableWS(), Mic()
        s = test_realtime.Session(ws, Recorder(text="A buck set a timer for ten seconds."), "test")
        s.listening = True
        asked = []

        async def device_tool(name, args, wait_s=None):
            asked.append((name, args))
            return ("ok", {"timers": 1}) if name == "self.timer.set" else ("ok", {"timers": []})

        s.device_tool = device_tool
        for _ in range(12):
            await s.handle_audio(mic.frame(True))
        for _ in range(12):
            await s.handle_audio(mic.frame(False))
        for _ in range(200):
            if any(n == "self.timer.set" for n, _ in asked):
                break
            await asyncio.sleep(0.02)
        self.assertIn(("self.timer.set", {"seconds": 10, "label": "10 second"}), asked)
        stt = [o["text"] for _, k, o in ws.sent if k == "json" and o.get("type") == "stt"]
        self.assertEqual(stt, ["set a timer for ten seconds."])
        await s.close()
