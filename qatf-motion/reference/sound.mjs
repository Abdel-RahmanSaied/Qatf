// Synthesises the soundtrack: plucked strings and a frame drum, no samples and
// no licence to worry about. 100 BPM, so one beat is exactly 18 frames at 30fps.
import fs from 'node:fs';
import path from 'node:path';

const SR = 48000;
const FPS = 30000 / 1001;
const out = path.resolve(import.meta.dirname, 'public');
fs.mkdirSync(out, {recursive: true});

// Scene starts, in frames. Keep in step with src/Promo.tsx.
const PULL_BACK = 72;
const SKIM = 180;
const HARVEST = 342;
const EXPAND = 468;
const END = 612;
const TOTAL = 774;

let seed = 7;
const rand = () => {
  seed = (seed * 1664525 + 1013904223) >>> 0;
  return (seed / 2 ** 32) * 2 - 1;
};
const hz = (midi) => 440 * 2 ** ((midi - 69) / 12);
const at = (frame) => Math.round((frame / FPS) * SR);

/** Karplus-Strong: a burst of noise going round a delay line the length of the note. */
const string = (freq, seconds, bright) => {
  const n = Math.round(seconds * SR);
  const buf = new Float32Array(n);
  const period = SR / freq - 0.5;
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

const track = (frames) => {
  const n = at(frames);
  return [new Float32Array(n), new Float32Array(n)];
};
const mix = (dst, src, start, gain, pan = 0) => {
  const l = gain * Math.cos(((pan + 1) * Math.PI) / 4);
  const r = gain * Math.sin(((pan + 1) * Math.PI) / 4);
  for (let i = 0; i < src.length && start + i < dst[0].length; i++) {
    dst[0][start + i] += src[i] * l;
    dst[1][start + i] += src[i] * r;
  }
};

/** Two strings a few cents apart, the way an oud is strung in pairs. */
const pluck = (dst, midi, frame, gain, seconds = 1.8, bright = 0.45) => {
  const f = hz(midi);
  mix(dst, string(f * 1.0012, seconds, bright), at(frame), gain, -0.35);
  mix(dst, string(f * 0.9988, seconds, bright), at(frame) + 240, gain, 0.35);
};
const dum = (dst, frame, gain) => {
  const s = new Float32Array(Math.round(SR * 0.42));
  let phase = 0;
  for (let i = 0; i < s.length; i++) {
    const t = i / SR;
    phase += (2 * Math.PI * (58 + 70 * Math.exp(-t * 32))) / SR;
    s[i] = Math.sin(phase) * Math.exp(-t * 9);
  }
  mix(dst, s, at(frame), gain);
};
const tek = (dst, frame, gain) => {
  const s = new Float32Array(Math.round(SR * 0.09));
  let low = 0;
  for (let i = 0; i < s.length; i++) {
    const n = rand();
    low += 0.35 * (n - low);
    s[i] = (n - low) * Math.exp((-i / SR) * 70);
  }
  mix(dst, s, at(frame), gain, 0.2);
};
/** Air moving past: noise through a filter that opens, then closes. */
const sweep = (dst, frame, frames, gain) => {
  const n = at(frames);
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
  mix(dst, s, at(frame), gain);
};

/** A small room: four combs into two allpasses, per channel. */
const room = (stereo, wet) => {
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

/** Soft saturation: lifts the quiet notes towards the loud ones. */
const warm = (stereo, drive) => {
  const max = stereo.reduce((m, ch) => ch.reduce((a, v) => Math.max(a, Math.abs(v)), m), 0);
  for (const ch of stereo) {
    for (let i = 0; i < ch.length; i++) ch[i] = Math.tanh((ch[i] / max) * drive);
  }
};

const save = (name, stereo, peak, fadeFrames = 0) => {
  const n = stereo[0].length;
  const max = stereo.reduce((m, ch) => ch.reduce((a, v) => Math.max(a, Math.abs(v)), m), 0);
  const fade = at(fadeFrames);
  const data = Buffer.alloc(44 + n * 4);
  data.write('RIFF', 0);
  data.writeUInt32LE(36 + n * 4, 4);
  data.write('WAVEfmt ', 8);
  data.writeUInt32LE(16, 16);
  data.writeUInt16LE(1, 20);
  data.writeUInt16LE(2, 22);
  data.writeUInt32LE(SR, 24);
  data.writeUInt32LE(SR * 4, 28);
  data.writeUInt16LE(4, 32);
  data.writeUInt16LE(16, 34);
  data.write('data', 36);
  data.writeUInt32LE(n * 4, 40);
  for (let i = 0; i < n; i++) {
    const g = (peak / max) * (fade ? Math.min(1, (n - i) / fade) : 1);
    data.writeInt16LE(Math.round(stereo[0][i] * g * 32767), 44 + i * 4);
    data.writeInt16LE(Math.round(stereo[1][i] * g * 32767), 46 + i * 4);
  }
  fs.writeFileSync(path.join(out, name), data);
};

// ---- the bed for this clip: sparse low strings under the voice, a lift on the
// two big lines, a swell when the frame opens, a short phrase on the end card.
const T = Math.round(27.6 * FPS), S = (s) => s * FPS;
const bed = track(T);
pluck(bed, 50, 0, 0.5, 3); pluck(bed, 57, 6, 0.4, 3);
[[1.6, 38], [2.5, 45]].forEach(([s, m]) => pluck(bed, m, S(s), 0.3, 3));
sweep(bed, S(3.2), 24, 0.75); dum(bed, S(3.86), 0.9);
[38, 50, 57, 62].forEach((m, i) => pluck(bed, m, S(3.88) + i * 2, 0.42, 4));
[[5.6, 38], [7.0, 45], [8.4, 34], [9.8, 41], [11.3, 36], [12.7, 43], [14.1, 38], [15.5, 45], [16.9, 34], [18.6, 41]].forEach(([s, m]) => {
  pluck(bed, m, S(s), 0.34, 3.4); pluck(bed, m + 12, S(s + 0.7), 0.16, 2.2);
});
dum(bed, S(20.26), 0.8); [34, 46, 53, 58].forEach((m, i) => pluck(bed, m, S(20.28) + i * 2, 0.4, 4));
[[22.3, 36], [23.4, 43]].forEach(([s, m]) => pluck(bed, m, S(s), 0.32, 3));
sweep(bed, S(24.3), 24, 0.7); dum(bed, S(24.95), 1);
[38, 50, 57, 62, 65, 69].forEach((m, i) => pluck(bed, m, S(24.95) + i * 1.6, 0.5, 4));
[[74, 25.7], [72, 26.0], [69, 26.3]].forEach(([m, s]) => pluck(bed, m, S(s), 0.3, 2));
room(bed, 0.3); warm(bed, 1.6); save('bed-raw.wav', bed, 0.8, 14);
