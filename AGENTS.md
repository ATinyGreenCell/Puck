# Working on Puck

For a coding agent, or a person, changing Puck. Read this before your first edit.

## Where things live

| Path | What |
|---|---|
| `server/src/puck_server/app.py` | aiohttp app: config check (`/xiaozhi/ota/`), the voice WebSocket, pairing for away-from-home, conversations kept across restarts |
| `session.py` | One connected device. Hears a turn, decides what it is, answers. The heart of it, and the biggest file |
| `commands.py` | Every spoken command, matched in code with regexes: timers, notes, protocols, volume, training… |
| `meant.py`, `meaning.py` | Reworded commands matched by meaning (EmbeddingGemma), asked about rather than acted on |
| `tiiny_brain.py`, `brain.py` | The language model: prompts, read-ahead, and the checks on every sentence it says |
| `sums.py`, `labcalc.py`, `weighing.py`, `molar_masses.py`, `elements.py`, `density.py` | Lab maths done in code |
| `quickparse.py` | Numbers and units in speech ("one point five millilitres", "10 µg/mL") |
| `speech.py`, `cohere.py`, `voice_card.py` | Speech recognition and text to speech |
| `voices.py`, `pitchgraph.py` | A voice as a recipe: a blend, a pace, a pitch, an inflection, a formant shift, a tone. `pitchgraph.py` gives Kokoro's graph the two inputs that move its pitch |
| `voice-tuner/` | A static web page that runs the same speech model in the browser, for making a voice by ear. `server/tests/test_voice_tuner.py` (needs Node) holds its sums to the server's; a new speech model there is one file in `engines/` |
| `turnend.py` | When a sentence has ended |
| `dictation.py`, `notebook.py`, `todo.py`, `protocols.py` | The lab notebook, the list, protocols |
| `memory.py`, `bigread.py`, `review.py` | Nightly jobs: long-term facts, the daily report |
| `voiceprint.py` | Optional speaker check, the voice check with a friend, and its nightly improvement |
| `bodies.py`, `devsim.py` | What each device can do; a simulated device |
| `privlog.py`, `trace.py` | Puck's own log (words included; the system journal gets the lines without them) and the rich log of whole exchanges |
| `forget.py` | Deleting an exchange, a day or everything from every store, the check that reads every file afterwards, receipts |
| `modelapi.py`, `boxcheck.py`, `hardware.py` | Talking to any model server (Ollama's or OpenAI's API); what the machine can run |
| `homenet.py`, `announce.py`, `away.py` | Which networks are home; saying where Puck is on them (mDNS); pairing and access from away |
| `ask.py` | Questions as text, from a Siri Shortcut: tokens with one door each |
| `machines/` | Enrolled machines and what Puck may do on each (scopes read, act, start): instruments (OT-2, PrusaLink, Elegoo SDCP, reShape), computers through a restricted SSH agent (`agent.py`), the print queue (`prints.py`), printer alerts (`alerts.py`), the emergency stop (`freeze.py`: what every machine is held to; `halts.py`: what is said to each kind; `stop_words.py`: which sentences are one; `../red_button.py`: the watch's request; `../freezing.py`: in a conversation), the NanoDrop (`nanodrop.py`) on a Puck stick (`sticks.py`, `softstick.py`). A kind of machine is one record (`kinds.py`), its dashboard tab one `panel.Panel` (`panel.py`), one that speaks TCP goes through `wire.py`; `skeleton.py` is one to copy, and [PUCKIFY.md](PUCKIFY.md) the way from a new machine to a driver |
| `dash/` | The dashboard: one JSON API (`GET /api/v1` lists it) and a page built on it alone, for people and agents; `voice.py` serves the voice tuner as its Voice tab from Puck's own model files |
| `skills/`, `routines.py`, `wishes.py` | Abilities as drop-in files, approved by hash; routines taught by voice; the wish list, and skills drafted from it overnight |
| `fixes/` | Fixes to Puck's own code, drafted overnight as data, approved only on the watch with its key, undone in one step (`guard.py` undoes one Puck can't start with) |
| `hardware/` | Printed parts, in OpenSCAD, each with checks that run before anything is printed |
| `server/box/`, `tools/box-install` | Running all of Puck on a Tiiny AI Pocket Lab (needs Tiiny's own SDK and toolkit, not included) |
| `tools/install`, `tools/puck-forget`, `tools/puck-log` | Installing on Linux or macOS; deleting and reading the log, here or on another machine over ssh |
| `watch/app/src/main/java/net/puck/watch/` | The Wear OS app. `PuckClient.kt` is the protocol and audio |

## Adding a command

1. Match it in `commands.py`: a regex in a `parse_*` function, returning `Command(kind=...)`. A whole
   utterance must match, not a substring: "next" inside bench talk must not step a protocol.
2. Handle the kind in `Session.run_command` (`session.py`). It is an async generator: each `yield` is
   a sentence said aloud.
3. If it changes something, add the kind to `SIDE_EFFECTS` (`session.py`). If meaning-matching must
   never guess it, add it to `meant.NEVER`.
4. List it in `abilities.py`, so "what can you do?" stays true. A test checks this.
5. Test both directions: the phrasings that should match, and nearby sentences that must not.

## Rules that the code depends on

- **Numbers the model says are checked, not trusted.** `tiiny_brain.a_number_nobody_gave` drops any
  sentence carrying a lab quantity that is in nothing the model was shown. Strengths
  (`UNSOURCED_UNITS`) are never said from the model's memory. Arithmetic goes through `sums.py`
  (`[= 2 * 250]` in the model's text, worked out in code), and a sum may not vouch for lab maths built
  on a number nobody gave. Don't loosen these to make an answer come out. Find out why the check
  fires.
- **Private words never reach a search engine.** Anything dictated, noted or remembered is marked
  (`dictated` on the message), and `Conversation.keep_notes_home` keeps those words out of queries.
  A new kind of record needs the same mark. Message marks must be listed in `app.KEPT_MARKS`, or a
  restart drops them.
- **The watch must never speak or listen unasked.** Leaving the app quiets it, and a recording
  counts only while the conversation that started it is open. Anything that keeps the microphone open
  (`Session._their_turn_next`) needs a way to end that a user can't miss. The one exception was asked
  for: a printer alert (`machines/alerts.py`, `PrinterAlert.kt`) speaks first, over whatever is going on,
  and only then listens; over the lock screen its conversation answers about the printers and nothing else.
- **The emergency stop waits for nothing, and says nothing it doesn't know.** Freeze needs no scope but `act`, no question, no
  conversation and no lock: nothing that can hang, ask or be busy may come before it, and each machine is told beside the
  others. Resume and Kill are the other way round: asked for on purpose, by the owner, for what they saw, and never again by
  themselves. "Paused" is said when the machine has said it. Never try it on somebody's real machine: `tests/fake_machines.py`.
- **Nothing starts on a machine without its scope and a yes to the very thing described.** A print starts
  only on a printer with the "start" scope, on the yes to "Is the bed clear?" that follows the question
  heard to the end, and only for the file described (its hash). The dashboard never starts a print or a robot's run;
  whatever else is asked of a machine from its tab is held to the same scope, and to Puck standing down.
- **A silent action is still an action** for "repeat that", protocol steps and follow-ups.
- **Offers lapse after one answered turn** (`Session._next_turn`): "yes", "never mind" and "make it
  ten" only refer to the turn just before.
- **Everything that keeps what was said can be deleted, and is checked.** A new file, folder or database that holds
  anyone's words must be added to `forget.py`'s deletion (and to the brain reset), and `tests/test_forget.py` must
  plant a copy there and see the check find it. Otherwise "forget what I just said" ends with "nothing of it is
  left" while it is still there: that is the one claim Puck must never get wrong.
- **Words never go into a log message itself.** Pass them as arguments (`log.info("heard %r", text)`), never in an
  f-string or a `str(e)`: the system journal gets every line with its arguments left out. `tests/test_privlog.py`
  reads every logging call in the code and fails on one that formats words into its message.
- **A watch trusts only what it can check.** An unpaired watch talks only to the address it was set up with; an
  address found on the network counts only with an answer signed with the watch's own key.

## Tests

```sh
server/.venv/bin/python server/tests/run.py                  # all of them, about 4,400, in a minute or two
server/.venv/bin/python server/tests/run.py test_commands    # one file; or test_file.Class, or test_file.Class.test_it
server/.venv/bin/python server/tests/run.py --models         # also those that need a speech or meaning model
server/.venv/bin/python server/tests/run.py --in stick/test  # the stick's
```

- Each file runs in a process of its own, with folders of its own for what Puck keeps, and several at once. So a test may
  count on nothing another file did, and on no particular speed: `quick.at_most` limits the processor's time, not the
  clock's.
- An async test is a `quick.Case`: its waits are skipped while nothing is going on, and `time.monotonic()` goes along.
  Write the waits as they are in real life ("ten minutes later"), they cost nothing.

- A fix needs a test that **fails without the fix**. Check it by running the test against the code
  as it was before.
- `uv sync` installs `puck_server` in editable mode. A script meant to test a *copy* of the code
  must put the copy's `src` first on `sys.path` and assert `puck_server.__file__`. `python -I`
  ignores `PYTHONPATH`, so it silently tests the installed code instead.
- Tests must never write into `server/data` or the notebook. Redirect those paths in the test (`test_session` does it
  for the notebook, the lab-entry files and the training data); `run.py` gives each file folders of its own, and fails
  when one wrote into the real ones all the same.
- Load models in as few test processes at a time as you can: each one takes up to 1.7 GB (`--models` runs two at once).
- The watch: `./gradlew :app:testDebugUnitTest` (JVM tests with Android stand-ins in `app/src/test`).

## Mistakes that keep coming back here

- Normalising a transcript changes what every other parser sees. Check every consumer.
- A regex with two ways to read the same words is exponential. Time the worst input (long runs of
  one word, or of punctuation). Anything over about 50 ms blocks every connected device.
- A feature on one screen is not on the others: the watch's alarm screen, tile and notification
  each need it too.
- Pronoun and "lab word" rules by regex over-reach in both directions.
- A fix of a fix is where new bugs come from. Have someone else review the change, and give them
  the code rather than your conclusion.

## Style

Comments explain why, often with the date and what went wrong. Keep that habit: the next person
needs the reason more than the mechanism. The changelog's headlines are read aloud by Puck when
asked what's new, so each begins with what a user would have noticed.
