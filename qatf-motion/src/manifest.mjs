// The one document the template, the music composer and the render server share.
// Validation names a FIELD, never a value: a path or a title is caller text.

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
 *   version: 1, template: string, fps: number,
 *   video: string, audio: string, output: string, last_frame: string, bed: string,
 *   duration: number, words: ManifestWord[], timing_source: string, direction: "rtl" | "ltr",
 *   pauses: [number, number][], face: { x: number, y: number, source: string },
 *   title: string, title_accent: string, title_direction: "rtl" | "ltr", emphasis: { from: number, to: number }[],
 *   end_card?: { label: string, title: string, title_direction: "rtl" | "ltr", handle: string },
 *   scale: number, codec: "h264" | "h265", crf: number, preset: string, music: boolean,
 *   media?: { video: string, last_frame: string },
 * }} Manifest
 */

const TEMPLATES = ["saffron"];
const MAX_FPS = 120;
/** Seconds. Clips are under a minute; ten covers any end card with room to spare. */
const MAX_DURATION = 600;
const isObj = (/** @type {unknown} */ x) => typeof x === "object" && x !== null && !Array.isArray(x);
const num = (/** @type {unknown} */ x) => typeof x === "number" && Number.isFinite(x);
const str = (/** @type {unknown} */ x) => typeof x === "string";
const isDirection = (/** @type {unknown} */ x) => x === "rtl" || x === "ltr";

/** Relative, inside the root: no drive, no leading slash, no `..` segment, no NUL. */
const safePath = (/** @type {unknown} */ p) =>
  str(p) &&
  p !== "" &&
  !String(p).includes("\0") &&
  !/^([a-zA-Z]:|[\\/])/.test(String(p)) &&
  !String(p).split(/[\\/]/).includes("..");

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
  need(TEMPLATES.includes(m.template), "template");
  for (const f of ["video", "audio", "output", "last_frame", "bed"]) need(safePath(m[f]), f);
  // Upper bounds keep one request from asking for an endless render.
  need(num(m.fps) && m.fps > 0 && m.fps <= MAX_FPS, "fps");
  need(num(m.duration) && m.duration > 0 && m.duration <= MAX_DURATION, "duration");
  need(num(m.scale) && m.scale >= 1 && m.scale <= 2, "scale");
  need(m.codec === "h264" || m.codec === "h265", "codec");
  need(num(m.crf) && m.crf >= 0 && m.crf <= 51, "crf");
  need(str(m.preset), "preset");
  need(typeof m.music === "boolean", "music");
  need(isDirection(m.direction), "direction");
  need(str(m.timing_source), "timing_source");
  need(str(m.title), "title");
  need(str(m.title_accent), "title_accent");
  need(isDirection(m.title_direction), "title_direction");
  need(
    Array.isArray(m.words) &&
      m.words.every((w) => isObj(w) && str(w.text) && num(w.start) && num(w.end) && w.end >= w.start && typeof w.caption === "boolean"),
    "words",
  );
  need(
    Array.isArray(m.pauses) && m.pauses.every((p) => Array.isArray(p) && p.length === 2 && num(p[0]) && num(p[1]) && p[1] >= p[0]),
    "pauses",
  );
  need(isObj(m.face) && num(m.face.x) && num(m.face.y), "face");
  need(
    Array.isArray(m.emphasis) &&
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
