import { useMemo } from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { balanceLines, BAR_MARGIN, endCardParts, TITLE_LEADING, titleLines, titleStack } from "./layout.mjs";
import { clamp, fontFamily, INK, inkOf, OUT, reads, SAFFRON, widthOf } from "./look";
import type { Manifest } from "./manifest.mjs";
import type { Timeline } from "./timeline";

/** The title stands between its top and the speaker's window at 850, with room to spare. */
const TITLE_WIDTH = 920, TITLE_MAX = 172, TITLE_TOP = 100, TITLE_HEIGHT = 726;
const END_WIDTH = 920, END_MAX = 124, END_MIN = 96, END_LINES = 3;
/** Width of `text` at size 100: every size here scales from it. */
const at100 = (text: string) => widthOf(text, 100, 800);
/** Largest size up to `max` at which every one of `lines` fits `width`. */
const fitSize = (lines: string[], width: number, max: number) =>
  Math.min(max, ...lines.map((l) => (width / at100(l)) * 100));

export const Title = ({ m, t }: { m: Manifest; t: Timeline }) => {
  const frame = useCurrentFrame();
  // Lines are broken for the largest size; a line still too wide (the accent is
  // never wrapped, and a fourth line is folded back) shrinks the whole title.
  const { lines, size } = useMemo(() => {
    const split = titleLines(m.title, m.title_accent, (s) => (at100(s) * TITLE_MAX) / 100, TITLE_WIDTH);
    const inks = split.map((l) => ({ ...inkOf(l.text), accent: l.accent }));
    const { rows, bottom } = titleStack(inks, inkOf("").font);
    const size = Math.min(fitSize(split.map((l) => l.text), TITLE_WIDTH, TITLE_MAX), TITLE_HEIGHT / bottom);
    return { size, lines: split.map((l, i) => ({ ...l, ink: inks[i], ...rows[i] })) };
  }, [m.title, m.title_accent]);
  if (frame > t.openAt + 12) return null;
  // Fully readable on the first frame: that frame is the clip's thumbnail.
  const rtl = m.title_direction === "rtl";
  const swipe = interpolate(frame, [9, 22], [0, 1], { ...clamp, easing: OUT });
  return (
    <div
      {...reads(m.title_direction)}
      style={{
        position: "absolute", left: 80, width: TITLE_WIDTH, top: TITLE_TOP, fontFamily, fontWeight: 800, fontSize: size,
        lineHeight: TITLE_LEADING, color: INK, whiteSpace: "nowrap",
        translate: interpolate(frame, [t.openAt - 2, t.openAt + 12], ["0px 0px", "0px -900px"], {
          ...clamp,
          easing: (x) => x * x * x,
        }),
      }}
    >
      {lines.map((line, i) => {
        // The line's box, and the bar round its ink, from the baseline worked out for it.
        const top = (line.baseline - lines[0].baseline) * size;
        const boxLeft = rtl ? TITLE_WIDTH - (at100(line.text) * size) / 100 : 0;
        const barLeft = boxLeft + (line.ink.left - BAR_MARGIN) * size;
        const barWidth = (line.ink.right - line.ink.left + BAR_MARGIN * 2) * size;
        return (
          <div
            key={i}
            style={{
              position: "absolute", top, left: 0, width: TITLE_WIDTH,
              translate: interpolate(frame, [i * 2, 12 + i * 2], [`0px ${18 + i * 10}px`, "0px 0px"], { ...clamp, easing: OUT }),
            }}
          >
            {line.bar ? (
              <div
                style={{
                  position: "absolute", left: barLeft + (rtl ? barWidth * (1 - swipe) : 0), width: barWidth * swipe,
                  top: line.bar.top * size - top, height: (line.bar.bottom - line.bar.top) * size,
                  background: INK, borderRadius: size * 0.2,
                }}
              />
            ) : null}
            <span style={{ position: "relative", color: line.accent && swipe > 0.45 ? SAFFRON : INK }}>{line.text}</span>
          </div>
        );
      })}
    </div>
  );
};

type End = NonNullable<Manifest["end_card"]>;

export const EndCard = ({ end, t, rtl }: { end: End; t: Timeline; rtl: boolean }) => {
  const frame = useCurrentFrame() - t.closeAt;
  const { lines, size } = useMemo(() => endTitle(end.title), [end.title]);
  if (frame < 14) return null;
  const has = endCardParts(end);
  const rise = (at: number) => ({
    opacity: interpolate(frame, [at, at + 7], [0, 1], clamp),
    translate: interpolate(frame, [at, at + 15], ["0px 60px", "0px 0px"], { ...clamp, easing: OUT }),
  });
  return (
    <div
      dir={rtl ? "rtl" : "ltr"}
      lang={rtl ? "ar" : undefined}
      style={{ position: "absolute", left: 80, width: END_WIDTH, top: 960, textAlign: "center", fontFamily, color: INK }}
    >
      <div style={{ fontWeight: 600, fontSize: 52, lineHeight: 1.4, ...rise(14) }}>{end.label}</div>
      {has.title ? (
        <div {...reads(end.title_direction)} style={{ fontWeight: 800, fontSize: size, lineHeight: 1.28, marginTop: 26, whiteSpace: "nowrap", ...rise(18) }}>
          {lines.map((line, i) => (
            <div key={i}>{line}</div>
          ))}
        </div>
      ) : null}
      {has.handle ? (
        <div
          dir="ltr"
          style={{
            // With no title between them, a little more air under the label.
            display: "inline-block", marginTop: has.title ? 64 : 90, padding: "24px 44px", borderRadius: 999, background: INK, color: SAFFRON,
            fontWeight: 600, fontSize: 46, lineHeight: 1.2, ...rise(25),
          }}
        >
          {end.handle}
        </div>
      ) : null}
    </div>
  );
};

/**
 * The source title in as few lines as keep it large: one if it fits at full
 * size, else the fewest (up to three) whose widest line still sets it at
 * END_MIN or more. The widest line sets the size, so every line fits.
 */
const endTitle = (title: string) => {
  for (let n = 1; ; n++) {
    const lines = balanceLines(title, at100, n);
    const size = fitSize(lines, END_WIDTH, END_MAX);
    if (size >= END_MIN || n >= END_LINES) return { lines, size };
  }
};
