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
| `turnend.py` | When a sentence has ended |
| `dictation.py`, `notebook.py`, `todo.py`, `protocols.py` | The lab notebook, the list, protocols |
| `memory.py`, `bigread.py`, `review.py` | Nightly jobs: long-term facts, the daily report |
| `voiceprint.py` | Optional speaker check, the voice check with a friend, and its nightly improvement |
| `bodies.py`, `devsim.py` | What each device can do; a simulated device |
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
  (`Session._their_turn_next`) needs a way to end that a user can't miss.
- **A silent action is still an action** for "repeat that", protocol steps and follow-ups.
- **Offers lapse after one answered turn** (`Session._next_turn`): "yes", "never mind" and "make it
  ten" only refer to the turn just before.

## Tests

```sh
cd server/tests
../.venv/bin/python -m unittest test_commands               # one module
../.venv/bin/python -m unittest discover -s . -p "test_*.py" # all, about ten minutes
```

- A fix needs a test that **fails without the fix**. Check it by running the test against the code
  as it was before.
- `uv sync` installs `puck_server` in editable mode. A script meant to test a *copy* of the code
  must put the copy's `src` first on `sys.path` and assert `puck_server.__file__`. `python -I`
  ignores `PYTHONPATH`, so it silently tests the installed code instead.
- Tests must never write into `server/data` or the notebook. Redirect those paths in the test.
- Load models in as few test processes at a time as you can: each one takes about 1 GB.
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
