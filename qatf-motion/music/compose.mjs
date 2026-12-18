// Places the approved bed's kinds of sound on a clip's own events: a swell into
// the opening, a low hit and chord on it and on each big line, sparse low plucks
// at pauses, and a sweep into the end card with the closing phrase on it.
// Mixing under the voice is stage 5f's job; this only writes the raw bed.
import fs from "node:fs";
import { bigLineWindows, endStart, expandAt, totalSeconds } from "../src/schedule.mjs";
import { makeSynth } from "./synth.mjs";

const PLUCK_GAP = 1.2;
const SWELL_LEAD = 0.8;
const SWEEP_SECONDS = 1.0;
const PEAK = 0.8;
const FADE_SECONDS = 0.47;
/** Plucks skip pauses this close to a hit, which already speaks there. */
const HIT_CLEARANCE = 0.4;
const PLUCK_NOTES = [38, 45, 34, 41, 36, 43];
const CHORDS = [
  [38, 50, 57, 62],
  [34, 46, 53, 58],
];

/**
 * @typedef {"swell" | "hit" | "pluck" | "sweep" | "close"} Kind
 * @typedef {{ at: number, kind: Kind }} BedEvent
 * @param {{ fps: number, duration: number, pauses: [number, number][], words: { start: number }[], emphasis: { from: number, to: number }[], end_card?: unknown }} m
 * @returns {BedEvent[]}
 */
export const bedEvents = (m) => {
  const open = expandAt(m.pauses, m.duration);
  /** @type {BedEvent[]} */
  const ev = [
    { at: Math.max(0, open - SWELL_LEAD), kind: "swell" },
    { at: open, kind: "hit" },
  ];
  for (const w of bigLineWindows(m.emphasis, m.words, m.pauses, m.duration, m.fps)) ev.push({ at: w.start, kind: "hit" });
  const hits = ev.filter((e) => e.kind === "hit").map((e) => e.at);
  let last = -Infinity;
  for (const [a] of m.pauses) {
    if (a >= m.duration - SWEEP_SECONDS || a - last < PLUCK_GAP) continue;
    if (hits.some((h) => Math.abs(h - a) < HIT_CLEARANCE)) continue;
    ev.push({ at: a, kind: "pluck" });
    last = a;
  }
  if (m.end_card) {
    ev.push({ at: Math.max(0, endStart(m) - SWEEP_SECONDS), kind: "sweep" });
    ev.push({ at: endStart(m), kind: "close" });
  }
  return ev.sort((a, b) => a.at - b.at);
};

/**
 * @param {Parameters<typeof bedEvents>[0]} m
 * @param {number} rate
 * @returns {{ left: Float32Array, right: Float32Array, rate: number }}
 */
export const composeBed = (m, rate = 48000) => {
  const s = makeSynth(rate);
  const bed = s.track(totalSeconds(m));
  let hitN = 0;
  let pluckN = 0;
  for (const e of bedEvents(m)) {
    if (e.kind === "swell") s.sweep(bed, e.at, SWELL_LEAD, 0.75);
    else if (e.kind === "sweep") s.sweep(bed, e.at, SWEEP_SECONDS, 0.7);
    else if (e.kind === "hit") {
      s.dum(bed, e.at, 0.9);
      CHORDS[hitN++ % CHORDS.length].forEach((n, i) => s.pluck(bed, n, e.at + 0.02 + i * 0.07, 0.42, 4));
    } else if (e.kind === "pluck") {
      const n = PLUCK_NOTES[pluckN++ % PLUCK_NOTES.length];
      s.pluck(bed, n, e.at, 0.34, 3.4);
      s.pluck(bed, n + 12, e.at + 0.7, 0.16, 2.2);
    } else {
      s.dum(bed, e.at, 1);
      [38, 50, 57, 62, 65, 69].forEach((n, i) => s.pluck(bed, n, e.at + i * 0.05, 0.5, 4));
      [[74, 0.75], [72, 1.05], [69, 1.35]].forEach(([n, d]) => s.pluck(bed, n, e.at + d, 0.3, 2));
    }
  }
  s.room(bed, 0.3);
  s.warm(bed, 1.6);
  const n = bed[0].length;
  const fade = Math.min(n, s.at(FADE_SECONDS));
  for (const ch of bed) for (let i = 0; i < fade; i++) ch[n - 1 - i] *= i / fade;
  const gain = PEAK / (s.peakOf(bed) || 1);
  for (const ch of bed) for (let i = 0; i < n; i++) ch[i] *= gain;
  return { left: bed[0], right: bed[1], rate };
};

/**
 * 16-bit PCM stereo.
 * @param {string} path
 * @param {{ left: Float32Array, right: Float32Array, rate: number }} bed
 */
export const writeWav = (path, bed) => {
  const n = bed.left.length;
  const data = Buffer.alloc(44 + n * 4);
  data.write("RIFF", 0);
  data.writeUInt32LE(36 + n * 4, 4);
  data.write("WAVEfmt ", 8);
  data.writeUInt32LE(16, 16);
  data.writeUInt16LE(1, 20);
  data.writeUInt16LE(2, 22);
  data.writeUInt32LE(bed.rate, 24);
  data.writeUInt32LE(bed.rate * 4, 28);
  data.writeUInt16LE(4, 32);
  data.writeUInt16LE(16, 34);
  data.write("data", 36);
  data.writeUInt32LE(n * 4, 40);
  for (let i = 0; i < n; i++) {
    data.writeInt16LE(Math.round(bed.left[i] * 32767), 44 + i * 4);
    data.writeInt16LE(Math.round(bed.right[i] * 32767), 46 + i * 4);
  }
  fs.writeFileSync(path, data);
};
