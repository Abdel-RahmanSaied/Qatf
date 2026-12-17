// The render server's file boundary. A manifest names files relative to the data
// root; every one is resolved FIRST (so a link is followed to where it really
// goes) and only then checked to sit inside the root. Checking the string before
// resolving it is how a symlink walks out.
import fs from "node:fs";
import path from "node:path";

/** A path that is not a file inside the root. The message never quotes the path. */
export class PathError extends Error {
  constructor() {
    super("path is not inside the data root");
    this.name = "PathError";
  }
}

/** @param {string} p */
const real = (p) => {
  try {
    return fs.realpathSync(p);
  } catch {
    throw new PathError();
  }
};

/**
 * @param {string} root
 * @param {string} p an already-resolved path
 */
const inside = (root, p) => {
  const r = path.relative(root, p);
  return r !== "" && r !== ".." && !r.startsWith(".." + path.sep) && !path.isAbsolute(r);
};

/**
 * Resolve `rel` under `root` and return the real absolute path.
 *
 * An input (`mustExist`) is the realpath of the file itself. An output is the
 * realpath of its parent plus its name, and if something already sits at that
 * name it is resolved too, so writing through an existing link is caught.
 *
 * @param {string} root
 * @param {string} rel
 * @param {{ mustExist: boolean }} opts
 * @returns {string}
 */
export const resolveInRoot = (root, rel, { mustExist }) => {
  if (typeof rel !== "string" || rel === "" || rel.includes("\0")) throw new PathError();
  if (path.isAbsolute(rel) || path.win32.isAbsolute(rel) || /^[a-zA-Z]:/.test(rel)) throw new PathError();
  const base = real(root);
  const joined = path.resolve(base, rel);
  let resolved;
  if (mustExist) {
    resolved = real(joined);
  } else {
    resolved = path.join(real(path.dirname(joined)), path.basename(joined));
    /** @type {fs.Stats | undefined} */
    let st;
    try {
      st = fs.lstatSync(resolved);
    } catch {
      st = undefined;
    }
    // Something is already there: follow it. A dangling link fails `real`.
    if (st) resolved = real(resolved);
  }
  if (!inside(base, resolved)) throw new PathError();
  // Checked only once it is known to be inside: a file, never a directory.
  if ((mustExist || fs.existsSync(resolved)) && !fs.statSync(resolved).isFile()) throw new PathError();
  return resolved;
};
