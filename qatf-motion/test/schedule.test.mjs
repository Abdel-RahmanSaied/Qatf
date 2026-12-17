import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { bigLineWindows, endStart, expandAt, shots, totalSeconds, ZOOMS } from "../src/schedule.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));
const P = sample.pauses;

describe("schedule", () => {
  it("expands at the first pause after 2s", () => {
    expect(expandAt(P, 24.4)).toBe(3.31);
    expect(expandAt([], 24.4)).toBe(2.5);
    expect(expandAt([], 1.8)).toBe(0.9);
  });
  it("cycles the zooms, one shot with no pause", () => {
    expect(shots(P, 24.4).map((s) => s.zoom).slice(0, 5)).toEqual([1, 1.17, 1.05, 1.24, 1.1]);
    expect(ZOOMS).toEqual([1, 1.17, 1.05, 1.24, 1.1]);
    expect(shots([], 24.4)).toEqual([{ at: 0, zoom: 1 }]);
  });
  it("ends each big line at the pause after it, or when speech resumes", () => {
    const w = bigLineWindows(sample.emphasis, sample.words, P);
    expect(w[0].start).toBe(sample.words[11].start);
    expect(w[0].until).toBe(5.55);
    expect(w[1].until).toBe(21.52);
  });
  it("never outlasts the next word's start", () => {
    const words = [{ start: 1 }, { start: 1.4 }, { start: 1.7 }, { start: 3 }];
    // No pause between the phrase and the next word: the next word ends it.
    expect(bigLineWindows([{ from: 0, to: 1 }], words, [[2.5, 2.9]])[0].until).toBe(1.7);
    for (const w of bigLineWindows(sample.emphasis, sample.words, P))
      expect(w.until).toBeLessThanOrEqual(sample.words[w.to + 1].start);
  });
  it("falls back to 0.8s after the last word's start with no pause and no next word", () => {
    const last = sample.words.length - 1;
    const w = bigLineWindows([{ from: last - 1, to: last }], sample.words, []);
    expect(w[0].until).toBeCloseTo(sample.words[last].start + 0.8);
  });
  it("totals the clip and its end card", () => {
    expect(totalSeconds(sample)).toBeCloseTo(27.6);
    expect(totalSeconds({ ...sample, end_card: undefined })).toBe(24.4);
    expect(endStart(sample)).toBe(24.4);
  });
});
