// Everything the render server decides about a request before Remotion sees it,
// with no environment, no network and no Remotion import, so it can be tested.
// The order inside `prepare` is the boundary: validate, copy, allowlist, then
// resolve every path and check it sits inside the root.
import fs from "node:fs";
import path from "node:path";
import { ManifestError, validateAny } from "../src/manifest.mjs";
import { PathError, resolveInRoot } from "./paths.mjs";

/** @typedef {import("../src/manifest.mjs").AnyManifest} AnyManifest */

/** The composition that draws each template. */
export const COMPOSITIONS = /** @type {const} */ ({
  saffron: "Finished", pulse: "Pulse", cinema: "Cinema", promo: "Promo",
});

export const X264_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"];

/** What a refused request is answered with. Never carries a caller's value. */
export class Refusal extends Error {
  /**
   * @param {number} status
   * @param {Record<string, string>} body
   */
  constructor(status, body) {
    super(body.error);
    this.name = "Refusal";
    this.status = status;
    this.body = body;
  }
}

/** @param {string} field */
const invalid = (field) => new Refusal(422, { error: "invalid manifest", field });

/**
 * The checks that come before the body is read. Origin first: a browser always
 * sends one on a cross-origin POST, and the backend's client never does, so a
 * request carrying one is a page on this host being steered here.
 * @param {import("node:http").IncomingHttpHeaders} headers
 * @returns {Refusal | null}
 */
export const guard = (headers) => {
  if (headers.origin !== undefined) return new Refusal(403, { error: "browser requests are refused" });
  const type = String(headers["content-type"] ?? "").split(";")[0].trim().toLowerCase();
  if (type !== "application/json") return new Refusal(415, { error: "content type must be application/json" });
  return null;
};

/**
 * Copy only the fields the template reads, from a manifest that has already
 * passed validation. Anything else the request carried, `media` included, is
 * dropped here and never reaches Chrome.
 * @param {import("../src/manifest.mjs").Manifest} m
 * @returns {import("../src/manifest.mjs").Manifest}
 */
const pickFinished = (m) => ({
  version: m.version,
  template: m.template,
  fps: m.fps,
  video: m.video,
  audio: m.audio,
  output: m.output,
  last_frame: m.last_frame,
  bed: m.bed,
  duration: m.duration,
  words: m.words.map((w) => ({ text: w.text, start: w.start, end: w.end, caption: w.caption })),
  timing_source: m.timing_source,
  direction: m.direction,
  pauses: m.pauses.map(([a, b]) => /** @type {[number, number]} */ ([a, b])),
  face: { x: m.face.x, y: m.face.y, source: String(m.face.source ?? "") },
  title: m.title,
  title_accent: m.title_accent,
  title_direction: m.title_direction,
  emphasis: m.emphasis.map((e) => ({ from: e.from, to: e.to })),
  ...(m.end_card
    ? {
        end_card: {
          label: m.end_card.label,
          title: m.end_card.title,
          title_direction: m.end_card.title_direction,
          handle: m.end_card.handle,
        },
      }
    : {}),
  scale: m.scale,
  codec: m.codec,
  crf: m.crf,
  preset: m.preset,
  music: m.music,
});

/**
 * The same for a promo.
 * @param {import("../src/promo-manifest.mjs").PromoManifest} m
 * @returns {import("../src/promo-manifest.mjs").PromoManifest}
 */
const pickPromo = (m) => ({
  version: m.version,
  template: m.template,
  fps: m.fps,
  video: m.video,
  audio: m.audio,
  output: m.output,
  sfx: m.sfx,
  frame: m.frame,
  ...(m.thumbnail === undefined ? {} : { thumbnail: m.thumbnail }),
  duration: m.duration,
  words: m.words.map((w) => ({ text: w.text, start: w.start, end: w.end, caption: w.caption })),
  timing_source: m.timing_source,
  cuts: m.cuts.map((c) => ({ at: c.at, beat: c.beat })),
  holds: [...m.holds],
  face: { x: m.face.x, y: m.face.y, source: String(m.face.source ?? "") },
  direction: m.direction,
  series: m.series,
  hook: m.hook,
  hook_accent: m.hook_accent,
  hook_direction: m.hook_direction,
  badge: m.badge,
  cta: m.cta,
  cta_accent: m.cta_accent,
  episode_title: m.episode_title,
  title_direction: m.title_direction,
  length_label: m.length_label,
  search: m.search,
  scale: m.scale,
  codec: m.codec,
  crf: m.crf,
  preset: m.preset,
});

/** What each written file may be called. The root is shared with the backend's own files. */
const EXTENSIONS = /** @type {const} */ ({ output: ".mp4", bed: ".wav", sfx: ".wav" });
/** @typedef {keyof typeof EXTENSIONS} Written */

/**
 * Whether a resolved path may be written as `field`. Checked on the caller's
 * string AND on the resolved path: a link would otherwise give a `.mp4` name a
 * database's body.
 * @param {Written} field
 * @param {string} p
 */
export const extensionOk = (field, p) => p.toLowerCase().endsWith(EXTENSIONS[field]);

/**
 * Whether the name itself is a symbolic link or a junction. A written file is
 * never reached through one, even one that stays inside the root: writing (and
 * on failure, removing) follows the link to whatever it names.
 * @param {string} root
 * @param {string} rel
 */
export const isLinkAt = (root, rel) => {
  try {
    return fs.lstatSync(path.resolve(fs.realpathSync(root), rel)).isSymbolicLink();
  } catch {
    return false;
  }
};

/** @type {{ served: string[], read: string[], written: Written[] }} */
const CLIP_FILES = { served: ["video", "last_frame"], read: ["audio"], written: ["output", "bed"] };

/**
 * The files of each template's manifest. `served`: Chrome reads them, so they must
 * exist. `read`: the backend's own, named here only so that nothing is written over
 * them. `written`: they need only a parent. `optional`: may be left out.
 * @type {Record<AnyManifest["template"], { served: string[], read: string[], written: Written[], optional?: string }>}
 */
const FILES = {
  saffron: CLIP_FILES,
  pulse: CLIP_FILES,
  cinema: CLIP_FILES,
  promo: { served: ["video", "frame", "thumbnail"], read: ["audio"], written: ["output", "sfx"], optional: "thumbnail" },
};

/**
 * What a render hands to Chrome and what it writes, for a request already prepared.
 * @param {AnyManifest} m
 * @param {Record<string, string>} paths
 * @returns {{ served: string[], written: string[] }} `served`: field names. `written`: resolved paths.
 */
export const filesOf = (m, paths) => {
  const { served, written } = FILES[m.template];
  return { served: served.filter((f) => f in paths), written: written.map((f) => paths[f]) };
};

/**
 * Validate a parsed body and resolve its files under `root`.
 * @param {unknown} raw
 * @param {string} root
 * @returns {{ m: AnyManifest, paths: Record<string, string> }}
 * @throws {Refusal}
 */
export const prepare = (raw, root) => {
  /** @type {AnyManifest} */
  let m;
  try {
    const valid = validateAny(raw);
    m = valid.template === "promo" ? pickPromo(valid) : pickFinished(valid);
  } catch (e) {
    if (e instanceof ManifestError) throw invalid(e.field);
    throw e;
  }
  if (!X264_PRESETS.includes(m.preset)) throw invalid("preset");
  const named = /** @type {Record<string, any>} */ (m);
  const { served, read, written, optional } = FILES[m.template];
  for (const field of written) {
    if (!extensionOk(field, named[field])) throw invalid(field);
    if (isLinkAt(root, named[field])) throw invalid(field);
  }
  /** @type {Record<string, string>} */
  const paths = {};
  for (const field of [...served, ...read, ...written]) {
    if (field === optional && named[field] === undefined) continue;
    try {
      paths[field] = resolveInRoot(root, named[field], { mustExist: served.includes(field) });
    } catch (e) {
      if (e instanceof PathError) throw invalid(field);
      throw e;
    }
  }
  for (const field of written) if (!extensionOk(field, paths[field])) throw invalid(field);
  // A file this render writes may not be one it reads, nor the other file it writes.
  const same = (/** @type {string} */ a, /** @type {string} */ b) => path.relative(a, b) === "";
  written.forEach((field, i) => {
    const others = [...served, ...read, ...written.slice(0, i)].filter((f) => f in paths);
    if (others.some((f) => same(paths[field], paths[f]))) throw invalid(field);
  });
  return { m, paths };
};

/**
 * The texts a person or a model wrote, by the name to show in place of each.
 * @param {AnyManifest} m
 * @returns {[string, string][]}
 */
const freeText = (m) => {
  if (m.template === "promo") {
    const fields = /** @type {const} */ ([
      "series", "hook", "hook_accent", "badge", "cta", "cta_accent", "episode_title", "length_label", "search",
    ]);
    return fields.map((f) => [m[f], `<${f}>`]);
  }
  /** @type {[string, string][]} */
  const texts = [[m.title, "<title>"], [m.title_accent, "<title_accent>"]];
  if (m.end_card) for (const k of /** @type {const} */ (["label", "title", "handle"])) texts.push([m.end_card[k], `<end_card.${k}>`]);
  return texts;
};

/** Escape a string for use inside a RegExp. @param {string} s */
const literal = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Remotion's message, minus anything the caller wrote: each resolved and
 * relative path and each served URL becomes its field name, the root becomes
 * <root>, and the free-text fields become their names. First line only, bounded.
 * @param {unknown} err
 * @param {{ root: string, paths: Record<string, string>, m: AnyManifest, media: Record<string, string> }} ctx
 */
export const scrub = (err, { root, paths, m, media }) => {
  let msg = (err instanceof Error ? err.message : String(err)).split("\n")[0];
  /** @type {[string, string][]} */
  const swaps = [];
  /** @param {string} s @param {string} to */
  const both = (s, to) => swaps.push([s, to], [s.replaceAll("\\", "/"), to]);
  for (const [field, abs] of Object.entries(paths)) {
    both(abs, `<${field}>`);
    const rel = /** @type {Record<string, unknown>} */ (m)[field];
    if (typeof rel === "string") both(rel, `<${field}>`);
  }
  for (const [field, url] of Object.entries(media)) swaps.push([url, `<${field}>`]);
  both(root, "<root>");
  swaps.push(...freeText(m));
  for (const w of m.words) if (w.text.trim().length >= 3) swaps.push([w.text, "<word>"]);
  // Longest first, so a path is replaced whole before any piece of it.
  swaps.sort((a, b) => b[0].length - a[0].length);
  for (const [from, to] of swaps) if (from) msg = msg.replace(new RegExp(literal(from), "gi"), to);
  return msg.length > 500 ? msg.slice(0, 500) + "..." : msg;
};

/**
 * @typedef {{ file: string, before: { size: number, mtimeMs: number } | null }} Snap
 * @param {string} file
 */
const stamp = (file) => {
  try {
    const st = fs.statSync(file);
    return { size: st.size, mtimeMs: st.mtimeMs };
  } catch {
    return null;
  }
};

/**
 * Remember what the files a render will write looked like before it started.
 * @param {string[]} files
 * @returns {Snap[]}
 */
export const snapshot = (files) => files.map((file) => ({ file, before: stamp(file) }));

/**
 * After a failed or cancelled render: remove each file this request wrote, so a
 * later step can never ship half a clip. Best effort; a file it did not touch stays.
 * @param {Snap[]} snaps
 */
export const discard = (snaps) => {
  for (const { file, before } of snaps) {
    const now = stamp(file);
    if (!now) continue;
    if (before && now.size === before.size && now.mtimeMs === before.mtimeMs) continue;
    try {
      fs.rmSync(file, { force: true });
    } catch {
      // ignored: nothing better to do, and the render has already failed
    }
  }
};
