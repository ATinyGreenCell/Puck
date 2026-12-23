/* The tuner itself: the page around whichever engine is speaking.

   A voice here is a recipe, the same one Puck keeps (server/src/puck_server/voices.py):
     mix         {voice: weight}: which of the model's voices, blended
     speed       the pace the model is asked for
     pitch       semitones from the voice's own, formants left alone        } done by the model, where it can
     inflection  how far the melody moves (0: one note, 1: its own, 2: twice) }
     formant     semitones: the size of the speaker, pitch left alone       } done here, after the model:
     highpass    Hz, and eq [{f Hz, g dB, w octaves}]: the tone             } any engine gets these

   The formant shift is the whole sound played faster or slower (dsp.resample), made up for in the pace and the
   pitch asked of the model, so only the formants move. Then the tone, then the loudness every voice is brought to.
   That is the order Puck's speech.py does it in.

   An engine (engines/kokoro.js, and README.md "Adding a model") knows its model; this file knows none. */
(function () {
  "use strict";
  const T = window.VoiceTuner, dsp = T.dsp, W = T.widgets;
  // A host that holds Puck's own files (Puck's dashboard, voice-tuner/README.md "On Puck's dashboard"): the models
  // it has, and nothing fetched from anywhere else.
  const HOST = T.host && Array.isArray(T.host.has) ? T.host : null;
  if (HOST) for (const e of T.engines) {
    const here = e.models.filter((m) => (m.hosted || []).some((name) => HOST.has.includes(name)));
    if (here.length) e.models = here;
    // The one the Puck it is on speaks like, first (and so the one used, unless another was chosen here before)
    const i = e.models.findIndex((m) => (m.hosted || []).includes(HOST.prefer));
    if (i >= 0) e.models = [{ ...e.models[i], note: "What this Puck sounds like. " + (e.models[i].note || "") },
                            ...e.models.filter((_, j) => j !== i)];
  }
  const $ = (id) => document.getElementById(id);
  const clamp = (x, low, high) => Math.min(high, Math.max(low, x));
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };

  const LIMITS = { speed: [0.5, 2, 2], pitch: [-12, 12, 1], inflection: [0, 2.5, 2], formant: [-4, 4, 1], highpass: [0, 400, 0] };
  const NEUTRAL = { speed: 1, pitch: 0, inflection: 1, formant: 0, highpass: 0 };
  const MOST_BANDS = 6;
  const PHRASES = [
    ["Lab", "Everything's fine here. The gel is running, and the timer has twelve minutes left."],
    ["Morning", "Good morning. It's seven thirty, and you have three things on your list."],
    ["Timer", "Timer set for ten minutes."],
    ["Question", "I couldn't find that in your notes. Do you want me to look it up?"],
    ["Steps", "Add fifty microliters of buffer, mix gently, and incubate at thirty seven degrees for one hour."],
    ["Dry", "That's the third time you've asked. The answer is still forty two."],
    ["Numbers", "It's 4:15 on Tuesday. That's 3.5 milliliters at 250 rpm."],
    ["Pangram", "The quick brown fox jumps over the lazy dog."],
  ];
  const SAVED = "voice-tuner/1";

  // ---- state --------------------------------------------------------------------------------------------------

  let engine = T.engines[0], model = engine.models[0].id;
  let recipe = fresh(engine.presets[0].recipe);      // weights in the mix are as the sliders have them, not normalized
  let voiceName = "", voiceAbout = "";
  let came = "", mine = "";       // the name that came with the voice this one was started from; and which of this Puck's own voices this one is
  let ready = false, loading = null, busy = false, again = false, auto = true, last = null, band = -1;
  let saying = Promise.resolve();                      // what the model was asked to say last
  const made = new Map();                              // what the model said lately: nothing is made twice
  const given = new Map();                             // files handed over instead of downloaded: name -> Blob

  function fresh(r) {
    const mix = {};
    for (const [id, weight] of Object.entries(r.mix || {})) mix[id] = Math.round(weight * 100);
    return { mix, speed: r.speed === undefined ? 1 : r.speed, pitch: r.pitch || 0, inflection: r.inflection === undefined ? 1 : r.inflection,
             formant: r.formant || 0, highpass: r.highpass || 0, eq: (r.eq || []).map((b) => ({ f: b.f, g: b.g, w: b.w === undefined ? 1 : b.w })) };
  }

  /* The mix as Puck writes it: weights that add up to 1, the largest first. */
  function shares(mix) {
    const total = Object.values(mix).reduce((a, b) => a + b, 0) || 1;
    return Object.fromEntries(Object.entries(mix).filter(([, w]) => w > 0).sort((a, b) => b[1] - a[1])
      .map(([id, w]) => [id, Math.round(w / total * 1000) / 1000]));
  }

  /* A name as Puck keeps it. */
  const plain = (name) => name.trim().toLowerCase().split(/\s+/).join(" ");

  /* Started from another voice, one of this Puck's own (yours) or not. A name that came with the voice before goes
     with it: it stayed, and "Give it to Puck" then put the new voice in that one's place, for good (2026-12-22). One
     that was typed for a voice still to be made stays. */
  function startedFrom(name, about, yours) {
    if (name || (came && plain(voiceName) === came)) {
      voiceName = $("name").value = name; voiceAbout = $("about").value = about;
    }
    came = plain(name); mine = yours ? came : "";
    unask();
  }

  // ---- what an engine is given --------------------------------------------------------------------------------

  const store = {     // the browser's own storage for big files; anything may fail, and then there is none
    open() {
      return this.db || (this.db = new Promise((ok, no) => {
        const r = indexedDB.open("voice-tuner", 1);
        r.onupgradeneeded = () => r.result.createObjectStore("files");
        r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error);
      }));
    },
    async get(key) {
      try {
        const db = await this.open();
        return await new Promise((ok, no) => { const r = db.transaction("files").objectStore("files").get(key); r.onsuccess = () => ok(r.result || null); r.onerror = () => no(r.error); });
      } catch (e) { return null; }
    },
    async put(key, blob) {
      try {
        const db = await this.open();
        await new Promise((ok, no) => { const t = db.transaction("files", "readwrite"); t.objectStore("files").put(blob, key); t.oncomplete = ok; t.onerror = () => no(t.error); });
      } catch (e) { /* no room, or no storage here: it is fetched again next time */ }
    },
  };

  async function sha256(buffer) {
    if (!(window.crypto && crypto.subtle)) return null;
    return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", buffer))).map((b) => b.toString(16).padStart(2, "0")).join("");
  }

  class Blocked extends Error {}       // the file can't be had from here: the person hands it over instead

  const sameHost = (url) => new URL(url, location.href).origin === location.origin;
  const io = {
    paths: T.paths,
    /* The first of these files the host the page is on holds, {name, url}, or null (not on a host). */
    hosted: HOST ? (names) => {
      const name = names.find((n) => HOST.has.includes(n));
      return name ? { name, url: HOST.files + encodeURIComponent(name) } : null;
    } : null,
    script(url) {
      return new Promise((ok, no) => {
        const s = document.createElement("script");
        s.src = url; s.crossOrigin = "anonymous";
        s.onload = ok; s.onerror = () => no(new Error("The runtime couldn't be loaded from " + new URL(url, location.href).host + ". This page needs that host, or its own copy of the runtime (README.md, \"Hosting it\")."));
        document.head.append(s);
      });
    },
    async module(url) {
      try { return await import(url); }
      catch (e) { throw new Error("The phonemizer couldn't be loaded from " + new URL(url, location.href).host + ". This page needs that host, or its own copy (README.md, \"Hosting it\")."); }
    },
    /* A file somebody handed over under this name, or null. */
    async given(name) {
      const blob = given.get(name) || await store.get("given:" + name);
      return blob ? blob.arrayBuffer() : null;
    },
    async has(name) { return given.has(name) || !!(await store.get("given:" + name)); },
    /* The bytes of a file: handed over (under any of spec.names), kept from last time, or downloaded and kept.
       report({label, done, of}) as a download goes. */
    async file(spec, report) {
      for (const name of spec.names) { const bytes = await io.given(name); if (bytes) return bytes; }
      const kept = await store.get(spec.url);
      if (kept && (!spec.bytes || kept.size === spec.bytes)) return kept.arrayBuffer();
      let response;
      // (another host is sent nothing of ours; this page's own host is sent what signs the page in)
      try { response = await fetch(spec.url, { credentials: sameHost(spec.url) ? "same-origin" : "omit" }); } catch (e) { throw new Blocked(spec.label + " couldn't be downloaded"); }
      if (!response.ok) throw new Blocked(spec.label + " couldn't be downloaded (the host said " + response.status + ")");
      const of = spec.bytes || Number(response.headers.get("content-length")) || 0, chunks = [];
      let done = 0;
      try {
        for (const reader = response.body.getReader(); ;) {
          const { value, done: end } = await reader.read();
          if (end) break;
          chunks.push(value); done += value.length;
          if (report && of > 4e6) report({ label: spec.label, done, of });
        }
      } catch (e) { throw new Blocked(spec.label + ": the download stopped partway"); }
      const blob = new Blob(chunks), bytes = await blob.arrayBuffer();
      if (spec.sha256) {
        const sum = await sha256(bytes);
        if (sum && sum !== spec.sha256) throw new Error(spec.label + " isn't the file it should be (its checksum is wrong): not used");
      }
      store.put(spec.url, blob);
      return bytes;
    },
  };

  // ---- saying things ------------------------------------------------------------------------------------------

  function status(text, kind) { const s = $("status"); s.textContent = text; s.className = kind || ""; }

  function megabytes(n) { return Math.round(n / 1e6) + " MB"; }

  /* The engine ready to speak with the chosen model. Once; a second caller waits for the first. When another is chosen
     while one is on its way, that one is given up and the one chosen comes next: the first spoke, under the other's
     name (2026-12-22). */
  function boot() {
    if (ready) return Promise.resolve();
    if (loading) return loading;
    cloud.mood = "loading";
    loading = (async () => {
      try {
        let info, on, chosen;
        do {
          on = engine; const which = model;
          chosen = () => on === engine && which === model;
          try {
            await saying.catch(() => {});     // (an engine holds one model: what is being said is said first)
            info = await on.load(io, which, (what) => {
              if (!chosen()) throw new Error("another model was chosen");
              status(typeof what === "string" ? "Getting " + what + "…" : "Getting " + what.label + ": " + megabytes(what.done) + " of " + megabytes(what.of));
            });
          } catch (e) { if (chosen()) throw e; }
        } while (!chosen());
        ready = true;
        store.put("has:" + engine.id + ":" + model, new Blob(["1"]));     // the next visit gets ready without asking
        $("files").hidden = true;
        const threads = info && info.threads > 1 ? ", on " + info.threads + " threads" : "";
        status("Ready: " + engine.label + ", " + (engine.models.find((m) => m.id === model) || {}).label.toLowerCase() + threads + ".");
        cloud.mood = "idle";
        $("speak").textContent = "Speak";
      } catch (e) {
        cloud.mood = "error";
        if (e instanceof Blocked) askForFiles(e.message);
        else status(String(e.message || e), "bad");
        throw e;
      } finally { loading = null; }
    })();
    return loading;
  }

  function askForFiles(why) {
    status(why + ".", "bad");
    $("files-why").textContent = "This page can't reach the model's files from here (" + why + "). It can use your own copies instead. Any one model file and the voices file will do:";
    const list = $("files-list");
    list.innerHTML = "";
    for (const name of engine.files) list.append(el("li", "", name));
    if (engine.where) list.append(el("li", "", engine.where));
    $("files").hidden = false;
  }

  /* What the engine is asked for, for this recipe: the formant shift is made up for in its pace and its pitch. */
  function asked(r) {
    const ratio = Math.pow(2, r.formant / 12), [slow, fast] = engine.native.speed || [1, 1];
    return { ratio, want: { mix: shares(r.mix), speed: clamp(r.speed / ratio, slow, fast),
                            pitch: engine.native.pitch ? Math.pow(2, r.pitch / 12) / ratio : 1,
                            inflection: engine.native.inflection ? r.inflection : 1 } };
  }

  /* Everything about a recipe that changes the sound: two recipes with the same one sound the same. */
  function soundOf(r) { return JSON.stringify([asked(r).want, r.formant, r.highpass, r.eq]); }

  /* text in the voice `r`: the samples, and what was measured of them. */
  async function make(r, text) {
    const { ratio, want } = asked(r), key = JSON.stringify([engine.id, model, text, want]);
    const by = engine.id + ", " + ((engine.models.find((m) => m.id === model) || {}).label || model).toLowerCase();   // (another may be chosen meanwhile)
    const began = performance.now();
    let said = made.get(key);
    if (!said) {
      said = await (saying = engine.speak(text, want));
      made.set(key, said);
      if (made.size > 8) made.delete(made.keys().next().value);
    }
    const shaped = dsp.tone(dsp.resample(said.samples, ratio), engine.rate, r.highpass, r.eq);
    const out = dsp.match(shaped, engine.level);
    const seconds = out.samples.length / engine.rate, words = text.trim().split(/\s+/).filter(Boolean).length;
    // The pitch: read off the model's own curve where it gives one (and moved with the formant shift, as the sound
    // was), otherwise worked out from the sound.
    const pitch = said.curve ? dsp.curvePitch(said.curve, said.voicedHz, ratio) : dsp.pitch(out.samples, engine.rate);
    const melody = said.curve ? Float32Array.from(said.curve, (hz) => (hz > said.voicedHz ? hz * ratio : 0)) : new Float32Array(0);
    return { samples: out.samples, seconds, melody, text, cutShort: said.cutShort, sound: soundOf(r),
             model: by, took: (performance.now() - began) / 1000,
             numbers: { pitch, wordsPerSecond: words / seconds, seconds, tilt: dsp.tilt(out.samples, engine.rate), gainDb: out.gainDb } };
  }

  let audio = null, analyser = null, playing = null;

  /* The sound system, which a browser only starts from a tap or a key: so this is called from those. */
  function wake() {
    try {
      if (!audio) {
        audio = new (window.AudioContext || window.webkitAudioContext)();
        analyser = audio.createAnalyser(); analyser.fftSize = 1024;
        analyser.connect(audio.destination);
      }
      if (audio.state === "suspended") audio.resume().catch(() => {});
    } catch (e) { audio = null; }
  }

  function hush() {
    if (playing) { try { playing.source.onended = null; playing.source.stop(); } catch (e) { /* already over */ } }
    playing = null; melody.at = -1;
    if (cloud.mood === "speaking") cloud.mood = "idle";
  }

  function play(clip) {
    hush();
    if (!audio) { status("Tap Speak to hear it: the browser wants a tap before any sound.", "warm"); return; }
    const buffer = audio.createBuffer(1, clip.samples.length, engine.rate);
    buffer.copyToChannel(clip.samples, 0);
    const source = audio.createBufferSource();
    source.buffer = buffer; source.connect(analyser);
    source.onended = () => { if (playing && playing.source === source) { playing = null; melody.at = -1; melody.draw(); cloud.mood = "idle"; cloud.level = 0; } };
    source.start();
    playing = { source, from: audio.currentTime, seconds: clip.seconds };
    cloud.mood = "speaking";
  }

  /* Say the sentence in the voice as it stands (or in `other`, to compare), and show what came out. While one is
     being made, a newer request waits and only the newest is made next. */
  async function speak(other) {
    const text = $("text").value.trim();
    if (!text) { status("There is nothing to say yet: type a sentence.", "warm"); return; }
    if (busy) { if (!other) again = true; return; }
    busy = true;
    try {
      let clip;
      do {
        again = false;
        await boot();
        hush(); cloud.mood = "thinking"; status(other ? "Thinking (the plain voice)…" : "Thinking…");
        clip = await make(other || recipe, $("text").value.trim());
      } while (again && !other);
      if (!other) { last = clip; showNumbers(clip); showJson(); }
      melody.show({ hz: clip.melody, seconds: clip.seconds });
      $("took").textContent = clip.seconds.toFixed(1) + " s of sound, made in " + clip.took.toFixed(1) + " s" + (clip.cutShort ? " (the text was too long: cut after a sentence)" : "");
      status(other ? "That was the blend left plain." : "");
      cloud.mood = "idle";
      play(clip);
    } catch (e) {
      if (!(e instanceof Blocked)) { status(String(e.message || e), "bad"); cloud.mood = "error"; }
    } finally { busy = false; }
  }

  /* Something about the voice changed: keep it, show it, and say it if that is wanted. (When only the tone or the
     formant's own part changed, the model isn't asked again: make() still has what it said.) */
  function changed() {
    keep(); showJson(); paintVoices();
    if (auto && (ready || last)) speak();
  }

  // ---- the page -----------------------------------------------------------------------------------------------

  const cloud = new W.Cloud($("puck"));
  const melody = new W.Melody($("melody"));
  const dials = {};
  let tone = null;

  function buildDials() {
    const host = $("dials");
    host.innerHTML = "";
    const signed = (v) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1);
    const specs = [
      ["pitch", "Pitch", { step: 0.1, unit: "st", format: signed, wheel: 5, can: engine.native.pitch,
                           note: "Higher or lower. The throat stays the same.", hint: "Semitones from the voice's own pitch. Formants are left where they are." }],
      ["inflection", "Inflection", { step: 0.05, unit: "%", format: (v) => String(Math.round(v * 100)), wheel: 2, can: engine.native.inflection,
                                     note: "One note, to twice as lively.", hint: "How far the melody moves around the middle of each phrase. 0 is a monotone, 100 the voice's own." }],
      ["formant", "Formant", { step: 0.1, unit: "st", format: signed, wheel: 5, can: true,
                               note: engine.native.pitch ? "A bigger or a smaller speaker. The pitch stays." : "A bigger or a smaller speaker. The pitch moves with it: this model can't hold it.",
                               hint: "Semitones the formants are moved by. The pace can drift a few percent at the ends: the model's speed moves in steps." }],
      ["speed", "Speed", { step: 0.01, unit: "×", format: (v) => v.toFixed(2), wheel: 5, can: !!engine.native.speed,
                           note: "The pace it is asked for.", hint: "The model's own pace setting, as Puck's voices have it." }],
    ];
    for (const [key, label, o] of specs) {
      const box = el("div");
      dials[key] = new W.Dial(box, {
        label, min: LIMITS[key][0], max: LIMITS[key][1], step: o.step, value: recipe[key], neutral: NEUTRAL[key], unit: o.unit,
        format: o.format, wheel: o.wheel, hint: o.hint + " Drag, turn the wheel, or use the arrow keys; double click for neutral.",
        onInput: (v) => { recipe[key] = v; showJson(); }, onChange: () => changed(),
      });
      box.append(el("div", "dial-note", o.can ? o.note : "This model can't be asked for it."));
      if (!o.can) { box.style.opacity = 0.35; box.style.pointerEvents = "none"; }
      host.append(box);
    }
    const hp = $("highpass");
    hp.innerHTML = "";
    dials.highpass = new W.Dial(hp, {
      label: "Highpass", min: 0, max: 400, step: 5, value: recipe.highpass, neutral: 0, unit: "Hz", format: (v) => (v ? String(v) : "off"),
      hint: "Takes out what is below this frequency: rumble and boom. Too high thins the voice.",
      onInput: (v) => { recipe.highpass = v; if (tone) tone.draw(); showJson(); }, onChange: () => changed(),
    });
  }

  function buildTone() {
    tone = new W.Tone($("curve"), {
      most: MOST_BANDS, bands: () => recipe.eq, gain: (hz) => dsp.toneGain(hz, recipe.highpass, recipe.eq),
      onInput: () => { showBand(); showJson(); }, onChange: () => changed(), onChoose: (k) => { band = k; showBand(); },
    });
    $("band-add").onclick = () => {
      if (recipe.eq.length >= MOST_BANDS) return;
      const free = [2600, 200, 5200, 800, 120, 9000].find((f) => !recipe.eq.some((b) => Math.abs(Math.log2(b.f / f)) < 0.4)) || 1000;
      recipe.eq.push({ f: free, g: 3, w: 1 });
      band = tone.chosen = recipe.eq.length - 1; tone.draw(); showBand(); changed();
    };
    $("band-remove").onclick = () => { if (band < 0) return; recipe.eq.splice(band, 1); band = tone.chosen = -1; tone.draw(); showBand(); changed(); };
    $("tone-flat").onclick = () => { recipe.eq = []; recipe.highpass = 0; dials.highpass.set(0, true); band = tone.chosen = -1; tone.draw(); showBand(); changed(); };
  }

  function showBand() {
    const b = recipe.eq[band];
    $("band").textContent = b ? (b.f >= 1000 ? (b.f / 1000).toFixed(b.f % 1000 ? 1 : 0) + " kHz" : b.f + " Hz") + "  " + (b.g > 0 ? "+" : "") + b.g.toFixed(1) + " dB  " + b.w.toFixed(2) + " oct wide"
      : recipe.eq.length ? "Drag a dot. The wheel over it sets its width." : "Flat. Double click the curve, or add a band.";
    $("band-remove").disabled = !b;
    $("band-add").disabled = recipe.eq.length >= MOST_BANDS;
  }

  function buildVoices() {
    const presets = $("presets");
    presets.innerHTML = "";
    for (const p of engine.presets || []) {
      const b = el("button", p.now ? "now" : "", p.name === "default" ? "Puck's default" : p.name.toUpperCase());
      b.title = p.about + (p.now ? " (Puck speaks with it now)" : "");
      const yours = p.builtin === false;
      b.onclick = () => { adopt(Object.assign({ engine: engine.id }, p.recipe, yours ? { name: p.name, about: p.about } : {}), yours); cloud.kick(); };
      presets.append(b);
    }
    const gallery = $("gallery");
    gallery.innerHTML = "";
    const groups = new Map();
    for (const v of engine.voices) { if (!groups.has(v.group)) groups.set(v.group, []); groups.get(v.group).push(v); }
    for (const [group, list] of groups) {
      gallery.append(el("div", "group", group));
      const row = el("div", "voices");
      for (const v of list) {
        const chip = el("span", "voice"); chip.dataset.id = v.id;
        const pick = el("button", "", v.name);
        pick.title = v.id + ": swap the blend for this voice and keep the shaping";
        if (v.hz) pick.append(el("span", "hz", v.hz + " Hz"));
        pick.onclick = () => { recipe.mix = { [v.id]: 100 }; buildBlend(); cloud.kick(0.6); changed(); };
        const add = el("button", "add", "+");
        add.title = "Add " + v.name + " to the blend";
        add.setAttribute("aria-label", "Add " + v.name + " to the blend");
        add.onclick = () => {
          if (v.id in recipe.mix) return;
          if (Object.keys(recipe.mix).length >= (engine.native.blend || 1)) { status("A blend holds " + engine.native.blend + " voices: take one out first.", "warm"); return; }
          recipe.mix[v.id] = 50; buildBlend(); cloud.kick(0.6); changed();
        };
        chip.append(pick, add);
        row.append(chip);
      }
      gallery.append(row);
    }
    paintVoices();
  }

  function paintVoices() {
    for (const chip of document.querySelectorAll(".voice")) chip.classList.toggle("in", chip.dataset.id in recipe.mix);
  }

  function buildBlend() {
    const host = $("blend");
    host.innerHTML = "";
    const ids = Object.keys(recipe.mix), names = Object.fromEntries(engine.voices.map((v) => [v.id, v.name]));
    const shareOf = (id) => Math.round(100 * recipe.mix[id] / (Object.values(recipe.mix).reduce((a, b) => a + b, 0) || 1)) + "%";
    const parts = {};
    for (const id of ids) {
      const part = el("div", "part");
      const share = el("span", "share", shareOf(id));
      part.append(el("span", "who", names[id] || id));
      const holder = el("div");
      new W.Slider(holder, { label: "How much " + (names[id] || id), min: 1, max: 100, step: 1, value: recipe.mix[id], neutral: 50,
        onInput: (v) => { recipe.mix[id] = v; for (const other of ids) parts[other].textContent = shareOf(other); showJson(); },
        onChange: () => changed() });
      part.append(holder, share);
      const out = el("button", "small", "×");
      out.title = "Take " + (names[id] || id) + " out of the blend"; out.setAttribute("aria-label", out.title);
      out.disabled = ids.length < 2;
      out.onclick = () => { delete recipe.mix[id]; buildBlend(); changed(); };
      part.append(out);
      parts[id] = share;
      host.append(part);
    }
    if (ids.length < 2) host.append(el("p", "hint", "One voice. Add another with a + to blend them."));
    paintVoices();
  }

  const NOTES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
  function note(hz) { const n = Math.round(12 * Math.log2(hz / 440)) + 69; return NOTES[((n % 12) + 12) % 12] + (Math.floor(n / 12) - 1); }

  function showNumbers(clip) {
    const host = $("numbers"), n = clip.numbers;
    host.innerHTML = "";
    const add = (value, label) => { const d = el("div"); d.append(el("b", "", value), el("span", "", label)); host.append(d); return d; };
    if (n.pitch) {
      add(n.pitch.median.toFixed(0) + " Hz", "pitch (about " + note(n.pitch.median) + ")");
      add(n.pitch.spread.toFixed(1) + " st", "melody: " + n.pitch.low.toFixed(0) + " to " + n.pitch.high.toFixed(0) + " Hz");
    } else add("none", "no voiced sound found");
    add(n.wordsPerSecond.toFixed(2), "words a second");
    add(n.seconds.toFixed(2) + " s", "long");
    if (n.tilt !== null) add(n.tilt.toFixed(1) + " dB", "brightness").title = "The energy above 2 kHz against the energy below it. Nearer zero is brighter.";
  }

  // ---- keeping and loading a voice ----------------------------------------------------------------------------

  const NAME = /^(?:[a-z][a-z0-9 -]{0,22}[a-z0-9]|[a-z])$/;
  function nameTrouble(name) {
    if (!name) return "";
    if (!NAME.test(name)) return "A name is 1 to 24 letters, digits, spaces or dashes, starting with a letter.";
    // (a voice of yours, listed by the Puck this page is on, may be given back under its own name: it is replaced)
    const taken = new Set(["default", "normal", "usual", "regular", "original", "old", "own",
                           ...(engine.presets || []).filter((p) => p.builtin !== false).map((p) => p.name),
                           ...engine.voices.flatMap((v) => [v.id, v.name.toLowerCase()])]);
    return taken.has(name) ? "\"" + name + "\" is the name of a built-in voice: pick another." : "";
  }

  /* The voice as the JSON a model, or tools/puck-voice apply, gives to Puck. */
  function exported() {
    const round = (key) => Number(recipe[key].toFixed(LIMITS[key][2]));
    const out = { format: "puck-voice", version: 1 };
    const name = plain(voiceName);
    if (name) out.name = name;
    if (voiceAbout.trim()) out.about = voiceAbout.trim().split(/\s+/).join(" ").slice(0, 160);
    Object.assign(out, { engine: engine.id, mix: shares(recipe.mix), speed: round("speed"), pitch: round("pitch"), inflection: round("inflection"),
                         formant: round("formant"), highpass: round("highpass"),
                         eq: recipe.eq.map((b) => ({ f: Math.round(b.f), g: Number(b.g.toFixed(1)), w: Number(b.w.toFixed(2)) })) });
    if (last && last.numbers.pitch) {
      out.measured = { text: last.text, model: last.model, pitch_hz: Number(last.numbers.pitch.median.toFixed(1)), melody_semitones: Number(last.numbers.pitch.spread.toFixed(1)),
                       words_per_second: Number(last.numbers.wordsPerSecond.toFixed(2)), seconds: Number(last.numbers.seconds.toFixed(2)),
                       note: "measured before the last changes: say the sentence again for this voice's own numbers" };
      if (soundOf(recipe) === last.sound) delete out.measured.note;
    }
    out.made = { with: "Puck voice tuner", on: new Date().toISOString().slice(0, 10) };
    out.apply = [
      "This is a voice for Puck (github.com/ATinyGreenCell/Puck), made by ear in its voice tuner.",
      "To give it to Puck: save this object as a file and run `tools/puck-voice apply FILE` in Puck's repository, on a machine that reaches Puck's server. That keeps the voice under `name` and switches Puck to it; add --keep to keep it without switching, --name NAME if it has none.",
      "Without the tool: POST this object to /puck/debug/voices/save on Puck's own machine (http://127.0.0.1:8000, header X-Puck-Debug: 1), then {\"name\": NAME} to /puck/debug/voices/use.",
      "Puck needs server version 1.16 or later for pitch, inflection and formant; an older one keeps the voice without them. Do not edit Puck's data/voices.json by hand while it runs.",
      "mix: Kokoro voice ids and their shares. speed: the pace Kokoro is asked for (0.5 to 2). pitch: semitones from the voice's own, formants unmoved (-12 to 12). inflection: how far the melody moves, 0 a monotone, 1 the voice's own (0 to 2.5). formant: semitones, the size of the speaker, pitch unmoved (-4 to 4). highpass: Hz, 0 for none. eq: bands of f Hz, g dB, w octaves wide.",
      "measured: what the tuner measured when it said `text` in this voice, with the model it names. After applying, `tools/puck-voice try NAME \"the same text\" --out a.wav` gives Puck's own rendering to check against it. Kokoro's quantized model sits 0.2 to 1 semitone under its full one at the same pace, so a Puck that speaks with the other of the two (one that speaks through a graphics card or on a Tiiny box follows the full one, an install by tools/install on the processor the quantized one) is that much off these numbers: that is the model, not a mistake.",
    ];
    return out;
  }

  function showJson() {
    $("json").value = JSON.stringify(exported(), null, 2);
    const trouble = nameTrouble(plain(voiceName));
    if (trouble) say(trouble, true);
    else if ($("said").classList.contains("bad")) say("");
  }

  function say(text, bad) { const s = $("said"); s.textContent = text; s.className = bad ? "bad" : ""; }

  /* Take on a voice from its JSON (what this page saves, or a recipe out of Puck's data/voices.json). yours: it is one
     of this Puck's own, and may be given back in its place. */
  function adopt(obj, yours) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) throw new Error("that isn't a voice: it should be a JSON object");
    const wanted = obj.engine || engine.id, other = T.engines.find((e) => e.id === wanted);
    if (!other) throw new Error("that voice is for the model \"" + String(wanted).slice(0, 40) + "\", which this page doesn't have");
    if (!obj.mix || typeof obj.mix !== "object") throw new Error("that voice has no mix: it isn't a recipe");
    const known = new Set(other.voices.map((v) => v.id)), mix = {};
    for (const [id, weight] of Object.entries(obj.mix)) {
      if (!known.has(id)) throw new Error(id + " isn't one of " + other.label + "'s voices");
      if (typeof weight === "number" && weight > 0) mix[id] = weight;
    }
    if (!Object.keys(mix).length || Object.keys(mix).length > (other.native.blend || 1)) throw new Error("a blend is one to " + (other.native.blend || 1) + " voices");
    const number = (key) => (typeof obj[key] === "number" && isFinite(obj[key]) ? clamp(obj[key], LIMITS[key][0], LIMITS[key][1]) : NEUTRAL[key]);
    const eq = (Array.isArray(obj.eq) ? obj.eq : []).slice(0, MOST_BANDS)
      .map((b) => (Array.isArray(b) ? { f: b[0], g: b[1], w: b[2] } : b))
      .filter((b) => b && isFinite(b.f) && isFinite(b.g))
      .map((b) => ({ f: clamp(Number(b.f), 20, 11000), g: clamp(Number(b.g), -12, 12), w: clamp(isFinite(b.w) ? Number(b.w) : 1, 0.1, 4) }));
    if (other !== engine) { engine = other; model = engine.models[0].id; ready = false; made.clear(); buildEngine(); }
    recipe = fresh({ mix, speed: number("speed"), pitch: number("pitch"), inflection: number("inflection"), formant: number("formant"), highpass: number("highpass"), eq });
    startedFrom(typeof obj.name === "string" ? obj.name : "", typeof obj.about === "string" ? obj.about : "", yours);
    band = -1;
    buildDials(); buildBlend(); tone.chosen = -1; tone.draw(); showBand();
    changed();
  }

  function keep() {
    try { localStorage.setItem(SAVED, JSON.stringify({ engine: engine.id, model, recipe, name: voiceName, about: voiceAbout, came, mine, text: $("text").value, auto })); } catch (e) { /* no storage here */ }
  }

  /* Where it was left, in this browser. */
  function restore() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(SAVED) || "null"); } catch (e) { saved = null; }
    $("text").value = PHRASES[0][1];
    if (!saved || typeof saved !== "object") return;
    const known = T.engines.find((e) => e.id === saved.engine);
    if (!known || !saved.recipe || !saved.recipe.mix) return;
    engine = known;
    if (engine.models.some((m) => m.id === saved.model)) model = saved.model;
    const ids = new Set(engine.voices.map((v) => v.id));
    if (!Object.keys(saved.recipe.mix).every((id) => ids.has(id))) return;
    recipe = Object.assign(fresh({}), saved.recipe);
    if (!Object.keys(recipe.mix).length) recipe = fresh(engine.presets[0].recipe);
    voiceName = String(saved.name || ""); voiceAbout = String(saved.about || "");
    came = typeof saved.came === "string" ? saved.came : plain(voiceName); mine = String(saved.mine || "");
    if (typeof saved.text === "string" && saved.text.trim()) $("text").value = saved.text;
    auto = saved.auto !== false;
  }

  function buildEngine() {
    const pick = $("engine");
    pick.innerHTML = "";
    for (const e of T.engines) { const o = el("option", "", e.label); o.value = e.id; pick.append(o); }
    pick.value = engine.id;
    $("engine-row").hidden = T.engines.length < 2;
    const models = $("model");
    models.innerHTML = "";
    for (const m of engine.models) { const o = el("option", "", m.label + (m.bytes ? " (" + megabytes(m.bytes) + ")" : "")); o.value = m.id; o.title = m.note || ""; models.append(o); }
    models.value = model;
    $("engine-note").textContent = engine.about;
    buildVoices(); buildDials(); buildBlend();
    if (tone) { tone.chosen = -1; tone.draw(); }
    showBand();
  }

  async function takeFiles(files) {
    let voices = 0, models = 0;
    for (const file of files) {
      if (/\.json$/i.test(file.name)) {
        try { adopt(JSON.parse(await file.text())); say("Loaded " + file.name + "."); } catch (e) { say(String(e.message || e), true); }
        continue;
      }
      given.set(file.name, file);
      store.put("given:" + file.name, file);
      if (/\.onnx$/i.test(file.name)) models++; else voices++;
    }
    if (models || voices) {
      status("Took " + [models && models + " model file" + (models > 1 ? "s" : ""), voices && voices + " voice file" + (voices > 1 ? "s" : "")].filter(Boolean).join(" and ") + ".");
      if (!ready) boot().then(() => { if (auto) speak(); }).catch(() => {});
    }
  }

  function wire() {
    for (const [label, text] of PHRASES) {
      const b = el("button", "", label);
      b.title = text;
      b.onclick = () => { $("text").value = text; keep(); wake(); speak(); };
      $("phrases").append(b);
    }
    $("speak").onclick = () => { wake(); cloud.kick(); speak(); };
    $("puck").onclick = () => { wake(); cloud.kick(); speak(); };
    $("compare").onclick = () => {
      wake(); cloud.kick(0.6);
      speak(Object.assign(fresh({}), { mix: recipe.mix, speed: recipe.speed }));
    };
    $("auto").onclick = () => { auto = !auto; $("auto").classList.toggle("on", auto); $("auto").setAttribute("aria-pressed", auto); keep(); };
    $("auto").classList.toggle("on", auto); $("auto").setAttribute("aria-pressed", auto);
    $("text").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); wake(); speak(); } });
    $("text").addEventListener("change", keep);
    $("name").value = voiceName; $("about").value = voiceAbout;
    $("name").addEventListener("input", () => { voiceName = $("name").value; unask(); keep(); showJson(); });
    $("about").addEventListener("input", () => { voiceAbout = $("about").value; keep(); showJson(); });
    $("model").onchange = () => { model = $("model").value; ready = false; made.clear(); keep(); boot().then(() => { if (auto && last) speak(); }).catch(() => {}); };
    $("engine").onchange = () => {
      engine = T.engines.find((e) => e.id === $("engine").value) || engine;
      model = engine.models[0].id; ready = false; made.clear(); last = null;
      recipe = fresh(engine.presets[0].recipe); startedFrom("", "", false); buildEngine(); keep(); showJson();
    };
    $("copy").onclick = async () => {
      const text = $("json").value;
      try { await navigator.clipboard.writeText(text); }
      catch (e) { $("json").focus(); $("json").select(); try { document.execCommand("copy"); } catch (e2) { say("Select the text and copy it: the browser wouldn't.", true); return; } }
      say(exported().name ? "Copied." : "Copied. It has no name yet: whoever applies it will be asked for one.");
    };
    $("download").onclick = () => {
      const a = el("a");
      a.href = URL.createObjectURL(new Blob([$("json").value + "\n"], { type: "application/json" }));
      a.download = (exported().name || "puck voice").replace(/\s+/g, "-") + ".json";
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      say("Saved as " + a.download + ".");
    };
    $("load").onclick = () => $("load-input").click();
    $("load-input").onchange = () => { takeFiles($("load-input").files); $("load-input").value = ""; };
    $("paste").onclick = () => {
      const box = $("json");
      if (box.readOnly) { box.readOnly = false; box.value = ""; box.placeholder = "Paste a voice's JSON here, then press \"Load what I pasted\"."; box.focus(); $("paste").textContent = "Load what I pasted"; return; }
      const text = box.value;
      box.readOnly = true; box.placeholder = ""; $("paste").textContent = "Paste one";
      try { adopt(JSON.parse(text)); say("Loaded."); } catch (e) { showJson(); say(e instanceof SyntaxError ? "That isn't JSON." : String(e.message || e), true); }
    };
    $("files-pick").onclick = () => $("files-input").click();
    $("files-input").onchange = () => { takeFiles($("files-input").files); $("files-input").value = ""; };
    let over = 0;
    addEventListener("dragenter", (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) { over++; document.body.classList.add("dropping"); } });
    addEventListener("dragleave", () => { if (--over <= 0) { over = 0; document.body.classList.remove("dropping"); } });
    addEventListener("dragover", (e) => { if (e.dataTransfer && [...e.dataTransfer.types].includes("Files")) e.preventDefault(); });
    addEventListener("drop", (e) => { if (!e.dataTransfer || !e.dataTransfer.files.length) return; e.preventDefault(); over = 0; document.body.classList.remove("dropping"); takeFiles(e.dataTransfer.files); });
    addEventListener("pointerdown", wake, true);
    addEventListener("keydown", wake, true);
  }

  /* Every frame: Puck moves with the sound, and a dot runs along the melody. */
  const wave = new Float32Array(1024);
  function frame() {
    if (playing && analyser) {
      analyser.getFloatTimeDomainData(wave);
      let sum = 0;
      for (let i = 0; i < wave.length; i++) sum += wave[i] * wave[i];
      cloud.level = clamp(Math.sqrt(sum / wave.length) * 7, 0, 1);
      melody.at = clamp((audio.currentTime - playing.from) / playing.seconds, 0, 1);
      melody.draw();
    }
    requestAnimationFrame(frame);
  }

  /* More than one thread needs the page to be "cross-origin isolated", which takes two response headers. A host
     that can't send them gets them from a service worker (sw.js): once it is in charge, the page loads again
     through it, once. Where there can be no worker (a file opened from disk, a sandboxed frame) it is one thread. */
  async function isolate() {
    if (window.crossOriginIsolated || !("serviceWorker" in navigator) || !/^https?:$/.test(location.protocol) || !window.isSecureContext) return;
    try {
      await navigator.serviceWorker.register("sw.js");
      await navigator.serviceWorker.ready;
      // The worker is there, and this page came before it: once more, through it. (Once: where that doesn't
      // isolate the page either, it stays as it is, on one thread.)
      if (!sessionStorage.getItem("voice-tuner/reloaded")) {
        sessionStorage.setItem("voice-tuner/reloaded", "1");
        location.reload();
        await new Promise(() => {});
      }
    } catch (e) { /* not allowed here: one thread */ }
  }

  /* On a host that holds Puck's own files, the footer says where they come from, and what leaves the page: it said
     Hugging Face and jsDelivr, and that nothing is sent anywhere, beside a button that gives the voice to Puck. Its
     links open a page of their own: in the dashboard's frame they took the tab to a page that can't be shown there
     (the audit, 2026-12-21). */
  function hostedFooter() {
    const foot = document.querySelector("footer");
    if (!HOST || !foot) return;
    const link = (words) => {
      const found = [...foot.querySelectorAll("a")].find((a) => a.textContent === words);
      const a = el("a", "", words);
      if (found) a.href = found.href;
      a.target = "_blank"; a.rel = "noopener noreferrer";
      return a;
    };
    const parts = ["Everything runs in this browser, from this Puck's own files: the model is ", link("Kokoro v1.0"),
      " (Apache 2.0), the very file Puck speaks with, kept by the browser after the first time; it runs on ",
      link("ONNX Runtime Web"), " (MIT), and text becomes phonemes with ", link("phonemizer.js"),
      " (espeak-ng, GPL 3.0), copies Puck keeps by their checksums. Nothing leaves this page but a voice you give to Puck."];
    foot.textContent = "";
    for (const part of parts) foot.append(part);
  }

  /* On a Puck's own dashboard (HOST.puck): its voices to start from, yours among them, and the voice given to it. */
  async function fromPuck() {
    if (!HOST || !HOST.puck) return;
    $("give").hidden = false;
    $("keep-hint").textContent = "Give it to Puck keeps it among this Puck's voices, under its name, and Puck speaks with it from then on.";
    try {
      const r = await fetch(HOST.puck, { credentials: "same-origin" });
      if (!r.ok) return;
      const book = await r.json(), theirs = T.engines.find((e) => e.id === HOST.engine);
      if (!theirs || !Array.isArray(book.voices)) return;
      theirs.presets = book.voices.filter((v) => v && v.mix).map((v) => ({
        name: v.name, about: v.about || "", builtin: v.builtin !== false, now: v.name === book.current,
        recipe: { mix: v.mix, speed: v.speed, pitch: v.pitch, inflection: v.inflection, formant: v.formant, highpass: v.highpass, eq: v.eq } }));
      if (theirs === engine) buildVoices();
    } catch (e) { /* the voices are a start: without them, the engine's own */ }
  }

  /* A voice of theirs would go, for good, that this one wasn't started from: the button turns amber, says so, and waits
     for a second press. */
  let asking = 0;
  function ask(name) {
    $("give").textContent = "Replace your " + name; $("give").classList.add("ask");
    say("You have a voice called " + name + " already, and this one wasn't started from it. Press again to put it in its place, or give it another name.");
    asking = setTimeout(() => { unask(); say(""); }, 9000);
  }
  function unask() {
    if (!asking) return;
    clearTimeout(asking); asking = 0;
    $("give").textContent = "Give it to Puck"; $("give").classList.remove("ask");
  }

  async function give() {
    const v = exported(), sure = asking !== 0;
    unask();
    if (!v.name) { say("Give it a name first: Puck keeps it by its name.", true); $("name").focus(); return; }
    const trouble = nameTrouble(v.name);
    if (trouble) { say(trouble, true); $("name").focus(); return; }
    $("give").disabled = true;
    try {
      const r = await fetch(HOST.puck, { method: "POST", credentials: "same-origin",
                                         headers: { "Content-Type": "application/json", "X-Puck": "1" },
                                         body: JSON.stringify(Object.assign({ replaces: sure ? v.name : mine }, v)) });
      const out = await r.json().catch(() => ({}));
      if (r.status === 412) { ask(v.name); return; }
      if (!r.ok) { say(out.error || "Puck didn't take it (" + r.status + ").", true); return; }
      say((out.replaced ? "Replaced your " : "Kept ") + out.kept.name + (out.current === out.kept.name ? ": Puck speaks with it now." : "."));
      if (exported().name === v.name) { came = mine = v.name; keep(); }   // (this is that voice now)
      fromPuck();
    } catch (e) { say("Puck couldn't be reached.", true); }
    finally { $("give").disabled = false; }
  }

  async function start() {
    restore();
    buildEngine(); buildTone(); wire(); showJson(); showBand();
    hostedFooter();
    if (HOST && HOST.puck) { $("give").onclick = give; fromPuck(); }
    requestAnimationFrame(frame);
    await isolate();
    // Is the model here already (kept from last time, or handed over)? Then get ready quietly. If not, say what
    // it will take and wait to be asked: nobody is sent 92 MB for opening a page.
    const choice = engine.models.find((m) => m.id === model) || engine.models[0];
    const here = (await Promise.all(engine.files.map((name) => io.has(name)))).some(Boolean) || !!(await store.get("has:" + engine.id + ":" + model));
    if (here) boot().catch(() => {});
    else {
      status("The first time, this fetches " + engine.label + " (" + megabytes(choice.bytes) + ") and keeps it in this browser.", "warm");
      $("speak").textContent = "Get the model and speak";
    }
  }

  start();
})();
