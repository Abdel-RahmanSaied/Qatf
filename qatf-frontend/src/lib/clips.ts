// The clip list on the video page: the rows being edited, and which made file
// belongs to which of them. Kept out of the components so every decision here
// is testable (vitest runs without a DOM).
import { RUNNING_STATES } from "../api/types";
import type { ClipModel, ClipOutput, JobState } from "../api/types";
import type { DraftClip } from "./emphasis";

/** One row of the list being edited.
 *
 * `clip` is all that is ever sent. `id` keeps a card's fields with it when the
 * list is reordered. `origin` is the clip's place in the SAVED list (null for
 * one added since), which is the only thing that ties a row to a file. */
export interface ClipRow {
  id: number;
  origin: number | null;
  clip: DraftClip;
}

export function seedRows(clips: ClipModel[], firstId: number): ClipRow[] {
  return clips.map((clip, i) => ({ id: firstId + i, origin: i, clip: { ...clip } }));
}

/** Are the made files the current list's, one for one?
 *
 * Only while they are being made and once all of them are: a render empties
 * the files first and adds them in list order. In every other state they may
 * be OLDER than the list. Saving the list or correcting the text sends a done
 * job back to `planned` with its files kept; `queued` still holds the files the
 * render is about to delete; and a job stopped before its render began
 * (`cancelled`, `failed`) holds them too. Nothing on the record tells that last
 * case from a render stopped half way, so neither is trusted: a card showing
 * another clip's video is worse than a card showing none. */
export function filesFollowList(state: JobState): boolean {
  return state === "rendering" || state === "done";
}

/** The server names a file after its clip's place in the list: `03-title.mp4`. */
const NUMBERED = /^(\d+)-/;

/** The file made from the saved clip at `origin`, if there is one to trust. */
export function fileFor(
  origin: number | null, state: JobState, outputs: ClipOutput[],
): ClipOutput | null {
  if (origin === null || !filesFollowList(state)) return null;
  // By number when every file carries one, so a clip that produced no file
  // cannot shift its neighbours' videos onto the wrong cards.
  if (outputs.length > 0 && outputs.every((output) => NUMBERED.test(output.name))) {
    return outputs.find((output) =>
      Number(NUMBERED.exec(output.name)?.[1]) === origin + 1) ?? null;
  }
  return outputs[origin] ?? null;
}

/** What a card shows where its video goes. Null = no video column at all. */
export type Tile = "video" | "making" | "waiting" | "missing";

export function tileFor(
  origin: number | null, state: JobState, outputs: ClipOutput[],
): Tile | null {
  // A render is waiting for a worker. Nothing is made yet, and the files still
  // on the record are the ones it is about to delete. Said as "waiting" and not
  // as no column at all, so the cards do not jump when the first one starts.
  if (state === "queued") return origin === null ? "missing" : "waiting";
  if (!filesFollowList(state)) return null;
  if (fileFor(origin, state, outputs)) return "video";
  if (state !== "rendering" || origin === null) return "missing";
  // Files arrive in list order, so the count is the place of the next one.
  return origin === outputs.length ? "making" : "waiting";
}

/** Files that cannot be tied to the list, to be shown on their own.
 *
 * Everything on the record once nothing is running and the files may be older
 * than the list: after a save, or after a render that stopped or failed. Not
 * while one is waiting to start, because those files are about to go. */
export function earlierFiles(state: JobState, outputs: ClipOutput[]): ClipOutput[] {
  return RUNNING_STATES.has(state) || filesFollowList(state) ? [] : outputs;
}
