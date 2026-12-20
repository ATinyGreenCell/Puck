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
- **On the watch:** heart rate and steps on request, a flashlight, a red night mode for dark rooms,
  and a three-tap way to make it stop talking.
- **Optional:** a voiceprint that can ignore voices other than yours (weak; see Limits), wake-word
  training data, and access from away via Tailscale Funnel.

## Limits

- **One user, English only, one lab.** Puck has no accounts, and everything is shared by whoever
  talks to it.
- **The voiceprint is weak.** On a small microphone across a room, two recordings of the same person
  are only about 0.5 alike. It judges only long, clear speech, and "only answer me" is off by default.
- **Answers are only as good as the language model.** The safety checks on numbers were tuned
  against one model (see below). A smaller model will decline more often and get more wrong.
- **It is not a safety device.** It refuses to guess the numbers it can't check, but confirm anything
  that goes into a flask.
- **Bench hardware.** The firmware for the round-screen bench device (an ESP32-S3 board) is not in
  this repository yet. The watch app and a simulated device are.

## What you need

The honest minimum for Puck to be good at its job, not just to start:

| Part | Tested | Minimum that works well | Works, but worse |
|---|---|---|---|
| Server | Linux laptop, Core i7-11800H (8 cores), 32 GB RAM, RTX 3080 Laptop (8 GB) | Linux x86-64, 16 GB RAM, NVIDIA GPU with 6 GB or more | No GPU: CPU speech recognition, about 0.5 s more per sentence spoken, and lab words misheard more often |
| Language model | Qwen4-35B-A3B on a Tiiny AI Pocket Lab NPU box, about 25 tokens/s | A model of the ~30B mixture-of-experts class behind an Ollama-compatible `/api/chat` | Smaller models: untested here; expect more refusals. Or Claude through the API (`PUCK_BRAIN=claude`, paid) |
| Speech recognition | Cohere Transcribe 2 on the GPU, with Parakeet for lab words | The same | `PUCK_STT_MODEL=parakeet` on the CPU |
| Voice | Kokoro (82M) on the GPU, 0.13 s per phrase | The same | Kokoro on the CPU, about 0.5 s per phrase |
| Something to talk to | Pixel Watch 4 (Wear OS 7) | Any Wear OS 3+ watch (Galaxy Watch 4 or later, any Pixel Watch) | `devsim`, a simulated device, for trying it at a desk |
| Network | Watch and server on one home Wi-Fi | The same | From away: Tailscale Funnel, set up separately |

Measured on the tested setup: with the model's read-ahead, the first spoken word comes 0.3 to 0.45 s
after you stop talking for an ordinary question. Speech models use about 5.3 GB of GPU memory, and
the server processes about 7 GB of RAM. Web search uses the free public endpoints of Exa, then
Parallel. They need no key but have daily limits.

## Getting started

The server needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
cd server
uv sync
```

Models go in `server/models/` (about 5.4 GB with Cohere, 1.3 GB without; they are not in this repository):

| File or folder | What it is | Licence |
|---|---|---|
| `asr/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/` | Parakeet TDT 0.6B, from the sherpa-onnx releases | CC-BY-4.0 |
| `asr/cohere-transcribe-2.0/` | Cohere Transcribe 2 (optional, needs a GPU and `cohere-requirements.txt`) | check Cohere's terms |
| `kokoro-v1.0.onnx`, `voices-v1.0.bin` | Kokoro TTS, from the kokoro-onnx releases | Apache-2.0 |
| `embeddinggemma-300m/` | EmbeddingGemma 300M (ONNX), to match reworded commands | Gemma terms |
| `speaker/wespeaker_en_voxceleb_CAM++.onnx` | CAM++ speaker model, for the optional voiceprint | Apache-2.0 |

Point it at a language model. The default brain speaks Ollama's `/api/chat`:

```sh
export PUCK_TIINY_URL=http://localhost:11434        # Ollama, or a Tiiny box
export PUCK_TIINY_MODEL=qwen3:30b-a3b               # whatever your endpoint serves
export PUCK_STT_MODEL=parakeet                      # if there is no NVIDIA GPU
.venv/bin/puck-server
```

Try it without any hardware (it synthesises your question, streams it over the real protocol, and
prints what comes back):

```sh
.venv/bin/python -m puck_server.devsim "How much sodium chloride for 500 mL of 1 M?"
```

Run it for good with the user units in `server/systemd/`: the server, plus three nightly jobs (a
report, long-term memory, and the voiceprint).

### The watch

Set `puckServer` in `watch/gradle.properties` to your server's LAN address and port, and the same
address in `watch/app/src/main/res/xml/network_security_config.xml`. Then build a **release** build
and install it with adb:

```sh
cd watch
./gradlew :app:assembleRelease
adb install -r app/build/outputs/apk/release/app-release.apk
```

Use a release build: debug builds decode audio too slowly. Tap the watch to talk, tap three times to
make it stop, and press the crown to leave.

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

## Privacy

Everything runs on your machines except web lookups. Those carry only the words of your question:
never your notebook, your dictated entries, your to-do list or what Puck remembers about you.
Recordings of your voice are kept in `server/data/audio`, to learn your voiceprint and to train a
wake word, and never leave the server. Logs, conversations and the notebook are plain files you can
read and delete.

## Extending it

[AGENTS.md](AGENTS.md) is written for a coding agent or a person adding to Puck. It covers where things
live, how to add a command, how the checks on numbers work, and how to run the tests (about 1,800 of
them, ten minutes).

## Licence

MIT, for the code in this repository. The models are separate downloads with licences of their own
(above).
