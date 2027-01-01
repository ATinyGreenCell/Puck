// The dashboard's own script (src/puck_server/dash/static/app.js, as it is) run in Node on a stand-in document (dom.js),
// against a real dashboard on this machine. ../pages.py starts it:
//     node dashboard.js APP_JS BASE_URL TOKEN ACTS_URL < SCENARIO
// The scenario is the body of an async function (page): what somebody at the page does and sees. What it returns is
// printed, as JSON.
'use strict';
const fs = require('fs'), vm = require('vm');
const { Ev, Target, Node, Element, doc } = require('./dom.js');
const [appFile, base, token, acts] = process.argv.slice(2);
const scenario = fs.readFileSync(0, 'utf8');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const root = new Element('div');
root.setAttribute('id', 'app'); doc.body.append(root);

// ── the window's address: going where it already is does nothing, as in a browser ──
const win = new Target(), visited = [];
let hash = (/\/\/ start at: (\S+)/.exec(scenario) || ['', ''])[1];
const location = {
  origin: base,
  get href() { return `${base}/dash/${hash}`; },
  get hash() { return hash; },
  set hash(v) {
    const to = v && !String(v).startsWith('#') ? `#${v}` : String(v);
    visited.push(to);
    if (to === hash) return;
    hash = to; setImmediate(() => win.fire(new Ev('hashchange')));
  },
};
const put = (_state, _title, to) => { hash = String(to).slice(String(to).indexOf('#')); visited.push(hash); };   // (and says nothing)
const history = { replaceState: put, pushState: put };
doc.follow = (href) => { location.hash = href; };

// ── the network, which a scenario may slow down, cut, or watch ──
// (gone: Puck is, and `tailscale serve` is there and answers for it, with nothing in it; out: the sign-in has run out)
// (orders: how many of what isn't a mere look are on their way right now)
const net = { down: false, gone: false, out: false, before: null, after: null, asked: [], sent: [], open: 0, orders: 0 };
async function pageFetch(path, init = {}) {
  net.open++;
  try { return await fetched(path, init); } finally { net.open--; }
}
async function fetched(path, init) {
  const method = init.method || 'GET';
  net.asked.push(`${method} ${path}`);
  if (method !== 'GET') net.sent.push([path, JSON.parse(init.body || '{}')]);
  if (net.down) throw new TypeError('Failed to fetch');
  if (net.gone) return new Response(null, { status: 502 });
  if (net.out && path !== '/api/v1/login') return new Response('{"error": "sign in"}', { status: 401 });
  if (net.before) await net.before(method, path);
  const order = method === 'GET' ? 0 : 1;
  let r;
  net.orders += order;
  try { r = await fetch(base + path, { ...init, headers: { ...init.headers, Origin: base, Authorization: `Bearer ${token}` } }); } finally { net.orders -= order; }
  if (net.after) await net.after(method, path);
  return r;
}

// An EventSource as the standard has it: back by itself after a dropped connection (with the last id it was sent), and
// closed for good by an answer that isn't a stream.
class EventSource extends Target {
  constructor(url) { super(); this.url = url; this.readyState = 0; this._last = null; EventSource.all.push(this); this._open(); }
  async _open() {
    this._cut = new AbortController();
    try {
      if (net.down) throw new TypeError('no connection');
      if (net.gone) { this.readyState = 2; this.fire(new Ev('error')); return; }
      if (net.before) await net.before('GET', this.url);
      const headers = { Accept: 'text/event-stream', Origin: base, Authorization: `Bearer ${token}` };
      if (this._last) headers['Last-Event-ID'] = this._last;
      const r = await fetch(base + this.url, { headers, signal: this._cut.signal });
      if (r.status !== 200) { this.readyState = 2; this.fire(new Ev('error')); return; }
      this.readyState = 1; this.fire(new Ev('open'));
      await this._read(r.body);
      throw new TypeError('ended');
    } catch (e) {
      if (this.readyState === 2) return;
      this.readyState = 0; this.fire(new Ev('error'));
      setTimeout(() => { if (this.readyState === 0) this._open(); }, 300);
    }
  }
  async _read(body) {
    const words = new TextDecoder();
    let rest = '', type = 'message', data = [];
    for await (const chunk of body) {
      rest += words.decode(chunk, { stream: true });
      for (let i; (i = rest.indexOf('\n')) >= 0;) {
        const line = rest.slice(0, i); rest = rest.slice(i + 1);
        if (line === '') {
          if (data.length && this.readyState === 1) this.fire(new Ev(type, { data: data.join('\n') }));
          type = 'message'; data = []; continue;
        }
        const [, field, value] = /^([^:]*):? ?(.*)$/.exec(line);
        if (field === 'event') type = value; else if (field === 'data') data.push(value); else if (field === 'id') this._last = value;
      }
    }
  }
  drop() { this._cut.abort(); }   // the connection lost, when a scenario says so
  close() { this.readyState = 2; this._cut.abort(); }
}
Object.assign(EventSource, { CONNECTING: 0, OPEN: 1, CLOSED: 2, all: [] });

const copied = [];   // what was put on the clipboard
let hurry = 1;       // (how much faster the page's own waits of a second and more go by)
let wide = false;    // (a phone, unless a scenario says page.widen())
const browser = {
  navigator: { clipboard: { writeText: async (words) => { copied.push(words); } } },
  document: doc, Node, Element, location, history, fetch: pageFetch, EventSource, TextDecoder, URLSearchParams,
  console, setTimeout: (f, ms, ...a) => setTimeout(f, ms >= 1000 ? ms / hurry : ms, ...a), clearTimeout, setInterval, clearInterval, devicePixelRatio: 1, AbortSignal, crypto: globalThis.crypto,
  matchMedia: (q) => ({ matches: !(wide && /max-width/.test(q)) }), requestAnimationFrame: () => 0,   // (reduced motion, and nothing is drawn)
  addEventListener: (t, f) => win.addEventListener(t, f), removeEventListener: (t, f) => win.removeEventListener(t, f),
};
browser.window = browser;
vm.createContext(browser);

const main = () => doc.querySelector('main');
const page = {
  copied, net, visited, doc, win, EventSource, Ev, sleep, main, TextEncoder, hurry: (n) => { hurry = n; },
  $: (selector, inside = doc) => inside.querySelector(selector), $$: (selector, inside = doc) => inside.querySelectorAll(selector),
  text: (el = main()) => (el ? el.textContent : ''),
  toast: () => (doc.querySelector('.toast') || { textContent: '' }).textContent,
  at: () => hash,
  widen: () => { wide = true; },
  brought: () => doc.brought.map((el) => el.textContent),   // what was brought into view, one after the other: its words
  go: async (to) => { location.hash = to; await sleep(30); },
  button: (words, inside = doc) => inside.querySelectorAll('button').find((b) => b.textContent.trim() === words),
  type: (box, words) => { box.focus(); box.value = words; box.dispatchEvent(new Ev('input')); },
  press: (el, key) => el.dispatchEvent(new Ev('keydown', { key })),
  touch: (el) => el.dispatchEvent(new Ev('pointerdown', { button: 0, clientX: 1, clientY: 1 })),   // a finger comes down, and goes up again:
  letGo: (el) => { el.dispatchEvent(new Ev('pointerup')); el.dispatchEvent(new Ev('click', { detail: 1 })); },
  ready: async (el) => { await page.until(() => !el.classList.contains('new')); return el; },   // (one that has just come up takes nothing yet)
  hold: async (el, ms = 900) => { page.touch(await page.ready(el)); await sleep(ms); page.letGo(el); },
  set: (el, value) => { el.value = value; el.dispatchEvent(new Ev('input')); el.dispatchEvent(new Ev('change')); },   // a slider let go, a list picked from
  file: (name, bytes) => ({ name, size: bytes.length, text: async () => new TextDecoder().decode(bytes),   // (Blob.text(): always as UTF-8)
    arrayBuffer: async () => Uint8Array.from(bytes).buffer }),
  until: async (is, ms = 5000) => {
    for (const since = Date.now(); Date.now() - since < ms; await sleep(15)) { const v = await is(); if (v) return v; }
    throw new Error(`waited in vain for ${is}\non the page: ${page.text().slice(0, 1500)}\ntoast: ${page.toast()}`);
  },
  still: async () => { for (let quiet = 0; quiet < 5; await sleep(15)) quiet = net.open ? 0 : quiet + 1; },   // all it asked for is there, and what came of that
  act: async (name) => (await fetch(`${acts}/${name}`, { method: 'POST' })).json(),   // something on Puck's side (pages.py)
};

process.on('unhandledRejection', (e) => { console.error('nothing on the page caught this:', (e && e.stack) || e); process.exit(4); });
(async () => {
  vm.runInContext(fs.readFileSync(appFile, 'utf8'), browser, { filename: 'app.js' });
  const AsyncFunction = (async () => {}).constructor;
  const out = await new AsyncFunction('page', scenario)(page);
  // The page isn't closed on an order that is still on its way: on a slower computer it never got to Puck (GitHub, 1.39.0).
  for (const since = Date.now(); net.orders && Date.now() - since < 5000;) await sleep(5);
  process.stdout.write(`\n@@${JSON.stringify(out === undefined ? null : out)}\n`, () => process.exit(0));
})().catch((e) => { console.error(e.stack); process.exit(3); });
