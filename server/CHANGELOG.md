# Puck Changelog

> **What this is for:** Puck reads the newest entry aloud when you ask what's new, so the
> headlines are written to be heard, not skimmed. The bodies are for reading here.
>
> **Per-release format:** versions follow `MAJOR.MINOR.PATCH`, ISO dates (`YYYY-MM-DD`), and one
> headline a bullet. Each bullet starts with what you would have *seen*, not the name of the thing
> that was changed; function names and file paths belong in the commit message. The watch app's own
> version is named where a release needs one installed.

---

## [1.28.1] — 2026-12-22

### Fixes

- **"What version of the watch are you running?" was answered with the models Puck uses, and no version.** It now gets
  Puck's version and the watch app's, as "what version are you on?" does.

## [1.28.0] — 2026-12-21

### Fixes

- **A print that had started could be reported as "it didn't start".** It then stayed in the queue to be sent again.
  Now a file the printer took always leaves the queue, and Puck watches it from that moment.
- **"Is the bed clear?" could be answered by a yes that came too late, or never heard.** An offer now counts only once
  its question was heard to the end, lasts 90 seconds, survives the watch reconnecting, and a tap, an alert or a lab
  entry lets it lapse. A yes to an offer that lapsed is told so, never answered by the model.
- **Over the watch's lock screen, a printer alert's conversation answers only the printers.** Anything else is "Unlock
  your watch for that." Nothing else of Puck shows over the lock screen, and the microphone stays off until Puck has
  said the alert. Needs watch app 1.7.5.
- **Printer alerts reach you more reliably.** A slow server no longer stops the watch asking; the watch keeps its pace
  while it sleeps, comes back after a restart or an update, and keeps every alert it hasn't said. A stale one isn't
  said, and an alert said late says how long ago.
- **Deleting for good finds more, and says what it couldn't read.** A draft fix or skill made from the deleted words
  goes too, and a file Puck couldn't read is named, never passed over as gone.
- **A crash in the background no longer writes your words into the system's journal.**
- **The dashboard holds sign-ins tighter.** A new token ends every session, even one signing in at that moment, and
  an agent with an old token no longer locks everyone else out. Live pages catch up after a restart, and drop an
  exchange the moment it is deleted.
- **A Qubit file that quotes its decimal commas is read right.** "0,105" was taken as 105.
- **The watch repeats a sentence cut off when the earbuds drop.** It never did on a real watch: the call that tells it
  was never registered.

## [1.27.0] — 2026-12-21

### New features

- **When a print stops for you, Puck says so on your watch at once, over whatever it is doing.** The printer needs
  you at its screen, has an error, paused, stopped, or Puck can't reach it while it prints: the watch buzzes like an
  alarm, comes up, and Puck says what happened, so you can answer "pause the Prusa". It says when a print finishes
  too. A pause you asked Puck for is no alert. Needs watch app 1.7.0; off in the dashboard's settings.

## [1.26.0] — 2026-12-21

### New features

- **The dashboard has a Voice tab: the voice tuner, served by Puck itself.** Shape a voice by ear in the browser, with
  the very model files Puck speaks with. It starts from Puck's own voices, and "Give it to Puck" keeps the voice and
  speaks with it at once. Nothing on the tab comes from another host.

### Fixes

- **The count of fixes waiting showed on the dashboard's Settings tab.** It belongs on "Puck's own", and now it shows
  there again, goes when none is waiting, and keeps up when one more comes.
- **One of Puck's own tests couldn't even start when the whole suite ran.** The voice tuner's tests run now, with all
  the others.

## [1.25.1] — 2026-12-21

### Fixes

- **"Can you print please?" was asked what to print, though one print was waiting.** Now Puck offers the waiting print,
  and asks whether the bed is clear.
- **"Print what is queued up" searched the web for printer queues in Windows.** Now it means the print that is
  waiting, as do "whatever's queued" and "the one in the queue". "What's queued up?" lists the queue.

## [1.25.0] — 2026-12-21

### New features

- **Puck can start a print on the Prusa, after asking whether the bed is clear.** Put a sliced file in its queue, then
  say "print the P4 case on the Prusa" on your watch. Puck says how long it takes and how much filament, then asks
  "Is the bed clear?", and only your yes starts it. It checks the printer first: idle, the filament it was sliced
  for, the right nozzle.
- **Ask Puck what's waiting to print.** It names each print in the queue, with its time and filament. The dashboard
  lists them too, but a print only starts by voice.

## [1.24.0] — 2026-12-21

### New features

- **The dashboard shows your conversations as they happen.** Each exchange appears the moment Puck hears it: what it
  heard, whether a command, the model or a search answered, what it said, and how long the first word took. Each one
  can play its recording. It shows the same verdicts the nightly review would give.
- **Flag an exchange from the dashboard and it goes in that night's review.** It is listed under "Flagged by you",
  with why if you said. Deleting the exchange deletes its flag too.

## [1.23.0] — 2026-12-21

### New features

- **The dashboard has a Readings page.** Every NanoDrop reading is listed by day. Its spectrum is drawn in Puck's dots,
  and up to four can be laid over each other to compare. Point at a curve for its value; the raw file downloads in one
  click.
- **Qubit readings come in from its USB drive.** Save the Qubit's data to its drive as usual, then pick the file on
  the Readings page. Only readings that aren't there yet are added, and the import goes in your notebook.

## [1.22.0] — 2026-12-21

### New features

- **The NanoDrop reads weak samples five times more finely.** A blank now covers both of its paths. A sample is read
  at 1 mm first, and only a strong one, over about 500 nanograms per microliter, at the short path. The watch's card
  says which.
- **Puck measures the NanoDrop's short path on your own samples.** Anything in range at both paths is read at both,
  and the ratio is kept, so a strong sample doesn't jump where the paths change over. It need not be the nominal 5.

### Bug fixes

- **The first NanoDrop readings were five times too low.** The instrument measured at its short path and Puck worked
  it out at 1 mm, so a reading came out at about a fifth of what it was.

## [1.21.0] — 2026-12-21

### New features

- **Puck runs your NanoDrop.** Say "blank" with the buffer on and the arm down, then "measure" on the sample, or
  "measure RNA". Puck says the concentration and both ratios, shows the number and the spectrum on the watch, writes
  the reading in your notebook, and keeps the whole spectrum. It won't measure without a blank from the last half hour.
- **Machines that only speak USB can reach Puck through a stick.** A small computer beside the machine passes its USB
  to Puck over the network. Until a hardware stick is ready, a laptop can be the stick.

## [1.20.1] — 2026-12-21

### Bug fixes

- **"What's the status on Jacques?" is answered with Jacques' status.** The model said "I can't see Jacques from here",
  and the same for Branzino and the Prusa printer: "the status on" wasn't a way of asking yet, nor a machine's name with
  "printer" after it.
- **"Do you have control of my OpenTrons?" says what Puck can do with it:** check how it is and what it ran last, and
  switch its deck lights, but not start runs. The model had said no.
- **Your machines answer to the names you use:** the resin printer, the Opentrons or the OT2, the Prusa printer or the
  filament printer, as long as you have only one of each kind.
- **"What's the brightness in the room?" reads the watch's light sensor.** It searched the web.

## [1.20.0] — 2026-12-21

### New features

- **"What's new?" says it in plain words, and "what do the updates mean?" explains them.** Puck reads its own release
  notes, never the web: which version and what kind of release, then what changed in a sentence or two, which the box's
  model makes from the notes; ask again, and it goes through the changes one by one. "Summarize the updates" and "what
  do they mean?" are answered from the notes of the last few releases. Asked these, Puck used to search the web and
  find a web editor called Puck, or say it had no update information.
- **A fix waiting for you opens on your watch as Puck says so, and the watch tells you when it is in.** The
  conversation stays open while you read it, and "A fix is waiting" stays at the top of the screen until you decide,
  even after the conversation ends. Approve and Decline each take a second tap at the top now, so a stray tap can't set
  a good fix aside either. After you approve one, Puck restarts to take it in, and the watch checks back quietly and
  shows "The fix is in". The fix's screen is readable too: the cloud makes way, as a ring at the edge. (Watch app
  1.6.22)
- **"What can you do?" is short: four sentences, not twenty-three.** "Everything you can do" gives the whole list, and
  "what can you do, with examples" how to ask for each.
- **"All your voices" names every one,** American and British, women and men.
- **The night's jobs give way when you talk to Puck.** A draft the box was writing overnight stops the moment you open
  Puck, and waits until you're done.

### Bug fixes

- **"Tell me if there's anything waiting for my approval" lists what's waiting.** The model answered it instead, and
  said "nothing is waiting" while a fix was. The model is also told now that it can't see what waits.
- **A "Hey Puck" heard as "APUC" is taken as the call.** Puck answered "I'm Puck, not APUC" instead of the question.
- **"Slow down your voice by 2 percent" does just that, and a voice kept faster says so when you switch to it.** CASE
  came back at 241 percent of its own speed without a word, and it took "talk slower" four times.
- **"Return to normal voice", "calibrate the wrist snap" and "what's your current version?" are understood.** The
  version answer gives Puck's own version as well as the watch app's.
- **The night's memory keeps a fact written with units.** "100 mg/L" was said as "100 milligrams per liter", and a true
  fact was dropped over the "L".
- **The night's fixes learn from what Puck worked out you meant.** The review's sentences said another way and
  understood now reach the fix loop: one night had eight, and it drafted none.
- **The detailed log keeps all of an exchange where you kept talking after a pause.** Its second half was lost.
- **Puck no longer tells its model it runs on an ESP32 with a round screen** while you talk to it on your watch.

## [1.19.0] — 2026-12-21

### New features

- **Puck fixes its own code overnight when it didn't understand you, and you approve each fix on your watch.** The
  nightly review finds what Puck missed; at night the box's own model suggests a new wording for one of Puck's
  patterns, Puck writes the change itself, and all of Puck's tests check it in a copy of Puck. Nothing changes until
  you approve it on your watch's screen: "A fix is waiting" at the top opens it, and Approve takes a second tap. Never
  by voice. Puck then restarts with it, and if it can't start, it puts its old code back by itself. "Undo the last
  fix" takes one out again. (Watch app 1.6.19)
- **"What's waiting for me?"** Puck lists the fixes waiting and the skills it drafted from your wish list, and
  mentions them once, after your first question the morning after.
- **Turn on a drafted skill by voice.** "Turn on the coin flip skill", to your own watch or puck: Puck says what it
  does, and turns it on when you say yes. "Decline the coin flip skill" deletes it.

## [1.18.1] — 2026-12-21

### Bug fixes

- **A machine's name heard wrong still finds the machine, and the model no longer makes up how one is.** Puck's ear
  writes "Jacques" as "Jack", and the model, asked how "Jack" was doing, answered with another machine's numbers from
  earlier in the conversation. Now a name that sounds like one of your machines' is matched by its sound: a
  question is answered, the machine named first, and an act is offered and waits for your yes. Only a word no
  dictionary has counts as a name heard wrong: "how's the strain doing?" is about a strain, "is the oligo done?"
  about an oligo, and "how's Jake doing?" about Jake, whatever they sound like. The model is told it can't see your
  machines, so it never says how one is.
- **An OT-2 left alone for ten days no longer ends up with a failing health check.** Its server reads a folder that
  the robot's own system clears once nobody has read it for ten days (a slip in Opentrons' startup file puts it in
  /tmp), and from then on the check fails until the robot restarts.
  Puck now reads an OT-2's health every six hours, which keeps the folder, and asks nothing else of it.

## [1.18.0] — 2026-12-20

### New features

- **Puck can check on your machines.** Ask "how's Jacques?", "what's the Prusa printing?", "how long left on
  Branzino?" or "how are my machines?", and Puck asks each one. It reads the OT-2 through its robot server, the Prusa
  through PrusaLink with the same password your own prints use, the Elegoo through its own local
  protocol, the reShape incubator through reShape's cloud once you have a key, and your computers through a small
  agent of Puck's. Only machines you enrolled are listened for.

- **Puck may switch Jacques' lights and pause a print, and nothing more.** "Turn on Jacques' lights", "pause the
  Prusa" or "pause the print": Puck says what it is about to do, then does it. Starting a run or a print is never
  offered. "Stand down" stops every act, and the nightly drafting, until you say "stand up".

### Hardening

- **On your computers, Puck can run one small agent and nothing else.** Its key is locked to that agent: no shell,
  no forwarding, and every call is written down on the computer. Deleting one line shuts Puck out.

## [1.17.0] — 2026-12-20

### New features

- **You can teach Puck a routine by voice.** Say "when I say gel time, set a 45-minute gel timer and note that the
  gel started", and from then on "gel time" does both, in order. Puck says back what it understood of each step, so
  a step it heard wrong is caught at once. "What routines do you know?" lists them, and "forget the gel time routine"
  deletes one. A step can only be something you could have said yourself: timers, a note, the to-do list, the light,
  the screen and the volume, each done exactly as if you had said it, with all its checks. Words that already mean
  something when you talk, like "yes please", "go on" or "next", can't start a routine. Routines live in routines.md
  in your notebook, where you can edit them.

- **Puck keeps a wish list, and drafts a skill for each wish overnight.** Say "I wish you could read the plate
  reader", and it goes on the list in wishes.md in your notebook. At a quarter to four, when nobody has talked to
  Puck for ten minutes, the box's own model drafts a skill for each new wish, at most three a night, or asks the one
  thing it needs to know first. Nothing it writes runs: a draft is checked without being run, and waits in your
  skills folder until you have read it and approved it. "What's on my wish list?" says what came of each wish, and
  `tools/puck skills decline NAME` says no to a draft. On the box, its model drafted a coin flip in 15 seconds and a
  converter from OD600 to cells per millilitre in a minute and a half, both right the first time.

### Hardening

- **A skill of yours that runs away can no longer stall Puck.** Each of your skills now runs in a process of its
  own. When it takes longer than half a minute, Puck stops it at once, even a sum that never ends, which a thread
  never could, and starts it again from the approved file the next time it is asked. It runs at a lower priority,
  with a ceiling on its memory, with none of Puck's keys and nothing of Puck's memory in reach.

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
