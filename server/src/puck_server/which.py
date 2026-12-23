"""Which of their own things they mean -- something on the to-do list, a fact in Puck's memory -- by the words they use for
it. Every one of those words has to be in it: half were enough once, and "Cross off order tips", said once too often,
crossed off "Order ethanol", as "Forget that my kinetin stock is at ..." forgot the TDZ stock (2026-12-22). What fits less
well than that is asked about, by name, and never acted on."""

import re

from .quickparse import normalize, trimmed

_AROUND = " .,;:!?-\"'"

# These say nothing about which one it is.
_SMALL = frozenset("""the an my our your their his her its i we us me you it they that this these those to of for on in at by
    off up out with from and or some more about as per is am are was were be been have has had do does did done item thing
    task now please just also actually really still anymore""".split())
# Before these an "a" is a name ("plasmid A is ...", "plates A and B"), and before anything else "a plate".
_AFTER_A_NAME = frozenset("is was are were and or in on at has had to for from with of needs goes".split())
_WORD = re.compile(r"[^\W\d_]+|(?:(?<!\w)-)?\d+(?:[.,:/]\d+)*")
_ENDINGS = ("ing", "ed", "es", "s", "e")


def _bare(word: str) -> str:
    """Without its ending: plates, plated and plating are "plat", cells and cell "cel"."""
    if word.isalpha():
        word = next((word[:-len(end)] for end in _ENDINGS if word.endswith(end) and len(word) >= len(end) + 3), word)
        if len(word) > 3 and word[-1] == word[-2]:
            word = word[:-1]
    return word


def words(text: str) -> frozenset[str]:
    """What tells one of their things from another. A single letter does, and a number, and a unit: of plate A and plate B
    each was taken for the other."""
    t = trimmed(re.sub(r"\bminus (?=\d)", "-", normalize(text).lower().replace("\u2212", "-")), _AROUND)
    t = re.sub(r"['\u2019](?:s|m|re|ve|d|ll)\b", "", re.sub(r"n['\u2019]t\b", " not", t))
    t = re.sub(r"^((?:the|that|this|my) .*\w) (?:1|ones?)$", r"\1", t)   # "the ampicillin one"
    said = _WORD.findall(t)
    return frozenset(_bare(w) for w, after in zip(said, [*said[1:], ""])
                     if w not in _SMALL and (w != "a" or not after or after in _AFTER_A_NAME))


def _just_that(text: str) -> str:
    return trimmed(" ".join(text.lower().split()), _AROUND)


def exactly(asked: str, things: list[str]) -> list[str]:
    """The one that is just what they said, word for word."""
    return [t for t in things if _just_that(t) == _just_that(asked)][:1]


def _having(want: frozenset[str], things: list[str]) -> list[str]:
    # (nor with a "not" in one of them only: that is the opposite)
    fit = [t for t in dict.fromkeys(things) if want and want <= words(t) and ("not" in want) == ("not" in words(t))]
    return [t for t in fit if words(t) == want] or fit


def fitting(asked: str, things: list[str]) -> list[str]:
    """Those of these things that have every word of theirs in them; the one that is just that, where there is one."""
    return exactly(asked, things) or _having(words(asked), things)


def nearest(asked: str, things: list[str]) -> list[str]:
    """Those with the most of their words in them, if that is half at least: to ask about, never to act on."""
    want = words(asked)
    common = {t: len(want & words(t)) for t in things}
    most = max(common.values(), default=0)
    return [t for t in common if common[t] == most] if most and 2 * most >= len(want) else []


# ---- the answer to "Which one?" ----------------------------------------------------------------

# What it has around the name: "Cancel the gel one, please", "I mean the one for the PCR", "Run the miniprep protocol".
_AROUND_A_NAME = frozenset(map(_bare, """um umm uh er hm oh well okay ok yes yeah no sorry say said mean meant think
    want take pick choose go let would 1 ones called named run start open begin cancel stop delete remove clear cross
    tick strike check mark timer protocol list them""".split()))
# ...and before "the first" or "both", where a word more is another sentence: "That's all", "At last".
_LEADS_UP_TO_IT = _AROUND_A_NAME | {"the", "i", "it", "do", "with", "and", "just", "actually"}
_NTH = re.compile(r"(?:\b(?P<nth>first|1st|former|second|2nd|third|3rd|fourth|4th|last|latter)(?: 1)?|"
                  r"(?:^|\bnumber )(?P<n>[1-9]))(?: of (?:them|those|these))?$")
_PLACE = {"first": 0, "1st": 0, "former": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
          "last": -1, "latter": -1}
_ALL = re.compile(r"\b(?P<all>both|all|everything|each|every)(?: (?P<n>\d))?(?: of)?"
                  r"(?: (?:the|them|those|these|1|timers|off))*$")


def _leads_up_to_it(text: str) -> bool:
    return all(_bare(w) in _LEADS_UP_TO_IT for w in _WORD.findall(re.sub(r"['\u2019](?:s|d|ll)\b", "", text)))


def chosen(answer: str, names: list[str], said: list[str]) -> tuple[list[str], list[str]]:
    """Asked "Which one?": those of these names they mean, or else those it could be. Neither, when it is no answer to
    that. said: what Puck has named aloud, in that order ("the second one", "both")."""
    fit = fitting(answer, names) or _having(words(answer) - _AROUND_A_NAME, names)
    if fit:
        return (fit, []) if len(fit) == 1 else ([], fit)
    t = re.sub(r"(?:,? (?:please|thanks|thank you|puck|then))+$", "", trimmed(normalize(answer).lower(), _AROUND))
    if (m := _NTH.search(t)) and _leads_up_to_it(t[:m.start()]):
        place = _PLACE[m["nth"]] if m["nth"] else int(m["n"]) - 1
        return [n for n in said[place:][:1] if n in names], []
    if (m := _ALL.search(t)) and _leads_up_to_it(t[:m.start()]):
        many = 2 if m["all"] == "both" else int(m["n"] or len(said))
        return (said if many == len(said) else []), []
    parts = re.split(r",? and |, ", t)   # "the gel and the PCR"
    each = [chosen(p, names, said)[0] for p in parts] if 1 < len(parts) <= max(len(said), 3) else []
    return ([p[0] for p in each] if each and all(len(p) == 1 for p in each) else []), []
