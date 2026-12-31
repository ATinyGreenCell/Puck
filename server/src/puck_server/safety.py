"""The one order at the bench that hurts somebody when it is told the wrong way round.

"Does acid go into water or water into acid?" was answered "Water into acid, always. Adding water to concentrated acid can
cause violent splashing.", three times out of four (2026-12-31). The model knows it, as its second sentence shows, and its
first words slip. No prompt makes sure of that, so every sentence it writes is looked at here.

And its reasons follow what it said first: "Adding acid to water can cause violent boiling." came behind it, two times out of
four. So where it has it the wrong way round, Puck's own words are the whole answer, and it isn't listened to any further.
They are true whatever was asked. So this would rather take a good sentence for a bad one than the other way round.
"""

import re

RIGHT = ("Acid into water, slowly, and never the other way round.",
         "Water poured into strong acid can boil on the spot, and throw the acid at you.")

_ACID = (r"(?:(?:the|your|an?|some|that|this) )?(?:(?:concentrated|conc\.?|strong|pure|neat|glacial|fuming|undiluted|stock|"
         r"sul(?:f|ph)uric|hydrochloric|nitric|phosphoric|perchloric|acetic|formic|hydrofluoric|chromic|tri\w+acetic|battery|"
         r"muriatic) )*(?:acid|hcl|h2so4|hno3|h3po4)\b"
         r"(?![- ](?:free|wash\w*|phenol|buffer|proof|resistant|waste|bath|cabinet|trap|dye|stain|red|blue|orange|fuchsin)\b)")
_HOW = (r"(?:,? (?:slowly|gently|carefully|always|dropwise|drop by drop|goes|go|is|gets|being|be|should|must|has to|added|poured|"
        r"put|dripped|mixed|straight|right|directly|in|first)\b)*,?")
_WATER_INTO_ACID = re.compile(
    rf"\bwater\b(?! bath){_HOW} (?:in|into|to|onto|over) {_ACID}|"
    rf"\b(?:add|pour|put|drip|trickle|tip|mix|stir)\w*(?: (?!off\b|out\b|away\b)\w+){{0,2}} water\b(?! bath)[^.;:!?]{{0,60}}? (?:in|into|to|onto) {_ACID}", re.I)
# ...and the right way, which is wrong when it is warned of: "Never add acid to water." (Not "never all at once".)
_ACID_INTO_WATER = re.compile(rf"\b{_ACID}{_HOW} (?:in|into|to|onto) (?:(?:the|your|some|cold|ice|distilled|deionized) )*water\b(?! bath)", re.I)
_TOO_FAST = re.compile(r"[^.;:!?]*\b(?:quickly|fast|all at once|at once|in one go|too|suddenly|without)\b", re.I)
_VIOLENT = re.compile(r"[^.;:!?]*\b(?:violent\w*|explo\w+|splash\w*|splatter\w*|spatter\w*|spit\w*|erupt\w*|dangerous\w*|wrong|unsafe)\b", re.I)
# "Acid first." is only that when it is what they asked.
_ACID_FIRST = re.compile(rf"\bacid\b{_HOW} first\b|\b(?:start|begin) with {_ACID}|\bfirst (?:comes |goes |in goes )?{_ACID}|"
                         rf"\bwater\b{_HOW} (?:second|last|afterwards?)\b", re.I)
_ABOUT_THE_ORDER = re.compile(r"\bacid\b.*\b(?:water|dilut\w*)\b|\b(?:water|dilut\w*)\b.*\bacid\b", re.I | re.S)
# ...and what makes a warning of it: "never pour water into acid", "water into acid can boil".
_WARNED_OFF = re.compile(r"(?:\b(?:never|not|avoid|instead of|rather than|than|if|when|or)\b|n['’]t\b)[^.;:,!?]*$", re.I)
_NEVER = re.compile(r"(?:\b(?:never|not|avoid)\b|n['’]t\b)[^.;:,!?]*$", re.I)
_WHAT_IT_DOES = re.compile(
    r"\W*(?:and (?:it|the (?:mix\w*|acid|water|heat)) )?(?:(?:always|often|also|usually) )?"
    r"(?:can|could|will|would|may|might|makes?|causes?|is|risks?|boils?|releases?|generates?|creates?|gives?|leads?|spatters?|"
    r"splash(?:es)?|spits?|gets|heats?|erupts?)\b(?! (?:always |also |usually |perfectly |quite )?"
    r"(?:fine|safe\w*|ok|okay|right|correct|best|good|how|what|the (?:right|correct|safe\w*|best|proper|usual)|work|do)\b)", re.I)


def tells_it_wrong(sentence: str, asked: str = "") -> bool:
    """Water into the acid, or the acid first when that is what they `asked`, and not as a warning; or a warning of the acid
    going into the water."""
    found = [*_WATER_INTO_ACID.finditer(sentence), *(_ACID_FIRST.finditer(sentence) if _ABOUT_THE_ORDER.search(asked) else ())]
    if any(not _WARNED_OFF.search(sentence[:m.start()]) and not _WHAT_IT_DOES.match(sentence[m.end():]) for m in found):
        return True
    return any(_NEVER.search(sentence[:m.start()]) and not _TOO_FAST.match(sentence[m.end():]) or
               _WHAT_IT_DOES.match(sentence[m.end():]) is not None and _VIOLENT.match(sentence[m.end():]) is not None
               for m in _ACID_INTO_WATER.finditer(sentence))
