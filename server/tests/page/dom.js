// A small stand-in for a browser's document, for dashboard.js and tuner.js beside it: only what Puck's two pages use,
// and that much behaving as a browser's does (children, classes, events that bubble, what a box holds, where the
// keyboard is). What it hasn't got, it says, instead of letting a test pass on nothing.
'use strict';

class Ev {
  constructor(type, init = {}) {
    Object.assign(this, { type, bubbles: true }, init);
    this.defaultPrevented = false; this._stopped = false;
  }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this._stopped = true; }
}

class Target {
  constructor() { this._on = new Map(); }
  addEventListener(type, fn, options) {
    if (!this._on.has(type)) this._on.set(type, []);
    this._on.get(type).push({ fn, once: !!(options && options.once), first: !!(options && options.capture) });
  }
  removeEventListener(type, fn) { this._on.set(type, (this._on.get(type) || []).filter((x) => x.fn !== fn)); }
  fire(ev, first) {   // here only: what a window or an EventSource does (first: only those that hear of it on its way down, or only the others)
    for (const x of [...(this._on.get(ev.type) || [])]) if (first === undefined || x.first === first) { if (x.once) this.removeEventListener(ev.type, x.fn); x.fn.call(this, ev); }
    if (!first && typeof this['on' + ev.type] === 'function') this['on' + ev.type](ev);
  }
  dispatchEvent(ev) {   // here, and up through everything it is in; before that down to here, for who wants to hear of it first
    ev.target = ev.target || this;
    const up = [];
    for (let n = this; n; n = n.parentNode || (n === page ? doc : null)) up.push(n);
    for (const n of [...up].reverse()) { if (ev._stopped) break; ev.currentTarget = n; n.fire(ev, true); }
    for (const n of up) {
      if (ev._stopped) break;
      ev.currentTarget = n; n.fire(ev, false);
      if (!ev.bubbles) break;
    }
    return !ev.defaultPrevented;
  }
}

class Node extends Target {
  constructor() { super(); this.childNodes = []; this.parentNode = null; }
  get firstChild() { return this.childNodes[0] || null; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === page; }
  contains(other) { for (let n = other; n; n = n.parentNode) if (n === this) return true; return false; }
  _adopt(kid, into) { const n = kid instanceof Node ? kid : new Text(String(kid)); n.remove(); n.parentNode = into; return n; }
  append(...kids) { for (const k of kids) this.childNodes.push(this._adopt(k, this)); }
  prepend(...kids) { this.childNodes.unshift(...kids.map((k) => this._adopt(k, this))); }
  before(...kids) {
    const p = this.parentNode; if (!p) return;
    for (const k of kids) { const n = this._adopt(k, p); p.childNodes.splice(p.childNodes.indexOf(this), 0, n); }
  }
  after(...kids) {
    const p = this.parentNode; if (!p) return;
    for (const k of kids.reverse()) { const n = this._adopt(k, p); p.childNodes.splice(p.childNodes.indexOf(this) + 1, 0, n); }
  }
  replaceWith(...kids) { if (!this.parentNode) return; this.before(...kids); this.remove(); }
  remove() {
    const p = this.parentNode; if (!p) return;
    // (what has the keyboard loses it when it leaves the document, and isn't given it back by being put in again)
    if (doc.activeElement && this.isConnected && this.contains(doc.activeElement)) doc.activeElement = doc.body;
    p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null;
  }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { for (const c of [...this.childNodes]) c.remove(); if (v !== '' && v !== null) this.append(new Text(String(v))); }
}
class Text extends Node {
  constructor(data) { super(); this.data = data; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}

class Style {
  constructor() { this._p = {}; }
  setProperty(k, v) { this._p[k] = String(v); }
  getPropertyValue(k) { return this._p[k] || ''; }
}

// Selectors: tag.class[attr="v"][attr^="v"]#id, one inside another ("a b"), and lists of them ("a, b").
function compound(s) {
  const out = { tag: null, classes: [], attrs: [], id: null };
  let rest = s, m = /^[a-z][a-z0-9]*/i.exec(rest);
  if (m) { out.tag = m[0].toUpperCase(); rest = rest.slice(m[0].length); }
  while (rest) {
    if ((m = /^\.([\w-]+)/.exec(rest))) out.classes.push(m[1]);
    else if ((m = /^#([\w-]+)/.exec(rest))) out.id = m[1];
    else if ((m = /^\[([\w-]+)(?:(\^?=)["']?([^"'\]]*)["']?)?\]/.exec(rest))) out.attrs.push([m[1], m[2], m[3]]);
    else throw new Error(`not a selector this stand-in knows: ${s}`);
    rest = rest.slice(m[0].length);
  }
  return out;
}
const fits = (el, c) => (!c.tag || el.tagName === c.tag) && c.classes.every((x) => el.classList.contains(x)) &&
  (!c.id || el.getAttribute('id') === c.id) &&
  c.attrs.every(([k, how, v]) => el.hasAttribute(k) && (!how || (how === '=' ? el.getAttribute(k) === v : el.getAttribute(k).startsWith(v))));
function matches(el, selector) {
  return selector.split(',').some((one) => {
    const parts = one.trim().split(/\s+/).map(compound);
    let i = parts.length - 1;
    if (!fits(el, parts[i])) return false;
    i--;
    for (let n = el.parentNode; n && i >= 0; n = n.parentNode) if (n instanceof Element && fits(n, parts[i])) i--;
    return i < 0;
  });
}

class Classes {
  constructor(el) { this._el = el; }
  _all() { return (this._el.getAttribute('class') || '').split(/\s+/).filter(Boolean); }
  contains(c) { return this._all().includes(c); }
  add(...c) { this._el._a.set('class', [...new Set([...this._all(), ...c])].join(' ')); }
  remove(...c) { this._el._a.set('class', this._all().filter((x) => !c.includes(x)).join(' ')); }
  toggle(c, on = !this.contains(c)) { if (on) this.add(c); else this.remove(c); return on; }
}

class Element extends Node {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase(); this._a = new Map(); this.style = new Style(); this.classList = new Classes(this); this.disabled = false;
    Object.assign(this, { scrollTop: 0, clientHeight: 400, scrollHeight: 400, clientWidth: 800, width: 0, height: 0 });
    const a = this._a;
    this.dataset = new Proxy({}, { get: (_, k) => a.get(`data-${String(k)}`), set: (_, k, v) => { a.set(`data-${String(k)}`, String(v)); return true; } });
  }
  get className() { return this._a.get('class') || ''; }
  set className(v) { this._a.set('class', String(v)); }
  get hidden() { return this.hasAttribute('hidden'); }
  set hidden(v) { if (v) this._a.set('hidden', ''); else this._a.delete('hidden'); }
  setAttribute(k, v) { this._a.set(k, String(v)); if (k === 'disabled' || k === 'open') this[k] = true; }
  getAttribute(k) { return this._a.has(k) ? this._a.get(k) : null; }
  hasAttribute(k) { return this._a.has(k); }
  removeAttribute(k) { this._a.delete(k); }
  get children() { return this.childNodes.filter((c) => c instanceof Element); }
  *_inside() { for (const c of this.children) { yield c; yield* c._inside(); } }
  querySelectorAll(selector) { return [...this._inside()].filter((e) => matches(e, selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  matches(selector) { return matches(this, selector); }
  closest(selector) { for (let n = this; n instanceof Element; n = n.parentNode) if (matches(n, selector)) return n; return null; }
  focus() { if (this.isConnected) doc.activeElement = this; }
  blur() { if (doc.activeElement === this) doc.activeElement = doc.body; }
  select() {}
  setPointerCapture() {}
  scrollIntoView(how = {}) { doc.brought.push(this); doc.how = how; }
  click() {   // (a link that isn't stopped is followed: to a place on this page, that is all it does)
    if (this.disabled) return;
    const go = this.dispatchEvent(new Ev('click', { clientX: 1, clientY: 1 })), link = this.closest('a[href^="#"]');
    if (go && link && doc.follow) doc.follow(link.getAttribute('href'));
  }
  // (where it is on the screen is for dashboard.js to say; what isn't shown is nowhere)
  getBoundingClientRect() {
    const shown = this.isConnected && !this.closest('[hidden]'), [top, height] = !shown ? [0, 0] : doc.lies ? doc.lies(this) : [0, 200];
    return { left: 0, top, width: shown ? this.clientWidth : 0, height, bottom: top + height };
  }
  getContext() {   // (a canvas nobody looks at)
    const nothing = () => undefined;
    return new Proxy({}, { set: (t, k, v) => { t[k] = v; return true; },
      get: (t, k) => (k in t ? t[k] : k === 'createRadialGradient' ? () => ({ addColorStop: nothing }) : nothing) });
  }
  get options() { return [...this._inside()].filter((e) => e.tagName === 'OPTION'); }
  get value() {
    if (this.tagName === 'SELECT') {
      const chosen = this.options.find((o) => o._chosen) || (this._none ? null : this.options[0]);
      return chosen ? chosen.getAttribute('value') : '';
    }
    const v = this._v !== undefined ? this._v : this.getAttribute('value') || '';
    if (this.getAttribute('type') !== 'range') return v;
    const [lo, hi, step] = [['min', 0], ['max', 100], ['step', 1]].map(([k, or]) => Number(this.getAttribute(k) || or));
    const n = Number.isNaN(Number(v)) ? (lo + hi) / 2 : Math.max(lo, Math.min(hi, Number(v)));
    return String(lo + Math.round((n - lo) / step) * step);
  }
  set value(v) {
    if (this.tagName === 'OPTION') this._a.set('value', String(v));
    else if (this.tagName !== 'SELECT') { this._v = String(v); this._at = [this._v.length, this._v.length]; }
    else {   // (a value none of its options has: none is chosen, and it reads '')
      for (const o of this.options) o._chosen = o.getAttribute('value') === String(v);
      this._none = !this.options.some((o) => o._chosen);
    }
  }
  // Where in its words the keyboard is: behind them once they are set. A box for numbers has no such thing.
  get selectionStart() { return this.getAttribute('type') === 'number' ? null : (this._at || [0, 0])[0]; }
  get selectionEnd() { return this.getAttribute('type') === 'number' ? null : (this._at || [0, 0])[1]; }
  setSelectionRange(from, to) {
    if (this.selectionStart === null) throw new Error('InvalidStateError: a box for numbers has no selection');
    this._at = [from, to];
  }
  // (neither page ever puts markup on itself: said if one does)
  set innerHTML(v) { if (v !== '') throw new Error(`markup put on the page: ${String(v).slice(0, 200)}`); this.textContent = ''; }
}

const page = new Element('html');
const doc = new Target();
Object.assign(doc, {
  documentElement: page, body: new Element('body'), activeElement: null, visibilityState: 'visible', brought: [], how: null, lies: null,
  createElement: (tag) => new Element(tag), createTextNode: (words) => new Text(String(words)),
  getElementById: (id) => page.querySelector(`#${id}`),
  querySelector: (s) => page.querySelector(s), querySelectorAll: (s) => page.querySelectorAll(s),
});
page.append(doc.body);

module.exports = { Ev, Target, Node, Text, Element, doc };
