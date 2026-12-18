import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { breakCaptionLines } from "../src/layout.mjs";
import { validateManifest } from "../src/manifest.mjs";
import { timeline } from "../src/timeline";

/** @returns {import("../src/manifest.mjs").Manifest} */
const sample = () => JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));
const captionsOff = () => {
  const m = sample();
  m.words = m.words.map((w) => ({ ...w, caption: false }));
  return m;
};
const measure = (/** @type {string} */ s) => s.length * 40;

describe("a manifest with captions off", () => {
  it("is valid and has no caption line at all, not an empty one", () => {
    const m = validateManifest(captionsOff());
    expect(breakCaptionLines(m.words, m.pauses, measure, 840)).toEqual([]);
  });
  it("draws the same big lines, shots and opening as with captions on", () => {
    const on = timeline(sample());
    expect(on.big.length).toBe(sample().emphasis.length);
    expect(timeline(captionsOff())).toEqual(on);
  });
  it("leaves a cut-off stutter out of a big line, captions on or off", () => {
    for (const m of [sample(), captionsOff()]) {
      const { from, to } = m.emphasis[0];
      m.words[from + 1] = { ...m.words[from + 1], text: "كـ", caption: false };
      const big = timeline(m).big[0];
      expect(big.covers).toContain(from + 1);
      expect(big.rows.flat()).not.toContain(from + 1);
      expect(big.rows.flat()).toContain(to);
    }
  });
});

describe("a phrase spoken over the opening title card", () => {
  it("has no big line, and its words are captioned", () => {
    const m = sample();
    m.emphasis = [{ from: 0, to: 2 }, m.emphasis[1]];
    const t = timeline(validateManifest(m));
    expect(t.big.map((b) => b.covers[0])).toEqual([m.emphasis[1].from]);
    // The words `Captions.tsx` leaves to the big lines, worked out as it does.
    const skip = new Set(t.big.flatMap((b) => b.covers));
    const captioned = breakCaptionLines(m.words, m.pauses, measure, 840, skip).flat();
    expect(captioned).toEqual(expect.arrayContaining([0, 1, 2]));
    expect(captioned).not.toContain(m.emphasis[1].from);
  });
});
