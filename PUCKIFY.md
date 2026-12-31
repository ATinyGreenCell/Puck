# Puckifying a machine

How a piece of lab gear comes under Puck: answered out loud ("how's the cycler?"), worked from a tab of its own on the
dashboard, reachable for agents through the same API, and never left in a state it shouldn't be left in.

It is one Python module and a pretend machine to test it against. Everything else is there already, and the same for
every machine. `server/src/puck_server/machines/skeleton.py` is a complete driver to copy, for a heating block that
doesn't exist, and its tests hold what this page promises.

**An instrument that runs [PuckOS](puckos/README.md) needs none of this**: it says itself what it is and what can be asked of
it, and one driver does for all of them.

**What the one who owns the machine brings:** its make and model, a photo of its back, its manual if there is one, and
what they would like to say to it. The rest is steps 1 to 8.

1. [Its sheet](#1-its-sheet): some questions, before any code
2. [How it is reached](#2-how-it-is-reached): USB, Ethernet into a stick, or the home network
3. [First contact](#3-first-contact): look, and touch nothing
4. [The driver](#4-the-driver)
5. [Its tab](#5-its-tab)
6. [Out loud](#6-out-loud)
7. [A pretend one, and the tests](#7-a-pretend-one-and-the-tests)
8. [On the bench](#8-on-the-bench), the harmless things first
9. [Done when](#9-done-when)

Then [what isn't the same for every machine yet](#what-isnt-the-same-for-every-machine-yet), and
[the SimpliAmp's sheet](#the-simpliamps-sheet), filled in as far as it can be without the machine.

## 1. Its sheet

Fill this in first. Those with a ! decide how the driver is built. "Nobody knows yet" is an answer, as long as it says
how it will be found out.

```
  Machine              make, model, what it is called here
  Way in               the sockets on its back, and what it speaks on each
  Known from           manual, maker's software, somebody else's driver (and its licence)
! Is it the right one  what it is asked, and what it answers, before anything else is
  Reads                what it can say of itself, and in what unit
  Acts                 what it can be told, how long each takes, and how it says that it is done, or that it failed
! Never left on        heat, light, a pump, a magnet, a lid under pressure. What puts each of them right?
! Never sent           what overwrites a calibration or a setting, what nobody could undo
! Wears out            a lamp, a seal, a lid's motor: how often is too often?
! If Puck goes away    does it go on by itself (a PCR), or is it made safe (a heater)?
! Made to stand        if anything on it moves: what has it stand, what does it finish first, how does it go on again?
                       And its power switch: where is it?
  By hand              what only a person can do: load it, close it, wipe it
  A right answer       something known to measure, and what it should say
  Not known yet        ... and how it will be found out
```

## 2. How it is reached

| what it has | how | its address |
|---|---|---|
| USB, and a protocol of its own (the NanoDrop) | its cable into a Puck stick | `stick:NAME` |
| Ethernet, and the home network is in reach | its cable into the router (or its Wi-Fi) | `HOST` or `HOST:PORT` |
| Ethernet, and it stands alone on a bench | its cable into the socket of a Puck stick | `stick:NAME`, `stick:NAME:PORT` |
| the same, and there are several, on a switch | the same, if a router there or they themselves see to the addresses | `stick:NAME/HOST:PORT` |
| RS-232, or USB with a serial chip behind it | [not yet](#what-isnt-the-same-for-every-machine-yet) | |
| it is a computer | the agent (`tools/puck-enroll-computer`) | `USER@HOST` |

The sticks together are **the Puck net**: `tools/puck-stick net` lists them, what each runs, and what is on it. A stick
serves one machine on its USB and what is on its Ethernet cable, at the same time. `stick/README.md` is about the board,
`stick/MACHINES.md` about its program.

A driver doesn't know which of these it is. For USB it is written against `usb.Transport`; for TCP against `wire.Wire`.

**The home network or a stick?** The home network, if the machine asks who is there and its cable reaches. A stick, if it
takes orders from anyone who connects (most do), or if it must be made safe when Puck goes away: the stick is still
there to do that, and on the home network nobody is.

**Ethernet on a stick** is off until it is told:

    tools/puck-stick ethernet bench on                  # then plug the machine in
    tools/puck-stick net                                # what it found there

- It finds out by itself what the cable leads to. Something there gives out addresses: the stick takes one, and gives out
  none, ever. Nothing does, for twelve seconds: it is a machine alone, and the stick gives it an address.
- A machine that asks for an address only once, as it is switched on, has to be switched off and on again after that.
- A machine with a fixed address: `tools/puck-stick ethernet bench 192.168.0.1/24` is the stick's own address beside it.
  It says what the machine there goes by as soon as it hears it.
- Nothing on that cable can reach the home network, nor the home network it. Only Puck can, through the stick.

## 3. First contact

Before a line of the driver is written, and with nothing asked of the machine that isn't a question.

    tools/puck machines knock stick:bench 7000 7443     # which of these ports answer, and what each says first
    tools/puck machines knock 192.0.2.40 7000 7443      # the same for one on the home network

`knock` sends nothing. Then only what the sheet has under *Reads*, the question that says what it is first. For a machine
that speaks in lines of text, as most do:

    tools/puck machines knock stick:bench 7000 --ask "ID?" --ask "TEMP?"

It is the running Puck that asks, because only that one has the sticks: one port, and up to eight lines at a time. For one
that doesn't speak in lines, a few lines of Python with `wire.connect("HOST:PORT")` or `usb.LocalUsb`, on a computer that
reaches it by itself (`wire.connect("stick:...")` works only inside the running Puck, so in a driver). Keep every answer,
byte for byte: they are what the pretend machine will answer in the tests.

What came from somebody else's driver is a claim until the machine has said the same. What is under *Never sent* is
written down before the first byte goes out, and stays out of the code: a command that has no method can't be called by
mistake.

## 4. The driver

1. Copy `machines/skeleton.py` to `machines/NAME.py`, and put `"NAME"` in `kinds.DRIVERS`. That line is the only change
   outside your module.
2. **Its language**: one class, a method for each thing Puck asks of it. Every value is checked there, before it is sent.
   No method takes a raw command.
3. **What Puck does with it**: a function for each act, which gives a `Reading`: `lines` are said out loud, `card` is what
   the watch shows, and `detail` what the tab does.
4. **The record** at its end, `KINDS`: its names, what is said of it, its forms out loud, its port or USB id, its panel.
   `secret`, if it wants a key or a code to let Puck in: that is asked for once, as it is enrolled, kept with the other
   machines' keys, and handed to every act as `key["token"]`. `kinds.py` says what each field is for.

What every driver owes its machine:

- **It is asked what it is before anything else.** Another one may be at that address by now.
- **What it switches on, it switches off**, in a `finally`: whether it went well, failed, or was stopped. And `last`, in
  `wire.connect` ("lost", in a USB open), is what the *stick* sends if Puck itself goes away in the middle.
- **Unless it has to go on without Puck.** A PCR is not stopped because a Wi-Fi hiccuped. Then `last` stays empty, the act
  only starts it, and how it goes is asked anew each time. [More on that below](#a-run-of-hours).
- **What nobody can know is said as that** (`Reading.unsure`). A connection that dropped after "start" was sent is neither
  a yes nor a no, and nothing is sent twice on a guess. But one it never got, or one it refused, is a plain no: refused,
  lost and never reached are three different things to somebody who stands beside it.
- **One at a time.** `panel.begin` and `panel.Looks` see to it, for voice, page and agents together: use them, and never
  speak to the machine around them.
- **It can be stopped** between two steps (`job.go_on()`, `job.rest()`), and only where that leaves it safe. That is where
  Stop on the tab, "stop the cycler", a tap on the watch, "stand down" and a restart of Puck's all come in: an act that
  doesn't ask for a minute can't be stopped for a minute. And "switch it off" doesn't wait for what is under way, it is
  done `instead` (`panel.now`).
- **What is wrong is said so that somebody can do something about it**: "the arm is up", not "error 7".
- **Not in the log:** a sample's name, a serial number, a password.
- **Numbers keep their doubt.** If the machine can't tell, or it is out of its range, the reading says so.

### A run of hours

A cycler's, say. The power can go at any moment of it: the stick's, Puck's, the router's, the machine's own.

- **The run lives in the machine.** Puck hands it over whole, protocol and all, and starts it with one word. Nothing that
  Puck would have to send in the middle of it is part of it.
- **What was handed over is read back** before it is started. Half a protocol runs, too.
- **Each start has a name of its own**, and before it is said again, after no answer came, the machine is asked what it is
  running. The order may have got there, and only its answer been lost: a second start would spoil the plate.
- **After any gap nothing is taken for granted.** Puck keeps on its disk what it started, when, and how long that takes; how
  it stands now is the machine's to say, and one that had no power itself may say something else than Puck expects.
- **`status()` says `busy=True` for as long as a run is on**, also when the driver has lost sight of one that isn't over by
  the clock. That is what keeps a new program for the stick waiting until the plate is out.
- **Its connection is closed when nothing runs and nobody looks.** An open one keeps the stick busy for ever.
- An order that has to arrive whole goes in one message (a stick passes on up to 12 KB in one): cut in two, the first half
  could arrive alone.

### If it moves

**If anything on it moves by itself, it belongs on the red button too** (Freeze, Resume, Kill: `machines/freeze.py`). What
Puck itself is in the middle of there is stopped with every freeze already, by `job.go_on()`. A machine that works off a job
of its own, as a printer, a robot or a cycler does, brings a `halts.Line` besides, and names it in its record:
`halts="NAME:Line"`. That is two things:

- `look()`: how it is, in one of seven words (`RUNS`, `BUSY`, `PAUSING`, `STILL`, `ENDING`, `NOTHING`, `THEIRS`), and which
  job it is on. The smallest question it has, since it is asked while it should be busy stopping.
- `tell(what, seen)`: "pause", "go on" or "stop", to that job and no other. True when it was *taken*. Whether it did anything
  only the next `look()` says, and until then `freeze.py` tells it again.

Everything else is there: one lost packet doesn't cost a second, it is told until it stands, it is said when it can't be
reached. A `Line` runs on the event loop and never in a thread. `ENDS_ITS_MOVE_S` says how long it may still be moving after
it has said that it is paused, and `HOMES_S` how long it may move by itself after a stop: an OT-2 homes, and nobody is sent to it
while it does. Write down, with the version it is true of, what it finishes before it stands and what it does after a stop.

## 5. Its tab

A `panel.Panel` is a list of `Control`s, a `live()` and a `do()`. The page draws it, and `GET /api/v1/machines/ID/panel`
tells an agent the same: there is no page to write, and nothing about your machine in `app.js`.

- `Control(id, label, about, fields, main=, sure=)`. `about` says what it does and what it costs. `main` for the one or
  two it is there for. `sure` for what can't be taken back: on the page and by an agent it is asked for twice. (Out loud
  [it isn't yet](#what-isnt-the-same-for-every-machine-yet), so leave such an act out of `forms`.)
- `Field`s of type text, number (`low`, `high`, `unit`), numbers, choice, switch; `when` for one that only goes with
  another. What is typed is checked against them before the machine hears of it.
- `live()` is asked every second or two: go through `panel.Looks`, which asks the machine far less often.
- While an act goes on: `job.at("Heating", 0.4)` moves the bar, and `job.so_far = {"curve": ...}` draws what there is.

What a tab never has, whatever the machine: starting a print or a robot's run. Those take a person who has looked.

## 6. Out loud

- `names` are what it answers to besides its own: "the thermocycler", "the PCR machine". Say each to the recognizer once
  and look at what it makes of it (`tools/puck-log`): that spelling belongs there as well.
- `what` says in a few plain words what it is ("a PCR machine, a thermal cycler"). The model is told of it so, and a
  question in words nobody thought of ("is the pcr about done?") still finds it (`handback.py`).
- `forms` are for the few things worth saying with gloves on. What needs three numbers belongs on the tab.
- What they call what is put in it can be said along: a form with a group `(?P<called>...)`, and the driver's `act` is given
  it as `sample="sample 2"` (the NanoDrop's "measure sample two"). A group `(?P<nth>...)` does the same for "the second
  sample".
- Puck does the rest by itself: an act is said first and done after a breath, in which a tap still calls it off; and "stop
  the ..." with any of its names stops what is under way there, whoever asked for it.
- `never` is what Puck says it won't do with it. Write it: it is asked.

## 7. A pretend one, and the tests

Copy `tests/fake_block.py` and `tests/test_skeleton.py`. The pretend machine answers what the real one did in step 3, warms
at its own pace, says no as it does, and can go away in the middle. Held against it, each as a test:

- it is enrolled, asked and worked, out loud and from its tab, by `HOST` and by `stick:NAME`;
- what it switched on is off after: the end, a stop, "stand down", an error, a cable pulled, Puck restarted, Puck gone;
- somebody else at its address is sent nothing;
- nothing under *Never sent* ever reaches it, in any test (let the pretend one keep a list);
- out of range, it never hears of it;
- a connection that drops after the order was sent is `unsure`, and an order it refuses is neither done nor `unsure`;
- it is asked by one at a time, however many look;
- if it has a `halts.Line`: it stands after a freeze, also with its first answer lost, and goes on after a resume; it is
  never started by a "go on" that comes too late; and it can be made to do what the real one does awkwardly, such as take a
  stop and ignore it (`tests/fake_machines.py`, `tests/test_freeze.py`);
- and its numbers: a known answer in, the right figure out.

Then break the driver on purpose, one line at a time, and see that a test notices. One that doesn't is missing.

    server/.venv/bin/python server/tests/run.py test_NAME      # (without a name: every test, about a minute)

## 8. On the bench

With somebody beside it, in this order, and no further when one of them isn't as expected:

1. Enrolled to be looked at only (no `--act`), and asked how it is, for a while:

       tools/puck machines add cycler --kind KIND --called "the cycler" --address stick:bench
       tools/puck machines try cycler

2. Allowed to act: `tools/puck machines scopes cycler read,act`. The act that does least, first, and empty.
3. That one stopped in the middle, its cable pulled in the middle, and Puck restarted in the middle. Is it as safe as the
   sheet says?
4. Something known: is the answer right? How far off, how often? That goes in the driver's notes, with the date.
5. If it is on the red button: on something that may be ruined, with somebody at its power switch, frozen in the middle,
   let go on, frozen again and ended. How long from the press until it stood? That goes in the `Line`'s notes.
6. What is left under *Not known yet* gets its answer, or a sentence in the driver that says it is still open.

## 9. Done when

- [ ] the sheet has no empty line, and what it says of the machine stands at the top of the driver
- [ ] "how's the ...", its acts, and its tab work on the real one, over the address it will keep
- [ ] stopped, unplugged and with Puck restarted in the middle, it is left as the sheet says
- [ ] if anything on it moves: the red button has it stand, on the real one, and it says how long that takes
- [ ] every test above, and each broken line was noticed
- [ ] `THIRD-PARTY.md` names whose work it stands on
- [ ] `tools/puck machines` says how one is enrolled, and Puck itself says what it can do there ("what can you do with
      the cycler?")

## What isn't the same for every machine yet

- **Serial.** RS-232, and USB sockets with an FTDI, CH340, PL2303 or CDC chip behind them: most small instruments. The
  stick can't set a baud rate yet, which takes USB control transfers that neither `usb.py` nor the stick passes on.
  `stick/MACHINES.md` has what it takes. It is to be done with the first such machine on the bench, not before.
- **Asked twice, out loud.** An act that can't be taken back is asked about first if its driver has `asks()`, as `puckos.py`
  has: it gives the question, and the act that a yes is for. In a driver without one such an act is on the tab only.
- **"It is done."** Puck tells you on your wrist when a print or a cycler's run ends or stops (`alerts.py`). Another machine
  that runs for hours by itself gets the same once its kind is in `machines.WATCHED`: its `status()` has the words for it
  (`Reading.state`, `job`, `percent`).
- **Guarding, in the stick.** The stick itself looks after one thing, a NanoDrop's lamp. The next machine with something
  as delicate needs the same written as a profile (`stick/MACHINES.md`).
- **Encrypted connections** are there since 1.42.0: `wire.connect(..., tls=True)`, for that one machine, with the old versions
  such machines need. A stick can't send a last word on one (`last`), so it isn't for a machine that has to be made safe.

## The SimpliAmp's sheet

What is known on 2026-12-28 without having asked one. **T**: Thermo says so. **P**: from PyLabRobot, whose driver was
written on a ProFlex and an ATC, relatives of the SimpliAmp; that a SimpliAmp speaks the same is likely, and not known.
**Q**: from qslib, for Thermo's QuantStudio qPCR machines. They speak the same language, word for word where both are known.

| | |
|---|---|
| Machine | Applied Biosystems SimpliAmp Thermal Cycler, 96 × 0.2 mL, three heat zones, 0 to 100 °C (T) |
| Way in | An Ethernet socket, or Thermo's USB Wi-Fi module (T). Text commands over TCP: port 7000 plain, 7443 with TLS 1.0 (P) |
| Known from | Thermo's Fleet Control and InstrumentConnect guides (T); PyLabRobot, MIT (P); qslib, EUPL (Q: read for what the machines say, and nothing copied) |
| How it speaks | Lines that end in a line feed. It greets: `READy -session=… -product=… -version=… -build=…` (Q). A question may have a number in front, and its answer has the same one: `7 TBC:BID?`, `OK 7 …` (Q); without one it repeats the question (P). `ERRor 7 [InsufficientAccess] …` is a no, `NEXT 7` a "wait for it", `MESSage …` comes unasked (Q) |
| To be set on its screen | Settings > Instrument settings > Network connection > Wired/wireless, which also shows its address; and Settings > Instrument settings > Multi-instrument: **Visible**, or it doesn't let itself be controlled (T) |
| Getting in | There are levels: Guest, Observer, which may look at everything, and Controller (Q); `ACC?` says which one a connection has. A QuantStudio can be set to let anybody look (Q). Else a challenge, answered with an HMAC of a secret that is the maker's own (P). The secret isn't written down here nor in Puck's code: whoever enrols one gives it (`secret`), and it is kept with the other machines' keys |
| Is it the right one | The greeting's `-product`. `TBC:BID?` says which block it has: the numbers of the ProFlex's and the ATC's are known, the SimpliAmp's isn't |
| Reads | what runs, how far it is, time gone and time left, the temperatures of block, sample and lid, the last error, whether a block is in it (P) |
| Acts | make a run, write its protocol, start it, stop it, go on from a pause, hold a block or lid temperature, its buzzer (P) |
| **Never left on** | the block and the lid, when they were switched on by themselves, outside a run |
| **Never sent** | anything that isn't in the two lines above; nothing that writes its settings, calibration or files, except the protocol of the run being started |
| **Wears out** | the Peltier elements, by cycling: no act heats or cools it to try something |
| **If Puck goes away** | a run goes on: [a run of hours](#a-run-of-hours). `last` stays empty, and Puck asks how it is when it is back |
| **Never held** | the level Controller, for longer than one act takes. On a QuantStudio a connection that hangs, as after a power cut at the other end, is there until the machine is restarted, and while it is a Controller, Thermo's own software starts no runs (Q). To look, Observer is enough |
| **If its own power goes** | "Auto restart (after power outages)" is all that its specification says (T). Whether the run goes on where it was isn't known yet: tried with an empty run and water, and until then Puck says that it doesn't know |
| **Made to stand** | not known yet: whether anything on it moves by motor, its lid for one, and whether a run can be paused from outside. Its relatives go on from a pause (P) |
| By hand | the plate and the lid: a run is started only after "Is the plate in, and the lid closed?" |
| A right answer | a run of known length, beside a clock, and its log; the block with a thermometer in a well |
| Out loud | "how's the PCR?", "how long left on the cycler?", "is it holding?" first. Stopping a run can't be taken back, so it is on the tab, asked twice. Starting a protocol last, from the tab, by its name |

**It is driven now** (`machines/simpliamp.py`, since 1.42.0): the facts above were confirmed on a real SimpliAmp. It answers
only on 7443 (TLS); login is the HMAC-MD5 challenge, the secret kept with the other machines' keys; reads take Observer, an
act Controller, and the connection is opened for one thing and closed. A run goes on without Puck. `RunProtocol`/`CONTinue`
reply `NEXT` when a run starts and `OK` only when it ends; `OPeration?` is the idle/running word and lags a few seconds. The
block reports three zone temperatures. Diagnostics (every board's firmware/serial/lifespan, rails, TEC, faults, sensors) and
the non-heating self-tests are read through it and kept as a maintenance record (`machines/health.py`). An act is
all-or-nothing (a preheat whose lid took but block didn't is backed off, never left as a silent hot lid); "is a run on?"
is read from two signals, because `OPeration?` lags a few seconds; diagnostics read at Observer, so they don't hold the
touchscreen; and the diagnostic reads are an exact set that can't reach the serial, the secret or the Wi-Fi (hardened in
1.42.1). When a run finishes it is told to your watch, in the background, the way a printer's end is (`machines/alerts.py`,
since 1.43.0): the cycler is one of `machines.WATCHED`, its `status()` reports the run as "printing" to the watcher, and a
tab run/abort posts `started`/`expect` to the watcher through `alerts.on_loop`. The machine's own help confirms it will, at
Controller/Full, flash a board (`TBC:Board*:DOWNLOAD`), write its filesystem (`FILe:WRITe`), reboot and `UPGRade` itself;
Puck's allow-list sends none of these (a test names them). Authoring `.method` protocol files (so they show on the
touchscreen) is still to come.

**How these were first found (which only looked):**

1. Its cable into the stick that is there for it, `pcr` (`tools/puck-stick new pcr --ethernet on`), then switch the cycler
   off and on, with nothing running, then `tools/puck-stick net`. Or into the router, and read its address off its screen.
2. `tools/puck machines knock stick:pcr 7000 7443` (or its address). Does 7000 answer, or only 7443? If it is only that,
   the encrypted connection above comes first.
3. What it says to somebody who hasn't logged in, eight questions at a time. If it lets anybody look, no secret is needed
   for that at all:

       tools/puck machines knock stick:pcr 7000 --ask "1 ACC?" --ask "2 TBC:BID?" --ask "TBC:BID?" --ask "3 TBC1:RUNTitle?" \
           --ask "4 TBC1:RUNProgress?" --ask "5 TBC1:TBC:BlockTemperatures?" --ask "6 HELP?"

   If it doesn't, the login is next, and that is worked out from a challenge, so it takes the driver's own first lines.
4. The answers of those go into a pretend cycler, and the driver is written against that.
5. With nothing running: the stick's plug pulled while Puck is connected to it, and in again. Does the cycler take a new
   connection at once, or only when it has given up on the old one?

Sources: Thermo's
[Fleet Control quick reference](https://documents.thermofisher.com/TFS-Assets/LSG/manuals/100077923_ThermalCyclerFleetSftwre_QR.pdf),
[InstrumentConnect](https://assets.thermofisher.com/TFS-Assets/LSG/manuals/remote_connectivity_with_InstrumentConnect_PI.pdf),
[Connectivity](https://documents.thermofisher.com/TFS-Assets/LSG/manuals/MAN0018431_Connectivity_QR.pdf), and the
[specification](https://www.htds.fr/wp-content/uploads/2023/03/simpliamp-thermal-cycler-spec-sheet.pdf);
[PyLabRobot](https://github.com/PyLabRobot/pylabrobot)'s `thermo_fisher_thermocycler.py`;
[qslib](https://github.com/cgevans/qslib)'s documentation and `qslib-core/src/parser.rs`.
