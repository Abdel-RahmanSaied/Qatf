// The one document the template, the music composer and the render server share.
// Validation names a FIELD, never a value: a path or a title is caller text.
import { validatePromoManifest } from "./promo-manifest.mjs";

export class ManifestError extends Error {
  /** @param {string} field */
  constructor(field) {
    super(`manifest field "${field}" is missing or breaks its rule`);
    this.name = "ManifestError";
    this.field = field;
  }
}

/**
 * @typedef {{ text: string, start: number, end: number, caption: boolean }} ManifestWord
 * @typedef {{
 *   version: 1, template: "saffron" | "pulse" | "cinema", fps: number,
 *   video: string, audio: string, output: string, last_frame: string, bed: string,
 *   duration: number, words: ManifestWord[], timing_source: string, direction: "rtl" | "ltr",
 *   pauses: [number, number][], face: { x: number, y: number, source: string },
 *   brand_color?: string, brand_logo?: string, brand_font?: "Alexandria" | "Tajawal",
 *   zoom?: "auto" | "off" | "soft" | "bold",
 *   title: string, title_accent: string, title_direction: "rtl" | "ltr", emphasis: { from: number, to: number }[],
 *   end_card?: { label: string, title: string, title_direction: "rtl" | "ltr", handle: string },
 *   scale: number, codec: "h264" | "h265", crf: number, preset: string, music: boolean,
 *   media?: { video: string, last_frame: string },
 * }} Manifest
 * @typedef {Manifest | import("./promo-manifest.mjs").PromoManifest} AnyManifest
 */

export const MAX_FPS = 120;
/** Seconds. Clips are under a minute; ten covers any end card with room to spare. */
const MAX_DURATION = 600;
/** Words, and pauses, in one clip: ten a second for the longest one. Working out the captions goes over them many times. */
const MAX_WORDS = 6000;
/** Big lines in one clip. The backend sends two at most. */
const MAX_PHRASES = 20;
/** Seconds a time may fall outside the clip. The backend clamps to the clip and rounds to a millisecond. */
const TIME_SLACK = 0.01;
export const isObj = (/** @type {unknown} */ x) => typeof x === "object" && x !== null && !Array.isArray(x);
export const num = (/** @type {unknown} */ x) => typeof x === "number" && Number.isFinite(x);
export const str = (/** @type {unknown} */ x) => typeof x === "string";
export const isDirection = (/** @type {unknown} */ x) => x === "rtl" || x === "ltr";

/** Relative, inside the root: no drive, no leading slash, no `..` segment, no NUL. */
export const safePath = (/** @type {unknown} */ p) =>
  str(p) &&
  p !== "" &&
  !String(p).includes("\0") &&
  !/^([a-zA-Z]:|[\\/])/.test(String(p)) &&
  !String(p).split(/[\\/]/).includes("..");

/** The first of the encoder's fields that breaks its rule, or null. @param {Record<string, any>} m */
export const encodingField = (m) => {
  if (!(num(m.scale) && m.scale >= 1 && m.scale <= 2)) return "scale";
  if (!(m.codec === "h264" || m.codec === "h265")) return "codec";
  if (!(num(m.crf) && m.crf >= 0 && m.crf <= 51)) return "crf";
  return str(m.preset) ? null : "preset";
};

const inside = (/** @type {unknown} */ t, /** @type {number} */ duration) =>
  num(t) && Number(t) >= -TIME_SLACK && Number(t) <= duration + TIME_SLACK;

/**
 * Whether these are words of a clip this long, and not too many of them. Their
 * order is not checked: the backend keeps the transcript's, and nothing there sorts it.
 * @param {unknown} words
 * @param {number} duration
 */
export const wordsOk = (words, duration) =>
  Array.isArray(words) &&
  words.length <= MAX_WORDS &&
  words.every(
    (w) => isObj(w) && str(w.text) && inside(w.start, duration) && inside(w.end, duration) && w.end >= w.start && typeof w.caption === "boolean",
  );

/**
 * @param {unknown} x
 * @returns {Manifest}
 */
export const validateManifest = (x) => {
  /** @type {(ok: unknown, field: string) => void} */
  const need = (ok, field) => {
    if (!ok) throw new ManifestError(field);
  };
  need(isObj(x), "manifest");
  const m = /** @type {Record<string, any>} */ (x);
  need(m.version === 1, "version");
  need(m.template === "saffron" || m.template === "pulse" || m.template === "cinema", "template");
  for (const f of ["video", "audio", "output", "last_frame", "bed"]) need(safePath(m[f]), f);
  // Upper bounds keep one request from asking for an endless render.
  need(num(m.fps) && m.fps > 0 && m.fps <= MAX_FPS, "fps");
  need(num(m.duration) && m.duration > 0 && m.duration <= MAX_DURATION, "duration");
  const encoding = encodingField(m);
  need(encoding === null, String(encoding));
  need(typeof m.music === "boolean", "music");
  need(isDirection(m.direction), "direction");
  need(str(m.timing_source), "timing_source");
  need(str(m.title), "title");
  need(m.brand_font === undefined || m.brand_font === "Alexandria" || m.brand_font === "Tajawal", "brand_font");
  need(m.brand_color === undefined || (str(m.brand_color) && /^#[0-9a-f]{6}$/i.test(m.brand_color)), "brand_color");
  need(m.brand_logo === undefined || (str(m.brand_logo) && m.brand_logo.length === 12288 && /^[A-Za-z0-9+/]+$/.test(m.brand_logo)), "brand_logo");
  need(m.zoom === undefined || ["auto", "off", "soft", "bold"].some(z => z === m.zoom), "zoom");
  need(str(m.title_accent), "title_accent");
  need(isDirection(m.title_direction), "title_direction");
  need(wordsOk(m.words, m.duration), "words");
  const inClip = (/** @type {unknown} */ t) => inside(t, m.duration);
  need(
    Array.isArray(m.pauses) &&
      m.pauses.length <= MAX_WORDS &&
      m.pauses.every((p) => Array.isArray(p) && p.length === 2 && inClip(p[0]) && inClip(p[1]) && p[1] >= p[0]),
    "pauses",
  );
  need(isObj(m.face) && num(m.face.x) && num(m.face.y), "face");
  need(
    Array.isArray(m.emphasis) &&
      m.emphasis.length <= MAX_PHRASES &&
      m.emphasis.every(
        (e) => isObj(e) && Number.isInteger(e.from) && Number.isInteger(e.to) && e.from >= 0 && e.from <= e.to && e.to < m.words.length,
      ),
    "emphasis",
  );
  need(
    m.end_card === undefined ||
      (isObj(m.end_card) &&
        str(m.end_card.label) &&
        str(m.end_card.title) &&
        isDirection(m.end_card.title_direction) &&
        str(m.end_card.handle)),
    "end_card",
  );
  need(m.media === undefined || (isObj(m.media) && str(m.media.video) && str(m.media.last_frame)), "media");
  return /** @type {Manifest} */ (m);
};

/**
 * Validate a manifest by the rules of the template it names.
 * @param {unknown} x
 * @returns {AnyManifest}
 */
export const validateAny = (x) =>
  isObj(x) && /** @type {Record<string, unknown>} */ (x).template === "promo" ? validatePromoManifest(x) : validateManifest(x);
