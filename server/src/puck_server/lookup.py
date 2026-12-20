"""Web lookups: a search service finds pages and sends back the passages about what was asked.

This is the only part of Puck that talks to the internet, and only the search words go out: no
audio, no notes, nothing else that was said. Two services that allow light use without an account
are tried in turn, as MCP tools over plain HTTPS: Exa (~0.3 s), then Parallel (~0.6 s), so one of
them being down, changed or rate limited only costs a moment. Both send back passages, so Puck
never opens a web page itself (that would mean fetching, from inside the LAN, any address a search
turns up).
"""

import asyncio
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

import aiohttp

from . import trace

log = logging.getLogger(__name__)

# How the model asks for a search: this, then the search words. Never spoken.
SEARCH = "SEARCH:"
MAX_QUERY_CHARS = 200
MAX_ANSWER_BYTES = 2_000_000  # a search answer is ~5-30 KB; never read an endless one
# A page is read line by line, and only as much of it as could ever be quoted: this runs on the
# event loop, where seconds of regex would stop the mic, the voice and a ringing timer.
MAX_PAGE_CHARS, MAX_PAGE_LINES, MAX_LINE_CHARS = 20_000, 600, 2_000
# How much of the results the model reads. Measured on real questions: this much answers them
# right, and each 1000 characters more only delays the first word by ~0.5 s.
PAGES = 3
CHARS_PER_PAGE = 600


class SearchFailed(RuntimeError):
    """No search service answered (offline, rate limited, or they changed)."""


class RateLimited(SearchFailed):
    """A service that says it has had enough of us for now (HTTP 429)."""


# A service that says it is rate limited is left alone this long. Exa's free allowance is by the day,
# and once it is spent every search asked it first all the same: 0.1 to 0.2 s each time, and the same
# warning under six answers in one day's report (2026-12-18), where a warning that mattered would
# have been the seventh. Asking again every quarter of an hour finds out when it is back.
RATE_LIMIT_REST_S = 900.0


class Page(NamedTuple):
    site: str       # "science.nasa.gov"
    title: str
    text: str       # the passages the service picked out of it
    date: str = ""  # when it was published ("2026-10-07"), if known
    near: float = 0.0   # found by what it means (meaning.py): how near, 0 to 1
    room: int = 0       # characters of it the model gets to see; 0: CHARS_PER_PAGE
    url: str = ""       # where it is (kept for Puck's own log and the rich log; the model is shown the site)


class Service(NamedTuple):
    name: str
    url: str
    tool: str
    arguments: Callable[[str], dict]
    pages: Callable[[dict], list[Page]]
    timeout_s: float


def _site(url: str) -> str:
    """Just the host, and only characters a host can have: it is shown to the model as the source,
    so a newline in it could forge a second source line."""
    m = re.match(r"https?://(?:www\.)?([A-Za-z0-9.\-]{1,80})", url.strip())
    return m[1].lower() if m else ""


def _date(value: object) -> str:
    m = re.match(r"\d{4}-\d{2}-\d{2}", value) if isinstance(value, str) else None
    return m[0] if m else ""


def _result_text(result: dict) -> str:
    parts = result.get("content")
    return "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)) if isinstance(parts, list) else ""


_EXA_PAGE = re.compile(r"Title: (?P<title>[^\n]*)\nURL: (?P<url>[^\n]*)\n(?:Published: (?P<date>[^\n]*)\n)?"
                       r"(?:Author: [^\n]*\n)?(?:(?:Highlights|Text):)?\s*(?P<text>.*)", re.S)


def _exa_pages(result: dict) -> list[Page]:
    """Exa answers in text: 'Title: ... URL: ... Highlights: ...' blocks with --- between them."""
    found = []
    for block in re.split(r"(?<!\n)\n+---\n+(?=Title: )", _result_text(result)):
        if (m := _EXA_PAGE.match(block.strip())) and (site := _site(m["url"])):
            found.append(Page(site, m["title"].strip(), m["text"].strip(), _date(m["date"]), url=m["url"].strip()[:500]))
    return found


def _parallel_arguments(query: str) -> dict:
    """A bare "the next solar eclipse" got solar panel companies: it wants a goal, and keywords."""
    keywords = re.sub(r"^(?:the|an?|if|whether|when|what|how|where|who)\s+", "", query, flags=re.I)
    return {"objective": f"Find the answer to this question: {query}",
            "search_queries": list(dict.fromkeys((keywords, query)))}


def _parallel_pages(result: dict) -> list[Page]:
    """Parallel answers in JSON: results with a url, title, publish_date and excerpts."""
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        data = json.loads(_result_text(result) or "{}")
    results = data.get("results") if isinstance(data, dict) else None
    found = []
    for r in results if isinstance(results, list) else []:
        if isinstance(r, dict) and (site := _site(str(r.get("url") or ""))):
            excerpts = r.get("excerpts") if isinstance(r.get("excerpts"), list) else []
            found.append(Page(site, str(r.get("title") or "").strip(), "\n".join(map(str, excerpts)).strip(),
                              _date(r.get("publish_date")), url=str(r.get("url") or "").strip()[:500]))
    return found


SERVICES = (
    Service("Exa", "https://mcp.exa.ai/mcp", "web_search_exa",
            lambda q: {"query": q, "objective": q, "numResults": 5}, _exa_pages, 3.0),
    Service("Parallel", "https://mcp.parallel.ai/mcp", "web_search", _parallel_arguments, _parallel_pages, 5.0),
)


def _tool_result(raw: str, content_type: str) -> dict:
    """The tool's result out of an MCP answer: JSON, or the same JSON in a server-sent event."""
    if "event-stream" in content_type:
        events = re.split(r"\r?\n\r?\n", raw)
        answers = ["\n".join(line[5:].strip() for line in e.splitlines() if line.startswith("data:")) for e in events]
    else:
        answers = [raw]
    for answer in answers:
        try:
            obj = json.loads(answer)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("id") == 1:
            result = obj.get("result")
            if not isinstance(result, dict) or result.get("isError"):
                raise SearchFailed(f"it refused: {json.dumps(obj.get('error') or result)[:200]}")
            return result
    raise SearchFailed(f"no result in its answer: {raw[:120]!r}")


class Web:
    def __init__(self, services: tuple[Service, ...] = SERVICES) -> None:
        self.services = services
        self._http: aiohttp.ClientSession | None = None
        self._closed = False
        self._resting: dict[str, float] = {}   # service name -> when to ask it again (time.monotonic)

    async def close(self) -> None:
        self._closed = True
        if self._http is not None and not self._http.closed:
            await self._http.close()

    async def search(self, query: str) -> list[Page]:
        """Pages about `query`, best first; [] when nothing was found. Raises SearchFailed when no
        service answered."""
        answered = False
        # The resting ones are a last resort, and in this same search: with the only one awake refusing too,
        # the search used to fail and the next one asked everybody (seen in the second review).
        awake = [s for s in self.services if time.monotonic() >= self._resting.get(s.name, 0.0)]
        asleep = [s for s in self.services if s not in awake]
        for service in [*awake, *asleep]:
            if service is (asleep[0] if asleep else None) and answered:
                break   # somebody awake answered: the resting are left to rest
            t0 = time.monotonic()
            try:
                pages = [p for p in service.pages(await self._call(service, query)) if p.text]
            except RateLimited as e:
                self._resting[service.name] = time.monotonic() + RATE_LIMIT_REST_S
                log.warning("%s is rate limited: not asking it first for %d minutes (%s)", service.name,
                            RATE_LIMIT_REST_S // 60, str(e)[:120])
                trace.add("search", service=service.name, query=query, error=f"rate limited: {str(e)[:200]}",
                          seconds=round(time.monotonic() - t0, 2))
                continue
            except Exception as e:  # whatever one service does, the other still gets its turn
                log.warning("%s couldn't search after %.1fs: %s: %s", service.name, time.monotonic() - t0,
                            type(e).__name__, str(e)[:120])
                trace.add("search", service=service.name, query=query, error=f"{type(e).__name__}: {str(e)[:200]}",
                          seconds=round(time.monotonic() - t0, 2))
                continue
            log.info("searched %s for %r: %d pages in %.2fs (%s)", service.name, query, len(pages),
                     time.monotonic() - t0, ", ".join(p.site for p in pages[:PAGES]))
            # Every page that came back, where it is and what it is called: "it searched" said nothing about what
            # it found, or why your own page wasn't among it (2026-12-20). In Puck's own log, not the journal's.
            for i, p in enumerate(pages, 1):
                log.info("  page %d: %s (%s)%s", i, p.url or p.site, p.title[:120], f", {p.date}" if p.date else "")
            trace.add("search", service=service.name, query=query, seconds=round(time.monotonic() - t0, 2),
                      pages=[{"url": p.url, "site": p.site, "title": p.title, "date": p.date, "text": p.text}
                             for p in pages])
            answered = True
            # (one that answers is awake again. Left resting after a single refusal, the second service kept
            # "everyone is resting" true for a quarter of an hour, and the first was asked, and warned, every time)
            self._resting.pop(service.name, None)
            if pages:
                return pages
        if not answered:
            raise SearchFailed("no search service answered")
        return []

    async def _call(self, service: Service, query: str) -> dict:
        if self._closed:
            raise SearchFailed("the server is shutting down")
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": service.tool, "arguments": service.arguments(query)}}
        async with self._http.post(service.url, json=body, allow_redirects=False,
                                   headers={"Accept": "application/json, text/event-stream"},
                                   timeout=aiohttp.ClientTimeout(total=service.timeout_s)) as resp:
            raw = bytearray()
            async for chunk in resp.content.iter_chunked(64 * 1024):
                raw += chunk
                if len(raw) > MAX_ANSWER_BYTES:
                    raise SearchFailed("its answer is too long")
            text = raw.decode("utf-8", "replace")
            if resp.status == 429:
                raise RateLimited(f"HTTP 429: {text[:120]!r}")
            if resp.status != 200:
                raise SearchFailed(f"HTTP {resp.status}: {text[:120]!r}")
            return _tool_result(text, resp.headers.get("Content-Type", ""))


async def read_json(resp: aiohttp.ClientResponse, most: int = 512 * 1024):
    """A web service's JSON answer, up to a size: a packed one, or one that never ends, took all the memory
    and the event loop with it. ValueError for anything else."""
    raw = bytearray()
    async for chunk in resp.content.iter_chunked(64 * 1024):
        raw += chunk
        if len(raw) > most:
            raise ValueError("its answer is too long")
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except RecursionError:
        raise ValueError("its answer is nested too deep") from None


# ---- what the model gets to read -------------------------------------------------------------

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_NEXT = re.compile(r"\b(?:next|upcoming|coming)\b", re.I)
_YEAR = re.compile(rf"\s*\b(?:{_MONTH}\s+)?20\d\d\b", re.I)
_DATE = re.compile(rf"\b(?:(?P<m1>{_MONTH})\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y1>20\d\d)|"
                   rf"(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m2>{_MONTH}),?\s+(?P<y2>20\d\d)|"
                   r"(?P<y3>20\d\d)-(?P<m3>\d\d)-(?P<d3>\d\d))\b", re.I)


def asks_for_next(text: str) -> bool:
    return bool(_NEXT.search(text))


def without_year(query: str) -> str:
    """For the next of something: "next solar eclipse 2026" finds 2026's, even in December."""
    return _YEAR.sub("", query).strip() or query


def mark_past(text: str, today: date) -> str:
    """"August 12, 2026" -> "August 12, 2026 (already past)". The model knows today's date but can't
    be trusted to compare: it gave last summer's eclipse as the next one."""
    def mark(m: re.Match) -> str:
        n = "1" if m["m1"] else "2" if m["m2"] else "3"
        month = m["m" + n]
        month = int(month) if n == "3" else "jan feb mar apr may jun jul aug sep oct nov dec".split().index(month[:3].lower()) + 1
        try:
            past = date(int(m["y" + n]), month, int(m["d" + n])) < today
        except ValueError:  # February 30
            return m[0]
        return f"{m[0]} (already past)" if past else m[0]
    return _DATE.sub(mark, text)


_COMMON = set("the and for are was were has have had what when where which who whom why how does did can could "
              "will would should with from that this these those there their its about into than then them you your "
              "not but all any get got much many".split())


def keywords(text: str) -> set[str]:
    """Words worth matching: lowercase, without plurals' s, common words or stray letters."""
    words = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", text.lower())}
    return {w for w in words - _COMMON if len(w) > 2 or any(c.isdigit() for c in w)}


_MARKUP = [(re.compile(p), r) for p, r in [
    (r"!\[[^\[\]\n]{0,200}\]\([^()\s]{0,400}\)", " "),      # images
    (r"\[([^\[\]\n]{0,200})\]\([^()\s]{0,400}\)", r"\1"),  # [label](url) -> label
    (r"\\(?=[^\w\s])", ""),                 # markdown's escapes: "30\.07"
    # 10<sup>6</sup> cells is 10^6, never 106 — in any of the shapes a page writes it
    (r"(?is)\s*<sup\b[^>]{0,200}>\s*(?:<[^>]{0,80}>\s*){0,3}([-−+]?\d{1,4})\s*(?:</[^>]{0,80}>\s*){0,3}</sup>",
     r"^\1"),
    (r"</?[a-zA-Z][^>]{0,80}>", ""),         # other tags
    (r"\*\*|__", ""),
    (r"^ {0,8}#{1,6} +", ""),                  # heading marks
]]


def _lines(text: str) -> list[str]:
    """A page's text as short lines: no markup, link targets, table rules or blank lines, and long
    paragraphs split into sentences (never inside "Feb. 6, 2027"). The markup rules run on one line
    at a time: on a whole page, a long run of spaces or newlines took tens of seconds."""
    out: list[str] = []
    for line in text[:MAX_PAGE_CHARS].splitlines():
        line = line[:MAX_LINE_CHARS]
        for pattern, repl in _MARKUP:
            line = pattern.sub(repl, line)
        line = " ".join(line.split())
        if not re.search(r"\w", line):
            continue  # "| --- | --- |", "...", "***"
        out += re.split(r"(?<=[a-z)%]{2}[.!?])\s+(?=[A-Z])", line) if len(line) > 250 else [line]
        if len(out) >= MAX_PAGE_LINES:
            break
    return out


def best_part(text: str, about: set[str], budget: int) -> str:
    """The stretch of a page, up to `budget` characters, that says the most about what was asked:
    words that are rare on the page count for more, and lines with numbers for a little (that's
    where the recipe is, not in the introduction to it). One stretch, beginning where something
    matches: "Tomorrow" is no use without the forecast under it. The start if nothing stands out."""
    lines = _lines(text)
    hits = [about & keywords(line) for line in lines]
    numbers = [bool(re.search(r"\d", line)) for line in lines]
    common = Counter(word for h in hits for word in h)
    begin, end, used, best = 0, 0, 0, -1.0
    for start in range(len(lines)):
        if start and not hits[start] and not numbers[start]:
            continue
        stop, size, seen = start, 0, set()
        while stop < len(lines) and (stop == start or size + len(lines[stop]) < budget):
            size += len(lines[stop]) + 1
            seen |= hits[stop]
            stop += 1
        score = sum(1 / common[word] for word in seen) + min(0.5, 0.05 * sum(numbers[start:stop]))
        if score > best + 1e-9:
            begin, end, used, best = start, stop, size, score
    while begin and used + len(lines[begin - 1]) < budget:  # near the end of the page: some of what's before
        begin -= 1
        used += len(lines[begin]) + 1
    return "\n".join(lines[begin:end])[:budget]


def brief(pages: list[Page], query: str, today: date | None = None, most: int = PAGES) -> str:
    """The results as the model reads them: where each is from, and the part that matters. With
    `today` (they asked for the next of something), past dates are marked."""
    about = keywords(query)
    parts = []
    for page in pages[:most]:
        where = page.site + (f", {page.date}" if page.date else "")
        # What's in the title, the whole page is about: the other words find the right part of it.
        part = best_part(page.text, about - keywords(page.title) or about, page.room or CHARS_PER_PAGE)
        parts.append(f"From {where}: {page.title[:100]}\n{mark_past(part, today) if today else part}")
    return "\n\n".join(parts)
