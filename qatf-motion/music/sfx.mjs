// The promo's two sounds, synthesised: no samples, no licence.
//
// Stage 5f adds them to the voice at full level with nothing after to catch a clip,
// so their level is set here, by what the voice leaves free.
import { promoTotal, sfxEvents } from "../src/promo-schedule.mjs";
import { makeSynth } from "./synth.mjs";

/**
 * It starts under a spoken word. At -16 LUFS about nine in ten 50 ms stretches of
 * real speech peak under 0.75, so this much fits over them.
 */
export const BOOM_PEAK = 0.25;
/** It starts inside the last piece's silent hold, so it only has to fit with a boom still ringing. */
export const WHOOSH_PEAK = 0.55;
const BOOM_SECONDS = 1.3;
const WHOOSH_SECONDS = 0.6;

/** Scale `s` to `peak`. @param {Float32Array} s @param {number} peak */
const level = (s, peak) => {
  const max = s.reduce((m, v) => Math.max(m, Math.abs(v)), 0) || 1;
  return s.map((v) => (v / max) * peak);
};

/**
 * A low hit that drops in pitch and rings. Driven hard into saturation: that keeps it
 * loud for its peak, and gives it overtones a phone's speaker can play when it
 * cannot play the 50 Hz under them.
 * @param {number} rate
 */
export const boom = (rate) => {
  const s = new Float32Array(Math.round(BOOM_SECONDS * rate));
  let phase = 0;
  for (let i = 0; i < s.length; i++) {
    const t = i / rate;
    const ring = Math.exp(-t * 2.4) * Math.min(1, (BOOM_SECONDS - t) / 0.3);
    s[i] = Math.tanh(4 * ring * Math.sin(phase));
    phase += (2 * Math.PI * (50 + 90 * Math.exp(-t * 22))) / rate;
  }
  return level(s, BOOM_PEAK);
};

/** Air moving past, from the bed's own sweep. @param {number} rate */
export const whoosh = (rate) => {
  const synth = makeSynth(rate);
  const s = synth.track(WHOOSH_SECONDS);
  synth.sweep(s, 0, WHOOSH_SECONDS, 1);
  return level(s[0], WHOOSH_PEAK);
};

/**
 * Both sounds on their moments, as long as the whole promo. The shape `writeWav` takes.
 * @param {import("../src/promo-manifest.mjs").PromoManifest} m
 * @param {number} rate
 * @returns {{ left: Float32Array, right: Float32Array, rate: number }}
 */
export const composeSfx = (m, rate = 48000) => {
  const left = new Float32Array(Math.round(promoTotal(m) * rate));
  const make = { boom, whoosh };
  for (const { kind, at } of sfxEvents(m)) {
    const sound = make[kind](rate);
    const start = Math.round(at * rate);
    for (let i = 0; i < sound.length && start + i < left.length; i++) left[start + i] += sound[i];
  }
  return { left, right: left.slice(), rate };
};
