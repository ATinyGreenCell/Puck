/* The tuner's own code, run from Puck's tests (server/tests/test_voice_tuner.py), so the page and the server are
   held to the same sums. One request as JSON on stdin, one answer as JSON on stdout:

     {"do": "patch", "file": PATH, "f0": NAME, "voiced": HZ}   -> {"sha256", "bytes"} of the model with its pitch inputs,
                                                                 or {"refused": why}
     {"do": "dsp", "op": NAME, "samples": base64 float32, ...} -> what dsp.js makes of them (tone, resample, trim,
                                                                 speechLevel, match, pitch, curvePitch)
     {"do": "engine"}                                          -> the Kokoro engine's voices and presets, and the
                                                                 limits the page keeps its dials within
   Needs Node and nothing else. */
"use strict";
const fs = require("fs"), path = require("path"), crypto = require("crypto");
const here = path.dirname(__dirname);
const dsp = require(path.join(here, "dsp.js"));
const patch = require(path.join(here, "engines", "onnx-patch.js"));

const floats = (text) => { const b = Buffer.from(text, "base64"); return new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.length)); };
const text = (array) => Buffer.from(array.buffer, array.byteOffset, array.byteLength).toString("base64");

function answer(ask) {
  if (ask.do === "patch") {
    try {
      const out = patch.pitchInputs(new Uint8Array(fs.readFileSync(ask.file)), ask.f0, ask.voiced);
      return { sha256: crypto.createHash("sha256").update(out).digest("hex"), bytes: out.length };
    } catch (e) {
      if (e instanceof patch.NotPatchable) return { refused: e.message };
      throw e;
    }
  }
  if (ask.do === "dsp") {
    const x = floats(ask.samples);
    switch (ask.op) {
      case "tone": return { samples: text(dsp.tone(x, ask.rate, ask.highpass, ask.eq)) };
      case "resample": return { samples: text(dsp.resample(x, ask.ratio)) };
      case "trim": { const t = dsp.trim(x); return { start: t.start, end: t.end }; }
      case "speechLevel": return { level: dsp.speechLevel(x) };
      case "match": { const m = dsp.match(x, ask.target); return { samples: text(m.samples), gainDb: m.gainDb }; }
      case "pitch": return { pitch: dsp.pitch(x, ask.rate) };
      case "curvePitch": return { pitch: dsp.curvePitch(x, ask.voiced, ask.scale) };
      case "wav": return { bytes: Buffer.from(dsp.wav(x, ask.rate)).toString("base64") };
    }
    throw new Error("no such op: " + ask.op);
  }
  if (ask.do === "engine") {
    const kokoro = require(path.join(here, "engines", "kokoro.js"));
    const source = fs.readFileSync(path.join(here, "tuner.js"), "utf8");
    const limits = /const LIMITS = (\{[^\n]*\});/.exec(source), neutral = /const NEUTRAL = (\{[^\n]*\});/.exec(source);
    const most = /const MOST_BANDS = (\d+);/.exec(source);
    return { id: kokoro.engine.id, rate: kokoro.engine.rate, level: kokoro.engine.level, native: kokoro.engine.native,
             voices: kokoro.engine.voices.map((v) => v.id), presets: kokoro.engine.presets, f0: kokoro.F0, vocab: kokoro.VOCAB,
             limits: Function("return " + limits[1])(), neutral: Function("return " + neutral[1])(), mostBands: Number(most[1]) };
  }
  throw new Error("no such thing to do: " + ask.do);
}

let input = "";
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => { process.stdout.write(JSON.stringify(answer(JSON.parse(input)))); });
