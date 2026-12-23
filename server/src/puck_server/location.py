"""Where the puck is, from its internet address: "where am I?", the time where it is, and the
place the model is told it's in, so "the weather here" searches the right town.

Away from home the server sees the puck's public address (what Tailscale Funnel forwards); at
home it is this machine's own, looked up without naming one. One HTTPS lookup per address, kept
12 hours (a failure 10 minutes; this machine's own no longer than it stays on the same network),
at ipwho.is, or ipapi.co if that fails. That sends the address
to the service and nothing else; PUCK_LOOKUPS=off turns it off with every other lookup. A place
from an address is approximate: where the network is registered, sometimes the provider's hub.
"""

import asyncio
import ipaddress
import logging
import re
import time
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from . import trace
from .lookup import read_json

log = logging.getLogger(__name__)

TTL_S = 12 * 3600
FAILED_TTL_S = 10 * 60
TIMEOUT_S = 4.0
_TEXT = re.compile(r"[^\w .,'()-]+")  # what a place name may hold, here and in the model's prompt


@dataclass(frozen=True)
class Place:
    city: str
    region: str
    country: str
    country_code: str
    timezone: str

    def spoken(self) -> str:
        """"Baltimore, Maryland" at home in the US, "Lyon, France" abroad."""
        parts = [self.city, self.region if self.country_code == "US" else self.country]
        return ", ".join(p for p in dict.fromkeys(parts) if p) or self.country

    def zone(self) -> ZoneInfo | None:
        try:
            return ZoneInfo(self.timezone) if self.timezone else None
        except (ZoneInfoNotFoundError, ValueError):
            return None

    def prompt_line(self) -> str:
        return (f"- The puck is in or near {self.spoken()} (from its internet address, so approximate). "
                "Use it for the weather, local time and what's nearby; never put it in a search about "
                "anything else.")


def public(ip: str | None) -> str:
    """The address to look up, or "" for this server's own (a private, Tailscale or odd one)."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return str(addr) if addr.is_global else ""


def _clean(value, limit: int = 60) -> str:
    return _TEXT.sub(" ", str(value or "")).strip()[:limit].strip() if isinstance(value, str) else ""


def _zone(name) -> str:
    name = name.get("id") if isinstance(name, dict) else name
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]+(?:/[A-Za-z0-9_+-]+){0,2}", name):
        return ""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ""
    return name


def parse_ipwhois(data) -> Place | None:
    if not isinstance(data, dict) or data.get("success") is not True:
        return None
    place = Place(_clean(data.get("city")), _clean(data.get("region")), _clean(data.get("country")),
                  _clean(data.get("country_code"), 2).upper(), _zone(data.get("timezone")))
    return place if place.city or place.country else None


def parse_ipapi(data) -> Place | None:
    if not isinstance(data, dict) or data.get("error"):
        return None
    place = Place(_clean(data.get("city")), _clean(data.get("region")), _clean(data.get("country_name")),
                  _clean(data.get("country_code"), 2).upper(), _zone(data.get("timezone")))
    return place if place.city or place.country else None


SERVICES = (("https://ipwho.is/{ip}", parse_ipwhois), ("https://ipapi.co/{ip}/json/", parse_ipapi))


class Locator:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._cache: dict[str, tuple[float, Place | None]] = {}
        self._pending: dict[str, asyncio.Future] = {}
        self._http: aiohttp.ClientSession | None = None

    def moved(self) -> None:
        """This machine is on another network now (announce.Keeper): its own place is to be looked up again, also when
        an answer is on its way. (A laptop taken to another town gave the first one's time for twelve hours,
        2026-12-22.)"""
        self._cache.pop("", None)
        self._pending.pop("", None)

    def known(self, ip: str | None) -> Place | None:
        """What's already known about this address, without asking anyone."""
        hit = self._cache.get(public(ip))
        return hit[1] if hit and time.monotonic() < hit[0] else None

    async def where(self, ip: str | None) -> Place | None:
        """The place behind an address (its own for a private one), or None if nobody can say.
        Never raises; one lookup at a time per address."""
        if not self.enabled:
            return None
        key = public(ip)
        hit = self._cache.get(key)
        if hit and time.monotonic() < hit[0]:
            return hit[1]
        if key in self._pending:
            return await asyncio.shield(self._pending[key])
        fut = asyncio.get_running_loop().create_future()
        self._pending[key] = fut
        try:
            place = await self._ask(key)
            if self._pending.get(key) is fut:   # (else it moved meanwhile: this may be where it was)
                self._cache[key] = (time.monotonic() + (TTL_S if place else FAILED_TTL_S), place)
            if len(self._cache) > 256:  # addresses come and go: keep it small
                self._cache.pop(next(iter(self._cache)))
            fut.set_result(place)
            return place
        except BaseException as e:
            fut.set_result(None)
            if isinstance(e, asyncio.CancelledError):
                raise
            return None
        finally:
            if self._pending.get(key) is fut:
                del self._pending[key]

    async def _ask(self, ip: str) -> Place | None:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S),
                                               headers={"User-Agent": "puck-server"})
        for url, parse in SERVICES:
            # What goes out: the watch's public address, to find the town it is in (Puck's own log, the rich log).
            log.info("asking %s where %s is", url.split("/")[2], ip)
            try:
                async with self._http.get(url.format(ip=ip).replace("//json", "/json"), allow_redirects=False) as r:
                    if r.status != 200:
                        trace.add("online", service=url.split("/")[2], sent=ip, error=f"HTTP {r.status}")
                        continue
                    place = parse(await read_json(r))
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                log.warning("location lookup at %s failed: %s", url.split("/")[2], e)
                trace.add("online", service=url.split("/")[2], sent=ip, error=type(e).__name__)
                continue
            trace.add("online", service=url.split("/")[2], sent=ip, answered=place.spoken() if place else "")
            if place is not None:
                log.info("the puck is near %s (%s)", place.spoken(), place.timezone or "no time zone")
                return place
        return None

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
