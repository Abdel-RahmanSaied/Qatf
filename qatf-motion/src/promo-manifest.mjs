// The promo's manifest: one short, joined from several pieces of an episode, that
// sends people to the whole of it. Written by `promo_render.build_manifest`.
// manifest.mjs imports this file and this one imports it back, so nothing of its
// may be used outside a function here.
import { encodingField, isDirection, isObj, ManifestError, MAX_FPS, num, safePath, str, wordsOk } from "./manifest.mjs";

/**
 * @typedef {"rtl" | "ltr"} Direction
 * @typedef {{ at: number, beat: boolean }} Cut one piece: when it starts, and whether it gets the boom
 * @typedef {{
 *   version: 1, template: "promo", fps: number,
 *   video: string, audio: string, output: string, sfx: string, frame: string, thumbnail?: string,
 *   duration: number, words: import("./manifest.mjs").ManifestWord[], timing_source: string,
 *   cuts: Cut[], holds: number[], face: { x: number, y: number, source: string }, direction: Direction,
 *   series: string, hook: string, hook_accent: string, hook_direction: Direction, badge: string,
 *   cta: string, cta_accent: string, episode_title: string, title_direction: Direction,
 *   length_label: string, search: string,
 *   scale: number, codec: "h264" | "h265", crf: number, preset: string,
 *   media?: { video: string, frame: string, thumbnail?: string },
 * }} PromoManifest `duration` is the speech and its holds; the end card comes after it.
 */

/** Seconds. A promo is asked for at 45 at the most, and each hold adds under one. */
const MAX_PROMO = 120;
/** What the API accepts in a plan: a saved one must not be refused only when it is drawn. */
const MAX_CUTS = 14;
const MAX_HOLD = 2;
/** Characters, as the API counts them. `search` is the backend's own label and then the handle or `series`. */
const TEXT_LIMITS = { series: 80, hook: 80, hook_accent: 80, badge: 60, cta: 80, cta_accent: 80, episode_title: 200, search: 120 };
/** `9:03` or `1:02:03`, in any script's digits: `\d` is Unicode in the API's pattern, and ASCII in JavaScript's. */
const LENGTH_LABEL = /^\p{Nd}{1,2}(:\p{Nd}{2}){1,2}$/u;

/** Code points, not UTF-16 units: Python counts an emoji as one. @param {string} s */
const chars = (s) => [...s].length;

/**
 * @param {unknown} x
 * @returns {PromoManifest}
 */
export const validatePromoManifest = (x) => {
  /** @type {(ok: unknown, field: string) => void} */
  const need = (ok, field) => {
    if (!ok) throw new ManifestError(field);
  };
  need(isObj(x), "manifest");
  const m = /** @type {Record<string, any>} */ (x);
  need(m.version === 1, "version");
  need(m.template === "promo", "template");
  for (const f of ["video", "audio", "output", "sfx", "frame"]) need(safePath(m[f]), f);
  need(m.thumbnail === undefined || safePath(m.thumbnail), "thumbnail");
  need(num(m.fps) && m.fps > 0 && m.fps <= MAX_FPS, "fps");
  need(num(m.duration) && m.duration > 0 && m.duration <= MAX_PROMO, "duration");
  const encoding = encodingField(m);
  need(encoding === null, String(encoding));
  need(str(m.timing_source), "timing_source");
  for (const f of ["direction", "hook_direction", "title_direction"]) need(isDirection(m[f]), f);
  for (const [f, max] of Object.entries(TEXT_LIMITS)) need(str(m[f]) && chars(m[f]) <= max, f);
  need(m.length_label === "" || (str(m.length_label) && LENGTH_LABEL.test(m.length_label)), "length_label");
  need(wordsOk(m.words, m.duration), "words");
  need(
    Array.isArray(m.cuts) &&
      m.cuts.length >= 1 &&
      m.cuts.length <= MAX_CUTS &&
      m.cuts.every(
        (c, i) => isObj(c) && num(c.at) && c.at >= 0 && c.at < m.duration && typeof c.beat === "boolean" && (i === 0 || c.at > m.cuts[i - 1].at),
      ) &&
      m.cuts.filter((c) => c.beat).length <= 1,
    "cuts",
  );
  need(
    Array.isArray(m.holds) && m.holds.length === m.cuts.length && m.holds.every((h) => num(h) && h >= 0 && h <= MAX_HOLD),
    "holds",
  );
  need(isObj(m.face) && num(m.face.x) && num(m.face.y), "face");
  need(
    m.media === undefined ||
      (isObj(m.media) && str(m.media.video) && str(m.media.frame) && (m.media.thumbnail === undefined || str(m.media.thumbnail))),
    "media",
  );
  return /** @type {PromoManifest} */ (m);
};
