// The big lines and the title highlight of a Finished clip, as the plan editor
// edits them. Kept out of the component so every decision here is testable.
//
// THE ONE RULE: `emphasis` has three states on the wire and the editor may not
// blur two of them. `null` = never asked, so the server picks at the next
// render. `[]` = asked and none, or cleared by a person, and the server never
// asks again. Loading a plan and saving it must therefore send a clip nobody
// touched back exactly as it came: a `null` that became `[]` on the way would
// switch that clip's big lines off without a word.
import type { ClipModel } from "../api/types";

/** Mirrors of core/constants.py. */
export const EMPHASIS_PHRASE_MAX = 120;

type Lines = [string, string];

/** A clip being edited. `lines` is what is in its two fields, as typed, and is
 * present only once a person has changed one — that is what "touched" means. */
export interface DraftClip extends ClipModel {
  lines?: Lines;
}

/** The two fields' contents: what was typed, else what the server sent. */
export function lineFields(clip: DraftClip): Lines {
  return clip.lines ?? [clip.emphasis?.[0] ?? "", clip.emphasis?.[1] ?? ""];
}

export function setLine(clip: DraftClip, which: 0 | 1, text: string): DraftClip {
  const [first, second] = lineFields(clip);
  const lines: Lines = which === 0 ? [text, second] : [first, text];
  if (clip.emphasis === null && !lines[0] && !lines[1]) {
    // Typed and taken back: the clip is untouched again, so it can still take
    // the lines the server chooses.
    const { lines: _lines, ...untouched } = clip;
    return untouched;
  }
  return { ...clip, lines };
}

/** What `clipForWire` will send as `emphasis`, also used to describe the clip. */
export function emphasisOf(clip: DraftClip): string[] | null {
  if (!clip.lines) return clip.emphasis;
  // The server refuses a blank phrase, so a blank field is simply not sent.
  const kept = clip.lines.map((line) => line.trim()).filter(Boolean);
  // Nothing was there to clear, so blank fields still mean "never asked".
  return kept.length === 0 && clip.emphasis === null ? null : kept;
}

export function clipForWire(draft: DraftClip): ClipModel {
  const { lines: _lines, ...clip } = draft;
  return {
    ...clip,
    emphasis: emphasisOf(draft),
    title_accent: clip.title_accent?.trim() || null,
  };
}

/** Take in what the server chose after the editor was seeded.
 *
 * A plan reaches the page as soon as the moments are picked, and the big lines
 * are chosen a little later (or at render start, for a clip added by hand). The
 * draft is seeded once and never overwritten by a poll, so without this it
 * would keep `null` and send it back, throwing away what the server chose.
 *
 * Only a field that is still `null` is filled: anything typed or cleared stays.
 * Clips are matched by their times, which is all that identifies one; if a
 * person has moved them, the clip keeps `null` and is simply asked again.
 * Returns the same list when nothing changes, so a poll re-renders nothing. */
export function adoptEmphasis(draft: DraftClip[], stored: ClipModel[]): DraftClip[] {
  let changed = false;
  const next = draft.map((clip) => {
    if (clip.lines || clip.emphasis !== null) return clip;
    const match = stored.find((s) =>
      s.start === clip.start && s.end === clip.end && s.emphasis !== null);
    if (!match) return clip;
    changed = true;
    return {
      ...clip,
      emphasis: match.emphasis,
      title_accent: clip.title_accent ?? match.title_accent,
    };
  });
  return changed ? next : draft;
}

/** Counted as the server counts it: after trimming, and by character rather
 * than UTF-16 unit, which is why this is not a `maxLength` on the input. */
export function phraseTooLong(text: string): boolean {
  return [...text.trim()].length > EMPHASIS_PHRASE_MAX;
}

/** Mirror of `token_key` in core/arabic.py: one word, with the differences the
 * server ignores taken out. */
export function wordKey(word: string): string {
  return word.normalize("NFC")
    .toUpperCase().toLowerCase()               // Python's casefold: ß is ss
    .replace(/[\u064B-\u0652\u0670\u0640]/g, "")
    .replace(/[أإآٱ]/g, "ا").replace(/ؤ/g, "و").replace(/[ئى]/g, "ي").replace(/ة/g, "ه")
    .replace(/^\p{P}+|\p{P}+$/gu, "");
}

export const wordKeys = (text: string) => text.split(/\s+/).map(wordKey).filter(Boolean);

export function accentMissing(clip: DraftClip): boolean {
  return accentNotIn(clip.title, clip.title_accent);
}

/** Mirror of `accent_run` in pipeline/emphasis.py: the server colours whole words
 * of the text, or nothing. A promo's two accents follow the same rule. */
export function accentNotIn(text: string, accent: string | null): boolean {
  if (!accent?.trim()) return false;
  const want = wordKeys(accent), have = wordKeys(text);
  return want.length === 0
    || !have.some((_, i) => want.every((key, n) => have[i + n] === key));
}
