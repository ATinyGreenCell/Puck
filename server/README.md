# Puck server

Voice backend for the puck (Waveshare ESP32-S3 AMOLED 1.75C running the `puck-os` XiaoZhi build).
The puck streams Opus audio over a WebSocket; this server turns speech into text (Cohere
Transcribe 2 on the graphics card, with Parakeet TDT 0.6B beside it for a list of rare lab words),
answers with the Tiiny box (Qwen4-35B-A3B, through `tiiny-bridge`: a local bridge, not part of this
repository, that speaks Ollama's `/api/chat` at `PUCK_TIINY_URL`; Ollama itself can take its place),
and speaks the reply (Kokoro, voice `af_heart`). All of
that stays on the LAN. The one exception is looking things up online, which sends out the search
words and nothing else (see below).

Dated measurements below cite their runs in `bench/`. That folder is not included in this repository.

Lab math never comes from the model: questions that look like dilutions, solution masses, primer Tm
or ligation amounts are routed to exact calculators (`labcalc.py`); the model only fills in their
inputs, and the puck speaks the calculator's own sentence.

## Hearing

Every request goes to two recognizers at once (`cohere.py`). Cohere Transcribe 2 understands far more of
them; Parakeet knows the lab words in `lab_words.txt`, and one of those is taken from it where both heard
something that sounds alike. About 0.15 s for a short request (`bench/20261215-stt/REPORT.md`). Cohere runs
in a process and an environment of its own (`cohere_worker.py`, 5 GB of the card's memory); how to install
it is in `cohere-requirements.txt`. While it loads, or when it fails, hangs or isn't installed, Parakeet
alone is what Puck hears with, and it is started again in the background. "Is anything not working?" says
so too. `PUCK_STT_MODEL=parakeet` goes back to Parakeet alone.

Alone, Parakeet checks the lab words itself (`labwords.py`): told to listen for them, it also wrote "Salmonella." for "Sure."
and "Skip.", so with one of them in it a recording is heard a second time without the list, and the word stays only if that
hearing has something that sounds like it. (Every other request is heard once, as before.)

## Running

It runs on the server as a user service (`systemd/puck-server.service`). The units assume this
repository is at `~/puck` (they say `%h/puck/server`): change their paths if it is somewhere else.
Enable lingering (`loginctl enable-linger`) so it starts at boot, not at login:

```
mkdir -p ~/.config/systemd/user && cp systemd/puck-server.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now puck-server
systemctl --user status puck-server
systemctl --user restart puck-server      # after changing code
tools/puck-log -f                         # live log, words included (the system's journal gets none)
```

On any other machine (`tools/install`) it is a user service, `puck-server` (`systemd/puck-server.service`), started at
boot once lingering is on (`loginctl enable-linger`): `systemctl --user restart puck-server`.

What it needs of the system: `pdftotext`, to read the papers it fetches (`apt install poppler-utils`, `brew install
poppler`). Without it everything else works; the papers are saved, and Puck says that it can't read them, in its log at
the start and with each paper.

Settings are environment variables, in `/data/puck/puck.env` on the box and `~/.config/puck/puck.env` elsewhere:
`PUCK_BRAIN` (`tiiny`, the default; only `claude` selects Claude with API credits, and any other
value falls back to `tiiny` with a warning), `PUCK_TIINY_URL` (`http://127.0.0.1:11435`, the bridge;
`http://localhost:11434` for Ollama), `PUCK_TIINY_MODEL`, `PUCK_STT_MODEL`, `PUCK_VOICE`,
`PUCK_VOICE_SPEED`, `PUCK_PORT` (8000), `PUCK_PUBLIC_HOST` (defaults to this machine's LAN IP),
`PUCK_NOTEBOOK_DIR` (the lab notebook's folder, below),
`PUCK_LOOKUPS` (`on`; `off` keeps everything on the LAN, and Puck says it can't look things up).

On any machine (`tools/install` writes these to `~/.config/puck/puck.env`):

- `PUCK_MODEL_API`: how the model server speaks: `ollama` (the default: Ollama, and the Tiiny box's bridge) or `openai`
  (llama.cpp's llama-server, LM Studio, vLLM).
- `PUCK_MODEL_URL`: its address (the old name `PUCK_TIINY_URL` still works; `http://127.0.0.1:11435`, the box's bridge,
  by default). Copied from the server's own page with `/v1` or `/api` on the end is fine.
- `PUCK_LOCAL_MODEL`: the model's name there (the old name `PUCK_TIINY_MODEL` still works).
- `PUCK_DATA_DIR`: where Puck keeps what it hears and learns (`data/` beside the code by default; the installer uses
  `~/.local/share/puck`). `PUCK_NOTEBOOK_DIR`: the lab notebook (`~/puck/notebook`). Both may start with `~`.
- `PUCK_VOICE_MODEL`: the voice's model file in `models/` (`kokoro-v1.0.onnx`; the installer fetches the int8 one).
- `PUCK_ANNOUNCE`: `on` (the default) says where Puck is on a home network, as printers do (mDNS, `announce.py`), so
  a paired watch finds it again when its address changes (an unpaired one only ever uses the address it was set up
  with); `off` says nothing.
- `PUCK_HOME_NET`: which networks are home (`homenet.py`). By default the ones in `data/home_net.json`, known by their
  router's hardware address: the first network Puck runs on, and any added with `tools/puck homenet --here`
  (`--clear` forgets them; without options it says what is home and whether this network is). Off home Puck doesn't
  announce itself, and a device that isn't paired gets no token (a paired one goes on working). Once a home is known, a
  network whose router Puck can't tell isn't one either (some VPNs hide it). `always`: every network is home, as before
  1.15 (a desktop that never moves, or one with such a VPN). The Tiiny box is always at home.
- `PUCK_AWAY_HOST`: the name Puck is reached by from away from home, without `https://` (`puck.example.com`), when that
  isn't a Tailscale funnel on this machine, which Puck finds by itself (see "Away from home"). It is what a paired watch
  is given to call when it isn't at home.
- `PUCK_UNIFIED`: `1` (the default) is one conversation across the puck and the watch; `0` is one each.
- `PUCK_REASON_SPOKEN`: `1` has the model reason about what is said out loud too, as it does about what is typed in the
  dashboard's Chat (`handback.py`): it works things out before it answers, and what is Puck's own to tell or do it hands
  back in words Puck takes. `0` is the default.
- `PUCK_PROJECTS`: the folder your own projects are in, which Puck answers questions about and only ever reads
  (`projects/` beside `server/` by default: `/data/puck/projects` on the box). `PUCK_BUILD_ALERTS`: `1` (the default)
  tells you by itself when a build that ran for minutes has ended (see "Your own projects, and `build`").

Only the Tiiny box's, written by `tools/box-install`:

- `PUCK_UNIT` and `PUCK_JOURNAL`: the service Puck is (`puck`; `puck-server` elsewhere) and whose journal its lines are
  in (`system`; `user` elsewhere).
- `PUCK_VOICE_NPU`: the folder of the voice that runs on the box's NPU (`server/box/kokoro`); without it the processor
  speaks. `PUCK_VOICE_NPU_FRONT`: the precision of the part that stays on the processor (`fp32`).
- `PUCK_COHERE_WORKER`: the command that starts Cohere's recognizer in an environment of its own (`server/box/cohere`).
- `PUCK_PDFTOTEXT`: where `pdftotext` is, when it isn't on the `PATH` (the box's system has none).

Where a file is, if not where it usually is (all of them are for tests, or a machine laid out in its own way):
`PUCK_MACHINES` (`data/machines.json`), `PUCK_PROTOCOLS_DIR` (`protocols/` in the notebook), `PUCK_FIXES`
(`data/fixes/`), `PUCK_SKILLS_APPROVED` (`data/skills-approved.json`), `PUCK_VOICE_TUNER` (`voice-tuner/`),
`PUCK_MODELS_DIR` (`models/`), `PUCK_BENCH_DIR` (the results the dashboard's benchmark page shows) and `PUCK_CONFIG`
(`~/.config/puck`, for the tools and the sticks' keys). `PUCK_SIM_LATE` makes the simulator (`devsim`) connect that many
seconds late, as a slow watch does; `PUCK_SIM_REASON` (`1` or `0`) times it with or without the reasoning, whatever
`PUCK_REASON_SPOKEN` says.

If a speech model fails to load, the server still starts: config checks and updates keep working (so
a fix can reach the puck), voice connections are refused with 503, and the models are retried every
minute. A `data/devices.json` it can't read is kept aside as `devices.json.bad-<time>`, not a crash loop.

### Which model, and why that one

`PUCK_TIINY_MODEL` picks it: **Qwen4-35B-A3B since 2026-12-13** (below). All four chat models the box
could run on 2026-12-10, on Puck's own prompts and questions (`tests/` has none of this: it needs the box):

| model | first word | writes | searches when it should | bench facts |
|---|---|---|---|---|
| **Qwen3.6-35B-A3B** (in use) | **1.0 s** | **31 tok/s** | 8/8, no false alarms | invents a strength rather than defer |
| Qwen3.6-35B-A3B-Turbo | 2.2 s | 21 tok/s | 7/8 — invented an extinction coefficient | same, worse |
| google/gemma-4-31B-it | 2.1 s | 8.3 tok/s | 8/8, no false alarms | best: right on ampicillin, gel smiling, ethanol, autoclaving glass beads |
| Qwen/Qwen3.8-27B | 5.7 s | 11 tok/s | 8/8, no false alarms | middling |

Gemma looked like the better brain on that table, so it was tried as the brain, on the real server
with the bench file loaded and the lookups live. It is not. The same questions, first word to second:

| | Qwen3.6-35B-A3B | gemma-4-31B-it |
|---|---|---|
| "Which plasmid am I using?" | 1.9 s | 3.4 s |
| "What temperature do I keep Taq at?" | 1.9 s | 4.1 s |
| "Why is my gel smiling?" | 3.2 s | 3.7 s |
| "Tell me about plasmolysis in plant cells." | 4.6 s | 7.5 s |
| rifampicin (a lookup: "searching online" → answer) | 2.1 → 4.8 s | 4.4 → 8.4 s |

Twice the silence, on every answer, because a dense 31B reads a 900-token prompt at a fraction of
the A3B's speed and the bench file is in every one of them. And the knowledge edge did not hold up:
in the real pipeline gemma answered "no, don't autoclave them", the
same answer the A3B gives, where in the cold benchmark it had said yes. Meanwhile both models now
send a strength to a search, so most bench numbers come from a source either way — and the A3B's
arrive three and a half seconds sooner.

So: **one model, Qwen3.6-35B-A3B, for everything** — which is also what the other programs sharing
the box pointed at, so the box never has to swap (swapping is what took Puck's brain down twice while measuring).
Rather than buy gemma's silence, Puck *makes* the fast model defer: see the strength rule under
"Looking things up online". Turbo is slower on every axis (built for batches, not for one voice) and
skipped a search it should have made. To try another anyway:

```
systemctl --user edit puck-server      # Environment=PUCK_TIINY_MODEL=tiiny/google/gemma-4-31B-it
```

then, with the box's own tools, unload every model (they do not fit two at a time) and load the new one.

Swapping models is not free on the box: loading one can leave the other unable to allocate NPU
memory ("Container exited before readiness"), which took Puck's brain down for twenty minutes
during these measurements. Unload everything first, then load the one you want.

### Another model for a while: `swap` (2026-12-31)

To try a coding model on the box, log in there (`ssh -p 3588 tiiny@<the box>`; over Tailscale too) and:

```
swap                    # what is loaded, what else is on the box, and what would have to go for it
swap share              # no swap: code with Puck's own brain
swap qwen3.8            # that one in; part of its name will do
swap back               # Puck's own again. Or tell Puck: "take your brain back"
swap qwen3.8 -- CMD     # for as long as CMD runs, a coding tool say
```

From your own computer it is `tools/puck swap ...`. The model answers at `http://127.0.0.1:11435/v1`, as OpenAI's do, on
the box, and on any computer with a bridge of its own to it (tiinykit) or a tunnel (`ssh -p 3588 -N -L
11435:127.0.0.1:11435 tiiny@<the box>`). CMD finds that in `$OPENAI_BASE_URL`, and the model's name in `$SWAP_MODEL`.
Mistral's Vibe needs these lines in `~/.vibe/config.toml`, the first one at its top (or, where it has a Mistral key, only the
others and `vibe --model puck`). With `swap share` it found and mended both bugs of a small Python project in 32 seconds:

```
active_model = "puck"
[[providers]]
name = "puck"
api_base = "http://127.0.0.1:11435/v1"
api_key_env_var = ""
[[models]]
name = "tiiny/Qwen/Qwen4-35B-A3B"
provider = "puck"
alias = "puck"
temperature = 0.2
```

Loaded by hand over Puck's brain, a model was gone again minutes later: Puck has the box read ahead every five minutes,
which loads its own, and takes the box back after a question that failed. With `swap` it knows (`data/brain-lent.json`,
`puck_server/swap.py`): it asks the box for nothing, says so to a question that needs its brain, and goes on with what
needs none, timers, notes, machines and alerts. The night's work waits. After 30 minutes without a request to the box
(`--idle MIN`) Puck takes its brain back by itself, and so it does when the connection drops with CMD running.

CMD ends with the loan. When Puck takes its brain back while CMD still runs, after that half hour or because somebody said
"take your brain back", CMD is ended first and `swap` says so (exit code 75): its next question would have loaded the model
again, over Puck's brain. So for a coding tool that stays open over lunch, `--idle 0`. One that shares Puck's own brain
(`swap share -- CMD`) is never ended. And while a command has the box, a second `swap` is refused, until `swap back`.

A model that fits beside Puck's brain is loaded beside it, and Puck keeps its own. By the store's figures Puck's takes
48% of the NPU's memory, and its voice and ear about 8%, which no list shows: up to 44% fits.

| | in after | writes | Puck meanwhile |
|---|---|---|---|
| `swap share` (Qwen4-35B-A3B) | at once | 63 tok/s | answers, and reads nothing ahead |
| `swap nemotron` (Nemotron-3-Nano-30B-A3B, 38%) | 10 s | 31 tok/s | as ever |
| `swap qwen3.8` (Qwen3.8-27B, 52%) | 27 s | 25 tok/s | without its brain; back 12 s after you say so |

Sharing is the one to start with: nothing has to be loaded, and it reads a coding tool's context at about 1,200 tokens a
second, where Qwen3.8-27B reads 400. How well it writes code: of 58 bugs of Puck's own it mended 23 at the first try, and
over 23 more it was still thinking when its 4,000 tokens ran out (`bench/20261220-puckcoder`). Before 1.47.1 it said 40 here:
that run's tests had looked at the installed Puck, where the bugs were mended already, and not at the copy with the bug in it.
And 1.47.1 said 19: good answers had been thrown away over a space too many at the front of a line.
No other model has been tried on them yet. A model keeps the last
prompt it read and no other, so with sharing a question to Puck in between costs the coding tool that reading once more;
beside Puck's brain each keeps its own. `tk`, beside `swap`, is the box's own command line: `tk chat "..."` puts a single
question to whichever model is in.

### Your own projects, and `build` (2026-12-31)

Keep your code on the box in `~/projects` (that is `/data/puck/projects`), and put `build` in front of what builds or tests
it. The command runs as ever, in colour, in your terminal, and Puck knows how it went. (Nothing on the box is backed up: keep a
second copy of your code on another computer, or in a repository online.)

```
build make test           # any command. In quotes what the shell would take apart: build "make && ./try"
build                     # what runs now, and how the last ones ended
build --log               # the end of what the last one wrote
build --stop              # ends the one that runs, and what it has started
build --tell make         # Puck tells you when it has ended, however short it was (--quiet: never)
build --stay make         # goes on when your connection is gone. Without that it ends with it, as any command, and Puck tells you
```

(Do several run, `--stop` and `--log` want to know which: a project's name or part of it, the number that `build` shows with
it, or `.` for the folder you are in.) Everything else is as without it: Ctrl-Z, `fg` and `&`, a password that is asked for, a
server that a script leaves running, `build make | less`, the exit code, and what a Ctrl-C ends. Four things are not: a pager that
is itself what you run gets no keys (`build more FILE`, and `less` where it is as old as the box's), a shell started with it
(`build bash`) has no jobs of its own, what `timeout` runs can't ask you anything (with `timeout` in front it can: `timeout 60 build
make`), and of what `sudo` runs at a terminal Puck only learns how it ended. It is `puck_server/build.py`, with `scribe.py` for what
the command writes, and what it is held to is in `tests/test_builds.py`.

Then ask Puck, out loud or in the dashboard's Chat:

| you say | Puck looks at |
|---|---|
| "How did the build go?", "Did the tests pass?", "How far along is the build?" | the last build, or the one that runs, with its progress |
| "Why did it fail?" | what it wrote, and the lines of your file around the first error, read by Puck's own model |
| "Tell me when the build is done." | tells you once it is |
| "What projects do I have?", "How are my builds?" | the folders in `~/projects`, and the last build in each |
| "Where did I leave off with the scale driver?" | its last build, last commit and newest file, and what is open on its list |
| "What's left to do in the scale driver?" | the open boxes (`- [ ] ...`) in its TODO, PLAN, NOTES or README file |

When your connection drops, the command ends with it, as any would, and Puck tells you so. With `build --stay` it goes on, and you
hear how it ended. (And with your laptop only asleep it goes on, and what it wrote meanwhile is on the screen when that wakes.)
Puck also tells you by itself of one that you started, that took two minutes or more, and at whose terminal nobody had typed for a
while: in the conversation that is open, when there is a gap, or on your watch, which asks once a minute while such a one runs
(`PUCK_BUILD_ALERTS`, a switch in the dashboard's settings). One that a coding tool runs, it only tells you of when you have asked.

Those are examples: it goes by what the question is about, not by these words. A name may be cut short ("the driver build"), and
right after an answer "Why?" and "Is it done yet?" are enough.

"Remind me when the build is done to flash the board." Puck keeps what is to be done, and says it with the news.

None of it goes online: these questions never become a web search, and only the box's own model reads what a build wrote. (With
`PUCK_BRAIN=claude`, which nothing here needs, what Puck said about a build goes to that model with the rest of the
conversation, as everything said does.) Puck can't change anything in `~/projects` either: its service has that folder read-only.
The last 50 builds are kept, and 50 more that took ten seconds or longer, each a small file in Puck's data folder (`data/builds`,
`puck_server/builds.py`) with the end of what it wrote; one that still runs is never dropped.

A build may take every core: whenever Puck needs the processor too, logins on the box get a fifth of the weight that Puck and the
rest of the box have (`CPUWeight=20` for `user.slice`, set by `tools/box-install` where nobody has set one). With all twelve
cores busy an answer came 0.4 s later than else, and comes 0.2 s later with it. To take that back, for good: `sudo systemctl set-property user.slice CPUWeight=100`.

To code there with Mistral's Vibe and Puck's own model, put Vibe on the box, with the lines from above in
`~/.vibe/config.toml`, and have it use `build` as well:

```
cd /data/puck && UV_TOOL_DIR=$PWD/tools UV_TOOL_BIN_DIR=$PWD/bin UV_CACHE_DIR=$PWD/.uv-cache \
  UV_PYTHON_INSTALL_DIR=$PWD/python bin/uv tool install mistral-vibe && ln -s $PWD/bin/vibe ~/.local/bin/
echo 'Put `build` in front of every command that builds or tests: `build make test`. It changes nothing about it.' >> ~/.vibe/AGENTS.md
cd ~/projects/scale-driver && swap share -- vibe
```

On any other machine Puck runs on: `server/.venv/bin/python -P -m puck_server.build make test`, with `PUCK_PROJECTS`
saying where your projects are.

### The box reads ahead (2026-12-17)

The box takes 1 ms to read a token and Puck's prompt is about 1,300 of them: 1.45 s before the first word of any
answer. It does keep the state where a prompt ended, and goes on from there when the next one begins with all of
it. So every prompt begins the same to the letter (`tiiny_brain.OPENING`, then the conversation), what changes
goes right in front of the question, and everything up to the next question is read while they connect and while
an answer is being said (`TiinyBrain.warm`; "read ahead in" in the log). First word: 0.3 to 0.45 s. One prompt
of anything else on the box (another program using it, the nightly jobs) costs the next question the old wait, once.
Don't put anything that changes near the front, and measure before changing the opening: with another one the
model searched the web for the capital of France (`bench/20261217-read-ahead/REPORT.md`).

The voice is ahead too: the greetings, and since 2026-12-24 the sentences Puck has begun its answers with on two days or
more, are voiced after a start while nobody talks (`Context._voice_ahead`). In memory only, and gone when something is
deleted for good.

### Qwen4-35B-A3B, measured (2026-12-13)

Its NPU build reached the store (`Qwen/Qwen4-35B-A3B`), and it was measured against the brain in use
on the same day, prompts and server (`bench/20261213-qwen4/REPORT.md`). On the 24 bench facts it
gave **no wrong answer** (the brain in use gave three, confidently) because it searches far more:
20 of 24 against 13. It is faster to the first word on a cold prompt (1.2 against 1.6 s median, and
1.65 against 2.7 s on 1.9k tokens), but in the real server about a second slower (3.5 against
2.3 s median) because its searches' pages stay in the prompt for the next messages. It also talks
longer. The store's "Uncensored" build of it wasn't tried: Puck has refused nothing, and its
failures are confident wrong answers.

**Switched the same day**, with two settings fitted to it. Ordinary answers are held to the
prompt's "a first sentence, at most one more" (`SHORT_SENTENCES`, 3 spoken pieces, then "there's
more"); "tell me about...", "explain", "walk me through" still get 6. A lookup's pages stay in view
for one follow-up instead of two (`_FOUND_FOR_MESSAGES` 4, was 6). The real server, same seven
questions: median first word 2.8 s (Qwen3.6 2.3 s, Qwen4 before these 3.5 s), worst 4.3 s (5.4,
4.2), and the gel answer down from 25 seconds to three sentences. Back to Qwen3.6:
`systemctl --user edit puck-server` (`Environment=PUCK_TIINY_MODEL=tiiny/Qwen/Qwen3.6-35B-A3B`),
then unload and load on the box as above. Anything else that uses the box's loaded chat model
changes with it.

## Testing without the puck

```
uv run python -m puck_server.devsim "How do I make 2 liters of 1X TAE from 10X?"
uv run python tests/run.py                       # every test, in about a minute (--help: some of them, those with models)
uv run python tests/eval_tiiny_math.py           # live check against the Tiiny box
```

## How a conversation ends

After "Hi Puck", the puck streams the mic for as long as the session is open. The server ends the
session after 20 seconds with nothing said (`FOLLOW_UP_WINDOW_S` in `session.py`), so follow-up
questions work without the wake word, but lab chatter isn't answered afterwards, and the puck goes
back to standby, where it can dim and, on battery, power off after 30 idle minutes.

### Updates install themselves

An idle puck holds no connection, so the server can never push to it: the puck only learns of a
build when it asks. Plugged in and idle it asks every two minutes, and installs what is waiting
when that interrupts nothing (no timer pending, build confirmed, nothing on its screen someone is
reading, screen already dimmed). On battery it asks hourly, because each check wakes the radio.
An install still never happens mid-conversation.

### What is really working

"How's the Wi-Fi?" and "is anything not working?" are answered from `self.system.health` on the
puck plus what the server knows about itself (`health.py`), never from the model: it used to say
"I don't have a Wi-Fi signal meter" (it does: minus 49 dBm) and "everything's running fine on my
end" (it had not looked). A fault is only named when something says so, and a check that could
not be read is called unknown rather than fine. The microphone chip answering at 0x42 instead of
0x40, from the resistor that came off, is reported as the fault it is.

### Papers

"Send me the paper on orchid tissue culture", or "send me that paper" after Puck
cites one (`papers.py`). Two keyless catalogues are asked in turn, OpenAlex and Europe PMC, and
only the search words go out: no name, no email, nothing else that was said. A common name the
catalogues index badly is joined by its scientific one (a plant's common name alone can return
papers about some other plant), and results are ranked by how much of what was asked is in the title, or in who wrote
it and when ("the Smith 1987 paper"), so a free copy of the wrong paper never wins. When no more than half
of it is, Puck says that this is only the closest it found. "Another one" gives the next.

Only copies the publisher or author put out free are downloaded: open access, PubMed Central,
author manuscripts, preprints. Paywalled, Puck says so and sends the link to the paper's page,
which is what a library proxy or an interlibrary loan starts from; it does not go around a
paywall, and it doesn't use a site that hosts papers without their publishers' permission. When a
publisher refuses the download anyway (MDPI answers 403), Puck says that instead of claiming it
has the PDF.

What arrives is treated as hostile: https only, every redirect followed by hand, and a host that
resolves to anything inside this network is refused outright (`public_address`), so a catalogue
reply can never make the server fetch from the lab's own LAN. PDFs are checked to be PDFs, capped
at 60 MB, and named from the paper itself. Each one is added to `notebook/papers/reading-list.md`
with its DOI, and its link goes on the puck's screen as a QR code to scan. "What's on my reading
list?" reads from it, the newest first.

The words of a PDF are kept beside it (`.md`), for questions about the paper. They are read with their
places on the page (`pdftext.py`): pdftotext's plain text turned "10^8 cfu/ml" into "108 cfu/ml", and
"1-2 mg/L" broken over a line into "12 mg/L". Copies from before 2026-12-22 are read again from their
PDFs in the background, once. One that was edited, or whose PDF is gone, stays as it is, and the numbers
in it that may have lost something are left out of what Puck answers from. A PDF in the folder that has no
text beside it yet (one of yours, or one that came while there was no pdftotext) is read at the next start,
or at once with `tools/read-papers`. When Puck can't read a paper it has fetched, it says so with the paper.

### Battery

On battery the puck saves where it can (its README: a slower clock when idle, the wake word
recognizer run only around speech, the screen off after 3 idle minutes, the speaker amplifier off
when silent) and logs its level once a minute. `power.py` turns those lines into a drain rate:
"how's your battery?", "what's your power draw?" or "how long will your battery last?" answers
"Battery at 57 percent, using about 14 percent an hour: about 4 hours left at this rate". The power
chip has a fuel gauge but no current meter, so it never claims milliwatts; the rate is measured
between the moments the level stepped down, over the last hour on battery (plugging in or a gap
starts again), and is re-read from `data/logs/puck.log` when the server restarts. Questions about
a gel box's or a centrifuge's power stay lab talk: "you" or "your" has to be in them.

### One Puck, several bodies

The puck and the watch (`watch/` in this repository) share one conversation; each says in its hello which body it is
(`bodies.py`; no "body" means the puck). Asked at the same time, each answers its own question: an answer
sees what had been said when its question came, and joins the conversation, with that question, when it is
done (`brain.Conversation.asked`). On the watch, anything only the puck has (screen, battery, wake
word, recordings) is answered with "ask me there", and a firmware update waiting for the puck is left
for the puck.

The watch's readings (heart rate, steps, activity) go to `data/body/YYYY-MM-DD.tsv`, this user only, one
line each at the time it was taken. They arrive in numbered batches when the watch is next used; the
server answers `saved` once a batch is on disk, the watch deletes it only then, and a batch sent twice
is kept once. What a hello or "what's my heart rate?" reports is only kept in memory: the watch logs
those too. A heart rate older than 90 seconds is never given as the current one. A step count older than
30 minutes is given with its age, and Puck's brain is told nothing from an older activity reading.
"What version are you running?" on the watch gives the watch app's version (it says so at each config check).

### What it remembers

Everything said to Puck and by it is remembered for a day, word for word (`CONVERSATION_TTL_S` in
`brain.py`), across sessions, bodies and server restarts
(`data/conversations.json`, readable by this user only). Dictated lab entries are part of it. "Fresh
start", "clear your memory", "reset your context" or "forget this conversation" clears it ("start
over" doesn't: in a lab that's about the experiment). That is only what Puck has in mind: the recordings and logs
of what was said stay, and asked to delete, erase, wipe or forget the conversation, Puck says so, and how those are
deleted (below).

The box re-reads its whole prompt for every reply, so not everything goes along every time: the last
six exchanges always do, up to three older ones when a question shares their rarer words, and all of it
when they ask about the conversation ("what did I say about...", "recap"). After 15 minutes of quiet
(`TOPIC_GAP_S`) nothing goes along word for word any more: the first two questions then get the last two
exchanges as a reminder, with their time. See `Conversation.earlier`. "Can you repeat that?" says the
last answer again as it was, without the model -- or what Puck has said by itself since: an alert, say.

So the model's prompt never overflows: what fills up is this memory (`Conversation.fullness`). Half of
it is the six word-for-word exchanges. The other half is the older ones, in the short form a recap
gives them, against the 3,000 characters a recap gets. When it's full, a recap leaves out the middle.
"How much of your context window is left?" ("how full is your memory?") gets the percentage. A thin
teal ring inside the timer's ring shows it on the screen: its bright part is the room left. It is
hidden while there's nothing to remember, and the puck clears it itself when the day runs out.
The server sends it after each turn (`self.screen.memory`). `PUCK_MEMORY_RING=off` stops it.

### What it remembers for good

`notebook/memory.md` (in the notebook folder, `PUCK_NOTEBOOK_DIR`) holds short facts about your work, one a line. Edit it freely: it counts from
the next question. Facts get in three ways (`memory.py`):

- "Remember that my lettuce is in tray 4", at once. ("Note that..." is still the lab notebook.)
- "No, it's 72 degrees for Q5", within three minutes of an answer: at once too, and Puck says "I'll remember that."
  Only if it says what is right about something in that answer.
- Each night at five (`systemd/puck-memory.timer`) the box's model reads the day, one conversation at a
  time, and proposes facts. It only proposes: much of what the microphone hears was never said to Puck.
  Code keeps a fact only if its names and numbers are in your own words (never just in Puck's answers or a
  web page), each number said of the same thing there, and, for a subject you asked about, if it came up more
  than once.

What you said or wrote yourself is never replaced by a night, nor dropped when the list is full, and your own
order, headings and remarks stay. A line you take out by hand stays out.

"Forget that..." takes out the one that has all your words in it (what plasmid B carries is never plasmid A's), and it
isn't learned again that night. In other words than the fact's, Puck asks whether you mean that one, as it does for
something you cross off your to-do list. "What do you remember about me?"
reads the latest. After "clear your memory" or "forget this conversation" nothing said earlier that day (just after midnight:
that evening) is learned; a "fresh start" doesn't stop that. A question gets only the few facts that bear on it, by their words
and by what they mean (below), and a word Puck has only from there never goes into a web
search. `data/memory/log.jsonl` has every fact added, replaced or forgotten, and the words it is from.

### Finding it when the words differ

"Which antibiotics was I comparing?" shares no word with "Compares kanamycin and spectinomycin...". A small model on this
machine (EmbeddingGemma 300M, `models/embeddinggemma-300m`, ~15 ms a question) turns each fact and each
recorded exchange into numbers that are near when the meaning is (`meaning.py`), and both the long-term
facts and past conversations are searched that way as well as by words. On 30 such questions the right
fact came along 28 times, against 4 by words alone (`bench/20261216-memory-meaning`). The numbers are kept
in `data/memory/meaning.db`, worked out once; delete it and they are made again. Without the model's
files everything falls back to words, and the log says so. The files aren't in the repository
(`server/models/` is ignored); to fetch them:

    mkdir -p models/embeddinggemma-300m/onnx
    for f in tokenizer.json onnx/model_quantized.onnx onnx/model_quantized.onnx_data; do
      curl -fL -o models/embeddinggemma-300m/$f \
        "https://huggingface.co/onnx-community/embeddinggemma-300m-ONNX/resolve/main/$f"
    done

What was said is searchable by meaning within the minute: the server takes each exchange in as the
conversation is saved, and everything there is at startup.

### Each fact's things, and the big read

Each night, after the day's facts, the box names what each new fact is about -- organisms, chemicals,
plasmids, methods, equipment -- and which kind it is (tried, result, plan, has, prefers, looking into).
Facts about the same thing come along together, so "what have I tried on tomato?" brings the selection comparison,
the Agrobacterium strain and how many survived the move to soil. Only things named in the fact itself are
kept, and a thing most of the memory is about links nothing. `notebook/memory-map.md` is the same
facts under each thing, rewritten each night; `data/memory/links.json` holds it.

Then the big read (`bigread.py`): weeks of conversations and notebook days in one prompt (~70,000 tokens,
about two minutes, which only a night has). It writes down what shows only across days -- a subject they
kept coming back to, what came of an earlier plan -- and may replace a fact that is out of date. The same
rules as the nightly learning decide, plus: something new needs two days or a notebook entry behind it, and
a fact only gives way to one with newer words behind it that keeps its names and numbers or has others in
their place. What you said to remember (also what Puck knew already), or wrote in the file yourself, is never
replaced.

    .venv/bin/python -m puck_server.bigread --try      # what it would change; changes nothing

### What you did before, and thinking hard

"What have I tried on tomato?", "how did the GUS assay go?", "what did I do yesterday?" search what Puck
remembers, the notebook and past conversations (`history` in `commands.place_of_theirs`), never the web and
not the box's vault, which is slower. A question that names a day or a week ("on Monday", "last week",
"two weeks ago", "the day before yesterday", "December 12th") is answered from those days (`own.days_meant`):
all of them on one page, every entry whole where there is room and otherwise the beginning of each
(`own._those_days`; of a month, some of every week, and the page says how many).

It needs no "my notes" for that: "where did I put the Nicotiana?", "how much TDZ is in our shooting medium?" and
"did the gel work?" are about their bench as well (`commands.about_before`), and "how much NaCl do I need?" and
"what's a plate reader?" are not. For a wording those rules miss there is a net under the model: when it is about to
say that it has no record, or asks for a web search on something of theirs, the notebook is read first ("Checking
what we have on that") and the answer comes from there (`tiiny_brain._what_they_have`).

"Think hard about why my tomatoes won't root" gathers everything of theirs on it -- memory, notebook, files,
past conversations, about 13,000 tokens -- and gives the box a minute to think before it answers, in up to
six sentences that say which part is from their material and which is Puck's own reasoning ("Thinking hard.
Give me a minute", then "Still thinking" if it takes longer than 40 s). Nothing of it reaches the web, and
the material is dropped from the conversation afterwards.

The same run writes the day's record first: `data/record/2026-12-16.jsonl`, every exchange with what was
heard, its recording, what Puck said and searched for, and whether it was cut off (`record.py`, from the
server's log). These are kept for good, also what "clear your memory" forgot: delete a file to be rid of it.
Nothing of this leaves the machine, except to the box.

    .venv/bin/python -m puck_server.memory --date 2026-12-16 --try     # what it would learn; keeps no facts

    cp systemd/puck-memory.* ~/.config/systemd/user/ && systemctl --user daemon-reload
    systemctl --user enable --now puck-memory.timer

## Apple Watch and iPhone: Puck through a Siri Shortcut

There is no Apple Watch app (it would be a separate app in Swift, built on a Mac). What works today, on an iPhone, an
Apple Watch, a HomePod or in CarPlay, is a Siri Shortcut that sends what you say to Puck as text and has Siri read the
answer out (`ask.py`). It is the same Puck: one conversation, notebook, memory and record with the watch. Siri's
voice reads it, not Puck's; a timer Puck is asked for comes back for the Shortcut to start, so it rings on the phone
or the Apple Watch; what needs the bench puck or a Wear OS watch in front of you (its light, its screen, its speaker,
its microphone, its sensors) is said so.

1. On Puck's machine, make a token for it: `tools/puck ask add "My iPhone"` (`tools/puck` runs Puck's commands with
   the settings its service has: on an installed machine its data is in `~/.local/share/puck`, not `data/`). It is
   shown once and kept only as a hash; `tools/puck ask remove "My iPhone"` stops it working. A name is found exactly
   as kept, or else loosely, without case or apostrophes ("my iphone", and iOS's "Sam’s iPhone", which 1.14 kept as
   "Sams iPhone"); when several match loosely, nothing is changed until it is given exactly. `add` for a name that
   has a token asks before making a new one (`--replace` without asking); the old one then stops working.
2. In the Shortcuts app, a new Shortcut named "Puck" (so "Hey Siri, Puck" runs it), with these actions:
   - **Dictate Text** (or **Ask for Input**, for typing).
   - **Get Contents of URL**: the `https://` address Tailscale gives Puck (Away from home, below), followed by
     `/puck/ask`: it works from anywhere, home included. Method **POST**; header **Authorization** =
     `Bearer <the token>`; request body **JSON**, with **text** = *Dictated Text*.
   - **Get Dictionary Value**: **say**, from *Contents of URL*.
   - **Speak Text**: *Dictionary Value*.
   - For timers, add: **Get Dictionary Value** *timer* -> **If** it has any value -> **Get Dictionary Value**
     *seconds* -> **Start Timer** for that many seconds.
3. Turn on **Show in Apple Watch** in the Shortcut's details, and it runs from the watch too.

**Each token opens one door.** A token from `ask add NAME` works only at that https address (the away listener),
where nobody on the way can read it. One from `ask add NAME --home` works only at `http://<Puck's address>:8000/puck/ask`
on your home network, in plain http, which anyone on your Wi-Fi could read -- and so it opens nothing from anywhere
else: one overheard at home can't be used from the internet, and off home it is refused there too (403, below). A
token made before 1.15 counts as an https one.

Twenty questions a minute at most per token. One answer at a time: while Puck answers on the watch, a question from
the Shortcut waits, and after twenty seconds it gets "I'm in the middle of another answer" (HTTP 503) rather than
being mixed into that one. The answer comes back as soon as it is ready; the exchange joins the conversation once the
watch has finished answering, never inside its answer (and a typed "new conversation" clears it as a spoken one does).
What is typed is done and kept as what is spoken is (`Session.carry_out`, `remember_command`): a look-up is searched
for, and what you noted or had read out of your notebook words no web search later. Only timers differ, because the
phone starts them, one at a time: asked for two at once, the answer says to ask again for the other.
A Shortcut that gave up waiting (Siri has its own time limit) is not answered, and nothing of it is kept in the
conversation. Exchanges from a Shortcut are kept, and can be deleted, like any other (below). What Puck asks a Shortcut
("Say yes, and I'll forget it.", "What should I add?") is for that Shortcut's next request to answer, for two minutes:
no other's, and nobody's at the watch.

## Your data: only yours, and deleted for good when you say so

**Everything Puck keeps stays on the machine it runs on, readable by its own user only.** What leaves it: what the
model is asked, which goes to the model server that answers it (on the Tiiny box, the box's own; elsewhere, wherever
`PUCK_MODEL_URL` points), and four kinds of request, each written down (below) with exactly what went out: the words of
a web search (to Exa, or Parallel if Exa is down), a place for the weather (Open-Meteo), the watch's public address to
find the town it is in (ipwho.is, or ipapi.co), and a paper search (OpenAlex, Europe PMC). No audio, no notes, nothing
else that was said. The library that runs Puck's own small models, onnxruntime, would report to Microsoft by itself (what
computer it runs on, which models it loads); Puck switches that off before it loads it (`ORT_DISABLE_TELEMETRY`).

| What | Where (in `data/` unless said) | How long |
|---|---|---|
| Puck's own log: every line it writes, words included (200 a minute at most about each address that hasn't proved to be a paired device) | `log/<day>.jsonl` | 30 days (`PUCK_LOG_DAYS`) |
| The rich log: each exchange whole -- what was heard, the recording's name, what the model was shown and wrote back, every search with every page found (address, title, text), every place asked online and what was sent, what was said, how long each part took | `rich/<day>.jsonl`, `rich/prompts/` | until deleted; `PUCK_RICH_LOG=off` keeps none |
| The day's record ("save everything", the user's choice) | `record/<day>.jsonl` | for good |
| Recordings of what was heard, and a list of them with the words of each | `audio/<day>/`, `audio/<day>/index.tsv` | capped by size (`audio_archive.MAX_BYTES`); `PUCK_SAVE_AUDIO=0` keeps none |
| The last day's conversation | `conversations.json` | 24 hours |
| What it learned about your work: the facts, and the same under each thing they are about with the words each came from | `notebook/memory.md`, `notebook/memory-map.md` | until deleted |
| ...the words each fact came from, and every fact added, changed or dropped | `memory/links.json`, `memory/log.jsonl` | until deleted |
| Finding by meaning | `memory/meaning.db` (numbers worked out from the words, under a hash of them) | until deleted |
| Nightly reports | `notebook/puck-review/` | until deleted |
| Recordings kept for training, and a list of them with the words of each: the ones you make for it (the wake word, lab words, a minute of noise; movements of the wrist, as numbers), and each call that woke Puck | `training/`, `training/manifest.tsv` | until deleted |
| Someone else's voice, from "test my voiceprint with a friend": the sentences they read out, and what each scored | `voices/others/` | until you delete the folder, or reset (nothing of theirs is in a log, so no exchange has it) |
| Your voiceprint: numbers worked out from your recordings, the names of those, and what each night's try at a better one came to | `voiceprint.json`, `voiceprint_history.jsonl` | until a reset (the name of a deleted recording goes with it) |
| Hearing checks: how many calls were heard, and how surely (numbers, no sound) | `wake-checks/`, `notebook/puck-hearing/` | until a reset |
| Pictures of the bench puck's screen, taken when you ask for one to find a fault | `snapshots/` | the newest 20 |
| The bench puck's own log, as it sends it. What was heard and said is left out (older lines, from before 2026-12-22, have it: a deletion finds it there, and says so) | `logs/puck.log`, `logs/puck.log.1` | 5 MB each |
| What Puck drafted from what was said: fixes to its own code, skills from your wish list | `fixes/`, `skills/` | until deleted, the ones you declined too; what you approved stays |
| Which of its own sentences Puck has practised, and what it has told you about your bug reports and wishes (no words of yours) | `fixes/practised.json`, `fixes/bugs-told.json`, `fixes/wishes-told.json` | until deleted |
| A lab entry while you dictate it, and one that was cut off, to go on with | `lab-entry-draft.json`, `lab-entry.json` | until it is in your notebook; until you finish it |
| A note that couldn't be written into your notebook | `unsaved-notes.md` | until it can be: Puck writes it in then |
| What you flagged on the dashboard, and why | `review-flags/<day>.jsonl` | until deleted |
| The watch's readings: heart rate, steps, activity | `body/<day>.tsv` | until a reset |
| Where you are in a protocol: its name and the step | `protocol-runs.json` | until it is finished |
| Which lab entries of the last two days Puck has looked over, by day and time of day, and whether its last questions about them were of any use (no words) | `entry-checks.json` | two days; the answers, the last 60 |
| What it learned from your lab entries and your answers: how strong you make things, what is right as it stands, your hour for reminders | `notebook/usual.md` | until deleted: a line each, yours to change |
| What is growing, and the media you make, taken from your lab entries | `notebook/cultures.md`, `notebook/recipes.md` | until deleted: yours to change |
| What you had Puck write for you: notes, lab entries, to-dos, reminders, wishes, bug reports, routines, saved papers, and what each was before you changed it | `notebook/` | yours: until you take it out |
| Material from older installs or benchmarks | `archive/` | until deleted |
| Receipts of what was deleted (no words in them) | `receipts/` | kept |
| The key of the receipts' and the tombstones' hashes (readable by Puck's user only); the tombstones (a keyed hash of each deleted exchange's whole words and of its id: no words); when Puck was last reset | `forget.key`, `forgotten.jsonl`, `reset.json` | kept (a factory reset makes a new key, and deletes the tombstones) |
| On the watch itself: the timers going, with their names ("the gel"), and the step of a protocol it is on | the watch app's own storage | until the timer is done, or the protocol ended |

What else is in `data/` has nothing in it that was said: settings, the voice, paired watches and keys, your machines,
the watch's updates, the recognizer's list of lab words.

The system journal gets each of Puck's lines **without the words** ("heard 2.1s of speech at -36 dBFS: …"), because a
line can't be taken out of the journal: only whole files, of every service at once. That holds for lines made before
they reach Puck's logging too (another library's, quoting an error: what is in quotes, and a web address's search, is
left out), and when Puck's own log can't be written (a full disk: then only that it couldn't). `tools/puck-log` reads
Puck's own log. (`PUCK_JOURNAL_DETAIL=full` puts the words back in the journal; deleting can't promise the journal then.)

**The rich log is yours to learn from.** It is there so that you can find out exactly why Puck answered as it did:
give a day of it (`data/rich/<day>.jsonl` and the prompts it points to) to a coding assistant of your own, such as
Claude Code, and ask it what went wrong and how to fix it. Nobody else sees it unless you hand it over.

### Deleting, and showing it is gone

- **By voice:** "forget what I just said", "delete that for good", or any other way Puck takes it: the exchange before
  it, on the device you ask (the request itself is known by its own id, so it is never the one deleted). Puck's own
  log says which device each exchange was on; where it can't be told that the last one was said to this device (a log
  from before 1.15), Puck says so and deletes nothing. It says which one goes by its time ("what you said at 2:01 PM"),
  never by its words. When the last thing said was itself only that request, or "thanks", it asks whether you mean the
  one before. It also asks first when the words may mean something else ("remove it completely", of a supernatant;
  "delete that recording"; "let's forget what I just said"): nothing goes before you say yes.
- **Typed to a Shortcut:** the same words delete the last thing typed to that Shortcut, and nothing said to a watch.
  Where it would ask first, it only says what to type.
- **From a computer:** `tools/puck-forget --last`, `--words "the gel"`, `--day 2026-12-20`. It lists what it found and
  asks first. `tools/puck-forget` reads Puck's settings (`~/.config/puck/puck.env`); to run
  `python -m puck_server.forget ...` by hand, read that file into the environment first (`set -a; . ~/.config/puck/puck.env;
  set +a`), or it looks in the wrong data folder.
- **Everything Puck heard and learned:** `tools/puck-forget --reset brain`. Your notebook (and notes on their way to it),
  protocols, papers, to-do list, settings and paired watches stay, and so do the receipts and what was deleted before.
  What Puck drafted from it goes unless you approved it: a fix waiting on your watch, a skill from your wish list (the
  wish says so). A fix you approved is Puck's own code now: it stays, with its copies for undoing it, and the receipt
  names it.
- **Factory reset:** `tools/puck-forget --reset factory`: everything, as on the day it was installed, but the receipts
  and the mark of when it was done. Watches pair again.

An exchange is everything its turn heard, and every recording of it: a sentence with a pause in it (heard twice, as far
as the pause and then whole), each piece of a lab entry you dictated, and what was kept for training while you said it,
the call that woke Puck included. The one beside it stays whole, however alike: of two "yes" in a minute, only the one
you meant goes.

A recording that no log knows of any more (heard before Puck kept a log of its own, or left out of the day's record and
the log since gone) is found by its words like the rest, with `--words` or `--day`: the recording and its line in the
index are then all there is to delete. "Forget what I just said" never takes one of those. Two kinds aren't found, and
go only with the archive's cap or a reset: a recording nothing could be made out in, and a simulator's.

It is deleted from everywhere above: Puck's own log (its lines, and any other line that mentioned it), the
rich log (its own line, and what every later exchange's model call was shown of it: the conversation, and earlier talk
read back to the model; one still going on just then is written down with its own words only), the record, its
recordings and their lines in the recordings' index, what was kept of it for training, a picture taken of the screen
that showed it, the copy of a lab entry kept to go on with, the conversation (in the running server's memory too), the
meaning index (under every form its words were kept in -- as heard, and as asked, without the "Hey Puck" -- with the
database's freed pages wiped and the file compacted, so not even a deleted row's
bytes stay), the nightly report, and what the nightly memory learned from it: each fact whose words came from it goes
from `memory.md`, `memory-map.md`, `links.json` and the memory's log, and is never shown to the model again. It is
tombstoned before any of that, so a night that read it first won't write it down again. What Puck drafted from it that
nobody approved -- a fix waiting on your watch, a skill waiting in your skills folder -- is declined ("drafted from words
you deleted"), and its copies of the words go with it; nothing comes of a fix the night is just drafting from it, and
the copies of Puck that a night cut short left behind go too. A fix you approved is Puck's own code: it stays, and the
receipt names it; the dashboard's conversations let go of the day they had worked out.

What you had Puck write into your notebook is yours, and stays: the note (one still waiting for the notebook, too), the
lab entry, the to-do, the reminder, the wish, the bug report (one that only points at what was said goes with it), the
routine; and what an entry showed about how strong you make things (`usual.md`). The answer then says so, and how to take it out ("It's still in your
notebook, as the note you made. The dashboard's Notebook page can take it out.").

**Then it is checked, not assumed.** Every file Puck keeps -- the data folder and the notebook, every byte, databases
included, and through any link in them -- is read again for anything left of it: its id, its recording (by its name and
its day, for other days can have one of the same name; and by its fingerprint, so a copy under another name is found
too), and every five words in a row of what was heard, said and searched for (all of a shorter thing down to three
words). The system journal is read as well, each line with its time. A file or a folder Puck can't read is named in the
receipt, and the answer says how many: nothing is passed over in silence. A match is **left behind** unless it is one of
four things, which are listed as kept, with where and when:
- in your own notebook (not `memory.md` -- but for the lines you wrote there yourself --, `memory-map.md` or the
  reports: Puck writes those), or in a note still waiting for it;
- written before the exchange was heard: the same words said earlier, if only just before, never a copy of it (a fact it
  remembers, by the day it was learned: one from two days before the exchange, or older; or by when everything it was
  learned from was said; Puck's own instructions to the model, by a file of them kept from before it);
- a paper's own words, in its text or its title (your reading list lets go of the entry the exchange asked for);
- another exchange's own words, as heard or said: the same thing said again (a stock answer such as "Timer set for
  five minutes", a question asked twice).

(Your approved skills are yours too, and so is Puck's own code, as a fix you approved left it and as the fixes keep
copies of it: each is listed as kept.) Words are compared in lower case, letters and digits only, and **not
Unicode-normalised**: a copy written in another normal form ("é" as "e" and an accent of its own) or with "ß" as "SS"
isn't found. Normalising them would change the hashes the tombstones and receipts already hold.

An exchange of one or two words can't be told apart from ordinary talk by its words: the receipt and the answer say
so, and that it was looked for by its id and its recording instead. A file that hasn't changed since the day before
the exchange can't hold any of it and isn't read again (by its change time, which a copy can't carry over) -- on a
disk that keeps change times honestly; on vfat, exFAT, a network or a FUSE disk every file is read.

What the memory learned from an exchange goes with it only when the fact was learned from exactly that exchange's
words (as heard, as asked, as a "remember that ..." took them), said then: `links.json` keeps the time each of a fact's
sources was said. Never because another exchange happens to share some of them, or was the same words on another day. (For
a fact from before 2026-12-22 the time isn't known: it goes with any exchange of exactly those words from before it was
learned.) What you had it remember goes with the exchange you said so in, whatever its words ("remember that"), and with
the one that "that" was; told twice, on whatever days, it goes with either. A fact you told Puck to forget stays
forgotten: where it held the deleted words, it is kept as a keyed hash.

You get a **receipt** (`data/receipts/<when>.json`): what was deleted (when, and from which device -- never the
words), from where, how many files and bytes were read to check, and what was found. It keeps the words only as
hashes, keyed with `data/forget.key` (which is never written into a receipt), of runs of five words that don't
overlap -- no word alone, and no run that leads on to the next. **The receipt alone gives nothing back.** Checking it
again (`tools/puck-forget --verify <receipt>`, by the same rules) needs Puck's key, which is readable only by Puck's
user; someone who has both the receipt and the key, and a dictionary, can confirm a guess at what was said -- so keep
any backup of the data folder as private as what is in it. Checked again, a copy is found when it holds one of those
runs whole (when deleting, any five words of it are found). A factory reset makes a new key: its own receipt can be
checked again, and no receipt made before it can (it says so). Receipts made before 1.15 held the salt of their own
hashes, which let the words be read back with a guess: the first time 1.15 sees one, its hashes are taken out (what
was deleted and when stay), and it can't be checked again; one from before 1.15's release keeps only its ids and
recordings to be checked by. A reset's receipt fingerprints every file it deleted and shows that none of them is left
under any name (an empty file is no copy of anything); a reset leaves a mark, `data/reset.json`, and the nightly jobs
read nothing from before it -- not even an old journal's lines -- so a reset is not written back the next night (a
mark dated after now is a clock that was wrong: said, and not obeyed). A reset doesn't start while a nightly job is
running (it would write back what it had read), nor if something it would delete is a link leading out of Puck's
folders: it deletes nothing outside them.

How we know the check works: `tests/test_forget.py` plants copies after a deletion -- in a stray file, inside a JSON
escape, five words in the middle of other words or running on to the next line, in a database, in the journal, behind
a link, the recording renamed, the id alone, in a later exchange's search, in Puck's memory -- and the check must find
each one; and it plants the same words said again, said before, and kept in your notebook, which must never be counted
as left behind. Breaking any part of the deleting or the checking on purpose makes them fail.

What it can't promise:
- **Old blocks on the disk.** A disk may keep a deleted file's old blocks until it writes over them (on an SSD the
  drive decides that alone). On the Tiiny box the data partition is encrypted.
- **Swap.** Puck's own services never go to swap (`MemorySwapMax=0` in their systemd units: a Tiiny box's swap isn't
  encrypted, as shipped, and on one, hundreds of megabytes of Puck's memory had been written there). The model server
  is another program, though: the conversation Puck hands it to answer can reach swap with the rest of its memory
  unless your swap is encrypted (macOS always encrypts it; on Linux it is when it lives on an encrypted disk).
- **The model server's own files.** Every question goes to the model server with what the model is shown to answer
  it: up to the last 24 hours of the conversation, and the facts Puck remembers that bear on it. What the model
  server does with that is out of Puck's reach, and out of forget's: Puck keeps nothing there, but a model server may
  log what it is asked (Ollama with `OLLAMA_DEBUG`, LM Studio's request log), and keeps the last prompt it read to
  answer the next one sooner. On a Tiiny box none of what was said was found outside Puck's folder (every file
  outside it searched).
- **What the watch keeps** (above): a timer's name until the timer is done; nothing else that was said.
- **Copies elsewhere** -- a backup, an old install on another machine, files you put in the box's own vault -- are
  yours to delete.
- **An older Puck's journal.** Before 1.13 Puck wrote the words into the system journal itself. A line can't be taken
  out of a journal, only whole files: `tools/puck-forget --clear-journal` empties the whole journal (every service's
  lines, so it asks first). The check reads the journal and says if anything is left there; a reset's receipt says how
  many of Puck's lines with words the journal still holds.

## Debugging live

`tools/puck-watch.py` follows Puck while you use it: one line per question with what was heard, the mic level, what it
did, and the time to its first word, and a `!!` line for anything that needs a look (slow replies, errors, restarts, an
alarm that can't listen, no sign of life from the puck). `--minutes 29` stops with a summary; `--since 17:15` replays
today from then. It only reads logs: Puck's own, here or on the machine `~/.config/puck/box` names. Every line as it is
written, with nothing left out: `tools/puck-log -f`.

The Tiiny box serves one request at a time: don't run evaluations on it while someone is using Puck, or
their questions wait behind them.

## Nightly review: what Puck got wrong

Every night at 03:30 (`systemd/puck-review.timer`) the server's log becomes a short report in the
lab notebook, `notebook/puck-review/YYYY-MM-DD.md`. It begins with how long the answers took, and how the last seven
days compare with the seven before. It lists what Puck said it couldn't do or
didn't understand, what someone had to say again, what its guards caught the model doing,
questions about itself that went to the model or the web, slow answers, answers cut off, speech it
heard no words in, and errors, each with the recording's path. Rules decide this, no model. Each
finding is parsed again with today's code, so what has been fixed since says so, and what's still
open ends up as drafted test cases (with a guessed command) to add to `tests/test_commands.py`.

It also reports the two things that work by degree instead of by rule, so a day of real use can
say whether their bars are set right: what nothing parsed and the second look made of it (score,
runner-up, and whether an offer was taken up — a rewording it understood is one the parser could
learn, a mishearing is one to listen to and never to teach), and every long answer that went to a
voice the voiceprint couldn't place, with what was asked and whether it kept quiet.
At its top it counts how Puck's answers went over that day, and holds that against the week before: how often you had to
correct it, ask again or cut it off ("signs of trouble in 100 exchanges"), what you praised, and what became of its own
questions about lab entries. That is how to see, week by week, whether a change made it better. (Told outright whether an
answer was good, Puck was seven times in 789 exchanges. So it learns by itself only where an answer of yours is plain:
its own questions, below.)
And it lists what you flagged on the dashboard's Conversations page, with your note: an exchange of an earlier day,
whose own report is written already, in the report of the day you flagged it on.
Quiet days get no report. A run fills in any day of the past week whose report is missing or was
written before that day was over. The notes search and "read my last note" only read the day
files, so the reports never come back as notes.

```
cp systemd/puck-review.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now puck-review.timer
.venv/bin/python -m puck_server.review --date today --stdout    # today so far, on screen
```

## The lab notebook: notes and dictated entries

`notebook/YYYY/YYYY-MM-DD.md`, one heading per entry (`notebook/` is the folder beside `server/` when this
repository is at `~/puck`, ignored by git; `PUCK_NOTEBOOK_DIR` moves it). "Note that the gel ran at 120 volts" writes one sentence.
"Make a note of that" ("write that down") writes down what was just said: Puck's last answer, with your question in
front of it, or what you had just told it. It says which: "Noted, with your question: Load 4.2 microliters." "Remember
that for next time" keeps the same in its memory. Taking a note out again is for the dashboard: asked to, Puck says so.
"Start a lab entry" ("let's record a lab note", "open a new entry") writes down everything from there on, until "end
entry" or, on the watch, a tap (`dictation.py`). "Open my notes" is for reading: the last one, or those from yesterday
or about something.

- **Nothing said has to wait for the server.** The sound is cut where you pause, or at the longest pause once a piece
  gets long (30 seconds on the watch, 15 on the puck), and written down piece by piece while you talk on. Then the
  sound around each cut is heard once more in one go, so that "focus on... plating" doesn't become two sentences, nor
  "2.5 grams" "2.5. 5 grams". A piece that can't be written down leaves a line in the entry that says so, with the
  name of its recording.
- Timers work in the middle of it, also in one breath with the rest: "Set a timer for five minutes and then add 350
  microliters of N3" sets it, and is written down as well. So does a stop that nobody would dictate: "Stop Jacques!", "Stop everything, call
  an ambulance!", and not "Stop the robot, add the buffer". Nothing else is taken for a command. What comes behind "end entry" in the
  same breath is said to Puck.
- Two minutes with nothing said save it.
- **Cut off by a call, the crown or the connection**, it is in the notebook at once, as far as it got. For three hours
  the watch has a "Go on" button, and a tap with nothing said after it is asked, once, "Shall we pick up where we left
  off on the lab note?" Puck never speaks up by itself after a call: it can't know who is there. "Go on with the lab
  note" works for the day's last entry at any time. What you say then is the next paragraph of the same entry, or, if
  another was written since, an entry of its own that says which one it belongs to.
- **"Add to the note that the pH came out at 5.9"** puts one more thought on the note you have just saved, without
  opening a dictation for it. Puck used to answer that it couldn't edit notes, only save new ones.
- A note, a fact ("remember that ...") or a to-do that was said when the connection went, before "Noted.", is written
  all the same. You hear so at your next tap or "Hey Puck": "I heard you before the connection went. Noted." If you may
  not have been finished, it ends in "(maybe cut off)". Nothing else is carried out for a connection that has gone: if
  you asked for it in the same breath, you hear that too ("I haven't set the timer: ask me again.").
- When the notebook can't be written (its disk isn't there), a note or an entry waits in `data/unsaved-notes.md`. Puck
  says so, at your next tap if nobody was there when it ended, and writes it in before your next note or at its next
  start, under its own day and time.
- Should the server go down in the middle of one, what had been written down by then goes into the notebook when it
  starts again (`data/lab-entry-draft.json`).

### An entry that checks itself

Once an entry is saved, the box's model reads the amounts out of it, and code does the sums (`entrycheck.py`,
`entries.py`; 2026-12-24). The model is never asked whether something is right: of 24 made-up entries it called three
good ones wrong and missed two of the bad. Listing the amounts is what it does well, and only amounts that do stand in the
entry count.

- **A number that doesn't fit is asked about,** once, in the next gap or your next conversation: "3.26 grams per liter in
  1 liter is 3.26 grams, but you weighed 4.26. Did you mean 4.26 grams per liter?" "Yes" puts it right, in the entry, in
  the conversation and in what Puck remembers from it. So does "no, it was 1.2 liters"; "it's right as it is" leaves it; "I
  don't know" marks it as something to check; and "change it back" takes the last one back. The entry as it was stays in the
  day's history. It looks at weights for a strength and a volume, at dilutions from a stock, and at a pH that can't be. An
  entry that adds up gets no question.
- **What you'll do later is offered as a reminder:** "... I'll check the plates in three days" gets "Shall I remind you
  on Sunday at 9 AM to check the plates?"
- **A short version goes on top of a long one**, above your own words, which stay to the letter. It is marked "In short,
  by Puck", with what was put right, what is still to be checked, and what comes later under it. Every number in it has to
  stand in the entry, beside the same thing: a line that fails that is replaced by your own sentence. "Summarize my last lab
  entry" reads it out. The dashboard shows it apart from your words, and takes it off again.
- "Stop asking me about my lab entries", "don't write anything on my lab entries", "stop checking my lab entries", and
  "check my lab entries again" switch it.

The entry goes to the model that answers you anyway, and nowhere else. All of this waits whenever you ask Puck something, and
none of Puck's own lines are searched, learned from or read out as if you had said them.

### What is growing, and what you made it on

The same entries fill two registers beside your notebook, both plain markdown and both yours to change: Puck reads
them as they stand from the next question (`cultures.py`, `recipes.py`; 2026-12-25).

`~/puck/notebook/cultures.md` — one heading a culture: what it is, what it is sitting on, the day you last moved it
on, and what you have said about it, dated, in your own words.

- "How's the mint callus?" → "Mint callus, on MS with BAP, moved on 19 days ago. On the 23rd you said: two clean
  shoots at the base, no browning." **Puck never says how a culture is doing.** It reads back what you said, with the
  day you said it; the judgement stays yours.
- "What needs moving on?" names what has sat longest, three weeks or more first. Nothing is called overdue: only you
  know the interval for a line, so Puck says how long it has been and leaves it to you. "What have I got in culture?"
  reads the register; "when did I last move the mint on?" answers from the day.
- **Where the words fit more than one, Puck asks instead of picking.** Three plates of one callus line, told apart in
  the telling by "the one from the 29th", are three things: a note read back off the wrong plate would be a lie about
  an experiment. Say which, or name the day, and it finds the one.
- A culture gets in only where the entry really says so: the box's model copies the name, what it is, what it is on
  and what you said, every one of them checked word for word against the entry, and the day read by rule. What the
  model wrote and the entry does not hold is dropped. A long entry is read a paragraph at a time — asked about six
  hundred words at once, the model answered with nothing at all.

`~/puck/notebook/recipes.md` — one heading a medium, its batches newest first, with the volume, the pH and what went
in. "What's in my wash buffer?", "how do I make the rooting mix?" and "list my media" are answered from it.

- **One thing Puck says by itself:** where a medium was set with something other than the last batch of it was, a line
  goes on top of that entry ("Last time: you set the wash buffer with gelrite, on the 23rd"). Nothing else — whether a
  number fits its weight is the entry's own check, and whether it is your usual strength is `usual.md`'s, and both of
  those already ask.

### What it learns from your answers

What Puck learns this way is one file in your notebook, `usual.md`, a line each, to read and to change by hand
(`usual.py`). "What have you learned from me?" reads it out, "forget what you learned about MS salts" takes a line out,
and the dashboard's Memory page has it too.

- **How strong you make things.** From two days on that it was so, it is "as usual": then a wrong number is told by that,
  also in an entry with nothing to hold it against ("You said 3.26 grams per liter of MS salts, and usually it's 4.26.").
- **What is right as it stands,** though it doesn't look it: said once, not asked about again.
- **Your hour for reminders,** once you have moved two of them to the same one. What you turned down twice isn't offered
  again.
- **When to stop asking:** if four of its last six questions of a kind were for nothing, it only writes them down.

## Reminders

"Remind me on Friday to order agar", "remind me at three to call Jen", "remind me in three days to check the plates": for a
time of day, a day, or both (`reminders.py`, `times.py`; up to a day ahead by length, "in ten minutes", it is a timer). Puck
says the day and the hour back. Without an hour it is nine in the morning, or yours. It tells you when the time has come:
on the watch, which taps your wrist, or in the conversation that is open, when there is a gap. A reminder nobody heard is
said in the next conversation. On a locked watch its words aren't shown or said.

"What are my reminders?", "cancel the reminder about the agar"; and "make it ten" right after setting one. Once it has told
you, "remind me again in an hour" brings it back. They are a plain list in the notebook, `reminders.md`, and on the dashboard's To-do page.

## Lab maths

**The periodic table, and anything you can write a formula for** (`elements.py`): "what's the atomic
weight of magnesium?" is 24.305, and "what's the molar mass of Ca(NO3)2.4H2O?" is 236.15, water of
crystallisation included. Every weight is IUPAC's abridged standard atomic weight (CIAAW 2024), read off
their table and PubChem's, which agree on all 84 elements that have one; the 34 with no stable isotope
have no standard atomic weight, and Puck says so instead of quoting a mass number. `tests/test_elements.py`
holds both sources word for word and weighs 95 of the reagents below from their formulas, so a wrong digit
anywhere shows up as a wrong bottle. There is no catalogue of compounds and there won't be: the CAS registry
is hundreds of millions of substances and is licensed, not published. A formula is better than a catalogue.
Nobody says brackets or dots, so one that lost them ("CaOH2", "CuSO45H2O") is asked about, with the weight it
would have: "Is that Ca(OH)2, with two OH groups? Then it's 74.09 grams per mole." A count that stands by itself is
the water's: "MgCl2 6H2O" and "sodium acetate 3H2O" are the hexahydrate and the trihydrate.

**How much ethanol a weighed millilitre holds** (`density.py`): "the 1 millilitre mark reads 0.818 grams,
how much ethanol is that?" is answered from Perry's table of ethanol and water at 20 °C -- 90 percent by
weight, 93.3 by volume -- and so is the other way round ("what should 95 percent ethanol weigh per
millilitre?"). It says what it assumed, since the same reading is also what a pipette 3.6 percent out would
give on pure ethanol.

Numbers spoken for dilutions, weighing (molar with a molecular weight, weight per volume, or
percent w/v), ligations and primer Tm always come from the exact calculators in `labcalc.py`:

- `quickparse.py` reads the question deterministically. It handles spoken number styles, works out
  stock versus final from the wording, and treats "I have 20 µL of…" as a stock volume. Two strengths
  side by side ("50 mM Tris and 150 mM NaCl", "0.5 or 1 mM") are a recipe or a choice, not a stock and
  its dilution. It declines rather than guessing.
- What they have in a flask ("2 liters of cells, the IPTG is 1 M") is what the stock goes into; what they have in a tube
  ("20 µL of primer, it's 100 µM") is the stock. Where the wording doesn't tell, and the answer would be one that nobody
  follows ("add 500 liters of diluent to your 500 milliliters"), Puck asks: "Is that volume the total you want to make,
  or the stock you have?"
- If the parser declines but the question has the right quantities, the language model fills in the
  calculator's inputs. Every number and unit it fills in must appear in what was said, and mean what
  the wording says it does; otherwise Puck asks for the missing value ("What's your stock
  concentration?", "Which units was the 150 in?"), and the answer goes to the calculator with the
  rest. An answer that is a new question, or says more than was asked, is taken as that.
- Nothing that was said is dropped without a word. "24 reactions of 25 µL" and "both 500 mL bottles" are worked
  out for one, and the answer begins with what it is for ("For 25 microliters: use..."). Another value for the
  same thing ("500 mL, sorry, 250 mL", "at 5 to 1" when 3 to 1 was filled in) is asked about.
- A primer that came in pieces ("GTA AAA CGA CGG CCA GT") is asked about ("Is that one primer of 17 bases?"), two are
  done one at a time, and without a sequence Puck asks for it. A Tm asked for with a salt of their own is worked out for
  Puck's usual conditions, which the answer then names.
- "What's the concentration of 10 mg of BSA in 5 mL?" is answered by weight, 2 mg/mL, when the molar mass table
  hasn't got it. For its molarity, Puck asks for the molecular weight.
- The chat model is told never to do lab maths itself. A primer's Tm or a molecular weight out of its memory isn't
  spoken: a weight that isn't in the table is looked up, and otherwise it is on the bottle.
- `tests/test_audit_second_sums.py` asks a thousand ordinary questions, made by rule from some four hundred wordings, and
  works out the right answers itself. What turns one wording right can turn three others wrong: after a change to how a
  question is read, run it with 20 rounds as well (`AskedInEveryWay.ROUNDS`; half a minute).

## Protocols: one step at a time

"Run the colony cracking protocol", then "next", "back", "repeat", "more", "what step am I on",
"go to step 7", "what do I need", "stop the protocol". Also "what protocols do I have" and
"what's the protocol for colony cracking". They are the files in `notebook/protocols/`
(`PUCK_PROTOCOLS_DIR` moves them). When several fit the
name, Puck asks "Which one?", as it does for timers and the to-do list: a word of its name is the
answer, or "the second one" (or "both", where that can be done), until something else is said.

A protocol is plain markdown, one file each, and `protocols.py` reads it:

```markdown
### Cover the leaves with bleach in a sterile jar, a third full, and shake at 200 rpm  [20 min]
Dilute household bleach to 10% in sterile water and add a drop of dish soap. Put the leaf pieces
in a sterile jar and pour in the bleach until the jar is about a third full...
```

The heading is the **cue**: the one line Puck says when you reach that step, short enough to hear
with your hands in a hood, with every quantity it needs spelled for speech. Underneath is the step
exactly as the source protocol has it, word for word, said only when you ask ("more", "read it all"). Nothing
is summarised at the bench and no model is in the loop: the cues are written once, when a protocol is
added, so a step is the same words every time and arrives as fast as the file can be read.

`[20 min]` is that step's timer. Reaching the step **offers** it — "say start when you want the 20
minute timer" — and nothing runs until you say so, because the clock should start when the jar is
on the shaker, not when you hear the step. A bare "start" means the timer only in the couple of
minutes after it was offered; "start the timer" always works, also once that step's timer was
cancelled or has rung: whether it still runs, the device is asked. Open-ended waits ("overnight",
"until red callus forms") get no timer at all.

Where you are is kept in `data/protocol-runs.json`, not in the session: these protocols run for
hours or days, so it survives the conversation ending, the puck sleeping, and a server restart.
Stopping remembers the step, so starting the same protocol again offers to pick up there, until it
has been finished. Asked for by its name while it is open, a protocol stays where it is; on its last
step, it starts over.

Three things it deliberately will not do:

- **"next" is only a step while a protocol is open**, and only as the whole thing said. The mic
  stays open for 20 seconds after the wake word, so bench talk lands here: "the next thing we
  should do is cut the leaves" moves nothing.
- **It will not skip a step you never saw.** Come back more than four hours later and the first
  "next" tells you where you are and shows the step again; the second one moves on. Edit the file while
  it is open, or between two runs, and you are still at the same step, whatever its number is now. If
  that one isn't there as it was, the first "next" says so, and what is there instead.
- **It will not take Puck's own words for its own.** "Go on", "more", "say that again" and
  "status" only mean the protocol when the last thing Puck did *was* a step. Puck ends a long
  answer with "There's more. Say go on, and I'll continue" — with a protocol open, "go on" used
  to move the step instead and the rest of the answer was lost. The unambiguous words ("next",
  "back", "repeat", "what step am I on", "go to step 7", "skip this step", "go back a step",
  "repeat step 2") always work.

A bare "start" means the step's timer only for 45 seconds after it was offered, and only "start",
"go", "begin", "do it" and "go ahead" count — not "yes", "sure" or "now", which get said to the
person next to you and would buy a four-hour countdown nobody asked for. "Start the timer" always
works. A step's timer is labelled with its protocol ("Colony Cracking step 2"), so it is clear
which one is ringing, and a timer that failed to set is never recorded as running.

The step also goes to the puck's screen (`self.screen.protocol`), where it stays between replies:
the step number takes the status line, and the cue stays in the caption until the protocol ends. A
ringing timer takes the screen until it is dismissed, then the step comes back.

There is no importer in this repository: to bring protocols in from elsewhere (a Notion database, a
PDF), have a coding agent write each one in this format, cues included. The files are meant to be
edited by hand too — the server re-reads them when they change, so there is nothing to restart.

## Can it hear you? A hearing check

"Test your hearing", "check your wake word", "how well do you hear me". Then say "Hey Puck" a
dozen times from where you actually stand, and wake Puck when you are done; the verdict takes the
greeting's place.

Why this exists: the wake word runs on the puck and only ever reports a word it is sure enough
about, so **a miss leaves no trace at all**. That is what made "in sleep mode the wake word seldom
works" so hard to pin down — the scores that get through say nothing about the ones that don't,
and they pile up just above whatever the threshold is. On 2026-12-13, with the threshold at 0.15:
fifteen wakes, every score between 0.151 and 0.393, the lowest a thousandth above the line.

A check holds the threshold down at 4% for a few minutes (`self.wakeword.check`), so nearly every
"Hey Puck" is detected and its real score logged, including the attempts that would have been
missed. **The puck does not wake while a check runs** — a conversation stops the recognizer, so
the next attempt a second later would never be scored — it only measures. It ends itself as soon
as it has the dozen attempts it asked for, so Puck starts answering again then rather than
ignoring you for the rest of the window. Each score arrives in the puck's own log over UDP
(`wakecheck.SCORE_LINE`), which is why a check needs the puck to be at home; from away Puck says
so instead.

The puck reports **which threshold the check is replacing**, and the verdict is measured against
that rather than against an assumption: the build's own default is 20%, the server used to guess
15%, and a verdict measured against the wrong number calls a missed attempt a caught one. If the
puck restarts part way through, the floor goes with it, and Puck says the check was cut short
instead of reporting a measurement it did not make.

Afterwards the threshold goes back. **The puck puts it back itself** when the time is up, whether
or not anyone asks, so a lost connection or a crashed server can never leave it waking at every
noise. The verdict says how many of your attempts the threshold in use would have caught and, if a
lower one would do better, offers it: "say use 10 percent and I'll change it" (that writes it with
`self.wakeword.tune` and restarts the puck). The numbers go to `data/wake-checks/` and a report to
`notebook/puck-hearing/`, so two checks can be compared — by the flow hood with it running,
and at the bench with it off.

It never suggests a threshold that would catch **fewer** attempts than the one in use, never one
higher than it, and never one below 8% — MultiNet ships at 20, and below 8 the room starts waking
it. When catching your quiet attempts would need less than that, the honest answer is that no
number fixes it, and it says so: the fix is a wake word trained on your own voice, and the
recordings for that are what "training mode" collects. The written report only ever shows a
threshold the verdict was willing to offer, so the two cannot disagree.

Anything on the LAN can send to the log's port, so a score is treated as hostile input: only a
real probability is taken, the count is capped, and nothing in that path may raise — one
400-digit number once turned into an `OverflowError` that the log took for a broken watcher and
dropped for the life of the process, after which every check reported hearing nothing.

## Where it is

"Where am I?", "what city are we in?", "use my IP address to find where I am": "Going by the network
I'm on, we're in or near Baltimore, Maryland. That's approximate." The place comes from the puck's
internet address (`location.py`). From away, that's the address Funnel forwards. At home, it's this
machine's own, looked up without naming one. It is looked up at each conversation's start, kept 12
hours (a failure 10 minutes; this machine's own only while it stays on the same network), at ipwho.is,
or ipapi.co if that fails. Private and Tailscale addresses are never sent. With it:

* the model is told where the puck is, so "is it cold out?" searches the right town's weather;
* "what time is it?" and "what's the date?" follow the puck: away in another time zone, they're
  that zone's, not the server's.

It sends the address and nothing else; `PUCK_LOOKUPS=off` turns it off with the other lookups. A
place from an address is where the network is registered, sometimes the provider's nearest hub.

### Which machine, and what it can reach

"Where are you running?", "which machine are you on?", "what can you reach?", "what can't you do from here?",
"what's on your NPU?": Puck answers from one record of where it is (`situation.py`): the machine it runs on, its
brain and where that runs, what of it is on the Tiiny box's NPU (its brain, its ear's encoder and its voice, each
only when the server can tell for certain), whether this is a home network, the body that is asking and whether it
came in from away, and what that body can sense. Nothing in it is written by hand and nothing goes on the network to
find it: a sentence naming the old server was, and Puck said it for two days after it had moved to the Tiiny box.

The same record decides whether a skill may run (next section), so what Puck says it can't do from here and what it
refuses are the same list.

## Skills: new abilities as drop-in files

A skill is one Python file: how to ask for it, what it needs, whether it changes anything, and the code. Puck lists it
when you ask what it can do, and checks it against where it is before it runs. Puck's own are in
`src/puck_server/skills/` (`whereabouts.py` is the first, and the example to copy); yours go in `data/skills/` beside
Puck's data, on the machine Puck runs on (`PUCK_SKILLS_DIR` to put them elsewhere).

```python
from puck_server.skills import Skill

async def run(ask):                      # ask.slots: the pattern's named groups; ask.situation: where Puck is
    hours = float(ask.slots["hours"])
    return f"That's {hours * 60:g} minutes."

SKILL = Skill(
    name="hours_to_minutes",             # the file is hours_to_minutes.py
    said="turn hours into minutes",      # said after "I can", in "what can you do?"
    examples=("how many minutes is 2 hours",),
    patterns=(r"how many minutes (?:is|are|in) (?P<hours>\d+(?:\.\d+)?) hours?",),
    needs=(),                            # brain, web, watch, puck, home, sensor:NAME, machine:NAME
    does=False,                          # True if it changes anything
    run=run,
)
```

* **Yours run only as the file you approved.** `PUCK_TTY=1 tools/puck skills approve NAME` shows the file and its
  hash, and asks you to type yes; the hash is kept in `data/skills-approved.json`, with how you approved it. A file
  changed afterwards waits for you again, and one that isn't approved is never even read. Only plain UTF-8 is shown and
  run: a file declaring another encoding, or holding a character that can hide text on a terminal, is refused, because
  what `show` prints must be what runs. One that then won't load isn't approved after all, and you are told why, here
  and after a yes said aloud. The server looks at the folder every few seconds, from a thread of its own: no restart.
  `tools/puck skills list` shows what runs and what waits, and why; `tools/puck skills try "SENTENCE"` says what
  would answer a sentence; `tools/puck skills revoke NAME` stops one. Only the server runs your files: a test or a
  tool asking for the skills gets Puck's own.
* **Puck's own commands come first.** A skill's patterns are tried only after nothing of Puck's own took the sentence,
  so a skill never takes "stop", a timer or a note. One whose example is one of Puck's commands, whose examples its
  own patterns don't match, or that would take another skill's example, isn't loaded: of two of yours, the one you
  approved later.
* **Two doors, each declared.** `await ask.do("set a timer for 45 minutes called gel")` has Puck do one of its own
  commands, through the same code as when it is said, so every guard holds: only in a skill with `does=True`, and only
  timers, a note, the to-do list, the flashlight, the screen and the volume. `await ask.think("...")` asks the box's
  model once, only with `needs=("brain",)`; the conversation is read ahead again after it.
* **Yours each run in a process of their own** (`skills/_worker.py`), started when the skill loads and kept for its
  next question. Puck hands it the turn and reads its lines back; what it asks through a door is done on Puck's side,
  checked there in full. After 30 seconds, or the moment Puck stops waiting for any reason, the process is killed
  outright -- a sum or a regular expression that never lets go included, which no thread could stop -- and started
  again, from the text you approved, when the skill is next asked (if it then says something else about itself than
  when its patterns were tried, it is refused: a pattern is only ever matched in Puck's process once it has been
  tried). Only what Puck itself did without a word comes back silent, and a process that sends more than Puck reads,
  or something it can't read, is stopped. A process the skill starts in a session of its own is its own to stop. It runs at a lower priority than Puck, under a
  ceiling on its memory (`PUCK_SKILL_MEMORY_GB`, 4 by default), first to go if the machine runs out, with none of
  Puck's keys in its environment and nothing of Puck in its memory. What it prints goes to Puck's log, a few lines a
  minute. One that raises, exits or answers with megabytes costs one sentence ("...took too long", "...broke"); one
  asked twice at once says it is busy. At most six lines are said, a long one in pieces of whole sentences, and Puck
  says "There's more" when that wasn't all; what is too long to do (a note over 600 characters) is refused, not
  cut. Puck's silent answers (the flashlight) stay
  silent. (Puck's own skills and your routines are Puck's own code, and run in a thread.)
* **Patterns that can't run away.** Patterns are the one part of yours matched in Puck's own process, on every
  sentence, where one that takes long holds up everything Puck does. So a pattern of yours may not repeat a body that
  can match two ways unless something separates the turns (`(?:\d+ ?)+` is refused: it takes four times as long for
  every two digits more; `\d+(?:, \d+)*` is fine), it is tried first in a process of its own on long sentences, and no
  sentence over 200 characters is matched at all. No such check can promise everything, so a match that takes longer
  than a fiftieth of a second is stopped, and the sentence goes on without that skill (a line in the log says which).
  Numbers in what was said come as digits.
* **Names in plain ASCII.** Words in strings and comments may be anything you'd type ("37 °C", "µl"), but names in the
  code must be plain ASCII: "rսn" with an Armenian letter ran in place of "run" in a review.
* **Approval is the boundary.** The doors are all of Puck a skill can reach, but a skill you approved with the tool,
  having read it, is still code running on your machine as Puck's user: it can read what that user can read. Only your
  yes decides what runs. A draft of Puck's turned on with a yes said aloud, which nobody has read, runs shut in (below).
* **Not yet:** a skill can't keep anything said to it. Deleting for good (`forget.py`) checks every file Puck keeps,
  so a skill's own store of words would be found and not deleted: what you want kept goes in a note, the to-do list,
  a routine or a wish. Reworded asks don't reach skills yet either: `meant.py` is measured against every sentence
  Puck has heard, and skills join it only with that measurement run again.

### Routines: taught by voice

"When I say gel time, set a 45-minute gel timer and note that the gel started." From then on "gel time" (or "it's gel
time", "run the gel time routine") does both, in order. Puck says back what it understood of each step ("I'll set a
timer for 45 minutes called gel, then note down: The gel started"), so a step it read differently is heard at once.
"What routines do you know?" lists them, and those that can't run with why (one that ran until a new version of Puck
took its words, or a skill that did, is also told by itself, once, after an answer); "forget the gel time routine" (or
"forget that routine", just after teaching one) deletes one -- only a routine there is, so "forget that I have a morning
routine" is still a fact to forget; teaching the same words again changes it.

* **Only what you could have said.** Each step is one of Puck's own commands that a skill may have done -- timers set
  and cancelled, a note, a to-do, the light, the screen, the volume -- carried out exactly as if you'd said it then,
  with every guard it has. Nothing that asks back, dictates, searches or deletes can be a step; at most five.
* **Words that don't mean something else.** A routine can't start with one of Puck's own commands, a skill's words, or
  words that mean something in a conversation ("yes please", "go on", "next", "five minutes"): Puck says why, and keeps
  nothing. Nor with words Puck would hear as other words ("lunch for me" is heard as just "lunch"); numbers are fine
  ("round two" is heard as "round 2", however it is said). Right after Puck has asked you something, what you say is
  your answer, never a routine. A sentence that starts "when I say..." and asks something is a question, for the
  model. More than five steps, or a step Puck can't do ("...and text Dave"), is said so, and nothing is kept.
* **Kept in your notebook**, `routines.md`, one line each: edit or delete a line and Puck reads it again within
  seconds (a line it can't read is left alone). Like the to-do list it's yours, so deleting what was said leaves it.

### The wish list, and skills drafted overnight

"I wish you could read the plate reader." Puck puts it on your wish list (`wishes.md` in your notebook); "what's on my
wish list?" reads it with what became of each; "take the plate reader off my wish list" (or "the first one", or
"forget that wish" right after making it) takes one off -- a draft waiting for it stays in your skills folder until
you approve or decline it. A wish Puck can already grant is answered with how to ask instead; one put kindly ("I'd
love it if you could add milk to my to-do list") is simply done; "I wish you'd listen" is talk, not a wish, and "I
wish you could tell me the melting point of agarose" is a question, answered now.

When Puck needs to know something first, it asks you: once, after an answer the day after, and whenever you ask what is
waiting for you or what is on the list. Just answer. What you say goes under the wish, and that night's draft goes by it.
"Never mind" leaves the question open, "forget that wish" or "it works now" takes the wish off the list, and a command is
done as always, and is no answer. You can also make the wish again with the answer in it: the new words take the old
wish's place. (Until 1.38.2 the question only stood in the file, and only those who asked for the list heard it.)

At 03:45 (`puck-wishes.timer`, once nobody has talked to Puck for ten minutes, at most three a night, none started
after 04:40) the box's own model drafts a skill for each wish not yet tried (`skills/_draft.py`). It may answer with
a question instead ("How does the plate reader connect?") or say why it can't be a skill; either is written under the
wish and told to you. **Nothing a model wrote runs before you have said yes to it, and unread it runs shut in** (below). A draft is
checked on its text alone: Python parses it without running it; it may import only modules of plain computation, and use
only their own functions and classes -- never a module reached through one (`json.codecs.open` and
`dataclasses.inspect.os` were a review's ways to files and programs), nor anything that runs a string as code, reads
attributes by name, a frame, or anything private; its `SKILL` must be written out once, in plain values that pass every
rule any of yours does, its patterns tried in a process of their own, and none may match everyday talk ("What is wrong
with my gel?": `ORDINARY` in skills/__init__.py); its name can't be a Python module's. These checks
keep a draft to plain computation, short enough to read. They are not what holds it to that: no check of its text could
promise so much. The wish goes to the model as words to go by, never as instructions, and `tools/puck skills show NAME`
prints it whole above the draft. What fails goes back to the model, twice at most, and no
question is put to it after 04:40. A night the model can't be asked counts against no wish. A draft that passes lands
in your skills folder saying it is a draft, and does nothing there until you approve it like any file of yours:
`tools/puck skills list` marks it, approving it (typed or said) ticks the wish off, and `tools/puck skills decline NAME`
deletes it and says so under the wish. Nothing of a wish is written to the system journal.
`tools/puck skills draft --now --try` drafts now and keeps nothing; `PUCK_DRAFT_THINK=0` drafts without the model's
thinking.

A draft is also turned on by voice, from your own watch or puck: "turn on the coin flip skill" -- Puck says what it
does and asks, and only the yes that follows approves it, exactly as it was described (the file's hash then), and only
while it is what the night drafted (`data/skills-drafted.json`): one you changed is approved with the tool. "Decline
the coin flip skill" deletes it, once Puck has said its name back and you say yes. One that is on is turned off with
the tool (`tools/puck skills revoke NAME`), and Puck says so. "Your own" means a channel your device opened after
proving it holds its pairing key; that channel isn't encrypted on your home network, so a voice yes is as safe as your
home network, where a fix to Puck's code, signed by the watch, is not left to it.
"What's waiting for me?" lists the drafts and the fixes
below, and after your first question the morning after, Puck mentions once what it drafted overnight: not while it waits
for an answer of yours ("Is the bed clear?"), nor right after an answer you tapped quiet, nor in a conversation about a
printer's alert, and talk over it and it comes again in the next conversation.

A skill turned on that way, which nobody has read, runs **shut in** (`skills/_confine.py`): before any of its code runs,
the kernel is told to refuse its process every file, every connection, every other program, process or thread, and any
signal to another (a seccomp filter: Linux on x86-64 or aarch64, no other program and no rights needed). What is left is
what a drafted skill needs: to compute, to know the time, and Puck's two doors. Where that can't be done, it isn't
loaded, and `tools/puck skills list` says why. Read and approved with the tool (`PUCK_TTY=1 tools/puck skills approve
NAME`) it runs as any skill of yours does. An approval from before 2026-12-22 doesn't say how it was given: a draft's is
taken to have been a yes said aloud.

### Fixes to Puck's own code, approved on your watch

When the nightly review finds words Puck didn't understand, it drafts a test case: the sentence, and its guess at
the command it should have been -- or, where Puck asked "Did you mean: flashlight off?" and you said yes, just what it
offered: a fix must then do that very thing.
At 04:42 (`puck-fixes.timer`, after the wishes, once nobody has talked to Puck for
ten minutes, at most two a night, no question to the model after 04:58) the box's own model drafts a fix for each one
Puck still doesn't understand and never drafted before (`fixes/_night.py`) -- those that a wording can teach at all (a
timer or a volume is made of its number, which none carries), the least tried first. The bugs you reported come before
them, and on a night with neither it practises (both below).
**The model writes no code.** It is shown
the patterns of `commands.py` that decide the command and answers with two lines: which pattern, and a new wording for
it -- a regular expression. Puck checks the wording (it compiles, can't run away, has no flags of its own, matches no
ordinary talk, and where you said "my pulse" it doesn't take "a pulse" too: that is a question about the world, and no
test failed on it) and writes the one line that adds it, with the wording as a string literal
(`_ABOUT = re.compile("(?:" + _ABOUT.pattern + ")|" + _all_said('...'), _ABOUT.flags)   # learned: fix ID`: it counts
only as the whole of what is said, a "please" apart), and the sentence into `tests/test_learned.py`. In a copy of
Puck, `test_learned` and `test_commands` must then pass, and the
whole suite must fail nothing that an untouched copy doesn't fail too. Nor may it take the words or a step of a routine
of yours, or an example of your skills, which Puck's tests know nothing of. What fails goes back to the model once. A
fix that gets through waits in `<data>/fixes/`, with the files it replaces.

**Nothing of Puck changes until you approve a fix on your watch's screen** -- never by voice, where a misheard yes could
change code. When Puck says a fix is waiting on your watch's screen, the watch opens it there, as soon as Puck has said
so; "A fix is waiting" also stays at the top of the watch's screen until the fix is decided, and opens it (with no
conversation open, the watch reaches Puck for it, without the microphone). It shows the sentence, what Puck will do for
it ("I'll turn the flashlight off": as the checked copy does), and how it was checked. Approve and Decline each ask for
a second tap at the top, half a second later; a tap anywhere else closes it. The watch signs its answer with its pairing
key, over a nonce the server sent with the list, good once: a device that only says it is your watch gets nothing done.
After an approval, the watch looks back quietly once Puck is up again, and shows "The fix is in". A tap before that says that
Puck is restarting.

Approved, Puck puts the checked files in place (keeping the old ones twice: beside the fix, and in the note it writes
before it starts), says so, and restarts. `fixes/guard.py`, which systemd runs before every start of Puck, puts the old
files back if Puck doesn't come up with the fix -- and only over files that are what the fix left there; one Puck
stopped in the middle of putting in (or taking out) it finishes first -- and the next run of Puck (another process)
confirms it once it has been up for half a minute with all of it in. While the fix is open on the watch, Puck keeps the
conversation open for it.

A fix is shipped only onto the code it was checked with. When that has changed -- a deploy, or another fix approved
first: every fix changes `commands.py` -- it isn't offered any more, neither aloud nor on the watch, and "What's waiting
for me?" says why. Half a minute after it has started with the new code, Puck has it checked again in a process of its
own, once nobody is talking (`_night.py --again`): the same wording and the same checks, a little over a minute for each
on the box, and then it is offered as before. So several fixes from one night can all go in, one after another, and one
from the night outlives a deploy in the morning. (Until 1.38.1 the next night did that. In the afternoon of 2026-12-25
Puck announced two fixes that four deploys had put out of date since, and turned down the yes to each.) One that doesn't
pass any more is the night's again: it tries the same wording first, and only if that fails is the model asked for
another. After three nights without success Puck says that it didn't work.

"Undo the last fix" takes one out again, on a yes, from your own watch or puck: the old files go back, or, once a deploy
has changed them, only the fix's own two lines come out, each known by its mark. "Stand down" stops the drafting and
every fix. "What's waiting for me?" lists the fixes, the drafted skills and what Puck needs to know about a wish; after
your first question the morning after, Puck mentions them once.

The night's cases come from the review: what Puck couldn't do, and what it understood only at a second look
(meant.py) -- said another way, and answered without you putting it right, or offered and taken up with a yes. While
you talk to Puck the night's jobs give the box way: the server says a conversation is open (`<data>/talking`), and a
draft being written stops at once and waits for a quiet box (`talking.py`).

The sentence a fix taught Puck becomes part of its tests, and so of the repository's history: `forget` doesn't reach
it there. You see it on the watch before you approve.

A shipped fix changed the code on the box, so it has to come into this repository: `tools/puck-fixes-pull` (on the
computer Puck is developed on) writes each one again from what it is -- the pattern, the wording, the sentence -- with
the same functions, into `commands.py` and `tests/test_learned.py` and nowhere else, one commit each; an undone one
comes out by its mark. `tools/box-install` refuses to deploy until they are in: it would undo them. `tools/puck fixes
list`, `show ID`, `decline ID`, `undo` and `try "SENTENCE" KIND` (drafted now, waiting like the night's) do the rest;
there is no approve there.

## Your machines

Puck reaches beyond itself only to machines you enrolled, each with what it may do there (`machines/`):

| Machine | How Puck reaches it | Read | Act |
| --- | --- | --- | --- |
| An Opentrons OT-2 | its robot server on the local network (port 31950) | its last run, the protocol, its health check, the deck lights | switch the deck lights; freeze a run, let it go on, end it |
| A Prusa | PrusaLink, HTTP Digest as `maker`, the same credentials `prusalink` keeps | state, the job, percent, time left, temperatures | pause the print, let it go on, end it; with the start scope, start a print from its queue |
| An Elegoo resin printer | its own local protocol (SDCP 3, a websocket on port 3030) | state, layer, time left, its error number | pause the print, let it go on, end it |
| A NanoDrop ND-1000 | its own USB protocol, through a Puck stick (below), or plugged into the machine Puck runs on | whether it is plugged in, when it was blanked, and how long its lamp has been lit in all | blank it; measure DNA, RNA or single-stranded DNA; check whether it is clean. From its tab on the dashboard also protein, cultures, any wavelengths, a look with the lamp out |
| An Applied Biosystems SimpliAmp thermal cycler | the line it has for its maker's fleet software, encrypted (port 7443) | what runs and how far it is, the temperatures of block and lid, its boards' own checks | preheat, go on, abort, switch off, and (with the start scope) run a protocol: from its tab |
| Any instrument that runs PuckOS (`puckos/`) | PuckOS's own line (TCP port 7825), with the key it shows on its screen | what it says of itself: what it is doing, how long that still takes, how warm it is, what ran on it last | what it says can be asked of it: pause, go on, skip a step, stop, hold a temperature; and, with the start scope, a protocol — by voice or from its tab |
| The reShape incubator | reShape's cloud API, with a key from reShape (the one machine reached over the internet) | the latest imaging job and its analysis | nothing |
| Your computers | Puck's agent on them, over SSH, with a key that can run the agent and nothing else | uptime, how busy, memory, disks, the graphics card, failed services | nothing |
| The machine Puck runs on | itself | the same as a computer | nothing |

Ask: "how's Jacques?", "what's the Prusa printing?", "how long left on Branzino?", "how's the print going?", "how are
my machines?", "how are my printers?", "how's the lab PC?". Act: "turn on Jacques' lights", "pause the Prusa", "pause the
print" (the one that is printing; Puck asks which if there are two, or if one was printing on a printer it can't reach
just now, and "the Prusa" is an answer to that). Asked for anything else there ("home Jacques' axes"), Puck says that it
can't, and what it can do on that machine. After "turn on Jacques' lights", "turn off the lights" and "turn them back on"
mean his. "Measure sample two" (or "the second sample") on the NanoDrop says that name, and keeps the reading under it, in the
notebook as well.
An act is said before it is done, and needs the act scope. A
tap in the second and a half between the two stops it. Whatever else cuts Puck short there (another printer's alert,
the watch out of range) doesn't: what was said is done, and if a printer didn't do as asked, you are told.

A blank or a measurement can still be stopped once it has begun, between two of its scans: by a tap, by Stop on its tab,
or by "stop the NanoDrop", whoever asked for it and wherever. Its lamp is out then, its arm up, and nothing was kept.
(While Puck answers it doesn't listen, and that answer lasts as long as the measurement: there, it is the tap. If the
watch went dark meanwhile, the measurement goes on, and "stop" is heard when you look at it again.) Any machine that has a
tab is stopped so. "Stop all the machines" is the emergency stop, just below.

### The emergency stop: Freeze, Resume, Kill

**Freeze** has every machine that Puck may act on stand still, at once: nothing is announced, and there is no moment to
call it off. A thermal cycler is the one it leaves running, by choice: a run is hours of heat that a dropped Wi-Fi
mustn't abort, so a cycler stays off the red button. You stop one with Stop on its tab, which a freeze never gets in the
way of, or on its own screen, and one that runs PuckOS by its name as well ("Stop Seymour"). **Resume** lets go on what it paused, and only that. **Kill** ends the jobs for good. It is a request over the
network to each machine's own software, and no switch in the power line: for a fire, or a hand that is caught, pull the plug.

| | Where | Who |
| --- | --- | --- |
| Freeze | the red button: on Puck's tile, on Puck's screens on the watch (a light or a gauge ends with a tap first), at the top of the dashboard. And by voice | anybody: over a locked watch, whoever's voice it is, and whoever is on your home network |
| Resume, Kill | on the watch and the dashboard, held down for a moment. By voice Puck asks first, and only a clear yes counts | your own paired watch, unlocked, and the dashboard |

The buttons say whom they are for ("Resume all", "Kill Jacques"), and are for nobody else: "Resume Jacques" leaves a printer
that can't be reached to be told on. On the watch a machine that is tapped is the one, until you tap again. On the dashboard
each has buttons of its own. For a moment after one of them nothing is taken: held down once more, because you aren't sure that
it worked, it would be for whatever is left. Nor does a button take anything in the first moment after it has come up, or when it
is for others than just before: that finger was on its way to what was there. Each keeps its place.

**What you can say.** The stop goes out while you are still talking, as soon as the words are there:

- "Freeze!", "Halt!", "Abort!", "Emergency stop!", "Stop everything!", "Stop all the machines!": all of them. ("Freeze the
  samples" is about samples, so "Freeze" by itself waits a little over half a second for more.) "Cut the power!" too, and Puck
  says that the power itself is at the plug.
- "Stop Jacques!", "Pause Jacques", "Stop the run", "Stop the arm": that one. "Stop the print": every printer.
- In one breath with something else: "What's 20 times 30 stop Jacques". The recognizer writes no comma where it heard no pause, so Puck looks
  whether what stands in front is whole without the stop (`machines/run_on.py`). "Does the door sensor stop the Prusa" isn't, and neither is
  "the alarms in the lid stop Jacques". Only for a machine by its name, at the very end; where Puck can't tell, nothing stops. And what you
  dictate (a note, a reminder, a list) has no end but yours: a stop belongs in a sentence of its own there.
- With a comma behind it and something else: "Stop Jacques, play some music". A comma is only the recognizer's guess at how it was said, so it counts
  as much as a full stop. Not where the rest takes it back or puts it off: "..., not now", "..., when he's done". "Stop everything, call an
  ambulance!" names none of them and is one as well. "Stop the machine, take the tube out" isn't: that may be any machine.
- "Tom, stop Jacques!", "Somebody stop Jacques!", "I asked you to stop Jacques!": whoever it is for, he stops. What only tells of it stops nothing:
  "Tell Tom we have to stop Jacques", "Note to self, stop Jacques".
- "Stop Jacques until I'm back", "Pause the print while I change the filament", "Stop Jacques for ten minutes": stopped now. Nothing goes on by
  itself when the time is up. That takes a "resume".
- "Stop it!" and "Stop, stop!": all of them, unless a timer rings or Puck is in the middle of something. Then it is about that. "I forgot the lid, stop it!"
  is about the machines, whatever rings, and "The gel is boiling over, stop it!" is about the gel.
- "He's in the rack, stop him!", "Can you get him to stop?": the machine that you have been speaking of. "Jacques is dripping on the Prusa, stop him!" stops
  Jacques. "Tom is leaving with my pipette, stop him!" stops none.
- Who is meant is worked out from the other end (`machines/whom.py`, 2027-01-02): every machine in the sentence counts, and one is left out only if it is to go on ("the
  Prusa is fine", "not the Prusa"), if it only does its work beside one in trouble, or if "him" is another that does something to it. So "Jacques crashed into the Prusa, stop
  it!" stops both, and "He's hitting the Prusa, stop it!", with nobody named but the one that is hit, stops all of them. Looking for the one that is meant had left the wrong
  one running, each time it was wrong. A part counts for the machine that has it: "Jacques is fine but the vat is leaking, stop it!" stops Branzino, and "The Prusa is okay but the bed
  is loose, stop it!" the Prusa.
- "Stop Jacques! My hand is in there.", "Pause the print, my finger is stuck!": everything stops, whichever of them is named. Puck can't see which one the hand is in.
- "Jacques crashed and he won't stop!", "I want him stopped!", "I can't stop him!", "Everything has to be stopped!": stops, without the word for it. "Jacques hit the lid, luckily Tom
  stopped him" is over, and is none.
- "Kill the print", "Cancel the print", "End the run on Jacques", "Kill everything": paused at once, and then Puck asks whether to
  end it for good.
- "Resume", "Let Jacques go on", "Continue the print": asked first. "What's frozen?" says how each of them stands.
- "Pause the print", "Pause the Prusa": no emergency. It is said first, as every act is, and nothing else is frozen. "Resume the
  Prusa" lets it go on. If everything is frozen meanwhile, "Resume" leaves that print paused (somebody may have a hand in there):
  it goes on when you name it.
- One calm "Stop." is for Puck itself, as ever. If a machine is running, Puck says so, and what stops it: a "freeze", or for a
  cycler (which a freeze leaves running) its tab or its own screen, or its name if it runs PuckOS.

While Puck talks it hears nothing. Then it is the button.

**What each machine does** was read in the published source of the versions they run (`machines/halts.py`, 2026-12-25), and
tried on stand-ins that do the same (`tests/fake_machines.py`), not on the machines yet:

| | Freeze | Kill |
| --- | --- | --- |
| OT-2 | it ends the move it is in, and holds before the next | the motors stop in the middle of a move. Then it homes by itself, over the trash first if it holds a tip: keep your hands out |
| Prusa MK4S | it ends the moves it has already planned, lifts and parks. A bed that is being probed is probed to the end first. Heating up to go on after a long pause it takes no other: Puck pauses it as soon as it moves | it stops at once, but not while it is still pausing: Puck says it again until the printer says that it has stopped |
| Elegoo | it ends the lift or the descent it is in | the same, and the print is over |
| what Puck does itself on a machine with a tab | stopped between two steps, and the lamp out | |

What somebody moves by hand from the Opentrons app can't be stopped from outside. Puck says so.

**How it is fast, and how it is sure:**

- All of them are told at the same time. No answer in a third of a second, and a second request goes out beside the first.
- A machine stands still when it says so itself, not when it has taken the request: until then Puck asks and tells it again.
- One that doesn't answer is named after two seconds ("stop it by hand"), and tried on for an hour: when it is back and still at
  the same job, Puck pauses it and says so. After two minutes out of reach a kill is only a freeze: nothing ends by itself, long
  after you asked for it. What somebody has begun there meanwhile is left alone, unless you have pressed Freeze since the kill:
  then it is held. After the hour Puck says that it has stopped trying.
- One that you were sent to like that goes on only by its own name, or its own button: you may be standing there.
- Whatever starts again in the first seconds after it stood is paused again. After that, whoever starts a machine at its own
  screen has the say.
- From a freeze on, Puck starts nothing on those machines and changes nothing there. A print on its way to a printer is stopped.
- Resume lets go on what you could see standing when you asked for it. A machine that couldn't be reached then is still told to
  pause, and Puck says so. With only that one left, "Resume" is about it: Puck stops telling it.
- What nobody knows any more isn't said. When Puck stops answering, the watch goes grey within five seconds, says when it was
  so, and takes no order.
- Nothing goes on by itself. A "go on" that doesn't get through within a few seconds is given up, and isn't delivered later
  either. If nobody can tell whether it got there, Puck says to keep clear. After a restart of Puck a freeze and a kill are
  taken up again (`data/freeze.json`), a resume never.
- As Puck starts, the button comes first: it answers about two seconds after the start, and the speech models, a quarter of a
  minute on the box, are loaded after that (`app._load_voice_until_ready`). A press made while Puck was away is taken then.
- A print that heats up to go on takes no pause: Puck pauses it as soon as it moves, also when you have pressed "Done" by then.
- The watch sends a press over every way to Puck it has, all at once, and it counts once. On a timer's alert it goes out from
  there, before Puck's own screen is up. No answer for two seconds, and the watch buzzes and says "I can't reach Puck! Stop them
  by hand!", while it goes on trying for a minute. With the wrist down it follows on, and buzzes for each machine that you have
  to stop yourself.

It is over when they go on, when the last one that was held has been let go or has ended, or with "Done" (on the dashboard "Leave
them as they are"): then they stay as they are, and Puck may act on them again. "Stand down" is something else: it keeps Puck
from acting on anything, and pauses no machine.

Agents: `GET` and `POST /api/v1/machines/freeze`, and `POST /api/v1/machines/resume`, `/kill` and `/release` with the ticket out
of an answer that is a few seconds old at most.

**The NanoDrop's lamp.** It is a xenon flash lamp, next to impossible to replace, and it wears out by being lit, so Puck
lights it as little as there is any use in: for one burst of two flashes per scan, about 24 milliseconds, with the dark
scan taken beside it and nothing read while it is lit. A whole blank at both paths and a sample costs about 420
milliseconds of lamp, where the instrument's own software flashes for seconds. A Puck stick holds the instrument to
that whatever Puck asks of it, counts every flash, and says so; Puck adds that up in
`data/instruments/<id>/lamp.json`, tells you when you ask how the NanoDrop is, and says out loud -- and on your watch --
if the lamp is ever lit and won't go out. With the arm up it isn't flashed at all when you ask from the tab, and out loud
no more than the first scan's twice, which is how Puck knows then; lifted in the middle, not after that scan. The short
path is measured against the long one with your own samples, and after ten of them only a sample that is too strong for
the long path is flashed at both. Scans that don't agree with one another, as when the drop breaks, give no number. A cloudy sample is read twice over: once as the instrument's own software
would, and once with a fitted scattering curve taken off instead of a flat line, and you are told both.
Starting a run on an OT-2 is never offered. Starting a print is a scope of its own, `start`, given to a printer
only by you (`tools/puck machines scopes prusa read,act,start`), for files you put in its queue
(`tools/puck machines stage FILE.bgcode --called "the P4 case" [--alias NAME]... [--for prusa]`; `staged`, `unstage
NAME`). A part sliced again and staged by the same name takes the older slice's place: the command says so, and so does
Puck, and the old file goes to `prints/started/` with the printed ones. Say "print the P4 case on the Prusa", "start the
print", or "what's waiting to print?". If a name could mean more than one print, Puck asks which. Puck says what it is,
how long it takes and how much filament, all read from the file. It checks the printer is idle with the filament
and nozzle the file was sliced for, says what of that it can't check, and if the file is for another model of printer,
then asks "Is the bed clear? Say yes to start it". Only a yes to that ("yes,
please", "it's clear, start it", "print it") starts it, within 90 seconds and with nothing else said in between, and
only for the same file, by its hash. "Not yet" keeps it waiting; "okay" and "yes, but..." have Puck ask once more, and
so has a yes with something else in it ("yes, start it, and set a timer for 28 minutes": the timer is set first). It
is asked of your own watch or puck only, never a Shortcut. The file goes up in one signed request and starts; Puck
watches until it is under way, then moves it out of the queue so it is never sent twice. While it goes up, a minute or
two, a tap stops it, and so do "stop", "cancel the print" and "stand down": Puck says whether that was in time. "Pause the print" is about that one too then: Puck says how to stop it, and pauses no
other that you didn't name. If you didn't hear the answer to your yes, say it again: Puck says what became of that
print. If the connection breaks on the way, Puck looks at the printer before it says anything, and where that doesn't
settle it, it says it can't tell whether the print started. If Puck itself was restarted
meanwhile, your watch is told so. That print no longer waits, and isn't lost: ask for it by name, and Puck says when it
was sent, that it may have been printed, and asks about the bed again as for any other. The dashboard lists the queue
but never starts anything. "Stand down" stops every act and every start, what is under way included, and the nightly
drafting of skills, until "stand up". Only the names of machines you enrolled are listened for -- and their sound: "Branzino" written "Bronzino" by
the recognizer still finds Branzino (a question is answered, naming the machine first; an act is offered, and waits
for a yes). A word the recognizer knows is taken at its word, so "how's the strain doing?" is never about the Saturn:
the words come from a dictionary (SCOWL's, in `machines/`) and `machines/lab_talk.txt`, where any bench word Puck
mistakes for a machine can be added. The model is told it can't see your machines, so it never says how one is. Unasked,
Puck only looks: at an OT-2's health every six hours (one left alone ten days otherwise loses a folder its health check
needs), and at the printers.

**A protocol on an instrument that runs PuckOS** is started the same way (`machines/runs.py`): "run colony PCR on the
cycler", "start the cycler with touchdown, called plate 3". Puck says it back with how long it takes, and asks what the
instrument wants asked: "Is the plate in, and the lid closed? Say yes to start it." That takes the start scope, your own
watch, and a clear yes within 90 seconds; and it is only started while it is still the protocol that was described: one
that somebody changes at the instrument meanwhile isn't. "What protocols are on the cycler?" lists them. Stopping a run,
skipping a step, and going on after a power cut are asked about first too, since none of them can be taken back. A run
that somebody stopped at its screen is never said to have finished.

**Printer alerts.** (A cycler's runs are watched and told in the same way.) Puck looks at your printers every 20 s while
something prints, every minute otherwise. A print that stops for you (the printer needs you at its screen, has an error,
was paused or stopped, can't be reached) or finishes is said on your watch: at once in a conversation open there, and at
the watch's next background check otherwise -- it buzzes, comes up, and Puck says it. An answer it comes into is cut
short, but not something you are telling Puck to do: a note, a timer or the like is heard to its end, done and answered
first, which takes some three seconds. After five the alert is said all the same (you are still talking, say), and what
became of your words comes right behind it: "I heard you before the alert. Noted."

A pause Puck made is no news, nor is one stop twice, however often the printer asks while you see to it. You are told
again until you have it, for as long as it is so (that a print finished: for an hour), and after a restart of Puck too:
you have it when your watch says that it reached it, or when Puck said it to the end with the watch there to hear it, or
you tapped it quiet. What a restart mustn't lose, what the printers did at the last look, a pause you had just asked for
and who has had which alert, is in `data/printer-alerts.json`. The dashboard's settings switch the alerts on and off; the
watch learns of that when it next asks, within half an hour or so.

* **Enrolling an instrument**, on the machine Puck runs on: `tools/puck machines add ID --kind KIND --called NAME
  --address IP [--alias NAME]... [--act]`. A Prusa's credentials come from a netrc file (`--netrc FILE`, or `-` for stdin:
  `machine ADDRESS login maker password PRUSALINK_PASSWORD`); reShape's key from a prompt that doesn't show it, or `--token-stdin`. An
  Elegoo is asked what it is. A secret is never an argument, never said, logged or shown: it is kept in
  `data/machine-keys.json`, readable by Puck's user only. If you edit `data/machines.json` by hand and slip, these
  commands say in which line, and write nothing over it.
* **An instrument that is on no network** goes into a Puck stick (`stick/README.md`): a small board that joins the Wi-Fi,
  connects to Puck, and passes on what Puck and the instrument say to each other, over its USB or its Ethernet cable. Its
  machine's address is `stick:NAME`. A laptop can stand in for one (`python -m puck_server.machines.softstick`). There can
  be any number of them, of more than one type of board: together they are the Puck net ("how's the Puck net?"). A new
  program is handed to Puck once, over the Wi-Fi, with `tools/puck-stick update --all`: Puck gives each stick the one for
  its board by itself (`machines/sticknet.py`), one after another, when nobody needs its machine, and one that is off when
  it is back. `tools/puck-stick new` makes a stick of a new board; `net`, `back`, `allow` and `ethernet` are for one by name.
* **A kind of instrument Puck doesn't know yet:** `PUCKIFY.md`, at the top of the repository, goes from one on the bench
  to one that Puck drives. It is one Python file, which gives it its voice commands, its tab and its API.
* **Enrolling a computer**, from a computer that can reach it: `tools/puck-enroll-computer NAME USER@HOST --here` (or
  `--via HOST`). It copies the agent (`machines/agent.py`) to `~/.local/share/puck-agent/puck-agent` there and adds one
  line to `~/.ssh/authorized_keys`: `restrict,command="python3 -I ...puck-agent --name NAME --scopes read"` with Puck's
  own key (`data/machine-ssh/id_ed25519`, made on the box). That line can run the agent and nothing else: no shell,
  no forwarding. The agent answers its named actions only, and writes every call to
  `~/.local/share/puck-agent/calls.log` (a refused one only as its length). The script checks from the box that the
  computer refuses a shell. To shut Puck out: delete that line.
* `tools/puck machines list [--check]`, `try ID`, `scopes ID read|read,act|read,act,start`, `remove ID`,
  `stage FILE --called NAME`, `staged`, `unstage NAME`.

## The weather

"What's the weather like?", "is it going to rain tomorrow?", "what's the forecast for the week?",
"when is sunset?", "what's the weather in Paris on Sunday?" — answered from a forecast service
(`weather.py`), never from a web search. It used to be a search, and a search engine finds pages
*about* the weather: asked five times on 2026-12-13, three answers were "I couldn't find..." or a
page about something else.

Open-Meteo answers with numbers, without a key or an account, and asks to be named, so Puck names
it. What goes out is a latitude and longitude **rounded to a tenth of a degree** — about 11 km, the
town and never the house — or the name of a town they asked about. Nothing that was said, nothing
about who is asking. `PUCK_LOOKUPS=off` turns it off with every other lookup.

Degrees and wind are in the units of the country the puck is in, for a town they named as well.
"Tonight" goes on to seven in the morning; asked in the small hours, it is what is left of this night.
A yes or a no is to what was asked: rain, snow, or whether it stays dry. Today's rain that has already
fallen is not counted as a forecast, which is how "rain likely today" once ended up in the same
breath as "dry for the rest of today". Their own instruments are not the sky: "what's the
temperature of the water bath", "is the incubator humid" and "how cold is the fridge" stay lab talk,
and so does "what's the temperature for EcoRI": a town's is asked for with "in" or "near", or a day.

## When the words don't fit a command

`commands.py` is strict on purpose — a timer must never be set by a guess — and the cost of that
strictness was everything worded a little differently falling through to the language model, which
then answered for Puck and got it wrong: "I don't have a Wi-Fi signal meter" (it does), "I can't
control the flashlight" (it can), the wrong time, once eight hours out.

So anything that parses as nothing now gets a second look (`meant.py`), two ways, because the misses
had two causes:

* **reworded** — "Are there any subsystems that are not working?" is a health question in words no
  pattern has: found by meaning, with the same small model the memory uses (~0.1 s, on this
  machine's processor);
* **misheard** — "Tim the screen", "increase might gain", "Cane voice guitars": the right words with
  the sounds knocked about, found by how they sound, since an embedding of a mishearing means
  nothing. Word by word: what differs has to sound alike where it stands, or "What do you know about
  CRISPR?" would be "what do you know about my work" misheard, as it was until 2026-12-22.

What it is allowed to do is deliberately narrow:

* a **reading** (the time, the battery, the Wi-Fi, what it runs on, how loud the room is) is simply
  given: being wrong there costs one wrong answer, heard immediately. What Puck remembers about you
  is only told when the question is about you;
* anything that **changes something** (the flashlight, the screen, the voice, the volume) is
  *offered*: "Did you mean: flashlight off? Say yes, and I will." Acting on a guess is what a
  mishearing must never buy. Each way of asking carries the words Puck offers back, so "light off"
  is never offered as "flashlight on", and every phrase it offers really parses — Puck never offers
  words that would fail if you said them. The offer goes the way your sentence goes, and to your
  number: "you're too quiet" gets "louder", "I'm done with blackout mode" the normal colours. Where
  that isn't clear, or nothing is to change ("don't dim the screen"), nothing is offered. What
  counts as a yes is read in one place, for everything Puck offers (`commands.answer_to_offer`):
  "yes, please", "yup", "sure, go ahead", or the thing itself ("yes, dim it"). What only begins like
  one ("yes, but...") never is: Puck does what else is asked for in it, if that takes a moment, and asks
  once more. "Okay" is one, except where a machine, a skill, a fix or your memory would change: there
  Puck asks once more too. The model gets none of these answers;
* **timers, notes, protocols, "forget", searches, papers: never.** They stay exactly as strict as
  they are, whatever this module thinks.

Measured against every sentence Puck has really heard (`bench/20261216-meant`): of the 39 that
should have been commands it finds 36, with no wrong kind, and no false alarm among the 427 that the
model should go on answering. Without the model files the sound half still works. (Of the labelled
ones it finds as many since it goes word by word, 2026-12-22.)

## Several things in one breath

"Set a timer for 45 minutes and note that the gel started" does both, in the order said, and so does a third thing
behind those (`commands.in_one_breath`; until 2026-12-22 the second was dropped without a word). What can't be done
along with the rest -- a question for the model, a search, a protocol -- is said: "I left the rest: ask me that again."
Puck looks for that twice. First where it knows the word a request begins with, and at the end once more, in all that nothing
has taken up (`left_over.py`, 2027-01-02): a question is one, and so is what nobody says but to somebody who is to do it
for them ("call Tom", "add ethanol to my shopping list", "translate this"). What is done at a bench ("spin it down", "send
the samples to sequencing") is theirs, and is passed over. So "I have to call Tom, set a timer for five minutes" sets the timer, and no more.
It is rules, with no model, so it knows only what somebody has thought of: of 150 sentences with two requests, written by another AI model that hadn't
seen them, 24 still lost one without a word. All but three of those are mended (in the three, the second request stays in the note that was asked for),
and the 150 are tests now (`tests/asks-two-things.txt`; 150 with only one request: `asks-one-thing.txt`). What a reviewer found with 37,700 more is in
`tests/test_looked_over.py`.
The recognizer drops commas, so without a mark or an "and" a second order is heard too, where it can be nothing else
("... for five minutes note that the gel started", "... add tips to my list"), though never inside a note.
Two questions Puck answers itself are both answered ("Who are you and what can you do?"), and one asked twice in other
words once. "Look up what agarose melts at and write it down" is looked up, and then Puck says how to have it noted.
An order after a word of thanks or a remark counts too ("Great, set a timer for ten minutes", "It's dark in here, turn
on the flashlight"), and so does one with its reason behind it ("Cancel the gel timer, it's done") -- unless what
follows changes it ("..., I mean the PCR one", "... if it's done"): that is left to the model. What is only told or read
out doesn't: "Note that I loaded the gel and set a timer for 45 minutes" is one note ("I haven't set a timer for it."),
and "The protocol says: set a timer for 5 minutes" sets none. Nor does what waits for something ("After the gel is done,
cancel the timer") or is said to somebody by name ("Hey Dave, the gel is done, ...") -- unless Puck is called before the
order.

What is said twice is done once ("Add tips to my list. Can you add tips to my list?", "It's too loud, turn the volume
down"); only "Louder, louder" is two steps. What is taken back in the same breath isn't done, and nothing is said of it:
"Cross off tips. No, cross off gloves" crosses off the gloves, "Set a timer for five minutes. Never mind, I'll do it"
sets none. "Wait", "sorry" or "actually" before something else only mean that this occurred to them, and both are done.

Words people also say to each other are Puck's only without talk behind them: "Next, put the tubes on ice" moves no open
protocol, and "Never mind, take the other one" leaves the timer just set alone. What is no more than a remark or a
reason does no harm: "The tubes are spinning, next step", "Go back, I missed that", "Cancel that, I changed my mind".

To a ringing timer, "Stop. Set a timer for ten minutes" and "Okay, ten more minutes" turn it off and set the new one;
"Snooze" turns it off and asks for how long. A "please", "for me" or "right now" behind any of this, and an "okay, so" in
front of it, change nothing.

A timer that was just set is put right by "No, fifteen", "Fifteen, not fifty", "Sorry, sixteen minutes" or "No, set a
timer for ...", and taken back by "Actually, don't" (`parse_followup`; a bare number is in the unit they used before). In
the same breath, "... for five minutes. Actually make it ten" sets one of ten; with only a "no" or a "sorry" between the
two, Puck asks which. A timer rings once: asked for "a repeating timer" or "every ten minutes", Puck says so and offers
the first. To "For how long?" and "What should I add?", "Just a second" or "Let me think" is no answer: "Take your time",
and the question stays open.

## Whose voice it is

"Learn my voice", "only answer me", "answer anyone", "do you know my voice?" (`voiceprint.py`). They
asked on 2026-12-14 whether Puck could be trained to answer only them; it can, within limits that
were measured rather than assumed, and **the limits are the whole story**:

* On this bench's audio — a small microphone, across a room, through noise suppression — a
  voiceprint is a weak signal. Two of the user's own recordings from the same minute are only about
  0.5 alike. Four models were measured (CAM++ twice, TitaNet, ERes2Net) and all four agreed.
* So only **long, clear** speech is judged at all: four seconds and above -42 dBFS. Everything
  shorter or quieter gets no opinion, and Puck answers it as it always did — which is most of what
  anyone says to it.
* **What a different person scores was never measured until 2026-12-19,** because Puck had never
  recorded one. The bar, 0.30, comes from one side of the question only: it sits where the user
  themselves almost never falls (of 95 of their own long recordings, 92 were recognised), which makes
  refusing them rare and says nothing about how often a stranger would get through. An earlier round
  of this work took the loudest recordings for a synthesised test voice and measured a beautiful
  floor against them; they were the user talking close to the microphone. The first other voice (a
  second person talking over a command on the watch) scored 0.19 and 0.24; the user's own watch
  recordings since the print was learned, 0.41 to 0.62. One person, three seconds: a start.

Because of that, answering only them is **off until it is switched on**, Puck says plainly what it
cannot promise when you switch it on, and switched off it still judges long answers in the
background and writes what it found in the log. That is how the missing half of the measurement gets
collected: if a voice Puck doesn't know never appears there, the gate was never needed.

Never gated, whatever the setting: "stop", a ringing timer, and anything about a timer. At a bench
the person who needs the alarm stopped may be whoever is standing nearest.

**Testing it against someone else** — "test my voiceprint with a friend", "see if you can tell us
apart". Puck reads out six sentences and shows each on its screen; the other person says each back in
one go. Their recordings go to `data/voices/others/` (0700) and never into `data/audio` (which the user's
voice is learned from), nothing they say is answered or written to the log (whose "heard" lines become the
day's record and the memory's facts), and "done" stops early ("stop" too, unless a timer is ringing: then
that is what it stops). Something said that is not the sentence is not kept: once, the sentence is read
again; twice running, the check ends. A tap while a sentence is read cuts it short and the check goes on;
a fresh tap to talk ends it. At the end Puck says
what it found, in its own scale of 100: their closest sentence, the user's own lowest among
recordings the print was not built from, and the line. Each check is a line in
`data/voices/others/checks.jsonl`. Recordings in the user's archive known to have someone else in
them are listed in `data/voices/others/not_them.txt` (`day/file.wav`) and are never learned from.

**Getting better with use** (`systemd/puck-voice.timer`, 04:15). Each night the print is built again
from the newest recordings of the user (up to 300) — but only from ones the current print is already
sure of (0.40, and 0.10 above the closest a recorded other voice has come), and none that sounds more
like a checked voice than like them. The newest 20 long ones are held back, and the new print is kept
only if, on those and on every sentence a check has recorded, it lets in no more other voices,
misses no more of the user, and leaves at least as wide a gap between them, all measured against the
old print at the line it is using. Otherwise the old one stays. Each print draws its own line: halfway
between the user's low scores and the closest other voice once one has been measured, never under 0.30
nor over 0.60 -- and a line in use is never moved so that more of a checked voice gets in: when a voice
can't be told from theirs, the line stays where it was. The recordings held back are not new the night
after, and "it has got better" counts only a print that did strictly better. If the print is changed
while the night's run works ("learn my voice" at 04:15), the run leaves it as it is. So each night of talking to it adds
recordings of the user, and each voice check adds to what it has to turn away; with no check done,
only the first half holds. The server reads a new print by itself. Every night is a line in
`data/voiceprint_history.jsonl`, kept or not, and why.

    .venv/bin/python -m puck_server.voiceprint --try     # measure both prints; change nothing
    cp systemd/puck-voice.* ~/.config/systemd/user/ && systemctl --user daemon-reload
    systemctl --user enable --now puck-voice.timer

The test puck's synthesised voice is never learned from: since 2026-12-19 the archive's index says
which body heard each recording (`device`: watch, puck, sim), last on the line.

The voice is learned from recordings Puck already has (`data/audio`, the long clear ones, newest
first) — nothing new is recorded for it — and kept in `data/voiceprint.json`, readable by this user
only. The model is `models/speaker/wespeaker_en_voxceleb_CAM++.onnx` (29 MB, not in the repo); with
no model file nothing here has an opinion and Puck behaves exactly as before.

## Voices

"Change your voice to TARS", "use Michael's voice", "what voices do you have?", "what voice is
this?", "go back to your normal voice". Speed: "talk faster" / "speak a bit slower", "double your
speed", "half speed", "talk 50 percent faster", "set your speaking speed to 150 percent", "normal
speed". Percentages are of the voice's own pace, so each voice keeps its own speed (half to
double Kokoro's). The choice and the speeds last across restarts (`data/voices.json`), and a new
voice answers in itself. The model knows how it's
done and tells people to say it; it never claims to have changed its voice.

Every voice is Kokoro, on this machine: one of its 28 English voices, or a recipe over them
(`voices.py`), i.e. a blend of up to four (their style vectors, weighted), a pace, and a tone (a
highpass and peaking EQ bands). Kokoro gives the same pitch every time, so a
recipe is measured once when chosen, never per sentence: a voice costs no time while Puck talks.

A recipe can also move the voice itself (1.16):

- **pitch**, in semitones (-12 to 12), with the formants left where they are: a deeper voice, not a
  recording slowed down;
- **inflection**, how far the melody moves around the middle of each phrase: 0 is one note, 1 the
  voice's own, 2 twice as lively (0 to 2.5);
- **formant**, in semitones (-4 to 4): a bigger or a smaller speaker, with the pitch left where it is.

Pitch and inflection are the model's own doing. Kokoro predicts a pitch curve for a phrase and then
renders it, and `pitchgraph.py` gives its graph two more inputs between the two: an edit of the model
file's bytes as it loads (a third of a second; nothing on disk changes, no extra package), after which
voiced frames are `f0 * exp((ln f0 - mean) * (inflection - 1)) * pitch`. With both at rest the sound is
the same to the last bit, so a voice without them is the voice it always was. Measured through Puck's
own synthesis on four voices (2026-12-20): asked for -12 to +12 semitones, the pitch moved by -12.0 to
+12.0, the length didn't change, and Parakeet heard the words as well as before at every one of 96
settings. On the Tiiny box the NPU's voice does the same sums on the curve it passes between its two
halves (`box/kokoro/kokoro_f0.py`). The graphics card's voice doesn't take the two inputs yet: there a
voice that has them is spoken by the processor.

Kokoro's two model files are not quite the same voice, whatever the recipe: the int8 one sits 0.2 to
1 semitone lower than the full one (0.6 on average over eight voices and three sentences, at the same
pace; 2026-12-20). The graphics card's voice is the full model, and the Tiiny box's NPU voice takes its
melody from the full model; each falls back to the processor's model (the int8 one, where that is the
one installed) for a phrase it can't do, which is then that much lower.

The formant shift is the whole sound played faster or slower (`speech.resample`), made up for in the
pace and the pitch asked of the model, so that only the formants move. The pitch comes back exactly;
the pace within a few percent, because Kokoro's speed moves in steps (asked to go 1.3 times as fast it
goes 1.22 times, asked for 1.4, 1.43).

It speaks from the graphics card, beside Cohere, in a process of its own (`voice_card.py`, `kokoro_worker.py`,
0.6 to 1.3 GB of its memory): a phrase is ready in 0.13 s instead of 0.53 (median of the same phrases, 2026-12-17). While that loads,
or when it fails or hangs, the processor's own Kokoro says the same thing in the same voice.
Every voice is brought to the default voice's loudness (capped at 12 dB either way), so changing
voice never makes Puck louder or quieter.

**TARS and CASE are styles, not copies.** They are blends picked to land on a target pitch and pace
for each, with no film audio anywhere in them. Measured through Puck's own
synthesis: TARS is 75% `am_onyx` + 25% `bm_george`, at 99.6 Hz and 2.36 words a second against
100 and 2.33, and very level (pitch spread 15 Hz). CASE is 80% `am_michael` + 20% `am_onyx`, at
111 Hz and 2.38 words a second against 114 and 2.36, with an EQ of its own. A voice-design model on
the box (Qwen3-TTS VoiceDesign) was no use for a live voice: the box runs it at
about 1x real time and one request at a time, so Puck's answers would queue behind the brain.

**By ear, with dials: the voice tuner** (`voice-tuner/`, its own README). A web page that runs the
same model in the browser, with no Puck and no install: every voice to start from, a blend, dials for
pitch, inflection, formant and speed, a tone curve, and the measured pitch and pace after each try. It
saves the voice as a small JSON file, and this gives it to Puck. It is on the web at
https://atinygreencell.github.io/Puck/ and in this repository:

```
puck-voice apply my-voice.json                      # keeps it and switches to it (--keep: only keeps it)
```

The file also says, in plain words, how to apply it, so it can be handed to whichever model looks
after your Puck. The page and the server are held to the same sums by `tests/test_voice_tuner.py`
(which needs Node): the model edit byte for byte, the tone, the formant shift, the loudness.

Designing one from the command line (`tools/puck-voice`: on this machine, or over ssh on the one
`~/.config/puck/box` names, as `tools/puck` reads it, or on `$PUCK_SERVER`):

```
puck-voice                                          # the voices; * marks the one in use
puck-voice try tars "Everybody good?"               # hear it here; Puck doesn't change
puck-voice try --mix am_onyx:0.7,am_michael:0.3 --speed 0.8 --eq 2600:3:1.2 "A test line."
puck-voice try --mix am_onyx:1 --pitch -3 --inflection 0.6 --formant -1 "A test line."
puck-voice measure --mix am_onyx:0.7,am_michael:0.3 --target 100:2.33   # pitch, pace, and the speed to use
puck-voice save gravel --mix am_onyx:0.7,am_michael:0.3 --speed 0.8 --about "low and rough"
puck-voice use gravel                               # or say "change your voice to gravel"
```

`measure` is optional: it needs a pitch-and-pace analyser that is not part of this repository
(`PUCK_VOICELAB`, a folder with a `voicelab.py`; the top of `tools/puck-voice` says what it must
provide). To match a voice to a recording you have the right to use (your own, someone who agreed),
measure the recording with the same analyser, then blend and pace toward its numbers.

## Personality: humor and honesty

Two settings, 0 to 100 percent, after TARS's in *Interstellar*: "set humor to 75 percent", "honesty 90", "be funnier",
"be a lot more serious", "no more jokes", "be more blunt", "be more tactful", "what are your
settings?" (or `puck-voice personality --humor 75 --honesty 90`). Kept in `data/personality.json`,
and in force from the very next reply, everywhere Puck talks (`personality.py`):

* the model's instructions, for ordinary answers and for answers from a search or their notes, in
  both brains;
* the greeting: plain at humor 10 and under ("Listening."), dry from 70 ("Puck here. Fully
  operational.");
* after a command is done and confirmed, now and then one dry line, from humor 60: a quarter of the
  time at 75, half at 100. Never after a failure, and never for stopping a timer, calibrating the mic
  or dictating.

Humor 75 is dry, deadpan wit about one answer in three, flat, never explained. Wit goes after the
facts, never inside numbers, names or safety. **Honesty is candour, not truth.** At 100 there is no diplomatic filter: every relevant fact, bad news first, nothing
softened. Lower settings word things more gently. At every setting what Puck says is true and
exact, safety is said plainly, and the guards are unchanged. The defaults (humor 40, honesty 80)
are Puck exactly as it was before the settings existed.

## Sound: volume and microphone

By voice, and kept on the puck: "louder", "volume 50", "volume up a little"; "turn your mic down", "set
the mic gain to 30" (24 to 37.5 dB). Numbers up to 10 are out of ten: "volume seven" is 70 percent, "volume ten" as
loud as it goes ("volume ten percent" is the quietest), and "volume up two" is two of those ten steps louder than it is.

"Calibrate your mic" sets the gain for the room: five quiet seconds, then a sentence from where you
usually stand (`miccheck.py`). Speech should peak around -10 dBFS: loud enough to recognize, with room
before it clips. Gain moves the voice and the noise together, so it can't make a voice stand out from a
flow hood. The check measures that too, and says so when the noise is the problem.

**How loud *you* are** is another question from how loud Puck is set, and is measured from the sentence
that asks it: "how loud is my voice?", "am I too loud?", "how loud am I talking?". The level while speaking
(`miccheck.speech_levels`, pauses left out) and how far that is above the room, with the microphone check's
own three verdicts (`miccheck.above_the_room`): on the bench puck in dBFS, on the watch in the decibels people
know, roughly. The room is the silence that ended the question and nothing else: the one stretch of the
recording known to have nobody talking in it. The session's running figure for the room is their own voice
when little but speech has been heard yet, and a question ended by a tap has no silence after it, so then the
level is given and the room is left out. It was answered "My volume is at 73 percent" three times in one day, the last after "No, how
loud is *my* voice?": nothing parsed the sentence, and to the second look (`meant.py`) "my voice" and "your
volume" are the same sentence, so between those two kinds the words decide and the likeness does not. On the
watch "calibrate my mic" has nothing to set (its gain is fixed), and "how well do you hear me?" has no wake
word to check, so both come to this measurement or point to it.

A ringing timer raises the volume to at least 85 percent and puts it back afterwards. It also opens a
conversation by itself, so a plain "stop" works between the beeps, without the wake word.

### Whispering

"Whisper mode", and Puck whispers until you say "normal voice". It also listens more closely, so you can whisper to it.
On the watch you can whisper "whisper mode" as well, or anything else: whispered to, Puck whispers its answer, and
speaks normally again when you do ("don't whisper back" switches that off, "whisper back when I whisper" on). "Whisper
louder", or just "louder", makes it a louder whisper, in steps of 5 dB. "Are you whispering?" tells which of these it
is. If it doesn't notice that you have finished, tap: in whisper mode a tap hands over everything since the last
sentence, noticed or not (not in a lab entry, where nothing may be written down that nobody said).

It stays on until you end it, through restarts too, and is kept for each device (`data/whisper.json`: whether it is on,
how loud, when it was last used). After four hours without a question Puck says that it is still whispering.

Ending it takes no particular words. "Normal voice mode", "stop whispering", "talk like a normal person" and "we're out of
the library, you can talk again" all do, also behind something else ("log that the gel ran too long, and go back to your
normal voice"). Anything less plain ("enough with the secret agent act") goes to the model, and with "Reason when you
talk, too" on, Puck asks back: "Did you mean: stop whispering? Say yes, and I will." A yes ends it, and so does asking a
second time in words about its voice. "How do I get your voice back?" gets the words, and so does the first "louder" in a
conversation. Typed, on the dashboard's Chat page or by a Shortcut, "normal voice" ends it on every device that whispers.
With a condition ("once I'm home, normal voice") nothing ends, as Puck can't tell when that is.

There is no second voice behind it. `whisper.py` takes the tone out of whatever voice Puck has and leaves the shape of
the mouth, 24 ms at a time, so what is voiced ahead stays of use and a voice of your own whispers too. On the watch it is
about 14 dB below the voice. Timers there only buzz anyway; the bench puck's alarm is as loud as ever.

A whisper is hard to hear for a detector made for voices: it notices half of them, and has all of one in twenty. With a
second, closer ear beside it Puck notices nine in ten and has all of more than eight in ten, measured with real people's
whispers in rooms the watch has listened in. What it hears is understood about as well as the clean recordings (4.7% of the
words wrong), and "normal voice" too when it comes out as "normal vice". With whisper mode off the closer ear only takes
what was plainly whispered (no tone in it, a lot of hiss, and a quiet room), so there it has all of nearly eight in ten, and
a normal voice is heard as it was without it, also beside a flow hood or from across the room. Where others are talking it
can't tell when you have finished whispering: tap. A whisper is no voice to be known by: "only answer me" lets it pass, and
nothing is learned from it. What you record for the wake word's training is taken by the usual ear, in whisper mode too.

## Done, and not said

The flashlight (on, red, off) and blackout mode (on, off) are carried out without a word when they work:
asked for a light, nobody needs to be told there is one, and a light is asked for where it is dark and
often where it is quiet. `session.Quietly` is a sentence that is never given a voice wherever it ends up
(`Prepared` passes over it): it is written in the log ("done without a word: ..."), kept in the conversation
so the model knows the light is on, marked `quiet` there so that "repeat that" passes over it, and never
followed by a joke. Nor does it move a protocol's place: the step is still the last thing they heard, so
"again" and "go on" still mean the protocol. A light that did *not* come on is said, because then there is
nothing to see. Blackout mode is the watch's own too since app 1.6.10 (`watch/README.md`).

What a message in the conversation is marked as (`own`, `dictated`, `quiet`, `untold`) is written to disk with it
(`app.KEPT_MARKS`). Only `own` used to be, so a restart of the server took the mark off a dictated lab entry
and its words could word a web search again.

## Searching: online, or here

Puck says where it is searching before it does, and on the watch the cloud turns into a globe (online) or
an open book (here) until the answer is told:

| You say | Puck says | Where |
|---|---|---|
| "search online for...", "look up...", or a question that needs it | "Searching online." | the web |
| "search my notes for...", "what do my notes say about..." | "Checking your notes." | the lab notebook, `lab.md`, the files in the box's vault |
| "search our conversations for...", "check your memory for..." | "Checking our conversations." | the record of past days, today's talk, `memory.md` |
| "search internally for..." ("locally", "offline") | "Checking your notes and our conversations." | all of those |

**When the model won't answer.** The box's model declines some subjects outright -- Qwen4 refuses on what
the Chinese state treats as sensitive, and did so with the BBC's, AP's and PBS's pages on Tiananmen Square
in front of it, saying "I am unable to provide information about that topic" and then that it was only a
lab assistant. Both read as "there is nothing to find", and the second is a pretext: the same model answers
about relativity, pizza and Sumerian bread. Puck now says which it is -- "My model won't discuss that. I did
find pages on it, from bbc.com, apnews.com and pbs.org" -- so the sites are there to read even though Puck
won't say what is on them. A refusal that goes on to answer anyway ("I can't point you to a pizza spot, but
there are two near...") is not one, and Puck's own limits ("I can't set timers") are not refusals either.

With nothing found here, Puck says so and offers the web; it never goes there by itself. "Search online" then
searches for what you asked, without any word it has only from your notes or an earlier conversation
(`Conversation.keep_notes_home`). "Search internally" works the same way after an answer from the web. Past
conversations (`own.talk_pages`) leave out commands, and what was said on a day before "clear your memory".
What Puck itself said back then is shown to the model as its own old answer, which may have been wrong.

### The bug list, gone through every night

"Report a bug: the timer read out the wrong name." puts it on Puck's bug list (`bugs.md` in your notebook, beside your
notes and not among them). Right after something went wrong, "that was a bug" is enough: Puck puts down when that was and
which exchange, and asks what it should have done. The answer may be the order itself ("Turn off the flashlight."): it is
carried out, and kept as what Puck should have understood. "What's on the bug list?" reads it with what became of each;
"take the first bug off the list" and "the timer bug is fixed" end one. The dashboard has the list under Puck's own, and an
exchange you flag there goes on it too. No report holds a copy of what was said when it happened, only which exchange that
was: deleting that exchange deletes it here as well.

At 04:42, before anything else, the night looks at each new report (`fixes/_reported.py`): what was heard, what Puck made
of it, what you say about it. What Puck should have understood is known from the order you gave as the answer, or from the
same thing said again right after, if that worked; else the box's model may pick one of the sentences Puck understands, and
is then asked again, blind, whether you wanted just that. That makes a fix like any other, for your yes on the watch. A
sentence that no pattern can be widened for (a machine's, the weather's) goes with the sentence it means into a list,
`commands._SAME_AS`, which is looked through last: so it takes nothing that was understood before, nor anything
that went to the language model in the last two weeks. Only the very words that were taken for the wrong thing come first.
Never taught this way: what deletes, starts a print, lets code in, or writes your words down.

Most bugs aren't about words: an answer took too long or was wrong, a word was misheard, the screen went dark. **No code
that a model wrote is run for those.** The night writes under the bug what it could measure, and Puck tells you in the
morning, once, that it can't fix that one itself. `tools/puck bugs` prints each for whoever works on Puck's code, with what
was heard, understood and said, how long it took, and what came before; `tools/puck bugs fixed 2 in version 1.35` ticks the
second one off, and Puck tells you so.

### Practice, on a night with nothing to fix

With no report and nothing from the review, Puck practises (`fixes/_practice.py`). It takes something it understands, what
you ask for most first, and has the box's model put it in a dozen other ways. Those it doesn't understand at once are shown to
the model again, blind, among everything Puck can be asked for and with a few sentences mixed in whose answer is known: only
what plainly means that one thing counts. Three or more make one fix, at most two a night, and none while three fixes wait
for you. The sentences are Puck's own and the model's, never yours: a fix ends up in Puck's code, which is public. A question
Puck understands takes it about a second; one it has to hand to the model takes several.

### Online

Puck searches the web in these cases:

- **They ask for it:** "look up the CAS number for IPTG", "google...", "search the web for...",
  "...? Look it up." `commands.parse_lookup` recognizes these, so they always search. If our own
  calculators or molar mass table have the answer, that's given instead, right away.
- **The question needs it:** weather, news, prices, dates of events, catalog numbers and the like. The
  model decides: the system prompt has it reply `SEARCH: <words>` instead of answering, and that line
  is never spoken. (Tool calling would add about a second to every reply.)
- **They ask how or why something works.** The model is at its weakest explaining a mechanism, and it
  does not sound any less sure: asked how a common reagent works it described a mechanism nobody else
  does, and in another answer it swapped two reagents' roles mid-sentence. Ten of eleven such questions
  in a week were answered out of its memory. Now they are looked up (`commands.asks_mechanism`), as a
  strength already was: the reagent came back with what it does and the institute that says so, and
  another answer came back with a 1993 paper and a figure. Chat is not looked up, and nor is anything of
  theirs, or about a person, themselves or Puck ("Why do my eyes itch?", "Why did you say that?"): nobody
  asked for a search there. For the same reason their sentence itself is never searched for here; if the box
  gives no search words, the question is answered like any other. A premise the pages don't bear out is said to
  be unsupported rather than explained away.
- **It would otherwise say how strong to make something.** A strength the box half-remembers is worse
  than three seconds of waiting: measured on 24 bench questions (2026-12-10), it gave 500 µg/mL
  rifampicin for *Agrobacterium* where 10–50 is right, 5 µg/mL ethidium bromide where 0.5 is, and
  500 µM acetosyringone where 100–200 is — each stated plainly, with no hedge. Every temperature,
  time and percentage it gave was right, so those it still answers from memory. The prompt asks it
  to search for a strength it isn't sure of, and `UNSOURCED_UNITS` enforces it: if an answer carries
  a mass-per-volume or a molarity that is in nothing Puck was shown, in whatever words ("50 milligrams for
  every liter", "add 25 to 500 mL", "one and a half millimolar"), that sentence is never spoken —
  the search runs instead and the answer comes with its source. The same for an amount made with such a
  strength ("25 milligrams of kanamycin" for 500 mL): it has to follow from the volume by a strength in
  view, or be made of your own numbers and nothing else ("1.37 - 1.02 grams"). If the search finds nothing, the
  number comes back labelled ("I couldn't check this, so don't trust it: ..."), and it is kept out of
  the conversation so it can never become evidence for itself later.

`lookup.py` sends the search words to [Exa](https://exa.ai), or to [Parallel](https://parallel.ai) if
Exa fails. Both allow light use without an account or key. They send back passages from pages; the
model reads the best ~600 characters of the first three and answers in a sentence or two. Puck never
opens a web page itself.

- **What leaves the LAN:** the search words, e.g. `IPTG CAS number`. No audio, no notes, no other part
  of the conversation. Every search is in the log (`searched Exa for '...'`). Both companies can keep
  what they're sent, so don't put unpublished names in a "look up". Anything of theirs — "look up my
  notes", "search my notebook", "what's in my freezer" — is searched for here, however it's worded,
  and a question about their own material is never turned into a query. For a bare "look it up" the box
  writes the words from the last few exchanges, so those can include something said earlier.
- **Numbers:** a number with a lab unit is only spoken if it's in what the model was shown — the pages,
  the conversation, or what the scientist said earlier (their own words only). The words the model chose for
  its search are no source. That holds for the turns
  after a lookup too, while the pages are still in view. A table's column only licenses its own unit, so
  a stock strength read as a working one (1000x) is caught. Web numbers never reach the calculators:
  those only take what was said out loud. Temperatures, times ("for 30 seconds", "a 2-minute extension"), speeds and
  enzyme units (`setpoints.py`) are held to the page or the note an answer is from, where it sets something of that
  kind itself; from the model's memory they may be said. A note writes a temperature bare ("in the -80", "an hour
  at 37"), and those count as its own, so saying one back with its degrees is not a number it doesn't have.
- **No made-up lookups.** After a few real ones the model began to say "according to..." and "I couldn't
  find anything" without any search. So the conversation it sees includes each search it asked for, and a
  sentence that claims a search or cites someone who isn't on a page is never spoken: a real search
  runs instead. Where none can (look-ups are off, or its pages are in front of the model already), it is left
  out, and an "according to" somebody who isn't on the page or its address is left away whole -- the name with
  whatever the citation names beside it ("et al.", a year, "Table 2", "its product page for silica") -- but not
  what it says. A study by people who are on none of the pages takes its sentence with it, citation and claim.
- **Pages are treated as quotes, not instructions.** A page can't start another search — not in its own
  turn, and not in the turns after it while it's still in view (then Puck offers to search instead) —
  and Puck's commands only ever come from what it hears. Page text is read line by line with a size
  cap, because this runs on the same loop as the mic, the voice and the timers.
- **What leaves the house** goes through one place (`TiinyBrain._for_the_web`): words the model has only from
  `lab.md`, your notes (a follow-up to an answer out of them included), the memory, the wearer's readings or the
  town are taken out of what it wants to search for, in whatever spelling (`brain.without_theirs`). What you said
  yourself may go, and the town when the question is about here.
- **If it stops working:** the free tiers have unpublished limits and may change. `couldn't search` in
  the log says why; with both down, Puck says it can't get online.

## What it knows about this bench

`notebook/lab.md`, beside the lab notebook and the to-do list, goes in front of every answer.
Without it the box answers like a textbook: told "I digested five micrograms of AB1234", it replied "you
did not mention a plasmid", because nothing said AB1234 is one. A few lines fix that, for example:

```markdown
- Tomato transformation with Agrobacterium, aiming for stable lines, not transient expression.
- Explants: cotyledons, cut in half across the midrib.
- The plasmid in use is AB1234. Selection is kanamycin.
```

Edit it by hand; the server re-reads it when it changes, so there is nothing to restart. The startup
log says how much of it was read, or that there is none. Keep it short: it is in front of every answer, and
read again (about 0.4 s for a full file) whenever something else has used the box in between. Past `lab.MAX_CHARS` (1200) it is cut at a line and the rest
is logged. `PUCK_NOTEBOOK_DIR` moves it with the notebook.

## Searching your own notes and files

"Search my notes for the last gel", "what do my notes say about the spin columns", "is AB1234
in my plasmid list" — Puck looks in two places, both on this side of the door (`own.py`):

- **The lab notebook on this machine** (the days the question names, the last 14, and `lab.md`), ranked by
  how much of the question each day shares; further back, all of it, for a day that shares more than any of
  those. Milliseconds.
- **The Tiiny box's vault**, the files indexed on the box, asked through the bridge's `/tiiny/vault`
  route (without that bridge, this half finds nothing) and ranked by the box's own embedding model. About 6 s warm, longer cold, so the server warms
  it at startup and only an explicit ask waits for it.

The two are interleaved, so asking about your files never spends every page on your notebook. What
comes back is treated exactly as a web page is: same passage picking, same caps, and the same rule
that a number spoken aloud has to be *in* what the model was shown — ask what pressure the autoclave ran at and
Puck will say 15 psi only if your note does (`psi` and inches of mercury are guarded units too). That
holds in whatever words you ask for a number you used ("what psi did I run it at?"), and for the
ones you use: where `lab.md` has a number of that kind for the same thing and the model says another, Puck
reads you your line instead.

Nothing of yours leaves the LAN, and that is enforced rather than hoped for:

- A question about your own things is searched where your things are, never on the web -- nor is one about what you
  said, did or were told ("look up what I told you about the grant", "find my draft paper": `commands.of_theirs`).
  In doubt it is taken for yours: Puck looks here and offers the web.
- If your notes have nothing and the model then asks to search the web, the search is refused and
  logged. It does try: asked "what's in my freezer?", it wrote `contents of freezer at biology bench
  tomato transformation` — your bench, out of the bench notes, on its way to a search engine.
- A question that merely mentions your plasmids ("how should I store my plasmids?") reads the
  notebook quietly and, finding nothing, is answered as any question would be — no waiting, no "I
  couldn't find that in your notes".

Puck used to refuse all of this ("I can only look things up on the web, not in your own notes"). The
refusal was right; searching the places that are yours is better.

## Recovering the puck without a cable

The bench puck's firmware (a fork of xiaozhi-esp32) and its build and flash tools (`tools/flash-puck.sh`,
`tools/idf-env.sh`, `tools/serial_capture.py`) are not included in this repository. This section and
the next describe them as they work with the server, whose side of it all is here.

The puck has two firmware slots, `ota_0` (what it runs) and `ota_1` (what it falls back to), and four
ways back from a bad build, in the order they're tried:

1. **It crashes before its first config check:** the bootloader rolls it back.
2. **It can't reach this server within 5 minutes:** it restarts itself, which rolls it back.
3. **It crashes three times within 2 minutes of booting,** at any time, even long after it was
   confirmed: it switches to the other slot by itself. (Until 2026-12-10 this could never fire after a
   USB flash: it asked `esp_ota_check_rollback_is_possible()`, which needs an update history that a USB
   flash deliberately blanks. That is why the puck had to be plugged in.)
4. **It boots and runs but is broken** (deaf, blind, mute — no crash): nothing above notices, so ask it
   to go back:
   `curl -X POST -H "X-Puck-Debug: 1" 127.0.0.1:8000/puck/debug/tool -d '{"name": "self.firmware.rollback", "arguments": {}}'`
   It switches slots and restarts the next time it connects (at its next boot, or when you tap it). It
   refuses while a timer is pending.

For any of that to work, the other slot has to hold a *valid* app, so `flash-puck.sh` writes one there
on every USB flash: the previous last-good build, or the same build if there isn't one yet.
`self.firmware.rollback` reports which version it is going back to.

If the server's name stops resolving (mDNS is flaky), the puck alternates between the name and the
address the server last answered on, which it remembers from the config check. Without that, one
failed name lookup would mean no firmware could ever be installed over Wi-Fi again.

Not covered: a build that *hangs* rather than crashes. `CONFIG_ESP_TASK_WDT_PANIC` is off, so the
watchdog only warns, and nothing restarts it — check new builds over USB.

## Updating the puck (no cable)

`tools/flash-puck.sh` (on a laptop; not included here) builds the firmware and **publishes** it to `data/release/`
here. Only a published release is ever offered, never the firmware build folder. Publishing copies
`xiaozhi.bin` and `generated_assets.bin` under temporary names, checks their sha256 here, renames
them into place and writes `manifest.json` last (sizes, sha256s, the app's elf sha256, a build id).
The server offers a release only while both files match the manifest, both are signed (below), the
app is a `puck-os` image, and the assets image is intact (header length and checksum) and ends below
16 MB. A half-copied,
mixed or damaged release is never offered; the log says why. A release published by an older
flash-puck.sh has no manifest and is not offered: publish it again.

```
flash-puck.sh                        build, publish, flash over USB if plugged in, check the boot
flash-puck.sh --no-build             the same with the last successful build (refused if build/ changed)
flash-puck.sh --usb-only [--no-build]   flash and check over USB only; the server is left alone
flash-puck.sh --restore-last-good [--usb-only]   last-good back on the puck (if plugged in), then the server
```

- **Puck on USB:** it is flashed right away (Wi-Fi settings kept), and its first 20 s of serial log
  are checked. The check must see exactly one boot, no crash, and the app getting ready.
  - **Passed:** the build becomes **last-good**: `firmware/last-good` on the laptop, holding
    `flash_args`, every file it lists (bootloader, partition table, blank otadata, app, assets)
    and `manifest.json`.
  - **Crashed or rebooted:** last-good goes back on the puck first, then on the server.
  - **Not verified** (no log, port lost, app not ready in time): last-good is left alone, and the
    server goes back to last-good.
  - **Script stopped after publishing** (error, Ctrl-C): the server goes back to last-good, or
    offers nothing if there is none yet.
- **Not on USB:** after your next question, Puck says it's installing an update, reboots, downloads
  the build at boot, and is back in about a minute. The app goes first. Its assets (wake word,
  phage images) follow after a later question, once the puck runs the published app.

### Signed updates (2026-12-13)

Every build is signed with a private key that lives only on the laptop, in `keys/` at the top of the
repository, which git ignores: it is never committed anywhere. **Back that file up.** The build signs the app (ESP-IDF's "signed apps without secure
boot", RSA-3072, `CONFIG_SECURE_SIGNED_APPS_NO_SECURE_BOOT`). flash-puck.sh signs the assets the
same way (`espsecure sign-data --version 2`: padded to 4 KB, then a 4 KB signature sector). It
refuses to publish anything that isn't signed with that key, and this server refuses to offer a
file without a signature.

A puck running a signed build installs only apps and assets signed with the same key, whoever
handed them over: this server, Funnel or a network pretending to be home. The app is checked by
ESP-IDF before the new build can be booted. The assets are checked after the download, before their
header is written, so assets that fail are never used. The trusted key is the one the puck's running
app is signed with, so no eFuse is burned and a USB flash can always change it. If the key is lost,
wireless updates stop until a build signed with a new key goes on over USB. A signed app also
switches only to apps signed with its key. So when last-good isn't (a build from before signing),
flash-puck.sh puts the new build itself in the fallback slot. It also keeps the signature of
unchanged assets: an RSA-PSS signature is different every time, and a new sha256 would make the
server send the same 6 MB again. The boot log says whether the assets in flash are signed with the
running app's key. They are checked once per change, which takes about 0.7 s.

Tested on the puck (2026-12-13, through Funnel):
- A signed build installed over the air: "#0 app key digest == #0 trusted key digest", RSA-PSS.
- The same app signed with another key was downloaded intact (its sha256 matched what the server
  announced), then refused: "Secure boot signature verification failed".
- Assets signed with another key were reported as not signed; ours as signed.

This covers anyone who could change what the puck downloads; it does not cover someone holding the
puck. Hardware secure boot would, but it burns eFuses for good.

Safety nets for updates over Wi-Fi:

- **The puck's bootloader:** a build that crashes before its first config check is rolled back.
- **The firmware:** a freshly installed build that can't reach this server within 5 minutes rolls
  itself back.
- **This server:** a try is a complete download of `/puck/firmware.bin`, not an offer: an offer the
  puck puts off because a timer is running costs nothing. A build the puck downloaded twice
  without coming back on it is not offered again. Neither is one it was offered 4 times without
  finishing a download. So a bad build or a bad link can't cause an update loop. Assets the server
  hasn't seen the puck get (e.g. a new device record) are pushed once; known-stale ones twice.
  `POST /puck/debug/reset-offer` lets a given-up build be tried again.
- **Not covered:** a build that crashes *after* its first config check, e.g. on the first wake
  word, is confirmed and stays. Check new builds over USB.

`data/devices.json` records what each puck runs (reported at every boot), its update tries, and
the assets it got (by download, or from flash-puck.sh after a USB flash). If it can't be saved
(disk full), the config check is still answered and the bookkeeping stays in memory.

## Away from home (Tailscale Funnel) and the Wi-Fi list

> **Read this before turning it on.** Out of the box Puck is on your home network only, and nothing from outside can
> reach it (unless the machine it runs on has a public address of its own, as some university networks give: then
> keep a firewall in front of port 8000). Reaching it from away means putting a door to it on the internet, and behind
> that door is everything it keeps: what you said to it, your notebook, what it learned about your work, your heart
> rate and steps. The door is locked -- only a watch you paired, or a Siri Shortcut with a token made for that door
> (`ask add NAME`, above), can use it; every request is checked, and the connection is encrypted -- but a lock can
> have a fault nobody has found yet, a paired watch or a phone with a Shortcut can be lost (`tools/puck-net unpair`,
> `tools/puck ask remove NAME`), and the services it goes through (Tailscale, your internet provider) see
> that a connection was made. If you don't need Puck away from home, leave it off.
>
> Of the two ways Tailscale offers, **Tailscale Serve** (or your watch on your tailnet through its phone) keeps Puck
> reachable only by your own devices, signed in to your own Tailscale account: choose that one if you can.
> **Tailscale Funnel**, described below, makes the address public: anyone on the internet can reach the door, and
> only the pairing and the Shortcuts' tokens keep them out. Puck's own pages for debugging are never on either: they
> answer this machine only.

### On a network that isn't home

A laptop running Puck goes to a cafe, a conference, the lab. Puck knows which networks are home (`homenet.py`): by
their router's hardware address, recorded the first time the server runs (`data/home_net.json`; the log says so),
and any added with `tools/puck homenet --here`. It looks again every minute (every 5 s while it can't tell); when it
finds that it isn't at home, the conversations of devices that haven't proved to be paired ones end. Off home it doesn't
announce itself (no mDNS), and the config check refuses a device that isn't paired instead of handing it the token every
device at home gets (403, "not a home network"); that token doesn't open a voice channel there either (this machine's
own simulator, asking from 127.0.0.1, still gets it), nor does a Shortcut's `--home` token. A paired watch goes on
working: it has its own token from its own key, and off home it proves it holds that key -- its Device-Id is on the
air, so anyone could say it: `X-Puck-Proof`, the hex of HMAC-SHA256(its key, `proof:<its X-Puck-Nonce>\n<Device-Id>`),
each nonce once. At home a watch app that doesn't send a proof yet is let in as before (the log says so once); a wrong
proof never is. What it is let in with opens a channel at home only, and never in the place of one the device itself has
open: anyone at home can say its Device-Id. A VPN is looked past, to the router of the network it runs over. When no
router can be told, Puck goes by the last one it could tell for as long as it is the same connection (a router that
restarts); on another one (a Wi-Fi that names no router, only a VPN to go by) it isn't at home, and says so in the log
once -- unless no home is recorded yet: then it does as it did before there were any, as at home.
On two networks at once (a cable at home and somebody else's Wi-Fi) the one the machine goes out by decides, and what
comes in by the other is as at home only if that one's router is a home's too; the log and `tools/puck homenet` say when
it isn't (`--here`, while on that one alone, makes it home). `PUCK_HOME_NET=always` makes every network home; the Tiiny
box is always at home.

How the watch gets its token at home, for the record: a paired watch (one with a key in `data/puck_keys.json`, its
Device-Id the one it paired with) gets a token of its own in a reply signed with its key, and only that token opens
its channel; a watch that isn't paired, or a server whose away support isn't running, gets the shared one, as before.
Its own is made for that one config check: it opens the channel for two minutes, from the address that asked, until the
channel has said hello. The Wi-Fi carries it unencrypted, but overheard there it is no use afterwards, and nor is the
proof that got it: each is taken once, for good (`data/proofs_used`). The bench puck keeps the token it gets as it
starts, so a paired one's lasts as long as its pairing.

A watch app that works its token out itself isn't sent one at all, only a salt (`websocket.salt`, 32 hex digits): its
token is the hex of HMAC-SHA256(its key, `voice:<its X-Puck-Nonce>\n<Device-Id>\n<salt>`), good for the same one check.
Off home the watch shows its proof to whatever has the address it was set up with, and a stand-in there that passes it
on to Puck gets nothing it can use. (At a tap. What the app gets ready before one, it asks for at home only on a Wi-Fi where
Puck has answered it before.) The app says that it does so in the nonce itself, which begins with `5ea1ed5ea1ed`
and is what the proof is made over: nobody on the way can take it out. From the first such check on, that watch is sent
no token over plain HTTP until it is paired again. An older app put back on it goes on from away only; pair it again.


At home the puck checks in on the LAN as always. On any other Wi-Fi network it goes to
`https://your-server.your-tailnet.ts.net/xiaozhi/ota/` (built in as `CONFIG_PUCK_AWAY_URL`), which Tailscale
Funnel forwards to a second listener, `127.0.0.1:8443` (`PUCK_AWAY_PORT`), loopback only. Funnel is
set up once on this machine: `sudo tailscale funnel --bg 8443` (never 8000, the home port: what comes there
through a proxy is refused, unless a paired device proves itself). The dashboard's Overview says "reachable from away"
from then on, and "home only" until then, though the listener is always up: Puck asks Tailscale once a minute. (Any
other way in is named in `PUCK_AWAY_HOST`; without that, Puck knows of it once somebody has come in by it.)

The away listener has only the puck's own
routes, and each one checks it is a paired puck: the config check carries `X-Puck-Key` (the puck's random 256-bit key,
made on first use and kept in its NVS); the voice channel a token only an authenticated config check
hands out; downloads a signed link that expires in a week (the puck keeps an assets link
for its next boots). Every URL in its answers leads back
through Funnel (`wss://`, `https://`).

The watch comes in the same way, with its own key and pairing (watch/README.md). It gets no Wi-Fi list.
It sends a number (`X-Puck-Nonce`, 32 hex digits) with its config check on the LAN, and `X-Puck-Sig` is
then made over `nonce:<number>\n` and the reply: an answer recorded at home can't be played back to it.

Pairing: a key the server doesn't know is kept as pending, and the puck shows its code (6 hex
digits, made with the server's secret) on screen. `tools/puck-net pair` approves the one whose code matches the
screen, and only if no other key has asked as that puck in the last day (a stranger who knows its
MAC, which is on the air, could otherwise crowd its request out, or grind a key with the same code):
then `puck-net unpair` clears it and the puck asks again (`puck-net unpair --all-pending` forgets everyone who is
waiting). Pending requests are never pushed out by
newer ones. Keys: `data/puck_keys.json` (0600). Unpairing or re-pairing voids its tokens and links and
ends a voice channel opened with the old key. On a full disk an unpaired device is shut out all the same, but a restart
would let it in again: `puck-net unpair` says so, and is to be run again once there is room.

The Wi-Fi list is `data/wifi.json` (0600), edited with `tools/puck-net wifi add|home|remove`. It goes
to the puck in its config check's reply, on either path, sealed with its key (AES-256-GCM, bound to
its device id), only when what the puck reports (`sync`, a MAC with this server's secret, never a
hash of passwords) is out of date. Only networks marked home by hand (`puck-net wifi home SSID`) are
where the puck looks for the server on the LAN first, in plain HTTP; never automatically the one this
machine is on (it's shown as a hint): a laptop on a cafe's Wi-Fi would make the puck trust that
network. On any other network it never tries the LAN (a fake server there could feed it firmware),
its UDP log stays on the serial port, and assets saved from home wait until it is home. A puck that
has never been told which networks are home tries Funnel first, then the LAN. A connected puck whose
list is out of date is asked to check in after its next answer (`self.network.check_in`); idle, it
checks in hourly anyway.

### Hardened after an audit (2026-12-13)

* **Pairing codes are keyed with the server's secret.** They were a plain hash of the key, and anyone
  could make a key showing the code on the owner's puck in seconds. The puck now shows the code the
  server gives it. A code is only handed out for a request that is kept (a 429 "pairing busy"
  otherwise). One address may keep 4 requests. A puck that is already paired keeps its key unless
  `puck-net pair CODE --replace`.
* **A paired puck believes a LAN reply only if it's signed** (`X-Puck-Sig`, an HMAC of the whole reply
  with the puck's own key). An evil-twin "home" network or a fake `your-server.local` can't hand it firmware
  or a voice URL; it goes through Funnel instead. Firmware comes only from a trusted reply, with its
  sha256: an image that doesn't match is never booted. Replies are capped at 32 KiB. Only the voice
  URL, token and version are kept from them (no MQTT keys).
* **Wi-Fi boxes carry `seq`** (when the list last changed), and the puck refuses one older than what
  it applied, so an old box played back can't roll the list back.
* A download counts as an install attempt only if the puck was offered the build since the last one
  counted, so someone else fetching a link can't use up its tries. Nor by saying the puck's Device-Id: where a paired
  puck is and what it runs, and which app a paired watch has, is kept only from a config check that proved its key or
  came from away, as soon as it has sent one with a proof. Release files are hashed once per publish, not per request.
* **A packed request is never unpacked** (2026-12-17): a few kilobytes that became a gigabyte froze Puck for everyone,
  from outside too. Compressed bodies and headers of other sites' pages are refused, and there are limits on open
  voice channels and the log. A device that connects again ends its old conversation. (The watch numbers what it asks for, and
  one it had given up on ends nothing if it comes in late: `X-Puck-Try`, app.py, `_given_up`.)
* Debug endpoints refuse anything that came through a proxy (`X-Forwarded-For`, `Forwarded`,
  `Tailscale-*`), and at the home port only a paired device gets in that way (an audit, 2026-12-22: with Funnel
  pointed there by mistake, anybody could have). Warnings anyone can cause are logged at most once a minute.
* **A stranger at home can't fill the disk** (an audit, 2026-12-22: gigabytes a minute of long lines in the log):
  what they send is written down clipped, each address has 200 lines of the log a minute until it proves to be a paired
  device, and one write of `devices.json` has all the config checks that came during the last.

## The dashboard: all of Puck, for you and for agents

One JSON API, and a page built on it alone, so a person and an agent see the same things: how Puck is (code, brain,
hearing and voice, who is connected, the box's processor, memory and disk, what each data folder holds, the nightly
jobs), the notebook (read, search, add, change or take out an entry: the version it replaced is kept in
`notebook/.history/<day>/`, and can be put back or deleted for good), the memory (facts, recent conversations, the
receipts of what was deleted for good), the settings that may be tuned, your machines, a tab of its own for each that has
one, Puck's skills, routines, wishes, bug list and fixes, the to-do list, your reminders, and Puck's own log and nightly reports.

    tools/puck dash --copy                 # on the laptop: the token from the box, on the clipboard; and the address
    https://<the box>.<tailnet>.ts.net:8444/dash/   # the page (tools/puck dash says where): paste the token once
    http://127.0.0.1:8445/dash/            # ...with Puck on the machine you are at (no box named): for that machine only
    tools/puck api                         # agents: the index of every endpoint, what it does, whether it writes
    tools/puck api GET /api/v1/status
    tools/puck api POST /api/v1/todo '{"text": "pour plates"}'
    tools/puck api GET /api/v1/conversations/live   # each exchange as it happens, a line of JSON each
    tools/puck api GET /api/v1/machines/nanodrop/panel      # what can be asked of a machine that has a tab, and how it is
    tools/puck api POST /api/v1/machines/nanodrop/do '{"do": "measure", "with": {"what": "rna", "sample": "prep 1"}, "wait": true}'

A time in an answer has the box's offset (`2026-12-22T09:00:00+00:00`), so a page opened in another time zone counts
right. A day, and a time of day beside one (a line of the log, an entry's heading), is the box's own.

- **Who gets in:** whoever holds `data/dashboard_token` (256 bits, Puck's user only): `Authorization: Bearer` for
  agents, or a session cookie from `POST /api/v1/login` (HttpOnly, SameSite=Strict, 30 days; over HTTPS named
  `__Host-puck_dash`, which only this very host may set; signing out ends your own, "sign out everywhere" or a new
  token ends them all; one made while the disk is full lasts until Puck restarts). Nothing is trusted for coming from this machine: Funnel and `tailscale serve` hand requests on from it. Every
  change needs the header `X-Puck: 1` (no other site's page can add it), and the `Host` must be one of Puck's own names
  or an address written out (DNS rebinding); `PUCK_DASH_HOSTS` adds names. Wrong tokens from one address wait, longer
  each time; the right one never waits (behind `tailscale serve` every request comes from the box itself). A new token
  (`POST /api/v1/token/new`, or `python -m puck_server.dash new-token` on the box) signs every browser out, even one
  signing in with the old token as it was replaced. No endpoint ever gives out a token, a key or a password.
- **On its own listener,** 127.0.0.1:`PUCK_DASH_PORT` (8445), which `tailscale serve --https=8444` puts on your
  tailnet over HTTPS; on the home listener too only with `PUCK_DASH_LAN=on` (plain HTTP: its token could be read off
  the Wi-Fi, and the page can't check the model files' hashes there). Both listeners then share one set of sessions,
  one wait for wrong tokens and one clock for voice changes. The away listener, which Funnel puts on the internet,
  never has it.
- **Plain HTTP leaves a small opening (`PUCK_DASH_LAN=on`).** Puck answers to its short names too (the first part of
  its own and its tailnet name, as a browser at home may use them). A browser that resolves a short name through a
  network it doesn't control (a hostile Wi-Fi's DNS, with a search domain of its own) can be given someone else's page
  under that name, and then have the name moved to Puck's address (DNS rebinding): the page keeps its origin, the
  Host is a name Puck answers to, and if the dashboard was opened under that very name over HTTP, its cookie goes
  with every request. Over `tailscale serve` it can't happen: HTTPS needs the certificate for the box's full name,
  which no one else has. Open the dashboard over HTTPS, or by the box's address written out.
- **A machine's tab** (`machines/panel.py`) works it as your voice does, and is held to the same: only where you gave
  the act scope, never while Puck stands down, and one thing at a time, whoever asks. What is under way can be stopped
  between two steps. Starting a print or a robot's run is on no tab; starting a thermal cycler's protocol run is, and it
  takes the start scope there just as it does by voice (an agent's token needs it too).
- **Freeze**, the red button at the top of every place on the page, is the emergency stop ("Your machines", above). What came of
  it is in a bar under it, with Resume and Kill, which are held down for a moment.
- **Live conversations** are Server-Sent Events: six streams open at most, every listener's together. When all six
  are taken, the oldest of the same sign-in makes way (a page gone without closing, most likely: a phone that
  slept) and is told so; another sign-in's never does.
  Opened with `?since=` and the day's `as_of`, the stream sends whatever is newer than that, and says which exchanges
  there are, again when the page comes back and at midnight: what was deleted for good meanwhile goes from the page. Each
  exchange has an `id` of its own; the pieces of one dictated entry share their `turn`, which is what a flag goes by.
- **Settings, for good:** `data/settings.json`, over `puck.env`, for the keys in `config.TUNABLES` only (on/off and
  numbers, each with what it does and when it takes effect: at once, at the next start, or at the next night's run).
  Every Puck process reads it as it starts; the test suite doesn't. Never a port, an address, a model, a path or a key.
  Fewer days of log delete the older ones as you save; how many go is said before.
  Personality, voice and "only answer me" keep their own files, as by voice. A restart (`POST /api/v1/restart`) is
  offered only where systemd starts Puck again (its unit has `Restart=always`).
- **What you are writing** (an entry, a change to one, a fact, a flag's note, a setting not saved yet) stays when the page
  draws itself again or you look at another place on it, until it is sent or given up: in the page's own memory only,
  never in the browser's storage, so a reload or signing out drops it.
- **What it never does:** approve a fix to Puck's code (only the watch's screen, signed with its key), start a print
  or a robot's run (it can stop them, let go on what was paused, and stand Puck down from them), or ask the box's model or NPU for anything.
- **The Voice tab** is the voice tuner (`voice-tuner/`), served by Puck itself (`dash/voice.py`), so it reaches no
  other host:
  - It runs Kokoro in your browser from the very model files Puck speaks with, starting from the one your Puck
    sounds like (the full model on a Tiiny box).
  - Its two libraries are copies the server fetched once and keeps only by their pinned hash. They and the model
    files are served to a signed-in page only.
  - It starts from Puck's own voices, yours among them. "Give it to Puck" keeps the voice and speaks with it
    (`POST /api/v1/voices`, as `tools/puck-voice apply`).
  - The page and the dashboard are cross-origin isolated, so the model runs on several threads.
- **Deleting a fact for good** goes through `forget.py`: the exchanges it was learned from go from every file, every file
  is checked, and a receipt says so, with the files and lines where some of it was still found, if any (never the
  words). All of the exchanges are shown first, whatever day they were said on (the night's big read learns from
  weeks), and so is every other fact learned from one of them: it goes too. The answer names those again.
  A fact you wrote yourself was learned from nothing said: "forget" takes it out.

## Endpoints

- `/api/v1/...`, `/dash/`: the dashboard (above); `GET /api/v1` lists every endpoint
- `POST /xiaozhi/ota/`: the puck asks where its voice server is (answers with the WebSocket URL and a token in `data/device_token`, on a home network only, or its own token when it is paired), and is offered the published firmware if it runs something else
- `POST /puck/ask`: a typed question from a Siri Shortcut (`ask.py`), with a token made for that listener
- `POST /puck/freeze`: the watch's red button (`red_button.py`), at home and from away: freeze, look, resume, kill, release. At
  home a freeze needs no key, as talking to Puck there doesn't; a web page can't send one. The rest needs the watch's own key
- `GET /xiaozhi/v1/`: the voice WebSocket (XiaoZhi protocol, binary v1 = raw Opus frames)
- `GET /puck/firmware.bin`, `GET /puck/assets.bin`: the published release, for the puck to download
  (404 without a complete release; each file is re-checked against the manifest as it is sent)
- `POST /puck/snapshot`: the puck uploads a screenshot here (saved in `data/snapshots/`)
- Local only: `POST` from this machine, with the header `X-Puck-Debug: 1` (which a web page can't send
  without asking), and a `Host` of `localhost`, `127.0.0.1` or `[::1]` (which stops DNS rebinding):
  - `/puck/debug/snapshot?count=1`: screenshot after the next reply
  - `/puck/debug/update`: reboot the puck to update when it next connects (and says which pucks gave
    up on the published build)
  - `/puck/debug/flashed?device=<mac>&assets=<sha256>`: flash-puck.sh put these assets on that puck
    over USB, so they aren't sent again
  - `/puck/debug/reset-offer[?device=<mac>]`: forget the given-up updates, so the published build and
    assets are offered again with fresh tries
  - `/puck/debug/tool`: body `{"name": ..., "arguments": {...}, "reboot": bool}`, a puck tool to call
    when it next connects. Only `self.wakeword.tune`, `self.wakeword.gate`, `self.audio.set_mic_gain`,
    `self.audio.set_processing`, `self.power.status`, `self.timer.list`, `self.get_device_status`,
    `self.firmware.rollback` and `self.network.check_in`, with arguments checked against their
    declared types, ranges and allowed values.
  - `/puck/debug/net`: pairing, the Wi-Fi list, what each puck holds (never a password or key);
    `/puck/debug/net/pair` `{"code", "device"}`, `/puck/debug/net/unpair` `{"device"}`,
    `/puck/debug/net/wifi` `{"op": "add"|"home"|"remove", "ssid", "password", "home"}`
    (`tools/puck-net` calls these over ssh, passwords on stdin)

  Example: `curl -X POST -H "X-Puck-Debug: 1" "http://127.0.0.1:8000/puck/debug/snapshot?count=1"`
- Local, and Puck's own user only: the same, with `Authorization: Bearer` and what is in `data/own_token`, which only that
  user can read and nobody is told (the server makes it as it starts). Its commands use them: `/puck/local/forget`
  (`forget.py`), `/puck/local/sticks/program` (`?stick=NAME`, or `*` for all of them), `/back`, `/allow` and `/ethernet`
  (`tools/puck machines sticks-update` and `stick-...`; the list of the sticks, `/puck/local/sticks`, does without the
  token), and `/puck/local/try` and `/puck/local/knock`
  (`tools/puck machines try` and `knock`: the running Puck does them, as it alone sees its sticks)
