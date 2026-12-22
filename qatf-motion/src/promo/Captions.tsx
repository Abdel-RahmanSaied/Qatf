import { useMemo } from "react";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { fitCaption } from "../layout.mjs";
import { clamp, reads, WHITE } from "../look";
import type { PromoManifest } from "../promo-manifest.mjs";
import { pages, POP_SECONDS, wordState } from "../promo-schedule.mjs";
import { DISPLAY, displayWidth, EDGE, POP, YELLOW } from "./look";
import { Runs } from "./Runs";

// Word by word, low on the chest: white with a dark edge that reads over any picture,
// the word being spoken in yellow.

const LINE = { width: 860, gap: 26, max: 104, maxRows: 2 };
const TOP = 1270, ROW = 130;

export const Captions = ({ m }: { m: PromoManifest }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const all = useMemo(
    () => pages(m).map((page) => ({ page, ...fitCaption(page.words.map((i) => displayWidth(m.words[i].text)), LINE) })),
    [m],
  );
  const t = frame / fps;
  const up = all.find(({ page }) => t >= page.start && t < page.end);
  if (!up) return null;
  const { page, size, rows } = up;
  return (
    <div
      {...reads(m.direction)}
      style={{
        position: "absolute", left: 110, top: TOP, width: LINE.width,
        fontFamily: DISPLAY, fontSize: size, lineHeight: `${ROW}px`, color: WHITE, whiteSpace: "pre",
        filter: "drop-shadow(0px 6px 0px rgba(0, 0, 0, 0.55)) drop-shadow(0px 10px 26px rgba(0, 0, 0, 0.45))",
      }}
    >
      {rows.map((row, r) => (
        <div key={r} style={{ display: "flex", justifyContent: "center", gap: LINE.gap }}>
          {row.map((k) => {
            const word = m.words[page.words[k]];
            const state = wordState(m, page, k, t);
            return (
              <span
                key={k}
                style={{
                  // An unspoken word keeps its place, so the line never reflows.
                  opacity: state === "unspoken" ? 0 : 1, color: state === "speaking" ? YELLOW : undefined,
                  WebkitTextStroke: `12px ${EDGE}`, paintOrder: "stroke fill",
                  scale: interpolate(t - word.start, [0, POP_SECONDS], [0.72, 1], { ...clamp, easing: POP }),
                }}
              >
                <Runs text={word.text} direction={m.direction} />
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
};
