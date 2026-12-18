import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { ManifestError, validateManifest } from "../src/manifest.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));

describe("validateManifest", () => {
  it("accepts the sample", () => {
    expect(validateManifest(sample).words.length).toBe(56);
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
  it("refuses a word whose emphasis index is out of range", () => {
    expect(() => validateManifest({ ...sample, emphasis: [{ from: 0, to: 999 }] })).toThrow(/emphasis/);
  });
});
