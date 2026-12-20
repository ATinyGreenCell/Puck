# Puck Changelog

> **What this is for:** Puck reads the newest entry aloud when you ask what's new, so the
> headlines are written to be heard, not skimmed. The bodies are for reading here.
>
> **Per-release format:** versions follow `MAJOR.MINOR.PATCH`, ISO dates (`YYYY-MM-DD`), and one
> headline a bullet. Each bullet starts with what you would have *seen*, not the name of the thing
> that was changed; function names and file paths belong in the commit message. The watch app's own
> version is named where a release needs one installed.

---

## [1.16.0] — 2026-12-20

### New features

- **A voice can be higher or lower and still be the same voice.** A voice's recipe now has a pitch, in semitones.
  Kokoro works out a melody for each phrase and then speaks it; Puck now sits between the two and moves the melody,
  so the throat stays the same: a deeper voice, not a recording slowed down. Asked for anything from an octave down
  to an octave up, four voices landed within a twentieth of a semitone, as long as before and as easy for the
  recognizer to follow. The voices you already have are untouched, to the last bit of their sound. A graphics card's
  voice doesn't take a pitch yet, so there such a voice is spoken by the processor.
  `puck-voice try --mix am_onyx:1 --pitch -3`.

- **A voice can be flatter or livelier.** Inflection is how far the melody moves around the middle of each phrase:
  at 0 it is one note, at 1 the voice's own, at 2 twice as lively. TARS and CASE were as level as blending could
  make them; now any voice can be as level as you like.

- **A voice can be a bigger or a smaller speaker.** The formant setting, in semitones, moves the size of the speaker
  and leaves the pitch where it is. The pace can drift a few percent at its ends, because Kokoro's speed moves in
  steps.

- **You can make a voice by ear, in a web page with dials.** The voice tuner (`voice-tuner/`) runs Puck's own speech
  model in the browser: all 28 voices and Puck's ready-made ones to start from, a blend of up to four, dials for
  pitch, inflection, formant and speed, a tone curve to drag, any sentence you type, and the measured pitch and pace
  after every try. It needs no Puck and no install, and nothing you type leaves the browser. What it saves is a small
  file that says how to apply it, for you or for the model that looks after your Puck. Another speech model can be
  added to it as one file.

- **`puck-voice apply` gives Puck a voice made there.** It keeps the voice and switches to it, or only keeps it with
  `--keep`. If the Puck it reaches is too old to know pitch, inflection and formant, it says so instead of dropping
  them without a word.

### Bug fixes

- **`puck-voice` finds a Puck on another machine the way the other tools do.** It had to be told where each time.
  It now reads where Puck is from `~/.config/puck/box`, as `tools/puck` and `tools/puck-log` do, and looks on this
  machine when nothing says otherwise.

## [1.15.0] — 2026-12-20

The first public release, 1.0.0, was taken from version 1.9.1 of the system Puck comes from. From here on the
versions are that system's own, which is why this one is 1.15.0, and why notes elsewhere speak of 1.13 and 1.14.
The watch app is 1.6.18.

### New features

- **Puck runs on any machine that can hold a ~35B model.** Ollama, llama.cpp's `llama-server`, LM Studio and vLLM
  all work (`PUCK_MODEL_API`, `PUCK_MODEL_URL`, `PUCK_LOCAL_MODEL`). `tools/install` sets Puck up on Linux or macOS
  with every download pinned and checked against its sha256, and `python -m puck_server.hardware` says whether a
  machine is enough, and why.

- **Delete anything you said to Puck, for good, and check that it is gone.** Say "forget what I just said", or use
  `tools/puck-forget` for some words, a day, everything it heard, or a factory reset. It deletes from every place
  Puck keeps anything, what it learned from it included, then reads every file again, and gives you a receipt with
  no words in it that can be checked again later. What it can't promise is written down beside it.

- **Puck keeps its own log, and a rich log to learn from.** The system journal no longer gets your words: Puck's own
  log does, on its own machine. The rich log keeps each exchange whole -- what was heard, what the model was shown
  and wrote back, every page a search found -- so you can find out why it answered as it did. `PUCK_RICH_LOG=off`
  keeps none.

- **Ask Puck from an iPhone or an Apple Watch.** A Siri Shortcut sends what you say to the same Puck, with the same
  conversation, notebook and memory, and reads the answer out.

- **A ready-made watch app**, on the Releases page, set up with one adb line. The app fits Galaxy-sized screens and
  runs on Wear OS 3 and up.

- **The watch's tile is Puck itself**, breathing and blinking, with your timers around it, and a tap anywhere talks.

### Fixes

- **On a network that isn't home, Puck stays quiet.** It doesn't say where it is there, or give a token to a device
  that isn't paired. Home networks are known by their router (`python -m puck_server.homenet`).

- **A Shortcut's token opens one door**: the https address from away by default, or plain http at home only, so one
  overheard at home can't be used from the internet.

- **Only a paired watch follows Puck to a new address**, and only on an answer signed with its own key; an unpaired
  one talks only to the address it was set up with, on its own Wi-Fi.

- **Nothing Puck hears or says goes to swap**, which may not be encrypted, where a deleted word could outlive its
  deletion.

- **When earbuds go mid-answer, the last of it is said again at once** on the watch's own speaker, not after all the
  voice already on its way.

- **The first answer after a restart no longer waits** while the model reads the conversation twice.

- **"What is 15 percent of 240?" is answered once**, not "36 is 36".

- **Your watch prefers home Wi-Fi** to the phone's connection when it can reach Puck both ways.

- **A model server that splits its thinking marks, or keeps a stream open without a word,** no longer loses the
  answer or leaves you waiting for ever.

## [1.0.0] — 2026-12-19

### New features

- **Puck is open source.** This is the first public release: the server, the Wear OS app (1.6.11)
  and their tests, taken from a system used every day at one lab bench, with that lab's data removed.

- **Talk to it from your wrist.** Tap the watch and ask. Timers ring on the watch itself, three taps
  make it stop talking, and pressing the crown always quiets it.

- **Lab maths that is worked out, not guessed.** Dilutions, molarity and grams to weigh are
  calculated in code. A strength the language model states from memory is not spoken unless a page
  it read, or you, said it.

- **A lab notebook by voice.** Start an entry, talk, and end it; notes, a to-do list and protocols
  read step by step work the same way, and none of it ever goes into a web search.
