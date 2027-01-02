"""The weather: what parses as one, what stays lab talk, and what Puck says from a forecast.

No network here. The service's answers are the shape Open-Meteo really sends (one recorded reply,
trimmed), and the rest are built from it, so a change in what Puck says is caught without asking
anyone for today's weather.
"""

import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from puck_server import weather  # noqa: E402
from puck_server.commands import parse, strip_wake  # noqa: E402

TODAY = date(2026, 12, 16)          # a Wednesday
TOMORROW = TODAY + timedelta(days=1)
NOW = datetime(2026, 12, 16, 15, 45)


def forecast(*, hourly_rain=0, day_code=3, highs=(53,), lows=(33,), day_rain=0, gusts=10.0,
             now_code=3, temp=36.4, feels=24.8, wind=16.4, days=8, mph=True) -> dict:
    """An answer of Open-Meteo's shape. hourly_rain: chance in every hour of every day."""
    hours, hour_rain, hour_temp, hour_code = [], [], [], []
    for n in range(days):
        day = TODAY + timedelta(days=n)
        for h in range(24):
            hours.append(f"{day.isoformat()}T{h:02d}:00")
            hour_rain.append(hourly_rain)
            hour_temp.append(40)
            hour_code.append(day_code)
    daily = [(TODAY + timedelta(days=n)).isoformat() for n in range(days)]
    return {
        "current": {"time": NOW.isoformat(timespec="minutes"), "temperature_2m": temp,
                    "apparent_temperature": feels, "weather_code": now_code, "wind_speed_10m": wind, "_mph": mph},
        "hourly": {"time": hours, "precipitation_probability": hour_rain,
                   "temperature_2m": hour_temp, "weather_code": hour_code},
        "daily": {"time": daily, "weather_code": [day_code] * days,
                  "temperature_2m_max": [highs[min(n, len(highs) - 1)] for n in range(days)],
                  "temperature_2m_min": [lows[min(n, len(lows) - 1)] for n in range(days)],
                  "precipitation_probability_max": [day_rain] * days,
                  "wind_gusts_10m_max": [gusts] * days,
                  "sunrise": [f"{d}T07:18" for d in daily], "sunset": [f"{d}T16:44" for d in daily]},
        "daily_units": {"wind_gusts_10m_max": "mp/h" if mph else "km/h"},
    }


def stamped(chances: dict[str, int], data: dict | None = None, code: int | None = None) -> dict:
    """With these chances of rain at these stamps ("2026-12-17T15"), and the days made of them as the service does: the most
    of what is stamped 00:00 to 23:00."""
    data = data or forecast()
    hourly, daily = data["hourly"], data["daily"]
    for stamp, chance in chances.items():
        i = hourly["time"].index(stamp + ":00")
        hourly["precipitation_probability"][i] = chance
        hourly["weather_code"][i] = code or hourly["weather_code"][i]
    for column, of_the_day in (("precipitation_probability", "precipitation_probability_max"), ("weather_code", "weather_code")):
        daily[of_the_day] = [max(hourly[column][i:i + 24]) for i in range(0, len(hourly["time"]), 24)]
    return data


def said(q: str, data: dict | None = None, where: str = "Baltimore") -> str:
    cmd = parse(strip_wake(q) or q)
    assert cmd is not None and cmd.kind == "weather", f"{q!r} did not parse as weather: {cmd}"
    return weather.say(data or forecast(), where, what=cmd.label, when=cmd.text, now=NOW)


class WhatCounts(unittest.TestCase):
    def kind(self, q: str):
        cmd = parse(strip_wake(q) or q)
        return cmd.kind if cmd else None

    def test_the_questions_that_failed(self):
        """Every weather question from the real recordings (2026-12-13 to 15)."""
        for q in ("What's the temperature outside today?", "What's the weather like today?",
                  "What's the weather like tomorrow?", "What's your weather like here?",
                  "what's the weather like?"):
            self.assertEqual(self.kind(q), "weather", q)

    def test_how_people_ask(self):
        for q in ("whats the weather", "how's the weather", "what's the forecast", "weather tomorrow",
                  "what's it like outside", "how cold is it outside", "is it raining",
                  "is it going to rain tomorrow", "will it snow tonight", "is it windy out there",
                  "when is sunset", "when does the sun set tomorrow", "do I need an umbrella tomorrow",
                  "what's the forecast for the week", "how hot will it be on Friday",
                  "what's the weather this week", "what's the weather tonight"):
            self.assertEqual(self.kind(q), "weather", q)

    def test_the_bench_is_not_the_sky(self):
        """Their own instruments and rooms: the model's, never the weather's."""
        for q in ("what's the temperature of the water bath", "what temperature do I keep Taq at",
                  "is the incubator humid", "what's the annealing temperature", "how cold is the fridge",
                  "what's the melting temperature of my primer", "what temperature should the room be",
                  "how hot is the autoclave", "what's the temperature of the growth chamber",
                  "what's the temperature in the hood", "is it dry enough to plate",
                  "what's the temp of the gel box", "set the incubator temperature to 25",
                  "what's the weather station model", "rain"):
            self.assertNotEqual(self.kind(q), "weather", q)

    def test_what_they_asked_for(self):
        for q, what in (("is it going to rain tomorrow", "rain"), ("will it snow tonight", "snow"),
                        ("will it be dry", "dry"),
                        ("is it windy out there", "wind"), ("when is sunset", "sun"),
                        ("do I need an umbrella", "rain"), ("what's the weather like", "")):
            self.assertEqual(parse(q).label, what, q)

    def test_which_day(self):
        for q, when in (("what's the weather like", ""), ("what's the weather today", "today"),
                        ("what's the weather tomorrow", "tomorrow"), ("what's the weather tonight", "tonight"),
                        ("what's the weather on Sunday", "sunday"), ("what's the forecast for the week", "week"),
                        ("what's the weather right now", "now"), ("what's the weather this morning", "today")):
            self.assertEqual(parse(q).text, when, q)

    def test_a_place_they_named(self):
        for q, place in (("what's the weather in Paris", "Paris"),
                         ("what's the weather like in Paris France on Sunday", "Paris France"),
                         ("will it rain in London on Friday", "London"),
                         ("what's the weather in Baltimore tomorrow", "Baltimore"),
                         ("what's the weather like", ""), ("what's the weather for tomorrow", ""),
                         ("what's the forecast for the week", "")):
            self.assertEqual(parse(q).place, place, q)

    def test_a_time_word_is_not_a_town(self):
        """"for tomorrow" was read as a place called tomorrow."""
        self.assertEqual(parse("what's the weather for tomorrow").place, "")
        self.assertEqual(parse("what's the weather for tomorrow").text, "tomorrow")

    def test_the_place_keeps_its_capitals(self):
        self.assertEqual(parse("what's the weather in Salt Lake City").place, "Salt Lake City")


class WhatItSays(unittest.TestCase):
    def test_now(self):
        self.assertEqual(said("what's the weather like"),
                         "Open-Meteo has Baltimore at 36 degrees and cloudy, and feels like 25. "
                         "Today, a high of 53 and a low of 33.")

    def test_it_names_the_service(self):
        for q in ("what's the weather like", "what's the weather tomorrow", "will it rain tomorrow",
                  "what's the forecast for the week"):
            self.assertIn("Open-Meteo", said(q), q)

    def test_feels_like_only_when_it_differs(self):
        self.assertNotIn("feels like", said("what's the weather like", forecast(temp=36.0, feels=35.0)))
        self.assertIn("feels like", said("what's the weather like", forecast(temp=36.0, feels=25.0)))

    def test_below_zero_is_said_as_minus(self):
        self.assertIn("minus 4 degrees", said("what's the weather like", forecast(temp=-4.0, feels=-4.0)))

    def test_tomorrow(self):
        self.assertEqual(said("what's the weather tomorrow"),
                         "Tomorrow in Baltimore, Open-Meteo has cloudy, a high of 53 and a low of 33.")

    def test_a_weekday_names_the_day(self):
        self.assertTrue(said("what's the weather on Sunday").startswith("Sunday in Baltimore"))

    def test_tonight_gives_the_low(self):
        answer = said("what's the weather tonight")
        self.assertIn("Tonight in Baltimore", answer)
        self.assertIn("down to 40 degrees", answer)

    def test_rain_when_there_is_none(self):
        self.assertEqual(said("will it rain tomorrow"),
                         "No, it looks dry in Baltimore tomorrow, says Open-Meteo.")

    def test_rain_when_it_is_coming(self):
        data = stamped({f"{TOMORROW}T{h}": 80 for h in (16, 17, 18)}, forecast(day_code=61))   # 3 PM to 6 PM
        answer = said("will it rain tomorrow", data)
        self.assertIn("rain", answer)
        self.assertIn("3 PM", answer)
        self.assertIn("6 PM", answer)

    def test_snow_is_called_snow(self):
        data = forecast(hourly_rain=90, day_code=73)
        self.assertIn("snow", said("will it snow tomorrow", data))

    def test_rain_today_counts_only_the_hours_to_come(self):
        """Rain that fell this morning is not a forecast: the week said "rain likely today" in the
        same breath as "dry for the rest of today"."""
        data = forecast(hourly_rain=0, day_rain=0)
        data["daily"]["precipitation_probability_max"] = [90] + [0] * 7   # it rained this morning
        self.assertIn("dry", said("will it rain today", data))
        self.assertIn("dry all week", said("what's the forecast for the week", data))

    def test_a_wet_week(self):
        data = forecast(hourly_rain=80, day_rain=80)
        self.assertIn("wet most days", said("what's the forecast for the week", data))

    def test_the_week_picks_out_the_extremes(self):
        data = forecast(highs=(40, 60, 40, 40, 40, 40, 40, 40), lows=(30, 30, 10, 30, 30, 30, 30, 30))
        answer = said("what's the forecast for the week", data)
        self.assertIn("Warmest Thursday at 60", answer)
        self.assertIn("coldest Friday at 10", answer)

    def test_wind(self):
        self.assertEqual(said("is it windy out there"),
                         "Open-Meteo has the wind at 16 miles an hour in Baltimore, and it's 36 degrees.")

    def test_wind_in_kilometres_where_that_is_used(self):
        data = forecast(mph=False)
        data["current"]["_mph"] = False
        self.assertIn("kilometres an hour", said("is it windy out there", data))

    def test_strong_gusts_are_mentioned(self):
        self.assertIn("Gusts up to 60 miles", said("what's the weather tomorrow", forecast(gusts=60.0)))
        self.assertNotIn("Gusts", said("what's the weather tomorrow", forecast(gusts=12.0)))

    def test_sunrise_and_sunset(self):
        self.assertEqual(said("when is sunset"),
                         "Today in Baltimore, the sun rises at 7:18 AM and sets at 4:44 PM.")

    def test_an_umbrella_is_a_question_about_rain(self):
        self.assertIn("dry", said("do I need an umbrella tomorrow"))


class TheHourAStampIsFor(unittest.TestCase):
    """Open-Meteo stamps the chance of rain, and the rain in a weather code, with the end of the hour: 80 percent at 15:00 is
    for 2 to 3 PM. Taken for its start, all rain was told an hour late (2026-12-31)."""

    def test_rain_is_told_in_the_hour_it_falls_in(self):
        self.assertEqual(said("will it rain tomorrow", stamped({f"{TOMORROW}T15": 80})),
                         "Yes: Open-Meteo has rain likely from about 2 PM to 3 PM in Baltimore, tomorrow.")

    def test_the_hour_that_is_over_and_the_one_it_is(self):   # (it is a quarter to four)
        self.assertEqual(said("will it rain today", stamped({f"{TODAY}T15": 90})),
                         "No, it looks dry in Baltimore for the rest of today, says Open-Meteo.")
        self.assertEqual(said("will it rain today", stamped({f"{TODAY}T16": 90})), "Yes: Open-Meteo has rain until about 4 PM in Baltimore.")
        self.assertEqual(said("what's the weather like", stamped({f"{TODAY}T17": 90, f"{TODAY}T18": 90})).split("low of ")[1],
                         "33 and rain likely from about 4 PM to 6 PM.")

    def test_the_last_hour_of_a_day_is_stamped_tomorrow(self):
        late = stamped({f"{TOMORROW}T00": 90})
        self.assertEqual(said("will it rain today", late), "Yes: Open-Meteo has rain likely from about 11 PM on in Baltimore.")
        self.assertEqual(said("will it rain tonight", late), "Yes: Open-Meteo has rain likely from about 11 PM to midnight in Baltimore.")
        self.assertIn("rain likely today.", said("what's the forecast for the week", late))

    def test_the_hour_that_the_clocks_leave_out(self):
        """Without a 2:00 on the night they go forward, the rain from 1 AM on is stamped 3:00. It was looked for at 2:00, and lost (2027-01-01)."""
        data = stamped({f"{TOMORROW}T03": 80})
        two = data["hourly"]["time"].index(f"{TOMORROW}T02:00")
        data["hourly"] = {name: column[:two] + column[two + 1:] for name, column in data["hourly"].items()}
        self.assertEqual(said("will it rain tomorrow", data), "Yes: Open-Meteo has rain likely from about 1 AM to 2 AM in Baltimore, tomorrow.")

    def test_and_is_no_rain_of_tomorrow_s(self):
        """The service's own figure for a day is the most of its stamps, so it says 90 percent for tomorrow."""
        late = stamped({f"{TOMORROW}T00": 90}, code=63)
        self.assertEqual((late["daily"]["precipitation_probability_max"][1], late["daily"]["weather_code"][1]), (90, 63))
        self.assertEqual(said("will it rain tomorrow", late), "No, it looks dry in Baltimore tomorrow, says Open-Meteo.")
        self.assertEqual(said("what's the weather tomorrow", late), "Tomorrow in Baltimore, Open-Meteo has cloudy, a high of 53 and a low of 33.")

    def test_a_night_goes_on_past_midnight(self):
        self.assertEqual(said("will it rain tonight", stamped({f"{TOMORROW}T0{h}": 90 for h in (0, 1, 2)})),
                         "Yes: Open-Meteo has rain likely from about 11 PM to 2 AM in Baltimore.")
        self.assertIn("dry", said("will it rain tonight", stamped({f"{TODAY}T18": 90, f"{TOMORROW}T08": 90})))   # (5 PM, and 7 AM)

    def test_snow_or_rain_is_of_that_hour_too(self):
        data = stamped({f"{TOMORROW}T15": 80}, code=73)
        self.assertEqual(said("will it snow tomorrow", data), "Yes: Open-Meteo has snow likely from about 2 PM to 3 PM in Baltimore, tomorrow.")

    def test_but_a_temperature_is_of_its_own(self):
        data = forecast()
        for stamp, degrees in (("T07:00", 10), ("T06:00", 20)):   # (the night ends at seven)
            data["hourly"]["temperature_2m"][data["hourly"]["time"].index(f"{TOMORROW}{stamp}")] = degrees
        self.assertIn("down to 20 degrees", said("what's the weather tonight", data))

    def test_the_last_day_there_is(self):
        """"On Wednesday", said on a Wednesday. Its last hour is stamped a day later: that one is asked for too."""
        last = TODAY + timedelta(days=7)
        data = stamped({f"{last + timedelta(days=1)}T00": 90}, forecast(days=weather.DAYS))
        self.assertEqual(said("will it rain on wednesday", data), "Yes: Open-Meteo has rain likely from about 11 PM on in Baltimore on Wednesday.")
        self.assertIn("dry", said("will it rain on wednesday", forecast(days=8)), "and without it, nothing is made up")


class WhenTheAnswerIsNoGood(unittest.TestCase):
    """A service that answers nonsense, or not at all, must never become a spoken number."""

    def test_nothing_at_all(self):
        with self.assertRaises(weather.NoWeather):
            weather.say({}, "Baltimore", now=NOW)

    def test_a_missing_temperature(self):
        data = forecast()
        del data["current"]["temperature_2m"]
        with self.assertRaises(weather.NoWeather):
            weather.say(data, "Baltimore", now=NOW)

    def test_rubbish_instead_of_numbers(self):
        for junk in ("warm", None, True, float("nan"), float("inf"), 9e9, [1], {"a": 1}):
            data = forecast()
            data["current"]["temperature_2m"] = junk
            with self.assertRaises(weather.NoWeather):
                weather.say(data, "Baltimore", now=NOW)

    def test_a_day_that_is_not_in_the_forecast(self):
        with self.assertRaises(weather.NoWeather):
            weather.say(forecast(days=2), "Baltimore", when="sunday", now=NOW)

    def test_columns_of_different_lengths(self):
        data = forecast()
        data["hourly"]["precipitation_probability"] = [50]
        data["daily"]["temperature_2m_max"] = []
        with self.assertRaises(weather.NoWeather):
            weather.say(data, "Baltimore", when="tomorrow", now=NOW)

    def test_a_weather_code_nobody_has_heard_of(self):
        answer = weather.say(forecast(now_code=4242), "Baltimore", now=NOW)
        self.assertIn("36 degrees", answer)   # said without a sky, never "None"
        self.assertNotIn("None", answer)

    def test_a_bad_sunrise(self):
        data = forecast()
        data["daily"]["sunrise"] = ["not a time"] * 8
        with self.assertRaises(weather.NoWeather):
            weather.say(data, "Baltimore", what="sun", now=NOW)


class WhatLeavesTheMachine(unittest.TestCase):
    def test_a_position_is_rounded_to_a_tenth_of_a_degree(self):
        """About 11 km: the town, never the house."""
        self.assertEqual(weather.rounded(39.2903848, -76.6121893), (39.3, -76.6))
        self.assertEqual(weather.rounded(-33.86882, 151.20929), (-33.9, 151.2))

    def test_a_position_that_is_not_one(self):
        for bad in ((None, None), ("39.3", -76.6), (91, 0), (0, 181), (float("nan"), 0), (True, 0)):
            self.assertIsNone(weather.rounded(*bad), bad)

    def test_the_biggest_town_of_that_name(self):
        results = [{"name": "Paris", "latitude": 33.66, "longitude": -95.55, "country": "United States",
                    "country_code": "US", "admin1": "Texas", "population": 25000},
                   {"name": "Paris", "latitude": 48.85, "longitude": 2.35, "country": "France",
                    "country_code": "FR", "admin1": "Ile-de-France", "population": 2138551}]
        self.assertEqual(weather.pick_town(results, []).latitude, 48.9)
        self.assertEqual(weather.pick_town(results, ["texas"]).latitude, 33.7)
        self.assertIsNone(weather.pick_town(results, ["japan"]))

    def test_a_town_list_that_is_rubbish(self):
        for junk in (None, {}, "Paris", [None], [{"name": 5}], [{"name": "X"}],
                     [{"name": "X", "latitude": "a", "longitude": 1}]):
            self.assertIsNone(weather.pick_town(junk, []), junk)

    def test_a_towns_name_is_cleaned_before_it_is_spoken(self):
        spot = weather.pick_town([{"name": "Pa<b>ris</b>\n", "latitude": 48.85, "longitude": 2.35,
                                   "population": 1}], [])
        self.assertEqual(spot.name, "Pa b ris b")


class WhichDay(unittest.TestCase):
    def test_days(self):
        self.assertEqual(weather.day_of("", TODAY), TODAY)
        self.assertEqual(weather.day_of("today", TODAY), TODAY)
        self.assertEqual(weather.day_of("tomorrow", TODAY), TODAY + timedelta(days=1))

    def test_a_weekday_means_the_next_one(self):
        self.assertEqual(weather.day_of("thursday", TODAY), date(2026, 12, 17))
        self.assertEqual(weather.day_of("tuesday", TODAY), date(2026, 12, 22))

    def test_the_same_weekday_means_next_week(self):
        """Asked on a Wednesday, "on Wednesday" is the one coming, not today."""
        self.assertEqual(weather.day_of("wednesday", TODAY), date(2026, 12, 23))


if __name__ == "__main__":
    unittest.main()
