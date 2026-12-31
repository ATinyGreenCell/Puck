"""The weather, from a forecast service instead of a web search.

"What's the weather like?" was asked five times on 2026-12-13 and failed three times: a search engine
finds pages about the weather, not the weather. Open-Meteo answers with numbers, without a key or an
account, for anywhere on earth.

What goes out: a latitude and a longitude rounded to a tenth of a degree (about 11 km: the town, never
the house), or the name of a town they asked about. Nothing they said, nothing about who asks.
PUCK_LOOKUPS=off turns it off with every other lookup. Open-Meteo asks to be named, so Puck names it.
"""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import aiohttp

from . import trace
from .lookup import read_json

log = logging.getLogger(__name__)

FORECAST = "https://api.open-meteo.com/v1/forecast"
TOWNS = "https://geocoding-api.open-meteo.com/v1/search"
TTL_S = 10 * 60
TIMEOUT_S = 5.0
DAYS = 9                      # today and a week ("on Sunday", said on a Sunday, is the next one), and the midnight that ends it
LIKELY = 50                   # percent: from here on an hour counts as rain
NIGHT_FROM, NIGHT_TO = 18, 7  # "tonight" goes on past midnight
NIGHT_LATE = 5                # asked before this hour, it is what is left of this night
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_FAHRENHEIT = {"US", "BS", "BZ", "KY", "LR", "PW", "FM", "MH"}   # where the forecast is in Fahrenheit
_MPH = _FAHRENHEIT | {"GB"}

# The WMO's weather codes, as Open-Meteo gives them
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy with frost",
       51: "drizzling lightly", 53: "drizzling", 55: "drizzling heavily", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "raining lightly", 63: "raining", 65: "raining heavily", 66: "freezing rain", 67: "freezing rain",
       71: "snowing lightly", 73: "snowing", 75: "snowing heavily", 77: "snowing lightly",
       80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}
# The same over a whole day: "tomorrow: raining" isn't how anyone says it
DAY_SKY = {51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
           71: "light snow", 73: "snow", 75: "heavy snow", 77: "light snow", 45: "fog", 48: "freezing fog"}
_SNOW = {71, 73, 75, 77, 85, 86}
_WET = set(range(51, 100))


class NoWeather(RuntimeError):
    """Nobody could say."""


@dataclass(frozen=True)
class Spot:
    """Where the weather is wanted. `name` is how it's said."""
    name: str
    latitude: float
    longitude: float


def _number(value, low: float, high: float) -> float | None:
    """A finite number in range, or None: what a service sends is never trusted to be one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return None   # (a NaN fails the comparison too)
    return float(value)


def rounded(latitude, longitude) -> tuple[float, float] | None:
    """To a tenth of a degree, the only form in which a position leaves this machine."""
    lat, lon = _number(latitude, -90, 90), _number(longitude, -180, 180)
    return None if lat is None or lon is None else (round(lat, 1), round(lon, 1))


def pick_town(results, qualifiers: list[str]) -> Spot | None:
    """The biggest town by that name that fits the rest of what they said ("Paris" "Texas")."""
    best, most = None, -1.0
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            continue
        where = rounded(r.get("latitude"), r.get("longitude"))
        around = " ".join(str(r.get(k) or "") for k in ("country", "country_code", "admin1", "admin2")).lower()
        if where is None or not all(q in around for q in qualifiers):
            continue
        people = _number(r.get("population"), 0, 1e9) or 0.0
        if people > most:
            name = re.sub(r"[^\w .,'()-]+", " ", r["name"]).strip()[:60]
            best, most = Spot(name, *where), people
    return best


# ---- which day, and what Puck says ----------------------------------------------------------

def day_of(when: str, today: date) -> date | None:
    """The day they mean, or None for one further off than a forecast reaches."""
    if when in ("", "now", "today", "tonight"):
        return today
    if when == "tomorrow":
        return today + timedelta(days=1)
    if when in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(when) - today.weekday()) % 7 or 7)
    return None


def _row(data: dict, part: str, i: int) -> dict:
    """One hour or day out of Open-Meteo's columns."""
    block = data.get(part)
    if not isinstance(block, dict):
        return {}
    return {k: v[i] for k, v in block.items() if isinstance(v, list) and i < len(v)}


def _index(data: dict, part: str, starts: str) -> int | None:
    times = (data.get(part) or {}).get("time") if isinstance(data.get(part), dict) else None
    return next((i for i, t in enumerate(times) if isinstance(t, str) and t.startswith(starts)), None) \
        if isinstance(times, list) else None


def _degrees(value) -> str | None:
    n = _number(value, -150, 150)
    if n is None:
        return None
    n = round(n)
    return f"minus {-n}" if n < 0 else str(n)


def _clock(hour: int) -> str:
    return "midnight" if hour == 0 else "noon" if hour == 12 else f"{hour % 12} {'AM' if hour < 12 else 'PM'}"


# What Open-Meteo stamps with the END of the hour it is for: "a rain code at 14:00 reflects precipitation accumulated from
# 13:00 to 14:00". The temperature is that of the stamp itself.
_STAMPED_AT_THE_END = ("precipitation_probability", "weather_code")


def _hours(data: dict, day: date, first: int, last: int) -> list[tuple[int, dict]]:
    """Each of these hours, with the temperature it begins with, and the rain and the sky that are for it: those stand in
    the next hour's entry, and the ones for 11 PM at 00:00 tomorrow. Rain was told an hour late (2026-12-31)."""
    out = []
    for hour in range(first, last + 1):
        begins = datetime(day.year, day.month, day.day, hour)
        own, after = (_index(data, "hourly", f"{t:%Y-%m-%dT%H}") for t in (begins, begins + timedelta(hours=1)))
        if own is not None:
            falls = {} if after is None else _row(data, "hourly", after)
            out.append((hour, _row(data, "hourly", own) | {key: falls.get(key) for key in _STAMPED_AT_THE_END}))
    return out


def _day(data: dict, i: int, day: date) -> dict:
    """A day's row, with the chance of rain and the sky of its own hours. The service's are the most of what is stamped 00:00
    to 23:00: the last hour of the day before is in them, and the day's own last hour isn't."""
    row, hours = _row(data, "daily", i), _hours(data, day, 0, 23)
    for name, key in (("precipitation_probability_max", "precipitation_probability"), ("weather_code", "weather_code")):
        if its := [n for _, r in hours if (n := _number(r.get(key), 0, 100)) is not None]:
            row[name] = max(its)
    return row


def _night(data: dict, day: date, now_hour: int) -> list[tuple[int, dict]]:
    """Tonight's hours, those after midnight too: the frost and the rain of a night mostly come then, and it was told
    up to eleven (an audit, 2026-12-22)."""
    if now_hour < NIGHT_LATE:
        return _hours(data, day, now_hour, NIGHT_TO - 1)
    return _hours(data, day, max(NIGHT_FROM, now_hour), 23) + _hours(data, day + timedelta(days=1), 0, NIGHT_TO - 1)


def _wet_spell(hours: list[tuple[int, dict]]) -> tuple[str, int, int] | None:
    """("rain", 3, 6): the first run of hours in which it is more likely wet than dry, as places in the list (a night's
    hours go on past midnight)."""
    start = end = None
    snow = False
    for i, (_, row) in enumerate(hours):
        if (_number(row.get("precipitation_probability"), 0, 100) or 0) >= LIKELY:
            start, end = i if start is None else start, i
            snow = snow or row.get("weather_code") in _SNOW
        elif start is not None:
            break
    return None if start is None else ("snow" if snow else "rain", start, end)


def _say_wet(hours: list[tuple[int, dict]], now_hour: int | None = None, rest: str = "day") -> str | None:
    """now_hour: the hour it is there, when these hours begin with it. rest: of what they are the rest."""
    spell = _wet_spell(hours)
    if spell is None:
        return None
    what, start, end = spell
    until, to_the_end = _clock((hours[end][0] + 1) % 24), end == len(hours) - 1
    if start == 0 and hours[0][0] == now_hour:
        return f"{what} for the rest of the {rest}" if to_the_end else f"{what} until about {until}"
    if to_the_end:
        return f"{what} likely from about {_clock(hours[start][0])} on"
    return f"{what} likely from about {_clock(hours[start][0])} to {until}"


def _sky(code, day: bool = False) -> str | None:
    code = int(code) if isinstance(code, (int, float)) and not isinstance(code, bool) and code == code else None
    return (DAY_SKY.get(code) if day else None) or SKY.get(code)


def _high_low(row: dict) -> str | None:
    high, low = _degrees(row.get("temperature_2m_max")), _degrees(row.get("temperature_2m_min"))
    return f"a high of {high} and a low of {low}" if high and low else None


def _say_whether(asked: str, spans: list[list[tuple[int, dict]]], chance: float | None, where: str, on: str,
                 now_hour: int | None = None, asks_now: bool = False) -> str:
    """Yes or no to what they asked: "rain", "snow" or "dry". All three used to be answered as "will it rain":
    "Will it be dry tomorrow?" got "Yes: rain likely", and "Will it snow?" a yes for rain (an audit, 2026-12-22).
    spans: the hours to look at, a span after the other. asks_now: they asked about this moment, or the next hour."""
    # (what they asked about first: rain in the morning is no answer to whether it snows in the evening)
    only = [] if asked == "dry" else [
        [(h, r if (r.get("weather_code") in _SNOW) == (asked == "snow") else {}) for h, r in span] for span in spans]
    if hours := next((h for h in only + spans if _wet_spell(h)), None):
        falls, start, _ = _wet_spell(hours)
        yes = "No" if asked == "dry" else "Yes" if asked == falls else f"{falls.capitalize()} rather than {asked}"
        if asks_now and start:   # it comes later
            yes = "For now, yes" if asked == "dry" else "Not right now"
        wet = _say_wet(hours, now_hour, "night" if on == "tonight" else "day")
        day = "" if on in ("today", "tonight") else ", tomorrow" if on == "tomorrow" else " " + on
        return f"{yes}: Open-Meteo has {wet} in {where}{day}."
    if chance is None:
        raise NoWeather("no chance of rain in the answer")
    if chance < 20:
        return (f"{'Yes' if asked == 'dry' else 'No'}, it looks dry in {where} "
                f"{'for the rest of today' if on == 'today' else on}, says Open-Meteo.")
    probably = "Probably" if (chance >= LIKELY) != (asked == "dry") else "Probably not"
    it = {"rain": "it", "snow": "rain or snow", "dry": "rain"}[asked]
    return f"{probably}: Open-Meteo gives {it} a {round(chance)} percent chance in {where} {on}."


def say(data: dict, where: str, what: str = "", when: str = "", now: datetime | None = None) -> str:
    """One or two spoken sentences. `what`: "", "rain", "snow", "dry", "wind" or "sun"; `when`: "now", "tonight",
    "tomorrow", a weekday, or "week". Raises NoWeather when the answer isn't in there."""
    current = data.get("current") if isinstance(data.get("current"), dict) else {}
    local = now or datetime.now()
    if isinstance(current.get("time"), str):   # the clock there, not here
        try:
            local = datetime.fromisoformat(current["time"])
        except ValueError:
            pass
    today = local.date()
    if when == "weekend":   # both days of it, or what is left
        left = {5: ("today", "tomorrow"), 6: ("today",)}.get(today.weekday(), ("saturday", "sunday"))
        return " ".join(say(data, where, what=what, when=day, now=now) for day in left)
    if when == "week":
        return _say_week(data, where, today, local.hour)
    day = day_of(when, today)
    i = _index(data, "daily", day.isoformat()) if day else None
    if i is None:
        raise NoWeather("that day isn't in the forecast")
    row = _day(data, i, day)
    name = {today: "Today", today + timedelta(days=1): "Tomorrow"}.get(day, f"{day:%A}")
    here = day == today
    if asks_now := when == "now" and what in ("rain", "snow", "dry"):
        when = "today" if NIGHT_LATE <= local.hour < NIGHT_FROM else "tonight"   # (the next hour may be past midnight)
    hours = _night(data, day, local.hour) if when == "tonight" else _hours(data, day, local.hour if here else 7, 23)
    if what == "sun":
        return _say_sun(row, where, name)
    if what in ("rain", "snow", "dry"):
        chance = _number(row.get("precipitation_probability_max"), 0, 100)
        if here:   # what is left of today, not the rain that has already fallen
            chances = [_number(r.get("precipitation_probability"), 0, 100) for _, r in hours]
            chance = max((n for n in chances if n is not None), default=chance)
            if hours and hours[0][0] == local.hour and current.get("weather_code") in _WET:
                # It is falling, whatever the chance was
                hours[0] = (local.hour, {"precipitation_probability": 100, "weather_code": current["weather_code"]})
        # Another day's small hours too, when the day itself is dry: rain until seven was "Probably not: ... a
        # 95 percent chance" (2026-12-22)
        spans = [hours] if here else [hours, _hours(data, day, 0, 23)]
        on = "tonight" if when == "tonight" else "today" if here else "tomorrow" if name == "Tomorrow" else f"on {name}"
        return _say_whether(what, spans, chance, where, on, local.hour if here else None, asks_now)
    if here and when != "tonight":
        return _say_now(current, row, where, what, _say_wet(hours, local.hour))
    if when == "tonight":
        lows = [n for _, r in hours if (n := _number(r.get("temperature_2m"), -150, 150)) is not None]
        if not lows:
            raise NoWeather("no hours tonight")
        sky = _sky(hours[len(hours) // 2][1].get("weather_code"), day=True)
        wet = _say_wet(hours, local.hour, "night")
        return f"Tonight in {where}, Open-Meteo has {sky + ', ' if sky else ''}down to {_degrees(min(lows))} degrees{', with ' + wet if wet else ''}."
    sky, temps = _sky(row.get("weather_code"), day=True), _high_low(row)
    if not temps:
        raise NoWeather("no temperatures for that day")
    wet = _say_wet(hours)
    wind = _windy(row, data)
    extra = f", with {wet}" if wet else ""
    return f"{name} in {where}, Open-Meteo has {sky + ', ' if sky else ''}{temps}{extra}.{' ' + wind if wind else ''}"


def _windy(row: dict, data: dict, always: bool = False) -> str:
    units = data.get("daily_units") if isinstance(data.get("daily_units"), dict) else {}
    mph = "mp" in str(units.get("wind_gusts_10m_max") or "")
    gusts = _number(row.get("wind_gusts_10m_max"), 0, 500)
    if gusts is None or not (always or gusts >= (35 if mph else 55)):
        return ""
    return f"Gusts up to {round(gusts)} {'miles' if mph else 'kilometres'} an hour."


def _say_now(current: dict, row: dict, where: str, what: str, wet: str | None) -> str:
    temp = _degrees(current.get("temperature_2m"))
    if temp is None:
        raise NoWeather("no temperature in the answer")
    sky = _sky(current.get("weather_code"))
    feels, real = _number(current.get("apparent_temperature"), -150, 150), _number(current.get("temperature_2m"), -150, 150)
    like = f", and feels like {_degrees(feels)}" if feels is not None and abs(feels - real) >= 4 else ""
    if what == "wind":
        speed = _number(current.get("wind_speed_10m"), 0, 500)
        if speed is None:
            raise NoWeather("no wind in the answer")
        mph = current.get("_mph")
        return f"Open-Meteo has the wind at {round(speed)} {'miles' if mph else 'kilometres'} an hour in {where}, and it's {temp} degrees."
    temps = _high_low(row)
    first = f"Open-Meteo has {where} at {temp} degrees{' and ' + sky if sky else ''}{like}."
    rest = " and ".join(p for p in (temps, wet) if p)
    return f"{first} Today, {rest}." if rest else first


def _say_week(data: dict, where: str, today: date, now_hour: int = 0) -> str:
    """The days that stand out, not seven forecasts in a row. Today counts as wet only if the
    hours still to come are: rain that has already fallen is not a forecast."""
    days = []
    for n in range(7):
        day = today + timedelta(days=n)
        if (i := _index(data, "daily", day.isoformat())) is None:
            continue
        row = _day(data, i, day)
        high, low = _number(row.get("temperature_2m_max"), -150, 150), _number(row.get("temperature_2m_min"), -150, 150)
        chance = _number(row.get("precipitation_probability_max"), 0, 100) or 0
        if day == today:
            chance = max((_number(r.get("precipitation_probability"), 0, 100) or 0
                          for _, r in _hours(data, day, now_hour, 23)), default=chance)
        if high is not None and low is not None:
            days.append((day, high, low, chance, row.get("weather_code") in _SNOW))
    if len(days) < 3:
        raise NoWeather("not enough days in the answer")
    wet = [("today" if d == today else f"{d:%A}", snow) for d, _, _, chance, snow in days if chance >= LIKELY]
    warmest, coldest = max(days, key=lambda d: d[1]), min(days, key=lambda d: d[2])
    rain = "dry all week" if not wet else "wet most days" if len(wet) > 4 else ", ".join(
        f"{falls} likely " + (on[0] if len(on) == 1 else ", ".join(on[:-1]) + " and " + on[-1])
        for falls, is_snow in (("rain", False), ("snow", True)) if (on := [d for d, snow in wet if snow == is_snow]))
    name = lambda d: "today" if d == today else f"{d:%A}"
    return (f"The next seven days in {where}, says Open-Meteo: {rain}. Warmest {name(warmest[0])} at {_degrees(warmest[1])}, "
            f"coldest {name(coldest[0])} at {_degrees(coldest[2])}.")


def _say_sun(row: dict, where: str, name: str) -> str:
    said = {}
    for key in ("sunrise", "sunset"):
        try:
            t = datetime.fromisoformat(str(row.get(key)))
        except ValueError:
            raise NoWeather("no sunrise or sunset in the answer") from None
        said[key] = f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"
    return f"{name} in {where}, the sun rises at {said['sunrise']} and sets at {said['sunset']}."


# ---- asking the service ---------------------------------------------------------------------

class Weather:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._http: aiohttp.ClientSession | None = None

    async def _get(self, url: str, params: dict):
        key = (url, tuple(sorted(params.items())))
        hit = self._cache.get(key)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
                                               headers={"User-Agent": "puck-server"})
        # What goes out, in Puck's own log and the rich log: a place, as a name or a point on the map.
        log.info("asking %s for %s", url.split("/")[2], params)
        try:
            async with self._http.get(url, params=params, allow_redirects=False) as r:
                if r.status != 200:
                    raise NoWeather(f"{url.split('/')[2]} answered {r.status}")
                data = await read_json(r)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            trace.add("online", service=url.split("/")[2], sent=params, error=type(e).__name__)
            raise NoWeather(f"{url.split('/')[2]}: {type(e).__name__}") from e
        trace.add("online", service=url.split("/")[2], sent=params, answered=bool(data))
        if not isinstance(data, dict):
            raise NoWeather("not an answer")
        self._cache[key] = (time.monotonic() + TTL_S, data)
        if len(self._cache) > 64:
            self._cache.pop(next(iter(self._cache)))
        return data

    async def find(self, name: str) -> Spot | None:
        """A town by what they called it: "paris", "paris texas", "salt lake city"."""
        words = re.sub(r"[^\w '-]+", " ", name.lower()).split()[:6]
        for i in range(len(words), max(0, len(words) - 3), -1):
            data = await self._get(TOWNS, {"name": " ".join(words[:i]), "count": 10, "language": "en", "format": "json"})
            if (spot := pick_town(data.get("results"), words[i:])) is not None:
                return spot
        return None

    async def at(self, spot: Spot, country_code: str = "", celsius: bool | None = None) -> dict:
        """The forecast there, in the units of the country it is asked from."""
        warm_in_f = country_code in _FAHRENHEIT if celsius is None else not celsius
        mph = country_code in _MPH
        lat, lon = rounded(spot.latitude, spot.longitude)
        data = await self._get(FORECAST, {
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": DAYS,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
                     "wind_gusts_10m_max,sunrise,sunset",
            "temperature_unit": "fahrenheit" if warm_in_f else "celsius",
            "wind_speed_unit": "mph" if mph else "kmh"})
        if isinstance(data.get("current"), dict):
            data["current"]["_mph"] = mph
        return data

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
