// Plucked strings, a frame drum, air and a small room: no samples, no licence.
// Ported from reference/sound.mjs with seconds in place of frames and a seeded
// generator per bed, so the same manifest always gives the same samples.

/** @typedef {Float32Array[]} Stereo */

/** @param {number} rate */
export const makeSynth = (rate) => {
  let seed = 7;
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return (seed / 2 ** 32) * 2 - 1;
  };
  const hz = (/** @type {number} */ midi) => 440 * 2 ** ((midi - 69) / 12);
  const at = (/** @type {number} */ s) => Math.round(s * rate);

  /** Karplus-Strong: a burst of noise going round a delay line the length of the note. */
  const string = (/** @type {number} */ freq, /** @type {number} */ seconds, /** @type {number} */ bright) => {
    const n = Math.round(seconds * rate);
    const buf = new Float32Array(n);
    const period = rate / freq - 0.5;
    const size = Math.floor(period);
    const frac = period - size;
    const line = new Float32Array(size + 2);
    let low = 0;
    for (let i = 0; i < line.length; i++) {
      low += bright * (rand() - low);
      line[i] = low;
    }
    const damp = Math.pow(0.001, 1 / (freq * seconds * 0.9));
    let p = 0;
    let last = 0;
    for (let i = 0; i < n; i++) {
      const a = line[p];
      const b = line[(p + 1) % line.length];
      const s = a * (1 - frac) + b * frac;
      buf[i] = s;
      line[p] = damp * 0.5 * (s + last);
      last = s;
      p = (p + 1) % line.length;
    }
    return buf;
  };

  /** @param {number} seconds @returns {Stereo} */
  const track = (seconds) => {
    const n = at(seconds);
    return [new Float32Array(n), new Float32Array(n)];
  };
  /** @param {Stereo} dst @param {Float32Array} src @param {number} start sample @param {number} gain */
  const mix = (dst, src, start, gain, pan = 0) => {
    const l = gain * Math.cos(((pan + 1) * Math.PI) / 4);
    const r = gain * Math.sin(((pan + 1) * Math.PI) / 4);
    for (let i = 0; i < src.length && start + i < dst[0].length; i++) {
      dst[0][start + i] += src[i] * l;
      dst[1][start + i] += src[i] * r;
    }
  };

  /** Two strings a few cents apart, the way an oud is strung in pairs. */
  const pluck = (/** @type {Stereo} */ dst, /** @type {number} */ midi, /** @type {number} */ sec, /** @type {number} */ gain, seconds = 1.8, bright = 0.45) => {
    const f = hz(midi);
    mix(dst, string(f * 1.0012, seconds, bright), at(sec), gain, -0.35);
    mix(dst, string(f * 0.9988, seconds, bright), at(sec) + 240, gain, 0.35);
  };
  const dum = (/** @type {Stereo} */ dst, /** @type {number} */ sec, /** @type {number} */ gain) => {
    const s = new Float32Array(Math.round(rate * 0.42));
    let phase = 0;
    for (let i = 0; i < s.length; i++) {
      const t = i / rate;
      phase += (2 * Math.PI * (58 + 70 * Math.exp(-t * 32))) / rate;
      s[i] = Math.sin(phase) * Math.exp(-t * 9);
    }
    mix(dst, s, at(sec), gain);
  };
  /** Air moving past: noise through a filter that opens, then closes. */
  const sweep = (/** @type {Stereo} */ dst, /** @type {number} */ sec, /** @type {number} */ seconds, /** @type {number} */ gain) => {
    const n = at(seconds);
    const s = new Float32Array(n);
    let a = 0;
    let b = 0;
    for (let i = 0; i < n; i++) {
      const shape = Math.sin((Math.PI * i) / n) ** 2;
      const k = 0.015 + 0.16 * shape;
      a += k * (rand() - a);
      b += k * (a - b);
      s[i] = b * shape * 4;
    }
    mix(dst, s, at(sec), gain);
  };

  /** A small room: four combs into two allpasses, per channel. */
  const room = (/** @type {Stereo} */ stereo, /** @type {number} */ wet) => {
    stereo.forEach((ch, c) => {
      const sum = new Float32Array(ch.length);
      for (const d of [1687, 1601, 2053, 2251]) {
        const size = d + c * 29;
        const line = new Float32Array(size);
        for (let i = 0; i < ch.length; i++) {
          const y = line[i % size];
          line[i % size] = ch[i] + y * 0.76;
          sum[i] += y * 0.25;
        }
      }
      for (const size of [347 + c * 7, 113 + c * 5]) {
        const line = new Float32Array(size);
        for (let i = 0; i < ch.length; i++) {
          const y = line[i % size];
          const x = sum[i] + y * 0.6;
          line[i % size] = x;
          sum[i] = y - x * 0.6;
        }
      }
      for (let i = 0; i < ch.length; i++) ch[i] += sum[i] * wet;
    });
  };

  /** Largest absolute sample across both channels. */
  const peakOf = (/** @type {Stereo} */ stereo) => stereo.reduce((m, ch) => ch.reduce((a, v) => Math.max(a, Math.abs(v)), m), 0);

  /** Soft saturation: lifts the quiet notes towards the loud ones. */
  const warm = (/** @type {Stereo} */ stereo, /** @type {number} */ drive) => {
    const max = peakOf(stereo) || 1;
    for (const ch of stereo) {
      for (let i = 0; i < ch.length; i++) ch[i] = Math.tanh((ch[i] / max) * drive);
    }
  };

  return { hz, at, track, mix, pluck, dum, sweep, room, warm, peakOf };
};
