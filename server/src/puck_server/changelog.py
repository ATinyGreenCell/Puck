"""What changed in the last release, read out of Puck's own changelog.

Asked "what's new with the latest update?", Puck searched the web, found a React component editor
that happens to be called Puck, and said so: "Those results are for a different project called Puck,
a visual editor for React" (2026-12-18 19:24). Honest, and the wrong thing to have done -- **Puck's
releases are not on the web and never will be.** They are in `CHANGELOG.md`, beside the code, and
that is what this reads.

The file is written as patch notes: a release has sections (Bug fixes, New features, Hardening,
Performance), each section has bullets, and each bullet opens with a **bold headline** that says what
you would have seen go wrong rather than the name of the thing that changed. That shape is what makes
it speakable -- the headline is the sentence, and the rest of the bullet is there for reading.
"""

import logging
import re
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

log = logging.getLogger(__name__)

#: Beside the code, so what Puck says it did is what is running (deploy sends it with `src`).
CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
HEADLINES = 3          # headlines in one answer, before "say go on"
LONGEST_HEADLINE = 180  # a headline past this is read as far as its first sentence

_RELEASE = re.compile(r"^## \[(?P<version>[^\]]+)\][^\S\n]*[-—–][^\S\n]*(?P<date>[\d-]+)", re.M)
_SECTION = re.compile(r"^### +(?P<name>.+?)\s*$", re.M)
_BULLET = re.compile(r"^- +(?P<body>.+?)(?=^- |\Z)", re.M | re.S)
_HEADLINE = re.compile(r"^\*\*(?P<headline>.+?)\*\*", re.S)


@dataclass(frozen=True)
class Release:
    version: str
    date: str
    sections: tuple[tuple[str, tuple[str, ...]], ...]   # (name, headlines), in the file's order

    @property
    def headlines(self) -> tuple[str, ...]:
        return tuple(h for _, hs in self.sections for h in hs)

    def when(self, today: _date | None = None) -> str:
        """When it went out, as it is said: "today", "yesterday", or "on the fourteenth of December".
        An ISO date read aloud by the voice is a string of digits nobody follows."""
        now = today or _date.today()
        try:
            when = _date.fromisoformat(self.date)
        except ValueError:
            return ""
        days = (now - when).days
        if days == 0:
            return "today"
        if days == 1:
            return "yesterday"
        if 0 < days < 7:
            return f"on {when:%A}"
        return f"on the {_ORDINAL.get(when.day, str(when.day))} of {when:%B}"

    def counted(self) -> str:
        """"two bug fixes and a new feature": what kind of release this was, before the detail."""
        parts = []
        for name, hs in self.sections:
            one, many = section_said(name)
            parts.append(f"one {one}" if len(hs) == 1 else f"{_spoken_count(len(hs))} {many}")
        if not parts:
            return ""
        return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


#: What a section is called when it is counted aloud, one of these and two of those, where its heading isn't a plural
#: that says so itself ("one performance" is not a thing).
SECTION_SAID = {
    "performance": ("speed-up", "speed-ups"),
    "hardening": ("bit of hardening", "bits of hardening"),
    "code quality": ("tidy-up", "tidy-ups"),
}


def section_said(name: str) -> tuple[str, str]:
    """(one of them, more of them) for a section's heading, whatever it is: "Fixes" was in no table, and Puck said
    "Version 1.28.1, today: one fixes." (2026-12-22)."""
    many = name.strip().lower()
    if many in SECTION_SAID:
        return SECTION_SAID[many]
    for ending, one in (("ies", "y"), ("xes", "x"), ("ches", "ch"), ("shes", "sh"), ("sses", "ss")):
        if many.endswith(ending):
            return many[:-len(ending)] + one, many
    if many.endswith("s") and not many.endswith("ss"):
        return many[:-1], many
    return f"{many} change", f"{many} changes"


_ORDINAL = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
            8: "eighth", 9: "ninth", 10: "tenth", 11: "eleventh", 12: "twelfth", 13: "thirteenth",
            14: "fourteenth", 15: "fifteenth", 16: "sixteenth", 17: "seventeenth", 18: "eighteenth",
            19: "nineteenth", 20: "twentieth", 21: "twenty-first", 22: "twenty-second",
            23: "twenty-third", 24: "twenty-fourth", 25: "twenty-fifth", 26: "twenty-sixth",
            27: "twenty-seventh", 28: "twenty-eighth", 29: "twenty-ninth", 30: "thirtieth",
            31: "thirty-first"}


def _spoken_count(n: int) -> str:
    return ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")[n] \
        if n <= 10 else str(n)


def _tidy(headline: str) -> str:
    """A headline as it is said: no markdown, no code ticks, and one sentence at most."""
    said = re.sub(r"[*_`]", "", headline).strip()
    said = re.sub(r"\s+", " ", said)
    if len(said) > LONGEST_HEADLINE:
        cut = said[:LONGEST_HEADLINE].rsplit(". ", 1)[0]
        said = f"{cut}." if cut and cut != said[:LONGEST_HEADLINE] else said[:LONGEST_HEADLINE].rstrip() + "..."
    return said


def releases(path: Path | None = None) -> list[Release]:
    """Every release in the changelog, newest first (the file is written newest first)."""
    where = path or CHANGELOG
    try:
        text = where.read_text(encoding="utf-8")
    except OSError as e:
        log.warning("no changelog to read (%s): %s", where, e)
        return []
    found: list[Release] = []
    starts = [(m, m.start()) for m in _RELEASE.finditer(text)]
    for i, (m, at) in enumerate(starts):
        body = text[m.end():starts[i + 1][1] if i + 1 < len(starts) else len(text)]
        sections: list[tuple[str, tuple[str, ...]]] = []
        cuts = [(s, s.start()) for s in _SECTION.finditer(body)]
        for j, (s, sat) in enumerate(cuts):
            inside = body[s.end():cuts[j + 1][1] if j + 1 < len(cuts) else len(body)]
            heads = tuple(_tidy(h["headline"]) for b in _BULLET.finditer(inside)
                          if (h := _HEADLINE.match(b["body"].strip())))
            if heads:
                sections.append((s["name"], heads))
        found.append(Release(m["version"], m["date"], tuple(sections)))
    return found


def latest(path: Path | None = None) -> Release | None:
    return next(iter(releases(path)), None)


NOTES_RELEASES = 3        # releases the model is shown to sum them up or explain them
NOTES_CHARS = 6000        # ...at most this much of them: about 1,500 tokens, read in two seconds


def notes(path: Path | None = None, newest: int = NOTES_RELEASES, most: int = NOTES_CHARS) -> str:
    """The newest releases' notes as they are written, headlines and what is under them, for the model to sum up or
    explain (session._whats_new): plain text, without the markdown, at most `most` characters, whole lines."""
    where = path or CHANGELOG
    try:
        text = where.read_text(encoding="utf-8")
    except OSError as e:
        log.warning("no changelog to read (%s): %s", where, e)
        return ""
    starts = [m.start() for m in _RELEASE.finditer(text)]
    if not starts:
        return ""
    body = text[starts[0]:starts[newest] if len(starts) > newest else len(text)]
    body = re.sub(r"[*_`]", "", body)
    body = re.sub(r"^#+\s*", "", body, flags=re.M)
    lines = [re.sub(r"\s+", " ", line).strip() for line in body.splitlines()]
    out, size = [], 0
    for line in (line for line in lines if line):
        if size + len(line) + 1 > most:
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)


def spoken(release: Release | None, start: int = 0, version_said: bool = False) -> list[str]:
    """The release as Puck says it: what kind of release it was, then the headlines, a few at a time.

    `start`: which headline to begin at, so "go on" carries on down the list rather than repeating.
    """
    if release is None:
        return ["I can't find my own release notes, so I can't tell you what changed."]
    heads = release.headlines
    if not heads:
        return [f"Version {release.version} has no notes I can read."]
    if start >= len(heads):
        # Asked again once it has all been read: say so rather than nothing at all.
        return [f"That's all of version {release.version}."]
    lines: list[str] = []
    if not version_said:
        counted, when = release.counted(), release.when()
        went_out = f", {when}" if when else ""
        lines.append(f"Version {release.version}{went_out}: {counted}."
                     if counted else f"Version {release.version}{went_out}.")
    here = heads[start:start + HEADLINES]
    lines += list(here)
    if start + len(here) < len(heads):
        # "Ask me again", not "say go on": asking again within WHATS_NEW_GOES_ON_S is what carries on
        # down the list (session.py). Offering an idiom that isn't wired to anything is worse than
        # offering nothing.
        lines.append(f"That's {start + len(here)} of {len(heads)}. Ask me again for the rest.")
    return lines
