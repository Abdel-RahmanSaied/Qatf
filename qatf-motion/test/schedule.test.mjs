import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { BIG_ENTRANCE, BIG_HOLD, BIG_LEAD, bigLineWindows, endStart, expandAt, shots, totalSeconds, ZOOMS } from "../src/schedule.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));
const P = sample.pauses;
const FPS = sample.fps;
/** From a last word's start to the end of its half second on screen. */
const READ = BIG_ENTRANCE / FPS + BIG_HOLD;

describe("schedule", () => {
  it("expands at the first pause after 2s", () => {
    expect(expandAt(P, 24.4)).toBe(3.31);
    expect(expandAt([], 24.4)).toBe(2.5);
    expect(expandAt([], 1.8)).toBe(0.9);
  });
  it("does not hold the title for a pause that comes late", () => {
    // A noisy recording: the first pause after 2s was 26s in.
    expect(expandAt([[26.2, 27.1]], 37.6)).toBe(2.5);
    expect(expandAt([[5, 5.4]], 37.6)).toBe(5);
    expect(expandAt([[5.1, 5.4]], 37.6)).toBe(2.5);
  });
  it("still zooms on the later pauses when the window opened without one", () => {
    expect(shots([[0.8, 1.2], [6.5, 7.3], [10.5, 11.1]], 36.8)).toEqual([
      { at: 0, zoom: 1 },
      { at: 7.3, zoom: 1.17 },
      { at: 11.1, zoom: 1.05 },
    ]);
  });
  it("cycles the zooms, one shot with no pause", () => {
    expect(shots(P, 24.4).map((s) => s.zoom).slice(0, 5)).toEqual([1, 1.17, 1.05, 1.24, 1.1]);
    expect(ZOOMS).toEqual([1, 1.17, 1.05, 1.24, 1.1]);
    expect(shots([], 24.4)).toEqual([{ at: 0, zoom: 1 }]);
  });
  it("ends each big line at the pause after it, or once its last row has been read", () => {
    const w = bigLineWindows(sample.emphasis, sample.words, P, 24.4, FPS);
    expect(w).toHaveLength(2);
    expect(w[0].start).toBe(sample.words[11].start);
    expect(w[0].until).toBe(5.55);
    // The next word starts 0.48s after the last one: too soon to read it.
    expect(w[1].until).toBeCloseTo(21.04 + READ, 6);
  });
  it("holds the last row for half a second when speech runs straight on", () => {
    const words = [{ start: 3 }, { start: 3.4 }, { start: 3.5 }, { start: 3.6 }, { start: 5 }];
    const w = bigLineWindows([{ from: 0, to: 1 }], words, [[2.1, 2.4], [4.5, 4.9]], 24.4, FPS);
    expect(w[0].until).toBeCloseTo(3.4 + READ, 6);
  });
  it("leaves when speech resumes if that gave time enough to read it", () => {
    const words = [{ start: 3 }, { start: 3.4 }, { start: 4.6 }];
    expect(bigLineWindows([{ from: 0, to: 1 }], words, [[2.1, 2.4]], 24.4, FPS)[0].until).toBe(4.6);
  });
  it("holds on past a short pause after the line, and leaves at the end of a long one", () => {
    const words = [{ start: 3 }, { start: 3.4 }, { start: 5.5 }];
    const until = (/** @type {[number, number]} */ pause) =>
      bigLineWindows([{ from: 0, to: 1 }], words, [[2.1, 2.4], pause], 24.4, FPS)[0].until;
    expect(until([3.5, 3.7])).toBeCloseTo(3.4 + READ, 6);
    expect(until([3.8, 4.7])).toBe(4.7);
  });
  it("never runs past the clip's own end", () => {
    const words = [{ start: 8 }, { start: 9.1 }, { start: 9.6 }];
    expect(bigLineWindows([{ from: 1, to: 2 }], words, [], 10, FPS)[0].until).toBe(10);
    expect(bigLineWindows([{ from: 1, to: 2 }], words, [[9.8, 10.4]], 10, FPS)[0].until).toBe(10);
  });
  it("gives way to a big line close behind, which keeps its own start", () => {
    const words = [{ start: 3 }, { start: 3.4 }, { start: 3.6 }, { start: 3.8 }, { start: 4.2 }, { start: 7 }];
    const lines = [{ from: 0, to: 1 }, { from: 3, to: 4 }];
    for (const emphasis of [lines, [...lines].reverse()]) {
      const w = bigLineWindows(emphasis, words, [], 24.4, FPS);
      expect(w.map((x) => x.start)).toEqual([3, 3.8]);
      expect(w[0].until).toBeCloseTo(3.8 - BIG_LEAD / FPS, 6);
      expect(w[1].until).toBe(7);
    }
  });
  it("falls back to 0.8s after the last word's start with no pause and no next word", () => {
    const last = sample.words.length - 1;
    const w = bigLineWindows([{ from: last - 1, to: last }], sample.words, [], 30, FPS);
    expect(w[0].until).toBeCloseTo(sample.words[last].start + 0.8);
  });
  it("gives no window to a phrase that starts before the title has left", () => {
    const words = [{ start: 1 }, { start: 3.3 }, { start: 3.31 }, { start: 8 }];
    const starts = (/** @type {number} */ from) =>
      bigLineWindows([{ from, to: from }], words, P, 24.4, FPS).map((w) => w.start);
    expect(starts(0)).toEqual([]);
    expect(starts(1)).toEqual([]);
    // Exactly at the expand is kept, and so is anything after it.
    expect(starts(2)).toEqual([3.31]);
    expect(starts(3)).toEqual([8]);
    // Only the first word decides: a phrase running across the expand is dropped whole.
    expect(bigLineWindows([{ from: 1, to: 3 }], words, P, 24.4, FPS)).toEqual([]);
  });
  it("uses the 2.5s fallback with no pauses, and half of a short clip", () => {
    const words = [{ start: 1 }, { start: 2.49 }, { start: 2.5 }];
    const all = [0, 1, 2].map((i) => ({ from: i, to: i }));
    expect(bigLineWindows(all, words, [], 24.4, FPS).map((w) => w.from)).toEqual([2]);
    expect(bigLineWindows(all, words, [], 1.8, FPS).map((w) => w.from)).toEqual([0, 1, 2]);
  });
  it("totals the clip and its end card", () => {
    expect(totalSeconds(sample)).toBeCloseTo(27.6);
    expect(totalSeconds({ ...sample, end_card: undefined })).toBe(24.4);
    expect(endStart(sample)).toBe(24.4);
  });
});
