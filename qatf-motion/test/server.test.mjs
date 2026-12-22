// The whole server, with only Remotion faked: a request goes in over HTTP, Chrome's
// part reads what it was given through /media, and the answer is read off the stream.
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promoSample } from "./promo-sample.mjs";

/** @type {{ id: string, manifest: any, served: Record<string, string> }[]} */
const drawn = [];
let failWith = "";

vi.mock("@remotion/renderer", () => ({
  ensureBrowser: async () => ({ type: "none" }),
  openBrowser: async () => null,
  makeCancelSignal: () => ({ cancelSignal: () => {}, cancel: () => {} }),
  selectComposition: async (/** @type {any} */ { id, inputProps }) => {
    /** @type {Record<string, string>} */
    const served = {};
    for (const [field, url] of Object.entries(inputProps.manifest.media)) served[field] = await (await fetch(String(url))).text();
    drawn.push({ id, manifest: inputProps.manifest, served });
    return { fps: inputProps.manifest.fps };
  },
  renderMedia: async (/** @type {any} */ { outputLocation, onProgress }) => {
    writeFileSync(outputLocation, "drawn");
    onProgress({ renderedFrames: 30 });
    if (failWith) throw new Error(failWith);
  },
}));

const finished = {
  ...JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8")),
  video: "job/prep.mp4", last_frame: "job/last.jpg", audio: "job/voice.wav", output: "job/motion.mp4", bed: "job/bed.wav",
};
/** @type {string} */ let root;
/** @type {string} */ let url;

const freePort = () =>
  new Promise((/** @type {(port: number) => void} */ ok) => {
    const s = createServer().listen(0, "127.0.0.1", () => {
      const { port } = /** @type {import("node:net").AddressInfo} */ (s.address());
      s.close(() => ok(port));
    });
  });

beforeAll(async () => {
  root = realpathSync(mkdtempSync(join(tmpdir(), "qatf-server-")));
  mkdirSync(join(root, "job/promo"), { recursive: true });
  for (const [name, body] of Object.entries({
    "job/prep.mp4": "clip", "job/last.jpg": "last", "job/promo/video.mp4": "joined", "job/promo/first.jpg": "first", "job/promo/thumb.jpg": "thumb",
  })) writeFileSync(join(root, name), body);
  const port = await freePort();
  Object.assign(process.env, { MOTION_ROOT: root, PORT: String(port), MOTION_HOST: "127.0.0.1", MOTION_GPU: "" });
  url = `http://127.0.0.1:${port}`;
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
  await import("../server.mjs");
  await vi.waitFor(async () => expect((await fetch(`${url}/healthz`)).status).toBe(503));
});
afterAll(() => rmSync(root, { recursive: true, force: true }));

/** The lines a render answers with, as they were sent. @param {unknown} manifest */
const render = async (manifest) => {
  const res = await fetch(`${url}/render`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(manifest) });
  return (await res.text()).trim().split("\n");
};

describe("a Finished clip", () => {
  it.each([["saffron", "Finished"], ["pulse", "Pulse"], ["cinema", "Cinema"]])(
    "routes %s to %s with the same media boundary and soundtrack", async (template, composition) => {
      const lines = await render({ ...finished, template });
      const { id, served, manifest } = drawn[drawn.length - 1];
      expect(id).toBe(composition);
      expect(manifest.template).toBe(template);
      expect(served).toEqual({ video: "clip", last_frame: "last" });
      expect(lines[lines.length - 1]).toBe('{"type":"done","video":"job/motion.mp4","bed":"job/bed.wav","phrases":["shown","shown"]}');
      expect(existsSync(join(root, "job/bed.wav"))).toBe(true);
    },
  );
});

describe("a promo", () => {
  it("is drawn by Promo, with its frame and thumbnail served, and gets its sounds", async () => {
    const lines = await render(promoSample());
    const { id, manifest, served } = drawn[drawn.length - 1];
    expect(id).toBe("Promo");
    expect(served).toEqual({ video: "joined", frame: "first", thumbnail: "thumb" });
    expect(manifest.media.thumbnail).toMatch(/\/media\/[0-9a-f]{64}$/);
    // The backend refuses a done line without `phrases`, and reads `bed`.
    expect(JSON.parse(lines[lines.length - 1])).toEqual({
      type: "done", video: "job/promo/motion.mp4", bed: null, phrases: [], sfx: "job/promo/sfx.wav",
    });
    expect(readFileSync(join(root, "job/promo/sfx.wav")).subarray(0, 4).toString()).toBe("RIFF");
    // Its media goes with the render.
    expect((await fetch(manifest.media.thumbnail)).status).toBe(404);
  });
  it("is drawn without a thumbnail when there is none", async () => {
    const { thumbnail: _, ...bare } = promoSample();
    const lines = await render(bare);
    expect(JSON.parse(lines[lines.length - 1]).type).toBe("done");
    expect(drawn[drawn.length - 1].served).toEqual({ video: "joined", frame: "first" });
  });
  it("that fails leaves nothing it wrote and repeats nothing the caller wrote", async () => {
    rmSync(join(root, "job/promo/sfx.wav"), { force: true });
    rmSync(join(root, "job/promo/motion.mp4"), { force: true });
    failWith = `cannot draw ${promoSample().hook} from job/promo/thumb.jpg`;
    try {
      const lines = await render(promoSample());
      expect(JSON.parse(lines[lines.length - 1])).toEqual({ type: "error", message: "cannot draw <hook> from <thumbnail>" });
    } finally {
      failWith = "";
    }
    expect(existsSync(join(root, "job/promo/motion.mp4"))).toBe(false);
    expect(existsSync(join(root, "job/promo/sfx.wav"))).toBe(false);
  });
});
