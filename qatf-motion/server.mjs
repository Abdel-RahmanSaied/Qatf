// The render server: one POST /render per finished clip, streamed back as
// newline-delimited JSON. A NEW TRUST BOUNDARY: it reads and writes files a
// request names. Every one is resolved and checked against MOTION_ROOT, which
// comes from this process's environment and never from a request.
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ensureBrowser, makeCancelSignal, openBrowser, renderMedia, selectComposition } from "@remotion/renderer";
import { VERSION } from "remotion/version";
import { composeBed, writeWav } from "./music/compose.mjs";
import { composeSfx } from "./music/sfx.mjs";
import { handle as serveMedia, register, release } from "./server/media.mjs";
import { makeRenderRoute } from "./server/flow.mjs";
import { drawsInSoftware, gpuSettings, nvencOptions } from "./server/gpu.mjs";
import { COMPOSITIONS, discard, filesOf, scrub, snapshot } from "./server/request.mjs";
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
/** @typedef {import("@remotion/renderer").ChromiumOptions["gl"]} Gl */
const { gpu: GPU, gl, concurrency: CONCURRENCY } = gpuSettings(process.env);
const GL = /** @type {Gl} */ (gl);
// Unset or empty means no key: no usage report, rendering stays offline.
const LICENSE_KEY = process.env.REMOTION_LICENSE_KEY || null;

/** @type {{ ready: true, renderer: string } | { ready: false, reason: string }} */
let health = { ready: false, reason: "starting" };

/** What Chrome really draws with: a driver that cannot load falls back in silence. */
const rendererName = async () => {
  const browser = await openBrowser("chrome", { chromiumOptions: { gl: GL }, logLevel: "error" });
  try {
    const page = await browser.newPage({
      context: () => null, logLevel: "error", indent: false, pageIndex: 0, onBrowserLog: null, onLog: () => {},
    });
    const name = await page.evaluateHandle(() => {
      const ctx = document.createElement("canvas").getContext("webgl2");
      if (!ctx) return "no webgl";
      const info = ctx.getExtension("WEBGL_debug_renderer_info");
      return ctx.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : ctx.RENDERER);
    });
    return name.toString().replace(/^JSHandle:/, "");
  } finally {
    await browser.close({ silent: true });
  }
};

const checkReady = async () => {
  if (!fs.existsSync(path.join(BUNDLE, "index.html"))) {
    health = { ready: false, reason: "bundle missing: run npm run build" };
    return;
  }
  try {
    const b = await ensureBrowser({ logLevel: "error" });
    if (b.type !== "local-puppeteer-browser" && b.type !== "user-defined-path") {
      health = { ready: false, reason: `chrome not usable (${b.type})` };
      return;
    }
    const renderer = await rendererName();
    console.log(`drawing with: ${renderer}`);
    if (GPU && drawsInSoftware(renderer)) console.error("MOTION_GPU is set, but Chrome cannot use the graphics card: clips will be slow");
    health = { ready: true, renderer };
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
 * Write a drawn render's sound, and say what the `done` line carries. The paths go
 * back exactly as the caller sent them: relative to the root.
 * @param {ReturnType<typeof import("./server/request.mjs").prepare>} prepared
 */
const finish = ({ m, paths }) => {
  if (m.template === "promo") {
    writeWav(paths.sfx, composeSfx(m));
    // `phrases` and `bed` have nothing to say here, but the client reads them on every done line.
    return { type: "done", video: m.output, bed: null, phrases: [], sfx: m.sfx };
  }
  // The bed, only when asked for.
  if (m.music) writeWav(paths.bed, composeBed(m));
  return { type: "done", video: m.output, bed: m.music ? m.bed : null, phrases: phraseOutcomes(m) };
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
  const { served, written: writes } = filesOf(m, paths);
  const tokens = served.map((field) => register(paths[field]));
  const media = Object.fromEntries(served.map((field, i) => [field, `http://127.0.0.1:${PORT}/media/${tokens[i]}`]));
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

  const written = snapshot(writes);
  const started = Date.now();
  try {
    const inputProps = { manifest };
    /** Steps 4 and 5, on the graphics card or in software. @param {boolean} gpu */
    const draw = async (gpu) => {
      const chromiumOptions = { gl: gpu || !GPU ? GL : /** @type {Gl} */ ("swangle") };
      // 4. the composition's fps and length come from the manifest via calculateMetadata.
      const composition = await selectComposition({
        serveUrl: BUNDLE,
        id: COMPOSITIONS[m.template],
        inputProps,
        chromiumOptions,
        cancelSignal,
        logLevel: "error",
      });
      // 5. render. x264Preset exists for H.264 only; Remotion has none for H.265.
      const software = m.codec === "h264"
        ? { crf: m.crf, x264Preset: /** @type {import("@remotion/renderer").X264Preset} */ (m.preset) }
        : { crf: m.crf };
      let lastSent = 0;
      await renderMedia({
        serveUrl: BUNDLE,
        composition,
        inputProps,
        codec: m.codec,
        scale: m.scale,
        colorSpace: "bt709",
        muted: true,
        overwrite: true,
        outputLocation: paths.output,
        cancelSignal,
        chromiumOptions,
        concurrency: CONCURRENCY,
        licenseKey: LICENSE_KEY,
        logLevel: "error",
        ...(gpu ? nvencOptions(m.crf) : software),
        onProgress: ({ renderedFrames }) => {
          const now = Date.now();
          if (now - lastSent < PROGRESS_EVERY_MS) return;
          lastSent = now;
          send({ type: "progress", seconds: renderedFrames / composition.fps });
        },
      });
    };
    try {
      await draw(GPU);
    } catch (e) {
      // A card that is full fails here, after it was fine at startup. The same
      // clip in software is slow but has the look that was asked for.
      if (!GPU || res.destroyed || !res.writable) throw e;
      console.error(`render failed on the graphics card, drawing in software: ${scrub(e, { root: ROOT, paths, m, media })}`);
      await draw(false);
    }
    // 6. the sound. 7. done.
    const done = finish(prepared);
    finished = true;
    send(done);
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
    return health.ready ? json(res, 200, { ready: true, version: VERSION, renderer: health.renderer }) : json(res, 503, health);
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
