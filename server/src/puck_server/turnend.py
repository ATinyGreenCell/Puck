"""Has the scientist finished, or only paused? Judged from the words heard so far.

On the watch Puck waited a fixed second of silence before answering (session.WATCH_END_SILENCE_MS), because
someone who taps to ask pauses to think, and long questions were cut at every pause (2026-12-16). That second
was most of the wait: from the last word to Puck's first, 1.51 s in the median, of which 0.99 s was the
silence (2026-12-18, 86 turns). The words are transcribed during the pause anyway (session.Speculation), so
they can say how long to wait:

* "done": it reads as a whole question or request ("How much agar for a liter?", "Red flashlight.").
  The pause ends sooner.
* "more": it stops where a sentence can't ("...and the", "for a", "um", a comma). The pause gets longer, so
  a breath in the middle of a question doesn't end it.
* "": anything else, and anything that is only a filler or a scrap ("Okay.", "So."): the usual wait.

Measured on the watch's own recordings before it was switched on: bench/20261218-turn-end.
"""

import re

# A sentence doesn't end on these. Words that can end one -- "go on", "that", "I do", "it is", "why" -- don't
# belong here: the replay found "Go on." and "what weights we already have?" called unfinished.
_OPEN_ENDED = frozenset("""
a an the of for with without from by about into onto between per via versus vs to
and or nor but because cause although though unless whether than as like
my your our their its
um uh er erm uhm hmm mm ah eh
plus minus times divided multiplied
very really quite rather
""".split())
_FILLERS = frozenset("um uh er erm uhm hmm mm ah eh".split())
# Said on their own, these begin something more often than they answer anything.
_LEAD_INS = frozenset("okay ok so well right alright all now hey puck um uh er erm hmm actually let's lets see and but".split())
# Short replies that are whole answers (to "Did you mean...?", "Which one?", a ringing timer).
_WHOLE = frozenset("""yes no yeah yep nope sure stop cancel thanks done next back repeat again louder quieter
both neither either continue""".split())
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
# A full stop that ends a word, not a sentence. Cohere writes these mid-sentence and the pause would end on them:
# "Dilute to 1 mg per mL, i.e.", "Use the NEB buffer no.", "See Fig.", "Wait 30 sec." (an audit, 2026-12-18).
# A unit is never in here: "That is 25 mL." is a finished answer, where "Use the NEB buffer no." is not.
_ABBREVIATIONS = frozenset("""approx ca vs eg ie etc no st mr mrs ms dr prof fig figs sp spp var cf al
cv vol inc ltd ssp subsp pv pp ed eds conc temp
jan feb mar apr jun jul aug sept sep oct nov dec""".split())
_LAST_WORD = re.compile(r"([a-z][a-z.]*)\.$", re.I)


def finished(text: str) -> str:
    """'done', 'more' or '' for what has been heard so far (a transcript, punctuation and all)."""
    t = (text or "").strip()
    if not t:
        return ""
    if t.endswith((",", ";", ":", "-", "\u2014", "\u2013", "...", "\u2026")):
        return "more"
    words = _WORD.findall(t.lower())
    if not words:
        return ""
    if words[-1] in _FILLERS:
        return "more"
    if all(w in _LEAD_INS for w in words):
        return ""            # "Okay.", "So, um.", "Let's see.": a run-up, not a request
    if words[-1] in _OPEN_ENDED:
        # Cohere puts a question mark on half a question ("Would there be a need for more plates if, like?"), and
        # on a whole one that ends like this ("...do you have access to?"): neither sooner nor later then.
        return "" if t.endswith("?") else "more"
    if t.endswith("?"):
        return "done"
    if len(words) == 1 and words[0] not in _WHOLE:
        return ""            # one word on its own may be the start of anything
    if words[-1].isdigit():
        # "Add 0.2." reads as finished and is not: the unit is on its way, and a number cut off at a bench is
        # the one thing worth waiting for. (A number WITH its unit ends on the unit's word, not here.)
        return ""
    if (last := _LAST_WORD.search(t)) and last[1].lower().replace(".", "") in _ABBREVIATIONS:
        return ""            # "...buffer no.", "...i.e.": the sentence goes on
    if t.endswith((".", "!")):
        return "done"
    return ""
