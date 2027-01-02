"""How a question that is no command gets its answer: what an audit found on 2026-12-22, done without a look at any
audit before it. Each fault's test failed on the code of that morning; the ones named "but not..." or "still..." hold
the fixes back, and passed then too.

Puck is whole here but for its ears and its voice. The Tiiny box and the search service are scripted, and the notebook,
the memory and the record are in a temporary folder."""

import asyncio
import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
from aiohttp import web
from aiohttp.test_utils import TestServer

import quick
from test_session import FakeCtx, FakeWS

from puck_server import (app, ask, beside, bigread, brain, commands, forget, location, meaning, memory, notebook, own,
                         papers, protocols, quickparse, record, sums, tiiny_brain, weather)
from puck_server import session as session_mod
from puck_server.lookup import Page
from puck_server.session import Session
from puck_server.tiiny_brain import TiinyBrain

READ_PAPERS = Path(__file__).resolve().parents[2] / "tools" / "read-papers"
THE_TOOL = unittest.skipUnless(READ_PAPERS.exists(), "tools/ isn't here (Puck's box has the server alone)")


class _Box:
    """The Tiiny bridge: each question it is asked gets the next of `scripts`, a few characters at a time -- a text, or
    a function of the messages it was shown. `vault` is what their files answer: results, or an int for an HTTP
    status."""

    def __init__(self, scripts, vault=()):
        self.scripts, self.vault = list(scripts), vault
        self.shown: list[list[dict]] = []      # the messages of each question

    async def chat(self, request: web.Request) -> web.StreamResponse:
        body = await request.json()
        if "format" in body:   # a calculator's inputs: it says that none applies
            none = json.dumps({"applies": False})
            return web.json_response({"message": {"role": "assistant", "content": none}, "done": True})
        self.shown.append(body["messages"])
        script = self.scripts.pop(0) if self.scripts else ""
        text = script(body["messages"]) if callable(script) else script
        if asyncio.iscoroutine(text):
            text = await text
        resp = web.StreamResponse()
        await resp.prepare(request)
        for piece in [*re.findall(r"\s*\S{1,6}", text), ""]:
            await resp.write(json.dumps({"message": {"role": "assistant", "content": piece}, "done": not piece,
                                         **({} if piece else {"done_reason": "stop"})}).encode() + b"\n")
        await resp.write_eof()
        return resp

    async def files(self, request: web.Request) -> web.Response:
        if isinstance(self.vault, int):
            return web.Response(status=self.vault)
        return web.json_response({"results": list(self.vault)})


class _Web:
    """The search service: the same pages for every search, and every search that left the house."""

    def __init__(self, pages=()):
        self.pages, self.sent = [Page(*p) if isinstance(p, tuple) else p for p in pages], []

    async def search(self, query: str) -> list[Page]:
        self.sent.append(query)
        return list(self.pages)

    async def close(self) -> None:
        pass


class _Puck(quick.Case):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "notebook"
        self.root.mkdir()
        for patch in (mock.patch.object(notebook, "NOTEBOOK_DIR", self.root),
                      mock.patch.object(memory, "STATE_DIR", Path(self.tmp.name) / "memory"),
                      mock.patch.object(record, "RECORD_DIR", Path(self.tmp.name) / "record"),
                      mock.patch.object(protocols, "PROTOCOLS_DIR", self.root / "protocols"),
                      mock.patch.object(meaning, "available", lambda: False),   # (by the words alone: 1.6 GB less)
                      mock.patch.object(session_mod, "TAIL_MARGIN_S", 0.0)):
            patch.start()
            self.addCleanup(patch.stop)

    async def puck(self, *scripts, pages=(), lookups=True, vault=()) -> FakeCtx:
        """A Puck whose box says `scripts`, one after the other, and whose searches find `pages`."""
        self.box, self.web = _Box(scripts, vault), _Web(pages)
        app = web.Application()
        app.router.add_post("/api/chat", self.box.chat)
        app.router.add_post("/tiiny/vault", self.box.files)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        brain = TiinyBrain(types.SimpleNamespace(tiiny_url=str(server.make_url("")), tiiny_model="m"),
                           self.web if lookups else None)
        brain.own = own.Own(vault_url=str(server.make_url("/tiiny/vault")), notebook_root=self.root)
        self.addAsyncCleanup(brain.own.close)
        self.addAsyncCleanup(brain.close)
        self.ctx = FakeCtx()
        self.ctx.brain, self.ctx.protocols = brain, protocols.Runs(Path(self.tmp.name) / "runs.json")
        return self.ctx

    async def typed(self, text: str) -> str:
        """Asked as a Siri Shortcut asks, and the exchange in the conversation."""
        said = await ask.answer(self.ctx, text, "phone")
        await ask.settled()
        return said["say"]

    def session(self, text: str = "") -> Session:
        self.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, **_: text)
        return Session(FakeWS(), self.ctx, "test")

    async def spoken(self, text: str, s: Session | None = None) -> str:
        """Said to the puck: one whole turn, and everything Puck said in it."""
        if s is None:
            s = self.session(text)
        else:
            self.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, **_: text)
        before = len(s.ws.sent)
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.wait_for(s.task, 20)
        return " ".join(o["text"] for _, k, o in s.ws.sent[before:]
                        if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start")

    def bench(self, text: str) -> None:
        """What they wrote about their bench (lab.md), which is in every prompt."""
        (self.root / "lab.md").write_text(text, encoding="utf-8")

    def day(self, text: str, day=None) -> None:
        """A page of their notebook: today's, or that day's."""
        day = day or time.strftime("%Y-%m-%d")
        page = self.root / day[:4] / f"{day}.md"
        page.parent.mkdir(exist_ok=True)
        page.write_text(text, encoding="utf-8")

    @property
    def said(self) -> list[str]:
        return [m["content"] for m in self.ctx.convo.messages]


Q5 = ("neb.com", "Q5 High-Fidelity DNA Polymerase", "Extend at 72 °C for 30 seconds per kb.")
MINIPREP = ("protocols.io", "Miniprep troubleshooting", "No DNA after a miniprep: the cells were not lysed.")


# ---- typed and spoken are one Puck: ask.py did by itself what session.py does better ---------------------------------

class TypedAsItIsSpoken(_Puck):
    """What a command does and what is kept of it were worked out twice, and the typed half was short of a look-up, of
    the marks that keep a notebook's words at home, and of the rule that a notes search keeps its own exchange."""

    async def test_a_typed_look_up_is_searched_and_answered(self):
        for text in ("Look up the extension temperature for Q5 polymerase",
                     "Search online for the Q5 extension temperature"):
            with self.subTest(text):
                await self.puck("It extends at 72 degrees Celsius, according to NEB.", pages=[Q5])
                self.assertIn("72 degrees", await self.typed(text))
                self.assertEqual(len(self.web.sent), 1)
                self.assertEqual([m["role"] for m in self.ctx.convo.messages], ["user", "assistant"], "kept once")

    async def test_a_typed_note_stays_out_of_a_later_search_as_a_spoken_one_does(self):
        note = "Note that the pXyLucZ3 miniprep from the Whitfield begonias gave no DNA"
        for how in (self.typed, self.spoken):
            with self.subTest(how.__name__):
                await self.puck("SEARCH: miniprep no DNA pXyLucZ3 Whitfield begonias causes", "The cells weren't lysed.",
                                pages=[MINIPREP])
                self.assertEqual(await how(note), "Noted.")
                await how("Why does a miniprep give no DNA?")
                self.assertEqual(self.web.sent, ["miniprep no DNA causes"])

    async def test_a_note_read_back_to_the_phone_stays_home_too(self):
        self.day("## 10:01\nThe pXyLucZ3 miniprep from the Whitfield begonias gave no DNA.\n")
        await self.puck("SEARCH: miniprep no DNA pXyLucZ3 Whitfield causes", "The cells weren't lysed.",
                        pages=[MINIPREP])
        self.assertIn("Whitfield", await self.typed("What was my last note?"))
        await self.typed("Why does a miniprep give no DNA?")
        self.assertEqual(self.web.sent, ["miniprep no DNA causes"])

    async def test_a_typed_notes_question_is_kept_once_and_its_note_is_there_for_the_next(self):
        self.day("Ran the lysate with the short column at 1100 psi.")
        await self.puck("Your notes say the short column.", "Nothing to add.", "It was 1300 psi.", vault=[])
        await self.typed("Search my notes for the column I ran the lysate with")
        self.assertEqual([m["role"] for m in self.ctx.convo.messages], ["user", "assistant"])
        self.assertNotIn("1300", await self.typed("And at what pressure was that?"))
        self.assertIn("1100 psi", json.dumps(self.box.shown[-1]), "the note is still in front of the model")

    async def test_two_timers_typed_at_once_one_is_started_and_the_other_said_to_be_missing(self):
        await self.puck()
        got = await ask.answer(self.ctx, "Set a timer for 5 minutes and another for 10 minutes", "phone")
        self.assertEqual(got["timer"], {"seconds": 300, "label": ""}, "the one a Shortcut starts")
        self.assertIn("A 5-minute timer.", got["say"])
        self.assertIn("ask me again for the 10-minute one", got["say"])
        got = await ask.answer(
            self.ctx, "Set a timer for 5 minutes and another for 10 minutes and another for 15 minutes", "phone")
        self.assertEqual(got["timer"]["seconds"], 300)
        self.assertIn("ask me again for the rest", got["say"])

    async def test_but_one_timer_is_said_as_it_was(self):
        await self.puck()
        got = await ask.answer(self.ctx, "set a timer for 90 seconds for the gel", "phone")
        self.assertEqual(got, {"say": "A 90-second timer for the gel.", "sentences": ["A 90-second timer for the gel."],
                               "timer": {"seconds": 90, "label": "gel"}})

    async def test_a_typed_fresh_start_leaves_nothing_as_a_spoken_one_does(self):
        for how in (self.typed, self.spoken):
            with self.subTest(how.__name__):
                await self.puck("Thaw them on ice.")
                await how("How do I store competent cells?")
                self.assertTrue((await how("Fresh start")).startswith("Okay, fresh start."))
                self.assertEqual(self.ctx.convo.messages, [])


class ALookUpWaitsForTheRestOfTheSentence(_Puck):
    """"Look up the LucZ3 construct... in my notes", with a breath in it, was answered from the notes; its first half
    had gone to the search engine by then."""

    async def test_nothing_is_sent_while_they_may_still_be_talking(self):
        await self.puck("It is in the begonias.", pages=[Q5])
        s = self.session("Look up the LucZ3 construct")
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.sleep(session_mod.COMMAND_SETTLE_S / 2)
        s.task.cancel()   # (they went on talking: the session drops this reply and hears the whole sentence)
        await asyncio.gather(s.task, return_exceptions=True)
        self.assertEqual(self.web.sent, [])

    async def test_nor_is_what_the_model_wants_searched_for(self):
        """The answer is prepared during the pause, before anybody knows whether it is the end."""
        for went_on in (True, False):
            await self.puck("SEARCH: LucZ3 construct", "It extends at 72 degrees, according to NEB.", pages=[Q5])
            s, audio = self.session("What is known about the LucZ3 construct"), np.zeros(16000, np.float32)
            spec = session_mod.Speculation(s, 1, audio)
            await asyncio.sleep(0.5)
            self.assertIsNotNone(spec.prepared, "it is being prepared")
            self.assertEqual(self.web.sent, [], "they may still be talking")
            if went_on:
                spec.drop()
                await asyncio.sleep(0.1)
                self.assertEqual(self.web.sent, [])
            else:
                spec.committed = True
                s.start(s.reply_to_audio(audio, endpoint_s=0.55, spec=spec))
                await asyncio.wait_for(s.task, 20)
                self.assertEqual(self.web.sent, ["LucZ3 construct"])

    async def test_nor_is_a_catalogue_asked_for_a_paper(self):
        asked = []

        async def find(what):
            asked.append(what)
            return []
        for cut_short in (True, False):
            await self.puck()
            self.ctx.papers = types.SimpleNamespace(find=find)
            s = self.session("Send me the paper on the LucZ3 construct")
            s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
            if cut_short:
                await asyncio.sleep(session_mod.COMMAND_SETTLE_S / 2)
                s.task.cancel()
            await asyncio.gather(s.task, return_exceptions=True)
            self.assertEqual(asked, [] if cut_short else ["the lucz3 construct"])

    async def test_but_a_look_up_is_still_made_and_a_tap_waits_for_nothing(self):
        for ended_by_a_tap in (False, True):
            with self.subTest(tap=ended_by_a_tap):
                await self.puck("It extends at 72 degrees Celsius, according to NEB.", pages=[Q5])
                s, t0 = self.session("Look up the Q5 extension temperature"), time.monotonic()
                sent_at = []
                search = self.web.search
                self.web.search = lambda query: (sent_at.append(time.monotonic() - t0), search(query))[1]
                s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55, they_said_so=ended_by_a_tap))
                await asyncio.wait_for(s.task, 20)
                self.assertEqual(self.web.sent, ["the Q5 extension temperature"])
                self.assertLess(sent_at[0], 0.4 if ended_by_a_tap else session_mod.COMMAND_SETTLE_S + 0.4)


class AProtocolReadAloudStaysHome(_Puck):
    """The first step of a protocol is kept in the conversation, and was kept as if Puck had thought of it itself: a
    name that stands only in the protocol went out with the next web search."""

    async def protocol(self):
        folder = self.root / "protocols"
        folder.mkdir()
        (folder / "begonia-sterilization.md").write_text(
            "# Whitfield Begonia Sterilization\n\n### Cover the Rivera line leaves with bleach and shake  [20 min]\n"
            "Use the LucZ3 leaves only.\n\n### Rinse three times\nIn sterile water.\n", encoding="utf-8")

    async def test_a_step_s_words_stay_out_of_a_search(self):
        await self.protocol()
        await self.puck("SEARCH: sterilize begonia leaves bleach Rivera line time",
                        "Twenty minutes, according to a paper.",
                        pages=[("x.org", "Sterilization", "Leaves were kept in bleach for 20 minutes.")])
        self.assertIn("Rivera", await self.spoken("Start the Whitfield begonia sterilization protocol"))
        await self.spoken("What do the newest papers say about how long to bleach leaves?")
        self.assertEqual(len(self.web.sent), 1)
        self.assertNotIn("rivera", self.web.sent[0].lower())
        self.assertIn("bleach", self.web.sent[0], "but what they said themselves may go")


# ---- the weather -----------------------------------------------------------------------------------------------------

class ATownElsewhereInTheUnitsTheyLiveIn(_Puck):
    async def test_a_named_town_is_asked_for_as_here_is(self):
        await self.puck()
        asked = []

        async def find(name):
            return weather.Spot(name.title(), 42.4, -71.1)

        async def at(spot, country_code="", celsius=None):
            asked.append(country_code)
            return {}

        for country in ("US", "DE"):
            async def where(via, country=country):
                return location.Place("Springfield", "Somewhere", "Somewhere", country, "America/New_York")

            self.ctx.locator = types.SimpleNamespace(enabled=True, where=where)
            self.ctx.weather = types.SimpleNamespace(enabled=True, find=find, at=at)
            with mock.patch.object(weather, "say", lambda *a, **k: "Fine."):
                for text in ("What's the weather in Boston?", "What's the weather like?"):
                    self.assertEqual((await self.typed(text), await self.spoken(text)), ("Fine.", "Fine."))
        self.assertEqual(asked, ["US"] * 4 + ["DE"] * 4)


def forecast(sky, now: datetime, days: int = weather.DAYS) -> dict:
    """An answer of Open-Meteo's shape, `sky(day, hour)` being (degrees, percent chance of rain, WMO code) in the hour that
    begins then. The service stamps the last two with the end of it, and makes its days out of the stamps 00:00 to 23:00."""
    start = now.replace(hour=0, minute=0)
    hours = [(start + timedelta(hours=h), sky(h // 24, h % 24)[0], *sky((h - 1) // 24, (h - 1) % 24)[1:]) for h in range(24 * days)]
    by_day = [hours[i:i + 24] for i in range(0, len(hours), 24)]
    return {"current": {"time": f"{now:%Y-%m-%dT%H:%M}", "temperature_2m": sky(0, now.hour)[0],
                        "weather_code": sky(0, now.hour)[2]},
            "hourly": {"time": [f"{h[0]:%Y-%m-%dT%H:%M}" for h in hours], "temperature_2m": [h[1] for h in hours],
                       "precipitation_probability": [h[2] for h in hours], "weather_code": [h[3] for h in hours]},
            "daily": {"time": [f"{d[0][0]:%Y-%m-%d}" for d in by_day],
                      "weather_code": [max(h[3] for h in d) for d in by_day],
                      "temperature_2m_max": [max(h[1] for h in d) for d in by_day],
                      "temperature_2m_min": [min(h[1] for h in d) for d in by_day],
                      "precipitation_probability_max": [max(h[2] for h in d) for d in by_day]}}


def asked_of(sky, question: str, at_hour: int = 12) -> str:
    now = datetime(2026, 12, 22, at_hour, 10)
    cmd = commands.parse(question)
    return weather.say(forecast(sky, now), "Boston", what=cmd.label, when=cmd.text, now=now)


class TheNightGoesOnPastMidnight(unittest.TestCase):
    """"How cold will it be tonight?", asked at eight with a frost from midnight on, was told up to eleven: 35."""

    @staticmethod
    def frost(day, hour):
        """And rain with it, from midnight to seven."""
        return (25, 95, 63) if hour < 7 else (48, 5, 1) if hour < 22 else (35, 5, 1)

    def test_the_frost_and_the_rain_after_midnight_are_tonight_s(self):
        for at_hour in (15, 20, 23):
            with self.subTest(at_hour):
                self.assertIn("down to 25 degrees", asked_of(self.frost, "How cold will it be tonight?", at_hour))
                self.assertIn("rain likely from about midnight", asked_of(self.frost, "Will it rain tonight?", at_hour))

    def test_asked_after_midnight_it_is_this_night(self):
        said = asked_of(self.frost, "How cold will it be tonight?", 1)
        self.assertIn("down to 25 degrees", said)
        self.assertIn("rain for the rest of the night", said)

    def test_but_a_day_still_ends_at_midnight_and_an_evening_s_rain_with_its_last_hour(self):
        self.assertIn("dry in Boston for the rest of today", asked_of(self.frost, "Will it rain today?", 15))
        evening = lambda day, hour: (40, 90, 63) if day == 0 and 19 <= hour <= 21 else (40, 0, 1)
        self.assertEqual(asked_of(evening, "Will it rain tonight?", 15),
                         "Yes: Open-Meteo has rain likely from about 7 PM to 10 PM in Boston.")
        self.assertEqual(asked_of(evening, "Will it rain tonight?", 20),
                         "Yes: Open-Meteo has rain until about 10 PM in Boston.")


class YesOrNoToWhatWasAsked(unittest.TestCase):
    """"Will it be dry tomorrow?" was answered "Yes: rain likely", and "Will it snow?" with a yes for rain."""

    def test_rain_snow_and_dry(self):
        both = lambda d, h: (33, 90, 63) if 8 <= h <= 10 else (30, 90, 73) if h >= 20 else (33, 0, 1)
        for name, sky, dry, rain, snow in (
                ("rain", lambda d, h: (50, 90, 63) if h > 12 else (50, 5, 1), "No:", "Yes:", "Rain rather than snow:"),
                ("snow", lambda d, h: (20, 90, 73) if h > 12 else (20, 5, 1), "No:", "Snow rather than rain:", "Yes:"),
                ("dry", lambda d, h: (50, 5, 1), "Yes, it looks dry", "No, it looks dry", "No, it looks dry"),
                ("until seven", lambda d, h: (50, 95, 63) if h < 7 else (50, 5, 1), "No:", "Yes:", "Rain rather than"),
                ("both", both, "No:", "Yes:", "Yes: Open-Meteo has snow likely from about 8 PM on"),
                ("perhaps", lambda d, h: (50, 30, 61), "Probably: Open-Meteo gives rain a 30 percent chance",
                 "Probably not: Open-Meteo gives it a 30", "Probably not: Open-Meteo gives rain or snow a 30")):
            with self.subTest(name):
                for question, begins in (("be dry", dry), ("rain", rain), ("snow", snow)):
                    said = asked_of(sky, f"Will it {question} tomorrow?")
                    self.assertTrue(said.startswith(begins), said)

    def test_but_the_day_s_rain_is_told_before_the_small_hours(self):
        sky = lambda d, h: (50, 90, 63) if h in (2, 3) or 14 <= h <= 17 else (50, 5, 1)
        self.assertEqual(asked_of(sky, "Will it rain tomorrow?"),
                         "Yes: Open-Meteo has rain likely from about 2 PM to 6 PM in Boston, tomorrow.")

    def test_right_now_is_not_this_evening(self):
        """"Is it raining?", at noon, was answered "Yes: Open-Meteo has rain likely from about 5 PM"."""
        evening = lambda d, h: (50, 90, 63) if 17 <= h <= 19 else (50, 5, 1)
        for q in ("Is it raining?", "Is it raining outside?", "Will it rain in the next hour?"):
            later = "Open-Meteo has rain likely from about 5 PM to 8 PM in Boston."
            self.assertEqual(asked_of(evening, q), "Not right now: " + later, q)
            self.assertEqual(asked_of(evening, q, 18), "Yes: Open-Meteo has rain until about 8 PM in Boston.", q)
        self.assertEqual(asked_of(evening, "Is it dry out there?"), "For now, yes: " + later)
        self.assertEqual(asked_of(evening, "Is it going to rain?"), "Yes: " + later)
        midnight = lambda d, h: (50, 90, 63) if h < 3 else (50, 5, 1)
        self.assertIn("rain likely from about midnight to 3", asked_of(midnight, "Will it rain in the next hour?", 23))
        falling = lambda d, h: (50, 40, 63) if h == 12 else (50, 5, 1)
        self.assertEqual(asked_of(falling, "Is it raining?"), "Yes: Open-Meteo has rain until about 1 PM in Boston.")

    def test_a_week_with_snow_in_it(self):
        sky = lambda d, h: (20, 90, 73) if d == 3 else (40, 90, 63) if d == 1 else (40, 0, 1)
        self.assertIn("rain likely Wednesday, snow likely Friday.", asked_of(sky, "Will it snow this week?"))

    def test_the_next_hour_is_a_time_and_no_town(self):
        for q in ("Will it rain in the next hour?", "Will it rain in the next few hours?",
                  "Is it going to rain within the next two hours?"):
            cmd = commands.parse(q)
            self.assertEqual((cmd.kind, cmd.label, cmd.place, cmd.text), ("weather", "rain", "", "now"), q)

    def test_no_numbers_are_no_dry_weather(self):
        """An answer without its hours said "No, it looks dry" for today."""
        data = forecast(lambda d, h: (50, 0, 1), datetime(2026, 12, 22, 12, 0))
        data["hourly"]["precipitation_probability"] = data["daily"]["precipitation_probability_max"] = [None] * 24 * weather.DAYS
        for when in ("today", "tonight", "tomorrow"):
            with self.assertRaises(weather.NoWeather):
                weather.say(data, "Boston", what="rain", when=when, now=datetime(2026, 12, 22, 12, 0))


# ---- the days a question names, and notes that are not new -----------------------------------------------------------

class TheDaysAQuestionNames(unittest.TestCase):
    """"What did I do last week?" was answered "I have nothing on that", with the week on the disk: "last" was looked
    for as if it were the subject. (Tuesday 22 December 2026.)"""

    def test_which_days_and_no_word_of_them_is_the_subject(self):
        for said, *days in (("yesterday", "12-21", "12-21"), ("last night", "12-21", "12-21"),
                            ("last week", "12-14", "12-21"), ("two weeks ago", "12-05", "12-11"),
                            ("last month", "11-01", "11-30"),
                            ("5 days ago", "12-16", "12-18"), ("ten days ago", "12-11", "12-13"),
                            ("last Friday", "12-18", "12-18"), ("the day before yesterday", "12-20", "12-20"),
                            ("the week before last", "12-07", "12-13"), ("in the last three days", "12-19", "12-22"),
                            ("over the past couple of weeks", "12-08", "12-22"), ("on December 12th", "12-12", "12-12"),
                            ("on the 3rd of December", "12-03", "12-03"), ("on the 12th", "12-12", "12-12"),
                            ("on the 25th", "11-25", "11-25"), ("in November", "11-01", "11-30"),
                            ("last May", "05-01", "05-31"),
                            ("last week on Monday", "12-14", "12-14"), ("on Friday two weeks ago", "12-11", "12-11")):
            for question in (f"What did I do {said}?", f"What did I do with the begonias {said}?"):
                with self.subTest(question):
                    got = own.days_meant(question, date(2026, 12, 22))
                    self.assertEqual(got and [f"{d:%m-%d}" for d in got], days)
                    self.assertEqual(own._words(question), {"begonia"} if "begonias" in question else set())
                    self.assertEqual(own.subject(question), "begonias" if "begonias" in question else "")
        self.assertEqual(own.days_meant("on December 25th", date(2026, 12, 22))[0], date(2025, 12, 25))

    def test_but_these_name_no_day_and_keep_their_subject(self):
        for question, about in (("What came of the last plate?", {"came", "last", "plate"}),
                                ("What did I pour on the 12th plate?", {"pour", "12th", "plate"}),
                                ("What did I try before the gel?", {"try", "before", "gel"}),
                                ("What did I use for the 5 day culture?", {"use", "5", "culture"})):
            self.assertIsNone(own.days_meant(question, date(2026, 12, 22)), question)
            self.assertEqual(own._words(question), about)

    def test_a_question_with_a_date_in_it_is_about_their_own_past(self):
        for then in ("on December 12th", "on the 12th", "in November", "ten days ago", "the week before last"):
            cmd = commands.parse(f"What did I say about the gel {then}?")
            self.assertEqual(cmd and cmd.kind, "lookup_own", then)
        self.assertIsNone(commands.parse("What did I say on the 12th plate?"))


class NotesThatAreNotNew(_Puck):
    """A note three weeks old was "not in your notes": fourteen days were read, and 20,000 characters of each."""

    NOTE = "Transformed forty begonia explants with pSG042, on TDZ."

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for back in range(1, 43):
            note = self.NOTE if back == 21 else "Spun the minipreps for one minute."
            self.day(f"## 10:05\n\n{note}\n", self.back(back))

    @staticmethod
    def back(days: int) -> str:
        return f"{date.today() - timedelta(days=days)}"

    async def shown_for(self, question: str) -> str:
        """What the model was given to answer it from."""
        await self.puck("Your notes have it.")
        await self.typed(question)
        return self.box.shown[-1][-1]["content"] if self.box.shown else ""

    async def test_an_older_note_is_found_by_what_it_is_about_and_by_its_day(self):
        for question in ("What do my notes say about the begonia explants?", "Search my notebook for pSG042.",
                         "What did I do on the begonia explants three weeks ago?", f"What did I do on {self.back(21)}?"):
            self.assertIn(self.NOTE, await self.shown_for(question), question)

    async def test_and_when_a_newer_day_has_only_a_word_of_it(self):
        self.day("## 09:00\n\nWatered the begonia.\n", self.back(2))
        shown = await self.shown_for("What do my notes say about the begonia explants?")
        self.assertIn(self.NOTE, shown)
        self.assertLess(shown.index("Watered the begonia."), shown.index(self.NOTE), "the current experiments come first")

    async def test_but_what_the_newest_have_too_is_answered_from_them(self):
        self.day("## 09:00\n\nThe begonia explants went onto zeatin.\n", self.back(3))
        shown = await self.shown_for("What do my notes say about the begonia explants?")
        self.assertIn("zeatin", shown)
        self.assertNotIn(self.NOTE, shown)

    async def test_but_a_question_that_only_mentions_their_things_is_about_the_current_ones(self):
        await self.puck("At minus eighty.")
        self.assertEqual(await self.typed("How do I store my begonia explants?"), "At minus eighty.")
        self.assertNotIn(self.NOTE, json.dumps(self.box.shown))

    async def test_what_was_written_late_on_a_long_day(self):
        late = "The kanamycin plates were poured at noon by Marguerite."
        entry = "Washed the explants, blotted them dry. " + "They look fine to me. " * 20
        for text in ("".join(f"## {8 + i // 6:02d}:{i % 6}0\n\n{entry}\n\n" for i in range(60)) + "## 20:10\n\n" + late,
                     f"## 09:00\n\n{'All of it washed, blotted and dried. ' * 900}{late}\n",
                     "## 09:00\n\n" + "Fine.\n" * 5000 + late):
            self.assertGreater(len(text), 25_000)
            self.day(text)
            self.assertIn(late, await self.shown_for("Search my notebook for the kanamycin plates."))

    def test_but_no_number_of_a_long_day_is_cut_in_two(self):
        for between in ("\n", " "):
            page = own._as_a_page("## 09:00\n\n" + between.join(["Tube 1100 went in."] * 3000), set())
            self.assertGreater(len(page), 9_000)
            self.assertLessEqual(set(page.splitlines()), {"## 09:00", "", "Tube 1100 went in."})
        for short in ("", "## 09:00\n\nTube 1100 went in. " + "It looks fine. " * 30):
            self.assertEqual(own._as_a_page(short, set()), short)


# ---- their files ----------------------------------------------------------------------------------------------------

class FilesThatCannotBeRead(_Puck):
    """The box answered the search of their files with an error, and Puck said that the thing isn't in them."""

    async def test_it_says_that_they_could_not_be_read(self):
        self.day("## 10:14\n\nWashed the columns for tomorrow.\n")
        for vault in (500, 503):
            await self.puck(vault=vault)
            said = await self.spoken("Search my files for the floral dip recipe")
            self.assertIn("I couldn't read your files just now", said)
            self.assertNotIn("or your files", said)

    async def test_and_when_the_notebook_had_a_page_that_does_not_answer_it(self):
        self.day("## 10:14\n\nThe floral dip is on Thursday.\n")
        await self.puck(tiiny_brain.NOT_IN_NOTES, vault=503)
        said = await self.spoken("Search my notes for the floral dip recipe")
        self.assertIn("I couldn't read your files just now", said)

    async def test_but_what_was_read_and_has_nothing_is_said_so(self):
        for vault, url in (((), True), (503, False)):   # (the second: a machine that has no files to search)
            await self.puck(vault=vault)
            if not url:
                self.ctx.brain.own.vault_url = None
            self.assertIn(tiiny_brain.NOT_IN_NOTES, await self.spoken("Search my files for the floral dip recipe"))

    async def test_but_what_the_notebook_answers_is_said_as_it_was(self):
        self.day("## 10:14\n\nThe floral dip takes 45 seconds.\n")
        await self.puck("Your notes say 45 seconds.", vault=503)
        said = await self.spoken("Search my notes for the floral dip")
        self.assertTrue(said.endswith("Your notes say 45 seconds."), said)


class TheReadingList(_Puck):
    """"What's on my reading list?" -- "I couldn't find that in your notes or your files", with the list full."""

    def listed(self, *titles) -> None:
        folder = self.root / "papers"
        folder.mkdir(exist_ok=True)
        folder.joinpath("reading-list.md").write_text("# Papers Puck found\n\nNewest last.\n" + "".join(
            f"\n## {title}\n\n- Mullis et al., 1987\n- DOI: [10.1016/0168](https://doi.org/10.1016/0168)\n"
            "- Open access\n- Found: 2026-12-20\n" for title in titles))

    async def shown_for(self, question: str) -> str:
        await self.puck("It has a paper on electroporation.")
        said = await self.spoken(question)
        self.assertTrue(said.endswith("It has a paper on electroporation."), said)
        return self.box.shown[-1][-1]["content"]

    async def test_it_is_read_from_when_they_ask_for_it(self):
        self.listed("Electroporation", *(f"Paper number {i} about something else entirely" for i in range(40)))
        for question in ("What's on my reading list?", "Read me my reading list"):
            shown = await self.shown_for(question)
            self.assertIn("41 in all", shown)
            self.assertLess(shown.index("Paper number 39 "), shown.index("Paper number 38 "), "the newest first")
            self.assertNotIn("0168", shown)
        self.assertIn("Electroporation", await self.shown_for("Is the electroporation paper on my reading list?"))

    async def test_but_it_is_no_page_of_their_notes_otherwise(self):
        self.listed("Electroporation of orchid")
        await self.puck()
        self.assertIn(tiiny_brain.NOT_IN_NOTES, await self.spoken("What do my notes say about the orchid?"))

    async def test_but_an_empty_one_is_not_read_out(self):
        self.listed()
        await self.puck()
        self.assertIn(tiiny_brain.NOT_IN_NOTES, await self.spoken("What's on my reading list?"))


# ---- papers ---------------------------------------------------------------------------------------------------------

def printed(*lines, raised_by: float = 4.0) -> str:
    """The text Puck gets out of a PDF with these lines, `10^{8}` being a small raised 8. (What `pdftotext -bbox-layout`
    says of it: one raised by more than half a letter stands in a line of its own, before the one it belongs to.)"""
    out = ["<doc>", '<page width="600" height="800">', "<flow>", "<block>"]
    for n, line in enumerate(lines):
        foot, x, here, above = 100.0 + 14 * n, 70.0, [], []
        for piece in re.findall(r" +|\^\{[^}]*\}|[^ ^]+", line):
            if piece.isspace():
                x += 2.8 * len(piece)
                continue
            up = piece.startswith("^{")
            text, size = (piece[2:-1], 6.0) if up else (piece, 10.0)
            wide, bottom = 0.5 * size * len(text), foot - (raised_by if up else 0)
            at = f'xMin="{x:.3f}" yMin="{bottom - size:.3f}" xMax="{x + wide:.3f}" yMax="{bottom:.3f}"'
            (above if up and raised_by > 5 else here).append(f"<word {at}>{text}</word>")
            x += wide
        out += [f"<line>{''.join(words)}</line>".replace("><word", ">\n<word") for words in (above, here) if words]
    return papers.pdftext.words("\n".join(out + ["</block>", "</flow>", "</page>", "</doc>"]))


def pdf(lines: list[str]) -> bytes:
    """A real PDF, written by hand: one page of these lines in Helvetica."""
    def show(line: str) -> str:
        return " ".join(f"/F1 6 Tf 4 Ts ({p[2:-1]}) Tj 0 Ts /F1 10 Tf" if p.startswith("^{") else f"({p}) Tj"
                        for p in re.split(r"(\^\{[^}]*\})", line) if p) + " T*"

    text = "BT /F1 10 Tf 14 TL 72 760 Td\n" + "\n".join(map(show, lines)) + "\nET"
    parts = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
             "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
             "/Resources << /Font << /F1 5 0 R >> >> >>", f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
             "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = b"%PDF-1.4\n", []
    for i, part in enumerate(parts, 1):
        at.append(len(out))
        out += f"{i} 0 obj\n{part}\nendobj\n".encode()
    table = "".join(f"{a:010d} 00000 n \n" for a in at)
    return out + (f"xref\n0 6\n0000000000 65535 f \n{table}trailer << /Size 6 /Root 1 0 R >>\nstartxref\n{len(out)}\n"
                  "%%EOF\n").encode()


class APaperAsItIsPrinted(unittest.TestCase):
    """"1-2 mg/L of BAP", with its hyphen at the end of a line, came out of the PDF as "12 mg/L" and was read out so,
    and 10^8 cfu/ml as "108 cfu/ml"."""

    def test_what_is_raised_stays_raised(self):
        line = "at 10^{8} cfu ml^{-1} and 5 x 10^{6} cells, 2 mg L^{-1} BAP, 25^{o}C, the 1^{st} run^{3,4} on 9 cm^{2}."
        for raised_by in (3.0, 4.0, 6.0):
            self.assertEqual(printed(line, raised_by=raised_by),
                             "at 10^8 cfu ml^-1 and 5 x 10^6 cells, 2 mg L^-1 BAP, 25°C, the 1st run^3,4 on 9 cm^2.")
        # a minus from another font is a word of its own
        self.assertEqual(printed("at 10^{\u2212}^{6} M"), "at 10^\u22126 M")

    def test_a_hyphen_between_numbers_stays_and_one_in_a_word_goes(self):
        for lines, text in ((("medium with 1-", "2 mg/L of BAP"), "medium with 1-2 mg/L of BAP"),
                            (("kanamycin at 25\u2013", "50 mg/L"), "kanamycin at 25\u201350 mg/L"),
                            (("for a 2-", "week culture"), "for a 2-week culture"),
                            (("kept at -", "20 degrees"), "kept at -20 degrees"),
                            (("for regen-", "eration"), "for regeneration")):
            self.assertEqual(printed(*lines), text)

    def test_but_the_rest_reads_as_it_did(self):
        self.assertEqual(printed("OD600 of 0.5 and CO2, in a 2-week", "culture (as before).", "Then 12 mg/L."),
                         "OD600 of 0.5 and CO2, in a 2-week culture (as before).\nThen 12 mg/L.")
        self.assertEqual(printed(), "")

    def test_a_title_keeps_its_powers(self):
        self.assertEqual(papers._clean("Plating 10<sup>6</sup> <i>Gerbera</i> cells"), "Plating 10^6 Gerbera cells")


BAP = ["Leaf explants of Gerbera hybrida were cultured on MS medium with 1-",
       "2 mg/L of BAP, and cells were plated at 10^{8} cfu/ml.",
       *["The medium was changed every two weeks and the callus was cut away by hand."] * 6]


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext isn't installed")
class ThePapersPuckHas(_Puck):
    QUESTION = "Search my notes for the BAP medium of the Gerbera hybrida leaf explants"

    def kept(self, copy: str, with_its_pdf: bool = True) -> Path:
        folder = self.root / "papers"
        folder.mkdir(exist_ok=True)
        if with_its_pdf:
            (folder / "gerbera.pdf").write_bytes(pdf(BAP))
        (folder / "gerbera.md").write_text(copy, encoding="utf-8")
        return folder / "gerbera.md"

    @staticmethod
    def from_before() -> str:
        """As the copies were until that day: pdftotext's plain text."""
        text = "\n".join(BAP).replace("^{8}", "8").replace("1-\n2", "12")
        return f"# Gerbera\n\nMoretti, 2003\nRead out of gerbera.pdf on 2026-12-20.\n\n{text}"

    async def shown(self) -> str:
        await self.puck("It has it.")
        await self.typed(self.QUESTION)
        return self.box.shown[-1][-1]["content"]

    async def test_one_that_is_fetched_is_kept_with_its_ranges_and_powers(self):
        folder = self.root / "papers"
        folder.mkdir()
        (folder / "gerbera.pdf").write_bytes(pdf(BAP))
        copy = await papers.Papers(folder).read_out(papers.Paper("Gerbera", ["A. Moretti"], 2003, saved=folder / "gerbera.pdf"))
        text = copy.read_text(encoding="utf-8")
        self.assertIn("with 1-2 mg/L of BAP, and cells were plated at 10^8 cfu/ml.", text)
        self.assertFalse(papers.pdftext.from_before(text))
        self.assertIn("1-2 mg/L", await self.shown())

    async def test_a_power_before_a_unit_is_the_number_it_makes(self):
        self.kept(f"# Gerbera\n\n{papers.pdftext.head('gerbera.pdf', '2026-12-22')}\n\nLeaf explants of Gerbera hybrida had "
                  "5 x 10^-6 M BAP in their medium.")
        for says, said in (("The medium has 5 micromolar BAP.", True), ("The medium has 6 molar BAP.", False)):
            await self.puck(says)
            (self.assertIn if said else self.assertNotIn)(says, await self.typed(self.QUESTION))

    async def test_a_footnote_s_mark_on_a_number_is_no_number_of_the_paper_s(self):
        """Printed "25¹² mg/L", for the paper's note 12. pdftotext's plain text made 2512 of it."""
        folder = self.root / "papers"
        folder.mkdir()
        (folder / "gerbera.pdf").write_bytes(pdf([line.replace("with 1-", "with 25^{12} mg/L of BAP,") for line in BAP]))
        await papers.Papers(folder).read_out(papers.Paper("Gerbera", ["A. Moretti"], 2003, saved=folder / "gerbera.pdf"))
        for says, said in (("The medium has 25 milligrams per liter of BAP.", True),
                           ("The medium has 12 milligrams per liter of BAP.", False),
                           ("The medium has 2,512 milligrams per liter of BAP.", False)):
            await self.puck(says)
            (self.assertIn if said else self.assertNotIn)(says, await self.typed(self.QUESTION))

    async def test_a_copy_from_before_is_read_again_once(self):
        copy = self.kept(self.from_before())
        self.assertEqual(await papers.read_again(self.root / "papers"), 1)
        text = copy.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Gerbera\n\nMoretti, 2003\nRead out of gerbera.pdf, word by word"), text[:90])
        self.assertIn("with 1-2 mg/L of BAP, and cells were plated at 10^8 cfu/ml.", text)
        self.assertEqual(await papers.read_again(self.root / "papers"), 0)

    async def test_one_with_words_of_theirs_or_without_its_pdf_stays_and_its_unclear_numbers_are_not_shown(self):
        for theirs, has_pdf in (("\nTried this in March, it works.\n", True), ("", False)):
            shutil.rmtree(self.root / "papers", ignore_errors=True)
            before = self.from_before() + theirs
            copy = self.kept(before, has_pdf)
            self.assertEqual(await papers.read_again(self.root / "papers"), 0)
            self.assertEqual(copy.read_text(encoding="utf-8"), before)
            shown = await self.shown()
            self.assertIn("mg/L of BAP", shown)
            self.assertNotRegex(shown, "12 mg|108 cfu")

    async def test_but_notes_of_their_own_on_a_paper_are_shown_as_they_are(self):
        self.kept("# Gerbera hybrida, leaf explants\n\nThey use 12 mg/L of BAP in the medium.\n", with_its_pdf=False)
        self.assertIn("12 mg/L of BAP", await self.shown())

    @THE_TOOL
    def test_the_tool_for_papers_put_there_by_hand_reads_them_the_same_way(self):
        folder = self.root / "papers"
        folder.mkdir()
        (folder / "gerbera.pdf").write_bytes(pdf(BAP))
        done = subprocess.run([str(READ_PAPERS), str(folder)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        text = (folder / "gerbera.md").read_text(encoding="utf-8")
        self.assertIn("with 1-2 mg/L of BAP, and cells were plated at 10^8 cfu/ml.", text)
        self.assertFalse(papers.pdftext.from_before(text))


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext isn't installed")
class NothingHereToReadAPdfWith(_Puck):
    """The Tiiny box had no pdftotext: for three days Puck saved papers it couldn't read, and nothing said so."""

    REAL = shutil.which("pdftotext")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.root / "papers").mkdir()
        self.gerbera = papers.Paper("Shoot regeneration in Gerbera", ["A. Moretti", "B. Bianchi"], 2003, "Plant Cell Rep",
                                 doi="10.1/gerbera", pdf_url="https://x.test/gerbera.pdf", open_access=True)
        screen = mock.patch.object(Session, "_show_qr", mock.AsyncMock(return_value=False))
        screen.start()
        self.addCleanup(screen.stop)
        self.pdf = self.root / "papers" / f"{papers.slug(self.gerbera)}.pdf"

    @staticmethod
    def without_it(**env: str):
        return mock.patch.dict("os.environ", {"PATH": "/nowhere", **env})

    async def sent(self, lines: list[str]) -> str:
        """"Send me the paper on ...", the PDF being there as if it had just come."""
        await self.puck()
        self.pdf.write_bytes(pdf(lines))
        self.ctx.papers = papers.Papers(self.root / "papers")
        self.ctx.papers.find = mock.AsyncMock(return_value=[self.gerbera])
        return await self.spoken("Send me the paper on shoot regeneration in Gerbera")

    async def test_a_paper_it_cant_read_is_said_to_be_one(self):
        with self.without_it():
            said = await self.sent(BAP)
        self.assertIn("it's in your papers folder", said)
        self.assertIn("I can't read PDFs here, so I can't answer questions about it.", said)
        self.assertNotIn("can't", await self.sent(BAP))

    async def test_and_so_is_a_scan(self):
        self.assertIn("no text in it, only pictures of its pages, so I can't answer questions about it.",
                      await self.sent([]))

    @THE_TOOL
    async def test_the_program_may_be_somewhere_else(self):
        with self.without_it(PUCK_PDFTOTEXT=self.REAL):
            self.assertNotIn("can't", await self.sent(BAP))
        self.assertIn("1-2 mg/L of BAP", self.pdf.with_suffix(".md").read_text(encoding="utf-8"))
        told = self.root / "told"
        stand_in = self.root / "pdftotext"
        stand_in.write_text(f"#!/bin/sh\necho here >> '{told}'\nexec {self.REAL} \"$@\"\n")
        stand_in.chmod(0o755)
        self.pdf.with_suffix(".md").unlink()
        subprocess.run([str(READ_PAPERS), str(self.root / "papers")], check=True, capture_output=True, timeout=60,
                       env={**os.environ, "PUCK_PDFTOTEXT": str(stand_in)})
        self.assertTrue(told.exists())
        self.assertTrue(self.pdf.with_suffix(".md").exists())

    async def test_the_log_says_at_the_start_what_is_missing(self):
        with mock.patch("puck_server.app.asyncio.sleep", mock.AsyncMock()):
            with self.without_it(), self.assertLogs("puck_server.papers", "WARNING") as told:
                await app._papers_again_later(self.root / "papers")
            self.assertEqual(len(told.output), 1)
            self.assertRegex(told.output[0], "pdftotext isn't here.*can't be read.*apt install poppler-utils")
            with self.assertNoLogs("puck_server.papers", "WARNING"):
                await app._papers_again_later(self.root / "papers")

    async def test_the_old_copies_wait_for_it_and_are_not_said_to_be_edited(self):
        before = "# Gerbera\n\nRead out of gerbera.pdf on 2026-12-20.\n\n" + "\n".join(BAP).replace("^{8}", "8")
        copy = self.root / "papers" / "gerbera.md"
        copy.write_text(before.replace("1-\n2", "12"), encoding="utf-8")
        copy.with_suffix(".pdf").write_bytes(pdf(BAP))
        with self.without_it(), self.assertLogs("puck_server.papers", "INFO") as told:
            self.assertEqual(await papers.read_again(self.root / "papers"), 0)
        self.assertNotIn("isn't as Puck wrote it", " ".join(told.output))
        self.assertIn("can't be read", " ".join(told.output))
        self.assertIn("12 mg/L", copy.read_text(encoding="utf-8"))
        self.assertEqual(await papers.read_again(self.root / "papers"), 1)
        self.assertIn("1-2 mg/L", copy.read_text(encoding="utf-8"))

    async def test_a_paper_that_came_in_the_meantime_is_read_at_the_next_start(self):
        self.pdf.write_bytes(pdf(BAP))
        self.gerbera.saved = self.pdf
        papers.Papers(self.root / "papers").note(self.gerbera, asked_for="shoot regeneration in Gerbera")
        (self.root / "papers" / "one-of-theirs.pdf").write_bytes(pdf(BAP))
        (self.root / "papers" / "a-scan.pdf").write_bytes(pdf([]))
        self.assertEqual(await papers.read_again(self.root / "papers"), 2)
        text = self.pdf.with_suffix(".md").read_text(encoding="utf-8")
        self.assertRegex(text, r"\A# Shoot regeneration in Gerbera\n\nMoretti et al., 2003\nDOI: 10.1/gerbera\nRead out of ")
        self.assertIn("1-2 mg/L of BAP", text)
        self.assertRegex((self.root / "papers" / "one-of-theirs.md").read_text(), r"\A# one of theirs\n\nRead out of ")
        self.assertFalse((self.root / "papers" / "a-scan.md").exists())
        self.assertEqual(await papers.read_again(self.root / "papers"), 0)


# ---- numbers nobody gave --------------------------------------------------------------------------------------------

LB = [("https://www.neb.com/lb", "LB with antibiotics", "Kanamycin is used at 50 ug/mL in LB. Keep plates at 4 C.")]


class AStrengthInTwoPieces(_Puck):
    """"Add 50 milligrams of kanamycin," went to the voice first and "in one liter of LB" after it. Each piece was
    checked by itself, and a mass from memory may be said."""

    async def test_one_from_memory_is_searched_for_first(self):
        for words in ("Add 50 milligrams of kanamycin in one liter of LB medium once it has cooled to 55 degrees.",
                      "Dissolve 100 milligrams of kanamycin in one milliliter of sterile water and then filter it."):
            await self.puck(words, "SEARCH: kanamycin working concentration LB", "It's 50 micrograms per milliliter.",
                            pages=LB)
            said = await self.spoken("How much kanamycin goes into LB plates?")
            self.assertTrue(said.startswith("Searching online."), said)
            self.assertTrue(self.web.sent)

    def test_but_the_voice_still_starts_early_without_one(self):
        text = "Kanamycin goes in once the agar has cooled because heat destroys a good part of it in minutes"
        self.assertEqual(brain.pop_speech_chunks(text, first=True)[0], ["Kanamycin goes in once the agar has cooled,"])


class AnAmountMadeWithAStrengthFromMemory(_Puck):
    """"You need [= 50 * 0.5] milligrams of kanamycin" for 500 mL of LB was said as worked out. Nobody had given the
    50."""

    async def test_it_is_searched_for_and_worked_out_from_the_page(self):
        for wrote in ("You need [= 50 * 0.5] milligrams.", "You need [= 500 * 0.05] milligrams."):
            await self.puck(wrote, "SEARCH: kanamycin working concentration LB", wrote, pages=LB)
            said = await self.typed("How much kanamycin for 500 milliliters of LB?")
            self.assertEqual(said, "Searching online. You need 25 milligrams.")
            self.assertEqual(len(self.web.sent), 1)

    async def test_nor_is_it_said_when_no_page_has_the_strength(self):
        for asked, wrote, number in (
                ("How much ampicillin for 100 milliliters of LB?", "You need [= 100 * 0.1] milligrams.", "10 mill"),
                ("How much ampicillin for 1 liter of LB?", "You need [= 100 * 1] milligrams.", "100 mill"),
                ("How much spectinomycin goes in a 25 mL plate?", "Add [= 25 * 0.05] milligrams.", "1.25"),
                ("How much agar do I weigh out for 500 mL?", "Weigh [= 500 * 0.015] grams of agar.", "7.5"),
                ("How much glycerol for 100 milliliters of medium?", "Add [= 100 * 0.1] milliliters.", "10 mill"),
                ("I have 50 milligrams of kanamycin. How much water?", "Add [= 50 / 50] milliliter.", "1 mill"),
                ("I have 5 mg of kanamycin and 500 mL of LB. How much do I add?", "Add [= 50 * 0.5] milligrams.", "25"),
                ("What is 12,000 g in rpm?", "About [= 1000 * (12000 / (11.18 * 8.4)) ** 0.5] rpm.", "11,304")):
            await self.puck(wrote, "SEARCH: how much is used", wrote,
                            pages=[("https://x.test/a", "Medium", "Autoclave the medium and let it cool.")])
            self.assertNotIn(number, await self.typed(asked), asked)

    async def test_but_what_follows_from_what_they_said_is_worked_out(self):
        for asked, wrote, said in (
                ("I'm pouring 12 plates at 25 milliliters each; how much agar?", "Use [= 12 * 25] milliliters.",
                 "Use 300 milliliters."),
                ("What if it's two liters per person per day instead?", "That's [= 2 * 3 * 90] liters.",
                 "That's 540 liters."),
                ("How much rice for 12 people?", "About [= 12 * 75] grams.", "About 900 grams."),
                ("How do I split 500 milliliters over four flasks?", "Put [= 500 / 4] milliliters in each.",
                 "Put 125 milliliters in each."),
                ("What's half of 250 milliliters?", "That's [= 250 / 2] milliliters.", "That's 125 milliliters."),
                ("I put 5 grams into 100 milliliters. How much for 250 milliliters?", "Use [= 5 * 250 / 100] grams.",
                 "Use 12.5 grams."),
                ("My rotor has a radius of 8.4 cm. What's 12,000 g in rpm?",
                 "About [= 1000 * (12000 / (11.18 * 8.4)) ** 0.5] rpm.", "About 11,300 rpm.")):   # (Puck's own by now: formulas.py)
            await self.puck(wrote)
            self.assertEqual(await self.typed(asked), said)
        await self.puck("You need [= 50 * 0.5] milligrams.")
        self.bench("Kanamycin plates: 50 mg/L")
        self.assertEqual(await self.typed("How much kanamycin for 500 milliliters of LB?"), "You need 25 milligrams.")


class ASumOfTheirOwnNumbers(_Puck):
    """What a tube weighs without its pellet needs nothing but the two numbers they gave. It was searched for, once an
    amount had to follow from another one by a strength."""

    @staticmethod
    def held(asked: str, wrote: str, *view: str, before: str = "") -> bool:
        values, written, allowed = [], [], quickparse.lab_quantities(asked) | quickparse.written_quantities(before)
        said = sums.work_out_in(wrote, values, written)
        for text in view:
            allowed |= quickparse.written_quantities(text) | quickparse.side_by_side(text)
        given = tiiny_brain.Given(asked, [asked, before, *view], set(), before, allowed)
        return bool(given.unvouched(values, written, said))

    LB, STOCK = "How much kanamycin for 500 milliliters of LB?", "How much kanamycin stock do I add to 500 milliliters?"
    PELLET = "My tube weighs 1.02 grams empty and 1.37 grams with the pellet. How heavy is the pellet?"
    LEFT = "I have 2 liters of LB and need 6 flasks of 300 milliliters. How much is left?"

    async def test_it_is_said_without_a_search(self):
        await self.puck("The pellet weighs [= 1.37 - 1.02] grams.")
        self.assertEqual(await self.typed(self.PELLET), "The pellet weighs 0.35 grams.")
        self.assertEqual(self.web.sent, [])

    def test_a_difference_what_is_left_a_mean_and_a_share(self):
        for asked, wrote in (
                (self.PELLET, "It weighs [= (1.37 - 1.02) * 1000] milligrams."),
                (self.PELLET, "It weighs [= 1370 - 1020] milligrams."),
                (self.PELLET, "It weighs [= 1.37 - 1.02] grams, that is [= 0.35 * 1000] milligrams."),
                (self.LEFT, "[= 2000 - 6 * 300] milliliters are left."),
                (self.LEFT, "[= 2 * 1000 - 6 * 300] milliliters are left."),
                (self.LEFT, "[= 2 - 6 * 0.3] liters are left."),
                ("I had 100 milliliters and took out 35 and 40 milliliters. How much is left?",
                 "[= 100 - 35 - 40] milliliters are left."),
                ("I had a liter and used 950 milliliters. What's left?", "[= 1000 - 950] milliliters."),
                ("I need two tubes of 1.5 milliliters out of 4. What's left?", "[= 4 - 2 * 1.5] milliliter."),
                ("I had 100 milliliters, used 40 and split the rest over 7 tubes.", "[= (100 - 40) / 7] milliliters."),
                ("What's the difference between 340 and 295 milligrams?", "[= 340 - 295] milligrams."),
                ("Three samples of 12, 15 and 18 milligrams, the average?", "[= (12 + 15 + 18) / 3] milligrams."),
                ("If 250 milliliters take 10 of buffer, how much do 100 take?", "[= 10 * 100 / 250] milliliters."),
                ("What's half of 250 milliliters?", "[= 250 * 0.5] milliliters."),
                ("Split 600 milliliters over a dozen tubes.", "[= 600 / 12] milliliters each."),
                ("We use 250 grams a week, how much is that a day?", "[= 250 / 7] grams."),
                ("If I split 5 milliliters over 5 tubes, how much is in each?", "[= 5 / 5] milliliter."),
                ("The density is 0.79. What do 50 milliliters weigh?", "[= 50 * 0.79] grams."),
                ("Kanamycin at 50, how much for 500 milliliters?", "[= 50 * 0.5] milligrams.")):
            self.assertFalse(self.held(asked, wrote), (asked, wrote))
        self.assertFalse(self.held("Empty it was 1.02 grams. How much is in it?", "[= 1.37 - 1.02] grams.",
                                   before="My full tube weighs 1.37 grams."))

    BENCH = "We use 10 parts of dye to 50 of sample. Tubes are 50 ml. Plates take 25 ml."
    KAN, AGAR = "I have 25 milligrams of kanamycin, is that enough for 40 milliliters?", "I have 2 grams of agar and 500 milliliters of medium, how much do I need?"

    def test_a_mass_and_a_volume_of_theirs_come_to_neither_without_a_strength(self):
        """Any 50 would do for 50 milligrams per liter out of the model's memory: one in the file about their bench stands in front of every question (2027-01-01)."""
        for asked, wrote, *view in (
                (self.KAN, "You'll have [= 25 - 40 * 0.05] milligrams left.", self.BENCH), (self.KAN, "You need [= 40 * 0.05] milligrams.", "I put 50 leaves on a plate."),
                (self.KAN, "You need [= 40 * 0.025] milligrams."), (self.AGAR, "You need [= 500 * 0.015] grams.", "I poured 15 plates."), (self.AGAR, "You need [= 500 * 8 / 1000] grams.", "8 of them died.")):
            self.assertTrue(self.held(asked, wrote, *view), (asked, wrote, *view))

    def test_and_with_one_they_do(self):
        for asked, wrote, *view in (
                (self.KAN, "You'll have [= 25 - 40 * 50 / 1000] milligrams left.", "Kanamycin: 50 mg/L"), (self.KAN + " We use it at 50.", "You'll have [= 25 - 40 * 0.05] milligrams left."),
                (self.KAN + " It's 50 milligrams per liter.", "You need [= 40 * 0.05] milligrams."), (self.AGAR, "You need [= 500 * 0.015] grams.", "Agar at 1.5 percent"), (self.AGAR, "You need [= 500 * 8 / 1000] grams.", "Agar: 8 g/L"),
                ("I have 25 milligrams in 40 milliliters and take out 10 milliliters, how much is that?", "[= 25 * 10 / 40] milligrams."), ("I have 12 grams of agar and 2 liters, how much is in each plate?", "[= 12 * 25 / 2000] grams.", self.BENCH),
                ("Is 5 grams of agarose enough for 300 milliliters at 1.5 percent?", "[= 5 - 300 * 1.5 / 100] grams."), ("I need 300 mL at 20 g/L and I have 5 grams.", "You are [= 300 * 20 / 1000 - 5] grams short."),
                ("10 mg of DNA in 5 mL, how much is in 3 tubes of 200 microliters?", "[= 10 / 5000 * 200 * 3] milligrams."), ("I have 3 grams in 1.2 liters and lose 10 percent of it, how much is left?", "[= 3 * 0.9] grams."),
                ("The density is 0.79. I have 50 milliliters and need 30 grams.", "You have [= 50 * 0.79] grams.")):
            self.assertFalse(self.held(asked, wrote, *view), (asked, wrote, *view))

    def test_but_a_strength_from_memory_is_held_also_when_they_gave_the_same_number(self):
        """The 100 of 100 milliliters isn't 100 milligrams per liter, and 500 / 1000 is that volume in liters."""
        for asked, wrote, *view in (
                ("How much ampicillin for 100 ml of LB?", "You need [= 100 * 0.1] milligrams."),
                ("How much kanamycin for two 50 ml cultures?", "You need [= 2 * 50 * 0.05] milligrams."),
                (self.LB, "You need [= 50 * 0.5] milligrams.", "I put 50 begonia leaves on a plate."),
                (self.STOCK, "Add [= 500 / 1000] milliliters."),
                (self.STOCK, "Add [= 500 / 1000] milliliters.", "I made 1000 milliliters of LB at 1000 psi."),
                (self.STOCK, "Add [= 500 / 1000] milliliters.", "Kanamycin is used at 50 ug/ml."),
                ("How much kanamycin stock for 1000 milliliters?", "Add [= 1000 / 1000] milliliter."),
                ("How much kanamycin stock for 2 liters?", "Add [= 2 * 1000 / 1000] milliliters."),
                ("How much kanamycin stock for 3 flasks of 500 milliliters?", "Add [= 3 * 0.5] milliliters."),
                ("How much ampicillin stock for 500 milliliters and for 1 liter?", "Add [= 500 / 1000] milliliters."),
                ("How much glycerol for 10 milliliters of culture?", "Add [= 10 * 0.1] milliliter."),
                ("How much glycerol for the 100 milliliters I freeze this week?", "Add [= 100 * 0.3] milliliters."),
                ("How much agar for 3 flasks of 500 milliliters?", "Add [= 3 * 0.5] grams."),
                ("How much protein is in 200 grams of chicken?", "About [= 200 * 0.31] grams.")):
            self.assertTrue(self.held(asked, wrote, *view), (asked, wrote, *view))

    WATER = "How much water is in 500 milliliters of 70 percent ethanol?"

    def test_a_percentage_more_or_less_is_said_as_the_model_folds_it_into_a_factor(self):
        for asked, wrote in (
                ("I need 24 wells of 20 microliters plus 10 percent extra.", "[= 24 * 20 * 1.1] microliters."),
                ("I want 3 tubes of 1.5 milliliters and ten percent to spare.", "[= 3 * 1.5 * 1.1] milliliters."),
                ("My 500 milliliter bottle lost 8 percent. What's left?", "[= 500 * 0.92] milliliters."),
                ("My 500 milliliter bottle lost 8 percent. What's left?", "[= 500 - 40] milliliters."),
                ("I have 2 liters, lost 8 percent and took out 300 milliliters.", "[= 2000 * 0.92 - 300] milliliters."),
                ("Take 5 percent off 40 milliliters.", "[= 40 * 0.95] milliliters."),
                ("How much agarose for 60 milliliters at 1.5 percent, with 10 percent extra?",
                 "[= 60 * 1.5 / 100 * 1.1] grams."),
                (self.WATER, "[= 500 * 0.3] milliliters."),
                ("70 percent ethanol, 500 mL: how much water?", "[= 500 * 0.3] milliliters.")):
            self.assertFalse(self.held(asked, wrote), (asked, wrote))
        self.assertFalse(self.held("And with 10 percent extra?", "[= 24 * 20 * 1.1] microliters.",
                                   before="How much is 24 wells of 20 microliters?"))

    def test_but_not_where_it_is_what_they_want_to_reach_or_a_strength_from_memory(self):
        """To get from 500 mL of ethanol to 70 percent takes 214 mL of water, not 500 * 0.3."""
        for asked, wrote, *view in (
                ("How much water do I add to 500 milliliters of ethanol to get 70 percent?",
                 "[= 500 * 0.3] milliliters."),
                ("I have 500 milliliters of ethanol. How much water for 70 percent?", "[= 500 * 0.3] milliliters."),
                ("How much water do I add to 10 milliliters of 95 percent ethanol to get 70 percent?",
                 "[= 10 * 0.3] milliliters."),
                ("How much DMSO do I add to 10 mL?", "[= 10 * 0.05] milliliters.", "Wipe it with 95 percent ethanol."),
                ("How much kanamycin stock for 500 mL plus 10 percent extra?", "[= 500 * 1.1 / 1000] milliliters."),
                ("How much ampicillin for 500 milliliters, and 10 percent extra?", "[= 100 * 0.5 * 1.1] milligrams."),
                ("How much kanamycin for 500 mL of 50 percent LB?", "[= 50 * 0.5] milligrams."),
                ("How much agar for 500 milliliters of 50 percent MS?", "[= 500 * 1.5 / 100] grams."),
                ("How much tetracycline for 300 mL?", "[= 10 * 0.3] milligrams.", "I spilled 10 percent of it.")):
            self.assertTrue(self.held(asked, wrote, *view), (asked, wrote, *view))

    def test_and_a_share_or_a_strength_in_view_is_enough(self):
        for wrote, text in (("Add [= 500 / 1000] milliliters.", "Add 1 ml of the stock per liter of medium."),
                            ("Add [= 500 / 1000] milliliters.", "Dilute the stock 1:1,000 before use."),
                            ("Add [= 500 / 1000] milliliters.", "Our antibiotic stocks are 1000x."),
                            ("Add [= 500 / 1000] milliliters.", "Add 1 ml of stock to 1000 ml of medium."),
                            ("Add [= 500 / 100] milliliters.", "Use 10 \u00b5l per ml."),
                            ("Add [= 500 * 50 / 50000] milliliters.",
                             "Antibiotic | Stock (mg/mL) | Working (\u00b5g/mL)\nKanamycin | 50 | 50"),
                            ("Add [= 500 * 0.15] milliliters.", "Freeze them in 15 % (v/v) glycerol.")):
            self.assertFalse(self.held(self.STOCK, wrote, text), (wrote, text))
        self.assertFalse(self.held(self.LB, "You need [= 50 * 0.5] milligrams.", "Kanamycin is used at 50 ug/ml."))


class WordsItChoseItself(_Puck):
    """It searched for "rifampicin 50 ug/mL working concentration", no page gave a strength, and "50 micrograms per
    milliliter, according to protocols.io" passed: its own search words stood with the pages."""

    PAGES = [("https://www.protocols.io/agro", "Agrobacterium selection",
              "Strain GV3101 is resistant to rifampicin. Grow it at 28 degrees Celsius for two days.")]
    SEARCHES = "SEARCH: rifampicin 50 ug/mL working concentration Agrobacterium"

    async def test_a_number_in_them_is_no_source(self):
        for wrote in ("Use 50 micrograms per milliliter of rifampicin, according to protocols.io.",
                      "For 500 mL you need [= 50 * 0.5] milligrams, according to protocols.io."):
            await self.puck(self.SEARCHES, wrote, pages=self.PAGES)
            said = await self.spoken("How much rifampicin for 500 mL of Agrobacterium culture?")
            self.assertEqual(said, f"Searching online. {tiiny_brain.NOT_SURE}")

    async def test_but_a_number_of_their_own_still_is(self):
        answer = "Yes, 50 micrograms per milliliter is usual."
        await self.puck(self.SEARCHES, answer, pages=self.PAGES)
        said = await self.spoken("Is 50 micrograms per milliliter of rifampicin right for GV3101?")
        self.assertIn(answer, said)


# ---- what is remembered for good ------------------------------------------------------------------------------------

class AFactWithAnotherThingsNumber(unittest.TestCase):
    """By day "the short column ran at 1500 psi" is held back when the note has 1500 for the long one. At night it was
    learned, and from then on told to them as theirs."""

    NOTE = [{"heard": "Ran lysate with the short column at 1100 psi. With the long column it was 1500 psi.", "note": True,
             "at": "2026-12-20", "said": []}]

    def test_it_is_not_learned_by_either_of_the_nights_jobs(self):
        for fact, kept in (("Runs lysate with the short column at 1500 psi.", False),
                           ("Runs lysate with the short column at 1100 psi.", True),
                           ("Used the long column at 1500 psi.", True)):
            self.assertEqual(not memory.why_not(fact, [1], self.NOTE), kept, fact)
            self.assertEqual(not bigread.why_not(fact, [1], [], self.NOTE, {}), kept, fact)

    def test_but_a_tersely_written_note_still_is(self):
        for note, fact in (("Short column, 1100 psi, lysate on ice",
                            "Runs lysate with the short column at 1100 psi."),
                           ("spec 25 mg/L, kan 50 mg/L", "Uses spec at 25 mg/L.")):
            self.assertEqual(memory.why_not(fact, [1], [{"heard": note, "said": []}]), "", fact)


class WhatTheyAskedToBeRemembered(_Puck):
    """Told to remember what it had learned by itself, Puck said "I know that already." and a night later the fact was
    gone: one about watering stood in its place, as any newer line let any name or number go."""

    FACT = "Selects the LucZ3 begonias on 25 mg/L spectinomycin."
    DAY = date(2026, 12, 14)

    def night(self, *facts) -> list[str]:
        """The big read of the next day; the box proposes (fact, words of the lines it is from, what it replaces)."""
        lines = bigread.everything(self.DAY + timedelta(days=1))
        proposed = [{"fact": fact, "replaces": replaces, "lines": [
            i for i, e in enumerate(lines, 1) if words in e["heard"]]} for fact, words, replaces in facts]
        with mock.patch.object(memory, "box", return_value={"facts": proposed}):
            bigread.read(types.SimpleNamespace(), self.DAY + timedelta(days=1))
        return [f.text for f in memory.read()]

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.day("Order more agar.", "2026-12-12")
        self.day("Watered the begonias in the greenhouse.\n\nThe LucZ3 begonias go on 50 mg/L spectinomycin now.\n\n"
                 "The LucZ3 begonias go on 25 mg/L kanamycin now.", "2026-12-14")
        memory.add(self.FACT, date(2026, 12, 10), ["we select the LucZ3 begonias on 25 mg/L spectinomycin"])

    async def test_is_never_replaced_by_a_night_though_puck_knew_it_already(self):
        await self.puck()
        said = await self.spoken("Remember that we select the LucZ3 begonias on 25 mg/L spectinomycin")
        self.assertEqual(said, "I know that already.")
        self.assertEqual(self.night(("Selects the LucZ3 begonias on 50 mg/L spectinomycin.", "on 50", [1])), [self.FACT])

    async def test_and_what_puck_learned_does_not_give_way_to_another_subject(self):
        self.assertEqual(self.night(("Waters the begonias in the greenhouse.", "Watered", [1])), [self.FACT])
        with mock.patch.object(memory, "_ask_the_box", return_value=[   # nor to the learning of a single day
                {"fact": "Watered the begonias in the greenhouse.", "lines": [1], "updates": 1}]):
            record.RECORD_DIR.mkdir(exist_ok=True)
            record.path(self.DAY).write_text(json.dumps({"at": "2026-12-14T10:00:00", "did": "model", "said": ["Okay."],
                                                         "heard": "I watered the begonias in the greenhouse"}) + "\n")
            memory.learn(self.DAY, types.SimpleNamespace())
        self.assertEqual([f.text for f in memory.read()], [self.FACT, "Watered the begonias in the greenhouse."])

    async def test_but_a_new_number_or_name_still_takes_the_place_of_the_old_one(self):
        for fact, words in (("Selects the LucZ3 begonias on 50 mg/L spectinomycin.", "on 50"),
                            ("Selects the LucZ3 begonias on 25 mg/L kanamycin.", "kanamycin")):
            self.assertEqual(self.night((fact, words, [1])), [fact])
            memory.file().unlink()
            memory.add(self.FACT, date(2026, 12, 10), ["we select the LucZ3 begonias on 25 mg/L spectinomycin"])
        self.assertEqual(memory.lost("Puts begonia explants on TDZ.", "Puts begonia explants on BAP."), [])
        self.assertEqual(memory.lost("Moved from TDZ to BAP.", "Moved to BAP."), ["TDZ"])


class AFactThatBeginsWithOneLetter(_Puck):
    """"Remember that I select ..." was written down as "Iselect ...", and "a 10 mM stock" as "A10 mM stock"."""

    async def test_is_written_down_as_it_was_said(self):
        await self.puck()
        for said, kept in (("Remember that I select them on spectinomycin", "I select them on spectinomycin"),
                           ("Remember that a 10 mM TDZ stock is in the red freezer",
                            "A 10 mM TDZ stock is in the red freezer"),
                           ("Remember that my tobacco is in tray 4", "My tobacco is in tray 4")):
            await self.spoken(said)
            self.assertEqual(memory.read()[-1].text, kept)

    async def test_and_one_they_had_forgotten_in_the_old_spelling_stays_forgotten(self):
        memory.STATE_DIR.mkdir()
        key = mock.patch.object(forget, "SECRET_FILE", memory.STATE_DIR / "forget.key")
        key.start()
        self.addCleanup(key.stop)
        for gone in ({"text": "Iselect the begonias on spectinomycin"}, {"key": forget._h(
                forget._secret(), forget._norm("Iselect the begonias on spectinomycin"))}):
            memory._save({"learned": [], "forgotten": [{"on": "2026-12-20", **gone}], "look_back": True, "cleared": []})
            self.assertTrue(memory.said_to_forget("I select the begonias on spectinomycin"), gone)
            self.assertFalse(memory.said_to_forget("I water the begonias on Mondays"), gone)


class NoIsNotAlwaysACorrection(_Puck):
    """Within three minutes of an answer anything with a "No," in front was kept for good as "Put Puck right: ...", also
    what was said to somebody else, and without a word about it."""

    Begonias = ("How do I root begonia cuttings?", "Begonia cuttings root best in damp sand.")
    ANNEAL = ("What temperature should I anneal at?", "Anneal at 60 degrees with the begonia primers.")

    def test_only_what_says_what_is_right_about_the_answer_is_one(self):
        for (asked, answer), said, one in (
                (self.Begonias, "No, not you, I was talking to Rivera about his thesis", False),
                (self.Begonias, "No, he isn't coming in tomorrow", False),
                (self.Begonias, "Actually I think I'll go home now", False),
                (self.Begonias, "No, Kim took the begonias home with her last night", False),
                (self.Begonias, "No, that's all for the begonias today", False),
                (self.ANNEAL, "No, I'm good for now.", False),
                (self.ANNEAL, "No, put it in the other fridge.", False),
                (self.ANNEAL, "No, tell me what the begonia primers are instead.", False),
                (self.ANNEAL, "No, you got that wrong.", False),
                (self.ANNEAL, "No, it's 55 degrees.", True),
                (self.ANNEAL, "No, the begonia primers are for 55.", True),
                (self.ANNEAL, "Actually it's fifty-five degrees for that one.", True),
                (self.ANNEAL, "No, use 55 degrees for those.", True),
                (self.Begonias, "No, I said orchids, not begonias.", True),
                (self.Begonias, "That's wrong, my cuttings are in perlite.", True),
                (("How much enzyme?", "Add 10 microliters."), "No, add 5 microliters, not 10.", True)):
            self.assertEqual(memory.says_what_is_right(said, asked, answer), one, said)

    async def correct(self, said: str) -> tuple[Session, list[str]]:
        await self.puck("Anneal at 60 degrees.", "All right, 55.")
        s = self.session()
        await self.spoken("What temperature should I anneal at?", s)
        return s, (await self.spoken(said, s)).split(". ")

    async def test_puck_says_that_it_keeps_one(self):
        _, said = await self.correct("No, it's 55 degrees for these primers.")
        self.assertEqual(said, ["I'll remember that", "All right, 55."])
        self.assertEqual([f.text for f in memory.read()], ["Put Puck right: No, it's 55 degrees for these primers."])
        _, said = await self.correct("No, I'm good for now.")
        self.assertEqual(said, ["All right, 55."])
        self.assertEqual(len(memory.read()), 1)

    async def test_and_keeps_none_while_they_may_still_be_talking(self):
        s, _ = await self.correct("Thanks.")
        self.ctx.stt = types.SimpleNamespace(transcribe=lambda audio, **_: "No, it's 55 degrees")
        s.start(s.reply_to_audio(np.zeros(16000, np.float32), endpoint_s=0.55))
        await asyncio.sleep(session_mod.COMMAND_SETTLE_S / 2)
        s.task.cancel()
        await asyncio.gather(s.task, return_exceptions=True)
        self.assertEqual(memory.read(), [])


class WhatTheNotesWereAskedInTheMorning(_Puck):
    """A search whose words hold one of the notes' was replaced by the last question to the notes, however old and
    whatever is asked now: "contamination AB1234" went out for a question about glycerol."""

    NOTE = "The AB1234 culture plates are contaminated again, with fuzzy grey growth."

    async def ask(self, *questions: str, words: str) -> list[str]:
        await self.puck("Your notes say they are contaminated.", *["Fine."] * (len(questions) - 2),
                        f"SEARCH: {words}", "It helps the DNA stick, according to a paper.", pages=[Q5])
        self.bench("We run Gerbera hybrida lysate.")
        self.day(self.NOTE)
        s = self.session()
        for q in questions:
            await self.spoken(q, s)
        return self.web.sent

    async def test_is_not_searched_for_when_something_else_is_asked(self):
        for between in ((), ("What's the capital of Japan?", "How long do plates take to dry?")):
            self.assertEqual(await self.ask("Search my notes for the contamination on AB1234", *between,
                                            "What does glycerol do in the loading dye?",
                                            words="glycerol loading dye Gerbera hybrida"), ["glycerol loading dye"])

    async def test_but_search_online_right_after_still_means_it(self):
        for between in ((), ("Thanks.",)):
            sent = await self.ask("Search my notes for the contamination on plates", *between, "Search online.",
                                  words="fuzzy grey growth AB1234")
            self.assertEqual(sent, ["contamination plates"])


class TalkIsNotLookedUp(_Puck):
    """Every "why is ..." and "explain ..." counted as a question about how something works, and was searched for
    online, word for word if the model gave no search words: "Why is Dave so upset with me today?"."""

    WORLD = ("Why do we add glycerol to the loading dye?", "Can you explain to me how glycerol works?",
             "Do you know why the plates turn brown?", "Why does the His tag bind nickel?",
             "Why are my explants turning brown?", "Why do the daughter cells stay together?",
             "Why does the PI stain only dead cells?", "Explain how CRISPR works")
    TALK = ("Why is Dave so upset with me today?", "Why did my editor reject my paper?", "Why do my eyes itch?",
            "Why did you say that?", "Can you explain what you just said?", "Why am I so hungry today?",
            "Do you know why she laughed?", "Why are the reviewers so slow?", "Can you tell me why my hands are cold?")

    def test_only_a_question_about_the_world_is_one_to_look_up(self):
        for text in self.WORLD:
            self.assertTrue(commands.asks_mechanism(text), text)
        for text in self.TALK:
            self.assertFalse(commands.asks_mechanism(text), text)

    async def test_nothing_of_it_goes_out(self):
        for text in self.TALK:
            await self.puck("I can't know that.", "I can't know that.", pages=[Q5])
            self.assertEqual(await self.typed(text), "I can't know that.")
            self.assertEqual(self.web.sent, [], text)

    async def test_nor_their_sentence_when_the_model_has_no_words_for_it(self):
        for nothing in ("NONE", "", "None."):
            await self.puck(nothing, "People run late for many reasons.", pages=[Q5])
            said = await self.typed("Why is Dave always late on Mondays?")
            self.assertEqual(said, "People run late for many reasons.")
            self.assertEqual(self.web.sent, [])

    async def test_but_how_something_works_is_still_looked_up(self):
        await self.puck("SEARCH: glycerol DNA loading dye", "It makes the DNA sink, according to NEB.", pages=[Q5])
        self.assertIn("It makes the DNA sink", await self.typed("Why do we add glycerol to the loading dye?"))
        self.assertEqual(self.web.sent, ["glycerol DNA loading dye"])


class ANameInAnotherSpelling(_Puck):
    """What stands only in the bench file stays home, but was known by its exact spelling: "orchids", "AB-1234" and
    "pXyLucZ3" went out of one that says orchid, AB1234 and pXy-LucZ3."""

    BENCH = "We transform orchid with AB1234 and the pXy-LucZ3 plasmid, and grow it at 2400 lux."

    async def sent(self, words: str, asked: str) -> str:
        await self.puck(f"SEARCH: {words}", "Use fresh tissue, according to NEB.", pages=[Q5])
        self.bench(self.BENCH)
        await self.typed(asked)
        return " ".join(self.web.sent)

    async def test_stays_home_too(self):
        for words, left in (("orchids regeneration AB-1234", "regeneration"),
                            ("regeneration AB 1234", "regeneration"), ("regeneration pXyLucZ3", "regeneration"),
                            ("regeneration LucZ3-GFP", "regeneration"), ("transforming plants 2400lux", "plants")):
            self.assertEqual(await self.sent(words, "What's the newest way to get more shoots?"), left, words)

    async def test_but_what_they_say_themselves_may_go_however_it_is_spelled(self):
        for asked, words in (("What's the latest news on orchids?", "orchid news"),
                             ("What's the latest price of AB 1234?", "AB1234 price"),
                             ("What's the latest price of a 2400 lux lamp?", "2400 lux lamps price"),
                             ("What's new in the transformation of begonias?", "transforming begonias")):
            self.assertEqual(await self.sent(words, asked), words)


class AFollowUpToTheirNotes(_Puck):
    """"Which line is that?", right after an answer out of the notes, is answered out of them too, but was kept as if
    Puck knew it by itself: the line's name went out with a search two questions later."""

    NOTE = "Plate four grew shoots. It is the Whitfield line with the LucZ3 construct."

    async def sent(self, follow_up: str, answer: str, words: str, restart: bool = False) -> list[str]:
        await self.puck("Your notes say plate four grew shoots.", answer, "Tokyo.", f"SEARCH: {words}",
                        "Thidiazuron helps, according to NEB.", pages=[Q5])
        self.day(self.NOTE)
        s = self.session()
        for q in ("Search my notes for plate four", follow_up, "What's the capital of Japan?"):
            await self.spoken(q, s)
        if restart:   # what of it is in the file (app.KEPT_MARKS)
            for m in s.conversation.messages:
                for key in [k for k in m if k not in ("role", "content", "query", "at")]:
                    m.pop(key) if key not in app.KEPT_MARKS else m.update({key: True})
        await self.spoken("What's the newest way to get more shoots?", s)
        return self.web.sent

    async def test_its_names_stay_home(self):
        for restart in (False, True):
            sent = await self.sent("Which line is that?", "It is the Whitfield line with the LucZ3 construct.",
                                   "LucZ3 Whitfield shoot regeneration rate", restart)
            self.assertEqual(sent, ["shoot regeneration rate"])

    async def test_but_a_general_question_in_between_takes_nothing_from_a_search(self):
        sent = await self.sent("What does thidiazuron do?", "It acts as a cytokinin and makes organogenesis start.",
                               "thidiazuron cytokinin organogenesis")
        self.assertEqual(sent, ["thidiazuron cytokinin organogenesis"])


class ANumberNobodyCouldCheck(_Puck):
    """"I couldn't check this, so don't trust it: use 50 micrograms per milliliter" was kept in the conversation when
    nothing had been searched for, and the next answer was worked out with it, without a word of warning."""

    ASKED, WROTE = "How much rifampicin for Agrobacterium?", "Use 50 micrograms per milliliter of rifampicin."
    WARNED = f"I couldn't check this, so don't trust it: {WROTE} Confirm it before you use it."
    NEXT = "You want 50 micrograms per milliliter, so add [= 50 * 200] micrograms."

    async def test_is_no_evidence_for_the_next_answer(self):
        for lookups, no_words in ((False, []), (True, ["I couldn't find any"])):
            await self.puck(self.WROTE, *no_words, self.NEXT, lookups=lookups)
            s = self.session()
            self.assertIn(self.WARNED, await self.spoken(self.ASKED, s))
            self.assertNotIn("50", s.conversation.messages[-1]["content"])
            self.assertNotIn("10,000", await self.spoken("How much do I add to 200 milliliters?", s))

    async def test_and_nothing_is_said_to_be_found_when_nothing_was_searched_for(self):
        for wrote, said in ((self.WROTE, self.WARNED),
                            ("According to Zhang et al., silver nitrate doubles it.", tiiny_brain.LOOK_UP_AGAIN)):
            await self.puck(wrote, "I couldn't find any")
            self.assertEqual(await self.spoken(self.ASKED), said)
            self.assertEqual(self.web.sent, [])


class WhatTheFilesAddIsOfTheRightThing(_Puck):
    """The half of an answer that comes from the files, a few seconds after the notebook's, wasn't checked for a reading
    put on the wrong thing: "Your files say the short column ran at 1500 psi", where 1500 was the long one's."""

    FILE = "Pressures by column. With the short column we ran 1100 psi. With the long column we ran 1500 psi."

    async def added(self, wrote: str) -> str:
        await self.puck("Your notes say you ran the lysate with the short column.", wrote,
                        vault=[{"text": self.FILE, "source": "pressures.md"}])
        self.day("Ran the begonia lysate with the short column tonight.")
        return await self.spoken("Search my notes for the short column pressure")

    async def test_the_other_column_s_pressure_is_not_said(self):
        self.assertNotIn("1500", await self.added("Your files say the short column ran at 1500 psi."))

    async def test_but_its_own_still_is(self):
        self.assertIn("Your files say the short column ran at 1100 psi.",
                      await self.added("Your files say the short column ran at 1100 psi."))


class AReadingOfTheOtherOneInItsUnitOrItsList(_Puck):
    """A number put on the wrong thing was only noticed in the unit of the note, and not at all in a list with commas:
    "spectinomycin was at 50 micrograms per milliliter", where 50 mg/L was the kanamycin's."""

    PLATES = "Selection plates: spectinomycin 25 mg/L, kanamycin 50 mg/L, cefotaxime 250 mg/L."
    BROTH = "LB: 10 g tryptone, 5 g yeast extract, 10 g NaCl, in 1 L water."
    ROOTS = "Rooting medium, half strength MS, 1 mg/L IBA, 7 g/L agar, 30 g/L sucrose, pH 5.8."

    def held_back(self, note: str, *sentences: str) -> list[str]:
        read = beside.Reading(note)
        return [s for s in sentences if read.moved(s)]

    def test_is_held_back(self):
        for note, *wrong in (
                ("Spectinomycin at 25 mg/L and kanamycin at 50 mg/L.", "Spectinomycin was at 50 micrograms per milliliter.",
                 "Kanamycin was at 0.025 grams per liter."),
                (self.PLATES, "Spectinomycin was at 50 milligrams per liter.", "Kanamycin was at 0.25 grams per liter.",
                 "The plates had 50 mg/L spectinomycin, 25 mg/L kanamycin."),
                (self.BROTH, "You used 10 grams of yeast extract.", "LB has 5 grams of tryptone."),
                (self.ROOTS, "The medium had 30 grams per liter of agar."),
                ("Spectinomycin is 25 mg in 500 mL and kanamycin is 25 mg in 250 mL.",
                 "Spectinomycin was at 100 micrograms per milliliter.")):
            self.assertEqual(self.held_back(note, *wrong), wrong)

    def test_but_what_the_note_says_is_said(self):
        for note, *right in (
                ("Spectinomycin at 25 mg/L and kanamycin at 50 mg/L.", "Spectinomycin was at 25 micrograms per milliliter.",
                 "Kanamycin was at 0.05 grams per liter."),
                (self.PLATES, "Your selection plates had kanamycin at 50 micrograms per milliliter.",
                 "You used spectinomycin at 25, kanamycin at 50 and cefotaxime at 250 milligrams per liter."),
                (self.BROTH, "You put 10 g of tryptone, 5 g of yeast extract, 10 g of NaCl in 1 liter of water."),
                (self.ROOTS, "Your rooting medium has 7 grams per liter of agar and 30 grams per liter of sucrose."),
                ("Ran lysate at 1100 psi, serum at 1300 psi.", "You ran the serum at 1300 psi."),
                # (which comma ends what isn't said here, so nothing is held against it)
                ("1100 psi, shortest column, 1500 psi, longest column.", "The shortest column ran at 1100 psi."),
                ("Spectinomycin 25 mg/L, shaken in 200 mL flasks.", "The spectinomycin was in 200 milliliter flasks.")):
            self.assertEqual(self.held_back(note, *right), [])

    def test_a_name_before_a_colon_has_the_reading_behind_it(self):
        """The most usual way to write one down. Each half stood alone, or with the next one's name: the right number
        was held back and the other one's was said."""
        both = "Kanamycin: 50 mg/L, spectinomycin: 25 mg/L"
        columns = "Begonia: 1100 psi, shortest column\nOnion: 600 psi, longest column"
        mixed = "Spectinomycin: 25 mg in 500 mL\nKanamycin: 25 mg in 250 mL"
        for note, *wrong in (
                (both, "Spectinomycin was at 50 milligrams per liter.",
                 "Kanamycin: 25 milligrams per liter, spectinomycin: 50 milligrams per liter."),
                (both.replace(", ", "\n"), "Spectinomycin was at 50 milligrams per liter."),
                (columns, "For the begonia you used 600 psi.", "The onion had the shortest column, at 1100 psi."),
                (mixed, "Spectinomycin was at 100 micrograms per milliliter."),
                ("BAP: 1 to 2 mg/L\nTDZ: 5 to 10 mg/L", "TDZ is at 2 milligrams per liter.")):
            self.assertEqual(self.held_back(note, *wrong), wrong)
        for note, *right in (
                (both, "Spectinomycin was at 25 milligrams per liter.",
                 "Kanamycin: 50 milligrams per liter, spectinomycin: 25 milligrams per liter."),
                (columns, "For the onion you used 600 psi, with the longest column."),
                (mixed, "Spectinomycin was at 50 micrograms per milliliter, so 25 milligrams in 500 milliliters."),
                ("Spectinomycin on the orchid plates, 50 mg/L.\nSpectinomycin plates: 25 mg/L.", "The plates have 25 mg/L.")):
            self.assertEqual(self.held_back(note, *right), [])

    def test_but_a_heading_says_nothing_about_one_number(self):
        for note, right in (
                ("MS medium: 30 g/L sucrose, 8 g/L agar, 1 mg/L BAP, 0.1 mg/L NAA, 25 mg/L spectinomycin.",
                 "The medium has 25 milligrams per liter of spectinomycin."),
                ("Rooting plates: 10 mg/L.\nSelection plates: spectinomycin 25 mg/L.",
                 "The selection plates have 25 milligrams per liter of spectinomycin."),
                ("Rooting plates: 10 mg/L.\nSelection plates:\nspectinomycin 25 mg/L",
                 "The selection plates have 25 milligrams per liter of spectinomycin.")):
            self.assertEqual(self.held_back(note, right), [])

    def test_and_a_strength_made_of_a_mass_in_a_volume_is_that_one_s_own(self):
        self.assertEqual(self.held_back("Spectinomycin is 25 mg in 500 mL and kanamycin is 25 mg in 250 mL.",
                                        "Spectinomycin was at 0.05 milligrams per milliliter.",
                                        "Spectinomycin was at 50 micrograms per milliliter."), [])

    def test_and_a_long_day_of_talking_is_read_in_no_time(self):
        for note in (" ".join(f"thing{i} {i + 1} mg/L," for i in range(3000)), ", " * 20000 + "5 mg/L", "1" * 40000,
                     "thing: 5 mg/L, " * 3000, ", thing" * 6000 + ": 5 mg/L", ":" * 40000, ": 1-1" * 9000, "a: " + "1 to 1  in " * 4000 + "!"):
            with quick.at_most(3):   # (it takes 1 s on a laptop that is saving its battery)
                self.held_back(note, "thing5 was 7 mg/L, thing6 8 mg/L, " * 5, "1" * 60 + " mg/L")

    async def test_nothing_of_it_is_spoken(self):
        await self.puck("Your notes say spectinomycin was at 50 micrograms per milliliter.")
        self.day(self.PLATES)
        self.assertNotIn("50", await self.spoken("Search my notes for spectinomycin"))


class APaperOrASourceThatIsNotThere(_Puck):
    """A study by people nobody has mentioned was held back only with a name of three letters or more that is in no word
    on the page, and neither with look-ups off nor when thinking hard: "Li et al. showed ...", "Ren et al."
    ("different"). And any name at all could be given as a page's source."""

    Begonias = Page("jic.ac.uk", "Begonia regeneration",
                 "Regenerating callus formed with 2,4-D. Different cultivars were compared. Li and Müller agreed.")

    async def said(self, wrote: str, pages=(), lookups=True, asked="Does silver nitrate help begonias?") -> str:
        await self.puck(*(["SEARCH: silver nitrate begonias"] if pages else []), wrote, "SEARCH: silver nitrate",
                        pages=pages, lookups=lookups)
        return await self.spoken(asked)

    async def test_nobody_s_study_is_cited(self):
        for wrote in ("Li et al. showed that it doubles the shoots.", "Wu and Xu reported that it doubles the shoots.",
                      "A study by Ma found that it doubles the shoots."):
            self.assertNotIn("doubles", await self.said(wrote))
            self.assertEqual(self.web.sent, ["silver nitrate"], wrote)   # looked up for real instead
        self.assertNotIn("Ren", await self.said("Ren et al. found that it isn't needed.", [self.Begonias]))
        self.assertEqual(await self.said("I searched online, and Zhang et al. showed that it doubles the shoots.",
                                         lookups=False), "I'd have to look that up, and my web lookups are off.")
        self.assertEqual(await self.said("Zhang et al. showed in 2015 that it doubles the shoots. So try it.",
                                         asked="Think hard about whether silver nitrate helps begonias"),
                         "Thinking hard. Give me a minute. So try it.")

    async def test_a_source_that_is_not_the_page_s_is_left_away_and_the_rest_is_said(self):
        for wrote, left in (("It forms with 2,4-D, according to Thermo Fisher.", "It forms with 2,4-D."),
                            ("According to Thermo Fisher's website, it forms with 2,4-D.", "It forms with 2,4-D."),
                            ("It forms, according to the Royal Society, with 2,4-D.", "It forms with 2,4-D.")):
            self.assertEqual(await self.said(wrote, [self.Begonias]), f"Searching online. {left}")
        self.assertEqual(await self.said("According to Thermo Fisher, it is worth a try.", lookups=False),
                         "it is worth a try.")

    async def test_but_who_is_there_is_named(self):
        for wrote in ("It forms with 2,4-D, according to the John Innes Centre.",
                      "It forms with 2,4-D, according to JIC.", "Li and Muller found that it forms with 2,4-D.",
                      "A study by Müller found that it forms."):
            self.assertEqual(await self.said(wrote, [self.Begonias]), f"Searching online. {wrote}")
        neb = tiiny_brain.Named("From neb.com: Q5\nFrom www.heart.org: CPR\nFrom link.springer.com: Shoots")
        for name in ("NEB", "New England Biolabs", "the American Heart Association", "Springer", "Monday's"):
            self.assertTrue(neb.source(name), name)
        for name in ("Thermo Fisher", "Sigma-Aldrich", "Nature"):
            self.assertFalse(neb.source(name), name)


class AStrengthInOtherWords(_Puck):
    """A strength out of the model's memory was noticed in some wordings only: "50 milligrams for every liter", "one
    and a half millimolar" and "0.5 millimoles per liter" were spoken as if they were known. And a wavelength in nm
    was taken for a strength in nM, and said to be unchecked."""

    def test_is_read_however_it_is_worded(self):
        for text, strength in (("Add 50 milligrams of kanamycin for every liter of LB.", (50, "mg/L")),
                               ("Add 50 milligrams of kanamycin to each liter of LB.", (50, "mg/L")),
                               ("Use fifty milligrams of kanamycin per liter.", (50, "mg/L")),
                               ("50 milligrams a liter", (50, "mg/L")), ("a milligram per liter", (1, "mg/L")),
                               ("For each liter of LB, add 50 milligrams of kanamycin.", (50, "mg/L")),
                               ("In one liter of LB, add 50 milligrams of kanamycin.", (0.05, "mg/mL")),
                               ("To 500 milliliters of LB, add 25 milligrams.", (0.05, "mg/mL")),
                               ("Add 25 milligrams of kanamycin for 500 milliliters.", (0.05, "mg/mL")),
                               ("Use one and a half millimolar.", (1.5, "mM")), ("Use 1½ mM.", (1.5, "mM")),
                               ("three quarters of a millimolar", (0.75, "mM")), ("0.5 mmol/L IPTG", (0.5, "mM")),
                               ("0.5 millimoles of IPTG per liter", (0.5, "mM")), ("5 nmol/mL", (5, "uM"))):
            self.assertIn(strength, quickparse.lab_quantities(text), text)

    async def test_and_is_looked_up_or_comes_with_its_warning(self):
        for wrote in ("Add 50 milligrams of kanamycin for every liter of LB.", "Use one and a half millimolar of it.",
                      "Use 0.5 millimoles per liter of it.", "In one liter of LB, add 50 milligrams of it."):
            await self.puck(wrote, "SEARCH: working concentration")
            said = await self.typed("What goes into my LB plates?")
            self.assertEqual(self.web.sent, ["working concentration"], wrote)
            self.assertIn(f"don't trust it: {wrote}", said)

    async def test_but_what_is_given_is_said_in_any_words(self):
        page = Page("neb.com", "Kanamycin", "Use kanamycin at 50 µg/mL and agar at 15 g/L.")
        for wrote in ("Use 50 milligrams for every liter, according to NEB.",
                      "Add 25 milligrams of kanamycin to 500 milliliters, according to NEB.",
                      "Use 7.5 grams of agar for 500 milliliters, according to NEB."):
            await self.puck(wrote, pages=[page])
            self.assertEqual(await self.typed("Look up what goes into LB plates"), f"Searching online. {wrote}")
        await self.puck("Use 100 milligrams for one liter, according to NEB.", pages=[page])
        self.assertNotIn("100", await self.typed("Look up what goes into LB plates"))

    async def test_and_a_size_is_no_strength(self):
        for wrote in ("Read it at 260 nm.", "Cut them into 5 mm squares.", "Push it through a 0.45 µm filter."):
            await self.puck(wrote)
            self.assertEqual(await self.typed("How do I do that?"), wrote)
        await self.puck("Use 150 mM.", "SEARCH: TBS")
        self.assertIn("don't trust it", await self.typed("How salty is TBS?"))

    def test_and_nothing_else_becomes_one(self):
        for text, read in (("Bring it to 1 liter.", {(1, "L")}), ("0.2 moles of it", {(0.2, "mol")}),
                           ("In a 250 mL flask, add 5 g of agar.", {(5, "g"), (250, "mL")}),
                           ("Add 2 g a day.", {(2, "g")}), ("It is 1/2 MS with 30 g/L sucrose.", {(30, "g/L")}),
                           ("Spin 2 mL at 500 g for 10 minutes.", {(2, "mL"), (500, "g")})):
            self.assertEqual(quickparse.lab_quantities(text), read, text)


class APuckInALabQuestion(_Puck):
    """"What concentration of cellulase do you use to release protoplasts?" and "How much power should I use to sonicate
    chromatin?" were taken for questions about Puck, because of "release" and "how much power": not searched for, and
    answered out of the model's memory."""

    PAGE = Page("protocols.io", "Protoplast isolation from begonia leaves",
                "Incubate leaf strips in 1.5 percent cellulase and 0.4 percent macerozyme for 16 hours in the dark.")

    async def test_is_looked_up_like_any_other(self):
        for asked in ("What concentration of cellulase do you use to release protoplasts?",
                      "How much power should I use to sonicate chromatin?", "How do you patch clamp a guard cell?"):
            await self.puck("SEARCH: protoplast release", "Use 1.5 percent cellulase, according to protocols.io.",
                            pages=[self.PAGE])
            self.assertIn("according to protocols.io", await self.typed(asked))
            self.assertEqual(self.web.sent, ["protoplast release"], asked)

    def test_whatever_word_of_puck_s_is_in_it(self):
        for text in ("How do you build a plasmid from four fragments?", "When do you release the pressure?",
                     "How many watts do you run a gel at?", "How much power do you need to sonicate chromatin?",
                     "How much RAM do I need to run AlphaFold?", "How do you build your own gel box?",
                     "Can you give me an update on the outbreak?", "Do you know the latest release of SnapGene?"):
            self.assertFalse(commands.about_puck_itself(text), text)

    def test_but_puck_s_own_are_still_puck_s(self):
        for text in ("How much power do you use?", "How much power do you use at night?", "How many watts do you draw?",
                     "How much memory do you have?", "How many microphones do you have?", "How much storage is left?",
                     "What does your latest patch fix?", "Did you get a new release?", "Is your latest build stable?",
                     "What did you get in the last update?", "Is there a patch for your firmware?",
                     "What did you change in your last build?", "Did the last update change your voice?"):
            self.assertTrue(commands.about_puck_itself(text), text)


class ThatPaper(_Puck):
    """"Send me that paper", right after Puck had looked something up and named the paper it was in, ended in "Sorry,
    something went wrong on my end."."""

    TITLE = "Shoot regeneration in Gerbera hybrida from leaf explants"
    PAGES = [Page("gardeningknowhow.com", "How to grow begonias from cuttings | Gardening Know How",
                  "Cut the stem below a node in late spring."),
             Page("pubmed.ncbi.nlm.nih.gov", f"{TITLE} - PubMed",
                  "Regenerating callus formed on medium with 2,4-D, reported by Moreau and colleagues in 1999.")]

    async def asked_for(self, *said) -> list[str]:
        """What is asked of the catalogues when they say all this."""
        asked = []

        async def find(what):
            asked.append(what)
            return [papers.Paper(self.TITLE, ["S. Moreau"], 1999, doi="10.1000/gerbera")]
        self.ctx.papers = types.SimpleNamespace(find=find, fetch=self.nothing, note=lambda *a, **k: None)
        self.answers = [await self.spoken(text) for text in said]
        return asked

    @staticmethod
    async def nothing(*_):
        return None

    async def test_is_the_one_the_answer_came_from(self):
        await self.puck("Leaf explants formed regenerating callus on medium with 2,4-D, according to PubMed.",
                        pages=self.PAGES)
        self.assertEqual(await self.asked_for("Look up shoot regeneration in begonias", "Send me that paper"),
                         [self.TITLE])
        self.assertIn("Moreau, 1999", self.answers[-1])

    async def test_also_one_question_later(self):
        await self.puck("Leaf explants formed regenerating callus, according to PubMed.", "Glad to help.",
                        pages=self.PAGES)
        self.assertEqual(await self.asked_for("Look up shoot regeneration in begonias", "That is good news for us",
                                              "Send me that paper"), [self.TITLE])

    async def test_but_never_a_page_of_their_own(self):
        await self.puck("You potted them.")
        self.day("Potted the Whitfield begonias, for the paper with Rivera.")
        asked = await self.asked_for("What do my notes say about the Whitfield begonias?", "Send me that paper")
        self.assertEqual(asked, [])
        self.assertIn("Which paper?", self.answers[-1])


class APaperAskedForByName(_Puck):
    """"Get me the Mullis 1987 paper" brought the newest free paper of the search, a guideline on falls in hospitals:
    only the words of the title counted. The thale cress paper was one about paintings, "the paper you found yesterday"
    was a search for "you found yesterday", and "say another one to hear it" led nowhere."""

    FREE = {"pdf_url": "https://example.org/x.pdf", "open_access": True}
    MULLIS = [papers.Paper("Guidelines for a hospital fall prevention program", ["Anna Mullis"], 2021,
                            doi="10.1/fall", **FREE),
               papers.Paper("Primer-directed enzymatic amplification of DNA in many cycles",
                            ["R. K. Saiki", "D. H. Gelfand", "K. B. Mullis"], 1987, doi="10.1000/saiki"),
               papers.Paper("Specific synthesis of DNA in vitro via a polymerase-catalyzed chain reaction",
                            ["Kary B. Mullis", "Randall K. Saiki"], 1987, doi="10.1000/mullis")]

    def finder(self, openalex=(), europe_pmc=()):
        """A paper finder whose catalogues have these. What each was asked for is in `asked`."""
        self.ctx.papers = finder = papers.Papers(self.root / "papers")
        self.asked = []

        def catalogue(name, has):
            async def search(query):
                self.asked.append((name, query))
                return [dataclasses.replace(p) for p in has]
            return search
        finder._openalex, finder._europe_pmc = catalogue("OpenAlex", openalex), catalogue("Europe PMC", europe_pmc)

        async def fetch(_):
            return None
        finder.fetch = fetch

    def test_is_the_one_of_that_author_and_year(self):
        order = [p.doi for p in papers.merge(list(self.MULLIS), "mullis 1987")]
        self.assertEqual(order, ["10.1000/mullis", "10.1000/saiki", "10.1/fall"])
        for asked, who in (("the Li 2011 paper", "Q. Li"), ("Müller 2011", "A. Muller"), ("Muller 2011", "Müller")):
            right = papers.Paper("Begonia callus", [who], 2011)
            other = papers.Paper("Begonia petals", ["B. Moss"], 2011, **self.FREE)
            self.assertIs(papers.merge([other, right], asked)[0], right, asked)

    def test_or_of_that_plant_by_either_of_its_names(self):
        right = papers.Paper("Agrobacterium-mediated genetic transformation of Arabidopsis thaliana", ["A. Yu"], 2011)
        other = papers.Paper("Thale, conflict and the cress in Renaissance painting", ["B. Moss"], 2019, **self.FREE)
        for asked in ("thale cress transformation", "Arabidopsis thaliana transformation"):
            self.assertIs(papers.merge([other, right], asked)[0], right, asked)

    def test_where_none_is_close_the_catalogue_s_first_is_first(self):
        first = papers.Paper("Genetic transformation of Gerbera hybrida", ["A. Yu"], 2011)
        newer = papers.Paper("Begonia oil production", ["B. Moss"], 2024, **self.FREE)
        for asked in ("transgenic garden plants", "begonia transformation"):
            self.assertIs(papers.merge([first, newer], asked)[0], first, asked)

    async def test_is_asked_of_the_second_catalogue_when_the_first_has_another(self):
        await self.puck()
        self.finder(openalex=self.MULLIS[:1], europe_pmc=self.MULLIS[1:])
        said = await self.spoken("Get me the 1987 paper by Mullis")
        self.assertEqual([name for name, _ in self.asked], ["OpenAlex", "Europe PMC"])
        self.assertIn("Mullis et al., 1987: Specific synthesis of DNA", said)

    async def test_and_said_to_be_only_the_closest_when_it_is_not_the_one(self):
        await self.puck()
        self.finder(openalex=self.MULLIS[:1])
        said = await self.spoken("Get me the Mullis 1987 paper")
        self.assertIn("The closest I found is Mullis, 2021: Guidelines for a hospital fall", said)

    async def test_another_one_is_the_next(self):
        await self.puck("The model's answer.")
        self.finder(openalex=self.MULLIS)
        said = await self.spoken("Get me the Mullis 1987 paper")
        self.assertIn("I found 2 others too; say another one to hear it.", said)
        said = await self.spoken("Another one")
        self.assertIn("Saiki et al., 1987", said)
        self.assertIn("I found 1 other too", said)
        self.assertEqual(len(self.asked), 2, "each catalogue once")
        await self.spoken("What time is it?")
        self.assertEqual(await self.spoken("Another one"), "The model's answer.", "not after something else")

    async def test_one_they_have_had_is_no_search_for_you_found_yesterday(self):
        await self.puck("Begonias root in spring, according to PubMed.", pages=ThatPaper.PAGES)
        self.finder(openalex=self.MULLIS)
        await self.spoken("Look up begonias")
        for text in ("Send me the paper you found yesterday", "Get me the paper from last week"):
            said = await self.spoken(text)
            self.assertIn("Which paper?", said)
            self.assertIn("reading list", said)
        self.assertEqual(self.asked, [])
        await self.spoken("Send me the paper you sent me last week about electroporation")
        self.assertEqual(self.asked[0], ("OpenAlex", "electroporation"))

    async def test_an_author_s_family_name_is_said_from_either_catalogue(self):
        await self.puck()
        finder = papers.Papers(self.root / "papers")

        async def answer(_):
            return {"resultList": {"result": [{"title": "Electroporation", "pubYear": "1987", "authorList": {
                "author": [{"fullName": "Mullis KB"}, {"fullName": "Saiki RK"}]}}]}}
        finder._json = answer
        self.assertEqual((await finder._europe_pmc("x"))[0].cite(), "Mullis et al., 1987")


class ANumberOfTheirOwn(_Puck):
    """"What psi did I run the lysate at?" was answered "You used 1500 psi.", a guess of the model's, with 1100 psi in
    today's notes and in lab.md: the notes were read for some wordings of that question only, and a pressure, a mass or
    a volume from memory is let through where nobody has said a number."""

    BENCH = ("# The bench\n- Short column at 1100 psi for begonia lysate.\n- Gel dryer at 20 inches of mercury.\n"
             "- 60 micrograms of protein for each lane.\n")

    async def test_is_looked_for_in_their_notebook_however_they_ask(self):
        for asked in ("What psi did I run the lysate at?", "What pressure did I note down for the short column?",
                      "How hard did we push the lysate?"):
            await self.puck("You used 1100 psi, your notes say.")
            self.day("## 10:14\nRan the lysate with the short column at 1100 psi.\n")
            said = await self.typed(asked)
            self.assertEqual(said.removeprefix(tiiny_brain.LOOKING_HERE["history"] + " "), "You used 1100 psi, your notes say.")
            self.assertIn("Ran the lysate with the short column", str(self.box.shown[-1]), asked)
            await self.puck("You used 1500 psi.")
            self.assertNotIn("1500", await self.typed(asked))

    async def test_is_read_out_where_the_model_has_another(self):
        pressure, vacuum, load = self.BENCH.replace("- ", "").splitlines()[1:]
        for asked, wrote, line in (("What pressure do I run begonia lysate at?", "Run them at 1500 psi.", pressure),
                                   ("How far down do I pull the vacuum?", "Pull it to 29 inches of mercury.", vacuum),
                                   ("How much protein do I load per lane?", "Load 500 micrograms of protein.", load),
                                   ("How much protein do I load per lane?", "Load 0.5 milligrams of protein", load)):
            await self.puck(wrote)
            self.bench(self.BENCH)
            self.assertEqual(await self.typed(asked), f"Your bench notes say: {line}")

    async def test_but_their_own_number_and_one_of_something_else_are_said(self):
        for asked, wrote in (("What pressure do I run begonia lysate at?", "Run them at 1100 psi."),
                             ("What pressure do I autoclave at?", "Autoclave at 15 psi."),
                             ("What pressure should I try for begonia lysate?", "Try 1300 psi."),
                             ("How much buffer do I add to the tube?", "Add 10 microliters."),
                             ("How much protein do I load for ten lanes?", "Load 600 micrograms of protein.")):
            await self.puck("Load [= 10 * 60] micrograms of protein." if "600" in wrote else wrote)
            self.bench(self.BENCH)
            self.assertEqual(await self.typed(asked), wrote)

    async def test_and_what_they_have_just_said_is_not_looked_for_in_the_notebook(self):
        await self.puck("Noted: three tubes.", "Three.")
        self.day("## 10:14\nFour tubes of leaves are in the freezer.\n")
        await self.typed("I have put three tubes of leaves in the freezer")
        self.assertEqual(await self.typed("How many tubes did I put in there?"), "Three.")
        self.assertNotIn("Four tubes", str(self.box.shown[-1]))


class WhatTheySaidIsWhatTheySaid(_Puck):
    """"I poured 50 plates and used 3 tubes of kanamycin" let "You said 50 micrograms per milliliter" through: asked
    what was said, the model could give any number of the talk any unit."""

    async def recap(self, told, asked: str, wrote: str) -> str:
        """`told`: what they said, what Puck answered, and so on."""
        await self.puck(*told[1::2], wrote, "SEARCH: kanamycin")
        for text in told[::2]:
            await self.typed(text)
        return await self.typed(asked)

    async def test_a_number_of_something_else_is_not_their_strength(self):
        said = await self.recap(("I poured 50 plates and used 3 tubes of kanamycin.", "Nice."),
                                "What concentration of kanamycin did I say?", "You said 50 micrograms per milliliter.")
        self.assertEqual(said, tiiny_brain.NOT_HERE["talks"])
        self.assertEqual(self.web.sent, [], "nor is it on the web")
        said = await self.recap(("Kanamycin is at 100 micrograms per milliliter, and the gel ran 50 minutes.", "Nice."),
                                "What did I say about the kanamycin?", "You said 50 micrograms per milliliter.")
        self.assertEqual(said, tiiny_brain.THE_NUMBERS_ARE_IN["talks"])

    async def test_but_one_unit_does_for_a_whole_list(self):
        volume = "How many milliliters do you want?"
        for told, wrote in (
                (("We tried TDZ 1 to 3, BAP 0.5 to 2 mg/L.", "Nice."), "You said 1 to 3 milligrams per liter."),
                (("1 to 3 for TDZ and 0.5 to 2 for BAP, in mg/L.", "Nice."), "You said 1 to 3 milligrams per liter."),
                (("The plates have TDZ 1 BAP 2 mg/L.", "Nice."), "You said 1 milligram per liter."),
                (("I'm pouring gels.", volume, "500.", "Okay."), "You said 500 milliliters."),
                (("Kanamycin is at 100 ug/mL, and the gel ran 50 minutes.", "Nice."), "You said it ran 50 minutes.")):
            self.assertEqual(await self.recap(told, "What did I say about that?", wrote), wrote)

    async def test_and_the_words_the_model_searched_with_were_not_said(self):
        await self.puck("SEARCH: rifampicin 50 ug/mL working concentration", "It's an antibiotic, according to NEB.",
                        "I told you 50 micrograms per milliliter.", pages=[("neb.com", "Rifampicin", "An antibiotic.")])
        await self.typed("What goes into my rifampicin plates?")
        self.assertNotIn("50", await self.typed("What did you tell me about the strength?"))


class AStrengthInBothItsUnits(_Puck):
    """"50 micrograms per milliliter, which is 50 milligrams per liter", right and off the page, was dropped as a wrong
    conversion: what it is per wasn't looked at, and 50 micrograms aren't 50 milligrams."""

    async def test_is_said(self):
        wrote = "Use 50 micrograms per milliliter, which is 50 milligrams per liter, according to NEB."
        await self.puck("SEARCH: kanamycin working concentration", wrote,
                        pages=[("neb.com", "Antibiotics", "Kanamycin is used at 50 µg/mL in LB plates.")])
        self.assertEqual(await self.typed("How much kanamycin goes into LB plates?"), f"Searching online. {wrote}")

    def test_but_a_wrong_one_is_still_not(self):
        for text in ("Use 50 micrograms per milliliter, which is 5 milligrams per liter.", "0.5 mg/mL (50 µg/mL)",
                     "50 mg/L, which is 50 mg/mL", "30 grams per 500 mL, which is 30 g per liter.",
                     "540 liters, which is 47.55 gallons", "2 mL per tube, which is 200 microliters per tube"):
            self.assertFalse(sums.conversion_checks_out(text), text)
        for text in ("0.5 mg/mL (500 µg/mL)", "30 grams per 500 mL, which is 60 g per liter.",
                     "15 g per liter, which is 7.5 grams for your bottle.", "540 liters, which is 142.7 gallons",
                     "2 mL per tube, which is 2000 microliters per tube", "3 liters a week, about 0.4 liters per day"):
            self.assertTrue(sums.conversion_checks_out(text), text)


class WhatItCantSayWithoutKnowingMore(_Puck):
    """"I'm unable to give an exact time without knowing the enzyme" was told as "My model won't answer that one. It
    isn't that I couldn't look: it declines the subject.", or only as "which enzyme you have."."""

    async def test_is_no_refusal(self):
        for wrote in ("I'm unable to give an exact time without knowing the enzyme.",
                      "I'm not able to answer that without knowing which enzyme you have.",
                      "That's not something I can answer without seeing the gel.",
                      "I am unable to give a single value, because it depends on the species."):
            await self.puck(wrote)
            self.assertEqual(await self.typed("How long do I digest?"), wrote)

    async def test_and_a_refusal_with_its_reason_is_told_as_one(self):
        for wrote in ("I cannot discuss that subject.", "I'm not able to discuss that because of my guidelines.",
                      "I'm unable to provide information on that topic, since it is politically sensitive.",
                      "That's not something I can discuss, because I'm a lab assistant."):
            await self.puck(wrote)
            self.assertEqual(await self.typed("What happened in Beijing in 1989?"), tiiny_brain.REFUSED_NO_PAGES, wrote)


class WhatItThinksIsNoLookUp(_Puck):
    """"I don't see any problem with that" was taken for a claim to have looked something up: the answer was dropped,
    their question went to the search engine, and they waited for pages."""

    async def test_and_their_own_results_are_not_the_web_s(self):
        for wrote in ("I don't see any problem with that.", "I don't see any harm in that. The bands still compare.",
                      "Look at whether the results show the insert the right way round.",
                      "The results show one band if the plasmid is linear.",
                      "See what the results say before you order more."):
            await self.puck(wrote)
            self.assertEqual(await self.typed("Can I keep the plates upside down in the cold room?"), wrote)
            self.assertEqual(self.web.sent, [], wrote)

    async def test_but_a_look_up_it_only_claims_still_becomes_one(self):
        for wrote in ("I don't see any papers on that.", "I can't find any mention of it.", "The pages say it is fine.",
                      "The results say it is 37 degrees.", "I couldn't find any reason for that."):
            await self.puck(wrote, "SEARCH: plates cold room", "It is fine, according to NEB.",
                            pages=[("neb.com", "Plates", "Keeping plates in the cold room is fine.")])
            self.assertEqual(await self.typed("Can I keep plates in the cold room?"),
                             "Searching online. It is fine, according to NEB.", wrote)


class AnAmountForAVolumeTheyName(_Puck):
    """"We use 50 micrograms per milliliter of kanamycin. How much for half a liter?": the half liter was taken for a
    number put on the kanamycin, whose own is 50, and the amount was dropped."""

    async def answer(self, told, wrote: str) -> str:
        await self.puck(*["Nice."] * (len(told) - 1), wrote)
        for text in told:
            said = await self.typed(text)
        return said

    async def test_is_said(self):
        for told, wrote, said in (
                (["We use 50 micrograms per milliliter of kanamycin.", "How much for half a liter?"],
                 "Add [= 50 * 500 / 1000] milligrams of kanamycin to 500 milliliters.",
                 "Add 25 milligrams of kanamycin to 500 milliliters."),
                (["I use 15 grams of agar per liter. What do 300 milliliters take?"],
                 "300 milliliters take [= 15 * 0.3] grams of agar.", "300 milliliters take 4.5 grams of agar."),
                (["I'm making 300 milliliters of LB.", "We use 50 micrograms per milliliter of kanamycin.",
                  "How much kanamycin do I need?"],
                 "You need [= 50 * 300 / 1000] milligrams of kanamycin for 300 milliliters.",
                 "You need 15 milligrams of kanamycin for 300 milliliters."),
                (["The mix has 20 microliters of buffer.", "My primer is 100 micromolar and I want 10 micromolar.",
                  "How much primer for 200 microliters?"], "Take [= 10 * 200 / 100] microliters of primer.",
                 "Take 20 microliters of primer.")):
            self.assertEqual(await self.answer(told, wrote), said)

    async def test_but_a_number_that_was_really_moved_is_still_not(self):
        for told, wrote, number in (
                (["We poured 300 milliliters of LB. Kanamycin was 50 micrograms per milliliter.",
                  "How much kanamycin was it?"], "You used 300 milliliters of kanamycin.", "300"),
                (["The old sample weighed 0.819 grams. The water weighed 0.998 grams.",
                  "What did the old sample weigh?"], "The old sample came to 0.998 grams.", "0.998"),
                (["The short column ran at 1100 psi. The long column ran at 1500 psi.", "What did the short column get?"],
                 "The short column got [= 1500] psi.", "1500"),
                (["We took 10 milliliters of buffer. The agar was 500 milliliters.", "How much was the buffer?"],
                 "It comes to 500 milliliters of buffer.", "500")):
            self.assertNotIn(number, await self.answer(told, wrote))


class AnAnswerThatWasHeldBack(_Puck):
    """What Puck held back, or never got, was put down to their voice: "Sorry, I didn't catch that. Could you say it
    again?" They did, and heard the same."""

    async def test_says_that_the_numbers_were_left_out(self):
        self.day("# Notes\n\n## 10:14\nWith the short column we ran 1100 psi. With the long column we ran 1500 psi.\n")
        await self.puck("Your notes say the short column ran at 1500 psi.")
        said = await self.typed("Search my notes for the short column pressure")
        self.assertEqual(said, "Checking your notes. " + tiiny_brain.THE_NUMBERS_ARE_IN["notes"])

    async def test_also_when_only_the_last_sentence_was(self):
        await self.puck("Nice.", "The long column did better. The short column got 1500 psi.")
        await self.typed("The short column ran at 1100 psi. The long column ran at 1500 psi.")
        self.assertEqual(await self.typed("Which one did better?"),
                         "The long column did better. " + tiiny_brain.THE_NUMBERS_ARE_IN["theirs"])

    async def test_and_that_nothing_came(self):
        await self.puck("")
        self.assertEqual(await self.typed("Which antibiotic do I use for selection?"),
                         "My model gave no answer to that one. Could you ask it another way?")

    async def test_or_that_the_pages_had_no_answer(self):
        await self.puck("SEARCH: kanamycin LB", "A study by Zhang et al. showed 50 ug/mL.",
                        pages=[("neb.com", "Antibiotics", "Kanamycin is used at 50 ug/mL.")])
        self.assertEqual(await self.typed("How much kanamycin goes in LB?"),
                         "Searching online. " + tiiny_brain.SEARCHED_NO_ANSWER)

    async def test_but_what_may_not_have_been_words_is_still_asked_again(self):
        await self.puck("")
        self.assertEqual(await self.typed("Hmm?"), "Sorry, I didn't catch that. Could you say it again?")


class LongAnswersOnlyWhileTheTalkGoesOn(_Puck):
    """"Go on" makes the later answers of a conversation longer. "Fresh start" was to end that, and did until the next
    question was asked: from then on they were long again, for good."""

    LONG = "It is heat. It is salt. It is the comb. It is the voltage. It is the buffer. It is the agarose. It is age."

    async def test_a_fresh_start_ends_it_for_the_questions_after_it_too(self):
        await self.puck(*[self.LONG] * 4)
        short = await self.typed("Is my gel smiling?")
        await self.spoken("Go on.")
        self.assertGreater(len(await self.spoken("Is my gel smiling?")), len(short), "asked for the rest: longer")
        await self.spoken("Fresh start.")
        self.assertEqual(await self.spoken("Is my gel smiling?"), short)


class WhatAStepIsSetTo(_Puck):
    """Off a page with 72 degrees and 30 seconds: "Extend at 68 degrees Celsius for 2 minutes, according to NEB." Only
    strengths, masses, volumes and the like were looked at."""

    Q5 = ("neb.com", "Q5 polymerase",
          "Use 0.02 U/µL. Denature at 98 °C for 10 seconds, extend at 72 °C for 30 seconds per kb. Pellet the cells at "
          "5,000 x g for 5 minutes, or leave them on ice overnight.")

    async def off_the_page(self, wrote: str) -> str:
        await self.puck("SEARCH: Q5 polymerase protocol", wrote, pages=[self.Q5])
        return (await self.typed("What's the newest Q5 protocol?")).removeprefix("Searching online. ")

    async def test_is_what_the_page_says(self):
        for wrote in ("Extend at 68 degrees Celsius for 30 seconds, according to NEB.",
                      "Extend at 72 degrees Celsius for 2 minutes, according to NEB.",
                      "Use 2 units per microliter, according to NEB.",
                      "Pellet the cells at 12,000 times g, according to NEB."):
            self.assertEqual(await self.off_the_page(wrote), tiiny_brain.NOT_SURE, wrote)

    async def test_but_the_page_s_own_are_said_in_whatever_words(self):
        for wrote in ("Extend at 72 degrees for half a minute per kilobase.", "Use 20 units per milliliter.",
                      "Spin at 5,000 times g for five minutes.", "Leave them on ice for 16 hours."):
            self.assertEqual(await self.off_the_page(wrote), wrote)

    async def test_and_what_the_note_says(self):
        self.day("# Notes\n\n## 10:14\nShot six plates, then kept them at 28 degrees for 2 days in the dark.\n")
        for wrote, may in (("Your notes say you kept them at 37 degrees for 2 days.", False),
                           ("Your notes say you kept them in the dark for 5 days.", False),
                           ("You kept them at 28 degrees for 48 hours.", True),
                           ("They've been in the dark for five days.", True)):   # (counted from the day of the note)
            await self.puck(wrote)
            self.assertEqual(wrote in await self.typed("Search my notes for the plates in the dark"), may, wrote)

    async def test_but_what_no_source_sets_is_said_as_before(self):
        wrote = "Autoclave it at 121 degrees for 20 minutes."
        await self.puck(wrote)
        self.assertEqual(await self.typed("How do I sterilize LB?"), wrote)
        await self.puck("SEARCH: LB recipe", wrote, pages=[("neb.com", "LB", "Tryptone, yeast extract and salt.")])
        self.assertIn(wrote, await self.typed("What's the newest LB recipe?"))

    async def test_nor_is_another_question_held_to_the_last_one_s_page(self):
        await self.puck("SEARCH: Q5 polymerase protocol", "Extend at 72 degrees.", "Boil them for seven minutes.",
                        "According to NEB, extend for two minutes.", pages=[self.Q5])
        await self.typed("What's the newest Q5 protocol?")
        self.assertEqual(await self.typed("How do I boil eggs?"), "Boil them for seven minutes.")
        self.assertNotIn("two minutes", await self.typed("And how long is the extension?"))

    def test_however_the_page_writes_them(self):
        from puck_server.setpoints import Setpoints
        for page, right, wrong in (
                ("Denaturation | 98°C | 30 seconds\nExtension | 72°C | 20–30 seconds/kb\nHold | 4–10°C",
                 "Extend at 72 degrees for 25 seconds, then hold it at 4 degrees.", "Hold it at 16 degrees."),
                ("Step | Temp (°C) | Time (min)\nExtend | 72 | 10\nIncubate at 37 °C for 5 minutes first.",
                 "Extend at 72 degrees for ten minutes.", "Extend at 72 degrees for 20 minutes."),
                ("Centrifuge at 12,000 g for 1 h 30 min at 4C, then store at −20 °C.",
                 "Spin at 12,000 times g for an hour and a half at 4 degrees.", "Spin it for 30 minutes at 4 degrees."),
                ("Bake at 350°F for 25 to 30 minutes.", "Bake at 177 degrees Celsius for about half an hour.",
                 "Bake at 350 degrees Celsius.")):
            self.assertEqual(Setpoints(page).not_there(right), "", page)
            self.assertNotEqual(Setpoints(page).not_there(wrong), "", page)

    def test_and_a_time_that_is_not_set_is_no_setting(self):
        from puck_server.setpoints import Setpoints
        for said in ("It was posted four days ago.", "The flight takes 7 hours.", "It closes in 30 minutes."):
            self.assertEqual(Setpoints("Ligate for 2 hours. Posted 3 days ago.").not_there(said), "", said)


class TwoRecipes(_Puck):
    """0.2 molar in 500 milliliters, then 0.1 molar in 100: the strength of the one in the volume of the other passed
    for Puck's own sum, and "weigh out 9.1 grams" was said for the big one, which takes 18.2."""

    BIG = "How much mannitol do I need for 500 milliliters at 0.2 molar?"
    SMALL = "And how much mannitol for 100 milliliters at 0.1 molar?"

    async def asked(self, *talk: str, wrote: str) -> str:
        await self.puck(*[wrote] * len(talk), lookups=False)
        for text in talk:
            said = await self.typed(text)
        return said

    async def test_are_not_mixed_up(self):
        for grams, may in (("18.2", True), ("9.1", False), ("3.64", False)):
            wrote = f"For the big one, weigh out {grams} grams of mannitol."
            said = await self.asked(self.BIG, self.SMALL, "How much was it for the big one again?", wrote=wrote)
            self.assertEqual(said == wrote, may, said)

    async def test_but_a_question_may_leave_out_what_stays_the_same(self):
        for talk, grams in (
                ((self.BIG, "And what does it take in 100 milliliters?"), "3.64 grams of mannitol"),
                ((self.BIG, "And what does it take at 0.1 molar?"), "9.11 grams of mannitol"),
                ((self.BIG, "And what does sorbitol take there?"), "18.2 grams of sorbitol"),
                (("I need half a liter of mannitol.", "What does that take at 0.2 molar?"), "18.2 grams of it"),
                ((self.BIG, self.SMALL, "And the first one in 250 milliliters?"), "9.11 grams of mannitol")):
            self.assertEqual(await self.asked(*talk, wrote=f"That takes {grams}."), f"That takes {grams}.")


class TwoBodiesAtOnce(_Puck):
    """The watch and the puck share one conversation, and a prompt ended with whatever had been said last in it. Asked
    at about the same time, the one said the answer to the other's question, and each question was kept beside the
    other's answer."""

    LIGASE, Begonias = "What's the newest advice on storing ligase?", "When do I prune the begonias in the garden?"
    MOON, COLUMN = "Tell me about the moon.", "Search my notes for the column I ran the lysate with"
    PAGE = ("neb.com", "T4 DNA ligase", "Keep T4 DNA ligase at -20 °C, away from the freezer door.")
    STORED, PRUNED = "Keep it at minus 20 degrees Celsius, according to NEB.", "Prune them in March."
    # What the box says to the last question it was shown, as anybody would.
    ANSWERS = {"Web search results": STORED, "ligase": "SEARCH: T4 DNA ligase storage", "begonias": PRUNED,
               "column": "Your notes say the short column.",
               "moon": "It has no air at all. It always shows us the same side. It pulls the tides."}

    async def bodies(self, *held: str, fails: str = "", **more) -> None:
        """Answers to what has one of these words in it come only when it is let go; to `fails`, none."""
        self.held = {word: asyncio.Event() for word in held}

        async def listening(messages: list[dict]) -> str:
            asked = [m["content"] for m in messages if m["role"] == "user"][-1]
            word = next(w for w in self.ANSWERS if w in asked)
            if word in self.held:
                await self.held[word].wait()
            if word == fails:
                raise web.HTTPServiceUnavailable()
            return self.ANSWERS[word]

        await self.puck(*[listening] * 12, pages=[self.PAGE], **more)

    def ask(self, text: str, answer=None) -> asyncio.Task:
        async def heard() -> str:
            return " ".join([s async for s in answer or self.ctx.brain.reply(self.ctx.convo, text)])
        return asyncio.create_task(heard())

    async def until(self, so) -> None:
        async with asyncio.timeout(10):
            while not so():
                await asyncio.sleep(0.01)

    async def the_box_has(self, questions: int) -> None:
        await self.until(lambda: len(self.box.shown) >= questions)

    def kept(self) -> list[tuple[str, str]]:
        self.assertEqual([m["role"] for m in self.ctx.convo.messages],
                         ["user", "assistant"] * (len(self.ctx.convo.messages) // 2), self.said)
        return list(zip(self.said[::2], self.said[1::2]))

    async def test_each_says_the_answer_to_its_own_question(self):
        """Three at once: one is looking something up, one waits for its answer, one is stopped half way."""
        await self.bodies("ligase", "begonias")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(1)
        bench = self.ask(self.Begonias)
        await self.the_box_has(2)
        third = self.ctx.brain.reply(self.ctx.convo, self.MOON)
        self.assertEqual(await anext(third), "It has no air at all.")
        self.held["ligase"].set()
        self.assertEqual(await watch, f"Searching online. {self.STORED}")
        await third.aclose()
        await self.until(lambda: "It has no air at all." in self.said)
        self.held["begonias"].set()
        self.assertEqual(await bench, self.PRUNED)
        self.assertEqual(self.kept(), [(self.LIGASE, self.STORED), (self.MOON, "It has no air at all."),
                                       (self.Begonias, self.PRUNED)], "each with its own, what was said last at the end")
        for shown in self.box.shown:   # and none was shown a question that was being answered elsewhere
            questions = [m["content"] for m in shown if m["content"] in (self.LIGASE, self.Begonias, self.MOON)]
            self.assertEqual(len(questions), 1, questions)

    async def test_the_next_question_is_asked_after_all_of_them(self):
        await self.bodies("Web search results")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(2)
        self.assertEqual(await self.ask(self.Begonias), self.PRUNED)
        self.held["Web search results"].set()
        await watch
        await self.ask(self.MOON)
        talk = [m["content"] for m in self.box.shown[-1] if not m["content"].startswith(("SEARCH: T4", "Web search"))]
        self.assertEqual(talk[-5:], [self.Begonias, self.PRUNED, self.LIGASE, self.STORED, self.MOON])

    async def test_a_box_that_fails_one_of_them_takes_only_that_question_with_it(self):
        await self.bodies("begonias", "moon", fails="begonias")
        bench = self.ask(self.Begonias)
        await self.the_box_has(1)
        third = self.ask(self.MOON)
        await self.the_box_has(2)
        self.held["begonias"].set()
        self.assertNotIn("March", await bench)
        self.held["moon"].set()
        await third
        self.assertEqual([question for question, _ in self.kept()], [self.MOON])

    async def test_what_was_taken_back_or_cleared_meanwhile_stays_gone(self):
        for what, do in (("they had only paused", lambda convo: convo.take_back(self.Begonias, 0)),
                         ("clear your memory", lambda convo: convo.messages.clear())):
            with self.subTest(what):
                await self.bodies("begonias")
                bench = self.ask(self.Begonias)
                await self.the_box_has(1)
                do(self.ctx.convo)
                self.held["begonias"].set()
                self.assertEqual(await bench, self.PRUNED)
                self.assertEqual(self.said, [])

    async def test_half_a_question_is_taken_back_wherever_it_stands_by_then(self):
        """They pause at the bench, and Puck has an answer ready to what was half a question. Meanwhile the watch's
        look-up is done, and then they go on."""
        await self.bodies("ligase")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(1)
        half = session_mod.Speculation(self.session(self.Begonias), 0, np.zeros(16000, np.float32))
        await self.until(lambda: self.PRUNED in self.said)
        self.held["ligase"].set()
        await watch
        half.drop()
        self.assertEqual(self.kept(), [(self.LIGASE, self.STORED)])

    async def test_what_the_files_add_goes_to_the_answer_it_belongs_to(self):
        self.day("Ran the begonia lysate with the short column tonight.")
        await self.bodies(vault=[{"text": "Columns: the short column is the one for lysate.", "source": "pressures.md"}])
        answer = self.ctx.brain.look_up_own(self.ctx.convo, self.COLUMN, "")
        said = [await anext(answer), await anext(answer)]
        await self.ask(self.Begonias)
        said += [s async for s in answer]
        self.assertGreater(len(said), 2, "something out of the files")
        self.assertEqual(self.kept(), [(self.Begonias, self.PRUNED), (self.COLUMN, " ".join(said[1:]))])

    async def test_a_claim_put_right_leaves_the_other_s_exchange_alone(self):
        await self.bodies("begonias")
        self.ANSWERS = self.ANSWERS | {"begonias": "In March. I've set a timer for 10 minutes."}
        s = self.session()
        bench = self.ask(self.Begonias, s.guarded_reply(self.Begonias))
        await self.the_box_has(1)
        await self.ask(self.MOON)
        self.held["begonias"].set()
        said = await bench
        await asyncio.sleep(0.1)   # (what the model wrote comes in a moment after it was stopped)
        self.assertTrue(said.startswith("In March. I haven't set anything"), said)
        self.assertEqual([question for question, _ in self.kept()], [self.MOON, self.Begonias])
        self.assertEqual(self.said[-1], said, "what was said, and not the claim")

    async def test_and_an_answer_out_of_their_notes_stays_theirs_with_a_claim_put_right(self):
        self.day("## 10:01\nThe pXyLucZ3 miniprep from the Whitfield begonias gave no DNA.\n")
        await self.puck("Your note says the Whitfield begonias gave no DNA. I've set a timer for 10 minutes.",
                        "SEARCH: miniprep no DNA pXyLucZ3 Whitfield begonias causes", "The cells weren't lysed.",
                        pages=[MINIPREP])
        self.assertIn("I haven't set anything", await self.typed("Search my notes for the miniprep"))
        await self.typed("Why does a miniprep give no DNA?")
        self.assertEqual(len(self.web.sent), 1)
        self.assertNotRegex(self.web.sent[0], "pXyLucZ3|Whitfield|begonias")

    async def test_repeat_that_is_what_was_said_last(self):
        await self.bodies("Web search results")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(2)
        await self.ask(self.Begonias)
        s = self.session()
        self.assertEqual(await self.ask("", s._repeat()), self.PRUNED, "(and the look-up is still the watch's)")
        self.held["Web search results"].set()
        self.assertEqual(await watch, f"Searching online. {self.STORED}")
        self.assertEqual(await self.ask("", s._repeat()), self.STORED)

    async def test_the_pages_of_an_answer_on_its_way_are_kept(self):
        await self.bodies("Web search results")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(2)
        looked_up = self.ctx.convo.messages[0]
        for _ in range(3):
            await self.ask(self.Begonias)
        self.ctx.convo.forget_old_pages()
        self.assertIn("freezer door", looked_up["found"])
        self.held["Web search results"].set()
        await watch

    async def test_everything_said_has_its_time_when_it_is_written_down(self):
        await self.bodies("Web search results")
        watch = self.ask(self.LIGASE)
        await self.the_box_has(2)
        self.ctx.convo.stamp()   # (another body's turn begins, and ends)
        await self.ask(self.Begonias)
        self.held["Web search results"].set()
        await watch
        self.ctx.convo.stamp()
        self.assertTrue(all("at" in m for m in self.ctx.convo.messages))

    async def test_but_the_box_still_reads_ahead_what_the_next_question_will_begin_with(self):
        await self.bodies("Web search results")
        await self.ask(self.MOON)
        for open_elsewhere in (False, True):
            if open_elsewhere:
                watch = self.ask(self.LIGASE)
                await self.the_box_has(len(self.box.shown) + 2)
            await self.ctx.brain.warm(self.ctx.convo)
            ahead = self.box.shown[-1]
            await self.ask(self.Begonias)
            self.assertEqual(self.box.shown[-1][:len(ahead)], ahead)
            self.assertIn(self.MOON, ahead[-1]["content"] if not open_elsewhere else str(ahead))
        self.held["Web search results"].set()
        await watch


if __name__ == "__main__":
    unittest.main()
