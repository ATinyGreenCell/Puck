"""What Puck can do, as one list, so "what can you do?" can't drift from what it really does.

A list like this rots: a feature ships, nobody updates the sentence, and Puck starts describing a
version of itself that no longer exists - or, worse, promises something it can't do. So this is
not prose kept in step by hand. Every group names the command kinds it covers and carries an
example of how to ask for it, and `tests/test_abilities.py` checks both ways round:

- every example really parses to the kind it claims, so Puck never offers a phrase that fails;
- every kind the parser can produce appears here (or in INTERNAL below), so a new ability can't
  be added without saying it out loud.

Adding a command kind and not listing it here fails the tests. That is the whole point.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Ability:
    said: str                 # what Puck says, spoken aloud
    example: str              # how to ask for it: must parse to one of `kinds`
    kinds: tuple[str, ...]    # the command kinds this covers
    watch: str | None = None  # said on the watch instead; "" for what only the puck can do
    watch_example: str = ""   # how to ask for it there, where `example` is something only the puck does
    group: str = ""           # the sentence of the short answer it belongs to (OVERVIEW)


# In the order Puck says them: the bench work first, the housekeeping last.
ABILITIES: tuple[Ability, ...] = (
    Ability("set timers that keep running even if the server goes down",
            "set a timer for 5 minutes",
            ("timer_set", "timer_ask", "timer_cancel", "timer_query", "timer_change",
             "timer_extend", "timer_multi", "timer_clock", "timer_too_long", "alarm_ignore"), group="bench"),
    Ability("walk you through a protocol, step by step, with its timers",
            "start the leaf disc protocol",
            ("protocol_start", "protocol_ask", "protocol_goto", "protocol_stop", "protocol_list",
             "protocol_about", "protocol_timer"),
            watch="walk you through a protocol, where a flick of your wrist is the next step", group="bench"),
    Ability("do lab maths: dilutions, how much to weigh out, ligations, melting temperatures",
            "how do I make 2 litres of 1X TAE from 10X",
            (), group="bench"),   # the brain's calculators, not a command: see labcalc.py and quickparse.py
    Ability("write in your lab notebook, go on with an entry that was cut off, add to the last one, and read it back",
            "note that the gel ran at 120 volts",
            ("note", "note_that", "note_start", "note_go_on", "note_add_to", "note_read"), group="bench"),
    Ability("keep track of what is growing: what each plate is on, how long since you moved it on, and what you said "
            "about it last",
            "what needs moving on",
            ("culture_ask", "culture_moved", "culture_list", "culture_due", "culture_forget"), group="bench"),
    Ability("remember the media you make, so I can read back how you made one last time",
            "list my media", ("recipe_ask", "recipe_list", "recipe_forget"), group="bench"),
    Ability("look over a lab entry once you've dictated it: I ask about amounts that don't add up, offer to remind you of "
            "what comes later, and learn from your answers what you usually use",
            "what have you learned from me", ("usual_list", "usual_forget", "entry_checks"), group="bench"),
    Ability("remember things about your work for good, and learn some by myself each night",
            "remember that my lettuce is in tray 4",
            ("remember", "remember_that", "unremember", "remembered"), group="finding"),
    Ability("keep your to-do list", "add fresh ampicillin to my to-do list",
            ("todo_add", "todo_ask", "todo_done", "todo_read", "todo_remove"), group="bench"),
    Ability("remind you of something on another day, or at a time of day", "remind me on Friday to order agar",
            ("reminder_set", "reminder_ask", "reminder_list", "reminder_cancel", "reminder_move",
             "reminder_again", "reminder_once"), group="bench"),
    Ability("learn routines: you say a few words, and I do the steps you taught me",
            "when I say gel time, set a 45-minute gel timer and note that the gel started",
            ("routine_teach", "routine_list", "routine_forget"), group="bench"),
    Ability("keep a wish list, and draft a skill for each wish overnight, for you to approve",
            "I wish you could flip a coin for me", ("wish_add", "wish_list", "wish_forget"), group="self"),
    Ability("keep a list of what goes wrong with me, and look at each one overnight",
            "report a bug: the timer read out the wrong name", ("bug_add", "bug_ask", "bug_list", "bug_gone"), group="self"),
    Ability("fix my own code overnight when I didn't understand you, for you to approve on your watch, and undo a "
            "fix in one step",
            "what's waiting for me", ("fix_list", "fix_undo", "fix_approve", "fix_decline", "skill_approve",
                                      "skill_decline"),
            watch="fix my own code overnight when I didn't understand you, for you to approve on this watch, and "
                  "undo a fix in one step", group="self"),
    Ability("check on your machines -- the OT-2, the printers, the incubator, your computers -- switch the OT-2's "
            "lights, pause a print or a run, start a print once you say the bed is clear, or a protocol kept on an instrument "
            "that runs PuckOS once the plate is in; stand "
            "down, and I act on none of them",
            "how are my machines", ("machine_all", "machine_status", "machine_act", "machine_can", "machine_print",
                                    "machine_print_go", "machine_print_list", "machine_run", "machine_run_go", "machine_runs",
                                    "stand_down", "stand_up"),
            group="finding"),
    Ability("freeze your machines the moment you say so, then let them go on, or end what they're doing for good",
            "freeze everything", ("machine_freeze", "machine_resume", "machine_kill", "machine_resume_go", "machine_kill_go"),
            group="finding"),
    Ability("search online", "search online for the melting point of agarose", ("lookup",), group="finding"),
    Ability("search your own notes, files and our past conversations, which never go online",
            "search internally for the glycerol stocks", ("lookup_own",), group="finding"),
    Ability("tell you what you tried before and what came of it, and think hard about a problem for a minute",
            "think hard about why my tomatoes won't root", ("think",), group="finding"),
    Ability("find a paper and send it to you, with a free copy when there legally is one",
            "send me the paper on protoplast transformation", ("paper",), group="finding"),
    Ability("tell you the time, the date, and where we are", "what time is it",
            ("time", "date", "location"), group="sensing"),
    Ability("give you the weather and the forecast, from a weather service",
            "what's the weather like tomorrow", ("weather",), group="sensing"),
    Ability("tell you how loud the room is, measure it properly, and say how well I'm hearing you",
            "how loud is it in here",
            ("noise", "speech_level", "calibrate_room", "mic_calibrate", "mic_gain", "mic_gain_ask",
             "mic_gain_range", "hearing_start", "hearing_stop", "hearing_report", "hearing_apply"),
            watch="tell you roughly how loud the room is, and how loud you are in it", group="sensing"),
    Ability("measure how fast a shaker or a stir plate is really going, the light on your plants, the "
            "air pressure, and which way you're facing, with your watch",
            "how fast is the shaker", ("instrument", "sensors", "sensor", "cant_read", "raw_sensor"),
            watch="measure how fast a shaker or a stir plate is really going, the light on your plants, "
                  "the air pressure, your steps a minute, and which way you're facing", group="sensing"),
    Ability("learn your voice, test it against a friend's, and answer only you if you want me to",
            "learn my voice",
            ("voiceprint_learn", "voiceprint_only", "voiceprint_ask", "voiceprint_guest"), group="self"),
    Ability("learn your wake word from recordings made on me",
            "learn my wake word",
            ("training_start", "training_switch", "training_end", "record_noise"),
            # The watch records for it but does not yet run one, so it claims the recording and
            # nothing more (2026-12-18). Over-claiming here is how "ask me there" got said about
            # things the watch could have done all along.
            watch="record Hey Puck and the room, to train a wake word for your watch, and watch your "
                  "wrist to judge the flick", group="self"),
    Ability("read your heart rate and steps from your watch",
            "what's my heart rate", ("body",), watch="read your heart rate and your steps", group="sensing"),
    Ability("tell you my battery, my Wi-Fi signal, and whether anything is broken",
            "is anything not working", ("battery", "health", "wifi", "about_net"),
            watch="tell you your watch's battery, the Wi-Fi signal, and whether my brain or my hearing is broken", group="self"),
    Ability("change my screen: brightness, blackout mode, a flashlight, and whether you get my "
            "face or a quieter wave while I talk",
            "blackout mode",
            ("screen_brightness", "screen_brightness_range", "screen_mode", "screen_style",
             "flashlight"),
            watch="be a flashlight, go red and dim in blackout mode, and make my screen brighter or dimmer",
            watch_example="flashlight on", group="self"),
    Ability("change my voice, my speaking speed, and how much I joke",
            "change your voice to TARS",
            ("voice_set", "voice_ask", "voice_list", "voice_speed", "persona_set", "persona_ask",
             "persona_step", "persona_range", "volume", "volume_ask"), group="self"),
    Ability("whisper, and listen closer so that you can whisper to me",
            "whisper mode", ("whisper_on", "whisper_off", "whisper_ask", "whisper_back", "whisper_louder"),
            watch="whisper, and listen closer so that you can whisper to me", group="self"),
    Ability("say which build I'm running, what changed in it, and what I remember of this conversation",
            "what firmware are you running",
            ("about", "about_firmware", "whats_new", "memory", "forget"),
            watch="say which version I'm running, what changed in it, and what I remember of this conversation",
            watch_example="what version are you running", group="self"),
    Ability("update my watch app by myself, when you wake me or when you aren't using me",
            "update yourself", ("update_now", "update_later"),
            watch="update myself, when you wake me or when you aren't using me", group="self"),
    Ability("lend my brain's place on the box to another model you want to try, one for coding say, and take it back after",
            "take your brain back", ("brain_back", "brain_ask"), group="self"),
    Ability("know how your own builds and tests went, why one failed, and where you left off in a project",
            "how did the build go", ("build_ask", "build_why", "build_tell", "project_list", "project_ask"), group="finding"),
    Ability("delete what you just said for good, from everywhere I keep it, and check that nothing of it is left",
            "forget what I just said",
            ("forget_last",), group="self"),
)

# "What can you do?", said short: the abilities in a sentence for each group, then the way to the whole list. Read out
# whole it was 23 sentences, too long to be heard out (2026-12-20). Every ability names its group
# (tests/test_abilities.py), so a new one has a sentence to belong to, which may then need a word more.
OVERVIEW: dict[str, tuple[str, str]] = {   # group: (said on the bench, said on the watch)
    "bench": ("At the bench, I set timers, walk you through protocols, do lab maths, and keep your notebook, your "
              "to-do list and the routines you teach me.",) * 2,
    "finding": ("I remember your work, search your notes and the web, think problems through, find papers, and "
                "check on your machines and your builds.",) * 2,
    "sensing": ("I tell you the time and the weather, and how loud the room is.",
                "I tell you the time and the weather, measure the room and your shaker, and read your heart rate."),
    "self": ("And I look after myself: my voice and my screen, what changed in me, a wish list of new skills, the bugs "
             "you report, and fixes to my own code.",) * 2,
}
WHOLE_LIST = "Say \"everything you can do\" for the whole list."


def overview(watch: bool = False) -> list[str]:
    """What Puck says to "what can you do?": a sentence for each group (the "And" one last)."""
    here = {a.group for a in ABILITIES if not watch or a.watch != ""}
    return [said[1 if watch else 0] for g, said in OVERVIEW.items() if g in here] + [WHOLE_LIST] + ([HUSH] if watch else [])


# Kinds that are not an ability anyone would ask for: they end or steer something already going.
INTERNAL = frozenset({
    "stop",              # "stop listening": ends the conversation
    "training_sample",   # one recording inside training mode
    "protocol_next", "protocol_back", "protocol_repeat", "protocol_more", "protocol_where",
    "protocol_materials",  # moving about inside a protocol that is already open
    "mic_sample",        # one sentence inside a microphone check
    "note_end", "dictate",  # inside a dictated entry
    "note_leave",        # "no", to going on with one
    "abilities",         # this list itself
    "repeat",            # "say that again": the last answer once more
    "at_once",           # acid in an eye, phenol on a hand, a sleeve on fire: what to do, before anything else (safety.at_once)
    "not_done",          # what was asked in the same breath and isn't done: said, never left out
    "note_delete",       # taking a note out again, which Puck can't: it says where that's done
    "hold_on",           # "just a second", to a question of Puck's: it waits
    "meant_offer",       # "did you mean the flashlight?", when nothing parsed (meant.py)
    "bug_none", "bug_should",  # to "What went wrong?" and "What should I have done?" (bugs.py)
    "wish_answer",       # to what Puck needs to know about a wish (wishes.py)
})


def all_kinds() -> set[str]:
    kinds: set[str] = set()
    for ability in ABILITIES:
        kinds |= set(ability.kinds)
    return kinds


HUSH = "Tap me three times and I'm quiet at once."


@dataclass(frozen=True)
class Only:
    said: str                 # what one body can do and the other can't, worded for either to say
    kinds: tuple[str, ...]    # the command kinds it rests on: the other body turns each of them away


# "What can you do that the bench puck can't?" The model answered it: "Honestly, not much. I'm just a
# lighter version on your wrist" (2026-12-18), which was the opposite of true and was said with every
# confidence. These are the differences as the code has them, for the same reason the list above is not
# prose: `tests/test_abilities.py` runs every kind named here on the other body and requires that it is
# turned away, and requires that everything `session.PUCK_ONLY` turns away on the watch is named here.
# So a feature carried over to the watch (blackout mode, 2026-12-19) cannot stay on the bench's side of
# this answer: the test fails until it is taken off it.
ONLY_ON_THE_WRIST: tuple[Only, ...] = (
    Only("measure a shaker's speed, the light, the air pressure, your steps a minute and which way you're facing",
         ("instrument", "sensor")),
    Only("take a flick of your wrist as the next step in a protocol", ()),     # watch/Protocol.kt: no command to it
    Only("go quiet at three taps", ()),                                        # watch/Quiet.kt
)
ONLY_ON_THE_BENCH: tuple[Only, ...] = (
    Only("wake to Hey Puck with no tap, and check how well that is heard",
         ("hearing_start", "hearing_stop", "hearing_report", "hearing_apply")),
    Only("set a microphone gain", ("mic_gain", "mic_gain_ask", "mic_gain_range", "mic_calibrate")),
    Only("change the face on the screen", ("screen_style",)),
)
# (each body keeps its own timers, so "the same timers" would have been heard as shared ones)
THE_REST_IS_ONE = "Everything else I do the same on both, out of one memory and one notebook. Each keeps its own timers."


def _listed(things: tuple[Only, ...]) -> str:
    said = [t.said for t in things]
    return said[0] if len(said) == 1 else "; ".join(said[:-1]) + "; and " + said[-1]


def differences(watch: bool) -> list[str]:
    """What Puck says when asked how its two bodies differ: what only this one does, what only the other
    does, and that the rest is one Puck (one conversation, one notebook: the user's decision of 2026-12-14)."""
    here, there = (ONLY_ON_THE_WRIST, ONLY_ON_THE_BENCH) if watch else (ONLY_ON_THE_BENCH, ONLY_ON_THE_WRIST)
    where = ("on your wrist", "on the bench") if watch else ("on the bench", "on your wrist")
    return [f"Only {where[0]} can I {_listed(here)}.", f"Only {where[1]} can I {_listed(there)}.", THE_REST_IS_ONE]


def spoken(short: bool = True, watch: bool = False, extra: list[tuple[str, str]] | None = None) -> list[str]:
    """What Puck says to "what can you do?". Short: the headlines, which is already a mouthful
    out loud; otherwise each one with an example of how to ask. extra: (what it does, how to ask) for each
    skill that can run here (skills.Registry.said_here), said before the last, which stays the last."""
    able = [(a.said, a.example) for a in ABILITIES]
    if watch:
        able = [(a.said if a.watch is None else a.watch, a.watch_example or a.example)
                for a in ABILITIES if a.watch != ""]
    if extra:
        able = able[:-1] + [(said, example) for said, example in extra] + able[-1:]
    if short:
        lines = [f"I can {able[0][0]}"]
        lines += [said for said, _ in able[1:-1]]
        lines.append(f"and {able[-1][0]}.")
    else:
        lines = [f"{said[0].upper()}{said[1:]}. Say: {example}." for said, example in able]
    return lines + [HUSH] if watch else lines
