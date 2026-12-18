import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { breakCaptionLines } from "../src/layout.mjs";
import { validateManifest } from "../src/manifest.mjs";
import { bigAt, captionAt, captionTimes, timeline } from "../src/timeline";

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

describe("a big line and the captions take turns", () => {
  /** Words 0.2s apart from 3s on, with no pause to breathe at. */
  const run = (/** @type {number} */ n, /** @type {number} */ step = 0.2) =>
    Array.from({ length: n }, (_, i) => ({ text: `w${i}`, start: 3 + i * step, end: 3 + (i + 1) * step, caption: true }));
  const make = (/** @type {Partial<import("../src/manifest.mjs").Manifest>} */ over) => {
    const m = validateManifest({ ...sample(), pauses: [], duration: 12, ...over });
    const t = timeline(m);
    const rows = breakCaptionLines(m.words, m.pauses, measure, 840, new Set(t.big.flatMap((b) => b.covers)));
    const times = captionTimes(m, t, rows);
    const frames = Array.from({ length: Math.ceil(m.duration * m.fps) }, (_, f) => f);
    return { m, t, rows, times, frames };
  };
  /** Frames on which the last word of big line `n` has landed and the line has not started to fade. */
  const readable = (/** @type {ReturnType<typeof make>} */ { m, t, frames }, /** @type {number} */ n) => {
    const b = t.big[n];
    const last = m.words[b.covers[b.covers.length - 1]].start;
    return frames.filter((f) => bigAt(t, f, 2, 4) === b && f >= last * m.fps - 1 + 9 && f <= b.until * m.fps).length;
  };
  const cases = {
    "fast speech after the line": make({ words: run(30), emphasis: [{ from: 4, to: 7 }] }),
    "a pause after the line": make({
      words: run(30).map((w, i) => (i < 8 ? w : { ...w, start: w.start + 0.4, end: w.end + 0.4 })),
      pauses: [[4.6, 5]], emphasis: [{ from: 4, to: 7 }],
    }),
    "two lines with a few words between": make({ words: run(40), emphasis: [{ from: 4, to: 7 }, { from: 14, to: 17 }] }),
    "25 frames a second": make({ fps: 25, words: run(30), emphasis: [{ from: 4, to: 7 }] }),
    "60 frames a second": make({ fps: 60, words: run(30), emphasis: [{ from: 4, to: 7 }] }),
  };
  for (const [name, c] of Object.entries(cases)) {
    it(`${name}: the last row can be read for half a second`, () => {
      c.t.big.forEach((_, n) => expect(readable(c, n) / c.m.fps).toBeGreaterThanOrEqual(0.5));
    });
    it(`${name}: never a caption and a big line on one frame`, () => {
      for (const f of c.frames) if (bigAt(c.t, f, 2, 4)) expect(captionAt(c.times, c.t, f)).toBe(-1);
    });
  }
  it("captions the words spoken during the hold as soon as the line has gone", () => {
    const { m, t, rows, times, frames } = cases["fast speech after the line"];
    // Word 8 starts as the phrase ends, so its caption line begins under the big line.
    const line = rows.findIndex((r) => r.includes(8));
    expect(times[line].start).toBe(m.words[8].start);
    const gone = frames.find((f) => f > t.big[0].start * m.fps && !bigAt(t, f, 2, 4)) ?? -1;
    expect(captionAt(times, t, gone)).toBe(line);
    // It arrives then, rather than having arrived unseen.
    expect(times[line].from).toBe(gone);
    expect(times[line].follows).toBe(false);
  });
  it("does not grow a caption out of a line nobody saw", () => {
    // Three quick words, a breath, then more: the first caption line is over before the big line is gone.
    const words = run(12, 0.1).map((w, i) => (i < 6 ? w : { ...w, start: w.start + 0.35, end: w.end + 0.35 }));
    const { m, t, rows, times, frames } = make({ words, pauses: [[2.1, 2.4], [3.58, 3.95]], emphasis: [{ from: 0, to: 2 }] });
    const seen = rows.map((_, i) => frames.some((f) => captionAt(times, t, f) === i));
    expect(rows[0]).toEqual([3, 4, 5]);
    times.forEach((l, i) => l.follows && expect(seen[i - 1]).toBe(true));
    expect(m.words.length).toBe(12);
  });
  it("two lines close together: the second starts on time and only one is ever up", () => {
    const { m, t, frames } = make({ words: run(30), emphasis: [{ from: 10, to: 12 }, { from: 4, to: 7 }] });
    const [a, b] = t.big;
    expect([a.covers[0], b.covers[0]]).toEqual([4, 10]);
    const firstOfB = frames.find((f) => bigAt(t, f, 2, 4) === b);
    expect(firstOfB).toBe(Math.ceil(m.words[10].start * m.fps - 2));
    expect(a.until).toBeLessThan(b.start);
  });
  it("a line on the clip's last words is gone when the speech ends", () => {
    const { m, t } = make({ words: run(10), duration: 5, emphasis: [{ from: 6, to: 9 }] });
    expect(t.big[0].until).toBe(m.duration);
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
