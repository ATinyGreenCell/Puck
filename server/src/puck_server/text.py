"""Make model text safe to speak and to show on the puck's small font.

The persona prompt already asks for plain spoken English; this is the safety net for when the
model slips (markdown, emoji, unit symbols the voice would mangle or the font can't draw).
"""

import re
from datetime import date

_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")


def _power(m: re.Match) -> str:
    exp = m.group(2).translate(_SUPERSCRIPT)
    return f"{m.group(1)} to the {'minus ' if exp.startswith('-') else ''}{exp.lstrip('-')}"


def _scientific(m: re.Match) -> str:
    sign = "minus " if m.group(2) == "-" else ""
    return f"{m.group(1)} times ten to the {sign}{int(m.group(3))}"


def _ratio(m: re.Match) -> str:
    # "1:10" is a ratio at the bench, but "at 10:30" is a time: leave times to the voice.
    before = m.string[max(0, m.start() - 12):m.start()].lower()
    if re.search(r"\b(at|by|until|till|around|before|after|from|for)\s*$", before) or \
            re.match(r"\s*(am|pm|a\.m\.|p\.m\.)", m.string[m.end():].lower()):
        return m.group(0)
    return f"{m.group(1)} to {m.group(2)}"


_PER_UNIT = {"ng": "nanograms", "µg": "micrograms", "μg": "micrograms", "ug": "micrograms",
             "mg": "milligrams", "g": "grams", "U": "units", "u": "units", "cells": "cells",
             "mol": "moles", "mmol": "millimoles", "copies": "copies"}
_PER_DEN = {"µl": "microliter", "μl": "microliter", "ul": "microliter", "ml": "milliliter",
            "l": "liter", "mol": "mole", "kg": "kilogram", "g": "gram", "rxn": "reaction",
            "reaction": "reaction", "well": "well"}


def _iso_date(m: re.Match) -> str:
    """2026-12-09 -> December 9, 2026 (else the range rule reads "2026 to 12 to 09")."""
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return m.group(0)
    return f"{d:%B} {d.day}, {d.year}"


_FRACTIONS = {"1/2": "one half", "1/3": "one third", "2/3": "two thirds", "1/4": "one quarter",
              "3/4": "three quarters"}


def _fraction(m: re.Match) -> str:
    return _FRACTIONS.get(m.group(0), m.group(0))  # else read as written


def _per(m: re.Match) -> str:
    return f" {_PER_UNIT[m.group(1)]} per {_PER_DEN[m.group(2).lower()]}"


# A CAS number, only where the text says it is one: "run 35-30-5 cycles" and "a 10-20-1 ratio"
# have the same shape, and reading those digit by digit was wrong. Phone numbers are distinctive.
_CAS_CODE = re.compile(r"\b(\d{2,7})-(\d{2})-(\d)\b")
_SAYS_CAS = re.compile(r"\bcas\b", re.I)
_SENTENCES = re.compile(r"((?<=[.!?])\s+)")


def _cas_numbers(text: str, spell: bool) -> str:
    """CAS registry numbers, in the sentences that say so: either held together against the range
    rules, or (for the voice) read digit by digit."""
    parts = _SENTENCES.split(text)
    for i, part in enumerate(parts):
        if _SAYS_CAS.search(part):
            parts[i] = _CAS_CODE.sub(
                lambda m: ", ".join(" ".join(g) for g in m.groups()) if spell else _HYPHEN.join(m.groups()), part)
    return "".join(parts)


_PHONE = re.compile(r"\b(?:\d-)?\d{3}-\d{3}-\d{4}\b")
_DASH = "-–—‑‒−﹣－"  # every dash the model writes; the range rules must know them all
# Control characters, bidi overrides and zero-width marks: a web page can carry them, and they
# have no business in a caption, in the voice, or in the log a debug session reads.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
# Stand-ins for a code's hyphens and for the gap in a catalog number, until the unit and range
# rules are done. Private use characters: no real text has them, so no rule can touch them.
_HYPHEN = "\ue000"
# A name with a number in it, hyphenated: Qwen4-35B, Llama-3-70B, pBI121-35S, pCAMBIA1301-35S. The range
# rule below reads a hyphen between two digits as "to", so "Qwen4-35B" was spoken "Qwen4 to 35B" and a
# plasmid became two (2026-12-17). Only letters...digits - digits...letters, which no range is written as.
_PART_NAME = re.compile(r"\b[A-Za-z][A-Za-z.]*[-\u2010\u2011]?\d[\d.]*(?:[-\u2010\u2011]\d+[A-Za-z][\w]*)+\b")
# Catalog numbers (R3733L, M0202S, C2987H): that L is a pack size, not liters.
_CATALOG = re.compile(r"\b([A-Z]{1,3}\d{3,6})([A-Za-z]{1,2})\b")
_JOINER = "\ue001"

_CURRENCY = {"$": "dollar", "€": "euro", "£": "pound"}


def _money(m: re.Match) -> str:
    """$3,150.00 -> 3,150 dollars; $2.50 -> 2 dollars and 50 cents; $1.2 billion -> 1.2 billion dollars."""
    unit, whole, part, scale = _CURRENCY[m.group(1)], m.group(2), m.group(3) or "", m.group(4)
    if scale:
        return f"{whole}{part} {scale} {unit}s"
    money = f"{whole} {unit}{'' if whole == '1' else 's'}"
    if len(part) != 3 or part == ".00" or unit == "pound":
        return money if part in ("", ".00") else f"{whole}{part} {unit}s"
    return f"{part[1:].lstrip('0')} cents" if whole == "0" else f"{money} and {part[1:].lstrip('0')} cents"


# (pattern, replacement) applied in order. Units only after a number, so "mL" in a word stays.
_UNIT_WORDS = [
    (r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", _iso_date),              # 2026-12-09 (before ranges)
    (_PHONE.pattern, lambda m: m[0].replace("-", _HYPHEN)),
    (_CATALOG.pattern, rf"\1{_JOINER}\2"),
    (_PART_NAME.pattern, lambda m: re.sub(rf"[{_DASH}]", _HYPHEN, m[0])),
    # 5 x 10-3 M, its "-3" no longer raised: said as "10 to 3" (2026-12-22). But 3 x 10-15 minutes is a range.
    (rf"(?<=\d)(\s*[x×]\s*10)\s?[{_DASH}]([1-9])\b(?![.,]?\d)", r"\1^-\2"),
    (r"(?<=\d)\s*[x×]\s*(?=10\s*(?:\^|[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]|to the\b))", " times "),  # 8 x 10^8 cells
    (r"(?:\bUS)?([$€£])\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:\s*(thousand|million|billion|trillion)\b)?", _money),
    (r"(\d(?:\.\d+)?)[eE]([+-]?)(\d+)\b", _scientific),          # 1.5e-3 (before ranges)
    (r"(\d+)\s*\^\s*(-?\d+)", _power),                              # 10^6
    (r"(\d+)([⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)", _power),                          # 10⁶
    (r"(?<=\d)\s*(ng|µg|μg|ug|mg|g|U|u|cells|mol|mmol|copies)\s*/\s*"
     r"((?i:µl|μl|ul|ml|l|mol|kg|g|rxn|reaction|well))\b", _per),     # 100 ng/µL
    (r"(?<![\w.,])\.(?=\d)", "0."),
    (r"<\s*(?=\d)", "less than "),
    (r">\s*(?=\d)", "more than "),
    # (a centrifuge's g is not grams: "spin at 14,000 g for a minute")
    (r"\b((?i:spin|spun|spinning|centrifug\w*|pellet\w*)\b[^.;\n]{0,40}?\b(?:\d{3}|\d{1,3},\d{3}|\d{4,5}))\s*g\b(?!\s+of\b)", r"\1 times g"),
    # ...and with no such word near it, thousands of g for a length of time: "at 14,000 g for 5 minutes" was said
    # as 14,000 grams (audit, 2026-12-19). Only four figures and more, and only with the time after it.
    (r"(?<![\d.,])(\d{1,3},\d{3}|\d{4,6})\s*g\b(?=\s+for\s+\d+(?:\.\d+)?\s*(?:s|secs?|seconds?|min|mins|minutes?|h|hrs?|hours?)\b)",
     r"\1 times g"),
    (rf"(?<=\d)(?:[{_DASH}]|\s+[{_DASH}]\s+)(?=\d)", " to "),                      # 2-3 µL, 55–60 °C
    (rf"(?<=\d)(\s*(?:[µμunmpk]?[LlMmg]|°\s*[CF]?|%|bp|kb|kDa|h|hrs?|min|s|sec|psi|rpm|X|x))(?:\s+[{_DASH}]\s+|[{_DASH}]\s*)(?=\d)", r"\1 to "),  # 5 µL–10 µL
    (r"\b(\d+)\s*:\s*(\d+)\b", _ratio),                               # 1:10
    (r"(?<![\d/.])([123])/([234])(?![\d/])", _fraction),               # 1/2 volume: "one half"
    (r"°\s*C\b", " degrees Celsius"),
    (r"°\s*F\b", " degrees Fahrenheit"),
    (r"°", " degrees"),
    (r"(?<=\d)\s*[µμu][lL]\b", " microliters"),
    (r"(?<=\d)\s*m[lL]\b", " milliliters"),
    (r"(?<=\d)\s*n[lL]\b", " nanoliters"),
    (r"(?<=\d)\s*L\b", " liters"),
    (r"(?<=\d)\s*[µμu]M\b", " micromolar"),
    (r"(?<=\d)\s*nM\b", " nanomolar"),
    (r"(?<=\d)\s*mM\b", " millimolar"),
    (r"(?<=\d)\s*pM\b", " picomolar"),
    (r"(?<=\d)\s*M\b", " molar"),
    (r"(?<=\d)\s*[µμu]m\b", " micrometers"),   # a 0.22 µm filter, not micromolar
    (r"(?<=\d)\s*nm\b", " nanometers"),        # OD at 600 nm
    (r"(?<=\d)\s*[µμu]g\b", " micrograms"),
    (r"(?<=\d)\s*ng\b", " nanograms"),
    (r"(?<=\d)\s*mg\b", " milligrams"),
    (r"(?<=\d)\s*kDa\b", " kilodaltons"),
    (r"(?<=\d)\s*kb\b", " kilobases"),
    (r"(?<=\d)\s*bp\b", " base pairs"),
    (r"(?<=\d)\s*ppmv\b", " parts per million by volume"),
    (r"(?<=\d)\s*ppmw\b", " parts per million by weight"),
    (r"(?<=\d)\s*ppm\b", " parts per million"),   # or the voice spells it out, letter by letter
    (r"(?<=\d)\s*ppb\b", " parts per billion"),
    (r"(?<=\d)\s*rpm\b", " RPM"),
    (r"(?<=\d)\s*[x×]\s*g\b", " times g"),
    (r"(?<=\d)\s*g\b", " grams"),
    (r"(?<=\d)\s*min\b", " minutes"),
    (r"(?<=\d)\s*(?:h|hr|hrs)\b", " hours"),
    (r"(?<=\d)(?:\s+(?:s|sec|secs)|(?<![12]\d\d0)(?:s|sec|secs))\b", " seconds"),  # not "1990s"
    (r"≥\s*(?=\d)", "at least "),
    (r"≤\s*(?=\d)", "at most "),
    (r"(?<=\d)\s*%", " percent"),
    (r"±", " plus or minus "),
    (r"×", " times "),
    (r"→|->", " to "),
    (r"≈|~(?=\s*\d)", " about "),
    (r"&", " and "),
]
_UNIT_WORDS = [(re.compile(p), r) for p, r in _UNIT_WORDS]

# For the voice only (the caption keeps the written form): what the speech engine misreads as it is
# written, and formulas said by name. It reads DNA, PCR, TAE, BSA and most others well by itself;
# spelled out as "D N A" the last letter became the article ("dee en, a..."), so none of those here.
# "eh" is how it says the letter A.
_VOICE_ONLY = [(re.compile(rf"\b{k}\b"), v) for k, v in {
    "IPTG": "I P T G", "EDTA": "EDT eh", "MOI": "M O I", "HEPES": "heppees", "siRNA": "S I RNA", "ATCC": "eh TCC",
    "PEG": "peg", "NaCl": "sodium chloride", "KCl": "potassium chloride", "MgCl2": "magnesium chloride",
    "CaCl2": "calcium chloride", "MgSO4": "magnesium sulfate", "NaOH": "sodium hydroxide",
    "HCl": "hydrochloric acid", "H2O": "water", "ddH2O": "double distilled water", "dH2O": "distilled water",
}.items()]
# The letter, not the article: "vitamin A", "10 A or T", "poly(A)". (A sentence's own "A" follows a period.)
# "milli-litter" is what it makes of milliliter (they heard it, 2026-12-17); the British spelling comes out right.
_VOICE_ONLY.append((re.compile(r"\b([Mm])illiliter(?=s?\b)"), r"\1illilitre"))
# Lab words it misreads ("friable" as "fri-uh-BLEH": their note, 2026-12-22), written so that they come out right. Each was
# compared with what its phonemizer makes of it (2026-12-24); "luciferase" is one that no spelling mends.
_VOICE_ONLY += [(re.compile(rf"\b{k}(?=s?\b)", re.I), v) for k, v in {
    "friable": "fryable", "murashige": "moora sheegay", "trichome": "trykome", "cytokinin": "cyto-kynin", "meropenem": "merrow-pennem",
    "zeatin": "zeeatin", "zeocin": "zeeosin", "acetosyringone": "aseeto-siringgone", "chlorosis": "clorosis",
    "anthocyanin": "antho-cyanin", "gentamicin": "gentamycin", "tetracycline": "tetracycleen", "thidiazuron": "thydiazuron",
    "naphthaleneacetic": "naphthalene-acetic", "tiiny": "Tiny",
}.items()]
_VOICE_ONLY.append((re.compile(r"\b(homo|hemi|hetero)(?=zyg)", re.I), r"\1-"))
_LETTER_A = re.compile(r"(?<=[a-z0-9] )A\b(?!')|(?<=\()A(?=\))")


# A minus sign the voice would drop: "–20 °C" (en dash) is read "twenty degrees". A dash right
# before a digit and not after a word or digit ("2–3" is a range); a spaced one only after a
# word that comes before a value ("store at - 80"), else it's a pause ("cold – 4 °C is fine").
_MINUS = re.compile(r"(?<![\w.)\]])[-–—‑‒−﹣－](?=\d)")
_MINUS_SPACED = re.compile(r"\b(at|to|from|between|and|below|around|about|of|is|was|or)\s+[-–—‑‒−]\s+(?=\d)")


def voice_text(text: str) -> str:
    """speakable() text, adjusted for how the speech engine reads it aloud."""
    text = _cas_numbers(text, spell=True)
    text = _PHONE.sub(lambda m: ", ".join(" ".join(part) for part in m[0].split("-")), text)
    text = re.sub(r"\b([A-Z]{1,3})(\d{4,6})([A-Z]?)\b",  # R3733L: "R 3 7 3 3 L", not three thousand...
                  lambda m: " ".join((*m.group(1), *m.group(2), *m.group(3))), text)
    text = _MINUS_SPACED.sub(r"\1 minus ", text)
    text = _MINUS.sub("minus ", text)
    # The caption keeps "Qwen4-35B"; the voice says that hyphen out loud ("Qwen4 dash 35B"), so for it
    # the hyphens of a name become spaces.
    text = _PART_NAME.sub(lambda m: re.sub(rf"[{_DASH}]", " ", m[0]), text)
    for pattern, repl in _VOICE_ONLY:
        text = pattern.sub(repl, text)
    return _LETTER_A.sub("eh", text)

_MARKDOWN = [
    (re.compile(r"```.*?```", re.S), " "),          # code blocks: not speakable
    (re.compile(r"`([^`]*)`"), r"\1"),
    (re.compile(r"\*\*|__|(?<!\w)\*(?!\s)|(?<=\S)\*(?!\w)"), ""),
    (re.compile(r"^\s{0,3}#{1,6}\s*", re.M), ""),
    (re.compile(r"^\s*(?:[-*•]|\d+\))\s+", re.M), ""),  # list bullets / numbers (with a full stop: _ITEM_NUMBER)
    (re.compile(r"^\s*>\s?(?!\d)", re.M), ""),
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),  # [label](url) -> label
    (re.compile(r"https?://\S+"), "a link"),
    # $...$ around maths: "$10^6$" was read as ten dollars. Only with a ^ or a backslash in it,
    # so a price ("$5 and $10") is left alone.
    (re.compile(r"\$([^$\n]{0,80}[\^\\][^$\n]{0,80})\$"), r"\1"),
]

_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF\U00002B00-\U00002BFF"
    "\U0000FE0F\U0000200D]+"
)


_ITEM_NUMBER = re.compile(r"^\s*(\d{1,3})\.\s+", re.M)


def numbers_an_item(n: int, counted: list[int]) -> bool:
    """Is "2." at the front only there because it is the second thing in a list? It is left out aloud, and that is so
    for 1 and for one more than the last (`counted`, the list's numbers so far). Any other is what they asked for:
    "96. That's the standard plate." was said without the 96 (2026-12-22)."""
    if n != 1 and n - 1 not in counted[-1:]:
        return False
    counted.append(n)
    return True


def speakable(text: str, counted: list[int] | None = None) -> str:
    """Plain text for the voice and the caption: no markdown, emoji or unit symbols. `counted` is for an answer that
    comes in pieces (numbers_an_item)."""
    counted = [] if counted is None else counted
    for pattern, repl in _MARKDOWN:
        text = pattern.sub(repl, text)
    text = _ITEM_NUMBER.sub(lambda m: "" if numbers_an_item(int(m[1]), counted) else m[0], text)
    text = _EMOJI.sub("", text)
    text = _CONTROL.sub("", text)
    text = _cas_numbers(text, spell=False)  # before the range rules read their hyphens as "to"
    for pattern, repl in _UNIT_WORDS:
        text = pattern.sub(repl, text)
    text = text.replace(_HYPHEN, "-").replace(_JOINER, "")
    # "1 microliters" -> "1 microliter" (but 57.1 milliliters)
    text = re.sub(r"(?<![\d.,])\b(1|one) (microliter|milliliter|nanoliter|liter|microgram|nanogram|milligram|"
                  r"gram|degree|kilobase|base pair|micrometer|nanometer|kilodalton|minute|hour|"
                  r"second)s\b", r"\1 \2", text)
    return re.sub(r"\s+", " ", text).strip()
