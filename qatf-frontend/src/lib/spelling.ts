// Automatic spelling fixes, as the transcript editor shows and undoes them.
import type { EditModel, WordModel } from "../api/types";
import { transcriptEditGuard } from "./rules";

/** Word index -> the word the spelling pass replaced, for every automatic fix
 * that is in effect.
 *
 * The server reports stale corrections in `edits` too, and SKIPS them: the word
 * on screen is then not the one the fix was about. So a fix counts only when
 * the word now reads what the fix says. */
export function spellingFixes(
  transcript: { words: WordModel[]; edits?: EditModel[] },
): Map<number, string> {
  const fixes = new Map<number, string>();
  for (const edit of transcript.edits ?? []) {
    if (edit.by === "spelling" && transcript.words[edit.index]?.text === edit.text) {
      fixes.set(edit.index, edit.was);
    }
  }
  return fixes;
}

/** Carry unsaved corrections over to a freshly loaded transcript.
 *
 * Corrections are keyed by position, so they survive only if the words are
 * still the same words at the same times. If they moved, every index would
 * land on some other word, and dropping them all is the safe answer. */
export function keepPending(
  pending: Record<number, string>, before: WordModel[], after: WordModel[],
): Record<number, string> {
  if (transcriptEditGuard(before, after)) return {};
  const kept: Record<number, string> = {};
  for (const [key, text] of Object.entries(pending)) {
    const index = Number(key);
    if (after[index].text !== text) kept[index] = text;
  }
  return kept;
}
