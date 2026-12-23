/* What the tuner is drawn with: Puck's cloud of dots, and controls made of the same dots (a dial is a ring of
   them, a slider a row, the tone a curve of them). Nothing here knows about voices or models: each control is
   given numbers and says when they change. Colours are Puck's own (the watch's Looks). */
(function (root) {
  "use strict";

  const TEAL = [0x5e, 0xf2, 0xd6], CYAN = [0x4d, 0xd9, 0xff], VIOLET = [0x9a, 0x5c, 0xff], PINK = [0xff, 0x6b, 0xd0],
        MINT = [0x6b, 0xff, 0xb8], AMBER = [0xff, 0xb5, 0x47], RED = [0xff, 0x4d, 0x5e], GREY = [0x8a, 0x8f, 0x98],
        WHITE = [0xff, 0xff, 0xff], UNLIT = [0x1e, 0x4a, 0x43];
  const rgb = (c, a) => "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + (a === undefined ? 1 : a) + ")";
  const mix = (a, b, t) => [0, 1, 2].map((k) => Math.round(a[k] + (b[k] - a[k]) * t));
  const clamp = (x, low, high) => Math.min(high, Math.max(low, x));
  const still = () => root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* A canvas that is as sharp as the screen and knows its size in CSS pixels. */
  function surface(canvas) {
    const ctx = canvas.getContext("2d");
    const fit = () => {
      const box = canvas.getBoundingClientRect(), scale = root.devicePixelRatio || 1;
      const w = Math.max(1, Math.round(box.width)), h = Math.max(1, Math.round(box.height));
      if (canvas.width !== Math.round(w * scale) || canvas.height !== Math.round(h * scale)) {
        canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
      }
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      return { w, h };
    };
    return { ctx, fit };
  }

  /* One glowing dot: a soft halo and a bright middle. */
  function dot(ctx, x, y, r, colour, glow) {
    if (glow > 0) {
      ctx.fillStyle = rgb(colour, 0.16 * glow);
      ctx.beginPath(); ctx.arc(x, y, r * 2.6, 0, 6.2832); ctx.fill();
    }
    ctx.fillStyle = rgb(colour);
    ctx.beginPath(); ctx.arc(x, y, r, 0, 6.2832); ctx.fill();
  }

  // ---- Puck ---------------------------------------------------------------------------------------------------

  const MOODS = {
    idle: [TEAL, WHITE], loading: [CYAN, WHITE], thinking: [VIOLET, PINK], speaking: [MINT, WHITE], error: [GREY, RED],
  };

  /* The cloud: a ball of dots that breathes and turns, blinks, swirls while it thinks and moves with the voice
     while it speaks. cloud.mood = "idle" | "loading" | "thinking" | "speaking" | "error"; cloud.level: how loud
     the sound is right now (0 to 1); cloud.kick(): a push, for a tap that must be seen at once. */
  class Cloud {
    constructor(canvas, count) {
      this.s = surface(canvas);
      this.n = count || 520;
      this.mood = "idle"; this.level = 0; this.loud = 0; this.push = 0; this.t = 0; this.yaw = 0;
      this.colour = TEAL.slice(); this.accent = WHITE.slice();
      const n = this.n;
      this.home = new Float32Array(n * 3); this.at = new Float32Array(n * 3); this.speed = new Float32Array(n * 3);
      this.dice = new Float32Array(n);
      for (let i = 0; i < n; i++) {           // evenly over a ball's surface, some a little inside it
        const y = 1 - 2 * (i + 0.5) / n, r = Math.sqrt(1 - y * y), a = i * 2.39996;
        const depth = 0.82 + 0.18 * ((i * 0.618034) % 1);
        this.home.set([r * Math.cos(a) * depth, y * depth, r * Math.sin(a) * depth], i * 3);
        this.at.set([(Math.sin(i * 12.9898) * 43758.5453) % 1, (Math.sin(i * 78.233) * 12543.123) % 1, 0], i * 3);
        this.dice[i] = (i * 0.754877) % 1;
      }
      this.last = 0;
      const frame = (now) => { this.step(Math.min(0.05, (now - this.last) / 1000 || 0.016)); this.last = now; this.draw(); root.requestAnimationFrame(frame); };
      root.requestAnimationFrame(frame);
    }

    kick(strength) { this.push = Math.min(1.5, this.push + (strength || 1)); }

    step(dt) {
      const quiet = still();
      this.t += dt;
      this.loud += (this.level - this.loud) * Math.min(1, dt * 14);
      this.push *= Math.exp(-dt * 5);
      const [colour, accent] = MOODS[this.mood] || MOODS.idle;
      for (let k = 0; k < 3; k++) {
        this.colour[k] += (colour[k] - this.colour[k]) * Math.min(1, dt * 6);
        this.accent[k] += (accent[k] - this.accent[k]) * Math.min(1, dt * 6);
      }
      const t = this.t, thinking = this.mood === "thinking" || this.mood === "loading";
      this.yaw = quiet ? 0.4 : this.yaw + dt * (thinking ? 1.5 : 0.25);      // it turns faster while it thinks, from where it is
      const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw);
      const breath = 1 + (quiet ? 0 : 0.025 * Math.sin(t * 1.9)) + 0.16 * this.push;
      for (let i = 0; i < this.n; i++) {
        const j = i * 3;
        let x = this.home[j], y = this.home[j + 1], z = this.home[j + 2];
        let size = breath;
        if (this.mood === "speaking") size *= 1 + this.loud * (0.22 + 0.5 * this.dice[i]) * (0.6 + 0.4 * Math.sin(y * 7 - t * 9));
        if (thinking && !quiet) { const twist = 0.5 * Math.sin(t * 2.2 + y * 3); const c = Math.cos(twist), s = Math.sin(twist); [x, z] = [x * c - z * s, x * s + z * c]; }
        const tx = (x * cy - z * sy) * size, ty = y * size, tz = (x * sy + z * cy) * size;
        for (let k = 0; k < 3; k++) {     // each dot on its own spring to its place
          const want = k === 0 ? tx : k === 1 ? ty : tz;
          this.speed[j + k] += ((want - this.at[j + k]) * 60 - this.speed[j + k] * 11) * dt;
          this.at[j + k] += this.speed[j + k] * dt;
        }
      }
    }

    draw() {
      const { ctx, fit } = this.s, { w, h } = fit();
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      const scale = Math.min(w, h) * 0.36, cx = w / 2, cy = h / 2;
      const colour = this.colour.map(Math.round), accent = this.accent.map(Math.round);
      for (let i = 0; i < this.n; i++) {
        const j = i * 3, z = this.at[j + 2], near = 0.55 + 0.45 * (z + 1) / 2;
        const tint = this.dice[i] > 0.86 ? mix(colour, accent, 0.6) : colour;
        dot(ctx, cx + this.at[j] * scale, cy - this.at[j + 1] * scale, (0.7 + 1.1 * near) * scale / 110, tint.map((c) => Math.round(c * near)), near);
      }
      // The eyes: two small rounds of white dots on the front, shut for a moment every few seconds.
      const blink = (this.t / 4.3) % 1 > 0.965 ? 0.12 : 1, lift = this.mood === "speaking" ? this.loud * 0.04 : 0;
      for (const side of [-1, 1]) {
        for (let k = 0; k < 9; k++) {
          const a = k * 0.698, r = k ? 0.075 : 0;
          dot(ctx, cx + (side * 0.3 + r * Math.cos(a)) * scale, cy - (0.16 + lift + r * 1.35 * blink * Math.sin(a)) * scale, scale / 46, this.mood === "error" ? RED : WHITE, 1.2);
        }
      }
      ctx.globalCompositeOperation = "source-over";
    }
  }

  // ---- controls -----------------------------------------------------------------------------------------------

  /* Which way the wheel was turned: below 0 up, above it down, 0 neither. (With Shift a browser gives the turn as one to
     the side, and it always counted as down.) */
  const turned = (e) => e.deltaY || (e.shiftKey ? e.deltaX : 0);

  /* What a dial and a slider share: a value between two ends, steps, a neutral place to go back to, and the same
     ways of moving it (drag, wheel, arrow keys, Home or a double click for neutral). o: {label, min, max, step,
     value, neutral, unit, format(value) -> text, hint, onInput(value), onChange(value)}. onInput: while it moves;
     onChange: when it has been let go. */
  class Control {
    constructor(host, o, kind) {
      this.o = o; this.value = o.value; this.held = false; this.glow = 0;
      this.el = document.createElement("div");
      this.el.className = "control " + kind;
      this.el.tabIndex = 0;
      this.el.setAttribute("role", "slider");
      this.el.setAttribute("aria-label", o.label);
      this.el.setAttribute("aria-valuemin", o.min); this.el.setAttribute("aria-valuemax", o.max);
      if (o.hint) this.el.title = o.hint;
      this.canvas = document.createElement("canvas");
      this.readout = document.createElement("div"); this.readout.className = "control-value";
      this.name = document.createElement("div"); this.name.className = "control-label"; this.name.textContent = o.label;
      this.el.append(this.canvas, this.readout, this.name);
      host.append(this.el);
      this.s = surface(this.canvas);
      this.listen();
      this.show();
      if (root.ResizeObserver) new root.ResizeObserver(() => this.draw()).observe(this.canvas);
    }

    share() { return (this.value - this.o.min) / (this.o.max - this.o.min); }

    set(value, quiet) {
      const o = this.o;
      value = clamp(Math.round(value / o.step) * o.step, o.min, o.max);
      value = Number(value.toFixed(6));
      const changed = value !== this.value;
      this.value = value;
      this.show();
      if (changed && !quiet && o.onInput) o.onInput(value);
      return changed;
    }

    show() {
      const o = this.o, text = o.format ? o.format(this.value) : String(this.value);
      this.readout.innerHTML = "";
      this.readout.append(text);
      if (o.unit) { const unit = document.createElement("span"); unit.className = "unit"; unit.textContent = o.unit; this.readout.append(unit); }
      this.el.setAttribute("aria-valuenow", this.value);
      this.el.setAttribute("aria-valuetext", text + (o.unit ? " " + o.unit : ""));
      this.draw();
    }

    done() { if (this.o.onChange) this.o.onChange(this.value); }

    listen() {
      const el = this.el, o = this.o;
      let from = null, moved = false, wheelDone = null;
      el.addEventListener("pointerdown", (e) => {
        if (e.button) return;
        el.setPointerCapture(e.pointerId);
        from = { x: e.clientX, y: e.clientY, value: this.value };
        moved = false; this.held = true; el.classList.add("held"); this.pulse();
        const jump = this.pick && this.pick(e);        // a slider goes where it is touched
        if (jump !== undefined && jump !== null) { from.value = jump; moved = this.set(jump) || moved; }
        e.preventDefault(); el.focus({ preventScroll: true });
      });
      el.addEventListener("pointermove", (e) => {
        if (!from) return;
        const reach = (o.max - o.min) / (e.shiftKey ? 1200 : 180);     // Shift: finely
        const by = this.along ? this.along(e, from) : (e.clientX - from.x) - (e.clientY - from.y);
        moved = this.set(from.value + by * reach) || moved;
      });
      const up = () => {
        if (!from) return;
        from = null; this.held = false; el.classList.remove("held"); this.draw();
        if (moved) this.done();
      };
      el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
      el.addEventListener("dblclick", () => { if (this.set(o.neutral)) this.done(); this.pulse(); });
      el.addEventListener("wheel", (e) => {
        e.preventDefault();
        if (!turned(e)) return;
        if (this.set(this.value + (turned(e) < 0 ? 1 : -1) * o.step * (e.shiftKey ? 1 : (o.wheel || 1)))) {
          this.pulse(); clearTimeout(wheelDone); wheelDone = setTimeout(() => this.done(), 350);
        }
      }, { passive: false });
      el.addEventListener("keydown", (e) => {
        const big = (o.max - o.min) / 10;
        const by = { ArrowUp: o.step, ArrowRight: o.step, ArrowDown: -o.step, ArrowLeft: -o.step, PageUp: big, PageDown: -big }[e.key];
        if (by !== undefined) { e.preventDefault(); if (this.set(this.value + by)) { this.pulse(); this.done(); } }
        else if (e.key === "Home" || e.key === "0") { e.preventDefault(); if (this.set(o.neutral)) this.done(); this.pulse(); }
      });
      el.addEventListener("focus", () => this.draw()); el.addEventListener("blur", () => this.draw());
    }

    /* Something happened to it: glow at once, then settle. */
    pulse() {
      this.glow = 1;
      if (this.fading) return;
      const fade = () => {
        this.glow = this.held ? 1 : this.glow - 0.06;
        this.draw();
        this.fading = this.glow > 0 || this.held ? root.requestAnimationFrame(fade) : 0;
      };
      this.fading = root.requestAnimationFrame(fade);
    }

    /* Which of `count` dots are lit: from the neutral place to where it is (so a dial at rest shows one dot). */
    lit(k, count) {
      const o = this.o, here = this.share() * (count - 1), rest = (o.neutral - o.min) / (o.max - o.min) * (count - 1);
      return k >= Math.min(here, rest) - 0.5 && k <= Math.max(here, rest) + 0.5;
    }
  }

  /* A ring of dots, lit from the neutral place round to the value. */
  class Dial extends Control {
    constructor(host, o) { super(host, o, "dial"); }
    draw() {
      const { ctx, fit } = this.s, { w, h } = fit(), count = 31, r = Math.min(w, h) / 2 - 7, cx = w / 2, cy = h / 2;
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      const glow = Math.max(this.glow, document.activeElement === this.el ? 0.45 : 0), here = Math.round(this.share() * (count - 1));
      for (let k = 0; k < count; k++) {
        const a = (0.75 + 1.5 * k / (count - 1)) * Math.PI, on = this.lit(k, count), thumb = k === here;
        dot(ctx, cx + r * Math.cos(a), cy + r * Math.sin(a), thumb ? 3.4 + glow : on ? 2.4 : 1.7,
            thumb ? mix(TEAL, WHITE, 0.55) : on ? TEAL : UNLIT, thumb ? 1.4 + glow : on ? 0.7 + glow : 0);
      }
      ctx.globalCompositeOperation = "source-over";
    }
  }

  /* A row of dots: it goes where it is touched, then follows the finger. */
  class Slider extends Control {
    constructor(host, o) { super(host, o, "slider"); }
    place(e) {
      const box = this.canvas.getBoundingClientRect();
      return this.o.min + clamp((e.clientX - box.left - 8) / Math.max(1, box.width - 16), 0, 1) * (this.o.max - this.o.min);
    }
    pick(e) { return e.target === this.canvas ? this.place(e) : null; }
    along(e, from) {
      const box = this.canvas.getBoundingClientRect();
      return (e.clientX - from.x) * 180 / Math.max(1, box.width - 16) * (e.shiftKey ? 1200 / 180 * 0.15 : 1);
    }
    draw() {
      const { ctx, fit } = this.s, { w, h } = fit(), count = Math.max(8, Math.round((w - 16) / 9)), cy = h / 2;
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      const glow = Math.max(this.glow, document.activeElement === this.el ? 0.45 : 0), here = Math.round(this.share() * (count - 1));
      for (let k = 0; k < count; k++) {
        const on = this.lit(k, count), thumb = k === here;
        dot(ctx, 8 + (w - 16) * k / (count - 1), cy, thumb ? 3.4 + glow : on ? 2.4 : 1.7,
            thumb ? mix(TEAL, WHITE, 0.55) : on ? TEAL : UNLIT, thumb ? 1.4 + glow : on ? 0.7 + glow : 0);
      }
      ctx.globalCompositeOperation = "source-over";
    }
  }

  // ---- the tone -----------------------------------------------------------------------------------------------

  const LOW = 40, HIGH = 11000, MOST_DB = 13;

  /* The tone as a curve of dots over frequency, with a handle for each band (drag: where and how much; wheel:
     how wide; double click: gone) and a double click on empty space for a new one. o: {gain(hz) -> factor, bands()
     -> [{f, g, w}], most, onInput(), onChange()}; it changes the bands it is given, in place. */
  class Tone {
    constructor(canvas, o) {
      this.canvas = canvas; this.o = o; this.s = surface(canvas); this.chosen = -1; this.glow = 0;
      let drag = null, moved = false, wheelDone = null;
      const at = (e) => { const box = canvas.getBoundingClientRect(); return [e.clientX - box.left, e.clientY - box.top, box.width, box.height]; };
      const near = (x, y, w, h) => {
        let best = -1, reach = 18;
        this.o.bands().forEach((band, k) => { const d = Math.hypot(this.x(band.f, w) - x, this.y(band.g, h) - y); if (d < reach) { reach = d; best = k; } });
        return best;
      };
      canvas.addEventListener("pointerdown", (e) => {
        if (e.button) return;
        const [x, y, w, h] = at(e), k = near(x, y, w, h);
        this.chosen = k; this.glow = 1; this.draw();
        if (k < 0) { if (this.o.onChoose) this.o.onChoose(-1); return; }
        canvas.setPointerCapture(e.pointerId); drag = k; moved = false; e.preventDefault();
        if (this.o.onChoose) this.o.onChoose(k);
      });
      canvas.addEventListener("pointermove", (e) => {
        if (drag === null) return;
        const [x, y, w, h] = at(e), band = this.o.bands()[drag];
        band.f = Math.round(clamp(this.hz(x, w), 20, 11000));
        band.g = Math.round(clamp(this.db(y, h), -12, 12) * 2) / 2;
        moved = true; this.draw(); this.o.onInput();
      });
      const up = () => { if (drag === null) return; drag = null; this.glow = 0.4; this.draw(); if (moved) this.o.onChange(); };
      canvas.addEventListener("pointerup", up); canvas.addEventListener("pointercancel", up);
      canvas.addEventListener("dblclick", (e) => {
        const [x, y, w, h] = at(e), k = near(x, y, w, h), bands = this.o.bands();
        if (k >= 0) { bands.splice(k, 1); this.chosen = -1; }
        else if (bands.length < this.o.most) {
          bands.push({ f: Math.round(clamp(this.hz(x, w), 20, 11000)), g: Math.round(clamp(this.db(y, h), -12, 12) * 2) / 2, w: 1 });
          this.chosen = bands.length - 1;
        } else return;
        if (this.o.onChoose) this.o.onChoose(this.chosen);
        this.draw(); this.o.onInput(); this.o.onChange();
      });
      canvas.addEventListener("wheel", (e) => {
        const [x, y, w, h] = at(e), k = near(x, y, w, h);
        if (k < 0) return;
        e.preventDefault();
        if (!turned(e)) return;
        const band = this.o.bands()[k];
        if (this.o.onChoose) this.o.onChoose(k);     // (or "Remove it" takes out the one chosen before)
        band.w = Math.round(clamp(band.w * (turned(e) < 0 ? 1.15 : 1 / 1.15), 0.1, 4) * 100) / 100;
        this.chosen = k; this.draw(); this.o.onInput();
        clearTimeout(wheelDone); wheelDone = setTimeout(() => this.o.onChange(), 350);
      }, { passive: false });
      if (root.ResizeObserver) new root.ResizeObserver(() => this.draw()).observe(canvas);
      this.draw();
    }
    x(hz, w) { return 14 + (w - 28) * Math.log(hz / LOW) / Math.log(HIGH / LOW); }
    hz(x, w) { return LOW * Math.pow(HIGH / LOW, clamp((x - 14) / (w - 28), 0, 1)); }
    y(db, h) { return h / 2 - db / MOST_DB * (h / 2 - 12); }
    db(y, h) { return (h / 2 - y) / (h / 2 - 12) * MOST_DB; }
    draw() {
      const { ctx, fit } = this.s, { w, h } = fit();
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = rgb(GREY, 0.75); ctx.font = "10px ui-monospace, monospace"; ctx.textAlign = "center";
      for (const [hz, text] of [[100, "100"], [1000, "1 k"], [10000, "10 k"]]) {
        for (let y = 14; y < h - 14; y += 12) dot(ctx, this.x(hz, w), y, 0.8, UNLIT, 0);
        ctx.fillText(text, this.x(hz, w), h - 2);
      }
      ctx.textAlign = "left";
      for (const db of [-12, -6, 6, 12]) ctx.fillText((db > 0 ? "+" : "") + db, 0, this.y(db, h) + 3);
      ctx.globalCompositeOperation = "lighter";
      const count = Math.round((w - 28) / 6);
      for (let k = 0; k <= count; k++) {
        const hz = LOW * Math.pow(HIGH / LOW, k / count), db = 20 * Math.log10(Math.max(1e-4, this.o.gain(hz)));
        dot(ctx, this.x(hz, w), this.y(0, h), 1, UNLIT, 0);
        dot(ctx, this.x(hz, w), this.y(clamp(db, -MOST_DB, MOST_DB), h), 2, Math.abs(db) < 0.05 ? mix(UNLIT, TEAL, 0.55) : TEAL, Math.abs(db) < 0.05 ? 0 : 0.8);
      }
      this.o.bands().forEach((band, k) => {
        const chosen = k === this.chosen;
        dot(ctx, this.x(band.f, w), this.y(band.g, h), chosen ? 6 : 4.5, AMBER, chosen ? 1.6 + this.glow : 1);
        if (chosen) {   // how wide it is: a fainter dot at each side where it has dropped to half
          for (const side of [-1, 1]) dot(ctx, this.x(clamp(band.f * Math.pow(2, side * band.w / 2), LOW, HIGH), w), this.y(band.g / 2, h), 2.2, AMBER, 0.5);
        }
      });
      ctx.globalCompositeOperation = "source-over";
    }
  }

  /* The melody of the last thing said: a dot for each moment of voice, higher for a higher note, and one bright
     dot that runs along it while it plays. melody.show({hz: Float32Array (0: no voice), seconds}); melody.at =
     where the playing is, 0 to 1, or -1. */
  class Melody {
    constructor(canvas) {
      this.canvas = canvas; this.s = surface(canvas); this.clip = null; this.at = -1;
      if (root.ResizeObserver) new root.ResizeObserver(() => this.draw()).observe(canvas);
      this.draw();
    }
    show(clip) { this.clip = clip; this.draw(); }
    draw() {
      const { ctx, fit } = this.s, { w, h } = fit();
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "lighter";
      const clip = this.clip;
      if (!clip || !clip.hz.length) {
        for (let x = 10; x < w - 6; x += 9) dot(ctx, x, h / 2, 1.3, UNLIT, 0);
      } else {
        const voiced = Array.from(clip.hz).filter((v) => v > 0).sort((a, b) => a - b);
        const middle = voiced.length ? voiced[voiced.length >> 1] : 100;
        const note = (hz) => 12 * Math.log2(hz / middle), reach = 9;      // semitones above and below the middle
        const step = Math.max(1, Math.ceil(clip.hz.length / ((w - 20) / 4)));
        for (let k = 0; k < clip.hz.length; k += step) {
          const hz = clip.hz[k], x = 10 + (w - 20) * k / clip.hz.length;
          if (hz > 0) dot(ctx, x, h / 2 - clamp(note(hz) / reach, -1, 1) * (h / 2 - 8), 2, TEAL, 0.7);
          else dot(ctx, x, h - 5, 0.8, UNLIT, 0);
        }
        if (this.at >= 0) {
          const k = Math.min(clip.hz.length - 1, Math.floor(this.at * clip.hz.length)), hz = clip.hz[k], x = 10 + (w - 20) * this.at;
          dot(ctx, x, hz > 0 ? h / 2 - clamp(note(hz) / reach, -1, 1) * (h / 2 - 8) : h - 5, 4, MINT, 2);
        }
      }
      ctx.globalCompositeOperation = "source-over";
    }
  }

  (root.VoiceTuner = root.VoiceTuner || {}).widgets = { Cloud, Dial, Slider, Tone, Melody, colours: { TEAL, MINT, AMBER, UNLIT, RED } };
})(typeof self !== "undefined" ? self : globalThis);
