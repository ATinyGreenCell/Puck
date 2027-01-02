/* Puck's dashboard. Everything on it comes from /api/v1, the same API agents use. No framework, nothing fetched
   from anywhere else. Words from Puck's files are only ever put on the page as text, never as markup. */
'use strict';

// ── making the page ──
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') for (const [p, val] of Object.entries(v)) el.style.setProperty(p, val);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (sel, root = document) => root.querySelector(sel);
const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };
// (Element.append would put "null" and "[object HTMLDivElement]" on the page: these flatten and leave nothing out wrongly.)
function addTo(el, ...kids) {
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const fill = (el, ...kids) => addTo(clear(el), ...kids);
// Pairs of what and how much, each its own cell of the grid: kv('model', m, 'where', w); a pair whose name is null is left out.
function kv(...pairs) {
  const box = h('div', { class: 'kv' });
  for (let i = 0; i < pairs.length; i += 2) if (pairs[i] !== null && pairs[i] !== undefined) box.append(h('span', { text: pairs[i] }), h('span', { text: String(pairs[i + 1] ?? '—') }));
  return box;
}

function bytes(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1000; i++; }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${u[i]}`;
}
function span(s) {
  if (s === null || s === undefined) return '—';
  s = Math.round(s);
  if (s < 60) return `${s} s`;
  // (rounded whole first, then split: rounding the remainder alone made "10 d 24 h" and "60 min")
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  if (m < 1440) return `${Math.floor(m / 60)} h ${m % 60} min`;
  const h = Math.round(s / 3600);
  return `${Math.floor(h / 24)} d ${h % 24} h`;
}
function when(iso) {
  if (!iso) return '—';
  const d = new Date(typeof iso === 'number' ? iso * 1000 : iso);
  if (isNaN(d)) return String(iso);
  const s = (Date.now() - d.getTime()) / 1000;
  if (s > -60 && s < 60) return 'just now';
  if (s > 0 && s < 86400) return `${span(s)} ago`;
  if (s < 0 && s > -86400) return `in ${span(-s)}`;
  return d.toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}
const dayName = (day) => {
  const d = new Date(day + 'T12:00');
  return isNaN(d) ? String(day) : d.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
};

function dots(share, n = 20, kind = '') {
  const lit = Math.round(Math.max(0, Math.min(1, share || 0)) * n);
  return h('div', { class: `dots ${kind}`, role: 'img', 'aria-label': `${Math.round((share || 0) * 100)} percent` },
    Array.from({ length: n }, (_, i) => h('i', { class: i < lit ? 'lit' : '' })));
}
const chip = (words, kind = '') => h('span', { class: `chip ${kind}` }, words);

// ── talking to Puck ──
class Refused extends Error { constructor(status, message, data) { super(message); this.status = status; this.data = data || {}; } }
// A mere look that gets no answer is given up after this long, and that is said: the page stood there empty for as long as one
// cared to wait (2027-01-01). Asking all of the machines takes 12 s at most. What does something is waited for, as ever.
const LOOK_WITHIN_MS = 20000;
const looking = new Set();   // (the looks that are on their way: the red button lets go of them)
let signIns = 0;   // (how many there were: a "sign in" for something that was asked before the last one came too late to be about it)
async function call(method, path, body, within, told) {
  if (within || method !== 'GET') return asked(method, path, body, typeof within === 'number' && within ? AbortSignal.timeout(within) : within, told);
  for (;;) {
    const look = new AbortController(), late = setTimeout(() => look.abort(), LOOK_WITHIN_MS);
    looking.add(look);
    let why;
    try { return await asked(method, path, body, look.signal); } catch (e) { why = e; } finally { clearTimeout(late); looking.delete(look); }
    // (One that the red button let go of says nothing about Puck, and is asked again once the stop is through. "Puck isn't answering: is the box on?"
    // stood on the overview for eight seconds, for somebody who had just pressed Freeze.)
    if (!look.letGo) throw why;
    for (const since = Date.now(); red.sending; await new Promise((r) => setTimeout(r, 50))) if (Date.now() - since > LOOK_WITHIN_MS) throw why;
  }
}
async function asked(method, path, body, signal, told) {
  const init = { method, credentials: 'same-origin', headers: {} }, then = signIns;
  if (signal) init.signal = signal;
  if (method !== 'GET') { init.headers['X-Puck'] = '1'; init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body || {}); }
  let r;
  try { r = await fetch(path, init); } catch (e) { throw new Refused(0, "Puck isn't answering: is the box on?"); }
  let data = null;
  const byTheLine = told && (r.headers.get('Content-Type') || '').startsWith('application/x-ndjson');
  try { data = await (byTheLine ? asItComes(r.body, told) : r.json()); } catch (e) { data = null; }
  if (!data && r.ok) throw new Refused(0, "Puck's answer broke off: ask again?");
  // (`tailscale serve` is there when Puck isn't, and answers for it: a 502 with nothing in it, which Puck never said)
  if (!data && r.status >= 502 && r.status <= 504) throw new Refused(0, "Puck isn't answering: is it restarting?");
  if (r.status === 401 && path !== '/api/v1/login') { if (then === signIns) signedOut(); throw new Refused(401, 'sign in'); }
  // (an answer that had begun can't be refused any more by its status: its last line says it)
  if (byTheLine && (data.busy || data.error)) throw new Refused(data.busy ? 503 : 500, data.error || data.say, data);
  if (!r.ok) throw new Refused(r.status, (data && data.error) || `Puck said ${r.status}`, data);
  return data;
}
const get = (path) => call('GET', path);
const post = (path, body) => call('POST', path, body);
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (x) => x.toString(16).padStart(2, '0')).join('');
// An answer while it is being written (dash/chat.py): a line of JSON for each sentence, given to told(), one without words
// now and then while there is nothing to say yet, and then all of it, which is what comes back; null when it ended before that.
async function asItComes(body, told) {
  const words = new TextDecoder(), from = body.getReader();
  let rest = '', whole = null;
  for (;;) {
    const { done, value } = await from.read();
    rest += done ? '' : words.decode(value, { stream: true });
    for (let i; (i = rest.indexOf('\n')) >= 0; rest = rest.slice(i + 1)) {
      const line = JSON.parse(rest.slice(0, i));
      if (typeof line.sentence === 'string') told(line.sentence); else if (line.going_on) told(null); else whole = line;
    }
    if (done) return whole;
  }
}

// ── every touch answers at once: the button glows and a few dots fly ──
function sparks(x, y, colour = '') {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  for (let i = 0; i < 7; i++) {
    const a = (i / 7) * Math.PI * 2 + Math.random() * 0.6, r = 16 + Math.random() * 22;
    const dot = h('i', { class: `spark ${colour}`, style: { left: `${x}px`, top: `${y}px`, '--dx': `${Math.cos(a) * r}px`, '--dy': `${Math.sin(a) * r}px` } });
    document.body.append(dot);
    setTimeout(() => dot.remove(), 520);
  }
}
document.addEventListener('pointerdown', (e) => {
  const b = e.target.closest('button, .days .row');
  if (!b || b.disabled) return;
  b.classList.add('pressed');
  sparks(e.clientX, e.clientY, b.classList.contains('red') ? 'red' : b.classList.contains('amber') ? 'amber' : '');
  for (const c of clouds) c.kick(0.35);
  const off = () => setTimeout(() => b.classList.remove('pressed'), 110);
  b.addEventListener('pointerup', off, { once: true });
  b.addEventListener('pointerleave', off, { once: true });
  b.addEventListener('pointercancel', off, { once: true });
});
document.addEventListener('keydown', (e) => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('button')) {
    e.target.classList.add('pressed'); setTimeout(() => e.target.classList.remove('pressed'), 140);
  }
});

let toastTimer = 0;
function toast(words, kind = '') {
  for (const t of document.querySelectorAll('.toast')) t.remove();
  const t = h('div', { class: `toast ${kind}`, role: 'status' }, words);
  document.body.append(t);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.remove(), kind === 'amber' || kind === 'red' ? 6000 : 3200);
}
// A button that does something slow: busy while it runs, its answer as a toast, its error in amber (and to `refused`).
async function doing(button, work, said, refused) {
  if (button) { button.disabled = true; button.classList.add('busy'); }
  try {
    const out = await work();
    if (said) toast(typeof said === 'function' ? said(out) : said);
    return out;
  } catch (e) {
    if (e.status !== 401) toast(e.message, 'amber');
    if (refused) refused(e);
    return undefined;
  } finally {
    if (button) { button.disabled = false; button.classList.remove('busy'); }
  }
}
// Something that can't be undone asks twice: the first touch turns it amber and says what it will do. Only a question that has
// been read is answered: one that has just come up takes nothing yet (and is dim as long, app.css). Two touches in a row, or Enter
// held down, had deleted things for good before anybody saw what was asked (2027-01-01). Each such touch has it wait anew.
const ASKS_NEW_MS = 800, ASKS_MS = 5000;
function sure(label, warning, act, kind = 'small') {
  let asks = 0, fresh = 0;
  const b = h('button', { class: `btn ${kind}`, type: 'button', 'aria-live': 'polite' }, label);   // (what it asks is read out: until 2027-01-01 the whole page was such a place)
  const over = () => {
    clearTimeout(asks); clearTimeout(fresh); asks = 0;
    b.textContent = label; b.classList.remove('new'); if (!/amber/.test(kind)) b.classList.remove('amber');
  };
  let early = false;   // (a finger that came down before the question could be read, and goes up after)
  b.addEventListener('pointerdown', () => { early = b.classList.contains('new'); });
  b.addEventListener('keydown', () => { early = false; });
  b.addEventListener('click', async () => {
    const soon = early; early = false;
    if (asks && !soon && !b.classList.contains('new')) { over(); await act(b); return; }
    clearTimeout(asks); clearTimeout(fresh);
    b.textContent = warning; b.classList.add('amber', 'new');
    fresh = setTimeout(() => b.classList.remove('new'), ASKS_NEW_MS); asks = setTimeout(over, ASKS_MS);
  });
  b.addEventListener('keydown', (e) => { if (e.repeat && e.key === 'Enter') e.preventDefault(); });
  return b;
}
function switchFor(on, onchange, name = null) {   // (name: for who can't see what stands beside it)
  const s = h('button', { class: 'switch', role: 'switch', type: 'button', 'aria-checked': on ? 'true' : 'false', 'aria-label': name });
  s.addEventListener('click', () => onchange(s.getAttribute('aria-checked') !== 'true', s));
  return s;
}

// ── words being written ──
// Kept, by the box they are in, until they are sent or given up, and put back when the page draws itself again: an entry
// being changed was lost as soon as another was noted, a flag's note when its exchange went on, a new entry on a look at
// another day (2026-12-22). In this page's memory only, never in the browser's own; signing out drops them.
const drafts = new Map();   // box -> {text, and what it is about}; a setting not saved yet -> {value}
function writing(box, key, about = {}) {
  box.dataset.draft = key;
  if (drafts.has(key)) box.value = drafts.get(key).text;
  box.addEventListener('input', () => drafts.set(key, { ...about, text: box.value }));
  return box;
}
const boxOf = (key) => [...document.querySelectorAll('[data-draft]')].find((b) => b.dataset.draft === key);
// These words arrived. What was typed on top of them while they were on their way stays.
function settled(key, words) { if (drafts.has(key) && drafts.get(key).text === words) drafts.delete(key); }
function sent(key, words) {   // (and the box for them is empty again: the one on the page now, which may be a newer one)
  settled(key, words);
  const box = boxOf(key);
  if (box && box.value === words) box.value = '';
}
// Draws something again, and gives the keyboard back to the box that had it, or to the row of a list.
function redrawn(draw) {
  const had = document.activeElement, key = had && had.dataset && had.dataset.draft, at = key && [had.selectionStart, had.selectionEnd], row = had && had.dataset && had.dataset.pick;
  draw();
  const again = row && !had.isConnected && [...document.querySelectorAll('[data-pick]')].find((x) => x.dataset.pick === row);
  if (again) again.focus({ preventScroll: true });
  const box = key && !had.isConnected && boxOf(key);
  if (!box) return;
  box.focus();
  if (at[0] !== null) box.setSelectionRange(...at);   // (a box for numbers has no such thing)
}
// What adds something goes with an id, the same one until it has arrived: neither the browser, which sends a request again by
// itself when the connection breaks before the answer, nor a second touch after that adds it twice (2027-01-01).
function addOnce(path, key, text) { const x = drafts.get(key) || {}; x.id = x.id || newId(); return post(path, { text, id: x.id }); }
// Words for something that isn't there any more (changed or taken out by voice, or on another page): kept as something
// new, or given up.
function homeless(key, said, keep, path, kept, done) {
  const area = writing(h('textarea', {}), key, drafts.get(key)), go = h('button', { class: 'btn small', type: 'button' }, keep);
  go.addEventListener('click', async () => {
    const words = area.value;
    if (await doing(go, () => addOnce(path, key, words), kept)) { settled(key, words); done(); }
  });
  return h('div', { class: 'entry' }, h('div', { class: 'small amber', text: said }), area, h('div', { class: 'tools' }, go,
    h('button', { class: 'btn quiet small', type: 'button', onclick: () => { drafts.delete(key); done(); } }, 'Never mind')));
}

// ── Puck itself: the cloud of dots, as on the watch ──
const clouds = new Set();
const CORNERS = (() => {
  const c = [[0, 1, 0]];
  for (let k = 0; k < 5; k++) { const th = k * 2 * Math.PI / 5 + Math.PI / 2; c.push([0.894 * Math.cos(th), 0.447, 0.894 * Math.sin(th)]); }
  for (let k = 0; k < 5; k++) { const th = (k + 0.5) * 2 * Math.PI / 5 + Math.PI / 2; c.push([0.894 * Math.cos(th), -0.447, 0.894 * Math.sin(th)]); }
  c.push([0, -1, 0]);
  return c;
})();
const EDGES = (() => {
  const e = [];
  for (let i = 0; i < CORNERS.length; i++) for (let j = i + 1; j < CORNERS.length; j++) {
    const d = CORNERS[i].reduce((s, v, k) => s + (v - CORNERS[j][k]) ** 2, 0);
    if (d < 1.3) e.push([i, j]);
  }
  return e;
})();
function sprite(rgb) {
  const c = document.createElement('canvas'); c.width = c.height = 32;
  const g = c.getContext('2d'), grad = g.createRadialGradient(16, 16, 0, 16, 16, 16);
  grad.addColorStop(0, 'rgba(255,255,255,1)'); grad.addColorStop(0.18, `rgba(${rgb},1)`);
  grad.addColorStop(0.45, `rgba(${rgb},.35)`); grad.addColorStop(1, `rgba(${rgb},0)`);
  g.fillStyle = grad; g.fillRect(0, 0, 32, 32);
  return c;
}
class Cloud {
  constructor(canvas, n = 520) {
    this.canvas = canvas; this.n = n; this.t = 0; this.yaw = 0; this.pitch = 0.2; this.last = 0;
    let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    this.u = Float32Array.from({ length: n }, rnd); this.v = Float32Array.from({ length: n }, rnd); this.w = Float32Array.from({ length: n }, rnd);
    this.p = new Float32Array(n * 3); this.vel = new Float32Array(n * 3); this.begun = false;
    this.colour('94,242,214'); this.white = sprite('255,255,255');
    this.frame = this.frame.bind(this); this.running = false;
    canvas.addEventListener('pointerdown', () => this.kick(1.2));
    clouds.add(this); this.start();
  }
  colour(rgb) { if (rgb !== this.rgb) { this.rgb = rgb; this.base = sprite(rgb); } }
  kick(s = 1) {
    for (let i = 0; i < this.n; i++) {
      const x = this.p[i * 3], y = this.p[i * 3 + 1], r = Math.max(0.15, Math.hypot(x, y)), k = s * (0.6 + 1.4 * this.w[i]);
      this.vel[i * 3] += x / r * k + (this.u[i] - 0.5) * k; this.vel[i * 3 + 1] += y / r * k + (this.v[i] - 0.5) * k;
      this.vel[i * 3 + 2] += (this.w[i] - 0.5) * 2 * k;
    }
  }
  place(i) {   // where dot i belongs in the phage: eyes, head, collar, tail, base plate, legs
    const a = this.u[i], b = this.v[i], c = this.w[i], f = (i + 0.5) / this.n, full = 2 * Math.PI, t = this.t;
    const breath = 1 + 0.02 * Math.sin(t * 1.9);
    if (f < 0.11) {
      const side = c < 0.5 ? -1 : 1, blink = ((t / 4.3) % 1) > 0.965 ? 0.12 : 1, r = 0.05 * Math.sqrt(a);
      return [side * 0.1 + r * Math.cos(b * full), 0.26 + r * 1.35 * blink * Math.sin(b * full), 0.21, 1, 1.3];
    }
    if (f < 0.5) {
      const e = EDGES[Math.min(EDGES.length - 1, Math.floor((f - 0.11) / 0.39 * EDGES.length))];
      const p = CORNERS[e[0]], q = CORNERS[e[1]], m = (k) => p[k] + (q[k] - p[k]) * a;
      return [m(0) * 0.31 * breath + (b - 0.5) * 0.016, 0.27 + m(1) * 0.37 * breath + (c - 0.5) * 0.016, m(2) * 0.31 * breath, 0, 1];
    }
    if (f < 0.55) return [0.105 * Math.cos(a * full), -0.125 + (b - 0.5) * 0.015, 0.105 * Math.sin(a * full), 0.5, 1];
    if (f < 0.73) { const ring = Math.floor(b * 9) / 8; return [0.055 * Math.cos(a * full), -0.14 - 0.27 * ring, 0.055 * Math.sin(a * full), 0, 0.85]; }
    if (f < 0.78) return [0.125 * Math.cos(a * full), -0.42, 0.125 * Math.sin(a * full), 0.5, 1];
    const leg = Math.floor(c * 6), th = (leg + 0.5) / 6 * full, lift = 0.05 * Math.max(0, Math.sin(t * 1.3 + leg * 2.1)) ** 4;
    let r, y;
    if (a < 0.45) { const k = a / 0.45; r = 0.11 + 0.25 * k; y = -0.42 + 0.2 * k; } else { const k = (a - 0.45) / 0.55; r = 0.36 + 0.13 * k; y = -0.22 - 0.37 * k; }
    return [r * Math.cos(th) + (b - 0.5) * 0.012, y + lift * a, r * Math.sin(th), 0, 0.85];
  }
  start() { if (!this.running && document.visibilityState === 'visible') { this.running = true; this.last = 0; requestAnimationFrame(this.frame); } }
  stop() { this.running = false; }
  frame(now) {
    if (!this.running) return;
    if (!this.canvas.isConnected) { this.running = false; clouds.delete(this); return; }
    const d = this.last ? Math.min(0.05, (now - this.last) / 1000) : 0; this.last = now; this.t += d;
    const cv = this.canvas, dpr = Math.min(2, window.devicePixelRatio || 1), W = Math.round(cv.clientWidth * dpr), H = Math.round(cv.clientHeight * dpr);
    if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
    const g = cv.getContext('2d'); g.clearRect(0, 0, W, H); g.globalCompositeOperation = 'lighter';
    const look = 0.38 * Math.sin(this.t * 0.6); this.yaw += (look - this.yaw) * Math.min(1, d * 4);
    const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw), cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
    for (let i = 0; i < this.n; i++) {
      const [tx, ty, tz, tint, light] = this.place(i), j = i * 3;
      if (!this.begun) { this.p[j] = tx; this.p[j + 1] = ty; this.p[j + 2] = tz; }
      const k = 45 + 90 * this.w[i], damp = 1.7 * Math.sqrt(k);
      this.vel[j] += (k * (tx - this.p[j]) - damp * this.vel[j]) * d; this.vel[j + 1] += (k * (ty - this.p[j + 1]) - damp * this.vel[j + 1]) * d;
      this.vel[j + 2] += (k * (tz - this.p[j + 2]) - damp * this.vel[j + 2]) * d;
      this.p[j] += this.vel[j] * d; this.p[j + 1] += this.vel[j + 1] * d; this.p[j + 2] += this.vel[j + 2] * d;
      const x = this.p[j], y = this.p[j + 1] + 0.1, z = this.p[j + 2];
      const x1 = x * cy + z * sy, z1 = z * cy - x * sy, y1 = y * cp - z1 * sp, z2 = z1 * cp + y * sp;
      const near = 1 / (1 - 0.35 * Math.max(-1.5, Math.min(1.5, z2)));
      const px = (x1 * near * 1.12 + 1) / 2 * W, py = (1 - y1 * near * 1.12) / 2 * H;
      const depth = Math.max(0.22, Math.min(1.15, 0.62 + 0.55 * z2));
      const bright = Math.min(1, light * depth * (0.8 + 0.2 * Math.sin(this.t * (1.5 + 3 * this.u[i]) + 20 * this.v[i])));
      const size = W * (0.013 + 0.012 * this.w[i]) * (0.65 + 0.55 * depth) * 2.6;
      if (tint < 1) { g.globalAlpha = bright * (1 - tint); g.drawImage(this.base, px - size / 2, py - size / 2, size, size); }
      if (tint > 0) { g.globalAlpha = bright * tint; g.drawImage(this.white, px - size / 2, py - size / 2, size, size); }
    }
    this.begun = true; g.globalAlpha = 1;
    requestAnimationFrame(this.frame);
  }
}
document.addEventListener('visibilitychange', () => {
  for (const c of clouds) document.visibilityState === 'visible' ? c.start() : c.stop();
  if (document.visibilityState === 'visible') for (const p of pollers) p.wake(); else for (const p of pollers) p.sleep();
});

// (drawn again every few seconds, words that were picked out to be copied were let go)
const pickedIn = (el) => { const s = getSelection(); return !!s && !s.isCollapsed && el.contains(s.anchorNode); };

// ── asking again, only while the page is in view ──
const pollers = new Set();
function every(ms, fn) {
  const p = { id: 0, wake() { this.sleep(); fn(); this.id = setInterval(fn, ms); }, sleep() { clearInterval(this.id); this.id = 0; } };
  pollers.add(p);
  if (document.visibilityState === 'visible') p.wake();
  return () => { p.sleep(); pollers.delete(p); };
}

// ── the red button: the emergency stop, on every page ──
// It acts as the finger comes down, and waits for nothing: no question, no other answer that is still on its way. Puck counts
// a press by its number once, so it is sent again and again until Puck has it. What lets a machine go on, or ends its job, is
// held down for a moment, and goes with the ticket out of Puck's last answer (red_button.py). After one of those nothing is
// taken for RED_RESTS_MS: held down once more, unsure whether it worked, it would be for whatever is left by then. Nor on one
// that has only just come up, or is for others than a moment ago (RED_NEW_MS): that finger was for what was there before.
const HOLD_MS = 700, RED_RESTS_MS = 1500, RED_NEW_MS = 800, RED_WITHIN_MS = 2500, RED_AGAIN_MS = 600, RED_TRIES_MS = 60000;
const RED = '/api/v1/machines/freeze';
const red = { told: null, at: 0, words: '', sending: 0, rests: 0, looking: false, timer: 0, parts: null, onChange: null };

function redButton() {
  const b = h('button', { class: 'btn red stop', type: 'button', title: 'All of your machines stand still, at once. They can go on afterwards.' }, 'Freeze');
  b.addEventListener('pointerdown', (e) => { if (!e.button) redPress(); });
  b.addEventListener('click', (e) => { if (!e.detail) redPress(); });   // (by the keyboard: a finger's was taken as it came down)
  return b;
}
async function redPress() {
  const press = Array.from(crypto.getRandomValues(new Uint8Array(8)), (x) => x.toString(16).padStart(2, '0')).join(''), since = Date.now();
  let over = false;
  red.sending++; red.words = 'Telling Puck…'; drawRed();
  const go = async () => {
    try {
      const told = await call('POST', RED, { press }, RED_WITHIN_MS);
      if (over) return;
      over = true; redTake(told, Date.now());
      if (told.none) toast('None of your machines can be stopped from here: use their own switches.', 'red');
    } catch (e) {
      if (over) return;
      if (e.status === 401) { over = true; toast('That stop was NOT sent: this page was signed out. Say "freeze", or stop them by hand.', 'red'); return; }
      red.words = "I can't reach Puck! Stop them by hand. I'm still trying."; drawRed();
    }
  };
  // (a browser keeps six connections to one address at most: with six looks that hung, the stop waited behind them for 19 s. It needs one of them: the
  // oldest looks make room, and three may go on, beside what the Live page listens to and the bar's own look. With no answer, all of them make room.)
  for (let may = 3; !over && Date.now() - since < RED_TRIES_MS; may = 0) {
    for (const look of [...looking].slice(0, Math.max(0, looking.size - may))) { look.letGo = true; look.abort(); }
    go(); await new Promise((r) => setTimeout(r, RED_AGAIN_MS));
  }
  red.sending--;
  if (!over) { over = true; red.words = "Puck never got that stop. Stop them by hand!"; drawRed(); }
  redLook();
}
function redTake(told, began) {
  if (red.told && began < red.at && told.n < red.told.n) return;   // (a look from before the last press, back after it)
  const was = red.told && [red.told.on, red.told.title].join();
  red.told = told; red.at = Date.now(); red.words = '';
  drawRed();
  if (was !== [told.on, told.title].join() && red.onChange) red.onChange();   // (the page says it too: statusView, machinesView)
}
// The same in large letters, on the overview: as Puck has put it, and "frozen" only of what stands still. ("Your machines are
// frozen", it said there, under a red bar with a printer in it that didn't answer: 2026-12-26.)
function redSays() {
  const title = red.told && red.told.on ? red.told.title : '';
  return { Frozen: 'Your machines are frozen', Freezing: 'Freezing your machines', Stopping: 'Stopping your machines', Stopped: 'Your machines are stopped' }[title] ||
    (title ? `Your machines: ${title.toLowerCase()}` : 'Freeze is on');
}
// Looks at how it stands: again and again while there is something to see, and every few seconds otherwise, for a stop that
// was pressed on the watch, or said.
async function redLook() {
  clearTimeout(red.timer);
  if (red.looking || !signed || document.visibilityState !== 'visible') return;
  const shown = red.told && red.told.shown, began = Date.now();
  red.looking = true;
  try { redTake(await call('GET', shown ? `${RED}?seen=${red.told.n}` : RED, null, RED_WITHIN_MS), began); } catch (e) {
    if (e.status === 0 && red.told && red.told.shown && !red.sending) { red.words = "Puck isn't answering: this is how it was. Look at the machines themselves."; drawRed(); }
  }
  red.looking = false;
  if (signed) red.timer = setTimeout(redLook, red.words ? 1000 : red.told && red.told.shown ? 60 : 5000);
}
document.addEventListener('visibilitychange', redLook);

async function redOrder(what, machines, b, ticket) {
  const t = red.told || { machines: [] };
  const arm = what === 'kill' && t.before_kill && t.machines.some((m) => machines.includes(m.id) && t.before_kill.includes(m.called));
  red.rests++; b.classList.add('busy'); drawRed();
  try { redTake(await call('POST', `/api/v1/machines/${what}`, { machines, ticket }, RED_WITHIN_MS), Date.now()); } catch (e) {
    toast(e.status ? e.message : `No answer: I can't tell whether that got to Puck. ${what === 'resume' ? 'Keep clear of them, they may start.' : arm ? 'It may move by itself: keep your hands out!' : 'Look at the machines.'}`, 'red');
  }
  b.classList.remove('busy');
  setTimeout(() => { red.rests--; drawRed(); }, RED_RESTS_MS);
  redLook();
}
// Held down for a moment it does what it says; a touch by accident doesn't. It fills up meanwhile (app.css). Whom it is for,
// and the ticket, are what they saw as the finger came down: if anybody freezes something meanwhile, that isn't good any more.
function heldDown(kind, act) {
  const b = h('button', { class: `btn hold ${kind}`, type: 'button', hidden: true, style: { '--hold': `${HOLD_MS}ms` } });
  let timer = 0;
  b.its = [];
  const start = () => {
    if (timer || red.rests || b.classList.contains('new')) return;
    const ticket = red.told && red.told.ticket, its = b.its;
    b.classList.add('holding');
    timer = setTimeout(() => {
      timer = 0; b.classList.remove('holding');
      if (!b.hidden && !red.rests) act(b, ticket, its);   // (gone from under the finger: then it was for nothing any more)
    }, HOLD_MS);
  };
  const stop = (e) => {
    if (!timer) return;
    clearTimeout(timer); timer = 0; b.classList.remove('holding');
    if (e.type === 'pointerup' || e.type === 'keyup') toast('Hold it down for a moment.', kind);
  };
  b.addEventListener('pointerdown', (e) => { if (!e.button) start(); });
  for (const over of ['pointerup', 'pointerleave', 'pointercancel', 'blur', 'keyup']) b.addEventListener(over, stop);
  b.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!e.repeat) start(); } });
  b.addEventListener('contextmenu', (e) => e.preventDefault());   // (a long touch on a phone)
  return b;
}
// What one says, and whom it is for: that is what goes with the order, always. ("Resume Jacques" held down for everything had
// Puck let go of a printer that it couldn't reach yet, which then printed on: a review, 2026-12-26.) For nobody it isn't there,
// and its place stays empty (app.css).
function redFor(b, words, some) {
  const its = some.map((m) => m.id);
  b.hidden = !its.length;
  if (its.length) b.textContent = words;
  if (its.join() === b.its.join()) return;
  b.its = its; b.classList.add('new');
  clearTimeout(b.wait); b.wait = setTimeout(() => b.classList.remove('new'), RED_NEW_MS);
}
// Its place on the page. The parts stay the same ones while it goes on: a button drawn again under a finger would forget
// that it is being held.
function redPlace() {
  const p = red.parts = { box: h('section', { class: 'redbar', hidden: true, role: 'alert' }), title: h('div', { class: 'title' }), by: h('div', { class: 'tiny dim grow' }), words: h('p', { class: 'red' }),
    list: h('div'), rows: new Map(), before: h('div', { class: 'small amber' }), hint: h('div', { class: 'tiny faint', text: 'Resume and Kill are held down for a moment.' }) };
  p.resume = heldDown('', (b, ticket, its) => redOrder('resume', its, b, ticket));
  p.kill = heldDown('red', (b, ticket, its) => redOrder('kill', its, b, ticket));
  p.leave = h('button', { class: 'btn quiet', type: 'button', onclick: () => redOrder('release', [], p.leave, red.told && red.told.ticket) }, 'Done');
  p.all = [h('div', { class: 'split' }, p.title, p.by), p.words, p.list, h('div', { class: 'split', style: { 'margin-top': '8px' } }, p.resume, p.kill, h('div', { class: 'grow says' }, p.before, p.hint), p.leave)];
  return p.box;
}
function redRow(p, m) {
  let r = p.rows.get(m.id);
  if (!r) {
    r = { words: h('div', { class: 'small' }), name: h('strong') };
    r.resume = heldDown('small', (b, ticket, its) => redOrder('resume', its, b, ticket));
    r.kill = heldDown('small red', (b, ticket, its) => redOrder('kill', its, b, ticket));
    r.el = h('div', { class: 'row dot' }, h('div', { class: 'grow' }, r.name, r.words), r.resume, r.kill);
    p.rows.set(m.id, r); p.list.append(r.el);
  }
  r.name.textContent = m.called; r.words.textContent = m.name && m.how !== 'nothing' ? `${m.words} · ${m.name}` : m.words;
  r.el.className = `row dot${m.trouble ? ' bad' : m.still ? '' : ' warn'}`;
  redFor(r.resume, 'Resume', m.can.resume && !red.words ? [m] : []); redFor(r.kill, 'Kill', m.can.kill && !red.words ? [m] : []);
}
function drawRed() {
  const p = red.parts, t = red.told;
  if (!p || !p.box.isConnected) return;
  const stands = t && t.shown;
  p.box.hidden = !(stands || red.sending || red.words);
  if (p.box.hidden) { clear(p.box); return; }
  if (!p.box.firstChild) addTo(p.box, p.all);
  p.title.textContent = red.sending && !stands ? 'Freezing' : (stands && t.title) || 'Your machines';
  p.by.textContent = stands && t.on && t.by ? `by ${t.by}, ${t.ago_s < 60 ? 'just now' : `${span(t.ago_s)} ago`}` : '';   // (who froze it: not who let it go on)
  p.words.textContent = red.words; p.words.hidden = !red.words;
  p.box.classList.toggle('bad', Boolean(red.words || (stands && t.trouble)));
  p.box.classList.toggle('calm', Boolean(stands && !t.on && !t.trouble && !red.words && !red.sending));
  const its = stands ? t.machines : [];
  for (const [id, r] of p.rows) if (!its.some((m) => m.id === id)) { r.el.remove(); p.rows.delete(id); }
  for (const m of its) redRow(p, m);
  const can = stands && !red.words ? t.can : {};   // (Puck isn't answering, or has yet to: nobody knows what it would be for)
  p.box.classList.toggle('rests', red.rests > 0);
  // Whom they are for: "all" that anything can be done with, "Jacques", "2 of 3" (a print that was paused on purpose goes
  // on only by its own button, and so does one that somebody was sent to, to stop it by hand).
  const busy = its.filter((m) => m.can.resume || m.can.kill).length;
  const whom = (some) => (some.length === 1 ? some[0].called : some.length === busy ? 'all' : `${some.length} of ${busy}`);
  const goes = can.resume ? its.filter((m) => m.can.with_all) : [], ends = can.kill ? its.filter((m) => m.can.kill) : [];
  redFor(p.resume, `Resume ${whom(goes)}`, goes); redFor(p.kill, `Kill ${whom(ends)}`, ends);
  p.leave.hidden = !can.release || Boolean(t.going && !t.trouble); p.leave.textContent = can.resume ? 'Leave them as they are' : 'Done';
  p.before.textContent = (stands && t.hands) || (can.kill ? t.before_kill : ''); p.before.hidden = !p.before.textContent;
  p.hint.hidden = !(can.resume || can.kill);
}

// ── markdown, safely: only shapes, never markup ──
function inline(text) {
  const out = [], re = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*)/g;
  let at = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > at) out.push(text.slice(at, m.index));
    const s = m[0];
    out.push(s[0] === '`' ? h('code', { text: s.slice(1, -1) }) : s.startsWith('**') ? h('strong', { text: s.slice(2, -2) }) : h('em', { text: s.slice(1, -1) }));
    at = m.index + s.length;
  }
  if (at < text.length) out.push(text.slice(at));
  return out;
}
function markdown(text) {
  const box = h('div', { class: 'md' }), lines = String(text || '').split('\n');
  let list = null, para = [], code = null, indented = null;   // (four spaces in front: code as well, line by line)
  const flush = () => { if (para.length) { box.append(h('p', {}, inline(para.join(' ')))); para = []; } list = null; };
  for (const line of lines) {
    if (code) { if (line.startsWith('```')) { box.append(h('pre', { text: code.join('\n') })); code = null; } else code.push(line); continue; }
    if (line.startsWith('```')) { flush(); code = []; continue; }
    if (/^ {4}.*\S/.test(line)) {
      if (!indented) { flush(); box.append(indented = h('pre')); }
      indented.append(`${indented.firstChild ? '\n' : ''}${line.slice(4)}`); continue;
    }
    indented = null;
    const hd = /^(#{1,3})\s+(.*)$/.exec(line);
    if (hd) { flush(); box.append(h(`h${hd[1].length}`, {}, inline(hd[2]))); continue; }
    const li = /^\s*(?:[-*]|\d+\.)\s+(.*)$/.exec(line);
    if (li) { if (para.length) { box.append(h('p', {}, inline(para.join(' ')))); para = []; } if (!list) { list = h('ul'); box.append(list); } list.append(h('li', {}, inline(li[1]))); continue; }
    const bq = /^>\s?(.*)$/.exec(line);
    if (bq) { flush(); box.append(h('blockquote', {}, inline(bq[1]))); continue; }
    if (!line.trim()) { flush(); continue; }
    list = null; para.push(line.trim());
  }
  if (code) box.append(h('pre', { text: code.join('\n') }));
  flush();
  return box;
}

// ── the frame and the way around ──
const PLACES = [['overview', 'Overview'], ['chat', 'Chat'], ['conversations', 'Conversations'], ['notebook', 'Notebook'], ['bench', 'Bench'], ['readings', 'Readings'], ['memory', 'Memory'], ['settings', 'Settings'],
  ['voice', 'Voice'], ['machines', 'Machines'], ['puck', "Puck's own"], ['todo', 'To-do'], ['logs', 'Log'], ['nightly', 'Nightly']];
let stopView = null, signed = null, waitingFixes = 0;
const app = document.getElementById('app');
// The machines with a tab of their own, before the readings they take: whichever of them has a panel (machines/panel.py).
let panels = [], panelsAt = 0;
const places = () => PLACES.flatMap((p) => (p[0] === 'readings' ? [...panels.map((m) => [`machine/${m.id}`, m.title]), p] : [p]));

function drawNav(nav, here) {
  const had = nav.contains(document.activeElement);
  fill(nav, places().map(([id, name]) => h('button', {
    type: 'button', class: id === here ? 'here' : '', 'data-place': id, 'aria-current': id === here ? 'page' : null, onclick: () => goTo(`#/${id}`) },
    name, id === 'puck' && waitingFixes ? h('span', { class: 'count', title: 'fixes waiting for the watch', text: waitingFixes }) : null)));
  const at = $('.here', nav);   // (on a phone there is room for three or four of them: the one you are on is one of those)
  if (at) requestAnimationFrame(() => at.scrollIntoView({ block: 'nearest', inline: 'center' }));
  if (had) onTab(nav);
}
// (the keyboard stays on the tabs when it was on one of them: it fell back to the top of the page at each)
function onTab(nav) { const at = $('.here', nav); if (at) at.focus({ preventScroll: true }); }
function frame(here) {
  const had = !!document.activeElement && !!document.activeElement.closest('nav');
  clear(app);
  const mini = h('canvas', { 'aria-hidden': 'true' });
  const nav = h('nav', { 'aria-label': 'Places' });
  drawNav(nav, here);
  if (Date.now() - panelsAt > 30000) {
    panelsAt = Date.now();
    get('/api/v1/panels').then((r) => {
      const had = JSON.stringify(panels); panels = r.panels;
      if (JSON.stringify(panels) !== had && nav.isConnected) drawNav(nav, here);
    }).catch(() => { panelsAt = 0; });
  }
  const main = h('main');
  app.append(h('header', { class: 'top' }, mini, h('div', { class: 'brand' }, 'Puck', h('small', { text: 'dashboard' })),
    h('div', { class: 'spacer' }), redButton(), h('button', { class: 'btn quiet small', type: 'button', onclick: signOut }, 'Sign out')), nav, redPlace(), main);
  if (had) onTab(nav);
  drawRed(); redLook();
  new Cloud(mini, 220);
  return main;
}

async function signOut() { try { await post('/api/v1/logout'); } catch (e) { /* signed out either way */ } leave(); }
const leave = () => { drafts.clear(); bench.clear(); looks.clear(); finds.clear(); forgetTalk(); signedOut(); };   // (on purpose: nothing that was typed is there for the next one)
function signedOut() {   // (by Puck, a sign-in that ran out: what was being written is there again after the next one)
  if (!signed && $('.login', app)) return;   // (a refusal that comes late: the token is being typed)
  signed = false;
  clearTimeout(red.timer); red.told = null; red.words = '';
  if (stopView) { stopView(); stopView = null; }
  clear(app);
  const input = h('input', { type: 'password', autocomplete: 'off', placeholder: "the dashboard's token", 'aria-label': 'token', spellcheck: 'false' });
  const go = h('button', { class: 'btn', type: 'submit' }, 'Sign in');
  const said = h('p', { class: 'small dim' }, 'On the laptop: ', h('code', { text: 'tools/puck dash --copy' }), ' puts it on the clipboard.');
  const form = h('form', { class: 'card login stack' }, h('canvas', { 'aria-hidden': 'true' }), h('h1', { text: 'Puck' }),
    h('p', { class: 'dim' }, "Everything Puck is and keeps. Sign in with the dashboard's token."), input, go, said);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const token = input.value.trim(); if (!token) return input.focus();
    const ok = await doing(go, () => post('/api/v1/login', { token }));
    if (ok) { input.value = ''; signed = true; signIns++; route(); }
  });
  app.append(form);
  new Cloud($('canvas', form), 520);
  input.focus();
}

// What the address says is put on the page. Within a place it may be for the view that is there already, which has the page as it
// is and opens only what is new: stopView.takes(the rest of the address, show, anew), true if it did. anew: all of it from the start.
let standing = '', link = null;   // the place that is on the page; the link that was followed last, until it has led somewhere
async function route(anew = false) {
  const [place = 'overview', ...rest] = location.hash.replace(/^#\/?/, '').split('/');
  const view = Object.hasOwn(VIEWS, place) ? place : 'overview';
  if (signed === null) {
    try { await get('/api/v1/whoami'); signed = true; } catch (e) { if (e.status === 401) return; signed = true; }
  }
  // (a link with a broken escape in it, "#/notebook/%E0%A4%A", threw here and left the page empty: it is taken as it
  // is, and the view says what it makes of it -- the audit, 2026-12-21)
  const words = (part) => { try { return decodeURIComponent(part); } catch (e) { return part; } }, at = rest.map(words);
  // (show: what a link asked for, or the way back to what had been opened here, is brought into view. A place that is only opened
  // stays at its top; and the way back to it leads to its list, not to the newest that stood below it unasked: listed)
  const led = link && link.to === location.hash ? link.show : null, was = history.state || {};
  const show = led || (was.opened || was.find !== undefined ? opening() : null);
  link = null;
  if (led) history.replaceState({ opened: true }, '');
  if (stopView && stopView.takes && standing === view && stopView.takes(at, show || (was.listed ? null : opening()), anew)) return;
  if (stopView) { stopView(); stopView = null; }
  standing = view;
  const main = frame(view === 'machine' ? `machine/${rest[0] || ''}` : view);
  stopView = VIEWS[view](main, at, show) || null;
}
window.addEventListener('hashchange', () => route());
// Going where the address already is changes nothing in a browser, and a click on it did nothing: on an entry a search
// found of the day that is open, on the reading that was open before a Qubit's were taken in (2026-12-22), on the tab of a
// page that had nothing on it because Puck had been restarting (2027-01-01). A tab's own button draws all of it anew.
const goTo = (to) => { if (location.hash === to) route(true); else location.hash = to; };
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href^="#"]');
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
  link = { to: a.getAttribute('href'), show: opening() };
  if (link.to === location.hash) route();
});

// ── where the page goes ──
// One rule, for every tab and every screen: what was just opened is brought into view if it isn't, once, and never under somebody
// who has gone on meanwhile: who has touched or scrolled anything, picked out words, or written. (On a phone it opens below its
// list, and comes to the top.) Until 2027-01-01 it was a phone's alone, where it came up under whoever was writing by then; and
// on a wide screen a day far down the list opened where nobody saw it.
let moves = 0;
for (const by of ['pointerdown', 'touchmove', 'wheel', 'keydown', 'input']) document.addEventListener(by, () => { moves++; }, { capture: true, passive: true });
// At the touch: what it gives is called with what was opened, once that is there (and with which part of it is to be seen).
const opening = () => { const n = ++moves; return (el, part = el) => { if (el && n === moves) { moves++; bringUp(el, part); } }; };
const onAPhone = () => matchMedia('(max-width: 760px)').matches;
const calmly = () => (matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth');
// (the lower edge of what stays at the top: the tabs, and the red bar while there is one)
const lid = () => Math.max(0, ...[...document.querySelectorAll('nav, .redbar')].map((x) => x.getBoundingClientRect().bottom));
const seen = (el) => { const { top } = el.getBoundingClientRect(); return top > lid() - 12 && top < window.innerHeight - 80; };
function bringUp(el, part = el) {
  if (!onAPhone() && seen(el)) return;
  const on = part.closest('.card'), over = on ? part.getBoundingClientRect().top - on.getBoundingClientRect().top : 0;   // (the first entry of a day: with the day's name over it)
  part.style.scrollMarginTop = `${Math.round(Math.min(lid() + 12 + (over < 90 ? over : 0), window.innerHeight - 160))}px`;   // (a red bar with three machines is half a phone)
  part.scrollIntoView({ block: part === el ? 'start' : 'nearest', behavior: calmly() });
}

// ── a list, and what is picked from it ──
// The notebook's days, the night's reports, the readings: what is picked opens beside the list, and on a phone below it, without
// the page being drawn again. (That put it back at its top, and a day that was touched on a phone seemed to do nothing at all,
// however often, 2026-12-31.) Its row lights up, and its dot breathes until it is there (app.css); it is
// asked for once, however often it is touched meanwhile. What stood there makes room for it after a moment: nobody is to read
// one sample's numbers under another's name. If it can't be had, that is said there, and touching it again asks again.
//   load(key)        what it is, from Puck
//   draw(key, what)  puts it there
//   say(key, words)  puts only its name there, and these words
// (The address is the new one a moment before the page is: who has just gone elsewhere isn't called back by what comes then.)
const stillAt = (place) => location.hash.split('/')[1] === place;
const nowAt = (to) => { if (location.hash === to) history.replaceState({ opened: true }, ''); else history.pushState({ opened: true }, '', to); };
const MAKES_ROOM_MS = 400;
function picking(list, pane, { load, draw, say }) {
  let key = '', shown = null, as = '', coming = null;   // what is picked; what stands there, and as what it came; what is on its way
  const mark = () => {
    for (const row of list.querySelectorAll('[data-pick]')) {
      const here = row.dataset.pick === key;
      row.classList.toggle('here', here); row.classList.toggle('coming', here && !!coming);
      if (here) row.setAttribute('aria-current', 'true'); else row.removeAttribute('aria-current');
    }
  };
  function fetched(k, anew) {
    const it = coming = { k };
    mark();
    return it.done = comes(it, k, anew);
  }
  async function comes(it, k, anew) {
    const room = shown === k ? 0 : setTimeout(() => {   // (as high as it was: the list above it stays where it is)
      if (coming !== it) return;
      pane.style.minHeight = `${pane.getBoundingClientRect().height}px`;
      shown = null; say(k, h('p', { class: 'dim' }, 'Opening…'));
    }, MAKES_ROOM_MS);
    try {
      const what = await load(k), now = JSON.stringify(what);
      if (coming !== it) return;   // (another one was picked meanwhile: this one's words don't take its place)
      if (anew || shown !== k || as !== now) { draw(k, what); shown = k; as = now; }   // (the same again: words picked out in it stay picked out)
    } catch (e) {
      if (coming !== it || e.status === 401) return;
      if (shown === k) missed(e); else { shown = null; say(k, h('p', { class: 'amber' }, e.message)); }
    } finally {
      clearTimeout(room);
      if (coming === it) { coming = null; pane.style.minHeight = ''; mark(); }
    }
  }
  return {
    mark,
    async pick(k, show = null, what = () => [pane], changed = false) {   // (what of it is to be seen; changed: an answer that is on its way may be from before that)
      key = k;
      await (changed || !coming || coming.k !== k ? fetched(k, changed) : coming.done);
      if (show && key === k) show(...what());
    },
    again: () => (key && shown === key ? fetched(key, true) : null),   // (it was changed from here)
    shows: () => shown,
    drop() { coming = null; key = ''; shown = null; pane.style.minHeight = ''; mark(); },   // (something else stands there now)
  };
}
// A row of such a list: picked by a touch, by Enter, or by the space bar, as any button is.
const pickable = (key, pick, props, ...kids) => h('div', { tabindex: '0', 'data-pick': key, onclick: () => pick(key),
  onkeydown: (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) { e.preventDefault(); pick(key); } }, ...props }, ...kids);

function card(title, ...kids) { return h('section', { class: 'card' }, title ? h('h2', { text: title }) : null, ...kids); }
// A look that failed behind something that was done: that is said still. ("Noted." was gone within a millisecond, and it read as if the
// note was lost.)
function missed(e) {
  const t = $('.toast'), just = t ? t.textContent : '';
  if (!just.endsWith(e.message)) toast(t && !t.classList.contains('amber') ? `${just} ${e.message}` : e.message, 'amber');
}
// Why something isn't there, in its place and under its name, and a button to ask for it again. What is there already stays, and
// that is said in passing: one look that failed had taken all of the days off the page.
function fail(where, e) {
  if (e.status === 401) return;   // (signed out: the page is gone)
  const kids = [...where.children], name = kids[0] && kids[0].tagName === 'H2' ? kids[0] : null, was = kids.find((x) => x.classList.contains('failed'));
  if (kids.some((x) => x !== name && x !== was)) return missed(e);
  if (was && was.firstChild.textContent === e.message) return;   // (said already: the button stays the same one, under a finger perhaps)
  fill(where, name, h('div', { class: 'failed split' }, h('p', { class: 'amber grow', role: 'alert' }, e.message), h('button', { class: 'btn small', type: 'button', onclick: () => route(true) }, 'Try again')));
}

// ── overview ──
function overview(main) {
  const big = h('canvas', { 'aria-hidden': 'true' }), cloud = new Cloud(big, 900);
  const head = h('div', { class: 'big', text: 'Puck' }), said = h('div', { class: 'said' }), chips = h('div', { class: 'chips' });
  const grid = h('div', { class: 'grid' });
  main.append(h('div', { class: 'hero' }, big, h('div', {}, head, said, h('div', { style: { 'margin-top': '10px' } }, chips))), grid);
  const slots = {};
  for (const id of ['brain', 'speech', 'bodies', 'timers', 'machine', 'waiting', 'storage', 'nightly', 'code']) grid.append(slots[id] = h('section', { class: 'card' }));
  let timersShown = null;
  // (as the watch and the puck have them: a label or none, the whole seconds left; to the second, for an incubation)
  const left = (s) => (s >= 60 && s < 3600 ? `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s left` : `${span(s)} left`);
  const timerText = (t) => `${t.label || 'a timer'} · ${t.ringing ? 'ringing' : left(t.remaining)}${t.snoozed ? ', snoozed' : ''}`;
  const drawTimers = (connected) => {
    if (timersShown === connected && slots.timers.firstChild) return;
    timersShown = connected;
    const ask = h('button', { class: 'btn small', type: 'button' }, 'Ask for them');
    const said = h('div');
    ask.addEventListener('click', async () => {
      const r = await doing(ask, () => get('/api/v1/timers'));
      if (!r) return;
      fill(said, r.bodies.length ? r.bodies.map((b) => [h('div', { class: 'tiny dim', text: b.answered ? `on the ${b.body}` : `the ${b.body} didn't answer` }),
        (Array.isArray(b.timers) ? b.timers : b.timers && Array.isArray(b.timers.timers) ? b.timers.timers : []).map((t) => h('div', { class: 'row dot warn' }, h('div', { class: 'grow', text: timerText(t) }))),
        b.answered && !(Array.isArray(b.timers) ? b.timers.length : b.timers && b.timers.timers && b.timers.timers.length) ? h('p', { class: 'empty', text: 'No timers running.' }) : null]) :
        h('p', { class: 'empty', text: r.note }));
    });
    fill(slots.timers, h('h2', { text: 'Timers' }), connected ? [h('p', { class: 'small dim', text: 'They live on the watch: it is connected, so it can be asked.' }), ask, said] :
      h('p', { class: 'empty', text: 'They live on the watch: they can be asked for while it is connected.' }));
  };
  // The app on the watch, by what it said when it last asked where its Puck is, and how its update gets on (watchapp.py).
  const watchApp = (w) => !w ? [] : [
    ...w.watches.map((x) => h('p', { class: 'small dim' + (x.trouble || x.why_not ? ' amber' : ''), text: [`the watch's app: ${x.app || 'unknown'}`,
      !x.update ? null : x.why_not ? `${x.update} is out, but ${x.why_not}` : `${x.update} ${x.fetched ? 'is on the watch and goes in' : 'is out, and goes in'} ${x.when} when you aren't using it`,
      x.trouble ? `last time it didn't: ${x.trouble}` : null].filter(Boolean).join(' · ') })),
    w.wrong ? h('p', { class: 'small amber', text: `The watch app published here isn't offered: ${w.wrong}.` }) : null,
    w.ahead_of_this_server ? h('p', { class: 'small dim', text: `The watch app ${w.published} waits here until this server is updated too.` }) : null].filter(Boolean);
  let nightlyAt = 0, storageAt = 0, last = null, lastAt = 0;
  // (the red bar hears of it within a second, and this page every eight: "Your machines are frozen" stood over two that were
  // running again. Whichever of the two was told last)
  const frozen = () => (red.told && red.at >= lastAt ? red.told.on : last.frozen);
  red.onChange = () => { if (last) show(last); };
  const show = (s) => {
    const b = s.brain, sp = s.speech, sys = s.system, puck = s.puck;
    waitingFixes = s.fixes_waiting || 0;
    // (by its place, not its position: a tab added before it once moved this count onto Settings)
    const fixesTab = $('nav button[data-place="puck"]');
    let badge = fixesTab && $('.count', fixesTab);
    if (fixesTab && waitingFixes) { if (!badge) fixesTab.append(badge = h('span', { class: 'count' })); badge.textContent = waitingFixes; }
    else if (badge) badge.remove();
    // (without its speech models nobody can talk to it: that comes before anything else)
    const [colour, words] = sp.ready === false ? (sp.trouble ? ['255,77,94', "Puck can't hear or speak"] : ['255,181,71', 'Puck is starting']) :
      frozen() ? ['255,77,94', redSays()] :
      b.lent ? ['255,181,71', "Puck's brain is lent"] : b.ok === false ? ['255,77,94', "Puck can't think right now"] : s.standing_down ? ['255,181,71', 'Puck is standing down'] : ['94,242,214', 'Puck is well'];
    cloud.colour(colour); head.textContent = words;
    said.textContent = `${puck.version ? `version ${puck.version}` : 'version unknown'} · up ${span(puck.up_s)} · ${s.bodies.filter((x) => !x.sim).length ? 'talking with you' : 'nobody connected'}`;
    fill(chips, 
      b.lent ? chip('brain lent', 'warn') : chip(b.ok === false ? 'brain unreachable' : `brain: ${short(b.model)}`, b.ok === false ? 'bad' : ''),
      chip(sp.ready ? `hears with ${sp.hears_with || '?'}` : 'not hearing', sp.ready ? (sp.hearing_trouble ? 'warn' : '') : 'bad'),
      chip(sp.voice_on ? `voice on the ${sp.voice_on}` : 'no voice', sp.voice_on ? '' : 'warn'),
      frozen() ? chip(redSays() === 'Your machines are frozen' ? 'machines frozen' : 'freeze is on', 'bad') : chip(s.standing_down ? 'standing down' : `${s.machines ?? '?'} machines`, s.standing_down ? 'warn' : ''),
      waitingFixes ? chip(`${waitingFixes} fix${waitingFixes > 1 ? 'es' : ''} waiting on the watch`, 'warn') : null,
      s.reached_from_away ? chip('reachable from away') : chip('home only', 'off'));
    if (pickedIn(grid)) return;
    fill(slots.brain, h('h2', { text: 'Brain' }), kv(
      'model', b.model || '—', 'where', b.place || '—', 'last answered', b.worked_s_ago === null ? 'not yet' : `${span(b.worked_s_ago)} ago`,
      'last trouble', b.failed_s_ago === null ? 'none' : `${span(b.failed_s_ago)} ago`,
      b.crowded_out_by ? 'crowded out by' : null, b.crowded_out_by || null),
      b.lent || b.trouble ? h('p', { class: 'amber small', text: b.lent ? `Puck's brain is ${b.lent}.` : b.trouble }) : null);
    fill(slots.speech, h('h2', { text: 'Hearing and voice' }), kv(
      'ready', sp.ready ? 'yes' : 'no', 'hears with', sp.hears_with || '—', 'speaks as', sp.voice || '—', 'voice runs on', sp.voice_on || '—'),
      sp.trouble ? h('p', { class: 'amber small', text: sp.trouble }) : null,
      sp.hearing_trouble ? h('p', { class: 'amber small', text: 'The main ear had trouble: hearing with the spare one.' }) : null);
    fill(slots.bodies, h('h2', { text: 'Connected now' }),
      s.bodies.length ? s.bodies.map((x) => h('div', { class: `row dot${x.busy ? ' warn' : ''}` }, h('div', { class: 'grow' },
        `${x.sim ? 'simulator' : x.kind}${x.model ? ` · ${x.model}` : ''}`, h('div', { class: 'small dim' },
          [x.away ? 'away, through Funnel' : 'at home', x.listening ? 'listening' : null, x.busy ? 'thinking or speaking' : null, x.app ? `app ${x.app}` : null].filter(Boolean).join(' · '))))) :
        h('p', { class: 'empty', text: 'Nobody: the watch connects when you talk to Puck.' }), ...watchApp(s.watch_app));
    drawTimers(s.bodies.some((x) => !x.sim && (x.kind === 'watch' || x.kind === 'puck')));
    const mem = sys.memory || {}, used = mem.total ? 1 - (mem.available || 0) / mem.total : 0;
    const disk = s.disk || {}, full = disk.total ? 1 - disk.free / disk.total : 0;
    fill(slots.machine, h('h2', { text: 'The box' }),
      h('div', { class: 'small dim', text: `memory: ${bytes(mem.total - mem.available)} of ${bytes(mem.total)} in use · Puck holds ${bytes(sys.puck_memory)}` }), dots(used, 24, used > 0.9 ? 'bad' : used > 0.75 ? 'warn' : ''),
      h('div', { class: 'small dim', text: `disk: ${bytes(disk.free)} free of ${bytes(disk.total)}` }), dots(full, 24, full > 0.92 ? 'bad' : full > 0.8 ? 'warn' : ''),
      kv('load', (sys.load || []).join(' · ') || '—', 'processors', sys.cpus || '—',
        'warmest', sys.warmest_c ? `${sys.warmest_c} °C` : '—', 'up', span(sys.up_s)));
    fill(slots.waiting, h('h2', { text: 'Waiting and kept' }), kv(
      'fixes for the watch', String(s.fixes_waiting ?? '—'), 'to-do, open', String(s.todo_open ?? '—'), 'wishes, open', String(s.wishes_open ?? '—'), 'bugs, open', String(s.bugs_open ?? '—'),
      'facts remembered', String(s.facts ?? '—'), 'routines', String(s.routines ?? '—')));
    fill(slots.code, h('h2', { text: 'Code' }), kv('version', puck.version || '—', 'released', puck.released || '—',
      'commit', puck.code && puck.code.commit ? `${puck.code.commit}${puck.code.dirty ? ' (with changes)' : ''}` : 'not known here',
      'runs as', puck.unit && puck.unit.unit ? `${puck.unit.unit}${puck.unit.possible ? ', restarts itself' : ''}` : 'by hand'), puck.news.length ? h('ul', { class: 'small dim' }, puck.news.map((n) => h('li', { text: n }))) : null);
  };
  // How it was is no answer to how it is ("Puck is well" stayed over a box that was off).
  const lost = (e) => {
    cloud.colour('85,98,94'); fill(chips);
    const [what, why] = e.status ? ["Puck can't say how it is", e.message] : e.message.split(': ');
    head.textContent = what;
    said.textContent = [why, slots.brain.firstChild ? 'below is how it was' : ''].filter(Boolean).join(' · ');
  };
  const stopStatus = every(8000, async () => {
    const asked = Date.now();
    try {
      last = await get('/api/v1/status'); lastAt = asked; show(last);
      if (red.told && last.frozen !== red.told.on) redLook();
    } catch (e) { if (e.status !== 401) lost(e); }
    if (Date.now() - nightlyAt > 60000) { nightlyAt = Date.now(); get('/api/v1/nightly').then((n) => {
      fill(slots.nightly, h('h2', { text: 'Nightly jobs' }), n.jobs.length ? n.jobs.map((j) => h('div', { class: `row dot${j.result && j.result !== 'success' ? ' warn' : ''}${j.running ? '' : ''}` },
        h('div', { class: 'grow' }, j.about, h('div', { class: 'small dim', text: `last ${when(j.last)}${j.result && j.result !== 'success' ? ` (${j.result})` : ''} · next ${when(j.next)}${j.running ? ' · running now' : ''}` })))) :
        h('p', { class: 'empty', text: "systemd doesn't run Puck's nightly jobs on this machine." }));
    }).catch(() => {}); }
    if (Date.now() - storageAt > 60000) { storageAt = Date.now(); get('/api/v1/storage').then((st) => {
      const top = st.data.slice(0, 7);
      fill(slots.storage, h('h2', { text: 'What Puck keeps' }), h('div', { class: 'small dim', text: `data ${bytes(st.data_bytes)} · notebook ${bytes(st.notebook_bytes)}` }),
        top.map((p) => h('div', { class: 'row dot' }, h('div', { class: 'grow' }, p.name, h('span', { class: 'small dim', text: `  ${bytes(p.bytes)}${p.folder ? ` · ${p.files} files` : ''}` })))));
    }).catch(() => {}); }
  });
  return stopStatus;
}
const short = (model) => String(model || '?').split('/').pop();

// ── notebook ──
// An entry's own words, and what Puck put on top of them (a short version, what to check, what comes later), told apart.
const own = (e) => (e.puck ? e.words : e.text);
function byPuck(p) {
  return h('div', { class: 'bypuck' }, h('div', { class: 'tiny teal', text: p.lines.length ? 'In short, by Puck' : 'By Puck' }),
    p.title ? h('b', { text: p.title }) : null, p.lines.length ? h('ul', {}, p.lines.map((x) => h('li', { text: x }))) : null,
    p.notes.map(([what, x]) => h('div', { class: 'small' }, h('b', { class: what === 'To check' ? 'amber' : 'teal', text: `${what}: ` }), x)));
}
const entryWords = (e) => [e.puck ? byPuck(e.puck) : null, h('div', { class: 'pre', text: own(e) })];
// What was looked for, and the entry they went on to from there: the way back brings both again. (Words, so they are in this
// page's memory only. The browser's own, which it writes down, has nothing but the number.)
const finds = new Map();   // its id -> {words, hit: "day/index"} (a number counted from 0 again after the page was loaded anew, and Back led to another search)
function notebookView(main, [asked, nth], show) {
  let day = asked, left = false, days = [], all = false, opened = 0;   // (opened: how many times something was, here)
  if (nth !== undefined && !show) show = opening();   // (an entry that was found, its link opened in a tab of its own)
  const list = h('div', { class: 'days' }), pane = h('div', { class: 'stack result' });
  const search = h('input', { type: 'search', placeholder: 'Find in the notebook', 'aria-label': 'find in the notebook' });
  const hits = h('div', { class: 'small hits', 'aria-live': 'polite' });   // (what is found may stand out of sight, on a phone below everything else: how many, and the way there; and what went wrong)
  const box = writing(h('textarea', { placeholder: 'A new entry, now (as "note that ..." does)', 'aria-label': 'new entry' }), 'entry');
  const add = h('button', { class: 'btn', type: 'button' }, 'Note it');
  addTo(main, h('h1', { text: 'Notebook' }), h('div', { class: 'cols' },
    h('div', { class: 'stack' }, card(null, search, hits), card('Days', list)),
    h('div', { class: 'stack' }, card('New entry', box, h('div', { class: 'split', style: { 'margin-top': '8px' } }, h('div', { class: 'grow small dim', text: 'Goes into today, with the time.' }), add)), pane)));
  add.addEventListener('click', async () => {
    const typed = box.value, text = typed.trim(); if (!text) return box.focus();
    const show = opening(), then = [opened, search.value], still = () => !left && stillAt('notebook') && opened === then[0] && search.value === then[1];
    const r = await doing(add, () => addOnce('/api/v1/notebook/entries', 'entry', text), 'Noted.');
    if (!r) return;
    sent('entry', typed);
    if (left) return;
    // (who has opened another day by now, or looks for something, stays there; so does an entry that is being changed)
    if (!still() || (r.day !== day && $('[data-draft]', pane))) return loadDays();
    nowAt(`#/notebook/${r.day}`); day = r.day;
    await loadDays();
    if (still()) open(day, show, () => [pane, [...pane.querySelectorAll('.entry')].pop()], true);   // (the last one of its day, which may be a long one)
  });
  let found = 0;
  const look = async () => {   // (true once what was found is there, or that it couldn't be looked for)
    const q = search.value.trim(); clear(hits); if (!q) { if (day) it.pick(day); else clear(pane); return false; }
    const slow = setTimeout(() => { if (search.value.trim() === q) fill(hits, h('span', { class: 'dim', text: 'Looking…' })); }, MAKES_ROOM_MS);
    const mine = () => !left && search.value.trim() === q;   // (not typed on since: a shorter word finds more, and its answer came after the one asked for last)
    try {
      const r = await get(`/api/v1/notebook/search?q=${encodeURIComponent(q)}`), n = `${r.found.length}${r.found.length >= 100 ? '+' : ''}`;
      if (!mine()) return false;
      it.drop(); clear(hits);
      fill(pane, card(`Found ${n}`, r.found.length ? r.found.map((f) => h('div', { class: 'entry', 'data-hit': `${f.day}/${f.index}` },
        h('div', { class: 'when' }, h('a', { href: `#/notebook/${f.day}/${f.index}`, class: 'teal', text: `${f.day} ${f.heading}`, onclick: () => wentOn(q, f) })), entryWords(f))) :
        h('p', { class: 'empty', text: 'Nothing has those words.' })));
      if (onAPhone() || !seen(pane)) fill(hits, r.found.length ? h('button', { class: 'btn quiet small', type: 'button', onclick: () => bringUp(pane) }, `${n} found: show`) : h('span', { class: 'dim', text: 'Nothing has those words.' }));
    } catch (e) {
      if (!mine() || e.status === 401) return false;
      it.drop(); fill(pane, card(`“${q}”`, h('p', { class: 'amber' }, e.message)));
      fill(hits, h('div', { class: 'split' }, h('span', { class: 'amber grow', text: e.message }), h('button', { class: 'btn quiet small', type: 'button', onclick: look }, 'Look again')));
    } finally { clearTimeout(slow); }
    return true;
  };
  const wentOn = (q, f) => { const id = newId(); finds.set(id, { words: q, hit: `${f.day}/${f.index}` }); history.replaceState({ find: id }, ''); };
  function backTo(show) {   // (to what had been looked for here, when that is where the way back leads)
    const was = finds.get((history.state || {}).find);
    if (!was) return false;
    search.value = was.words;
    look().then((there) => { if (there && show) show([...pane.querySelectorAll('[data-hit]')].find((x) => x.dataset.hit === was.hit) || pane); });
    return true;
  }
  search.addEventListener('input', () => { clearTimeout(found); found = setTimeout(look, 250); });
  search.addEventListener('keydown', async (e) => {
    if (e.key !== 'Enter' || !search.value.trim()) return;
    clearTimeout(found);
    const show = opening();
    if (await look()) { if (onAPhone() || !seen(pane)) search.blur(); show(pane); }   // (a phone's keyboard goes as well)
  });
  const it = picking(list, pane, {
    load: (d) => get(`/api/v1/notebook/day/${d}`), draw: drawDay, say: (d, words) => fill(pane, card(dayName(d), words)) });
  const entry = (n) => () => [(n !== undefined && pane.querySelector(`[data-nth="${Number(n)}"]`)) || pane];
  function open(d, show, what, changed) {
    clearTimeout(found); search.value = ''; clear(hits);
    day = d; opened++;
    if (days.length && ![...list.querySelectorAll('[data-pick]')].some((row) => row.dataset.pick === d)) drawDays();
    return it.pick(d, show, what, changed);
  }
  const pick = (d) => { nowAt(`#/notebook/${d}`); open(d, opening()); };
  const dayRow = (d) => pickable(d.day, pick, { class: 'row dot', role: 'button' },
    h('div', { class: 'grow' }, d.day, h('div', { class: 'tiny dim', text: `${d.entries} entr${d.entries === 1 ? 'y' : 'ies'}${d.history ? ` · ${d.history} earlier version${d.history > 1 ? 's' : ''}` : ''}` })));
  function drawDays() {   // (the last two weeks, and the one that is open)
    const some = days.filter((d, i) => all || i < 14 || d.day === day);
    redrawn(() => fill(list, days.length ? [some.map(dayRow), some.length < days.length ? h('button', { class: 'btn quiet small', type: 'button', onclick: () => { all = true; drawDays(); } }, `All ${days.length} days`) : null] :
      h('p', { class: 'empty', text: 'No notes yet.' })));
    it.mark();
  }
  async function loadDays() {
    try {
      ({ days } = await get('/api/v1/notebook/days'));
      const newest = !day && !left && stillAt('notebook') && days.length > 0;
      if (newest) day = days[0].day;
      drawDays();
      // (shown here, under its own address: going there drew the page again, and took what had been typed on it by then
      // -- or whoever had gone somewhere else meanwhile)
      if (newest) { history.replaceState({ listed: true }, '', `#/notebook/${day}`); if (!search.value.trim()) it.pick(day); }
    } catch (e) { fail(list, e); }
  }
  // This day's drafts, each by the entry it is about: the one whose words are still the same, or else (changed since) the
  // only one of that time. The rest have none any more.
  function changing(d, entries) {
    const by = new Map(), alone = [];
    for (const [key, x] of [...drafts]) {
      if (x.day !== d) continue;
      const same = entries.find((e) => e.sha === x.sha), then = entries.filter((e) => e.heading === x.heading);
      if (same) by.set(same, key);
      else if (x.text === x.was) drafts.delete(key);   // (nothing was written yet)
      else if (then.length === 1 && !by.has(then[0])) by.set(then[0], key);
      else alone.push(key);
    }
    return [by, alone];
  }
  function drawDay(d, r) {
    const [by, alone] = changing(d, r.entries);
    const entries = card(dayName(d), alone.map((key) => homeless(key, `The entry of ${drafts.get(key).heading} you were changing isn't there any more. What you wrote:`,
      'Note it', '/api/v1/notebook/entries', 'Noted, as a new entry of today.', () => { showDay(d); loadDays(); })),
    r.entries.length ? r.entries.map((e) => entryView(d, e, by.get(e))) : h('p', { class: 'empty', text: 'Every entry of this day was taken out.' }));
    const history = h('details', {}, h('summary', { text: 'Earlier versions' }));
    history.addEventListener('toggle', () => { if (history.open) showHistory(d, history); });
    redrawn(() => fill(pane, entries, card(null, history)));
  }
  const showDay = (d) => { if (it.shows() === d) it.again(); };   // (it was changed from here. When another one stands there by now, that is left alone)
  // New words for an entry of theirs. Puck's lines on top stay (the file has them in one); and where Puck put them there
  // just now, while the words were being changed here, that is no other change.
  async function rewrite(d, e, words) {
    const send = (x) => post(`/api/v1/notebook/day/${d}/entry`, { index: x.index, sha: x.sha, text: x.puck ? `${x.puck.block}\n\n${words}` : words });
    try { return await send(e); } catch (err) {
      if (err.status !== 409) throw err;
      const now = (await get(`/api/v1/notebook/day/${d}`)).entries.filter((x) => x.heading === e.heading && own(x) === own(e));
      if (now.length !== 1 || now[0].sha === e.sha) throw err;
      return send(now[0]);
    }
  }
  function entryView(d, e, draft) {
    const text = h('div', { class: 'pre', text: own(e) });
    const node = h('div', { class: 'entry', 'data-nth': e.index }, h('div', { class: 'when', text: e.heading }), e.puck ? byPuck(e.puck) : null, text);
    const tools = h('div', { class: 'tools' });
    function open(key) {
      const x = drafts.get(key), area = writing(h('textarea', {}), key, x);
      const save = h('button', { class: 'btn small', type: 'button' }, 'Keep this');
      const back = h('button', { class: 'btn quiet small', type: 'button', onclick: () => { drafts.delete(key); showDay(d); } }, 'Never mind');
      save.addEventListener('click', async () => {
        const words = area.value;
        const ok = await doing(save, () => rewrite(d, e, words), 'Changed. The old words are kept in its earlier versions.',
          (err) => { if (err.status === 409) showDay(d); });
        if (ok) { settled(key, words); showDay(d); }
      });
      // (changed since, by voice or on another page: nothing takes the place of words that weren't seen)
      if (x.sha === e.sha || x.was === own(e)) text.replaceWith(area);
      else { text.before(h('div', { class: 'tiny amber', text: 'It changed while you were writing. It says now:' })); text.after(area); }
      fill(tools, save, back);
      return area;
    }
    const change = h('button', { class: 'btn small', type: 'button' }, 'Change');
    change.addEventListener('click', () => {
      const key = `change ${d} ${e.sha}`;
      drafts.set(key, { day: d, heading: e.heading, sha: e.sha, was: own(e), text: own(e) });
      open(key).focus();
    });
    const out = sure('Take out', 'Sure? (kept as an earlier version)', async (b) => {
      const ok = await doing(b, () => post(`/api/v1/notebook/day/${d}/entry/remove`, { index: e.index, sha: e.sha }), 'Taken out. It can be put back from its earlier versions.');
      if (ok) { showDay(d); loadDays(); }
    });
    const bare = !e.puck ? null : sure("Take off Puck's lines", 'Sure? Your words stay', async (b) => {
      if (await doing(b, () => post(`/api/v1/notebook/day/${d}/entry`, { index: e.index, sha: e.sha, text: e.words }), 'Taken off. Puck leaves this one alone from now on.',
        (err) => { if (err.status === 409) showDay(d); })) showDay(d);
    });
    addTo(tools, change, bare, out); node.append(tools);
    if (draft) open(draft);
    return node;
  }
  async function showHistory(d, into) {
    try {
      const r = await get(`/api/v1/notebook/day/${d}/history`);
      for (const old of into.querySelectorAll('.entry, .empty, .split')) old.remove();
      if (!r.versions.length) return addTo(into, h('p', { class: 'empty', text: 'None: nothing of this day was changed from here.' }));
      for (const v of r.versions) {
        const back = h('button', { class: 'btn small', type: 'button' }, 'Put back');
        back.addEventListener('click', async () => { if (await doing(back, () => post(`/api/v1/notebook/day/${d}/history/put-back`, { id: v.id }), 'Put back, as an entry of its own.')) showDay(d); });
        const drop = sure('Delete for good', 'Sure? It cannot come back', async (b) => { if (await doing(b, () => post(`/api/v1/notebook/day/${d}/history/delete`, { id: v.id }), 'Deleted for good.')) showHistory(d, into); });
        addTo(into, h('div', { class: 'entry' }, h('div', { class: 'when', text: `${v.heading} · ${v.op === 'change' ? 'before a change' : 'taken out'} ${when(v.at)}` }), h('div', { class: 'dim' }, entryWords(v)), h('div', { class: 'tools' }, back, drop)));
      }
      addTo(into, h('div', { class: 'split', style: { 'margin-top': '8px' } }, h('div', { class: 'grow' }),
        sure("Delete all of this day's", 'Sure? None can come back', async (b) => { if (await doing(b, () => post(`/api/v1/notebook/day/${d}/history/delete`, { all: true }), 'Deleted for good.')) { showHistory(d, into); loadDays(); } })));
    } catch (e) { fail(into, e); }
  }
  const back = backTo(show);
  Promise.all([loadDays(), day && !back ? it.pick(day) : null]).then(() => { if (show && !left && !back) show(...entry(nth)()); });   // (both: the days stand above it on a phone)
  return Object.assign(() => { left = true; }, {
    takes([d, n], show, anew) {
      if (anew || !d || !days.length) return false;   // (the tab's own button; or the days never came, and all of it is asked for again)
      if (backTo(show)) { day = d; it.mark(); } else open(d, show, entry(n));
      return true;
    } });
}

// ── memory ──
function memoryView(main) {
  const factsCard = card('What Puck remembers'), convCard = card('Conversations now'), receiptsCard = card('Deleted for good: the receipts');
  const usualCard = card('What it has learned from your lab entries');
  const filter = h('input', { type: 'search', placeholder: 'Filter', 'aria-label': 'filter facts' });
  const box = writing(h('input', { type: 'text', placeholder: 'Remember that…', 'aria-label': 'a new fact' }), 'remember');
  const keep = h('button', { class: 'btn', type: 'button' }, 'Remember');
  main.append(h('h1', { text: 'Memory' }), h('div', { class: 'stack' }, card(null, h('div', { class: 'split' }, h('div', { class: 'grow' }, box), keep)), factsCard, usualCard, convCard, receiptsCard));
  keep.addEventListener('click', async () => {
    const typed = box.value, text = typed.trim(); if (!text) return box.focus();
    const r = await doing(keep, () => post('/api/v1/memory/remember', { text }), (r) => r.said);
    if (r) { sent('remember', typed); loadFacts(); }
  });
  let facts = null;   // (not known yet)
  // (the filter stands outside of what it draws again: taken out and put back it lost the keyboard at every letter)
  const known = $('h2', factsCard), list = h('div');
  addTo(factsCard, filter, list);
  filter.addEventListener('input', () => drawFacts());
  function drawFacts() {
    if (!facts) return;
    const q = filter.value.trim().toLowerCase(), shown = facts.filter((f) => !q || f.text.toLowerCase().includes(q) || f.about.join(' ').toLowerCase().includes(q));
    known.textContent = `What Puck remembers (${facts.length})`;
    // (the words for a fact that isn't there any more: changed or forgotten since, by voice or on another page)
    const alone = [...drafts].filter(([key, x]) => x.fact && !facts.some((f) => factKey(f) === key));
    for (const [key, x] of alone) if (x.text === x.was) drafts.delete(key);
    redrawn(() => fill(list, alone.filter(([key]) => drafts.has(key)).map(([key]) => homeless(key, "The fact you were changing isn't there any more. What you wrote:", 'Remember it', '/api/v1/memory/remember', 'Kept.', loadFacts)),
      shown.length ? shown.map(factView) : h('p', { class: 'empty', text: facts.length ? 'None like that.' : 'Nothing yet. Say "remember that …", or write it above.' })));
  }
  const factKey = (f) => `fact ${f.on} ${f.text}`;
  function factView(f) {
    const key = factKey(f);
    const words = h('div', { class: 'grow' }, h('div', { text: f.text }), h('div', { class: 'tiny dim' },
      [f.on ? `learned ${f.on}` : 'written by you', f.told ? 'you asked' : null, f.kind || null, f.about.length ? `about ${f.about.join(', ')}` : null].filter(Boolean).join(' · ')),
      f.from.length ? h('details', { class: 'tiny' }, h('summary', { text: 'what it was learned from' }), f.from.map((w) => h('div', { class: 'dim pre', text: `“${w}”` }))) : null);
    function open() {
      const input = writing(h('input', { type: 'text' }), key, drafts.get(key)), save = h('button', { class: 'btn small', type: 'button' }, 'Keep this');
      save.addEventListener('click', async () => {
        const typed = input.value;
        const ok = await doing(save, () => post('/api/v1/memory/change', { text: f.text, on: f.on, new: typed }), 'Changed.', (err) => { if (err.status === 409) loadFacts(); });
        if (ok) { settled(key, typed); loadFacts(); }
      });
      fill(words, input, h('div', { class: 'split', style: { 'margin-top': '6px' } }, save, h('button', { class: 'btn quiet small', type: 'button', onclick: () => { drafts.delete(key); drawFacts(); } }, 'Never mind')));
      return input;
    }
    if (drafts.has(key)) open();
    const change = h('button', { class: 'btn small', type: 'button' }, 'Change');
    change.addEventListener('click', () => { if (!drafts.has(key)) drafts.set(key, { fact: true, was: f.text, text: f.text }); open().focus(); });
    const forget = sure('Forget', "Sure? Puck won't learn it again", async (b) => { if (await doing(b, () => post('/api/v1/memory/forget', { text: f.text, on: f.on }), 'Forgotten.')) { drafts.delete(key); loadFacts(); } });
    // Delete for good: first what it would delete (what you said, when), then exactly that, or nothing.
    const gone = h('button', { class: 'btn small', type: 'button' }, 'Delete for good');
    gone.addEventListener('click', () => preview());
    async function preview() {
      const p = await doing(gone, () => post('/api/v1/memory/delete/preview', { text: f.text, on: f.on }), '', (err) => { if (err.status === 409) loadFacts(); });
      if (!p) return false;
      if (!p.exchanges.length) { toast('Nothing kept that it was learned from (or too short to tell apart): Forget takes it out of the memory.', 'amber'); return false; }
      // (they went without a word on the page: a dozen things you had told it, one of them the fact you meant)
      const others = p.facts || [];
      const go = sure(`Delete ${others.length ? 'all of this' : `these ${p.exchanges.length}`} for good`, 'Sure? They cannot come back', async (b) => {
        // (more goes with it now than was shown, learned or said meanwhile: that is shown, and asked about again)
        const r = await doing(b, () => post('/api/v1/memory/delete', { text: f.text, on: f.on, confirm: p.confirm }), '',
          async (err) => { if (err.status === 409 && await preview()) toast('What it would delete has changed since it was shown: here it is now.', 'amber'); });
        // (the conversations too: what was deleted stood there still, under "nothing of it is left")
        if (r) { toast(r.said || r.verdict, allGone(r.verdict) ? '' : 'amber'); drafts.delete(key); loadFacts(); loadReceipts(); loadConversations(); }
      });
      fill(words, h('div', { class: 'small dim', text: 'Deleting it for good deletes what it was learned from, from everywhere Puck keeps it:' }),
        p.exchanges.map((e) => h('div', { class: 'row dot warn' }, h('div', { class: 'grow' },
          h('div', { class: 'tiny dim', text: `${e.day} ${e.at}` }), h('div', { class: 'pre', text: `you: ${e.heard}` }),
          e.said ? h('div', { class: 'pre dim', text: `Puck: ${e.said}` }) : null))),
        others.length ? [h('div', { class: 'small dim', text: `${others.length === 1 ? 'Another fact was' : `${others.length} more facts were`} learned from that, and ${others.length === 1 ? 'goes' : 'go'} with it:` }),
          others.map((t) => h('div', { class: 'row dot warn' }, h('div', { class: 'grow', text: t })))] : null,
        h('div', { class: 'split', style: { 'margin-top': '6px' } }, go, h('button', { class: 'btn quiet small', type: 'button', onclick: drawFacts }, 'Never mind')));
      return true;
    }
    return h('div', { class: 'row dot' }, words, h('div', { class: 'split' }, change, forget, gone));
  }
  async function loadFacts() { try { facts = (await get('/api/v1/memory')).facts; drawFacts(); } catch (e) { fail(list, e); } }
  // (usual.md: how strong you make things, what is right as it stands, your hour for reminders)
  async function loadUsual() {
    try {
      const r = await get('/api/v1/usual');
      fill(usualCard, h('h2', { text: 'What it has learned from your lab entries' }), r.lines.length ? r.lines.map((x) => h('div', { class: 'row dot' },
        h('div', { class: 'grow' }, `${x.what}: ${x.value}`, h('div', { class: 'tiny dim', text: x.days.length ? `on ${x.days.join(', ')}` : 'set by you' })),
        sure('Forget', 'Sure?', async (b) => { if (await doing(b, () => post('/api/v1/usual/remove', { what: x.what, value: x.value }), 'Forgotten.')) loadUsual(); }))) :
        h('p', { class: 'empty', text: 'Nothing yet: how strong you make things, and what you answer when Puck asks about a number.' }));
    } catch (e) { fail(usualCard, e); }
  }
  async function loadConversations() {
    try {
      const r = await get('/api/v1/conversations');
      const open = [...convCard.querySelectorAll('details')].filter((d) => d.open).map((d) => d.dataset.key);
      fill(convCard, h('h2', { text: 'Conversations now' }), r.conversations.length ? r.conversations.map((c) => h('details', { 'data-key': c.key, open: open.includes(c.key) },
        h('summary', { text: `${c.sim ? 'simulator' : c.key} · ${c.messages} messages · quiet for ${span(c.idle_s)}${c.fullness !== null ? ` · memory ${Math.round(c.fullness * 100)}% full` : ''}` }),
        c.latest.map((m) => h('div', { class: `row dot${m.role === 'user' ? '' : ' off'}` }, h('div', { class: 'grow' },
          h('div', { class: 'tiny dim', text: `${m.role === 'user' ? 'you' : 'Puck'}${m.marks.length ? ` · ${m.marks.join(', ')}` : ''}` }), h('div', { class: 'pre', text: m.text })))))) :
        h('p', { class: 'empty', text: 'None: the last day is quiet.' }));
    } catch (e) { fail(convCard, e); }
  }
  // Only these two say that nothing of it is left: "NOT all gone", the worst there is, went by like a success.
  const allGone = (verdict) => verdict === 'gone' || verdict === 'still gone';
  function receiptView(x) {
    const check = h('button', { class: 'btn small', type: 'button' }, 'Check again'), found = h('div', { class: 'tiny amber' });
    const some = (list, most) => list.slice(0, most).join(', ') + (list.length > most ? ` and ${list.length - most} more` : '');
    const row = h('div', { class: 'row dot' }, h('div', { class: 'grow' }, x.said || x.verdict || x.name, found, h('div', { class: 'tiny dim', text: `${when(x.when)} · ${x.name}` })), check);
    function show(v, said) {
      row.classList.toggle('warn', !!v.verdict && !allGone(v.verdict));
      fill(found, said ? h('div', { class: allGone(v.verdict) ? 'dim' : '', text: said }) : null,
        v.left_behind.slice(0, 12).map((f) => h('div', { text: `${f.where}${f.lines.length ? `, line${f.lines.length > 1 ? 's' : ''} ${some(f.lines, 12)}` : ''}` })),
        v.left_behind.length > 12 ? h('div', { text: `and ${v.left_behind.length - 12} more files` }) : null,
        v.unread.length ? h('div', { text: `Couldn't be read: ${some(v.unread, 12)}` }) : null);
    }
    check.addEventListener('click', async () => {
      const v = await doing(check, () => post('/api/v1/receipts/check', { name: x.name }));
      if (!v) return;
      const said = allGone(v.verdict) ? 'Checked again: nothing of it is left.' : v.why ? `It can't be checked again: ${v.why}.` :
        v.left_behind.length ? 'Checked again: some of it is still there.' : `Checked again: ${v.verdict}.`;
      toast(said, allGone(v.verdict) ? '' : 'amber'); show(v, said);
    });
    show(x);
    return row;
  }
  async function loadReceipts() {
    try {
      const r = await get('/api/v1/receipts');
      fill(receiptsCard, h('h2', { text: 'Deleted for good: the receipts' }), h('p', { class: 'small dim', text: 'What was deleted, from where, and how every file was checked after. Never the words.' }),
        r.receipts.length ? r.receipts.map(receiptView) : h('p', { class: 'empty', text: 'Nothing has been deleted for good yet.' }));
    } catch (e) { fail(receiptsCard, e); }
  }
  loadFacts(); loadUsual(); loadConversations(); loadReceipts();
}

// ── settings ──
function settingsView(main) {
  const tuned = card('Tuning'), persona = card('Personality'), voice = card('Voice'), only = card('Only answer me'), doors = card('Who can come in');
  main.append(h('h1', { text: 'Settings' }), h('p', { class: 'dim small', text: 'Kept for good on the box (data/settings.json, over puck.env). Each says what it will do before it is saved.' }),
    h('div', { class: 'stack' }, tuned, h('div', { class: 'grid' }, persona, voice, only, doors)));
  let restart = null;
  // A slider in percent that stands where Puck is: at what Puck answered (a voice has its own fastest and slowest), and back
  // where it was when the answer was no. send gives what was answered.
  function slider(label, value, range, send, said) {
    const out = h('span', { class: 'teal', text: `${value}%` }), r = h('input', { type: 'range', step: '5', ...range, value: String(value), 'aria-label': label });
    r.addEventListener('input', () => { out.textContent = `${r.value}%`; });
    r.addEventListener('change', async () => {
      const asked = r.value, answer = await doing(null, () => send(Number(asked)), said);
      if (answer !== undefined) value = answer;
      if (r.value === asked) { r.value = String(value); out.textContent = `${value}%`; }   // (not when it has been moved on since)
    });
    return [out, r];
  }
  async function load(until = 0) {
    let s;
    try { s = await get('/api/v1/settings'); } catch (e) {
      if (Date.now() < until && tuned.isConnected) return setTimeout(() => load(until), 2000);   // (Puck restarts, and isn't back yet)
      return fail(fill(tuned, h('h2', { text: 'Tuning' })), e);   // (how it was before says nothing about a Puck that isn't back)
    }
    restart = s.restart;
    const waiting = s.tunables.some((t) => t.waiting && t.takes === 'restart');
    fill(tuned, h('h2', { text: 'Tuning' }), s.tunables.map(tunableView),
      h('div', { class: 'split', style: { 'margin-top': '10px' } }, h('div', { class: `grow small ${waiting ? 'amber' : 'dim'}`, text: `${waiting ? 'Some changes wait for a restart. ' : ''}${s.restart.how}` }),
        s.restart.possible ? sure('Restart Puck', 'Sure? A conversation going on ends', async (b) => { if (await doing(b, () => post('/api/v1/restart'), (out) => `Restarting: back in about ${out.back_in_s} seconds.`)) setTimeout(() => load(Date.now() + 60000), 9000); }) : null));
    if (s.personality) {
      const trait = (key, label, about) => {
        const [out, r] = slider(label, s.personality[key], { min: '0', max: '100' }, async (v) => (await post('/api/v1/settings/personality', { [key]: v }))[key],
          (v) => `${label}: ${v}%, from the next reply.`);
        return [h('label', { class: 'field' }, `${label} `, out), r, h('div', { class: 'tiny dim', text: about })];
      };
      fill(persona, h('h2', { text: 'Personality' }), trait('humor', 'Humor', 'How often a dry joke gets in.'), trait('honesty', 'Honesty', 'How bluntly Puck says what it thinks.'));
    } else fill(persona, h('h2', { text: 'Personality' }), h('p', { class: 'empty', text: 'Not loaded.' }));
    voiceView(s.voice);
    if (s.only_me) {
      const sw = switchFor(s.only_me.on, async (on, el) => {
        el.setAttribute('aria-checked', on ? 'true' : 'false');
        const r = await doing(null, () => post('/api/v1/settings/only-me', { on }));
        if (r) { toast(r.said); el.setAttribute('aria-checked', r.on ? 'true' : 'false'); } else el.setAttribute('aria-checked', on ? 'false' : 'true');
      }, 'Only answer me');
      if (!s.only_me.available || !s.only_me.known) sw.disabled = !s.only_me.on;
      fill(only, h('div', { class: 'split' }, h('h2', { class: 'grow', text: 'Only answer me' }), sw), h('p', { class: 'small dim', text: s.only_me.said }),
        h('p', { class: 'tiny faint', text: 'Measured weak so far: it can still answer someone else, and miss you.' }));
    } else fill(only, h('h2', { text: 'Only answer me' }), h('p', { class: 'empty', text: "Puck can't tell voices apart here." }));
    try {
      const ss = (await get('/api/v1/sessions')).sessions;
      fill(doors, h('h2', { text: 'Who can come in' }), h('p', { class: 'small dim', text: 'The token, and these browsers signed in with it.' }),
        ss.map((x) => h('div', { class: 'row dot' }, h('div', { class: 'grow' }, x.agent || 'a browser', h('div', { class: 'tiny dim', text: `since ${when(x.made)} · seen ${when(x.seen)}` })))),
        h('div', { class: 'split', style: { 'margin-top': '8px' } },
          sure('Sign out everywhere', 'Sure? Every browser', async (b) => { if (await doing(b, () => post('/api/v1/logout/everywhere'))) leave(); }),
          sure('New token', 'Sure? Agents need it again', async (b) => { if (await doing(b, () => post('/api/v1/token/new'))) leave(); }, 'small amber')));
    } catch (e) { fail(doors, e); }
  }
  function voiceView(v) {
    if (!v) {
      const not = h('p', { class: 'empty', text: "Speech isn't loaded yet." });
      fill(voice, h('h2', { text: 'Voice' }), not);
      // (a quarter of a minute after a start. Only this card is drawn again, so that nothing else moves under a finger)
      setTimeout(async () => {
        if (!not.isConnected) return;
        let now = null;
        try { now = (await get('/api/v1/settings')).voice; } catch (_) { /* (asked again) */ }
        if (not.isConnected) voiceView(now);
      }, 4000);
      return;
    }
    // (one of Kokoro's own can be chosen by voice, and isn't on the list: with it in use none was marked, and it wasn't said which)
    const names = h('div', { class: 'chips' }, [...new Set([...v.names, v.current])].map((n) => {
      const b = h('button', { class: `btn small${n === v.current ? ' on' : ''}`, type: 'button', 'aria-pressed': n === v.current ? 'true' : 'false' }, n);
      b.addEventListener('click', async () => { if (await doing(b, () => post('/api/v1/settings/voice', { name: n }), `Puck speaks as ${n} now.`)) load(); });
      return b;
    }));
    const [pace, r] = slider('speaking pace', v.speed_percent, { min: '50', max: '200' }, async (to) => (await post('/api/v1/settings/voice', { percent: to })).speed_percent,
      (to) => `Pace ${to}%.`);
    fill(voice, h('h2', { text: 'Voice' }), names, h('label', { class: 'field' }, 'Pace ', pace), r,
      h('div', { class: 'tiny dim', text: 'Changing the voice has Puck record its greetings again: a few seconds of its voice.' }));
  }
  function tunableView(t) {
    const preview = h('div'), key = `set ${t.key}`, dropped = () => { drafts.delete(key); load(); };
    const where = [t.puck_env !== null ? `puck.env: ${show(t, t.puck_env)}` : `default: ${show(t, t.default)}`, t.saved !== null ? `yours: ${show(t, t.saved)}` : null,
      t.waiting ? `running with ${show(t, t.running)} until ${t.takes === 'night' ? 'tonight' : 'a restart'}` : null].filter(Boolean).join(' · ');
    let control;
    const stand = (value) => { if (t.kind === 'switch') control.setAttribute('aria-checked', value ? 'true' : 'false'); else control.value = String(value); };
    const propose = async (value) => {
      const mine = { value };   // (kept until it is saved or dropped: with another setting saved, all of them are drawn again)
      drafts.set(key, mine);
      try {
        const p = await post('/api/v1/settings/preview', { key: t.key, value });
        if (drafts.get(key) !== mine) return;
        const save = h('button', { class: 'btn small', type: 'button' }, 'Save');
        save.addEventListener('click', async () => { if (await doing(save, () => post('/api/v1/settings', { key: t.key, value }), (r) => `Saved: ${r.effect || t.name} (${r.takes}).`)) dropped(); });
        const never = h('button', { class: 'btn quiet small', type: 'button', onclick: dropped }, 'Never mind');
        fill(preview, h('div', { class: 'preview' }, h('div', { text: p.effect }), h('div', { class: 'tiny dim', text: `Takes effect ${p.takes}.${p.restart_needed ? ' Puck needs a restart for it.' : ''}${p.back_to_puck_env ? ' Back to what puck.env says.' : ''}` }),
          h('div', { class: 'split', style: { 'margin-top': '6px' } }, save, never)));
      } catch (e) {
        if (drafts.get(key) !== mine) return;
        drafts.delete(key); stand(t.value); fill(preview); toast(e.message, 'amber');   // (nor is what was proposed before still there to save)
      }
    };
    if (t.kind === 'switch') control = switchFor(t.value, (on) => { stand(on); propose(on); }, t.name);
    else {
      control = h('input', { type: 'number', min: String(t.low), max: String(t.high), value: String(t.value), style: { width: '110px' }, 'aria-label': t.name });
      control.addEventListener('change', () => propose(Number(control.value)));
    }
    if (drafts.has(key)) { const { value } = drafts.get(key); if (value !== null) stand(value); propose(value); }
    const reset = t.saved !== null ? h('button', { class: 'btn quiet small', type: 'button', onclick: () => propose(null) }, 'back to puck.env') : null;
    return h('div', { class: `row dot${t.waiting ? ' warn' : ''}` }, h('div', { class: 'grow' }, h('div', { class: 'split' }, h('strong', { class: 'grow', text: t.name }), control),
      h('div', { class: 'small dim', text: t.about }), h('div', { class: 'tiny faint', text: `${where}${t.unit ? ` · in ${t.unit}` : ''} · ${t.key}` }), reset, preview));
  }
  const show = (t, v) => (t.kind === 'switch' ? (v ? 'on' : 'off') : String(v));
  load();
}

// ── machines ──
function machinesView(main) {
  const top = card(null), list = h('div', { class: 'grid' });
  main.append(h('h1', { text: 'Machines' }), h('div', { class: 'stack' }, top, list));
  let machines = [];
  async function load(fresh) {
    try {
      const m = await get('/api/v1/machines'); machines = m.machines;
      const sw = switchFor(!m.standing_down, async (may) => {   // on: it may (it was the other way round, "Puck may act on them" beside a switch that was off)
        const r = await doing(null, () => post('/api/v1/machines/stand-down', { on: !may }), may ? 'Puck may act on your machines again.' : 'Puck stands down: it acts on none of your machines.');
        if (r) stand(r.standing_down);
      }, 'Puck may act on your machines');
      const title = h('h2'), says = h('div', { class: 'small dim' });
      const stand = (down) => {   // (all three by what Puck answered: only the switch was, under a heading that said the opposite)
        const frozen = red.told ? red.told.on : m.frozen;
        red.onChange = () => stand(down);
        sw.setAttribute('aria-checked', down ? 'false' : 'true');
        title.textContent = frozen ? 'Puck starts nothing on them' : down ? 'Standing down' : 'Puck may act on them'; title.className = frozen || down ? 'amber' : '';
        says.textContent = frozen ? 'Not before you let them go on, or leave them as they are, in the red bar above.' : down ? 'Puck acts on none of your machines until it stands up again.' : 'Within what each may be asked: read, the safe acts you allowed, and a print you queued, started by voice on your watch after it asks whether the bed is clear. Never a run. A machine with a tab of its own is worked from there.';
      };
      stand(m.standing_down);
      const ask = h('button', { class: 'btn small', type: 'button' }, 'Ask them again');
      ask.addEventListener('click', () => readings(true, ask));
      fill(top, h('div', { class: 'split' }, h('div', { class: 'grow' }, title, says), sw),
        h('div', { class: 'split', style: { 'margin-top': '8px' } }, h('div', { class: 'grow tiny faint', text: 'Each machine is asked when this page opens, at most once a minute.' }), ask),
        (m.sticks || []).length + (m.sticks_away || []).length ? h('div', { style: { 'margin-top': '10px' } }, h('div', { class: 'tiny faint', text: 'The Puck net: the sticks beside your instruments' }),
          (m.sticks || []).map((s) => h('div', { class: 'row dot' }, h('div', { class: 'grow', text: `${s.stick} · ${s.on_it.join(', ') || 'nothing plugged in'}` }), h('div', { class: 'tiny faint', text: [s.fw || '?', s.ethernet].filter(Boolean).join(' · ') }))),
          (m.sticks_away || []).map((n) => h('div', { class: 'row dot off' }, h('div', { class: 'grow', text: `${n} · not connected` })))) : null,
        (m.prints_waiting || []).length ? h('div', { style: { 'margin-top': '10px' } }, h('div', { class: 'tiny faint', text: 'Waiting to print: say "print it on the Prusa" on your watch' }),
          m.prints_waiting.map((p) => h('div', { class: 'row dot' }, h('div', { class: 'grow', text: `${p.called} · ${p.minutes ?? '?'} min · ${p.grams != null ? Math.round(p.grams) : '?'} g ${p.material || ''} · for ${p.printer || 'any printer that may start prints'}` })))) : null,
        (m.prints_in_doubt || []).map((p) => h('div', { class: 'row dot warn' }, h('div', { class: 'grow', text: `${p.called} · sent ${when(p.sent)}, and nobody can say whether it started: look at the printer. Asked for by name, Puck sends it again` }))));
      draw({});
      readings(fresh);
    } catch (e) { fail(top, e); }
  }
  function draw(state) {
    fill(list, machines.length ? machines.map((m) => {
      const r = state[m.id];
      return h('section', { class: `card${r && !r.ok ? ' warn' : ''}` }, h('div', { class: 'split' }, h('h2', { class: 'grow', text: m.called }),
        m.panel ? h('a', { class: 'btn small', href: `#/machine/${encodeURIComponent(m.id)}` }, 'Its tab') : null, chip(m.kind, 'plain')),
        h('div', { class: 'tiny faint', text: `${m.address || 'here'} · may ${m.scopes.join(' and ')} · ${m.names.slice(0, 4).join(', ')}` }),
        r ? h('div', { style: { 'margin-top': '8px' } }, r.lines.map((l) => h('div', { class: `row dot${r.ok ? (r.busy ? ' warn' : '') : ' bad'}` }, h('div', { class: 'grow', text: l }))), r.trouble ? h('p', { class: 'amber small', text: r.trouble }) : null) :
          h('p', { class: 'dim small', text: 'Asking…' }));
    }) : h('section', { class: 'card' }, h('p', { class: 'empty', text: 'No machines enrolled: tools/puck machines add.' })));
  }
  async function readings(fresh, button) {
    const r = await doing(button, () => get(`/api/v1/machines/status${fresh ? '?fresh=1' : ''}`));
    if (r) draw(Object.fromEntries(r.machines.map((x) => [x.id, x])));
  }
  load(false);
  return () => { red.onChange = null; };
}

// ── a machine's own tab: how it is, what can be asked of it, and what came of it ──
// Nothing here knows any machine: it draws what the machine's panel says (machines/panel.py), so the next instrument that
// Puck learns to work has a tab by itself.
const bench = new Map();   // "machine control" -> {setting: value}, as they were left: in this page's memory only
// machine -> {job, control, given}: what was last asked of it from here. (Not in its view: one left while a sample was
// measured had the next sample kept under the same name.)
const askedOf = new Map();
const MANY = 12;             // with more to choose from than this it is a list to look through, not a row of pills
const looks = new Map();   // "machine control setting" -> {find, top}: what such a list was narrowed to, and how far down it was
const usedUp = (words) => {   // a name that ends in a number goes on to the next; any other has been used
  const m = /^(|.*[^\d.:/])(\d+)$/.exec(words.trim());
  return m ? m[1] + String(Number(m[2]) + 1).padStart(m[2].length, '0') : '';
};

function machineView(main, [id = '']) {
  const at = `/api/v1/machines/${encodeURIComponent(id)}`;
  const name = h('h1', { text: (panels.find((m) => m.id === id) || {}).title || 'Machine' });
  const chips = h('div', { class: 'chips' }), wrong = h('section', { class: 'card warn' }), asks = h('div', { class: 'stack' });
  const facts = h('div', { class: 'facts' }), kept = card(null), others = card(null);
  // What is being done, or was done last. Its parts stay the same ones while it goes on: a touch on Stop that began before
  // the page was drawn again and ended after it would have touched nothing.
  const head = h('div', { class: 'grow' }), stop = h('button', { class: 'btn amber', type: 'button', hidden: true }, 'Stop');
  const bar = dots(0, 24, 'run'), took = h('div', { class: 'tiny faint' }), far = h('div', { 'aria-live': 'off' }, bar, took), canvas = h('canvas', { class: 'spectrum', hidden: true, 'aria-label': 'what it measured' });
  const readout = h('div', { class: 'tiny dim readout' }), more = h('div');
  const result = h('section', { class: 'card result' }, h('div', { class: 'split head' }, head, stop), far, canvas, readout, more);
  const below = h('div', { class: 'grid' }, others, facts);   // (what it is there for, what came of it, then the rest: on a phone too)
  addTo(main, h('div', { class: 'split machine' }, name, chips), h('div', { class: 'stack' }, wrong,
    h('div', { class: 'cols bench' }, asks, h('div', { class: 'stack' }, result, kept)), below));

  let now = null, job = null, looked = false, gone = false, following = null, asking = false, chart = null, curve = null, list = [];
  const drawn = {}, uses = [];
  const once = (what, value, draw) => { const v = JSON.stringify(value); if (drawn[what] !== v) { drawn[what] = v; draw(); } };
  // What says how long ago something was goes on saying it right, and nothing else is drawn again for that.
  const ages = new Map();
  const aged = (el, words) => { ages.set(el, words); el.textContent = words(); return el; };
  const age = () => { for (const [el, words] of ages) if (!el.isConnected) ages.delete(el); else if (el.textContent !== words()) el.textContent = words(); };

  // -- what can be asked --
  const valuesOf = (c) => {
    const key = `${id} ${c.id}`;
    if (!bench.has(key)) bench.set(key, {});
    const values = bench.get(key);   // (with a setting that is new since: Puck may have been updated under an open page)
    for (const f of c.fields) if (!f.hidden && !(f.id in values)) values[f.id] = f.type === 'switch' ? !!f.value : String(f.value ?? '');
    return values;
  };
  const applies = (c, f, values) => {
    if (!f.when) return true;
    const other = c.fields.find((x) => x.id === f.when.field);
    return !!other && applies(c, other, values) && f.when.is.includes(values[other.id]);
  };
  const given = (c) => { const v = valuesOf(c); return Object.fromEntries(c.fields.filter((f) => !f.hidden && applies(c, f, v)).map((f) => [f.id, v[f.id]])); };

  function oneOfMany(c, f, values, set) {   // (the protocols an instrument keeps, say: a few hundred of them)
    const key = `${id} ${c.id} ${f.id}`;
    if (!looks.has(key)) looks.set(key, { find: '', top: 0 });
    const was = looks.get(key), none = h('p', { class: 'small dim', text: 'None of them has that in its name.' });
    const box = h('input', { type: 'text', placeholder: `Find one of these ${f.choices.length}`, 'aria-label': `Find: ${f.label}`, maxlength: 60, autocomplete: 'off', spellcheck: 'false', 'data-draft': `find ${key}` });
    const picks = f.choices.map((x) => h('button', { class: 'pick', type: 'button', role: 'radio', 'data-choice': x.id, onclick: () => { set(x.id); light(); } },
      h('span', { text: x.label }), x.about ? h('span', { class: 'tiny dim', text: x.about }) : null));
    const row = h('div', { class: 'picks', role: 'radiogroup', 'aria-label': f.label }, picks, none);
    const light = () => {   // (the Tab key stops at the list once, not at each of them)
      for (const b of picks) { const on = b.dataset.choice === values[f.id]; b.classList.toggle('on', on); b.setAttribute('aria-checked', on ? 'true' : 'false'); }
      const seen = picks.filter((b) => !b.hidden), here = seen.find((b) => b.classList.contains('on')) || seen[0];
      for (const b of picks) b.setAttribute('tabindex', b === here ? '0' : '-1');
    };
    let found = [];
    const narrow = () => {   // the chosen one is always there to be seen: it is what will be started
      const words = was.find.toLowerCase().split(/\s+/).filter(Boolean);
      found = picks.filter((b, i) => words.every((w) => `${f.choices[i].label} ${f.choices[i].about || ''}`.toLowerCase().includes(w)));
      for (const b of picks) b.hidden = !found.includes(b) && b.dataset.choice !== values[f.id];
      none.hidden = found.length > 0;
      light();
    };
    box.value = was.find;
    box.addEventListener('input', () => { was.find = box.value; row.scrollTop = was.top = 0; narrow(); });
    box.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && found.length === 1) { set(found[0].dataset.choice); narrow(); }
      if (e.key === 'ArrowDown' && found.length) { e.preventDefault(); found[0].focus(); }
    });
    row.addEventListener('keydown', (e) => {
      const seen = picks.filter((b) => !b.hidden), from = seen.indexOf(document.activeElement), to = { ArrowDown: from + 1, ArrowUp: from - 1, Home: 0, End: seen.length - 1 }[e.key];
      if (to === undefined || from < 0) return;
      e.preventDefault();
      const next = seen[Math.max(0, Math.min(seen.length - 1, to))];
      set(next.dataset.choice); light(); next.focus();
    });
    row.addEventListener('scroll', () => { was.top = row.scrollTop; });
    narrow();
    setTimeout(() => { row.scrollTop = was.top; });   // (once it is on the page: before that it has no height)
    return [box, row];
  }
  function setting(c, f, values, changed) {   // one of a control's settings, and where its value is put when it is used up
    const set = (v) => { values[f.id] = v; changed(); };
    let put = () => {}, own;
    if (f.type === 'choice' && f.choices.length > MANY) own = oneOfMany(c, f, values, set);
    else if (f.type === 'choice') {
      const about = h('div', { class: 'tiny faint about' });
      const row = h('div', { class: 'pills', role: 'radiogroup', 'aria-label': f.label }, f.choices.map((x) => h('button', {
        class: 'btn small', type: 'button', role: 'radio', 'data-choice': x.id, onclick: () => { set(x.id); light(); } }, x.label)));
      const light = () => {
        for (const b of row.children) { const on = b.dataset.choice === values[f.id]; b.classList.toggle('on', on); b.setAttribute('aria-checked', on ? 'true' : 'false'); }
        about.textContent = (f.choices.find((x) => x.id === values[f.id]) || {}).about || '';
      };
      light();
      own = [row, about];
    } else if (f.type === 'switch') {
      own = switchFor(values[f.id], (on, el) => { el.setAttribute('aria-checked', on ? 'true' : 'false'); set(on); }, f.label);
    } else {
      const box = h('input', { type: 'text', inputmode: f.type === 'text' ? null : 'decimal', placeholder: f.hint, maxlength: f.most || 200,
        'aria-label': f.label, autocomplete: 'off', spellcheck: 'false' });
      box.value = values[f.id];
      box.addEventListener('input', () => set(box.value));
      put = (v) => { values[f.id] = v; box.value = v; };
      own = f.unit ? h('div', { class: 'split unit' }, h('div', { class: 'grow' }, box), h('span', { class: 'small dim', text: f.unit })) : box;
    }
    return { f, put, el: h('div', { class: 'setting', 'data-setting': f.id }, h('div', { class: 'small dim', text: f.label }), own) };
  }

  function drawAsks(controls) {
    uses.length = 0;
    const one = (c) => {
      const values = valuesOf(c), its = [];
      const fit = () => { for (const x of its) x.el.hidden = !applies(c, x.f, values); };
      for (const f of c.fields) if (!f.hidden) its.push(setting(c, f, values, fit));
      fit();
      const kind = c.main ? 'big' : 'small', why = h('div', { class: 'small amber' });
      const words = c.press || c.label;
      const button = c.sure ? sure(words, c.sure, (b) => ask(c, b), kind) : h('button', { class: `btn ${kind}`, type: 'button', onclick: () => ask(c, button) }, words);
      button.dataset.do = c.id;
      uses.push({ c, button, why, its });
      return { its: its.map((x) => x.el), button, why };
    };
    const main = controls.filter((c) => c.main), rest = controls.filter((c) => !c.main);
    fill(asks, main.map((c) => {   // (a button alone says what it is: "Pause", and under it "Pause")
      const p = one(c), title = p.its.length || (c.press && c.press !== c.label) ? h('h2', { text: c.label }) : null;
      return h('section', { class: 'card' }, title, p.its, p.button, p.why, h('p', { class: 'tiny faint', text: c.about }));
    }));
    fill(others, rest.length ? h('h2', { text: main.length ? 'What else it can do' : 'What it can do' }) : null, rest.map((c) => {
      const p = one(c);
      return h('div', { class: 'row' }, h('div', { class: 'grow' }, h('div', { text: c.label }), h('div', { class: 'tiny faint', text: c.about }), p.its, p.why), p.button);
    }));
  }
  function able() {   // which of its buttons can be used just now, and why not
    const busy = !!job && !job.over;
    for (const u of uses) {
      const why = now ? now.why_not || (now.now.here ? now.now.why_not[u.c.id] || '' : now.now.trouble) : '';
      u.button.disabled = busy || !!why;
      u.button.classList.toggle('busy', busy && job.do === u.c.id);
      u.why.textContent = !busy && now && !now.why_not && now.now.here ? why : '';   // (what holds for all of them is said once, above)
    }
  }
  async function ask(c, button, withThis) {
    const with_ = withThis || given(c), show = opening();
    const r = await doing(button, () => post(`${at}/do`, { do: c.id, with: with_, ...(c.sure ? { sure: true } : {}) }), null, () => look());
    if (!r) { able(); return; }
    askedOf.set(id, { job: r.job.id, control: c.id, given: with_ });
    follow(r.job);
    if (!gone) show(result);
  }

  // -- what is being done, and what came of it --
  stop.addEventListener('click', async () => {
    if (job && !job.over) { stop.disabled = true; try { await post(`${at}/stop`, { job: job.id }); toast('Stopping it, between two of its steps.'); } catch (e) { stop.disabled = false; toast(e.message, 'amber'); } }
  });
  const plain = (words) => String(words || '').split(/\s+/).filter(Boolean).join(' ');   // (as Puck takes a name)
  function usedName(j) {   // what was asked for from here is done: the name it had goes on to the next
    const asked = askedOf.get(id), c = asked && now && now.controls.find((x) => x.id === asked.control);
    if (!c || asked.job !== j.id) return;
    askedOf.delete(id);
    const values = valuesOf(c);
    if (j.ok) for (const f of c.fields) if (f.counts_up && plain(values[f.id]) === plain(asked.given[f.id])) {
      values[f.id] = usedUp(values[f.id] || '');
      for (const u of uses) if (u.c.id === c.id) for (const x of u.its) if (x.f.id === f.id) x.put(values[f.id]);
    }
  }
  function follow(j) {
    if (gone) return;   // (an answer that came after the page was left)
    if (j && job && j.id === job.id && job.over && !j.over) return;   // (an answer that was overtaken by a later one)
    if (!j && job) {   // (Puck has started again, and knows of none)
      if (job.over) { able(); return; }
      j = { ...job, over: true, ok: false, stopped: false, detail: null, lines: ['Puck started again in the middle of that, so what came of it isn\'t known. Look at the machine.'] };
    }
    const ended = j && j.over && (!job || job.id !== j.id || !job.over), first = !looked;
    job = j; looked = true;
    once('job', j, drawResult);
    if (j && !j.over && !following) following = every(350, async () => {
      if (asking) return;
      asking = true;
      try {
        const r = await get(`${at}/job`);
        follow(r.job); trouble();
      } catch (e) { trouble(e); } finally { asking = false; }
    });
    if (following && (!j || j.over)) { following(); following = null; }
    if (ended) usedName(j);
    if (ended && !first) { look(); readings(); }
    able();
  }
  function drawResult() {
    const j = job, d = (j && j.over && j.detail) || {};
    ages.delete(took);
    stop.hidden = bar.hidden = !j || j.over;
    if (j && !j.over) stop.disabled = j.stopping;
    if (!j) { fill(head, h('p', { class: 'dim', text: 'Nothing asked of it since Puck started.' })); fill(took); fill(more); show(null); return; }
    const sample = j.with && j.with.sample, who = j.by === 'the dashboard' ? null : `asked for by ${j.by}`;
    if (!j.over) {
      fill(head, h('h2', { text: `${j.label}${sample ? ` · ${sample}` : ''}` }), h('div', { class: 'small dim', text: j.stopping ? 'Stopping…' : j.step || 'Starting' }));
      // (the same dots all along: only the ones that light up now do so in white, and the one it is at breathes)
      const lit = Math.floor(j.share * bar.children.length);
      [...bar.children].forEach((dot, i) => { dot.classList.toggle('lit', i < lit); dot.classList.toggle('now', i === lit); });
      took.textContent = [`${Math.round(j.took_s)} s`, who].filter(Boolean).join(' · ');
      fill(more); show(j.so_far && j.so_far.curve);
      return;
    }
    fill(head, h('h2', { text: d.title || j.label }), d.value ? h('div', { class: 'value' }, d.value, h('small', { text: d.unit || '' })) : null);
    aged(took, () => [when(j.began + j.took_s), `took ${Math.round(j.took_s)} s`, who].filter(Boolean).join(' · '));
    const again = d.again && now && now.controls.find((c) => c.id === j.do);
    fill(more, (d.lines || j.lines).map((l) => h('p', { class: j.ok ? 'small' : 'amber', text: l })), (d.notes || []).map((n) => h('p', { class: 'amber', text: n })),
      (d.rows || []).length ? kv(...d.rows.flat()) : null,
      again || d.reading ? h('div', { class: 'split', style: { 'margin-top': '10px' } },
        again ? h('button', { class: 'btn amber', type: 'button', onclick: (e) => ask(again, e.target, { ...j.with, ...d.again.with }) }, d.again.label) : null,
        d.reading ? h('a', { class: 'btn small', href: `#/readings/${d.reading}` }, 'With the other readings') : null) : null);
    show(d.curve);
  }
  function show(c) { curve = c && c.y && c.y.length > 1 ? c : null; canvas.hidden = !curve; readout.textContent = ''; draw(); }
  function draw() {
    chart = curve ? spectrumChart(canvas, [{ ...curve, rgb: SERIES[0] }], curve.marks || []) : null;
    for (const c of facts.querySelectorAll('canvas')) if (c.points) spectrumChart(c, [{ x0: 0, dx: 1, y: c.points, rgb: SERIES[0] }], []);
  }
  const point = (e) => {
    if (!chart || !curve) return;
    const nm = chart.at(e.offsetX); if (nm < chart.x0 || nm > chart.x1) return;
    const v = curve.y[Math.max(0, Math.min(curve.y.length - 1, Math.round((nm - curve.x0) / curve.dx)))];
    readout.textContent = `${Math.round(nm)} ${curve.x || 'nm'} · ${curve.what ? `${Math.abs(v) < 100 ? v.toFixed(1) : Math.round(v)} · ${curve.what}` : `${v.toFixed(3)} · absorbance over 10 mm`}`;
  };
  canvas.addEventListener('pointermove', point); canvas.addEventListener('pointerdown', point);
  canvas.addEventListener('pointerleave', () => { readout.textContent = ''; });

  // -- what it has measured --
  function drawKept() {
    if (!list.length) { clear(kept); return; }
    const copy = h('button', { class: 'btn quiet small', type: 'button' }, 'Copy as a table');
    copy.addEventListener('click', () => doing(copy, async () => {
      if (!navigator.clipboard) throw new Error('This browser only copies from a page it trusts (https, or this computer).');
      const cells = list.map((r) => [`${r.day} ${r.time}`, r.sample, kindOf(r), ...cameTo(r, true), r.r280 != null ? r.r280.toFixed(2) : '', r.r230 != null ? r.r230.toFixed(2) : '', r.read_at]);
      await navigator.clipboard.writeText([['when', 'sample', 'as', 'value', 'unit', '260/280', '260/230', 'read at'], ...cells].map((row) => row.join('\t')).join('\n') + '\n');
    }, `${list.length} readings copied: paste them into a sheet.`));
    fill(kept, h('div', { class: 'split' }, h('h2', { class: 'grow', text: 'What it measured last' }), copy), list.map((r) => {
      const [value, unit] = cameTo(r);
      return h('div', { class: `row dot${r.notes.length ? ' warn' : ''}` }, h('div', { class: 'grow' },
        h('div', {}, h('a', { class: 'plain', href: `#/readings/${r.id}` }, h('b', { text: value }), h('span', { class: 'small dim', text: `${unit ? ` ${unit}` : ''} ${kindOf(r)}` })), r.sample ? ` ${r.sample}` : ''),
        aged(h('div', { class: 'tiny dim' }), () => [r.measured ? when(r.measured) : r.day, r.r280 != null ? `260/280 ${r.r280.toFixed(2)}` : null, r.r230 != null ? `260/230 ${r.r230.toFixed(2)}` : null, r.notes[0] || null].filter(Boolean).join(' · '))),
        namer(r, () => redrawn(drawKept)));
    }));
  }
  async function readings() {
    if (!now || !now.now.readings) return;
    try { list = (await get(`/api/v1/readings?machine=${encodeURIComponent(id)}`)).readings.slice(0, 12); redrawn(drawKept); } catch (e) { /* the next one that comes in brings them */ }
  }

  // -- how it is --
  function trouble(e) {   // (one card for whatever is wrong with all of it: Puck itself, what it may do, the machine)
    const words = e ? e.message : now ? now.why_not || now.now.trouble : '';
    once('wrong', words, () => fill(wrong, words ? h('p', { text: words }) : null));
  }
  async function look() {
    let got;
    try { got = await get(`${at}/panel`); } catch (e) { if (e.status !== 401 && !gone) trouble(e); return; }
    if (gone) return;
    const first = !now;
    now = got;
    name.textContent = got.title;
    trouble();
    once('chips', got.now.chips, () => fill(chips, got.now.chips.map((c) => chip(c.words, c.how))));
    once('asks', got.controls, () => redrawn(() => drawAsks(got.controls)));
    once('facts', got.now.facts, () => {
      fill(facts, got.now.facts.map((f) => card(f.title, f.dots ? h('canvas', { class: 'spectrum trend', 'aria-label': f.dots.label }) : null,
        f.dots ? h('div', { class: 'tiny faint', text: f.dots.label }) : null, (f.rows || []).length ? kv(...f.rows.flat()) : null, (f.lines || []).map((l) => h('p', { class: 'small dim', text: l })))));
      let i = 0;
      for (const f of got.now.facts) if (f.dots) facts.querySelectorAll('canvas')[i++].points = f.dots.y;
      draw();
    });
    follow(got.job);
    age();
    if (first) readings();
  }
  const done = every(3000, look);
  let resized = 0;
  const onResize = () => { clearTimeout(resized); resized = setTimeout(draw, 120); };
  window.addEventListener('resize', onResize);
  return () => { gone = true; done(); if (following) following(); window.removeEventListener('resize', onResize); };
}

// ── Puck's own ──
function bugsCard() {
  const box = writing(h('input', { type: 'text', maxlength: 300, placeholder: 'What went wrong?', 'aria-label': 'what went wrong' }), 'bug');
  const add = h('button', { class: 'btn', type: 'button' }, 'Report'), list = h('div');
  const go = async () => {
    const typed = box.value, text = typed.trim();
    if (!text) return box.focus();
    if (await doing(add, () => post('/api/v1/bugs', { text }), (r) => r.new ? "On the list. I'll look at it tonight." : 'That one is on the list already.')) { sent('bug', typed); load(); }
  };
  add.addEventListener('click', go); box.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  const notes = (b) => b.notes.length ? h('details', { class: 'tiny' }, h('summary', { text: `${b.notes.length} note${b.notes.length > 1 ? 's' : ''}` }), b.notes.map((n) => h('div', { class: 'dim', text: `${n.what} ${n.day}: ${n.rest}` }))) : null;
  async function load() {
    try {
      const every = (await get('/api/v1/bugs')).bugs, open = every.filter((b) => !b.done), done = every.filter((b) => b.done);
      fill(list, open.length ? open.map((b) => {
        const tick = h('button', { class: 'switch', role: 'checkbox', type: 'button', 'aria-checked': 'false', 'aria-label': `fixed: ${b.text}` });
        tick.addEventListener('click', async () => { tick.setAttribute('aria-checked', 'true'); if (await doing(null, () => post('/api/v1/bugs/fixed', { key: b.key }), 'Ticked off.')) load(); else tick.setAttribute('aria-checked', 'false'); });
        const drop = sure('×', 'Take it off?', async (x) => { if (await doing(x, () => post('/api/v1/bugs/remove', { key: b.key }), 'Taken off.')) load(); }, 'quiet small');
        return h('div', { class: 'row' }, tick, h('div', { class: 'grow' }, b.text, h('div', { class: 'tiny teal', text: b.state }), h('div', { class: 'tiny faint', text: `reported ${b.reported}` }), notes(b)), drop);
      }) : h('p', { class: 'empty', text: 'None. When something goes wrong, say "that was a bug".' }),
      done.length ? h('details', { style: { 'margin-top': '10px' } }, h('summary', { text: `Fixed (${done.length})` }), done.slice(0, 50).map((b) => h('div', { class: 'row dot off' }, h('div', { class: 'grow' }, b.text, notes(b))))) : null);
    } catch (e) { fail(list, e); }
  }
  load();
  return card('Bug list', h('p', { class: 'small dim', text: 'Puck looks at each at night. What it can put right itself becomes a fix, for your yes on the watch.' }),
    h('div', { class: 'split' }, h('div', { class: 'grow' }, box), add), list);
}
function puckView(main) {
  const fixesCard = card('Fixes to its own code'), skillsCard = card('Skills'), routinesCard = card('Routines'), wishesCard = card('Wish list');
  main.append(h('h1', { text: "Puck's own" }), h('div', { class: 'grid' }, bugsCard(), fixesCard, skillsCard, routinesCard, wishesCard));
  get('/api/v1/fixes').then((r) => fill(fixesCard, h('h2', { text: 'Fixes to its own code' }),
    h('p', { class: 'small dim', text: 'Drafted at night. Approving one happens on the watch screen only, signed with its key: never here.' }),
    r.fixes.length ? r.fixes.slice(0, 30).map((f) => h('div', { class: `row dot${f.state === 'drafted' ? ' warn' : f.state === 'shipped' ? '' : ' off'}` }, h('div', { class: 'grow' },
      f.title, h('div', { class: 'tiny dim', text: `${f.state}${f.state !== 'drafted' ? '' : f.fits ? ': waiting for you on the watch' : ': to pass its tests again first, as the code has changed since'} · ${f.changed || ''} · ${when(f.made)}${f.why ? ` · ${f.why}` : ''}` })))) :
      h('p', { class: 'empty', text: 'None drafted yet.' }))).catch((e) => fail(fixesCard, e));
  get('/api/v1/skills').then((r) => fill(skillsCard, h('h2', { text: `Skills (${r.skills.length})` }),
    r.skills.map((s) => h('div', { class: `row dot${s.origin === 'yours' ? '' : ' off'}` }, h('div', { class: 'grow' }, s.name, h('div', { class: 'tiny dim', text: `I can ${s.said}${s.origin === 'yours' ? ` · yours, approved ${when(s.approved)}` : s.origin === 'routine' ? ' · a routine' : ''}${s.does ? ' · changes things' : ''}` })))),
    r.waiting.length ? [h('h3', { text: 'Waiting for your approval' }), r.waiting.map((w) => h('div', { class: 'row dot warn' }, h('div', { class: 'grow' }, w.name, h('div', { class: 'tiny dim', text: w.why }))))] : null,
    h('p', { class: 'tiny faint' }, 'Approve one with ', h('code', { text: 'PUCK_TTY=1 tools/puck skills approve NAME' }), ': it shows the code first.'))).catch((e) => fail(skillsCard, e));
  get('/api/v1/routines').then((r) => fill(routinesCard, h('h2', { text: 'Routines' }), r.routines.length ? r.routines.map((x) => h('div', { class: 'row dot' }, h('div', { class: 'grow' },
    `“${x.words}”`, h('div', { class: 'small dim', text: x.steps.join(' → ') }), h('div', { class: 'tiny faint', text: x.taught ? `taught ${x.taught}` : '' })))) :
    h('p', { class: 'empty', text: 'None yet: say "when I say X, …".' }))).catch((e) => fail(routinesCard, e));
  get('/api/v1/wishes').then((r) => fill(wishesCard, h('h2', { text: 'Wish list' }), r.wishes.length ? r.wishes.map((w) => h('div', { class: `row dot${w.done ? ' off' : w.draft ? ' warn' : ''}` }, h('div', { class: 'grow' },
    w.text, h('div', { class: 'tiny dim', text: [w.wished ? `wished ${w.wished}` : null, w.done ? 'granted' : null, w.draft ? `drafted as ${w.draft}` : null].filter(Boolean).join(' · ') }),
    w.question ? h('div', { class: 'small', text: `Puck needs to know: ${w.question} Ask it “What's waiting for me?”, and answer.` }) : null,
    w.notes.length ? h('details', { class: 'tiny' }, h('summary', { text: `${w.notes.length} note${w.notes.length > 1 ? 's' : ''}` }), w.notes.map((n) => h('div', { class: 'dim', text: `${n.what} ${n.day}: ${n.rest}` }))) : null))) :
    h('p', { class: 'empty', text: 'None yet: say "I wish you could …".' }))).catch((e) => fail(wishesCard, e));
}

// ── to-do, and reminders ──
function remindersCard() {
  const box = writing(h('input', { type: 'text', placeholder: 'Remind me to…', 'aria-label': 'what to remind you of' }), 'reminder');
  const at = writing(h('input', { type: 'text', placeholder: 'when: "Friday at ten"', 'aria-label': 'when' }), 'reminder when');
  const add = h('button', { class: 'btn', type: 'button' }, 'Remind me'), list = h('div');
  const go = async () => {
    const typed = [box.value, at.value], [text, when_] = typed.map((x) => x.trim());
    if (!text) return box.focus();
    if (!when_) return at.focus();
    const r = await doing(add, () => post('/api/v1/reminders', { text, when: when_ }), (r) => `I'll remind you ${stood(r.at)}.`);
    if (r) { sent('reminder', typed[0]); sent('reminder when', typed[1]); load(); }
  };
  add.addEventListener('click', go);
  for (const x of [box, at]) x.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  const stood = (iso) => new Date(iso).toLocaleString([], { weekday: 'long', day: 'numeric', month: 'long', hour: 'numeric', minute: '2-digit' });
  async function load() {
    try {
      const r = await get('/api/v1/reminders');
      fill(list, r.waiting.length ? r.waiting.map((x) => h('div', { class: 'row dot' }, h('div', { class: 'grow' }, x.text, h('div', { class: 'tiny teal', text: stood(x.at) })),
        sure('×', 'Cancel it?', async (b) => { if (await doing(b, () => post('/api/v1/reminders/cancel', { key: x.key }), 'Cancelled.')) load(); }, 'quiet small'))) :
        h('p', { class: 'empty', text: 'None waiting. Say "remind me on Friday to check the plates".' }),
      r.done.length ? h('details', { style: { 'margin-top': '10px' } }, h('summary', { text: 'The last ones' }), r.done.map((x) => h('div', { class: 'small faint', text: `${x.text} · ${x.done}` }))) : null);
    } catch (e) { fail(list, e); }
  }
  load();
  return card('Reminders', h('div', { class: 'split wraps' }, h('div', { class: 'grow' }, box), h('div', { class: 'grow' }, at), add), list);
}
function todoView(main) {
  const box = writing(h('input', { type: 'text', placeholder: 'Something to do', 'aria-label': 'something to do' }), 'todo');
  const add = h('button', { class: 'btn', type: 'button' }, 'Add');
  const list = card(null);
  main.append(h('h1', { text: 'To-do' }), h('div', { class: 'stack' }, card(null, h('div', { class: 'split' }, h('div', { class: 'grow' }, box), add)), list, remindersCard()));
  const go = async () => {
    if (add.disabled) return;   // (it is on its way: Enter twice had put it on the list twice)
    const typed = box.value, text = typed.trim(); if (!text) return box.focus();
    if (await doing(add, () => addOnce('/api/v1/todo', 'todo', text), 'Added.')) { sent('todo', typed); load(); }
  };
  add.addEventListener('click', go); box.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  async function load() {
    try {
      const items = (await get('/api/v1/todo')).items, open = items.filter((i) => !i.done), done = items.filter((i) => i.done);
      fill(list, h('h2', { text: `Open (${open.length})` }), open.length ? open.map((i) => {
        const tick = h('button', { class: 'switch', role: 'checkbox', type: 'button', 'aria-checked': 'false', 'aria-label': `cross off ${i.text}` });
        tick.addEventListener('click', async () => { tick.setAttribute('aria-checked', 'true'); if (await doing(null, () => post('/api/v1/todo/done', { text: i.text }), 'Crossed off.')) load(); else tick.setAttribute('aria-checked', 'false'); });
        const drop = sure('×', 'Take it off?', async (b) => { if (await doing(b, () => post('/api/v1/todo/remove', { text: i.text }), 'Taken off.')) load(); }, 'quiet small');
        return h('div', { class: 'row' }, tick, h('div', { class: 'grow' }, i.text, h('div', { class: 'tiny faint', text: i.dates })), drop);
      }) : h('p', { class: 'empty', text: 'Nothing to do. Imagine that.' }),
      done.length ? h('details', { style: { 'margin-top': '10px' } }, h('summary', { text: `Done (${done.length})` }), done.slice(-50).reverse().map((i) => h('div', { class: 'row dot off' }, h('div', { class: 'grow faint' }, i.text, h('div', { class: 'tiny', text: i.dates }))))) : null);
    } catch (e) { fail(list, e); }
  }
  load();
}

// ── the log ──
function logsView(main) {
  const state = { day: '', stream: 'server', level: 'INFO', q: '' };
  const dayPick = h('select', { 'aria-label': 'day' }), words = h('input', { type: 'search', placeholder: 'words', 'aria-label': 'words' });
  const levels = h('div', { class: 'chips' }), streams = h('div', { class: 'chips' }), lines = h('div', { class: 'log' });
  const info = h('div', { class: 'tiny faint' });
  let follow = true, offered = '', asking = '', stands = '';   // (stands: what was asked for when what stands there came)
  const followSw = switchFor(true, (on, el) => { follow = on; el.setAttribute('aria-checked', on ? 'true' : 'false'); }, 'follow');
  main.append(h('h1', { text: 'Log' }), card(null, h('div', { class: 'split' }, h('div', { style: { width: '150px' } }, dayPick), streams, levels, h('div', { class: 'grow', style: { 'min-width': '150px' } }, words),
    h('span', { class: 'small dim', text: 'follow' }), followSw), info, lines));
  const pills = (into, values, key) => fill(into, values.map((v) => {
    const b = h('button', { class: `btn small${state[key] === v ? ' on' : ''}`, type: 'button', 'aria-pressed': state[key] === v ? 'true' : 'false' }, v.toLowerCase());
    b.addEventListener('click', () => { state[key] = v; pills(into, values, key); load(); });
    return b;
  }));
  pills(levels, ['DEBUG', 'INFO', 'WARNING', 'ERROR'], 'level'); pills(streams, ['server', 'nightly'], 'stream');
  let typing = 0;
  words.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { state.q = words.value.trim(); load(); }, 300); });
  dayPick.addEventListener('change', () => { state.day = dayPick.value; load(); });
  async function load() {
    const q = new URLSearchParams({ stream: state.stream, level: state.level, limit: '500' });
    if (state.day) q.set('day', state.day); if (state.q) q.set('q', state.q);
    const mine = asking = q.toString();
    try {
      const r = await get(`/api/v1/logs?${q}`);
      if (mine !== asking) return;   // (an answer to what was asked for before: it stood under the level or the day picked since)
      const days = [...new Set([r.day, ...r.days])].sort().reverse();   // (the one shown, though it has no line yet or any more)
      if (days.join() !== offered) {   // (by the days, not how many: midnight brings one and takes one away)
        offered = days.join();
        fill(dayPick, days.map((d) => h('option', { value: d, text: d })));
      }
      dayPick.value = r.day;
      info.textContent = `${r.matched} line${r.matched === 1 ? '' : 's'}${r.matched > r.lines.length ? `, the newest ${r.lines.length} shown` : ''} · Puck keeps ${r.kept_days} days`;
      const atEnd = lines.scrollTop + lines.clientHeight >= lines.scrollHeight - 30;
      stands = mine;
      fill(lines, r.lines.length ? r.lines.map((l) => h('div', { class: `line ${l.level}` }, h('span', { class: 'at', text: l.at }), h('span', { class: 'lvl', text: l.level.toLowerCase() }),
        h('span', { class: 'msg' }, h('span', { class: 'from', text: `${l.from.replace(/^puck_server\./, '')} ` }), l.message))) : h('p', { class: 'empty', text: 'No lines like that.' }));
      if (atEnd || !lines.dataset.seen) { lines.scrollTop = lines.scrollHeight; lines.dataset.seen = '1'; }
    } catch (e) {
      if (mine !== asking) return;
      if (stands === mine) info.textContent = `${e.message} Below is how it was.`;
      else { stands = ''; clear(info); fail($('.failed', lines) ? lines : clear(lines), e); }   // (not one level's lines under another's name)
    }
  }
  return every(4000, () => { if ((follow || !lines.dataset.seen) && !pickedIn(lines)) load(); });
}

// ── nightly ──
function nightlyView(main, [asked], show) {
  const list = h('div', { class: 'days' }), pane = card(null), bench = card('Benchmark: Puck drafting its own fixes');
  pane.classList.add('result');
  main.append(h('h1', { text: 'Nightly' }), h('div', { class: 'cols' }, h('div', { class: 'stack' }, card('Reports', list)), h('div', { class: 'stack' }, pane, bench)));
  const name = (d) => h('h2', { text: `What Puck got wrong · ${d}` });
  const it = picking(list, pane, { load: (d) => get(`/api/v1/reports/${d}`), draw: (d, rep) => fill(pane, name(d), markdown(rep.markdown)), say: (d, words) => fill(pane, name(d), words) });
  const pick = (d) => { nowAt(`#/nightly/${d}`); it.pick(d, opening()); };
  let listed = false;
  get('/api/v1/reports').then((r) => {
    listed = true;
    fill(list, r.days.length ? r.days.map((d) => pickable(d, pick, { class: 'row dot', role: 'button' }, h('div', { class: 'grow', text: d }))) :
      h('p', { class: 'empty', text: 'No reports yet.' }));
    const day = asked || r.days[0];
    if (day) it.pick(day, show); else fill(pane, h('p', { class: 'empty', text: 'The nightly review writes one each night.' }));
  }).catch((e) => fail(list, e));
  get('/api/v1/bench').then((r) => fill(bench, h('h2', { text: 'Benchmark: Puck drafting its own fixes' }), r.runs.length ? r.runs.map((run) => h('div', { class: 'stack' },
    h('h3', { text: `${run.called}: ${run.fixed} of ${run.tasks} fixed${run.first < run.fixed ? `, ${run.first} of them at the first try` : ''}` }), dots(run.tasks ? run.fixed / run.tasks : 0, 30),
    run.shapes.map((s) => h('div', { class: 'row dot' }, h('div', { class: 'grow' }, s.shape, h('span', { class: 'small dim', text: `  ${s.fixed}/${s.tasks}` })), dots(s.tasks ? s.fixed / s.tasks : 0, 12))))) :
    h('p', { class: 'empty', text: 'No benchmark results on this machine.' }))).catch((e) => fail(bench, e));
  return Object.assign(() => {}, { takes: ([d], show, anew) => { if (anew || !d || !listed) return false; it.pick(d, show); return true; } });
}

// ── readings (the NanoDrop's): each spectrum drawn in Puck's own dots ──
const KIND = { dsdna: 'dsDNA', rna: 'RNA', ssdna: 'ssDNA', other: 'nucleic acid', protein: 'protein', cells: 'cells', uvvis: 'UV-Vis' };
const kindOf = (r) => r.label || KIND[r.kind] || r.kind;
const SERIES = ['94,242,214', '255,181,71', '235,240,245', '154,92,255'];   // the one shown, then up to three to compare
const fixed = (v, places) => (Number(v.toFixed(places)) + 0).toFixed(places);   // (+ 0: never "-0.0")
const fmtNg = (v) => (v === null || v === undefined ? '—' : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString() : fixed(v, 1));
// A Qubit's under 10 in three figures, as in the notebook: one decimal made 0.148 ng/µL "0.1" and 0.043 "0.0".
const fmtQubit = (v) => (typeof v === 'number' && Math.abs(v) < 10 ? String(Number(v.toPrecision(3))) : fmtNg(v));
// What a reading came to: a number and its unit, or for a whole spectrum what it was read at.
// sheet: as a spreadsheet takes it, where "1,250" is two numbers or none.
function cameTo(r, sheet = false) {
  if (r.ng_ul != null) return [sheet && Math.abs(r.ng_ul) >= 1000 ? fixed(r.ng_ul, 0) : (r.instrument === 'qubit' ? fmtQubit : fmtNg)(r.ng_ul), 'ng/µL'];
  // (a protein that takes much more light than most is measured far below 0.1 mg/mL)
  if (r.value != null) return [fixed(r.value, Math.abs(r.value) >= 100 ? 0 : Math.abs(r.value) >= 20 ? 1 : Math.abs(r.value) < 0.1 && r.unit === 'mg/mL' ? 3 : 2), r.unit || ''];
  const at = Object.entries(r.at || {}).filter(([, v]) => v != null).slice(0, 3).map(([w, v]) => `A${w} ${fixed(v, 2)}`);
  return [at.join(' · ') || r.notes[0] || '—', ''];
}
// What its sample is called: a word to touch, and a box to write it in. (Its own until it is kept: the list is drawn
// again when the next reading comes in, which is just when somebody names the last one.)
function namer(r, done) {
  const box = h('span', { class: 'split namer' }), key = `sample ${r.id}`;
  const show = () => fill(box, h('button', { class: 'btn quiet small', type: 'button', onclick: (e) => { e.stopPropagation(); edit(); box.querySelector('input').focus(); } }, r.sample ? 'Rename' : 'Name it'));
  const edit = () => {
    if (!drafts.has(key)) drafts.set(key, { text: r.sample || '' });
    const input = writing(h('input', { type: 'text', maxlength: 60, placeholder: 'prep 1', 'aria-label': "the sample's name", autocomplete: 'off' }), key);
    const go = h('button', { class: 'btn small', type: 'button' }, 'Keep');
    const keep = async () => {
      const words = input.value;
      const out = await doing(go, () => post(`/api/v1/readings/${r.id}/sample`, { sample: words }), (x) => (x.notebook ? 'Named, in the notebook too.' : 'Named.'));
      if (out) { settled(key, words); Object.assign(r, out.reading); done(out.reading); }
    };
    go.addEventListener('click', (e) => { e.stopPropagation(); keep(); });
    input.addEventListener('click', (e) => e.stopPropagation());
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); keep(); } if (e.key === 'Escape') { drafts.delete(key); show(); } });
    fill(box, input, go);
  };
  if (drafts.has(key)) edit(); else show();
  return box;
}
// What to do about it, by which way it was out ("Too low" was told to dilute); nothing when it doesn't say which.
const qubitAdvice = (said) => (/low|</i.test(said) ? ' Too little for this assay: use more of the sample, or a more sensitive kit.' :
  /high|>/i.test(said) ? ' Too much for this assay: dilute the sample, or use a kit with a higher range.' : '');

// A spectrum, or several, as glowing dots along each line (brighter and whiter the higher, as on the watch), faint
// dotted marks where nucleic acids are read, and nothing else: no grid. Returns how to read a point back off it.
function spectrumChart(canvas, series, marks = [230, 260, 280]) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
  canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  const g = canvas.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  if (!series.length || !series[0].y || series[0].y.length < 2 || W < 50) return null;
  const pad = { l: 44, r: 12, t: 12, b: 30 };
  const first = series[0], x0 = first.x0, x1 = first.x0 + first.dx * (first.y.length - 1);
  let lo = 0, hi = 0.5;
  for (const s of series) for (const v of s.y) { if (v < lo) lo = v; if (v > hi) hi = v; }
  hi *= 1.06;
  const X = (x) => pad.l + (x - x0) / (x1 - x0) * (W - pad.l - pad.r);
  const Y = (v) => H - pad.b - (v - lo) / (hi - lo) * (H - pad.t - pad.b);
  g.font = '11px Fredoka, ui-rounded, system-ui, sans-serif'; g.textAlign = 'center';
  for (const m of marks) {
    if (m < x0 || m > x1) continue;
    const x = X(m);
    g.fillStyle = 'rgba(94,242,214,.2)';
    for (let y = pad.t; y < H - pad.b; y += 6) g.fillRect(x - 0.5, y, 1, 1.6);
    g.fillStyle = 'rgba(160,170,180,.75)'; g.fillText(String(m), x, H - pad.b + 17);
  }
  g.fillStyle = 'rgba(94,242,214,.16)';
  for (let x = pad.l; x < W - pad.r; x += 6) g.fillRect(x, Y(0) - 0.5, 1.6, 1);
  g.textAlign = 'right'; g.fillStyle = 'rgba(160,170,180,.75)';
  g.fillText(hi >= 10 ? (hi / 1.06).toFixed(0) : (hi / 1.06).toFixed(2), pad.l - 8, Y(hi / 1.06) + 4);
  g.fillText('0', pad.l - 8, Y(0) + 4);
  series.forEach((s, k) => {
    // (one that goes on for longer than the first, a whole spectrum beside DNA's, is drawn as far as that goes)
    const pts = s.y.map((v, i) => [s.x0 + s.dx * i, v]).filter(([x]) => x >= x0 && x <= x1).map(([x, v]) => [X(x), Y(v)]);
    const step = k ? 3.4 : 3.1, span = H - pad.t - pad.b;   // (closer, the glows add up to a neon tube)
    g.shadowBlur = k ? 5 : 7; g.shadowColor = `rgba(${s.rgb},.8)`;
    let left = 0;
    for (let i = 1; i < pts.length; i++) {
      const [ax, ay] = pts[i - 1], [bx, by] = pts[i], len = Math.hypot(bx - ax, by - ay);
      let d = left;
      for (; d < len; d += step) {
        const t = d / len, x = ax + (bx - ax) * t, y = ay + (by - ay) * t, up = Math.max(0, Math.min(1, 1 - (y - pad.t) / span));
        if (k === 0) {   // the one shown: teal, whiter towards the top, as the watch's card
          const w = up * up, c = [94 + (214 - 94) * w, 242 + (255 - 242) * w, 214 + (244 - 214) * w].map(Math.round);
          g.fillStyle = `rgba(${c[0]},${c[1]},${c[2]},${(0.55 + 0.45 * up).toFixed(3)})`;
        } else g.fillStyle = `rgba(${s.rgb},.75)`;
        g.beginPath(); g.arc(x, y, k ? 1.3 : 1.6, 0, 6.2832); g.fill();
      }
      left = d - len;
    }
    g.shadowBlur = 0;
  });
  return { at: (px) => x0 + (px - pad.l) / (W - pad.l - pad.r) * (x1 - x0), x0, x1 };
}

// A file's words: a spreadsheet on Windows saves the µ of "ng/µL" as one byte that isn't UTF-8, and read as UTF-8 the
// units were gone, and the concentration with them (2026-12-22).
async function tableText(file) {
  const bytes = await file.arrayBuffer();
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch (e) { return new TextDecoder('windows-1252').decode(bytes); }
}

function readingsView(main, asked, show) {
  const list = h('div', { class: 'days readings' }), chartCard = card(null), info = card(null), pane = h('div', { class: 'stack' }, chartCard, info);
  chartCard.classList.add('result');
  // The Qubit has no network: its readings come off its USB drive (Data, then the USB icon) as a CSV, taken in here.
  const file = h('input', { type: 'file', accept: '.csv,text/csv', 'aria-label': "the Qubit's CSV" });
  const takeIn = h('button', { class: 'btn small', type: 'button' }, 'Take them in');
  const importSaid = h('div', { class: 'small' });
  takeIn.addEventListener('click', async () => {
    const f = file.files && file.files[0]; if (!f) return file.click();
    if (f.size > 900000) { toast('That file is too big to be a Qubit\'s.', 'amber'); return; }
    const show = opening(), then = picked, r = await doing(takeIn, async () => post('/api/v1/readings/qubit/import', { csv: await tableText(f), name: f.name }));
    if (!r) return;
    toast(r.added ? `${r.added} new reading${r.added === 1 ? '' : 's'} from the Qubit${r.already ? ` (${r.already} already here)` : ''}.` : `Nothing new: all ${r.already} were already here.`);
    fill(importSaid, r.problems.map((x) => h('div', { class: 'amber tiny', text: x })));
    file.value = '';
    try { all = (await get('/api/v1/readings')).readings; } catch (e) { addTo(importSaid, h('div', { class: 'amber tiny', text: `The list is as it was before: ${e.message}` })); }
    if (!r.readings.length || left || !stillAt('readings') || picked !== then) return drawList();   // (who has picked another one by now stays with it)
    nowAt(`#/readings/${r.readings[0].id}`); open(r.readings[0].id, show);
  });
  addTo(main, h('h1', { text: 'Readings' }), h('div', { class: 'cols' },
    h('div', { class: 'stack' }, card('Add Qubit readings', h('p', { class: 'tiny dim', text: "On the Qubit: Data, then the USB icon. Then pick the .CSV from its drive here: only readings not here already are added." }),
      file, h('div', { class: 'split', style: { 'margin-top': '8px' } }, h('div', { class: 'grow' }), takeIn), importSaid), card('Readings', list)), pane));
  const idOf = ([machine, day, stem]) => (machine && day && stem ? `${machine}/${day}/${stem}` : null);
  let all = [], picked = idOf(asked), compare = [], wide = false, chart = null, listed = false, left = false;
  const got = new Map();
  const one = async (id) => { if (!got.has(id)) got.set(id, await get(`/api/v1/readings/${id}`)); return got.get(id); };
  const canvas = h('canvas', { class: 'spectrum', 'aria-label': 'the spectrum' });
  const readout = h('div', { class: 'tiny dim readout', text: 'Point at the curve for a value.' });
  const legend = h('div', { class: 'legend' });
  const range = switchFor(false, async (on, el) => { wide = on; el.setAttribute('aria-checked', on ? 'true' : 'false'); draw(); }, 'whole spectrum');
  canvas.addEventListener('mousemove', (e) => {
    if (!chart) return;
    const nm = chart.at(e.offsetX); if (nm < chart.x0 || nm > chart.x1) return;
    const parts = shown().map(([r, s]) => { const i = Math.round((nm - s.x0) / s.dx); const v = s.y[Math.max(0, Math.min(s.y.length - 1, i))];
      return `${r.day} ${r.time.slice(0, 5)}: ${v.toFixed(3)}`; });
    readout.textContent = `${Math.round(nm)} nm · absorbance at 10 mm · ${parts.join(' · ')}`;
  });
  canvas.addEventListener('mouseleave', () => { readout.textContent = 'Point at the curve for a value.'; });
  function shown() {
    return [picked, ...compare].filter(Boolean).map((id) => got.get(id)).filter(Boolean)
      .map((r, k) => [r, { ...((wide && r.wide) || r.curve), rgb: SERIES[k] }]);
  }
  function draw() { const r = got.get(picked); chart = spectrumChart(canvas, shown().map(([, s]) => s), (r && r.marks) || undefined); }
  async function toggle(id, button) {
    if (id === picked) return;
    const beside = picked;
    // (one that can't be had is no reason to take away the curves that are there)
    if (!compare.includes(id) && !await doing(button, async () => { const c = (await one(id)).curve; if (!c || !(c.y || []).length) throw new Error('That one has no curve to compare.'); return true; })) return;
    if (beside !== picked || left) return;   // (another one was picked meanwhile)
    compare = compare.includes(id) ? compare.filter((x) => x !== id) : [...compare, id].slice(-3);
    redraw();
  }
  const redraw = () => { drawList(); if (it.shows() === picked) drawPicked(); };   // (one that is still on its way is drawn with them when it comes)
  function drawList() {
    const rows = [], shownOne = all.find((r) => r.id === picked); let last = null;
    for (const r of all) {
      if (r.day !== last) { rows.push(h('h3', { text: dayName(r.day) })); last = r.day; }
      const inCmp = compare.includes(r.id), here = r.id === picked, qubit = r.instrument === 'qubit';
      const add = here || qubit || (shownOne && shownOne.instrument === 'qubit') ? null : h('button', { class: `btn quiet small${inCmp ? ' here' : ''}`, type: 'button', title: inCmp ? 'out of the comparison' : 'compare with the one shown',
        onclick: (e) => { e.stopPropagation(); sparks(e.clientX, e.clientY, inCmp ? '' : 'amber'); toggle(r.id, e.currentTarget); } }, inCmp ? '−' : '+');
      const [value, unit] = cameTo(r);
      rows.push(pickable(r.id, pick, { class: `row dot${qubit ? ' qubit' : ''}${r.notes.length && !qubit ? ' warn' : ''}` },
        h('div', { class: 'grow' }, h('div', {}, h('b', { text: value }), h('span', { class: 'small dim', text: `${unit ? ` ${unit}` : ''} ${kindOf(r)}` })),
          h('div', { class: 'tiny dim', text: (qubit ? [r.time.slice(0, 5), 'Qubit', r.sample || null] :
            [r.time.slice(0, 5), r.sample || null, r.read_at, r.r280 != null ? `260/280 ${r.r280.toFixed(2)}` : null, r.r230 != null ? `260/230 ${r.r230.toFixed(2)}` : null, r.corrected ? 'corrected' : null]).filter(Boolean).join(' · ') })),
        add));
    }
    redrawn(() => fill(list, rows.length ? rows : h('p', { class: 'empty', text: 'No readings yet: at the NanoDrop, say "blank", then "measure", or use its tab here.' })));
    it.mark();
  }
  const called = (id) => { const r = all.find((x) => x.id === id); return r ? [r.sample || null, dayName(r.day), r.time].filter(Boolean).join(' · ') : id; };
  const it = picking(list, pane, { load: one, draw: () => drawPicked(), say: (id, words) => { chart = null; fill(chartCard, h('h2', { text: called(id) }), words); clear(info); } });
  function open(id, show) {
    if (id !== picked) compare = [];
    picked = id; drawList();
    return it.pick(id, show, () => [chartCard]);
  }
  const pick = (id) => { nowAt(`#/readings/${id}`); open(id, opening()); };
  function drawPicked() {
    const r = got.get(picked), sm = r.summary || {};
    if (r.instrument === 'qubit') { compare = []; showQubit(r, sm); return; }
    fill(legend, shown().map(([x, s], k) => h('span', { class: 'chip', style: { '--c': `rgb(${s.rgb})` } },
      `${x.sample || `${x.day} ${x.time.slice(0, 5)}`} · ${cameTo(x)[0]}`, k ? h('button', { class: 'x', type: 'button', title: 'out of the comparison', onclick: () => toggle(x.id) }, '×') : null)));
    fill(chartCard, h('div', { class: 'split' }, h('div', { class: 'grow' }, h('h2', {}, `${cameTo(r)[0]} `, h('span', { class: 'small dim', text: `${cameTo(r)[1]} ${kindOf(r)}`.trim() })),
      h('div', { class: 'split' }, h('span', { class: 'tiny dim', text: `${r.sample ? `${r.sample} · ` : ''}${dayName(r.day)}, ${r.time} · read at ${r.read_at || '?'}` }),
        namer(r, (now) => { for (const x of all) if (x.id === now.id) Object.assign(x, now); redraw(); }))),
      r.wide ? h('label', { class: 'split tiny dim' }, 'whole spectrum', range) : null), canvas, readout, legend);
    draw();
    const blank = sm.blank_at ? new Date(sm.blank_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) : null;
    const its = Array.isArray(sm.rows) ? sm.rows.flat() :   // (a protein's, a culture's, a whole spectrum's: worked out where it was read)
      ['260/280', r.r280 != null ? r.r280.toFixed(2) : '—', '260/230', r.r230 != null ? r.r230.toFixed(2) : '—', 'A260 (10 mm)', r.a260_10mm != null ? r.a260_10mm.toFixed(3) : '—'];
    fill(info, h('h2', { text: 'This reading' }), kv(...its, sm.base_nm ? 'baseline taken off' : null, sm.base_nm ? `at ${sm.base_nm} nm` : null, 'read at', r.read_at || '—',
      sm.a260_1mm !== undefined ? 'A260 at 1 mm' : null, sm.a260_1mm, sm.ratio_used !== undefined ? 'paths\' ratio used' : null, sm.ratio_used,
      sm.ratio_measured ? 'ratio measured here' : null, sm.ratio_measured ? Number(sm.ratio_measured).toFixed(3) : null,
      'blank from', blank && r.buffer ? `${blank}, ${r.buffer}` : blank, 'exposure', sm.integration_ms ? `${sm.integration_ms} ms` : null),
      r.notes.map((n) => h('p', { class: 'amber small', text: n })),
      r.corrected ? h('p', { class: 'amber small', text: `Corrected ${r.corrected.on || ''}: ${r.corrected.why || ''} It was ${fmtNg(r.corrected.was && r.corrected.was.ng_ul)} ng/µL.` }) : null,
      h('div', { class: 'split', style: { 'margin-top': '10px' } }, h('a', { class: 'btn small', href: r.csv, download: '' }, 'The raw spectrum (CSV)'),
        h('a', { class: 'btn quiet small', href: `#/notebook/${r.day}` }, 'That day in the notebook')));
  }
  function showQubit(r, sm) {
    chart = null;
    const tube = sm.tube || {}, stock = sm.stock || {};
    fill(chartCard, h('div', { class: 'split' }, h('div', { class: 'grow' },
      h('h2', {}, r.ng_ul != null ? `${fmtQubit(r.ng_ul)} ` : `${r.notes[0] || '—'} `, h('span', { class: 'small dim', text: `${r.ng_ul != null ? 'ng/µL ' : ''}${r.kind}` })),
      h('div', { class: 'tiny dim', text: `${dayName(r.day)}, ${r.time} · Qubit${r.sample ? ` · ${r.sample}` : ''}` })), chip('fluorescence', 'plain')),
      r.notes.length ? h('p', { class: 'amber small', text: `The Qubit said: ${r.notes[0]}.${qubitAdvice(r.notes[0])}` }) : null,
      h('div', { style: { 'margin-top': '12px' } }), kv('in the original sample', stock.value ? `${stock.value} ${stock.units || ''}` : (r.ng_ul != null ? `${fmtQubit(r.ng_ul)} ng/µL (worked out)` : '—'),
        'in the Qubit tube', tube.value != null ? `${tube.value} ${tube.units || ''}` : '—',
        'sample volume', sm.volume_ul != null ? `${sm.volume_ul} µL` : '—', 'dilution', sm.dilution != null ? `${sm.dilution}×` : '—',
        'taken in', sm.imported ? `${sm.imported.replace('T', ' ').slice(0, 16)}${sm.file ? ` · ${sm.file}` : ''}` : '—'));
    const row = sm.row || {};
    fill(info, h('h2', { text: 'What the Qubit wrote' }), h('details', {}, h('summary', { class: 'small dim', text: `every column (${Object.keys(row).length})` }),
      h('div', { class: 'kv small' }, Object.entries(row).map(([k, v]) => [h('span', { text: k }), h('span', { text: v || '—' })]))),
      h('div', { class: 'split', style: { 'margin-top': '10px' } }, h('a', { class: 'btn quiet small', href: `#/notebook/${(sm.imported || '').slice(0, 10) || r.day}` }, 'The import in the notebook')));
  }
  get('/api/v1/readings').then((r) => {
    all = r.readings; listed = true;
    if (picked || all.length) open(picked || all[0].id, show); else { drawList(); fill(chartCard, h('p', { class: 'empty', text: 'Pick a reading.' })); }
  }).catch((e) => fail(list, e));
  let resized = 0;
  const onResize = () => { clearTimeout(resized); resized = setTimeout(draw, 120); };
  window.addEventListener('resize', onResize);
  return Object.assign(() => { left = true; window.removeEventListener('resize', onResize); }, {
    takes: (at, show, anew) => { if (anew || !idOf(at) || !listed) return false; open(idOf(at), show); return true; } });
}

// ── conversations, live: each exchange as the nightly review sees it, as it happens ──
const ROUTES_SAID = { command: 'command', local: 'worked out on the spot', model: 'the model', search: 'the model, after a search' };
const FILTERS = [['all', 'All'], ['trouble', 'Worth a look'], ['command', 'Commands'], ['model', 'The model'], ['search', 'Searches']];

function conversationsView(main, [day]) {
  // Which day is today is the box's to say, and each exchange says its own (where its recording and its flag are):
  // this browser's own clock, in another time zone or past midnight, asked for a day with nothing in it beside a live
  // stream of the box's, and sent their flags to the wrong day (the audit, 2026-12-21).
  let shownDay = day || '', today = '', stopped = false;
  const live = h('span', { class: 'chip plain off', text: day ? 'not today: not live' : 'connecting' });
  const dayChips = h('div', { class: 'legend' }), filterChips = h('div', { class: 'legend' });
  const list = h('div', { class: 'stack' }), count = h('div', { class: 'tiny dim' }), nothing = card(null, h('p', { class: 'empty' }));
  addTo(main, h('div', { class: 'split' }, h('h1', { class: 'grow', text: 'Conversations' }), live),
    card(null, h('div', { class: 'small dim', text: 'Every exchange with Puck as the nightly review sees it: what was heard, the way it took, what was said, the wait for the first word, and its recording. Flag one to put it in that night\'s review.' }),
      dayChips, filterChips, count), list);
  let turns = [], days = [], filter = 'all', es = null, since = '';
  const cards = new Map();

  function routeChip(t) {
    const words = t.route === 'command' && t.command ? `command: ${t.command.replace(/_/g, ' ')}` : ROUTES_SAID[t.route] || t.route;
    return chip(words, 'plain');
  }
  function show(t) {
    if (filter === 'trouble') return !!(t.trouble || t.slow || t.again || t.flag || t.errors.length);
    if (filter === 'model') return t.route === 'model';
    if (filter === 'search') return t.route === 'search';
    if (filter === 'command') return t.route === 'command' || t.route === 'local';
    return true;
  }
  const flagKey = (t) => `flag ${t.day || shownDay} ${t.id}`;
  function turnCard(t, open = false) {   // (open: with the box for a flag's note, as when there is a note in it)
    const play = t.audio ? h('button', { class: 'btn quiet small', type: 'button', title: 'what Puck heard' }, '▶ recording') : null;
    const where = h('div');
    if (play) play.addEventListener('click', () => {
      fill(where, h('audio', { controls: true, autoplay: true, preload: 'none', src: `/api/v1/conversations/audio/${t.day || shownDay}/${t.audio}` }));
      play.remove();
    });
    const key = flagKey(t), noteBox = writing(h('input', { type: 'text', placeholder: 'why (optional)', 'aria-label': 'why it is worth a look', maxlength: '300' }), key);
    if (noteBox.value.trim()) open = true;
    const flagBtn = t.flag && !open ? h('button', { class: 'btn quiet small', type: 'button' }, 'Unflag') : h('button', { class: 'btn small', type: 'button' }, open ? 'Flag it' : 'Flag');
    flagBtn.addEventListener('click', async (e) => {
      if (t.flag && !open) {
        const r = await doing(flagBtn, () => post('/api/v1/conversations/unflag', { day: t.day || shownDay, turn: t.turn }), 'Flag taken off.');
        if (r) { t.flag = null; place(t); }
        return;
      }
      if (!noteBox.isConnected) { flagBtn.before(noteBox); noteBox.focus(); flagBtn.textContent = 'Flag it'; return; }
      sparks(e.clientX, e.clientY, 'amber');
      const note = noteBox.value;
      const r = await doing(flagBtn, () => post('/api/v1/conversations/flag', { day: t.day || shownDay, turn: t.turn, note }), 'Flagged for tonight\'s review.');
      if (!r) return;
      settled(key, note);
      const now = turns.find((x) => x.id === t.id) || t;   // (it may have gone on meanwhile)
      now.flag = { note: note.trim() }; place(now, false, false);
    });
    noteBox.addEventListener('keydown', (e) => { if (e.key === 'Enter') flagBtn.click(); });
    const badges = [
      t.latency != null ? chip(`first word ${t.latency.toFixed(2)} s`, t.slow ? 'warn' : 'plain') : null,
      t.trouble_title ? chip(t.trouble_title, 'warn') : null,
      t.again && t.trouble !== 'again' ? chip('said again', 'warn') : null,
      t.interrupted ? chip('cut off', 'plain') : null,
      t.stranger ? chip('a voice it didn\'t know', 'warn') : null,
      t.flag ? chip(t.flag.note ? `flagged: ${t.flag.note}` : 'flagged', 'warn') : null];
    const detail = [t.searches.length ? `searched: ${t.searches.join(' · ')}` : null, t.notes_searched ? 'searched your notes' : null,
      t.trouble_note || null, ...t.warnings.map((w) => `warning: ${w}`), ...t.errors.map((x) => `error: ${x}`),
      `${t.speech_s} s of speech at ${t.level_db} dBFS · ${t.turn || 'no id'}`].filter(Boolean);
    return h('section', { class: `card turn${t.trouble || t.errors.length ? ' worth' : ''}`, 'data-id': t.id },
      h('div', { class: 'split' }, h('div', { class: 'grow tiny dim', text: `${t.time} · ${t.body || '?'}` }), routeChip(t)),
      h('p', { class: 'heard', text: t.heard ? `“${t.heard}”` : '(no words in it)' }),
      t.said.length ? h('div', { class: 'said' }, t.said.map((line) => h('div', { class: 'row dot off' }, h('div', { class: 'grow', text: line })))) :
        h('p', { class: 'tiny faint', text: t.cut || 'Nothing said back.' }),
      h('div', { class: 'legend' }, badges),
      h('details', { class: 'tiny dim' }, h('summary', { text: 'more' }), detail.map((x) => h('div', { text: x }))),
      h('div', { class: 'split', style: { 'margin-top': '8px' } }, where, h('div', { class: 'grow' }), play, open ? noteBox : null, flagBtn));
  }
  function place(t, fresh = false, open = null) {   // (open: as it is on the page, unless said)
    const i = turns.findIndex((x) => x.id === t.id);
    if (i >= 0) turns[i] = t; else turns.unshift(t);
    const old = cards.get(t.id);
    if (open === null) open = !!old && !!$('[data-draft]', old);
    const el = turnCard(t, open);
    cards.set(t.id, el);
    if (!show(t) && !open) { if (old) old.remove(); return counted(); }
    redrawn(() => { if (old && old.isConnected) old.replaceWith(el); else list.prepend(el); });
    if (fresh) { el.classList.add('fresh'); setTimeout(() => el.classList.remove('fresh'), 1600); }
    counted();
  }
  function counted() {
    const n = turns.filter(show).length;
    count.textContent = `${n} of ${turns.length} exchange${turns.length === 1 ? '' : 's'}${shownDay && shownDay !== today ? ` on ${shownDay}` : ' today'}`;
    if (n) return nothing.remove();   // ("Nothing said to Puck yet" stayed, under the day's first exchange)
    nothing.firstChild.textContent = turns.length ? 'None of these.' : 'Nothing said to Puck yet that day.';
    if (!nothing.isConnected) list.append(nothing);
  }
  function drawAll() {
    cards.clear();
    redrawn(() => fill(list, turns.filter(show).map((t) => { const el = turnCard(t); cards.set(t.id, el); return el; })));
    counted();
  }
  function drawDays() {
    fill(dayChips, days.slice(0, 10).map((d) => h('a', { class: `btn small${d === shownDay ? ' here' : ' quiet'}`, href: `#/conversations/${d}` }, d === today ? 'today' : d)));
  }
  // Off the page: deleted for good, or of a day that is over.
  function drop(away) {
    for (const t of away) {
      const el = cards.get(t.id); if (el) el.remove();
      cards.delete(t.id);
    }
    turns = turns.filter((t) => !away.includes(t));
    counted();
  }
  // What the stream says is there: the day, and the ids of its exchanges.
  function there(d, ids) {
    if (d !== shownDay) {   // (midnight, or a day that couldn't be asked for before)
      today = d;
      if (!days.includes(d)) days.unshift(d);
      if (day) {   // (the day that is over is in the address: it stays)
        stopped = true; es.close(); es = null;
        live.className = 'chip plain off'; live.textContent = 'not today any more: not live';
        counted(); return drawDays();
      }
      shownDay = d;   // (on to the new day, but not away from a note being written)
      drop(turns.filter((t) => t.day !== d && !(cards.has(t.id) && $('[data-draft]', cards.get(t.id)))));
      if (!turns.length) drawAll();
      drawDays();
    }
    const away = turns.filter((t) => t.day === d && !ids.includes(t.id));
    for (const t of away) drafts.delete(flagKey(t));
    drop(away);
  }
  fill(filterChips, FILTERS.map(([id, name]) => h('button', { class: `btn small${id === filter ? ' here' : ' quiet'}`, type: 'button',
    onclick: (e) => { filter = id; [...filterChips.children].forEach((b) => { b.classList.toggle('here', b === e.currentTarget); b.classList.toggle('quiet', b !== e.currentTarget); }); drawAll(); } }, name)));
  // (no day asked for: the box's today, which it says)
  get(`/api/v1/conversations/turns${day ? `?day=${encodeURIComponent(day)}` : ''}`).then((r) => {
    shownDay = r.day; today = r.today || r.day; days = r.days; since = r.as_of || '';
    turns = r.turns; drawAll(); drawDays();
    if (shownDay === today) listen(); else live.textContent = 'not today: not live';
  }).catch((e) => { fail(list, e); if (!day) listen(true); });   // (it is asked for again, and sent whole)
  let wait = 3000;
  function listen(back = false) {
    if (es || stopped || !window.EventSource) return;
    es = new EventSource(`/api/v1/conversations/live?since=${encodeURIComponent(since)}${back ? '&back=1' : ''}`);
    es.addEventListener('ready', (e) => {
      live.className = 'chip live'; live.textContent = 'live'; wait = 3000;
      let is = {};
      try { is = JSON.parse(e.data) || {}; } catch (err) { /* nothing said about it */ }
      if (is.day && Array.isArray(is.ids)) there(is.day, is.ids);
    });
    es.addEventListener('turn', (e) => { try { place(JSON.parse(e.data), true); } catch (err) { /* a broken event: the next one carries the turn whole */ } });
    // (deleted for good meanwhile: off this page too -- it stayed here, words and all, after "nothing of it is left")
    es.addEventListener('gone', (e) => {
      let ids;
      try { ids = new Set(JSON.parse(e.data).ids); } catch (err) { return; }
      const away = turns.filter((t) => ids.has(t.id));
      for (const t of away) drafts.delete(flagKey(t));
      drop(away);
    });
    // (every live stream was taken, and this one, the oldest of this sign-in's, made way for a newer page; or its sign-in
    // ended -- signed out, a new token: it stays away)
    es.addEventListener('ended', (e) => {
      let why = {};
      try { why = JSON.parse(e.data) || {}; } catch (err) { /* as made way */ }
      es.close(); es = null; live.className = 'chip plain off';
      live.textContent = why.signed_out ? 'not live: signed out' : 'not live here: a newer page is';
    });
    es.onerror = () => {
      live.className = 'chip plain off'; live.textContent = 'reconnecting';
      // An answer that isn't the stream ends an EventSource for good -- tailscale serve's 502 while Puck restarts, a
      // 429 -- and the page never came back, nor showed what was heard meanwhile (the audit, 2026-12-21). A new one
      // is made, saying it is coming back: it is sent the whole day.
      if (es && es.readyState === EventSource.CLOSED) { es = null; setTimeout(() => listen(true), wait); wait = Math.min(60000, wait * 1.5); }
    };
  }
  return () => { stopped = true; if (es) es.close(); };
}

// ── voice: the voice tuner (voice-tuner/, served here by dash/voice.py from Puck's own files), framed ──
function voiceView(main) {
  const tuner = h('iframe', { class: 'tuner', src: '/dash/voice/', title: "Puck's voice tuner", allow: 'cross-origin-isolated; autoplay' });
  main.append(h('h1', { text: 'Voice' }),
    h('p', { class: 'small dim', text: 'Shape a voice by ear. It is spoken here, in this browser, by the very model Puck speaks with. "Give it to Puck" keeps it among Puck\'s voices, and Puck speaks with it from then on.' }),
    tuner);
  // (touched again, its tab leaves it alone once it is there: it would fetch the model anew)
  return Object.assign(() => {}, { takes: () => { const at = tuner.contentDocument; return !!at && !!at.getElementById('speak'); } });
}

// ── bench: what is growing, and what it was made on ──
// Both registers are markdown beside the notebook and theirs to correct by hand; this shows what Puck has read out of
// them and lets one be taken out. It says how long since a culture was moved on and never that it is overdue: only
// they know the interval for a line (cultures.aloud says the same thing aloud).
function benchView(main) {
  const cultures = card(null), media = card(null);
  main.append(h('h1', { text: 'Bench' }), h('div', { class: 'stack' }, cultures, media));
  async function load() {
    try {
      const r = await get('/api/v1/registers');
      fill(cultures, h('h2', { text: `In culture (${r.cultures.length})` }), r.cultures.length
        ? r.cultures.map((c) => {
          const drop = sure('Forget', 'Take it out?', async (b) => {
            if (await doing(b, () => post('/api/v1/registers/forget', { kind: 'culture', name: c.name }), 'Taken out.')) load();
          }, 'quiet small');
          const said = c.seen.slice().reverse().map((x) => h('div', { class: 'small' },
            h('span', { class: 'faint', text: `${x.day} · ` }), x.said));
          return h('div', { class: 'row' }, h('div', { class: 'grow' },
            h('div', {},
              h('strong', { text: c.name }),
              c.what && c.what.toLowerCase() !== c.name.toLowerCase() ? h('span', { class: 'faint small', text: ` · ${c.what}` }) : null,
              c.due ? h('span', { class: 'amber small', text: ` · ${c.how_long}` }) : null),
            kv('on', c.medium || '—', 'moved on', c.moved ? `${c.moved} (${c.how_long})` : 'not said'),
            c.names.length ? h('div', { class: 'small faint', text: `also called: ${c.names.join(', ')}` }) : null,
            said.length ? h('details', {}, h('summary', { class: 'small', text: `what you said (${said.length})` }), said) : null,
            c.extra.length ? h('div', { class: 'small faint', text: c.extra.join(' ') }) : null), drop);
        })
        : h('p', { class: 'empty', text: 'Nothing in the register yet. It fills from the lab entries you dictate.' }));
      fill(media, h('h2', { text: `Media (${r.recipes.length})` }), r.recipes.length
        ? r.recipes.map((m) => {
          const drop = sure('Forget', 'Take it out?', async (b) => {
            if (await doing(b, () => post('/api/v1/registers/forget', { kind: 'recipe', name: m.name }), 'Taken out.')) load();
          }, 'quiet small');
          return h('div', { class: 'row' }, h('div', { class: 'grow' },
            h('div', {}, h('strong', { text: m.name }),
              h('span', { class: 'faint small', text: m.last_day ? ` · last made ${m.last_day}` : '' })),
            m.batches.map((b, i) => h('details', { open: i === 0 },
              h('summary', { class: 'small' }, `${b.day}${b.volume ? ', ' + b.volume : ''}${b.gel ? ' · set with ' + b.gel : ''}`),
              b.parts.length ? h('ul', { class: 'small' }, b.parts.map((part) => h('li', { text: part })))
                : h('p', { class: 'small faint', text: 'Nothing of it stood in the entry word for word.' }))),
            m.extra.length ? h('div', { class: 'small faint', text: m.extra.join(' ') }) : null), drop);
        })
        : h('p', { class: 'empty', text: 'No media yet. Say what went into one as you make it up.' }));
    } catch (e) { fail(cultures, e); }
  }
  load();
}

// ── the Chat tab: text Puck when you would rather not talk, in the one conversation the watch shares ──
// It posts to /api/v1/chat (ask.py's own path, behind the dashboard's door) and shows each sentence of the reply as it is
// written; recent history on open is the one live conversation, read from /api/v1/conversations. One continuous
// conversation, voice and text.
//
// What was typed goes once, is kept once and is shown once, wherever they are by then. So what is being answered is the page's and
// not the tab's, its box is empty from the moment it goes, and it has an id, by which Puck knows it again (ask.Once): an answer
// that is lost on its way is fetched, and nothing is done a second time unless they send it again. (2027-01-01: after a look at
// another tab it was in its box again as if it had never gone, and was sent once more; an order whose answer got lost was
// carried out twice.)
const talk = {
  now: null,       // what is being answered: {id, text, typed, said: [its sentences so far], got: all of it, note: what is the matter, failed: why there is no answer}
  left: [],        // what ended while the tab wasn't open, and what failed while other words were in the box
  back: null,      // {id, text}: what is in the box again though it may have got to Puck
  changed: null,   // draws one of them, while the tab is open
};
const AGAIN_S = [1, 2, 4, 8, 15];   // (so long after each time that no answer came)
const SILENT_MS = 25000;   // (not a line for so long, not even that Puck is still at it: that connection is gone)
const LONG = 3;            // (so many lines without a word, one at once and then one every ten seconds: it takes long, and can be let go)
const forgetTalk = () => { Object.assign(talk, { now: null, left: [], back: null }); };
async function answered(x) {
  const mine = () => talk.now === x, changed = () => { if (talk.changed) talk.changed(x); };
  Object.assign(x, { said: [], got: null, note: '', failed: '', waits: 0 });
  talk.now = x; changed();
  for (let tries = 0; ; tries++) {
    const line = x.line = new AbortController();
    let silent = 0, n = 0;
    const heard = () => { clearTimeout(silent); silent = setTimeout(() => line.abort(), SILENT_MS); };
    heard();
    try {
      // (again: only its answer. Whether it is asked once more, when Puck knows nothing of it, is for them to say)
      x.got = await call('POST', '/api/v1/chat', { text: x.text, id: x.id, stream: true, again: tries > 0 || !!x.follows }, line.signal, (sentence) => {
        heard(); x.note = '';
        if (sentence) { if (!n++) x.said = []; x.said.push(sentence); x.waits = 0; } else x.waits++;   // (it comes from its first sentence on)
        if (mine()) changed();
      });
      break;
    } catch (e) {
      if (!mine()) return;   // (signed out meanwhile, or let go)
      if (e.status || tries === AGAIN_S.length) return notAnswered(x, e, tries);
      x.note = "Puck isn't answering. I'm still trying to get its answer."; changed();
    } finally { clearTimeout(silent); }
    await new Promise((r) => setTimeout(r, AGAIN_S[tries] * 1000));
    if (!mine()) return;
  }
  if (!mine()) return;
  talk.now = null; x.note = '';
  if (talk.changed) changed(); else talk.left.push(x);
}
// Its words are in the box again, to be sent once more; when there are others in it by now it stays where it is, and says why.
// (Without an answer nobody knows whether it got to Puck: sent again as it is, it goes under the same id.)
function notAnswered(x, e, tries) {
  const why = e.data && e.data.busy ? e.data.say : e.message, unsure = !e.status || (e.status === 401 && tries > 0), box = boxOf('chat');
  talk.now = null; x.note = ''; x.same = unsure ? x.id : null;
  if ((drafts.get('chat') || { text: '' }).text.trim()) { x.failed = why; talk.left.push(x); } else {
    x.gone = true; talk.back = unsure ? { id: x.id, text: x.text } : null;
    drafts.set('chat', { text: x.typed }); if (box) box.value = x.typed;
  }
  if (talk.changed) talk.changed(x);
  if (e.status !== 401) toast(why, 'amber');
}

function chatView(main) {
  const thread = h('div', { class: 'thread', 'aria-live': 'polite' });
  const box = writing(h('textarea', { rows: '1', placeholder: 'Text Puck…', 'aria-label': 'your message', enterkeyhint: 'send' }), 'chat');
  const send = h('button', { class: 'btn send', type: 'button' }, 'Send');
  main.append(h('h1', { text: 'Chat' }), h('div', { class: 'chat' }, thread, h('div', { class: 'ask' }, h('div', { class: 'grow' }, box), send)));
  const nearBottom = () => thread.scrollTop + thread.clientHeight >= thread.scrollHeight - 48;
  const toBottom = () => { thread.scrollTop = thread.scrollHeight; };
  const grow = () => { box.style.height = 'auto'; box.style.height = Math.min((box.scrollHeight || 44) + 2, Math.round((window.innerHeight || 600) * 0.4)) + 'px'; };   // (and its edge: two pixels too low, it had a scrollbar)
  const stands = new Map();   // one of talk's -> its parts as they stand here: {you, note, puck}
  let known = false, closed = false;   // (known: what was said before is there, or there is nothing)

  const bubble = (role, text) => h('div', { class: `bubble ${role}` }, h('span', { class: 'who', text: role === 'you' ? 'You' : 'Puck' }), h('span', { class: 'said', text }));
  const whole = (got) => (got.sentences && got.sentences.length ? got.sentences.join(' ') : got.say) || '…';
  function greet() {   // (while nothing else stands there)
    const is = $('.empty', thread), want = known && !$('.bubble', thread);
    if (is && !want) is.remove();
    if (!is && want) thread.append(h('p', { class: 'empty', text: 'Say hello — it is the same Puck you talk to on your watch.' }));
  }
  function off(x) { const p = stands.get(x); if (p) for (const el of [p.you, p.puck]) if (el) el.remove(); stands.delete(x); }
  function puts(p, el) { if (p.puck) p.puck.replaceWith(el); else thread.append(el); p.puck = el; }
  function draw(x) {   // one of them, as far as it has got
    const follow = nearBottom();   // (as it was before there was more: whoever reads further up stays there, and who reads along sees each sentence)
    if (x.gone) { off(x); grow(); box.focus(); } else {
      let p = stands.get(x);
      if (!p) { stands.set(x, p = { you: bubble('you', x.text), note: h('div', { class: 'tiny amber note' }), says: '', puck: null }); p.you.append(p.note); thread.append(p.you); }
      const long = !x.got && x.waits >= LONG, says = x.failed || x.note || (long ? 'Puck is still thinking.' : '');
      if (p.says !== says) {   // (as long as it says the same its buttons stay the same ones: under a finger perhaps)
        p.says = says;
        const choice = (words, act) => h('button', { class: 'btn quiet small', type: 'button', onclick: act }, words);
        fill(p.note, says, x.failed ? h('div', { class: 'split' }, choice('Send again', () => sendAgain(x)), choice('Never mind', () => { drop(x); greet(); })) :
          says && !x.note ? h('div', { class: 'split' }, choice('Never mind', () => letGo(x))) : null);
      }
      const words = x.got ? whole(x.got) : x.said.join(' ');
      if (x.failed) { if (p.puck) p.puck.remove(); p.puck = null; } else if (!words) {
        if (!p.puck) puts(p, h('div', { class: 'bubble puck thinking', 'aria-label': 'Puck is thinking' }, h('i'), h('i'), h('i')));
      } else {   // the first sentence takes the place of the dots, the next go behind it
        if (!p.puck || p.puck.classList.contains('thinking')) puts(p, bubble('puck', words));
        const said = $('.said', p.puck), had = said.textContent;   // (only what is new: what was picked out of it stays picked out)
        if (!words.startsWith(had)) said.textContent = words; else if (words !== had) said.append(words.slice(had.length));
        p.puck.classList.toggle('writing', !x.got);
      }
      // anything else a watch would get (a card, say): named, never dropped on the floor and never crashing the page
      if (x.got) for (const [k, v] of Object.entries(x.got)) {
        if (!['say', 'sentences', 'busy'].includes(k) && v && typeof v === 'object') p.puck.append(h('div', { class: 'tiny faint', text: `(${k} — on your watch)` }));
      }
      if (x.got) readyAt = Date.now();
    }
    greet(); atWork();
    if (follow) toBottom();
  }
  // While they type, Puck's brain reads everything but the question, so that the answer begins about two seconds sooner.
  // (Read once it stays read for a while; after an answer it reads on by itself, ask.py.)
  let readyAt = 0;
  const ready = () => {
    if (talk.now || Date.now() - readyAt < 10000) return;
    readyAt = Date.now();
    post('/api/v1/chat/ready', {}).catch(() => {});   // (only sooner: without it the answer comes all the same)
  };

  function go(typed, id) { answered({ id: id || newId(), text: typed.trim(), typed }); toBottom(); }
  const oneByOne = () => toast('Puck is still answering: one at a time.', 'amber');
  function sendIt() {
    const typed = box.value, text = typed.trim(), back = talk.back;
    if (talk.now) return text ? oneByOne() : undefined;
    if (!text) return box.focus();
    talk.back = null; drafts.delete('chat'); box.value = ''; grow();
    go(typed, back && back.text === text ? back.id : null);
  }
  const atWork = () => { send.disabled = !!talk.now; send.classList.toggle('busy', !!talk.now); };
  const drop = (x) => { talk.left = talk.left.filter((y) => y !== x); off(x); };
  function letGo(x) {   // (one that goes round and round: nothing else could be asked before it was over, and a page loaded again took it up again)
    talk.now = null; x.line.abort(); drop(x); greet(); atWork();
    post('/api/v1/chat/stop', { id: x.id }).catch(() => {});   // (if that doesn't get there: nobody follows it any more, and Puck gives it up by itself)
  }
  function sendAgain(x) {
    if (talk.now) return oneByOne();
    drop(x);
    go(x.typed, x.same);
  }
  send.addEventListener('click', sendIt);
  box.addEventListener('input', () => { grow(); if (box.value.trim()) ready(); });
  box.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendIt(); } });

  // The one live conversation (voice and text), to show on open: the non-sim one, the unified "puck" for choice.
  const pickShared = (list) => {
    const real = (list || []).filter((c) => !c.sim && (c.latest || []).length);
    return real.find((c) => c.key === 'puck') || real.sort((a, b) => (a.idle_s ?? 1e9) - (b.idle_s ?? 1e9))[0] || null;
  };
  async function before() {   // what was said until now goes above what is here already
    let r;
    try { r = await get('/api/v1/conversations'); } catch (e) {
      if (closed || e.status === 401) return;
      const why = h('div', { class: 'failed split' }, h('p', { class: 'amber small grow' }, `What was said before can't be shown. ${e.message}`), h('button', { class: 'btn small', type: 'button', onclick: () => { why.remove(); before(); } }, 'Try again'));
      return thread.prepend(why);
    }
    if (closed) return;
    const shared = pickShared(r.conversations), all = shared ? shared.latest.filter((m) => m.role === 'user' || m.role === 'assistant') : [], waiting = r.asked || [];
    const ids = new Set(all.map((m) => m.typed).filter(Boolean)), got = (id) => ids.has(id) || waiting.some((a) => a.id === id);
    // (it had got to Puck after all: it doesn't wait in the box as if it hadn't)
    if (talk.back && got(talk.back.id)) { if (box.value.trim() === talk.back.text) { drafts.delete('chat'); box.value = ''; } talk.back = null; }
    // What the conversation has is shown out of it, each at its place. Only what is being answered stands here as far as it has got.
    for (const x of [...stands.keys()]) if (x !== talk.now && ids.has(x.id)) drop(x);
    let here = false;
    const old = all.filter((m) => { if (m.role === 'user') here = !!talk.now && m.typed === talk.now.id; return !here; });
    thread.prepend(...old.map((m) => bubble(m.role === 'user' ? 'you' : 'puck', m.text)));
    known = true; greet(); grow(); toBottom();
    // (asked from here before the page was loaded again, and not in the conversation yet)
    for (const a of waiting) {
      if (closed || talk.now) break;
      if (!ids.has(a.id) && ![...stands.keys()].some((x) => x.id === a.id)) await answered({ id: a.id, text: a.text, typed: a.text, follows: true });
    }
  }
  talk.changed = draw;
  for (const x of [...talk.left, talk.now]) if (x) draw(x);
  talk.left = talk.left.filter((x) => x.failed);   // (the others have been seen now)
  toBottom(); ready(); before();
  requestAnimationFrame(() => box.focus());
  return () => { closed = true; talk.changed = null; };
}

const VIEWS = { overview, chat: chatView, conversations: conversationsView, notebook: notebookView, bench: benchView, readings: readingsView, memory: memoryView, settings: settingsView, voice: voiceView,
  machines: machinesView, machine: machineView, puck: puckView, todo: todoView, logs: logsView, nightly: nightlyView };
route();
