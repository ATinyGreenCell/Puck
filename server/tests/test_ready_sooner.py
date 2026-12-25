"""What makes an answer come sooner: first sentences voiced ahead (app._voice_ahead), and the week's waits in the report."""

import asyncio
import json
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from puck_server import app, review, talking, trace
from puck_server.review import Day, Turn


def spoken(folder: Path, day: str, *answers) -> None:
    with open(folder / f"{day}.jsonl", "a", encoding="utf-8") as f:
        for lines in answers:
            f.write(json.dumps({"id": "x", "events": [{"kind": "heard", "text": "?"}, *({"kind": "say", "text": t} for t in lines)]}) + "\n")


class VoicedAhead(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rich = Path(tmp.name)
        for p in (mock.patch.object(trace, "RICH_DIR", self.rich), mock.patch.object(talking, "now", lambda: self.busy.pop(0) if self.busy else False),
                  mock.patch.object(talking, "TOUCH_S", 0.001)):
            p.start()
            self.addCleanup(p.stop)
        self.busy, self.made = [], []
        self.ctx = types.SimpleNamespace(_voice_gen=3, _tts_cache={"Hm?": b"pinned"}, _tts_pinned={"Hm?"}, tts_pool=None,
                                         tts=types.SimpleNamespace(synthesize=lambda text: self.made.append(text) or b"pcm"))

    def test_what_it_begins_with_on_two_days(self):
        spoken(self.rich, "2026-12-22", ["Done.", "And more."], ["The light is on."], ["Only once."])
        spoken(self.rich, "2026-12-23", ["The light is on."], ["The light is on."], ["Done."], [], ["x" * 300])
        spoken(self.rich, "2026-12-24", ["And more."], ["x" * 300])
        self.assertEqual(trace.begun_with(), ["The light is on.", "Done."])
        with open(self.rich / "2026-12-24.jsonl", "a", encoding="utf-8") as f:
            f.write("not a line\n{}\n[]\n")
        self.assertEqual(trace.begun_with(most=1), ["The light is on."])
        self.assertEqual(trace.begun_with(days=1), [])

    async def ahead(self):
        await app.Context._voice_ahead(self.ctx)

    async def test_they_are_voiced_once_nobody_talks(self):
        spoken(self.rich, "2026-12-22", ["Hm?"], ["Done."], ["Okay."])
        spoken(self.rich, "2026-12-23", ["Hm?"], ["Done."], ["Okay."])
        self.busy = [True, True]
        await self.ahead()
        self.assertEqual((self.made, set(self.ctx._tts_cache), self.busy), (["Done.", "Okay."], {"Hm?", "Done.", "Okay."}, []))
        self.assertEqual(self.ctx._tts_pinned, {"Hm?"}, "they make way for others as any do")

    async def test_not_in_a_voice_that_is_no_longer_used(self):
        spoken(self.rich, "2026-12-22", ["Done."], ["Okay."])
        spoken(self.rich, "2026-12-23", ["Done."], ["Okay."])

        def changed(text):
            self.ctx._voice_gen = 4
            return b"old voice"
        self.ctx.tts.synthesize = changed
        await self.ahead()
        self.assertEqual(set(self.ctx._tts_cache), {"Hm?"})

    async def test_a_voice_that_fails_is_no_reason_to_stop(self):
        spoken(self.rich, "2026-12-22", ["Done."])
        spoken(self.rich, "2026-12-23", ["Done."])
        self.ctx.tts.synthesize = mock.Mock(side_effect=RuntimeError("no voice"))
        with self.assertLogs(app.log, "ERROR"):
            await self.ahead()

    def test_what_was_voiced_goes_when_something_is_deleted_for_good(self):
        self.ctx._tts_cache["The Rivera isolate is on the gel."] = b"pcm"
        app.Context.let_go_of_voiced(self.ctx)
        self.assertEqual(self.ctx._tts_cache, {"Hm?": b"pinned"})


class TheWeek(unittest.TestCase):
    @staticmethod
    def turns(n, latency, command="time"):
        return [Turn(at=datetime(2026, 12, 20, 9, 0, i % 60), heard="What time is it?", command=command, brain=not command, latency=latency) for i in range(n)]

    def test_slower_is_said_and_too_few_are_not_compared(self):
        said = review._against((self.turns(20, 2.1), self.turns(20, 1.4)))
        self.assertIn("2.1 s", said)
        self.assertIn("(before: 1.4 s)", said)
        self.assertIn("Slower than it was", said)
        for now, before in ((1.5, 1.4), (1.4, 2.1), (0.5, 0.3)):
            self.assertNotIn("Slower", review._against((self.turns(20, now), self.turns(20, before))), "by a little, or faster")
        self.assertEqual(review._against((self.turns(20, 9.0), self.turns(5, 1.4))), "")
        self.assertEqual(review._against(([], [])), "")

    def test_which_days_are_which_week(self):
        with mock.patch.object(review, "read_journal", lambda day: day), \
                mock.patch.object(review, "assemble", lambda day, _: types.SimpleNamespace(turns=[f"{day}"])):
            now, before = review.the_weeks(date(2026, 12, 24), ["today"])
        self.assertEqual(now, ["today", *(f"{date(2026, 12, 24) - timedelta(days=n)}" for n in range(1, 7))])
        self.assertEqual(before, [f"{date(2026, 12, 24) - timedelta(days=n)}" for n in range(7, 14)])

    def test_it_stands_in_the_report(self):
        day = Day(date(2026, 12, 20), turns=self.turns(3, 1.0))
        self.assertNotIn("The last seven days", review.render(day))
        day.weeks = (self.turns(20, 2.1), self.turns(20, 1.4))
        self.assertIn("The last seven days against the seven before: 2.1 s", review.render(day))


if __name__ == "__main__":
    unittest.main()
