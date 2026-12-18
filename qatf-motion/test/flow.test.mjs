import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createServer, request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { makeRenderRoute } from "../server/flow.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));
const DEADLINE_MS = 400;

/** @type {string} */ let root;
/** @type {import("node:http").Server} */ let server;
/** @type {number} */ let port;
/** What the fake render does next; each test sets it. */
/** @type {(res: import("node:http").ServerResponse) => Promise<void>} */
let renderImpl = async (res) => void res.end("rendered");
let renders = 0;

const manifest = JSON.stringify({
  ...sample,
  video: "job/prep.mp4",
  last_frame: "job/last.jpg",
  audio: "job/voice.wav",
  output: "job/motion.mp4",
  bed: "job/bed.wav",
});

beforeAll(async () => {
  root = realpathSync(mkdtempSync(join(tmpdir(), "qatf-flow-")));
  mkdirSync(join(root, "job"));
  writeFileSync(join(root, "job/prep.mp4"), "v");
  writeFileSync(join(root, "job/last.jpg"), "j");
  const route = makeRenderRoute({
    root,
    bodyDeadlineMs: DEADLINE_MS,
    maxBody: 64 * 1024,
    render: (res) => {
      renders++;
      return renderImpl(res);
    },
  });
  server = createServer((req, res) => void route(req, res));
  await new Promise((ok) => server.listen(0, "127.0.0.1", () => ok(undefined)));
  port = /** @type {import("node:net").AddressInfo} */ (server.address()).port;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise((ok) => server.close(() => ok(undefined)));
  rmSync(root, { recursive: true, force: true });
});

/**
 * Start a POST. `body` is written in full unless `partial` is given, in which
 * case only that much is sent and the request is left open.
 * @param {{ body?: string, headers?: Record<string, string>, partial?: string }} opts
 */
const post = ({ body = manifest, headers = {}, partial } = {}) => {
  const req = request({
    host: "127.0.0.1",
    port,
    method: "POST",
    path: "/render",
    headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body), ...headers },
  });
  /** @type {Promise<{ status: number, text: string }>} */
  const done = new Promise((ok, fail) => {
    req.on("response", (res) => {
      let text = "";
      res.on("data", (c) => (text += c));
      res.on("end", () => ok({ status: res.statusCode ?? 0, text }));
      res.on("error", () => ok({ status: res.statusCode ?? 0, text }));
    });
    req.on("error", fail);
  });
  if (partial === undefined) req.end(body);
  else req.write(partial);
  return { req, done };
};

/** @returns {{ promise: Promise<void>, resolve: () => void }} */
const deferred = () => {
  /** @type {() => void} */
  let resolve = () => {};
  const promise = new Promise((ok) => (resolve = () => ok(undefined)));
  return { promise, resolve };
};

describe("the render route", () => {
  it("does not hold the lock while a client trickles its body", async () => {
    renderImpl = async (res) => void res.end("rendered");
    const slow = post({ partial: manifest.slice(0, 10) });
    await new Promise((ok) => setTimeout(ok, 50));
    // The slow request has its headers in and its body unfinished: a full one gets through.
    const fast = await post().done;
    expect(fast.status).toBe(200);
    expect(fast.text).toBe("rendered");
    // And the slow one is cut off at the deadline instead of hanging.
    const cut = await slow.done;
    expect(cut.status).toBe(408);
  });
  it("refuses a second render while one is in flight, and frees the lock after", async () => {
    const gate = deferred();
    const entered = deferred();
    renderImpl = async (res) => {
      entered.resolve();
      await gate.promise;
      res.end("rendered");
    };
    const first = post();
    await entered.promise;
    const second = await post().done;
    expect(second.status).toBe(409);
    expect(JSON.parse(second.text)).toEqual({ error: "busy" });
    gate.resolve();
    expect((await first.done).status).toBe(200);
    renderImpl = async (res) => void res.end("rendered");
    expect((await post().done).status).toBe(200);
  });
  it("frees the lock when a render throws", async () => {
    renderImpl = async () => {
      throw new Error("boom");
    };
    expect((await post().done).status).toBe(500);
    renderImpl = async (res) => void res.end("rendered");
    expect((await post().done).status).toBe(200);
  });
  it("answers refusals without rendering", async () => {
    const before = renders;
    expect((await post({ headers: { Origin: "https://evil.example" } }).done).status).toBe(403);
    expect((await post({ headers: { "Content-Type": "text/plain" } }).done).status).toBe(415);
    const bad = await post({ body: JSON.stringify({ ...JSON.parse(manifest), preset: "nope" }) }).done;
    expect(bad.status).toBe(422);
    expect(JSON.parse(bad.text)).toEqual({ error: "invalid manifest", field: "preset" });
    expect((await post({ body: "{not json" }).done).status).toBe(422);
    expect((await post({ body: "x".repeat(70 * 1024) }).done).status).toBe(413);
    expect(renders).toBe(before);
  });
});
