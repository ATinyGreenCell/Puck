"""One WebSocket connection from the puck (XiaoZhi protocol, binary version 1 = raw Opus frames).

Flow: puck hello -> our hello -> listen/start -> Opus mic frames -> (VAD end of speech) ->
stt -> tts start + "thinking" -> [sentence_start + Opus frames]* -> tts stop -> "listening".

Firmware facts this relies on (main/application.cc):
- Entering the speaking state calls ResetDecoder(), and downlink audio that arrives while the
  puck is still in the listening state is dropped. So "tts start" goes out as soon as we know we
  will answer, and the first audio waits MIN_START_GAP after it; otherwise the first word is lost.
- The puck buffers about 1.2 s of downlink audio, so frames are paced against its playback clock.
"""

import asyncio
import contextlib
import contextvars
import secrets
import hmac
import hashlib
import dataclasses
import functools
import json
import logging
import os
import random
import re
import time
import uuid
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import numpy as np
from aiohttp import web

from . import (abilities, audio_archive, bodies, commands, cultures, dictation, health, memory, miccheck, notebook,
               papers, power, protocols, recipes, roomnoise, routines, todo, trace, training, voiceprint, wakecheck,
               weather, wishes)
from . import fixes as fixes_mod
from .fixes import live as fixes_live
from . import lookup as lookup_mod
from . import machines as machines_mod
from . import meant as meant_mod
from . import situation as situation_mod
from . import skills as skills_mod
from . import speech as speech_mod
from . import changelog, claims, gestures, sums, turnend
from . import bugs, entries, followup, freezing, projects, safety, swap, updating, usual, whisper
from . import brain as brain_mod
from . import handback
from . import forget as forget_mod
from . import privlog
from . import personality as personality_mod
from .personality import ALL_GREETINGS, GREETINGS
from .audio import FRAME_MS, IN_RATE, OUT_RATE, Endpointer, OpusIn, OpusOut

# How much of what was heard just before the wake word fired is kept as a training sample.
WAKE_CLIP_S = 2.0
from .brain import split_first_clause
from .config import DATA_DIR
from .machines import stop_words
from .text import speakable, voice_text
from .tiiny_brain import LOOKING, LOOKING_HERE, NO_ANSWER, SAID_IT_ALL

log = logging.getLogger(__name__)

LEAD_S = 0.8            # send at most this far ahead of the puck's playback clock
MIN_START_GAP = 0.15    # between "tts start" and the first audio frame (see module docstring)
TAIL_SILENCE_S = 0.2    # padded after the last word so a late stop only ever cuts silence
TAIL_MARGIN_S = 0.3     # extra wait for the puck's own output latency before "tts stop"
SPECULATE_AFTER_S = 0.25  # start transcribing this far into a pause; used if the pause becomes the end
BREATH_CHARS = 160        # the most that is synthesized at once: ten seconds of speech
SNAPSHOT_WAIT_S = 8.0  # the puck captures and uploads a JPEG; a reboot right after would cut it off
CARRY_GAP = np.zeros(int(IN_RATE * 0.25), np.float32)  # joins a question split by a mid-sentence pause
CARRY_TIMEOUT_S = 1.0     # a "continuation" that never became speech (a cough): answer the original
# While thinking, a sound only counts as the question carrying on once it has this much speech;
# until then the reply's first word is held (at most HOLD_MAX_S), and a cough just lets it go on.
MIN_CONTINUATION_S = 0.25
MIN_CONTINUATION_CLOSER_S = 0.6
READ_AGAIN_AFTER_S = 0.35  # this much more speech after a pause: a guess at the answer has used the box; it reads ahead again
HOLD_MAX_S = 1.0
# With nothing said for this long after a reply (or the greeting), the session ends and the puck
# goes back to standby: the mic stops streaming (lab chatter isn't answered) and it can dim/sleep.
FOLLOW_UP_WINDOW_S = 20.0
# After a one-shot command that is done (a timer set, a note taken, the time told) and didn't end
# in a question: what's left open is mostly for "...and another one". Every second the session
# stays open costs the puck the mic, the radio at full power and the screen (2026-12-14 audit:
# ~0.2% of the battery per 20 s window, ~6% a day at 30 commands).
QUICK_FOLLOW_UP_S = 6.0
ONE_SHOT = {"timer_set", "timer_cancel", "timer_change", "timer_extend", "timer_multi", "timer_query",
            "timer_clock", "note", "todo_add", "todo_done", "todo_remove", "time", "battery",
            "reminder_set", "reminder_cancel", "reminder_move", "reminder_none", "entry_fix", "entry_right", "entry_later",
            "entry_back", "entry_checks", "usual_forget", "routine_teach", "routine_forget", "wish_add", "wish_answer", "wish_forget", "bug_add", "bug_none",
            "bug_should", "bug_gone", "machine_status", "machine_all",
            "machine_act", "machine_can", "machine_resume_go", "machine_kill_go", "stand_down", "stand_up", "brain_back", "brain_ask", "build_tell",
            "flashlight", "location", "body"}
LOCATE_FIRST_S = 0.4    # for where the puck is (kept for hours, so known at once), before the brain reads ahead
TOOL_WAIT_S = 3.0       # for the puck to answer a tool call (timers): it replies in milliseconds
TIMER_ASK_S = 30.0      # after "For how long?", a bare duration ("5 minutes") sets that timer
DICTATION_IDLE_S = 120.0  # dictating a lab entry: this long with nothing said saves it and ends
# How much of a dictated entry the conversation remembers. All of it goes in the notebook; a long
# dictation in the model's prompt is seconds of waiting on every reply after it.
REMEMBERED_ENTRY_CHARS = 600
ENTRY_REMEMBERED = "My lab entry:"
# Training mode: the longest recording that still counts as one sample of each kind
SAMPLE_MAX_S = {"wake_word": 2.5, "not_wake_word": 10.0, "speech": 5.0}
TRAINING_MENU = ("Training mode. Say wake word, not the wake word, noise, lab words, or wrist flick. "
                 "Say done when you're finished.")
# What to do with the wrist, in turn, while the flick detector watches. A flick advances a protocol a
# step and silences a ringing timer, so what matters is not how often a real one is missed -- that
# costs a repeat -- but how often something else is taken for one. Most of these are therefore things
# that must NOT count, and they are asked for at the bench, where they really happen (gestures.py).
FLICK_THINGS = (
    ("a flick", "Flick your wrist, the way you would to go to the next step. Pause between them."),
    ("raising to look", "Now just raise your wrist to look at me, and lower it again. These must not count."),
    ("shaking a tube", "Now shake a tube, or your hand, as if mixing. These must not count either."),
    ("pipetting", "Now pipette, or go through the motion of it."),
    ("reaching", "Now reach for something and bring it back."),
    ("walking", "Now walk a few steps with your arm swinging."),
    ("a flick", "And flicks again, now that I've seen the rest."),
)
FLICK_BATCH = 8           # movements at each, before Puck asks for the next
FLICK_OPENING = ("Wrist flicks. I'll watch what your wrist does and ask you to do a few different "
                 "things, including some that must never count as a flick. Flick your wrist to start.")
# Where to stand and how to say it, in turn: a wake word trained on fifty clips all recorded at
# arm's length in a quiet room is a wake word that fails across the room, which is the complaint
# this is meant to fix. Puck asks for the next one every few samples.
#
# The puck sits on the bench and they move around it. **A watch does not**, and asking for "from
# across the room" on a wrist is asking for something impossible -- the microphone is 40 cm from
# their mouth whatever they do (the user said so, 2026-12-18). What varies on a wrist is how the arm
# is held, what is over it, and the room; and because the watch's wake word is gated on a wrist
# raise, by far the commonest real "Hey Puck" is said with the arm already up. That one is first and
# gets asked for again at the end, because it is the case that has to work.
WAKE_WORD_PLACES = (
    "right where you are now",
    "an arm's length away",
    "a couple of metres back",
    "from across the room",
    "with your back turned",
    "from one side of me",
    "quietly, almost under your breath",
    "quickly, like your hands are full",
    "with the flow hood running, if you can",
    "from wherever you usually stand at the bench",
)
WAKE_WORD_PLACES_ON_THE_WRIST = (
    "with your wrist up, like you're reading the time",
    "with your arm down by your side",
    "with your hand out in front of you",
    "with your wrist turned away from you",
    "with a sleeve or a cuff over me",
    "with your gloves on and your hands in the hood, if you can",
    "leaning over the bench",
    "quietly, almost under your breath",
    "quickly, like your hands are full",
    "with the flow hood running, if you can",
    "with your wrist up again, the way you really would",
)
WAKE_WORD_BATCH = 6   # samples at each, before Puck asks for the next
WAKE_WORD_OPENING = ("Say Hey Puck, then pause. I'll ask you to move about as we go, so I learn it "
                     "everywhere, not just where you're standing now. Start right where you are.")
WAKE_WORD_OPENING_ON_THE_WRIST = (
    "Say Hey Puck, then pause. I'll ask you to hold your arm differently as we go, so I learn it "
    "however you're standing, not just like this. Start with your wrist up, like you're reading the time.")
# A tap, or a pause while they walk somewhere, ends the session and with it training mode. The
# session is not where a five-minute job belongs, so it is picked up again for this long.
TRAINING_RESUME_S = 15 * 60
TRAINING_PROMPTS = {
    "wake_word": "Say Hey Puck, then pause. As many times as you like.",
    "not_wake_word": "Say things that should not wake me, like hey buck or hockey puck, or normal bench talk.",
    "noise": "Recording a minute of the room. Stay quiet until I say done.",
}
NOISE_CAPTURE_S = 60.0    # "record background noise": one continuous clip, for tuning and training
NOISE_KEEP_MIN_S = 10.0   # a capture cut short (a tap, the wake word) is kept if at least this long
VOICE_LEVEL_MIN_S = 0.3   # "how loud is my voice?": less of them than this is not a level
# ...and the room it is held against is the silence that ended the question: the one stretch of the
# recording known to have nobody talking in it, because the end of speech was only called after
# waiting through it. At least this much of it was waited for, and this much of its end is measured
# (the rest is the last word dying away).
ROOM_TAIL_MIN_S, ROOM_TAIL_S = 0.5, 0.4
NO_ROOM_BELOW_DBFS = -90.0   # no microphone in a room reads this: it is silence made by a gate, not heard
# A command that does something (a timer, a note) waits this long for the sentence to go on
# ("set a timer for five minutes... for the gel") before it acts, so it acts once, on all of it.
COMMAND_SETTLE_S = 0.6
# A command that does something waits for the sentence to finish before it acts (_settle): without
# that, "Volume 50... microliters of master mix" set the volume and never heard the rest.
# Questions back wait too: "Set a timer... for five minutes" was asked "For how long?" over its own answer. And "Let me
# think..." before the answer to that: Puck's question is still open, and "Take your time." was said over "Ten minutes."
ASKS_BACK = {"timer_ask", "timer_multi", "todo_ask", "reminder_ask", "reminder_once", "entry_ask", "bug_ask", "protocol_ask", "machine_print",
             "machine_run", "hold_on"}
SIDE_EFFECTS = {*ASKS_BACK, "timer_set", "timer_cancel", "timer_change", "stop", "note", "note_start", "note_end", "note_go_on", "note_add_to",
                "routine_teach", "routine_forget", "wish_add", "wish_answer", "wish_forget", "bug_add", "bug_should", "bug_gone", "machine_act", *commands.A_START,
                "machine_resume_go", "machine_kill_go", "stand_down", "stand_up", "fix_undo", "fix_decline", "skill_approve", "skill_decline",
                "update_now", "update_later", "brain_back", "remember", "unremember", *commands.POINTS,
                "training_start", "record_noise", "todo_add", "todo_done", "todo_remove",
                "reminder_set", "reminder_cancel", "reminder_move", "reminder_again", "entry_fix", "entry_right", "entry_later",
                "entry_back", "entry_checks", "usual_forget", "volume", "whisper_on", "whisper_off", "whisper_back", "whisper_louder", "mic_gain", "mic_calibrate", "forget", "forget_last", "screen_brightness", "screen_mode",
                "screen_style", "instrument",
                "flashlight", "voice_set", "voice_speed", "persona_set", "persona_step",
                "paper",   # (its words go to the catalogues, and it is put on the reading list: like a look-up, below)
                "protocol_start", "protocol_next", "protocol_back", "protocol_goto",
                "protocol_stop", "protocol_timer", "offer_again", "offer_kept", "offer_declined"}
# Walking through a protocol: these move a step or start its timer, so they wait for the sentence
# to finish like any other command. Moving about in one is not kept in the conversation, though:
# two dozen "Step 7." lines would crowd out the talk the model actually needs.
PROTOCOL_STEPPING = {"protocol_next", "protocol_back", "protocol_goto", "protocol_repeat",
                     "protocol_more", "protocol_where", "protocol_materials"}
# What lives on the puck itself (its screen's looks, microphone settings, wake word, recordings made
# through its own microphones): asked for on the watch, Puck says where to ask instead.
# What the watch genuinely cannot do, with the reason it can't -- said instead of a tap that does
# nothing, and never "that comes with my next update", which is what an unknown tool answers on old
# puck firmware and wasn't true.
#
# Measuring the room, recording its noise and the guided training sessions are NOT in here any more
# (2026-12-18). They are pure microphone work: the audio arrives through the same Opus path from
# either body, `long_mode` already holds the session open for them, and nothing in them reaches for
# the puck's hardware. The watch records what the watch hears, which is the point -- a wake word for
# the watch has to be trained on the watch's own microphone (training.py).
PUCK_ONLY = {
    # (with what the wrist can do instead: "ask me there" is no answer to someone asking whether
    # they are being heard, which is what a mic check on the watch is for)
    "mic_": "My microphone gain is fixed on your wrist: only the bench puck's can be set. Ask how loud "
            "your voice is, and I'll measure how well I hear you here.",
    # (blackout mode is not here since watch app 1.6.10: red only and dim is something any screen can
    # do, and a refusal spoken aloud in a room kept dark was the worst answer there was to it)
    "screen_style": "That's the puck's own screen on the bench. Ask me there.",
    "hearing_": "I can't check my hearing here yet: I have no wake word on the watch, so there'd be "
                "nothing to measure. Ask me on the bench puck.",
}
# What these say is read from their own notebook, list, protocols or memory.
READS_THEIRS = {"culture_ask", "culture_moved", "culture_list", "culture_due", "recipe_ask", "recipe_list",
                "culture_forget", "recipe_forget",
                "note_read", "remembered", "unremember", "todo_read", "todo_add", "todo_done", "todo_remove", "protocol_about",
                "routine_list", "routine_teach", "routine_forget", "wish_list", "wish_add", "wish_answer", "wish_forget",
                "bug_list", "bug_add", "bug_should", "bug_gone",
                "protocol_list", "protocol_start", "protocol_stop", "protocol_timer",   # (its title, a step's words)
                "reminder_set", "reminder_ask", "reminder_once", "reminder_list", "reminder_cancel", "reminder_move", "reminder_again",
                "entry_fix", "entry_right", "entry_later", "entry_ask", "entry_back", "usual_list", "usual_forget",
                "build_ask", "build_why", "build_tell", "project_list", "project_ask",   # (their projects' names, and what is in them)
                "body", "fix_list", "skill_approve", "skill_decline"}
PROTOCOL_OFFER_S = 45.0   # after "say start when you want the timer", a bare "start" is that timer
ANSWER_WITHIN_S = 90.0    # on the watch, a bare "yes" this long after Puck last spoke answers it
TODO_ASK_S = 30.0         # after "What should I add?", the next thing said is the to-do item
WHICH_ASK_S = 30.0        # after "Which one?", the name of one is the answer (from when Puck has said them all)
# Asking what's new again this soon carries on down the release notes instead of starting over.
WHATS_NEW_GOES_ON_S = 120.0
# The release notes summed up or explained by the model (session._whats_new): what it is shown, and how long it may be.
SUM_UP_RELEASE = """These are the release notes of the newest version of Puck, the lab assistant you are. Each line is \
one change, as the person who uses you would have seen it.

{headlines}

Say what changed in this release in one or two short spoken sentences of at most twenty words each, in plain words for \
a scientist who doesn't write code: the change they will notice most, not how it was done. Speak as Puck, in the first person ("I now..."). Say only what these \
notes say. No lists, no markdown, no version numbers."""
EXPLAIN_UPDATES = """These are the release notes of Puck, the lab assistant you are: its newest releases, newest first.

{notes}

Answer the question about them in at most three short spoken sentences of at most twenty words each, in plain words \
for a scientist who doesn't write code: what changed for them and what it means for them, not how it was done. Speak as Puck, in the first person \
("I now..."). Say only what these notes say, and if they don't answer the question, say so. No lists, no markdown, \
no version numbers unless they are asked for."""
# (Asked for "one or two sentences", the box's model said four, 30 s of speech: the length they had asked to be spared.)
UPDATES_MOST_TOKENS = 160
SUMMARY_SENTENCES, EXPLAINED_SENTENCES = 2, 3
_RELEASE_SUMMARIES: dict[str, list[str]] = {}   # each release in a sentence or two, made once while Puck runs
_SHOWN_IN: set[str] = set()   # fixes said on a watch's screen to be in, this run (session._fixes_in_to_watch)
_GOING_IN: set[str] = set()   # those you have said yes to, until they are in (Session._put_fix_in)
_PUTTING_IN: set[asyncio.Task] = set()   # (held: a connection that goes takes its own tasks along, and never these)
# After "Did you mean the flashlight?", a yes carries that out (meant.py). The session itself closes
# after 20 s of silence, so this only has to outlast one answer.
MEANT_OFFER_S = 30.0
MOST_FIXES_SHOWN = 5      # fixes sent to the watch's screen at once
MENTION_AFTER_S = 1.2     # after the first reply, before saying what is waiting (if nothing else has started)
NEWS_BEGUN_S = 2.0        # what it mentions counts as told once it has gone on for this long (Session._heard_of)
NEWS_WAITS_S = 15.0       # ...and what comes of a yes to a fix is said within this long, or in another conversation
FIX_GOING_IN = "Putting it in."   # (on the screen: two or three seconds later it is in, and said to be)
FIX_RESTART = "That fix is in my files, but I have to restart to use it. I'm back {back_in}."
FIX_HERE = "Approve or decline {it} on this watch's screen."
FIX_THERE = "Approve or decline {it} on your watch's screen: open Puck there."
FIX_VIEW_S = 180.0        # the session held open while a fix's face is up on the watch
AGAIN_AFTER_S = 2.0       # at most one list sent again this often, for answers to an out-of-date one
FIX_DECLINED = "Set aside: I won't draft that one again."
FIX_ONLY_YOURS = "That's for your own watch or puck: I don't take it from here."
# Starting a print heats a nozzle and a bed and moves the printer: asked for on your own watch or puck only (its own
# key), not by a Shortcut or anything else holding the shared token -- nor on a guess (meant.py never offers it).
PRINT_ONLY_YOURS = "Starting a print is for your own watch or puck: I don't take it from here."
RUN_ONLY_YOURS = "Starting a run is for your own watch or puck: I don't take it from here."   # (machines/runs.py)
# A printer alert's conversation over the watch's lock screen ("locked" in its listen start): whoever holds the watch
# then may ask about the printers and pause one, and nothing else -- not the notebook, the memory, starting a print,
# "say that again" (an answer from before), or the model (the second review of the watch, 2026-12-21). ("Stop" ends a
# conversation, and stops a print whose file is still going up: so "cancel the print" may as well.)
LOCKED_SAY = "Unlock your watch for that."
# What they put on record in their own words: no word of it goes into a web search (remember_command)
PUT_ON_RECORD = frozenset({"note", "note_add_to", "todo_add", "remember", "routine_teach", "wish_add", "wish_answer", "bug_add",
                           "bug_should", "reminder_set", "reminder_once", *commands.POINTS})
# An act of a machine that the model understood they want, and that is done only when they ask for it themselves (handback.py)
ONLY_OUTRIGHT = "I only do that when you ask for it outright. Say: {words}."
ONE_THING = "One thing at a time: ask me for the rest after this."   # (in front of an offer, which a yes has to follow: commands.LEFT_OUT otherwise)
# So often the model is asked one question, whatever it hands back: as it stands, for other words, and without that way out. ("Is the block
# still hot, jacques has my plate ready" went round 479 times in a minute, and until the box was switched off: a review, 2027-01-01.)
MOST_ASKED = 3
LOCKED_MAY = frozenset({"machine_status", "machine_all", "machine_can", "machine_freeze", "machine_kill", "stop", "at_once"})
# Of the ways to end a conversation, those that stop a print on its way to a printer too: not "bye", nor "stop talking"
STOPS_A_START = re.compile(r"\b(?:stop|cancel)\b(?! (?:listening|talking|whistling))", re.I)
# A print's "Is the bed clear?" waits this long for its yes, from when it was said to the end (Session._offer): time to
# go and look at the bed. That is longer than a conversation stays open after it (FOLLOW_UP_WINDOW_S), so the offer is
# kept by device for the watch's next one too (_PRINT_OFFERS) -- and the yes still has to be the next thing said, on
# the same watch, to that very offer.
PRINT_OFFER_S = 90.0
# ...and a yes to it after that, with nothing else said in between, is told so, never answered by the model: it had
# seen "Is the bed clear? Say yes to start it." and could say the print was starting. So is the bed said to be clear
# when no print was offered at all.
PRINT_ANSWERED_LATE_S = 600.0
PRINT_LAPSED = "That offer had lapsed, so I didn't start anything. Ask me to print it again."
RUN_LAPSED = "That offer had lapsed, so I didn't start anything. Ask me to run it again."
_PRINT_OFFERS: dict[str, tuple] = {}   # device -> the print offer it heard, open now (Session._meant): the one a yes takes


def drop_print_offer(device: str) -> None:
    """The device unpaired, or paired with a new key (app._end_away_sessions): a print offer it heard under the old key
    is over -- for the watch's next conversation, and for any still holding it, which a yes asks for the device's very
    offer (command_for). It was kept, and the watch's first conversation under the new key had it to say yes to (the
    decision, 2026-12-21)."""
    _PRINT_OFFERS.pop(device, None)


# An alert waits this long at most for an act Puck has just announced to begin (machines.Act; Session.alert).
ALERT_WAITS_S = 8.0
# Why the watch ends an answer when nobody asked it to stop: they only looked away (PuckClient.hush, finish). A timer
# about to be set is set then, and so is what was announced done.
LOOKED_AWAY = frozenset({"left", "behind the watch face", "out of sight"})
# A printer alert stops what the conversation is doing to be said: a turn that begins as that is stopped is stopped too,
# this many times at most -- then the alert is handed back, to be said at the next look (Session.alert).
ALERT_STOPS = 3
ALERT_BEGUN_S = 1.0   # a tap this long after an alert began to sound was for the alert (Session._say_alert)
# ...but not what they are telling Puck in that moment. A note, a to-do or a timer said in the second or so before an
# alert was gone, without a word (a review, 2026-12-22). So they are heard to the end of the sentence first, and what it
# has Puck do is done and answered: 3 s after their last word, mostly. If they talk on, or the ear, the voice or the
# watch hangs, the alert comes after this long all the same, and the rest is seen to behind it. (4 s cut off "Timer set
# for ..." when it came in the middle of their sentence.)
ALERT_HEARS_THEM_OUT_S = 5.0
BEHIND_AN_ALERT_S = 0.3   # a breath between an alert and what is told behind it
# Offers that aren't guesses at what was meant (meant.py, a machine's name heard wrong): what Puck asked outright, and
# the yes to it. The nightly review counts the yeses to its guesses only (review._SAID_YES).
OFFERED_NOT_GUESSED = frozenset({*commands.A_START, "machine_resume_go", "machine_kill_go", "fix_undo", "fix_decline", "skill_approve", "skill_decline",
                                 "unremember", "forget_last", "timer_set", "reminder_set", "reminder_cancel",
                                 "reminder_move"})
# Answering only the user (voiceprint.py) never covers these: stopping a ringing timer, or anything
# about a timer at all. Whoever is standing nearest may be the one who has to stop it. (So with the machines: to stop
# them, not to have them go on.)
ANYONE_MAY = ("stop", "timer_", "alarm_", "protocol_", "machine_freeze", "machine_kill")
CARRY_MAX_S = 20.0        # a question pieced together across pauses stops growing here
MAX_CONTINUATIONS = 3     # ...or after this many pieces (overheard talk would merge forever)
# On the watch someone taps to ask, so a pause is more often thinking than the end (2026-12-16: long
# questions were cut at every pause). The answer is prepared during the wait, so it rarely costs time.
WATCH_END_SILENCE_MS = 1000
# A "listen start" this soon after Puck told the watch the next sound is theirs (stop_tts) is the watch turning its
# microphone on again by itself. Later than that, it is a tap to talk. (A spoken answer plays out for a few seconds
# after its last word is sent, and the watch waits for that before it listens.)
HANDED_BACK_S = 30.0
# ...unless the words heard during the pause say more (turnend.py). Replayed on the watch's 107 requests of 14-17
# December (bench/20261218-turn-end): ending a finished one after 0.6 s answers 0.39 s sooner on average and cut
# one question short, which went on with the volume a calculator would have asked for anyway; 0.55 s cut two.
WATCH_DONE_SILENCE_MS = 600
WATCH_MORE_SILENCE_MS = 1500   # "...and the", "for a", "um": a breath in the middle, not the end
WATCH_QUICK_MAX_SPEECH_S = 10.0   # past this much talk a finished sentence is usually followed by another
WATCH_MAX_UTTERANCE_MS = 30000
WATCH_CARRY_MAX_S = 45.0
WATCH_MAX_CONTINUATIONS = 6
ENTRY_END_S = 20.0        # for the last pieces of a lab entry to be written down, once they say it is over...
ENTRY_CUT_OFF_S = 4.0     # ...and when the connection went: the server may be stopping, and systemd doesn't wait long
# Back after a call had cut off a lab entry (2026-12-17). Only after a tap, if they say nothing first, and once:
# a watch that speaks up by itself after a call would do it in front of whoever is there.
GO_ON_OFFER = "Shall we pick up where we left off on the lab note?"
GO_ON_OFFER_AFTER_S = 2.0   # (they begin to talk up to 1.3 s after a tap)
GO_ON_ANSWER_S = 30.0
# What Puck has asked and waits to hear answered, each kept in an attribute of its own (None: nothing asked) with the
# moment it was asked in it, and how long it waits. One list, for whoever has to know that a question is open: an alert
# closes them all (_close_questions), and what Puck says or does by itself waits for the answer (_question_open).
OPEN_QUESTIONS = {
    "_meant": MEANT_OFFER_S,             # "Did you mean ...? Say yes, and I will." (a print's: PRINT_OFFER_S)
    "_go_on_offer": GO_ON_ANSWER_S,      # "Shall we pick up where we left off on the lab note?"
    "_timer_ask": TIMER_ASK_S,           # "For how long?"
    "_remind_ask": followup.WAITS_S,     # "When?", "What should I remind you of?"
    "_entry_ask": entries.WAITS_S,       # "... but you weighed 4.265. Did you mean 4.26 grams per liter?"
    "_bug_ask": bugs.WAITS_S,            # "What should I have done?", "What went wrong?"
    "_wish_ask": wishes.WAITS_S,         # "I have a question about your wish, ...: How does the plate reader connect?"
    "_todo_ask": TODO_ASK_S,             # "What should I add?"
    "_which_ask": WHICH_ASK_S,           # "Which one?"
    "_protocol_suggested": TODO_ASK_S,   # "Say run it to start."
}
# What is said to an offer without being its yes (commands.answer_to_offer) is answered by Puck itself, never by the
# model: it has just read the question, and could say the print is starting.
NOT_ITS_YES = {"no": "offer_declined", "later": "offer_kept", "unsure": "offer_again"}
ASKED_AGAIN_AT_MOST = 2   # "Okay.", "Yes, but ...": asked once more, this often; then it is a no
# After these the offer is still open, and waits from when it was asked again.
KEEPS_THE_OFFER = frozenset({"meant_offer", "offer_again", "offer_kept", "repeat", "hold_on"})
# What is said to a printer that has just called for them, also while everything they say is written down or kept.
TO_AN_ALERT = frozenset({"machine_act", "machine_status", "machine_all", "machine_freeze", "stand_down"})
NO_WORDS_LONG_S = 180.0   # ...and while dictating, training or recording on purpose
NO_WORDS_CLOSE_S = 45.0   # only noise, never a word, for this long: end the session anyway
UNDO_WINDOW_S = 45.0      # after setting a timer, "cancel that" / "make it ten" mean that timer
READ_BACK_WORDS = 60      # of a long lab entry read back, about this many at a time, in whole sentences...
READ_BACK_REST = "There's more: say go on, and I'll read the rest."
READ_BACK_GOES_ON_S = 300.0   # ...and "go on" this soon after is the rest of it: all, unless that takes minutes
READ_BACK_REST_WORDS = 400
# What they may ask of again with "What about now?", this soon after and with nothing said in between
READINGS = frozenset({"speech_level", "noise", "sensor", "instrument", "body", "battery", "wifi", "health", "machine_status",
                      "machine_all", "volume_ask", "build_ask"})
READING_AGAIN_S = 180.0
LIGHT_FOR_S = 3600.0      # so long "the lights" are the ones Puck switched last...
LIGHT_BY_IT_S = 120.0     # ...and "it" or "them", said next
CORRECTION_WITHIN_S = 180.0   # "no, it's ..." this soon after the model's answer puts that answer right
GREETING_TOOL_WAIT_S = 1.0  # checking for a ringing timer before greeting (old firmware: no answer)
JUST_WOKE_S = 12.0        # "the first thing said after the wake word" (or a tap on the watch) lasts at most this long
# A ringing timer opens a conversation by itself (the puck says "timer" instead of a wake word) so
# "stop" works without the wake word: no greeting, only stop-like replies count, open this long.
ALARM_WAKE_TEXT = "timer"
# The puck opens a conversation with this when the battery gets low, so the warning is *said*.
# Before this, the only warning was an icon, on a screen the puck switches off when idle on
# battery: it ran flat silently (2026-12-14).
BATTERY_WAKE_TEXT = "battery low"
ALARM_SESSION_S = 180.0
UNSAVED_NOTES = DATA_DIR / "unsaved-notes.md"  # where a note goes if the notebook can't be written
UNSAVED = "Your last note isn't in the notebook: I couldn't write to it. I kept it on the server, and I'll try again."
# What they had said when the connection went is written all the same if it is one of these, and they hear so when they
# are back. Nothing else is done for somebody who has gone: a timer they know nothing of, a print least of all.
WRITTEN_ANYWAY = {"note", "remember", "todo_add", "reminder_set", "note_start", "note_go_on", "note_add_to", *commands.POINTS}
HEARD_BEFORE = "I heard you before the connection went."
HEARD_SOME = "I heard you before the connection went, maybe not to the end."
MAYBE_CUT = " (maybe cut off)"
# The same behind an alert that couldn't wait for it any longer (Session._behind_the_alert). They are there, so a timer
# is set as well, and what isn't done is said.
DONE_BEHIND_AN_ALERT = WRITTEN_ANYWAY - {*commands.POINTS} | {"timer_set"}   # ("that" may be the alert by now)
HEARD_BEFORE_THE_ALERT = "I heard you before the alert."
HEARD_SOME_BEFORE_THE_ALERT = "I heard you before the alert, maybe not to the end."
# ...and what of it isn't done (_left_undone, reply_to_audio): not said when it is asked for again, and done then
NOT_ALL_DONE = re.compile(r" I (?:haven't|can't say whether) [^.:]*: (?:ask me again|have a look)\.$")
# An alert doesn't wait for these, though they do something: it closes a question back, a search takes long, and with
# the rest the microphone isn't for telling Puck anything for a while.
NOT_BEFORE_AN_ALERT = frozenset({*ASKS_BACK, *NOT_ITS_YES.values(), "paper", "mic_calibrate", "training_start",
                                 "record_noise"})
NOTHING_TO_TELL = frozenset({"stop", "hold_on", *NOT_ITS_YES.values()})   # (nobody waits to hear what came of these)


def keep_note(text: str, when: datetime) -> bool:
    note = f"\n## {when:%Y-%m-%d %H:%M}\n\n{text}\n".encode()
    try:
        UNSAVED_NOTES.parent.mkdir(parents=True, exist_ok=True)
        with open(UNSAVED_NOTES, "ab", buffering=0) as f:
            upto = f.tell()
            try:
                while note:
                    note = note[f.write(note):]
                os.fsync(f.fileno())
            except OSError:   # (half a note would go into the notebook as if it were all of it, once there is room)
                f.truncate(upto)
                raise
        log.error("kept the note in %s instead", UNSAVED_NOTES)
        return True
    except OSError as e:
        log.error("couldn't keep the note anywhere (%s). Its text: %s", e, text)
        return False


def write_unsaved() -> list[tuple[str, str]]:
    """The notes kept there go into the notebook, if it can be written again. Those that still wait."""
    try:
        return notebook.add_kept(UNSAVED_NOTES)
    except (OSError, ValueError) as e:
        log.error("couldn't look through %s: %s", UNSAVED_NOTES, e)
        return []


# The model can only talk: a sentence claiming it did something is replaced before it's spoken.
_CLAIM = re.compile(
    r"\bi(?:'?ve| have| just)? (?:set|started|created|scheduled|cancell?ed|stopped|saved|noted|added|logged|"
    r"recorded|written|turned (?:on|off)|silenced|dismissed|emailed|e-mailed|sent|ordered|deleted|called|"
    r"booked|posted|messaged|texted|printed|uploaded|shared)\b|"
    r"\b(?:timer|alarm|reminder)s? (?:is|are|has been|have been) (?:now )?(?:set|started|cancell?ed|stopped)\b|"
    r"^(?:okay,? |sure,? |done,? |alright,? )?(?:timer|alarm|reminder)s? (?:set|started|cancell?ed)\b|"
    r"\bi(?:'?ll| will) (?:remind|alert|ping|notify|wake) you\b|\bi(?:'?ll| will) (?:let you know (?:when|once|if|as soon as)|tell you (?:when|as soon as|once (?!more\b|again\b)))\b|"
    r"\bi(?:'?ll| will) (?:(?:stay|keep|be) (?:quiet|silent)\b.{0,30}\bunless (?!you\b)|only (?:bother|disturb|interrupt|ping|buzz|tell) you (?:if|when|once|unless)\b)|"
    r"^(?:okay,? |sure,? )?noted\b|"
    r"^(?:okay,? |sure,? |done,? |got it,? )?(?:(?:i'?m )?(?:setting|starting) (?:a|the|your) (?:[\w'-]+ ){0,3}?(?:timer|alarm)|"
    r"(?:your |the )?(?:timer|alarm)(?:'?s| is) (?:now )?(?:running|going|on)\b|(?:reminder|timer|note) (?:created|set|saved)|"
    r"(?:that'?s |it'?s )?saved\b|(?:it'?s|that'?s) (?:now )?(?:in your notebook|on your (?:to-?do )?list))|"
    r"\bi(?:'?ve| have|'ll| will)? (?:just )?(?:put|add(?:ed)?|made?|save[d]?|note[d]?) (?:that|it|this|a note)\b.{0,20}\b(?:list|notebook|note)\b|"
    r"\bi(?:'?ll| will| have|'ve)? remember(?:ed)? (?:that|this|it)\b(?! you| we| from)|"
    r"\bi(?:'?ll| will) (?:check back|keep an eye on the time)\b|"
    r"\bi(?:'?ve| have) (?:just )?(?:turned|dimmed|brightened|updated|forgotten|erased|cleared|raised|lowered|muted)\b|"
    r"\bi(?:'?ve| have|'ll| will) (?:just )?ma[dk]e a note\b|^message sent\b|^(?:volume|brightness) is (?:now )?at\b.*\bnow\b|"
    r"^(?:okay,? |sure,? |alright,? )?(?:i'?m|i am|i'?ll|i will) (?:slowing down|speeding up|talking (?:slower|faster)|"
    r"speaking (?:slower|faster))\b|^(?:okay|sure|alright),? (?:slowing down|speeding up|talking (?:slower|faster))"
    r"(?: a (?:bit|little|lot))?[.!]?$|\bi(?:'?ve| have)? (?:changed|switched) (?:back )?(?:to )?(?:my|the) (?:\w+ )?(?:voice|speed)\b|"
    r"\bi(?:'?ll| will) (?:speak|talk) (?:more )?(?:slowly|quickly|slower|faster)\b|"
    r"\b(?:my )?(?:humou?r|honesty)(?: setting)? (?:is )?now (?:at|set)\b|\bi(?:'?ve| have)? (?:set|turned) (?:my )?(?:humou?r|honesty)\b", re.I)
_EXPLAINING = re.compile(r"^(?:when|while|once|if|after|before|until|unless)\b|.*\bby saying\b", re.I | re.S)
# Training recordings whose words don't fit their category are kept but flagged for review.
_WAKE_LIKE = re.compile(r"\b(?:puck|pock|puk|buck|pack|pug|park|book|poke|pook|puke)\b", re.I)
_HEY_PUCK = re.compile(r"\b(?:hey|hi)\b\W*\bpuck\b", re.I)
_SILENCE = np.zeros(int(OUT_RATE * TAIL_SILENCE_S), np.int16)


def _words(text: str) -> set[str]:
    return set("".join(c.lower() if c.isalnum() or c.isspace() else " " for c in text).split())


_GREETING_WORDS = set().union(*(_words(g) for g in ALL_GREETINGS))


def _is_greeting_echo(text: str, greeting: str = "") -> bool:
    """A transcript made only of our own greetings' words: the greeting leaked into the mic. But what somebody would
    ask is theirs, unless the one that was played (`greeting`) says it too: "What do I need?" in one breath with "Hey
    Puck" got silence, because one greeting asks "What do you need?" and another has an "I" in it (2026-12-22)."""
    words = _words(text)
    if not words or not words <= (_GREETING_WORDS | _words(greeting)):
        return False
    if "?" not in text and not words & {"what", "do"} and not commands.is_go_ahead(text):
        return True
    return any(_in_order(text, played) for played in ([greeting] if greeting else ALL_GREETINGS))


def _in_order(text: str, line: str) -> bool:
    """Whether the line has all of these words, and in this order."""
    left = iter(re.findall(r"\w+", line.lower()))
    return all(word in left for word in re.findall(r"\w+", text.lower()))


def keeps_the_offer(cmd: commands.Command | None) -> bool:
    """Is the offer still open after this? The last of it counts: "Timer set for 28 minutes. Is the bed clear?" """
    return cmd is not None and commands.parts(cmd)[-1].kind in KEEPS_THE_OFFER


def _is_stop_not_echo(text: str) -> bool:
    """A short "stop" of their own, not "say stop to turn it off" leaking from the speaker."""
    words = re.findall(r"[a-z']+", text.lower())
    return len(words) <= 6 and not {"say", "to", "done"} & set(words) and commands.is_stop_while_ringing(text)


def _strip_greeting_echo(text: str, greeting: str) -> str:
    """"Puck here, what's up? Calibrate the microphone." -> "Calibrate the microphone.": the greeting
    leaked into the mic and was kept as the first half of a paused question, and in front of a
    command it hid the command (it went to the model instead, 2026-12-13)."""
    said = re.findall(r"[a-z0-9']+", greeting.lower())
    words = list(re.finditer(r"[A-Za-z0-9']+", text))
    if not said or len(words) <= len(said) or [w.group(0).lower() for w in words[:len(said)]] != said:
        return text
    return text[words[len(said) - 1].end():].lstrip(" ,.!?;:-") or text


def _voice_name(name: str) -> str:
    """How a voice's name is said: "TARS", "Onyx" (Kokoro's am_onyx), "lab coat"."""
    if name in ("tars", "case"):
        return name.upper()
    return name.split("_", 1)[1].capitalize() if "_" in name else name


# Kokoro's voices, by what their names start with (af_heart: an American woman).
_KOKORO_GROUPS = (("af_", "American women"), ("am_", "American men"), ("bf_", "British women"), ("bm_", "British men"))


def _kokoro_groups(ids) -> list[tuple[str, list[str]]]:
    """Kokoro's voices in groups, each by its spoken name; any that fit none ("ef_dora") together at the end."""
    out, placed = [], set()
    for start, group in _KOKORO_GROUPS:
        names = sorted(i for i in ids if i.startswith(start))
        placed |= set(names)
        if names:
            out.append((group, [_voice_name(n) for n in names]))
    if rest := sorted(set(ids) - placed):
        out.append(("And", [_voice_name(n) for n in rest]))
    return out


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1] if names else "nothing else"


_PROMISES_A_ROUTINE = re.compile(r"\b(?:when(?:ever)?|if|each time|every time) you say\s+[\"“'‘]?(?P<words>[^,\"”'’]{1,40}?)"
                                 r"[\"”'’]?\s*,\s*i(?:'?ll| will)\b", re.I)


def _a_routine_it_doesnt_have(words: str) -> bool:
    """Words the model promised to act on that are neither Puck's own (stop, next, hey Puck) nor a routine's: a
    promise Puck can't keep. ("When you say stop, I'll silence the alarm" is true, and stays: the third review.)"""
    if not commands.strip_wake(words).strip():
        return False
    return routines.known(words) is None and routines.trigger_trouble(words) == ""


def _claim_fix(sentence: str, asked: str = "") -> str | None:
    """What to say instead of a model sentence claiming an action, or None if it's fine. asked: what it answers, where
    nothing was looked up for it (claims.py)."""
    if (m := _PROMISES_A_ROUTINE.search(sentence)) is not None and _a_routine_it_doesnt_have(m["words"]):
        return ("I haven't learned that. To teach me a routine, say: when I say, the words, then what I should do, "
                "like set a timer or note something.")
    instead = claims.instead(asked) if asked else ""
    if _EXPLAINING.match(sentence.strip()) or \
            not _CLAIM.search(sentence) and not (instead and claims.says_done(sentence)):
        return None
    if instead:
        return instead
    if re.search(r"\b(?:timer|alarm|remind|minutes?|seconds?|hours?)\b", sentence, re.I):
        return "I haven't set anything: to set a timer, say set a timer for, and the time."
    if re.search(r"\b(?:to-?do|todo|task list|your list)\b", sentence, re.I):
        return "I haven't added anything: say add, then the task, to my to-do list."
    if re.search(r"\b(?:humou?r|honesty)\b", sentence, re.I):
        return "I haven't changed anything: say set humor to, or set honesty to, and a percentage."
    if re.search(r"\b(?:slow|slowing|slowly|speed|speeding|faster|slower|quickly|voice|pace)\b", sentence, re.I):
        return "I haven't changed anything: say talk slower, talk faster, or change your voice to, and a name."
    if re.search(r"\b(?:note|noted|saved|wrote|written|logged|recorded|notebook)\b", sentence, re.I):
        return "I haven't saved that: to save a note, say note that, and what to write."
    return "I can't do that myself. I can only talk."


async def _and_then(lines: AsyncIterator[str], more: str) -> AsyncIterator[str]:
    async for line in lines:
        yield line
    yield more


def _ends(text: str) -> str:
    """A line that is spoken on its own gets a full stop, so the voice falls at the end of it."""
    text = text.strip()
    return text if not text or text[-1] in ".?!:;" else text + "."


NOTE_WRITTEN = {"saved": "Noted.", "kept": "I couldn't write to the notebook, so I kept the note on the server.",
                "lost": "Sorry, I couldn't save that note."}
REMEMBERED = "I'll remember that."


def _said_at(message: dict) -> str:
    """When a message of the conversation was said, as the memory keeps it: only the day, where it isn't known yet
    (Conversation.stamp)."""
    at = message.get("at")
    return datetime.fromtimestamp(at).isoformat(timespec="seconds") if isinstance(at, (int, float)) else \
        f"{datetime.now():%Y-%m-%d}"


def _kept_as(how: str, asked: str, said: str) -> str:
    """"Noted, with your question: Load 4.2 microliters." What was kept is said, so that the wrong thing is heard."""
    sentences, rest = brain_mod.pop_sentences(said)
    if len(said.split()) > 40 and sentences:
        said = f"{sentences[0]} And the rest of it."
    return f"{how}{', with your question' if asked else ''}: {_ends(said)}"


class Turn:
    """Timestamps for one question -> answer, logged as a single latency line.

    Marks are absolute (monotonic) so work done speculatively before the end of speech counts as
    zero wait, not negative time."""

    def __init__(self, speech_s: float, endpoint_s: float) -> None:
        self.t0 = time.monotonic()      # when the endpointer declared end of speech
        self.speech_s = speech_s
        self.endpoint_s = endpoint_s    # silence the endpointer waited for before t0
        self.marks: dict[str, float] = {}

    def mark(self, name: str, at: float | None = None) -> None:
        self.marks.setdefault(name, at if at is not None else time.monotonic())

    def rel(self, name: str) -> float | None:
        return max(0.0, self.marks[name] - self.t0) if name in self.marks else None

    def summary(self, sentences: int, speculative: bool) -> str:
        parts = [f"{k} {self.rel(k):.2f}s" for k in ("stt", "first_sentence", "first_audio") if k in self.marks]
        heard = self.rel("first_audio")
        perceived = f" | you stopped talking -> first audio {heard + self.endpoint_s:.2f}s" if heard is not None else ""
        how = " (prepared during the pause)" if speculative else ""
        return f"turn ({self.speech_s:.1f}s speech){how}: " + ", ".join(parts) + f"{perceived} | {sentences} chunks"


def in_breaths(text: str, most: int = BREATH_CHARS) -> list[str]:
    """A long text in pieces the voice can keep up with: at sentence ends, then at semicolons and commas,
    and only then between words. What fits in one stays one."""
    if len(text) <= most:
        return [text]
    sentences, rest = brain_mod.pop_sentences(text + " ")
    parts = [p for p in (*sentences, rest.strip()) if p]
    for mark in ("; ", ", ", " "):
        parts = [piece for part in parts for piece in (_packed(part, mark, most) if len(part) > most else [part])]
    return parts


def _packed(text: str, mark: str, most: int) -> list[str]:
    """`text` cut at some of its `mark`s, into pieces of at most `most` where that is possible."""
    out: list[str] = []
    for bit in text.split(mark):
        if out and len(out[-1]) + len(mark) + len(bit) <= most:
            out[-1] += mark + bit
        else:
            if out:
                out[-1] += mark.rstrip()
            out.append(bit)
    return [piece for piece in out if piece.strip()]


class Quietly(str):
    """Something Puck did and does not say. The flashlight coming on is its own answer; said aloud
    it was "FLASHLIGHT ON" in a room that had been dark and quiet on purpose (the user, 2026-12-19).

    It is still what was done, so it is written in the log and kept in the conversation -- asked a
    minute later whether the light is on, the model has to know -- and it is never given a voice,
    wherever it ends up: `Prepared` passes over it, so no caller can speak one by forgetting to look."""


_REPLY: contextvars.ContextVar["Prepared | None"] = contextvars.ContextVar("reply", default=None)   # the one being made


class Prepared:
    """A reply being produced: sentences from the brain -> speakable text -> synthesized audio.

    Runs ahead of playback (and, when speculative, ahead of the end of speech); playback only
    consumes the queue. Cancelling it closes the brain's stream, so the box stops generating.

    So whatever makes the sentences is past one before it is said: what has to come after that waits for caught_up
    (Session._heard)."""

    def __init__(self, ctx, sentences: AsyncIterator[str], question: str = "",
                 said_it_all: asyncio.Event | None = None) -> None:
        self.ctx = ctx
        self.said_it_all = said_it_all   # speculative: set when it is answered with, for a search it asks for
        self.question = question   # what it answers, as the conversation has it (Conversation.take_back)
        self.queue: asyncio.Queue = asyncio.Queue()
        self.error: BaseException | None = None
        self.first_sentence_at: float | None = None
        self.caught_up = asyncio.Event()   # all of it so far has been heard
        self.caught_up.set()
        token = SAID_IT_ALL.set(said_it_all)   # (the task takes it along)
        self.task = asyncio.create_task(self._produce(sentences))
        SAID_IT_ALL.reset(token)

    async def _produce(self, sentences: AsyncIterator[str]) -> None:
        _REPLY.set(self)
        first, counted = True, []
        try:
            async for raw in sentences:
                if isinstance(raw, Quietly):
                    continue   # done, not said
                sentence = speakable(raw, counted)
                if not sentence:
                    continue
                # A long first sentence is spoken in two pieces so the voice starts sooner, and what a
                # file says (a step, a list of materials) in as many as it takes: one was 355 words long,
                # and they waited 40 s in silence for all of it to be ready.
                pieces = [part for piece in (split_first_clause(sentence) if first else [sentence])
                          for part in in_breaths(piece)]
                first = False
                for piece in pieces:
                    if not any(ch.isalnum() for ch in piece):
                        continue   # "---": nothing to say, and the voice fails on it
                    if self.first_sentence_at is None:
                        self.first_sentence_at = time.monotonic()
                    pcm = await self.ctx.synthesize(voice_text(piece))  # caption keeps `piece`
                    self.queue.put_nowait((piece, pcm))
                    self.caught_up.clear()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # surfaced to the player, which apologizes out loud
            self.error = e
        finally:
            self.queue.put_nowait(None)
            self.caught_up.set()
            aclose = getattr(sentences, "aclose", None)
            if aclose:
                try:
                    await aclose()
                except Exception:
                    pass

    def cancel(self) -> None:
        if not self.task.done():
            self.task.cancel()


class Speculation:
    """Work started during a pause, kept only if the pause turns out to be the end of speech:
    the transcript first, then (once it's known) the whole reply. Dropping it cancels everything
    and rolls the conversation back."""

    def __init__(self, session: "Session", version: int, audio: np.ndarray) -> None:
        self.session = session
        self.version = version
        self.committed = False
        self.dropped = False
        self.prepared: Prepared | None = None
        self.convo_len = len(session.fresh_conversation().settled())
        self.heard_s = len(audio) / IN_RATE
        loop = asyncio.get_running_loop()
        self.stt = loop.run_in_executor(session.ctx.stt_pool, privlog.carried(session._recognizer(still_talking=True)), audio)
        self.stt.add_done_callback(self._on_transcript)

    def _on_transcript(self, fut: asyncio.Future) -> None:
        if self.dropped or self.committed or fut.cancelled() or fut.exception() is not None:
            return
        text = fut.result()
        s = self.session
        # The words reply_to_audio will answer, not the transcript as it came: made from that, the
        # model was shown "Hey Buck, can you hear me?" and opened with "It's Puck, not Buck" -- while
        # the turn itself went on to answer "can you hear me?" (2026-12-18, 13:04).
        asked = s._asked(text, say_so=False) if text else ""
        # ...and the pause is judged on them as well: "Hey Buck, set a timer." did not parse with the
        # call in front, so nothing said "the length is on its way" and the pause ended at 0.6 s.
        # (a call alone is judged as it was heard when that says more is coming: "Hey Puck," with its comma
        # is someone on the way to a question, and spelled right as "Hey Puck." the comma was gone: second review)
        if asked:
            s._freeze_at_once(asked, self.version)   # ("Stop everything!": that waits for no end of a sentence)
        on_the_way = asked in (commands.CALLED, commands.OKAYED) and turnend.finished(text) == "more"
        s._judge_the_pause(text if on_the_way else asked or text, self.version, self.heard_s)
        if asked and s.command_for(asked) is None:  # commands act: never on a guess
            self.prepared = Prepared(s.ctx, s.guarded_reply(asked), question=asked, said_it_all=asyncio.Event())

    def drop(self) -> None:
        if self.dropped:
            return
        self.dropped = True
        self.stt.cancel()
        if self.prepared:
            self.prepared.cancel()
            self.session.conversation.take_back(self.prepared.question, self.convo_len)


@dataclasses.dataclass
class Unfinished:
    """Something they said, or were saying, that nothing has come of yet (Session._take_what_they_said)."""
    sound: np.ndarray
    heard: str                 # its words, where they are known
    silence_s: float | None    # how long they had been silent behind it, None once they had finished
    asked: dict[str, object]   # the questions of Puck's that were open then (OPEN_QUESTIONS)
    trace: "trace.Trace | None"   # its turn, in the rich log


def _left_undone(parts: list[commands.Command], some_done: bool) -> str:
    """What of it wasn't done, so that they ask again."""
    kinds = {c.kind for c in parts}
    if kinds <= {*commands.POINTS} and not some_done:
        return "I haven't kept that: tell me what to keep."   # ("that" is something else by now)
    what = "set the timer" if kinds <= {"timer_set", "timer_ask"} else \
        "started the print" if kinds == {"machine_print_go"} else "started the run" if kinds == {"machine_run_go"} else "done the rest" if some_done else "done that"
    return f"I haven't {what}: ask me again."


def _one_after_the_other(cmds: list[commands.Command]) -> commands.Command | None:
    """Several, as if they had been asked for in one breath (Command.then); None for none."""
    return replace(cmds[0], then=_one_after_the_other(cmds[1:])) if cmds else None


def _fields(cmd: commands.Command) -> dict:
    """A command as the rich log keeps it: what it was taken for, and only what is set."""
    return {k: v for k, v in dataclasses.asdict(cmd).items() if v not in (None, "", 0, False, [], ())} | {"kind": cmd.kind}


class Session(followup.Reminding, entries.AboutEntries, bugs.AboutBugs, wishes.AboutWishes, whisper.AboutWhispering,
              freezing.Freezing, updating.Updating, projects.AboutProjects):
    def __init__(self, ws: web.WebSocketResponse, ctx, device_id: str, host: str | None = None,
                 links=None, via: str = "", own_key: bool = False) -> None:
        self.ws = ws
        self.ctx = ctx
        self.device_id = device_id
        self.own_key = own_key   # opened with the token of its own pairing key (app.voice_channel): fixes are decided only so
        self._mentioned = False  # what is waiting for you, said once a connection (_mention_waiting)
        self._for_an_alert = False   # an alert was said in this conversation: no news in it (_no_time_for_news)
        self._alerted_at = float("-inf")   # ...and when the last one was (_to_an_alert)
        self._quiet_turn = False # the reply just done was done without a word (Quietly): no mention after it
        self._fix_nonce: str | None = None   # for the watch's signature on its yes or no (_fix_proof_ok): each once
        self._fixes_shown: list[fixes_mod.Fix] = []   # ...and what is on its screen
        self._said_refused = False   # a refused yes or no, logged once a connection
        self._fix_view_until = 0.0   # the watch shows a fix's face: the session stays open meanwhile (FIX_VIEW_S)
        self._sent_again_at = 0.0    # the last list sent again for an out-of-date answer (AGAIN_AFTER_S)
        self.via = via        # its public address when it came in from away ("" at home)
        self.place = None     # location.Place: where it is, once looked up
        self.host = host or ctx.settings.public_host  # our address as this puck reaches it
        self.links = links  # set when it came in from away: URLs back to it go through Funnel
        self._net_nudged = False  # asked it to check in for a newer Wi-Fi list (once per session)
        self._skills_matched: dict = {}   # name -> the Skill that matched (skills/): the one that runs is the one that matched
        self._skill_wrote = False         # a skill had Puck write a note or a to-do in this turn
        self._taught_now: tuple[int, str, str] | None = None   # (turn, "routine" or "wish", which): "forget that"
        self.session_id = uuid.uuid4().hex[:12]
        self.opus_in = OpusIn()
        self._wake_opus = OpusIn()   # the wake-word clip the puck sends before "detect"
        self._wake_clip: tuple | None = None   # (audio, what woke it), until someone speaks
        self._alarm_since: float | None = None   # when the watchdog first saw an alarm session
        self._quick_follow_up = False   # the last turn was a finished one-shot command
        self.body = bodies.Body()   # the puck, unless the hello says otherwise (bodies.py)
        self._getting_ready = False   # connected, and its read-ahead still to come (_get_ready)
        self._before_wake = True     # until the puck says what woke it
        self.opus_out = OpusOut()
        self.endpointer = Endpointer()
        self._read_again_at: int | None = None   # in windows of speech: see READ_AGAIN_AFTER_S
        self.listening = False
        self.busy = False  # thinking or speaking: mic audio is ignored (no barge-in yet)
        self.task: asyncio.Task | None = None
        self.conversation = ctx.conversation_for(device_id)
        self.reasons: bool | None = None   # a simulated watch's own say in handback.when_spoken() (app: to time both ways)
        self._next_frame_at: float | None = None
        self._tts_started_at: float | None = None
        self._sounds_since: float | None = None      # when the alert being said began to sound (_say_alert)
        self._spec: Speculation | None = None
        # Mid-sentence pause handling: while we're still thinking, they may carry on talking.
        self._current_utt: np.ndarray | None = None  # what the in-flight reply answers
        self._endpoint_s = 0.55   # the silence the turn being answered ended after
        self._tail_s = 0.0        # ...and how much of that is on the end of its recording
        self._reply_convo_len = 0
        self._first_audio_sent = False
        self._carry: np.ndarray | None = None        # earlier part of a question that continued
        self._carry_since = 0.0
        self._continuing = False
        self._mcp_id = 0
        self._memory_shown: tuple[int, int] | None = None  # what the puck's memory ring shows
        self._utterance = ""  # the last thing they said that is being answered
        self._as_heard = ""   # ...with the "Hey Puck" in front of it, if there was one
        self._mcp_waiters: dict[int, asyncio.Future] = {}  # device tool calls awaiting a result
        self._greeting = False         # the busy task is the wake-word greeting
        self._starting: Speculation | None = None   # handed to a reply that hasn't begun to run yet
        self._over = False
        self._tapped_done = False      # "I'm done", by a tap: the watch waits to hear something back
        self._hold = asyncio.Event()   # cleared: hold the reply's first word (maybe a continuation)
        self._hold.set()
        self._hold_since = 0.0
        self._last_activity = time.monotonic()
        self._watchdog: asyncio.Task | None = None
        self._timer_ask: tuple[str, float] | None = None  # (label, when) after "For how long?"
        self._todo_ask: float | None = None  # when Puck asked "What should I add?" (to the to-do list)
        self._remind_ask: tuple[commands.Command, str, float] | None = None   # (what is known of it, what is asked, when)
        self._last_reminder: tuple | None = None   # (the reminder just set, when, in which turn): "make it Thursday"
        self._which_ask: tuple[commands.Which, float] | None = None  # (among what, when) after "Which one?"
        self._end_after_reply = False  # they said "stop listening": close once "Okay" is out
        self._dictation: dictation.Dictation | None = None  # a lab entry being dictated ("start a lab entry")
        self._writer: asyncio.Task | None = None     # writing it down, while they talk on
        self._go_on_offer: float | None = None       # when Puck asked whether to go on with one that was cut off
        self._flick_place = 0          # which of FLICK_THINGS the wrist is being watched for
        self._flick_counts: dict[str, int] = {}
        self._new_place: int | None = None   # how far down the release notes they have been read (changelog.py)
        self._trace: "trace.Trace | None" = None   # the turn's rich-log record, last begun here
        self._new_asked_at = 0.0       # ...and when, so asking again carries on rather than repeating
        self._training: str | None = None  # training mode: "menu" or the category being recorded
        self._wake_place = 0   # which of WAKE_WORD_PLACES the wake-word samples are being said from
        self._training_counts: dict[str, int] = {}
        self._prompt: str | None = None  # the lab word they were asked to read
        self._drill: list[str] = []  # lab words still to ask for
        self._noise: list[np.ndarray] | None = None  # "record background noise": audio so far
        self._calibrating = False   # that recording is a calibration: measure it and say what it means
        # The last couple of seconds heard while idle. When the wake word fires, this is the
        # audio that fired it - the puck uploads it before saying "detect" - and it is kept as a
        # training positive: a real "Hey Puck", through the puck's own microphones, at whatever
        # distance and in whatever noise the bench had at the time. Nothing else is kept from it.
        self._recent: deque = deque(maxlen=int(WAKE_CLIP_S * 1000 / FRAME_MS))
        self._mic_check: miccheck.MicCheck | None = None  # "calibrate your mic": under way
        self._guest: voiceprint.GuestCheck | None = None  # "test my voiceprint with a friend": under way
        self._handed_back: float | None = None   # when a "tts stop" last told the watch the next sound is theirs
        self._ignored = 0   # messages of a kind this doesn't know, logged so far
        self._resumed_by_tap = False   # training was picked up again by the tap that began this turn
        self._protocol_offer: float | None = None  # when a step's timer was offered ("say start")
        self._steps_sent: tuple | None = None   # the protocol this watch has every step of
        self._steps_edited = False   # its file was edited by hand since: found by the last look (_open_protocol)
        self._protocol_suggested: tuple[str, float] | None = None  # (title, when) after describing one
        self._hearing_offer: float | None = None  # when a hearing check suggested a threshold
        # (command, when, how it would be said): what nothing-parsed probably meant and was offered
        # out loud, waiting for a yes (meant.py). A print offer from this watch's last conversation is still open in
        # this one (_PRINT_OFFERS), until anything else is said.
        carried = _PRINT_OFFERS.get(device_id) if own_key else None
        self._meant = carried if carried is not None and time.monotonic() - carried[1] < PRINT_ANSWERED_LATE_S else None
        self._meant_taken: tuple[commands.Command, float, str] | None = None   # the one the reply in flight let lapse
        self._open_before: dict[str, object] = {}   # what was open when that reply began (OPEN_QUESTIONS)
        self._asked_again: tuple[commands.Command | None, int] = (None, 0)   # (the act asked about again, how often)
        self._half_asked: commands.Command | None = None   # an act offered in a reply that was cut short (command_for)
        self._locked = False   # this conversation is a printer alert's over the watch's lock screen (LOCKED_MAY)
        # (command, how it would be said, the reply it was asked in): a print's offer, until that reply has said it to
        # the end (play) -- only then is it _meant, and the device's (_PRINT_OFFERS)
        self._unheard: tuple[commands.Command, str, asyncio.Task | None] | None = None
        # What the reply in flight has said it is doing on a machine (machines.Act), until it has said what came of it
        self._act: machines_mod.Act | None = None
        self._stopping = False   # a tap is ending the reply in flight: what it was doing on a machine is stopped too
        # True when the last thing Puck did was a protocol step. Only then do the words it also
        # uses elsewhere ("go on", "more", "say that again") mean the protocol: otherwise "say go
        # on, and I'll continue" -- how it offers the rest of a long answer -- moved the step
        # instead and the rest of the answer was lost.
        self._protocol_turn = False
        self._committed = False  # the reply in flight has acted (a timer was set): never re-run it
        # What the turn in flight asks for, once that is known (None until then): () is a question for the model
        self._understood: tuple[commands.Command, ...] | None = None
        self._to_do: list[commands.Command] = []   # what of it is still to be done (run_command)...
        self._begun = False   # ...and whether the first of those is being done now
        self._alerts_waiting = 0   # printer alerts that are about to be said (alert)
        self._behind: set[asyncio.Task] = set()   # what they said before one, still being seen to (_behind_the_alert)
        self._continuations = 0  # pieces merged into the question in flight
        self._last_words = time.monotonic()  # when a word was last heard (or said by us)
        self._words_this_turn = True  # the reply task in flight heard words (not just noise)
        self._last_timer: tuple[str, str, int, float] | None = None  # (name on the puck, label said, seconds, when)
        self._last_timer_id: int | None = None   # ...and which one it is, where the device said (a watch app since 2026-12-22)
        self._timer_unit = 60   # what they gave its length in, in seconds: "No, thirty" to "45 seconds" is 30 seconds
        self._timer_alarm = False   # "For how long?" was asked about an alarm: "7:30" is a time of day
        self._model_answered_at: float | None = None   # when the model last answered them (a correction follows one)
        self._turn_no = 0   # turns heard with words in them; and the turn each follow-up below was made in:
        self._last_timer_turn = self._protocol_suggested_turn = self._protocol_offer_turn = -9
        self._light_turn = 0   # (a conversation that begins right after one knows it too: conversation.light)
        self._reading_turn = 0   # (...and conversation.reading)
        self._greeting_text = ""  # what the greeting said (to recognize it leaking into the mic)
        self._woke_at: float | None = None  # the wake word, until the first thing said after it
        self._tapped_at: float | None = None   # ...and the same for a tap to talk on the watch, which has no wake word
        self._alarm_session = False   # opened by a ringing timer, to hear "stop"
        self._ringing_at_wake = False  # woken while a timer rang: a short "stop the timer" means stop
        self._rings: list[str] = []    # ...and what those that rang are called
        self._stop_means_the_alarm = False   # a timer rings, or did when they began to speak
        self._background: set[asyncio.Task] = set()
        # How loud what the mic heard was, as counts per dBFS (0 to -120): a whole session in
        # 121 numbers, so a long one can't grow without bound.
        self._mic_frames = [0] * 121
        self._mic_s = 0.0
        self._mic_loudest = -120.0

    def fresh_conversation(self):
        """The conversation for the next question: a new one once the old one has expired."""
        self.conversation = self.ctx.conversation_for(self.device_id)
        return self.conversation

    @property
    def _meant(self) -> tuple[commands.Command, float, str] | None:
        return self.__dict__.get("_offer_open")

    @_meant.setter
    def _meant(self, value: tuple[commands.Command, float, str] | None) -> None:
        """The offer open now; a print offer is also kept by device, beyond this conversation (_PRINT_OFFERS), and
        whatever replaces it here -- a yes, anything else said, an alert, another offer -- ends it there too."""
        self.__dict__["_offer_open"] = value
        if not self.own_key:   # (nothing a conversation without its own key says touches a print: PRINT_ONLY_YOURS)
            return
        if value is not None and value[0].kind in commands.A_START:
            _PRINT_OFFERS[self.device_id] = value
        else:
            _PRINT_OFFERS.pop(self.device_id, None)

    def _question_open(self) -> str:
        """Which of Puck's questions waits for its answer now (OPEN_QUESTIONS), or '' for none."""
        now = time.monotonic()
        for name, waits_s in OPEN_QUESTIONS.items():
            asked = getattr(self, name)
            if asked is None or name == "_protocol_suggested" and not self._next_turn(self._protocol_suggested_turn):
                continue
            if name == "_meant" and asked[0].kind in commands.A_START:
                waits_s = PRINT_OFFER_S
            at = asked if isinstance(asked, float) else next(x for x in asked if isinstance(x, float))
            if now - at < waits_s:
                return name
        return ""

    def _close_questions(self) -> None:
        """Whatever is said next answers none of them, nor is it the rest of a sentence that would."""
        for name in OPEN_QUESTIONS:
            setattr(self, name, None)
        self._meant_taken, self._open_before = None, {}

    def _ask_as_before(self) -> None:
        """What was open when the reply in flight began is open again, from when it was asked."""
        for name, asked in self._open_before.items():
            if getattr(self, name) is not asked:
                setattr(self, name, asked)

    def _renew_questions(self, said: list[str]) -> None:
        """What was asked has just been asked again, to the end (said: the sentences): it waits from now."""
        again = " ".join(said).lower()
        if (offer := self._meant) is not None:
            starts = offer[0].kind in commands.A_START
            its_question = "machine_print_go" if re.search(r"\bbed (?:is )?clear\b", again) else \
                "machine_run_go" if re.search(r"\bsay yes to start it\b", again) else ""
            # ("Shall I set the first, for 10 minutes?" said no "say yes": said again, the yes to it set no timer)
            if not re.search(r"\b(?:say yes|shall i (?:set|remind))\b", again) or \
                    its_question != (offer[0].kind if starts else "") or \
                    starts and _PRINT_OFFERS.get(self.device_id) is not offer:
                # The last answer said again was another one (typed on the phone since), or the watch's other
                # conversation has answered this one: a yes now isn't to this offer.
                self._meant = None
        self._ask_from_now()

    def _ask_from_now(self) -> None:
        now = time.monotonic()
        for name in OPEN_QUESTIONS:
            if (asked := getattr(self, name)) is not None:
                setattr(self, name, now if isinstance(asked, float) else
                        tuple(now if isinstance(x, float) else x for x in asked))

    async def close(self) -> None:
        """The connection is gone: stop everything this session started."""
        if self._over:   # (ended from outside, and then by its own connection)
            return
        self._over = True
        try:
            if self._watchdog:
                self._watchdog.cancel()
            if self._dictation is not None:
                cut_off = not self._dictation.over
                await self._all_written(ENTRY_CUT_OFF_S)
                self.save_dictation("connection closed", cut_off)
            else:
                try:
                    await asyncio.wait_for(asyncio.gather(self._write_what_was_said(), *self._behind), ENTRY_CUT_OFF_S)
                except Exception:
                    log.exception("couldn't write down what was said as the connection went")
            if self._writer is not None:
                self._writer.cancel()
            self._stop_noise_capture("connection closed")
            self._remember_training()
            self._keep_wake_clip(someone_spoke=False)
            if self._mic_s:  # tells "nobody spoke" from "can't hear"
                log.info("mic this session: %.0f s, room %.0f dBFS, loudest %.0f dBFS",
                         self._mic_s, self._room_level(), self._mic_loudest)
            if self._dictation is None:
                self._keep_conversation()  # "forget everything" must not outlive the session
        finally:
            self._show_freezes(False)
            self._drop_speculation()
            self._carry = None
            await self.cancel()
            # A turn left open for the rest of a question (they kept talking after a pause), and the connection went
            # before it was answered: what there is of it, in the rich log (a review: else nothing of it was kept).
            if (t := self._trace) is not None and not t.done and t.heard_anything():
                t.finish()
            for task in list(self._background):
                task.cancel()
            for waiter in self._mcp_waiters.values():
                if not waiter.done():
                    waiter.cancel()
            self._mcp_waiters.clear()
            # A simulator's prompts took the box's memory of the real conversation (it keeps one): read that again,
            # so the next real question, after a test of a fresh install, doesn't wait for it (2026-12-19).
            if self.device_id.startswith("sim:") and (likely := getattr(self.ctx, "likely_next", None)) is not None:
                if (convo := likely()) is not None:
                    self.ctx.warm_brain(convo)

    async def _write_what_was_said(self) -> None:
        """The connection went (the Wi-Fi, a flat battery, this server restarting) between their last word and what
        comes of it. A note was in no notebook then, and nothing said so (2026-12-22): see WRITTEN_ANYWAY."""
        if self._guest is not None or self.busy and not (self._thinking() or self._greeting):
            return   # (someone else's words, in a voice check; or Puck was speaking, or doing it)
        # (let go of from outside, it may not be quite dead: nothing more is heard here, nor told)
        self.listening, self._mentioned = False, True
        if (left := await self._take_what_they_said()) is not None:
            await self._see_to(left)

    def _thinking(self) -> bool:
        """Is their turn in flight, with nothing done or said about it yet?"""
        return self.busy and self._current_utt is not None and not self._first_audio_sent and not self._committed

    async def _take_what_they_said(self) -> Unfinished | None:
        """What they have said, or are saying, and nothing has come of yet. A turn that was at it ends."""
        ep, known, silence_s = self.endpointer, "", None
        before, self._carry = self._carry, None
        asked = {name: getattr(self, name) for name in OPEN_QUESTIONS}
        self._drop_speculation()
        if self._thinking():
            asked = self._open_before or asked   # (this turn has let them lapse already)
            before, self._continuing = self._current_utt, True   # (what comes of it is still that turn's)
            try:
                await self.cancel()
            finally:
                self._continuing = False
            known = self._as_heard
        if ep.in_speech:
            rest, known, silence_s = ep.snapshot(), "", ep.silence_s
            before = rest if before is None else np.concatenate([before, CARRY_GAP, rest])
            ep.reset()
        return None if before is None else Unfinished(before, known, silence_s, asked, self._trace)

    def _command_then(self, text: str, asked: dict[str, object]) -> commands.Command | None:
        """What it asks for, with the questions open that were open then: "Ten minutes.", to "For how long?"."""
        now, offer = {name: getattr(self, name) for name in OPEN_QUESTIONS}, _PRINT_OFFERS.get(self.device_id)
        try:
            for name, question in asked.items():
                setattr(self, name, question)
            return self.command_for(text)
        finally:
            for name, question in now.items():
                setattr(self, name, question)
            if offer is not None:   # (a print's is the device's: _meant has just taken it, and let it go)
                _PRINT_OFFERS[self.device_id] = offer

    async def _see_to(self, left: Unfinished, alert: bool = False) -> bool:
        """What they had said as the connection went, or an alert couldn't wait for any longer. What may be done without
        them (WRITTEN_ANYWAY), or behind an alert (DONE_BEHIND_AN_ALERT), is done now, and told later. True if that was
        the beginning of a lab entry, which is cut off now."""
        heard = left.heard or await self.ctx.run_blocking(self._recognizer(), left.sound)
        text = self._asked(heard) if heard else ""
        cmd = self._command_then(text, left.asked) if text else None
        if self._locked and not self._may_while_locked(cmd) or cmd is None or await self._someone_else(cmd, left.sound):
            return False
        parts = every = commands.parts(cmd)   # (a second one, said in the same breath)
        cut = left.silence_s is not None and not (
            left.silence_s >= SPECULATE_AFTER_S and turnend.finished(heard) == "done")
        if cut and len(parts[-1].text.split()) > 1:
            parts = [*parts[:-1], replace(parts[-1], text=parts[-1].text.rstrip(" .,") + MAYBE_CUT)]
        elif cut:
            parts = parts[:-1]   # ("Note that the ...": nothing to keep yet. Nor is "a timer for ten" all of it)
        if len(parts) > 1:   # ("What time is it? Make a note of that.": there is no answer to make one of)
            parts = [c for c in parts if c.kind not in commands.POINTS]
        parts = [c for c in parts if c.kind in (DONE_BEHIND_AN_ALERT if alert else WRITTEN_ANYWAY)
                 and (c.text or c.kind in commands.POINTS or c.kind == "timer_set")]
        kinds = [c.kind for c in parts]
        # "Set a timer for ten minutes and note that the gel started.": "Noted." alone was as good as saying that the
        # timer runs (2026-12-22). Of a timer alone nothing is said to somebody who had gone: they heard no answer.
        undone = [c for c in every if self._acts(c) and c.kind not in (*kinds, *NOTHING_TO_TELL)]
        if not parts and not (undone and alert):
            return False
        if (t := left.trace) is not None and not t.done:
            trace.go_on_with(t)
        if not left.heard:
            seconds, level = len(left.sound) / IN_RATE, audio_archive.level_dbfs(left.sound)
            log.info("heard %.1fs of speech at %.0f dBFS: %r", seconds, level, text)
            trace.add("heard", text=text, seconds=round(seconds, 2), dbfs=round(level, 1))
        self._utterance, said, entry = text, [], False
        for cmd in parts:
            log.info("%s before this was carried out: done all the same: %s",
                     "an alert came" if alert else "the connection went", cmd.kind)
            async for line in self.run_command(cmd):
                if not (line == "Noted." and line in said[-1:]):   # (as run_command: said once)
                    said.append(str(line))
            if self._dictation is not None:   # an entry, begun with these words: "Shall we pick up ...?" is asked of it
                self.save_dictation("an alert" if alert else "connection closed", cut_off=True)
                await self._tell_note("left")
                said.clear()
                entry = True
        if undone:
            said.append(_left_undone(undone, bool(said)))
        if said:
            self._remember_turn(text, said, theirs=any(c.kind in READS_THEIRS for c in parts),
                                dictated=any(k in WRITTEN_ANYWAY for k in kinds))
            before = (HEARD_SOME_BEFORE_THE_ALERT if cut else HEARD_BEFORE_THE_ALERT) if alert else \
                HEARD_SOME if cut else HEARD_BEFORE
            self._tell_later(before, kinds)
        trace.add("end", said=said or None)
        return entry

    def _tell_later(self, before: str, kinds: list[str]) -> None:
        """The exchange kept last: this was done of it (kinds), and nobody has heard so yet (_tell_of_unsaved)."""
        last = self.conversation.messages[-1]
        if not last["content"].startswith((HEARD_BEFORE, HEARD_BEFORE_THE_ALERT)):   # (_written_before: twice over)
            last["content"] = f"{before} {last['content']}"
        last["untold"] = kinds or "nothing"

    def _written_before(self, text: str) -> tuple[str, list[str]]:
        """The same words again, since nobody had answered them: what became of them then, and what was done of it."""
        said = self.conversation.messages
        for asked, answer in zip(said, said[1:]):
            if (done := answer.get("untold")) and \
                    brain_mod.text_of(answer["content"]).startswith((HEARD_BEFORE, HEARD_BEFORE_THE_ALERT)) and \
                    re.findall(r"\w+", brain_mod.text_of(asked["content"]).lower()) == re.findall(r"\w+", text.lower()):
                del answer["untold"]
                if done == "nothing":
                    break
                # (after a restart it is only known that something was: app.KEPT_MARKS)
                return NOT_ALL_DONE.sub("", brain_mod.text_of(answer["content"])), \
                    [*WRITTEN_ANYWAY] if done is True else done
        return "", []

    # ---- a lab entry being dictated (dictation.py) ----------------------------------------------

    async def _open_entry(self, first: str = "", after: dictation.Left | None = None, goes_on: bool = False) -> None:
        """From here on everything they say belongs to the entry, until they say or tap that it is over."""
        # (and an offer open -- "Is the bed clear?", kept from the watch's last conversation -- lapses, as it does for
        # anything else said: opened with the watch's button no word went through a turn, and a yes after the entry
        # started the print. The decision, 2026-12-21)
        self._close_questions()
        self._drop_speculation()
        self._dictation = dictation.Dictation(self._transcribe, first, after, goes_on)
        if first:
            dictation.draft(first)
        await self._tell_note("open")

    async def _tell_note(self, state: str) -> None:
        """For the watch's screen: "open" (being written), "saved", "left" (cut off: go on with it?) or "none".
        They could not tell whether it was listening, and it wasn't (2026-12-17)."""
        if self._on_watch() and not self.closed:
            await self.send_json({"type": "note", "state": state})

    def _transcribe(self, audio: np.ndarray):
        return self.ctx.run_blocking(self._recognizer(), audio)

    def _take_down(self, pcm: np.ndarray) -> None:
        """They are dictating: every sound is kept, whatever else goes on here, and written down while they talk on."""
        piece = self.endpointer.feed(pcm)
        if self.endpointer.in_speech or piece is not None:
            self._last_activity = time.monotonic()
        if piece is not None:
            self._put_in_line(piece)

    def _put_in_line(self, piece: np.ndarray) -> None:
        self._dictation.waiting.append(piece)
        self._keep_writing(self._dictation)

    def _keep_writing(self, entry: dictation.Dictation) -> None:
        if entry.waiting and (self._writer is None or self._writer.done()):
            self._writer = asyncio.create_task(self._write_down(entry))

    async def _write_down(self, entry: dictation.Dictation) -> None:
        """The pieces of the entry, one after the other."""
        while entry.waiting:
            audio = entry.waiting[0]
            try:
                text = await self._transcribe(audio)
            except Exception:
                log.exception("a piece of the lab entry couldn't be transcribed")
                if entry.waiting:
                    entry.waiting.popleft()
                    await self._not_written(entry, audio)
                continue
            if not entry.waiting:
                return   # saved without it meanwhile: the entry says where the recording is
            log.info("heard %.1fs of speech at %.0f dBFS: %r", len(audio) / IN_RATE, audio_archive.level_dbfs(audio), text)
            asyncio.get_running_loop().run_in_executor(None, functools.partial(
                audio_archive.save, audio, text or "", device=self._archive_device()))
            entry.waiting.popleft()
            if not text:
                continue   # a cough, the hood
            self._last_activity = self._last_words = time.monotonic()
            try:
                written, orders, over, rest = self._entry_parts(entry, text)
            except Exception:   # (whatever it was: words are written down)
                log.exception("couldn't tell what that was, in the lab entry")
                written, orders, over, rest = text, [], False, ""
            if written:
                await entry.add(written, audio)
                dictation.draft(entry.text)
                log.info("dictation: %d part(s) so far", entry.parts)
            if over:
                entry.waiting.clear()   # what came after that wasn't for the entry
                entry.orders += [cmd for _, cmd in orders]
                if not entry.over:
                    entry.over = True
                    self._spawn(self._say_it_is_over(audio, text, rest))
                return
            if written:   # the last words of it, for the screen: that it is being written, and how
                last = text if len(text) <= 52 else "... " + text[-48:].partition(" ")[2]
                try:
                    await self.send_json({"type": "stt", "text": last})
                except ConnectionResetError:
                    pass   # (what is in line is written down all the same)
            for words, cmd in orders:
                await self._timer_in_entry(entry, audio, words, cmd)

    def _entry_command(self, entry: dictation.Dictation, text: str) -> commands.Command:
        """What a piece of an entry is: its end, a timer, or something to write."""
        if (answer := self._how_long(text)) is not None:
            return answer
        if commands.is_dictation_end(text, entry.unfinished):
            return commands.Command("note_end")
        content, ended = commands.split_dictation_end(text)  # "...ran at 120 volts, end entry"
        if ended:
            return commands.Command("note_end", text=content)
        cmd = commands.parse(text, left=False)
        return cmd if commands.orders_a_timer_while_dictating(text, cmd) else commands.Command("dictate", text=text)

    def _to_an_alert(self, text: str) -> commands.Command | None:
        """What is said to a printer that has just called for them, though everything said now is written down (a lab
        entry) or kept (a training): "Pause the Prusa." went into the entry, and the print went on (a review,
        2026-12-22). Their printers and what they are to do, and nothing else."""
        if time.monotonic() - self._alerted_at > brain_mod.UNASKED_FOR_S:
            return None
        cmd = commands.parse("pause the print" if commands.is_pause_it(text) else text)
        return cmd if cmd is not None and all(c.kind in TO_AN_ALERT and (c.kind != "machine_act" or c.text in (
            "pause", "cancel")) for c in commands.parts(cmd)) else None

    def _entry_parts(self, entry: dictation.Dictation,
                     text: str) -> tuple[str, list[tuple[str, commands.Command]], bool, str]:
        """A piece of an entry, sentence by sentence: (what to write down, the orders about timers and their words,
        whether it says that the entry is over, what they said after that).

        A piece was one thing or the other, and a breath makes no new piece: "Set a timer for thirty minutes. The gel is
        running at 120 volts." set the timer and lost the gel, "I added the ligase. Set a timer for ten minutes." set
        none, and neither did "End entry. Set a timer for ten minutes.", nor did it end (2026-12-22). In doubt a
        sentence is written down as well: an order in the notebook is a blemish, a missing line is a loss."""
        whole = self._entry_command(entry, text)
        if whole.kind == "note_end" and not whole.text:
            return "", [], True, ""
        if whole.kind.startswith("timer_") and not commands.says_more_than(whole, text):
            return "", [(text, whole)], False, ""
        written: list[str] = []
        orders: list[tuple[str, commands.Command]] = []
        sentences = re.split(r"(?<=[.!?])\s+", text)
        for i, sentence in enumerate(sentences):
            sentence, over = commands.split_sentence_end(sentence)
            if (stop := self._a_stop(sentence)) is not None:   # (sent off here: its answer waits its turn)
                self._send_freeze(stop, sentence)
                orders.append((sentence, stop))
                if sentence and stop_words.may_be_an_entry(stop):
                    written.append(sentence)
                if not over:
                    continue
                sentence = ""
            cmd, words = self._how_long(sentence) if i == 0 else None, sentence   # ("Ten minutes.", to "For how long?")
            if cmd is None:
                cmd, words = commands.order_in_an_entry(sentence)
            if cmd is None and (cmd := self._to_an_alert(sentence)) is not None:
                orders.append((sentence, cmd))
            elif cmd is not None:
                orders.append((words, cmd))
            if sentence and (cmd is None or cmd.kind not in TO_AN_ALERT and commands.says_more_than(cmd, sentence)):
                written.append(sentence)
            if over:
                rest = " ".join(sentences[i + 1:])
                if commands.is_dictation_end("end entry " + rest):
                    rest = ""   # ("Thanks.")
                return " ".join(written), orders, True, rest
        return " ".join(written) if orders else text, orders, False, ""

    async def _timer_in_entry(self, entry: dictation.Dictation, audio: np.ndarray, text: str, cmd: commands.Command) -> None:
        """Timers still work while dictating. What is in line waits for the answer: it may be "five minutes", to "For how
        long?". But never once the entry is over: its end waits for the line."""
        async def answered() -> None:
            while self.busy and not entry.over and self.task is not None and not self.task.done():
                await asyncio.wait({self.task}, timeout=0.2)
        await answered()
        if entry.over:
            entry.orders.append(cmd)   # (tapped right behind it: it is set before Puck says "saved")
            return
        self.start(self.reply_to_audio(audio, self.endpointer.end_silence_s, text=text, cmd=cmd))
        await answered()

    async def _say_it_is_over(self, audio: np.ndarray | None = None, text: str = "", rest: str = "") -> None:
        """They said "end entry" (then that is what is answered), or tapped. rest: said behind it, and so to Puck."""
        while self.busy and self.task is not None and not self.task.done():   # a timer is still being set
            await asyncio.wait({self.task})
        if self._dictation is None or self.closed:
            return   # said and tapped: once is enough. (Closed: close() saves it.)
        if audio is None:
            self.start(self._say_lines_of(self._end_entry()))
        else:
            self.start(self.reply_to_audio(audio, self.endpointer.end_silence_s, text=text, cmd=commands.Command("note_end")))
            while rest and self.busy and self.task is not None and not self.task.done():
                await asyncio.wait({self.task})
            if rest and not self.closed:
                self.start(self.reply_to_audio(audio, self.endpointer.end_silence_s, text=rest))

    async def _not_written(self, entry: dictation.Dictation, audio: np.ndarray) -> None:
        path = await asyncio.to_thread(audio_archive.save, audio, "", device=self._archive_device())
        entry.gap(len(audio) / IN_RATE, f"recording {path.parent.name}/{path.name}" if path else "no recording")

    async def _all_written(self, limit_s: float) -> None:
        """What was said until now is in the entry, the sentence they are in the middle of too. What can't be written
        down in time is kept as a recording, and the entry says where."""
        entry = self._dictation
        if entry is None:
            return
        self._end_of_sound(entry)
        self._keep_writing(entry)
        if self._writer is not None and not self._writer.done():
            await asyncio.wait({self._writer}, timeout=limit_s)
        late = list(entry.waiting)
        entry.waiting.clear()
        for audio in late:
            log.warning("%.0f s of the lab entry couldn't be written down in time", len(audio) / IN_RATE)
            await self._not_written(entry, audio)

    async def _finish_entry(self, limit_s: float, why: str) -> str:
        await self._all_written(limit_s)
        outcome = self.save_dictation(why)
        try:
            await self._tell_note("saved" if outcome == "saved" else "none")
        except ConnectionResetError:
            pass
        return outcome

    async def _end_entry(self) -> AsyncIterator[str]:
        """They said it is over, or tapped."""
        entry = self._dictation
        if entry is None:
            return
        # In a task of its own: a tap that hushes "Saved to your notebook" must not stop the saving.
        outcome = await asyncio.shield(self._spawn(self._finish_entry(ENTRY_END_S, "they said so")))
        for cmd in entry.orders:
            async for line in self.run_command(cmd):
                yield line
        yield {"saved": "Saved to your notebook.", "empty": "Nothing to save.",
               "kept": "I couldn't write to the notebook, so I kept the entry on the server.",
               "lost": "Sorry, I couldn't save that entry."}[outcome]
        if outcome == "kept":
            self.ctx.note_untold = False

    def _end_of_sound(self, entry: dictation.Dictation) -> None:
        """The sentence they are in the middle of still belongs to it, and nothing after that."""
        if not entry.over:
            self._flush_into_entry()
            entry.over = True

    def _flush_into_entry(self) -> None:
        if (rest := self.endpointer.flush()) is not None:
            self._put_in_line(rest)

    # ---- fixes to Puck's own code, and skills drafted from your wishes (fixes/) ----

    def _may_decide_fixes(self) -> bool:
        """A fix to Puck's own code is approved only on your watch's screen, over a channel its own pairing key
        opened: never by voice, never from the bench puck, a Shortcut or anything holding the shared token."""
        return self.own_key and getattr(self, "body", None) is not None and self.body.kind == "watch"

    async def _fixes_to_watch(self, open_it: bool = False) -> None:
        """The fixes waiting, to this watch's screen, with a nonce for its signature. open_it: Puck has just said one is
        waiting there, so the watch opens it as soon as Puck stops talking, and the conversation stays open while it is
        read (FIX_VIEW_S): said to be "on your watch's screen", it was a small line there that went with the
        conversation 20 s later, before anyone had looked (2026-12-21)."""
        if not self._may_decide_fixes():
            return
        try:
            waiting = await asyncio.to_thread(fixes_mod.ready)
        except Exception:  # noqa: BLE001 -- the fixes in trouble are no reason for the connection to be
            log.exception("couldn't read the fixes waiting")
            return
        waiting = [f for f in waiting if f.id not in _GOING_IN]
        if open_it and waiting:
            self._fix_view_until = time.monotonic() + FIX_VIEW_S
        self._fix_nonce, self._fixes_shown = secrets.token_hex(16), waiting[:MOST_FIXES_SHOWN]
        await self.send_json({"type": "fixes", "nonce": self._fix_nonce, **({"open": True} if open_it and waiting else {}),
                              "fixes": [f.for_watch() for f in self._fixes_shown]})
        log.info("%d fixes waiting, sent to the watch%s", len(waiting), " to open" if open_it and waiting else "")

    async def _fixes_in_to_watch(self) -> None:
        """A fix approved on this watch and now in Puck's code, said on its screen when it comes back: Puck restarts to
        take a fix in, and the watch, which saw "Putting the fix in", had no word of it after that (2026-12-21)."""
        if not self._may_decide_fixes():
            return
        try:
            done = await asyncio.to_thread(fixes_mod.in_now)
        except Exception:  # noqa: BLE001
            log.exception("couldn't read the fixes put in")
            return
        for f in [f for f in done if f.id not in _SHOWN_IN][-2:]:
            _SHOWN_IN.add(f.id)   # (once: said aloud too, after the next answer, by _mention_waiting)
            await self.send_json({"type": "fix", "id": f.id, "state": "in", "said": fixes_mod.said_in(f)})

    def _fix_proof_ok(self, msg: dict, fix_id: str, decision: str) -> bool | None:
        """The watch signs its yes or no with its pairing key: HMAC-SHA256 of "fix:<nonce>\\n<Device-Id>\\n<id>\\n
        <decision>", with the nonce of the last list sent to it, good once. A Device-Id alone, which anyone at home can
        say, gets a channel the watch's own token opens (an older watch app's way in): never a fix."""
        nonce, self._fix_nonce = self._fix_nonce, None
        away = getattr(self.ctx, "away", None)
        key = away.key_for(self.device_id) if away is not None else None
        proof, sent = msg.get("proof"), msg.get("nonce")
        if key is None or not isinstance(proof, str) or not isinstance(sent, str):
            return False
        if not nonce or not hmac.compare_digest(sent.encode(), nonce.encode()):
            return None   # (the list it answered was replaced meanwhile: it is sent again, nothing refused)
        expected = hmac.new(bytes.fromhex(key), f"fix:{nonce}\n{self.device_id}\n{fix_id}\n{decision}".encode(),
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(proof.strip().lower().encode(), expected.encode())

    async def _fix_from_watch(self, msg: dict) -> None:
        """Approve or Decline, tapped on the watch's screen, signed with its key."""
        fix_id, decision = str(msg.get("id", ""))[:40], msg.get("decision")
        if decision not in ("approve", "decline"):
            why = "That's neither approve nor decline."
        elif not self._may_decide_fixes() or (proved := self._fix_proof_ok(msg, fix_id, decision)) is False:
            if not self._said_refused:   # (once a connection: a client sending these can't fill the journal)
                self._said_refused = True
                log.warning("a fix's yes or no from %s that isn't your watch's, signed with its key: refused",
                            self.device_id)
            why = "Only your paired watch can decide my fixes."
        elif proved is None:
            now = time.monotonic()
            if now - self._sent_again_at < AGAIN_AFTER_S:   # (a client sending these can't keep Puck reading fixes)
                return
            self._sent_again_at = now
            await self.send_json({"type": "fix", "id": fix_id, "state": "again",
                                  "said": "That list was out of date: here it is again."})
            await self._fixes_to_watch()
            return
        elif decision == "approve":
            await self._others_are_seen()
            if fix_id not in _GOING_IN:
                log.info("fix %s approved on the watch", fix_id)
                _GOING_IN.add(fix_id)
                task = asyncio.create_task(self._put_fix_in(fix_id))
                _PUTTING_IN.add(task)
                task.add_done_callback(_PUTTING_IN.discard)
            return
        else:
            await self._others_are_seen()
            try:
                why = await asyncio.to_thread(fixes_mod.decline, fix_id, "declined on the watch")
            except Exception:  # noqa: BLE001 -- said, and Puck goes on as it was
                log.exception("couldn't decline fix %s", fix_id)
                why = "Something went wrong with that fix, so I left my code as it was."
            if not why:
                await self.send_json({"type": "fix", "id": fix_id, "state": "declined", "said": FIX_DECLINED})
                await self._fixes_to_watch()
                return
        await self.send_json({"type": "fix", "id": fix_id, "state": "refused", "said": why})
        await self._fixes_to_watch()

    async def _others_are_seen(self) -> None:
        """Whoever decides one has the others of that list before them: they are no news any more."""
        with contextlib.suppress(Exception):
            await asyncio.to_thread(fixes_mod.mark_told, self._fixes_shown)

    async def _put_fix_in(self, fix_id: str) -> None:
        """A yes, carried out (fixes/live.py), whatever becomes of this connection meanwhile: in two or three seconds the fix is
        in and said to be, and Puck was there all the time. The others stay on the screen, and can be decided at once. Each yes
        had cost ten seconds of talk and twenty-seven without Puck (2026-12-28). Now and then one still takes a restart."""
        async def show(state: str, said: str) -> bool:
            with contextlib.suppress(Exception):   # (the connection may have gone: the fix goes in all the same)
                await self.send_json({"type": "fix", "id": fix_id, "state": state, "said": said})
                await self._fixes_to_watch()
                return not self.closed
            return False
        try:
            await show("shipping", FIX_GOING_IN)
            try:
                came = await asyncio.to_thread(fixes_live.put_in, fix_id)
            except Exception:  # noqa: BLE001 -- said, and Puck goes on as it was
                log.exception("couldn't put fix %s in", fix_id)
                came = fixes_live.Came("Something went wrong with that fix, so I left my code as it was.")
        finally:
            _GOING_IN.discard(fix_id)
        if came.restart:   # (first: whatever happens to this connection now, Puck restarts with it)
            fixes_mod.restart_soon()
            log.info("fix %s takes a restart", fix_id)
            said = FIX_RESTART.format(back_in=fixes_mod.back_in())
            await show("shipping", said)
            if not self.busy and not self.closed:
                self.start(self._speak_up([said]))
            return
        fix = await asyncio.to_thread(fixes_mod.get, fix_id)
        said = came.why or (fixes_mod.said_in(fix, now=True) if fix is not None else "Done.")
        if await show("refused" if came.why else "in", said) and not came.why:
            _SHOWN_IN.add(fix_id)   # (else it is shown when they are back)
        if await self._say_when_free([said]) and fix is not None and not came.why:
            await asyncio.to_thread(fixes_mod.mark_done_told, [fix])   # (else it is news in the next conversation)

    async def _say_when_free(self, lines: list[str]) -> bool:
        """Said by itself, as soon as nothing else is going on. Whether it was said to its end, with them there."""
        until, said = time.monotonic() + NEWS_WAITS_S, []
        while self._no_time_for_news():
            if self.closed or time.monotonic() >= until:
                return False
            await asyncio.sleep(0.1)

        async def tell() -> None:
            await self._speak_up(lines)
            said.append(True)
        self.start(tell())   # (nothing awaited since the check: this one starts)
        if self.task is not None:
            await asyncio.wait({self.task})
        return bool(said) and not self.closed

    async def _fixes(self, cmd: commands.Command) -> AsyncIterator[str]:
        if cmd.kind == "fix_list":
            waiting, later, drafts, wish = await asyncio.to_thread(
                lambda: (fixes_mod.ready(), fixes_mod.not_ready(), fixes_mod.waiting_skills(), wishes.asks_about()))
            waiting = [f for f in waiting if f.id not in _GOING_IN]
            if cmd.text == "updates" and not waiting and not later and not drafts:   # ("Show me the updates.")
                async for line in self.run_command(commands.Command("about_firmware", text="updates")):
                    yield line
                return
            if not waiting and not later and not drafts and wish is None:
                yield "Nothing is waiting for you: no fixes to my code, and no skills drafted from your wishes."
                return
            for line in fixes_mod.said_list(waiting, FIX_HERE if self._may_decide_fixes() else FIX_THERE):
                yield line
            if waiting:
                await self._fixes_to_watch(open_it=True)
            if later:
                yield fixes_mod.said_not_ready(later, beside=bool(waiting))
            if drafts:
                yield fixes_mod.said_skills(drafts)
            if wish is not None:   # (last: they can just answer)
                self._ask_about(wish)
                yield wishes.said_question(wish)
            await asyncio.to_thread(lambda: (fixes_mod.mark_told(waiting), fixes_mod.mark_skills_told(drafts),
                                             wishes.mark_told([wish] if wish is not None else [])))
        elif cmd.kind == "fix_undo":
            if not self.own_key:
                yield FIX_ONLY_YOURS
                return
            if cmd.text != "yes":   # (said back first, and done on the yes that follows: _meant)
                last, busy = await asyncio.to_thread(lambda: (fixes_mod.last_shipped(), fixes_mod.active()))
                if busy is not None:   # (the last one isn't "shipped" yet: the one before it was named, 2026-12-22)
                    yield fixes_mod.STILL_AT_ONE
                    return
                if last is None:
                    yield "There's no fix of mine to undo."
                    return
                self._meant = (commands.Command("fix_undo", text="yes", label=last.id), time.monotonic(),
                               "undo the last fix")
                yield f"Take out the fix for \u201c{fixes_mod._short(last.heard)}\u201d again? Say yes."
                return
            came = await asyncio.to_thread(fixes_live.take_out, cmd.label)   # (the one that was named)
            if came.why:
                yield came.why
            elif came.restart:
                fixes_mod.restart_soon()
                yield f"Taking that fix out again. I have to restart for it: I'm back {fixes_mod.back_in()}."
            else:
                yield "Done: that fix is out again."
                if (gone := await asyncio.to_thread(fixes_mod.get, cmd.label)) is not None:
                    await asyncio.to_thread(fixes_mod.mark_done_told, [gone])
        elif cmd.kind == "fix_approve":
            waiting, later = await asyncio.to_thread(lambda: (fixes_mod.ready(), fixes_mod.not_ready()))
            if not waiting:
                yield fixes_mod.said_not_ready(later) or "There's no fix waiting."
                return
            yield ("Fixes to my own code are approved on your watch's screen, never by voice: a yes I misheard "
                   "mustn't change my code. " + ("It's on this watch now." if self._may_decide_fixes()
                                                 else "Open Puck on your watch to see it."))
            await self._fixes_to_watch()
        elif cmd.kind == "fix_decline":
            waiting = await asyncio.to_thread(fixes_mod.waiting)
            if not self.own_key:
                yield FIX_ONLY_YOURS
            elif not waiting:
                yield "There's no fix waiting."
            elif len(waiting) > 1:
                yield f"{len(waiting)} fixes are waiting: decline each on your watch's screen."
            elif cmd.label != waiting[0].id:   # (said back first, and done on the yes that follows: _meant)
                self._meant = (commands.Command("fix_decline", label=waiting[0].id), time.monotonic(), "decline the fix")
                yield (f"Decline the fix for \u201c{fixes_mod._short(waiting[0].heard)}\u201d? I won't draft it again. "
                       "Say yes.")
            else:
                why = await asyncio.to_thread(fixes_mod.decline, waiting[0].id, "declined by voice")
                yield why or "Set aside: I won't draft that one again."
                await self._fixes_to_watch()
        elif cmd.kind == "skill_approve":
            async for line in self._skill_yes(cmd):
                yield line
        elif cmd.kind == "skill_decline":
            if not self.own_key:
                yield FIX_ONLY_YOURS
                return
            from .skills.__main__ import decline_draft
            if cmd.text == "yes":   # (said back by its name before, and done on the yes that follows: _meant)
                yield await asyncio.to_thread(decline_draft, cmd.label)
                return
            drafts, on = await asyncio.to_thread(lambda: (fixes_mod.waiting_skills(), skills_mod.registry().yours_on()))
            d = fixes_mod.skill_called(cmd.label, drafts, on, on_first=True)
            if d is None:
                yield self._no_such_draft(drafts)
            elif any(d is s for s in on):
                yield (f"Your {d.spoken_name} skill is on, so I left it alone. The tool turns it off: "
                       f"tools/puck skills revoke {d.name}.")
            else:
                self._meant = (commands.Command("skill_decline", label=d.name, text="yes"), time.monotonic(),
                               f"delete {d.name}")
                yield f"Delete the {d.name.replace('_', ' ')} skill, which I drafted to {d.said}? Say yes."

    def _alerts_asked(self, ids) -> list:
        """The alerts the watch opened this conversation to hear (machines/alerts.py), by id: only ones given to this
        device, and only on your own watch or puck."""
        if not ids or not self.own_key:
            return []
        from .machines import alerts
        alerts.WATCHER.has(self.device_id, ids)   # (it names them, so they have reached it)
        return alerts.WATCHER.by_ids(self.device_id, ids)

    def _open_for(self, alerted: list) -> None:
        """This conversation is the watch's for these alerts: they are said first (minutes late: with how long ago). Over
        the lock screen a reminder's words are kept back: it is said in the next conversation, once the watch is
        unlocked."""
        from .machines import alerts
        log.info("opened for %d alert(s): saying them", len(alerted))
        self._for_an_alert = True
        # (as alert(): what is said now answers no question from before it)
        self._close_questions()
        kept_back = [a for a in alerted if a.kind in alerts.IN_A_GAP and self._locked]
        lines = [a.said() for a in alerted if a not in kept_back]
        if any(a.kind == alerts.REMINDER for a in kept_back):
            lines.append("You have a reminder. Unlock your watch, and ask me what it was.")
        elif kept_back:
            lines.append("One of your builds has ended. Unlock your watch, and ask me how it went.")
        reminded, heard = [a for a in alerted if a.kind in alerts.IN_A_GAP and a not in kept_back], []
        self.conversation.told_theirs.extend(a.said() for a in reminded)
        for a in (a for a in reminded if a.kind == alerts.BUILD):
            self.told_of_a_build(a.job)
        for a in reminded:   # (not said beside this too: reminders.tend)
            a.telling.add(self.device_id)
        self.start(self._say_alerts_first(lines, heard))   # (in flight, as alert(): a tap stops it)
        if reminded:
            told = functools.partial(alerts.WATCHER.told, self.device_id, reminded)
            self.task.add_done_callback(lambda _: self._after_alert(heard, told))

    async def alert(self, lines: list[str], told=None) -> bool:
        """Something that can't wait (a printer that needs you: machines/alerts.py), said over whatever this
        conversation is doing: what was being said stops, as a tap would stop it, and the alert takes its place. Only
        what they are having Puck do in that very moment goes first (_hear_them_out).

        True once it is being said. False when it can't be: the conversation is gone, or turns kept beginning as the
        last was stopped -- then it is handed back to whoever told it (alerts.tell_open), never left marked as heard
        and unsaid (it was, when a third turn began while the second was stopped: the decision, 2026-12-21).

        told(heard) is called once, when it has ended. Heard is one said to its end with the device there to hear it
        (_after_alert), or quieted with a tap: not one the connection broke under, or the watch looked away from, or a
        later alert took the place of."""
        log.info("an alert, over whatever was going on: %.200s", " ".join(lines))
        self._alerts_waiting += 1
        try:
            return await self._cut_in(lines, told)
        finally:
            self._alerts_waiting -= 1

    async def _cut_in(self, lines: list[str], told) -> bool:
        await self._hear_them_out()
        if self._act is not None:
            # What Puck has just said it is doing is begun first (machines.ACT_GRACE_S after it was said): cut off in
            # that moment, it was neither done nor spoken of again (a review, 2026-12-22).
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._act.begun.wait(), ALERT_WAITS_S)
        left = None
        if not self._capturing() and (
                self._in_hand() or self._thinking() and any(self._acts(c) for c in self._understood or ())):
            left = await self._take_what_they_said()
        self._drop_speculation()
        # (nor is a question asked before it the one a yes answers now: "Is the bed clear?", an alert about another
        # printer, then "yes" -- and the print started. The review, 2026-12-21. Nor any other: "What should I add?",
        # an alert, then "is it out of filament?" went on the to-do list. As a tap: _todo_ask, _timer_ask, _go_on_offer)
        self._close_questions()
        self._for_an_alert, self._alerted_at = True, time.monotonic()
        await self.cancel()   # (its own cleanup sends "tts stop" if an answer had started)
        if self._tts_started_at is not None:
            await self.stop_tts()
        for _ in range(ALERT_STOPS):   # (a turn that began while the last one was being stopped)
            if not self.busy:
                break
            await self.cancel()
        # ...and again now that it is stopped (the second review, 2026-12-21): nor is the yes the half of a sentence
        # kept aside (_meant_taken) -- carried on with as the alert came, it brought the offer back (_continue_question).
        self._close_questions()
        if self.busy or self.closed:
            log.warning("an alert couldn't be said in this conversation (%s): handed back",
                        "it is gone" if self.closed else "turns kept beginning")
            self._behind_the_alert(left)
            return False
        self._quick_follow_up = False   # (the alert may well be what they want to talk about)
        # The reply in flight, as any answer is: a tap stops it, and a later alert takes its place. (Said beside the
        # conversation, a tap only sent "tts stop", and the alert went on being said after it -- the review.)
        heard: list[str] = []
        self.start(self._say_alert(lines, heard))   # (nothing awaited since the look above: this one starts)
        if told is not None:   # (from the task's end, not in it: one stopped before it began has an end too)
            self.task.add_done_callback(lambda _: self._after_alert(heard, told))
        self._behind_the_alert(left)
        return True

    async def _hear_them_out(self) -> None:
        """An alert waits for what they are having Puck do (_in_hand), but no longer than ALERT_HEARS_THEM_OUT_S."""
        since, over = time.monotonic(), 0
        while over < 2 and not self.closed and time.monotonic() - since < ALERT_HEARS_THEM_OUT_S:
            # (looked at twice: for a moment, between their last word and the turn that answers it, there is neither)
            over = 0 if self._in_hand() else over + 1
            await asyncio.sleep(0.03)
        if (waited := time.monotonic() - since) > 0.2:
            log.info("the alert waited %.1f s for what they were telling me", waited)

    def _in_hand(self) -> bool:
        """Are they telling Puck something, or is what they asked for being done, and answered shortly? Not a question
        for the model, or anything else that is only answered: they can ask that again."""
        if self._capturing() and self._dictation is None:
            return False   # (a training, a voice check, a minute of the room: that isn't for Puck to do)
        if not self.busy or self._greeting:
            in_line = self._dictation.waiting if self._dictation is not None else ()
            return self.endpointer.in_speech or self._carry is not None or bool(in_line)
        if self._current_utt is None or self._act is not None:
            return False   # (Puck, by itself. Or something on a machine: that goes on without this conversation)
        if self._understood is None or self.endpointer.in_speech and self._thinking():   # (they carry on with it)
            return True
        return bool(self._understood) and (all(c.kind in ONE_SHOT for c in self._understood) or any(
            self._acts(c) and c.kind not in NOT_BEFORE_AN_ALERT for c in self._understood))

    def _behind_the_alert(self, left: Unfinished | None) -> None:
        """What an alert couldn't wait for is seen to while it is said (they may be gone after it), and told right
        behind it: as is what was done by then, without a word of the answer heard."""
        async def see_to_it() -> None:
            entry = False
            try:
                entry = await self._see_to(left, alert=True)
            except Exception:
                log.exception("couldn't see to what was said before an alert")
            self._keep_conversation()
            if left.trace is not None and not left.trace.done and left.trace.heard_anything():
                left.trace.finish()
            self._spawn(tell(entry))

        async def tell(entry: bool = False) -> None:
            while self.busy and self.task is not None and not self.task.done():
                await asyncio.wait({self.task})
            await (self._offer_to_go_on() if entry else self._tell_of_unsaved(behind_an_alert=True))

        if left is not None:
            task = self._spawn(see_to_it())
            self._behind.add(task)
            task.add_done_callback(self._behind.discard)
        elif any(m.get("untold") for m in self.conversation.messages):
            self._spawn(tell())

    async def _say_alert(self, lines: list[str], heard: list[str]) -> None:
        """An alert's reply. heard: how it ended, if it was heard ("to the end", or "tapped")."""
        self._sounds_since = None
        try:
            await self._speak_up(lines)
            heard.append("to the end")
        except asyncio.CancelledError:
            if self._tapped_when_heard():
                heard.append("tapped")
            raise

    def _tapped_when_heard(self) -> bool:
        """Was what Puck said by itself quieted with a tap when they had heard it (_sounds_since)? That means "I've got
        it" -- but one on its way as it began was for what Puck was saying before."""
        return self._stopping and self._sounds_since is not None and \
            time.monotonic() - self._sounds_since >= ALERT_BEGUN_S

    def _after_alert(self, heard: list[str], told) -> None:
        """An alert's reply is over: was it heard? That all of it was sent doesn't say so. A watch gone out of range
        takes in nothing for the half minute until its connection is found dead, and one that was put away keeps it for
        ten seconds and plays nothing: an alert was said to nobody there, and never given again (two reviews,
        2026-12-22). So the watch is asked something that it answers at once from a conversation open on it, and from no
        other."""
        def answered(t: asyncio.Task) -> None:
            told(not t.cancelled() and t.exception() is None and t.result()[0] != "none")

        if heard == ["to the end"] and self._on_watch() and not self.closed:
            self._spawn(self.device_tool("self.audio.status", {})).add_done_callback(answered)
        else:
            told(heard == ["tapped"] or heard == ["to the end"] and not self.closed)

    def _offer(self, offer: commands.Command, what: str) -> None:
        """An act described and waiting for its yes (a print's start, machines._offer_print): the yes that follows
        within PRINT_OFFER_S is that command, and anything else said lets it lapse, as an offered guess does; it
        outlives this conversation (_PRINT_OFFERS).

        It counts only once its question has been said to the end, in this conversation (play): a reply makes what it
        says ready ahead of saying it, and the offer was made then -- a tap, an alert or a lost connection that cut
        the question short left a yes that started the print, here or in the watch's next conversation (the decision,
        2026-12-21). Until then a yes doesn't take it, and a reply that ends without saying it drops it."""
        self._unheard = (offer, what, self.task)

    def _doing(self, act: machines_mod.Act) -> None:
        """Said to be under way on a machine, in the reply in flight. Cut short by a tap, that is a stop for the act too
        (handle_text); by anything else, the act goes on, and what came of it is told if it isn't as asked
        (_reset_after_reply)."""
        self._act = act

    @staticmethod
    async def _heard() -> None:
        """Until what the reply in flight has said so far has been heard (asked by what makes its sentences)."""
        if (reply := _REPLY.get()) is not None:
            await reply.caught_up.wait()

    def _no_such_draft(self, drafts: list) -> str:
        if not drafts:
            return "No skill drafted from your wishes is waiting."
        names = " or ".join(d.name.replace("_", " ") for d in drafts[:4])
        return f"I didn't catch which drafted skill. Waiting: {names}."

    async def _skill_yes(self, cmd: commands.Command) -> AsyncIterator[str]:
        """A drafted skill turned on by voice: described and offered first, and approved only on the yes that follows,
        exactly as it was described (its file's hash then)."""
        from .skills import file_hash, read_file, yours_dir
        from .skills._draft import as_draft
        if not self.own_key:   # (your own watch or puck: not a Shortcut, nor anything holding the shared token)
            yield FIX_ONLY_YOURS
            return
        drafts, on = await asyncio.to_thread(lambda: (fixes_mod.waiting_skills(), skills_mod.registry().yours_on()))
        d = fixes_mod.skill_called(cmd.label, drafts, on) if not cmd.text else \
            next((x for x in drafts if x.name == cmd.label), None)
        if d is None:
            yield self._no_such_draft(drafts)
            return
        if any(d is s for s in on):
            yield f"Your {d.spoken_name} skill is on already. Try saying: {d.examples[0]}."
            return
        try:
            source = await asyncio.to_thread(read_file, yours_dir() / f"{d.name}.py")
        except (OSError, ValueError):   # (ValueError: no longer an ordinary file, or too long)
            yield "I can't read that draft any more."
            return
        # Described from the very bytes that are approved, and only while they are still that draft: what the list
        # said of it was read a moment before, and could have been another file's (2026-12-21)
        if (d := as_draft(source, d.name)) is None:
            yield "That isn't a draft of mine any more, so I didn't turn it on."
            return
        digest = file_hash(source)
        if not cmd.text:   # (described now; the yes runs this again, with the hash it was described as)
            offer = commands.Command("skill_approve", label=d.name, text=digest)
            self._meant = (offer, time.monotonic(), f"turn on {d.name}")
            yield f"Turn on the skill I drafted to {d.said}? Say yes."
            return
        if digest != cmd.text:
            yield "That draft changed since I described it, so I didn't turn it on. Ask me again."
            return
        # The night's checks, again, on the bytes about to be approved: a yes approves a draft as plain computation, and
        # one edited since it was drafted had been turned on as it was (2026-12-21)
        from .skills import registry
        from .skills._draft import as_drafted, recheck
        if problems := await asyncio.to_thread(lambda: recheck(source, d.name, registry().all())):
            log.warning("a drafted skill not turned on by voice: it fails %d of the night's checks now", len(problems))
            yield (f"I didn't turn it on: that draft doesn't pass my checks any more ({problems[0][:160]}). Read it "
                   f"first: tools/puck skills show {d.name}.")
            return
        if not await asyncio.to_thread(as_drafted, d.name, source):   # (only its heading says it is mine)
            log.warning("a skill not turned on by voice: it isn't as the night drafted it, or the night never did")
            yield ("I didn't turn it on: I have no record of drafting it as it is now. Read it first: "
                   f"tools/puck skills show {d.name}.")
            return
        # (as a yes said aloud, to a file nobody has read: it runs shut in, _confine.py)
        from .skills.__main__ import turn_on
        skill, why = await asyncio.to_thread(turn_on, d.name, source, "voice")
        if skill is None:
            log.warning("skill %s not turned on by voice, as it doesn't load: %s", d.name, why)
            yield f"I couldn't turn it on: {why if 'tools/puck' in why else why.replace('_', ' ')}."
            return
        log.info("skill %s approved by voice", d.name)
        yield f"It's on. Try saying: {skill.examples[0]}."

    async def _mention_waiting(self) -> None:
        """Once a connection, after the first reply: what came of a fix since, a routine or skill of yours that can't
        run any more, and what is waiting that you haven't heard of (the morning after the box drafted something), or was
        found out about a bug you reported, or a wish. A question comes last, and only when nothing else waits for a yes."""
        if self.device_id.startswith("sim:"):   # (nobody is there to hear it, and each is told once)
            return
        since = self._last_words
        await asyncio.sleep(MENTION_AFTER_S)
        # (A tap, or a word, since the answer: they are about to say something, and the news began over it. The
        # microphone went off, and the question was lost: an audit, 2026-12-22.)
        if self._last_words > since or self._no_time_for_news():
            self._mentioned = False   # (another time, after another reply -- or in another conversation)
            return
        try:
            done, stopped, waiting, drafts, looked_at, wished = await asyncio.to_thread(
                lambda: (fixes_mod.done_untold(), fixes_mod.untold_stopped(), fixes_mod.untold(),
                         fixes_mod.untold_skills(), bugs.untold(), wishes.untold()))
            on_bugs = await asyncio.to_thread(bugs.said_untold, looked_at, self._heard_then)
        except Exception:  # noqa: BLE001
            log.exception("couldn't read what is waiting")
            return
        if waiting or drafts:
            wished = [w for w in wished if not w.question]
        # (each with what is written down once they have heard of it)
        news = [(line, told) for line, told in (
            (self._still_whispering(), lambda: None),
            (fixes_mod.said_done(done), lambda: fixes_mod.mark_done_told(done)),
            (fixes_mod.said_stopped(stopped), lambda: fixes_mod.mark_stopped_told(stopped)),
            (fixes_mod.said_waiting(waiting), lambda: fixes_mod.mark_told(waiting)),
            (on_bugs, lambda: bugs.mark_told(looked_at)),
            (fixes_mod.said_skills(drafts), lambda: fixes_mod.mark_skills_told(drafts)),
            *((line, functools.partial(wishes.mark_told, [w])) for w, line in zip(wished, wishes.said_untold(wished)))) if line]
        lines = [line for line, _ in news]
        if not lines:
            return
        if self._last_words > since or self._no_time_for_news():
            self._mentioned = False
            return

        async def tell() -> None:   # told once they have heard of it: talked over at once, it had counted, and never came again
            if (asks := next((w for w in wished if w.question), None)) is not None:
                self._ask_about(asks)
                self._quick_follow_up = False   # (the microphone stays on for the answer)
            before, heard = self.conversation.spoke_at, 0
            try:
                await self._speak_up(lines)
                heard = len(lines)
            except asyncio.CancelledError:
                heard = min(self._heard_of(lines, before), len(lines) - (asks is not None))   # (a question, only to its end)
                raise
            finally:
                if heard and not self.closed:   # (else it has gone, who knows since when: they may have had none of it)
                    asyncio.get_running_loop().run_in_executor(None, lambda: [told() for _, told in news[:heard]])
            self._ask_about(asks)   # (from now)
        self.start(tell())   # (nothing awaited since the check: this one starts)
        if waiting:
            await self._fixes_to_watch(open_it=True)

    def _heard_of(self, lines: list[str], before: float) -> int:
        """How many of these, which Puck was saying by itself when it was cut short, they have heard of: those before the one it was
        at, and that one too once it had gone on for a moment. Each counted only when it was said to its end, and the last one,
        about a wish, was said three times in a minute and a half (2026-12-28). before: when Puck had last spoken before them."""
        if self.conversation.spoke_at == before:
            return 0
        at = next((n for n, line in enumerate(lines) if self.conversation.last_said in line), 0)
        return at + (not lines[at].startswith(self.conversation.last_said) or time.monotonic() - self.conversation.spoke_at >= NEWS_BEGUN_S)

    def _no_time_for_news(self, alerts_too: bool = False) -> bool:
        """Is anything going on that the news would get in the way of: something said or being done, a question of
        Puck's that waits for its answer, an alert (but not that there was one, with alerts_too)? A "yes" to the news started the print Puck had just asked about, and
        "Yes, turn it on." went on the to-do list (an audit, 2026-12-22)."""
        if self.closed or self.busy or fixes_mod.ending() or self._dictation is not None or self.endpointer.in_speech or self._capturing() \
                or self._for_an_alert and not alerts_too or self._locked or self._alarm_session or self._just_asked() or self._question_open():
            return True
        now, offer = time.monotonic(), self._meant   # (and what else a yes may be to, OPEN_QUESTIONS has the rest)
        open_for = ((self._hearing_offer, TODO_ASK_S), (self._protocol_offer, PROTOCOL_OFFER_S),
                    (offer[1] if offer is not None and offer[0].kind in commands.A_START else None, PRINT_ANSWERED_LATE_S))
        return any(asked is not None and now - asked < for_s for asked, for_s in open_for)

    async def _tell_what_was_left(self) -> None:
        """Whether there is one to go on with, for the watch's button. After the Wi-Fi went, the old connection only
        lets go of the entry now that this one is here: that takes it a moment."""
        for wait in (0, 1, 3):
            await asyncio.sleep(wait)
            if self._dictation is not None or self.closed:
                return
            if dictation.left_off() is not None:
                return await self._tell_note("left")
        await self._tell_note("none")

    async def _offer_to_go_on(self) -> None:
        """They tapped, and say nothing: perhaps they are back for the entry that was cut off."""
        left, tapped = dictation.left_off(), time.monotonic()
        if left is None or left.asked:
            return
        await asyncio.sleep(GO_ON_OFFER_AFTER_S)
        if self.closed or self.busy or not self.listening or self.endpointer.in_speech or self._carry is not None \
                or self._dictation is not None or self._last_words > tapped or self._question_open():
            return   # (back with an answer to "Is the bed clear?", say: the yes would be to this question)
        left.asked = True
        left.keep()
        self._go_on_offer = time.monotonic()
        self.start(self._speak_up([GO_ON_OFFER]))

    async def _tell_of_unsaved(self, behind_an_alert: bool = False) -> None:
        """An entry that ended by itself (two quiet minutes, a call, the Wi-Fi) while the notebook couldn't be written:
        nobody was told, and "Read my last note" read out the one before (2026-12-22). Said once they are here again,
        between their questions, unless it could be written by now. So is what was written for them as the connection
        went (_write_what_was_said), and what an alert came in front of (_behind_the_alert)."""
        while True:
            # (time enough to write it, if this connection ended the old one)
            await asyncio.sleep(BEHIND_AN_ALERT_S if behind_an_alert else GO_ON_OFFER_AFTER_S)
            if getattr(self.ctx, "note_untold", False) and not write_unsaved():
                self.ctx.note_untold = False
            for m in self.conversation.messages[:-1]:
                if m.get("untold") == "nothing":   # (that it wasn't done is no news once they have gone on to ask more)
                    del m["untold"]
            late = [m for m in self.conversation.messages if m.get("untold")]
            lines = [brain_mod.text_of(m["content"]) for m in late]
            if getattr(self.ctx, "note_untold", False):
                lines.append(UNSAVED)
            if self.closed or not lines:
                return
            if not (self.busy or self.endpointer.in_speech or self._carry is not None or self._capturing()
                    or self._question_open() or self._just_asked()):
                break

        async def tell() -> None:
            self._sounds_since, heard = None, 0
            try:
                await self._speak_up(lines, self.conversation.unasked if behind_an_alert else "")
                heard = len(lines)
            except asyncio.CancelledError:
                if self._tapped_when_heard():   # (told, as far as it had come: it began all over again at the next tap)
                    heard = next((n for n, line in enumerate(lines, 1) if self.conversation.last_said in line), 1)
                raise
            finally:
                for m in late[:heard]:
                    m.pop("untold", None)
                if heard > len(late):   # (UNSAVED, behind those)
                    self.ctx.note_untold = False
                if heard:
                    self._keep_conversation()
        self.start(tell())

    def _room_level(self) -> float:
        """The level the room sits at (its quieter fifth), out of the counts per dBFS."""
        quietest_fifth = sum(self._mic_frames) * 0.2
        seen = 0
        for quiet, count in enumerate(reversed(self._mic_frames)):
            seen += count
            if seen >= quietest_fifth:
                return -(120 - quiet)
        return -120.0

    async def _idle_watchdog(self) -> None:
        """The only thing that ends a session the puck didn't end itself: if it ever stopped, the
        microphone would stream (Wi-Fi at full power) until the battery was flat. So a pass that
        raises ends the session instead of the watchdog."""
        while not self.closed:
            await asyncio.sleep(1.0)
            try:
                if await self._watch_once():
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("the session watchdog failed: ending the session rather than leave "
                              "the puck streaming")
                try:
                    await self.ws.close()
                except Exception:
                    pass
                return

    async def _watch_once(self) -> bool:
        """One look at the session; True once it has been closed."""
        now = time.monotonic()
        if now < self._fix_view_until and not self.closed:   # (a fix being read on the watch: not closed under it)
            self._last_activity = self._last_words = now
            return False
        long_mode = (self._dictation is not None or self._training is not None or self._noise is not None
                     or self._mic_check is not None   # walking to where they usually stand takes a while
                     or self._guest is not None)      # ...and handing the watch to someone else
        if self._alarm_session:  # beeps aren't words: open for the loud alarm's whole length
            if self._alarm_since is None:
                self._alarm_since = now
            # From the alarm's start, not the last thing heard: chatter next to a ringing
            # timer is answered by nothing but kept the clock at zero, so the session (mic
            # streaming, Wi-Fi at full power) could outlast the alarm itself.
            if not self.busy and (now - self._last_activity > ALARM_SESSION_S
                                  or now - self._alarm_since > ALARM_SESSION_S):
                log.info("the alarm conversation heard no stop: ending it (the puck keeps reminding)")
                await self.ws.close()
                return True
            return False
        # (A lab entry or training gets longer, but not for ever: next to a flow hood the microphone streamed
        # until the battery was flat, with the entry only in memory.)
        if not self.busy and self._noise is None and \
                now - self._last_words > (NO_WORDS_LONG_S if long_mode else NO_WORDS_CLOSE_S):
            # The voice detector keeps hearing "speech" (a fan, the flow hood) but no word has
            # been recognized for a long time: don't keep the mic streaming forever.
            log.info("no words for %.0f s, only noise: ending the session (puck back to standby)",
                     now - self._last_words)
            if self._dictation is not None:
                await self._finish_entry(ENTRY_CUT_OFF_S, "only noise for a while")
            await self.ws.close()
            return True
        if self.busy or self.endpointer.in_speech or self._carry is not None or \
                (self._dictation is not None and self._dictation.waiting):
            self._last_activity = now
            return False
        idle_s = DICTATION_IDLE_S if long_mode else \
            QUICK_FOLLOW_UP_S if self._quick_follow_up else FOLLOW_UP_WINDOW_S
        if now - self._last_activity > idle_s:
            if self._dictation is not None:
                await self._finish_entry(ENTRY_CUT_OFF_S, "nothing said for a while")
            log.info("nothing said for %.0f s: ending the session (puck back to standby)", idle_s)
            await self.ws.close()
            return True
        return False

    # ---- outgoing -------------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self.ws.closed

    async def send_json(self, obj: dict) -> None:
        if self.closed:
            raise ConnectionResetError("puck disconnected")
        obj.setdefault("session_id", self.session_id)
        await self.ws.send_str(json.dumps(obj))

    async def send_frame(self, packet: bytes) -> None:
        """Send one 60 ms packet, at most LEAD_S ahead of the puck's playback clock."""
        now = time.monotonic()
        if self._next_frame_at is None or self._next_frame_at < now:
            self._next_frame_at = now  # playback clock (re)starts
        wait = self._next_frame_at - now - LEAD_S
        if wait > 0:
            await asyncio.sleep(wait)
        if self.closed:
            raise ConnectionResetError("puck disconnected")
        await self.ws.send_bytes(packet)
        self._next_frame_at += FRAME_MS / 1000

    async def start_tts(self) -> None:
        self._tapped_done = False   # it hears something back
        if self._tts_started_at is None:
            await self.send_json({"type": "tts", "state": "start"})
            self._tts_started_at = time.monotonic()

    async def _nothing_to_say(self) -> None:
        """They tapped to say they were done, and there is no answer (no words). The watch went on showing
        "Listening" with its microphone on while nobody here listened: everything said after that was lost."""
        if not self._tapped_done or not self._on_watch():
            return
        self._tapped_done = False
        await self.send_json({"type": "tts", "state": "start"})
        await self.send_json({"type": "tts", "state": "stop"})

    def _capturing(self) -> bool:
        """Something they started that the microphone has to outlive, whatever the screen does."""
        return (self._training is not None or self._noise is not None or self._mic_check is not None
                or self._guest is not None
                or (self._dictation is not None and not self._dictation.over))

    def _their_turn_next(self) -> bool:
        """Is the next sound theirs rather than a new question? Then the watch is told to keep its
        microphone on (stop_tts). The puck listens on in any case and ignores the word.

        The capture modes belong here, and their absence is the real reason measuring the room and the
        guided sessions were the puck's alone: on the watch the command was accepted, Puck said
        "Recording a minute of background noise", the microphone then went off after the answer, and a
        minute of nothing was recorded. The puck never showed it because the puck never stops listening
        (2026-12-18)."""
        return (self._go_on_offer is not None
                or (self._dictation is not None and not self._dictation.over)
                or self._noise is not None        # the room, for a minute: nobody is meant to speak
                or self._training is not None     # a guided session: they say the next thing, many times
                or self._mic_check is not None    # the quiet part, and then a sample
                or self._guest is not None)       # someone else says the sentence just read out

    async def stop_tts(self, go_on: bool = False) -> None:
        """go_on: they are still talking. The watch, whose microphone goes off after an answer, then
        keeps it on, or turns it on again: so also when it is their turn anyway, in the middle of a lab entry
        ("Go ahead, I'm writing", and it was deaf until they tapped, 2026-12-17) or asked whether to go on with one.
        (The puck listens on in any case, and ignores the word.)"""
        if self._tts_started_at is not None:
            self._tts_started_at = None
            theirs = go_on or self._your_turn or self._their_turn_next()
            self._your_turn = False
            # `capturing`: they are part way through something they started that the microphone has to
            # outlive -- a lab entry, a guided session, a minute of the room. The watch keeps the
            # session through the screen going off and the watch face taking over, which otherwise
            # ended a wake-word session the moment they walked off to the flow hood (2026-12-18).
            await self.send_json({"type": "tts", "state": "stop",
                                  **({"listening": True} if theirs else {}),
                                  **({"capturing": True} if self._capturing() else {})})
            self._handed_back = time.monotonic() if theirs else None
            await self.send_json({"type": "llm", "emotion": "listening"})

    # ---- incoming -------------------------------------------------------------------------

    async def handle_text(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except (ValueError, RecursionError):
            log.warning("ignoring non-JSON text from puck: %.80r", raw)
            return
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "hello":
            log.info("hello: %.200s", msg.get("audio_params"))
            self.body = bodies.from_hello(msg)
            if self._on_watch():
                self.endpointer = Endpointer(end_silence_ms=WATCH_END_SILENCE_MS,
                                             max_ms=WATCH_MAX_UTTERANCE_MS)
            self.endpointer = self._ears(self.endpointer)
            if self.body.kind != "puck":
                log.info("this body: %s %s, sensors %s, readings %s", self.body.kind, self.body.model,
                         list(self.body.sensors), self.body.readings)
            if through := bodies.start_line(msg):
                log.info("%s", through)
            body_log = getattr(self.ctx, "body_log", None)
            if body_log is not None and self.body.readings:
                body_log.record(self.device_id, self.body.readings)
            self._tell_brain_the_body()
            await self.send_json({
                "type": "hello",
                "transport": "websocket",
                "audio_params": {"format": "opus", "sample_rate": OUT_RATE, "channels": 1,
                                 "frame_duration": FRAME_MS},
            })
            self._getting_ready = True       # (a tap now leaves the read-ahead to that: see _get_ready)
            self._spawn(self._get_ready())   # they are about to talk
            self._last_activity = self._last_words = time.monotonic()
            if self._watchdog is None:
                self._watchdog = asyncio.create_task(self._idle_watchdog())
            self._spawn(self._tell_what_was_left())
            self._memory_shown = None  # a new connection: the puck may have restarted since
            self._spawn(self._show_memory())
            self._steps_sent = None
            self._spawn(self._protocol_on_connecting(msg.get("body")))
            self._show_freezes()
            self._spawn(self._fixes_to_watch())   # (the fixes waiting for its yes or no, to its screen)
            self._spawn(self._fixes_in_to_watch())   # (and one it approved that is in now)
            pending = getattr(self.ctx, "pending_tools", None)
            known = self.device_id in getattr(self.ctx, "devices", {self.device_id: None})
            if pending and known:  # debug: settings queued for this puck (e.g. noise suppression on/off)
                calls, self.ctx.pending_tools = list(pending), []
                reboot, self.ctx.reboot_after_tools = self.ctx.reboot_after_tools, False
                # In the background: their results arrive through this same read loop.
                self._spawn(self._run_queued_tools(calls, reboot))
                if reboot:
                    return
            if self.ctx.reboot_to_update and self.body.kind == "puck":   # (the watch has no use for it)
                self.ctx.reboot_to_update = False  # once: the update check at boot takes it from here
                log.info("asking the puck to reboot to pick up the new firmware")
                await self.send_json({"type": "system", "command": "reboot"})
        elif kind == "listen":
            state = msg.get("state")
            if state == "start":
                self._locked = msg.get("locked") is True   # (a printer alert's conversation over the lock screen)
                if not self.busy or trace.current() is None:
                    # A turn: every line logged from here carries its id (privlog), and what it comes to is one
                    # exchange in the rich log (trace.py) -- which is how forget.py finds all of it again.
                    self._trace = trace.begin(self.device_id, self.session_id, self.via)
                trace.add("listen", mode=str(msg.get("mode"))[:20], body=self.body.kind)
                self.listening = True
                self._last_activity = time.monotonic()
                handed_back, self._handed_back = self._handed_back, None
                # Not the watch turning its microphone on by itself: because Puck handed the turn back (stop_tts), or
                # after the alert it opened itself for. What is offered to somebody who taps was offered to nobody then,
                # aloud over the lock screen, and a training took their "Pause the Prusa" for a recording (2026-12-22).
                tapped = not msg.get("alert") and (
                    handed_back is None or time.monotonic() - handed_back > HANDED_BACK_S)
                if not self.busy:
                    # A fresh start: nothing half-heard from before belongs to it.
                    self._drop_speculation()
                    self._mic_check = None
                    # A tap to talk: the voice check is over. It went on, and the user's own next question was
                    # kept as the other person's voice (the audit, 2026-12-19).
                    if tapped:
                        # (Somebody is there, whatever was heard before: a long question asked 20 s after the last
                        # answer was hung up on in the middle, as "only noise", and after "Timer set" they had six
                        # seconds to begin one, 2026-12-22.)
                        self._last_words, self._quick_follow_up = time.monotonic(), False
                        self._spawn(self._tell_of_unsaved())
                        self._end_guest_check("a tap to talk")
                        self._tapped_at = time.monotonic() if self._on_watch() else None
                    self._carry = None
                    self._clear_ear()
                    # A training session that was interrupted is picked up by the next tap. It used to
                    # be picked up only by a wake word, which the watch has not got -- so on the watch a
                    # session that was broken off could never be resumed at all, and 30 recordings sat
                    # there with no way back to them (2026-12-18).
                    alerted = self._alerts_asked(msg.get("alert"))
                    if alerted:   # (opened by the watch for an alert: said first, and nothing else offered)
                        self._open_for(alerted)
                    elif tapped and self._training is None and (again := self._resume_training()):
                        self._resumed_by_tap = True
                        if self._training == "flick":   # (the wrist is watched again: nothing came in, picked up)
                            await self.send_json({"type": "gesture", "state": "start"})
                        self._spawn(self.speak_lines([again]))
                    elif self._dictation is None and msg.get("note") == "go on":   # the watch's button: no questions asked
                        await self._open_entry(after=dictation.left_off(), goes_on=True)
                    elif tapped and self._dictation is None:
                        self._spawn(self._offer_to_go_on())
                    await self.send_json({"type": "llm", "emotion": "listening"})
                    if not self._getting_ready:   # (the tap that comes with the connection: _get_ready does it)
                        self.ctx.warm_brain(self.conversation)   # (another tap: the box may have done something else since)
                log.info("listening (mode %.20s)%s", msg.get("mode"), ", the lab entry goes on" if self._dictation else "")
            elif state == "stop":
                self.listening = False
                self._handed_back = None   # (a tap: so is the next one)
                self._tapped_done = True
                self._drop_speculation()
                if self._dictation is not None:
                    # That was all, of the entry too. (It stayed open, and their next question went into the notebook.)
                    self._end_of_sound(self._dictation)
                    self._spawn(self._say_it_is_over())
                    return
                self._stop_noise_capture("a tap")
                utt = self._both_halves(self._that_was_all(), CARRY_GAP)
                if utt is not None:
                    # They tapped to say they had finished: there is no pause to wait out and no sentence to
                    # carry on, so a command acts at once.
                    self.start(self.reply_to_audio(utt, endpoint_s=0.0, they_said_so=True))
                elif not self.busy:
                    # Enough of the training too (until the next tap, as after any interruption). Only the microphone
                    # went off, and what they asked next was kept as a "Hey Puck", unanswered (2026-12-22).
                    if self._training == "flick":
                        await self.send_json({"type": "gesture", "state": "stop"})
                    if any(self._training_counts.values()):   # (nothing recorded yet: nothing to pick up)
                        self._remember_training()
                    self._training = None
                    await self._nothing_to_say()
            elif state == "detect":
                log.info("wake word: %.80s", msg.get("text"))
                self._before_wake = False
                self._last_activity = self._last_words = time.monotonic()
                self._stop_noise_capture("the wake word")
                if msg.get("text") == ALARM_WAKE_TEXT:
                    # The puck opened this for its alarm: nothing to say, just listen for "stop".
                    log.info("a timer is ringing: listening for stop")
                    self._alarm_session = True
                elif msg.get("text") == BATTERY_WAKE_TEXT:
                    # It opened this only to be heard: say it, then close rather than sit with
                    # the microphone open, which is the last thing a flat battery needs.
                    log.info("the puck says its battery is low: saying so")
                    self._end_after_reply = True
                    self.start(self._say_lines_of(self.say_battery_low()))
                else:
                    self._save_wake_clip(str(msg.get("text") or ""))
                    self._woke_at = time.monotonic()
                    self._spawn(self._tell_of_unsaved())
                    resumed = self._resume_training()
                    if resumed:
                        self.start(self.speak_lines([resumed]))
                    else:
                        self.start(self.greet(), greeting=True)
        elif kind == "freeze":   # the red button, in an open conversation too: whichever way is the quickest
            self._freeze_from_watch(msg)
        elif kind == "update":   # its own app's update: may it go in now? (updating.py)
            self._update_from_watch(msg)
        elif kind == "gesture":
            await self._wrist_movement(msg)
        elif kind == "protocol":
            await self._protocol_from_watch(msg)
        elif kind == "body_log":
            # What the watch kept while nobody was talking to Puck (bodies.clean_batch).
            body_log = getattr(self.ctx, "body_log", None)
            sent = msg.get("entries")
            entries = bodies.clean_batch(sent)
            if body_log is not None and entries:
                body_log.record_batch(self.device_id, entries)
                self._tell_brain_the_body()
                saved = await asyncio.to_thread(body_log.save, self.device_id, entries)
                log.info("body log from %s: %d readings of %d %s", self.device_id, len(entries),
                         len(sent), "saved" if saved else "NOT saved")
            else:
                saved = body_log is not None   # nothing in it worth keeping: no use sending it again
            if saved and isinstance(msg.get("id"), str):
                # The watch keeps each batch until it hears this.
                await self.send_json({"type": "body_log", "id": msg["id"][:64], "saved": True})
        elif kind == "abort":
            log.info("abort (%.80s)", msg.get("reason", "user"))
            self._stop_noise_capture("abort")
            self._mic_check = None  # a tap during the mic check ends it, like any other reply
            self._handed_back = None
            # (Not a voice check: a tap while a sentence is read cuts the sentence short, and the check goes on. Ended
            # by the tap without a word, the friend read on, and their next sentence was kept as the user's.)
            # ("What should I add?", tapped away: the next question isn't it)
            self._todo_ask = self._timer_ask = self._which_ask = self._remind_ask = self._entry_ask = self._bug_ask = self._wish_ask = self._go_on_offer = None
            replying = self.task is not None and not self.task.done()
            self._drop_speculation()
            self._carry = None
            # (A print offered in the reply this stops, its question not yet said to the end, goes with it: _offer. One
            # said to the end is theirs to answer, tap or not.)
            self._stopping = str(msg.get("reason")) not in LOOKED_AWAY
            await self.cancel()  # the reply's own cleanup sends "tts stop" if it had started
            self._stopping = False
            act, self._act = self._act, None
            if act is not None and act.over:   # (what came of it was being said, and they have heard enough)
                act = None
            told = machines_mod.stopping(act) if act is not None and act.m.kind in machines_mod.WATCHED else None   # cyclers too
            if act is not None and told is None:
                act.stop()
            if self._tts_started_at is not None:
                await self.stop_tts()
            elif not replying:  # nothing of ours was playing: still reset the puck's state
                await self.send_json({"type": "tts", "state": "stop"})
            if told is not None:
                # (a print goes on, or stands still, for hours: which of the two isn't left open by a tap that came just
                # before it was done, or just after, or with its file on the way to the printer)
                self._act = act
                self.start(self._say_lines_of(told))
        elif kind == "alert":   # the watch's own check found printer alerts while this conversation was open
            # (a reminder breaks into nothing: it is said in the next gap, reminders.tend)
            alerted = [a.said() for a in self._alerts_asked(msg.get("ids")) if a.kind != "reminder"]
            if alerted:   # (beside the reading of its messages: it may wait for an act to begin, and a tap comes in)
                self._spawn(self.alert(alerted))
        elif kind == "fix":
            await self._fix_from_watch(msg)
        elif kind == "fix_view":   # the fix's face opened on the watch (a fresh list, and the session held), or closed
            if msg.get("open") is True and self._may_decide_fixes():
                self._fix_view_until = time.monotonic() + FIX_VIEW_S
                await self._fixes_to_watch()
            else:
                self._fix_view_until = 0.0
        elif kind == "mcp":
            payload = msg.get("payload") or {}
            log.info("mcp from puck: %.300s", json.dumps(payload))
            call_id = payload.get("id") if isinstance(payload, dict) else None
            waiter = self._mcp_waiters.pop(call_id, None) if isinstance(call_id, int) else None
            if waiter is not None and not waiter.done():
                waiter.set_result(payload)
        elif self._ignored < 5:   # (a client sending junk can't fill the journal, and push out what matters)
            self._ignored += 1
            log.info("ignoring message type %.40r", kind)

    async def handle_audio(self, data: bytes) -> None:
        if not self.listening:
            if self._before_wake and not self.busy:
                # The puck sends the audio that woke it first, before "detect" and before it
                # listens: this is the only time it arrives. Dropping it here (as everything
                # before "listen start" was) meant the wake-word clip saved for training was
                # always empty. Its own decoder: it is a separate Opus stream from the mic's.
                try:
                    pcm = self._wake_opus.decode(data)
                except Exception:
                    return
                self._recent.append(pcm.astype(np.float32) / 32768.0)
            return
        greeting = self.busy and self._greeting
        thinking = (self.busy and not greeting and not self._first_audio_sent
                    and self._current_utt is not None and not self._committed)
        writing = self._dictation is not None and not self._dictation.over and not (self.busy and self._first_audio_sent)
        if self.busy and not greeting and not thinking and not writing:
            return  # speaking an answer (no barge-in yet)
        try:
            pcm = self.opus_in.decode(data)
        except Exception as e:  # a corrupt packet shouldn't end the session
            log.warning("bad Opus packet (%d bytes): %s", len(data), e)
            return
        # The decoder gives int16; everything measured or saved below is float32 in [-1, 1].
        sound = pcm.astype(np.float32) / 32768.0
        if not self.busy:
            self._recent.append(sound)
        level = audio_archive.level_dbfs(sound)
        self._mic_frames[min(120, max(0, int(-level)))] += 1
        self._mic_s += len(sound) / IN_RATE
        self._mic_loudest = max(self._mic_loudest, level)
        if writing:
            self._take_down(pcm)
            return
        ep = self.endpointer
        if self._noise is not None and not self.busy:  # recording the room: nothing is a question
            self._noise.append(sound)
            self._last_activity = time.monotonic()
            if sum(len(x) for x in self._noise) >= NOISE_CAPTURE_S * IN_RATE:
                clip, self._noise = np.concatenate(self._noise), None
                if roomnoise.measure(clip).floor_db < NO_ROOM_BELOW_DBFS:
                    # What Android hands an app that may not have the microphone just then: another screen was up when the
                    # watch's minute began. It was "very quiet and steady", what the next one was compared with, and
                    # training data (2026-12-22).
                    log.warning("no room in that recording: the microphone wasn't on for all of it")
                    ep.reset()
                    said = "I can't measure the room by that" if self._calibrating else "I haven't kept that"
                    self._calibrating = False
                    if self._training is not None:
                        self._training = "menu"
                    self.start(self.speak_lines([f"{said}: my microphone wasn't on for all of it.",
                                                 "Keep me on the screen, and ask again." if self._on_watch() else "Ask me again."]))
                    return
                try:
                    path = await asyncio.get_running_loop().run_in_executor(
                        None, functools.partial(
                            training.save, "noise", clip,
                            "room calibration" if self._calibrating else "background noise",
                            "[the room]", device=self._recorded_on()))
                except (OSError, ValueError) as e:
                    log.warning("couldn't keep the background noise: %s", e)
                    path = None
                    if not self._calibrating:
                        ep.reset()
                        self.start(self.speak_lines(["Sorry, I couldn't save that recording."]))
                        return
                self._training_counts["noise"] = self._training_counts.get("noise", 0) + 1
                log.info("background noise recorded: %.0f s, %.1f dBFS -> %s", len(clip) / IN_RATE,
                         audio_archive.level_dbfs(clip), path)
                ep.reset()
                if self._calibrating:
                    self._calibrating = False
                    self.start(self._say_lines_of(self._say_room(clip, path)))
                elif self._training is not None:
                    self._training = "menu"
                    self.start(self.speak_lines(["Done. Say another kind, or done."]))
                else:
                    self.start(self.speak_lines(["Done. I saved a minute of background noise."]))
            return
        if self._mic_check is not None and self._mic_check.noise_db is None and not self.busy:
            self._last_activity = time.monotonic()
            if self._mic_check.hear_room(sound):  # the quiet part is over
                log.info("mic check: the room is at %.1f dBFS", self._mic_check.noise_db)
                ep.reset()
                self._keep_for_training("noise", self._mic_check.room_audio,
                                        "mic calibration", "[the room]")
                self.start(self.speak_lines(miccheck.ASK_VOICE))
            return
        if thinking:
            await self._watch_for_continuation(pcm)
            return
        if self._ear_as_ever != self._recording():   # (a tap picks up a training that was interrupted, say)
            self._listen_as_set()
        # Idle, or greeting: "Hi Puck, how much..." in one breath keeps the question (the puck's
        # echo cancellation removes the greeting from the mic).
        was_speaking = ep.in_speech
        utt = ep.feed(pcm)
        if ep.in_speech and not was_speaking and ((t := trace.current()) is None or t.heard_anything()):
            # Something new said in the same listening: a turn of its own -- also after the last one has ended (its
            # trace finished), or it would go on under no id, or under the last one's.
            self._trace = trace.begin(self.device_id, self.session_id, self.via)
        if ep.in_speech or utt is not None:
            self._last_activity = time.monotonic()
        if utt is not None or not ep.in_speech:
            self._read_again_at = None
        if utt is not None:
            if greeting:
                await self._end_greeting()
            spec, self._spec = self._spec, None
            utt = self._both_halves(utt, CARRY_GAP)   # (a speculation heard both)
            if spec and spec.version != ep.last_speech_version:
                spec.drop()  # they spoke again after the snapshot
                spec = None
            if spec:
                spec.committed = True
            self.start(self.reply_to_audio(utt, endpoint_s=ep.ended_after_s, spec=spec,
                                           maybe_echo=greeting), spec=spec)
        elif ep.in_speech:
            if self._spec and self._spec.version != ep.speech_version:
                if self._spec.prepared is not None:
                    self._read_again_at = ep.speech_version + int(READ_AGAIN_AFTER_S * 1000 / Endpointer.WINDOW_MS)
                self._drop_speculation()  # they kept talking
            if self._read_again_at is not None and ep.speech_version >= self._read_again_at:
                # What was read ahead is gone with the guess. A long question with pauses in it was answered as
                # slowly as ever; they talk on for longer than it takes to read it again.
                self._read_again_at = None
                self.ctx.warm_brain(self.conversation)
            if self._spec is None and ep.silence_s >= SPECULATE_AFTER_S:
                heard = ep.snapshot()
                if self._carry is not None:
                    heard = np.concatenate([self._carry, CARRY_GAP, heard])
                self._spec = Speculation(self, ep.speech_version, heard)
        else:
            if was_speaking and self._spec is not None:
                # The sound ended too short to be a question (a cough, a click): drop the
                # transcript/reply started for it, or it runs on the box for nothing.
                self._drop_speculation()
            if self._carry is not None and time.monotonic() - self._carry_since > CARRY_TIMEOUT_S:
                # The "continuation" was a cough or a click, not words: answer the original question.
                utt = self._both_halves(None, CARRY_GAP)
                self.start(self.reply_to_audio(utt, endpoint_s=CARRY_TIMEOUT_S))

    async def _watch_for_continuation(self, pcm: np.ndarray) -> None:
        """Still thinking, nothing played yet: are they carrying on with the question? Real speech
        (MIN_CONTINUATION_S of it) means the pause we answered was mid-sentence: drop that reply
        and keep listening. A cough or a click isn't: the held reply just goes on."""
        ep = self.endpointer
        was_speaking = ep.in_speech
        (ep.carrying_on if isinstance(ep, whisper.Ears) else ep.feed)(pcm)
        if ep.in_speech and not was_speaking:
            self._hold.clear()  # don't start speaking over them while we find out
            self._hold_since = time.monotonic()
        # (the closer ear, for whispers, takes a breath or a sleeve for one sooner: whisper.py)
        enough_s = MIN_CONTINUATION_CLOSER_S if getattr(ep, "closer", False) else MIN_CONTINUATION_S
        if ep.in_speech and ep.speech_version * Endpointer.WINDOW_MS / 1000 >= enough_s:
            await self._continue_question()
        elif not self._hold.is_set() and (
                not ep.in_speech or ep.silence_s >= 0.15
                or time.monotonic() - self._hold_since > HOLD_MAX_S):
            self._hold.set()  # just a noise: let the reply go on

    async def _end_greeting(self) -> None:
        """Their question ended while the greeting was still playing: cut the greeting short."""
        if self.busy and self._greeting:
            await self.cancel()

    async def _continue_question(self) -> None:
        carry = self._current_utt
        longest, pieces = ((WATCH_CARRY_MAX_S, WATCH_MAX_CONTINUATIONS) if self._on_watch()
                           else (CARRY_MAX_S, MAX_CONTINUATIONS))
        if carry is not None and (len(carry) / IN_RATE >= longest or self._continuations >= pieces):
            # Overheard talk would keep growing the "question" forever: answer what we have.
            log.info("not merging more speech into this question (%.1f s, %d pieces): answering it",
                     len(carry) / IN_RATE, self._continuations + 1)
            self._committed = True
            self._hold.set()
            return
        self._continuations += 1
        log.info("they kept talking after a pause: dropping the half-made reply and listening on")
        self._continuing = True
        try:
            await self.cancel()
        finally:
            self._continuing = False
            self._hold.set()
        self.conversation.take_back(self._utterance, self._reply_convo_len)
        # What Puck had asked is as open as before this half of the sentence: the whole of it may be the answer. Only
        # an offer was, and "Yes." - a breath - "And then I poured plate three." to "Shall we pick up where we left off on
        # the lab note?" went to the model, not into the note; "Ten minutes." to "For how long?" too (2026-12-22).
        self._ask_as_before()
        self._meant_taken = None
        self._carry, self._carry_since, self._carry_whispered = carry, time.monotonic(), self._was_whispered
        self.ctx.warm_brain(self.conversation)   # the dropped reply took its place on the box
        await self.stop_tts(go_on=True)  # puck back to listening; it keeps streaming the mic meanwhile

    def _drop_speculation(self) -> None:
        if self._spec:
            self._spec.drop()
            self._spec = None

    def _stop_noise_capture(self, why: str) -> None:
        """Noise capture cut short (a tap, the wake word, the puck going away): keep what there is
        if it's long enough to be useful."""
        chunks, self._noise, self._calibrating = self._noise, None, False
        if self._training == "noise":
            self._training = "menu"
        if not chunks:
            return
        clip = np.concatenate(chunks)
        if len(clip) < NOISE_KEEP_MIN_S * IN_RATE or roomnoise.measure(clip).floor_db < NO_ROOM_BELOW_DBFS:   # (see handle_audio)
            log.info("background noise cut short (%s) after %.0f s: not kept", why, len(clip) / IN_RATE)
            return
        try:
            path = training.save("noise", clip, "", f"[background noise, cut short: {why}]",
                                 device=self._recorded_on())
            self._training_counts["noise"] = self._training_counts.get("noise", 0) + 1
            log.info("background noise cut short (%s): kept %.0f s -> %s", why, len(clip) / IN_RATE, path)
        except (OSError, ValueError) as e:
            log.warning("couldn't keep the background noise: %s", e)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def _run_queued_tools(self, calls: list[tuple[str, dict]], reboot: bool) -> None:
        try:
            for name, arguments in calls:
                status, value = await self.device_tool(name, arguments)
                log.info("queued tool %s(%s) -> %s %s", name, arguments, status, value)
            if reboot and not self.closed:
                log.info("rebooting the puck to apply the queued settings")
                await self.send_json({"type": "system", "command": "reboot"})
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        except Exception:
            log.exception("queued tools failed")

    # ---- replies --------------------------------------------------------------------------

    def start(self, coro, greeting: bool = False, spec: "Speculation | None" = None) -> None:
        if self.busy:
            coro.close()
            return
        self._starting = spec   # until the reply takes it over
        self._open_before = {}
        self.busy = True
        self._first_audio_sent = False   # (not the last one's: an entry lost what was said until an alert's voice came)
        self._greeting = greeting
        self._words_this_turn = True
        task = asyncio.create_task(self._run(coro))
        task.add_done_callback(lambda t: self._after_task(t, coro))
        self.task = task

    def _after_task(self, task: asyncio.Task, coro) -> None:
        coro.close()  # no-op if it ran; silences "never awaited" if it was cancelled first
        if self.task is task and self.busy:
            # Cancelled before it ever started (an abort right behind the end of a question):
            # _run's cleanup never ran, and without this the session would stay deaf for good.
            self._reset_after_reply(cut=True)
            if self._starting is not None:   # nor did the reply's: what was prepared went on being written
                self._starting.drop()
                self._starting = None

    def _reset_after_reply(self, cut: bool = False) -> None:
        """cut: it was stopped, by a tap mostly."""
        was_greeting, self._greeting = self._greeting, False
        self.busy = False
        self._unheard = None   # (a print offered in a reply that ended without saying it to the end: gone with it)
        if self._act is not None and not self._stopping:   # (nor was it said what came of what it was doing)
            self._act.unheard(self.ctx)
            self._act = None
        self._current_utt = None
        self._committed = False
        self._end_after_reply = False
        self._hold.set()
        if self._words_this_turn:  # a turn that was only noise doesn't keep the session open
            self._last_activity = self._last_words = time.monotonic()
            if not self._continuing:
                self._update_spoken_of = None   # (a "no" from here on is to this)
        self._words_this_turn = True
        if not self._continuing:
            self._continuations = 0
        if not was_greeting:   # (what was prepared while the greeting played is for their question)
            self._drop_speculation()
            quiet, self._quiet_turn = self._quiet_turn, False
            # (Not in a dark room, behind a flashlight that came on. Nor behind an answer they tapped quiet: a second
            # later Puck began to talk by itself, a review, 2026-12-22.)
            if not self._mentioned and not self.closed and not quiet and not cut:
                self._mentioned = True
                self._spawn(self._mention_waiting())
        # Mid-question (continuing), or just greeted (they may already be talking): keep what the
        # endpointer is collecting.
        if not self._continuing and not was_greeting:
            self._clear_ear()

    def _clear_ear(self) -> None:
        """Nothing half-heard belongs to what comes next. In a lab entry it does, and is written down."""
        if self._dictation is not None and not self._dictation.over:
            self._flush_into_entry()
        self._listen_as_set()
        self.endpointer.reset()

    async def _run(self, coro) -> None:
        cut = False
        try:
            await coro
        except asyncio.CancelledError:
            cut = True
            raise
        except ConnectionResetError:
            log.info("puck disconnected mid-reply")
        except Exception:
            log.exception("reply failed")
            try:  # say something rather than going silent
                await self.speak(self._lines(["Sorry, something went wrong on my end."]), None)
            except Exception:
                pass
        finally:
            self._reset_after_reply(cut)
            if not self.closed and not self._continuing:
                try:
                    await self.stop_tts()
                    await self._nothing_to_say()
                except Exception:
                    pass

    async def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    def _tell_brain_the_body(self) -> None:
        """The conversation is shared by every body: before each turn, the line saying which one
        is speaking now (bodies.prompt_line), and how its wearer seems."""
        body_log = getattr(self.ctx, "body_log", None)
        latest = body_log.recent() if body_log is not None else self.body.readings
        self.conversation.wearer = bodies.describe_state(latest)
        if self.body.kind == "phone":
            # What is typed keeps the beginning of the last spoken one: it stands at the top of the prompt, and the box
            # would read all of it again. Where it comes from goes into the note in front of it.
            self.conversation.briefing = handback.briefing(bodies.prompt_line(self.body))
            return
        self.conversation.body = bodies.prompt_line(self.body)
        self.conversation.briefing = handback.briefing() if (handback.when_spoken() if self.reasons is None else self.reasons) else ""

    def _asked(self, text: str, say_so: bool = True) -> str:
        """What they said, without what stands in front of it and is no part of the question: our own
        greeting leaked into the microphone, and "Hey Puck" as the recognizer wrote it ("Hey Buck",
        "A buck", "Haybook"). For every parser and the model alike; a bare call is the call, spelled
        right (commands.CALLED), so the model greets it instead of correcting a name nobody said.

        One function, because the reply made during a pause (Speculation) and the turn that plays it
        must answer the same words. While collecting wake words nothing is taken off: the clip *is*
        the wake phrase."""
        if text and self._greeting_text:
            stripped = _strip_greeting_echo(text, self._greeting_text)
            if stripped != text:
                if say_so:
                    log.info("our own greeting leaked in front of what they said; dropped it: %r", stripped)
                text = stripped
        if text and self._training not in ("wake_word", "not_wake_word"):
            # In a training session of any kind a call alone is kept as it was heard: the lab-word
            # drill asks them to say "Puck", and what the recognizer made of that is the thing being
            # collected ("Buck.", "A book." -- all three were being filed as "Hey Puck.").
            bare = commands.strip_wake(text) if self._training is not None else commands.without_the_call(text)
            if bare and bare != text:
                if say_so:
                    log.info("the wake phrase in front of it: answering %r", bare)
                text = bare
        return text

    async def reply_to_audio(self, utt: np.ndarray, endpoint_s: float, spec: Speculation | None = None,
                             maybe_echo: bool = False, text: str | None = None, cmd: commands.Command | None = None,
                             they_said_so: bool = False) -> None:
        """`text` and `cmd`: what they said, and what it asks for, where that is known (a timer, while dictating).
        `they_said_so`: they tapped to end it, so nothing is waited for."""
        turn = Turn(len(utt) / IN_RATE, endpoint_s)
        self._meant_taken = None   # (only this reply's own, if it lets one lapse: _continue_question)
        self._open_before = {name: getattr(self, name) for name in OPEN_QUESTIONS}
        self._endpoint_s = COMMAND_SETTLE_S + 0.55 if they_said_so else endpoint_s
        self._tail_s = 0.0 if they_said_so else endpoint_s   # the silence at the end of `utt` (a tap leaves none)
        self._starting = None
        self._tell_brain_the_body()
        prepared, speculative, written, unsure = None, False, text is not None, False
        said: list[str] = []
        self._current_utt, self._as_heard, self._first_audio_sent = utt, "", False
        self._was_whispered = whispered = getattr(self.endpointer, "whispered", False)   # (now: it listens on)
        self._understood = None
        self._committed = written   # (what they say next belongs to the entry, not to this)
        self._hold.set()
        if spec is None:
            self.fresh_conversation()
        self._reply_convo_len = spec.convo_len if spec else len(self.conversation.settled())
        try:
            if spec is not None:
                try:
                    text = await spec.stt
                except Exception:  # cancelled or failed: transcribe the final audio instead
                    text = None
                prepared = spec.prepared
            if text is None:
                text = await self.ctx.run_blocking(self._recognizer(), utt)
            if not text and not written and self._guest is None and self._training is None:
                text = await self._one_word_after_all(utt)
            turn.mark("stt")
            if not written and self._guest is not None:
                # A voice check: someone else, reading out a sentence. Not in the log, whose "heard" lines
                # the nightly review makes into the day's record and the memory into facts about the user
                # (the audit found a friend's six sentences filed there as the user's, 2026-12-19); and not
                # in data/audio, which the user's own voice is learned from. Theirs is kept apart (_guest_sample).
                log.info("heard %.1fs of speech at %.0f dBFS during a voice check (someone else's: not written down)",
                         turn.speech_s, audio_archive.level_dbfs(utt))
                trace.add("heard", someone_else=True, seconds=round(turn.speech_s, 2))
            elif not written:
                level = audio_archive.level_dbfs(utt)
                log.info("heard %.1fs of speech at %.0f dBFS: %r", turn.speech_s, level, text)
                trace.add("heard", text=text, seconds=round(turn.speech_s, 2), dbfs=round(level, 1),
                          endpoint_s=round(endpoint_s, 2), speculated=spec is not None,
                          **({"whispered": True} if whispered else {}))
                if text:
                    self._said_so(whispered)
                # kept for diagnosing the mics and as wake word training data (off a thread: never delays)
                saved = asyncio.get_running_loop().run_in_executor(None, functools.partial(
                    audio_archive.save, utt, text or "", device=self._archive_device()))
                if (t := trace.current()) is not None:   # its file, for the rich log and for forget.py to delete
                    saved.add_done_callback(lambda f, t=t: t.add("audio", file=f.result().name)
                                            if not f.cancelled() and f.exception() is None and f.result() else None)
            else:
                trace.add("dictated", text=text, command=cmd.kind if cmd is not None else "")
            if text and self._ringing_at_wake and _is_stop_not_echo(text):
                pass   # "Stop", said while Puck says "...say stop to turn it off": every word of it is Puck's too
            elif text and maybe_echo and _is_greeting_echo(text, self._greeting_text):
                log.info("that was our own greeting leaking into the mic; ignoring it")
                text = ""
            if text:
                self._as_heard, text = text, self._asked(text)
            if text and prepared is not None and prepared.question != text:
                # Made during the pause for other words than the ones being answered (it can't
                # happen while both come from _asked; if they ever part again, nothing made for
                # one sentence is played as the answer to another).
                log.warning("the reply made during the pause answered %r, not %r: making it again",
                            prepared.question[:80], text[:80])
                self._drop_prepared(prepared)
                prepared = None
            if self._resumed_by_tap and self._training == "wake_word" and text and commands.strip_wake(text).strip() \
                    and commands.parse_training(text) is None:
                # Training picked up by a tap, and what they said is neither the wake word nor about the training
                # ("done"): they tapped to ask something. Their question was kept as a "Hey Puck" and never answered
                # (the audit, 2026-12-19). The question is answered, and the training is over: its recordings are
                # kept, and picked up again it would greet every tap after this with "Back to it".
                log.info("training picked up by a tap, but they asked something else: training over")
                self.ctx.training_paused = None
                self._training = None
            self._resumed_by_tap = False
            if self._training in ("wake_word", "not_wake_word") and not maybe_echo and not (text and self._a_stop(text)):
                # A recording, even one with no words in it ("okay", a cough: good negatives)
                cmd = self.command_for(text) if text else commands.Command("training_sample")
                if cmd is not None and cmd.kind == "training_sample":
                    self._drop_prepared(prepared)
                    prepared = None
                    await self._record_sample(utt, text or await self._words_anyway(utt))
                    return
            if self._guest is not None and text and not maybe_echo:
                cmd = self.command_for(text)
                if cmd is not None and cmd.kind == "voiceprint_guest_sample":
                    self._drop_prepared(prepared)
                    prepared = None
                    await self._guest_sample(utt, text)
                    return
            if not text:
                self._words_this_turn = False  # only noise: it doesn't keep the session open
                self._drop_prepared(prepared)
                prepared = None
                if by_half := self._froze_by_half(None):
                    await self.speak_lines([by_half])
                return
            self._last_words = time.monotonic()
            self._utterance = text  # what a command answers, word for word (the notes search asks it)
            cmd = cmd or self.command_for(text)
            if cmd is not None and self._meant is not None and cmd is self._meant[0]:
                if cmd.kind in OFFERED_NOT_GUESSED:   # (asked of them outright: "Is the bed clear?", "Undo the fix?")
                    log.info("they said yes to the offer: %s", cmd.kind)
                else:
                    log.info("they said yes to the guess: %s", cmd.kind)   # (the nightly review counts these)
            if cmd is None:
                cmd = await self._guess_command(text)
            self._understood = tuple(commands.parts(cmd))
            by_half = self._froze_by_half(cmd)
            trace.add("understood", asked=text, command=_fields(cmd) if cmd is not None else None,
                      route="command" if cmd is not None else "model")
            if not keeps_the_offer(cmd):
                # An offer lapses the moment anything else is said -- kept aside only until this reply is dropped as
                # the first half of a sentence: "Yes..." and then "...the bed is clear" lost the offer with the first
                # half, and the whole of it went to the model (the review, 2026-12-21). _continue_question
                self._meant_taken, self._meant = self._meant, None
            else:
                self._meant_taken = None
            if cmd is None or cmd.kind not in ("repeat", "hold_on"):
                self._go_on_offer = None
            self._woke_at = self._tapped_at = None  # only the first thing said after the wake word, or a tap
            self._quick_follow_up = False   # until this turn turns out to be a one-shot command
            self._keep_wake_clip(someone_spoke=True)
            ringing, self._ringing_at_wake = self._ringing_at_wake, False
            self._stop_means_the_alarm = ringing or self._alarm_session
            if cmd is not None and cmd.kind == "alarm_ignore":  # chatter next to the alarm
                self._drop_prepared(prepared)
                prepared = None
                log.info("alarm conversation: not a stop, ignored")
                if by_half:
                    await self.speak_lines([by_half])
                return
            if cmd is None and self._overheard(text):
                self._drop_prepared(prepared)
                prepared = None
                log.info("only agreeing, and Puck had asked nothing: no answer")
                if by_half:
                    await self.speak_lines([by_half])
                return
            if not written and await self._someone_else(cmd, utt):
                self._drop_prepared(prepared)
                prepared = None
                if by_half:
                    await self.speak_lines([by_half])
                return
            if self._locked and not self._may_while_locked(cmd):
                if cmd is not None and cmd.kind == "meant_offer":
                    self._meant = None   # ("Did you mean ...?" isn't said: nobody was offered anything)
                self._drop_prepared(prepared)
                prepared = None
                log.info("the watch is locked: only the printers are answered (%s)",
                         cmd.kind if cmd is not None else "a question for the model")
                await self.speak_lines([by_half, LOCKED_SAY] if by_half else [LOCKED_SAY])
                return
            # Commit to answering: switch the puck to speaking now, while the brain thinks.
            await self.start_tts()
            await self.send_json({"type": "stt", "text": text})
            await self.send_json({"type": "llm", "emotion": "thinking"})
            if cmd is not None and cmd.kind == "lookup":
                self._drop_prepared(prepared)  # it parsed as a question at the snapshot: not now
                self._timer_ask = self._todo_ask = self._which_ask = self._remind_ask = self._entry_ask = self._bug_ask = self._wish_ask = None
                log.info("command: %s", cmd)
                # The sentence gets a moment to go on first ("look up the weather... in Boston"): if it does, this is
                # cancelled and the whole of it comes back. The search used to run meanwhile, which saved 0.6 s: "look
                # up the LucZ3 construct... in my notes" was then answered from the notes, with its first half at the
                # search engine already (an audit, 2026-12-22). What has gone out can't be called back.
                await self._settle()
                prepared = Prepared(self.ctx, self.carry_out(cmd, text, said))
                self._read_ahead_after(prepared)
                n, cut = await self._play_out(prepared, turn, first=by_half)
            elif cmd is not None:
                self._drop_prepared(prepared)  # can't happen (speculation skips commands); be safe
                kinds = {c.kind for c in commands.parts(cmd)}   # (several, asked for in one breath)
                if self._acts(cmd) and not written and not (kinds == {"stop"} and (self._alarm_session or ringing)):
                    # cancelled here if they carry on talking ("Remember that ... the tips are in drawer two")
                    await self._settle(bool(kinds & {*ASKS_BACK, "remember_that"}))
                self._committed = True    # from here on it acts exactly once
                # (asked again what it said, or told only when, the question it asked is still open)
                about_a_bug = self._bug_ask
                if cmd.kind not in ("repeat", "hold_on", "timer_clock"):
                    self._timer_ask = self._todo_ask = self._which_ask = self._remind_ask = self._entry_ask = self._bug_ask = self._wish_ask = None  # answered (or moved on)
                log.info("command: %s", cmd)
                self._to_do, self._begun = commands.parts(cmd), False
                prepared = Prepared(self.ctx, self.carry_out(cmd, text, said))
                skill = self._skill_of(cmd)
                if cmd.kind in ("lookup_own", "think", "repeat", "forget", "whats_new", "build_why") or \
                        (skill is not None and "brain" in skill.needs):
                    self._read_ahead_after(prepared)   # (no other uses the brain)
                n, cut = await self._play_out(prepared, turn, first=by_half)
                if cut is not None and self._meant is not None and self._meant is not self._open_before["_meant"]:
                    self._half_asked = self._meant[0]
                if commands.parts(cmd)[-1].kind in ("repeat", "offer_again", "offer_kept"):
                    if cut is None:
                        self._renew_questions(said)
                        if "offer_kept" not in kinds:   # (that says only to say yes, not to what)
                            self._half_asked = None
                elif self._quiet_turn and not n and (self._meant_taken is None or cmd is not self._meant_taken[0]):
                    # Done without a word, and Puck's question is still the last thing said: a flashlight switched on
                    # to look at the bed took "Is the bed clear?" with it, and the yes went to the model (2026-12-22).
                    # (Not when it asked something itself: "Turn on the flashlight and set a timer." "For how long?")
                    self._ask_as_before()
                # (nothing said, nothing changed: after a light switched on in silence the step is still
                # the last thing they heard, and "again", "go on" and "done" still mean the protocol)
                if n:
                    self._protocol_turn = any(k.startswith("protocol_") for k in kinds)
                gone = self._over or self.closed
                if cut is not None and (gone or self._alerts_waiting):
                    prepared.cancel()   # (nothing more is begun)
                    unsure = await self._not_come_to(said, gone)
                # (written: a timer ordered in the middle of an entry, whose words those are)
                self.remember_command(cmd, text, said, quiet=n == 0, dictated=written)
                if about_a_bug is not None and cut is None:
                    await self._note_should(about_a_bug, cmd, text)
                self._quick_follow_up = (cut is None and kinds <= ONE_SHOT and self._timer_ask is None
                                         and self._todo_ask is None and self._which_ask is None and self._remind_ask is None
                                         and self._entry_ask is None and self._bug_ask is None and self._wish_ask is None
                                         and not (said and said[-1].rstrip().endswith("?")))
            else:
                # Putting Puck right is said to one of its answers, and goes to the model: "No, make it ten
                # minutes" (a timer), "Actually, we need to order more tips" (the list) and "No, the other one,
                # Dave" (to someone else) were all kept for good as corrections (the audit, 2026-12-19).
                noted = ""
                if self._model_answered_at is not None and time.monotonic() - self._model_answered_at < CORRECTION_WITHIN_S:
                    if memory.says_what_is_right(text, *self._last_exchange(text)[:2]):
                        await self._settle()   # cancelled here if they carry on talking: half would be kept for good
                        noted = await asyncio.to_thread(self._keep_a_correction, text)
                about_a_bug = self._bug_ask
                self._timer_ask = self._todo_ask = self._which_ask = self._remind_ask = self._entry_ask = self._bug_ask = self._wish_ask = None
                self._protocol_turn = False   # the model answered: "go on" continues that answer
                speculative = prepared is not None
                if prepared is None:
                    prepared = Prepared(self.ctx, self.guarded_reply(text), question=text)
                elif prepared.said_it_all is not None:
                    prepared.said_it_all.set()
                self._read_ahead_after(prepared)
                n, cut = await self._play_out(prepared, turn, first=" ".join(filter(None, (by_half, noted))))
                if n:   # (stopped before a word of it: "no, I meant the other one" puts no answer right)
                    self._model_answered_at = time.monotonic() if self._first_audio_sent else None
                if n and about_a_bug is not None:
                    await self._note_should(about_a_bug, None, text)
            repeated = cmd is not None and cmd.kind in ("repeat", "protocol_repeat")
            if cmd is not None and n and not repeated:
                self._model_answered_at = None   # (a command answered since: "no, ..." now is about that)
            if n and not repeated:
                self._turn_no += 1   # answered: what was offered or set before it lapses after the next (_next_turn)
                # ("Do you mean what you said at 9:15?" is in no exchange either (remember_command): "What was that?"
                # read out the answer before it, and the yes to the question went to the model then, 2026-12-22)
                asks = cmd is not None and cmd.kind == "forget_last" and self._meant is not None
                self.conversation.unasked = " ".join(said) if asks else ""
            if cut is not None:
                if said and (unsure or not self._first_audio_sent) and self._dictation is None and \
                        [m["content"] for m in self.conversation.messages[-1:]] == [" ".join(said)] and \
                        (kinds & WRITTEN_ANYWAY if gone else self._alerts_waiting and self._acts(cmd)):
                    # Done, and before a word of the answer the connection went: they hear so when they are back. Or an
                    # alert couldn't wait for that word any longer: they hear so behind it.
                    self._tell_later(HEARD_BEFORE if gone else HEARD_BEFORE_THE_ALERT,
                                     [c.kind for c in commands.parts(cmd) if c not in self._to_do])
                raise cut
            log.info(turn.summary(n, speculative))
            trace.add("end", summary=turn.summary(n, speculative), sentences=n, said=said or None)
            await self._show_memory()
            if self._alarm_session and cmd is not None and cmd.kind in ("stop", "timer_cancel") \
                    and not (said and said[-1].startswith("Sorry")) and not kinds & {"not_done", *ASKS_BACK}:
                self._end_after_reply = True  # it only opened to hear this
            if self._end_after_reply and not self._alerts_waiting:   # (one is about to be said, right behind this)
                log.info("they're done: ending the session (puck back to standby)")
                await self.ws.close()
        finally:
            if prepared is not None:
                prepared.cancel()
            self._keep_conversation()
            # The exchange, whole, in the rich log -- but not yet when they carried on talking after a pause: the reply
            # dropped for that ended here, and what came after (the rest of the question, the answer to all of it) went
            # into a finished trace and was lost (2026-12-21). The turn that answers the whole of it finishes it.
            if (t := trace.current()) is not None and t.heard_anything() and not self._continuing:
                t.finish()

    async def _not_come_to(self, said: list[str], gone: bool) -> bool:
        """An answer was cut short, as the connection went or by an alert that couldn't wait, before all that was asked
        for was done: what became of the rest is added to what it said. True if there is a rest. Puck comes to the next
        thing once the one before has its voice, so a note behind a timer was lost there: it is written now."""
        begun, rest = self._to_do[:self._begun], self._to_do[self._begun:]
        if gone:
            for c in [c for c in rest if c.kind in ("note", "note_add_to", "remember", "todo_add", "reminder_set")]:
                said += [str(line) async for line in self._run_one(c)]
                rest.remove(c)
        self._to_do = [c for c in [*begun, *rest] if self._acts(c)]
        if any(self._acts(c) for c in begun):   # (a watch out of range, say, that doesn't answer)
            said.append(f"I can't say whether {'the rest' if said else 'that'} was done: have a look.")
        elif self._to_do:
            said.append(_left_undone(self._to_do, bool(said)))
        return bool(self._to_do)

    def _may_while_locked(self, cmd: commands.Command | None) -> bool:
        """LOCKED_MAY, and pausing a printer, or stopping a print on its way to it -- also when its name was heard wrong:
        "Pause the pressa." asks "Did you mean ...?", and that is about the pause (it was refused, and its offer left open
        unsaid, 2026-12-22)."""
        offer, every = self._meant or self._meant_taken, []
        for c in commands.parts(cmd):
            about_it = offer is not None and (c.kind == "meant_offer" or c.kind in NOT_ITS_YES.values())
            every += commands.parts(offer[0]) if about_it else [c]
        return bool(every) and all(c.kind in LOCKED_MAY or c.kind == "machine_act" and c.text in ("pause", "cancel")
                                   for c in every)

    def _drop_prepared(self, prepared: "Prepared | None") -> None:
        """A speculative reply that won't be used: stop it and take it out of the conversation."""
        if prepared is not None:
            prepared.cancel()
            self.conversation.take_back(prepared.question, self._reply_convo_len)

    async def _settle(self, half_said: bool = False) -> None:
        """Before a command acts: give the sentence a moment to go on ("set a timer for five
        minutes... for the gel"). If it does, this reply is cancelled and the whole sentence comes
        back as one command; acting first and re-running later would set two timers. half_said: the
        sentence lacks something, so it is likely to go on."""
        # The silence already waited for counts towards the moment a sentence gets to go on, so the whole wait is
        # the same (about 1.15 s) however soon the words said it was over: a timer is set once, with its label.
        # A tap says they have finished, so nothing is left to wait for.
        waited = max(0.0, self._endpoint_s - 0.55) if not half_said else 0.0
        await asyncio.sleep(max(0.0, COMMAND_SETTLE_S - waited))
        if not self._hold.is_set():  # a sound has started: speech or a cough?
            try:
                await asyncio.wait_for(self._hold.wait(), HOLD_MAX_S)
            except asyncio.TimeoutError:
                pass

    def carry_out(self, cmd: commands.Command, text: str, said: list[str]) -> AsyncIterator[str]:
        """What Puck says to a command as it does it. The one way there, spoken to or typed to (ask.py): a typed "look
        up ..." went straight to run_command, which knows no look-up, and got no answer at all (2026-12-22). `said`
        fills with what a command says; a look-up is an answer, which the brain keeps in the conversation itself."""
        if cmd.kind == "lookup":
            answer = self.guarded_reply(text, self.ctx.brain.look_up(self.conversation, text, cmd.text))
            return answer if cmd.then is None else _and_then(answer, cmd.then.text)   # ("... and write it down")
        return self._recorded(self._with_quip(cmd, self.run_command(cmd)), said)

    def remember_command(self, cmd: commands.Command, text: str, said: list[str], quiet: bool = False,
                         dictated: bool = False, machine: bool = False) -> None:
        """What the conversation keeps of a command, spoken or typed (ask.py), marked by whose words are in it. A typed
        one was kept without the marks, and its words went out in a later search (2026-12-22)."""
        # (a lab entry is remembered as it's saved; a search, their notes' too, records its own exchange, with its
        # pages: recorded twice, the pages were out of view by the next "go on"; a repeat says the same again, or has
        # the model answer and remember it)
        kinds = {c.kind for c in commands.parts(cmd)}
        if kinds != {"not_done"} and \
                kinds <= {"note_end", "forget", "forget_last", "lookup", "lookup_own", "think", "repeat", "not_done",
                          *PROTOCOL_STEPPING}:
            return
        # What they put on record -- a note, a thing to do, a fact to keep -- is marked as an entry is:
        # the model reads it, and no word of it words a web search unless they say it aloud ("look that
        # up" after "note that the Rivera isolate JX117..." searched for the isolate: audit, 2026-12-19).
        self._remember_turn(text, said, theirs=bool(kinds & READS_THEIRS),
                            dictated=dictated or bool(kinds & PUT_ON_RECORD)
                            or ("skill" in kinds and self._skill_wrote), quiet=quiet,
                            machine=machine or any(k.startswith("machine_") for k in kinds))

    async def _recorded(self, sentences: AsyncIterator[str], sink: list[str]) -> AsyncIterator[str]:
        async for sentence in sentences:
            sink.append(str(sentence))
            if isinstance(sentence, Quietly):   # kept as what was done, and that is all
                log.info("done without a word: %s", sentence)
                self._quiet_turn = True   # (and nothing is said after it either: _mention_waiting)
                continue
            yield sentence

    async def _get_ready(self) -> None:
        """They are about to talk: where the puck is, before anyone asks, and then the brain reads everything
        that will stand in front of their question (the place is part of that, and nearly always known).
        The tap that comes with the connection leaves it to this: it read ahead at once, without the place, so the
        box read everything twice, 2-3 s each, and the first question waited for the second (2026-12-19)."""
        place = asyncio.ensure_future(self._locate())
        try:
            await asyncio.wait({place}, timeout=LOCATE_FIRST_S)
            known, before = place.done(), self.conversation.where
            self._getting_ready = False
            self.ctx.warm_brain(self.conversation)
            if not known and await place is not None and self.conversation.where != before:
                self.ctx.warm_brain(self.conversation)
        finally:
            self._getting_ready = False
            place.cancel()

    def _read_ahead_after(self, prepared: "Prepared") -> None:
        """Once this answer is written -- it is still being said -- the brain reads what their next question
        will come after. Only for an answer that counts: never for one prepared on a guess and dropped."""
        def written(task: asyncio.Task) -> None:
            if not task.cancelled() and not self.closed:
                self.ctx.warm_brain(self.conversation)
        prepared.task.add_done_callback(written)

    async def _locate(self, wait: bool = False):
        """Where the puck is (location.py), kept for this session: the model is told (its weather
        and "nearby" searches then name the right town) and the clock follows it."""
        locator = getattr(self.ctx, "locator", None)
        if locator is None:
            return None
        try:
            place = await asyncio.wait_for(locator.where(self.via), 6 if wait else 30)
        except (asyncio.TimeoutError, Exception) as e:  # never a reason for a session to fail
            log.warning("couldn't tell where the puck is: %s", e)
            return None
        if place is not None:
            self.place = place
            self.conversation.where = place.prompt_line()
        return place

    async def _say_where(self) -> str:
        locator = getattr(self.ctx, "locator", None)
        if locator is None or not locator.enabled:
            return "I can't look up where I am: lookups are off."
        place = self.place or await self._locate(wait=True)
        if place is None:
            return "I can't tell where I am right now: the location service didn't answer."
        return f"Going by the network I'm on, we're in or near {place.spoken()}. That's approximate."

    async def _weather(self, cmd: commands.Command) -> str:
        """The weather, from a forecast service (weather.py). A town they named is looked up;
        otherwise the puck's own place, which is only ever sent rounded to a tenth of a degree."""
        service = getattr(self.ctx, "weather", None)
        if service is None or not service.enabled:
            return "I can't look up the weather: lookups are off."
        try:
            place = self.place or await self._locate(wait=True)
            if cmd.place:
                spot = await service.find(cmd.place)
                if spot is None:
                    return f"I couldn't find a place called {cmd.place}."
                # In the units they live in, not the town's: somebody at home in Fahrenheit was told "3 degrees" for a town
                # that isn't, with no word about it, after "37 degrees" for the weather here (an audit, 2026-12-22).
                country = place.country_code if place is not None else ""
            else:
                if place is None or weather.rounded(getattr(place, "latitude", None),
                                                    getattr(place, "longitude", None)) is None:
                    spot = None if place is None else await service.find(place.spoken())
                    if spot is None:
                        return "I can't tell where we are right now, so I can't give you the weather here."
                    country = place.country_code
                else:
                    spot = weather.Spot(place.spoken(), place.latitude, place.longitude)
                    country = place.country_code
            data = await service.at(spot, country_code=country)
            return weather.say(data, spot.name, what=cmd.label, when=cmd.text, now=self._now_there())
        except weather.NoWeather as e:
            log.warning("no weather for %r: %s", cmd.place or "here", e)
            return "I couldn't get the weather just now."
        except Exception:  # noqa: BLE001 -- a bad answer is never a failed session
            log.exception("the weather went wrong")
            return "I couldn't get the weather just now."

    def _now_there(self):
        """The clock where the puck is: which day "tomorrow" means."""
        zone = self._here_zone()
        return datetime.now(zone) if zone is not None else None

    def _here_zone(self):
        """The puck's time zone when it's known and isn't this server's (they travel; the server doesn't)."""
        zone = self.place.zone() if self.place is not None else None
        if zone is None:
            return None
        now = datetime.now()
        local = now.astimezone().utcoffset()
        return zone if now.astimezone(zone).utcoffset() != local else None

    async def _whats_new(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Puck's own release notes, beside its code (changelog.py), and never the web: asked, it searched and found a
        React component editor that happens to be called Puck (2026-12-18). "What's new?": which release, what kind of
        release, and what changed in it in a sentence or two of plain words, made by the model from its headlines (once
        a release: they don't change while Puck runs); asked again, the changes themselves, a few at a time. "Summarize
        the updates", "what do they mean?": the model answers that, given the notes of the last few releases. Read out
        as they are written, 27 headlines three at a time got "Summarize briefly all the updates" in reply, and later
        "tell me what your latest updates mean" (2026-12-20, 2026-12-21)."""
        release = changelog.latest()
        now = time.monotonic()
        going_on = cmd.text != "explain" and self._new_place is not None and now - self._new_asked_at <= WHATS_NEW_GOES_ON_S
        self._new_asked_at = now
        if release is None or not release.headlines:
            for line in changelog.spoken(release):
                yield line
            return
        if cmd.text == "explain":
            notes = changelog.notes()
            yield "From my own release notes."
            said = await self._from_the_notes(EXPLAIN_UPDATES.format(notes=notes),
                                              cmd.label or "What changed in my newest releases?", EXPLAINED_SENTENCES)
            for line in said or ["The box couldn't sum them up just now. Ask me what's new, and I'll read them to you."]:
                yield line
            self._new_place = None
            return
        if going_on:
            for line in changelog.spoken(release, start=self._new_place, version_said=True):
                yield line
            self._new_place += changelog.HEADLINES
            if self._new_place >= len(release.headlines):
                self._new_place = None        # all of it read: the next ask starts again
            return
        counted, when = release.counted(), release.when()
        yield f"Version {release.version}" + (f", {when}" if when else "") + (f": {counted}." if counted else ".")
        summary = _RELEASE_SUMMARIES.get(release.version)
        if summary is None:
            heads = "\n".join(f"- {h}" for h in release.headlines)
            summary = await self._from_the_notes(SUM_UP_RELEASE.format(headlines=heads), "What changed?", SUMMARY_SENTENCES)
            if summary:
                _RELEASE_SUMMARIES[release.version] = summary
        if summary:
            for line in summary:
                yield line
            yield "Ask me again, and I'll go through the changes one by one."
            self._new_place = 0
            return
        # (no model to sum it up: the headlines, as before)
        for line in changelog.spoken(release, version_said=True):
            yield line
        self._new_place = changelog.HEADLINES if len(release.headlines) > changelog.HEADLINES else None

    async def _from_the_notes(self, system: str, question: str, most: int) -> list[str]:
        """The model's answer from Puck's own notes, or from what a build of theirs wrote, in sentences to say; [] when there
        is no answer to be had."""
        one_off = getattr(getattr(self.ctx, "brain", None), "one_off", None)
        if one_off is None:
            return []
        try:
            answer = await one_off(system, question, most=UPDATES_MOST_TOKENS)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 -- the notes summed up are a nicety: without them, they are read out
            log.warning("couldn't have it summed up: %s: %s", type(e).__name__, e)
            return []
        answer = re.sub(r"[*#`_]+", "", answer or "").strip()
        out, rest = brain_mod.pop_sentences(answer + " ")
        out = [line.strip() for line in out if line.strip()] + ([rest.strip()] if rest.strip() else [])
        return out[:most]

    def _about_memory(self) -> str:
        """"How much of your context window is left?" Puck's prompt never overflows; what fills is
        its memory of the conversation (brain.Conversation.fullness), which the ring shows."""
        convo = self.conversation
        if not convo.messages:
            return "My memory is empty: this conversation has only just started."
        used = round(100 * convo.fullness())
        keep = (f"I keep the last {brain_mod._MAX_HISTORY_MESSAGES // 2} exchanges word for word and older ones "
                "in short form, for a day.")
        if used >= 100:
            return ("My memory of this conversation is full: a recap would leave out the middle, but ask about "
                    "something from the last day and I'll find it. Say fresh start to clear it.")
        return f"My memory of this conversation is {used} percent full. {keep}"

    async def _show_memory(self) -> None:
        """The ring on the puck's screen: the room left in Puck's memory of this conversation, and
        when it will be forgotten (the puck clears the ring itself then). Sent without waiting."""
        if not getattr(getattr(self.ctx, "settings", None), "memory_ring", False):
            return  # PUCK_MEMORY_RING=off
        if getattr(self, "body", None) is not None and self.body.kind != "puck":
            return  # a ring on the puck's screen: the watch has none (it answered "unknown" every turn)
        used = round(100 * self.conversation.fullness())
        forget_s = round(self.conversation.forget_in())
        # By the deadline itself, not the time left (always ~900 s after a turn): when "used" didn't
        # move (a full memory), nothing was sent and the ring went 6 minutes early (audit).
        shown = (used, round((time.monotonic() + forget_s) / 30))
        if shown == self._memory_shown:
            return
        self._memory_shown = shown
        try:
            await self.call_device_tool("self.screen.memory", {"used": used, "forget_in_s": forget_s})
        except Exception as e:  # a closing connection: the next session sends it again
            log.debug("couldn't show the memory ring: %s", e)

    def _to_an_answer(self, cmd: commands.Command) -> str:
        """What Puck says to an answer that isn't its offer's yes (label: the act, text: how it was offered): that
        nothing was done, that it waits, or the question once more."""
        act, printing, running = cmd.label, cmd.label == "machine_print_go", cmd.label == "machine_run_go"
        if cmd.kind == "offer_declined":
            return "Okay, I haven't started it." if printing or running else "Okay, I'll keep it." if act == "unremember" else \
                "Okay, no reminder." if act == "reminder_set" else "Okay, I'll leave it."
        if cmd.kind == "offer_kept":
            return "Okay. Say yes when the bed is clear." if printing else "Okay. Say yes to start it, once it's in." if running else \
                "Okay. Say yes when you want it."
        offered = self._meant[0] if self._meant is not None else None
        self._asked_again = (offered, self._asked_again[1] + 1 if self._asked_again[0] is offered else 1)
        if printing:
            return "Is the bed clear? Say yes to start it."
        if running:   # (the instrument's own question: machines/runs.py)
            return f"{offered.place if offered is not None and offered.place else 'Is everything in place?'} Say yes to start it."
        if act == "unremember":   # (which fact, if they may not have heard that)
            return (f"Do you mean: {cmd.text.rstrip('.')}? " if offered is not None and offered is self._half_asked
                    else "") + "Say yes, and I'll forget it."
        if act == "timer_set" and offered is not None:   # ("I can only ring once. Shall I set the first, for ...?")
            return f"Shall I set it, for {commands.say_duration(offered.seconds)}? Say yes, and I will."
        if act in OFFERED_NOT_GUESSED:
            return f"Say yes, and I'll {cmd.text.replace('_', ' ')}."
        return f"Did you mean: {cmd.text}? Say yes, and I will."

    @staticmethod
    def _long_term(cmd: commands.Command, words: list[str] | None = None, when: list[str] | None = None) -> str:
        """What they want remembered for good, taken out again, or read out (memory.py). `words`, `when`: what it is
        from and when that was said, where it isn't what they are just saying."""
        try:
            if cmd.kind == "remember":
                if not memory.add(cmd.text, words=words or [cmd.text], when=when, told=True):
                    return "I know that already."
                return REMEMBERED if len(cmd.text) <= memory.MAX_TOLD_CHARS else \
                    "I'll remember the first part of that: it's long. Say note that, and all of it goes in your notebook."
            if cmd.kind == "unremember":
                gone = memory.forget(cmd.text)
                return f"Forgotten: {gone.text}" if gone else f"I have nothing in my memory about {cmd.text}."
        except OSError as e:
            log.error("couldn't write what they want remembered: %s", e)
            return "Sorry, I couldn't write to my memory."
        facts = memory.read()
        if not facts:
            return "Nothing yet. Say remember that, and what, or give me a night to learn from the day."
        latest = " ".join(f.text if f.text.endswith((".", "!", "?")) else f.text + "." for f in facts[-4:])
        more = len(facts) - 4
        return latest + (f" And {more} more, in memory dot M D in your notebook." if more > 0 else "")

    def _that(self) -> tuple[str, str, str] | None:
        """What "make a note of that" points at: ("", what they had just told Puck), or, when that asked something, (the
        question, the answer) -- the answer alone says little in a month. A command's answer has no need of it. And when
        it was said (_said_at). None when there is nothing."""
        if unasked := self.conversation.unasked:   # (an alert, said by itself since that answer: _repeat)
            # ("I heard you before the alert. Noted." is no more to note than "Noted." is)
            unasked = re.sub(r" ?\bI heard you before the (?:alert|connection went)\b.*", "", unasked, flags=re.S)
            return None if "?" in unasked or not unasked else ("", unasked, _said_at({}))
        answer, quiet, at = "", False, ""
        for m in reversed(self.conversation.settled()):
            text = brain_mod.text_of(m["content"]).strip()
            if m["role"] == "assistant":
                answer, quiet, at = text, bool(m.get("quiet")), _said_at(m)
                continue
            did = commands.parts(commands.parse(text))
            if answer and (quiet or did and all(c.kind in commands.POINTS for c in did)):
                answer, quiet = "", False   # (done without a word: no answer. "Remember that too": the same that)
                continue
            if kept := [c.text for c in did if c.kind in ("note", "remember")]:
                return "", kept[-1], at or _said_at(m)
            if text.startswith(ENTRY_REMEMBERED):
                return None
            if commands.tells(text):
                return "", text.rstrip(" ."), at or _said_at(m)
            answer = re.sub(rf"(?: Noted\.| {REMEMBERED})+$", "", answer)   # ("What time is it? Make a note of that.")
            if not answer or answer.endswith("?") or answer.startswith("Sorry"):
                return None
            return text if not did or did[0].kind in ("think", "lookup", "lookup_own") else "", answer, at
        return None

    def _some_of_it(self, sentences: list[str], most: int = READ_BACK_WORDS) -> list[str]:
        """A long lab entry's next sentences, and what is left of it is kept for "go on". It stopped at the sixtieth word,
        in the middle of a sentence, and there was no way to hear the rest (2026-12-24)."""
        words, n = 0, 0
        while n < len(sentences) and (n == 0 or words + len(sentences[n].split()) <= most):
            words, n = words + len(sentences[n].split()), n + 1
        if sum(len(s.split()) for s in sentences[n:]) <= most // 4:   # (not "There's more" for one short sentence)
            n = len(sentences)
        self.conversation.entry_left = sentences[n:]
        return [*sentences[:n], *([READ_BACK_REST] if sentences[n:] else [])]

    async def _repeat(self) -> AsyncIterator[str]:
        """The last answer again, as it was said. A question they stopped Puck at before it had an
        answer is answered now."""
        messages = self.conversation.settled()   # (what another body is still answering isn't left over)
        unasked = self.conversation.unasked   # (an alert, "Shall we pick up ...?": said by itself since that answer)
        if not unasked and messages and messages[-1]["role"] == "user":
            self.conversation.take_out(asked := messages[-1])
            async for line in self.guarded_reply(brain_mod.text_of(asked["content"])):
                yield line
            return
        # (what was done without a word is nothing to say again: asked to repeat right after the
        # flashlight came on, it is the last thing *said* that is wanted, not "Flashlight on")
        last = next((m for m in reversed(messages) if m["role"] == "assistant" and not m.get("quiet")), None)
        said = unasked or (brain_mod.text_of(last["content"]) if last else "")
        sentences, rest = brain_mod.pop_sentences(said)
        for line in [*sentences, rest.strip()] if said else ["I haven't said anything yet."]:
            if line:
                yield line

    def _last_exchange(self, now: str) -> tuple[str, str, str]:
        """The last answer in the conversation and the question to it ("" when Puck said it unasked), from before what
        they say `now`: a reply prepared in the pause has put that there already, and maybe its own answer too. And when
        it was given (_said_at)."""
        messages = [m for m in self.conversation.messages if isinstance(m.get("content"), str)]
        if at := [i for i, m in enumerate(messages) if m["role"] == "user" and m["content"] == now]:
            messages = messages[:at[-1]]
        while messages and messages[-1]["role"] != "assistant":
            messages.pop()
        asked = messages[-2]["content"] if len(messages) > 1 and messages[-2]["role"] == "user" else ""
        return (asked, messages[-1]["content"], _said_at(messages[-1])) if messages else ("", "", "")

    def _keep_a_correction(self, text: str) -> str:
        """They have just put Puck right. Keep it as a fact now, not tonight: a correction at ten o'clock
        was repeated wrong at half past, because nothing learns until the nightly run (memory.py). Their
        own words, so no number or name arrives that they didn't say. Returns what to say: they didn't ask for it to be
        kept, so it isn't done silently."""
        asked, last, at = self._last_exchange(text)
        if not memory.says_what_is_right(text, asked, last) or len(text.split()) < 4:
            return ""
        if self._whispers() and self._asked_back_lately():
            return ""   # ("I said, the whisper thing, off.", to "Did you mean: stop whispering?": nothing to know for good)
        try:
            kept = memory.add(f"{memory.PUT_RIGHT} {text}", words=[last[:200], text], when=[at, memory.now()],
                              told=True)
        except OSError as e:
            log.warning("couldn't keep the correction: %s", e)
            return ""
        log.info("they put Puck right, kept now rather than tonight: %r%s", text[:90],
                 "" if kept else " (known already)")
        return "I'll remember that." if kept else ""

    def _remember_turn(self, text: str, said: list[str], theirs: bool = False,
                       dictated: bool = False, quiet: bool = False, machine: bool = False) -> None:
        """A command and its answer go into the conversation too, so the model knows what was done
        ("Timer set for 5 minutes") and never contradicts it. theirs: it read out their notes, list or
        memory, whose words never go into a web search (Conversation.keep_notes_home). dictated: this
        is a lab entry they spoke into the notebook, which the model may read but which is not one of
        "their own words" for the purpose of wording a search (Conversation.their_words). machine: about
        one of their machines, which "it" may be in the next question (Conversation.of_machines)."""
        if said:
            about_it = {"machine": True} if machine else {}
            self.conversation.messages.append({"role": "user", "content": text, **about_it,
                                               **({"own": True} if theirs else {}),
                                               **({"dictated": True} if dictated else {})})
            # quiet: done and not said (Quietly). The model still reads it; "repeat that" passes over it.
            self.conversation.messages.append({"role": "assistant", "content": " ".join(said), **about_it,
                                               **({"quiet": True} if quiet else {})})
            self.conversation.touch()

    def _keep_conversation(self) -> None:
        """On disk too: a restart of the server isn't the end of the conversation."""
        save = getattr(self.ctx, "save_conversation", None)
        if save is not None:
            save(self.device_id)
            if not self.device_id.startswith("sim:"):
                memory.take_in_later(self.conversation.lately()[-2:])

    async def guarded_reply(self, text: str, gen: AsyncIterator[str] | None = None, asked_before: int = 0, pages: bool = False) -> AsyncIterator[str]:
        """The model's reply (or `gen`, a lookup's answer), minus any sentence claiming it did
        something: it can only talk, and a made-up "I've set a timer" would be believed. What it hands back is for Puck to
        answer (_puck_answers). asked_before: how often it has been asked this already, and whether it had pages in view then."""
        convo = self.conversation
        start = len(before := convo.settled())
        asked = text if gen is None else ""   # (an answer read in pages or notes may well say that something is done)
        to_note = commands.points_behind(asked)
        if asked and before and commands.answer_to_offer(asked, "") == "yes":   # "Shall I delete it?" "Yes."
            asked = brain_mod.text_of(before[-1]["content"])
        gen = gen or self.ctx.brain.reply(convo, text)
        said: list[str] = []
        fixed, handed = False, None
        try:
            async for sentence in gen:
                if isinstance(sentence, handback.HandedBack):
                    handed = sentence
                    break
                if "[=" in sentence or sums.FAILED in sentence:   # a sum nobody worked out is never read out as such
                    log.warning("a sum reached the voice unworked (%r): not said", sentence[:80])
                    continue
                if self._whispers() and whisper.says_its_voice_is_back(sentence, asked):
                    log.warning("the model says that I don't whisper (%r): taken as what they want", sentence[:80])
                    handed = handback.HandedBack(whisper.STOP)
                    break
                fix = _claim_fix(sentence, asked)
                if fix is None:
                    said.append(sentence)
                    yield sentence
                    continue
                log.warning("the model claimed an action (%r): saying %r instead", sentence, fix)
                said.append(fix)
                fixed = True
                yield fix
                break  # the rest of that reply builds on the claim
        finally:
            aclose = getattr(gen, "aclose", None)
            if aclose is not None:
                await aclose()
        if handed is not None:
            async for line in self._puck_answers(handed, text, said, asked_before + 1, pages):
                yield line
            return
        if fixed:  # the history keeps what was said, not the claim
            convo.was_told(text, " ".join(said), start)
        elif said and to_note:
            yield commands.SAY_IT_THEN[to_note]

    async def _puck_answers(self, handed: handback.HandedBack, text: str, said: list[str], asked: int, pages: bool) -> AsyncIterator[str]:
        """What they asked is Puck's own to tell or to do, and the model has said in which words (handback.py): it is told
        now, or offered. What nothing comes of it may put in other words, once, and then it is asked without that way out.
        asked: how often it has been asked by now. That ends somewhere, whatever it writes. pages: whether any were in view
        before, for this question: it is told which of its words weren't taken, and those may be a page's."""
        if (over := SAID_IT_ALL.get()) is not None:
            await over.wait()   # (prepared while they might yet go on: nothing is looked at or offered until they are done)
        convo = self.conversation
        pages, their_own = pages or handed.pages or convo.shows_pages(), lookup_mod.keywords(f"{text}\n{convo.their_words()}")

        def may_go(town: str) -> bool:
            """To the forecast service: a town they spoke of. One that only the model names may be out of its head, but not off a
            page, nor out of their notes and what they dictated."""
            return lookup_mod.keywords(town) <= their_own or not pages and convo.keep_notes_home(town) == town
        # (words of Puck's own, for a search or for "I can't see it", are about the right machine as they are)
        got = handback.take(handed, may_go, asked="" if handed.ours else text, before=convo.of_machines(), pages=pages)
        if got.does is not None and got.does.kind == "whisper_off" and self._once_more(text):
            got.tells, got.does, got.offer = [*got.tells, got.does], None, ""
        if not self._whispers() and not self._typed():   # (another of their devices does. This one began to: a review, 2027-01-01)
            got.tells = [commands.Command("volume", level=c.level, change=True) if c.kind == "whisper_louder" else c for c in got.tells]
        trace.add("handed_back", words=str(handed), tells=[c.kind for c in got.tells],
                  offers=got.offer or None, which=list(got.which) or None, cant=got.cant or None, outright=got.outright or None, refused=got.refused or None)
        if not got and (asked >= MOST_ASKED or not convo.briefing):
            log.warning("nothing comes of %r, and the model has been asked %d times: no answer", str(handed)[:80], asked)
            said.append(NO_ANSWER)
            yield NO_ANSWER
            self._remember_turn(text, said)
            return
        if not got and convo.not_taken[0] != text:
            log.info("nothing comes of %r: asked for other words", str(handed)[:80])
            convo.not_taken = (text, str(handed))
            try:
                async for line in self.guarded_reply(text, asked_before=asked, pages=pages):
                    yield line
            finally:
                convo.not_taken = ("", "")
            return
        briefing, convo.briefing = convo.briefing, ""   # (what it reads out of their notes isn't handed back again)
        try:
            if not got:
                async for line in self.guarded_reply(text, asked_before=asked, pages=pages):
                    yield line
                return

            def say(line: str) -> str:
                said.append(line)
                return line
            to_note = commands.points_behind(text)   # ("Is it done yet? Make a note of that.")
            left, asks = got.left or bool(to_note), got.does is not None or bool(got.which)   # (a question comes last: what is left is said in front of it)
            if got.cant:
                yield say(got.cant)
            cmds = [c for c in (_one_after_the_other(got.tells), commands.Command("meant_offer", text=got.offer) if got.does else None) if c]
            for cmd in cmds:
                log.info("command: %s (handed back by the model)", cmd)
                if cmd.kind == "meant_offer" and left:
                    yield say(ONE_THING)
                if cmd.kind == "meant_offer" and got.does.kind == "timer_set" and self.body.model == bodies.CHAT_PAGE:
                    from .ask import remind_instead
                    async for line in remind_instead(self, got.does):   # (nothing rings from there)
                        yield say(line)
                    continue
                if cmd.kind == "meant_offer":
                    self._offer(got.does, got.offer)
                async for line in self.carry_out(cmd, text, said):
                    yield line
            if got.outright:
                yield say(ONLY_OUTRIGHT.format(words=got.outright))
            if got.which:
                if left:
                    yield say(ONE_THING)
                self._ask_which(got.which, list(got.which))
                yield say(got.question)
            if got.left and not asks:
                yield say(commands.LEFT_OUT)
            machine = bool(got.which or got.cant or got.outright or got.does is not None and got.does.kind == "machine_act")
            if cmds:   # (one exchange, with whatever the model had said in front of it)
                self.remember_command(cmds[0], text, said, dictated=got.does is not None and got.does.kind in PUT_ON_RECORD, machine=machine)
            else:
                self._remember_turn(text, said, machine=machine)
            if to_note and not asks:
                yield commands.SAY_IT_THEN[to_note]
        finally:
            convo.briefing = briefing

    async def greet(self) -> None:
        """The wake word: a greeting, or, when a timer is done and waiting (the wake word only
        silences it), which one and how to turn it off."""
        # A hearing check runs while nobody is talking to Puck, and waking it is how you say you
        # are done: the verdict takes the greeting's place rather than waiting to be asked for.
        check = getattr(self.ctx, "wake_check", None)
        if check is not None and check.finished:
            lines = await self._hearing_finish(check)
            self._greeting_text = lines[0] if lines else ""
            await self.speak_lines(lines)
            return
        persona = getattr(self.ctx, "personality", None)
        line = persona.greeting() if persona is not None else random.choice(GREETINGS)
        status, value = await self.device_tool("self.timer.list", {}, wait_s=GREETING_TOOL_WAIT_S)
        if status == "ok" and isinstance(value, dict):
            missed = (value.get("missed"), value.get("missed_label"))
            if (done := commands.ringing(value)):
                line = commands.say_ringing(done)
                self._ringing_at_wake, self._rings = True, [str(t.get("label") or "") for t in done]
            elif missed[0] and getattr(self.ctx, "missed_told", {}).get(self.device_id) != missed:
                # Once: the puck keeps the count until it is touched, but saying it every time
                # they wake it would be nagging.
                if not hasattr(self.ctx, "missed_told"):
                    self.ctx.missed_told = {}
                self.ctx.missed_told[self.device_id] = missed
                line = f"{commands.say_missed(value)} What do you need?"
        self._greeting_text = line
        await self.speak_lines([line])

    async def _words_anyway(self, utt: np.ndarray) -> str:
        """What a recording said even when it's usually dropped as noise ("okay", "thanks"): the
        label of a training negative. '' if the recognizer can't do that."""
        try:
            return await self.ctx.run_blocking(lambda: self.ctx.stt.transcribe(utt, keep_all=True))
        except TypeError:  # a recognizer without keep_all
            return ""

    async def _one_word_after_all(self, utt: np.ndarray) -> str:
        """The ear drops the few words recognizers hear in noise ("okay", "thanks", "bye": speech._HALLUCINATIONS), and
        each can be all there is to say: a lone "Bye." never ended a conversation, and "Okay." to "Shall I go on with
        it?" was lost (2026-12-22). They count where they do something now, and are noise anywhere else. A ringing
        timer is not such a place: its own beeps are that noise, and would turn it off."""
        if self._ringing_at_wake or self._alarm_session:
            return ""
        words = await self._words_anyway(utt)
        if not speech_mod.dropped_as_noise(words):
            return ""   # (nothing, or something the recognizers couldn't agree on)
        asked = self._go_on_offer is not None and time.monotonic() - self._go_on_offer < GO_ON_ANSWER_S
        if asked and commands.answer_to_go_on(words) is not None:
            return words
        # (to an offer too, but it has Puck ask only once more: it may be a fan, or the printer)
        offered = self._question_open()
        if offered == "_meant" and self._asked_again[0] is not self._meant[0] and \
                commands.answer_to_offer(words, self._meant[0].kind, self._meant[2]):
            return words
        if offered == "_protocol_suggested" and commands.answer_to_offer(words, "protocol_start") == "yes":
            return words
        if self._says_of_the_update(words) is not None:   # ("Okay.", to the watch's "Updating to 1.13.0")
            return words
        cmd = commands.parse(words)
        return words if cmd is not None and cmd.kind == "stop" else ""

    async def _wrist_movement(self, msg: dict) -> None:
        """One movement the watch's gyroscope judged, kept with what it was asked for (gestures.py).
        Both kinds are kept: the ones it called a flick and the ones it did not. A movement that
        arrives when nothing asked for one is dropped -- this is a recording, not a gesture to act on."""
        if self._training != "flick":
            return
        self._last_activity = time.monotonic()   # (flicking is doing it: two silent minutes of it ended the session)
        samples = gestures.clean(msg.get("samples"))
        if not samples:
            log.warning("a wrist movement arrived with nothing usable in it: not kept")
            return
        label, _ = FLICK_THINGS[min(self._flick_place, len(FLICK_THINGS) - 1)]
        decided = bool(msg.get("decided"))
        try:
            await asyncio.get_running_loop().run_in_executor(None, functools.partial(
                gestures.save, samples, label, str(msg.get("seen") or "")[:200], decided,
                device=self._recorded_on()))
        except (OSError, ValueError) as e:
            log.error("couldn't keep a wrist movement: %s", e)
            return
        self._flick_counts[label] = self._flick_counts.get(label, 0) + 1
        self._training_counts["flick"] = self._training_counts.get("flick", 0) + 1
        n = self._training_counts["flick"]
        await self.send_json({"type": "stt", "text": f"Movement #{n}"})
        # Every few, move on. The detector's own verdict is said back for the ones that must not count,
        # because a false flick is the failure that matters and they should hear it happen.
        # (Not from in here, where the watch's messages are read: a tap to hush it waited behind it, 2026-12-22.)
        if decided and label != "a flick":
            self.start(self.speak_lines([f"That counted as a flick, and it shouldn't have. Keep going."]))
        elif n % FLICK_BATCH == 0:
            nxt = self._flick_place + 1
            if nxt < len(FLICK_THINGS):
                self._flick_place = nxt
                self._spawn(self._say_next_flick(FLICK_THINGS[nxt][1]))
            else:
                self._spawn(self._say_next_flick(f"That's {n} movements from everything I asked. "
                                                 "Say done, or keep going."))

    async def _say_next_flick(self, line: str) -> None:
        """What to do next, behind what is being said: left out (start), they would go on with the last thing."""
        while self.busy and self.task is not None and not self.task.done():
            await asyncio.wait({self.task})
        if self._training == "flick" and not self.closed:
            self.start(self.speak_lines([line]))

    def _wake_places(self) -> tuple[str, ...]:
        """Where to say it from, for the body that is listening. A watch is on their wrist and cannot
        be across the room from them; what varies there is the arm, the sleeve and the room."""
        return WAKE_WORD_PLACES_ON_THE_WRIST if self._on_watch() else WAKE_WORD_PLACES

    def _wake_word_opening(self) -> str:
        return WAKE_WORD_OPENING_ON_THE_WRIST if self._on_watch() else WAKE_WORD_OPENING

    def _end_guest_check(self, why: str) -> None:
        """Over, without a verdict: what they said so far stays on disk (voiceprint.GUESTS_DIR)."""
        if self._guest is not None:
            log.info("voice check ended by %s, after %d of their sentences", why, len(self._guest.clips))
            self._guest = None

    async def _stop_ringing(self) -> str | None:
        """A timer done and waiting (the wake word only silences it): turn it off. What to say about it, or
        None when nothing was ringing."""
        status, value = await self.device_tool("self.timer.list", {})
        done = commands.ringing(value) if status == "ok" and isinstance(value, dict) else []
        unsure = status in ("none", "error") and self._stop_means_the_alarm   # it didn't say, but something rings
        if not done and not unsure:
            return None
        status, value = await self.device_tool("self.timer.cancel", {"label": "", "all": False})
        gone = value.get("cancelled") if isinstance(value, dict) else None
        if status != "ok" or (isinstance(value, dict) and "cancelled" in value and not gone):
            self._end_after_reply = False   # (nothing stopped: stay, so that they can say it again)
            return "Sorry, I couldn't stop it. Tap the screen to stop it."
        return "Timers stopped." if len(done) > 1 else "Timer stopped."

    async def _guest_sample(self, utt: np.ndarray, heard: str) -> None:
        """One of their sentences during a voice check: kept apart from the user's recordings, never
        answered. Then the next sentence, or what it all came to."""
        check = self._guest
        if check is None:
            return
        if not check.continues(heard) and not voiceprint.reads(heard, check.line):
            # Not the sentence: someone talking to someone, or the user asking Puck something with the watch
            # back on their wrist. Kept as the other voice, it would be the user filed as someone to turn away
            # (the audit, 2026-12-19). Once, the sentence again; twice running, the check is over.
            check.strays += 1
            log.info("voice check: that wasn't the sentence (%d running)", check.strays)
            if check.strays >= 2:
                self._guest = None
                await self.speak_lines(["That wasn't the sentence either, so I've stopped the voice check. "
                                        "Say test my voiceprint to start again."])
                return
            await self.speak_lines(["That wasn't the sentence, so I haven't kept it. Here it is again.", check.line])
            return
        check.strays = 0
        path = await asyncio.get_running_loop().run_in_executor(
            None, voiceprint.keep_guest, utt, heard, check.device)
        check.take(utt, heard, path)
        await self.send_json({"type": "stt", "text": f"Sentence {len(check.clips)} of {check.asked}"})
        if not check.done:
            await self.speak_lines([check.line])
            return
        # The last one. From here on nothing they say opens this reply up again: "is that it?" said while Puck
        # was still thinking cancelled it, the sixth sentence was carried into the next question, and that was
        # kept as the user's recording, answered, and the check never written down (the audit, 2026-12-19).
        self._committed = True
        try:
            print_ = getattr(self.ctx, "voiceprint", None)
            if print_ is None:
                return
            await self.speak_lines(["That's all of them. Comparing their voice with yours."])
            try:
                said = await self.ctx.run_blocking(voiceprint.finish_check, check, print_)
            except Exception:  # noqa: BLE001 -- the recordings are kept; only the verdict is lost
                log.exception("couldn't finish the voice check")
                said = "Sorry, I couldn't compare them. Their recordings are kept."
            await self.speak_lines([said])
        finally:
            self._guest = None   # (before the reply's last "tts stop": the microphone isn't theirs any more)

    async def _record_sample(self, utt: np.ndarray, heard: str) -> None:
        kind = self._training
        places = self._wake_places()
        where = places[min(self._wake_place, len(places) - 1)] if kind == "wake_word" else ""
        saved = self.save_training_sample(utt, heard, label=where)
        count = self._training_counts.get(kind, 0)
        await self.send_json({"type": "stt", "text":
                              f"{training.SPOKEN[kind].capitalize()} #{count}"
                              if saved else "(not saved: too long, or the disk is full)"})
        # Every few, ask them to say it from somewhere else: a wake word learned in one spot only
        # works in that spot.
        if saved and kind == "wake_word" and count and count % WAKE_WORD_BATCH == 0:
            nxt = self._wake_place + 1
            if nxt < len(places):
                self._wake_place = nxt
                await self.speak_lines([f"Good. Now say it {places[nxt]}."])
            else:
                await self.speak_lines(
                    [f"That's {count} from everywhere I asked. Say done, or keep going."])

    # ---- commands (timers, stop, time): carried out here, never by the model ----------------

    def _parsed(self, text: str) -> commands.Command | None:
        cmd = commands.parse(text)
        # Their own notes are on this machine, so they are searchable even with web lookups off.
        if cmd is not None and cmd.kind == "lookup_own" and not hasattr(self.ctx.brain, "look_up_own"):
            return None  # a brain that can't read their notes: the model says it can't
        if cmd is not None and cmd.kind == "think" and (not hasattr(self.ctx.brain, "think") or not (cmd.text or self.conversation.messages)):
            return None  # "think hard", first thing: the model asks what about
        if cmd is not None and cmd.kind == "lookup_own" and not cmd.text and not self.conversation.messages:
            return replace(cmd, text=text)  # "search my notes", first thing: nothing before it to go by
        if cmd is not None and cmd.kind == "usual_list" and cmd.label and not usual.known().aloud(cmd.label):
            return None   # (nothing learned about that: the model has their notes)
        if cmd is not None and cmd.kind == "lookup" and not getattr(self.ctx.brain, "web", None):
            return None  # lookups are off: the model says it can't
        if cmd is not None and cmd.kind == "lookup" and not cmd.text and not self.conversation.messages:
            return None  # "look it up", first thing: the model asks what
        return cmd

    def _how_long(self, text: str) -> commands.Command | None:
        """"5 minutes", "five", after "For how long?": that timer."""
        if self._timer_ask and time.monotonic() - self._timer_ask[1] < TIMER_ASK_S:
            def length(words: str) -> commands.Command | None:
                cmd = commands.parse_duration_answer(words, self._timer_unit, self._timer_alarm) \
                    if commands.parse_one(words) is None else None   # ("Five minutes for the gel.": its name)
                return cmd and replace(cmd, label=self._timer_ask[0] or commands.name_behind_a_length(words))
            answer = commands.in_one_breath(text, length) or length(text)   # ("Five minutes. And note that ...")
            if answer is not None:
                return answer
        return None

    def _next_turn(self, made_in: int) -> bool:
        """Is this the turn right after the one that made an offer, or set a timer that "no, make it ten" would
        change? A turn is counted once it is answered aloud, so a sentence carried on after a pause, "repeat
        that" and a light switched on without a word don't count. Any other turn answered in between and it
        lapses: "Never mind", said to a later answer, cancelled the gel timer set a minute before, and "Yeah"
        two questions later started a protocol (the audit, 2026-12-19)."""
        return self._turn_no - made_in <= 1

    def _ask_which(self, choices: dict[str, commands.Command], said=()) -> None:
        self._which_ask = (commands.Which(choices, tuple(said)), time.monotonic())

    def command_for(self, text: str) -> commands.Command | None:
        """What they want done, or None for the model. What can't wait goes before all but a stop of their machines: "Stop! I got acid in my eye!" made Puck
        go quiet, and no more, and next to a ringing timer it was chatter."""
        cmd = self._what_they_want(text)
        if self._dictation is None and (now := safety.at_once(text)) and \
                all(c.kind in ("stop", "not_done", "alarm_ignore", "meant_offer", stop_words.FREEZE, stop_words.KILL) for c in commands.parts(cmd)):
            return commands.all_of([*(c for c in commands.parts(cmd) if c.kind in (stop_words.FREEZE, stop_words.KILL)), commands.Command("at_once", text=now)])
        return cmd

    def _what_they_want(self, text: str) -> commands.Command | None:
        now = time.monotonic()
        if (stop := self._a_stop(text)) is not None:   # (whatever Puck has asked, or is ringing: freezing.py)
            return self._stop_and_the_rest(stop, text)
        if (yes := self._says_which(text) or self._stops_that(text)) is not None:
            return yes
        if (put_off := self._says_of_the_update(text)) is not None:   # ("Not now.", as the watch says that it updates)
            return put_off
        # (a dozen protocols take a while to say)
        which_one = max(self._which_ask[1], self.conversation.spoke_at) if self._which_ask is not None else None
        if any(asked is not None and now - asked < TIMER_ASK_S for asked in (   # Puck has asked something, and waits
                self._timer_ask and self._timer_ask[1], self._todo_ask, which_one, self._go_on_offer,
                self._remind_ask and self._remind_ask[2], self._entry_ask and self._entry_ask[3], self._bug_ask and self._bug_ask[1],
                self._wish_ask and self._wish_ask[1])):
            if (moment := commands.holds_on(text)) is not None and not self._leaves_it_open(text) and not (
                    (self._bug_ask or self._wish_ask) is not None and bugs.is_answer(text) == ""):   # ("I don't know.", to "What should I have done?")
                return moment
            text = commands.after_a_moment(text)
        if which_one is not None and now - which_one < WHICH_ASK_S:
            answer = functools.partial(commands.answer_to_which, asked=self._which_ask[0])
            if (cmd := answer(text) or commands.in_one_breath(text, answer)) is not None:
                return cmd
        if self._alarm_session:   # ("Stop. Set a timer for the PCR." "For how long?" "Ten minutes.")
            return self._how_long(text) or self._to_a_reminder(text) or commands.parse_alarm_reply(text)
        if self._ringing_at_wake and self._rings and (cmd := commands.about_a_print(text)) is not None and \
                not any("print" in name.lower() for name in self._rings):
            return cmd   # ("Cancel the print, it failed.", as the gel's rings: "Timer stopped.", and it printed on)
        if self._ringing_at_wake and (more := commands.stop_and_more(text)) is not None:
            return more
        if self._ringing_at_wake and commands.is_stop_while_ringing(text):
            # "Hey Puck, stop the timer" said in one breath: only "the timer" gets through.
            cmd = commands.parse(text)
            stops = cmd is None or cmd.kind in ("timer_ask", "stop") or commands.stops_no_print(cmd)
            return commands.Command("stop") if stops else cmd
        if (answer := self._how_long(text) or self._to_an_entry(text) or self._to_a_reminder(text) or self._to_a_bug(text) or
                self._to_a_wish(text) or self._to_a_build(text)) is not None:
            return answer
        if self._todo_ask is not None and now - self._todo_ask < TODO_ASK_S:
            cmd = commands.parse(text)
            # The answer to "What should I add?" ("look up Q5 prices" is a fine thing to do later). Not their
            # calling Puck again, which went on the list as "Hey Buck." (seen in the second review)
            if text in (commands.CALLED, commands.OKAYED):
                return None
            if commands.changes_mind(text):
                return commands.Command("todo_none")
            if commands.only_a_yes(text):
                return commands.Command("todo_ask")   # ("Yes." went on the list)

            def item(words: str) -> commands.Command | None:
                if not re.search(r"\w", words) or commands.only_a_yes(words) or commands.parse_one(words) is not None:
                    return None   # ("Yes, and tell me the time.")
                return commands.Command("todo_add", text=commands.without_please(words))
            if cmd is not None and (more := commands.in_one_breath(text, item)) is not None:
                return more   # ("Tips. And set a timer for five minutes.")
            if cmd is None or cmd.kind in ("todo_ask", "lookup", "lookup_own", "think"):
                return commands.Command("todo_add", text=commands.without_please(text))
            return cmd
        if self._guest is not None:  # their sentence, unless it ends the check or is about a timer
            cmd = commands.parse(text)
            if cmd is not None and cmd.kind.startswith("timer_"):
                return cmd
            if cmd is not None and cmd.kind == "stop":   # a ringing timer first, if there is one (voiceprint_guest_end)
                return commands.Command("voiceprint_guest_end", label="stop")
            if commands.is_guest_end(text):
                return commands.Command("voiceprint_guest_end")
            return commands.Command("voiceprint_guest_sample", text=text)
        if self._mic_check is not None:  # the sentence to measure, unless something else matters
            cmd = commands.parse(text)
            # A timer ringing through the mic check still has to be stoppable; and "What time is it?" was measured for
            # that sentence, unanswered, and kept as a recording of it (2026-12-22).
            if cmd is not None and not re.search(r"\bhear me\b", text, re.I):
                return cmd
            return commands.Command("mic_sample")
        if self._go_on_offer is not None and now - self._go_on_offer < GO_ON_ANSWER_S \
                and (cmd := commands.answer_to_go_on(text)) is not None:   # to "Shall we pick up where we left off...?"
            return cmd
        if self._training is not None:  # a recording, unless it picks a kind or ends training
            cmd = commands.parse_training(text) or self._to_an_alert(text)
            if cmd is not None:
                return cmd
            if self._training not in ("wake_word", "not_wake_word"):
                cmd = commands.parse(text)
                if cmd is not None and cmd.kind.startswith("timer_"):
                    return cmd
            return commands.Command("training_sample", text=text)
        if self._hearing_offer and now - self._hearing_offer < TODO_ASK_S:
            apply = commands.parse_hearing_apply(text)  # "use ten percent", after a check
            if apply is not None:
                return apply
        offer, also = self._meant, None
        answer = commands.answer_to_offer(text, offer[0].kind, offer[2]) if offer is not None else ""
        if offer is not None and answer in ("unsure", ""):
            # ("Yes, start it, and set a timer for 28 minutes." The timer was set, and nobody was told that the print
            # hadn't been started: a review, 2026-12-22)
            if (also := commands.behind_a_yes(text, offer[0].kind, offer[2])) is not None:
                answer = "unsure"
            elif answer and (commands.parse(text) is not None or self._skill_for(text) is not None):
                answer = ""   # (something else altogether)
        if answer:
            # (a print's is the device's: answered only while it is still the very one asked, not once another of the
            # watch's conversations -- the one a reconnect left behind -- or a new pairing has ended or replaced it)
            printing = offer[0].kind in commands.A_START   # (or a run)
            still = not printing or _PRINT_OFFERS.get(self.device_id) is offer
            if still and now - offer[1] < (PRINT_OFFER_S if printing else MEANT_OFFER_S):
                if answer == "yes" and offer[0] is self._half_asked and offer[0].kind in commands._TAKES_A_CLEAR_YES:
                    # "Do you mean what you said at 9:15?" was tapped away after its first word, and a "Yes." said to
                    # who knows what deleted that for good. The question once more, and the yes to that counts.
                    answer = "unsure"
                if answer == "yes":
                    return offer[0]   # "yes" to "did you mean...?"; cleared by the turn that follows
                if answer == "unsure" and self._asked_again[0] is offer[0] \
                        and self._asked_again[1] >= ASKED_AGAIN_AT_MOST:
                    answer = "no"
                if answer == "no" and offer[0].kind == "whisper_off":
                    self._asked_back = None   # (so it goes on whispering, and the next time it is asked again)
                asked = commands.Command(NOT_ITS_YES[answer], label=offer[0].kind, text=offer[2])
                return commands.and_then(also, asked)
            if printing and now - offer[1] < PRINT_ANSWERED_LATE_S:
                # (never the model's: PRINT_ANSWERED_LATE_S)
                return commands.and_then(also, commands.Command("print_lapsed", label=offer[0].kind, text=offer[0].text))
        if commands.is_bed_clear(text) and re.search(r"\bbed\b", text, re.I):   # (no print offered: no model either)
            return commands.Command("print_lapsed")
        if self.conversation.entry_left and self.conversation.last_said.endswith(READ_BACK_REST) \
                and now - self.conversation.spoke_at < READ_BACK_GOES_ON_S and commands.goes_on(text):
            return commands.Command("note_read", label="rest")   # (before an open protocol's "more": it is what Puck offered)
        store = self._runs
        open_run = store.open(self.device_id) if store is not None else None
        if self._protocol_suggested and now - self._protocol_suggested[1] < TODO_ASK_S \
                and self._next_turn(self._protocol_suggested_turn) and open_run is None \
                and commands.answer_to_offer(text, "protocol_start") == "yes":
            # Used once only, and never while a protocol is open: "yes" and "start" also answer
            # the offer of a step's timer, and that took the run back to step 1 without a timer.
            # (Used up where it is carried out: this is also asked of every transcript made during a pause,
            # and clearing it here meant the real "run it" found nothing left to run.)
            return commands.Command("protocol_start", label=self._protocol_suggested[0])
        if open_run is not None:
            # A protocol is open, so "next", "back" and "more" mean the protocol. Each has to be
            # the whole thing said, so bench talk that merely contains "next" moves nothing, and
            # anything else said here (a timer, a note, "stop listening") is parsed as it always is.
            offered = self._protocol_offer is not None and now - self._protocol_offer < PROTOCOL_OFFER_S \
                and self._next_turn(self._protocol_offer_turn)
            cmd = commands.parse_protocol_step(text, offered_timer=offered,
                                               after_step=self._protocol_turn)
            if cmd is None:   # "Next. And set a timer for five minutes." ("Got it. Set ..." is no step)
                step = functools.partial(commands.parse_protocol_step, offered_timer=offered)
                cmd = commands.in_one_breath(text, step)
            if cmd is not None and not (self.conversation.unasked and (
                    cmd.kind == "protocol_repeat" and "step" not in text.lower() or commands.is_got_it(text))):
                return cmd   # ("What was that?" and "Got it.", right after an alert, aren't about the step)
        elif commands.is_left_off(text) and self._entry_was_last() and dictation.left_off() is not None:
            return commands.Command("note_go_on")   # "where were we?", back from a call
        if self._last_timer is not None and now - self._last_timer[3] < UNDO_WINDOW_S \
                and self._next_turn(self._last_timer_turn):
            read = functools.partial(commands.parse_followup, was=self._last_timer[2], unit=self._timer_unit)
            follow = read(text) or commands.in_one_breath(text, read)
            # ("cancel that", "no, make it ten", and "Cancel that. Set a timer for the PCR.")
            if follow is not None and not (follow.kind == "timer_cancel" and self.conversation.unasked):
                # (not "no thanks" to what Puck said by itself since -- an alert, a skill it drafted: that cancelled the
                # timer they rely on, 2026-12-22)
                return replace(follow, label=self._last_timer[0])
        if self.conversation.other_papers[1] and self.conversation.last_said.endswith(papers.ANOTHER_ONE) \
                and commands.is_another_one(text):
            return commands.Command("paper", label="another")
        if (cmd := self._that_light(text) or
                ("light" in text.lower() and commands.in_one_breath(text, self._that_light) or None)) is not None:
            return cmd
        if (cmd := self._that_again(text)) is not None:
            return cmd
        if (cmd := self._about_whispering(text)) is not None:
            return cmd
        cmd = self._parsed(text)
        if cmd is not None and cmd.kind == "repeat" and open_run is not None and self._protocol_turn \
                and not self.conversation.unasked:
            return commands.Command("protocol_repeat")   # the step is what Puck said last
        if cmd is not None and cmd.kind == "body" and cmd.text == "steps" and open_run is not None \
                and "today" not in text.lower():
            return commands.Command("protocol_where")   # "how many steps have I done?" at the bench
        if cmd is None and self._woke_at is not None and now - self._woke_at < JUST_WOKE_S:
            # "Hey Puck, set a timer for thirty seconds" in one breath: the puck starts streaming
            # after the wake word, so only "for thirty seconds" arrives. A lone duration then is
            # that timer (and Puck says so, so a wrong guess is heard and undone).
            cmd = commands.parse_lone_duration(text)
        if cmd is None and self._tapped_at is not None and now - self._tapped_at < JUST_WOKE_S and not self._just_asked():
            # The same on the watch, first thing after a tap: "Twenty minutes for the gel", the README's own first
            # example, went to the model there (2026-12-22). Not where the tap answers what Puck just asked ("How long
            # did you boil it?" -- "Five minutes.").
            cmd = commands.parse_lone_duration(text)
        if cmd is None and commands.parse(text) is None:
            # (not only what parsed to nothing here: "look it up" with lookups off is Puck's own, declined by the model)
            cmd = self._to_an_alert(text) or self._skill_for(text) or machines_mod.cannot(text)
        return cmd

    def _that_light(self, text: str) -> commands.Command | None:
        """"Turn off the lights.", "Turn them back on.": those Puck switched last, a machine's or its own. Said right after
        "Turn on the lights on the OT two", it was answered "I haven't switched anything: say flashlight on, or flashlight
        off." (2026-12-23). Where Puck has switched none, it is said to somebody in the room."""
        machine, color, at = self.conversation.light
        ago = time.monotonic() - at
        if ago > LIGHT_FOR_S or (asked := commands.switches_a_light(text)) is None:
            return None
        way, by_name = asked
        if not by_name and (ago > LIGHT_BY_IT_S or not self._next_turn(self._light_turn)):
            return None
        return commands.Command("machine_act", label=machine, text=f"lights_{way}") if machine else \
            commands.Command("flashlight", label="off" if way == "off" else color)

    def _that_again(self, text: str) -> commands.Command | None:
        """"What about now?", right after "How loud's my voice?": that reading once more. The model was asked, and said it
        couldn't see the printer just now (2026-12-22). And "turn it up", right after Puck's volume."""
        asked, at = self.conversation.reading
        if asked is None or time.monotonic() - at > READING_AGAIN_S or not self._next_turn(self._reading_turn):
            return None
        if asked.kind in ("volume", "volume_ask") and (cmd := commands.about_the_volume(text)) is not None:
            return cmd
        return asked if asked.kind in READINGS and commands.and_now(text) else None

    def _switched(self, machine: str, color: str = "") -> None:
        """A light was, just now."""
        self.conversation.light, self._light_turn = (machine, color, time.monotonic()), self._turn_no

    def _skill_for(self, text: str) -> commands.Command | None:
        """A skill that answers this (skills/), tried only once none of Puck's own commands took it: a skill never takes
        "stop", a timer, a note, or anything else Puck's own parser knows."""
        try:
            skill = skills_mod.registry().match(text)
        except Exception:  # noqa: BLE001 -- a skills folder in trouble is never a reason for a turn to fail
            log.exception("couldn't look through the skills")
            return None
        if skill is None:
            return None
        if skill.origin == "routine" and self._just_asked():
            # Puck has just asked something, and this is the answer: "Which one first, the gel or the plates?" --
            # "The plates." ran the plates routine, and the question went unanswered (the second review)
            log.info("a routine's words, said as an answer to Puck's question: left to the model")
            return None
        self._skills_matched[skill.name] = skill
        return commands.Command("skill", label=skill.name, text=text)

    def _just_asked(self) -> bool:
        """Did what Puck last said out loud, a moment ago, end in a question? (Not the conversation's last message: an
        answer prepared while they pause for breath already stands there, and Puck's question was forgotten between the
        first look at their words and the second: "The plates." ran a routine after all. Nor by this connection: the
        watch may have opened a new one to answer. 2026-12-22)"""
        convo = self.conversation
        return time.monotonic() - convo.spoke_at <= ANSWER_WITHIN_S and convo.last_said.rstrip().endswith("?")

    def _skill_of(self, cmd: commands.Command | None):
        if cmd is None or cmd.kind != "skill":
            return None
        if (skill := getattr(self, "_skills_matched", {}).get(cmd.label)) is not None:
            return skill
        try:
            return skills_mod.registry().get(cmd.label)
        except Exception:  # noqa: BLE001
            return None

    def _acts(self, cmd: commands.Command) -> bool:
        """Does carrying this out change something? Then it waits for the sentence to finish first (_settle)."""
        if cmd.then is not None:
            return any(self._acts(c) for c in commands.parts(cmd))
        if cmd.kind == "skill":
            skill = self._skill_of(cmd)
            return skill is not None and skill.does
        return cmd.kind in SIDE_EFFECTS

    async def _skill(self, cmd: commands.Command) -> AsyncIterator[str]:
        """A skill, checked against where Puck is (situation.py) and run with only the doors it declared."""
        skill = self._skill_of(cmd)
        if skill is None:
            yield "I don't have that skill any more."
            return
        here = situation_mod.of(self)
        if why := here.lacks(skill.needs):
            log.info("the %s skill can't run here: %s", skill.name, why)
            yield why
            return
        log.info("skill: %s (%s)", skill.name, skill.origin)
        self._skill_wrote = False
        ask = skills_mod.Ask(skill, cmd.text, here, do=functools.partial(self._for_a_skill, skill),
                             think=functools.partial(self._think_for_a_skill, skill))
        async for line in skills_mod.perform(skill, ask):
            yield line

    async def _for_a_skill(self, skill, cmd: commands.Command) -> list[str]:
        """One of Puck's own commands, had done by a skill (skills.DOABLE): the same code as when it is said. Checked
        again here, on Puck's side of the door, whatever the skill's own Ask said."""
        if not skill.does or cmd.kind not in skills_mod.DOABLE or cmd.then is not None:
            raise skills_mod.Refused(f"{skill.name} may not have Puck do {cmd.kind}")
        from . import ask as ask_mod   # (it imports this module)
        if self.body.kind == "phone" and (cmd.kind in ask_mod.NEEDS_A_BODY or cmd.kind in ask_mod.TIMER_SET):
            return [ask_mod.NEEDS_A_BODY_SAID]   # (a Shortcut has nothing to ring, light or show: as when it is typed)
        log.info("the %s skill has Puck do: %s", skill.name, cmd)
        if cmd.kind in ("note", "note_add_to", "todo_add"):
            self._skill_wrote = True   # their words, on record: no word of this turn words a web search
        return [line async for line in self.run_command(cmd)]

    async def _think_for_a_skill(self, skill, system: str, question: str, most: int) -> str:
        if "brain" not in skill.needs:
            raise skills_mod.Refused(f"{skill.name} didn't say it needs the brain")
        one_off = getattr(self.ctx.brain, "one_off", None)
        if one_off is None:
            raise skills_mod.Refused("this brain can't be asked on a skill's behalf")
        return await one_off(system, question, most=most)

    async def _someone_else(self, cmd: commands.Command | None, utt: np.ndarray) -> bool:
        """True if this was a voice Puck knows isn't the user, and it was told to answer only them.

        Switched off (the default) it still judges, in the background, and writes what it found in
        the log: that is the evidence for whether the gate is worth switching on. Only long, clear
        speech is judged at all -- see voiceprint.py, which explains why.
        """
        print_ = getattr(self.ctx, "voiceprint", None)
        if print_ is None or not print_.known or not print_.available():
            return False
        if cmd is not None and all(c.kind.startswith(ANYONE_MAY) for c in commands.parts(cmd)):
            return False
        if len(utt) / IN_RATE < voiceprint.JUDGE_AT_LEAST_S:
            return False      # most requests: no opinion, and not worth the work of forming one
        if not print_.only_them:
            self._spawn(self._note_whose_voice(utt))   # no waiting: nothing hangs on the answer
            return False
        try:
            verdict = await self.ctx.run_blocking(print_.judge, utt, IN_RATE)
        except Exception:  # noqa: BLE001 -- never a reason to refuse to answer
            log.exception("couldn't tell whose voice that was")
            return False
        if not verdict.stranger:
            return False
        log.info("that wasn't the user (%.2f, and only answering them is on): not answering", verdict.score)
        return True

    async def _note_whose_voice(self, utt: np.ndarray) -> None:
        """Write in the log whose voice a long answer went to, without delaying it."""
        print_ = getattr(self.ctx, "voiceprint", None)
        if print_ is None:
            return
        try:
            verdict = await self.ctx.run_blocking(print_.judge, utt, IN_RATE)
        except Exception:  # noqa: BLE001
            return
        if verdict.stranger:
            log.info("that long answer went to a voice I don't know (%.2f); say only answer me to "
                     "have me keep quiet for those", verdict.score)

    async def _guess_command(self, text: str) -> commands.Command | None:
        """What they probably meant, when no pattern fits (meant.py). A question Puck can answer
        from a reading is answered; anything that changes something is offered and waits for a yes,
        because a mishearing must never buy an action."""
        try:   # a machine's name heard wrong ("Bronzino" for Branzino): a question answered, an act offered
            heard = await self.ctx.run_blocking(machines_mod.sounds_like, text)
        except Exception:  # noqa: BLE001
            log.exception("couldn't match a name to the machines")
            heard = None
        if heard is not None:
            cmd, offer = heard
            log.info("nothing parsed; a machine's name, heard wrong: %s", cmd.kind)
            if cmd.kind in ("machine_status", "machine_can", "machine_resume"):
                # (a question: answered, the machine named first. And a resume asks by its name before it does anything)
                return cmd
            self._meant = (cmd, time.monotonic(), offer)
            return commands.Command("meant_offer", text=offer)
        try:   # off the event loop: it reads the sentence with a small model (~0.1 s)
            got = await self.ctx.run_blocking(meant_mod.guess, text, self._on_watch())
        except Exception:  # noqa: BLE001 -- a guess is never a reason for a turn to fail
            log.exception("couldn't work out what they meant")
            return None
        if got is None:
            return None
        kind, why, score, offer = got
        cmd = commands.Command(kind) if not offer else commands.parse(offer)
        if cmd is None or cmd.kind != kind:   # (pinned by tests: every offer parses to its kind)
            log.warning("what %r is asked for doesn't parse: %r", kind, offer)
            return None
        log.info("nothing parsed; %r %s like %r (%.2f) -> %s", text[:60], why, offer or kind, score, kind)
        if kind in meant_mod.TELLS:
            return cmd
        self._meant = (cmd, time.monotonic(), offer)
        return commands.Command("meant_offer", text=offer)

    def _keep_for_training(self, category: str, audio, label: str, heard: str) -> None:
        """Keep a recording made for some other purpose as training data: everything the puck
        records of this room and this voice is worth having when its wake word is trained."""
        if audio is None or not audio_archive.ENABLED or len(audio) < 0.2 * IN_RATE:
            return
        try:
            path = training.save(category, np.asarray(audio), label=label, heard=heard,
                                 device=self._recorded_on())
            log.info("kept %.1f s as %s training data (%s) -> %s", len(audio) / IN_RATE, category,
                     label, path.name)
        except Exception:
            log.exception("couldn't keep that recording as training data")

    async def _say_room(self, clip, saved):
        """What a minute of the room came to, and what it means for hearing "Hey Puck"."""
        room = roomnoise.measure(clip)
        before = roomnoise.last(DATA_DIR)
        roomnoise.save(room, DATA_DIR)
        log.info("room measured: floor %.1f dBFS, spread %.1f dB (%s), kept as %s",
                 room.floor_db, room.spread_db, room.steadiness, getattr(saved, "name", saved))
        # The voice it has heard this session (them asking for the calibration) against the floor
        # it just measured: enough to say whether they can be heard from where they are standing.
        speech_db = self._mic_loudest if self._mic_loudest > room.floor_db + 3 else None
        for line in roomnoise.say(room, before, speech_db):
            yield line
        note = roomnoise.report(room, before, speech_db, saved if isinstance(saved, Path) else None)
        if roomnoise.write_report(note) is None:
            yield "I couldn't write that down, but the numbers are in my log."

    def _say_noise(self) -> str:
        """How loud the room is, from what the microphones have actually heard this session: the
        quieter fifth of it is the room itself, the loudest is them talking. In dBFS, because
        that is what the number means, with a word for what it is like."""
        heard = sum(self._mic_frames)
        if heard < 25:   # under 1.5 s: not enough to call it a room level
            return "Give me a moment of quiet first, then ask again."
        room = self._room_level()
        if self._on_watch():
            return bodies.say_room(room)
        words = ("very quiet" if room <= -70 else "quiet" if room <= -60 else
                 "a bit noisy" if room <= -50 else "noisy" if room <= -40 else "loud")
        said = f"The room is at minus {abs(room):.0f} dBFS: {words}."
        if self._mic_loudest > room + 6:
            said += f" You came in at minus {abs(self._mic_loudest):.0f}."
            headroom = self._mic_loudest - room
            if headroom < 20:
                said += " That's not much above the room, which is why I mishear you."
        return said

    def _say_speech_level(self) -> str:
        """How loud *they* are, measured from the sentence that asked: it is their voice, and the newest
        there is. The level while they were speaking and how far that is above the room, by the
        microphone check's own measure and its own three verdicts (miccheck.py), so the two can't
        come to disagree. Never Puck's own volume: that is `volume_ask`, and what this question was
        answered with three times on 2026-12-18.

        The room is the silence that ended the question, and nothing else. The session's own figure
        for the room (`_room_level`, the quieter fifth of everything the microphone has heard) is the
        speaker's own voice when little but speech has been heard yet: a question ended by a tap, in
        a silent room, came out "only 6 above the room, coming closer will help" (found in review).
        With no such silence -- a tap, a question cut for length -- nothing is said about the room."""
        utt = self._current_utt
        if utt is None or len(utt) < VOICE_LEVEL_MIN_S * IN_RATE:
            return "I didn't catch enough of that to measure. Ask me again."
        level, _ = miccheck.speech_levels(utt)
        above = None
        if self._tail_s >= ROOM_TAIL_MIN_S and len(utt) > (VOICE_LEVEL_MIN_S + ROOM_TAIL_S) * IN_RATE:
            room = audio_archive.level_dbfs(utt[-int(ROOM_TAIL_S * IN_RATE):])
            if room > NO_ROOM_BELOW_DBFS:   # (a microphone that is switched off between words is not a quiet room)
                above = level - room
        log.info("their voice: %.0f dBFS while speaking%s", level,
                 "" if above is None else f", {above:.0f} dB above the room")
        said = bodies.say_voice(level) if self._on_watch() else f"You came in at minus {abs(level):.0f} dBFS."
        return said if above is None else f"{said} {miccheck.above_the_room(above)}"

    def _remember_training(self) -> None:
        """Training mode is a five-minute job, and a tap or a walk across the room ends the
        session (one tap ended a session at 28 samples, 2026-12-14). Keep where it had got to,
        so the next "Hey Puck" picks it up instead of starting again."""
        if self._training in (None, "menu"):
            return
        self.ctx.training_paused = {"kind": self._training, "place": self._wake_place,
                                    "counts": dict(self._training_counts), "at": time.monotonic(),
                                    "flick": (self._flick_place, dict(self._flick_counts))}
        log.info("training mode (%s) interrupted after %d recordings: it can be picked up again",
                 self._training, sum(self._training_counts.values()))

    def _resume_training(self) -> str:
        """Pick training mode up again after an interruption; "" if there is nothing to pick up."""
        paused = getattr(self.ctx, "training_paused", None)
        if not paused or time.monotonic() - paused["at"] > TRAINING_RESUME_S:
            return ""
        self.ctx.training_paused = None
        self._training = paused["kind"]
        self._training_counts = dict(paused["counts"])
        self._wake_place = paused["place"]
        self._flick_place, self._flick_counts = paused.get("flick", (0, {}))
        self._flick_counts = dict(self._flick_counts)
        done = sum(self._training_counts.values())
        if self._training != "wake_word":
            return f"Back to training. That's {done} so far. Say done when you're finished."
        return (f"Back to it: {done} recordings so far. Say Hey Puck "
                f"{self._wake_places()[min(self._wake_place, len(self._wake_places()) - 1)]}, or say done.")

    def _save_wake_clip(self, heard: str) -> None:
        """Hold what woke Puck, to keep as a training positive once someone speaks. Every real
        "Hey Puck" is a sample of the thing a better wake word has to recognise, recorded through
        the puck's own microphones - the only audio worth training it on. But a false wake looks
        just the same at this point, and saved as a positive it would teach the next model to wake
        on whatever woke this one: so it waits for the first words (see _keep_wake_clip)."""
        self._wake_clip = None
        if not audio_archive.ENABLED or not self._recent:
            return
        clip = np.concatenate(list(self._recent))
        self._recent.clear()
        if len(clip) < 0.3 * IN_RATE:   # too little to be a wake word: the puck sent nothing
            return
        self._wake_clip = (clip, heard)

    def _keep_wake_clip(self, someone_spoke: bool) -> None:
        """Save the held wake clip: a positive if words followed it, otherwise labelled "check"
        (nobody said anything: likely a false wake), which the training data loader sets aside."""
        held, self._wake_clip = self._wake_clip, None
        if held is None:
            return
        clip, heard = held
        label = "said to wake Puck" if someone_spoke else "check"
        note = heard if someone_spoke else f"{heard} (nothing said after it: a false wake?)"

        def save() -> None:
            try:
                path = training.save("wake_word", clip, label=label, heard=note,
                                     device=self._recorded_on())
                log.info("kept what woke Puck (%s): %.1f s, %.1f dBFS -> %s", label,
                         len(clip) / IN_RATE, audio_archive.level_dbfs(clip), path.name)
            except Exception:
                log.exception("couldn't keep the wake-word clip")

        try:   # a file write: off the event loop, which is answering them right now
            asyncio.get_running_loop().run_in_executor(None, save)
        except RuntimeError:
            save()

    async def _body(self, metric: str):
        """"What's my heart rate?" / "how many steps today?": measured on the wrist when that is
        where they ask; from anywhere else, the watch's last reading and how old it is."""
        body_log = getattr(self.ctx, "body_log", None)
        reading = {"heart_rate": "heart_rate", "steps": "steps_today"}[metric]
        if self.body.can(metric):
            status, value = await self.device_tool(
                "self.body.status", {"measure": metric == "heart_rate"},
                wait_s=20.0 if metric == "heart_rate" else 4.0)
            readings = bodies.clean_readings(value) if status == "ok" else {}
            if readings and body_log is not None:
                body_log.record(self.device_id, readings)
            said = bodies.say_reading(metric, readings)
            age = readings.get("heart_rate_age_s", 0)
            if metric == "heart_rate" and said and age > bodies.MEASURED_S:
                # It couldn't measure (loose strap, moving) and sent the last one it had: that was
                # spoken as "Your heart rate is 80", however many hours old it was.
                yield ("I couldn't get a steady reading just now. "
                       + bodies.say_reading(metric, readings, age, where="watch"))
            elif said and readings.get("steps_today_age_s", 0) > bodies.READING_FRESH_S and metric == "steps":
                # Off the wrist since: 40 steps counted at midnight aren't "you've taken 40 today" at noon.
                yield bodies.say_reading(metric, readings, readings["steps_today_age_s"], where="watch")
            elif said:
                yield said
            elif metric == "heart_rate":
                yield "I couldn't get a steady reading. Keep the watch snug and still, and ask again."
            else:
                yield "I couldn't read your steps just now."
            return
        latest = body_log.recent() if body_log is not None else {}
        if reading in latest:
            yield bodies.say_reading(metric, latest, body_log.age(reading), where="watch")
        else:
            what = "heart rate" if metric == "heart_rate" else "steps"
            yield f"I can only read your {what} from your watch. Ask me there."

    async def say_battery_low(self):
        """The warning itself, with what is known about how long is left."""
        status, value = await self.device_tool("self.power.status", {}, wait_s=3.0)
        level = value.get("level") if status == "ok" and isinstance(value, dict) else None
        history = getattr(self.ctx, "battery", None)
        drain = history.drain() if history is not None else None
        if not isinstance(level, int):
            yield "My battery is low. Plug me in when you can."
            return
        said = f"My battery is at {level} percent"
        if drain is not None and drain.percent_per_hour > 0:
            said += f", about {power.say_hours(level / drain.percent_per_hour)} left"
        if level <= 5:
            yield said + ". I'll switch off soon, so plug me in now."
        else:
            yield said + ". Plug me in when you can."

    async def _health(self, cmd: commands.Command):
        """"How's the Wi-Fi?" and "is anything not working?", from what the puck and the server
        can actually read. Puck used to answer both from the model, which could only guess."""
        status, value = await self.device_tool("self.system.health", {}, wait_s=4.0)
        if status == "unknown":
            yield "I can't check myself properly yet. That comes with my next update."
            return
        if status != "ok" or not isinstance(value, dict):
            yield "I couldn't read my own status just now, so I'd rather not guess."
            return
        if cmd.kind == "wifi" and value.get("phone"):
            yield "I'm not using Wi-Fi: I'm talking to you through your phone's connection."
            return
        if cmd.kind == "wifi":
            yield health.say_wifi(value, away=bool(self.via))
            return
        yield health.say_health(value, health.server_checks(self.ctx))

    async def _paper(self, cmd: commands.Command):
        """"Send me the paper on X": find it, fetch a free legal copy if one exists, file it in
        the notebook, and put its link on the screen as a QR code to scan."""
        finder = getattr(self.ctx, "papers", None)
        if finder is None:
            yield "I can't look up papers: my web lookups are off."
            return
        asked, found = self.conversation.other_papers if cmd.label == "another" else (cmd.text.strip(), [])
        if not asked:
            earlier = cmd.label == "another day"   # ("the paper you found yesterday": not what was looked up just now)
            asked = "" if earlier else self._paper_from_conversation()
            if not asked:
                yield "Which paper? Say send me the paper on, and what it's about." + \
                    (" The ones I found before are on your reading list." if earlier else "")
                return
        if not found:
            yield f"Looking for {asked}."
            try:
                found = await finder.find(asked)
            except papers.PaperTrouble as e:
                log.warning("paper search failed: %s", e)
                yield "The paper catalogues didn't answer just now. Try me again in a moment."
                return
        if not found:
            yield f"I couldn't find a paper on {asked}."
            return
        paper = found[0]
        self.conversation.other_papers = asked, found[1:]   # for "another one"
        await finder.fetch(paper)             # only a free, legal copy; None otherwise
        noted = finder.note(paper, asked_for=asked)   # the reading list either way
        shown = bool(paper.link) and await self._show_qr(paper.link, paper.cite())
        # ("Here's the link", said on the watch, which can't show one: "you didn't show me an actual link", 2026-12-22)
        link = "here's the link" if shown else "the link is on your reading list, in the notebook's papers folder" \
            if noted and paper.link else "I have no link I can show you"
        where = []
        if paper.saved is not None:
            where.append("it's in your papers folder")
        elif paper.pdf_url:
            where.append(f"the publisher wouldn't hand the PDF over to me, so {link}")
        else:
            where.append(link)
        if shown:
            where.append("and it's on my screen to scan")
        yield papers.say_found(paper, " ".join(where), more=len(found) - 1,
                               sure=papers.relevance(paper, asked) > papers.SURE)

    def _paper_from_conversation(self) -> str:
        """"Send me that paper", after Puck cited one: what to search for. The titles of pages a
        lookup found are the best handle on what "that" meant."""
        messages = self.conversation.settled()[-6:]
        for question, answer in reversed(list(zip(messages, messages[1:]))):
            found = str(question.get("found") or "")
            if found.startswith(brain_mod.WEB_PAGES):   # (never a page of theirs: its heading isn't to go out)
                if title := lookup_mod.title_behind(found, brain_mod.text_of(answer["content"])):
                    return title
        return ""

    async def _show_qr(self, url: str, title: str) -> bool:
        status, _ = await self.device_tool("self.screen.qr", {"url": url, "title": title[:60],
                                                              "minutes": 5}, wait_s=4.0)
        return status == "ok"

    async def device_tool(self, name: str, arguments: dict, wait_s: float | None = None) -> tuple[str, object]:
        """Call a puck tool and wait: ('ok', value), ('unknown', msg) on firmware without it,
        ('error', msg), or ('none', None) when the puck didn't answer in time."""
        payload = await self.call_device_tool(name, arguments, wait_s=TOOL_WAIT_S if wait_s is None else wait_s)
        if not isinstance(payload, dict):
            return "none", None
        error = payload.get("error")
        if isinstance(error, dict):
            message = str(error.get("message", ""))
            return ("unknown" if message.startswith("Unknown tool") else "error"), message
        result = payload.get("result")
        if not isinstance(result, dict) or result.get("isError"):
            return "error", result
        content = result.get("content")
        text = content[0].get("text") if isinstance(content, list) and content and \
            isinstance(content[0], dict) else None
        try:
            return "ok", json.loads(text) if isinstance(text, str) else text
        except ValueError:
            return "ok", text

    def _archive_device(self) -> str:
        """Which body heard a recording, for the archive: the test puck's synthesised voice is "sim", and
        is never learned from as the user's (voiceprint.py)."""
        if str(getattr(self, "device_id", "")).startswith("sim"):
            return "sim"
        return getattr(getattr(self, "body", None), "kind", "") or "puck"

    def _recorded_on(self) -> str:
        """Which microphone a training recording came from. It decides what a model trained on it
        learns, and the puck's chain and the watch's are nothing alike (training.py)."""
        body = getattr(self, "body", None)
        return getattr(body, "kind", "") or training.WAS_THE_PUCK

    def save_training_sample(self, utt: np.ndarray, heard: str, label: str = "") -> bool:
        """One training-mode recording in the current category. False if too long to be one (or
        the disk is full). One whose words don't fit its category is kept, labeled "check"."""
        kind = self._training
        if kind not in SAMPLE_MAX_S or len(utt) > SAMPLE_MAX_S[kind] * IN_RATE:
            return False
        if kind == "wake_word" and not _WAKE_LIKE.search(heard):
            label = "check"  # "thanks" from across the bench isn't a "Hey Puck"
        elif not label and kind == "not_wake_word" and _HEY_PUCK.search(heard):
            label = "check"  # a real "Hey Puck" isn't a negative
        try:
            training.save(kind, utt, label=label, heard=heard, device=self._recorded_on())
        except (OSError, ValueError) as e:
            log.error("couldn't save a training recording: %s", e)
            return False
        self._training_counts[kind] = self._training_counts.get(kind, 0) + 1
        return True

    def _next_lab_word(self) -> str | None:
        if not self._drill:
            from .speech import lab_words
            self._drill = random.sample(lab_words(), k=len(lab_words()))
        self._prompt = self._drill.pop() if self._drill else None
        return self._prompt

    def save_dictation(self, why: str, cut_off: bool = False) -> str:
        """Write the lab entry being dictated (if any) to the notebook: "saved", "kept" (the
        notebook couldn't be written: it's in UNSAVED_NOTES), "lost" (only in the log), "empty".
        `cut_off`: they were in the middle of it, and may want to go on (dictation.Left)."""
        entry, self._dictation = self._dictation, None
        if entry is None:
            return "empty"
        # (picked up before the old connection had let go of it, after the Wi-Fi went: by now it has)
        after = entry.after or (dictation.left_off() if entry.goes_on else None)
        if not entry.text.strip():
            if after is not None and cut_off:
                replace(after, asked=False).keep()   # cut off twice: it is still the one to go on with
            elif after is not None:
                dictation.done()
            return "empty"
        saved, left, _ = self._write_note(entry.text, why, after)
        if saved == "kept":
            self.ctx.note_untold = True   # (until it is said: _end_entry, _tell_of_unsaved)
        if saved != "lost":
            dictation.draft("")
        self._look_over(left, went_on=after is not None and left is not None and (left.file, left.heading) == (after.file, after.heading),
                        cut_off=cut_off)
        if cut_off and left is not None:
            left.keep()
        else:
            dictation.done()
        remembered = entry.text if len(entry.text) <= REMEMBERED_ENTRY_CHARS else \
            entry.text[:REMEMBERED_ENTRY_CHARS].rstrip() + "... (the rest is in the notebook)"
        self._remember_turn(f"{ENTRY_REMEMBERED} {remembered}",
                            ["It's in your notebook." if saved == "saved" else "I couldn't save it."],
                            dictated=True)
        self._keep_conversation()
        return saved

    def _write_note(self, text: str, why: str, after: dictation.Left | None = None) -> tuple[str, dictation.Left | None, bool]:
        """A note must never be lost: the notebook, else a file beside the server's data, else the log.
        `after`: the entry it goes on from. Also where it went, should it have to go on from there, and whether it
        did go onto that entry rather than into one of its own.

        That last one has to be said here, because nothing outside can tell: an entry of its own is headed by the
        minute it was made, which is the very minute of the entry it was added to whenever the two are said in the
        same one -- the usual case. Puck said "Added to it." for a note that stood apart (2026-12-25)."""
        now = datetime.now()
        write_unsaved()   # (first those that wait: in the order they were made)
        alone = text if after is None else f"(More on {after.heading}.) {text}"
        try:
            if after is not None and notebook.go_on(Path(after.file), after.heading, text, after.text):
                path, heading, went_on = Path(after.file), after.heading, True
            else:
                path, heading, went_on = notebook.add_entry(alone, now), f"{now:%H:%M}", False
            log.info("lab entry saved (%s) -> %s", why, path)
            return "saved", dictation.Left(text, time.time(), str(path), heading), went_on
        except (OSError, ValueError) as e:
            log.error("couldn't write the lab notebook (%s): %s", why, e)
        return ("kept" if keep_note(alone, now) else "lost"), None, False

    def _quick_note(self, text: str) -> str:
        """Noted in one breath: written down, and its amounts looked at if they can be held against each other."""
        saved, left, _ = self._write_note(text, "note")
        if entries.entrycheck.has_sums(text):
            self._look_over(left, quick=True)
        return saved

    # ---- the bench's own registers (cultures.py, recipes.py) ---------------------------------

    def _their_day(self) -> date:
        """Today where they are, which is what "19 days ago" is counted from."""
        return self._their_now().date()

    async def _about_a_culture(self, cmd) -> AsyncIterator[str]:
        """One culture they asked after. Where the words fit more than one, Puck names them and asks rather than
        picking: a note read back off the wrong plate would be a lie about an experiment."""
        known = await asyncio.to_thread(cultures.all)
        fits = cultures.find(cmd.text, known, self._their_day())
        if not fits:
            yield f"I don't have {cmd.text} in your cultures."
        elif len(fits) > 1:
            # The choices are held open, or the question cannot be answered: "the one from the 6th" and "the second
            # one" went to the model, which has no register, and Puck had asked something it could not hear the
            # answer to (2026-12-25). commands.Which is what protocol_about uses for the same thing.
            self._ask_which({c.name: replace(cmd, text=c.name) for c in fits[:cultures.MOST_ALOUD]},
                            [c.name for c in fits[:cultures.MOST_ALOUD]])
            yield cultures.which_one(fits)
        elif cmd.kind == "culture_moved":
            c, today = fits[0], self._their_day()
            days = c.days_since(today)
            if days is None:
                yield f"I don't have a day for when {c.name} was last moved on."
            else:
                on = f", onto {c.medium}" if c.medium else ""
                yield f"{c.name[0].upper() + c.name[1:]} was moved on {cultures.how_long(days)}{on}."
        else:
            yield cultures.aloud(fits[0], self._their_day())

    def _the_cultures(self) -> list[str]:
        known = cultures.all()
        if not known:
            return ["I don't have any cultures written down yet. They come from your lab entries: say start a lab "
                    "entry and tell me what you moved on."]
        today = self._their_day()
        dated = cultures.due(today, known)                       # the longest-sitting first, and only those with a day
        undated = [c for c in known if c.days_since(today) is None]
        said = dated[:cultures.MOST_ALOUD]
        lines = ["You have one in culture." if len(known) == 1 else f"You have {len(known)} in culture."]
        lines += [f"{cultures.capital(c.name)}, moved on {cultures.how_long(c.days_since(today))}." for c in said]
        left = len(dated) - len(said)
        if left:
            lines.append(f"And {left} more with a day I haven't read out.")
        if undated:
            names = [c.name for c in undated[:cultures.MOST_ALOUD]]
            more = f", and {len(undated) - len(names)} more" if len(undated) > len(names) else ""
            lines.append(f"{len(undated)} without a day: " + ", ".join(names) + more + ".")
        return lines

    def _cultures_due(self) -> list[str]:
        """What has sat longest since it was moved on. Puck never calls anything overdue: only they know the interval
        for a line, so it says how long it has been and lets them say."""
        today = self._their_day()
        known = cultures.all()
        waiting = cultures.due(today, known)
        if not known:
            return ["I don't have any cultures written down yet. They come from your lab entries: say start a lab "
                    "entry and tell me what you moved on."]
        if not waiting:
            return ["I don't have a day for any of your cultures, so I can't say what has been sitting longest."]
        longest = [c for c in waiting if (c.days_since(today) or 0) >= cultures.LONG_ENOUGH_AGO]
        if not longest:
            c = waiting[0]
            return [f"Nothing has been sitting long. The oldest is {c.name}, moved on {cultures.how_long(c.days_since(today))}."]
        said = longest[:cultures.MOST_ALOUD]
        lines = ["One has been sitting three weeks or more." if len(longest) == 1 else
                 f"{len(longest)} have been sitting three weeks or more."]
        lines += [f"{cultures.capital(c.name)}, moved on {cultures.how_long(c.days_since(today))}." for c in said]
        if len(longest) > len(said):
            lines.append(f"And {len(longest) - len(said)} more.")
        return lines

    def _a_recipe(self, asked: str) -> tuple[list[str], dict]:
        """What to say, and the choices to hold open where more than one medium fits (`_ask_which`)."""
        fits = recipes.find(asked)
        if not fits:
            return [f"I don't have a recipe written down for {asked}."], {}
        if len(fits) > 1:
            names = [r.name for r in fits[:recipes.MOST_ALOUD]]
            more = f", and {len(fits) - len(names)} more" if len(fits) > len(names) else ""
            return ([f"I have {len(fits)}: " + ", ".join(names) + more + ". Which one?"],
                    {name: commands.Command("recipe_ask", text=name) for name in names})
        return [recipes.aloud(fits[0])], {}

    def _the_recipes(self) -> list[str]:
        known = recipes.all()
        if not known:
            return ["I haven't written down any media yet. They come from your lab entries, as you make them up."]
        names = [r.name for r in known[:recipes.MOST_ALOUD]]
        more = f", and {len(known) - len(names)} more" if len(known) > len(names) else ""
        return [f"I have {len(known)} written down: " + ", ".join(names) + more + "."]

    def _add_to_note(self, text: str) -> tuple[str, bool]:
        """More for the note that was saved last: onto the end of it, where it is still the last of its day and
        nothing has been written under it; else a note of its own saying which it belongs to (notebook.go_on, which
        _write_note falls back from). What they say is never lost either way -- that is the whole of the rule here.

        Back: how it was saved ("none" where there is no note of today to add to), and whether it did go onto it."""
        left = self._entry_to_go_on_with()
        if left is None:
            return "none", False
        was_left_off = dictation.left_off() is not None
        saved, now, went_on = self._write_note(text, "added to a note", after=left)
        if saved != "lost":
            # Gone onto the entry, all of it is held together again; on its own, only what was just said.
            self._look_over(now, went_on=went_on, quick=not went_on)
        if was_left_off and now is not None:
            # An entry that was cut off is where they left off no longer: what they have just added is. The old words
            # were the anchor notebook.go_on checks, so a second thing added landed in a note of its own, and "go on
            # with the lab note" read back a paragraph that was no longer the last (2026-12-25).
            now.keep()
        return saved, went_on

    def _entry_was_last(self) -> bool:
        """Nothing else has been talked about since: "go on" is then the entry's, not the last long answer's."""
        last = next((m["content"] for m in reversed(self.conversation.settled()) if m.get("role") == "user"), "")
        return isinstance(last, str) and last.startswith(ENTRY_REMEMBERED)

    def _entry_to_go_on_with(self) -> dictation.Left | None:
        """The one that was cut off, or else today's last."""
        if (left := dictation.left_off()) is not None:
            return left
        last = notebook.last_entry()
        now = datetime.now()
        if last is None or not last[0].startswith(f"{now:%Y-%m-%d} "):
            return None
        return dictation.Left(last[1], time.time(), str(notebook.day_file(now)), last[0].split(" ", 1)[1])

    async def _timer_named(self, name: str) -> bool | None:
        """Whether the puck has a timer called `name` (None: couldn't tell)."""
        status, value = await self.device_tool("self.timer.list", {})
        if status != "ok" or not isinstance(value, dict):
            return None
        return any(str(t.get("label") or "").strip().lower() == name.lower() for t in commands._timers(value))

    # ---- the hearing check: measuring what a miss never shows --------------------------------

    async def _hearing_start(self) -> AsyncIterator[str]:
        """Hold the puck's wake-word threshold down for a few minutes, so that the "Hey Puck"s
        which would have been missed are heard and scored. Nothing is answered while it runs: the
        puck does not wake, because a conversation stops the recognizer and the next attempt a
        second later would never be scored."""
        if self.via:  # from away: the puck's log goes over UDP on the LAN and never reaches here
            yield ("I can only check my hearing at home. The scores come from my own log, and that "
                   "only reaches the server over the local network.")
            return
        running = getattr(self.ctx, "wake_check", None)
        if running is not None and not running.finished:
            yield (f"One's already running: {running.counted} so far. "
                   f"Keep saying Hey Puck, or say stop the hearing check.")
            return

        check = wakecheck.Check(device=self.device_id, want=wakecheck.DEFAULT_ATTEMPTS,
                                floor_pct=wakecheck.DEFAULT_FLOOR_PCT, seconds=300)
        status, value = await self.device_tool(
            "self.wakeword.check", {"floor_pct": check.floor_pct, "seconds": check.seconds,
                                    "attempts": check.want})
        if status == "unknown":
            yield "I can't check my hearing yet. That comes with my next update."
            return
        if status != "ok":
            # The puck may well have started anyway and simply answered late, and a check
            # suppresses waking: left alone it would ignore them for five minutes having just
            # been told nothing started. Tell it to stop, then say so.
            await self.device_tool("self.wakeword.check",
                                   {"floor_pct": 0, "seconds": 0, "attempts": 0})
            yield "Sorry, I couldn't start the hearing check."
            return
        # The puck says which threshold it is replacing. Taking its word rather than assuming
        # matters: the build's own default is 20, the server used to guess 15, and a verdict
        # measured against the wrong number can call a missed attempt a caught one.
        if isinstance(value, dict) and isinstance(value.get("normal_pct"), int) \
                and 1 <= value["normal_pct"] <= 100:
            check.normal_pct = value["normal_pct"]
        elif getattr(self.ctx, "wake_threshold_pct", 0):
            check.normal_pct = int(self.ctx.wake_threshold_pct)
        else:
            log.warning("the puck didn't say its wake-word threshold: assuming %d%%",
                        check.normal_pct)
        self.ctx.wake_check = check
        log.info("hearing check started: floor %d%%, normal %d%%, %d attempts wanted",
                 check.floor_pct, check.normal_pct, check.want)
        yield (f"Right. For the next few minutes I'll hear almost anything, so I won't answer at "
               f"all. Say Hey Puck {check.want} times, from where you actually stand, with the "
               f"hood on if that's how you work.")
        yield "Wake me when you're done and I'll tell you what I heard."
        self._end_after_reply = True  # the recognizer only runs while no conversation is open

    async def _hearing_finish(self, check: "wakecheck.Check") -> list[str]:
        """Put the threshold back, keep the numbers, and say what they mean."""
        self.ctx.wake_check = None
        check.stopped = True
        if check.device == self.device_id:
            await self.device_tool("self.wakeword.check",
                                   {"floor_pct": 0, "seconds": 0, "attempts": 0})
        else:  # another puck's check: this websocket does not reach it, and its own deadline will
            log.warning("hearing check belonged to %s, not %s: leaving its deadline to end it",
                        check.device, self.device_id)
        check.save()
        written = check.write_report()
        log.info("hearing check over: %s (report: %s)", check.summary(), written)
        lines = check.spoken()
        if check.offer_pct():
            self._hearing_offer = time.monotonic()
        return lines

    # ---- protocols: one step at a time, hands free ------------------------------------------

    @property
    def _runs(self) -> "protocols.Runs | None":
        """Where open protocols are kept. None in a harness whose context has no store."""
        return getattr(self.ctx, "protocols", None)

    def _open_protocol(self) -> tuple[protocols.Protocol | None, protocols.Run | None]:
        """What's open on this puck and where it is, or (None, None).

        The files are edited by hand and re-imported, so the protocol can change under a run.
        Two things follow. The step is held inside the protocol as it is NOW: an out-of-range step
        made every command raise, including the "stop the protocol" that would have got you out of
        it, and it was on disk, so it survived a restart. And a file that is merely mid-save (an
        editor truncating before writing) must not be taken for a file that has gone: the run is
        kept, and only a protocol whose file really is absent is closed."""
        store = self._runs
        run = store.open(self.device_id) if store is not None else None
        if run is None or store is None:
            return None, None
        for protocol in protocols.all_protocols():
            if protocol.slug == run.slug:
                self._steps_edited = store.follow(self.device_id, run, protocol)
                return protocol, run
        if (protocols.PROTOCOLS_DIR / f"{run.slug}.md").exists():
            log.warning("the open protocol %r is on disk but unreadable: keeping the run", run.slug)
            return None, run   # being written to, most likely: say so, don't forget where they are
        log.info("the open protocol %r is no longer on disk: closing it", run.slug)
        store.close(self.device_id)
        return None, None

    async def _show_step(self, protocol: protocols.Protocol | None = None,
                         run: protocols.Run | None = None) -> None:
        """The step on the puck's own screen, so it is there after Puck stops talking. Older
        firmware has no such tool, and the protocol works by voice alone without it."""
        if protocol is None or run is None:
            arguments = {"step": 0, "of": 0, "title": "", "text": ""}
        else:
            arguments = {"step": run.step, "of": len(protocol), "title": protocol.title[:48],
                         "text": protocols.screen_text(protocol.steps[run.step - 1].cue)}
            if self._on_watch():
                # All of it, once: the wrist turns the pages itself (a flick), connected or not.
                arguments["slug"] = protocol.slug
                steps = [{"cue": step.cue, "seconds": step.seconds} for step in protocol.steps]
                if self._steps_sent != (protocol.slug, steps):
                    arguments["steps"] = steps
                    self._steps_sent = (protocol.slug, steps)
        try:
            await self.call_device_tool("self.screen.protocol", arguments)
        except Exception as e:  # a closing connection, or firmware without it
            log.debug("couldn't show the step: %s", e)

    async def _protocol_from_watch(self, msg: dict) -> None:
        """A step turned on the wrist, perhaps a while ago and out of reach: it counts unless the
        protocol was moved here since. Answered with where it is now, which the watch then shows."""
        slug, step, ago, timer_at = (msg.get(k) for k in ("slug", "step", "ago_s", "timer_at"))
        if not isinstance(slug, str) or not slug or any(
                not isinstance(n, int) or isinstance(n, bool) or n < 0 for n in (step, ago, timer_at)):
            return
        store = self._runs
        was = store.open(self.device_id) if store is not None else None   # (the wrist counts in the steps it was sent)
        protocol, run = self._open_protocol()
        if store is None or (run is not None and protocol is None):
            return   # its file is being saved: the watch tells it again next time
        if run is None or protocol is None:
            await self.send_json({"type": "protocol", "slug": "", "was": slug, "step": 0})
            return
        if run.slug != slug:
            await self._show_step(protocol, run)
            return
        since = protocols.seconds_since(run.touched)
        there = len(was.marks) or len(protocol)
        if ago <= since + 2 and 1 <= step <= there:
            log.info("protocol %r: step %d -> %d, on the wrist %d s ago", slug, was.step, step, ago)
            run.step, known = protocols.now_at(was.marks, protocol.marks, step)
            run.lost = not known
            if 1 <= timer_at <= there:
                run.timer_at = protocols.now_at(was.marks, protocol.marks, timer_at)[0]
            store.put(self.device_id, run)
            self._protocol_offer = None
            self._protocol_turn = True   # "more" now means this step
        else:
            log.info("protocol %r: stays at step %d, moved here after the wrist's %s", slug, run.step, step)
        if self._steps_edited:
            await self._show_step(protocol, run)   # with the steps as they are now
            return
        await self.send_json({"type": "protocol", "slug": slug, "was": step, "step": run.step})

    async def _protocol_on_connecting(self, body) -> None:
        """The watch says which protocol it shows: the open one again if that isn't it."""
        if not self._on_watch() or not isinstance(body, dict) or "protocol" not in body:
            return
        has, step = body.get("protocol") or "", body.get("protocol_step") or 0
        kept = self._runs.open(self.device_id) if self._runs is not None else None
        if kept is not None and kept.slug == has and not step:
            return   # it was moved on the wrist: that is on its way, counted in the steps it has (_protocol_from_watch)
        protocol, run = self._open_protocol()
        if run is not None and protocol is None:
            return
        if has != (run.slug if run else "") or (run is not None and (step and step != run.step or self._steps_edited)):
            await self._show_step(protocol, run)

    async def _sensor(self, what: str) -> AsyncIterator[str]:
        """One reading the watch takes when asked, and lets go of again (bodies.ASKED_FOR). Unlike an
        instrument, nothing stays on the screen: they asked a question, not for a gauge."""
        body = getattr(self, "body", bodies.Body())
        metric, say = bodies.READING_OF.get(what), bodies.SAY_READING.get(what)
        if metric is None or say is None:
            # Not one of ours. Nothing can produce this today (the parser only names the readings that
            # exist), but a KeyError here would take the whole turn down for a typo in a table.
            log.error("asked for a reading there is no such thing as: %r", what)
            yield "I don't have a sensor for that."
            return
        if body.kind != "watch":
            yield "Ask me that on your watch: it has the sensors for it."
            return
        if not body.can(what):
            yield f"Your watch didn't tell me it has {bodies.SENSOR_NAMES.get(what, what)}."
            return
        status, value = await self.device_tool("self.sensor.read", {"what": what}, wait_s=4.0)
        reading = value.get(metric) if isinstance(value, dict) else None
        if status == "unknown":
            yield "That comes with my next update."
        elif status != "ok" or not isinstance(reading, (int, float, bool)):
            # Said rather than a number nobody measured: a sensor that didn't answer is not a zero.
            yield f"I couldn't get a reading for {bodies.SENSOR_NAMES.get(what, what)} just now."
        else:
            kept = bodies.clean_readings({metric: reading})
            if metric not in kept:
                log.warning("the watch reported %s = %r, which is out of range: not said", what, reading)
                yield f"That reading for {bodies.SENSOR_NAMES.get(what, what)} didn't look right, so I won't give it."
            else:
                yield say(kept[metric])

    async def _instrument(self, what: str) -> AsyncIterator[str]:
        """The watch's sensors on its screen, live: a speed can't be told in advance, the light can."""
        if not self._on_watch():
            yield "Ask me that on your watch: it has the sensors for it."
            return
        status, value = await self.device_tool("self.instrument.open", {"kind": what}, wait_s=4.0)
        if status != "ok":
            yield "That comes with my next update." if status == "unknown" else "Sorry, I couldn't start that sensor."
        elif what == "shaker":
            yield "Strap me to the platform. In ten seconds the speed is on my screen, and it stays when you pick me up."
        elif what == "stir":
            yield "Hold me a hand's width from the plate. In ten seconds the speed is on my screen, up to 1,400 rpm."
        elif isinstance(value, dict) and isinstance(value.get("lux"), int):
            yield bodies.say_light(value["lux"])
        else:
            yield "It's on my screen."

    async def _step_timer(self, protocol: protocols.Protocol, run: protocols.Run) -> dict | None:
        """The timer that was started at this step, as the device has it now; {} when there is none any more, None when
        it doesn't say. That one was started says nothing about now: cancelled, or rung and turned off (on the wrist,
        perhaps, with nobody told), "start the timer" was still answered "already running" (2026-12-22)."""
        if run.timer_at != run.step:
            return {}
        status, value = await self.device_tool("self.timer.list", {})
        if status != "ok" or not isinstance(value, dict):
            return None
        name = protocols.timer_name(protocol.title, run.step, commands.MAX_LABEL_CHARS).lower()
        return next((t for t in commands._timers(value) if str(t.get("label") or "").strip().lower() == name), {})

    async def _step_said(self, protocol: protocols.Protocol, run: protocols.Run,
                         full: bool = False) -> AsyncIterator[str]:
        """A step out loud: its number, its cue, and the offer of its timer. The number comes
        first so you know where you are without looking."""
        step = protocol.steps[run.step - 1]
        await self._show_step(protocol, run)
        head = "Last step." if run.step == len(protocol) and len(protocol) > 1 else f"Step {run.step}."
        yield f"{head} {_ends(step.cue)}"
        if full and step.has_more:
            yield step.text
        if step.seconds and await self._step_timer(protocol, run) == {}:
            self._protocol_offer = time.monotonic()
            self._protocol_offer_turn = self._turn_no
            # Said this way round, not "the N timer": duration_label renders anything that isn't
            # whole minutes or hours as seconds, so a 5 min 10 s step was offered as "the 310
            # second timer" and then set as "5 minutes 10 seconds" -- two numbers, one clock.
            yield f"Say start when you want the timer: {commands.say_duration(step.seconds)}."

    async def _protocol_start(self, name: str) -> AsyncIterator[str]:
        one, several = protocols.find(name)
        if several:
            self._ask_which({p.title: commands.Command("protocol_start", label=p.title) for p in several},
                            [p.title for p in several[:4]])
            names = ", ".join(p.title for p in several[:4])
            more = f", and {len(several) - 4} more" if len(several) > 4 else ""
            yield f"I have {len(several)} of those: {names}{more}. Which one?"
            return
        if one is None and (re.match(r"(?:how|what|why|when)\b", name) or commands.EXPLAINED.search(self._utterance)):   # "walk me through how to pour a gel"
            async for line in self.guarded_reply(self._utterance):
                yield line
            return
        if one is None:
            n = len(protocols.all_protocols())
            yield (f"I don't have a protocol for {name}." if n else
                   "There are no protocols on here yet.") + (" Ask what protocols you have." if n else "")
            return
        self._protocol_suggested = None
        store = self._runs
        if store is None:
            yield "I can't open protocols right now."
            return
        # Dipping into a second protocol mid-run is the ordinary bench case, and start() used to
        # overwrite the open run without bookmarking it, so the first protocol's place was lost.
        was, run = self._open_protocol()
        if was is not None and was.slug != one.slug:
            left = store.close(self.device_id)
            if left is not None:
                yield f"Leaving {was.title} at step {left.step}; I'll remember it."
        # Open already, it stays where it is: asked for by its name at step 4, it went back to where it was stopped
        # some other day, or to step 1 (2026-12-22). Not on its last step: few say "next" after that one.
        same = was is not None and was.slug == one.slug
        over = same and run.step == len(one) > 1
        if over:
            store.close(self.device_id, bookmark=False)
        if same and not over:
            place = "" if run.step == 1 else \
                f"You left it on step {run.step}, {protocols.said_when(run.touched)}" if run.stale else \
                f"You're at step {run.step} already"
            known, run.lost = not run.lost, False
            store.put(self.device_id, run)
        else:
            resume, known = store.last_step(self.device_id, one.slug), True
            if resume:   # (a number in the file as it was then)
                resume, known = protocols.now_at(store.last_marks(self.device_id, one.slug), one.marks, resume)
            run = store.start(self.device_id, one.slug, resume or 1, one.marks)
            place = f"You stopped at step {resume} last time" if resume > 1 else ""
        self._protocol_offer = None
        yield f"{one.title}: {len(one)} steps."
        for warning in one.warnings:   # safety first, and never as a quip
            yield _ends(warning)
        if not known:
            yield ("It was edited since, and the step you were on isn't there as it was. I'll go on with what is "
                   "there now.")
        elif place:
            yield f"{place}, so I'll pick up there. Say step one to start over."
        elif over:
            yield "You were on its last step, so this is from the start."
        async for line in self._step_said(one, run):
            yield line

    async def _protocol_command(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Everything said while a protocol is open: moving, repeating, its timer, stopping."""
        protocol, run = self._open_protocol()
        store = self._runs
        if run is not None and protocol is None and store is not None:
            # Its file is there but would not parse: being saved, most likely. Stopping has to
            # work even then, because otherwise there is no way out of it by voice.
            if cmd.kind == "protocol_stop":
                store.close(self.device_id)
                self._protocol_offer = None
                await self._show_step()
                yield f"Stopped it at step {run.step}. I'll remember where you were."
            else:
                yield (f"I can't read that protocol's file just now, so I'll hold you at step "
                       f"{run.step}. Try again in a moment.")
            return
        if protocol is None or run is None or store is None:
            yield "No protocol is open. Say run, and the name of one, to start it."
            return
        step = protocol.steps[run.step - 1]
        if self._steps_edited and cmd.kind != "protocol_stop":
            await self._show_step(protocol, run)   # (the wrist has the steps as they were)
        if run.lost and cmd.kind not in ("protocol_stop", "protocol_goto", "protocol_materials"):
            # What is there now is said first, whatever they asked for: "next" would pass over it.
            run.lost = False
            store.put(self.device_id, run)
            yield f"{protocol.title} was edited since, and the step you were on isn't there as it was."
            if cmd.kind not in ("protocol_where", "protocol_repeat"):
                self._protocol_offer = None
                async for line in self._step_said(protocol, run):
                    yield line
                if cmd.kind == "protocol_next":
                    yield "Say next again to move on."
                return

        if cmd.kind == "protocol_stop":
            store.close(self.device_id)
            self._protocol_offer = None
            await self._show_step()
            yield f"Stopped {protocol.title} at step {run.step}. I'll remember where you were."
        elif cmd.kind == "protocol_where":
            left = len(protocol) - run.step
            tail = "That's the last one." if left == 0 else \
                   f"One more after this." if left == 1 else f"{left} to go."
            yield f"Step {run.step} of {len(protocol)}, {protocol.title}. {_ends(step.cue)} {tail}"
        elif cmd.kind == "protocol_materials":
            if not protocol.materials and not protocol.equipment:
                yield f"{protocol.title} doesn't list any materials."
            else:
                for heading, items in (("needs", protocol.materials), ("uses", protocol.equipment)):
                    if items:
                        yield f"It {heading}: " + _ends("; ".join(items))
        elif cmd.kind == "protocol_more":
            yield step.text if step.has_more else "That's all this step says."
        elif cmd.kind == "protocol_repeat":
            async for line in self._step_said(protocol, run):
                yield line
        elif cmd.kind == "protocol_timer":
            timer = await self._step_timer(protocol, run) if step.seconds else {}
            if not step.seconds:
                yield "This step has no timer. Say set a timer for, and how long."
            elif timer is None:   # (never a second one unasked, nor "it's running" when it may not be)
                yield ("I can't see whether that timer is already running. For another one, say set a timer for "
                       f"{commands.say_duration(step.seconds)}.")
            elif timer.get("ringing"):
                yield commands.say_ringing([timer])
            elif timer:
                yield "That timer is already running. Say how long is left to hear it."
            else:
                # The label names the protocol too, so step 2 of one is not step 2 of another when
                # it rings or when you cancel it.
                label = protocols.timer_name(protocol.title, run.step, commands.MAX_LABEL_CHARS)
                before = self._last_timer
                async for line in self._set_timer(step.seconds, label):
                    yield line
                if self._last_timer is not before:   # _set_timer only records one it really set
                    run.timer_at = run.step
                    store.put(self.device_id, run)
                    self._protocol_offer = None
        else:
            # Moving. A protocol left alone for hours answers the first "next" with where it is:
            # coming back the next day and silently skipping a step is the one bad outcome here.
            was_stale, ago = run.stale, protocols.said_when(run.touched)
            if cmd.kind == "protocol_next" and was_stale:
                store.put(self.device_id, run)
                yield f"You left {protocol.title} on step {run.step} of {len(protocol)}, {ago}."
                async for line in self._step_said(protocol, run):
                    yield line
                yield "Say next again to move on."
                return
            if cmd.kind == "protocol_next":
                if run.step >= len(protocol):
                    store.close(self.device_id, bookmark=False)  # finished, not stopped part-way
                    self._protocol_offer = None
                    await self._show_step()
                    yield f"That was the last step. {protocol.title}, done."
                    return
                run.step += 1
            elif cmd.kind == "protocol_back":
                if run.step <= 1:
                    yield "You're on the first step."
                    return
                run.step -= 1
            else:  # protocol_goto
                wanted = int(cmd.level)
                if not 1 <= wanted <= len(protocol):
                    yield f"{protocol.title} has {len(protocol)} steps."
                    return
                run.step = wanted
            self._protocol_offer, run.lost = None, False
            store.put(self.device_id, run)
            async for line in self._step_said(protocol, run):
                yield line

    async def _set_timer(self, seconds: int, label: str, unit: int = 0) -> AsyncIterator[str]:
        # An unnamed timer is named by its length ("5 minute") so two can be told apart by voice.
        name = label or commands.duration_label(seconds)
        status, value = await self.device_tool("self.timer.set", {"seconds": seconds, "label": name})
        if status == "none" and await self._timer_named(name):
            status = "ok"  # the answer was late, but the timer is there: never set it twice
        log.info("timer set %d s %r -> %s %s", seconds, name, status, value)
        if status == "ok":
            self._last_timer = (name, label, seconds, time.monotonic())
            self._last_timer_id = value.get("id") if self._on_watch() and isinstance(value, dict) else None
            self._last_timer_turn = self._turn_no
            self._timer_unit = commands.unit_said(self._utterance) or unit or (1 if seconds % 60 else 60)
            yield f"Timer set for {commands.say_duration(seconds)}" + (f": {label}." if label else ".")
        elif status == "unknown":
            yield "I can't set timers yet. They come with my next update."
        else:  # never pretend: a timer they rely on must really exist
            yield "Sorry, I couldn't set that timer. Please use another timer for now."

    def _that_timer(self, label: str) -> dict:
        """What to cancel for "cancel that" and "no, make it ten": the timer just set, by the id its set was answered with.
        Two of one length have one name, and by that the watch took the first: minutes along, it went, and the one just set
        ran on (2026-12-22). The name goes along, for a device that knows its timers by nothing else."""
        which = {"label": label, "all": False}
        return which if self._last_timer_id is None else {**which, "id": self._last_timer_id}

    async def run_command(self, cmd: commands.Command) -> AsyncIterator[str]:
        """A command, and what was asked for in the same breath behind it, in the order it was said."""
        every, last, lines = commands.parts(cmd), "", []
        line, done = self._written_before(self._utterance)
        if any(c.kind in done for c in every):
            yield line
            every = [c for c in every if c.kind not in done]   # (the rest is done now)
        if [c.kind for c in every[:2]] == ["stop", "timer_cancel"]:
            every[:2] = every[1::-1]   # ("Stop. Cancel the gel timer": it may be the one that rings)
        for n, one in enumerate(every):
            self._to_do, self._begun = every[n:], True
            if one.kind == "stop" and len(every) > 1:   # ("Stop. Set a timer ...": what rings, and they aren't leaving)
                if (stopped := await self._stop_ringing()) is not None:
                    yield stopped
                continue
            if one.kind in commands.POINTS and lines:   # ("What time is it? Make a note of that.")
                one = commands.Command(commands.POINTS[one.kind], text=" ".join(lines))
            else:
                lines = []
            async for line in self._run_one(one):
                self._to_do, self._begun = every[n + 1:], False   # (it says so once it is done)
                if not (line == last == "Noted."):   # (two notes: said once)
                    yield line
                last = str(line)
                if one.kind not in (*commands.POINTS, *commands.POINTS.values()):
                    lines.append(last)
        self._to_do, self._begun = [], False
        if line := self._and_about_the_entry({c.kind for c in every}):
            yield line

    async def _run_one(self, cmd: commands.Command) -> AsyncIterator[str]:
        if cmd.kind in READINGS or cmd.kind == "volume":
            self.conversation.reading, self._reading_turn = (cmd, time.monotonic()), self._turn_no
        body = getattr(self, "body", None)
        if body is not None and body.kind != "puck" and cmd.kind == "health":
            yield health.say_server_health(health.server_checks(self.ctx))   # it can't report on itself
            return
        if cmd.kind == "hearing_start" and cmd.text == "me" and body is not None and body.kind == "watch":
            # "How well do you hear me?", "Can you hear me okay?": on the bench puck, the check of its
            # wake word. The watch has none to check and a voice to measure -- the one that asked.
            yield self._say_speech_level()
            return
        if body is not None and body.kind != "puck" and \
                (why := next((w for p, w in PUCK_ONLY.items() if cmd.kind.startswith(p)), "")):
            yield why
            return
        if cmd.kind == "skill":
            async for line in self._skill(cmd):
                yield line
            return
        if cmd.kind.startswith("voiceprint_"):
            print_ = getattr(self.ctx, "voiceprint", None)
            if print_ is None:
                yield "I can't tell voices apart right now."
            elif cmd.kind == "voiceprint_ask":
                yield print_.describe()
            elif cmd.kind == "voiceprint_only":
                yield print_.switch(cmd.label == "on")
            elif cmd.kind == "voiceprint_guest":
                if not print_.available():
                    yield "I can't tell voices apart: that part isn't installed."
                elif not print_.known:
                    yield ("I don't know your voice yet, so there's nothing to test theirs against. Say "
                           "learn my voice first.")
                else:
                    self._guest = voiceprint.GuestCheck(self._recorded_on())
                    yield ("Let's see if I can tell someone else from you. Hold me near them. I'll say a "
                           f"sentence and show it on my screen, and they say it back in one go. "
                           f"{self._guest.asked} of them; say done to stop early.")
                    yield "Here's the first."
                    yield self._guest.line   # the last line stays on the screen to read out
            elif cmd.kind == "voiceprint_guest_end" and cmd.label == "stop" and self._guest is not None \
                    and (stopped := await self._stop_ringing()) is not None:
                # "Stop" with a timer going off: the timer was what they meant (it went on ringing through a
                # four-sentence verdict, the audit found). The check goes on.
                self._end_after_reply = False
                yield stopped
                if self._guest is not None:
                    yield "Back to the voice check."
                    yield self._guest.line
            elif cmd.kind in ("voiceprint_guest_end", "voiceprint_guest_sample"):
                # "done" during the check, or (never, in practice) a sentence that got here another way
                check, self._guest = self._guest, None
                if check is None or not check.clips:
                    yield "Stopped. They didn't say any of the sentences, so there's nothing to compare."
                else:
                    yield "Comparing their voice with yours."
                    yield await self.ctx.run_blocking(voiceprint.finish_check, check, print_)
            else:
                yield "Let me listen back to what I've recorded of you."
                _, said = await asyncio.to_thread(print_.learn)   # (seconds of work: hearing goes on meanwhile)
                yield said
        elif cmd.kind == "print_lapsed":
            yield machines_mod.said_yes_before(cmd.text.rpartition("@")[0]) or (RUN_LAPSED if cmd.label == "machine_run_go" else PRINT_LAPSED)
        elif cmd.kind == "meant_offer":
            yield f"Did you mean: {cmd.text}? Say yes, and I will."
        elif cmd.kind in NOT_ITS_YES.values():
            yield self._to_an_answer(cmd)
        elif cmd.kind == "note_that" and (that := self._that()) is not None:
            wrote = self._quick_note(" ".join(filter(None, that[:2])))
            yield NOTE_WRITTEN[wrote] if wrote != "saved" else _kept_as("Noted", *that[:2])
        elif cmd.kind == "note":
            yield NOTE_WRITTEN[self._quick_note(cmd.text)]
        elif cmd.kind == "calibrate_room":
            self._noise, self._calibrating = [], True   # starts once this is said
            yield ("Measuring the room. Stay quiet for a minute, and leave whatever's running "
                   "running. I'll tell you what it means for hearing you.")
        elif cmd.kind == "record_noise":
            self._noise = []  # starts once this is said: the mic is ignored while Puck speaks
            yield "Recording a minute of background noise. I'll say done when it's finished."
        elif cmd.kind == "training_start":
            self._training, self._training_counts = cmd.text or "menu", {}
            if self._training == "wake_word":
                self._wake_place = 0
                yield self._wake_word_opening()
            elif self._training == "flick":
                if not self._on_watch():
                    self._training = None
                    yield "Ask me that on your watch: it's your wrist I'd be watching."
                    return
                self._flick_place, self._flick_counts = 0, {}
                await self.send_json({"type": "gesture", "state": "start"})
                yield FLICK_OPENING
            else:
                yield TRAINING_PROMPTS.get(self._training, TRAINING_MENU)
        elif cmd.kind == "training_switch":
            kind = cmd.text
            if self._training == "flick" and kind != "flick":   # the wrist is not being watched any more
                await self.send_json({"type": "gesture", "state": "stop"})
            if kind == "menu":
                self._training = "menu"
                yield TRAINING_MENU
            elif kind == "noise":
                self._training, self._noise = "noise", []  # starts once this is said
                yield TRAINING_PROMPTS["noise"]
            elif kind == "speech":
                self._training = "speech"
                word = self._next_lab_word()
                yield f"Read each word after me. Say: {word}." if word else "I have no lab words to ask for."
            elif kind == "wake_word":
                self._training, self._wake_place = kind, 0
                yield self._wake_word_opening()
            elif kind == "flick":
                if not self._on_watch():
                    yield "Ask me that on your watch: it's your wrist I'd be watching."
                    return
                self._training, self._flick_place, self._flick_counts = kind, 0, {}
                await self.send_json({"type": "gesture", "state": "start"})
                yield FLICK_OPENING
            else:
                self._training = kind
                yield TRAINING_PROMPTS[kind]
        elif cmd.kind == "training_sample":  # lab words (the silent kinds never get here)
            if self._training == "speech" and self._prompt:
                if self.save_training_sample(self._current_utt, cmd.text, label=self._prompt):
                    log.info("read %r as %r", self._prompt, cmd.text)
                word = self._next_lab_word()
                yield f"Say: {word}." if word else "That's every word. Say done, or another kind."
            else:
                yield TRAINING_MENU
        elif cmd.kind == "training_end":
            if self._training == "flick":
                await self.send_json({"type": "gesture", "state": "stop"})
            counts, self._training, self._prompt = self._training_counts, None, None
            self.ctx.training_paused = None   # finished on purpose: nothing to pick up
            self._stop_noise_capture("training ended")
            n = sum(counts.values())
            parts = [f"{c} {training.SPOKEN[k]}" for k, c in counts.items() if c]
            yield f"Saved {n} recording{'' if n == 1 else 's'}: {', '.join(parts)}." if n else \
                "Training mode off. No recordings saved."
        elif cmd.kind == "hearing_start":
            async for line in self._hearing_start():
                yield line
        elif cmd.kind == "hearing_stop":
            check = getattr(self.ctx, "wake_check", None)
            if check is None:
                yield "No hearing check is running."
            else:
                for line in await self._hearing_finish(check):
                    yield line
        elif cmd.kind == "hearing_report":
            check = getattr(self.ctx, "wake_check", None)
            if check is None:
                yield "I haven't checked my hearing. Say test your hearing and I will."
            elif check.finished:
                for line in await self._hearing_finish(check):
                    yield line
            else:
                yield (f"Still going: {check.counted} of {check.want} so far. "
                       f"Keep saying Hey Puck.")
        elif cmd.kind == "hearing_apply":
            pct = int(cmd.level)
            if not 5 <= pct <= 90:
                # The puck ignores anything outside this at boot and falls back to the build's
                # own default, so accepting it would overwrite a good value and claim a change
                # that never happens.
                yield "I can only set that between 5 and 90 percent."
                return
            status, _ = await self.device_tool("self.wakeword.tune",
                                               {"threshold_pct": pct, "duration_ms": 0})
            if status == "ok":
                self.ctx.wake_threshold_pct = pct
                self._hearing_offer = None
                # The threshold is read at boot, so it needs a restart -- which the puck refuses
                # while a timer is pending. Say which of those happened rather than assume.
                yield f"Threshold set to {pct} percent."
                rebooting, _ = await self.device_tool("self.reboot", {})
                yield ("Restarting to pick it up." if rebooting == "ok" else
                       "It takes effect next time I restart.")
            elif status == "unknown":
                yield "I can't change that yet. That comes with my next update."
            else:
                yield "Sorry, I couldn't change the threshold."
        elif cmd.kind == "protocol_list":
            found = protocols.all_protocols()
            if not found:
                yield "There are no protocols on here yet."
            else:
                titles = [p.title for p in found]
                self._ask_which({t: commands.Command("protocol_start", label=t) for t in titles}, titles)
                yield f"I have {len(found)}: " + _ends("; ".join(titles))
                if self.body.kind != "phone":
                    yield "Say run, and the name of one."
        elif cmd.kind == "protocol_ask":
            self._ask_which({p.title: commands.Command("protocol_start", label=p.title)
                             for p in protocols.all_protocols()})
            yield "Which protocol? Say run, and its name, or ask what protocols you have."
        elif cmd.kind == "protocol_about":
            one, several = protocols.find(cmd.label)
            if several:
                self._ask_which({p.title: replace(cmd, label=p.title) for p in several}, [p.title for p in several[:3]])
                yield "I have more than one of those: " + _ends(", ".join(p.title for p in several[:3]))
            elif one is None:
                yield f"I don't have a protocol for {cmd.label}."
            else:
                timers = f", {one.timers} with timers" if one.timers else ""
                yield f"{one.title}: {len(one)} steps{timers}." + (f" {_ends(one.description)}" if one.description else "")
                if self.body.kind != "phone":   # (a protocol is run on the watch or the puck: ask.NEEDS_A_BODY)
                    self._protocol_suggested = (one.title, time.monotonic())
                    self._protocol_suggested_turn = self._turn_no
                    yield "Say run it to start."
        elif cmd.kind == "protocol_start":
            async for line in self._protocol_start(cmd.label):
                yield line
        elif cmd.kind.startswith("protocol_"):
            async for line in self._protocol_command(cmd):
                yield line
        elif cmd.kind == "note_that" and body is not None and body.kind == "phone":
            yield "I don't know what to write. Say note that, and what."
        elif cmd.kind in ("note_start", "note_that"):   # (nothing has been said yet that they could mean)
            await self._open_entry(cmd.text)
            yield "Go ahead, I'm writing. Say end entry when you're done."
        elif cmd.kind == "note_end":
            async for line in self._end_entry():
                yield line
        elif cmd.kind == "note_go_on":
            left = self._entry_to_go_on_with()
            if left is None:
                yield "There's no entry from today to go on with. Say start a lab entry."
            else:
                await self._open_entry(cmd.text, after=left)
                if not cmd.text:   # (else they are talking already)
                    yield f"The last I have is: {_ends(left.last_words)}"
                    yield "Go ahead."
        elif cmd.kind == "note_add_to":
            saved, went_on = self._add_to_note(cmd.text)
            if saved == "none":
                yield "There's no note from today to add to. Say note that, and what."
            elif saved != "saved":
                yield NOTE_WRITTEN[saved]
            elif went_on:
                yield "Added to it."
            else:
                yield "Something was written under that one, so I've saved it as its own note, saying which it's about."
        elif cmd.kind == "note_leave":
            dictation.done()
            await self._tell_note("none")
            yield "Okay. It's in your notebook as it is."
        elif cmd.kind == "note_delete":
            last = notebook.last_entry()
            when = f" Your last one is from {commands.say_when(last[0])}." if last else ""
            yield f"I can't delete a note.{when} You can take one out on the dashboard, under Notebook."
        elif cmd.kind == "note_read" and cmd.label == "rest" and self.conversation.entry_left:
            for line in self._some_of_it(self.conversation.entry_left, READ_BACK_REST_WORDS):
                yield line
        elif cmd.kind == "note_read" and cmd.label == "short" and (short := await self._in_short()):
            yield f"Your last note, from {commands.say_when(short[0])}, in short."
            for line in short[1]:
                yield f"{line.rstrip('.')}."
        elif cmd.kind == "note_read":
            waiting = write_unsaved()
            last = waiting[-1] if waiting else notebook.last_entry()
            if last is None:
                yield "Your notebook is empty."
            else:
                when, text = last
                sentences, rest = brain_mod.pop_sentences(notebook.aloud(text) + " ")
                first, *more = self._some_of_it([*sentences, *filter(None, [rest.strip()])] or [text])
                yield f"Your last note, from {commands.say_when(when)}: {first}"
                for line in more:
                    yield line
                if waiting:
                    yield "It isn't in the notebook yet: I couldn't write to it."
        elif cmd.kind == "stop":
            self._end_after_reply = True
            self._mic_check = None
            ringing = await self._stop_ringing()
            if ringing is None and not self._stop_means_the_alarm and STOPS_A_START.search(self._utterance):
                # (a print on its way to a printer, a measurement asked for out loud: what became of it)
                for told in (machines_mod.call_off(), machines_mod.stop_jobs("voice")):
                    async for line in told:
                        ringing = ""
                        yield line
            if ringing is None and not self._stop_means_the_alarm and (still := await self._after_a_stop()):
                self._end_after_reply, ringing = False, still   # (they stay, to say it)
            if ringing != "":
                yield ringing or "Okay."
        elif cmd.kind.startswith(("culture_", "recipe_")):
            async for line in self._bench(cmd):
                yield line
        elif cmd.kind.startswith(("routine_", "wish_")):
            async for line in self._taught(cmd):
                yield line
        elif cmd.kind.startswith("bug_"):
            async for line in self._bug(cmd):
                yield line
        elif cmd.kind.startswith("update_"):
            async for line in self._about_the_update(cmd):
                yield line
        elif cmd.kind in ("machine_print", "machine_run", *commands.A_START) and not self.own_key:
            yield RUN_ONLY_YOURS if cmd.kind.startswith("machine_run") else PRINT_ONLY_YOURS
        elif cmd.kind in stop_words.KINDS:   # (the emergency stop: freezing.py)
            async for line in self._about_stopping(cmd):
                yield line
        elif cmd.kind.startswith("machine_") or cmd.kind in ("stand_down", "stand_up"):
            if cmd.kind == "machine_act" and cmd.text.startswith("lights_"):
                self._switched(cmd.label.lower())
            # (doing: not for a typed question, whose lines are no reply a tap could stop or an alert cut short: ask.py)
            async for line in machines_mod.speak(cmd, show=self._show_reading, offer=self._offer,   # (machines/)
                                                 doing=self._doing if self.busy else None, heard=self._heard,
                                                 ask_which=self._ask_which):
                yield line
        elif cmd.kind in ("brain_back", "brain_ask"):
            async for line in swap.speak(cmd, on_box=getattr(self.ctx.brain, "on_box", False)):   # (lent to a coding model: swap.py)
                yield line
        elif cmd.kind.startswith(("build_", "project_")):
            async for line in self._projects(cmd):   # (their own code: projects.py)
                yield line
        elif cmd.kind.startswith("fix_") or cmd.kind in ("skill_approve", "skill_decline"):
            async for line in self._fixes(cmd):   # (fixes to Puck's own code, and skills drafted from your wishes)
                yield line
        elif cmd.kind.startswith("todo_"):
            async for line in self._todo(cmd):
                yield line
        elif cmd.kind == "about":
            book = getattr(self.ctx, "voices", None)
            now = book.now() if book is not None else None
            yield bodies.about(getattr(self, "body", bodies.Body()), self.ctx.settings) + (f" Right now I'm speaking as the {_voice_name(now.name)} voice."
                                             if now is not None and now.name != "default" else "")
        elif cmd.kind.startswith("voice_"):
            async for line in self._voice(cmd):
                yield line
        elif cmd.kind == "body":
            async for line in self._body(cmd.text):
                yield line
        elif cmd.kind.startswith("persona_"):
            yield self._persona(cmd)
        elif cmd.kind == "memory":
            yield self._about_memory()
        elif cmd.kind == "about_net":
            yield self._about_net()
        elif cmd.kind == "whats_new":
            async for line in self._whats_new(cmd):
                yield line
        elif cmd.kind == "about_firmware":
            describe = getattr(self.ctx, "describe_updates" if cmd.text == "updates" else "describe_firmware", None)
            self._told_of_an_update()
            yield describe(self.device_id) if describe else "I can't tell which build I'm running."
        elif cmd.kind == "repeat":
            async for line in self._repeat():
                yield line
        elif cmd.kind == "forget_last":
            # What was said before this, deleted for good from everywhere Puck keeps it, and every file checked
            # afterwards (forget.py); the receipt is in data/receipts. Their conversation in memory goes first, here.
            # This turn's own line in the rich log keeps only its own words: a reply made for it during a pause was
            # shown the whole conversation, what is being deleted included, and that line is written after the check.
            if (me := trace.current()) is not None:
                me.private()
            # The exchange before this one, on this device -- this one known by its id, whatever words it was in.
            did, before = "typed" if self.device_id.startswith("shortcut:") else "said", None
            try:
                if cmd.text:   # (asked about below, by its time, and they said yes)
                    gone = await asyncio.to_thread(forget_mod.begun_at, cmd.text, self.device_id)
                else:
                    gone = await asyncio.to_thread(forget_mod.last, 1, self.device_id, None, None,
                                                   privlog.TURN.get() or "")
                    before = await asyncio.to_thread(forget_mod.meant_before, gone, self.device_id)
                    if cmd.label and gone and before is None:
                        if did == "typed":   # (a yes typed next is no answer to this: ask.py)
                            when = forget_mod.when_said(gone[0], self._here_zone())
                            yield f"To delete what you typed {when} for good, type: forget what I just said."
                            return
                        before = gone[0]   # asked in words that may mean something else
            except forget_mod.Unsure:
                yield ("I can't tell whether the last thing said was said to this device, so I haven't deleted "
                       "anything. From a computer, tools/puck-forget --last shows it and deletes it.")
                return
            if not gone:
                yield f"There's nothing {did} before this for me to delete."
                return
            if before is not None:   # (or the last thing said was only asking that, or "Thanks.")
                when = forget_mod.when_said(before, self._here_zone())
                if did == "typed":   # (what is typed next is no answer to this: ask.py)
                    yield (f"I still have what you typed {when}, before that. From a computer, tools/puck-forget "
                           "deletes it.")
                    return
                self._meant = (commands.Command("forget_last", text=f"{before.at:%Y-%m-%dT%H:%M:%S}"),
                               time.monotonic(), f"delete what you said {when}")
                yield f"Do you mean what you said {when}? Say yes, and I'll delete that."
                return
            # Checking reads every file Puck keeps: about twenty seconds on the box. Said first, so the wait means
            # something (measured 2026-12-20: 1,164 files, 133 MB and the journal in 22.6 s). And which one it is, by
            # its time: never by its words, which this line would keep.
            yield (f"Deleting what you {did} {forget_mod.when_said(gone[0], self._here_zone())} everywhere I keep it, "
                   "then checking every file. This takes a few seconds.")
            stripped = forget_mod.strip_conversations(gone, self.ctx)
            receipt = await asyncio.to_thread(forget_mod.forget, gone, True, stripped)
            yield forget_mod.spoken(receipt)
        elif cmd.kind == "forget":
            self.conversation.messages.clear()
            self.conversation.entry_left = []
            if memory._CLEARED.search(self._utterance):   # (a "fresh start" is only about the conversation)
                await asyncio.to_thread(memory.clear_day)
            if re.search(r"\b(?:delete|erase|wipe|forget|history)\b", self._utterance, re.I):
                # "Delete this conversation" was answered as a fresh start is, with every recording and log of it still
                # there (2026-12-22).
                yield ("Okay, fresh start. That's only what I have in mind: the recordings and logs of what was said "
                       "stay" + (", and so does what I know about your work." if memory.read() else "."))
                yield ("" if self.device_id.startswith("shortcut:") else
                       "Say forget what I just said, and the last of it goes for good. ") + \
                    "From a computer, tools/puck-forget deletes all of it."
            else:
                yield "Okay, fresh start." + (" What I know about your work stays." if memory.read() else "")
        elif cmd.kind == "remember_that":
            if (that := self._that()) is None:
                yield "I don't know what to remember. Say remember that, and what."
            else:   # (what it is from: it goes when either exchange is deleted for good, forget.py)
                *that, at = that
                fact, line = " ".join(filter(None, that)), _kept_as("I'll remember", *that)
                words = [*(w[:200] for w in that if w), line]
                said = await asyncio.to_thread(self._long_term, commands.Command("remember", text=fact), words,
                                               [at] * (len(words) - 1) + [memory.now()])
                yield line if said == REMEMBERED else said
        elif cmd.kind in ("remember", "unremember", "remembered"):
            said = await asyncio.to_thread(self._long_term, cmd)
            if cmd.kind == "unremember" and said.startswith("I have nothing") and \
                    (near := await asyncio.to_thread(memory.nearest, cmd.text) or memory.find_loosely(cmd.text)) is not None:
                # In other words than it is written down in: asked, never just done.
                self._meant = (commands.Command("unremember", text=near.text), time.monotonic(), near.text)
                said = f"Do you mean: {near.text.rstrip('.')}? Say yes, and I'll forget it."
            yield said
        elif cmd.kind == "think":
            asked = self._utterance or cmd.text
            async for line in self.guarded_reply(asked, self.ctx.brain.think(self.conversation, asked, cmd.text)):
                yield line
        elif cmd.kind == "lookup_own":
            # Their notebook and their vault, never the web. Puck used to refuse this outright.
            # The question as they said it: `text` here was never set (every "search my notes"
            # failed with "Sorry, something went wrong on my end", 2026-12-10 to 12-13).
            question = self._utterance or cmd.text or ""
            async for line in self.guarded_reply(
                    question, self.ctx.brain.look_up_own(self.conversation, question, cmd.text or "")):
                yield line
            self._keep_conversation()
        elif cmd.kind.startswith("whisper_"):
            async for line in self._whisper(cmd):
                yield line
        elif cmd.kind.startswith(("volume", "mic_")):
            async for line in self._sound(cmd):
                yield line
        elif cmd.kind.startswith(("screen_", "flashlight")):
            async for line in self._screen(cmd):
                yield line
        elif cmd.kind == "time":
            yield commands.say_time(place=cmd.place, here=self._here_zone())
        elif cmd.kind == "date":
            yield commands.say_date(place=cmd.place, here=self._here_zone())
        elif cmd.kind == "location":
            yield await self._say_where()
        elif cmd.kind == "weather":
            yield await self._weather(cmd)
        elif cmd.kind == "sensors":
            yield bodies.say_sensors(getattr(self, "body", bodies.Body()))
        elif cmd.kind == "sensor":
            async for line in self._sensor(cmd.text):
                yield line
        elif cmd.kind == "raw_sensor":
            # What it is used for, instead of a number that says nothing. On the bench puck there is no
            # accelerometer to say anything about: only the watch has these.
            yield cmd.text if getattr(self, "body", bodies.Body()).kind == "watch" \
                else "Here I only have microphones. Your watch has the sensors."
        elif cmd.kind == "cant_read":
            # The watch has the sensor; only Google's own apps may read it (bodies.NEVER_OURS).
            yield bodies.NOT_GRANTABLE.format(what=cmd.text)
        elif cmd.kind == "instrument":
            async for line in self._instrument(cmd.text):
                yield line
        elif cmd.kind == "noise":
            yield self._say_noise()
        elif cmd.kind == "speech_level":
            yield self._say_speech_level()
        elif cmd.kind == "abilities":
            # Short first (abilities.overview): the whole list was 23 sentences, cut off twice (2026-12-20). "Everything
            # you can do" for the list, "with examples" for how to ask for each.
            if cmd.text == "differs":
                said = abilities.differences(self._on_watch())
            elif cmd.text in ("more", "examples"):
                said = abilities.spoken(short=cmd.text == "more", watch=self._on_watch(), extra=self._skills_here())
            else:
                said = abilities.overview(self._on_watch())
            for line in said:
                yield line
        elif cmd.kind in ("wifi", "health"):
            async for line in self._health(cmd):
                yield line
        elif cmd.kind == "paper":
            async for line in self._paper(cmd):
                yield line
        elif cmd.kind == "battery":
            status, value = await self.device_tool("self.power.status", {})
            if status == "ok" and isinstance(value, dict) and self._on_watch():
                yield commands.say_watch_power(value)   # (the log of how fast it goes is the puck's)
            elif status == "ok" and isinstance(value, dict):
                history = getattr(self.ctx, "battery", None)
                yield commands.say_power(value, drain=history.drain() if history is not None else None)
            elif status == "unknown":
                yield "I can't check my battery yet. That comes with my next update."
            else:
                yield "Sorry, I couldn't read my battery just now."
        elif cmd.kind.startswith(("entry_", "usual_")):
            async for line in self._entry(cmd) if cmd.kind in entries.ABOUT_ONE else self._usual(cmd):
                yield line
        elif cmd.kind.startswith("reminder_"):
            async for line in self._reminder(cmd):
                yield line
        elif cmd.kind == "timer_ask" and cmd.called:   # ("Remind me to order tips.": ten minutes, or Friday)
            self._ask_about_one("when", commands.Command("reminder_set", text=cmd.called, called="to", label=cmd.label))
            yield "When?"
        elif cmd.kind == "timer_ask":
            self._timer_ask = (cmd.label, time.monotonic())
            self._timer_unit = commands.unit_said(cmd.text) or 60   # ("Is that 45 seconds or 30 seconds?" "Thirty.")
            self._timer_alarm = bool(re.search(r"\balarm\b", self._utterance, re.I))
            if (lengths := commands.which_length(cmd)) is not None:
                self._which_ask = (lengths, time.monotonic())
            if cmd.seconds:   # "Shall I set the first, for 10 minutes?": a yes, or another length
                first = commands.Command("timer_set", seconds=cmd.seconds, label=cmd.label)
                self._meant = (first, time.monotonic(), self._utterance)
            yield cmd.text or "For how long?"
        elif cmd.kind == "hold_on":   # ("Just a second", to a question of Puck's: open for as long again)
            now = time.monotonic()
            self._timer_ask = self._timer_ask and (self._timer_ask[0], now)
            self._todo_ask = self._todo_ask and now
            self._remind_ask = self._remind_ask and (*self._remind_ask[:2], now)
            self._entry_ask = self._entry_ask and (*self._entry_ask[:3], now)
            self._go_on_offer = self._go_on_offer and now
            if self._which_ask is not None:
                asked = self._which_ask[0]
                fewer = tuple(name for name in asked.choices if name in cmd.text)   # asked again, about these: "Both"
                self._which_ask = (replace(asked, said=fewer, every=None) if fewer else asked, now)
            self._meant = self._meant and (self._meant[0], now, self._meant[2])
            yield cmd.text or "Take your time."
        elif cmd.kind == "timer_multi":
            self._timer_ask, self._timer_unit, self._timer_alarm = ("", time.monotonic()), 60, False
            yield "I set them one at a time. How long is the first one?"
        elif cmd.kind == "timer_too_long":
            yield "The longest timer I can set is 24 hours."
        elif cmd.kind == "timer_extend":
            yield "I can't change a running timer. Cancel it and set a new one."
        elif cmd.kind in ("not_done", "at_once"):
            yield cmd.text
        elif cmd.kind == "timer_clock":
            yield "I can only set timers for a length of time, like remind me in 10 minutes." if self._timer_ask else \
                "I can't ring at a time of day, but I can remind you then: say remind me at 3 PM, and what of."
        elif cmd.kind == "timer_set":
            async for line in self._set_timer(cmd.seconds, self._name_of_the_last(cmd.label)):
                yield line
        elif cmd.kind == "timer_change":  # "no, make it ten", right after setting one
            last = self._last_timer
            status, value = await self.device_tool("self.timer.cancel", self._that_timer(cmd.label))
            if status == "none" and await self._timer_named(cmd.label) is False:
                status, value = "ok", {"cancelled": [{"label": cmd.label}]}   # late, but it is gone
            if status == "ok" and isinstance(value, dict) and value.get("cancelled"):
                self._last_timer, name = None, last[1] if last else ""
                if cmd.text and name and cmd.text.lower() != name.lower():
                    yield commands.say_cancelled(value, cmd)   # ("No, set one for the PCR": the gel's is gone, then)
                async for line in self._set_timer(cmd.seconds, cmd.text or name, self._timer_unit):
                    yield line
            else:
                yield "Sorry, I couldn't change it. Say cancel the timer, then set a new one."
        elif cmd.kind == "timer_cancel":
            label, every = cmd.label, cmd.every
            if every and cmd.text == "the timers":   # not "all timers": those that ring, while any does
                status, value = await self.device_tool("self.timer.list", {})
                every = not (status == "ok" and isinstance(value, dict) and commands.ringing(value))
            status, value = await self.device_tool("self.timer.cancel", self._that_timer(label) if cmd.text == "undo"
                                                   else {"label": label, "all": every})
            if status == "none" and label and await self._timer_named(label) is False:
                status, value = "ok", {"cancelled": [{"label": label}]}  # the answer was late: it's gone
            log.info("timer cancel %s -> %s %s", cmd, status, value)
            if status == "unknown":
                yield "There's no timer running."
            elif status != "ok" or not isinstance(value, dict):
                yield "Sorry, I couldn't reach the timers. Tap the screen to stop a ringing one."
            else:
                if value.get("cancelled") and self._last_timer and (every or label == self._last_timer[0]):
                    self._last_timer = None
                if value.get("ambiguous"):
                    self._which_ask = (commands.which_timer(value), time.monotonic())
                yield commands.say_cancelled(value, cmd)
        elif cmd.kind == "timer_query":
            status, value = await self.device_tool("self.timer.list", {})
            of = machines_mod.time_left_on(self._utterance, [str(t.get("label") or "") for t in commands._timers(value)]) \
                if status in ("ok", "unknown") and self._understood == (cmd,) else None
            if of is not None:   # ("How long until Jacques is done?")
                async for line in machines_mod.speak(of):
                    yield line
            elif status == "unknown":
                yield "There's no timer running."
            elif status != "ok" or not isinstance(value, dict):
                yield "Sorry, I couldn't reach the timers just now."
            else:
                yield commands.say_timers(value)

    async def _with_quip(self, cmd: commands.Command, lines: AsyncIterator[str]) -> AsyncIterator[str]:
        """A command's confirmation, then now and then (high humor only) one dry line. Never after
        a failure, never for anything left out of personality.quip_kind (timers stopping, safety,
        dictation...), nor for several things at once."""
        last = ""
        async for line in lines:
            last = line
            yield line
        persona = getattr(self.ctx, "personality", None)
        if persona is not None and last and cmd.then is None and not isinstance(last, Quietly) and \
                not personality_mod.failed(last):
            quip = persona.quip(personality_mod.quip_kind(cmd.kind, cmd.label, cmd.level, cmd.change))
            if quip:
                yield quip

    def _persona(self, cmd: commands.Command) -> str:
        """Humor and honesty, as TARS has them. Every reply after this one is in the new setting."""
        persona = getattr(self.ctx, "personality", None)
        if persona is None:
            return "I can't change that right now."
        if cmd.kind == "persona_range":
            return "Settings go from zero to 100 percent."
        if cmd.kind == "persona_ask":
            return persona.describe()
        which = "honesty" if cmd.label.lower().startswith(("hon", "cand")) else "humor"  # "Humor" as said
        now = persona.humor if which == "humor" else persona.honesty
        new = now + cmd.level if cmd.change else cmd.level
        humor, honesty = persona.set(**{which: new})
        if which == "humor":
            extra = (" No more jokes." if humor == 0 else " You've been warned." if humor >= 90 else
                     " Dry, mostly." if humor >= 60 else "")
            return f"Humor set to {humor} percent.{extra}"
        extra = (" No diplomatic filter." if honesty == 100 else
                 " I'll put things more gently, but every fact stays exact." if honesty < 60 else "")
        return f"Honesty set to {honesty} percent.{extra}"

    async def _voice(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Which voice Puck speaks with (voices.py). A new voice answers in itself."""
        book = getattr(self.ctx, "voices", None)
        if book is None or not hasattr(self.ctx, "set_voice"):
            yield "I can't change my voice right now."
            return
        others = [_voice_name(n) for n in book.names() if n != "default"]
        if cmd.kind == "voice_list" and cmd.text == "all":
            # Every one by name, grouped as Kokoro's names say: af_ an American woman, bm_ a British man. Asked for all
            # of them, it named three, and "all the voices Kokoro has" went to the web (2026-12-20).
            yield f"Besides my usual voice, I can be {_and(others).replace(' or ', ' and ')}."
            for group, names in _kokoro_groups(book.kokoro_ids):
                yield f"{group}: {_listed(names)}."
            yield "Say change your voice to, and a name."
            return
        if cmd.kind == "voice_list":
            yield (f"Besides my usual voice, I can be {_and(others)}. Kokoro has {len(book.kokoro_ids)} more, "
                   f"like Michael, Emma or George. Say all your voices, for every name.")
            return
        if cmd.kind == "voice_ask":
            now = book.now()
            speed = book.speed_percent(now.name)
            at = f" At {speed} percent speed." if speed != 100 else ""
            yield ("This is my usual voice." + at if now.name == "default" else
                   f"This is the {_voice_name(now.name)} voice" + (f": {now.about}." if now.about else ".") + at)
            return
        if cmd.kind == "voice_speed":
            try:
                if cmd.change:   # "faster", "double your speed": from where it is now
                    voice, changed = await self.ctx.set_voice_speed(1 + cmd.level)
                else:            # "speed 150 percent", "normal speed": of the voice's own pace
                    voice, changed = await self.ctx.set_voice_speed(percent=cmd.level)
            except RuntimeError:
                yield "I can't change my voice right now."
                return
            percent = book.speed_percent(voice.name)
            faster = cmd.level > 0 if cmd.change else cmd.level > percent
            if not changed and cmd.change:
                yield f"That's as {'fast' if faster else 'slow'} as I go."
            elif percent == 100:
                yield "Okay, my normal speed."
            else:
                yield f"Okay, speed {percent} percent."
            return
        voice = book.find(cmd.label)
        if voice is None:
            yield f"I don't have a voice called {cmd.label}. I can be {_and(others)}, or my usual voice."
            return
        try:
            await self.ctx.set_voice(voice.name)
        except (RuntimeError, ValueError):
            yield "Sorry, I couldn't change my voice."
            return
        # Its own pace, if it was kept faster or slower: CASE came back at 241 percent and nothing said so, and it took
        # "talk slower" four times to bring it down (2026-12-20).
        speed = book.speed_percent(voice.name)
        at = f" At {speed} percent of its own speed: say normal speed to reset it." if speed != 100 else ""
        yield ("Okay, my usual voice again." if voice.name == "default" else
               f"Okay. This is the {_voice_name(voice.name)} voice.") + at

    async def _screen(self, cmd: commands.Command) -> AsyncIterator[str]:
        """The puck's screen: brightness (for the mode it is in: blackout keeps its own level),
        blackout mode (both last across restarts) and the flashlight (never does)."""
        if cmd.kind == "screen_brightness_range":
            yield "Screen brightness goes from 1 to 100 percent."
            return
        if cmd.kind == "flashlight":
            color = cmd.label.lower()
            status, _ = await self.device_tool("self.screen.flashlight", {"color": color})
            if status != "ok":
                yield "That comes with my next update." if status == "unknown" else "Sorry, I couldn't do that."
            else:
                self._switched("", color if color != "off" else self.conversation.light[1] or "white")
                # Not said: they can see it, and a light is asked for where it is dark and often where
                # it is quiet. Only a light that did not come on needs words.
                yield Quietly({"off": "Flashlight off.", "red": "Red light on."}.get(color, "Flashlight on."))
            return
        if cmd.kind == "screen_style":
            status, _ = await self.device_tool("self.screen.style", {"style": cmd.text})
            if status == "unknown":
                yield "That comes with my next update."
            elif status != "ok":
                yield "Sorry, I couldn't change the screen."
            elif cmd.text == "wave":
                yield "Quiet screen: bars while I talk, a line while I listen, nothing when idle."
            elif cmd.text == "swarm":
                yield "Swarm mode. I'm a cloud of dots now, and my mouth moves when I talk."
            elif cmd.text == "orb":
                yield "Orb mode. I'm a little planet of light now, and I'll change colour with what I'm doing."
            else:
                yield "My face is back."
            return
        if cmd.kind == "screen_mode":
            mode = cmd.label.lower()
            status, value = await self.device_tool("self.screen.mode", {"mode": mode})
            if status != "ok":
                yield "That comes with my next update." if status == "unknown" else "Sorry, I couldn't change the screen."
            elif mode == "blackout":   # (nor this: the screen going red says it)
                yield Quietly("Blackout mode: everything's red now.")
            else:
                yield Quietly("Back to normal colours.")
            return
        args = {"change": int(cmd.level)} if cmd.change else {"percent": int(cmd.level)}
        status, value = await self.device_tool("self.screen.brightness", args)
        if status != "ok" or not isinstance(value, dict) or not isinstance(value.get("brightness"), int):
            yield "That comes with my next update." if status == "unknown" else "Sorry, I couldn't change the brightness."
            return
        if self._on_watch():   # only while Puck is on it: the rest of the watch keeps its own brightness
            yield f"My screen is at {value['brightness']} percent. The rest of the watch stays as it was."
            return
        what = "Blackout" if value.get("mode") == "blackout" else "Screen"
        yield f"{what} at {value['brightness']} percent."

    async def _bench(self, cmd: commands.Command) -> AsyncIterator[str]:
        """What is growing on the bench, and what they have made up before: cultures.py and recipes.py, both taken
        from their own lab entries."""
        if cmd.kind in ("culture_ask", "culture_moved"):
            async for line in self._about_a_culture(cmd):
                yield line
        elif cmd.kind == "culture_list":
            for line in await asyncio.to_thread(self._the_cultures):
                yield line
        elif cmd.kind == "culture_due":
            for line in await asyncio.to_thread(self._cultures_due):
                yield line
        elif cmd.kind == "recipe_ask":
            lines, choices = await asyncio.to_thread(self._a_recipe, cmd.text)
            if choices:
                self._ask_which(choices, [*choices])
            for line in lines:
                yield line
        elif cmd.kind == "recipe_list":
            for line in await asyncio.to_thread(self._the_recipes):
                yield line
        elif cmd.kind in ("culture_forget", "recipe_forget"):
            async for line in self._forget_from_register(cmd):
                yield line
        else:   # (a kind of this family added and not handled: never say nothing at all)
            log.error("no answer for %s", cmd.kind)
            yield "Sorry, I couldn't look that up."

    async def _forget_from_register(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Taking one culture or one medium out of its register, by name. What goes with it is what they said about
        it, in their own words, so it is never done on the first telling: Puck says what it is about to take out and
        waits for a yes, and "okay" is not one (commands._TAKES_A_CLEAR_YES). The files are markdown beside the
        notebook, so this is a convenience, not the only way: they can edit them, and the dashboard's Bench tab has
        the same button."""
        culture = cmd.kind == "culture_forget"
        this, those = ("culture", "cultures") if culture else ("medium", "media")
        known = await asyncio.to_thread(cultures.all if culture else recipes.all)
        fits = cultures.find(cmd.text, known, self._their_day()) if culture else recipes.find(cmd.text, known)
        if not fits:
            yield f"I don't have {cmd.text} in your {those}."
            return
        if len(fits) > 1:
            most = cultures.MOST_ALOUD if culture else recipes.MOST_ALOUD
            names = [t.name for t in fits[:most]]
            self._ask_which({t.name: replace(cmd, text=t.name) for t in fits[:most]}, names)
            if culture:
                yield cultures.which_one(fits)
            else:
                more = f", and {len(fits) - len(names)} more" if len(fits) > len(names) else ""
                yield f"I have {len(fits)}: " + ", ".join(names) + more + ". Which one?"
            return
        one = fits[0]
        if cmd.label != "sure":
            # Asked, never just done. The command that is held is the one a yes acts on, by its own exact name.
            self._meant = (replace(cmd, text=one.name, label="sure"), time.monotonic(), one.name)
            held = len(one.seen) if culture else len(one.batches)
            with_it = (f", and the {held} thing{'' if held == 1 else 's'} you said about it" if culture and held else
                       f", and {held} batch{'' if held == 1 else 'es'}" if not culture and held else "")
            yield f"Take {one.name} out of your {those}{with_it}? Say yes, and it's gone."
            return
        gone = await asyncio.to_thread(cultures.forget if culture else recipes.forget, one.name)
        yield (f"{cultures.capital(one.name)} is out of your {those}."
               if gone else f"Sorry, I couldn't write to your {this} register.")

    async def _sound(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Puck's own volume and microphone gain. Both are kept on the puck, so they last."""
        if cmd.kind == "mic_gain_range":
            yield "My mic gain goes from 24 to 37.5 decibels."
            return
        if cmd.kind == "volume" and cmd.change and self._whispers():
            async for line in self._whisper(commands.Command("whisper_louder", level=cmd.level)):
                yield line   # (a louder whisper, not the voice)
            return
        status, now = await self.device_tool("self.audio.status", {})
        if status != "ok" or not isinstance(now, dict):
            yield "That comes with my next update." if status == "unknown" else "Sorry, I couldn't reach my settings."
            return
        if not isinstance(now.get("volume"), (int, float)) or isinstance(now.get("volume"), bool):
            yield "Sorry, I couldn't read my volume."  # never turn an unreadable setting into a change
            return
        volume, gain = int(now["volume"]), int(now.get("mic_gain_x10") or 360)
        if cmd.kind == "volume_ask":
            yield f"My volume is at {volume} percent."
        elif cmd.kind == "mic_gain_ask":
            yield f"My mic gain is {miccheck.spoken(gain)}. It goes from 24 to 37.5."
        elif cmd.kind == "volume":
            new = max(10, min(100, int(volume + cmd.level if cmd.change else cmd.level)))  # never silent
            if cmd.change and new == volume:
                yield "That's as loud as I go." if cmd.level > 0 else "That's as quiet as I go."
                return
            status, _ = await self.device_tool("self.audio_speaker.set_volume", {"volume": new})
            yield f"Volume {new} percent." if status == "ok" else "Sorry, I couldn't change my volume."
            if status == "ok" and new > volume and self._whispers() and not self._told_the_way_out:   # ("Full volume.")
                self._told_the_way_out = True
                yield whisper.FULL_VOICE
        elif cmd.kind == "mic_calibrate":
            self._mic_check = miccheck.MicCheck(gain)  # starts listening once this is said
            yield miccheck.ASK_QUIET
        else:  # mic_gain, or the sentence that ends a calibration (mic_sample)
            check, self._mic_check = self._mic_check, None
            if cmd.kind == "mic_sample":
                if check is None or self._current_utt is None:
                    yield "Sorry, I didn't catch that. Say calibrate your mic to try again."
                    return
                new, above_noise = check.best_gain(self._current_utt)
                # It contains "Hey Puck", so it is a positive - but with more words after it, so
                # it is labelled as such: a window that keeps the end of this clip would train on
                # "can you hear me" instead of the wake word.
                if commands.strip_wake(self._as_heard) != self._as_heard.strip():
                    self._keep_for_training("wake_word", self._current_utt,
                                            "mic check: wake word then more words", self._as_heard)
                log.info("mic check: speech %.1f dB above the room, gain %d -> %d", above_noise, gain, new)
                done = miccheck.result(gain, new, above_noise)
            else:
                new = miccheck.step(gain, cmd.level > 0) if cmd.change else miccheck.nearest(10 * cmd.level)
                done = f"Mic gain {miccheck.spoken(new)}."
                if cmd.change and new == gain:
                    done = f"That's as {'high' if cmd.level > 0 else 'low'} as it goes: {miccheck.spoken(gain)}."
            if new != gain:
                status, _ = await self.device_tool("self.audio.set_mic_gain", {"gain_x10": new})
                if status != "ok":
                    done = "Sorry, I couldn't change my mic gain."
            yield done

    async def _taught(self, cmd: commands.Command) -> AsyncIterator[str]:
        """Routines (routines.py) and the wish list (wishes.py), both kept in the notebook. Off the loop: teaching a
        routine reads the skills again, so that its words work the moment Puck has said so."""
        reg = skills_mod.registry()
        # "Forget that routine" / "forget that wish": the one made in the turn just before, or Puck asks which -- the
        # last line of the file was taken, after a routine that was refused, or a wish that was there already
        just = self._taught_now if self._taught_now is not None and self._next_turn(self._taught_now[0]) else None
        self._taught_now = None
        if cmd.kind == "routine_teach":
            said, routine = await asyncio.to_thread(routines.teach_one, cmd.label, cmd.text.split("\n"), reg)
            if routine is not None:
                self._taught_now = (self._turn_no, "routine", routine.trigger)
            yield said
        elif cmd.kind == "routine_list":
            for line in await asyncio.to_thread(routines.say_list, reg):
                yield line
        elif cmd.kind == "routine_forget":
            which = cmd.label or (just[2] if just is not None and just[1] == "routine" else "")
            yield await asyncio.to_thread(routines.forget, which, reg)
        elif cmd.kind == "wish_add":
            said, made = await asyncio.to_thread(wishes.wish_one, cmd.text, reg)
            if made is not None:
                self._taught_now = (self._turn_no, "wish", made.text)
            elif said.endswith("?"):   # (on the list already, and Puck has a question about it)
                self._ask_about(await asyncio.to_thread(wishes.asks_about, cmd.text))
            yield said
        elif cmd.kind == "wish_answer":
            yield await asyncio.to_thread(wishes.answer, cmd.label, cmd.text) if cmd.text else "Okay. It stays on your wish list."
        elif cmd.kind == "wish_list":
            self._ask_about(asks := await asyncio.to_thread(wishes.asks_about))
            for line in await asyncio.to_thread(wishes.say_list):
                yield line
            await asyncio.to_thread(lambda: wishes.mark_told([w for w in wishes.read() if not w.question or w == asks]))
        elif cmd.kind == "wish_forget":
            if cmd.text:
                yield await asyncio.to_thread(wishes.forget, cmd.text)
            else:   # (the very wish just made, or asked about: a fuzzy match had taken an older one with the same words in it)
                yield await asyncio.to_thread(wishes.forget, cmd.label or (
                    just[2] if just is not None and just[1] == "wish" else ""), True)

    async def _todo(self, cmd: commands.Command) -> AsyncIterator[str]:
        """The to-do list (todo.md beside the notebook). A list that can't be written is said so."""
        try:
            if cmd.kind == "todo_ask":
                self._todo_ask = time.monotonic()
                yield "What should I add?"
            elif cmd.kind == "todo_none":
                yield "Okay, nothing added."
            elif cmd.kind == "todo_add":
                n = todo.add(cmd.text)
                item = todo.clean(cmd.text)
                yield f"Added: {item}." + (f" That's {n} things on your list." if n > 1 else "")
            elif cmd.kind == "todo_read":
                items = todo.open_items()
                if not items:
                    yield "Your to-do list is empty."
                else:
                    yield f"You have {len(items)} thing{'' if len(items) == 1 else 's'} to do."
                    for i, item in enumerate(items[:5], 1):
                        yield f"{i}, {item}."
                    if len(items) > 5:
                        yield f"And {len(items) - 5} more on the list."
            elif cmd.kind in ("todo_done", "todo_remove"):
                found, items = todo.find(cmd.text)
                if found == "near":
                    # Never just done: "Cross off email Tom" crossed off "Email Kim about the gel" (2026-12-22).
                    yield "That isn't on your list."
                if found == "several" or found == "near" and len(items) > 1:
                    self._ask_which({item: replace(cmd, text=item) for item in items}, items[:3])
                    yield "Which one: " + ", or ".join(items[:3]) + "?"
                elif found == "near":
                    self._meant = (replace(cmd, text=items[0]), time.monotonic(), items[0])
                    yield f"Do you mean: {items[0].rstrip('.')}? Say yes, and I'll " + \
                        ("cross it off." if cmd.kind == "todo_done" else "take it off.")
                elif found == "none":
                    yield "I couldn't find that on your to-do list."
                elif cmd.kind == "todo_done" and todo.complete(items[0]):
                    yield f"Crossed off: {items[0]}."
                elif cmd.kind == "todo_remove" and todo.remove(items[0]):
                    yield f"Removed: {items[0]}."
                else:
                    yield "I couldn't find that on your to-do list."
        except (OSError, ValueError) as e:
            log.error("to-do list: %s", e)
            yield "Sorry, I couldn't update your to-do list."

    async def timers_running(self) -> bool:
        """Whether the puck has a timer counting down (or ringing). Unsure counts as yes."""
        status, value = await self.device_tool("self.timer.list", {})
        if status == "unknown":
            return False  # firmware without timers
        return status != "ok" or not isinstance(value, dict) or bool(value.get("timers"))

    @staticmethod
    async def _lines(lines: list[str]) -> AsyncIterator[str]:
        for line in lines:
            yield line

    async def _say_lines_of(self, sentences: AsyncIterator[str]) -> None:
        """A reply made of sentences that isn't an answer to a question (the battery warning, the
        room's verdict), then the end of the session if that is what it asked for. start() awaits
        what it is given: handing it the generator itself raised TypeError, so the warning was
        never spoken and the session sat open, at low battery, until the follow-up window ran out."""
        await self.start_tts()
        await self.speak(sentences, None)
        if self._end_after_reply:
            log.info("said what it opened for: ending the session (puck back to standby)")
            await self.ws.close()

    async def _speak_up(self, lines: list[str], behind: str = "") -> None:
        """Something said without being asked: an alert, a skill drafted overnight, "Shall we pick up where we left
        off?". It is in no exchange, but it is what "what was that?" and "no thanks" are said to now. behind: an alert
        said just before, which is asked about as well then."""
        self.conversation.unasked = " ".join([behind, *lines] if behind else lines)
        self._model_answered_at = None   # ("no, it's still printing": nor does that put the model's last answer right)
        await self.speak_lines(lines)

    async def _say_alerts_first(self, lines: list[str], heard: list[str]) -> None:
        """In the conversation the watch opened for them. Said to the end, it turns its microphone on for the answer."""
        await self._say_alert(lines, heard)
        await self.stop_tts()
        self._handed_back = time.monotonic()

    async def speak_lines(self, lines: list[str]) -> None:
        await self.start_tts()
        await self.speak(self._lines(lines), None)

    async def speak(self, sentences: AsyncIterator[str], turn: Turn | None) -> int:
        prepared = Prepared(self.ctx, sentences)
        try:
            return await self.play(prepared, turn)
        finally:
            prepared.cancel()

    async def _play_out(self, prepared: Prepared, turn: Turn | None,
                        first: str = "") -> tuple[int, BaseException | None]:
        """play() for an answer, and what cut it short (a tap, an alert, the connection): it is an answer all the same,
        and goes on record before that is raised again. It didn't, and "say that again", after the second sample's
        reading was tapped away, read out the first sample's; "no thanks", after a question's answer was, cancelled the
        timer set before it (2026-12-22). Not when they only carry on with the sentence: that reply is taken back."""
        try:
            return await self.play(prepared, turn, first), None
        except (asyncio.CancelledError, Exception) as e:
            if self._continuing:
                raise
            return int(self._first_audio_sent or not self._quiet_turn), e

    async def play(self, prepared: Prepared, turn: Turn | None, first: str = "") -> int:
        """Play a prepared reply; synthesis of the next piece overlaps playback. Returns pieces played. first: a line
        to say in front of it."""
        await self.start_tts()
        played = 0
        self._next_frame_at = None
        lead = [(first, await self.ctx.synthesize(voice_text(first)))] if first else []
        while (item := lead.pop() if lead else await self._next_piece(prepared)) is not None:
            piece, pcm = item[0], await self._in_its_voice(item[1])
            if played == 0:
                if not self._hold.is_set():  # they may be carrying on with the question
                    try:
                        await asyncio.wait_for(self._hold.wait(), HOLD_MAX_S)
                    except asyncio.TimeoutError:
                        self._hold.set()
                gap = MIN_START_GAP - (time.monotonic() - (self._tts_started_at or 0))
                if gap > 0:
                    await asyncio.sleep(gap)
                if turn:
                    turn.mark("first_sentence", prepared.first_sentence_at)
                    turn.mark("first_audio")
                await self.send_json({"type": "llm", "emotion": "talking"})
            log.info("say: %s", piece)
            trace.add("say", text=str(piece), **({"whispered": True} if self._whispers() else {}))
            if self._on_watch() and (piece == LOOKING or piece in LOOKING_HERE.values()):   # the cloud shows where
                await self.send_json({"type": "search", "where": "online" if piece == LOOKING else "own"})
            self.conversation.spoke_at, self.conversation.last_said = time.monotonic(), str(piece)
            self._first_audio_sent = True
            self._sounds_since = self._sounds_since or time.monotonic()
            await self.send_json({"type": "tts", "state": "sentence_start", "text": piece})
            for packet in self.opus_out.packets(pcm):
                await self.send_frame(packet)
            played += 1
        if prepared.error is not None:
            raise prepared.error
        if played:
            for packet in self.opus_out.encode(_SILENCE):
                await self.send_frame(packet)
            # (the watch waits for its own speaker before it listens: every moment sooner is a word that isn't lost)
            remaining = (self._next_frame_at or 0) - time.monotonic() + \
                (0.0 if self._on_watch() and self._their_turn_next() else TAIL_MARGIN_S)
            if remaining > 0:
                await asyncio.sleep(remaining)
            # Said to the end: a print offered in this reply is open from now, for its yes (_offer) -- in this
            # conversation, and kept for the watch's next one. Not over a connection already gone.
            if (unheard := self._unheard) is not None and unheard[2] is asyncio.current_task() and not self.closed:
                self._unheard = None
                self._meant = (unheard[0], time.monotonic(), unheard[1])
            if self._act is not None and self._act.over and not self.closed:   # (and so is what came of an act)
                self._act = None
        await self.stop_tts()
        if played and self.ctx.snapshots_wanted > 0:  # debug: see the caption as the puck shows it
            self.ctx.snapshots_wanted -= 1
            # Before any update reboot, and waiting for the upload, or the reboot would cut it off.
            base = self.links.base if self.links else f"http://{self.host}:{self.ctx.settings.port}"
            await self.call_device_tool("self.screen.snapshot", {
                "url": f"{base}/puck/snapshot?key={self.ctx.new_snapshot_key()}",
                "quality": 85}, wait_s=SNAPSHOT_WAIT_S)
            status = await self.call_device_tool("self.get_device_status", {}, wait_s=3.0)  # debug
            log.info("puck status: %.400s", json.dumps((status or {}).get("result", status)))
        if played and turn is not None:
            await self._maybe_sync_net()
            await self._maybe_update()
        return played

    async def _next_piece(self, prepared: Prepared) -> tuple[str, np.ndarray] | None:
        """The next thing to say. While there's nothing yet and the last one has finished playing
        ("Searching online."), the puck looks thoughtful instead of mouthing silence."""
        if not prepared.queue.empty() or self._next_frame_at is None:
            return await prepared.queue.get()
        waiting = asyncio.ensure_future(prepared.queue.get())
        try:
            done, _ = await asyncio.wait({waiting}, timeout=max(0.0, self._next_frame_at - time.monotonic()))
            if not done:
                prepared.caught_up.set()
                await self.send_json({"type": "llm", "emotion": "thinking"})
                if await waiting is not None:
                    await self.send_json({"type": "llm", "emotion": "talking"})
            return await waiting
        finally:
            waiting.cancel()

    async def _maybe_sync_net(self) -> None:
        """The server has Wi-Fi networks (or a new way home) that this puck doesn't: ask it to check
        in now, in the background (it never reboots for this), rather than at its next start-up or
        hourly check-in, which might come after it has been carried off. Once per session."""
        away, devices = getattr(self.ctx, "away", None), getattr(self.ctx, "devices", None)
        if self.body.kind != "puck":
            return  # the watch keeps its own Wi-Fi networks
        if self._net_nudged or away is None or devices is None or away.key_for(self.device_id) is None:
            return
        net = (devices.get(self.device_id) or {}).get("net") or {}
        current = away.payload()["sync"]
        if current in (net.get("sync"), net.get("sent")):
            return  # up to date, or sent at its last check-in
        self._net_nudged = True
        log.info("%s holds an older Wi-Fi list: asking it to check in now", self.device_id)
        await self.call_device_tool("self.network.check_in", {})

    def _on_watch(self) -> bool:
        return getattr(self, "body", None) is not None and self.body.kind == "watch"

    async def _show_reading(self, card: dict) -> None:
        """A machine's reading on the watch's screen too (a NanoDrop's: the number and its curve), so it is still
        there after Puck stops talking. Only the watch has the tool; older watch apps answer "Unknown tool", and the
        reading is said either way."""
        if self._on_watch():
            await self.call_device_tool("self.screen.reading", card)

    def _skills_here(self) -> list[tuple[str, str]]:
        """(what it does, how to ask) for each skill that can run for this body now: for "what can you do?"."""
        try:
            return skills_mod.registry().said_here(situation_mod.of(self))
        except Exception:  # noqa: BLE001 -- the list of what Puck can do never fails for want of its skills
            log.exception("couldn't list the skills")
            return []

    def _judge_the_pause(self, text: str, version: int, heard_s: float) -> None:
        """The words heard so far, transcribed during a pause: a whole question ends the pause sooner, half a
        sentence makes it last longer (turnend.py). On the watch, where the wait was a fixed second; only while
        nothing has been said since the words were taken, or they are no longer all there is."""
        ep = self.endpointer
        if not self._on_watch() or not ep.in_speech or ep.speech_version != version or self.busy:
            return
        if self._dictation is not None or self._noise is not None or self._mic_check is not None \
                or self._training is not None or self._guest is not None:
            # Writing a lab entry, recording the room, checking the microphone, collecting training clips: those
            # keep every sound and have pauses of their own. A stale guess must never shorten one of theirs.
            return
        verdict = turnend.finished(text)
        if verdict == "done" and (cmd := self.command_for(text)) is not None and cmd.kind in ASKS_BACK:
            verdict = "more"   # "Set a timer." would be asked "for how long?": the length is likely on its way
        if verdict == "done" and heard_s < WATCH_QUICK_MAX_SPEECH_S:
            ep.end_this_pause_after(WATCH_DONE_SILENCE_MS / 1000)
        elif verdict == "more":
            ep.end_this_pause_after(WATCH_MORE_SILENCE_MS / 1000)
        else:
            return
        log.info("the words so far sound %s: this pause ends after %.1f s", "finished" if verdict == "done" else
                 "unfinished", (WATCH_DONE_SILENCE_MS if verdict == "done" else WATCH_MORE_SILENCE_MS) / 1000)

    def _overheard(self, text: str) -> bool:
        """On the watch, "yeah, yeah" to nobody: a stray touch had started it, it caught someone nearby
        agreeing, and it asked out loud what they were agreeing with (2026-12-15). It is an answer
        only if Puck has just said something. (Not conversation.idle_seconds(): an answer prepared
        while they pause for breath has already touched it.)

        "Got it.", "Okay, thanks.", to what Puck has just told them by itself, wants no answer either: the model was
        asked, and talked on about something else (2026-12-22)."""
        if not commands.is_backchannel(text):
            return False
        if self.conversation.unasked and not self.conversation.last_said.rstrip().endswith("?"):
            return True
        return self._on_watch() and time.monotonic() - self.conversation.spoke_at > ANSWER_WITHIN_S

    def _about_net(self) -> str:
        """How it reaches the server, from what it reported at its last check-in and where Puck runs (situation.py):
        this named the old server for two days after Puck had moved to the Tiiny box (2026-12-20)."""
        here = situation_mod.of(self)
        if self.body.kind == "watch":   # it may be on Wi-Fi or on the phone's link: it doesn't say
            return here.connection()
        devices = getattr(self.ctx, "devices", None) or {}
        net = (devices.get(self.device_id) or {}).get("net") or {}
        ssid = "".join(ch for ch in str(net.get("ssid") or "") if ch.isprintable())[:32].strip()
        return here.connection(ssid)

    async def _maybe_update(self) -> None:
        """After an answer (never mid-question): install a newer build over Wi-Fi by rebooting."""
        if self._question_open() or self._just_asked() or self._dictation is not None or \
                self._training is not None or self._noise is not None or self._mic_check is not None or \
                self._guest is not None or self._alerts_waiting:
            return  # mid-flow ("For how long?", "Say yes to start it.", dictating, training, the mic check): not now
        pending = (self.ctx.pending_update(self.device_id, self.host, links=self.links) if self.links
                   else self.ctx.pending_update(self.device_id, self.host))
        if not (pending["app"] or pending["assets"]):
            return
        if await self.timers_running():  # a reboot mid-timer could make it ring late: wait
            log.info("update pending for %s, but a timer is running: not rebooting yet", self.device_id)
            return
        status, value = await self.device_tool("self.power.status", {}, wait_s=2.0)
        if status == "ok" and isinstance(value, dict) and power.update_waits_for_power(
                value.get("level"), value.get("battery_present") and not value.get("usb_power")):
            log.info("update pending for %s, but it is on battery at %s%%: waiting for the charger",
                     self.device_id, value.get("level"))
            return
        if pending["app"] and (note := getattr(self.ctx, "note_update_reboot", None)) is not None:
            note(self.device_id)   # counted: one that never fetches it stops being rebooted for it
        log.info("update pending for %s (app: %s, assets: %s); rebooting it", self.device_id,
                 pending["app"], bool(pending["assets"]))
        self._first_audio_sent = True  # nothing to listen for now
        await self.speak(self._lines(["Hold on, I'm installing an update. Back in about a minute."]), None)
        if pending["assets"]:
            self.ctx.note_assets_push(self.device_id)  # counted: a puck that never fetches stops being asked
            await self.call_device_tool("self.assets.set_download_url", {"url": pending["assets"]})
            await asyncio.sleep(0.5)  # let it save the URL before rebooting
        await self.send_json({"type": "system", "command": "reboot"})

    async def call_device_tool(self, name: str, arguments: dict, wait_s: float = 0.0) -> dict | None:
        """Call one of the puck's own MCP tools (JSON-RPC over this WebSocket). With wait_s, wait
        that long for its result and return it (None on timeout or when not waiting)."""
        self._mcp_id += 1
        call_id = self._mcp_id
        waiter = None
        if wait_s > 0:
            waiter = self._mcp_waiters[call_id] = asyncio.get_running_loop().create_future()
        await self.send_json({"type": "mcp", "payload": {
            "jsonrpc": "2.0", "id": call_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}})
        if waiter is None:
            return None
        try:
            return await asyncio.wait_for(waiter, wait_s)
        except asyncio.TimeoutError:
            log.warning("puck tool %s gave no result within %.0f s", name, wait_s)
            return None
        finally:
            self._mcp_waiters.pop(call_id, None)
