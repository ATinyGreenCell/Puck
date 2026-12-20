/* The sound code every engine shares. Nothing here knows which model made the samples.

   tone() and speechLevel() are Puck's own (server/src/puck_server/speech.py), sum for sum, and resample() does
   what its resample() does, so a voice sounds here as it will on Puck. server/tests/test_voice_tuner.py runs
   both on the same samples and compares them. Change one side and that test tells you about the other. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else (root.VoiceTuner = root.VoiceTuner || {}).dsp = api;
})(typeof self !== "undefined" ? self : globalThis, function () {
  "use strict";

  /* In place. re, im: Float64Array of the same power-of-two length. */
  function fft(re, im, inverse) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        let t = re[i]; re[i] = re[j]; re[j] = t;
        t = im[i]; im[i] = im[j]; im[j] = t;
      }
    }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size >> 1, step = (inverse ? 2 : -2) * Math.PI / size;
      const wr = Math.cos(step), wi = Math.sin(step);
      for (let i = 0; i < n; i += size) {
        let cr = 1, ci = 0;
        for (let k = 0; k < half; k++) {
          const a = i + k, b = a + half;
          const xr = re[b] * cr - im[b] * ci, xi = re[b] * ci + im[b] * cr;
          re[b] = re[a] - xr; im[b] = im[a] - xi;
          re[a] += xr; im[a] += xi;
          const t = cr * wr - ci * wi;
          ci = cr * wi + ci * wr;
          cr = t;
        }
      }
    }
    if (inverse) for (let i = 0; i < n; i++) { re[i] /= n; im[i] /= n; }
  }

  /* How much a tone lets through at one frequency (1: untouched). highpass: Hz, 0 for none (2nd order).
     eq: [{f: Hz, g: dB, w: octaves wide at half its gain}]. Also what the page draws its curve from. */
  function toneGain(hz, highpass, eq) {
    let gain = 1;
    if (highpass) gain /= Math.sqrt(1 + Math.pow(highpass / Math.max(hz, 1e-3), 4));
    const octave = Math.log2(Math.max(hz, 1));
    for (const band of eq || []) {
      const away = (octave - Math.log2(band.f)) / ((band.w === undefined ? 1 : band.w) / 2.355);
      gain *= Math.pow(10, band.g * Math.exp(-0.5 * away * away) / 20);
    }
    return gain;
  }

  /* A voice's tone: one zero-phase gain curve over the whole clip's spectrum. */
  function tone(samples, rate, highpass, eq) {
    const n = samples.length;
    eq = (eq || []).filter((band) => band.g);
    if ((!highpass && !eq.length) || !n) return samples;
    let nfft = 1;
    while (nfft < n + Math.floor(rate / 10)) nfft *= 2;   // padded: no wrap-around between the ends
    const re = new Float64Array(nfft), im = new Float64Array(nfft);
    re.set(samples);
    fft(re, im, false);
    for (let k = 0; k <= nfft / 2; k++) {
      const gain = toneGain(k * rate / nfft, highpass, eq);
      re[k] *= gain; im[k] *= gain;
      if (k && k < nfft / 2) { re[nfft - k] *= gain; im[nfft - k] *= gain; }
    }
    fft(re, im, true);
    return Float32Array.from(re.subarray(0, n));
  }

  function besselI0(x) {
    let sum = 1, term = 1;
    for (let k = 1; k < 60; k++) {
      term *= (x / (2 * k)) * (x / (2 * k));
      sum += term;
      if (term < 1e-12 * sum) break;
    }
    return sum;
  }

  const ZEROS = 32, STEPS = 512, BETA = 8;   // the resampler's kernel: a sinc of 32 zero crossings a side, Kaiser-windowed
  let kernel = null;
  function kernelTable() {
    if (kernel) return kernel;
    kernel = new Float64Array(ZEROS * STEPS + 2);
    const norm = besselI0(BETA);
    for (let k = 0; k < ZEROS * STEPS; k++) {
      const u = k / STEPS, x = u / ZEROS;
      const sinc = u ? Math.sin(Math.PI * u) / (Math.PI * u) : 1;
      kernel[k] = sinc * besselI0(BETA * Math.sqrt(1 - x * x)) / norm;
    }
    return kernel;
  }

  /* The clip played `ratio` times as fast: out[j] = in(j * ratio). Above 1 it is higher and shorter, everything in
     it moves up together (pitch and formants), and what would pass half the sample rate is filtered out first.
     (Puck does this on the clip's whole spectrum, padded to a power of two, where the ratio can only be one whole
     number of samples over another. The step here is that same ratio, so the two put every sample at the same
     moment: they differ from the ratio asked for by a few parts in a million.) */
  function resample(samples, ratio) {
    const n = samples.length;
    if (ratio === 1 || !n) return samples;
    let padded = 1;
    while (padded < n + 2400) padded *= 2;
    const step = padded / Math.max(2, Math.round(padded / ratio));
    const count = Math.max(1, Math.round(n / ratio));
    const cutoff = Math.min(1, 1 / ratio), reach = ZEROS / cutoff, table = kernelTable();
    const out = new Float32Array(count);
    for (let j = 0; j < count; j++) {
      const at = j * step;
      const from = Math.max(0, Math.ceil(at - reach)), to = Math.min(n - 1, Math.floor(at + reach));
      let sum = 0;
      for (let i = from; i <= to; i++) {
        const u = Math.abs(at - i) * cutoff * STEPS, k = Math.floor(u);
        sum += samples[i] * (table[k] + (table[k + 1] - table[k]) * (u - k));
      }
      out[j] = sum * cutoff;
    }
    return out;
  }

  /* Leading and trailing silence off, as the library Puck speaks through does it (librosa's trim: frames of 2048
     every 512, kept from the first to the last one within 60 dB of the loudest). */
  function trim(samples, topDb) {
    const frame = 2048, hop = 512, n = samples.length, pad = frame / 2;
    if (topDb === undefined) topDb = 60;
    const frames = n + 2 * pad >= frame ? 1 + Math.floor((n + 2 * pad - frame) / hop) : 0;
    const square = new Float64Array(n + 1);
    for (let i = 0; i < n; i++) square[i + 1] = square[i] + samples[i] * samples[i];
    const db = new Float64Array(frames);
    let loudest = -Infinity;
    for (let f = 0; f < frames; f++) {
      const from = Math.max(0, f * hop - pad), to = Math.min(n, f * hop - pad + frame);
      const rms = Math.sqrt(Math.max(0, square[to] - square[from]) / frame);
      db[f] = 20 * Math.log10(Math.max(1e-5, rms));
      if (db[f] > loudest) loudest = db[f];
    }
    let first = -1, last = -1;
    for (let f = 0; f < frames; f++) if (db[f] - loudest > -topDb) { if (first < 0) first = f; last = f; }
    if (first < 0) return { samples: samples.subarray(0, 0), start: 0, end: 0 };
    const start = first * hop, end = Math.min(n, (last + 1) * hop);
    return { samples: samples.subarray(start, end), start, end };
  }

  /* Loudness of the speech in a clip, in dB: the RMS of its voiced 20 ms frames (silence and breath left out).
     What Puck matches two voices on. null for a clip with nothing in it. */
  function speechLevel(samples, frame) {
    frame = frame || 480;
    const count = Math.floor(samples.length / frame);
    if (!count) return null;
    const rms = new Float64Array(count);
    let loudest = 0;
    for (let f = 0; f < count; f++) {
      let sum = 0;
      for (let i = f * frame; i < (f + 1) * frame; i++) sum += samples[i] * samples[i];
      rms[f] = Math.sqrt(sum / frame);
      if (rms[f] > loudest) loudest = rms[f];
    }
    const floor = Math.max(1e-4, 0.1 * loudest);
    let total = 0, voiced = 0;
    for (let f = 0; f < count; f++) if (rms[f] > floor) { total += rms[f]; voiced++; }
    return voiced ? 20 * Math.log10(total / voiced) : null;
  }

  /* The clip brought to a speech level, by at most `most` dB either way, and never clipping. Puck brings every
     voice to its default voice's level in the same way, so changing voice never makes it louder or quieter. */
  function match(samples, targetDb, most) {
    const level = speechLevel(samples);
    if (most === undefined) most = 12;
    const gainDb = level === null ? 0 : Math.max(-most, Math.min(most, targetDb - level));
    let gain = Math.pow(10, gainDb / 20), peak = 0;
    for (let i = 0; i < samples.length; i++) peak = Math.max(peak, Math.abs(samples[i]));
    if (peak * gain > 0.98) gain = 0.98 / peak;
    const out = new Float32Array(samples.length);
    for (let i = 0; i < samples.length; i++) out[i] = samples[i] * gain;
    return { samples: out, gainDb: 20 * Math.log10(gain), level };
  }

  function percentile(sorted, p) {
    if (!sorted.length) return NaN;
    const at = (sorted.length - 1) * p / 100, low = Math.floor(at);
    return sorted[low] + (sorted[Math.min(sorted.length - 1, low + 1)] - sorted[low]) * (at - low);
  }

  function pitchSummary(hz, frames) {
    if (hz.length < 5) return null;
    const sorted = Float64Array.from(hz).sort();
    const median = percentile(sorted, 50), low = percentile(sorted, 10), high = percentile(sorted, 90);
    return { median, low, high, spread: 12 * Math.log2(high / low), voiced: hz.length / Math.max(1, frames) };
  }

  /* What a model's own pitch curve says (one value a frame, in Hz, at or under voicedHz where there is no
     voice): the middle pitch, the 10th and 90th percentiles, and the distance between those two in semitones.
     A few frames at a word's edge sit just over the model's line for voiced, far below the voice: those more than
     2.5 times off the middle are left out, so the same voice moved down an octave reads exactly an octave lower. */
  function curvePitch(curve, voicedHz, scale) {
    const hz = [];
    for (let i = 0; i < curve.length; i++) if (curve[i] > (voicedHz === undefined ? 10 : voicedHz)) hz.push(curve[i] * (scale || 1));
    if (!hz.length) return null;
    const middle = percentile(Float64Array.from(hz).sort(), 50);
    return pitchSummary(hz.filter((v) => v > middle / 2.5 && v < middle * 2.5), curve.length);
  }

  /* The same from the sound itself, for a model that gives no curve: autocorrelation of 40 ms frames every 10 ms,
     twice. The second time only within reach of the first middle pitch, which is what keeps octave slips out. */
  function pitch(samples, rate) {
    const size = Math.round(0.04 * rate), hop = Math.round(0.01 * rate);
    let nfft = 1;
    while (nfft < 2 * size) nfft *= 2;
    const window = new Float64Array(size);
    for (let i = 0; i < size; i++) window[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (size - 1));
    const lagged = (source) => {
      const re = new Float64Array(nfft), im = new Float64Array(nfft);
      re.set(source);
      fft(re, im, false);
      for (let i = 0; i < nfft; i++) { re[i] = re[i] * re[i] + im[i] * im[i]; im[i] = 0; }
      fft(re, im, true);
      return re;
    };
    const windowLags = lagged(window);
    let peak = 0;
    for (let i = 0; i < samples.length; i++) peak = Math.max(peak, Math.abs(samples[i]));
    const frames = [];
    for (let start = 0; start + size <= samples.length; start += hop) {
      let mean = 0, power = 0;
      for (let i = 0; i < size; i++) { mean += samples[start + i]; power += samples[start + i] * samples[start + i]; }
      mean /= size;
      if (Math.sqrt(power / size) < 0.02 * peak) { frames.push(null); continue; }
      const piece = new Float64Array(size);
      for (let i = 0; i < size; i++) piece[i] = (samples[start + i] - mean) * window[i];
      const lags = lagged(piece);
      if (lags[0] <= 0) { frames.push(null); continue; }
      const clear = new Float64Array(size);
      for (let i = 0; i < size; i++) clear[i] = lags[i] / Math.max(windowLags[i], 1e-9) / (lags[0] / windowLags[0]);
      frames.push(clear);
    }
    const find = (lowHz, highHz) => {
      const from = Math.max(2, Math.floor(rate / highHz)), to = Math.min(size - 2, Math.ceil(rate / lowHz));
      const found = [];
      for (const clear of frames) {
        if (!clear) continue;
        let best = from;
        for (let k = from; k <= to; k++) if (clear[k] > clear[best]) best = k;
        if (clear[best] < 0.5) continue;
        for (let k = from + 1; k < best; k++) {   // the shortest lag that is nearly as good: not an octave down
          if (clear[k] > 0.9 * clear[best] && clear[k] >= clear[k - 1] && clear[k] >= clear[k + 1]) { best = k; break; }
        }
        const a = clear[best - 1], b = clear[best], c = clear[best + 1], bend = a - 2 * b + c;
        found.push(rate / (best + (bend ? 0.5 * (a - c) / bend : 0)));
      }
      return found;
    };
    const first = pitchSummary(find(55, 480), frames.length);
    if (!first) return null;
    return pitchSummary(find(first.median / 1.7, first.median * 1.7), frames.length);
  }

  /* Brightness: the energy above `split` Hz against the energy below it, in dB. */
  function tilt(samples, rate, split) {
    if (samples.length < 1024) return null;
    let nfft = 1;
    while (nfft < samples.length) nfft *= 2;
    const re = new Float64Array(nfft), im = new Float64Array(nfft);
    re.set(samples);
    fft(re, im, false);
    let low = 0, high = 0;
    for (let k = 1; k < nfft / 2; k++) {
      const hz = k * rate / nfft, power = re[k] * re[k] + im[k] * im[k];
      if (hz > 80 && hz <= (split || 2000)) low += power;
      else if (hz > (split || 2000) && hz < 10000) high += power;
    }
    return low > 0 && high > 0 ? 10 * Math.log10(high / low) : null;
  }

  /* A WAV file (16-bit, one channel) of the samples. */
  function wav(samples, rate) {
    const bytes = new Uint8Array(44 + 2 * samples.length), view = new DataView(bytes.buffer);
    const text = (at, s) => { for (let i = 0; i < s.length; i++) bytes[at + i] = s.charCodeAt(i); };
    text(0, "RIFF"); view.setUint32(4, 36 + 2 * samples.length, true); text(8, "WAVEfmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, 2 * rate, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, 2 * samples.length, true);
    for (let i = 0; i < samples.length; i++) {
      view.setInt16(44 + 2 * i, Math.trunc(Math.max(-1, Math.min(1, samples[i])) * 32767), true);
    }
    return bytes;
  }

  return { fft, toneGain, tone, resample, trim, speechLevel, match, curvePitch, pitch, tilt, wav };
});
