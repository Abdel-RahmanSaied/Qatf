// The render server: one POST /render per finished clip, streamed back as
// newline-delimited JSON. A NEW TRUST BOUNDARY: it reads and writes files a
// request names. Every one is resolved and checked against MOTION_ROOT, which
// comes from this process's environment and never from a request.
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ensureBrowser, makeCancelSignal, renderMedia, selectComposition } from "@remotion/renderer";
import { VERSION } from "remotion/version";
import { composeBed, writeWav } from "./music/compose.mjs";
import { handle as serveMedia, register, release } from "./server/media.mjs";
import { PathError, resolveInRoot } from "./server/paths.mjs";
import { ManifestError, validateManifest } from "./src/manifest.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BUNDLE = path.join(HERE, "build");
const MAX_BODY = 4 * 1024 * 1024;
const PROGRESS_EVERY_MS = 250;
const X264_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"];

if (!process.env.MOTION_ROOT) {
  console.error("qatf-motion: MOTION_ROOT is not set; it must name the data root this service may read and write");
  process.exit(1);
}
/** @type {string} */
let ROOT;
try {
  ROOT = fs.realpathSync(process.env.MOTION_ROOT);
  if (!fs.statSync(ROOT).isDirectory()) throw new Error("not a directory");
} catch {
  console.error("qatf-motion: MOTION_ROOT does not name an existing directory");
  process.exit(1);
}
const PORT = Number(process.env.PORT ?? 3001);
// Loopback unless told otherwise: the service has no auth. Docker sets 0.0.0.0
// and relies on publishing no port.
const HOST = process.env.MOTION_HOST ?? "127.0.0.1";
const GL = /** @type {import("@remotion/renderer").ChromiumOptions["gl"]} */ (process.env.MOTION_GL ?? "swangle");
// Unset or empty means no key: no usage report, rendering stays offline.
const LICENSE_KEY = process.env.REMOTION_LICENSE_KEY || null;

/** @type {{ ready: true } | { ready: false, reason: string }} */
let health = { ready: false, reason: "starting" };

const checkReady = async () => {
  if (!fs.existsSync(path.join(BUNDLE, "index.html"))) {
    health = { ready: false, reason: "bundle missing: run npm run build" };
    return;
  }
  try {
    const b = await ensureBrowser({ logLevel: "error" });
    health =
      b.type === "local-puppeteer-browser" || b.type === "user-defined-path"
        ? { ready: true }
        : { ready: false, reason: `chrome not usable (${b.type})` };
  } catch (e) {
    health = { ready: false, reason: `chrome not usable: ${e instanceof Error ? e.message.split("\n")[0] : "unknown"}` };
  }
};

/**
 * @param {http.ServerResponse} res
 * @param {number} status
 * @param {unknown} body
 */
const json = (res, status, body) => {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
};

/** @param {http.ServerResponse} res @param {string} field */
const refuse = (res, field) => json(res, 422, { error: "invalid manifest", field });

/**
 * @param {http.IncomingMessage} req
 * @returns {Promise<string | null>} null when the body is too large
 */
const readBody = (req) =>
  new Promise((ok, fail) => {
    /** @type {Buffer[]} */
    const parts = [];
    let n = 0;
    let over = false;
    req.on("data", (/** @type {Buffer} */ c) => {
      n += c.length;
      if (n > MAX_BODY) over = true;
      else parts.push(c);
    });
    req.on("end", () => ok(over ? null : Buffer.concat(parts).toString("utf8")));
    req.on("error", fail);
  });

/**
 * Copy only the fields the template reads, from a manifest that has already
 * passed validation. Anything else the request carried, `media` included, is
 * dropped here and never reaches Chrome.
 * @param {import("./src/manifest.mjs").Manifest} m
 * @returns {import("./src/manifest.mjs").Manifest}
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
  emphasis: m.emphasis.map((e) => ({ from: e.from, to: e.to })),
  ...(m.end_card ? { end_card: { label: m.end_card.label, title: m.end_card.title, handle: m.end_card.handle } } : {}),
  scale: m.scale,
  codec: m.codec,
  crf: m.crf,
  preset: m.preset,
  music: m.music,
});

/** Escape a string for use inside a RegExp. @param {string} s */
const literal = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/**
 * Remotion's message, minus anything the caller wrote: each resolved and
 * relative path and each served URL becomes its field name, the root becomes <root>, and the
 * free-text fields become their names. First line only, bounded.
 * @param {unknown} err
 * @param {Record<string, string>} paths field -> resolved absolute path
 * @param {import("./src/manifest.mjs").Manifest} m
 * @param {Record<string, string>} media field -> the served URL that stands for it
 */
const scrub = (err, paths, m, media) => {
  let msg = (err instanceof Error ? err.message : String(err)).split("\n")[0];
  /** @type {[string, string][]} */
  const swaps = [];
  for (const [field, abs] of Object.entries(paths)) {
    swaps.push([abs, `<${field}>`], [abs.replaceAll("\\", "/"), `<${field}>`]);
    const rel = /** @type {Record<string, unknown>} */ (m)[field];
    if (typeof rel === "string") swaps.push([rel, `<${field}>`], [rel.replaceAll("\\", "/"), `<${field}>`]);
  }
  for (const [field, url] of Object.entries(media)) swaps.push([url, `<${field}>`]);
  swaps.push([ROOT, "<root>"], [ROOT.replaceAll("\\", "/"), "<root>"]);
  swaps.push([m.title, "<title>"], [m.title_accent, "<title_accent>"]);
  if (m.end_card) for (const k of /** @type {const} */ (["label", "title", "handle"])) swaps.push([m.end_card[k], `<end_card.${k}>`]);
  for (const w of m.words) if (w.text.trim().length >= 3) swaps.push([w.text, "<word>"]);
  // Longest first, so a path is replaced whole before any piece of it.
  swaps.sort((a, b) => b[0].length - a[0].length);
  for (const [from, to] of swaps) if (from) msg = msg.replace(new RegExp(literal(from), "gi"), to);
  return msg.length > 500 ? msg.slice(0, 500) + "..." : msg;
};

/**
 * @param {http.IncomingMessage} req
 * @param {http.ServerResponse} res
 */
const render = async (req, res) => {
  const body = await readBody(req);
  if (body === null) return json(res, 413, { error: "manifest too large" });
  /** @type {unknown} */
  let raw;
  try {
    raw = JSON.parse(body);
  } catch {
    return refuse(res, "manifest");
  }

  // 1. validate, then copy what is needed: the request object is not used again.
  /** @type {import("./src/manifest.mjs").Manifest} */
  let m;
  try {
    m = pick(validateManifest(raw));
  } catch (e) {
    if (e instanceof ManifestError) return refuse(res, e.field);
    throw e;
  }
  if (!X264_PRESETS.includes(m.preset)) return refuse(res, "preset");

  // 2. resolve every path, then check it sits inside the root.
  /** @type {Record<string, string>} */
  const paths = {};
  for (const [field, mustExist] of /** @type {const} */ ([
    ["video", true],
    ["last_frame", true],
    ["audio", false],
    ["output", false],
    ["bed", false],
  ])) {
    try {
      paths[field] = resolveInRoot(ROOT, m[field], { mustExist });
    } catch (e) {
      if (e instanceof PathError) return refuse(res, field);
      throw e;
    }
  }
  // A file this render writes may not be one it reads, nor the other file it writes.
  const same = (/** @type {string} */ a, /** @type {string} */ b) => path.relative(a, b) === "";
  for (const field of ["output", "bed"]) {
    const others = ["video", "last_frame", "audio", "output"].filter((f) => f !== field);
    if (others.some((f) => same(paths[field], paths[f]))) return refuse(res, field);
  }

  // 3. register what Chrome reads; `media` is always ours, never the request's.
  const tokens = [register(paths.video), register(paths.last_frame)];
  const base = `http://127.0.0.1:${PORT}/media/`;
  const manifest = { ...m, media: { video: base + tokens[0], last_frame: base + tokens[1] } };

  const { cancelSignal, cancel } = makeCancelSignal();
  let finished = false;
  // `res` close, not `req` close: since Node 16 a request emits "close" as soon
  // as its body has been read, which would cancel every render at once.
  res.on("close", () => {
    if (!finished) cancel();
  });
  res.writeHead(200, { "Content-Type": "application/x-ndjson", "Cache-Control": "no-store" });
  /** @param {object} line */
  const send = (line) => {
    if (!res.writableEnded && !res.destroyed) res.write(JSON.stringify(line) + "\n");
  };

  const started = Date.now();
  try {
    const inputProps = { manifest };
    const chromiumOptions = { gl: GL };
    // 4. the composition's fps and length come from the manifest via calculateMetadata.
    const composition = await selectComposition({
      serveUrl: BUNDLE,
      id: "Finished",
      inputProps,
      chromiumOptions,
      cancelSignal,
      logLevel: "error",
    });
    // 5. render. x264Preset exists for H.264 only; Remotion has none for H.265.
    let lastSent = 0;
    await renderMedia({
      serveUrl: BUNDLE,
      composition,
      inputProps,
      codec: m.codec,
      crf: m.crf,
      scale: m.scale,
      colorSpace: "bt709",
      muted: true,
      overwrite: true,
      outputLocation: paths.output,
      cancelSignal,
      chromiumOptions,
      licenseKey: LICENSE_KEY,
      logLevel: "error",
      ...(m.codec === "h264" ? { x264Preset: /** @type {import("@remotion/renderer").X264Preset} */ (m.preset) } : {}),
      onProgress: ({ renderedFrames }) => {
        const now = Date.now();
        if (now - lastSent < PROGRESS_EVERY_MS) return;
        lastSent = now;
        send({ type: "progress", seconds: renderedFrames / composition.fps });
      },
    });
    // 6. the bed, only when asked for.
    if (m.music) writeWav(paths.bed, composeBed(m));
    // 7. done. The paths go back exactly as the caller sent them: relative to the root.
    finished = true;
    send({ type: "done", video: m.output, bed: m.music ? m.bed : null });
    console.log(`render done in ${((Date.now() - started) / 1000).toFixed(1)}s`);
  } catch (e) {
    finished = true;
    const message = scrub(e, paths, m, manifest.media);
    if (res.destroyed || !res.writable) console.log(`render cancelled: ${message}`);
    else {
      console.error(`render failed: ${message}`);
      send({ type: "error", message });
    }
  } finally {
    for (const t of tokens) release(t);
    res.end();
  }
};

const server = http.createServer((req, res) => {
  const url = (req.url ?? "").split("?")[0];
  if (url.startsWith("/media/")) return serveMedia(req, res);
  if (url === "/healthz" && req.method === "GET") {
    return health.ready ? json(res, 200, { ready: true, version: VERSION }) : json(res, 503, health);
  }
  if (url === "/render" && req.method === "POST") {
    render(req, res).catch(() => {
      // Never a value in the answer: something unplanned went wrong before streaming.
      if (!res.headersSent) json(res, 500, { error: "internal error" });
      else res.end();
    });
    return;
  }
  json(res, 404, { error: "not found" });
});

server.listen(PORT, HOST, () => {
  console.log(`qatf-motion ${VERSION} listening on ${HOST}:${PORT}`);
  checkReady().then(() => console.log(health.ready ? "ready" : `not ready: ${health.reason}`));
});
