/* Kokoro v1.0, the model Puck speaks with, as an engine for the tuner.

   Everything that is about this model and no other is in this file: where its files are, its voices, how text
   becomes its tokens, how voices blend, and what it can be asked for itself (a blend, a pace, a pitch and an
   inflection: the last two through the two inputs onnx-patch.js adds). The page around it knows none of that.
   To bring in another model, write a file like this one: README.md, "Adding a model".

   Text is turned into phonemes the way Puck's server does it (espeak-ng, with the punctuation kept as the
   Python phonemizer keeps it), so a sentence is said here as Puck will say it. */
(function (root, factory) {
  const api = factory(root);
  if (typeof module === "object" && module.exports) module.exports = api;
  else {
    const tuner = (root.VoiceTuner = root.VoiceTuner || {});
    (tuner.engines = tuner.engines || []).push(api.engine);
  }
})(typeof self !== "undefined" ? self : globalThis, function (root) {
  "use strict";

  const RATE = 24000;
  const F0 = "/encoder/Reshape_output_0";   // the pitch curve inside the graph, 80 values a second, in Hz
  const CURVE_RATE = 80, VOICED_HZ = 10;
  const MOST_TOKENS = 510;                  // what the model takes at once
  const STYLE = 256, ROWS = 510;            // a voice: one style vector for every length of phrase

  // Pinned to one commit of each repository, and checked against these hashes after the download.
  const HUB = "https://huggingface.co/";
  const ONNX_COMMUNITY = HUB + "onnx-community/Kokoro-82M-v1.0-ONNX/resolve/1939ad2a8e416c0acfeecc08a694d14ef25f2231/";
  const FASTRTC = HUB + "fastrtc/kokoro-onnx/resolve/8d07950c9b6c87ce6809e9bba7bd494336217c2a/";
  const MODELS = [
    { id: "q8", label: "Quantized", bytes: 92361116,
      note: "8-bit weights: a quarter of the download and the quickest in a browser. A Puck set up by tools/install speaks with this model on its processor, and it sits about half a semitone under the full one.",
      names: ["model_quantized.onnx", "kokoro-v1.0.int8.onnx"],
      url: ONNX_COMMUNITY + "onnx/model_quantized.onnx",
      sha256: "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478",
      // From a host that holds Puck's own files (io.hosted: Puck's dashboard): kokoro-onnx's int8 build, which the
      // pitch patch is tested on too (server/tests/test_voice_tuner.py).
      hosted: { "kokoro-v1.0.int8.onnx": { sha256: "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb", bytes: 92361271 } } },
    { id: "full", label: "Full", bytes: 325532387,
      note: "The full model, byte for byte the file Puck's server holds. A Puck that speaks through a graphics card, or on a Tiiny box, takes its melody from this one: choose it to hear the pitch that Puck will have. About twice as slow here.",
      names: ["kokoro-v1.0.onnx", "model.onnx"],
      url: FASTRTC + "kokoro-v1.0.onnx",
      sha256: "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
      hosted: { "kokoro-v1.0.onnx": { sha256: "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5", bytes: 325532387 } } },
  ];
  const VOICES_FILE = "voices-v1.0.bin";    // every voice in one file, as Puck's server holds them
  const VOICES_HOSTED = { sha256: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d", bytes: 28214398 };

  // The 28 English voices, with the middle pitch each speaks at (measured on one sentence, from the model's curve).
  const VOICES = [
    ["af_alloy", 141], ["af_aoede", 177], ["af_bella", 201], ["af_heart", 198], ["af_jessica", 203], ["af_kore", 148],
    ["af_nicole", 151], ["af_nova", 155], ["af_river", 178], ["af_sarah", 195], ["af_sky", 159],
    ["am_adam", 118], ["am_echo", 108], ["am_eric", 144], ["am_fenrir", 126], ["am_liam", 115], ["am_michael", 111],
    ["am_onyx", 90], ["am_puck", 113], ["am_santa", 160],
    ["bf_alice", 209], ["bf_emma", 182], ["bf_isabella", 205], ["bf_lily", 176],
    ["bm_daniel", 122], ["bm_fable", 120], ["bm_george", 145], ["bm_lewis", 101],
  ].map(([id, hz]) => ({
    id, hz, name: id[3].toUpperCase() + id.slice(4),
    group: (id[0] === "a" ? "American" : "British") + (id[1] === "f" ? " · female" : " · male"),
  }));

  // Puck's own ready-made voices (server/src/puck_server/voices.py), as it would list them.
  const PRESETS = [
    { name: "default", about: "what Puck speaks with out of the box",
      recipe: { mix: { af_heart: 1 }, speed: 1.05 } },
    { name: "tars", about: "deep, dry and deadpan",
      recipe: { mix: { am_onyx: 0.75, bm_george: 0.25 }, speed: 0.72, highpass: 65,
                eq: [{ f: 200, g: 2, w: 1.0 }, { f: 2600, g: 3, w: 1.2 }] } },
    { name: "case", about: "soft-spoken and level",
      recipe: { mix: { am_michael: 0.8, am_onyx: 0.2 }, speed: 0.77, highpass: 70,
                eq: [{ f: 2600, g: -2, w: 1.2 }, { f: 5200, g: -3, w: 1.0 }] } },
  ];

  const VOCAB = {";":1,":":2,",":3,".":4,"!":5,"?":6,"—":9,"…":10,"\"":11,"(":12,")":13,"“":14,"”":15," ":16,"̃":17,"ʣ":18,"ʥ":19,"ʦ":20,"ʨ":21,"ᵝ":22,"ꭧ":23,"A":24,"I":25,"O":31,"Q":33,"S":35,"T":36,"W":39,"Y":41,"ᵊ":42,"a":43,"b":44,"c":45,"d":46,"e":47,"f":48,"h":50,"i":51,"j":52,"k":53,"l":54,"m":55,"n":56,"o":57,"p":58,"q":59,"r":60,"s":61,"t":62,"u":63,"v":64,"w":65,"x":66,"y":67,"z":68,"ɑ":69,"ɐ":70,"ɒ":71,"æ":72,"β":75,"ɔ":76,"ɕ":77,"ç":78,"ɖ":80,"ð":81,"ʤ":82,"ə":83,"ɚ":85,"ɛ":86,"ɜ":87,"ɟ":90,"ɡ":92,"ɥ":99,"ɨ":101,"ɪ":102,"ʝ":103,"ɯ":110,"ɰ":111,"ŋ":112,"ɳ":113,"ɲ":114,"ɴ":115,"ø":116,"ɸ":118,"θ":119,"œ":120,"ɹ":123,"ɾ":125,"ɻ":126,"ʁ":128,"ɽ":129,"ʂ":130,"ʃ":131,"ʈ":132,"ʧ":133,"ʊ":135,"ʋ":136,"ʌ":138,"ɣ":139,"ɤ":140,"χ":142,"ʎ":143,"ʒ":147,"ʔ":148,"ˈ":156,"ˌ":157,"ː":158,"ʰ":162,"ʲ":164,"↓":169,"→":171,"↗":172,"↘":173,"ᵻ":177};

  // ---- text to phonemes, as the Python phonemizer (3.6) does it around espeak-ng --------------------------------

  const MARKS = ';:,.!?¡¿—…"«»“”(){}[]', DECIMALS = ",.", INLINE = '"«»“”‘’„‹›()[]{}';
  const inClass = (chars) => [...chars].map((c) => "\\" + c).join("");
  const others = [...MARKS].filter((c) => !DECIMALS.includes(c)).join("");
  // A comma or full stop between two digits is part of a number ("3.5", "1,250"), not punctuation.
  const MARK = new RegExp("(\\s*(?:[" + inClass(others) + "]|(?<![0-9])[" + inClass(DECIMALS) + "]|[" +
                          inClass(DECIMALS) + "](?![0-9]))+\\s*)+", "g");
  const isInline = (mark) => { const m = mark.replace(/\s+/g, ""); return !!m && [...m].every((c) => INLINE.includes(c)); };
  const words = (text) => text.split(" ").filter(Boolean);

  /* The text cut at its punctuation: the pieces to phonemize, and the line as piece numbers and marks in order. */
  function cut(text) {
    const pieces = [], parts = [];
    let at = 0;
    for (const m of text.matchAll(MARK)) {
      if (m.index > at) { parts.push(pieces.length); pieces.push(text.slice(at, m.index)); }
      parts.push(m[0]);
      at = m.index + m[0].length;
    }
    if (at < text.length) { parts.push(pieces.length); pieces.push(text.slice(at)); }
    return { pieces, parts };
  }

  /* Pieces with only quotes or brackets between them are also said as one, so their words keep their context. */
  function groups(parts) {
    const found = [];
    let group = [];
    parts.forEach((part, n) => {
      if (typeof part !== "number") return;
      if (group.length && n >= 2 && parts[n - 2] === group[group.length - 1] && isInline(parts[n - 1])) group.push(part);
      else { if (group.length > 1) found.push(group); group = [part]; }
    });
    if (group.length > 1) found.push(group);
    return found;
  }

  /* A group said as one, cut back into its pieces by counting words; null when the counts don't add up. */
  function inContext(spoken, group, together) {
    const counts = group.map((piece) => words(spoken[piece]).length);
    if (!counts.every(Boolean) || words(together).length !== counts.reduce((a, b) => a + b, 0)) return null;
    const starts = new Set();
    counts.slice(0, -1).reduce((sum, c) => { starts.add(sum + c); return sum + c; }, 0);
    const bits = together.split(" "), cuts = [0];
    let seen = 0;
    bits.forEach((bit, n) => { if (bit) { if (starts.has(seen)) cuts.push(n); seen++; } });
    cuts.push(bits.length);
    return cuts.slice(0, -1).map((from, k) => bits.slice(from, cuts[k + 1]).join(" "));
  }

  /* text -> the model's phonemes. espeak(text) gives the phonemes of a stretch without punctuation, its words a
     space apart. */
  async function phonemes(text, espeak) {
    text = text.trim();
    const { pieces, parts } = cut(text);
    const say = async (piece) => { const said = (await espeak(piece)).trim(); return said ? said + " " : ""; };
    const spoken = [];
    for (const piece of pieces) spoken.push(await say(piece));
    const better = new Map();
    for (const group of groups(parts)) {
      const split = inContext(spoken, group, await say(group.map((piece) => pieces[piece]).join(" ")));
      if (split) group.forEach((piece, k) => better.set(piece, split[k]));
    }
    let out = "", mark = null;
    for (const part of parts) {
      if (typeof part === "string") {
        if (out.endsWith(" ")) out = out.slice(0, -1);
        mark = part;
        out += mark;
      } else {
        const piece = better.has(part) ? better.get(part) : spoken[part];
        if (piece) { out += piece; mark = null; }
      }
    }
    return [...out].filter((c) => c in VOCAB).join("").trim().split(/\s+/).join(" ");
  }

  /* The phonemes as token numbers; at most what the model takes, cut after the last sentence that fits. */
  function tokens(phonemeText) {
    let chars = [...phonemeText];
    let cutShort = false;
    if (chars.length > MOST_TOKENS) {
      cutShort = true;
      let end = MOST_TOKENS;
      for (let i = MOST_TOKENS - 1; i > MOST_TOKENS / 2; i--) if (".!?…".includes(chars[i])) { end = i + 1; break; }
      chars = chars.slice(0, end);
    }
    return { ids: chars.map((c) => VOCAB[c]), cutShort };
  }

  // ---- voices ---------------------------------------------------------------------------------------------------

  /* Every array in a numpy .npz file (a zip of .npy files, stored as they are): {name: Float32Array}. */
  function npz(buffer) {
    const view = new DataView(buffer);
    let end = -1;
    for (let i = buffer.byteLength - 22; i >= Math.max(0, buffer.byteLength - 65557); i--) {
      if (view.getUint32(i, true) === 0x06054b50) { end = i; break; }
    }
    if (end < 0) throw new Error("that isn't a voices file");
    let count = view.getUint16(end + 10, true), at = view.getUint32(end + 16, true);
    if ((count === 0xffff || at === 0xffffffff) && end >= 20 && view.getUint32(end - 20, true) === 0x07064b50) {
      const big = Number(view.getBigUint64(end - 20 + 8, true));     // the zip64 record
      count = Number(view.getBigUint64(big + 32, true));
      at = Number(view.getBigUint64(big + 48, true));
    }
    const text = new TextDecoder();
    const out = {};
    for (let n = 0; n < count; n++) {
      if (view.getUint32(at, true) !== 0x02014b50) throw new Error("that isn't a voices file");
      const method = view.getUint16(at + 10, true);
      let size = view.getUint32(at + 24, true), packed = view.getUint32(at + 20, true), local = view.getUint32(at + 42, true);
      const nameLength = view.getUint16(at + 28, true), extraLength = view.getUint16(at + 30, true);
      const name = text.decode(new Uint8Array(buffer, at + 46, nameLength));
      for (let x = at + 46 + nameLength; x + 4 <= at + 46 + nameLength + extraLength;) {
        const id = view.getUint16(x, true), length = view.getUint16(x + 2, true);
        if (id === 1) {   // zip64: the real numbers, for whichever of the three were too big for their fields
          let y = x + 4;
          if (size === 0xffffffff) { size = Number(view.getBigUint64(y, true)); y += 8; }
          if (packed === 0xffffffff) { packed = Number(view.getBigUint64(y, true)); y += 8; }
          if (local === 0xffffffff) local = Number(view.getBigUint64(y, true));
        }
        x += 4 + length;
      }
      at += 46 + nameLength + extraLength + view.getUint16(at + 32, true);
      if (method !== 0 || !name.endsWith(".npy")) continue;
      const data = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      const header = view.getUint8(data + 6) >= 2 ? [view.getUint32(data + 8, true), 12] : [view.getUint16(data + 8, true), 10];
      const about = text.decode(new Uint8Array(buffer, data + header[1], header[0]));
      if (!/'descr':\s*'<f4'/.test(about) || /'fortran_order':\s*True/.test(about)) continue;
      const from = data + header[1] + header[0];
      out[name.slice(0, -4)] = new Float32Array(buffer.slice(from, data + size));
    }
    return out;
  }

  /* The style vector for a phrase of `length` tokens: each voice's own for that length, weighted. */
  function style(mix, length, voiceData) {
    const row = Math.min(Math.max(length, 1), ROWS) - 1, out = new Float32Array(STYLE);
    let total = 0;
    for (const weight of Object.values(mix)) total += weight;
    for (const [id, weight] of Object.entries(mix)) {
      const data = voiceData[id];
      for (let i = 0; i < STYLE; i++) out[i] += (weight / total) * data[row * STYLE + i];
    }
    return out;
  }

  // ---- the engine -----------------------------------------------------------------------------------------------

  const voiceData = {};          // id -> Float32Array(510 * 256)
  let session = null, ort = null, espeak = null, tokensName = "tokens", io = null, loaded = null, hostVoices = null;

  /* Get ready to speak. io: what the page gives an engine (README.md): io.file() for bytes, io.script() and
     io.module() for code, io.paths for where the libraries are. model: an id from `models`. */
  async function load(pageIo, model, report) {
    io = pageIo;
    const choice = MODELS.find((m) => m.id === model) || MODELS[0];
    if (!ort) {
      report("the runtime");
      await io.script(io.paths.ort + "ort.wasm.min.js");
      ort = root.ort;
      ort.env.wasm.wasmPaths = io.paths.ort;
      // In a worker of its own, so the page stays alive while the model thinks (io.paths.proxy = false: not).
      ort.env.wasm.proxy = io.paths.proxy !== false;
    }
    if (!espeak) {
      report("the phonemizer");
      const mod = await io.module(io.paths.phonemizer);
      // This build of espeak-ng writes the vowel of "four" and "more" as oː where Puck's (1.52) writes ɔː: put back,
      // 78 of 81 test sentences come out the same phoneme for phoneme, and the other three differ by one stress mark.
      espeak = async (text) => {
        try { return (await mod.phonemize(text, "en-us")).join(" ").replaceAll("oːɹ", "ɔːɹ"); } catch (e) { return ""; }
      };
    }
    if (loaded !== choice.id) {
      // From the host the page is on, when it holds one of this model's files (checked against this file's hash);
      // otherwise from Hugging Face.
      const here = io.hosted ? io.hosted(Object.keys(choice.hosted || {})) : null;
      const from = here ? { url: here.url, bytes: choice.hosted[here.name].bytes, sha256: choice.hosted[here.name].sha256 }
                        : { url: choice.url, bytes: choice.bytes, sha256: choice.sha256 };
      const bytes = await io.file({ label: "Kokoro v1.0, " + choice.label.toLowerCase(), names: choice.names, ...from }, report);
      report("the model");
      const patched = root.VoiceTuner.onnxPatch.pitchInputs(new Uint8Array(bytes), F0, VOICED_HZ);
      const next = await ort.InferenceSession.create(patched, { executionProviders: ["wasm"], graphOptimizationLevel: "all" });
      if (session && session.release) session.release().catch(() => {});
      session = next;
      tokensName = session.inputNames.includes("input_ids") ? "input_ids" : "tokens";
      loaded = choice.id;
    }
    return { model: choice.id, threads: ort.env.wasm.numThreads || 1 };
  }

  async function voice(id) {
    if (voiceData[id]) return voiceData[id];
    if (!VOICES.some((v) => v.id === id)) throw new Error(id + " isn't one of Kokoro's English voices");
    const all = await io.given(VOICES_FILE);          // Puck's own file, if the person handed it over
    if (all) Object.assign(voiceData, npz(all));
    const here = !voiceData[id] && io.hosted ? io.hosted([VOICES_FILE]) : null;
    if (here) {     // ...or the host the page is on holds it: every voice at once, fetched once for a blend of four
      hostVoices = hostVoices || io.file({ label: "Puck's voices", names: [VOICES_FILE], url: here.url, ...VOICES_HOSTED })
        .then((bytes) => { Object.assign(voiceData, npz(bytes)); });
      try { await hostVoices; } catch (e) { hostVoices = null; throw e; }
    }
    if (!voiceData[id]) {
      const bytes = await io.file({ label: "the voice " + id, names: [id + ".bin"], url: ONNX_COMMUNITY + "voices/" + id + ".bin",
                                    bytes: ROWS * STYLE * 4 });
      voiceData[id] = new Float32Array(bytes.slice(0));
    }
    if (voiceData[id].length !== ROWS * STYLE) throw new Error("the voice " + id + " isn't the size it should be");
    return voiceData[id];
  }

  /* text -> sound, as the model itself makes it. want: {mix: {voice: weight}, speed, pitch, inflection}, the pitch
     as a factor (1: the voice's own). Gives the samples (silence trimmed off the ends), and the pitch curve the
     model rendered. */
  async function speak(text, want) {
    const said = await phonemes(text, espeak);
    const { ids, cutShort } = tokens(said);
    if (!ids.length) throw new Error("there is nothing in that to say");
    for (const id of Object.keys(want.mix)) await voice(id);
    const one = (value) => new ort.Tensor("float32", Float32Array.from([value]), [1]);
    const out = await session.run({
      [tokensName]: new ort.Tensor("int64", BigInt64Array.from([0, ...ids, 0].map(BigInt)), [1, ids.length + 2]),
      style: new ort.Tensor("float32", style(want.mix, ids.length, voiceData), [1, STYLE]),
      speed: one(want.speed), pitch: one(want.pitch), inflection: one(want.inflection),
    });
    const sound = out[session.outputNames[0]].data;
    return { samples: Float32Array.from(root.VoiceTuner.dsp.trim(sound).samples), curve: Float32Array.from(out[F0].data),
             curveRate: CURVE_RATE, voicedHz: VOICED_HZ, phonemes: said, cutShort };
  }

  const engine = {
    id: "kokoro-v1.0",
    label: "Kokoro v1.0",
    about: "The model Puck speaks with: 82 million parameters, 28 English voices.",
    rate: RATE,
    level: -21.3,     // the speech level of Puck's default voice, which it brings every voice to
    voices: VOICES,
    presets: PRESETS,
    models: MODELS.map(({ id, label, note, bytes, hosted }) => ({ id, label, note, bytes, hosted: Object.keys(hosted || {}) })),
    files: [...MODELS.flatMap((m) => m.names), VOICES_FILE],   // what may be handed over instead of downloaded
    where: "They are in server/models of a Puck install, and at github.com/thewh1teagle/kokoro-onnx/releases (model-files-v1.0).",
    native: { blend: 4, speed: [0.5, 2.0], pitch: true, inflection: true },
    load, speak,
  };

  return { engine, phonemes, tokens, npz, style, cut, groups, VOCAB, VOICES, F0 };
});
