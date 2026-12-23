"""The text of a paper's PDF, with its numbers as they are printed.

pdftotext's plain text loses what is raised and what is broken over a line: "10^8 cfu/ml" came out as "108 cfu/ml",
and "1-2 mg/L of BAP" with its hyphen at the end of a line as "12 mg/L", which Puck then read out as the paper's own
(an audit, 2026-12-22). Asked for its words with their places on the page (-bbox-layout) it gives them in the same
order, one by one, and a power is a word beside the one before it whose foot stands higher.

Only the standard library: tools/read-papers runs this file by itself, `python3 pdftext.py a-paper.pdf`.
"""

import html
import os
import re
import shutil
import subprocess
import sys

_HEAD = "Read out of {}, word by word, on {}."   # of a copy that was read this way; without the words, one from before

_BOX = re.compile(r'<(?P<tag>page|flow|line)\b|<word xMin="(?P<x0>-?[\d.]+)" yMin="(?P<y0>-?[\d.]+)" '
                  r'xMax="(?P<x1>-?[\d.]+)" yMax="(?P<y1>-?[\d.]+)">(?P<text>[^<]*)</word>')
# What is printed raised: a power, a minus of its own, a degree, a footnote's mark, the end of "1st"
_POWER = re.compile(r"[-−–‐+]?\d{1,3}(?:[,–-]\d{1,3})*|[-−–‐+]|[oº°]|[a-z*†‡§]|st|nd|rd|th")


def program() -> str:
    """The pdftotext to run (poppler): the one PUCK_PDFTOTEXT names, where it isn't on the PATH, as on the Tiiny box."""
    return os.path.expanduser(os.environ.get("PUCK_PDFTOTEXT", "").strip()) or "pdftotext"


def missing() -> bool:
    """No such program here: then no PDF can be read."""
    return shutil.which(program()) is None


def command(pdf: str) -> list[str]:
    """What gives the words of a PDF with their places."""
    return [program(), "-q", "-bbox-layout", "-l", "300", "-enc", "UTF-8", pdf, "-"]


class _Word:
    __slots__ = ("x0", "y0", "x1", "y1", "text", "raised", "gone")

    def __init__(self, x0: float, y0: float, x1: float, y1: float, text: str) -> None:
        self.x0, self.y0, self.x1, self.y1, self.text = x0, y0, x1, y1, text
        self.raised = ""      # what stands raised at its end
        self.gone = False     # it was that, of another word

    def follows(self, before: "_Word") -> bool:
        """Right behind it, without a space."""
        height = before.y1 - before.y0
        return -0.2 * height < self.x0 - before.x1 < 0.04 * height

    def is_raised(self, base: "_Word") -> bool:
        """Its foot higher than that of the word it stands at, and not on the line above."""
        height = base.y1 - base.y0
        return base.y0 + 0.25 * height < self.y1 < base.y1 - 0.2 * height


def _raise(lines: list[list[_Word]]) -> None:
    """Puts what is printed raised to the word it belongs to. Raised by more than half a letter, pdftotext takes it for
    a line of its own: "8 -1 5" above "5 x 10 cfu ml ; protoplasts were plated at 10"."""
    for line in lines:
        base = None
        for word in line:
            if base is not None and word.follows(base) and word.is_raised(base):
                base.raised, base.x1, word.gone = base.raised + word.text, word.x1, True
            else:
                base = word
    ends: dict[int, list[_Word]] = {}
    for line in lines:
        for word in line:
            if not word.gone:
                ends.setdefault(round(word.x1), []).append(word)
    for line in lines:
        if all(_POWER.fullmatch(word.text) for word in line):
            for word in line:
                near = [w for x in range(round(word.x0) - 2, round(word.x0) + 3) for w in ends.get(x, ())
                        if w is not word and not w.gone]
                if base := next((w for w in near if word.follows(w) and word.is_raised(w)
                                 and word.y1 - word.y0 < 0.85 * (w.y1 - w.y0)), None):
                    base.raised, base.x1, word.gone = base.raised + word.text, word.x1, True
                    ends.setdefault(round(base.x1), []).append(base)


def _written(line: list[_Word]) -> str:
    out, before = "", None
    for word in line:
        if word.gone:
            continue
        out += word.text if before is None or word.follows(before) else " " + word.text
        if (up := word.raised):
            # "25 oC" with a raised o is degrees; "1st", "TM" are letters; anything else is a power or a mark
            out += "°" if up in ("o", "º", "°") else up if up.isalpha() and len(up) > 1 else "^" + up
        before = word
    return out


def words(boxes: str) -> str:
    """The text of a PDF from the boxes of its words: a line to a line, a blank one between the columns and pages."""
    out: list[str] = []
    lines: list[list[_Word]] = []
    breaks: set[int] = set()   # the lines that begin a column

    def page() -> None:
        _raise(lines)
        for i, line in enumerate(lines):
            if i in breaks:
                out.append("")
            if text := _written(line):
                out.append(text)
        out.append("")
        lines.clear()
        breaks.clear()

    for m in _BOX.finditer(boxes):
        if m["tag"] == "page":
            page()
        elif m["tag"] == "flow":
            breaks.add(len(lines))
        elif m["tag"] == "line":
            lines.append([])
        elif lines and (text := html.unescape(m["text"]).strip()):
            lines[-1].append(_Word(float(m["x0"]), float(m["y0"]), float(m["x1"]), float(m["y1"]), text))
    page()
    return tidy("\n".join(out))


def tidy(text: str) -> str:
    """Made readable: words broken across a line joined, a paragraph put back on one line, page furniture thinned. The
    figures and the references stay: a question may be about them."""
    text = re.sub("\u00ad\n?", "", text.replace("\f", "\n\n"))
    text = re.sub(r"([^\W\d_])[-‐]\n([^\W\d_])", r"\1\2", text)
    # Only between letters is it a hyphen of the typesetter's: "1-" and "2 mg/L", "a 2-" and "week culture" keep theirs
    text = re.sub(r"(?<=\w)( ?[-−–‐])\n(?=\w)", r"\1", text)
    text = re.sub(r"(?<= )([-−–])\n(?=\d)", r"\1", text)
    text = re.sub(r"(?<=[^.!?:;\n])\n(?=[a-z(])", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def head(pdf_name: str, day: object) -> str:
    """The line in a copy that says where its text is from, and that it was read this way."""
    return _HEAD.format(pdf_name, day)


def from_before(copy: str) -> bool:
    """Whether this is a copy of a paper that was read before 2026-12-22, as pdftotext's plain text."""
    m = re.search(r"(?m)^Read out of .*$", copy[:3000])
    return m is not None and "word by word" not in m[0]


# Of such a copy whose PDF is gone, which numbers are the paper's can't be told any more.
_A_UNIT = (r"(?:[kmnµμu]?g|[mnµμu]?[lL]|[pnmµμu]?M|[pnmµμu]?mol|(?:milli|micro|nano|kilo)\w+|grams?|"
           r"lit(?:er|re)s?|%|percent|[kcmnµμu]?m|psi|k?Pa|rpm|[x×] ?g|[°º]|oC|degrees?|h|hrs?|hours?|min|mins|"
           r"minutes?|s|secs?|seconds?|d|days?|weeks?|months?|cells?|cfu|protoplasts?|spores?|copies|fold|U|units?)")
_WITH_A_UNIT = re.compile(rf"(?<![\w.,^/–-])(?P<n>\d{{2,8}})(?= ?-?{_A_UNIT}(?![A-Za-z]))", re.I)
UNCLEAR = "(a number that is unclear in this copy)"


def _may_have_lost_something(n: str) -> bool:
    """12 may have been 1-2, 2550 may have been 25-50, and 108 may have been 10^8."""
    return bool(re.fullmatch(r"10[3-9]|10\d\d", n)) or any(
        n[i] != "0" and int(n[:i]) < int(n[i:]) for i in range(1, len(n)))


def without_unclear(text: str) -> str:
    """Such a copy without the numbers that may have lost a hyphen or a power. They are shown to nobody rather than
    read out as the paper's."""
    return _WITH_A_UNIT.sub(lambda m: UNCLEAR if _may_have_lost_something(m["n"]) else m[0], text)


if __name__ == "__main__":
    boxes = subprocess.run(command(sys.argv[1]), check=True, timeout=60, stdout=subprocess.PIPE).stdout
    sys.stdout.reconfigure(encoding="utf-8")
    print(words(boxes.decode("utf-8", "replace")))
