import { useMemo } from "react";
import { AbsoluteFill, Easing, Img, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { coverOffset, fitText } from "../layout.mjs";
import { clamp, reads, WHITE } from "../look";
import type { PromoManifest } from "../promo-manifest.mjs";
import { HEADER_FADE } from "../promo-schedule.mjs";
import { COLUMN, DISPLAY, displayWidth, enter, PAPER, POP, RED, TEXT, textWidth, TITLE_SHADOW } from "./look";
import { Runs } from "./Runs";

// Where to go: the thumbnail as a video card with a play button, so it is the picture
// people will see on YouTube, what to do above it, and what to look for below it.

const CTA = { width: COLUMN.width, height: 286, max: 124, leading: 1.15, maxLines: 4, accentLine: true };
const CARD = { width: COLUMN.width, height: 518 };
const TITLE = { width: COLUMN.width, height: 240, max: 46, leading: 1.45, maxLines: 6 };
/** What the hint's padding, border, icon and gap leave for its text. */
const SEARCH = { width: COLUMN.width - 68 - 50, height: 107, max: 38, leading: 1.4, maxLines: 3 };

/** `thumbnail`: undefined when there is none, and `frame`, the first of the video, stands in for it. */
type Props = { m: PromoManifest; thumbnail?: string; frame: string };

/** Its own clock starts with its fade-in, over the last frames of the speech. */
export const EndCard = ({ m, thumbnail, frame: firstFrame }: Props) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { cta, title, search } = useMemo(
    () => ({
      cta: fitText(m.cta, m.cta_accent, { ...CTA, measure: displayWidth }),
      title: fitText(m.episode_title, "", { ...TITLE, measure: textWidth }),
      search: fitText(m.search, "", { ...SEARCH, measure: textWidth }),
    }),
    [m],
  );
  const picture = thumbnail ?? firstFrame;
  return (
    <AbsoluteFill style={{ opacity: interpolate(frame, [0, HEADER_FADE], [0, 1], clamp) }}>
      <Img
        src={picture}
        style={{
          position: "absolute", left: -80, top: -80, width: 1240, height: 2080, objectFit: "cover",
          filter: "blur(40px) brightness(0.4) saturate(1.2)",
        }}
      />
      <div
        {...reads(m.direction)}
        style={{
          position: "absolute", ...COLUMN, top: 270, display: "flex", flexDirection: "column", alignItems: "center", gap: 44,
          textAlign: "center", whiteSpace: "pre", color: WHITE,
        }}
      >
        {cta.lines.length ? (
          <div
            style={{
              fontFamily: DISPLAY, fontSize: cta.size, lineHeight: CTA.leading, filter: TITLE_SHADOW,
              ...enter(frame, 0.1 * fps, 0.4 * fps, 0.6 * fps, 40),
            }}
          >
            {cta.lines.map((line, i) => (
              <div key={i}>
                <Runs {...line} direction={m.direction} />
              </div>
            ))}
          </div>
        ) : null}
        <div
          style={{
            position: "relative", ...CARD, marginBottom: 40, ...enter(frame, 0.25 * fps, 0.55 * fps, 0.9 * fps, 80),
            scale: interpolate(frame, [0.25 * fps, 0.9 * fps], [0.86, 1], { ...clamp, easing: POP, output: "perceptual-scale" }),
          }}
        >
          <div style={{ position: "absolute", inset: 0, borderRadius: 32, overflow: "hidden", boxShadow: "0px 30px 80px rgba(0, 0, 0, 0.6)" }}>
            {thumbnail ? (
              <Img src={thumbnail} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
            ) : (
              <Img src={firstFrame} style={{ position: "absolute", left: 0, top: faceTop(m.face.y), width: CARD.width, height: FRAME_HEIGHT }} />
            )}
            {m.length_label ? (
              <div
                dir="ltr"
                style={{
                  position: "absolute", right: 18, bottom: 16, padding: "2px 12px 4px", borderRadius: 8,
                  backgroundColor: "rgba(0, 0, 0, 0.8)", fontFamily: TEXT, fontWeight: 700, fontSize: 32, lineHeight: 1.3,
                }}
              >
                {m.length_label}
              </div>
            ) : null}
          </div>
          {/* On the card's bottom edge: in its middle it would cover the thumbnail's own words. */}
          <PlayButton />
        </div>
        {title.lines.length ? (
          <div
            {...reads(m.title_direction)}
            style={{
              fontFamily: TEXT, fontWeight: 700, fontSize: title.size, lineHeight: TITLE.leading, color: PAPER,
              opacity: interpolate(frame, [0.6 * fps, 0.95 * fps], [0, 1], clamp),
            }}
          >
            {title.lines.map((line, i) => (
              <div key={i}>
                <Runs {...line} direction={m.title_direction} />
              </div>
            ))}
          </div>
        ) : null}
        {search.lines.length ? (
          <div
            style={{
              display: "flex", alignItems: "center", gap: 16, padding: "10px 32px 14px", borderRadius: 60,
              backgroundColor: "rgba(255, 255, 255, 0.12)", border: "2px solid rgba(255, 255, 255, 0.35)",
              fontFamily: TEXT, fontWeight: 700, fontSize: search.size, lineHeight: SEARCH.leading,
              ...enter(frame, 0.85 * fps, 1.2 * fps, 1.3 * fps, 24),
            }}
          >
            <svg width="34" height="34" viewBox="0 0 34 34" style={{ flexShrink: 0 }}>
              <circle cx="14" cy="14" r="10.5" fill="none" stroke={WHITE} strokeWidth="4" />
              <path d="M 22 22 L 31 31" stroke={WHITE} strokeWidth="4.5" strokeLinecap="round" />
            </svg>
            <div>
              {search.lines.map((line, i) => (
                <div key={i}>
                  <Runs {...line} direction={m.direction} />
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};

/** The first frame is upright: at the card's width it is much taller, so the card shows its face. */
const FRAME_HEIGHT = (CARD.width * 1920) / 1080;
const faceTop = (y: number) => coverOffset(CARD.height, FRAME_HEIGHT, CARD.height * 0.45, y);

const PlayButton = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const beats = [1.1, 1.3, 1.55, 2.7, 2.9, 3.15].map((s) => s * fps);
  return (
    <div style={{ position: "absolute", left: "50%", top: "100%", translate: "-50% -50%" }}>
      <div
        style={{
          width: 168, height: 118, borderRadius: 36, backgroundColor: RED, display: "flex", alignItems: "center", justifyContent: "center",
          boxShadow: "0px 12px 34px rgba(0, 0, 0, 0.45)",
          scale: interpolate(frame, beats, [1, 1.14, 1, 1, 1.14, 1], { ...clamp, easing: Easing.bezier(0.45, 0, 0.55, 1), output: "perceptual-scale" }),
        }}
      >
        <svg width="52" height="60" viewBox="0 0 52 60" style={{ marginLeft: 8 }}>
          <path d="M 0 0 L 52 30 L 0 60 Z" fill={WHITE} />
        </svg>
      </div>
    </div>
  );
};
