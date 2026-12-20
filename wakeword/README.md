# Teaching Puck its own wake word

"Hey Puck" is recognised today by MultiNet, a general command recogniser running on the puck. It
works, but barely: every detection this month scored between 0.15 and 0.39 against a threshold of
0.15, and the lowest was 0.1506 — a thousandth above the line. Attempts pile up just under the
threshold, which is why "Hey Puck" from across the room is lost, and why lowering the threshold
only trades misses for the room waking it.

The fix is a model trained on this voice, on this microphone, in this room. That is what this
folder is for.

Everything trains on audio **recorded through the puck's own microphones**. A model trained on
audio from anywhere else learns somebody else's microphone, case, room and codec; the puck's
chain is two microphones behind a metal front, an ES7210 ADC, its echo canceller, and a resample
to 16 kHz, and that is what the model will have to work with on the bench.

## What is here

| | |
|---|---|
| `puck_data.py` | fetch the puck's recordings from the server and say what there is |
| `make_features.py` | augment them and write the feature files the trainer reads |
| `train.py` | train, quantise, and convert to the streaming model the ESP32 would run |
| `microWakeWord/` | upstream ([kahrendt/microWakeWord](https://github.com/kahrendt/microWakeWord)): the model, the feature frontend and the trainer. Not included: clone it here |
| `.venv/` | Python 3.12 with microWakeWord installed, TensorFlow 2.22 among its requirements (TensorFlow does not support Python 3.14). Not included: make it here |

The recordings are not included either: they are your own puck's, on your own server
(`server/data/training` and `server/data/audio`). `puck_data.py` copies them into `recordings/`,
over ssh with `--server HOST` when the server is another machine.

```sh
. .venv/bin/activate
python3 puck_data.py            # what we have
python3 make_features.py        # -> features/
python3 train.py --steps 4000   # -> trained_models/puck/.../stream_state_internal_quant.tflite
```

## How this differs from upstream

Upstream generates its positives with text-to-speech and augments them with downloaded room
impulse responses and noise corpora, to *simulate* a room. Here the recordings are already of
this room, so:

- **positives** are "Hey Puck" as the puck heard it: the guided sessions ("learn my wake word"),
  and every real wake word, which the server now keeps automatically;
- **negatives** are the user's own bench talk — 27 minutes of it, which is exactly what Puck
  hears all day and must not wake to — plus sound-alikes said on purpose;
- **background** for augmentation is the puck's own room recording, not somebody's living room.
  Every measurement Puck makes of the room feeds this: "calibrate room noise" keeps its minute,
  and the microphone calibration keeps the five quiet seconds it measures. A calibration is also
  the only way the false-wakes-per-hour of a model can be measured, so calibrating and collecting
  are the same act;
- **room impulse responses are off**: the recordings contain this room already, and convolving
  them with another room's reverb would teach the model about a room that doesn't exist;
- the **test set is held-out real recordings**, split by utterance before any augmentation, so no
  rendition appears in both training and testing;
- clips where the wake word is followed by more words — the microphone check asks for "Hey Puck,
  can you hear me?" — are kept apart as `trimmable` rather than used as they are: the training
  window keeps the end of a clip, so those would teach the model "can you hear me".

## Where this stands (2026-12-14)

The pipeline runs end to end and produces the on-device model: 47 KB, int8, streaming. What it
does **not** yet produce is a number worth believing.

```
positive       40 clips      0.8 min
negative      576 clips     27.0 min
background      0 clips      0.0 min
```

- **40 positives is far too few.** A first run reported no false rejects at any threshold, which
  is not skill: eight test positives from a handful of sessions are trivially separable from
  bench talk, and augmentation cannot invent renditions that were never said. Forty variants of
  forty clips is still forty ways of saying it. Aim for 150.
- **False accepts per hour cannot be measured at all** (`faph=nan`). That number comes from long
  continuous ambient recordings, and there are none. Without it there is no way to know how often
  the model would wake the puck by itself — the failure that matters most at a bench.

So: more "Hey Puck"s (`learn my wake word`, which asks you to move about as you go), and at least
ten minutes of the room (`record background noise`, ideally with the flow hood running). Both
accrue through ordinary use as well, since every real wake word is now kept.

## Judge it by the right numbers

Two, and both come from real recordings, not augmented ones:

- **false rejects** — how often a real "Hey Puck" is missed;
- **false accepts per hour** — how often something else wakes it.

Then compare against what MultiNet does today using the hearing check already built into Puck
(`wakecheck.py`), which measures attempts that would otherwise leave no trace. A model that wins
on paper and loses on the bench is the thing to guard against.

## Not done yet

Putting a model on the puck. The firmware runs esp-sr (WakeNet and MultiNet); running a
microWakeWord model needs `esp-tflite-micro` and a streaming inference loop beside the existing
front end. That is a firmware project of its own, and not one worth starting until the numbers
above say the model is better than what is there.
