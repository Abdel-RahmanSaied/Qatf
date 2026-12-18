// Everything the render server decides about a request before Remotion sees it,
// with no environment, no network and no Remotion import, so it can be tested.
// The order inside `prepare` is the boundary: validate, copy, allowlist, then
// resolve every path and check it sits inside the root.
import fs from "node:fs";
import path from "node:path";
import { ManifestError, validateManifest } from "../src/manifest.mjs";
import { PathError, resolveInRoot } from "./paths.mjs";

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
const pick = (m) => ({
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

/** What each written file may be called. The root is shared with the backend's own files. */
const EXTENSIONS = /** @type {const} */ ({ output: ".mp4", bed: ".wav" });
const WRITTEN = /** @type {const} */ (["output", "bed"]);

/**
 * Whether a resolved path may be written as `field`. Checked on the caller's
 * string AND on the resolved path: a link would otherwise give a `.mp4` name a
 * database's body.
 * @param {"output" | "bed"} field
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

/** Inputs must exist; written files need only a parent. */
const PATHS = /** @type {const} */ ([
  ["video", true],
  ["last_frame", true],
  ["audio", false],
  ["output", false],
  ["bed", false],
]);

/**
 * Validate a parsed body and resolve its files under `root`.
 * @param {unknown} raw
 * @param {string} root
 * @returns {{ m: import("../src/manifest.mjs").Manifest, paths: Record<string, string> }}
 * @throws {Refusal}
 */
export const prepare = (raw, root) => {
  /** @type {import("../src/manifest.mjs").Manifest} */
  let m;
  try {
    m = pick(validateManifest(raw));
  } catch (e) {
    if (e instanceof ManifestError) throw invalid(e.field);
    throw e;
  }
  if (!X264_PRESETS.includes(m.preset)) throw invalid("preset");
  for (const field of WRITTEN) {
    if (!extensionOk(field, m[field])) throw invalid(field);
    if (isLinkAt(root, m[field])) throw invalid(field);
  }
  /** @type {Record<string, string>} */
  const paths = {};
  for (const [field, mustExist] of PATHS) {
    try {
      paths[field] = resolveInRoot(root, m[field], { mustExist });
    } catch (e) {
      if (e instanceof PathError) throw invalid(field);
      throw e;
    }
  }
  for (const field of WRITTEN) if (!extensionOk(field, paths[field])) throw invalid(field);
  // A file this render writes may not be one it reads, nor the other file it writes.
  const same = (/** @type {string} */ a, /** @type {string} */ b) => path.relative(a, b) === "";
  for (const field of ["output", "bed"]) {
    const others = ["video", "last_frame", "audio", "output"].filter((f) => f !== field);
    if (others.some((f) => same(paths[field], paths[f]))) throw invalid(field);
  }
  return { m, paths };
};

/** Escape a string for use inside a RegExp. @param {string} s */
const literal = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Remotion's message, minus anything the caller wrote: each resolved and
 * relative path and each served URL becomes its field name, the root becomes
 * <root>, and the free-text fields become their names. First line only, bounded.
 * @param {unknown} err
 * @param {{ root: string, paths: Record<string, string>, m: import("../src/manifest.mjs").Manifest, media: Record<string, string> }} ctx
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
  swaps.push([m.title, "<title>"], [m.title_accent, "<title_accent>"]);
  if (m.end_card) for (const k of /** @type {const} */ (["label", "title", "handle"])) swaps.push([m.end_card[k], `<end_card.${k}>`]);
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
