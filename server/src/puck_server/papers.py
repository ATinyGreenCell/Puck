"""Finding a paper and getting it to the user: "send me the paper on X", "send me that paper".

Two free, keyless catalogues are asked, in turn:

- **OpenAlex** (api.openalex.org) indexes most of the literature and says, per work, whether a
  legally free copy exists and where (`best_oa_location`, `open_access.oa_url`).
- **Europe PMC** (ebi.ac.uk) covers the life sciences, and knows PubMed Central, where NIH-funded
  author manuscripts live.

Neither is sent anything but the search words: no name, no email, no address. (Both offer a
"polite pool" in exchange for an email address; the user's email is theirs, so this asks neither.)

Only copies the publisher or the author put out free are downloaded: an open-access article, a
PubMed Central copy, an author manuscript, a preprint. When a paper is paywalled, Puck says so
and sends the link to its page, which is what a library proxy or an interlibrary loan starts
from. Puck does not go around a paywall, and it doesn't use a site that hosts papers without
their publishers' permission.

Everything fetched is treated as hostile: bounded reads, no redirects to anywhere but the handful
of hosts asked, no file written outside the papers folder, and PDFs checked to be PDFs.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import aiohttp

from . import pdftext, trace

log = logging.getLogger(__name__)


async def public_address(host: str) -> str | None:
    """The address `host` resolves to, if every one of them is out on the internet.

    Journals are spread over hundreds of hosts, so which PDF may be fetched can't be a list of
    names. It can be this: the server sits on the lab's LAN, and the addresses come from a web
    service, so a reply pointing at 127.0.0.1, 192.168.1.x or a cloud metadata address would make
    Puck fetch from inside the network on a stranger's say-so. Every address the name gives must
    be a public one, and each redirect is checked again.
    """
    import ipaddress
    import socket
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return None
    addresses = {info[4][0] for info in infos}
    if not addresses:
        return None
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%")[0])
        except ValueError:
            return None
        if not ip.is_global or ip.is_multicast:
            return None
    return next(iter(addresses))

OPENALEX = "https://api.openalex.org/works"
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
# Puck's own name, nothing about the user. (A generic client name is what to send when a service
# asks automated clients to identify themselves.)
USER_AGENT = "PuckOS/1.0 (lab assistant; +https://github.com/78/xiaozhi-esp32)"

SEARCH_TIMEOUT_S = 12.0
DOWNLOAD_TIMEOUT_S = 60.0
MAX_PDF_BYTES = 60 * 1024 * 1024
# The words of the paper, written beside it so that a question can find them. A paper that is only a
# link is a paper nobody here can read: on 2026-12-17 Puck was answering a question about a method out
# of 600 characters of a search result while the paper's methods section sat unopened.
READ_TIMEOUT_S = 60.0         # by pdftotext, from poppler (pdftext.program)
MAX_PAPER_CHARS = 400_000     # about 150 pages of text; the search reads what it needs of it
MAX_ANSWER_BYTES = 4 * 1024 * 1024
MAX_QUERY_CHARS = 300
RESULTS = 5

MAX_REDIRECTS = 4
_TAG = re.compile(r"</?(?:i|b|em|strong|sub|sup|sc|scp|u|span|p|title|mml:\w+)\b[^<>]{0,200}>", re.I)  # in titles


# Common names the catalogues index badly. A common name alone can find papers about another
# plant altogether; the scientific name alongside it finds the right ones. Only names worth the
# risk of widening a search: a lab bench's everyday vocabulary.
ALSO_CALLED = {
    "thale cress": "Arabidopsis thaliana",
    "baker's yeast": "Saccharomyces cerevisiae",
    "fruit fly": "Drosophila",
    "e coli": "Escherichia coli",
    "tobacco": "Nicotiana",
}
# Words that start a request but say nothing about the paper ("the paper ON root hairs").
_LEADING = re.compile(r"^(?:on|about|for|regarding|re|covering|concerning|of|to do with|related to|"
                      r"that covers|which covers|dealing with)\b[\s,:-]*", re.I)
_STOPWORDS = frozenset("a an the of in on for and or with to from by at is are was were be been "
                       "this that these those paper papers article study "
                       "as it its we us he do does if so no not up et al".split())
_A_YEAR = re.compile(r"(?<!\d)(?:1[89]|20)\d\d(?!\d)")
SURE = 0.5   # relevance: no more of what they asked for than this, and Puck says "the closest I found"


def search_words(asked: str) -> str:
    """What to send to the catalogues: the request with its leading "on" gone, and any common
    name they index badly joined by its scientific one."""
    query = _LEADING.sub("", _clean(asked, MAX_QUERY_CHARS)).strip()
    lowered = query.lower()
    for common, proper in ALSO_CALLED.items():
        if common in lowered and proper.lower() not in lowered:
            query = f"{query} {proper}"
    return query.strip()


def _keywords(text: str) -> set[str]:
    """(Words of two letters as well, Li and Wu write papers; and without accents, Müller is Muller in a catalogue.)"""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z]{2,}", plain) if w not in _STOPWORDS}


def relevance(paper: Paper, asked: str) -> float:
    """How much of what they asked for the paper has: in its title, or in who wrote it and when. A paper that
    shares none of their words is the wrong paper, however free it is. Only the title counted at first: "the Mullis
    1987 paper" was a guideline on falls in hospitals, and the paper on Arabidopsis thaliana lost to a painted thale cress, a
    name search_words had put in itself (an audit, 2026-12-22)."""
    title, left = _keywords(paper.title), asked.lower()
    wanted, had = 0, 0.0
    for common, proper in ALSO_CALLED.items():
        if common in left or proper.lower() in left:   # one thing, by either of its names
            left = left.replace(common, " ").replace(proper.lower(), " ")
            wanted += 1
            had += max(len(names & title) / len(names) for names in (_keywords(common), _keywords(proper)))
    words, years = _keywords(left), set(_A_YEAR.findall(left))
    wanted += len(words) + len(years)
    had += len(words & (title | _keywords(" ".join(paper.authors)))) + (str(paper.year) in years)
    return had / wanted if wanted else 0.0


class PaperTrouble(RuntimeError):
    """Nothing answered, or nothing could be made of what did."""


@dataclass
class Paper:
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    journal: str = ""
    doi: str = ""
    page_url: str = ""        # where to read about it (its DOI page, or the journal's)
    pdf_url: str = ""         # a free, legal PDF, when one exists
    open_access: bool = False
    source: str = ""          # which catalogue said so
    saved: Path | None = None  # the copy on disk, once it is fetched
    unread: str = ""          # why its words couldn't be read out of that copy, as Puck says it

    @property
    def first_author(self) -> str:
        if not self.authors:
            return ""
        last = self.authors[0].split()[-1] if self.authors[0].split() else self.authors[0]
        return last

    def cite(self) -> str:
        """"Mullis et al., 1987" — how Puck says which paper it means."""
        who = self.first_author or "Unknown"
        if len(self.authors) > 1:
            who += " et al."
        return f"{who}, {self.year}" if self.year else who

    @property
    def link(self) -> str:
        """The one link worth sending: the free PDF if there is one, else its page."""
        return self.pdf_url or self.page_url or (f"https://doi.org/{self.doi}" if self.doi else "")


def _clean(value: object, limit: int = 300) -> str:
    """A string from a web service, fit to speak, write in a file and put in a log line."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"\ue00b\ue008([-−–]?\d{1,3})\ue009", r"^\1", unicodedata.normalize("NFC", value))   # (as in lookup.py)
    text = "".join(c for c in text if c.isprintable() or c == " ")
    text = re.sub(r"<sup>\s?([-−–]?\d{1,3})\s?</sup>", r"^\1", text, flags=re.I)   # "10^6 cells", not 106
    return re.sub(r"\s+", " ", _TAG.sub("", text)).strip()[:limit]


def _doi(value: object) -> str:
    """A DOI and nothing else: it goes into a link, and into the reading list."""
    doi = _clean(value, 120).replace("https://doi.org/", "")
    return doi if re.fullmatch(r"10\.\d{4,9}/[^\s<>\[\]\"'`|\\]+", doi) else ""


def _https(url: object) -> str:
    """Only a plain https link, or nothing: never a file:, javascript: or http: URL."""
    if not isinstance(url, str) or len(url) > 500:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:   # "https://[2001:db8::1"
        return ""
    if parts.scheme != "https" or not parts.netloc or any(c in url for c in " \n\r\t<>\"'"):
        return ""
    return url.strip()


def slug(paper: Paper) -> str:
    """A file name from the paper itself: "1987-mullis-specific-synthesis-of-dna-in-vitro"."""
    words = re.findall(r"[a-z0-9]+", paper.title.lower())[:7]
    stem = "-".join([str(paper.year or ""), paper.first_author.lower()] + words)
    stem = re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "", stem)).strip("-")
    return (stem or "paper")[:90]


class Papers:
    """Finds papers, fetches the free ones, and keeps them in the notebook."""

    def __init__(self, folder: Path, session: aiohttp.ClientSession | None = None) -> None:
        self.folder = folder
        self._http = session
        self._own_session = session is None
        self._closed = False

    async def close(self) -> None:
        self._closed = True
        if self._own_session and self._http is not None and not self._http.closed:
            await self._http.close()

    async def _get(self, url: str, *, timeout: float, headers: dict | None = None):
        if self._closed:
            raise PaperTrouble("the server is shutting down")
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
            self._own_session = True
        # (never on to somewhere else: a catalogue's redirect could lead to anything at home)
        # What goes out, in Puck's own log and the rich log: the catalogue's address with the search in it.
        log.info("asking %s: %s", url.split("/")[2] if "//" in url else url, url[:300])
        trace.add("online", service=url.split("/")[2] if "//" in url else url, sent=url[:2000])
        return self._http.get(url, allow_redirects=False,
                              headers={"User-Agent": USER_AGENT, **(headers or {})},
                              timeout=aiohttp.ClientTimeout(total=timeout))

    async def _json(self, url: str) -> dict:
        async with await self._get(url, timeout=SEARCH_TIMEOUT_S,
                                   headers={"Accept": "application/json"}) as resp:
            raw = bytearray()
            async for chunk in resp.content.iter_chunked(64 * 1024):
                raw += chunk
                if len(raw) > MAX_ANSWER_BYTES:
                    raise PaperTrouble("its answer is too long")
            if resp.status != 200:
                raise PaperTrouble(f"HTTP {resp.status}")
            import json
            try:
                answer = json.loads(raw.decode("utf-8", "replace"))
            except ValueError as e:
                raise PaperTrouble(f"its answer wasn't JSON: {e}") from e
            return answer if isinstance(answer, dict) else {}

    # ---- the catalogues ------------------------------------------------------------------

    async def _openalex(self, query: str) -> list[Paper]:
        url = (f"{OPENALEX}?search={quote(query)}&per-page={RESULTS}"
               "&select=title,doi,publication_year,authorships,primary_location,best_oa_location,open_access")
        found = []
        for work in (await self._json(url)).get("results") or []:
            if not isinstance(work, dict):
                continue
            title = _clean(work.get("title"))
            if not title:
                continue
            authors = []
            for authorship in (work.get("authorships") or [])[:12]:
                if isinstance(authorship, dict) and isinstance(authorship.get("author"), dict):
                    name = _clean(authorship["author"].get("display_name"), 80)
                    if name:
                        authors.append(name)
            doi = _doi(work.get("doi"))
            location = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
            best = work.get("best_oa_location") if isinstance(work.get("best_oa_location"), dict) else {}
            access = work.get("open_access") if isinstance(work.get("open_access"), dict) else {}
            source = location.get("source") if isinstance(location.get("source"), dict) else {}
            year = work.get("publication_year")
            found.append(Paper(
                title=title,
                authors=authors,
                year=year if isinstance(year, int) and 1500 < year <= date.today().year + 1 else None,
                journal=_clean(source.get("display_name"), 120),
                doi=doi,
                page_url=_https(location.get("landing_page_url")) or (f"https://doi.org/{doi}" if doi else ""),
                pdf_url=_https(best.get("pdf_url")) or _https(access.get("oa_url")),
                open_access=bool(access.get("is_oa")),
                source="OpenAlex",
            ))
        return found

    async def _europe_pmc(self, query: str) -> list[Paper]:
        url = (f"{EUROPE_PMC}?query={quote(query)}&format=json&resultType=core"
               f"&pageSize={RESULTS}")
        answer = await self._json(url)
        results = (answer.get("resultList") or {}).get("result") or []
        found = []
        for work in results:
            if not isinstance(work, dict):
                continue
            title = _clean(work.get("title"))
            if not title:
                continue
            # ("Mullis KB" there: the family name last, as OpenAlex has it, or Puck says "KB et al., 1987")
            authors = [re.sub(r"^(.+) ([A-Z]{1,3})$", r"\2 \1", _clean(a.get("fullName"), 80))
                       for a in (work.get("authorList") or {}).get("author", [])[:12]
                       if isinstance(a, dict) and _clean(a.get("fullName"), 80)]
            doi = _doi(work.get("doi"))
            pmcid = _clean(work.get("pmcid"), 20)
            pdf = ""
            if pmcid and re.fullmatch(r"PMC\d+", pmcid):
                pdf = f"https://europepmc.org/articles/{pmcid}?pdf=render"
            for link in ((work.get("fullTextUrlList") or {}).get("fullTextUrl") or []):
                if not isinstance(link, dict):
                    continue
                if link.get("documentStyle") == "pdf" and str(link.get("availability", "")).lower() in (
                        "open access", "free"):
                    pdf = _https(link.get("url")) or pdf
            year = work.get("pubYear")
            found.append(Paper(
                title=title,
                authors=authors,
                year=int(year) if str(year).isdigit() and 1500 < int(year) <= date.today().year + 1 else None,
                journal=_clean(work.get("journalTitle"), 120),
                doi=doi,
                page_url=(f"https://doi.org/{doi}" if doi else
                          (f"https://europepmc.org/article/MED/{_clean(work.get('id'), 20)}"
                           if work.get("source") == "MED" else "")),
                pdf_url=pdf,
                open_access=str(work.get("isOpenAccess", "")).upper() == "Y" or bool(pdf),
                source="Europe PMC",
            ))
        return found

    async def find(self, asked: str) -> list[Paper]:
        """Papers matching what was asked, the closest match first. Raises PaperTrouble when no
        catalogue answered at all."""
        query = search_words(asked)
        if not query:
            return []
        results: list[Paper] = []
        answered = False
        for name, search in (("OpenAlex", self._openalex), ("Europe PMC", self._europe_pmc)):
            try:
                found = await search(query)
            except Exception as e:  # one catalogue being down must not cost the other
                log.warning("%s couldn't be searched for %r: %s: %s", name, query[:80],
                            type(e).__name__, str(e)[:120])
                continue
            answered = True
            results += found
            log.info("%s: %d papers for %r (%d with a free copy)", name, len(found), query[:80],
                     sum(1 for p in found if p.pdf_url))
            if any(p.pdf_url and relevance(p, asked) > SURE for p in found):
                break   # a free copy of it already: no need to ask the next one
        if not answered:
            raise PaperTrouble("no paper catalogue answered")
        return merge(results, asked)

    # ---- getting a copy ------------------------------------------------------------------

    async def fetch(self, paper: Paper) -> Path | None:
        """Download the free PDF into the papers folder; None when there isn't one, it isn't on a
        host we fetch from, or it doesn't arrive as a PDF. All of it within DOWNLOAD_TIMEOUT_S: they wait."""
        if not paper.pdf_url:
            return None
        try:
            async with asyncio.timeout(DOWNLOAD_TIMEOUT_S):
                return await self._fetch(paper)
        except TimeoutError:
            log.warning("%s: the free copy took too long", paper.cite())
            return None

    async def _fetch(self, paper: Paper) -> Path | None:
        url = paper.pdf_url
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{slug(paper)}.pdf"
        if path.exists() and path.stat().st_size > 0:
            paper.saved = path
            await self.read_out(paper)   # (it may have come while nothing here could read it)
            return path
        part = path.with_suffix(".part")
        try:
            resp = await self._open_pdf(url, paper)
            if resp is None:
                return None
            async with resp:
                kind = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if kind not in ("application/pdf", "application/octet-stream", ""):
                    log.info("%s: that link gave %s, not a PDF", paper.cite(), kind)
                    return None
                size = 0
                with open(part, "wb") as f:
                    async for chunk in resp.content.iter_chunked(256 * 1024):
                        size += len(chunk)
                        if size > MAX_PDF_BYTES:
                            raise PaperTrouble("that PDF is enormous")
                        f.write(chunk)
            with open(part, "rb") as f:
                whole = f.read(5) == b"%PDF-"
                f.seek(max(0, size - 2048))
                whole = whole and b"%%EOF" in f.read()   # one cut short was kept as the paper for good
            if not whole:
                log.info("%s: what arrived isn't a PDF, or not all of one", paper.cite())
                return None
            part.replace(path)
            paper.saved = path
            log.info("%s: saved %.1f MB to %s", paper.cite(), size / 1e6, path.name)
            await self.read_out(paper)
            return path
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, PaperTrouble) as e:
            log.warning("%s: couldn't fetch the free copy: %s: %s", paper.cite(), type(e).__name__,
                        str(e)[:120])
            return None
        finally:
            part.unlink(missing_ok=True)   # also when they tap it away half way

    async def _open_pdf(self, url: str, paper: Paper):
        """Follow the link by hand, checking every hop: https only, and never to an address
        inside this network (see public_address). The open response, or None."""
        for hop in range(MAX_REDIRECTS + 1):
            url = _https(url)
            if not url:
                log.info("%s: that copy isn't a plain https link", paper.cite())
                return None
            host = urlsplit(url).hostname or ""
            if await public_address(host) is None:
                log.warning("%s: NOT fetching %s: it isn't an address out on the internet",
                            paper.cite(), host)
                return None
            resp = await self._http_get_no_redirect(url)
            if resp.status in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location", "")
                resp.close()
                if hop == MAX_REDIRECTS:
                    log.info("%s: that copy redirects too many times", paper.cite())
                    return None
                try:
                    url = urljoin(url, location)
                except ValueError:
                    return None
                continue
            if resp.status != 200:
                log.info("%s: the free copy answered HTTP %d", paper.cite(), resp.status)
                resp.close()
                return None
            return resp
        return None

    async def _http_get_no_redirect(self, url: str):
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
            self._own_session = True
        return await self._http.get(url, allow_redirects=False,
                                    headers={"User-Agent": USER_AGENT, "Accept": "application/pdf"},
                                    timeout=aiohttp.ClientTimeout(total=DOWNLOAD_TIMEOUT_S))

    async def read_out(self, paper: Paper) -> Path | None:
        """The paper's own words, beside the PDF as Markdown, so the notes search can find them. None
        when there is nothing to read (a scan with no text layer: the box's OCR is the way there)."""
        pdf = paper.saved
        if pdf is None or not pdf.exists():
            return None
        out = pdf.with_suffix(".md")
        if out.exists() and out.stat().st_size > 0:
            return out
        paper.unread = CANT_READ_PDFS if pdftext.missing() else CANT_READ_IT
        words = await _text_of(pdf)
        if words is None:
            return None
        if len(words) < A_TEXT:     # a scan, or a PDF that is all figures
            log.info("%s: no text to read in that PDF (%d characters)", paper.cite(), len(words))
            paper.unread = NO_TEXT_IN_IT
            return None
        head = f"# {paper.title}\n\n{paper.cite()}\n"
        if paper.doi:
            head += f"DOI: {paper.doi}\n"
        head += pdftext.head(pdf.name, date.today()) + "\n\n"
        try:
            out.write_text(head + words, encoding="utf-8")
        except OSError as e:
            log.warning("%s: couldn't write the text: %s", paper.cite(), e)
            return None
        paper.unread = ""
        log.info("%s: %d characters of it are now searchable (%s)", paper.cite(), len(words), out.name)
        return out

    def note(self, paper: Paper, asked_for: str = "") -> Path | None:
        """Add the paper to the reading list beside the lab notebook, newest last."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / "reading-list.md"
            if not path.exists():
                path.write_text("# Papers Puck found\n\nNewest last. Asked for by voice; the PDF is "
                                "here when a free, legal copy existed.\n")
            line = f"\n## {paper.title}\n\n- {paper.cite()}"
            if paper.journal:
                line += f", *{paper.journal}*"
            if paper.doi:
                line += f"\n- DOI: [{paper.doi}](https://doi.org/{paper.doi})"
            if paper.link:
                line += f"\n- Link: {paper.link}"
            line += f"\n- {'Open access' if paper.open_access else 'Paywalled (link only)'}"
            if paper.saved:
                line += f"\n- PDF: `{paper.saved.name}`"
            if asked_for:
                line += f"\n- Asked for: \"{_clean(asked_for, 200)}\""
            line += f"\n- Found: {date.today():%Y-%m-%d}\n"
            with open(path, "a") as f:
                f.write(line)
            return path
        except OSError as e:
            log.warning("couldn't write the reading list: %s", e)
            return None


# A paper that is saved but can't be read is said to be: on the Tiiny box, which had no pdftotext, Puck went on saving
# papers for three days and answered questions about them from anything else (found 2026-12-22).
CANT_READ_PDFS = "But I can't read PDFs here, so I can't answer questions about it."
NO_TEXT_IN_IT = "But that PDF has no text in it, only pictures of its pages, so I can't answer questions about it."
CANT_READ_IT = "But I couldn't read that PDF, so I can't answer questions about it."
A_TEXT = 400                  # characters: less than this is a scan, or a PDF that is all figures


def can_read() -> bool:
    """Whether PDFs can be read here. Said in the log if not: asked once, at the start (app.py)."""
    if pdftext.missing():
        log.warning("%s isn't here: the papers Puck fetches are saved, but they can't be read, and no question can be "
                    "answered from them (apt install poppler-utils, or say where it is with PUCK_PDFTOTEXT)",
                    pdftext.program())
        return False
    return True


async def _text_of(pdf: Path) -> str | None:
    """The words of a PDF as they are printed (pdftext.py), or None when it couldn't be read."""
    try:
        done = await asyncio.create_subprocess_exec(*pdftext.command(str(pdf)), stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        try:
            raw, _ = await asyncio.wait_for(done.communicate(), READ_TIMEOUT_S)
        except asyncio.TimeoutError:
            done.kill()
            log.warning("%s: pdftotext took longer than %.0f s", pdf.name, READ_TIMEOUT_S)
            return None
    except (OSError, ValueError) as e:
        log.warning("couldn't run pdftotext: %s", e)
        return None
    words = await asyncio.to_thread(pdftext.words, raw.decode("utf-8", "replace"))
    return words if len(words) <= MAX_PAPER_CHARS else words[:MAX_PAPER_CHARS].rpartition("\n")[0]


def _head_from_the_list(folder: Path, pdf: Path) -> str:
    """The head of a paper's text (Papers.read_out) as the reading list has it, or its file's name for one put there
    by hand."""
    try:
        text = (folder / "reading-list.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    entry = next((e for e in re.split(r"(?m)^## ", text)[1:] if f"\n- PDF: `{pdf.name}`" in e), "")
    title, _, rest = entry.partition("\n")
    cite = re.search(r"(?m)^- (?!DOI:|Link:|PDF:)(.+?)(?:, \*.*\*)?$", rest)
    doi = re.search(r"(?m)^- DOI: \[([^\]\n]+)\]", rest)
    return f"# {title.strip() or pdf.stem.replace('-', ' ')}\n\n" + (f"{cite[1]}\n" if cite else "") + \
        (f"DOI: {doi[1]}\n" if doi else "")


async def read_again(folder: Path) -> int:
    """The papers here that have no text yet (they came while there was no pdftotext, or were put there by hand), and
    once more those read before 2026-12-22, whose copies had lost the powers and some of the ranges (pdftext.py).
    Again only a copy that is still word for word what Puck wrote. One with words of yours in it stays as it is, and so
    does one whose PDF is gone; the numbers in it that may be wrong aren't shown (own.paper_pages)."""
    def long_words(text: str) -> list[str]:
        return re.findall(r"[^\W\d_]{4,}", text)   # what the two ways of reading have in common

    async def keep(copy: Path, text: str) -> None:
        new = copy.with_name(f".{copy.name}.tmp")
        await asyncio.to_thread(new.write_text, text, encoding="utf-8")
        new.replace(copy)

    unread, from_before = [], []
    for pdf in sorted(folder.glob("*.pdf")):
        copy = pdf.with_suffix(".md")
        try:
            if not copy.exists() or not copy.stat().st_size:
                unread.append(pdf)
            elif pdftext.from_before(await asyncio.to_thread(copy.read_text, encoding="utf-8", errors="replace")):
                from_before.append(copy)
        except OSError as e:
            log.warning("couldn't look at %s: %s", copy.name, e)
    if (unread or from_before) and pdftext.missing():
        log.info("%d papers here can't be read without pdftotext: tried again at the next start",
                 len(unread) + len(from_before))
        return 0
    n = 0
    for pdf in unread:
        try:
            words = await _text_of(pdf)
            if words is not None and len(words) >= A_TEXT:
                await keep(pdf.with_suffix(".md"), _head_from_the_list(folder, pdf)
                           + f"{pdftext.head(pdf.name, date.today())}\n\n{words}")
                n += 1
            elif words is not None:
                log.info("%s: no text to read in that PDF", pdf.name)
        except OSError as e:
            log.warning("couldn't read %s: %s", pdf.name, e)
        await asyncio.sleep(0.5)   # nobody waits for this
    for copy in from_before:
        pdf = copy.with_suffix(".pdf")
        try:
            old = await asyncio.to_thread(copy.read_text, encoding="utf-8", errors="replace")
            m = re.search(r"(?m)^Read out of .*$", old)
            words = await _text_of(pdf)
            if words is None:
                log.info("couldn't read %s again: tried again at the next start", pdf.name)
                continue
            kept = old[m.end():].strip()
            before, now = long_words(kept), long_words(words)
            if abs(len(kept) - MAX_PAPER_CHARS) < 9:   # cut off there: the two end at different words
                same = min(len(before), len(now)) - 9
                before, now = before[:same], now[:same]
            if not now or before != now:
                log.info("%s isn't as Puck wrote it: left as it is", copy.name)
                continue
            await keep(copy, f"{old[:m.start()]}{pdftext.head(pdf.name, date.today())}\n\n{words}")
            n += 1
        except OSError as e:
            log.warning("couldn't read %s again: %s", copy.name, e)
        await asyncio.sleep(0.5)
    if n:
        log.info("%d papers read from their PDFs, with their powers and ranges", n)
    return n


def merge(papers: list[Paper], asked: str = "") -> list[Paper]:
    """One entry per paper (the catalogues overlap), the closest match to what was asked first,
    then the ones with a free copy, then the newest. Where none is close, as the catalogue has them."""
    best: dict[str, Paper] = {}
    for paper in papers:
        key = paper.doi.lower() or paper.title.lower()[:120]
        kept = best.get(key)
        if kept is None:
            best[key] = paper
            continue
        if paper.pdf_url and not kept.pdf_url:   # the one that knows where a free copy is
            paper.authors = paper.authors or kept.authors
            best[key] = paper
        elif not kept.doi and paper.doi:
            kept.doi = paper.doi
    out = list(best.values())
    # Relevance in steps, not as a fine number: among papers that match what was asked about as
    # well as each other, the free and newer one is the better answer.
    named = _keywords(asked)

    def order(place: int) -> tuple:
        p = out[place]
        close = round(relevance(p, asked) * 4)
        by = -close, not named & _keywords(p.first_author)   # ("the Mullis paper": one that begins with Mullis)
        return by + ((not p.pdf_url, not p.open_access, -(p.year or 0)) if close >= 3 else (place,))
    return [out[place] for place in sorted(range(len(out)), key=order)]


ANOTHER_ONE = "say another one to hear it."


def say_found(paper: Paper, sent: str, more: int = 0, sure: bool = True) -> str:
    """What Puck says out loud about what it found and did. `sent` is a whole clause about where
    it went ("it's on your screen", "it's in your papers folder"), so it reads either way."""
    said = f"{'' if sure else 'The closest I found is '}{paper.cite()}: {paper.title}."
    if paper.saved:
        said += f" There's a free copy, and {sent}." + (f" {paper.unread}" if paper.unread else "")
    elif paper.pdf_url:
        said += f" There's a free copy: {sent}."
    elif paper.open_access:
        said += f" It's free to read, but I couldn't get the PDF itself, so {sent}."
    else:
        said += f" It's paywalled, so there's no PDF, but {sent}."
    if more:
        said += f" I found {more} other{'s' if more > 1 else ''} too; {ANOTHER_ONE}"
    return said
