import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { ManifestError, validateAny } from "../src/manifest.mjs";
import { validatePromoManifest } from "../src/promo-manifest.mjs";
import { promoSample } from "./promo-sample.mjs";

const finished = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));

/** The field a manifest is refused for, or null when it is accepted. @param {unknown} raw */
const refused = (raw) => {
  try {
    validatePromoManifest(raw);
    return null;
  } catch (e) {
    if (!(e instanceof ManifestError)) throw e;
    return e.field;
  }
};
const withField = (/** @type {string} */ field, /** @type {unknown} */ value) => refused({ ...promoSample(), [field]: value });

describe("validatePromoManifest", () => {
  it("accepts what the backend writes, with and without a thumbnail", () => {
    expect(validatePromoManifest(promoSample()).cuts.length).toBe(4);
    const { thumbnail: _, ...bare } = promoSample();
    expect(refused(bare)).toBeNull();
    const sample = JSON.parse(readFileSync(new URL("../sample/promo-manifest.json", import.meta.url), "utf8"));
    expect(refused(sample)).toBeNull();
  });
  it("lets every text but the words be empty", () => {
    for (const f of ["series", "hook", "hook_accent", "badge", "cta", "cta_accent", "episode_title", "length_label", "search"]) {
      expect(withField(f, ""), f).toBeNull();
    }
  });
  it("needs every field but the thumbnail", () => {
    for (const f of Object.keys(promoSample())) {
      if (f !== "thumbnail") expect(withField(f, undefined), f).toBe(f);
    }
  });
  it("refuses a value that breaks its field's rule, naming the field", () => {
    const { words } = promoSample();
    /** @type {[string, unknown[]][]} */
    const bad = [
      ["version", [2]],
      ["template", ["saffron", "nope"]],
      ["video", ["../x.mp4", "/etc/passwd", "C:\\x.mp4", ""]],
      ["audio", ["../x.wav"]],
      ["output", ["../x.mp4"]],
      ["frame", ["a/../../x.jpg"]],
      ["sfx", ["../x.wav", 5]],
      ["thumbnail", ["../x.jpg", "", null]],
      ["fps", [0, 121, NaN]],
      ["duration", [0, -1, 120.5, Infinity]],
      ["scale", [0.5, 3]],
      ["codec", ["av1"]],
      ["crf", [-1, 52]],
      ["preset", [1]],
      ["timing_source", [1]],
      ["face", [{ x: 0.5 }, null, { x: NaN, y: 0 }]],
      ["direction", ["up", ""]],
      ["hook_direction", ["up", ""]],
      ["title_direction", ["up", ""]],
      ["words", [[{ ...words[0], start: -1 }], [{ ...words[0], end: 500 }], Array(6001).fill(words[0])]],
      ["length_label", ["9", "9:3", "9:03 ", "9:03\n", "123:00", "1:02:03:04", "nine"]],
    ];
    for (const [field, values] of bad) for (const v of values) expect(withField(field, v), `${field} ${JSON.stringify(v)?.slice(0, 60)}`).toBe(field);
  });
  it("takes a length in either kind of digits", () => {
    for (const v of ["9:03", "1:02:03", "59:59", "٩:٠٣"]) expect(withField("length_label", v), v).toBeNull();
  });
  it("bounds each text by the characters a person sees typed, as the API does", () => {
    const limits = { series: 80, hook: 80, hook_accent: 80, badge: 60, cta: 80, cta_accent: 80, episode_title: 200, search: 120 };
    for (const [field, max] of Object.entries(limits)) {
      expect(withField(field, "a".repeat(max)), field).toBeNull();
      expect(withField(field, "a".repeat(max + 1)), field).toBe(field);
      // One character to Python, two units to JavaScript.
      expect(withField(field, "🎬".repeat(max)), field).toBeNull();
    }
  });
  it("takes 1 to 14 cuts, in order, inside the promo, with at most one beat", () => {
    const at = (/** @type {number[]} */ times, /** @type {number[]} */ beats = []) => ({
      ...promoSample(),
      cuts: times.map((t, i) => ({ at: t, beat: beats.includes(i) })),
      holds: times.map(() => 0),
    });
    const n = (/** @type {number} */ k) => Array.from({ length: k }, (_, i) => i * 0.5);
    expect(refused(at(n(1)))).toBeNull();
    expect(refused(at(n(14), [13]))).toBeNull();
    expect(refused(at(n(15)))).toBe("cuts");
    expect(refused(at([]))).toBe("cuts");
    expect(refused(at([0, 2, 1]))).toBe("cuts");
    expect(refused(at([0, 1, 1]))).toBe("cuts");
    expect(refused(at([-1, 1]))).toBe("cuts");
    expect(refused(at([0, 500]))).toBe("cuts");
    expect(refused(at([0, NaN]))).toBe("cuts");
    expect(refused(at([0, 1, 2], [0, 2]))).toBe("cuts");
    expect(withField("cuts", [{ at: 0 }])).toBe("cuts");
  });
  it("takes one hold per cut, each 0 to 2 seconds", () => {
    expect(withField("holds", [0, 0, 0.9])).toBe("holds");
    expect(withField("holds", [0, 0, 2, 0])).toBeNull();
    expect(withField("holds", [0, 0, 2.1, 0])).toBe("holds");
    expect(withField("holds", [0, -0.1, 0, 0])).toBe("holds");
    expect(withField("holds", [0, null, 0, 0])).toBe("holds");
  });
  it("never puts a value in the message", () => {
    for (const over of [{ episode_title: "Secret " + "x".repeat(200) }, { video: "../Secret.mp4" }, { length_label: "Secret" }]) {
      expect(() => validatePromoManifest({ ...promoSample(), ...over })).toThrow(/^(?!.*Secret).*$/s);
    }
  });
});

describe("validateAny", () => {
  it("checks each manifest by its own template's rules", () => {
    expect(validateAny(finished).template).toBe("saffron");
    expect(validateAny(promoSample()).template).toBe("promo");
    expect(() => validateAny({ ...promoSample(), cuts: [] })).toThrow(/"cuts"/);
    expect(() => validateAny({ ...finished, title: 1 })).toThrow(/"title"/);
  });
  it("refuses an unknown template, and something that is no manifest", () => {
    expect(() => validateAny({ ...finished, template: "nope" })).toThrow(/"template"/);
    expect(() => validateAny({ ...finished, template: "toString" })).toThrow(/"template"/);
    expect(() => validateAny(null)).toThrow(/"manifest"/);
  });
});
