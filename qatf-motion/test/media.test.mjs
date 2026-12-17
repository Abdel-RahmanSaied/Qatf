import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { handle, register, release } from "../server/media.mjs";

/** @type {import("node:http").Server} */ let server;
/** @type {string} */ let base;
/** @type {string} */ let dir;
/** @type {string} */ let file;
const BODY = "0123456789abcdefghij";

beforeAll(async () => {
  dir = mkdtempSync(join(tmpdir(), "qatf-media-"));
  file = join(dir, "clip.mp4");
  writeFileSync(file, BODY);
  server = createServer((req, res) => handle(req, res));
  await new Promise((ok) => server.listen(0, "127.0.0.1", () => ok(undefined)));
  const addr = /** @type {import("node:net").AddressInfo} */ (server.address());
  base = `http://127.0.0.1:${addr.port}`;
});

afterAll(async () => {
  await new Promise((ok) => server.close(() => ok(undefined)));
  rmSync(dir, { recursive: true, force: true });
});

/**
 * @param {string} path
 * @param {Record<string, string>} [headers]
 * @param {string} [method]
 */
const get = (path, headers = {}, method = "GET") => fetch(base + path, { headers, method });

describe("media route", () => {
  it("serves a registered file by range, then forgets it", async () => {
    const t = register(file);
    const r = await get(`/media/${t}`, { Range: "bytes=0-9" });
    expect(r.status).toBe(206);
    expect(await r.text()).toBe("0123456789");
    expect(r.headers.get("content-range")).toBe(`bytes 0-9/${BODY.length}`);
    expect(r.headers.get("access-control-allow-origin")).toBe("*");
    release(t);
    expect((await get(`/media/${t}`)).status).toBe(404);
  });
  it("refuses an unknown token", async () => {
    expect((await get(`/media/not-a-token`)).status).toBe(404);
    expect((await get(`/media/__proto__`)).status).toBe(404);
    expect((await get(`/media/`)).status).toBe(404);
  });
  it("serves the whole file, open ranges and suffix ranges", async () => {
    const t = register(file);
    const whole = await get(`/media/${t}`);
    expect(whole.status).toBe(200);
    expect(await whole.text()).toBe(BODY);
    expect(whole.headers.get("accept-ranges")).toBe("bytes");
    expect(whole.headers.get("content-type")).toBe("video/mp4");
    expect(await (await get(`/media/${t}`, { Range: "bytes=15-" })).text()).toBe("fghij");
    expect(await (await get(`/media/${t}`, { Range: "bytes=-3" })).text()).toBe("hij");
    expect(await (await get(`/media/${t}`, { Range: "bytes=18-99" })).text()).toBe("ij");
    const bad = await get(`/media/${t}`, { Range: "bytes=50-60" });
    expect(bad.status).toBe(416);
    expect(bad.headers.get("content-range")).toBe(`bytes */${BODY.length}`);
    release(t);
  });
  it("answers a preflight and refuses writes", async () => {
    const t = register(file);
    const pre = await get(`/media/${t}`, {}, "OPTIONS");
    expect(pre.status).toBe(204);
    expect(pre.headers.get("access-control-allow-origin")).toBe("*");
    expect((await get(`/media/${t}`, {}, "DELETE")).status).toBe(405);
    release(t);
  });
  it("refuses a page from anywhere but this machine's loopback", async () => {
    const t = register(file);
    expect((await get(`/media/${t}`, { Origin: "https://evil.example" })).status).toBe(403);
    expect((await get(`/media/${t}`, { Origin: "http://evil.example:3001" })).status).toBe(403);
    expect((await get(`/media/${t}`, { Origin: "null" })).status).toBe(403);
    expect((await get(`/media/${t}`, { Origin: "http://localhost.evil.example" })).status).toBe(403);
    // Remotion's own bundle server: the page Chrome renders is served from loopback.
    expect((await get(`/media/${t}`, { Origin: "http://localhost:3002" })).status).toBe(200);
    expect((await get(`/media/${t}`, { Origin: "http://127.0.0.1:3002" })).status).toBe(200);
    release(t);
  });
  it("issues a fresh, unguessable token per registration", () => {
    const a = register(file);
    const b = register(file);
    expect(a).not.toBe(b);
    expect(a).toMatch(/^[0-9a-f]{64}$/);
    release(a);
    release(b);
  });
});
