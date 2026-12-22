import type { FetchProgressModel, JobState, WordModel } from "../api/types";

/** Group a long transcript for reading. Retain original indices so suggestions,
 * manual edits and undo always address the exact same words. */
export function transcriptParagraphs(words: readonly WordModel[]): number[][] {
  const paragraphs: number[][] = [];
  let line: number[] = [];
  for (let i = 0; i < words.length; i++) {
    if (!line.length || line.length >= 65 || words[i].start - words[i - 1].end >= 1.5 ||
        (line.length >= 24 && /[.?!؟…]$/.test(words[i - 1].text))) {
      line = [];
      paragraphs.push(line);
    }
    line.push(i);
  }
  return paragraphs;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(1)} GB`;
}

/** Stage 0 download progress as a percent and a byte line.
 *
 * RECONSTRUCTED — the original was lost and this is rebuilt from the contract
 * `FetchProgress.tsx` relies on. Check it against what you meant.
 *
 * `percent` is null when `total_bytes` is null: a bar needs a denominator and
 * there is not one to be had, so the caller omits the bar rather than drawing a
 * guess. When the total IS known the percent is clamped to 100 but the byte
 * counts are left alone, because yt-dlp's total is an ESTIMATE it can overshoot
 * — the bytes are measured and the total may not be, so the honest thing is a
 * full bar next to numbers that read past it.
 *
 * `part` is surfaced because a merged DASH fetch downloads the video stream
 * and then the audio stream, restarting `downloaded_bytes` at zero. A counter
 * that visibly resets with nothing to explain it reads as a bug. The server's
 * `file_index` is 1-BASED (the first file is 1), so it is passed through as-is
 * and only named from the second part on — labelling the only part "part 1"
 * explains nothing. The word itself is the caller's, via i18n. */
export function describeFetch(
  p: FetchProgressModel,
): { percent: number | null; text: string; part: number | null } {
  const done = formatBytes(p.downloaded_bytes);
  const part = p.file_index >= 2 ? p.file_index : null;
  if (p.total_bytes === null || p.total_bytes <= 0) {
    return { percent: null, text: done, part };
  }
  const pct = Math.min(100, Math.round((p.downloaded_bytes / p.total_bytes) * 100));
  return { percent: pct, text: `${done} / ${formatBytes(p.total_bytes)}`, part };
}

/** A time as M:SS.d, the one way the app writes one.
 *
 * Tenths, not hundredths: every cut is moved onto a word when the list is
 * saved, so a finer number on screen would only look more exact than it is.
 * Round BEFORE decomposing — the backend's ts_ass had the 59.999 -> 0:00:60.00
 * bug; don't repeat it. */
export function formatSeconds(s: number): string {
  const tenths = Number.isFinite(s) && s > 0 ? Math.round(s * 10) : 0;
  const minutes = Math.floor(tenths / 600);
  const rest = tenths - minutes * 600;
  return `${minutes}:${String(Math.floor(rest / 10)).padStart(2, "0")}.${rest % 10}`;
}

/** Read a time a person typed: `1:23`, `1:23.4`, `83.5`, `1:02:03`.
 * Null when it is not a time.
 *
 * Arabic-Indic digits and a comma for the decimal point are read too, since an
 * Arabic keyboard types them. After a colon a part must be under 60, so a slip
 * like `1:75` is refused here and not saved as a time nobody meant. */
export function parseSeconds(text: string): number | null {
  const plain = text.trim()
    .replace(/[\u0660-\u0669]/g, (d) => String(d.charCodeAt(0) - 0x660))
    .replace(/[\u06F0-\u06F9]/g, (d) => String(d.charCodeAt(0) - 0x6f0))
    .replace(/[\u066B,]/g, ".");
  if (!/^(\d+:){0,2}(\d+\.?\d*|\.\d+)$/.test(plain)) return null;
  const parts = plain.split(":").map(Number);
  if (parts.slice(1).some((part) => part >= 60)) return null;
  const total = parts.reduce((sum, part) => sum * 60 + part, 0);
  return Number.isFinite(total) ? total : null;
}

/** The seven pipeline stages a job walks, in order. `fetching` only occurs on
 * a URL-sourced job, but it keeps its slot so the timeline never re-flows. */
export const STAGES: readonly JobState[] = [
  "queued", "fetching", "extracting", "transcribing", "selecting", "planned", "rendering",
];

/** How far along `state` is: the index into STAGES, `STAGES.length` for done,
 * and -1 for a state that is not on the happy path (failed, cancelled).
 * Derived from the state alone — never from the progress message, which is
 * free text and would break the moment the worker's wording changes. */
export function stageIndex(state: JobState): number {
  if (state === "done") return STAGES.length;
  if (state === "failed" || state === "cancelled") return -1;
  return STAGES.indexOf(state);
}

/** Overall progress of downloading several clips one after another.
 *
 * `sizes` are the clips' recorded byte sizes, `index` the clip now
 * transferring (0-based) and `loaded` its bytes so far. A percentage exists
 * only when EVERY size is known: one unknown size makes the whole denominator
 * a guess, and a bar with an invented denominator is the UI lying about the
 * one thing it exists to report. Clamped to 100, like a single download, since
 * a recorded size can be stale against the bytes the server actually sends. */
export function describeBatch(
  sizes: number[], index: number, loaded: number,
): { percent: number | null; done: number; total: number | null } {
  const done = sizes.slice(0, index).reduce((a, b) => a + b, 0) + loaded;
  const known = sizes.length > 0 && sizes.every((s) => s > 0);
  const total = known ? sizes.reduce((a, b) => a + b, 0) : null;
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : null;
  return { percent, done, total };
}

/** How far stage 5 has got, from the job record's `render_progress`.
 *
 * The denominator is real — the plan's own clip lengths — so the bar can always
 * be drawn when there is anything to make. `left` is VIDEO still to encode,
 * not wall-clock time: encode speed varies with codec, preset and resolution,
 * and a time estimate built on a guess is the UI lying about the one thing it
 * exists to report. */
export function describeRender(
  p: { clip_index: number; clip_count: number; done_seconds: number; total_seconds: number },
): { percent: number | null; clip: number; count: number; left: number } {
  const total = p.total_seconds;
  const done = Math.max(0, Math.min(p.done_seconds, total));
  const percent = total > 0 ? Math.min(100, Math.floor((done / total) * 100)) : null;
  return {
    percent,
    clip: Math.min(p.clip_index, p.clip_count),
    count: p.clip_count,
    left: Math.max(0, total - done),
  };
}
