import { describe, expect, it } from "vitest";
import { validatePromoManifest } from "../src/promo-manifest.mjs";
import { END_SECONDS, endCardAt, pages, pieceAt, promoTotal, sfxEvents, wordState, ZOOMS, zoomAt } from "../src/promo-schedule.mjs";
import { promoSample } from "./promo-sample.mjs";

const m = validatePromoManifest(promoSample());
/** The time of the first frame of each piece, as the backend cuts the video: the nearest one. */
const firstFrames = (/** @type {typeof m} */ x) => x.cuts.map((c) => Math.round(c.at * x.fps) / x.fps);

describe("promo length", () => {
  it("is the speech and its holds, then the end card", () => {
    expect(END_SECONDS).toBe(5);
    expect(promoTotal(m)).toBeCloseTo(m.duration + 5, 9);
  });
  it("puts the end card on the frame the prepared video runs out", () => {
    expect(endCardAt(m) * m.fps).toBeCloseTo(Math.round(m.duration * m.fps), 6);
  });
});

describe("zoomAt", () => {
  it("steps at each cut and nowhere else, and holds after the last", () => {
    /** @type {number[]} */
    const changes = [];
    for (let f = 1; f < promoTotal(m) * m.fps; f++) if (zoomAt(m, f / m.fps) !== zoomAt(m, (f - 1) / m.fps)) changes.push(f);
    expect(changes).toEqual(m.cuts.slice(1).map((c) => Math.round(c.at * m.fps)));
    expect(m.cuts.map((c) => zoomAt(m, c.at))).toEqual(ZOOMS.slice(0, 4));
    expect(zoomAt(m, promoTotal(m))).toBe(ZOOMS[3]);
  });
  it("steps on the picture's own first frame when the cut falls just after it", () => {
    // 1.01s is frame 25.25 at 25 fps: the video changes on frame 25, before the cut's time.
    const x = { ...m, fps: 25, cuts: [{ at: 0, beat: false }, { at: 1.01, beat: false }] };
    expect(zoomAt(x, 24 / 25)).toBe(ZOOMS[0]);
    expect(zoomAt(x, 25 / 25)).toBe(ZOOMS[1]);
  });
  it("starts the list again when there are more pieces than zooms", () => {
    const x = { ...m, cuts: Array.from({ length: 14 }, (_, i) => ({ at: i / 2, beat: false })) };
    expect(zoomAt(x, 3)).toBe(ZOOMS[0]);
    expect(zoomAt(x, 6.5)).toBe(ZOOMS[1]);
    expect(Math.max(...ZOOMS)).toBeLessThanOrEqual(1.4); // PROMO_ZOOM_MAX: what the video is prepared for
  });
});

describe("pages", () => {
  const all = pages(m);
  it("puts every captioned word on exactly one page, in order, three at most", () => {
    expect(all.flatMap((p) => p.words)).toEqual(m.words.flatMap((w, i) => (w.caption ? [i] : [])));
    expect(all.every((p) => p.words.length >= 1 && p.words.length <= 3)).toBe(true);
    expect(all.map((p) => p.words.length)).toEqual([3, 3, 3, 1, 3, 1, 2, 3, 1]);
  });
  it("never crosses a cut, not by a frame", () => {
    const starts = [...firstFrames(m), endCardAt(m)];
    for (const p of all) {
      const pieces = new Set(p.words.map((i) => pieceAt(m, m.words[i].start)));
      expect(pieces.size).toBe(1);
      expect(p.end).toBeLessThanOrEqual(starts[[...pieces][0] + 1]);
    }
  });
  it("shows a page from its first word to the next page, or half a second after its last word", () => {
    all.forEach((p, k) => {
      expect(p.start).toBe(m.words[p.words[0]].start);
      expect(p.end).toBeGreaterThan(p.start);
      if (all[k + 1]) expect(p.end).toBeLessThanOrEqual(all[k + 1].start);
    });
    expect(all[0].end).toBe(all[1].start);
    // The beat: silence after it, so half a second and no more.
    expect(all[6].end).toBeCloseTo(m.words[15].end + 0.5, 6);
    // The last page would outlast the speech.
    expect(all[8].end).toBeLessThanOrEqual(endCardAt(m));
  });
  it("gives a word at the very start of a piece to that piece", () => {
    const x = { ...m, words: m.cuts.map((c) => ({ text: "a", start: c.at, end: c.at + 0.2, caption: true })) };
    expect(pages(x).map((p) => p.words)).toEqual([[0], [1], [2], [3]]);
  });
  it("breaks after a word that ends a sentence, in either script and inside quotes", () => {
    const texts = ["No.", "a", "b!", "لا؟", "«c?»", "d…", "3.5", "طيب،", "e"];
    const words = texts.map((text, i) => ({ text, start: i / 10, end: i / 10 + 0.1, caption: true }));
    expect(pages({ ...m, words, cuts: [{ at: 0, beat: false }] }).map((p) => p.words)).toEqual([[0], [1, 2], [3], [4], [5], [6, 7, 8]]);
  });
  it("keeps a word that ended by the cut on the earlier piece's page", () => {
    // 1.01s is frame 25.25 at 25 fps: this word starts on the frame the next piece opens on.
    const words = [
      { text: "a", start: 0.6, end: 1, caption: true },
      { text: "b", start: 1, end: 1, caption: true },
      { text: "c", start: 1.01, end: 1.4, caption: true },
    ];
    const x = { ...m, fps: 25, words, cuts: [{ at: 0, beat: true }, { at: 1.01, beat: false }] };
    expect(pages(x).map((p) => p.words)).toEqual([[0, 1], [2]]);
    expect(sfxEvents(x)[0]).toEqual({ kind: "boom", at: 1 });
  });
  it("has nothing to show for a promo with no captioned word", () => {
    expect(pages({ ...m, words: [] })).toEqual([]);
  });
});

describe("wordState", () => {
  it("marks one word at a time, until the next is spoken or it ends itself", () => {
    const [page] = pages(m);
    const states = (/** @type {number} */ t) => page.words.map((_, k) => wordState(m, page, k, t));
    expect(states(0.1)).toEqual(["speaking", "unspoken", "unspoken"]);
    expect(states(0.3)).toEqual(["spoken", "speaking", "unspoken"]);
    expect(states(0.88)).toEqual(["spoken", "spoken", "speaking"]);
    expect(states(0.9)).toEqual(["spoken", "spoken", "spoken"]);
  });
});

describe("sfxEvents", () => {
  it("booms on the beat's last word and whooshes into the end card", () => {
    expect(sfxEvents(m)).toEqual([
      { kind: "boom", at: m.words[15].start },
      { kind: "whoosh", at: m.duration - 0.15 },
    ]);
  });
  it("has no boom when no piece is the beat", () => {
    const x = { ...m, cuts: m.cuts.map((c) => ({ ...c, beat: false })) };
    expect(sfxEvents(x).map((e) => e.kind)).toEqual(["whoosh"]);
  });
  it("passes over a stutter at the end of the beat, which nobody reads", () => {
    const words = [...m.words.slice(0, 16), { text: "وـ", start: 7.25, end: 7.29, caption: false }, ...m.words.slice(16)];
    expect(sfxEvents({ ...m, words })[0]).toEqual({ kind: "boom", at: m.words[15].start });
  });
  it("never starts before the promo does", () => {
    const x = { ...m, duration: 0.1, words: [], cuts: [{ at: 0, beat: false }] };
    expect(sfxEvents(x)).toEqual([{ kind: "whoosh", at: 0 }]);
  });
});
