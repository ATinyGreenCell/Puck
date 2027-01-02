"""The stale-guard on "what can you do?".

A spoken list of features is exactly the kind of thing that goes quietly wrong: a feature ships,
the sentence doesn't change, and Puck describes a version of itself that stopped existing weeks
ago — or offers a phrase that no longer works. These tests make that a failure, not a surprise:

- every command kind the parser can produce is either an ability Puck will tell you about, or is
  listed as internal on purpose;
- every example phrase really parses to the kind it is filed under.

So adding a feature without saying it out loud breaks the build.
"""

import re
import unittest
from pathlib import Path

from puck_server import abilities, commands

import quick

COMMANDS_PY = Path(commands.__file__)


def kinds_the_parser_can_make() -> set[str]:
    """Every Command("kind") built anywhere in commands.py -- and in the parsers it hands sentences to, routines.py,
    wishes.py, bugs.py, updating.py and swap.py --, read from the source itself: a new one appears here the moment it is written, which is the
    point."""
    source = "\n".join(p.read_text() for p in (COMMANDS_PY, COMMANDS_PY.with_name("routines.py"),
                                                COMMANDS_PY.with_name("wishes.py"), COMMANDS_PY.with_name("bugs.py"),
                                                COMMANDS_PY.with_name("cultures.py"), COMMANDS_PY.with_name("recipes.py"),
                                                COMMANDS_PY.with_name("update_words.py"), COMMANDS_PY.with_name("swap.py"),
                                                COMMANDS_PY.parent / "machines" / "__init__.py",
                                                COMMANDS_PY.parent / "machines" / "runs.py",
                                                COMMANDS_PY.parent / "machines" / "stop_words.py"))
    found = set(re.findall(r'Command\(\s*"([a-z_]+)"', source))
    found |= set(re.findall(r'replace\(\w+,\s*kind="([a-z_]+)"', source))
    # Kinds built from a table rather than written at the call: the protocol stepping ones are
    # paired with their patterns, (_S_NEXT, "protocol_next"). Missing these made this very test
    # report them as gone when they were there all along (2026-12-14).
    found |= set(re.findall(r'\(\s*_[A-Z_]+,\s*"([a-z_]+)"\s*\)', source))
    # ...and the other way round, ("date", _DATE): this shape hid "date" from the list entirely.
    found |= set(re.findall(r'\(\s*"([a-z_]+)",\s*_[A-Z_]+\s*\)', source))
    return found


class NothingGoesStale(unittest.TestCase):
    def test_every_ability_is_either_told_or_deliberately_internal(self):
        unaccounted = kinds_the_parser_can_make() - abilities.all_kinds() - abilities.INTERNAL
        self.assertEqual(unaccounted, set(),
                         "these command kinds exist but Puck never mentions them: add them to "
                         "ABILITIES in abilities.py (or to INTERNAL if nobody would ask for them)")

    def test_nothing_is_offered_that_the_parser_cannot_make(self):
        made = kinds_the_parser_can_make()
        for ability in abilities.ABILITIES:
            for kind in ability.kinds:
                self.assertIn(kind, made, f"{kind!r} is offered but commands.py never makes it")

    def test_internal_kinds_are_real_too(self):
        made = kinds_the_parser_can_make()
        # These are made in session.py, not by the parser: they are replies inside something
        # already going on (a dictation, a microphone check, training mode).
        made |= {"dictate", "training_sample", "mic_sample", "note_end", "meant_offer", "at_once"}
        self.assertEqual({k for k in abilities.INTERNAL if k not in made}, set(),
                         "INTERNAL lists kinds that no longer exist")

    def test_every_example_really_works(self):
        for ability in abilities.ABILITIES:
            if not ability.kinds:
                continue   # the maths: answered by the brain, not by a command
            cmd = commands.parse(ability.example)
            self.assertIsNotNone(cmd, f"{ability.example!r} parses to nothing")
            self.assertIn(cmd.kind, ability.kinds,
                          f"{ability.example!r} gives {cmd.kind!r}, not one of {ability.kinds}")

    def test_the_watch_offers_only_what_it_can_do(self):
        from puck_server.session import PUCK_ONLY
        for ability in abilities.ABILITIES:
            if ability.kinds and ability.watch != "":
                cmd = commands.parse(ability.watch_example or ability.example)
                self.assertIn(cmd.kind, ability.kinds)
                self.assertFalse(cmd.kind.startswith(tuple(PUCK_ONLY)),
                                 f"the watch offers {cmd.kind}, and refuses it")
        said = " ".join(abilities.spoken(watch=True))
        self.assertIn("flashlight", said)
        # "wake word" is offered on the watch since 2026-12-18, for the recording only: it records
        # for one, and says so in those words, because it does not yet run one.
        self.assertIn("wake word", said)
        self.assertIn("blackout", said)      # since watch app 1.6.10: its own screen, red only and dim
        self.assertNotIn("firmware", said)
        self.assertIn("three times", said)
        self.assertNotIn("three times", " ".join(abilities.spoken()))

    def test_how_its_two_bodies_differ_is_asked_in_these_words(self):
        """ "What can you do that the puck bench can't?" -> "Honestly, not much. I'm just a lighter version on
        your wrist" (the model, 2026-12-18, on the watch). It is answered from the code now."""
        for said in ("What can you do that the puck bench can't?", "What can the bench puck do that you can't?",
                     "What's the difference between you and the bench puck?", "How are you different from the puck?",
                     "What's different on the watch?", "What can't you do here?", "Hey Puck, what can you do that the watch can't?",
                     "What is the difference between the watch and the puck?", "What's the difference between the watch and Puck?",
                     "How are you different from my puck?", "What can you do that the other puck can't?",
                     "Tell me what you can do that the bench puck can't.", "What can you do that the bench can't?"):
            cmd = commands.parse(said)
            self.assertEqual((cmd and cmd.kind, cmd and cmd.text), ("abilities", "differs"), said)
        for said in ("What can you do that the centrifuge can't?", "What's the difference between the watch and the wild type?",
                     "What can you do that I can't?", "What's the difference between you and me?", "What can't you do?",
                     "How is the watch different from last year's?", "What's different about this buffer?",
                     # the review of this: "you" alone is not a comparison, and the bench alone is a bench
                     "What's different about you?", "What's different about you today?", "So what's different about you now?",
                     "What is different with you?", "What's different about the bench?", "What's different on the bench today?",
                     "What's different with the", "What's the difference between the bench and the hood?"):
            cmd = commands.parse(said)
            self.assertNotEqual(cmd and cmd.text, "differs", said)
        self.assertEqual(commands.parse("What can you do?"), commands.Command("abilities"))

    def test_what_it_says_of_each_body(self):
        wrist, bench = abilities.differences(watch=True), abilities.differences(watch=False)
        self.assertEqual(len(wrist), 3)
        self.assertTrue(wrist[0].startswith("Only on your wrist can I measure a shaker's speed"))
        self.assertTrue(wrist[1].startswith("Only on the bench can I wake to Hey Puck with no tap"))
        self.assertEqual((bench[0], bench[1], bench[2]), (wrist[1], wrist[0], wrist[2]), "the same two facts, this body's first")
        self.assertNotIn("not much", " ".join(wrist))
        for line in wrist:
            self.assertLess(len(line), 240, "one breath each")


class TheDifferencesAreTheCodes(quick.Case):
    """What Puck says its bodies can't do is what they refuse to do. A feature carried over to the watch
    (blackout mode, 2026-12-19) must come off the bench's side of the answer, and this is what makes it."""

    async def said_on(self, kind: str, body: str) -> str:
        import test_realtime
        from test_realtime import Recorder
        from puck_server import bodies
        from puck_server.session import Session
        s = Session(test_realtime.ClosableWS(), Recorder(text=""), "test")
        s.body = bodies.Body(kind=body)

        async def device_tool(name, arguments, wait_s=None):
            return "ok", {}
        s.device_tool = device_tool
        said = " ".join([str(line) async for line in s.run_command(commands.Command(kind, text="pressure" if kind == "sensor" else "light"))])
        await s.close()
        return said

    async def test_asked_it_says_so_on_each_body(self):
        """Down the command itself: with the branch in the session gone, every other test here still passed."""
        import test_realtime
        from test_realtime import Recorder
        from puck_server import bodies
        from puck_server.session import Session
        asked = commands.parse("What can you do that the puck bench can't?")
        for body, first in (("watch", "Only on your wrist can I "), ("puck", "Only on the bench can I ")):
            s = Session(test_realtime.ClosableWS(), Recorder(text=""), "test")
            s.body = bodies.Body(kind=body)
            said = [str(line) async for line in s.run_command(asked)]
            self.assertEqual(said, abilities.differences(watch=body == "watch"), body)
            self.assertTrue(said[0].startswith(first), said[0])
            self.assertNotEqual(said, abilities.spoken(watch=body == "watch"), "that is the whole list, not the difference")
            await s.close()
        self.assertIn("Each keeps its own timers", abilities.THE_REST_IS_ONE)

    async def test_everything_on_the_benchs_side_is_turned_away_on_the_watch(self):
        from puck_server.session import PUCK_ONLY
        for only in abilities.ONLY_ON_THE_BENCH:
            self.assertTrue(only.kinds, f"{only.said!r} rests on nothing that can be checked")
            for kind in only.kinds:
                self.assertTrue(kind.startswith(tuple(PUCK_ONLY)), f"the watch does not turn {kind} away")
                self.assertEqual(await self.said_on(kind, "watch"),
                                 next(why for prefix, why in PUCK_ONLY.items() if kind.startswith(prefix)), kind)

    async def test_and_everything_the_watch_turns_away_is_on_it(self):
        from puck_server.session import PUCK_ONLY
        named = {kind for only in abilities.ONLY_ON_THE_BENCH for kind in only.kinds}
        for prefix in PUCK_ONLY:
            self.assertTrue(any(kind.startswith(prefix) for kind in named),
                            f"the watch turns {prefix}* away, and Puck never says the bench has something there")
        made = kinds_the_parser_can_make() | {"mic_sample"}
        for kind in sorted(k for k in made if k.startswith(tuple(PUCK_ONLY)) and k != "mic_sample"):
            self.assertIn(kind, named, f"{kind} is the bench puck's alone and is not in what Puck says it is")

    async def test_everything_on_the_wrists_side_is_sent_there_from_the_bench(self):
        for only in abilities.ONLY_ON_THE_WRIST:
            for kind in only.kinds:
                self.assertIn("on your watch", await self.said_on(kind, "puck"), kind)
                self.assertNotIn("on your watch", await self.said_on(kind, "watch"), kind)


class TheRest(unittest.TestCase):
    def test_the_maths_example_is_left_to_the_brain(self):
        # It must NOT be a command: the calculators answer it through the brain.
        maths = next(a for a in abilities.ABILITIES if not a.kinds)
        self.assertIsNone(commands.parse(maths.example))


class TheFirmwareSideToo(unittest.TestCase):
    """The puck's own tools are half of what Puck can do. If the server calls one the firmware
    doesn't have, the ability is a promise nobody keeps - the "I can't check the mic status"
    answers came from exactly that. These stay in step or the build fails."""

    FIRMWARE = Path(__file__).resolve().parents[2] / "firmware" / "main"
    # The board's own tools, and the stock ones every build has.
    DECLARES = ("boards/puck/puck_board.cc", "mcp_server.cc")
    SERVER_SRC = Path(commands.__file__).parent

    def firmware_tools(self) -> set[str]:
        if not (self.FIRMWARE / self.DECLARES[0]).exists():
            self.skipTest("the firmware tree isn't here")
        tools: set[str] = set()
        for name in self.DECLARES:
            source = (self.FIRMWARE / name).read_text()
            tools |= set(re.findall(r'Add(?:UserOnly)?Tool\(\s*"([a-z0-9_.]+)"', source))
        return tools

    def tools_the_server_calls(self) -> set[str]:
        called = set()
        for path in self.SERVER_SRC.glob("*.py"):
            called |= set(re.findall(r'device_tool\(\s*"([a-z0-9_.]+)"', path.read_text()))
            called |= set(re.findall(r'call_device_tool\(\s*"([a-z0-9_.]+)"', path.read_text()))
        return called

    WATCH = Path(__file__).resolve().parents[2] / "watch" / "app" / "src" / "main" / "java"

    def watch_tools(self) -> set[str]:
        """The Wear OS body's own tools (self.body.status, and the timers it answers as the puck)."""
        tools: set[str] = set()
        for path in self.WATCH.rglob("*.kt"):
            tools |= set(re.findall(r'"(self\.[a-z0-9_.]+)"', path.read_text()))
        return tools

    def test_the_server_only_calls_tools_the_puck_has(self):
        # One Puck, several bodies: a tool only the watch has (its sensors) is fine, but it must
        # exist on some body.
        missing = self.tools_the_server_calls() - self.firmware_tools() - self.watch_tools()
        self.assertEqual(missing, set(),
                         "the server calls puck tools that the firmware doesn't declare")


class WhatItSays(unittest.TestCase):
    def test_the_short_list_reads_as_one_sentence(self):
        lines = abilities.spoken(short=True)
        self.assertTrue(lines[0].startswith("I can "))
        self.assertTrue(lines[-1].startswith("and "))
        self.assertTrue(lines[-1].endswith("."))
        self.assertEqual(len(lines), len(abilities.ABILITIES))

    def test_the_long_list_gives_an_example_for_each(self):
        lines = abilities.spoken(short=False)
        self.assertEqual(len(lines), len(abilities.ABILITIES))
        for line, ability in zip(lines, abilities.ABILITIES):
            self.assertIn(ability.example, line)

    def test_asking_for_it(self):
        for text in ("what can you do", "what are your abilities", "list your skills", "help",
                     "what should I say", "what are your features"):
            cmd = commands.parse(text)
            self.assertEqual(cmd.kind if cmd else None, "abilities", text)

    def test_asking_for_more_detail(self):
        self.assertEqual(commands.parse("what else can you do").text, "more")
        self.assertEqual(commands.parse("what can you do").text, "")

    def test_the_bench_is_not_asking_about_puck(self):
        for text in ("what can you do with the gel", "what can I do about contamination"):
            cmd = commands.parse(text)
            self.assertNotEqual(cmd.kind if cmd else None, "abilities", text)


class TheRoom(unittest.TestCase):
    def test_asking_how_loud_it_is(self):
        for text in ("how loud is it in here", "what's the noise level", "how noisy is it",
                     "what's the background noise level", "how quiet is it"):
            cmd = commands.parse(text)
            self.assertEqual(cmd.kind if cmd else None, "noise", text)

    def test_a_machine_is_not_the_room(self):
        for text in ("how loud is the flow hood", "how loud should the centrifuge be",
                     "how loud are you"):
            cmd = commands.parse(text)
            self.assertNotEqual(cmd.kind if cmd else None, "noise", text)


if __name__ == "__main__":
    unittest.main()
