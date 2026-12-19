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
import { makeRenderRoute } from "./server/flow.mjs";
import { discard, scrub, snapshot } from "./server/request.mjs";
import { phraseOutcomes } from "./src/schedule.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BUNDLE = path.join(HERE, "build");
const MAX_BODY = 4 * 1024 * 1024;
const PROGRESS_EVERY_MS = 250;
const BODY_DEADLINE_MS = 10_000;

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

/**
 * One render, start to finish, for a request server/flow.mjs has already read,
 * validated and resolved, and with the one-at-a-time lock held.
 * @param {http.ServerResponse} res
 * @param {ReturnType<typeof import("./server/request.mjs").prepare>} prepared
 */
const render = async (res, prepared) => {
  const { m, paths } = prepared;

  // 3. register what Chrome reads; `media` is always ours, never the request's.
  const tokens = [register(paths.video), register(paths.last_frame)];
  const base = `http://127.0.0.1:${PORT}/media/`;
  const media = { video: base + tokens[0], last_frame: base + tokens[1] };
  const manifest = { ...m, media };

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

  const written = snapshot([paths.output, paths.bed]);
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
    send({ type: "done", video: m.output, bed: m.music ? m.bed : null, phrases: phraseOutcomes(m) });
    console.log(`render done in ${((Date.now() - started) / 1000).toFixed(1)}s`);
  } catch (e) {
    finished = true;
    // Never leave half a clip where a later step could ship it.
    discard(written);
    const message = scrub(e, { root: ROOT, paths, m, media });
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

/** One render at a time: the backend runs one worker, and Chrome takes every core. */
const renderRoute = makeRenderRoute({ root: ROOT, maxBody: MAX_BODY, bodyDeadlineMs: BODY_DEADLINE_MS, render });

const server = http.createServer((req, res) => {
  const url = (req.url ?? "").split("?")[0];
  if (url.startsWith("/media/")) return serveMedia(req, res);
  if (url === "/healthz" && req.method === "GET") {
    return health.ready ? json(res, 200, { ready: true, version: VERSION }) : json(res, 503, health);
  }
  if (url === "/render" && req.method === "POST") return void renderRoute(req, res);
  json(res, 404, { error: "not found" });
});

// Bounds on receiving a request, never on streaming a render back.
server.headersTimeout = 10_000;
server.requestTimeout = 30_000;

server.listen(PORT, HOST, () => {
  console.log(`qatf-motion ${VERSION} listening on ${HOST}:${PORT}`);
  checkReady().then(() => console.log(health.ready ? "ready" : `not ready: ${health.reason}`));
});
