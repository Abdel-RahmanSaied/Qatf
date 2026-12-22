import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { ManifestError, validateManifest } from "../src/manifest.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));

describe("validateManifest", () => {
  it("accepts the sample", () => {
    expect(validateManifest(sample).words.length).toBe(56);
  });
  it("accepts a bounded raster logo, fixed fonts and safe accent colors", () => {
    const kit = {...sample, brand_logo:"A".repeat(12288), brand_color:"#76AB90", brand_font:"Tajawal", zoom:"bold"};
    expect(validateManifest(kit).brand_font).toBe("Tajawal");
    for (const bad of [{zoom:"infinite"}, {brand_logo:"https://example.com"}, {brand_color:"url(bad)"}, {brand_font:"file:x"}]) {
      expect(() => validateManifest({...kit,...bad})).toThrow(ManifestError);
    }
  });
  it("names the bad field", () => {
    expect(() => validateManifest({ ...sample, version: 2 })).toThrow(/version/);
    expect(() => validateManifest({ ...sample, video: "../x.mp4" })).toThrow(/video/);
    expect(() => validateManifest({ ...sample, fps: 0 })).toThrow(/fps/);
    expect(() => validateManifest({ ...sample, template: "nope" })).toThrow(/template/);
    expect(() => validateManifest({ ...sample, audio: "/etc/passwd" })).toThrow(/audio/);
    expect(() => validateManifest({ ...sample, audio: "C:\\x.wav" })).toThrow(/audio/);
    expect(() => validateManifest({ ...sample, scale: 3 })).toThrow(/scale/);
    expect(() => validateManifest({ ...sample, codec: "av1" })).toThrow(/codec/);
    expect(() => validateManifest({ ...sample, crf: 52 })).toThrow(/crf/);
    expect(() => validateManifest({ ...sample, duration: Infinity })).toThrow(/duration/);
  });
  it("needs a direction for each title, so one can never fall back to the clip's by accident", () => {
    const end_card = sample.end_card;
    for (const title_direction of [undefined, "", "up"]) {
      expect(() => validateManifest({ ...sample, title_direction })).toThrow(/title_direction/);
      expect(() => validateManifest({ ...sample, end_card: { ...end_card, title_direction } })).toThrow(/end_card/);
    }
    expect(validateManifest({ ...sample, title_direction: "ltr" }).title_direction).toBe("ltr");
  });
  it("never puts a value in the message", () => {
    try {
      validateManifest({ ...sample, video: "../secret-name.mp4" });
    } catch (e) {
      expect(e).toBeInstanceOf(ManifestError);
      expect(/** @type {ManifestError} */ (e).field).toBe("video");
      expect(/** @type {Error} */ (e).message).not.toContain("secret-name");
    }
  });
  it("bounds fps and duration, so one request cannot ask for an endless render", () => {
    expect(validateManifest({ ...sample, fps: 120 }).fps).toBe(120);
    expect(() => validateManifest({ ...sample, fps: 120.01 })).toThrow(/fps/);
    expect(validateManifest({ ...sample, duration: 600 }).duration).toBe(600);
    expect(() => validateManifest({ ...sample, duration: 600.5 })).toThrow(/duration/);
    expect(() => validateManifest({ ...sample, duration: 0 })).toThrow(/duration/);
  });
  it("keeps every time inside the clip, so one request cannot ask for an endless search", () => {
    const word = (/** @type {object} */ over) => ({
      ...sample, words: sample.words.map((/** @type {object} */ w, /** @type {number} */ i) => (i === 9 ? { ...w, ...over } : w)),
    });
    const far = sample.duration + 60;
    for (const over of [{ start: -1e12 }, { start: -1 }, { start: far, end: far }, { end: far }, { start: 1e300, end: 1e300 }]) {
      expect(() => validateManifest(word(over))).toThrow(/"words"/);
    }
    for (const pause of [[-1e12, 1], [-1, 1], [1, far], [far, far]]) {
      expect(() => validateManifest({ ...sample, pauses: [pause] })).toThrow(/"pauses"/);
    }
  });
  it("accepts the first and last moments of the clip, which is where the backend clamps to", () => {
    const { duration } = sample;
    const words = [{ text: "a", start: 0, end: 0, caption: true }, { text: "b", start: duration, end: duration, caption: true }];
    expect(validateManifest({ ...sample, words, pauses: [[0, duration], [duration, duration]], emphasis: [] }).words).toEqual(words);
  });
  it("bounds how many words, pauses and phrases one clip has", () => {
    const many = (/** @type {number} */ n, /** @type {unknown} */ x) => Array.from({ length: n }, () => x);
    expect(() => validateManifest({ ...sample, words: many(6001, sample.words[0]) })).toThrow(/"words"/);
    expect(() => validateManifest({ ...sample, pauses: many(6001, [1, 2]) })).toThrow(/"pauses"/);
    expect(() => validateManifest({ ...sample, emphasis: many(21, { from: 1, to: 2 }) })).toThrow(/"emphasis"/);
  });
  it("refuses a word whose emphasis index is out of range", () => {
    expect(() => validateManifest({ ...sample, emphasis: [{ from: 0, to: 999 }] })).toThrow(/emphasis/);
  });
});
