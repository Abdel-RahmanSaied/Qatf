// Client-side mirrors of server rules — instant feedback only. The server
// stays the authority; nothing here may be the ONLY place a rule lives.
import type { JobOptions, WordModel, ClipModel } from "../api/types";

export type FieldErrors = Record<string, string>;

const LANGUAGE_RE = /^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$/;
/** schemas.py caps `language` at 32 characters as well as matching the pattern.
 * A long chain of subtags satisfies the regex alone. */
const LANGUAGE_MAX = 32;
/** `parse_resolution` strips and lowercases before matching, so `  4K ` is
 * valid server-side. A mirror that refuses it rejects input the server accepts,
 * which is the one direction a mirror is allowed to be wrong in but still
 * makes the UI feel broken. Normalise the same way before testing. */
const RESOLUTION_RE = /^(source|1080p|1440p|4k|\d{2,5}x\d{2,5})$/;

export function validateOptions(o: JobOptions): FieldErrors {
  const errors: FieldErrors = {};
  if (o.clips < 1 || o.clips > 50) errors.clips = "between 1 and 50";
  if (o.min_len < 1 || o.min_len > 600) errors.min_len = "between 1 and 600 seconds";
  if (o.max_len < 1 || o.max_len > 600) errors.max_len = "between 1 and 600 seconds";
  if (!errors.min_len && !errors.max_len && o.min_len > o.max_len) {
    errors.min_len = "min_len must be <= max_len";
  }
  if (o.crf < 0 || o.crf > 51) errors.crf = "between 0 and 51";
  if (o.per_line < 1 || o.per_line > 8) errors.per_line = "between 1 and 8";
  if (o.language !== null
      && (!LANGUAGE_RE.test(o.language) || o.language.length > LANGUAGE_MAX)) {
    errors.language = "a language tag like ar or en-US";
  }
  if (!RESOLUTION_RE.test(o.resolution.trim().toLowerCase())) {
    errors.resolution = "source, 1080p, 1440p, 4k, or WxH like 1080x1920";
  }
  // Only while the field is on screen: an error nobody can see would leave the
  // Start button refusing for no visible reason. `optionsForWire` covers the rest.
  if (o.finish === "template") {
    const handle = channelHandleError(o.channel_handle ?? "");
    if (handle) errors.channel_handle = handle;
  }
  return errors;
}

/** Mirror of HANDLE_PATTERN in core/constants.py. */
const HANDLE_RE = /^@[A-Za-z0-9._-]{1,30}$/;

/** Empty is fine: the handle is optional, and is sent as null. */
export function channelHandleError(value: string): string | null {
  if (value === "" || HANDLE_RE.test(value)) return null;
  return "an @ then 1 to 30 letters, digits, dots, dashes or underscores";
}

/** The options as they are sent. The server checks the handle's pattern even on
 * a captions-only job, where the field is hidden, so a half-typed handle left
 * behind there is not sent. */
export function optionsForWire(o: JobOptions): JobOptions {
  return {
    ...o,
    channel_handle: o.finish === "template" ? o.channel_handle || null : null,
  };
}

/** Mirror of PUT /jobs/{id}/transcript's contract: only text may differ.
 * Timings come from the audio and are what every cut is snapped to. */
export function transcriptEditGuard(
  original: WordModel[],
  edited: WordModel[],
): string | null {
  if (edited.length !== original.length) {
    return `word count changed (${original.length} -> ${edited.length}) — ` +
      "to split a word, put both words in its text instead";
  }
  for (let i = 0; i < original.length; i++) {
    if (edited[i].start !== original[i].start || edited[i].end !== original[i].end) {
      return `timing changed at word ${i + 1} — timings are never editable`;
    }
  }
  return null;
}

/** Mirror of core.constants.DURATION_SLACK — the absolute allowance
 * within_duration grants either side of the requested bounds. */
export const DURATION_SLACK = 2.0;

export type LengthIssue = "order" | "short" | "long";

/** What is wrong with a clip's length, if anything.
 *
 * `short` and `long` mirror `cuts.classify_duration`: an absolute slack either
 * side, not a proportional one. `order` is the case the server never labels
 * because it refuses it outright: an end at or before the start. The two
 * labels are warnings only. Such a clip is still saved and still made. */
export function lengthIssue(
  clip: Pick<ClipModel, "start" | "end">, minLen: number, maxLen: number,
): LengthIssue | null {
  const duration = clip.end - clip.start;
  if (!(duration > 0)) return "order";   // also catches a NaN
  if (duration < minLen - DURATION_SLACK) return "short";
  if (duration > maxLen + DURATION_SLACK) return "long";
  return null;
}
