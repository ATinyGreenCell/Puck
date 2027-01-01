"""The dashboard and the voices: what the full audit of 2026-12-22 found there, done without a look at any audit before it.
Each fault's test failed on the code of that morning; the ones named "but ..." hold the fixes back, and passed then too."""

import asyncio
import json
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pages
import quick
import test_voices
from aiohttp.test_utils import TestClient, TestServer
from pages import Pages

from puck_server import app as app_mod
from puck_server import (
    audio_archive,
    away,
    config,
    dash,
    fixes,
    forget,
    machines,
    meaning,
    memory,
    notebook,
    privlog,
    record,
    review,
    skills,
    trace,
    voices,
)
from puck_server.brain import Conversation
from puck_server.dash import exchanges, look, qubit
from puck_server.machines import nanodrop, prints

TODAY = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
TOOLS = Path(__file__).resolve().parents[2] / "tools"


class TalkedTo(Pages):
    """A dashboard on a Puck that is talked to: exchanges in its own log, as the session writes them, and recordings."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for p in (mock.patch.object(review, "AUDIO_DIR", self.data / "audio"),
                  mock.patch.object(review, "FLAGS_DIR", self.data / "review-flags"),
                  mock.patch.object(exchanges, "LOOK_S", 0.05)):
            p.start()
            self.addCleanup(p.stop)
        exchanges._cache.clear()

    def write(self, at: datetime, text: str, turn: str = "", device: str = "02:00:00:00:00:0a", level: str = "INFO",
              logger: str = "puck_server.session") -> None:
        entry = {"__REALTIME_TIMESTAMP": str(int(at.timestamp() * 1e6)), "_PID": "1",
                 "MESSAGE": f"{at:%H:%M:%S} {level:<7} {logger}: {text}"}
        if turn:
            entry.update(turn=turn, device=device)
        privlog.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(privlog.path(at.date()), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def exchange(self, at: datetime, heard: str, said: str, turn: str = "", device: str = "02:00:00:00:00:0a") -> str:
        """One exchange with the model, all of it: the id of its turn."""
        turn = turn or f"{at:%Y%m%d-%H%M%S}-{abs(hash((heard, device))) % 16 ** 6:06x}"
        for after, text in ((0, f"heard 2.1s of speech at -28 dBFS: {heard!r}"), (1, f"say: {said}"),
                            (2, "turn (2.1s speech): stt 0.20s, first_sentence 0.80s, first_audio 0.90s | you stopped "
                                "talking -> first audio 1.20s | 4 chunks")):
            self.write(at + timedelta(seconds=after), text, turn, device)
        return turn

    def record(self, at: datetime, heard: str, seconds: float = 2.1) -> Path:
        # Asked for, because test_session turns recordings off for the whole process the moment it is imported, and in
        # one run of every module (as GitHub runs them) that leaves these tests nothing to play (2026-12-23).
        with mock.patch.object(audio_archive, "ENABLED", True):
            return audio_archive.save(np.zeros(int(seconds * audio_archive.RATE), np.float32) + 0.1, heard, self.data / "audio", at)


class WithVoices(Pages):
    """A dashboard on a Puck that has its voices, and changes between them as app.Context does."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.book = test_voices.book(self.data)

        async def set_voice(name):
            self.book.choose(name)

        async def set_voice_speed(percent):
            self.book.set_speed(self.book.current, self.book.base_speed(self.book.current) * percent / 100)
        self.ctx.voices, self.ctx.set_voice, self.ctx.set_voice_speed = self.book, set_voice, set_voice_speed

    def keep(self, *names: str) -> None:
        for name in names:
            self.book.put(voices.make(name, {"am_onyx": 1.0}, known=test_voices.KOKORO))


class FindInTheNotebook(unittest.TestCase):
    """"Nothing has those words." was said of an entry that had every one of them: what was typed was looked for as one
    piece, so two words had to be side by side in it, in that order, on one line."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = datetime(2026, 12, 22, 14, 32)

    def note(self, text: str, days_ago: int = 0) -> None:
        notebook.add_entry(text, self.now - timedelta(days=days_ago), self.root)

    def found(self, words: str, **more) -> list[str]:
        return [f["text"] for f in notebook.search(words, self.root, **more)]

    def test_an_entry_is_found_by_its_words_wherever_they_are_in_it(self):
        primer = "Primer sJ12 for the cscA insert: Tm 61 degrees,\nannealed at 58."
        self.note(primer, days_ago=9)
        self.note("Poured plates.")
        for words in ("sJ12", "sJ12 Tm", "cscA primer", "degrees annealed", "  PRIMER   sj12 ", "14:32 tm"):
            with self.subTest(words):
                self.assertEqual(self.found(words), [primer])

    def test_but_not_one_that_has_only_some_of_them(self):
        self.note("Primer sJ12: Tm 61 degrees.")
        for words in ("sJ12 plates", "primer sJ13", "Tm 61 58", "", "  "):
            with self.subTest(words):
                self.assertEqual(self.found(words), [])

    def test_the_words_as_they_were_typed_come_first_however_old(self):
        self.note("Ran the EcoRI digest on a gel.", days_ago=30)
        self.note("Digested pTRV2 with EcoRI.", days_ago=2)
        self.note("The digest: EcoRI and XhoI.")
        self.assertEqual(self.found("EcoRI digest"), ["Ran the EcoRI digest on a gel.", "The digest: EcoRI and XhoI.",
                                                      "Digested pTRV2 with EcoRI."])
        self.assertEqual(self.found("EcoRI digest", most=1), ["Ran the EcoRI digest on a gel."], "and are not the ones cut")

    def test_only_so_many_at_once(self):
        for i in range(12):
            self.note(f"Plate {i} has colonies.")
        self.assertEqual([len(self.found(w, most=10)) for w in ("colonies", "colonies plate")], [10, 10])


class CorrectingAnEntry(unittest.TestCase):
    """A correction to the day's last entry was refused as "changed since it was read" as soon as anything else was
    noted, and again however often it was tried: the blank line that comes with the next entry counted."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = datetime(2026, 12, 22, 14, 32)
        self.day = notebook.add_entry("Ran at 120 bolts.", self.now, self.root)
        self.read = notebook.read_day(self.day)[1][-1]

    def texts(self) -> list[str]:
        return [e.text for e in notebook.read_day(self.day)[1]]

    def test_goes_through_when_something_else_was_noted_meanwhile(self):
        notebook.add_entry("Started the cultures.", self.now + timedelta(minutes=2), self.root)
        notebook.change_entry(self.day, self.read.index, self.read.sha, "Ran at 120 volts.", self.root)
        self.assertEqual(self.texts(), ["Ran at 120 volts.", "Started the cultures."])

    def test_and_it_can_be_taken_out_then(self):
        notebook.add_entry("Started the cultures.", self.now + timedelta(minutes=2), self.root)
        notebook.change_entry(self.day, self.read.index, self.read.sha, None, self.root)
        self.assertEqual(self.texts(), ["Started the cultures."])

    def test_but_not_when_words_were_added_to_that_entry_itself(self):
        self.assertTrue(notebook.go_on(self.day, self.read.heading, "Then at 90 for an hour."))
        with self.assertRaises(notebook.Changed):
            notebook.change_entry(self.day, self.read.index, self.read.sha, "Ran at 120 volts.", self.root)
        self.assertEqual(self.texts(), ["Ran at 120 bolts.\n\nThen at 90 for an hour."])
        self.assertEqual(notebook.history(self.day.stem, self.root), [], "and no earlier version of a change not made")


class ADaySavedOnWindows(unittest.TestCase):
    """An editor there ends its lines "\\r\\n". Such a day could be read on the dashboard, but every change to it was
    refused as "changed since it was read", however often it was read again."""

    DAY = "2026-12-19"
    PAGE = "# Lab notebook\n\n## 09:12\n\nSpun for one minute.\nTwice.\n\n## 10:40\n\nEluted in 30 microliters.\n"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "2026" / f"{self.DAY}.md"
        self.path.parent.mkdir()

    def page(self, ends: str = "\r\n") -> list[notebook.Entry]:
        self.path.write_bytes(self.PAGE.replace("\n", ends).encode())
        return notebook.read_day(self.path)[1]

    def now(self) -> str:
        return self.path.read_bytes().decode()

    def test_an_entry_of_it_can_be_changed_and_its_lines_go_on_ending_as_they_did(self):
        for ends in ("\r\n", "\r", "\n"):
            with self.subTest(repr(ends)):
                first, last = self.page(ends)
                notebook.change_entry(self.path, 0, first.sha, "Spun for two minutes.\nOnce.", self.root)
                notebook.change_entry(self.path, 1, last.sha, "Eluted in 50.", self.root)
                self.assertEqual(self.now(), "# Lab notebook\n\n## 09:12\n\nSpun for two minutes.\nOnce.\n\n## 10:40\n\nEluted in 50.\n"
                                 .replace("\n", ends))

    def test_and_taken_out_and_put_back(self):
        for ends in ("\r\n", "\r", "\n"):
            for which in (0, 1):
                with self.subTest(repr(ends), which=which):
                    entry = self.page(ends)[which]
                    kept = notebook.change_entry(self.path, which, entry.sha, None, self.root)
                    self.assertEqual(len(notebook.read_day(self.path)[1]), 1)
                    self.assertEqual(notebook.put_back(self.DAY, kept, self.root), which)
                    self.assertEqual(self.now(), self.PAGE.replace("\n", ends))

    def test_what_puck_added_to_it_since_stays_as_puck_wrote_it(self):
        first, _ = self.page()
        notebook.add_entry("Poured plates.", datetime(2026, 12, 19, 15, 5), self.root)
        before = self.now()
        notebook.change_entry(self.path, 0, first.sha, "Spun for two minutes.\nTwice.", self.root)
        self.assertEqual(self.now(), before.replace("one minute", "two minutes"))

    def test_but_an_entry_changed_on_windows_since_is_still_refused(self):
        first, _ = self.page()
        self.path.write_bytes(self.path.read_bytes().replace(b"one minute", b"three minutes"))
        with self.assertRaises(notebook.Changed):
            notebook.change_entry(self.path, 0, first.sha, "Spun for two minutes.", self.root)


class AVoiceWithANumberInItsName(WithVoices):
    """"gravel 2", as a second try gets called, was kept and listed and couldn't be chosen: asking for it looked for
    "gravel two"."""

    async def test_can_be_chosen_by_its_button(self):
        self.keep("gravel", "gravel 2")
        said = await self.page("""
          (await page.until(() => page.button('gravel 2'))).click();
          return await page.until(() => page.toast());
        """, at="#/settings")
        self.assertEqual((said, self.book.current), ("Puck speaks as gravel 2 now.", "gravel 2"))

    def test_and_by_asking_for_it_however_it_is_heard(self):
        self.keep("gravel", "gravel 2", "low-fi", "take3")
        for said, name in (("gravel 2", "gravel 2"), ("Gravel two", "gravel 2"), ("the gravel 2 voice", "gravel 2"),
                           ("gravel", "gravel"), ("low fi", "low-fi"), ("your lowfi voice", "low-fi"), ("low-fi", "low-fi"),
                           ("take three", "take3"), ("take 3 please", "take3")):
            with self.subTest(said):
                self.assertEqual(getattr(self.book.find(said), "name", None), name)

    def test_but_a_number_nobody_kept_finds_no_voice(self):
        self.keep("gravel", "gravel 2")
        for said in ("gravel 3", "gravel three", "tars 2", "2"):
            with self.subTest(said):
                self.assertIsNone(self.book.find(said))

    def test_two_that_sound_the_same_are_told_apart_when_the_second_is_kept(self):
        self.keep("gravel 2", "low-fi")
        for name in ("gravel two", "gravel2", "low fi"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "sounds the same as"):
                self.keep(name)
        self.keep("gravel 2")   # but the same voice can be kept again, changed
        # Two such kept before today: each still answers to its own name.
        self.book.custom["gravel two"] = voices.make("gravel two", {"am_michael": 1.0})
        self.assertEqual([self.book.find(n).name for n in ("gravel 2", "gravel two")], ["gravel 2", "gravel two"])


class ReachedFromAway(Pages):
    """The overview said "home only" with the listener up that Funnel puts on the internet: the dashboard is on a
    listener of its own, and looked for the other one there."""

    CHIPS = """
      await page.until(() => page.$$('.chips .chip').length > 3);
      return page.$$('.chips .chip').map((c) => c.textContent);
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.client.close()   # (the dashboard as people reach it, on its own listener: app.start_dash_listener)
        self.client = TestClient(TestServer(app_mod.build_dash_app(self.ctx)))
        await self.client.start_server()

    async def test_is_said_while_that_listener_is_up(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.ctx.settings.away_port = s.getsockname()[1]
        self.ctx.away = away.Away(self.data / "away", "lab.example.ts.net", detect=False)
        at_home: dict = {}   # (the home listener's app, which start_away_listener is given)
        await app_mod.start_away_listener(at_home, self.ctx)
        self.addAsyncCleanup(at_home["away_runner"].cleanup)
        chips = await self.page(self.CHIPS)
        self.assertIn("reachable from away", chips)
        self.assertNotIn("home only", chips)

    async def test_but_not_without_one(self):
        chips = await self.page(self.CHIPS)
        self.assertIn("home only", chips)


class Recordings(TalkedTo):
    """"▶ recording" on the Conversations page: no browser ever played one, the page's own policy forbade it."""

    async def one(self, name: str, **headers):
        r = await self.client.get(f"/api/v1/conversations/audio/{TODAY:%Y-%m-%d}/{name}", headers=self.agent(**headers))
        return r.status, r.headers, await r.read()

    async def test_the_page_may_play_its_own(self):
        r = await self.client.get("/dash/")
        allowed = dict(d.strip().split(" ", 1) for d in r.headers["Content-Security-Policy"].split(";"))
        self.assertEqual(allowed.get("media-src", allowed["default-src"]), "'self'")
        self.assertEqual(allowed["default-src"], "'none'", "and nothing that isn't named")

    async def test_a_part_is_given_when_a_part_is_asked_for(self):
        """An iPhone asks for the first two bytes, and goes on only when it gets those two."""
        at = TODAY + timedelta(hours=9)
        self.exchange(at, "Measure.", "Measuring.")
        clip = self.record(at, "Measure.")
        whole = clip.read_bytes()
        status, headers, body = await self.one(clip.name)
        self.assertEqual((status, headers["Content-Type"], headers["Accept-Ranges"], body), (200, "audio/wav", "bytes", whole))
        self.assertEqual(headers["Cache-Control"], "no-store")
        for asked, got in (("bytes=0-1", whole[:2]), ("bytes=100-", whole[100:]), ("bytes=-10", whole[-10:]),
                           ("bytes=60-99999999", whole[60:])):
            with self.subTest(asked):
                status, headers, body = await self.one(clip.name, Range=asked)
                first = len(whole) - 10 if asked == "bytes=-10" else int(asked[6:].split("-")[0])
                self.assertEqual((status, body), (206, got))
                self.assertEqual(headers["Content-Range"], f"bytes {first}-{first + len(got) - 1}/{len(whole)}")
        self.assertEqual((await self.one(clip.name, Range=f"bytes={len(whole)}-"))[0], 416)

    async def test_the_second_of_the_same_second_too(self):
        at = TODAY + timedelta(hours=9)
        for heard in ("Measure.", "Blank it."):
            self.exchange(at, heard, "Yes.")
            self.record(at, heard)
        turns = (await self.get("/api/v1/conversations/turns"))[1]["turns"]
        names = {t["heard"]: t["audio"] for t in turns}
        self.assertEqual(names, {"Measure.": "090000-002.1s.wav", "Blank it.": "090000-002.1s-1.wav"})
        for name in names.values():
            self.assertEqual((await self.one(name))[0], 200, name)
        self.assertEqual((await self.one("090000-002.1s-2.wav"))[0], 404)

    async def test_but_nothing_that_is_not_a_recording(self):
        self.record(TODAY + timedelta(hours=9), "Measure.")
        for name in ("index.tsv", "090000-002.1s-.wav", "090000-002.1s-1.wav.tsv", "..%2F..%2Fdashboard_token", "x.wav"):
            with self.subTest(name):
                self.assertEqual((await self.one(name))[0], 400)


class WhenAQubitSaysItRead(Pages):
    """A Qubit, or the spreadsheet its file went through, may write the day first. Each line was read month first where
    that was possible: 3 December was filed under March 12, beside a 13 December of the same file."""

    HEAD = "Test Name,Test Date,Original Sample Conc.,Original Sample Conc. Units,Assay Name\n"

    def read(self, *dates: str) -> tuple[list[str], list[str]]:
        """(when each line was read as, what was said about the file)"""
        rows = "".join(f"prep {i},{d},41.2,ng/uL,dsDNA HS\n" for i, d in enumerate(dates))
        records, problems, _ = qubit.parse(self.HEAD + rows)
        return [r["at"][:16] for r in records], problems

    def test_one_line_settles_it_for_the_whole_file(self):
        for dates, read in (
                (("03/12/2026 14:05:11", "04/12/2026 09:30:00", "13/12/2026 16:20:45"),
                 ["2026-12-03T14:05", "2026-12-04T09:30", "2026-12-13T16:20"]),
                (("13/12/2026 4:20 PM", "3/12/2026 2:05:11 PM"), ["2026-12-13T16:20", "2026-12-03T14:05"]),
                (("13-12-2026 16:20:45", "03-12-2026 14:05:11"), ["2026-12-13T16:20", "2026-12-03T14:05"]),
                (("13/12/26 16:20", "03/12/26 14:05"), ["2026-12-13T16:20", "2026-12-03T14:05"])):
            with self.subTest(dates):
                self.assertEqual(self.read(*dates), (read, []))

    def test_but_a_file_that_has_the_month_first_is_read_as_it_was(self):
        for dates, read in (
                (("12/22/2026 10:15:00 AM", "12/03/2026 09:00:00 AM"), ["2026-12-22T10:15", "2026-12-03T09:00"]),
                (("12-22-2026 10:15:00", "12-03-2026 09:00:00"), ["2026-12-22T10:15", "2026-12-03T09:00"]),
                (("12/22/26 10:15", "12/03/26 09:00"), ["2026-12-22T10:15", "2026-12-03T09:00"]),
                (("2026-12-03 10:15:00", "2026/12/03 10:15:00", "03.12.2026 10:15"), ["2026-12-03T10:15"] * 3),
                (("12/12/2026 10:15:00",), ["2026-12-12T10:15"])):
            with self.subTest(dates):
                self.assertEqual(self.read(*dates), (read, []))

    def test_when_nothing_shows_it_the_page_says_how_it_was_read(self):
        read, said = self.read("03/12/2026 14:05:11", "04/12/2026 09:30:00")
        self.assertEqual(read, ["2026-03-12T14:05", "2026-04-12T09:30"])
        self.assertEqual(said, ["Nothing in the file shows whether its dates have the month or the day first: read month "
                                "first, 03/12/2026 as March 12."])

    def test_nor_when_a_file_was_put_together_from_both(self):
        read, said = self.read("13/12/2026 14:05:11", "12/22/2026 09:30:00", "04/12/2026 09:30:00", "not a date", "12/12/2026 08:00")
        self.assertEqual(read, ["2026-12-13T14:05", "2026-12-22T09:30", "2026-04-12T09:30", "2026-12-12T08:00"])
        self.assertEqual(said, ["Its dates are written both ways, so these could be either: read month first, 04/12/2026 as "
                                "April 12 (lines: 4).", "line 5: its date isn't one Puck can read ('not a date')"])

    async def test_and_it_is_on_the_page(self):
        table = self.HEAD + "prep,03/12/2026 14:05:11,41.2,ng/uL,dsDNA HS\n"
        said = await self.page(f"""
          await page.until(() => page.button('Take them in'));
          page.$('input').files = [page.file('QubitData.csv', new page.TextEncoder().encode({json.dumps(table)}))];
          page.button('Take them in').click();
          await page.until(() => /1 new reading/.test(page.toast()));
          return page.$$('.amber').map((e) => e.textContent);
        """, at="#/readings")
        self.assertEqual(len(said), 1)
        self.assertIn("03/12/2026 as March 12", said[0])


class WhatAQubitWrites(Pages):
    HEAD = ("Test Name,Test Date,Qubit tube conc.,Qubit tube conc. units,Original sample conc.,Original sample conc. units,"
            "Assay Name,Sample Volume (uL),Dilution Factor\n")

    async def take_in(self, table: str) -> dict:
        status, body = await self.post("/api/v1/readings/qubit/import", {"csv": table, "name": "QubitData.csv"})
        self.assertEqual(status, 200, body)
        return body

    async def test_a_cell_that_is_no_amount_leaves_the_readings_listed(self):
        """"NaN" in one cell, and the page had no readings at all: the answer it asked for wasn't JSON."""
        await self.take_in(self.HEAD + "prep 4,12/22/2026 10:41:12,412,ng/mL,41.2,ng/uL,dsDNA HS,2,100\n"
                                       "blank,12/22/2026 10:42:12,NaN,ng/mL,nan,ng/uL,dsDNA HS,inf,1e999\n")
        rows = await self.page("""
          await page.until(() => page.$$('.readings .row').length === 2);
          return page.$$('.readings .row').map((r) => r.textContent);
        """, at="#/readings")
        self.assertIn("NaN", rows[0], "what the Qubit wrote, as it wrote it")
        self.assertIn("41.2 ng/µL", rows[1])

    async def test_nor_does_one_that_was_kept_so_before(self):
        """Readings taken in before that was put right are in their files as they were."""
        (r,) = (await self.take_in(self.HEAD + "prep 4,12/22/2026 10:41:12,412,ng/mL,41.2,ng/uL,dsDNA HS,2,100\n"))["readings"]
        folder = self.data / "instruments" / "qubit" / "2026" / "2026-12-22"
        old = json.loads((folder / f"{r['id'].rsplit('/', 1)[1]}.json").read_text())
        (folder / "104212-dsdna-hs.json").write_text(json.dumps({**old, "ng_ul": float("nan"), "at": "2026-12-22T10:42:12"}))
        seen = await self.page("""
          await page.until(() => page.$$('.readings .row').length === 2);
          return page.$$('.readings .row').map((r) => r.textContent);
        """, at="#/readings/qubit/2026-12-22/104212-dsdna-hs")
        self.assertIn("41.2 ng/µL", seen[1])
        self.assertIsNone((await self.get("/api/v1/readings/qubit/2026-12-22/104212-dsdna-hs"))[1]["ng_ul"])

    async def test_and_the_amount_read_right_takes_its_place(self):
        table = self.HEAD + "prep 4,12/22/2026 10:41:12,412,ng/mL,41.2,ng/uL,dsDNA HS,2,100\n"
        (r,) = (await self.take_in(table))["readings"]
        (f,) = (self.data / "instruments" / "qubit").rglob("*.json")
        f.write_text(json.dumps({**json.loads(f.read_text()), "ng_ul": float("nan")}))
        self.assertEqual((await self.take_in(table))["added"], 1)
        self.assertEqual((await self.get(f"/api/v1/readings/{r['id']}"))[1]["ng_ul"], 41.2)

    TAKE_IN = """
      await page.until(() => page.button('Take them in'));
      page.$('input').files = [page.file('QubitData.csv', %s)];
      page.button('Take them in').click();
      await page.until(() => page.toast());
      await page.until(() => page.$('.readings .row'));
      return { said: page.toast(), amber: page.$$('.amber').map((e) => e.textContent), row: page.$('.readings .row').textContent };
    """

    async def test_a_file_a_spreadsheet_on_windows_saved_again_has_its_units(self):
        table = self.HEAD + "plasmide n\u00b0 4,12/22/2026 10:41:12 AM,0.412,\u00b5g/mL,41.2,ng/\u00b5L,dsDNA HS,2,100\n"
        for encoding in ("cp1252", "utf-8", "utf-8-sig"):
            with self.subTest(encoding):
                seen = await self.page(self.TAKE_IN % list(table.encode(encoding)), at="#/readings")
                self.assertEqual(seen["amber"], [])
                self.assertIn("41.2 ng/\u00b5L", seen["row"])
                self.assertIn("plasmide n\u00b0 4", seen["row"])
        self.assertEqual(seen["said"], "Nothing new: all 1 were already here.")

    async def test_units_puck_does_not_know_are_said_line_by_line(self):
        body = await self.take_in(self.HEAD +
                                  "a,12/22/2026 10:41:12,412,ng/mL,41.2,ng/\ufffdL,dsDNA HS,2,100\n"
                                  "b,12/22/2026 10:42:12,412,ng/mL,41.2,,dsDNA HS,2,100\n"
                                  "c,12/22/2026 10:43:12,412,ng/mL,,,dsDNA HS,,\n"
                                  "d,12/22/2026 10:44:12,412,ng/mL,,,dsDNA HS,2,\n"
                                  "e,12/22/2026 10:45:12,Too low,ng/mL,Too low,ng/uL,dsDNA HS,2,100\n")
        self.assertEqual(body["problems"], [
            "line 2: 'ng/\ufffdL' isn't a unit Puck knows, so it is kept without its ng/\u00b5L",
            "line 3: its concentration has no units, so it is kept without its ng/\u00b5L",
            "line 4: it has no sample volume, only what was in the Qubit's tube, so it is kept without its ng/\u00b5L"])
        self.assertEqual([(r["sample"], r["ng_ul"]) for r in body["readings"]],
                         [("a", None), ("b", None), ("c", None), ("d", 41.2), ("e", None)])

    async def test_the_right_file_puts_a_reading_right_that_was_kept_without_its_amount(self):
        line = "prep 4,12/22/2026 10:41:12,412,ng/mL,41.2,%s,dsDNA HS,2,100\n"
        wrong, right = self.HEAD + line % "ng/\ufffdL", self.HEAD + line % "ng/\u00b5L"
        self.assertEqual((await self.take_in(wrong))["added"], 1)
        self.assertEqual((await self.take_in(wrong))["added"], 0, "but the same again is nothing new")
        self.assertEqual((await self.take_in(right))["added"], 1)
        listed = (await self.get("/api/v1/readings"))[1]["readings"]
        self.assertEqual([(r["sample"], r["ng_ul"]) for r in listed], [("prep 4", 41.2)], "one reading, put right")
        self.assertEqual((await self.take_in(right))["added"], 0)
        self.assertEqual((await self.take_in(wrong))["added"], 0, "nor does the wrong file take it away again")
        self.assertEqual((await self.get("/api/v1/readings"))[1]["readings"][0]["ng_ul"], 41.2)

    async def test_a_dilute_sample_is_shown_with_the_digits_it_has(self):
        body = await self.take_in(self.HEAD +
                                  "a,12/22/2026 10:41:12,1.48,ng/mL,,,dsDNA HS,2,\n"
                                  "b,12/22/2026 10:42:12,0.43,ng/mL,0.043,ng/uL,dsDNA HS,2,100\n"
                                  "c,12/22/2026 10:43:12,412,ng/mL,41.23,ng/uL,dsDNA HS,2,100\n"
                                  "d,12/22/2026 10:44:12,0,ng/mL,0,ng/uL,dsDNA HS,2,100\n"
                                  "e,12/22/2026 10:45:12,412,ng/mL,1234,ng/uL,dsDNA HS,2,100\n"
                                  "f,12/22/2026 10:46:12,99.96,ng/mL,9.996,ng/uL,dsDNA HS,2,100\n")
        shown = {}
        for one in body["readings"]:
            shown[one["sample"]] = await self.page("""
              await page.until(() => page.text().includes('What the Qubit wrote'));
              const kv = page.$$('.kv')[0].children.map((c) => c.textContent);
              return [page.$('.row.here').querySelector('b').textContent, page.$$('h2').map((x) => x.textContent).find((x) => x.includes('ng/µL')).split(' ')[0],
                      kv[kv.indexOf('in the original sample') + 1]];
            """, at=f"#/readings/{one['id']}")
        self.assertEqual(shown["a"], ["0.148", "0.148", "0.148 ng/µL (worked out)"])
        self.assertEqual(shown["b"], ["0.043", "0.043", "0.043 ng/uL"])
        self.assertEqual([shown[k][0] for k in "cdef"], ["41.2", "0", "1,234", "10"])

    async def test_what_to_do_about_a_sample_out_of_range_goes_the_right_way(self):
        flags = {"Too low": "more", "<0.50": "more", "Too high": "dilute", ">600": "dilute", "Out of range": "", "N/A": ""}
        body = await self.take_in(self.HEAD + "".join(
            f"{i},12/22/2026 10:4{i}:12,{flag},ng/mL,,ng/uL,dsDNA HS,2,100\n" for i, flag in enumerate(flags)))
        for one, (flag, advice) in zip(body["readings"], flags.items(), strict=True):
            with self.subTest(flag):
                said = await self.page("""
                  return page.until(() => page.$$('.amber').map((e) => e.textContent).find((x) => /The Qubit said/.test(x)));
                """, at=f"#/readings/{one['id']}")
                self.assertTrue(said.startswith(f"The Qubit said: {flag}."), said)
                self.assertEqual(("use more of the sample" in said, "dilute" in said), (advice == "more", advice == "dilute"), said)

    async def test_two_columns_of_one_name_are_both_kept(self):
        body = await self.take_in("Name,Date/Time,Assay Conc.,Units,Stock Conc.,Units,Assay Type,,\n"
                                  "prep 4,12/22/2026 10:41:12,0.412,ug/mL,41.2,ng/uL,dsDNA HS,x,y\n")
        _, one = await self.get(f"/api/v1/readings/{body['readings'][0]['id']}")
        self.assertEqual(one["summary"]["row"], {
            "Name": "prep 4", "Date/Time": "12/22/2026 10:41:12", "Assay Conc.": "0.412", "Units": "ug/mL",
            "Stock Conc.": "41.2", "Units (column 6)": "ng/uL", "Assay Type": "dsDNA HS", "column 8": "x", "column 9": "y"})


class Deleting(TalkedTo):
    """A dashboard on a Puck that deletes for good, for real: all of its files are the test's own."""

    SAID = "The code of the liquid nitrogen store is seven four one nine."

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for p in (mock.patch.object(forget, "SECRET_FILE", self.data / "forget.key"),
                  mock.patch.object(forget, "TOMBSTONES", self.data / "forgotten.jsonl"),
                  mock.patch.object(forget, "_journal_entries", return_value=[]),
                  mock.patch.object(review, "_read_system_journal", return_value=[]),
                  mock.patch.object(trace, "RICH_DIR", self.data / "rich"),
                  mock.patch.object(record, "RECORD_DIR", self.data / "record"),
                  mock.patch.object(audio_archive, "ARCHIVE_DIR", self.data / "audio"),
                  mock.patch.object(meaning, "FILE", self.data / "memory" / "meaning.db"),
                  mock.patch.object(meaning, "_kept", None), mock.patch.object(meaning, "_forbidden", set()),
                  mock.patch.object(app_mod, "CONVERSATIONS_FILE", self.data / "conversations.json"),
                  mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(self.data / "skills"),
                                               "PUCK_SKILLS_APPROVED": str(self.data / "skills-approved.json")})):
            p.start()
            self.addCleanup(p.stop)
        self.at = max(datetime.now() - timedelta(minutes=30), TODAY)   # (never yesterday)


class ADeletionThatLeftSome(Deleting):
    """"NOT all gone" was shown like a deletion that went well, and "found again: see 'left_behind'" was all "Check
    again" said: neither the page nor the API had where."""

    def delete(self) -> dict:
        gone = [forget.Exchange(day=self.at.date(), at=self.at, heard=self.SAID, said=["Noted."], turn="t1")]
        return forget.forget(gone, False)

    def leave(self, name: str, *lines: str) -> Path:
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")
        return path

    ROW = """
      const row = await page.until(() => page.$$('.row').find((r) => page.button('Check again', r)));
      const seen = () => ({ row: page.text(row), warned: row.classList.contains('warn') });
      const before = seen();
      page.button('Check again', row).click();
      await page.until(() => page.toast());
      return { before, after: seen(), said: page.toast(), amber: page.$('.toast').classList.contains('amber') };
    """

    async def test_says_where_on_the_page_and_to_an_agent(self):
        self.leave("archive/ear-test/transcripts.txt", "clip 13: hello", f"clip 14: {self.SAID}", "clip 15", self.SAID)
        self.assertEqual(self.delete()["verdict"], "NOT all gone")
        listed = (await self.get("/api/v1/receipts"))[1]["receipts"][0]
        left = [{"where": "data/archive/ear-test/transcripts.txt", "lines": [2, 4]}]
        self.assertEqual((listed["left_behind"], listed["unread"]), (left, []))
        _, again = await self.post("/api/v1/receipts/check", {"name": listed["name"]})
        self.assertEqual(again["left_behind"], left)
        self.assertNotIn("nitrogen", json.dumps([listed, again]), "where, never the words")
        seen = await self.page(self.ROW, at="#/memory")
        for when in ("before", "after"):
            self.assertTrue(seen[when]["warned"], when)
            self.assertIn("data/archive/ear-test/transcripts.txt, lines 2, 4", seen[when]["row"])
        self.assertEqual((seen["said"], seen["amber"]), ("Checked again: some of it is still there.", True))

    async def test_is_put_right_by_the_next_check_once_the_rest_has_gone(self):
        self.leave("archive/old.txt", self.SAID)
        self.delete()
        self.leave("archive/old.txt", "nothing here any more")
        seen = await self.page(self.ROW, at="#/memory")
        self.assertTrue(seen["before"]["warned"])
        self.assertFalse(seen["after"]["warned"])
        self.assertNotIn("old.txt", seen["after"]["row"])
        self.assertEqual((seen["said"], seen["amber"]), ("Checked again: nothing of it is left.", False))

    async def test_a_file_that_could_not_be_read_is_named(self):
        locked = self.leave("archive/locked.txt", self.SAID)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o600)
        self.assertTrue(self.delete()["verdict"].startswith("gone from every file that could be read"))
        seen = await self.page(self.ROW, at="#/memory")
        self.assertIn("Couldn't be read: data/archive/locked.txt", seen["before"]["row"])
        self.assertTrue(seen["before"]["warned"] and seen["after"]["warned"] and seen["amber"])

    async def test_one_that_cannot_be_checked_again_says_why(self):
        self.delete()
        (self.data / "forget.key").rename(self.data / "another.name")
        seen = await self.page(self.ROW, at="#/memory")
        self.assertFalse(seen["before"]["warned"])
        self.assertTrue(seen["amber"])
        self.assertIn("It can't be checked again: the key it was made with", seen["said"])

    async def test_what_a_reset_left_is_files_alone(self):
        self.assertEqual(dash._still_there({"left_behind": ["data/keep-me.bin"], "checked": {"unreadable": []}}),
                         {"left_behind": [{"where": "data/keep-me.bin", "lines": []}], "unread": []})
        self.assertEqual(dash._still_there({"found": ["data/keep-me.bin"], "unreadable": ["data/x"]}),
                         {"left_behind": [{"where": "data/keep-me.bin", "lines": []}], "unread": ["data/x"]})
        self.assertEqual(dash._still_there({"verdict": "gone"}), {"left_behind": [], "unread": []}, "nor an old receipt")

    async def test_but_one_that_went_well_looks_as_it_did(self):
        self.assertEqual(self.delete()["verdict"], "gone")
        seen = await self.page(self.ROW, at="#/memory")
        self.assertEqual((seen["before"]["warned"], seen["after"]["warned"], seen["amber"]), (False, False, False))
        self.assertIn("nothing of it is left", seen["before"]["row"])


class StandingDown(Pages):
    async def test_the_page_says_what_the_switch_does_after_it_was_used_too(self):
        """"Standing down: Puck acts on none of your machines", still there once it may act on them again."""
        machines.stand_down(True)
        seen = await self.page("""
          await page.until(() => page.$('.switch'));
          const now = () => [page.$('h2').textContent, page.$('h2').parentNode.children[1].textContent.slice(0, 30), page.$('.switch').getAttribute('aria-checked')];
          const out = [now()];
          for (const said of [/may act on your machines again/, /stands down/]) {
            page.$('.switch').click();
            await page.until(() => said.test(page.toast()));
            out.push(now());
          }
          page.net.down = true;
          page.$('.switch').click();
          await page.until(() => /isn't answering/.test(page.toast()));
          out.push(now());
          return out;
        """, at="#/machines")
        down = ["Standing down", "Puck acts on none of your mach", "false"]     # (on: Puck may act)
        self.assertEqual(seen, [down, ["Puck may act on them", "Within what each may be asked:", "true"], down, down])


class AClickOnWhatTheAddressAlreadySays(Pages):
    """The page goes everywhere by its address, and going where it already is did nothing at all."""

    async def test_opens_a_found_entry_of_the_day_that_is_open_and_that_day_in_the_list(self):
        now = datetime.now()
        notebook.add_entry("Digested pTRV2 with EcoRI.", now)
        notebook.add_entry("Ran the EcoRI digest on a gel.", now - timedelta(days=3))
        seen = await self.page("""
          const heading = () => page.$$('.cols h2').map((x) => x.textContent).at(-1);
          const search = async () => { page.type(page.$('input'), 'EcoRI'); await page.until(() => /^Found 2/.test(heading())); };
          await page.until(() => page.$('.entry'));
          const open = heading(), day = page.at().split('/').at(-1), out = [];
          await search(); page.$$('.entry a').find((a) => a.textContent.startsWith(day)).click();
          out.push(await page.until(() => heading() === open && page.$('.entry')) && 'the entry');
          await search(); page.$$('.days .row').find((r) => r.textContent.startsWith(day)).click();
          out.push(await page.until(() => heading() === open && page.$('.entry')) && 'the day');
          await search(); page.press(page.$$('.days .row').find((r) => r.textContent.startsWith(day)), 'Enter');
          out.push(await page.until(() => heading() === open && page.$('.entry')) && 'by the keyboard');
          await search(); page.$$('.entry a').find((a) => !a.textContent.startsWith(day)).click();
          out.push(await page.until(() => heading() !== open && !/^Found/.test(heading()) && page.$('.entry')?.textContent));
          return out;
        """, at="#/notebook")
        self.assertEqual(seen[:3], ["the entry", "the day", "by the keyboard"])
        self.assertIn("Ran the EcoRI digest on a gel.", seen[3], "but another day's opens as it did")

    async def test_opens_the_reading_that_was_open_before_a_qubit_file_was_taken_in(self):
        head = "Test Name,Test Date,Original Sample Conc.,Original Sample Conc. Units,Assay Name\n"
        _, body = await self.post("/api/v1/readings/qubit/import", {"csv": head + "old,12/21/2026 10:15:00,125,ng/uL,dsDNA HS\n"})
        new = head + "new,12/22/2026 10:15:00,80,ng/uL,dsDNA HS\n"
        seen = await self.page(f"""
          const shown = () => (page.$$('.cols h2').map((x) => x.textContent).find((x) => /ng\\/µL/.test(x)) || '').split(' ')[0];
          await page.until(() => shown() === '125.0');
          page.$('input').files = [page.file('QubitData.csv', new page.TextEncoder().encode({json.dumps(new)}))];
          page.button('Take them in').click();
          await page.until(() => shown() === '80.0');
          page.$$('.readings .row').find((r) => r.textContent.includes('125.0')).click();
          return page.until(() => shown() === '125.0');
        """, at=f"#/readings/{body['readings'][0]['id']}")
        self.assertTrue(seen)

    async def test_but_a_link_opened_in_a_tab_of_its_own_leaves_this_one_alone(self):
        notebook.add_entry("Digested pTRV2 with EcoRI.")
        asked = await self.page("""
          await page.until(() => page.$('.entry'));
          page.type(page.$('input'), 'EcoRI');
          const link = await page.until(() => page.$('.entry a')), before = page.net.asked.length;
          link.dispatchEvent(new page.Ev('click', { ctrlKey: true }));
          await page.sleep(100);
          return page.net.asked.slice(before);
        """, at="#/notebook")
        self.assertEqual(asked, [])


class TheMemoryPage(Pages):
    KEYS = """
      // each key goes to whatever has the keyboard then, as it does for somebody typing
      const keys = async (words) => { for (const ch of words) { const el = page.doc.activeElement; if (el && el.tagName === 'INPUT') page.type(el, el.value + ch); await page.sleep(5); } };
    """

    async def test_a_whole_word_can_be_typed_into_its_filter(self):
        """Only the first letter arrived: the box was taken out of the page and put back at every one."""
        for text in ("Has tobacco explants rooting on NAA.", "Keeps the competent cells at minus eighty.",
                     "Prefers half strength MS for rooting."):
            memory.add(text)
        seen = await self.page(self.KEYS + """
          await page.until(() => page.$$('.row').length === 3);
          const box = page.$('input[type="search"]'), facts = () => page.$$('.row').map((r) => r.textContent.split('.')[0]);
          box.focus();
          await keys('rooting');
          const out = [box.value, facts(), page.$$('h2')[0].textContent];
          await keys(' on'); out.push(facts());
          page.type(box, 'zzz'); out.push(page.text().includes('None like that.'));
          page.type(box, ''); out.push(facts().length);
          return out;
        """, at="#/memory")
        both = ["Has tobacco explants rooting on NAA", "Prefers half strength MS for rooting"]
        self.assertEqual((seen[0], sorted(seen[1]), seen[2]), ("rooting", both, "What Puck remembers (3)"))
        self.assertEqual(seen[3:], [both[:1], True, 3])


class WhatWasDeleted(Deleting):
    async def test_is_gone_from_the_page_it_was_deleted_on(self):
        """"Nothing of it is left", and further down the same page the words, under "Conversations now"."""
        self.exchange(self.at, self.SAID, "Noted.")
        memory.add("The liquid nitrogen store has a code of its own.", self.at.date(), [self.SAID])
        self.ctx._conversations = {
            "unified": Conversation([{"role": "user", "content": self.SAID}, {"role": "assistant", "content": "Noted."},
                                     {"role": "user", "content": "What is the boiling point of ethanol?"},
                                     {"role": "assistant", "content": "78 degrees."}]),
            "sim": Conversation([{"role": "user", "content": "Good morning."}])}
        seen = await self.page("""
          const card = () => page.$$('section').find((s) => /^Conversations now/.test(s.textContent));
          const now = () => card().querySelectorAll('.pre').map((x) => x.textContent), open = () => card().querySelectorAll('details').map((x) => !!x.open);
          const fact = await page.until(() => page.$$('.row').find((r) => /^The liquid nitrogen/.test(r.textContent)));
          await page.until(() => now().length === 5);
          card().querySelectorAll('details')[0].open = true;             // (one of the two, being read)
          page.button('Delete for good', fact).click();
          const go = await page.until(() => page.$$('button').find((b) => /^Delete these/.test(b.textContent)));
          go.click(); go.click();
          await page.until(() => /nothing of it is left/.test(page.toast()));
          await page.until(() => now().length !== 5);
          return [now(), open()];
        """, at="#/memory")
        self.assertEqual(seen, [["What is the boiling point of ethanol?", "78 degrees.", "Good morning."], [True, False]])

    async def test_the_other_facts_that_go_with_it_are_shown_first(self):
        """They go too, and the preview has said which since the server deletes them: the page didn't."""
        fact = "The liquid nitrogen store has a code of its own."
        others = ["Stores the cosmid clones in liquid nitrogen.", "Keeps the spare dewars in the basement."]
        self.exchange(self.at, self.SAID, "Noted.")
        for text in (fact, *others):
            memory.add(text, self.at.date(), [self.SAID])
        memory.add("Prefers TDZ to BAP.", self.at.date(), ["I like TDZ better than BAP for these plants."])
        seen = await self.page("""
          const row = (words) => page.$$('.row').find((r) => r.textContent.startsWith(words) && page.button('Delete for good', r));
          const fact = await page.until(() => row('The liquid nitrogen store has a code'));
          page.button('Delete for good', fact).click();
          const go = await page.until(() => page.$$('button').find((b) => /^Delete all of this/.test(b.textContent)));
          const shown = row('Deleting it for good') || go.closest('.row');
          const said = shown.textContent, rows = shown.querySelectorAll('.row').map((r) => r.textContent);
          go.click(); go.click();
          await page.until(() => /nothing of it is left/.test(page.toast()));
          await page.until(() => !row('Deleting it for good') && !row('The liquid nitrogen store has a code'));
          const still = page.$$('.row').map((r) => r.textContent).filter((t) => /cosmid|dewars|has a code|Prefers/.test(t));
          return [said, rows, page.toast(), still];
        """, at="#/memory")
        said, rows, toast, still = seen
        self.assertIn("2 more facts were learned from that, and go with it:", said)
        self.assertEqual(sorted(rows[1:]), sorted(others))
        self.assertIn(self.SAID, rows[0])
        for text in others:
            self.assertIn(text.rstrip("."), toast)
        self.assertEqual([f.text for f in memory.read()], ["Prefers TDZ to BAP."])
        self.assertTrue(still and all(t.startswith("Prefers TDZ to BAP.") for t in still), still)

    async def test_what_has_come_to_it_since_is_shown_before_it_goes(self):
        """Something more was learned from it between the look and the second touch: the server deletes nothing it didn't
        show, and the page stayed on the old list, whose button was refused every time."""
        fact, new = "The liquid nitrogen store has a code of its own.", "Keeps the spare dewars in the basement."
        self.exchange(self.at, self.SAID, "Noted.")
        memory.add(fact, self.at.date(), [self.SAID])
        real, looks = dash._key_of, []

        def and_meanwhile(gone, others):
            looks.append(list(others))
            if len(looks) == 1:
                memory.add(new, self.at.date(), [self.SAID])
            return real(gone, others)
        with mock.patch.object(dash, "_key_of", and_meanwhile):
            seen = await self.page("""
              const row = (words) => page.$$('.row').find((r) => r.textContent.startsWith(words) && page.button('Delete for good', r));
              const go = (words) => page.until(() => page.$$('button').find((b) => words.test(b.textContent)));
              page.button('Delete for good', await page.until(() => row('The liquid nitrogen store has a code'))).click();
              const first = await go(/^Delete these 1 for good/);
              first.click(); first.click();
              const second = await go(/^Delete all of this for good/);
              const shown = page.text().includes('Another fact was learned from that, and goes with it');
              const told = await page.until(() => /changed since it was shown/.test(page.toast()));
              second.click(); second.click();
              await page.until(() => /nothing of it is left/.test(page.toast()));
              return [shown, told];
            """, at="#/memory")
        self.assertEqual(seen, [True, True])
        self.assertEqual(memory.read(), [])


class WordsBeingWritten(TalkedTo):
    """What somebody was writing was gone as soon as the page drew itself again: an entry being changed when another was
    noted, a new one on a look at another day, a flag's note when its exchange went on."""

    HELPERS = """
      const entry = (words) => page.$$('.entry').find((e) => e.textContent.includes(words));
      const boxes = () => page.$$('textarea').map((a) => a.value).filter(Boolean);
      const change = async (words, to) => {
        const e = await page.until(() => entry(words));
        page.button('Change', e).click();
        const area = page.$('textarea', e) || page.$('input', e);
        if (to !== undefined) page.type(area, to);
        return area;
      };
    """

    def note(self, text: str, hour: int, days_ago: int = 0) -> str:
        at = TODAY.replace(hour=hour) - timedelta(days=days_ago)
        return notebook.add_entry(text, at).stem

    def texts(self, day: str) -> list[str]:
        return [e.text for e in notebook.read_day(notebook.day_of(datetime.strptime(day, "%Y-%m-%d").date()))[1]]

    async def at_the_page(self, scenario: str, at: str, **acts):
        return await self.page(self.HELPERS + scenario, at=at, **acts)

    # ── an entry being changed ──

    async def test_an_entry_being_changed_stays_when_another_is_noted(self):
        for days_ago in (0, 9):
            with self.subTest(days_ago=days_ago):
                day = self.note("Minipreps of pUC19.", 3 + days_ago, days_ago)
                seen = await self.at_the_page(f"""
                  await change('Minipreps', 'Minipreps of pUC19, eluted in 30.');
                  page.type(page.$('textarea'), 'Ordered spin columns.');
                  page.button('Note it').click();
                  await page.until(() => /Noted/.test(page.toast()));
                  await page.sleep(150);
                  const out = [page.at(), boxes()];
                  page.button('Keep this').click();
                  await page.until(() => /Changed/.test(page.toast()) && entry('eluted in 30') && !page.button('Keep this'));
                  return [...out, boxes()];
                """, at=f"#/notebook/{day}")
                self.assertEqual(seen, [f"#/notebook/{day}", ["Minipreps of pUC19, eluted in 30."], []])
                self.assertIn("Minipreps of pUC19, eluted in 30.", self.texts(day))

    async def test_and_when_another_of_its_day_is_taken_out_and_can_be_kept_then(self):
        day = self.note("Poured six gels.", 1)
        self.note("Minipreps of pUC19.", 2)
        seen = await self.at_the_page("""
          await change('Minipreps', 'Minipreps of pUC19, eluted in 30.');
          const out = page.button('Take out', entry('Poured six gels')); out.click(); out.click();
          await page.until(() => /Taken out/.test(page.toast()) && !entry('Poured six gels'));
          const kept = boxes();
          page.button('Keep this').click();
          await page.until(() => /Changed/.test(page.toast()));
          return kept;
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen, ["Minipreps of pUC19, eluted in 30."])
        self.assertEqual(self.texts(day), ["Minipreps of pUC19, eluted in 30."])

    async def test_and_on_a_look_elsewhere_with_the_keyboard_where_it_was(self):
        day, other = self.note("Minipreps of pUC19.", 2), self.note("Spun down the culture.", 2, days_ago=1)
        seen = await self.at_the_page(f"""
          await change('Minipreps', 'Minipreps of pUC19, eluted');
          await page.go('#/memory'); await page.until(() => page.$('h1').textContent === 'Memory');
          await page.go('#/notebook/{other}'); await page.until(() => entry('Spun down'));
          const there = boxes();
          await page.go('#/notebook/{day}'); await page.until(() => page.button('Keep this'));
          const area = page.$$('textarea')[1];
          area.focus(); area.setSelectionRange(3, 5);
          page.button('Take out', entry('Second')) || page.type(page.$('textarea'), 'Second.');
          area.focus();
          page.button('Note it').click();
          await page.until(() => entry('Second'));
          const now = page.doc.activeElement;
          return [there, now !== area, now.value, now.selectionStart, now.selectionEnd];
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen, [[], True, "Minipreps of pUC19, eluted", 3, 5])

    async def test_never_takes_the_place_of_words_that_were_not_seen(self):
        """Puck was told a correction while the same entry was open on the page: twice, here."""
        day = self.note("Ran at 120 bolts.", 2)
        path, told = notebook.day_of(TODAY.date()), iter(("Ran at 120 volts for an hour.", "Ran at 120 volts for ninety minutes."))

        def corrected():
            e = notebook.read_day(path)[1][0]
            notebook.change_entry(path, e.index, e.sha, next(told))
        seen = await self.at_the_page("""
          await change('120 bolts', 'Ran at 120 volts.');
          const out = [];
          for (const now of ['for an hour', 'for ninety minutes']) {
            await page.act('corrected');
            page.button('Keep this').click();
            await page.until(() => /changed since it was read/.test(page.toast()) && entry(now));
            out.push(entry(now).textContent.includes(`It says now:Ran at 120 volts ${now}.`), boxes());
          }
          page.button('Keep this').click();
          await page.until(() => /^Changed/.test(page.toast()) && !entry('It says now'));
          return [...out, boxes()];
        """, at=f"#/notebook/{day}", corrected=corrected)
        self.assertEqual(seen, [True, ["Ran at 120 volts."], True, ["Ran at 120 volts."], []])
        self.assertEqual(self.texts(day), ["Ran at 120 volts."])
        self.assertIn("Ran at 120 volts for ninety minutes.", [v["text"] for v in notebook.history(day)], "kept, as ever")

    async def test_that_was_taken_out_meanwhile_can_be_noted_anew(self):
        day = self.note("Ran at 120 bolts.", 2)
        path = notebook.day_of(TODAY.date())

        def out():
            e = notebook.read_day(path)[1][-1]
            notebook.change_entry(path, e.index, e.sha, None)
        await self.at_the_page("""
          await change('120 bolts', 'Ran at 120 volts.');
          await page.act('out');
          page.button('Keep this').click();
          await page.until(() => entry("isn't there any more"));
          page.button('Note it', entry("isn't there any more")).click();
          await page.until(() => /Noted/.test(page.toast()) && entry('Ran at 120 volts.') && !entry("isn't there any more"));
        """, at=f"#/notebook/{day}", out=out)
        self.assertEqual(self.texts(day), ["Ran at 120 volts."])

    async def test_stays_when_the_page_cannot_be_drawn_again(self):
        day = self.note("Poured six gels.", 1)
        self.note("Minipreps of pUC19.", 2)
        seen = await self.at_the_page("""
          await change('Minipreps', 'Minipreps of pUC19, eluted in 30.');
          page.net.before = async (m, path) => { if (m === 'GET') throw new TypeError('no network'); };
          const out = page.button('Take out', entry('Poured six gels')); out.click(); out.click();
          await page.until(() => /isn't answering/.test(page.toast()));
          return boxes();
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen, ["Minipreps of pUC19, eluted in 30."])

    async def test_but_what_was_given_up_is_gone_and_what_was_kept_is_closed(self):
        day = self.note("Minipreps of pUC19.", 2)
        seen = await self.at_the_page(f"""
          await change('Minipreps', 'Something else.');
          page.button('Never mind').click();
          await page.until(() => !page.button('Never mind'));
          await page.go('#/memory'); await page.go('#/notebook/{day}'); await page.until(() => entry('Minipreps'));
          const out = [boxes(), !!page.button('Keep this')];
          await change('Minipreps'); await page.go('#/memory'); await page.act('changed');   // (opened, nothing written)
          await page.go('#/notebook/{day}'); await page.until(() => entry('by voice'));
          return [...out, boxes(), page.text().includes('It says now')];
        """, at=f"#/notebook/{day}", changed=lambda: notebook.change_entry(
            notebook.day_of(TODAY.date()), 0, notebook.read_day(notebook.day_of(TODAY.date()))[1][0].sha, "Minipreps, by voice."))
        self.assertEqual(seen, [[], False, [], False])

    # ── a new one ──

    async def test_a_new_entry_begun_before_the_days_came_stays_and_nobody_is_taken_back(self):
        self.note("Spun down the culture.", 2)
        slow = "page.net.after = async (m, path) => { if (path.endsWith('/notebook/days')) await page.sleep(500); };"
        seen = await self.at_the_page(slow + """
          const box = await page.until(() => page.$('textarea'));
          page.type(box, 'Plates look contaminated');
          await page.until(() => entry('Spun down'));
          return [page.$('textarea').value, page.doc.activeElement === box, page.at()];
        """, at="#/notebook")
        self.assertEqual(seen, ["Plates look contaminated", True, f"#/notebook/{TODAY:%Y-%m-%d}"])
        seen = await self.at_the_page(slow + """
          await page.until(() => page.$('textarea'));
          await page.go('#/memory'); await page.until(() => page.$('h1').textContent === 'Memory');
          await page.sleep(800);
          return [page.at(), page.$('h1').textContent];
        """, at="#/notebook")
        self.assertEqual(seen, ["#/memory", "Memory"])

    async def test_a_new_one_stays_on_a_look_at_another_day_and_after_a_new_sign_in(self):
        day, other = self.note("Minipreps of pUC19.", 2), self.note("Spun down the culture.", 2, days_ago=1)
        seen = await self.at_the_page(f"""
          await page.until(() => entry('Minipreps'));
          page.type(page.$('textarea'), 'Plates look contaminated');
          (await page.until(() => page.$$('.days .row').find((r) => r.textContent.startsWith('{other}')))).click();
          await page.until(() => entry('Spun down'));
          const out = [boxes()], row = await page.until(() => page.$$('.days .row').find((r) => r.textContent.startsWith('{day}')));
          page.net.out = true;                                                    // (the sign-in runs out)
          row.click();
          const token = await page.until(() => page.$('input[type="password"]'));
          page.net.out = false;
          page.type(token, {json.dumps(self.token)}); page.$('form').dispatchEvent(new page.Ev('submit'));
          await page.until(() => entry('Minipreps'));
          out.push(boxes());
          page.button('Sign out').click();                                        // (this one is meant)
          await page.until(() => page.$('input[type="password"]'));
          page.type(page.$('input[type="password"]'), {json.dumps(self.token)}); page.$('form').dispatchEvent(new page.Ev('submit'));
          await page.until(() => entry('Minipreps'));
          out.push(boxes());
          return out;
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen, [["Plates look contaminated"], ["Plates look contaminated"], []])

    async def test_what_is_typed_while_it_is_being_sent_stays_and_what_was_sent_is_gone_wherever_one_is_by_then(self):
        day, other = self.note("Minipreps of pUC19.", 2), self.note("Spun down the culture.", 2, days_ago=1)
        slow = "page.net.after = async (m, path) => { if (path.endsWith('/entries')) await page.sleep(300); };"
        seen = await self.at_the_page(f"""
          {slow}
          await page.until(() => entry('Minipreps'));
          page.type(page.$('textarea'), 'Poured plates.');
          page.button('Note it').click(); await page.sleep(100);
          page.type(page.$('textarea'), 'Poured plates. Twelve of them.');
          await page.until(() => /Noted/.test(page.toast()));
          const out = [boxes()];
          page.type(page.$('textarea'), 'Labelled them.');
          page.button('Note it').click(); await page.sleep(50);
          await page.go('#/notebook/{other}'); await page.until(() => entry('Spun down'));
          await page.until(() => !boxes().length);
          return [...out, boxes(), page.at()];
        """, at=f"#/notebook/{day}")
        self.assertEqual(seen, [["Poured plates. Twelve of them."], [], f"#/notebook/{other}"])
        self.assertEqual(self.texts(day)[1:], ["Poured plates.", "Labelled them."])

    async def test_but_a_new_entry_opens_its_day_as_it_did(self):
        old = self.note("Spun down the culture.", 2, days_ago=3)
        seen = await self.at_the_page("""
          await page.until(() => entry('Spun down'));
          page.type(page.$('textarea'), 'Poured plates.');
          page.button('Note it').click();
          await page.until(() => entry('Poured plates.'));
          return [page.at(), boxes()];
        """, at=f"#/notebook/{old}")
        self.assertEqual(seen, [f"#/notebook/{TODAY:%Y-%m-%d}", []])

    # ── facts and to-dos ──

    async def test_a_fact_being_changed_stays_and_so_does_a_new_one(self):
        memory.add("The red incubator is at 28 degrees.")
        memory.add("Has tobacco explants rooting on NAA.")
        rows = "const row = (words) => page.$$('.row').find((r) => r.textContent.includes(words) || page.$$('input', r).some((i) => i.value.includes(words)));"
        seen = await self.at_the_page(rows + """
          await page.until(() => row('red incubator'));
          page.button('Change', row('red incubator')).click();
          const input = page.$('input', row('red incubator'));
          page.type(input, 'The red incubator is at 30 degrees.');
          const box = page.$$('input').find((i) => i.getAttribute('placeholder') === 'Remember that…');
          page.type(box, 'The blue one is at 37.');
          page.button('Remember').click();
          await page.until(() => row('blue one') && box.value === '');
          const filter = page.$('input[type="search"]'), edit = () => (page.$$('.row input')[0] || { value: null }).value, out = [edit()];
          page.type(filter, 'tobacco'); out.push(edit()); page.type(filter, ''); out.push(edit());
          page.type(box, 'The third');
          await page.go('#/todo'); await page.until(() => page.$('h1').textContent === 'To-do');
          page.type(page.$('input'), 'Order more');
          await page.go('#/memory'); await page.until(() => row('blue one'));
          out.push(edit(), page.$('input').value);
          page.button('Keep this').click(); await page.until(() => /Changed/.test(page.toast()) && !page.button('Keep this'));
          await page.go('#/todo'); await page.until(() => page.$('h1').textContent === 'To-do');
          return [...out, page.$('input').value];
        """, at="#/memory")
        new = "The red incubator is at 30 degrees."
        self.assertEqual(seen, [new, None, new, new, "The third", "Order more"])
        self.assertIn(new, [f.text for f in memory.read()])

    async def test_a_fact_changed_or_forgotten_elsewhere_leaves_the_words_to_keep_or_not(self):
        memory.add("The red incubator is at 28 degrees.")

        def forget():
            memory.forget_exactly(*[(f.text, f.on) for f in memory.read()][0])
        seen = await self.at_the_page("""
          await page.until(() => page.button('Change'));
          page.button('Change').click(); page.type(page.$('.row input'), 'The red incubator is at 30 degrees.');
          await page.act('forget');
          page.button('Keep this').click();
          const e = await page.until(() => entry("isn't there any more"));
          const out = [page.$('textarea', e).value];
          page.button('Remember it', e).click();
          await page.until(() => /Kept/.test(page.toast()) && !entry("isn't there any more"));
          page.button('Change').click(); page.type(page.$('.row input'), 'Never kept.');
          const b = page.button('Forget'); b.click(); b.click();
          await page.until(() => /Forgotten/.test(page.toast()) && /Nothing yet/.test(page.text()));
          return [...out, page.text().includes("isn't there any more")];
        """, at="#/memory", forget=forget)
        self.assertEqual(seen, ["The red incubator is at 30 degrees.", False], "forgotten here, its change goes with it")

    # ── a flag's note ──

    NOTE = """
      const card = (words) => page.$$('.turn').find((c) => c.textContent.includes(words));
      const note = (c) => { const i = page.$('input', c); return i && i.value; };
    """

    def asked(self) -> tuple[str, dict]:
        """An exchange that is still going on: the id of its turn, and what makes it go on."""
        at = TODAY + timedelta(hours=10)
        turn = f"{at:%Y%m%d-%H%M%S}-0a0a0a"
        for after, text in ((0, "heard 2.1s of speech at -28 dBFS: 'How much agar for a litre?'"), (1, "say: Fifteen grams.")):
            self.write(at + timedelta(seconds=after), text, turn)
        return turn, {"goes_on": lambda: self.write(at + timedelta(seconds=2), "say: For plates, that is.", turn)}

    async def test_a_note_for_a_flag_stays_when_its_exchange_goes_on(self):
        self.exchange(TODAY + timedelta(hours=9), "Set a timer.", "Done.")
        turn, acts = self.asked()
        seen = await self.at_the_page(self.NOTE + """
          await page.until(() => card('agar') && page.$('.chip.live'));
          page.button('Flag', card('agar')).click();
          const out = [page.doc.activeElement === page.$('input', card('agar'))];
          page.type(page.$('input', card('agar')), 'It meant top agar'); page.$('input', card('agar')).setSelectionRange(3, 3);
          await page.act('goes_on');
          await page.until(() => /For plates, that is/.test(card('agar').textContent));
          const box = page.$('input', card('agar'));
          out.push(box.value, page.doc.activeElement === box, box.selectionStart);
          page.button('Searches').click(); out.push(!!card('agar'));
          page.button('All').click(); out.push(note(card('agar')));
          await page.go('#/memory'); await page.go('#/conversations'); await page.until(() => card('agar'));
          out.push(note(card('agar')));
          page.button('Flag it', card('agar')).click();
          await page.until(() => /Flagged/.test(page.toast()) && page.button('Unflag', card('agar')));
          out.push(page.$('input', card('agar')), card('agar').textContent.includes('flagged: It meant top agar'), /For plates, that is/.test(card('agar').textContent));
          return out;
        """, at="#/conversations", **acts)
        words = "It meant top agar"
        self.assertEqual(seen, [True, words, True, 3, False, words, words, None, True, True])
        self.assertEqual(review.flags(TODAY.date())[turn]["note"], words)

    async def test_and_one_with_nothing_in_it_yet_stays_open_when_it_does(self):
        _, acts = self.asked()
        seen = await self.at_the_page(self.NOTE + """
          await page.until(() => card('agar') && page.$('.chip.live'));
          page.button('Flag', card('agar')).click();
          await page.act('goes_on');
          await page.until(() => /For plates, that is/.test(card('agar').textContent));
          const out = [note(card('agar')), page.doc.activeElement === page.$('input', card('agar'))];
          page.button('Flag it', card('agar')).click();
          await page.until(() => page.button('Unflag', card('agar')));
          page.button('Unflag', card('agar')).click();
          await page.until(() => page.button('Flag', card('agar')));
          return [...out, note(card('agar'))];
        """, at="#/conversations", **acts)
        self.assertEqual(seen, ["", True, None], "and is closed again once it was flagged, or the flag taken off")


class Midnight(date):
    """A clock of the server's own days, which a test puts on."""
    now = TODAY.date()

    @classmethod
    def today(cls):
        return cls.now


class ConversationsLive(TalkedTo):
    CARDS = """
      const heard = () => page.$$('.turn .heard').map((x) => x.textContent.replace(/[“”]/g, ''));
      const live = () => page.until(() => page.$('.chip.live'));
      const count = () => page.$$('main .tiny').map((x) => x.textContent).find((x) => /exchange/.test(x));
      const empty = () => page.$$('main .empty').map((x) => x.textContent);
    """
    ENTRY = ("Start a lab entry.", "Loaded five microliters of sample A in lane two.", "Then ran the gel at 120 volts.", "End entry.")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        p = mock.patch.object(exchanges, "date", Midnight)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, Midnight, "now", TODAY.date())
        self.at = TODAY + timedelta(hours=9)

    async def cards(self, scenario: str, at: str = "#/conversations", **acts):
        return await self.page(self.CARDS + scenario, at=at, **acts)

    def piece(self, i: int) -> str:
        """What was said i-th for one lab entry: every piece is logged under the turn that began it."""
        self.exchange(self.at + timedelta(seconds=20 * i), self.ENTRY[i], "Got it.", turn=f"{self.at:%Y%m%d-%H%M%S}-aaaaaa")
        return self.ENTRY[i]

    async def test_each_piece_of_a_lab_entry_has_its_place(self):
        """Live, each took the place of the one before: of four said, the page had the last."""
        acts = {f"say{i}": lambda i=i: self.piece(i) for i in range(4)}
        seen = await self.cards("""
          await live();
          const out = [];
          for (let i = 0; i < 4; i++) { const words = await page.act(`say${i}`); await page.until(() => heard().includes(words)); out.push(heard()); }
          return out;
        """, **acts)
        self.assertEqual(seen, [list(reversed(self.ENTRY[:n])) for n in (1, 2, 3, 4)])

    async def test_and_keeps_it_when_the_next_thing_is_said(self):
        for i in range(4):
            self.piece(i)
        seen = await self.cards("""
          await live(); await page.until(() => heard().length === 4);
          await page.act('next'); await page.until(() => heard().length === 5);
          page.button('Flag', page.$$('.turn')[4]).click(); page.button('Flag it').click();
          await page.until(() => page.$$('.turn').filter((c) => page.button('Unflag', c)).length === 4);   // (a flag is the whole turn's)
          return heard();
        """, next=lambda: bool(self.exchange(self.at + timedelta(minutes=9), "What time is it?", "Nine past nine.")))
        self.assertEqual(seen, ["What time is it?", *reversed(self.ENTRY)])

    async def test_an_exchange_has_an_id_of_its_own_and_its_turns(self):
        for i in range(4):
            self.piece(i)
        turns = (await self.get("/api/v1/conversations/turns"))[1]["turns"]
        turn = f"{self.at:%Y%m%d-%H%M%S}-aaaaaa"
        self.assertEqual([t["turn"] for t in turns], [turn] * 4)
        self.assertEqual([t["id"] for t in turns], [f"{turn}-4", f"{turn}-3", f"{turn}-2", turn], "the first has its turn's, as ever")

    async def test_what_was_deleted_while_the_page_was_away_is_off_it_when_it_is_back(self):
        """"Nothing of it is left", and it was on the page that woke up, live, words and all."""
        said = self.at, "The password for the freezer alarm is tulip.", "Noted."
        turn = self.exchange(*said)
        self.exchange(self.at + timedelta(minutes=1), "What is the boiling point of ethanol?", "78 degrees.")
        log = privlog.path(TODAY.date())

        def delete():
            log.write_text("".join(line + "\n" for line in log.read_text().splitlines() if turn not in line))
        for closed in (False, True):   # (the browser's own way back, and the page's after an answer that was no stream)
            with self.subTest(closed=closed):
                seen = await self.cards(f"""
                  await live(); await page.until(() => heard().length === 2);
                  const es = page.EventSource.all[0];
                  if ({json.dumps(closed)}) {{ es.close(); es.fire(new page.Ev('error')); }} else {{ page.net.down = true; es.drop(); }}
                  await page.until(() => /reconnecting/.test(page.text()));
                  await page.act('delete');
                  page.net.down = false; await live();
                  await page.until(() => heard().length === 1);
                  return [heard(), count()];
                """, delete=delete)
                self.assertEqual(seen, [["What is the boiling point of ethanol?"], "1 of 1 exchange today"])
                self.exchange(*said)

    async def test_and_a_note_being_written_stays_when_the_page_comes_back(self):
        self.exchange(self.at, "What is the boiling point of ethanol?", "78 degrees.")
        seen = await self.cards("""
          await live(); page.button('Flag').click(); page.type(page.$('.turn input'), 'At what pressure');
          page.net.down = true; page.EventSource.all[0].drop(); await page.until(() => /reconnecting/.test(page.text()));
          page.net.down = false; await live(); await page.sleep(300);
          return [page.$('.turn input').value, page.doc.activeElement === page.$('.turn input')];
        """)
        self.assertEqual(seen, ["At what pressure", True])

    async def test_what_is_heard_while_the_day_is_asked_for_comes_too(self):
        """Between the day's answer and the stream's first look at it, an exchange was on neither."""
        self.exchange(self.at, "What time is it?", "Nine.")
        for slow in ("/turns", "/live"):
            with self.subTest(slow=slow):
                words = f"Blank, before {slow[1:]}."
                seen = await self.cards(f"""
                  let first = true;
                  const say = async (m, path) => {{
                    if (!first || !path.includes('{slow}')) return;
                    first = false;
                    if ('{slow}' === '/live') await page.until(() => heard().length);   // (the day is on the page)
                    await page.act('say');
                  }};
                  if ('{slow}' === '/turns') page.net.after = say; else page.net.before = say;
                  await page.until(() => heard().includes({json.dumps(words)}));
                  return true;
                """, say=lambda words=words: bool(self.exchange(self.at + timedelta(minutes=1), words, "Done.")))
                self.assertTrue(seen)

    async def test_nor_is_it_missed_by_an_agent(self):
        """Heard after the stream had read the day, and before it took down how far that was."""
        self.exchange(self.at, "What time is it?", "Nine.")
        real, heard = exchanges.day_turns, []

        def day_turns(day):
            out = real(day)
            if not heard:
                heard.append(self.exchange(self.at + timedelta(minutes=1), "Blank.", "Done."))
            return out
        with mock.patch.object(exchanges, "day_turns", day_turns):
            r = await self.client.get("/api/v1/conversations/live", headers=self.agent())
            while True:
                line = (await asyncio.wait_for(r.content.readline(), 5)).decode()
                if line.startswith('data: {"'):
                    break
            r.close()
        self.assertEqual(json.loads(line[6:])["heard"], "Blank.")

    async def test_nothing_is_sent_twice_to_a_page_that_has_it(self):
        self.exchange(self.at, "What time is it?", "Nine.")
        body = (await self.get("/api/v1/conversations/turns"))[1]

        async def lines(query: str) -> str:
            r, out = await self.client.get(f"/api/v1/conversations/live{query}", headers=self.agent()), []
            try:
                while True:
                    out.append((await asyncio.wait_for(r.content.readline(), 0.4)).decode())
            except TimeoutError:
                r.close()
                return "".join(out)
        there = json.dumps({"day": f"{TODAY:%Y-%m-%d}", "ids": [body["turns"][0]["id"]]})
        ready = f"id: {TODAY:%Y-%m-%d}\nevent: ready\ndata: "
        self.assertEqual(await lines(f"?since={body['as_of']}"), f"{ready}{there}\n\n")
        self.assertEqual(await lines(""), f"{ready}{{}}\n\n", "but an agent that doesn't ask is told what it was")
        self.assertIn("event: turn", await lines("?since=somethingelse"))

    async def test_at_midnight_the_page_goes_on_to_the_new_day(self):
        """Yesterday's stayed under "today", with the new day's put on top of them."""
        self.exchange(self.at, "What time is it?", "Nine.")
        tomorrow = self.at + timedelta(days=1)

        def midnight():
            Midnight.now = tomorrow.date()
        seen = await self.cards("""
          await live(); await page.until(() => heard().length === 1);
          await page.act('midnight');
          await page.until(() => !heard().length);
          const out = [count(), empty(), page.$$('.legend a').map((a) => a.textContent)];
          await page.act('say'); await page.until(() => heard().length);
          return [...out, heard(), count(), empty()];
        """, midnight=midnight, say=lambda: bool(self.exchange(tomorrow, "Good morning.", "Good morning.")))
        self.assertEqual(seen, ["0 of 0 exchanges today", ["Nothing said to Puck yet that day."], ["today", f"{TODAY:%Y-%m-%d}"],
                                ["Good morning."], "1 of 1 exchange today", []])

    async def test_except_from_a_day_that_was_asked_for_or_a_note_being_written(self):
        self.exchange(self.at, "What time is it?", "Nine.")
        self.exchange(self.at + timedelta(minutes=1), "What is the boiling point of ethanol?", "78 degrees.")

        def midnight():
            Midnight.now = TODAY.date() + timedelta(days=1)
        seen = await self.cards("""
          await live(); await page.act('midnight');
          await page.until(() => /not today any more/.test(page.text()));
          return [heard().length, count()];
        """, at=f"#/conversations/{TODAY:%Y-%m-%d}", midnight=midnight)
        self.assertEqual(seen, [2, f"2 of 2 exchanges on {TODAY:%Y-%m-%d}"])
        Midnight.now = TODAY.date()
        seen = await self.cards("""
          await live(); page.button('Flag', page.$$('.turn')[0]).click(); page.type(page.$('.turn input'), 'At what pressure');
          await page.act('midnight'); await page.until(() => heard().length === 1);
          page.button('Flag it').click(); await page.until(() => page.button('Unflag'));
          return heard();
        """, midnight=midnight)
        self.assertEqual(seen, ["What is the boiling point of ethanol?"])
        self.assertEqual([f["note"] for f in review.flags(TODAY.date()).values()], ["At what pressure"])

    async def test_nothing_said_yet_goes_when_something_is(self):
        """"Nothing said to Puck yet that day." stayed there under the day's first exchange, each morning."""
        seen = await self.cards("""
          await live(); await page.until(() => empty().length);
          const out = [empty()];
          page.button('Searches').click();
          await page.act('say'); await page.until(() => /1 exchange/.test(count()));
          out.push(empty(), count());                                   // (one that the filter hides is counted, too)
          page.button('All').click(); out.push(empty(), heard(), count());
          return out;
        """, say=lambda: bool(self.exchange(self.at, "Good morning.", "Good morning.")))
        self.assertEqual(seen, [["Nothing said to Puck yet that day."], ["None of these."], "0 of 1 exchange today",
                                [], ["Good morning."], "1 of 1 exchange today"])

    async def test_a_page_opened_while_puck_is_down_has_the_day_once_it_is_up(self):
        self.exchange(self.at, "What time is it?", "Nine.")
        seen = await self.cards("""
          page.net.down = true; await page.until(() => /isn't answering/.test(page.text()));
          page.net.down = false; await live(); await page.until(() => heard().length);
          return [heard(), count(), /isn't answering/.test(page.text())];
        """)
        self.assertEqual(seen, [["What time is it?"], "1 of 1 exchange today", False])


class FlaggedOnAnotherDay(Deleting):
    """"Flagged for tonight's review." and no report ever listed it: its own day's was written already."""

    HEARD, SAID_THEN = "What's the melting temperature of this primer?", "It is 58 degrees."

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(setattr, Midnight, "now", TODAY.date())
        self.reports = notebook.NOTEBOOK_DIR / review.FOLDER
        self.then = TODAY - timedelta(days=2) + timedelta(hours=15, minutes=10)
        self.turn = self.exchange(self.then, self.HEARD, self.SAID_THEN)

    def night(self, after: date) -> str:
        """The nightly review as its timer runs it, in the night after that day: that day's report."""
        Midnight.now = after + timedelta(days=1)
        with mock.patch.object(review, "date", Midnight):
            self.assertEqual(review.main(["--out", str(self.reports)]), 0)
        return self.report(after)

    def report(self, day: date) -> str:
        path = self.reports / f"{day:%Y-%m-%d}.md"
        return path.read_text() if path.exists() else ""

    async def flag(self, note: str = "", at: datetime | None = None, turn: str = "") -> None:
        status, _ = await self.post("/api/v1/conversations/flag", {
            "day": f"{at or self.then:%Y-%m-%d}", "turn": turn or self.turn, "note": note})
        self.assertEqual(status, 200)

    async def test_is_in_the_report_of_the_day_it_was_flagged_on(self):
        self.record(self.then, self.HEARD)
        own = self.night(self.then.date())
        self.assertNotIn("Flagged", own)
        said = await self.page("""
          (await page.until(() => page.button('Flag'))).click();
          page.type(page.$('.turn input'), 'wrong: it is 64');
          page.button('Flag it').click();
          return await page.until(() => page.toast());
        """, at=f"#/conversations/{self.then:%Y-%m-%d}")
        self.assertEqual(said, "Flagged for tonight's review.")
        report = self.night(TODAY.date())          # (and nothing else was said today: a report all the same)
        part = report.partition("\n## Flagged by you, of earlier days\n")[2]
        self.assertIn(f'- **{self.then:%Y-%m-%d %H:%M:%S}** "{self.HEARD}"', part)
        self.assertIn("Wrong: it is 64.", part)
        self.assertIn(self.SAID_THEN, part)
        self.assertRegex(part, r"Audio: .*\.wav")
        self.assertNotIn("\n## Flagged by you\n", report)
        self.assertEqual(self.report(self.then.date()), own, "its own report is as it was read")
        self.assertEqual(self.night((TODAY + timedelta(days=1)).date()), "", "once")

    async def test_every_piece_of_a_dictated_entry_is(self):
        """They are of one turn: the last alone was in the report, "End entry."."""
        pieces = ("Start a lab entry.", "Loaded five microliters of sample A in lane two.", "End entry.")
        for i, words in enumerate(pieces):
            self.exchange(self.at + timedelta(seconds=20 * i), words, "Got it.", turn=f"{self.at:%Y%m%d-%H%M%S}-bbbbbb")
        await self.flag("the lane is three", at=self.at, turn=f"{self.at:%Y%m%d-%H%M%S}-bbbbbb")
        part = self.night(TODAY.date()).partition("\n## Flagged by you\n")[2]
        for words in pieces:
            self.assertIn(f'"{words}"', part)

    async def test_with_a_note_added_since_it_was_in_its_own(self):
        then = self.then + timedelta(minutes=5)

        class Then(datetime):
            @classmethod
            def now(cls, tz=None):
                return then
        with mock.patch.object(review, "datetime", Then):
            await self.flag()
        self.assertIn("\n## Flagged by you\n", self.night(self.then.date()))
        self.assertEqual(self.night(TODAY.date()), "")
        await self.flag("wrong: it is 64")
        self.assertIn("Wrong: it is 64.", self.night(TODAY.date()))

    async def test_but_not_in_two_when_its_own_is_only_written_that_night(self):
        self.exchange(self.at, "What time is it?", "Nine.")
        await self.flag("wrong: it is 64")
        report = self.night(TODAY.date())          # (the box was off on the nights before)
        self.assertIn("Wrong: it is 64.", self.report(self.then.date()))
        self.assertNotIn("Flagged", report)

    async def test_but_one_of_the_day_itself_is_where_it_was(self):
        turn = self.exchange(self.at, "What time is it?", "Nine.")
        await self.flag("slow", at=self.at, turn=turn)
        report = self.night(TODAY.date())
        self.assertRegex(report, r'\n## Flagged by you\n\nMarked on .*\n\n- \*\*\d\d:\d\d:\d\d\*\* "What time is it\?"')
        self.assertNotIn("earlier days", report)

    async def test_and_goes_from_it_when_the_exchange_is_deleted_for_good(self):
        """The report has another day's name than the exchange: an entry of it with its time alone would have stayed."""
        short = self.exchange(self.then + timedelta(hours=1), "Blank.", "Done.")
        other = self.exchange(self.then + timedelta(hours=2), "What time is it?", "Ten past five.")
        self.night(self.then.date())
        await self.flag("not what I asked")
        await self.flag("too loud", turn=short)
        await self.flag("slow", turn=other)
        self.assertEqual(self.night(TODAY.date()).count("- **20"), 3)
        gone = [forget.Exchange(day=self.then.date(), at=self.then, heard=self.HEARD, said=[self.SAID_THEN], turn=self.turn),
                forget.Exchange(day=self.then.date(), at=self.then + timedelta(hours=1), heard="Blank.", said=["Done."],
                                turn=short)]
        self.assertEqual(forget.forget(gone, False)["verdict"], "gone")
        left = self.report(TODAY.date())
        for words in ("melting", "58 degrees", "not what I asked".capitalize(), "Blank", "Too loud", self.turn, short):
            self.assertNotIn(words, left)
        self.assertIn('"What time is it?"', left)
        self.assertIn("Slow.", left)


class HowPuckIs(Pages):
    """The Overview's big line: "Puck is well", over "not hearing", and over a box that was off."""

    LOOK = """
      const look = () => ({ head: page.$('.big').textContent, said: page.$('.said').textContent, chips: page.$$('.chips .chip').map((c) => c.textContent) });
      const again = (head) => { page.doc.fire(new page.Ev('visibilitychange')); return page.until(() => look().head === head); };   // (it asks at once)
      await page.until(() => page.$('.big') && page.$('.big').textContent !== 'Puck');
    """

    async def head(self, **is_so) -> str:
        for name, value in is_so.items():
            setattr(self.ctx, name, value)
        return (await self.page(self.LOOK + "return look();", at="#/overview"))["head"]

    async def test_says_so_when_nobody_can_talk_to_it(self):
        self.assertEqual(await self.head(voice_ready=False, voice_error="RuntimeError: no speech model"),
                         "Puck can't hear or speak")
        with mock.patch.object(dash.health, "server_checks", return_value={"brain": False, "brain_why": "no answer"}):
            self.assertEqual(await self.head(), "Puck can't hear or speak", "that before anything else")

    async def test_and_that_it_is_starting_while_it_does(self):
        self.assertEqual(await self.head(voice_ready=False, voice_error=None), "Puck is starting")

    async def test_but_says_the_rest_as_it_did(self):
        self.assertEqual(await self.head(), "Puck is well")
        with mock.patch.object(dash.machines, "standing_down", return_value=True):
            self.assertEqual(await self.head(), "Puck is standing down")
        with mock.patch.object(dash.health, "server_checks", return_value={"brain": False, "brain_why": "no answer"}):
            self.assertEqual(await self.head(), "Puck can't think right now")

    async def test_says_when_it_does_not_answer_and_when_it_does_again(self):
        out = await self.page(self.LOOK + """
          const well = look();
          page.net.down = true; await again("Puck isn't answering");
          const off = look();
          page.net.down = false; await again('Puck is well');
          return { well, off, back: look() };
        """, at="#/overview")
        self.assertEqual(out["off"], {"head": "Puck isn't answering", "said": "is the box on? · below is how it was",
                                      "chips": []})
        self.assertEqual((out["well"]["head"], out["back"]), ("Puck is well", {**out["well"], "said": out["back"]["said"]}))
        out = await self.page("""
          page.net.down = true;
          await page.until(() => /answering/.test(page.text()));
          return [page.$('.big').textContent, page.$('.said').textContent];
        """, at="#/overview")
        self.assertEqual(out[0], "Puck isn't answering")


class TheTimersOnTheWatch(Pages):
    """Its seconds left stood there bare ("gel · 750"), and a ringing one without a name as the watch's own JSON."""

    async def test_say_how_long_each_has_and_which_is_ringing(self):
        timers = [{"id": i, "label": label, "remaining": left, "duration": 900, "ringing": ringing, "snoozed": snoozed}
                  for i, (label, left, ringing, snoozed) in enumerate((
                      ("gel", 750, False, False), ("heat shock", 42, False, False), ("overnight", 7500, False, False),
                      ("", 0, True, False), ("plates", 240, False, True)))]

        class Watch:
            body, via, listening, busy = types.SimpleNamespace(kind="watch", model="Pixel Watch"), "", False, False

            async def device_tool(self, name, args, wait_s=0):
                return "ok", {"timers": timers}
        self.ctx.live_sessions["02:00:00:00:00:0a"] = Watch()
        rows = await self.page("""
          (await page.until(() => page.button('Ask for them'))).click();
          const card = await page.until(() => page.$$('.card').find((c) => c.textContent.startsWith('Timers') && page.$('.row', c)));
          return page.$$('.row', card).map((r) => r.textContent);
        """, at="#/overview")
        self.assertEqual(rows, ["gel · 12 min 30 s left", "heat shock · 42 s left", "overnight · 2 h 5 min left",
                                "a timer · ringing", "plates · 4 min 0 s left, snoozed"])


class GivingAVoiceToPuck(WithVoices):
    """In the voice tuner a voice's name stayed in the box when another was started from: "Give it to Puck" then put that
    one in the first one's place, for good."""

    TOOLS = """
      const own = (name) => t.until(() => t.button(name.toUpperCase()));
      const give = async () => { t.$('said').textContent = ''; t.$('give').click(); return await t.until(() => t.said()); };
      const higher = () => t.$$('.dial').find((x) => x.getAttribute('aria-label') === 'Pitch').dispatchEvent(new t.Ev('keydown', { key: 'PageUp' }));
      const boxes = () => [t.$('name').value, t.$('about').value];
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        p = mock.patch.object(dash, "VOICE_EVERY_S", 0.0)
        p.start()
        self.addCleanup(p.stop)
        self.book.put(voices.make("alarm", {"bf_emma": 1.0}, 1.2, about="sharp, for alarms", known=test_voices.KOKORO))

    async def at_it(self, scenario: str):
        return await self.tuner(self.TOOLS + scenario)

    def yours(self) -> dict[str, tuple]:
        return {n: (v.single, round(v.pitch, 1), v.about) for n, v in self.book.custom.items()}

    async def test_each_voice_keeps_its_own_name(self):
        seen = await self.at_it("""
          t.start(); await own('alarm');
          t.button('TARS').click(); t.type(t.$('name'), 'gravel'); t.type(t.$('about'), 'low, for the night shift');
          const out = [await give()];
          await own('gravel'); t.button('ALARM').click(); higher();
          out.push(boxes(), await give());
          return out;
        """)
        self.assertEqual(seen, ["Kept gravel: Puck speaks with it now.", ["alarm", "sharp, for alarms"],
                                "Replaced your alarm: Puck speaks with it now."])
        self.assertEqual(self.yours()["alarm"], ("bf_emma", 2.4, "sharp, for alarms"))
        self.assertEqual(self.yours()["gravel"][2], "low, for the night shift")

    async def test_a_built_in_one_takes_away_a_name_that_was_another_voices(self):
        seen = await self.at_it("""
          t.start(); (await own('alarm')).click();
          const out = [boxes()];
          t.button('TARS').click(); out.push(boxes());
          t.type(t.$('name'), 'night owl'); t.button('CASE').click(); out.push(boxes());      // (typed for this one: it stays)
          return out;
        """)
        self.assertEqual(seen, [["alarm", "sharp, for alarms"], ["", ""], ["night owl", ""]])

    async def test_one_it_was_not_started_from_goes_only_on_a_second_press(self):
        self.keep("gravel")
        seen = await self.at_it("""
          t.start(); await own('gravel');
          t.button('TARS').click(); t.type(t.$('name'), 'Gravel');
          const look = () => [t.$('give').textContent, t.$('give').classList.contains('ask')];
          const out = [await give(), look()];
          t.type(t.$('name'), 'gravels'); out.push(look());               // another name: not what was asked
          t.type(t.$('name'), 'gravel'); await give(); out.push(look());
          t.button('ALARM').click(); out.push(look());                    // another voice: nor is that
          t.button('TARS').click(); t.type(t.$('name'), 'gravel'); await give();
          return out;
        """)
        self.assertRegex(seen[0], "^You have a voice called gravel already.* Press again")
        self.assertEqual(seen[1:], [["Replace your gravel", True], ["Give it to Puck", False],
                                    ["Replace your gravel", True], ["Give it to Puck", False]])
        self.assertEqual((self.yours()["gravel"], self.book.current), (("am_onyx", 0.0, ""), "default"), "not yet")
        said = await self.at_it("""
          t.start(); await own('gravel');
          t.button('TARS').click(); t.type(t.$('name'), 'gravel'); t.type(t.$('about'), 'as TARS');
          await give(); const out = await give();
          t.button('CASE').click(); t.type(t.$('name'), 'gravel');        // and asked again for the next
          return [out, await give()];
        """)
        self.assertEqual(said[0], "Replaced your gravel: Puck speaks with it now.")
        self.assertRegex(said[1], "^You have a voice called gravel already")
        self.assertEqual(self.yours()["gravel"][2], "as TARS")

    async def test_also_one_kept_since_the_page_was_opened(self):
        seen = await self.at_it("""
          t.start(); await own('alarm'); t.button('TARS').click();
          // Said aloud meanwhile, "save this voice as gravel":
          await t.fetch('/api/v1/voices', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Puck': '1' },
                                            body: JSON.stringify({ name: 'gravel', mix: { am_onyx: 1 }, use: false }) });
          t.type(t.$('name'), 'gravel');
          return await give();
        """)
        self.assertRegex(seen, "^You have a voice called gravel already")
        self.assertEqual(self.yours()["gravel"], ("am_onyx", 0.0, ""))

    async def test_but_its_own_is_changed_with_one(self):
        self.keep("gravel")
        said = await self.at_it("""
          t.start(); (await own('gravel')).click(); t.type(t.$('name'), 'gravel');
          higher(); const said = [await give()];
          higher(); said.push(await give());
          return said;
        """)
        self.assertEqual(said, ["Replaced your gravel: Puck speaks with it now."] * 2)
        self.assertEqual(self.yours()["gravel"][:2], ("am_onyx", 4.8))

    async def test_and_after_another_visit(self):
        self.keep("gravel")
        seen = await self.at_it("""
          t.kept.set('voice-tuner/1', JSON.stringify({ engine: 'kokoro-v1.0', model: 'full', name: 'gravel', about: 'low', came: 'gravel',
            mine: 'gravel', recipe: { mix: { am_onyx: 100 }, speed: 1, pitch: 0, inflection: 1, formant: 0, highpass: 0, eq: [] } }));
          t.start(); await own('gravel');
          const out = [boxes(), await give(), JSON.parse(t.kept.get('voice-tuner/1')).mine];
          t.button('TARS').click(); out.push(boxes(), JSON.parse(t.kept.get('voice-tuner/1')).mine);
          return out;
        """)
        self.assertEqual(seen, [["gravel", "low"], "Replaced your gravel: Puck speaks with it now.", "gravel", ["", ""], ""])

    async def test_a_voice_loaded_without_a_name_has_none(self):
        paste = """
          const paste = (voice) => { t.button('Paste one').click(); t.$('json').value = JSON.stringify(voice); t.button('Load what I pasted').click(); return boxes(); };
          t.start();
          return [paste({ mix: { af_heart: 1 }, name: 'gravel', about: 'low' }), paste({ mix: { am_onyx: 1 } }), t.json().name || ''];
        """
        self.assertEqual(await pages.public_tuner(self.TOOLS + paste), [["gravel", "low"], ["", ""], ""])

    async def test_an_agent_can_say_what_it_means_to_replace(self):
        for replaces, status in (("", 412), ("gravel", 412), ("alarm", 200)):
            with self.subTest(replaces=replaces):
                got = await self.post("/api/v1/voices", {"name": "alarm", "mix": {"am_onyx": 1}, "use": False, "replaces": replaces})
                self.assertEqual(got[0], status, got)
                self.assertEqual(self.yours()["alarm"][0], "am_onyx" if status == 200 else "bf_emma")

    async def test_but_what_an_agent_gives_without_a_word_of_it_is_kept_as_ever(self):
        status, got = await self.post("/api/v1/voices", {"name": "alarm", "mix": {"am_onyx": 1}, "use": False})
        self.assertEqual((status, got["replaced"]), (200, True))


@pages.needs_node
class AnotherModelWhileOneIsOnItsWay(quick.Case):
    """"Runs from" changed while the first one was being fetched (92 or 326 MB): that one spoke and was measured, under the
    name of the one chosen, and the next visit fetched the other by itself."""

    LOOK = """
      const measured = () => (t.json().measured || {}).model;
      const kept = () => [...t.files.keys()].filter((k) => k.startsWith('has:'));
    """

    async def at_it(self, scenario: str):
        return await pages.public_tuner(self.LOOK + scenario)

    async def test_the_one_chosen_speaks_and_the_other_is_given_up(self):
        seen = await self.at_it("""
          t.loadTakes = 0.4; t.start();
          t.$('speak').click(); await t.until(() => t.loads.length);
          t.pick(t.$('model'), 'full');
          await t.until(() => t.spoken.length && measured());
          return { by: t.spoken.map((s) => s.by), measured: measured(), kept: kept(), fetched: t.loaded };
        """)
        self.assertEqual((set(seen["by"]), seen["measured"]), ({"full"}, "kokoro-v1.0, full"))
        self.assertEqual(seen["kept"], ["has:kokoro-v1.0:full"])
        self.assertEqual(seen["fetched"], ["full"], "the first wasn't fetched to its end")

    async def test_but_changed_back_again_it_is_the_first(self):
        seen = await self.at_it("""
          t.loadTakes = 0.4; t.start();
          t.$('speak').click(); await t.until(() => t.loads.length);
          t.pick(t.$('model'), 'full'); await t.sleep(20); t.pick(t.$('model'), 'q8');
          await t.until(() => t.spoken.length && measured());
          return [t.spoken.map((s) => s.by), measured(), t.status()];
        """)
        self.assertEqual(set(seen[0]), {"q8"})
        self.assertEqual(seen[1], "kokoro-v1.0, quantized")

    async def test_what_is_being_said_is_said_and_named_by_the_one_that_says_it(self):
        seen = await self.at_it("""
          t.start(); t.$('auto').click();                       // (only when asked to)
          t.$('speak').click(); await t.until(() => t.spoken.length); await t.until(() => measured());
          t.speakTakes = 0.4; t.type(t.$('text'), 'Another sentence.'); t.$('speak').click();
          await t.sleep(100); t.pick(t.$('model'), 'full');
          await t.until(() => t.spoken.length > 1); await t.until(() => t.json().measured.text === 'Another sentence.');
          const first = [t.spoken[1].by, measured()];
          t.speakTakes = 0.02; t.$('speak').click(); await t.until(() => t.spoken.length > 2); await t.until(() => /full/.test(measured()));
          return [first, t.spoken[2].by];
        """)
        self.assertEqual(seen, [["q8", "kokoro-v1.0, quantized"], "full"])

    async def test_but_a_model_that_can_not_be_had_is_said(self):
        seen = await self.at_it("""
          t.start(); t.loadFails = 'no room for it';
          t.$('speak').click(); await t.until(() => /no room/.test(t.status()));
          t.loadFails = ''; t.$('speak').click(); await t.until(() => t.spoken.length);
          return t.spoken[0].by;
        """)
        self.assertEqual(seen, "q8")


@pages.needs_node
class TheTunersDials(quick.Case):
    TOOLS = """
      t.start(); t.$('auto').click();
      const bands = () => t.json().eq.map((b) => `${b.f} Hz`);
      const dial = (name) => t.$$('.dial').find((d) => d.getAttribute('aria-label') === name);
      const moved = (name, key, event, more) => {
        const from = t.json()[key]; dial(name).dispatchEvent(new t.Ev(event, more));
        return Math.round((t.json()[key] - from) * 1000) / 1000;
      };
    """

    async def at_it(self, scenario: str):
        return await pages.public_tuner(self.TOOLS + scenario)

    async def test_shift_never_moves_it_further_or_the_wrong_way(self):
        """With an arrow key it moved five steps instead of one, where the README says finely; and the wheel only down,
        whichever way it was turned: a browser gives Shift and the wheel as a turn to the side."""
        seen = await self.at_it("""
          const up = { deltaX: -100, deltaY: 0, shiftKey: true }, down = { ...up, deltaX: 100 };
          return [moved('Pitch', 'pitch', 'keydown', { key: 'ArrowUp', shiftKey: true }), moved('Speed', 'speed', 'keydown', { key: 'ArrowLeft', shiftKey: true }),
                  moved('Pitch', 'pitch', 'wheel', up), moved('Pitch', 'pitch', 'wheel', down), moved('Inflection', 'inflection', 'wheel', up),
                  moved('Pitch', 'pitch', 'wheel', { deltaX: 100, deltaY: 0 })];      // (a swipe to the side is none)
        """)
        self.assertEqual(seen, [0.1, -0.01, 0.1, -0.1, 0.05, 0])

    async def test_but_without_it_all_is_as_it_was(self):
        seen = await self.at_it("""
          return [moved('Pitch', 'pitch', 'keydown', { key: 'ArrowUp' }), moved('Pitch', 'pitch', 'keydown', { key: 'PageDown' }),
                  moved('Pitch', 'pitch', 'wheel', { deltaX: 0, deltaY: -100 }), moved('Pitch', 'pitch', 'wheel', { deltaX: 0, deltaY: 100 }),
                  moved('Pitch', 'pitch', 'wheel', { deltaX: 0, deltaY: -100, shiftKey: true }), moved('Pitch', 'pitch', 'keydown', { key: 'Home' })];
        """)
        self.assertEqual(seen, [0.1, -2.4, 0.5, -0.5, 0.1, 2.2])

    async def test_the_wheel_over_a_bands_dot_chooses_that_band(self):
        """It was drawn as the chosen one, and "Remove it" took out the one chosen before."""
        seen = await self.at_it("""
          t.$('band-add').click(); t.$('band-add').click();                         // 2600 Hz, then 200 Hz, which is chosen
          const out = [bands(), t.$('band').textContent];
          const curve = t.$('curve'), box = curve.getBoundingClientRect(), first = t.json().eq[0];
          const x = 14 + (box.width - 28) * Math.log(first.f / 40) / Math.log(11000 / 40), y = box.height / 2 - first.g / 13 * (box.height / 2 - 12);
          curve.dispatchEvent(new t.Ev('wheel', { clientX: x, clientY: y, deltaY: -100 }));
          out.push(t.$('band').textContent);
          t.$('band-remove').click(); out.push(bands());
          return out;
        """)
        self.assertEqual(seen[0], ["2600 Hz", "200 Hz"])
        self.assertRegex(seen[1], "^200 Hz")
        self.assertRegex(seen[2], r"^2\.6 kHz .* 1\.15 oct wide")
        self.assertEqual(seen[3], ["200 Hz"])


class WhatTheStylesheetMakesOfIt(Pages):
    """No browser here: the page's own rules, looked up for what the page put there."""

    async def css(self) -> str:
        return re.sub(r"/\*.*?\*/", "", (await self.get("/dash/app.css"))[1], flags=re.S)

    async def rules(self, part: str = "") -> list[tuple[set[str], str]]:
        """(the classes a rule asks of the element itself, what it says), of each rule for every width of page, for the
        element or for its ::before."""
        css = re.sub(r"@(?:media|keyframes)[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", await self.css())
        return [(set(s.split()[-1].removesuffix("::before").strip(".").split(".")), body)
                for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
                for s in selectors.split(",") if s.strip().endswith("::before") == bool(part)]

    async def test_each_of_several_curves_has_its_colour_in_the_legend(self):
        """The dot before each name is what has it, and it was hidden."""
        folder = self.data / "instruments" / "nanodrop" / f"{TODAY:%Y}" / f"{TODAY:%Y-%m-%d}"
        folder.mkdir(parents=True)
        for at, ng in (("091500", 125.0), ("092000", 80.0), ("093000", 310.0)):
            (folder / f"{at}-dsdna.json").write_text(json.dumps({"kind": "dsdna", "ng_ul": ng, "r280": 1.85, "r230": 2.1,
                                                                 "a260_10mm": ng / 50, "path_mm": 1.0, "notes": []}))
            (folder / f"{at}-dsdna.csv").write_text("nm,absorbance_instrument_path\n" + "".join(
                f"{190 + i * 0.3:.2f},{ng / 5000:.4f}\n" for i in range(nanodrop.PIXELS)))
        chips = await self.page("""
          const row = (words) => page.$$('.readings .row').find((r) => r.textContent.includes(words)), legend = () => page.$$('.legend .chip');
          await page.until(() => legend().length === 1);
          for (const [k, words] of [[2, '80.0'], [3, '310']]) { page.button('+', row(words)).click(); await page.until(() => legend().length === k); }
          return legend().map((c) => [c.className.split(' ').filter(Boolean), c.style.getPropertyValue('--c')]);
        """, at=f"#/readings/nanodrop/{TODAY:%Y-%m-%d}/091500-dsdna")
        self.assertEqual(len({colour for _, colour in chips}), 3)
        hidden = [wants for wants, says in await self.rules("::before") if re.search(r"display:\s*none", says)]
        self.assertTrue(hidden)
        for classes, _ in chips:
            self.assertFalse([w for w in hidden if w <= set(classes)], classes)

    async def test_a_warning_in_the_log_is_marked_on_a_phone_too(self):
        """The level's own column isn't there on a narrow page, and nothing else of a warning's line had its colour."""
        phone = re.search(r"@media \(max-width: 760px\) \{(.*?)\n\}", await self.css(), re.S)[1]
        self.assertRegex(phone, r"\.log \.lvl \{ display: none; \}")
        for level in ("WARNING", "ERROR", "CRITICAL"):
            with self.subTest(level):
                self.assertTrue([1 for classes, says in await self.rules() if classes == {level} and "background" in says])


class FewerDaysOfLog(TalkedTo):
    """Settings, "Days of Puck's own log"."""
    AGO = (20, 9, 2, 1, 0)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        os.environ.pop("PUCK_LOG_DAYS", None)
        for ago in self.AGO:
            self.exchange(TODAY - timedelta(days=ago) + timedelta(hours=10), f"Something said {ago} days ago.", "Noted.")
        self.job = privlog.path((TODAY - timedelta(days=20)).date(), stream="nightly")   # (that night's jobs)
        self.job.write_text("{}\n")

    def ago(self) -> list[int]:
        return sorted({(TODAY.date() - date.fromisoformat(p.stem[-10:])).days for p in privlog.LOG_DIR.glob("*.jsonl")},
                      reverse=True)

    async def test_the_older_ones_go_as_it_is_saved_and_how_many_is_said_before(self):
        """They stayed until after midnight, and were shown and searched, under "Puck keeps 2 days"."""
        async def there():
            return self.ago()

        seen = await self.page("""
          const field = await page.until(() => page.$$('input').find((x) => x.getAttribute('aria-label') === "Days of Puck's own log"));
          page.set(field, '2');
          const save = await page.until(() => page.button('Save')), said = page.$('.preview').textContent, before = await page.act('there');
          save.click();
          return [said, before, await page.until(() => page.toast())];
        """, at="#/settings", there=there)
        self.assertIn("2 days; 2 older ones will be deleted for good", seen[0])
        self.assertEqual(seen[1], list(self.AGO))
        self.assertIn("2 days; 2 older ones deleted", seen[2])
        self.assertEqual(self.ago(), [2, 1, 0])
        self.assertFalse(self.job.exists())
        self.assertEqual((await self.get("/api/v1/logs"))[1]["days"], [f"{TODAY - timedelta(days=n):%Y-%m-%d}" for n in (0, 1, 2)])

    async def test_so_does_going_back_to_puck_env_when_that_says_fewer(self):
        with mock.patch.dict(config.FROM_ENV, {"PUCK_LOG_DAYS": "10"}):
            back = {"key": "PUCK_LOG_DAYS", "value": None}
            self.assertIn("10 days; 1 older one will be deleted", (await self.post("/api/v1/settings/preview", back))[1]["effect"])
            self.assertIn("10 days; 1 older one deleted", (await self.post("/api/v1/settings", back))[1]["effect"])
        self.assertEqual(self.ago(), [9, 2, 1, 0])

    async def test_but_none_go_for_more_days_or_for_what_could_not_be_saved(self):
        more = {"key": "PUCK_LOG_DAYS", "value": 40}
        for path in ("/api/v1/settings/preview", "/api/v1/settings"):
            status, r = await self.post(path, more)
            self.assertEqual((status, r["effect"]), (200, "Days of Puck's own log: 40 days"))
        with mock.patch.object(config, "save_override", side_effect=OSError(28, "No space left on device")):
            self.assertEqual((await self.post("/api/v1/settings", {**more, "value": 1}))[0], 500)
        self.assertEqual(self.ago(), list(self.AGO))


class ASettingForTheNights(Pages):
    """Settings, "Think before drafting skills": the job that drafts them reads it as it starts, at 03:45."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.last = "2026-12-20T03:45:12"   # (when the job last ran)
        for p in (mock.patch.dict(os.environ), mock.patch.dict(config.AT_START, {"PUCK_DRAFT_THINK": None}),
                  mock.patch.dict(config.FROM_ENV, {"PUCK_DRAFT_THINK": None}),
                  mock.patch.object(look, "nightly", lambda fresh=False: [
                      {"unit": "puck-fixes", "last": "2100-01-01T04:20:00"}, {"unit": "puck-wishes", "last": self.last}])):
            p.start()
            self.addCleanup(p.stop)

    async def think(self, on: bool) -> None:
        self.assertEqual((await self.post("/api/v1/settings", {"key": "PUCK_DRAFT_THINK", "value": on}))[0], 200)

    def night(self) -> None:
        self.last = (datetime.now() + timedelta(seconds=1)).isoformat(timespec="seconds")

    async def row(self) -> str:
        return await self.page("""
          const row = await page.until(() => page.$$('.row').find((r) => r.textContent.includes('PUCK_DRAFT_THINK')));
          return (row.className.includes('warn') ? 'waits: ' : '') + page.$$('.tiny', row).map((x) => x.textContent).find((x) => x.includes('PUCK_DRAFT_THINK'));
        """, at="#/settings")

    async def test_waits_for_tonight_until_the_night_has_come(self):
        """It said "running with on until tonight" the next day too, and every day until Puck was restarted."""
        await self.think(False)
        self.assertRegex(await self.row(), "^waits: .*running with on until tonight")
        self.night()
        self.assertNotRegex(await self.row(), "waits|until tonight")

    async def test_and_then_a_new_change_waits_for_the_next(self):
        await self.think(False)
        self.night()
        with mock.patch.object(dash.time, "time", lambda: datetime.now().timestamp() + 60):
            await self.think(True)
        self.assertRegex(await self.row(), "^waits: .*running with off until tonight")

    async def test_but_what_is_changed_back_in_time_waits_for_nothing(self):
        await self.think(False)
        await self.think(True)
        self.assertNotRegex(await self.row(), "waits|until tonight")

    async def test_but_it_waits_where_nothing_says_when_the_job_ran(self):
        await self.think(False)
        for self.last in (None, "Mon 2026-12-21 03:45:01 EST"):
            with self.subTest(last=self.last):
                self.assertRegex(await self.row(), "^waits: .*running with on until tonight")


class TheLogPastMidnight(TalkedTo):
    """The Log page left open: once Puck has as many days as it keeps, a midnight brings one and takes one away."""
    LOOK = """
      const box = () => page.$('select'), state = () => ({ day: box().value, offered: box().options.map((o) => o.getAttribute('value')) });
      const look = () => page.doc.fire(new page.Ev('visibilitychange'));
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.day = [f"{TODAY + timedelta(days=n):%Y-%m-%d}" for n in (1, 0, -1, -2)]   # (tomorrow first)
        for ago in (0, 1, 2):
            self.write(TODAY - timedelta(days=ago) + timedelta(hours=1), f"a line of {ago} days ago")

    async def at_it(self, scenario: str, first_line: bool = True):
        async def midnight():
            Midnight.now = datetime.combine(TODAY.date() + timedelta(days=1), datetime.min.time())
            if first_line:
                self.write(Midnight.now, "the first line of the new day")
            privlog.path(date.fromisoformat(self.day[3])).unlink()

        self.addCleanup(setattr, Midnight, "now", TODAY.date())   # (left at tomorrow, it was for whichever test came next)
        Midnight.now = TODAY + timedelta(hours=23)
        with mock.patch.object(dash, "date", Midnight):
            return await self.page(self.LOOK + scenario, at="#/logs", midnight=midnight)

    async def test_offers_the_new_day_and_no_longer_the_one_that_went(self):
        """The box stood empty, with the new day not in it and the deleted one still there."""
        seen = await self.at_it("""
          await page.until(() => page.$('.line')); const before = state();
          await page.act('midnight'); look(); await page.until(() => page.text().includes('new day')); await page.sleep(20);
          return [before, state()];
        """)
        self.assertEqual(seen, [{"day": self.day[1], "offered": self.day[1:]}, {"day": self.day[0], "offered": self.day[:3]}])

    async def test_names_the_new_day_before_it_has_a_line(self):
        seen = await self.at_it("""
          await page.until(() => page.$('.line')); await page.act('midnight');
          look(); await page.until(() => page.text().includes('No lines like that.')); await page.sleep(20);
          return state();
        """, first_line=False)
        self.assertEqual(seen, {"day": self.day[0], "offered": self.day[:3]})

    async def test_but_a_day_chosen_stays_the_one_shown(self):
        seen = await self.at_it(f"""
          await page.until(() => page.$('.line'));
          page.set(box(), '{self.day[2]}'); await page.until(() => page.text().includes('a line of 1 days ago'));
          const asked = page.net.asked.length;
          await page.act('midnight'); look(); await page.until(() => page.net.asked.length > asked); await page.sleep(100);
          return [state().day, page.$$('.line').length, page.text().includes('a line of 1 days ago')];
        """)
        self.assertEqual(seen, [self.day[2], 1, True])


class SettingsAsPuckHasThem(WithVoices):
    TOOLS = """
      const slider = (name) => page.$$('input').find((x) => x.getAttribute('aria-label') === name);
      const shown = (name) => { const r = slider(name), all = r.parentNode.children; return [r.value, all[all.indexOf(r) - 1].textContent]; };
      const move = async (name, to) => {
        page.set(slider(name), to); await page.until(() => page.toast()); await page.sleep(20);
        const said = page.toast(); page.$('.toast').remove();
        return [...shown(name), said];
      };
      await page.until(() => slider('Humor'));
    """

    async def at_it(self, scenario: str):
        return await self.page(self.TOOLS + scenario, at="#/settings")

    async def test_the_pace_shown_and_announced_is_the_one_the_voice_goes_at(self):
        """TARS's slowest is 69% of its own pace: asked for 50, the page said "Pace 50%." and stood there."""
        self.book.choose("tars")
        slowest = round(100 * voices.SPEED_RANGE[0] / self.book.base_speed("tars"))
        self.assertGreater(slowest, 50)
        self.assertEqual(await self.at_it("return await move('speaking pace', '50');"),
                         [str(5 * round(slowest / 5)), f"Pace {slowest}%", f"Pace {slowest}%."])   # (it moves by fives)

    async def test_a_slider_goes_back_when_the_answer_is_no(self):
        """Moved twice within 20 s, as when one listens and adjusts, it stood at the pace that was refused."""
        seen = await self.at_it("return [await move('speaking pace', '120'), await move('speaking pace', '90')];")
        self.assertEqual(seen[0], ["120", "Pace 120%", "Pace 120%."])
        self.assertEqual(seen[1][:2], ["120", "Pace 120%"])
        self.assertRegex(seen[1][2], "^one voice change every 20 seconds")
        self.assertEqual(self.book.speed_percent(self.book.current), 120)

    async def test_so_do_those_of_its_personality(self):
        seen = await self.at_it("""
          page.net.down = true; const lost = await move('Humor', '75');
          page.net.down = false; return [lost, await move('Humor', '75')];
        """)
        self.assertEqual(seen[0][:2], ["40", "Humor 40%"])
        self.assertEqual(seen[1], ["75", "Humor 75%", "Humor: 75%, from the next reply."])

    async def test_a_switch_goes_back_when_puck_could_not_say_what_it_does(self):
        """It stood at off, with nothing to save and Puck still looking things up."""
        seen = await self.at_it("""
          const flick = () => page.$('.switch', page.$$('.row').find((r) => r.textContent.includes('PUCK_LOOKUPS')));
          page.net.down = true; flick().click(); await page.until(() => page.toast()); await page.sleep(20);
          return flick().getAttribute('aria-checked');
        """)
        self.assertEqual(seen, "true")

    async def test_nothing_is_left_to_save_but_what_is_proposed_now(self):
        """14 days, then 400: refused, with "Save" for the 14 still under a box that said 400."""
        seen = await self.at_it("""
          const days = slider("Days of Puck's own log"), row = days.parentNode.parentNode.parentNode;
          page.set(days, '14'); await page.until(() => page.button('Save', row));
          page.set(days, '400'); await page.until(() => page.toast()); await page.sleep(20);
          return [days.value, !!page.button('Save', row), page.toast()];
        """)
        self.assertEqual(seen, ["30", False, "PUCK_LOG_DAYS is a number from 1 to 365"])

    async def test_the_voice_in_use_is_shown_when_it_is_one_of_kokoros_own(self):
        """After "use Michael's voice" no voice was marked as the one in use, and the page didn't say which it was."""
        self.book.choose(self.book.find("Michael's").name)
        seen = await self.at_it("""
          const chips = () => page.$$('.chips .btn').map((b) => [b.textContent, b.getAttribute('aria-pressed') === 'true']);
          const before = chips(); page.button('tars').click(); await page.until(() => page.toast());
          await page.until(() => chips().some(([name, on]) => name === 'tars' && on));
          return [before, chips()];
        """)
        names = [[n, False] for n in self.book.names()]
        self.assertEqual(seen[0], [*names, ["am_michael", True]])
        self.assertEqual(seen[1], [[n, n == "tars"] for n in self.book.names()])

    async def test_but_a_slider_says_where_it_is_as_it_is_drawn(self):
        seen = await self.at_it("""
          const r = slider('Honesty'); r.value = '55'; r.dispatchEvent(new page.Ev('input'));
          return [shown('Honesty'), page.toast()];
        """)
        self.assertEqual(seen, [["55", "Honesty 55%"], ""])


class ASettingNotSavedYet(Pages):
    """What was set on the page and not saved yet, like words that weren't sent."""
    TOOLS = """
      const row = (key) => page.$$('.row').find((r) => r.textContent.includes(key)), flick = (key) => page.$('.switch', row(key));
      const days = () => page.$$('input').find((x) => x.getAttribute('aria-label') === "Days of Puck's own log");
      const save = (key) => page.until(() => row(key) && page.button('Save', row(key)));
      const saved = async (key) => { (await save(key)).click(); await page.until(() => page.toast().startsWith('Saved')); page.$('.toast').remove(); };
      await page.until(() => row('PUCK_LOOKUPS'));
    """

    async def at_it(self, scenario: str):
        return await self.page(self.TOOLS + scenario, at="#/settings")

    def kept(self) -> dict:
        f = self.data / "settings.json"
        return json.loads(f.read_text()) if f.exists() else {}

    async def test_stays_when_another_is_saved(self):
        """A number typed and a switch set went back to what they had been, and "Save" with them."""
        seen = await self.at_it("""
          page.set(days(), '14'); await save('PUCK_LOG_DAYS');
          flick('PUCK_LOOKUPS').click(); await save('PUCK_LOOKUPS');
          flick('PUCK_RICH_LOG').click(); await saved('PUCK_RICH_LOG');
          await page.until(() => row('PUCK_RICH_LOG').textContent.includes('yours: off')); await save('PUCK_LOG_DAYS'); await save('PUCK_LOOKUPS');
          const out = [days().value, flick('PUCK_LOOKUPS').getAttribute('aria-checked'), !!page.button('Save', row('PUCK_RICH_LOG'))];
          await saved('PUCK_LOG_DAYS'); await saved('PUCK_LOOKUPS');
          return out;
        """)
        self.assertEqual(seen, ["14", "false", False])
        self.assertEqual(self.kept(), {"PUCK_LOG_DAYS": 14, "PUCK_LOOKUPS": False, "PUCK_RICH_LOG": False})

    async def test_stays_on_a_look_at_another_place(self):
        seen = await self.at_it("""
          page.set(days(), '14'); await save('PUCK_LOG_DAYS');
          await page.go('#/todo'); await page.go('#/settings'); await save('PUCK_LOG_DAYS');
          return [days().value, page.$('.preview').textContent.includes('14 days')];
        """)
        self.assertEqual((seen, self.kept()), (["14", True], {}))

    async def test_but_is_given_up_with_never_mind(self):
        seen = await self.at_it("""
          flick('PUCK_LOOKUPS').click(); await save('PUCK_LOOKUPS'); page.button('Never mind', row('PUCK_LOOKUPS')).click();
          await page.until(() => !page.$('.preview')); await page.go('#/todo'); await page.go('#/settings');
          await page.until(() => row('PUCK_LOOKUPS')); await page.sleep(100);
          return [flick('PUCK_LOOKUPS').getAttribute('aria-checked'), !!page.$('.preview')];
        """)
        self.assertEqual((seen, self.kept()), (["true", False], {}))

    async def test_what_was_set_last_is_what_it_saves(self):
        """Off, and on again at once, with the answer to the first the later one."""
        seen = await self.at_it("""
          let n = 0;
          page.net.after = async (method, path) => { if (path.endsWith('/preview') && !n++) await page.sleep(150); };
          flick('PUCK_LOOKUPS').click(); flick('PUCK_LOOKUPS').click(); await save('PUCK_LOOKUPS'); await page.sleep(250);
          const said = page.$('.preview').textContent; await saved('PUCK_LOOKUPS');
          return [said.includes('Puck may send search words'), flick('PUCK_LOOKUPS').getAttribute('aria-checked')];
        """)
        self.assertEqual((seen, self.kept()), ([True, "true"], {"PUCK_LOOKUPS": True}))


@unittest.skipUnless(TOOLS.is_dir(), "tools/ isn't here (Puck's box has the server alone)")
class FromTheCommandLine(TalkedTo):
    """tools/puck api and tools/puck dash, run as they are against the dashboard here."""

    async def tool(self, *args: str, **env: str):
        conf = self.tmp / "conf"
        conf.mkdir(exist_ok=True)
        (conf / "dashboard-token").write_text(self.token + "\n")
        p = await asyncio.create_subprocess_exec(
            sys.executable, str(TOOLS / "puck-dash"), *args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "HOME": str(self.tmp), "PUCK_CONFIG": str(conf),
                 "PUCK_DASH_URL": str(self.client.make_url("")).rstrip("/"), **env})
        self.running.append(p)
        return p

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.running = []

    async def asyncTearDown(self):
        for p in self.running:   # (the dashboard's end waits for whoever listens to it still)
            if p.returncode is None:
                p.kill()
            await p.wait()
        await super().asyncTearDown()

    async def line(self, p) -> dict:
        try:
            return json.loads(await asyncio.wait_for(p.stdout.readline(), 30))
        except TimeoutError:
            self.fail("it printed nothing")

    async def test_the_live_conversations_are_printed_as_they_happen(self):
        """It waited for the end of an answer that has none: nothing was ever printed, and one of six streams was taken."""
        p = await self.tool("api", "GET", "/api/v1/conversations/live")
        self.assertEqual((await self.line(p))["event"], "ready")
        self.exchange(datetime.now(), "What is the boiling point of ethanol?", "78 degrees, says Émile.")
        got = await self.line(p)
        self.assertEqual((got["event"], got["data"]["heard"]), ("turn", "What is the boiling point of ethanol?"))
        self.assertIn("Émile", json.dumps(got["data"], ensure_ascii=False))
        p.send_signal(signal.SIGINT)
        out, err = await asyncio.wait_for(p.communicate(), 30)
        self.assertEqual((p.returncode, err), (130, b""))

    async def test_and_it_ends_when_whoever_reads_them_has_enough(self):
        p = await self.tool("api", "GET", "/api/v1/conversations/live")
        await self.line(p)
        p.stdout._transport.close()   # (as "| head -1")
        self.exchange(datetime.now(), "What time is it?", "Noon.")
        self.assertEqual(await asyncio.wait_for(p.wait(), 30), 0)
        self.assertEqual(await p.stderr.read(), b"")

    async def test_but_any_other_answer_is_printed_whole(self):
        p = await self.tool("api", "POST", "/api/v1/todo", '{"text": "pour plates"}')
        out, err = await asyncio.wait_for(p.communicate(), 10)
        self.assertEqual((p.returncode, err), (0, b""))
        self.assertEqual(json.loads(out), {"open": 1})


@unittest.skipUnless(TOOLS.is_dir(), "tools/ isn't here (Puck's box has the server alone)")
class PuckOnTheMachineOneIsAt(Pages):
    """Installed by tools/install, with no box named: its settings, its data folder among them, are in puck.env."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # The repository, with code of its own: on the code of that morning a token was made beside it.
        self.repo, self.conf = self.tmp / "repository", self.tmp / "conf"
        (self.repo / "tools").mkdir(parents=True)
        for name in ("puck", "puck-dash"):
            shutil.copy2(TOOLS / name, self.repo / "tools" / name)
        shutil.copytree(Path(dash.__file__).parents[1], self.repo / "server" / "src" / "puck_server")
        (self.repo / "server" / ".venv").symlink_to(sys.prefix)
        self.conf.mkdir()
        self.env = f'PUCK_DATA_DIR="{self.data}"\nPUCK_NOTEBOOK_DIR="{self.nb}"\nPUCK_DASH_PORT="{self.client.port}"\n'
        (self.conf / "puck.env").write_text(self.env)

    async def puck(self, *args: str, **env: str) -> tuple[int, str, str]:
        p = await asyncio.create_subprocess_exec(
            "bash", str(self.repo / "tools" / "puck"), *args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "HOME": str(self.tmp), "PUCK_CONFIG": str(self.conf),
                 "PYTHONPATH": str(self.repo / "server" / "src"), **env})
        out, err = await asyncio.wait_for(p.communicate(), 60)
        return p.returncode, out.decode(), err.decode()

    async def test_tools_puck_dash_gives_that_pucks_token_and_address(self):
        """It gave a new token, made in a data folder beside the code, which Puck doesn't know; and asked where Puck is."""
        code, out, err = await self.puck("dash", "--show")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.split()[-1], self.token)
        self.assertIn(f"http://127.0.0.1:{self.client.port}/dash/\n", out)
        self.assertEqual([str(p) for p in self.repo.rglob("dashboard_token")], [])
        code, out, err = await self.puck("api", "GET", "/api/v1/todo")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("items", json.loads(out))

    async def test_tools_puck_api_needs_no_dash_before_it(self):
        code, out, err = await self.puck("api")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["api"], "Puck's dashboard")

    async def test_and_it_is_said_when_that_puck_has_no_listener_for_it(self):
        (self.conf / "puck.env").write_text(self.env + 'PUCK_DASH_PORT="0"\n')
        code, _, err = await self.puck("dash")
        self.assertEqual(code, 1)
        self.assertIn("PUCK_DASH_PORT=0", err)

    async def test_but_a_box_that_is_named_is_the_one_asked(self):
        (self.tmp / "bin").mkdir()
        (self.tmp / "bin" / "ssh").write_text('#!/bin/sh\necho "$*" >> "$HOME/asked"\n')
        (self.tmp / "bin" / "ssh").chmod(0o755)
        (self.conf / "box").write_text("BOX=nobody@box.invalid\n")
        code, _, err = await self.puck("dash", PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}")
        self.assertEqual(code, 1)
        self.assertIn("couldn't fetch the token", err)
        self.assertIn("nobody@box.invalid", (self.tmp / "asked").read_text())

    async def test_but_with_no_puck_here_and_no_box_it_asks_where_puck_is(self):
        (self.conf / "puck.env").unlink()
        code, _, err = await self.puck("dash")
        self.assertEqual(code, 1)
        self.assertIn("where is Puck?", err)


class InAnotherTimeZone(Deleting):
    """The page opened somewhere else than where the box is: over the tailnet, on a trip."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        now = datetime.now().timestamp()

        def systemctl(*args, user):
            if user or "puck-review" not in " ".join(args):
                return "LoadState=not-found\n"
            if any(a.endswith(".timer") for a in args):
                return f"LoadState=loaded\nLastTriggerUSec=@{int(now - 2 * 3600)}\nNextElapseUSecRealtime=@{int(now + 5 * 3600)}\n"
            return "Result=success\nActiveState=inactive\nExecMainStatus=0\n"
        look.forget_kept()
        self.addCleanup(look.forget_kept)
        p = mock.patch.object(look, "_systemctl", systemctl)
        p.start()
        self.addCleanup(p.stop)

    async def change_an_entry_and_delete_a_fact(self) -> None:
        notebook.add_entry("Poured twenty LB plates.")
        path = f"/api/v1/notebook/day/{TODAY:%Y-%m-%d}"
        e = (await self.get(path))[1]["entries"][0]
        self.assertEqual((await self.post(f"{path}/entry", {"index": 0, "sha": e["sha"], "text": "Poured thirty."}))[0], 200)
        self.exchange(self.at, self.SAID, "Noted.")
        memory.add("The liquid nitrogen store has a code of its own.", self.at.date(), [self.SAID])
        fact = {k: v for k, v in (await self.get("/api/v1/memory"))[1]["facts"][0].items() if k in ("text", "on")}
        confirm = (await self.post("/api/v1/memory/delete/preview", fact))[1]["confirm"]
        self.assertEqual((await self.post("/api/v1/memory/delete", {**fact, "confirm": confirm}))[0], 200)

    async def test_how_long_ago_something_was_is_the_same_everywhere(self):
        """What had been deleted just now was "in 3 h" in California, and "6 h ago" in Berlin."""
        await self.change_an_entry_and_delete_a_fact()
        for tz in ("Asia/Tokyo", "America/Los_Angeles"):   # (one of them, at least, isn't where this runs)
            with self.subTest(tz):
                jobs = await self.page("""
                  return page.until(() => page.$$('.row').map((r) => r.textContent).find((x) => x.includes('next ')) || null);
                """, at="#/", tz=tz)
                self.assertRegex(jobs, "last 2 h 0 min ago · next in (4 h 59|5 h 0) min")
                receipt = await self.page("""
                  const r = await page.until(() => page.$$('.row').find((x) => page.button('Check again', x)));
                  return page.$$('.tiny', r).map((x) => x.textContent).find((x) => x.includes('.json'));
                """, at="#/memory", tz=tz)
                self.assertRegex(receipt, "^just now")
                version = await self.page("""
                  const box = await page.until(() => page.$$('details').find((x) => x.textContent.includes('Earlier versions')));
                  box.open = true; box.dispatchEvent(new page.Ev('toggle'));
                  return (await page.until(() => page.$('.when', box))).textContent;
                """, at=f"#/notebook/{TODAY:%Y-%m-%d}", tz=tz)
                self.assertRegex(version, "just now$")

    async def test_so_is_when_a_print_was_sent_that_nobody_can_vouch_for(self):
        """The hour it showed was the box's, on a page that counts every other time by its own."""
        sent = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
        job = types.SimpleNamespace(name="lid.gcode", called="lid", sent=sent, going_to="")
        for tz in ("Asia/Tokyo", "America/Los_Angeles"):
            with self.subTest(tz), mock.patch.object(prints, "kept", return_value=[job]):
                said = await self.page("""
                  return page.until(() => page.$$('.row').map((r) => r.textContent).find((x) => x.includes('nobody can say')) || null);
                """, at="#/machines", tz=tz)
                self.assertRegex(said, "^lid · sent 2 h [01] min ago, and nobody can say")

    async def test_every_time_an_answer_gives_says_which_zone_it_is_in(self):
        await self.change_an_entry_and_delete_a_fact()
        turn = self.exchange(self.at + timedelta(seconds=30), "What is the boiling point of ethanol?", "78 degrees.")
        await self.post("/api/v1/conversations/flag", {"day": f"{TODAY:%Y-%m-%d}", "turn": turn, "note": "too short"})
        reading = (await self.post("/api/v1/readings/qubit/import", {
            "csv": WhatAQubitWrites.HEAD + "prep 4,12/22/2026 10:41:12,412,ng/mL,41.2,ng/uL,dsDNA HS,2,100\n",
            "name": "QubitData.csv"}))[1]["readings"][0]["id"]
        fixes.folder().mkdir(parents=True)
        fixes.save(fixes.Fix(id="20261220-0345-1", made="2026-12-20T03:45:12", heard="set a gel timer", meant="timer",
                             does="sets a timer", decided="2026-12-20T08:01:00", shipped="2026-12-20T08:02:00",
                             files=[{"path": fixes.MAY_EDIT[0], "before": "", "after": ""}]))
        job = types.SimpleNamespace(name="rack.gcode", called="rack", printer="", minutes=40, grams=12.0, material="PLA", going_to="",
                                    nozzle=0.4, model="", staged="2026-12-20T08:02:00.123", sha="0" * 64, sent="")
        doubted = types.SimpleNamespace(**{**vars(job), "name": "lid.gcode", "called": "lid", "sent": "2026-12-20T09:30:00"})
        skill = types.SimpleNamespace(name="coin", said="flip a coin", origin="yours", does=False, needs=(), examples=(), file="")
        some, day = [], f"{TODAY:%Y-%m-%d}"
        with mock.patch.object(prints, "kept", return_value=[job, doubted]), \
                mock.patch.object(skills, "registry", return_value=types.SimpleNamespace(all=lambda: [skill], waiting={})), \
                mock.patch.object(skills, "read_approved", return_value={"coin": {"at": "2026-12-20T08:02:00"}}):
            paths = [e["path"] for e in (await self.get("/api/v1"))[1]["endpoints"] if e["method"] == "GET" and not e.get("stream")]
            for path in [*(p.replace("{day}", day) for p in paths), f"/api/v1/readings/{reading}"]:
                if "{" in path or path in ("/api/v1/machines/status", "/api/v1/timers"):
                    continue
                status, body = await self.get(path + ("?q=plates" if path.endswith("/search") else ""))
                for at in re.findall(r'"(\d{4}-\d\d-\d\dT\d\d:[^"]*)"', json.dumps(body)):
                    some.append(path)
                    with self.subTest(path=path, at=at):
                        here = datetime.fromisoformat(at).replace(tzinfo=None).astimezone()
                        self.assertEqual(datetime.fromisoformat(at).utcoffset(), here.utcoffset())
        self.assertEqual({p.removeprefix("/api/v1").replace(reading, "ID").replace(day, "DAY") for p in some}, {
            "/status", "/storage", "/nightly", "/notebook/days", "/notebook/day/DAY/history", "/receipts", "/machines",
            "/conversations/turns", "/readings", "/readings/ID", "/fixes", "/skills"})

    async def test_but_the_files_keep_theirs_and_a_day_stays_a_day(self):
        await self.change_an_entry_and_delete_a_fact()
        (receipt,) = forget.RECEIPTS_DIR.glob("*.json")
        self.assertRegex(json.loads(receipt.read_text())["made"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual((await self.get("/api/v1/notebook/days"))[1]["days"][0]["day"], f"{TODAY:%Y-%m-%d}")


class AnAnswerThatComesLate(TalkedTo):
    """Over a phone's network, the longer answer to what was asked for first can come after the one asked for last."""

    async def test_does_not_stand_under_the_level_picked_since(self):
        """All of the log under "error", and for good with "follow" off."""
        self.write(TODAY + timedelta(hours=9), "all is well")
        self.write(TODAY + timedelta(hours=9, seconds=1), "the brain is away", level="ERROR")
        seen = await self.page("""
          await page.until(() => page.$$('.line').length === 2);
          page.$('.switch').click();
          page.net.after = async (method, path) => { if (path.includes('level=DEBUG')) await page.sleep(250); };
          page.button('debug').click(); page.button('error').click(); await page.sleep(500);
          return page.$$('.line .msg').map((l) => l.textContent);
        """, at="#/logs")
        self.assertEqual(seen, ["session the brain is away"])

    async def test_does_not_take_the_place_of_the_words_typed_since(self):
        notebook.add_entry("Poured twenty LB plates.")
        notebook.add_entry("Placed the order for tips.")
        seen = await self.page("""
          const search = await page.until(() => page.$('input[type="search"]')), found = () => page.$$('.entry .pre').map((x) => x.textContent);
          page.net.after = async (method, path) => { if (path.endsWith('q=pla')) await page.sleep(600); };
          page.type(search, 'pla'); await page.sleep(300);
          page.type(search, 'plates'); await page.sleep(700);
          const out = [found()];
          page.type(search, 'pla'); await page.sleep(300);
          page.type(search, ''); await page.sleep(900);
          return [...out, page.text().includes('Found')];
        """, at="#/notebook")
        self.assertEqual(seen, [["Poured twenty LB plates."], False])

    async def test_but_the_log_is_followed_however_slow_the_answers_are(self):
        """Each is asked for again before the one before it is here."""
        self.write(TODAY + timedelta(hours=9), "all is well")
        seen = await self.page("""
          page.net.after = () => page.sleep(400);
          const wake = setInterval(() => page.doc.fire(new page.Ev('visibilitychange')), 150);
          const seen = await page.until(() => page.$$('.line').length); clearInterval(wake);
          return seen;
        """, at="#/logs")
        self.assertEqual(seen, 1)


if __name__ == "__main__":
    unittest.main()
