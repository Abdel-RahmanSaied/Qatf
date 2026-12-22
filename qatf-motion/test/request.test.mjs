import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { discard, extensionOk, guard, isLinkAt, prepare, Refusal, scrub, snapshot } from "../server/request.mjs";
import { promoSample } from "./promo-sample.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));

/** @type {string} */ let root;
/** A sample manifest whose files exist under the temp root. */
const base = () => ({
  ...structuredClone(sample),
  video: "job/prep.mp4",
  last_frame: "job/last.jpg",
  audio: "job/voice.wav",
  output: "job/motion.mp4",
  bed: "job/bed.wav",
});

beforeAll(() => {
  root = realpathSync(mkdtempSync(join(tmpdir(), "qatf-request-")));
  mkdirSync(join(root, "job"));
  writeFileSync(join(root, "job/prep.mp4"), "v");
  writeFileSync(join(root, "job/last.jpg"), "j");
  writeFileSync(join(root, "qatf.db"), "db");
});
afterAll(() => rmSync(root, { recursive: true, force: true }));

/**
 * The refusal a manifest gets, or null when it is accepted.
 * @param {unknown} raw
 */
const refusal = (raw) => {
  try {
    prepare(raw, root);
    return null;
  } catch (e) {
    if (!(e instanceof Refusal)) throw e;
    return { status: e.status, body: e.body };
  }
};

describe("prepare", () => {
  it("accepts the sample with its paths resolved inside the root", () => {
    const { m, paths } = prepare(base(), root);
    expect(paths.video).toBe(join(root, "job/prep.mp4"));
    expect(paths.output).toBe(join(root, "job/motion.mp4"));
    expect(m.words.length).toBe(sample.words.length);
  });
  it("passes each title's own direction on to the template", () => {
    const raw = base();
    raw.title_direction = "ltr";
    raw.end_card.title_direction = "ltr";
    const m = /** @type {import("../src/manifest.mjs").Manifest} */ (prepare(raw, root).m);
    expect([m.direction, m.title_direction, m.end_card?.title_direction]).toEqual(["rtl", "ltr", "ltr"]);
  });
  it("names a field that fails validation", () => {
    expect(refusal({ ...base(), version: 2 })).toEqual({ status: 422, body: { error: "invalid manifest", field: "version" } });
    expect(refusal("nope")).toEqual({ status: 422, body: { error: "invalid manifest", field: "manifest" } });
  });
  it("allowlists the preset before it can reach the encoder", () => {
    expect(refusal({ ...base(), preset: "medium -x264-params foo" })?.body.field).toBe("preset");
    expect(refusal({ ...base(), preset: "MEDIUM" })?.body.field).toBe("preset");
    expect(refusal({ ...base(), preset: "veryslow" })).toBeNull();
  });
  it("drops a request's media and every unknown key", () => {
    const raw = { ...base(), media: { video: "http://169.254.169.254/", last_frame: "file:///etc/passwd" }, extra: 1 };
    const { m } = prepare(raw, root);
    expect("media" in m).toBe(false);
    expect("extra" in m).toBe(false);
    expect(JSON.stringify(m)).not.toContain("169.254");
  });
  it("lets an output be only a .mp4 and a bed only a .wav", () => {
    // In Docker the root is the backend's data dir: a bed named qatf.db would overwrite the database.
    expect(refusal({ ...base(), bed: "qatf.db" })?.body.field).toBe("bed");
    expect(refusal({ ...base(), output: "job/x.wav" })?.body.field).toBe("output");
    expect(refusal({ ...base(), output: "job/motion.mp4.db" })?.body.field).toBe("output");
    expect(refusal({ ...base(), output: "job/MOTION.MP4", bed: "job/BED.WAV" })).toBeNull();
  });
  it("refuses a path outside the root, naming the field", () => {
    expect(refusal({ ...base(), video: "../outside.mp4" })?.body.field).toBe("video");
    expect(refusal({ ...base(), last_frame: "job/missing.jpg" })?.body.field).toBe("last_frame");
    expect(refusal({ ...base(), output: "nodir/x.mp4" })?.body.field).toBe("output");
  });
  it("never writes over a file it reads, or one output over the other", () => {
    expect(refusal({ ...base(), output: "job/prep.mp4" })?.body.field).toBe("output");
    expect(refusal({ ...base(), audio: "job/bed.wav" })?.body.field).toBe("bed");
    expect(refusal({ ...base(), output: "job/./prep.mp4" })?.body.field).toBe("output");
  });
});

describe("guard", () => {
  it("takes JSON only", () => {
    expect(guard({ "content-type": "application/json" })).toBeNull();
    expect(guard({ "content-type": "Application/JSON; charset=utf-8" })).toBeNull();
    expect(guard({})?.status).toBe(415);
    expect(guard({ "content-type": "text/plain" })?.status).toBe(415);
    expect(guard({ "content-type": "application/x-www-form-urlencoded" })?.status).toBe(415);
  });
  it("refuses anything a browser sent", () => {
    expect(guard({ "content-type": "application/json", origin: "https://evil.example" })?.status).toBe(403);
    expect(guard({ "content-type": "text/plain", origin: "null" })?.status).toBe(403);
  });
});

describe("scrub", () => {
  it("replaces paths, served URLs, the root and caller text with names", () => {
    const { m, paths } = prepare({ ...base(), title: "Secret Title" }, root);
    const media = { video: "http://127.0.0.1:3001/media/abc123", last_frame: "http://127.0.0.1:3001/media/def456" };
    const err = new Error(
      `cannot read job/prep.mp4 at ${paths.video} via ${media.video}; root ${root}; title Secret Title\nsecond line ${paths.bed}`,
    );
    const msg = scrub(err, { root, paths, m, media });
    expect(msg).toBe("cannot read <video> at <video> via <video>; root <root>; title <title>");
    expect(msg).not.toContain("job/");
    expect(msg).not.toContain("abc123");
  });
});

describe("snapshot and discard", () => {
  it("removes what this request wrote and keeps what it did not touch", () => {
    const kept = join(root, "job/kept.mp4");
    const written = join(root, "job/written.wav");
    const rewritten = join(root, "job/rewritten.mp4");
    writeFileSync(kept, "old");
    writeFileSync(rewritten, "old");
    utimesSync(rewritten, new Date(2000, 0, 1), new Date(2000, 0, 1));
    const snap = snapshot([kept, written, rewritten]);
    writeFileSync(written, "partial");
    writeFileSync(rewritten, "partial");
    discard(snap);
    expect(existsSync(kept)).toBe(true);
    expect(existsSync(written)).toBe(false);
    expect(existsSync(rewritten)).toBe(false);
  });
});

describe("a written file is never reached through a link", () => {
  it("checks the extension of the RESOLVED path, not only the caller's string", () => {
    expect(extensionOk("output", join(root, "job/motion.mp4"))).toBe(true);
    expect(extensionOk("bed", join(root, "job/BED.WAV"))).toBe(true);
    expect(extensionOk("output", join(root, "qatf.db"))).toBe(false);
    expect(extensionOk("bed", join(root, "job/motion.mp4"))).toBe(false);
  });
  it("sees a junction at a written name, and nothing at a plain file or a missing one", () => {
    // A junction needs no privilege on Windows; on Linux this is a directory symlink.
    mkdirSync(join(root, "job/inner"), { recursive: true });
    symlinkSync(join(root, "job/inner"), join(root, "job/junction.mp4"), "junction");
    expect(isLinkAt(root, "job/junction.mp4")).toBe(true);
    expect(isLinkAt(root, "job/prep.mp4")).toBe(false);
    expect(isLinkAt(root, "job/missing.mp4")).toBe(false);
    expect(refusal({ ...base(), output: "job/junction.mp4" })?.body.field).toBe("output");
    expect(refusal({ ...base(), bed: "job/junction.mp4" })?.body.field).toBe("bed");
  });
  it("refuses an output name planted as a link to the database", (ctx) => {
    try {
      symlinkSync(join(root, "qatf.db"), join(root, "job/planted.mp4"), "file");
    } catch (e) {
      // File symlinks need Developer Mode or admin on Windows.
      if (/** @type {NodeJS.ErrnoException} */ (e).code === "EPERM") ctx.skip();
      throw e;
    }
    expect(isLinkAt(root, "job/planted.mp4")).toBe(true);
    expect(refusal({ ...base(), output: "job/planted.mp4" })?.body.field).toBe("output");
    expect(refusal({ ...base(), bed: "job/planted.wav" })).toBeNull();
    symlinkSync(join(root, "qatf.db"), join(root, "job/planted.wav"), "file");
    expect(refusal({ ...base(), bed: "job/planted.wav" })?.body.field).toBe("bed");
  });
});

describe("prepare, for a promo", () => {
  const promo = () => promoSample();
  beforeAll(() => {
    mkdirSync(join(root, "job/promo"), { recursive: true });
    for (const f of ["video.mp4", "first.jpg", "thumb.jpg"]) writeFileSync(join(root, "job/promo", f), f);
  });

  it("resolves its own files, the thumbnail only when it is there", () => {
    const { m, paths } = prepare(promo(), root);
    const at = (/** @type {string} */ f) => join(root, "job/promo", f);
    expect(m.template).toBe("promo");
    expect(paths).toEqual({
      video: at("video.mp4"), frame: at("first.jpg"), thumbnail: at("thumb.jpg"),
      audio: at("voice.wav"), output: at("motion.mp4"), sfx: at("sfx.wav"),
    });
    const { thumbnail: _, ...bare } = promo();
    const without = prepare(bare, root);
    expect("thumbnail" in without.paths).toBe(false);
    expect("thumbnail" in without.m).toBe(false);
  });
  it("passes on every field the backend writes, and nothing else", () => {
    const raw = { ...promo(), media: { video: "http://169.254.169.254/", frame: "file:///etc/passwd" }, extra: 1 };
    expect(prepare(raw, root).m).toEqual(promo());
  });
  it("needs its picture, its first frame and a thumbnail it names to exist", () => {
    for (const f of ["video", "frame", "thumbnail"]) {
      expect(refusal({ ...promo(), [f]: "job/promo/missing.jpg" })?.body.field).toBe(f);
    }
    expect(refusal({ ...promo(), sfx: "nodir/x.wav" })?.body.field).toBe("sfx");
  });
  it("allowlists the preset", () => {
    expect(refusal({ ...promo(), preset: "medium -x264-params foo" })?.body.field).toBe("preset");
  });
  it("lets the sounds be only a .wav, and never a file the promo reads or the video it writes", () => {
    expect(refusal({ ...promo(), sfx: "job/promo/video.mp4" })?.body.field).toBe("sfx");
    expect(refusal({ ...promo(), sfx: "qatf.db" })?.body.field).toBe("sfx");
    expect(refusal({ ...promo(), sfx: "job/promo/voice.wav" })?.body.field).toBe("sfx");
    // By the name alone these would pass: a picture may be called anything.
    writeFileSync(join(root, "job/promo/odd.wav"), "x");
    for (const f of ["video", "frame", "thumbnail"]) {
      expect(refusal({ ...promo(), [f]: "job/promo/odd.wav", sfx: "job/promo/./odd.wav" })?.body.field).toBe("sfx");
    }
    expect(refusal({ ...promo(), output: "job/promo/video.mp4" })?.body.field).toBe("output");
    expect(refusal({ ...promo(), output: "job/promo/x.wav" })?.body.field).toBe("output");
  });
  it("never writes the sounds through a link", () => {
    mkdirSync(join(root, "job/promo/inner"), { recursive: true });
    symlinkSync(join(root, "job/promo/inner"), join(root, "job/promo/junction.wav"), "junction");
    expect(refusal({ ...promo(), sfx: "job/promo/junction.wav" })?.body.field).toBe("sfx");
  });
  it("keeps every text a person typed out of an error", () => {
    /** @type {Record<string, any>} */
    const raw = {
      ...promo(), series: "SERIES-S", hook: "HOOK-S", hook_accent: "ACCENT-S", badge: "BADGE-S", cta: "CTA-S",
      cta_accent: "CTACC-S", episode_title: "TITLE-S", search: "SEARCH-S",
    };
    const { m, paths } = prepare(raw, root);
    const typed = [raw.series, raw.hook, raw.hook_accent, raw.badge, raw.cta, raw.cta_accent, raw.episode_title, raw.search, raw.length_label, raw.words[0].text];
    const msg = scrub(new Error(`${typed.join(" ")} ${paths.sfx} ${raw.thumbnail}`), { root, paths, m, media: {} });
    for (const t of [...typed, "job/"]) expect(msg).not.toContain(t);
    expect(msg).toContain("<sfx> <thumbnail>");
  });
});
