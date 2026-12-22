import type { Caption } from "@remotion/captions";
import { useMemo } from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { looks } from "./ClipArt";
import { clamp, fontFamily, INK, OUT, SAFFRON, WHITE, widthOf } from "./look";
import type { Manifest } from "./manifest.mjs";
import type { CaptionLine } from "./schedule.mjs";
import { captionAt, OPEN_FRAMES, type Timeline } from "./timeline";

const SIZE = 80, GAP = 32, PAD = 40, HEIGHT = 160, PILL = 118;
type Item = Caption & { x: number; w: number };
type Line = { items: Item[]; width: number } & CaptionLine;

export const captionWidth = (text: string, family = fontFamily) => widthOf(text, SIZE, 600, family);

/** Where each word of each caption line sits in its box. */
const layout = (m: Manifest, t: Timeline): Line[] => {
  const rtl = m.direction === "rtl";
  return t.captions.map((line) => {
    const { row } = line;
    const widths = row.map((i) => captionWidth(m.words[i].text, m.brand_font));
    const width = widths.reduce((s, w) => s + w, 0) + GAP * (row.length - 1);
    // Words are laid out in reading order: from the right edge on RTL, from the left on LTR.
    let x = rtl ? width : 0;
    const items = row.map((i, n) => {
      const w = widths[n];
      if (rtl) x -= w;
      const { text, start, end } = m.words[i];
      const item: Item = { text, startMs: start * 1000, endMs: end * 1000, timestampMs: null, confidence: null, x, w };
      x += rtl ? -GAP : w + GAP;
      return item;
    });
    return { items, width, ...line };
  });
};

export const Captions = ({ m, t }: { m: Manifest; t: Timeline }) => {
  const frame = useCurrentFrame();
  const lines = useMemo(() => layout(m, t), [m, t]);
  const { fps } = t;
  const rtl = m.direction === "rtl";
  const sec = frame / fps;
  const i = captionAt(t, frame);
  if (i < 0) return null;
  const line = lines[i];
  const { enter: start, follows } = line;
  const settle = interpolate(frame, [start, start + 7], [0, 1], { ...clamp, easing: OUT });

  const boxWidth = (follows ? lines[i - 1].width + (line.width - lines[i - 1].width) * settle : line.width) + PAD * 2;
  const a = line.items.reduce((f, w, n) => (sec * 1000 >= w.startMs - 20 ? n : f), 0);
  const now = line.items[a];
  // The pill grows out of the edge the line is read from.
  const from = a > 0 ? line.items[a - 1] : { x: rtl ? now.x + now.w : now.x, w: 0 };
  const at = now.startMs * fps / 1000;
  const slide = interpolate(frame, [at - 1, at + 4], [0, 1], { ...clamp, easing: OUT });
  const pillX = from.x + (now.x - from.x) * slide;
  const pillW = from.w + (now.w - from.w) * slide;

  // In the opening the captions sit inside the window. A line kept up over the
  // move stays where it is rather than jumping.
  const top = line.from < t.openAt || frame < t.openAt + OPEN_FRAMES ? 1560 : 1270;
  if (m.template !== "saffron") {
    const pulse = m.template === "pulse";
    const look = {...looks[m.template], accent: m.brand_color ?? looks[m.template].accent};
    const fit = Math.min(pulse ? 1.04 : 0.94, 874 / line.width);
    const pop = interpolate(frame, [at - 1, at + fps * 0.075, at + fps * 0.21], [0, 1, 0], clamp);
    // Keep the wash steady across consecutive rows. Fading it out and back
    // under every line made the lower part of bright footage flicker.
    const fadeIn = follows ? 1 : settle;
    const fadeOut = lines[i + 1]?.follows ? 1 : Math.min(1, (line.to - frame) / Math.max(1, fps * 0.12));
    return (
      <>
        <div style={{ position: "absolute", top: top - 238, width: 1080, height: HEIGHT + 476,
          background: `linear-gradient(transparent, ${look.dark} 47%, ${look.dark} 53%, transparent)`,
          opacity: (pulse ? 0.46 : 0.73) * Math.min(fadeIn, fadeOut) }} />
        <div dir={m.direction} lang={rtl ? "ar" : undefined} style={{
          position: "absolute", top, left: (1080 - line.width) / 2, width: line.width, height: HEIGHT,
          fontFamily: m.brand_font ?? fontFamily, fontWeight: 600, fontSize: SIZE, textAlign: "center", whiteSpace: "nowrap",
          scale: fit, translate: `0px ${(1 - settle) * (pulse ? 34 : 16)}px`, opacity: fadeIn,
        }}>
          {line.items.map((word, n) => {
            const active = a === n;
            const tile = active && pulse;
            return (
              <span key={n} style={{
                position: "absolute", left: word.x, top: 0, width: word.w, lineHeight: `${HEIGHT - 4}px`,
                translate: `0px ${tile ? -9 - pop * 9 : 0}px`,
                color: tile ? look.dark : active ? look.accent : look.text,
                textShadow: tile ? undefined : "0 3px 6px #000, 0 5px 22px #0009",
              }}>
                {tile && <span style={{
                  position: "absolute", inset: "17px -13px", background: look.accent,
                  boxShadow: `-5px 7px ${look.paper}`, rotate: "-3deg", scale: `1 ${1 + pop * 0.12}`,
                }} />}
                <span style={{ position: "relative" }}>{word.text}</span>
              </span>
            );
          })}
          {!pulse && <div style={{
            position: "absolute", height: 4, top: 143, left: pillX, width: pillW,
            borderRadius: 2, background: look.accent, boxShadow: `0 0 14px ${look.accent}88`,
          }} />}
        </div>
      </>
    );
  }
  const left = (boxWidth - line.width) / 2;
  const text = (color: string) =>
    line.items.map((w, n) => (
      <span
        key={n}
        style={{
          position: "absolute", left: left + w.x, width: w.w, top: 0, height: HEIGHT, lineHeight: `${HEIGHT - 4}px`,
          whiteSpace: "nowrap", fontFamily: m.brand_font ?? fontFamily, fontWeight: 600, fontSize: SIZE, color,
          translate: `0px ${interpolate(frame, [start + n, start + n + 7], [26, 0], { ...clamp, easing: OUT })}px`,
          opacity: interpolate(frame, [start + n, start + n + 4], [0, 1], clamp),
        }}
      >
        {w.text}
      </span>
    ));
  return (
    <div
      dir={m.direction}
      lang={rtl ? "ar" : undefined}
      style={{
        position: "absolute", top, left: 540 - boxWidth / 2, width: boxWidth, height: HEIGHT,
        borderRadius: 40, background: INK, overflow: "hidden",
        opacity: follows ? 1 : settle, scale: follows ? "1" : `${0.92 + 0.08 * settle}`,
      }}
    >
      {text(WHITE)}
      {/* The pill carries its own dark copy of the words, so a letter changes
          colour exactly where the pill's edge crosses it. */}
      {pillW > 4 ? (
        <div
          style={{
            position: "absolute", inset: 0, background: m.brand_color ?? SAFFRON,
            clipPath: `inset(${(HEIGHT - PILL) / 2}px ${boxWidth - (left + pillX + pillW + 18)}px ${(HEIGHT - PILL) / 2}px ${left + pillX - 18}px round 26px)`,
          }}
        >
          {text(INK)}
        </div>
      ) : null}
    </div>
  );
};
