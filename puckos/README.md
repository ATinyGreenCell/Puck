# PuckOS

An instrument's own program, for lab equipment whose maker has moved on: its screens, its protocols, what it does when the
power goes, and its line to [Puck](../server/README.md). One C program with nothing to install, the same source for the
instrument's own processor, for a browser and for the tests.

The first instrument is a thermal cycler, an Applied Biosystems SimpliAmp.

> **It has not run on an instrument yet.** It runs on a block that is reckoned instead of heated, beside a pretend of the
> SimpliAmp's controller that answers as the real one was seen to, and, as the program for its processor, in an emulator.
> What is still to be found out on the real one is [below](#onto-a-simpliamp-one-rung-at-a-time). Read
> [MAKE-IT-YOURS.md](../MAKE-IT-YOURS.md) first, all of it: what you are allowed to do, and what burns.

## What it does

- **Its screens are Puck's**: black, with glowing dots. The 96 wells are 96 dots, coloured by how warm they are.
- **Protocols** with up to 16 stages of 8 steps: cycles, a temperature for each zone of the block, a little more or less
  each cycle (touchdown), slower ramps, a step that waits for you, a last one that keeps it cold. They are written by touch,
  on a drawing of the protocol, or as a few lines of text. It says what is wrong with one before it starts it.
- **A power cut** costs 15 seconds of a step at the most. After a short one the run goes on; after a long one it asks, with
  how long it was and where the run stood, for only you know whether what is in there is still good.
- **A guard** that knows nothing of runs looks at what the block feels like and at what is wanted of it. When the two don't
  go together (a loose sensor, a heater that doesn't heat, one that won't stop) everything goes off, and stays off until
  somebody has looked at the instrument. It comes on top of the instrument's own cut-outs, and in place of none.
- **Every run is written down**: what it was called, when, every pause and by whom, and how it ended.
- **Puck** can say how long it still takes, tell you when it is ready, and start a protocol after you have said that the
  plate is in. Not before somebody lets it in, on the instrument's own screen.

## Try it

```
./build.sh test       # its own tests, with every check the compiler has (15 s)
./build.sh pictures   # all its screens, as pictures
./build.sh web        # in a browser, on a block that isn't there: pull the plug, break a sensor
./build.sh linux && build/puckos keep=/tmp/puckos puck=yes        # as a Linux program without a screen; it says its key
```

`web` and `arm` need a compiler that knows other processors: `uv tool install ziglang`. A browser only takes the page from
a web server: `python3 -m http.server -d build/web`. Started without anything, `puckos` says what it can be told.

With Puck beside it, enrol it as any other machine, and it has a tab and is answered for out loud ("how's the cycler?",
"run colony PCR on the cycler", "pause it"). It asks for the key, which isn't shown:

```
tools/puck machines add cycler --kind puckos --called "the cycler" --address HOST --act
tools/puck machines scopes cycler read,act,start          # start: also a protocol, by voice, once you say that the plate is in
```

## A protocol

is a text that a person can write, and so can a model that is told what this instrument can do:

```
PuckOS protocol 1
name: Colony PCR
folder: Everyday
volume: 25
lid: 105

stage x1
  95 for 5m
stage x30
  95 for 30s
  58 for 30s, -0.5C a cycle from 2
  72 for 1m, speed 50%
stage x1
  72 for 5m
  4 forever
```

`65/60/55 for 30s` gives each zone its own temperature. What can't be is refused in words, with its line: "Line 11: more
each cycle is in C or in s, like "-0.5C a cycle from 2"" is what the first draft of this page got for an answer.

## How it is put together

Each part knows only the ones above it, and none of them the instrument, the screen or the network it is on:

| | |
|---|---|
| `profile` | what an instrument is: its zones, how far it goes, how fast, how much fits in a well |
| `protocol`, `engine` | a protocol, and going through one: ten times a second, "this is felt" and "this is wanted" |
| `guard` | whether those two go together |
| `doer` | who runs the block. There are two: PuckOS itself (`own`), and the controller the instrument came with (`scpi`) |
| `machine` | what happens to a run from its start to its record: pauses, power cuts, faults |
| `library`, `settings`, `files` | what is kept. A file is always the old one or the new one, never half of it |
| `gfx`, `look`, `ui` | drawing, how it looks, and its pages. Only what has changed is drawn again |
| `touch` | from what a touch panel says to a place on the screen: five crosses, once |
| `link`, `tells` | the line to Puck, and what is said on it |
| `thermal` | a block, a lid and a room, reckoned: for the tests and the browser |
| `os` | all of it, for whoever gives it time, a finger and a screen: `platform/linux`, `platform/web.c` |

### Two ways to heat

**Through the controller it came with.** As far as can be told from outside, a SimpliAmp's touchscreen is one program,
and what heats the block is another, which takes its orders as lines of text. PuckOS takes the place of the first: it
writes the protocol in the controller's language, has it run, and shows how it goes. Nothing on the instrument is
changed for that, the maker's own control loops and cut-outs stay in charge, and a run goes on when PuckOS doesn't. It
sends what stands in `src/scpi.c` and nothing else, and nothing there writes firmware, settings or files.

**By itself.** The engine and the guard are there and tested, on the reckoned block. The boards of a SimpliAmp close their
own loops, so what is left for PuckOS is to tell them a temperature and a speed. That is for later: with the lid open, water
in the wells and a thermometer beside it.

### The line to Puck

TCP port 7825. Both prove that they have the key, which never goes over the line, and every line after that carries a seal
made with it and a number: nobody in between can change an order, make one up or say one again. What is said isn't hidden.
Off until somebody touches *Let Puck in*, which shows the key; *Another key* ends what the old one could do. The lines
themselves are in `src/link.h` and `src/tells.h`, short enough to write another program for them in an afternoon
(`tests/on_linux.py` has one in 40 lines).

Puck knows no instrument by itself. Each says what it is, what can be asked of it at this moment, with which settings, and
what it is asking before it starts. So one driver (`machines/puckos.py`) does for all of them.

## Onto a SimpliAmp, one rung at a time

What is known: a small computer with an ARM processor and an old Linux (2.6.35), a colour touchscreen of 8 inches, and
the controller that Puck already talks to from outside. What isn't, yet: how large the screen is in pixels and how they are
laid out (800 × 600 is a guess; PuckOS fits itself to what it finds), what the touch panel is called, whether the
controller answers inside at its plain port, whether something restarts the instrument when its touchscreen program is
quiet, and how a program gets there at all. All of that is in a copy of its files, so:

1. **A copy of all that is on it**, taken from outside, that changes nothing. It stays yours: the maker's software and what
   lets you in are in it. Without it none of the rest.
2. **Read it**, at a desk. The five questions above, answered from its own start-up files.
3. **Try it**, without changing anything on it:

   ```
   puckos keep=/tmp/puckos block=scpi:127.0.0.1:7000 secret=FILE screen=/dev/fb0 aside=THE_ORIGINAL minutes=30
   ```

   `aside` stops the original's screen program, for 30 minutes at the most, and gives PuckOS the screen. Whatever ends
   PuckOS (you, a mistake, one that makes it hang, the time) puts the picture back and lets the original go on where it was.
   It doesn't begin while a run is on. And with everything in `/tmp`, the power switch undoes all of it.
4. **Let it stay**, beside the original, which is still there to go back to.
5. **Its own engine**, on the block with water in it.

`./build.sh arm` makes one file for step 3, that needs nothing on the instrument, however old its Linux is. Its processor has to
be an ARMv7-A with NEON, like the SimpliAmp's Cortex-A8; an older core (ARMv5 arm926, ARMv6 arm1136) stops at the first instruction
it hasn't got. Another ARMv7+NEON core can be named with `CPU=`.

## Another instrument

Begin with a `profile`, and a `doer` for whatever moves or heats in it. If it isn't a thermal cycler, its pages are yours to
write: `gfx`, `look` and `ui_parts` are what they are made of, and `tells` is where it says what can be asked of it. Write a
pretend of it before the first wire, from the numbers of the real one (`thermal.c`, `tests/pretend.h`): it can be broken in
all the ways that nobody would break an instrument in.

## Licences and names

PuckOS is Puck's, under the same licence. Its letters are drawn from [Fredoka](https://github.com/hafontia/Fredoka-One)
(SIL Open Font License 1.1; the licence is beside the fonts of Puck's dashboard). SimpliAmp and Applied Biosystems are
trademarks of their owner, who has nothing to do with this and doesn't endorse it; they are named to say what it is for.
