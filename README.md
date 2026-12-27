# Puck

A hands-free voice assistant for a lab bench, running on your own hardware.

You talk to a watch on your wrist. A server on your own machine hears you, answers out loud, and
handles the things a bench needs while your gloves are on: timers, dilutions and molarities, a lab
notebook you dictate into, protocols read step by step, and questions answered from the web or from
your own notes.

It was built for one scientist in a phage lab and has been used there every day. This repository is
that system with their data taken out. It works, it is opinionated, and it was tested in one place by
one person: read **Limits** before relying on it.

## What it does

- **Timers** by voice ("twenty minutes for the gel", "how long left?", "cancel that"). On the watch they
  are real alarms and ring without the server.
- **Lab maths it works out itself.** Dilutions, molarity, grams to weigh, C1V1, unit conversions.
  The arithmetic is done in code, never by the language model. A strength the model states from
  memory (a concentration, a molarity) is not spoken unless a page it looked at, or you, said it.
  If it isn't, Puck says it couldn't check the number.
- **A lab notebook by voice.** "Start a lab entry", talk, "end entry". Entries are dated Markdown
  files. Notes, to-dos and things to remember work the same way.
- **Protocols step by step**, from Markdown files: "next", "back", "repeat", and a timer per step.
- **Questions** answered by a language model. It searches the web or papers (OpenAlex, Europe PMC)
  when a question needs a source, and says where the answer came from.
- **Memory.** It remembers the day's conversation and, overnight, a few lasting facts about your
  work. These only come from things you said, never from Puck's own answers.
- **Deleting for good, and showing it.** Say "forget what I just said", and the exchange goes from every
  place Puck keeps anything, along with what it learned from it. Then every file is read again to check, and you
  get a receipt that holds no words and can be checked again later. A whole day, everything it heard, or a factory
  reset work the same way.
- **A voice of your own.** "Change your voice to…" switches between ready-made voices. To make one by ear,
  the voice tuner is a web page that runs Puck's speech model in your browser, with dials for pitch, inflection,
  formant, speed and tone: https://atinygreencell.github.io/Puck/ (or `voice-tuner/` here). It saves the voice as
  a small file, and `tools/puck-voice apply` gives it to Puck.
- **Your machines.** Puck checks on the machines you enroll -- an Opentrons OT-2, Prusa and Elegoo printers, a
  reShape incubator, your computers (through an agent that can run its named actions and nothing else) -- and does a
  few safe things where you allow it: an OT-2's deck lights, pausing a print. "How's the Prusa?", "how long left?",
  "how are my machines?". A NanoDrop ND-1000 is blanked and read by voice, its spectrum drawn on the watch, through a
  small "Puck stick" beside it: a computer that puts the instrument's USB on the network for Puck. On the dashboard it
  has a tab of its own that does everything it can do: DNA, RNA, protein, cultures, whole spectra.
- **An emergency stop you can take back.** One touch of the red button on the watch or the dashboard, or "Freeze!", "Stop
  everything!", "Stop Jacques!", and the machines Puck may act on stand still, at once and with nothing announced first.
  Resume lets go on what that paused, and nothing else; Kill ends the jobs. A machine counts as standing once it says so
  itself, and one that can't be reached is named, for you to stop by hand. It asks each machine's own software over the
  network: for a fire, or a hand that is caught, pull the plug. (Tried on stand-ins that act as the published firmware does,
  not on real machines yet.)
- **Your next machine.** [PUCKIFY.md](PUCKIFY.md) goes step by step from an instrument on the bench to one that Puck
  drives, over USB or Ethernet, through a stick or on your network: one Python file gives it its voice commands, its tab
  on the dashboard and its API. The sticks together are the Puck net, updated over Wi-Fi.
- **Prints that start when you say, and alerts when they stop.** Put a sliced file in a printer's queue and say
  "print the case on the Prusa": Puck says how long it takes and how much filament (read from the file), checks the
  printer is idle with the right filament and nozzle, asks "Is the bed clear?", and starts exactly that file on your
  yes. When a print stops for you -- the printer needs you at its screen, an error, a pause, or it finishes -- your
  watch buzzes like an alarm and Puck says so, over whatever it was doing.
- **A dashboard, for you and for your agents.** One JSON API, and a page built on it alone: how Puck is, the
  notebook (every version of an entry kept), the memory, settings, your machines and the prints waiting, a tab for
  each instrument that has one, NanoDrop and Qubit readings, conversations as they happen (with their recordings), Puck's skills and fixes, its log and
  nightly reports. Its Voice tab is the voice tuner, run from Puck's own model files.
- **Skills, routines and wishes.** Abilities are drop-in Python files; yours run only once you approve them, and
  only as approved (by their hash). Teach a routine by voice ("when I say gel time, set a 35-minute timer and note
  that the gel started"); wish for something and Puck drafts a skill overnight for you to approve.
- **Fixes to its own code**, drafted overnight from what it didn't understand, approved only on the watch's screen
  with a signature from the watch's key, and undone in one step.
- **Hardware for the stick**: `hardware/p4nano-case`, an OpenSCAD case for the ESP32-P4-NANO board, with its fit
  checks; Puck printed its first one itself.
- **On the watch:** heart rate and steps on request, a flashlight, a red night mode for dark rooms,
  a three-tap way to make it stop talking, and a tile that is Puck itself, with your timers around it.
- **From an iPhone or an Apple Watch**, through a Siri Shortcut that asks the same Puck.
- **Optional:** a voiceprint that can ignore voices other than yours (weak; see Limits), wake-word
  training data, and access from away via Tailscale.

## Limits

- **One user, English only, one lab.** Puck has no accounts, and everything is shared by whoever
  talks to it. At home, any device on your Wi-Fi that asks gets the key to talk to it, unless you pair
  your watches and leave it at that; on a network Puck doesn't know as home it gives nothing away.
- **The voiceprint is weak.** On a small microphone across a room, two recordings of the same person
  are only about 0.5 alike. It judges only long, clear speech, and "only answer me" is off by default.
- **Answers are only as good as the language model.** The safety checks on numbers were tuned
  against one model family (Qwen's ~35B mixture of experts). A smaller model will decline more often
  and get more wrong.
- **It is not a safety device.** It refuses to guess the numbers it can't check, but confirm anything
  that goes into a flask.
- **Deleting has honest limits**, written down in [server/README.md](server/README.md#your-data-only-yours-and-deleted-for-good-when-you-say-so):
  an SSD may keep old blocks, swap that isn't encrypted may hold what your model server was shown, and copies you
  made elsewhere are yours to delete.
- **Bench hardware.** The firmware for the round-screen bench device (an ESP32-S3 board) is not in
  this repository yet. The watch app and a simulated device are.

## What you need

The honest minimum for Puck to be good at its job, not just to start. `python -m puck_server.hardware`
(after `uv sync`, in `server/`) looks at a machine and says whether it is enough, and why.

| Part | Tested | Minimum that works well | Works, but worse |
|---|---|---|---|
| Language model | Qwen4-35B-A3B on a Tiiny AI Pocket Lab's NPU, 25 to 36 tokens a second | A ~35B mixture-of-experts model (Qwen3-30B-A3B class) at 4-bit, about 20 GB, behind Ollama, llama.cpp's `llama-server`, LM Studio or vLLM: a 24 GB graphics card, or an Apple Silicon Mac with 32 GB or more | 32 GB of memory and no graphics card: it works, but the first word after a long question comes seconds later. Smaller models: untested here; expect more refusals |
| The rest of the server (hearing, voice, memory) | A Linux laptop (8 cores, 32 GB, an 8 GB RTX 3080); and on its own, the Tiiny box's ARM cores | A few processor cores and about 3 GB of memory beside the model | No graphics card: speech recognition (Parakeet) on the processor, 0.2 to 0.3 s a sentence on the Tiiny box's ARM cores |
| Something to talk to | Pixel Watch 4 (Wear OS 7) | Any Wear OS 3+ watch: a Galaxy Watch 4 or later, any Pixel Watch | An iPhone or Apple Watch through a Siri Shortcut (no Puck voice, Siri's); `devsim`, a simulated device, for trying it at a desk |
| Network | Watch and server on one home Wi-Fi | The same | From away: Tailscale, set up separately (read its warning first) |

Everything here runs on any Linux machine with such a model. A Tiiny AI Pocket Lab can be the whole of Puck:
`tools/box-install` sets it up, with the speech model on its NPU (`server/box/`), but it needs Tiiny's own SDK and
toolkit, which are not part of this repository and not public; `tools/box-switch-over` moves a running Puck onto it.

Measured on the tested setups: the first spoken word comes 0.3 to 0.45 s after you stop talking with a
graphics card and the model's read-ahead, and 0.9 to 2.3 s with everything on the Tiiny box. Web search uses
the free public endpoints of Exa, then Parallel. They need no key but have daily limits.

## Getting started

### The quick way

On Linux or macOS, with [uv](https://docs.astral.sh/uv/) installed and a language model server running:

```sh
tools/install                  # add --pull-model to fetch qwen3:30b-a3b through Ollama (about 19 GB)
```

It checks the machine, sets up the server, fetches the hearing, voice and meaning models from their
publishers (about 1 GB, each pinned to a release and checked against its sha256), finds your model server,
writes your settings to `~/.config/puck/puck.env` (readable by you alone), and starts Puck as a service of your
own (systemd on Linux, launchd on macOS). Run it again after an update. Nothing in it needs the administrator.

Try it without any hardware (it synthesises your question, streams it over the real protocol, and
prints what comes back):

```sh
cd server && .venv/bin/python -m puck_server.devsim "How much sodium chloride for 500 mL of 1 M?"
```

### By hand

The server needs Python 3.12 and uv: `cd server && uv sync`. Models go in `server/models/` (they are
not in this repository; `tools/install` lists exactly which files, with their sources):

| File or folder | What it is | Licence |
|---|---|---|
| `asr/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/` | Parakeet TDT 0.6B, from the sherpa-onnx releases | CC-BY-4.0 |
| `asr/cohere-transcribe-2.0/` | Cohere Transcribe 2 (optional, needs a GPU and `cohere-requirements.txt`) | check Cohere's terms |
| `kokoro-v1.0.int8.onnx` (or `kokoro-v1.0.onnx`), `voices-v1.0.bin` | Kokoro TTS, from the kokoro-onnx releases | Apache-2.0 |
| `embeddinggemma-300m/` | EmbeddingGemma 300M (ONNX), to match reworded commands | Gemma terms |
| `speaker/wespeaker_en_voxceleb_CAM++.onnx` | CAM++ speaker model, for the optional voiceprint | Apache-2.0 |

Point it at your language model and start it:

```sh
export PUCK_MODEL_API=openai                         # llama-server, LM Studio, vLLM; "ollama" (the default) for Ollama
export PUCK_MODEL_URL=http://127.0.0.1:8080          # where it listens
export PUCK_LOCAL_MODEL=qwen3-30b-a3b                # whatever it serves
export PUCK_STT_MODEL=parakeet                       # without an NVIDIA GPU
.venv/bin/puck-server
```

Every setting is listed in [server/README.md](server/README.md#running).

### The watch

**The ready-made app** is on the [Releases](../../releases) page. It has no addresses built in: install it, then
tell it where Puck is, from your computer, with the watch on adb (Wireless debugging):

```sh
tools/watch-install puck-watch.apk
adb shell am broadcast -a net.puck.watch.SETUP -n net.puck.watch/.Setup --es home 192.168.1.10:8000
```

`home` is your server's address on your Wi-Fi (`tools/install` prints the exact line). Add
`--es away https://<name>.<tailnet>.ts.net` if you set up access from away; the watch then shows a code to
approve on the server (`tools/puck-net pair`), and from then on it is paired: it trusts only answers signed with
its own key, and follows Puck by itself if Puck's address on your Wi-Fi changes. Only adb and the system can send
that setup message.

That is the last time you need adb for it. Give a later version to your server, `tools/watch-publish puck-watch.apk`, and
the watch puts it in by itself, first thing when you next wake Puck ([how](watch/README.md#over-the-air)).

**To build it yourself**, set `puckServer` (and `puckAway`, if any) in `watch/gradle.properties` and build a
**release** build (debug builds decode audio too slowly):

```sh
tools/watch-build
tools/watch-install        # the first time, with the watch on adb
tools/watch-publish        # from then on, over the air
```

An app you build is signed with your own key, so it can't be installed over the ready-made one: uninstall
that first. Tap the watch to talk, tap three times to make it stop, and press the crown to leave.

### An iPhone or an Apple Watch

There is no Apple app, but a Siri Shortcut can ask the same Puck and read the answer out, from an iPhone,
an Apple Watch, a HomePod or CarPlay: [the recipe](server/README.md#apple-watch-and-iphone-puck-through-a-siri-shortcut).

### From away

Puck is only on your own network unless you choose otherwise. Tailscale can reach it from away: **Serve** keeps
it to your own devices on your tailnet, **Funnel** puts it on the internet, where only a paired watch or a
Shortcut's own token gets in. Either way you are opening a door to everything Puck keeps: read
[the warning](server/README.md#away-from-home-tailscale-funnel-and-the-wi-fi-list) before you do.

## How it fits together

```
watch  ── WebSocket: Opus audio up and down, JSON control ──>  server
                                                               │
         voice activity, end of sentence (turnend.py)          │
         speech recognition (speech.py, cohere.py)             │
         commands, matched in code (commands.py, meant.py)  ───┤── timers, notebook, protocols, lab maths
         everything else: the language model (tiiny_brain.py)  │     with checks on every number it says
         text to speech (speech.py, voice_card.py)  <──────────┘
```

The protocol is compatible with the open-source xiaozhi-esp32 firmware, so an ESP32 board running
a fork of it can be Puck's body as well as the watch. The session (`session.py`) decides what a
sentence is: a command, an answer to a question Puck asked, part of a lab entry, or a question for
the model.

## Your data

Everything Puck keeps stays on the machine it runs on, readable by its own user only. Only the words of a web
search, a place for the weather, the watch's public address (to find the town) and a paper search ever leave it,
and each is written down with exactly what went out: never your notebook, your dictated entries, your to-do list,
what Puck remembers about you, or any audio. Your language model server sees each question with the day's
conversation, so keep that on your own machine too.

- **Puck's own log** has every line, words included (`tools/puck-log`); the system journal gets the same lines
  with the words left out.
- **The rich log** keeps each exchange whole: what was heard, what the model was shown and wrote back, every page a
  search found. It is there so you can find out why Puck answered as it did, or hand a day of it to a coding
  assistant of your own. `PUCK_RICH_LOG=off` keeps none.
- **Deleting:** "forget what I just said", or `tools/puck-forget --last | --words ... | --day ... | --reset brain |
  --reset factory`. Each ends with a check of every file and a receipt you can check again later
  (`--verify`). How it works, how its tests prove it, and what it can't promise:
  [server/README.md](server/README.md#your-data-only-yours-and-deleted-for-good-when-you-say-so).

## Extending it

[AGENTS.md](AGENTS.md) is written for a coding agent or a person adding to Puck. It covers where things
live, how to add a command, how the checks on numbers and on deleting work, and how to run the tests (about 4,400
of them, a minute or two).

## Licence

MIT, for the code in this repository. The models are separate downloads with licences of their own
(above).
