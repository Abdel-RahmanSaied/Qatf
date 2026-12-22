import { useMemo } from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { looks, type Template } from "./ClipArt";
import { balanceLines, BAR_MARGIN, endCardParts, TITLE_LEADING, titleLines, titleStack } from "./layout.mjs";
import { clamp, fontFamily, INK, inkOf, OUT, reads, SAFFRON, widthOf } from "./look";
import type { Manifest } from "./manifest.mjs";
import type { Timeline } from "./timeline";

/** Leave room above the moving picture for each opening's title and trim. */
const TITLES = {
  saffron: { width: 920, maxSize: 172, height: 726, center: null },
  pulse: { width: 874, maxSize: 172, height: 590, center: 452 },
  cinema: { width: 860, maxSize: 126, height: 510, center: 434 },
};
const END_WIDTH = 920, END_MAX = 124, END_MIN = 96, END_LINES = 3;
/** Width of `text` at size 100: every size here scales from it. */
const at100 = (text: string) => widthOf(text, 100, 800);
/** Largest size up to `max` at which every one of `lines` fits `width`. */
const fitSize = (lines: string[], width: number, max: number) =>
  Math.min(max, ...lines.map((l) => (width / at100(l)) * 100));

export const Title = ({ m, t }: { m: Manifest; t: Timeline }) => {
  const frame = useCurrentFrame();
  const cinema = m.template === "cinema";
  const pulse = m.template === "pulse";
  const look = {...looks[m.template], accent: m.brand_color ?? looks[m.template].accent};
  const { width, maxSize, height, center } = TITLES[m.template];
  // Lines are broken for the largest size; a line still too wide (the accent is
  // never wrapped, and a fourth line is folded back) shrinks the whole title.
  const { lines, size, block } = useMemo(() => {
    const split = titleLines(m.title, m.title_accent, (s) => (at100(s) * maxSize) / 100, width);
    const inks = split.map((l) => ({ ...inkOf(l.text), accent: l.accent }));
    const { rows, bottom } = titleStack(inks, inkOf("").font);
    const size = Math.min(fitSize(split.map((l) => l.text), width, maxSize), height / bottom);
    return { size, block: bottom * size, lines: split.map((l, i) => ({ ...l, ink: inks[i], ...rows[i] })) };
  }, [m.title, m.title_accent, width, height, maxSize]);
  if (!lines.length || frame > t.openAt + 12) return null;
  // Fully readable on the first frame: that frame is the clip's thumbnail.
  const rtl = m.title_direction === "rtl";
  const swipe = interpolate(frame, [9, 22], [0, 1], { ...clamp, easing: OUT });
  const age = frame / t.fps;
  const exit = interpolate(frame, [t.openAt, t.openAt + 10], [0, 1], clamp);
  return (
    <div
      {...reads(m.title_direction)}
      style={{
        position: "absolute", left: (1080 - width) / 2, width, fontFamily, fontWeight: 800, fontSize: size,
        top: center === null ? 100 : center - block / 2,
        textAlign: cinema ? "center" : "start", lineHeight: TITLE_LEADING, color: look.text, whiteSpace: "nowrap",
        rotate: pulse ? "-3deg" : undefined, transformOrigin: `50% ${block / 2}px`,
        scale: cinema ? 0.96 + 0.04 * Math.min(1, age / 3) : undefined,
        opacity: cinema ? 1 - exit : undefined,
        translate: cinema ? `0px ${-55 * exit}px` : interpolate(frame, [t.openAt - 2, t.openAt + 12], ["0px 0px", "0px -900px"], {
          ...clamp,
          easing: (x) => x * x * x,
        }),
      }}
    >
      {lines.map((line, i) => {
        // The line's box, and the bar round its ink, from the baseline worked out for it.
        const top = (line.baseline - lines[0].baseline) * size;
        const boxLeft = rtl ? width - (at100(line.text) * size) / 100 : 0;
        const barLeft = boxLeft + (line.ink.left - BAR_MARGIN) * size;
        const barWidth = (line.ink.right - line.ink.left + BAR_MARGIN * 2) * size;
        return (
          <div
            key={i}
            style={{
              position: "absolute", top, left: 0, width,
              translate: pulse
                ? `${(i % 2 ? 1 : -1) * interpolate(age, [0, 0.2, 0.38], [30, -7, 0], clamp)}px 0px`
                : interpolate(frame, [i * 2, 12 + i * 2], [`0px ${18 + i * 10}px`, "0px 0px"], { ...clamp, easing: OUT }),
            }}
          >
            {line.bar && !cinema ? (
              <div
                style={{
                  position: "absolute", left: barLeft + (rtl && !pulse ? barWidth * (1 - swipe) : 0),
                  width: pulse ? barWidth : barWidth * swipe,
                  top: line.bar.top * size - top, height: (line.bar.bottom - line.bar.top) * size,
                  background: pulse ? look.accent : INK, borderRadius: pulse ? 0 : size * 0.2,
                  boxShadow: pulse ? `-10px 10px ${look.dark}` : undefined,
                }}
              />
            ) : null}
            <span style={{ position: "relative",
              color: !line.accent ? look.text : pulse ? look.dark : cinema ? look.accent : swipe > 0.45 ? m.brand_color ?? SAFFRON : INK,
            }}>{line.text}</span>
          </div>
        );
      })}
    </div>
  );
};

type End = NonNullable<Manifest["end_card"]>;

export const EndCard = ({ template, end, t, rtl }: { template: Template; end: End; t: Timeline; rtl: boolean }) => {
  const frame = useCurrentFrame() - t.closeAt;
  const look = looks[template];
  const pulse = template === "pulse";
  const cinema = template === "cinema";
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
      style={{ position: "absolute", left: 80, width: END_WIDTH, top: cinema ? 992 : 960, textAlign: "center", fontFamily, color: look.text }}
    >
      <div style={{ fontWeight: 600, fontSize: 52, lineHeight: 1.4,
        color: template === "saffron" ? INK : look.accent, ...rise(14) }}>{end.label}</div>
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
            display: "inline-block", marginTop: has.title ? 64 : 90, padding: "24px 44px",
            borderRadius: pulse ? 0 : 999, background: cinema ? "transparent" : pulse ? look.accent : INK,
            color: pulse ? look.dark : look.accent, rotate: pulse ? "-3deg" : undefined,
            fontWeight: 600, fontSize: Math.min(46, 82000 / widthOf(end.handle, 100, 600)), lineHeight: 1.2, ...rise(25),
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
