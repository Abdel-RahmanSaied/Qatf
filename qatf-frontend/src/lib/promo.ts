// The promo's plan as the page edits it. Kept out of the components so every
// decision here is testable (vitest runs without a DOM).
//
// Everything that says "no" mirrors qatf-backend and is never stricter: what
// PUT /promo refuses is `saveProblem`, and what a render refuses is `promoIssues`
// (`check_renderable` in pipeline/promo_render.py).
import type {
  ClipOutput, JobOptions, JobState, PieceModel, PromoPlanIn, PromoPlanModel, PromoTexts,
} from "../api/types";

/** Mirrors of core/constants.py. */
export const MAX_PIECES = 14;
export const MAX_PROMO_SECONDS = 120;
const BEAT_HOLD = 0.9;
const LAST_HOLD = 0.4;
const PROMO_SLACK = 3;
const MAX_THUMBNAIL_BYTES = 10 * 1024 * 1024;
export const TEXT_LIMITS: Record<Exclude<keyof PromoTexts, "length_label">, number> = {
  hook: 80, hook_accent: 80, badge: 60, cta: 80, cta_accent: 80, episode_title: 200,
};
/** What the server's sums and ours may differ by. */
const EPS = 1e-6;

type Times = Pick<PieceModel, "start" | "end">;

/** One piece being edited. `id` keeps a card's fields with it when the list is
 * reordered. `was` is the piece as saved, null for one added since. `text` is
 * null once the times have moved: only the server knows the words there. */
export interface DraftPiece extends Omit<PieceModel, "text"> {
  id: number;
  text: string | null;
  was: PieceModel | null;
}

export interface PromoDraft extends PromoTexts {
  pieces: DraftPiece[];
}

type AnyPiece = PieceModel | DraftPiece;
type AnyPlan = PromoTexts & { pieces: readonly AnyPiece[] };

const TEXT_KEYS = [
  "hook", "hook_accent", "badge", "cta", "cta_accent", "episode_title", "length_label",
] as const satisfies readonly (keyof PromoTexts)[];

function textsOf(plan: PromoTexts): PromoTexts {
  return Object.fromEntries(TEXT_KEYS.map((key) => [key, plan[key]])) as unknown as PromoTexts;
}

// ---- the draft --------------------------------------------------------------

/** Ids count up from `firstId`; the caller keeps them from repeating. */
export function draftOf(plan: PromoPlanModel, firstId: number): PromoDraft {
  return {
    ...textsOf(plan),
    pieces: plan.pieces.map((piece, i) => ({ ...piece, id: firstId + i, was: piece })),
  };
}

/** A piece somebody is about to give times to. None are made up for them. */
export function blankPiece(id: number): DraftPiece {
  return {
    id, was: null, start: null, end: null, text: null, quote: "", role: "", beat: false,
    problem: "unmatched",
  };
}

export function movePiece<T>(pieces: T[], from: number, to: number): T[] {
  if (from === to || !(from in pieces) || !(to in pieces)) return pieces;
  const next = [...pieces];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

/** Exactly one beat: the server refuses two. */
export function setBeat<T extends { beat: boolean }>(pieces: readonly T[], index: number): T[] {
  return pieces.map((piece, i) => ({ ...piece, beat: i === index }));
}

export function retime(piece: DraftPiece, change: Partial<Times>): DraftPiece {
  const next = { ...piece, ...change };
  const asSaved = piece.was !== null && next.start === piece.was.start && next.end === piece.was.end;
  return { ...next, text: asSaved && piece.was ? piece.was.text : null };
}

/** Only what the server reads. Times travel exactly as they are held. */
export function promoForWire(plan: AnyPlan): PromoPlanIn {
  return {
    pieces: plan.pieces.map(({ start, end, quote, role, beat }) => ({ start, end, quote, role, beat })),
    ...textsOf(plan),
  };
}

/** Does the plan on screen differ from the one the server would use? */
export function promoDirty(saved: AnyPlan, draft: AnyPlan): boolean {
  return JSON.stringify(promoForWire(saved)) !== JSON.stringify(promoForWire(draft));
}

/** Take in a plan the server changed by itself (the spelling pass corrects words
 * after the plan first shows), unless somebody has edits here. The same draft
 * comes back when nothing changed, so a poll re-renders nothing. */
export function adoptPlan(
  draft: PromoDraft, before: PromoPlanModel, now: PromoPlanModel, firstId: number,
): PromoDraft {
  if (JSON.stringify(before) === JSON.stringify(now) || promoDirty(before, draft)) return draft;
  return draftOf(now, firstId);
}

// ---- how long ---------------------------------------------------------------

export function promoSpeechSeconds(pieces: readonly Times[]): number {
  return pieces.reduce((sum, { start, end }) =>
    start === null || end === null ? sum : sum + (end - start), 0);
}

/** Mirror of `length_flag`: a note, never a refusal. */
export function promoLength(seconds: number, target: number): "short" | "long" | null {
  if (seconds < target - PROMO_SLACK - EPS) return "short";
  return seconds > target + PROMO_SLACK + EPS ? "long" : null;
}

// ---- what is wrong ----------------------------------------------------------

/** `overlap` is a warning: the server makes such a promo. */
export type PieceIssue = "unplaced" | "reversed" | "noWords" | "overlap";

/** Worked out from the times on screen. The server's `problem` describes the
 * times that were saved. */
export function pieceIssue(pieces: readonly AnyPiece[], index: number): PieceIssue | null {
  const { start, end, text } = pieces[index];
  if (start === null || end === null) return "unplaced";
  if (end < start) return "reversed";
  // Unknown words (null) are not missing words.
  if (text !== null && (text === "" || end === start)) return "noWords";
  // Against the pieces that play before it, like `flag_overlaps`.
  const repeats = pieces.slice(0, index).some((other) =>
    other.start !== null && other.end !== null
    && Math.min(end, other.end) - Math.max(start, other.start) > EPS);
  return repeats ? "overlap" : null;
}

/** Which pieces have this trouble, numbered from one as the server names them. */
export function pieceNumbers(pieces: readonly AnyPiece[], issue: PieceIssue): number[] {
  return pieces.flatMap((_, i) => (pieceIssue(pieces, i) === issue ? [i + 1] : []));
}

export type PromoIssue =
  | "empty" | "tooMany" | "unplaced" | "noWords" | "tooLong" | "noDestination" | "noLabel";

type Destination = Pick<JobOptions, "series" | "channel_handle">;

/** Every reason the server would refuse to make this plan. Overlaps are not one. */
export function promoIssues(plan: AnyPlan, opts: Destination): PromoIssue[] {
  const { pieces } = plan;
  const blank = (text: string | null | undefined) => !text?.trim();
  const last = pieces.length - 1;
  const holds = pieces.reduce((sum, piece, i) =>
    sum + Math.max(piece.beat ? BEAT_HOLD : 0, i === last ? LAST_HOLD : 0), 0);
  const found: [PromoIssue, boolean][] = [
    ["empty", pieces.length === 0],
    ["tooMany", pieces.length > MAX_PIECES],
    ["unplaced", pieceNumbers(pieces, "unplaced").length > 0],
    ["noWords", pieceNumbers(pieces, "noWords").length > 0],
    ["tooLong", promoSpeechSeconds(pieces) + holds > MAX_PROMO_SECONDS + EPS],
    ["noDestination", blank(plan.episode_title) && blank(opts.series) && blank(opts.channel_handle)],
    ["noLabel", blank(plan.badge) || blank(plan.cta)],
  ];
  return found.filter(([, is]) => is).map(([issue]) => issue);
}

export type Blocker = PromoIssue | "unsaved";

/** Why *Make promo* cannot be pressed.
 *
 * The SAVED plan is what gets made, so only its trouble counts. What is listed is
 * what the edits have not fixed yet; once they fix it all, a save is what is left. */
export function promoBlockers(
  saved: PromoPlanModel, draft: PromoDraft | null, opts: Destination,
): Blocker[] {
  const issues = promoIssues(saved, opts);
  if (issues.length === 0 || draft === null || !promoDirty(saved, draft)) return issues;
  const left = promoIssues(draft, opts);
  return left.length > 0 ? left : ["unsaved"];
}

/** Characters as Python counts them: code points, so an emoji is one. That is
 * also why no field here has a `maxLength`, which counts UTF-16 units. */
export function charCount(text: string): number {
  return [...text].length;
}

export function tooLongTexts(plan: PromoTexts): (keyof typeof TEXT_LIMITS)[] {
  return (Object.keys(TEXT_LIMITS) as (keyof typeof TEXT_LIMITS)[])
    .filter((key) => charCount(plan[key]) > TEXT_LIMITS[key]);
}

/** The server's pattern. Its `\d` takes digits of any script; ours would not. */
export function labelBad(label: string): boolean {
  return !/^(\p{Nd}{1,2}(:\p{Nd}{2}){1,2})?$/u.test(label);
}

export type SaveProblem =
  | { kind: "reversed"; piece: number } | { kind: "tooMany" } | { kind: "text" };

/** The first thing PUT /promo would refuse. A plan that cannot be made yet can
 * still be saved. */
export function saveProblem(draft: PromoDraft): SaveProblem | null {
  const [reversed] = pieceNumbers(draft.pieces, "reversed");
  if (reversed) return { kind: "reversed", piece: reversed };
  if (draft.pieces.length > MAX_PIECES) return { kind: "tooMany" };
  return tooLongTexts(draft).length > 0 || labelBad(draft.length_label) ? { kind: "text" } : null;
}

/** The piece a failed render named, if it named one. */
export function failedPiece(error: string | null | undefined): number | null {
  const found = /^PromoNotReady: piece (\d+)\b/.exec(error ?? "");
  return found ? Number(found[1]) : null;
}

// ---- files ------------------------------------------------------------------

/** The made promo, only when it is known to be this plan's.
 *
 * `outputs` lists the EARLIER promo until its file is deleted, which is some way
 * into `rendering`; `earlierFiles` in lib/clips.ts has the other states. The file
 * keeps its name and address when it is made again, so its size goes in the
 * address, or a browser would go on showing the copy it has. */
export function promoFile(state: JobState, outputs: readonly ClipOutput[]): ClipOutput | null {
  if (state !== "done" || outputs.length === 0) return null;
  return versioned(outputs[0]);
}

export function versioned(output: ClipOutput): ClipOutput {
  return { ...output, url: `${output.url}?v=${output.size_bytes}` };
}

/** Only the size: the server reads the kind of picture from its bytes, so a file
 * name or a declared type is no reason to refuse one here. */
export function thumbnailTooBig(file: Pick<File, "size">): boolean {
  return file.size > MAX_THUMBNAIL_BYTES;
}

/** An optional text field's value: as typed, or null while it is blank. */
export function keepText(value: string): string | null {
  return value.trim() ? value : null;
}
