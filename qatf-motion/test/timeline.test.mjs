import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { breakCaptionLines } from "../src/layout.mjs";
import { validateManifest } from "../src/manifest.mjs";
import { bedEvents } from "../music/compose.mjs";
import { keptEmphasis, phraseOutcomes } from "../src/schedule.mjs";
import { bigAt, captionAt, dimAt, timeline } from "../src/timeline";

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
    const on = timeline(sample(), measure);
    expect(on.big.length).toBe(sample().emphasis.length);
    expect({ ...timeline(captionsOff(), measure), captions: on.captions }).toEqual(on);
  });
  it("leaves a cut-off stutter out of a big line, captions on or off", () => {
    for (const m of [sample(), captionsOff()]) {
      const { from, to } = m.emphasis[0];
      m.words[from + 1] = { ...m.words[from + 1], text: "كـ", caption: false };
      const big = timeline(m, measure).big[0];
      expect(big.covers).toContain(from + 1);
      expect(big.rows.flat()).not.toContain(from + 1);
      expect(big.rows.flat()).toContain(to);
    }
  });
});

describe("working out the screen is bounded", () => {
  /** How often a word's start is read: the work done, whatever machine does it. Gives up past `limit`. */
  const reads = (/** @type {import("../src/manifest.mjs").Manifest} */ m, /** @type {number} */ limit) => {
    let n = 0;
    const words = m.words.map(({ start, ...w }) => ({
      ...w,
      get start() {
        if (++n > limit) throw new Error("searched for too long");
        return start;
      },
    }));
    timeline({ ...m, words }, measure);
    return n;
  };
  const talk = (/** @type {number} */ seconds, /** @type {number} */ rate) => {
    const words = Array.from({ length: seconds * rate }, (_, i) => ({ text: "كلمتين", start: i / rate, end: (i + 1) / rate, caption: true }));
    const pauses = /** @type {[number, number][]} */ (Array.from({ length: seconds / 5 }, (_, i) => [3 + i * 5, 3.3 + i * 5]));
    return { ...sample(), duration: seconds, words, pauses, emphasis: [{ from: 6 * rate, to: 6 * rate + 3 }, { from: 30 * rate, to: 30 * rate + 3 }] };
  };
  it("even with a word timed far before the clip, which validation refuses first", () => {
    // Too quick to read, so no moment the search tries is ever good enough.
    const m = talk(60, 12);
    m.words[75] = { ...m.words[75], start: -1e9 };
    expect(reads(m, 3e6)).toBeLessThan(3e6);
  });
  it("and grows with the clip, not with how long a line is held", () => {
    expect(reads(talk(90, 6), 3e6)).toBeLessThan(3e6);
    expect(reads({ ...talk(600, 5), fps: 120 }, 2e7)).toBeLessThan(2e7);
  });
});

describe("a big line and the captions take turns", () => {
  /** Words 0.2s apart from 3s on, with no pause to breathe at. */
  const run = (/** @type {number} */ n, /** @type {number} */ step = 0.2) =>
    Array.from({ length: n }, (_, i) => ({ text: `w${i}`, start: 3 + i * step, end: 3 + (i + 1) * step, caption: true }));
  const make = (/** @type {Partial<import("../src/manifest.mjs").Manifest>} */ over) => {
    const m = validateManifest({ ...sample(), pauses: [], duration: 12, ...over });
    const t = timeline(m, measure);
    return { m, t, frames: Array.from({ length: Math.ceil(m.duration * m.fps) }, (_, f) => f) };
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
      pauses: [[2.1, 2.4], [4.6, 5]], emphasis: [{ from: 4, to: 7 }],
    }),
    "two lines with words between": make({ words: run(45), emphasis: [{ from: 4, to: 7 }, { from: 20, to: 23 }] }),
    "25 frames a second": make({ fps: 25, words: run(30), emphasis: [{ from: 4, to: 7 }] }),
    "60 frames a second": make({ fps: 60, words: run(30), emphasis: [{ from: 4, to: 7 }] }),
  };
  for (const [name, c] of Object.entries(cases)) {
    it(`${name}: the last row can be read for half a second`, () => {
      expect(c.t.big.length).toBe(c.m.emphasis.length);
      c.t.big.forEach((_, n) => expect(readable(c, n) / c.m.fps).toBeGreaterThanOrEqual(0.5));
    });
    it(`${name}: never a caption and a big line on one frame`, () => {
      for (const f of c.frames) if (bigAt(c.t, f, 2, 4)) expect(captionAt(c.t, f)).toBe(-1);
    });
  }
  it("captions the words spoken during the hold as soon as the line has gone", () => {
    const { m, t, frames } = cases["fast speech after the line"];
    // Word 8 starts as the phrase ends, so its caption line begins under the big line.
    const line = t.captions.findIndex((l) => l.row.includes(8));
    const gone = frames.find((f) => f > t.big[0].start * m.fps && !bigAt(t, f, 2, 4)) ?? -1;
    expect(captionAt(t, gone)).toBe(line);
    // It arrives then, rather than having arrived unseen.
    expect(t.captions[line].enter).toBe(gone);
    expect(t.captions[line].follows).toBe(false);
  });
  it("drops a second line too close to leave the first its hold, and captions its words", () => {
    const { m, t } = make({ words: run(30), emphasis: [{ from: 9, to: 11 }, { from: 4, to: 7 }] });
    expect(t.big.map((x) => x.covers[0])).toEqual([4]);
    expect(t.captions.flatMap((l) => l.row)).toEqual(expect.arrayContaining([8, 9, 10, 11]));
    // Its music hit goes with it.
    expect(bedEvents(m).filter((e) => e.kind === "hit").map((e) => e.at)).toEqual([2.5, m.words[4].start]);
    // And so does its dimming: nothing darkens the picture once the first line has gone.
    expect(dimAt(t, Math.round((m.words[11].start + 0.6) * m.fps))).toBe(0);
  });
  it("says what became of every phrase, in the order they were sent", () => {
    const close = make({ words: run(30), emphasis: [{ from: 9, to: 11 }, { from: 4, to: 7 }] }).m;
    expect(phraseOutcomes(close)).toEqual(["captions", "shown"]);
    // Word 0 is spoken at 1s here, while the opening title is still up.
    const words = [{ text: "a", start: 1, end: 1.2, caption: true }, ...run(30)];
    const early = make({ words, emphasis: [{ from: 5, to: 8 }, { from: 0, to: 1 }] }).m;
    expect(phraseOutcomes(early)).toEqual(["shown", "title"]);
    expect(phraseOutcomes(make({ words: run(10), emphasis: [] }).m)).toEqual([]);
    for (const m of [close, early, ...Object.values(cases).map((c) => c.m)]) {
      const shown = m.emphasis.filter((_, i) => phraseOutcomes(m)[i] === "shown");
      expect(shown.sort((a, b) => a.from - b.from)).toEqual(keptEmphasis(m));
    }
  });
  it("keeps the picture dark between two lines with nothing between them", () => {
    // The second phrase starts after a breath, a moment after the first has had its half second.
    const words = run(30).map((w, i) => (i < 8 ? w : { ...w, start: w.start + 0.9, end: w.end + 0.9 }));
    const { m, t, frames } = make({ words, emphasis: [{ from: 4, to: 7 }, { from: 8, to: 10 }] });
    expect(t.big.length).toBe(2);
    const between = frames.filter((f) => f >= t.big[0].start * m.fps + 3 && f <= t.big[1].until * m.fps);
    expect(Math.min(...between.map((f) => dimAt(t, f)))).toBe(1);
    expect(dimAt(t, Math.ceil(t.big[1].until * m.fps + 4))).toBe(0);
  });
  it("a line on the clip's last words holds to the end of the speech, with no caption after it", () => {
    const { m, t, frames } = make({ words: run(10), duration: 5, emphasis: [{ from: 6, to: 9 }] });
    expect(t.big[0].until).toBe(m.duration);
    for (const f of frames.filter((x) => x >= t.big[0].start * m.fps)) {
      expect(bigAt(t, f, 2, 4)).toBe(t.big[0]);
      expect(captionAt(t, f)).toBe(-1);
    }
  });
  it("gives up its hold, not the words after it, near the clip's end", () => {
    const { m, t } = make({ words: run(12), duration: 5.75, emphasis: [{ from: 6, to: 9 }] });
    const last = t.captions[t.captions.length - 1];
    expect(t.big.length).toBe(1);
    expect(t.big[0].until).toBeLessThan(m.words[9].start + 0.8);
    expect(last.row).toEqual([10, 11]);
    expect(last.to - last.from).toBeGreaterThanOrEqual(0.5 * m.fps);
  });
});

describe("every captioned word can be read, wherever a big line falls", () => {
  /** The sample spoken `rate` times as fast. */
  const spoken = (/** @type {number} */ rate) => {
    const m = sample();
    const at = (/** @type {number} */ x) => x / rate;
    return {
      ...m, duration: at(m.duration),
      words: m.words.map((w) => ({ ...w, start: at(w.start), end: at(w.end) })),
      pauses: m.pauses.map(([a, b]) => /** @type {[number, number]} */ ([at(a), at(b)])),
    };
  };
  /** Frames each captioned word is on screen; also that nothing is ever drawn over anything, or early. */
  const look = (/** @type {import("../src/manifest.mjs").Manifest} */ m) => {
    const t = timeline(m, measure);
    const seen = m.words.map(() => 0);
    const covered = new Set(t.big.flatMap((b) => b.covers));
    let lag = 0;
    const first = new Map();
    for (let f = 0; f < Math.ceil(m.duration * m.fps); f++) {
      const i = captionAt(t, f);
      if (i < 0) continue;
      if (bigAt(t, f, 3, 4)) throw new Error("a caption over a big line");
      if (!first.has(i)) first.set(i, f);
      for (const w of t.captions[i].row) seen[w]++;
    }
    for (const [i, f] of first) {
      const start = m.words[t.captions[i].row[0]].start;
      expect(f / m.fps).toBeGreaterThanOrEqual(start - 0.041);
      lag = Math.max(lag, f / m.fps - start);
    }
    const short = m.words.flatMap((w, i) => (w.caption && !covered.has(i) && seen[i] < 0.5 * m.fps ? [i] : []));
    return { t, short, lag };
  };
  const phrases = (/** @type {number} */ n) =>
    [2, 3, 4, 5].flatMap((len) => Array.from({ length: n - len + 1 }, (_, from) => ({ from, to: from + len - 1 })));

  for (const rate of [1, 1.3]) {
    it(`at ${rate}x, with one big line anywhere`, () => {
      const m = spoken(rate);
      const bad = phrases(m.words.length).filter((e) => look({ ...m, emphasis: [e] }).short.length);
      expect(bad).toEqual([]);
    });
    it(`at ${rate}x, with a second one 1 to 12 words behind`, () => {
      const m = spoken(rate);
      /** @type {unknown[]} */
      const bad = [];
      for (let from = 8; from < 40; from += 3)
        for (let gap = 0; gap <= 12; gap++) {
          const emphasis = [{ from, to: from + 2 }, { from: from + 3 + gap, to: from + 5 + gap }];
          if (emphasis[1].to >= m.words.length) continue;
          if (look({ ...m, emphasis }).short.length) bad.push(emphasis);
        }
      expect(bad).toEqual([]);
    });
    it(`at ${rate}x, captions catch up: never over 1.5s behind`, () => {
      const m = spoken(rate);
      const lag = Math.max(...phrases(m.words.length).map((e) => look({ ...m, emphasis: [e] }).lag));
      expect(lag).toBeLessThan(1.5);
    });
  }
  it("with no big line, no caption line is ever up for less time than its own words gave it", () => {
    // Far too fast to give every line half a second: the plain times must come through untouched.
    const words = Array.from({ length: 60 }, (_, i) => ({ text: "wwwwwwwwww", start: 3 + i * 0.15, end: 3.15 + i * 0.15, caption: true }));
    const { t } = look({ ...sample(), words, pauses: [], duration: 12, emphasis: [] });
    t.captions.forEach((l, i) => {
      const next = t.captions[i + 1];
      if (next) expect(l.to - l.from).toBeGreaterThanOrEqual(Math.floor((words[next.row[0]].start - words[l.row[0]].start) * 29.97));
    });
  });
});

describe("a phrase spoken over the opening title card", () => {
  it("has no big line, and its words are captioned", () => {
    const m = sample();
    m.emphasis = [{ from: 0, to: 2 }, m.emphasis[1]];
    const t = timeline(validateManifest(m), measure);
    expect(t.big.map((b) => b.covers[0])).toEqual([m.emphasis[1].from]);
    const captioned = t.captions.flatMap((l) => l.row);
    expect(captioned).toEqual(expect.arrayContaining([0, 1, 2]));
    expect(captioned).not.toContain(m.emphasis[1].from);
  });
});
