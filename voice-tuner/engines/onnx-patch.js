/* Give an ONNX speech model two more inputs, "pitch" and "inflection", in the browser.

   Models of Kokoro's family (StyleTTS 2) first predict a pitch curve (F0, in Hz, 0 where there is no voice) and
   then render it. This puts a few nodes between the two. Voiced frames become

       f0 * exp((ln f0 - mean) * (inflection - 1)) * pitch

   where mean is the phrase's own average of ln f0 over its voiced frames. So pitch moves the whole curve
   (formants stay where they are: the model renders the new curve itself), and inflection squeezes or stretches
   the melody around the phrase's middle (0: monotone, 1: as the voice is, 2: twice the movement). At pitch 1 and
   inflection 1 the curve is the same to the last bit. The curve as rendered also becomes the model's last output,
   so what a voice's pitch is can be read off it instead of being guessed from the sound.

   An ONNX file is a protobuf message: ModelProto{graph = 7}, GraphProto{node = 1, initializer = 5, input = 11}.
   Only the node that makes the curve is rewritten (its output renamed); everything else is copied as it is.
   Puck's server does the same edit to its own copy of the model (server/src/puck_server/pitchgraph.py): the two
   must stay the same, and voice-tuner/test checks that they give the same bytes. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else (root.VoiceTuner = root.VoiceTuner || {}).onnxPatch = api;
})(typeof self !== "undefined" ? self : globalThis, function () {
  "use strict";

  const INPUTS = ["pitch", "inflection"];

  class NotPatchable extends Error {}

  function varint(buf, i) {
    let n = 0, scale = 1;
    for (;;) {
      if (i >= buf.length) throw new NotPatchable("not an ONNX file");
      const b = buf[i++];
      n += (b & 0x7f) * scale;
      if (b < 0x80) return [n, i];
      scale *= 128;
    }
  }

  /* Every field of the message between start and end: [number, wire type, where it starts, where its payload starts, where it ends]. */
  function fields(buf, start, end) {
    const out = [];
    let i = start;
    while (i < end) {
      const at = i;
      let key, body, j, n;
      [key, i] = varint(buf, i);
      const wire = key % 8;
      if (wire === 0) { body = i; [, j] = varint(buf, i); }
      else if (wire === 1) { body = i; j = i + 8; }
      else if (wire === 2) { [n, body] = varint(buf, i); j = body + n; }
      else if (wire === 5) { body = i; j = i + 4; }
      else throw new NotPatchable("not an ONNX file");
      if (j > end) throw new NotPatchable("not an ONNX file");
      out.push([Math.floor(key / 8), wire, at, body, j]);
      i = j;
    }
    return out;
  }

  function encVarint(n) {
    const out = [];
    for (;;) {
      const b = n % 128;
      n = Math.floor(n / 128);
      out.push(n ? b + 128 : b);
      if (!n) return Uint8Array.from(out);
    }
  }

  function join(parts) {
    let size = 0;
    for (const p of parts) size += p.length;
    const out = new Uint8Array(size);
    let at = 0;
    for (const p of parts) { out.set(p, at); at += p.length; }
    return out;
  }

  const utf8 = new TextEncoder();
  const len = (field, payload) => join([encVarint(field * 8 + 2), encVarint(payload.length), payload]);
  const str = (field, text) => len(field, utf8.encode(text));

  function node(op, inputs, outputs, name, to) {
    const parts = [...inputs.map((i) => str(1, i)), ...outputs.map((o) => str(2, o)), str(3, name), str(4, op)];
    // AttributeProto{name = 1, i = 3, type = 20 (INT = 2)}
    if (to !== undefined) parts.push(len(5, join([str(1, "to"), encVarint(3 * 8), encVarint(to), encVarint(20 * 8), encVarint(2)])));
    return len(1, join(parts));
  }

  /* TensorProto{dims = 1, data_type = 2 (FLOAT = 1), float_data = 4 (packed), name = 8} */
  function constant(name, value) {
    const bytes = new Uint8Array(4);
    new DataView(bytes.buffer).setFloat32(0, value, true);
    return len(5, join([encVarint(1 * 8), encVarint(1), encVarint(2 * 8), encVarint(1), len(4, bytes), str(8, name)]));
  }

  /* ValueInfoProto{name = 1, type = 2 {tensor_type = 1 {elem_type = 1 (FLOAT), shape = 2 {dim = 1 {dim_value = 1}}}}} */
  function input(name) {
    const shape = len(1, join([encVarint(1 * 8), encVarint(1)]));
    return len(11, join([str(1, name), len(2, len(1, join([encVarint(1 * 8), encVarint(1), len(2, shape)])))]));
  }

  /* The same for an output (GraphProto.output = 12), of whatever shape the graph gives it. */
  function output(name) {
    return len(12, join([str(1, name), len(2, len(1, join([encVarint(1 * 8), encVarint(1)])))]));
  }

  function same(buf, from, to, bytes) {
    if (to - from !== bytes.length) return false;
    for (let i = 0; i < bytes.length; i++) if (buf[from + i] !== bytes[i]) return false;
    return true;
  }

  /* model: the file's bytes (Uint8Array or ArrayBuffer). f0: the name of the pitch curve inside it. voicedHz: the
     model's own line between voiced and not. Returns new bytes, with the two inputs and the curve as one more
     output; NotPatchable if there is no such curve, or the inputs are there already. */
  function pitchInputs(model, f0, voicedHz) {
    const buf = model instanceof Uint8Array ? model : new Uint8Array(model);
    if (voicedHz === undefined) voicedHz = 10;
    const graph = fields(buf, 0, buf.length).find(([field, wire]) => field === 7 && wire === 2);
    if (!graph) throw new NotPatchable("not an ONNX file");
    const [, , gAt, gBody, gEnd] = graph;
    const want = utf8.encode(f0);
    let target = null;
    for (const [field, wire, at, body, end] of fields(buf, gBody, gEnd)) {
      if (field === 1 && wire === 2) {
        for (const [f, w, , b, e] of fields(buf, body, end)) {
          if (f === 2 && w === 2 && same(buf, b, e, want)) {
            if (target) throw new NotPatchable("two nodes make the pitch curve");
            target = [at, body, end];
          }
        }
      } else if (field === 11 && wire === 2) {
        for (const [f, w, , b, e] of fields(buf, body, end)) {
          if (f === 1 && w === 2 && INPUTS.some((name) => same(buf, b, e, utf8.encode(name)))) {
            throw new NotPatchable("it has these inputs already");
          }
        }
      }
    }
    if (!target) throw new NotPatchable("no pitch curve called " + f0);
    const [tAt, tBody, tEnd] = target;
    const raw = f0 + "/raw", p = "/pitchgraph/";
    const renamed = join(fields(buf, tBody, tEnd).map(([f, w, a, b, e]) =>
      f === 2 && w === 2 && same(buf, b, e, want) ? str(2, raw) : buf.subarray(a, e)));
    const nodes = [
      node("Greater", [raw, p + "hz"], [p + "voiced"], p + "Greater"),
      node("Cast", [p + "voiced"], [p + "mask"], p + "Cast", 1),
      node("Max", [raw, p + "one"], [p + "safe"], p + "Max"),
      node("Log", [p + "safe"], [p + "ln"], p + "Log"),
      node("Mul", [p + "ln", p + "mask"], [p + "ln_voiced"], p + "Mul"),
      node("ReduceSum", [p + "ln_voiced"], [p + "sum"], p + "ReduceSum"),
      node("ReduceSum", [p + "mask"], [p + "count"], p + "ReduceSum_1"),
      node("Max", [p + "count", p + "one"], [p + "frames"], p + "Max_1"),
      node("Div", [p + "sum", p + "frames"], [p + "mean"], p + "Div"),
      node("Sub", [p + "ln", p + "mean"], [p + "away"], p + "Sub"),
      node("Sub", ["inflection", p + "one"], [p + "more"], p + "Sub_1"),
      node("Mul", [p + "away", p + "more"], [p + "bend"], p + "Mul_1"),
      node("Exp", [p + "bend"], [p + "ratio"], p + "Exp"),
      node("Mul", [raw, p + "ratio"], [p + "bent"], p + "Mul_2"),
      node("Mul", [p + "bent", "pitch"], [p + "pitched"], p + "Mul_3"),
      node("Where", [p + "voiced", p + "pitched", raw], [f0], p + "Where"),
    ];
    const newGraph = join([buf.subarray(gBody, tAt), len(1, renamed), ...nodes, buf.subarray(tEnd, gEnd),
      constant(p + "hz", voicedHz), constant(p + "one", 1), ...INPUTS.map(input), output(f0)]);
    return join([buf.subarray(0, gAt), encVarint(7 * 8 + 2), encVarint(newGraph.length), newGraph, buf.subarray(gEnd)]);
  }

  return { pitchInputs, NotPatchable, INPUTS };
});
