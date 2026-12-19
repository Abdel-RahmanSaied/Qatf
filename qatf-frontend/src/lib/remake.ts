// What "make the clips again" sends. The server merges a partial body over the
// job's own options, so only a setting the reader changed travels: the rest can
// then never be overwritten by a default this page made up.
import type { ClipModel, JobOptions } from "../api/types";
import { clipForWire } from "./emphasis";
import type { DraftClip } from "./emphasis";
import type { FieldErrors } from "./rules";

/** The options making the clips reads. The others describe steps that are over
 * (the text, the choice of moments), and changing them here would do nothing. */
export const RENDER_FIELDS = [
  "finish", "template", "channel_handle", "music",
  "captions", "caption_style", "font", "per_line",
  "reframe", "track_tier", "resolution", "codec", "preset", "crf", "ten_bit",
] as const satisfies readonly (keyof JobOptions)[];

/** Shown only on a Finished job, so a half-typed one left behind is not sent. */
const FINISHED_ONLY: readonly string[] = ["template", "channel_handle", "music"];

export function renderChanges(saved: JobOptions, draft: JobOptions): Partial<JobOptions> {
  return Object.fromEntries(
    RENDER_FIELDS
      .filter((key) => draft.finish === "template" || !FINISHED_ONLY.includes(key))
      .filter((key) => draft[key] !== saved[key])
      .map((key) => [key, draft[key]]),
  );
}

/** Only the errors this panel can show: one in a field it leaves out would
 * block the button with nothing on screen to fix. */
export function renderErrors(errors: FieldErrors): FieldErrors {
  return Object.fromEntries(
    Object.entries(errors).filter(([key]) => (RENDER_FIELDS as readonly string[]).includes(key)));
}

/** Does the clip list on screen differ from the one the server would use? */
export function planChanged(draft: DraftClip[], stored: ClipModel[]): boolean {
  return JSON.stringify(draft.map(clipForWire)) !== JSON.stringify(stored.map(clipForWire));
}
