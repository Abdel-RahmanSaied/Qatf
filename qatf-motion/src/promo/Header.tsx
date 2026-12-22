import { useMemo } from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { fitText } from "../layout.mjs";
import { clamp, reads, WHITE } from "../look";
import type { PromoManifest } from "../promo-manifest.mjs";
import { HEADER_FADE } from "../promo-schedule.mjs";
import { BRUSH, COLUMN, DISPLAY, displayWidth, enter, POP, RED, TEXT, textWidth, TITLE_SHADOW } from "./look";
import { Runs } from "./Runs";

// On screen for the whole speech: the show, the hook, and that the full episode is on
// YouTube, which is the point of the promo. It all stays above BOTTOM: the face is
// below it, and the platforms' own buttons cover the bottom of the frame.

const TOP = 112, BOTTOM = 520;
const SERIES = { width: COLUMN.width, height: 84, max: 42, leading: 1.4, maxLines: 2 };
const HOOK = { width: COLUMN.width, max: 128, leading: 1.2, maxLines: 4 };
/** At the hook's full size; a smaller hook gets a thinner brush, lifted less, or it would cross the letters. */
const BRUSH_WIDTH = 760, BRUSH_HEIGHT = 40, BRUSH_LIFT = 22;
/** A smaller hook leaves less air in its own line: this much is added above it. */
const HOOK_GAP = 16;
/** The brush under the approved hook, as a share of its line. A shorter hook gets a shorter brush. */
const BRUSH_SHARE = 0.94;
const PILL = { top: 24, padding: "8px 30px 12px", height: 74 };
/** What the pill's padding, triangle and gap leave for its text. */
const BADGE = { width: COLUMN.width - 60 - 40, height: 54, max: 38, leading: 1.4, maxLines: 1 };

const layout = (m: PromoManifest) => {
  const series = fitText(m.series, "", { ...SERIES, measure: textWidth });
  const badge = fitText(m.badge, "", { ...BADGE, measure: textWidth });
  // The hook takes what the other two leave.
  const used = series.lines.length * series.size * SERIES.leading + (BRUSH_HEIGHT - BRUSH_LIFT) + (badge.lines.length ? PILL.top + PILL.height : 0);
  const fitHook = (gap: number) => fitText(m.hook, m.hook_accent, { ...HOOK, height: BOTTOM - TOP - used - gap, measure: displayWidth });
  const full = fitHook(0);
  const gap = series.lines.length && full.size < HOOK.max ? HOOK_GAP : 0;
  const hook = gap ? fitHook(gap) : full;
  const widest = Math.max(0, ...hook.lines.map((l) => displayWidth(l.text) * hook.size));
  return { series, badge, hook, gap, brush: { width: Math.min(BRUSH_WIDTH, widest * BRUSH_SHARE), k: hook.size / HOOK.max } };
};

/** `end`: the frame by which it is gone. */
export const Header = ({ m, end }: { m: PromoManifest; end: number }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { series, badge, hook, gap, brush } = useMemo(() => layout(m), [m]);
  if (frame >= end) return null;
  return (
    <div style={{ position: "absolute", inset: 0, opacity: interpolate(frame, [end - HEADER_FADE, end], [1, 0], clamp) }}>
      <div
        style={{
          position: "absolute", left: 0, top: 0, width: 1080, height: 760,
          background: "linear-gradient(to bottom, rgba(8, 10, 14, 0.85) 0%, rgba(8, 10, 14, 0.6) 45%, rgba(8, 10, 14, 0) 100%)",
        }}
      />
      <div
        {...reads(m.direction)}
        style={{
          position: "absolute", ...COLUMN, top: TOP, display: "flex", flexDirection: "column", alignItems: "center",
          textAlign: "center", whiteSpace: "pre", color: WHITE,
        }}
      >
        {series.lines.length ? (
          <div style={{ fontFamily: TEXT, fontWeight: 700, fontSize: series.size, lineHeight: SERIES.leading, ...enter(frame, 0, 0.3 * fps, 0.4 * fps, -16) }}>
            {series.lines.map((line, i) => (
              <div key={i}>
                <Runs {...line} direction={m.direction} />
              </div>
            ))}
          </div>
        ) : null}
        {hook.lines.length ? (
          <div
            {...reads(m.hook_direction)}
            style={{
              fontFamily: DISPLAY, fontSize: hook.size, lineHeight: HOOK.leading, marginTop: gap, filter: TITLE_SHADOW,
              opacity: interpolate(frame, [0.05 * fps, 0.25 * fps], [0, 1], clamp),
              scale: interpolate(frame, [0.05 * fps, 0.45 * fps], [1.35, 1], { ...clamp, easing: POP, output: "perceptual-scale" }),
            }}
          >
            {hook.lines.map((line, i) => (
              <div key={i}>
                <Runs {...line} direction={m.hook_direction} />
              </div>
            ))}
          </div>
        ) : null}
        {hook.lines.length ? <Brush {...brush} rtl={m.hook_direction === "rtl"} /> : null}
        {badge.lines.length ? (
          <div
            style={{
              marginTop: PILL.top, display: "flex", alignItems: "center", gap: 16, padding: PILL.padding, borderRadius: 999,
              backgroundColor: RED, fontFamily: TEXT, fontWeight: 700, fontSize: badge.size, lineHeight: BADGE.leading,
              boxShadow: "0px 10px 30px rgba(0, 0, 0, 0.35)", ...enter(frame, 0.55 * fps, 0.8 * fps, 0.95 * fps, 24),
            }}
          >
            <svg width="24" height="28" viewBox="0 0 24 28">
              <path d="M 0 0 L 24 14 L 0 28 Z" fill={WHITE} />
            </svg>
            <span>
              <Runs {...badge.lines[0]} direction={m.direction} />
            </span>
          </div>
        ) : null}
      </div>
    </div>
  );
};

/** The stroke under the hook, drawn from the side the hook is read from. */
const Brush = ({ width, k, rtl }: { width: number; k: number; rtl: boolean }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const drawn = interpolate(frame, [0.35 * fps, 0.75 * fps], [0, 1], { ...clamp, easing: Easing.bezier(0.65, 0, 0.35, 1) });
  const height = BRUSH_HEIGHT * k;
  return (
    // The shape starts thick on its right. Left to right is its mirror image.
    <div style={{ width, height, marginTop: -BRUSH_LIFT * k, position: "relative", scale: rtl ? undefined : "-1 1" }}>
      <div style={{ position: "absolute", right: 0, top: 0, width: width * drawn, height, overflow: "hidden" }}>
        <svg
          width={width} height={height} viewBox={`0 0 ${BRUSH_WIDTH} ${BRUSH_HEIGHT}`} preserveAspectRatio="none"
          style={{ position: "absolute", right: 0, top: 0 }}
        >
          <path d="M 754 7 C 590 0, 360 5, 10 23 C 3 27, 5 36, 14 36 C 330 29, 560 29, 750 34 C 761 29, 762 13, 754 7 Z" fill={BRUSH} />
          <path d="M 700 31 C 520 30, 300 32, 90 36 C 300 35, 520 35, 700 34 Z" fill={BRUSH} opacity={0.7} />
        </svg>
      </div>
    </div>
  );
};
