// What "make the clips again" sends. The server merges a partial body over the
// job's own options, so only a setting the reader changed travels: the rest can
// then never be overwritten by a default this page made up.
import type { ClipModel, JobKind, JobOptions } from "../api/types";
import { clipForWire } from "./emphasis";
import type { DraftClip } from "./emphasis";
import type { FieldErrors } from "./rules";

/** The options making the clips reads. The others describe steps that are over
 * (the text, the choice of moments), and changing them here would do nothing. */
export const RENDER_FIELDS = [
  "finish", "brand_color", "brand_font", "brand_logo", "template", "channel_handle", "music",
  "captions", "caption_style", "font", "per_line",
  "reframe", "track_tier", "resolution", "codec", "preset", "crf", "ten_bit",
] as const satisfies readonly (keyof JobOptions)[];

/** The same for a promo. The show name and the handle are the job's, not the plan's,
 * so this is the only way to change them. */
const PROMO_RENDER_FIELDS = [
  "series", "channel_handle",
  "reframe", "track_tier", "resolution", "codec", "preset", "crf",
] as const satisfies readonly (keyof JobOptions)[];

function renderFields(kind: JobKind): readonly (keyof JobOptions)[] {
  return kind === "promo" ? PROMO_RENDER_FIELDS : RENDER_FIELDS;
}

/** Shown only on a Finished job, so a half-typed one left behind is not sent. */
const FINISHED_ONLY: readonly string[] = ["brand_color", "brand_font", "brand_logo", "template", "channel_handle", "music"];

export function renderChanges(saved: JobOptions, draft: JobOptions): Partial<JobOptions> {
  return Object.fromEntries(
    renderFields(saved.kind)
      .filter((key) => saved.kind === "promo" || draft.finish === "template" || !FINISHED_ONLY.includes(key))
      .filter((key) => draft[key] !== saved[key])
      .map((key) => [key, draft[key]]),
  );
}

/** Only the errors this panel can show: one in a field it leaves out would
 * block the button with nothing on screen to fix. */
export function renderErrors(errors: FieldErrors, kind: JobKind = "clips"): FieldErrors {
  return Object.fromEntries(
    Object.entries(errors).filter(([key]) => (renderFields(kind) as readonly string[]).includes(key)));
}

/** Does the clip list on screen differ from the one the server would use? */
export function planChanged(draft: DraftClip[], stored: ClipModel[]): boolean {
  return JSON.stringify(draft.map(clipForWire)) !== JSON.stringify(stored.map(clipForWire));
}
