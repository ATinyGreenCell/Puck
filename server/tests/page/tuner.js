// The voice tuner's own scripts (voice-tuner/, as they are) run in Node on a stand-in document (dom.js) with the page's
// own elements in it. Only the model is a stand-in, behind the engine's own load() and speak(): it takes as long as it
// is told to, and keeps what it was asked to say. ../pages.py starts it:
//     node tuner.js TUNER_DIR BASE_URL TOKEN < SCENARIO        (no BASE_URL: the public page, on no Puck)
// The scenario is the body of an async function (t): what somebody at the tuner does and sees. What it returns is
// printed, as JSON.
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm');
const { Ev, Target, Node, Text, Element, doc } = require('./dom.js');
const [dir, base, token] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ── the page's own elements, in their places ──
const ALONE = new Set(['input', 'meta', 'link', 'br', 'img', 'hr']);
function build(html) {
  const body = /<body>([\s\S]*)<\/body>/.exec(html)[1].replace(/<!--[\s\S]*?-->/g, '').replace(/<script[\s\S]*?<\/script>/g, '');
  let here = doc.body;
  for (const [, close, open, attributes, words] of
    body.matchAll(/<\/([a-z0-9]+)>|<([a-z0-9]+)((?:\s+[\w-]+(?:="[^"]*")?)*)\s*>|([^<]+)/gi)) {
    if (words !== undefined) { here.append(new Text(words)); continue; }
    if (close) { if (here.tagName !== close.toUpperCase()) throw new Error(`${close} closes ${here.tagName}`); here = here.parentNode; continue; }
    const el = new Element(open);
    for (const [, k, v] of attributes.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) el.setAttribute(k, v || '');
    if (el.getAttribute('readonly') !== null) el.readOnly = true;
    here.append(el);
    if (!ALONE.has(open.toLowerCase())) here = el;
  }
}
build(fs.readFileSync(path.join(dir, 'index.html'), 'utf8'));

// ── a browser's rest: what it keeps, its files, its sound, its network ──
const win = new Target(), kept = new Map(), files = new Map(), asked = [], loads = [], spoken = [];
const request = (result) => { const r = { result }; setTimeout(() => r.onsuccess && r.onsuccess()); return r; };
const store = { get: (k) => request(files.get(k)), put: (v, k) => { files.set(k, v); } };
const indexedDB = { open: () => request({ createObjectStore() {},
  transaction: () => { const t = { objectStore: () => store }; setTimeout(() => t.oncomplete && t.oncomplete()); return t; } }) };
class AudioContext {
  constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {}; }
  resume() { return Promise.resolve(); }
  createAnalyser() { return { connect() {}, getFloatTimeDomainData() {} }; }
  createBuffer() { return { copyToChannel() {} }; }
  createBufferSource() { return { connect() {}, start() {}, stop() {} }; }
}
let orders = 0;   // (how many of what isn't a mere look are on their way right now)
async function pageFetch(to, init = {}) {
  const method = init.method || 'GET', order = method === 'GET' ? 0 : 1;
  asked.push(`${method} ${to}`);
  orders += order;
  try { return await fetch(new URL(to, base), { ...init, headers: { ...init.headers, Origin: base, Authorization: `Bearer ${token}` } }); } finally { orders -= order; }
}
const browser = {
  document: doc, Node, Element, indexedDB, AudioContext, fetch: pageFetch, crypto, Blob, URL, performance, TextDecoder, TextEncoder,
  console, setTimeout, clearTimeout, setInterval, clearInterval, devicePixelRatio: 1, navigator: {},
  location: { protocol: 'http:', href: `${base || 'http://localhost'}/dash/voice/`, origin: base },
  crossOriginIsolated: true, isSecureContext: true,
  localStorage: { getItem: (k) => (kept.has(k) ? kept.get(k) : null), setItem: (k, v) => kept.set(k, String(v)) },
  sessionStorage: { getItem: () => null, setItem() {} },
  matchMedia: () => ({ matches: true }), requestAnimationFrame: () => 0,
  addEventListener: (t, f) => win.addEventListener(t, f), removeEventListener: (t, f) => win.removeEventListener(t, f),
};
browser.window = browser; browser.self = browser;
vm.createContext(browser);
const run = (file) => vm.runInContext(fs.readFileSync(path.join(dir, file), 'utf8'), browser, { filename: file });

const $ = (id) => doc.getElementById(id);
const t = {
  $, $$: (selector) => doc.querySelectorAll(selector), sleep, Ev, kept, files, asked, loads, loaded: [], spoken, fetch: pageFetch,
  loadTakes: 0.05, speakTakes: 0.02, loadFails: '',
  start: () => run('tuner.js'),
  json: () => JSON.parse($('json').value), status: () => $('status').textContent, said: () => $('said').textContent,
  button: (words, inside = doc) => inside.querySelectorAll('button').find((b) => b.textContent.trim() === words),
  type: (el, v) => { el.value = v; el.dispatchEvent(new Ev('input')); el.dispatchEvent(new Ev('change')); },
  pick: (el, v) => { el.value = v; el.dispatchEvent(new Ev('change')); },
  until: async (is, ms = 5000) => {
    for (const since = Date.now(); Date.now() - since < ms; await sleep(15)) { const v = await is(); if (v) return v; }
    throw new Error(`waited in vain for ${is}\nstatus: ${t.status()}\nsaid: ${t.said()}`);
  },
};

process.on('unhandledRejection', (e) => { console.error('nothing on the page caught this:', (e && e.stack) || e); process.exit(4); });
(async () => {
  if (base) vm.runInContext(await (await pageFetch('/dash/voice/config.js')).text(), browser);
  else browser.VoiceTuner = { paths: {} };
  for (const f of ['dsp.js', 'widgets.js', 'engines/onnx-patch.js', 'engines/kokoro.js']) run(f);
  const engine = browser.VoiceTuner.engines[0];
  let loaded = null;
  engine.load = async (io, model, report) => {
    loads.push(model);
    for (let i = 0; i < 10; i++) { report({ label: 'the model', done: i * 1e7, of: 1e8 }); await sleep(t.loadTakes * 100); }   // (piece by piece)
    if (t.loadFails) throw new Error(t.loadFails);
    loaded = model; t.loaded.push(model); return { model, threads: 1 };
  };
  engine.speak = async (text, want) => {
    await sleep(t.speakTakes * 1000);
    spoken.push({ by: loaded, text, want: JSON.parse(JSON.stringify(want)) });
    const tone = Float32Array.from({ length: 24000 }, (_, i) => 0.2 * Math.sin(2 * Math.PI * 100 * i / 24000));
    return { samples: tone, curve: Float32Array.from({ length: 80 }, () => 100), curveRate: 80, voicedHz: 10, phonemes: '', cutShort: false };
  };
  const AsyncFunction = (async () => {}).constructor;
  const out = await new AsyncFunction('t', fs.readFileSync(0, 'utf8'))(t);
  for (const since = Date.now(); orders && Date.now() - since < 5000;) await sleep(5);   // (as in dashboard.js: what is on its way gets there)
  process.stdout.write(`\n@@${JSON.stringify(out === undefined ? null : out)}\n`, () => process.exit(0));
})().catch((e) => { console.error(e.stack); process.exit(3); });
