import { useState } from "react";
import { clipUrl } from "../api/client";
import type { ClipOutput, JobKind, JobState } from "../api/types";
import { useI18n } from "../i18n/I18nProvider";
import { stateName } from "../lib/display";
import { Icon } from "./Icon";
import type { IconName } from "./Icon";
import { TONE } from "./StateBadge";

/** One icon per state, for a job with nothing rendered yet. */
const GLYPH: Record<JobState, IconName> = {
  queued: "clock",
  fetching: "download",
  extracting: "audio",
  transcribing: "text",
  selecting: "scissors",
  planned: "film",
  rendering: "film",
  done: "check",
  failed: "x",
  cancelled: "ban",
};

/**
 * A 9:16 tile for a job: the first rendered clip if there is one, otherwise an
 * icon in the state's colour. Deliberately no autoplay and no controls — this
 * is a still identity for the row, not a player. The `.state--*` modifiers set
 * `color` only, which is all the icon needs. A file the browser cannot show
 * (deleted on the server, or a format it cannot play) falls back to the icon
 * instead of leaving an empty black tile.
 */
export function Thumb(
  { outputs, state, kind }: { outputs: ClipOutput[]; state: JobState; kind: JobKind },
) {
  const { t } = useI18n();
  const src = outputs.length > 0 ? clipUrl(outputs[0]) : null;
  // Remembered per file, so a new first clip gets its own chance.
  const [broken, setBroken] = useState<string | null>(null);
  if (src && broken !== src) {
    return (
      <div className="job-thumb">
        <video src={src} preload="metadata" muted playsInline onError={() => setBroken(src)} />
      </div>
    );
  }
  return (
    <div className="job-thumb">
      <span className={`job-thumb-glyph ${TONE[state]}`}>
        <Icon name={GLYPH[state]} size={22} label={stateName(t, state, kind)} />
      </span>
    </div>
  );
}
