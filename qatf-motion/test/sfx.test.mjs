import { describe, expect, it } from "vitest";
import { BOOM_PEAK, boom, composeSfx, whoosh, WHOOSH_PEAK } from "../music/sfx.mjs";
import { validatePromoManifest } from "../src/promo-manifest.mjs";
import { promoTotal, sfxEvents } from "../src/promo-schedule.mjs";
import { promoSample } from "./promo-sample.mjs";

const RATE = 48000;
const m = validatePromoManifest(promoSample());
const peak = (/** @type {Float32Array} */ a) => a.reduce((/** @type {number} */ x, /** @type {number} */ v) => Math.max(x, Math.abs(v)), 0);

describe("the promo's sounds", () => {
  it.each([["boom", boom, BOOM_PEAK], ["whoosh", whoosh, WHOOSH_PEAK]])("%s is finite, at its own peak, and ends in silence", (_, make, want) => {
    for (const rate of [44100, RATE]) {
      const s = make(rate);
      expect(s.length).toBeGreaterThan(rate * 0.3);
      expect(s.every(Number.isFinite)).toBe(true);
      expect(peak(s)).toBeCloseTo(want, 5);
      expect(Math.abs(s[0])).toBeLessThan(0.01);
      expect(Math.abs(s[s.length - 1])).toBeLessThan(0.001);
    }
  });
  it("leaves the voice its headroom: nothing after the mix would catch a clip", () => {
    // About nine in ten 50 ms stretches of a real voice at -16 LUFS peak under this.
    expect(BOOM_PEAK + 0.75).toBeLessThanOrEqual(1);
    expect(BOOM_PEAK + WHOOSH_PEAK).toBeLessThanOrEqual(1);
  });
  it("puts them on their moments, over the whole promo and in silence elsewhere", () => {
    const s = composeSfx(m);
    expect(s.rate).toBe(RATE);
    expect(s.left.length).toBe(Math.round(promoTotal(m) * RATE));
    expect(s.right.length).toBe(s.left.length);
    const [b, w] = sfxEvents(m).map((e) => Math.round(e.at * RATE));
    expect(peak(s.left.subarray(0, b))).toBe(0);
    expect(peak(s.left.subarray(b, b + RATE / 5))).toBeCloseTo(BOOM_PEAK, 2);
    expect(peak(s.left.subarray(w, w + RATE))).toBeCloseTo(WHOOSH_PEAK, 2);
    expect(peak(s.left.subarray(w + RATE))).toBe(0);
  });
  it("stays inside a 16-bit file with both sounds at once, and is the same every time", () => {
    // The beat is the last piece, and its last word runs into the end card.
    const cuts = m.cuts.map((c, i) => ({ ...c, beat: i === 3 }));
    const words = m.words.map((x, i) => (i === m.words.length - 1 ? { ...x, start: m.duration - 0.15 } : x));
    const s = composeSfx({ ...m, cuts, words });
    expect(peak(s.left)).toBeLessThanOrEqual(1);
    expect(Buffer.from(composeSfx(m).left.buffer).equals(Buffer.from(composeSfx(m).left.buffer))).toBe(true);
  });
});
