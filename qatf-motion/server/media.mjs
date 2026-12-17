// Serves the few files a render in flight has asked Chrome to read, by token.
// Nothing else on disk is reachable here: a token names one resolved file, it is
// random, and it is dropped the moment its render ends.
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

/** @type {Map<string, string>} token -> absolute path */
const files = new Map();

const TYPES = /** @type {Record<string, string>} */ ({
  ".mp4": "video/mp4",
  ".mov": "video/quicktime",
  ".webm": "video/webm",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".png": "image/png",
  ".wav": "audio/wav",
});

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
  "Access-Control-Allow-Headers": "Range",
  "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges",
};

/**
 * A page may read media only if it is served from this machine's loopback:
 * that is Remotion's own bundle server. Any other page is a browser on the host
 * being steered here (a hostile site, or DNS rebinding), and is refused.
 * @param {string | undefined} origin
 */
export const loopbackOrigin = (origin) => {
  if (origin === undefined) return true;
  return /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(origin);
};

/**
 * @param {string} absPath an already-resolved path; the caller owns the root check
 * @returns {string}
 */
export const register = (absPath) => {
  const token = randomBytes(32).toString("hex");
  files.set(token, absPath);
  return token;
};

/** @param {string} token */
export const release = (token) => {
  files.delete(token);
};

/**
 * @param {import("node:http").ServerResponse} res
 * @param {number} status
 * @param {Record<string, string | number>} [headers]
 */
const end = (res, status, headers = {}) => {
  res.writeHead(status, { ...CORS, ...headers });
  res.end();
};

/**
 * One `bytes=` range, or null for "the whole file", or "bad" when it cannot be met.
 * @param {string | undefined} header
 * @param {number} size
 * @returns {[number, number] | null | "bad"}
 */
const parseRange = (header, size) => {
  if (!header) return null;
  const m = /^bytes=(\d*)-(\d*)$/.exec(header.trim());
  if (!m || (m[1] === "" && m[2] === "")) return "bad";
  if (m[1] === "") {
    const n = Number(m[2]);
    if (n === 0 || size === 0) return "bad";
    return [Math.max(0, size - n), size - 1];
  }
  const a = Number(m[1]);
  const b = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  if (a >= size || b < a) return "bad";
  return [a, b];
};

/**
 * Handles every request whose path starts `/media/`. Always answers.
 * @param {import("node:http").IncomingMessage} req
 * @param {import("node:http").ServerResponse} res
 */
export const handle = (req, res) => {
  const name = (req.url ?? "").split("?")[0].slice("/media/".length);
  const file = files.get(name);
  if (!loopbackOrigin(req.headers.origin)) return end(res, 403);
  if (!file) return end(res, 404);
  if (req.method === "OPTIONS") return end(res, 204, { "Access-Control-Max-Age": 600 });
  if (req.method !== "GET" && req.method !== "HEAD") return end(res, 405, { Allow: "GET, HEAD, OPTIONS" });
  /** @type {fs.Stats} */
  let st;
  try {
    st = fs.statSync(file);
  } catch {
    return end(res, 404);
  }
  if (!st.isFile()) return end(res, 404);
  const size = st.size;
  const range = parseRange(req.headers.range, size);
  if (range === "bad") return end(res, 416, { "Content-Range": `bytes */${size}` });
  const [a, b] = range ?? [0, size - 1];
  const headers = {
    ...CORS,
    "Accept-Ranges": "bytes",
    "Content-Type": TYPES[path.extname(file).toLowerCase()] ?? "application/octet-stream",
    "Content-Length": Math.max(0, b - a + 1),
    "Cache-Control": "no-store",
    ...(range ? { "Content-Range": `bytes ${a}-${b}/${size}` } : {}),
  };
  res.writeHead(range ? 206 : 200, headers);
  if (req.method === "HEAD" || size === 0) return void res.end();
  const stream = fs.createReadStream(file, { start: a, end: b });
  stream.on("error", () => res.destroy());
  res.on("close", () => stream.destroy());
  stream.pipe(res);
};
