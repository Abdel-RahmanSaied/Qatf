import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PathError, resolveInRoot } from "../server/paths.mjs";

/** @type {string} */ let base;
/** @type {string} */ let root;
/** @type {string} */ let outside;
/** How the out-of-root links were made: Windows needs a privilege for a file symlink. */
let linkKind = "symlink";
/** File symlinks need Developer Mode or admin on Windows; the cases skip without them. */
let fileLinks = false;

/**
 * @param {string} target
 * @param {string} at
 * @param {"file" | "dir"} type
 */
const link = (target, at, type) => {
  try {
    symlinkSync(target, at, type);
  } catch (e) {
    if (/** @type {NodeJS.ErrnoException} */ (e).code !== "EPERM" || type !== "dir") throw e;
    symlinkSync(target, at, "junction");
    linkKind = "junction";
  }
};

beforeAll(() => {
  // realpath: the temp dir itself may sit behind a link (macOS /var, Windows short names).
  base = realpathSync(mkdtempSync(join(tmpdir(), "qatf-paths-")));
  root = join(base, "root");
  outside = join(base, "outside");
  mkdirSync(join(root, "job"), { recursive: true });
  mkdirSync(outside);
  writeFileSync(join(root, "job/a.mp4"), "x");
  writeFileSync(join(outside, "secret.txt"), "s");
  // A directory link that leaves the root: a junction works without privileges.
  link(outside, join(root, "job/link-out"), "dir");
  link(outside, join(root, "job/dir-out"), "dir");
  try {
    symlinkSync(join(outside, "secret.txt"), join(root, "job/file-out"), "file");
    symlinkSync(join(outside, "gone.txt"), join(root, "job/dangling"), "file");
    fileLinks = true;
  } catch (e) {
    if (/** @type {NodeJS.ErrnoException} */ (e).code !== "EPERM") throw e;
  }
});


afterAll(() => rmSync(base, { recursive: true, force: true }));

describe("resolveInRoot", () => {
  it("resolves a file inside the root", () => {
    expect(resolveInRoot(root, "job/a.mp4", { mustExist: true })).toBe(join(root, "job/a.mp4"));
  });
  it("resolves an output whose parent exists", () => {
    expect(resolveInRoot(root, "job/new.mp4", { mustExist: false })).toBe(join(root, "job/new.mp4"));
  });
  it("refuses .. out of the root", () => {
    expect(() => resolveInRoot(root, "../etc/passwd", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, "job/../../outside/secret.txt", { mustExist: true })).toThrow(PathError);
  });
  it("refuses a link that leaves the root, for an input and for an output", () => {
    expect(() => resolveInRoot(root, "job/link-out", { mustExist: true })).toThrow(PathError);
    expect(() => resolveInRoot(root, "job/link-out/secret.txt", { mustExist: true })).toThrow(PathError);
    // An output written THROUGH a linked directory lands outside.
    expect(() => resolveInRoot(root, "job/dir-out/new.mp4", { mustExist: false })).toThrow(PathError);
    expect(linkKind).toMatch(/symlink|junction/);
  });
  it("refuses an existing output that is a link out, and a dangling link", (ctx) => {
    if (!fileLinks) ctx.skip();
    expect(() => resolveInRoot(root, "job/file-out", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, "job/file-out", { mustExist: true })).toThrow(PathError);
    expect(() => resolveInRoot(root, "job/dangling", { mustExist: false })).toThrow(PathError);
  });
  it("refuses absolute paths, drive letters, NUL and the root itself", () => {
    expect(() => resolveInRoot(root, "/abs/x", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, "C:\\x.mp4", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, "job/a\0.mp4", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, ".", { mustExist: false })).toThrow(PathError);
    expect(() => resolveInRoot(root, "", { mustExist: false })).toThrow(PathError);
  });
  it("refuses a missing input and an output with no parent", () => {
    expect(() => resolveInRoot(root, "job/missing.mp4", { mustExist: true })).toThrow(PathError);
    expect(() => resolveInRoot(root, "nope/x.mp4", { mustExist: false })).toThrow(PathError);
  });
  it("never puts the path in the message", () => {
    try {
      resolveInRoot(root, "../secret-name", { mustExist: false });
      expect.unreachable();
    } catch (e) {
      expect(/** @type {Error} */ (e).message).not.toContain("secret-name");
      expect(/** @type {Error} */ (e).message).not.toContain(base);
    }
  });
});
