# Puck voice tuner

A web page for making Puck a voice by ear. It runs the model Puck speaks with (Kokoro v1.0) in the browser itself,
so it needs no Puck, no server and no install: open it, turn the dials, hear the result, and save the voice as a
small piece of JSON. That JSON is what gets applied to a real Puck, by `tools/puck-voice apply`, or by whichever
model looks after your Puck (the JSON tells it how).

It is on the web at https://atinygreencell.github.io/Puck/ (this folder, published by
`.github/workflows/pages.yml` whenever it changes), and it works just as well from a copy of this folder.

Nothing you type or make leaves the browser. The page fetches three things from other hosts and sends them
nothing: the model and its voices from Hugging Face, and the runtime and the phonemizer from jsDelivr.

## Using it

Open `index.html`: double-click it, or serve this folder (`python3 -m http.server -d voice-tuner 8777`, then
http://localhost:8777). The first time, the big button fetches the model: 92 MB, checked against its checksum and
kept by the browser, so later visits start by themselves.

- **What to say.** Type a sentence, or pick one of the ready ones. Ctrl+Enter, the Speak button or a tap on Puck
  says it. With "Speaks as you change it" on, every change is spoken as soon as you let go.
- **Start from a voice.** All 28 English voices of the model, each with the pitch it speaks at, and Puck's own
  ready-made voices (its default, TARS, CASE). A name swaps the voice and keeps your shaping; **+** adds it to the
  blend, up to four, each with its own share.
- **Shape it.**
  - *Pitch*, in semitones. The model is asked for a higher or lower melody and renders it itself, so the throat
    stays the same: a deeper voice, not a slowed-down one.
  - *Inflection*, how far the melody moves around the middle of each phrase. 0 % is one note, 100 % the voice's
    own, 200 % twice as lively.
  - *Formant*, in semitones: a bigger or a smaller speaker, at the same pitch.
  - *Speed*, the pace the model is asked for.
- **Tone.** A highpass and up to six bands. Drag a band's dot for where and how much, turn the wheel over it for
  how wide, double click the curve to add one or a dot to remove it.
- **What came out.** The melody of the sentence, dot by dot, and what was measured: the middle pitch, how far the
  melody ranges, words a second, length, brightness. The pitch is read off the model's own pitch curve, not guessed
  from the sound.
- **Hear it plain** says the same sentence in the same blend at the same pace with the shaping left off, to hear
  what the dials have done.

Every control answers to dragging, the wheel and the arrow keys; Shift makes dragging and the wheel finer; an arrow key
moves it by its smallest step, Page Up and Page Down by a tenth of its range; a double click or Home puts it back to
neutral.

## Giving the voice to Puck

"Keep it" shows the voice as JSON. Copy it, or save it as a file. Then either:

```
tools/puck-voice apply my-voice.json            # keeps it and switches Puck to it
tools/puck-voice apply my-voice.json --keep     # keeps it; "change your voice to NAME" switches
```

or give the JSON to the model that looks after your Puck and ask it to apply the voice: the `apply` lines inside
say how, with and without the tool. Puck needs server version 1.16 or later for pitch, inflection and formant (an
older one keeps the voice without them, and the tool says so).

```json
{
  "format": "puck-voice",
  "version": 1,
  "name": "gravel",
  "about": "low and level",
  "engine": "kokoro-v1.0",
  "mix": { "am_onyx": 0.75, "bm_george": 0.25 },
  "speed": 0.9,
  "pitch": -1.5,
  "inflection": 0.8,
  "formant": -0.5,
  "highpass": 65,
  "eq": [{ "f": 200, "g": 2, "w": 1 }],
  "measured": { "text": "Timer set for ten minutes.", "model": "kokoro-v1.0, quantized", "pitch_hz": 81.2,
                "melody_semitones": 4.1, "words_per_second": 2.4, "seconds": 1.9 },
  "made": { "with": "Puck voice tuner", "on": "2026-12-20" },
  "apply": ["...how to give it to Puck, in plain words..."]
}
```

| key | what it is | range |
|---|---|---|
| `mix` | the model's voices and their shares | one to four voices |
| `speed` | the pace the model is asked for | 0.5 to 2 |
| `pitch` | semitones from the voice's own, formants unmoved | -12 to 12 |
| `inflection` | how far the melody moves: 0 a monotone, 1 the voice's own | 0 to 2.5 |
| `formant` | semitones: the size of the speaker, pitch unmoved | -4 to 4 |
| `highpass` | Hz, 0 for none | 0 to 400 |
| `eq` | bands: `f` Hz, `g` dB, `w` octaves wide at half the gain | up to 6; 20 to 11000 Hz, -12 to 12 dB, 0.1 to 4 |

Puck reads `name`, `about`, `engine` and the seven keys of the table (`voices.from_recipe`), and nothing else.
`measured` is there to check Puck against afterwards. "Load a voice" and "Paste one" take the same JSON back, or a
recipe out of Puck's `data/voices.json`, to go on from.

## How it stays true to Puck

A voice made here is only worth applying if Puck then sounds like it. So:

- **The same model.** The "Full" choice is the file Puck's server holds, byte for byte (same SHA-256); the
  "Quantized" one, the default, is the same weights at 8 bits, which is what Puck's own int8 model is. The voices
  are the same numbers (compared: identical). A voice made here and said by Puck's own synthesizer with its int8
  model measured 77.9 Hz and 4.30 s here, 78.3 Hz and 4.30 s there (2026-12-20).
- **Which of the two your Puck is.** Kokoro's two models are not quite the same voice: the quantized one sits 0.2
  to 1 semitone lower than the full one (0.6 on average over eight voices), at the same pace. A Puck set up by
  `tools/install` speaks with the quantized model on its processor, and "Quantized" here is that. A Puck that
  speaks through a graphics card, or on a Tiiny box, takes its melody from the full model: choose "Full" under
  "Runs from" to hear the pitch it will have. What the dials change is the same on both.
- **The same pitch and inflection.** Both are done inside the model: `engines/onnx-patch.js` gives its graph two
  more inputs when it loads, and Puck's `pitchgraph.py` makes the very same edit to its copy. The test compares
  the two results byte for byte.
- **The same formant shift, tone and loudness.** `dsp.js` does what Puck's `speech.py` does; the tests run both on
  the same samples (the tone agrees to a millionth, the formant shift to a five-hundredth of the peak).
- **Nearly the same pronunciation.** Text becomes phonemes with espeak-ng on both sides, with the punctuation kept
  the same way. On 81 varied sentences, 78 come out phoneme for phoneme the same and three differ by one stress
  mark (2026-12-20). The two espeak-ng builds are not the same version, so an unusual word can differ.
- **What Puck offers and no more.** The voices, the ready-made voices and the end of every dial are held to
  Puck's own (`server/tests/test_voice_tuner.py`, which needs Node).

What can still differ: the browser's arithmetic is not the server's, so the waveforms are not sample for sample
the same; and the Tiiny box speaks through its NPU, which is close to the full model but not it.

One thing to know about the formant dial: the shift is the whole sound played faster or slower, made up for in
the pace and the pitch asked of the model. The pitch comes back exactly; the pace comes back within a few
percent, because the model's speed moves in steps (asked to go 1.3 times as fast it goes 1.22 times, asked for
1.4, 1.43). The words a second under "What came out" show what you really got, here and on Puck alike.

## How fast it is

The model runs on the processor (WebAssembly). On a laptop, in Chrome 159:

- four threads: 4.6 s of speech in 2.4 s;
- one thread: about as long as the speech itself.

Changes to the tone cost nothing: they are put on what the model already said.

More than one thread needs the page to be "cross-origin isolated", which takes two response headers. The page
arranges that itself through a small service worker (`sw.js`) wherever one is allowed (any http or https
address); it loads once more through it on the first visit. Opened from disk, or inside a sandboxed frame, there
can be no worker and it runs on one thread.

The graphics card (WebGPU) is not used yet. It is the obvious next step for speed, in `engines/kokoro.js`.

## Hosting it

It is a folder of static files with no build step: put it on any web host and it works. GitHub Pages is where
Puck's own copy lives: `.github/workflows/pages.yml` uploads this folder as the repository's site, as it is.

A host whose pages may not reach other hosts (a sandboxed frame, an offline machine) needs two things:

- **The libraries beside the page.** Copy `ort.wasm.min.js`, `ort-wasm-simd-threaded.mjs` and
  `ort-wasm-simd-threaded.wasm` from the npm package `onnxruntime-web` (1.31.1) and `phonemizer.js` from
  `phonemizer` (1.2.1) into a folder here, and point `VoiceTuner.paths` at them (the first script in
  `index.html`).
- **The model handed over.** When the download fails, the page says so and asks for the files instead: any one
  model file (`kokoro-v1.0.int8.onnx`, `kokoro-v1.0.onnx`, or the Hugging Face names) and `voices-v1.0.bin`.
  They are in `server/models` of a Puck install and at github.com/thewh1teagle/kokoro-onnx/releases
  (`model-files-v1.0`). Choose them or drop them on the page; they stay in that browser.

### On Puck's dashboard

The dashboard's Voice tab (`server/src/puck_server/dash/voice.py`) is this page, served by Puck itself, and it
reaches no other host:

- It sends the page with the headers that isolate it (so no service worker), and a policy that runs WebAssembly
  and nothing from anywhere else.
- In place of the inline block it sends `config.js`, which points `VoiceTuner.paths` at copies of the two libraries
  and gives `VoiceTuner.host`. The server fetches those copies once, from the versions above, and keeps them only
  when their sha256 is the one it pins.
- `VoiceTuner.host` is `{files, has, puck, engine, prefer}`:
  - `files` and `has`: where Puck's own model files are, and which it has.
  - `puck`: Puck's voices API, `/api/v1/voices`.
  - `engine`: the engine Puck speaks with.
  - `prefer`: the model file whose melody Puck's voice follows. That is the full one when a Tiiny box's NPU or a
    graphics card speaks, which is why that model is listed first there.

With a host, the page offers only the models the host has, fetches them from it with the page's own sign-in, and
lists Puck's own voices to start from, yours among them, with the one it speaks with marked. "Give it to Puck"
keeps the voice and switches Puck to it, as `tools/puck-voice apply` does. One of yours that you started from comes
with its name, and is given back in its own place; over any other of yours the button asks for a second press.
Without a host, which is the public page, none of that is there.

## Adding a model

Voice models change quickly, so the page knows nothing about Kokoro. Everything about one model lives in one file
under `engines/`, and the page asks it for sound. To bring in another model, write that file and add one
`<script>` line for it at the end of `index.html`; with two engines loaded a "Model" picker appears.

An engine is an object pushed onto `VoiceTuner.engines`:

```js
(self.VoiceTuner.engines = self.VoiceTuner.engines || []).push({
  id: "my-model-1",              // written into every voice as "engine"
  label: "My model 1",
  about: "One line under the model picker.",
  rate: 22050,                   // samples a second it speaks at
  level: -21.3,                  // the speech level every preview is brought to, in dB

  voices: [{ id: "voice_a", name: "Voice A", group: "English · female", hz: 190 }],   // hz: optional
  presets: [{ name: "plain", about: "as it comes", recipe: { mix: { voice_a: 1 }, speed: 1 } }],   // the first: where the page starts
  models: [{ id: "small", label: "Small", bytes: 60e6, note: "...",
              hosted: ["my-model.onnx"] }],   // the first: the default. hosted: the names a host may serve it under
                                              // (the engine checks what comes against its own hash for each)
  files: ["my-model.onnx"],      // names it takes when a person hands the files over instead
  where: "Where a person can get those files.",

  // What the model itself can be asked for. The page offers a control for each, and greys out what is missing.
  native: { blend: 1, speed: [0.5, 2], pitch: false, inflection: false },

  // Get ready to speak with models[i].id. report("the model") or report({label, done, of}) says how far it is; it
  // throws when another model was chosen meanwhile: let that end the load, and the other is asked for next.
  async load(io, modelId, report) { /* ... */ return { threads: 1 }; },

  // text -> sound. want: { mix: {voiceId: share}, speed, pitch, inflection }; pitch is a factor (1: the voice's own).
  async speak(text, want) {
    return { samples /* Float32Array, silence trimmed */, cutShort: false,
             curve, curveRate, voicedHz /* optional: its own pitch curve in Hz, values a second, and the line under which a frame has no voice */ };
  },
});
```

What the page gives it (`io`):

| | |
|---|---|
| `io.file({label, names, url, bytes, sha256}, report)` | the bytes of a file: handed over under one of `names`, kept from last time, or downloaded (with progress), checked and kept |
| `io.given(name)`, `io.has(name)` | a file a person handed over under that name, or whether there is one |
| `io.script(url)`, `io.module(url)` | load a classic script, or import a module |
| `io.paths` | where the shared libraries are (`VoiceTuner.paths`) |
| `io.hosted(names)` | on a host that holds the model's files (Puck's dashboard): the first of `names` it has, `{name, url}`, or null; `io.hosted` itself is null on the public page |

What the page does for every engine, so an engine never has to: the formant shift, the tone, the loudness, the
measurements, the melody, saving and loading. An engine with a pitch curve gets exact pitch readings; without one
the page works the pitch out from the sound (`dsp.pitch`).

What depends on the model: a model that can't be asked for a pitch gets no pitch or inflection dial, and its
formant dial moves the pitch along with the formants (there is nothing to make up for it with). For a model of
Kokoro's family (StyleTTS 2 as ONNX, where a pitch curve is predicted and then rendered), `VoiceTuner.onnxPatch.
pitchInputs(bytes, nameOfTheCurve, voicedHz)` adds the two inputs the way it does for Kokoro.

Puck itself speaks with Kokoro. A voice's `engine` is checked when it is applied, and one made for another model
is refused: teaching Puck a new model is a change to `server/src/puck_server/speech.py`, not to this page.

## The files

| | |
|---|---|
| `index.html` | the page and its look |
| `tuner.js` | the page's logic: the recipe, the engine's files, speaking, measuring, saving |
| `widgets.js` | Puck's cloud of dots, and the dials, sliders and curves drawn with the same dots |
| `dsp.js` | sound code shared by every engine: tone, formant resampling, loudness, trimming, pitch reading |
| `engines/kokoro.js` | Kokoro v1.0: its files, voices, phonemes and tokens |
| `engines/onnx-patch.js` | gives an ONNX graph its pitch and inflection inputs |
| `sw.js` | the service worker that lets the model use more than one thread |
| `test/run.js` | runs this folder's code for Puck's tests |

Licences of what it loads: Kokoro v1.0, Apache 2.0; ONNX Runtime Web, MIT; phonemizer.js, Apache 2.0, with
espeak-ng inside it, GPL 3.0. None of them is copied into this folder.
