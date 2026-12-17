import { useMemo } from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { breakCaptionLines } from "./layout.mjs";
import { clamp, fontFamily, INK, OUT, SAFFRON, WHITE, widthOf } from "./look";
import type { Manifest } from "./manifest.mjs";
import { bigAt, OPEN_FRAMES, type Timeline } from "./timeline";

const SIZE = 80, GAP = 32, PAD = 40, MAX = 840, HEIGHT = 160, PILL = 118;
type Item = { text: string; start: number; x: number; w: number };
type Line = { items: Item[]; width: number; start: number; end: number };

const measure = (text: string) => widthOf(text, SIZE, 600);

/** Lines break where the speaker breathes first, and where they stop fitting second. */
const layout = (m: Manifest, t: Timeline): Line[] => {
  const rtl = m.direction === "rtl";
  const skip = new Set(t.big.flatMap((b) => b.covers));
  const lines: Line[] = breakCaptionLines(m.words, m.pauses, measure, MAX, skip).map((row) => {
    const widths = row.map((i) => measure(m.words[i].text));
    const width = widths.reduce((s, w) => s + w, 0) + GAP * (row.length - 1);
    // Words are laid out in reading order: from the right edge on RTL, from the left on LTR.
    let x = rtl ? width : 0;
    const items = row.map((i, n) => {
      const w = widths[n];
      if (rtl) x -= w;
      const item = { text: m.words[i].text, start: m.words[i].start, x, w };
      x += rtl ? -GAP : w + GAP;
      return item;
    });
    return { items, width, start: items[0].start, end: 0 };
  });
  const bigStarts = t.big.map((b) => b.start - 0.1);
  lines.forEach((l, i) => {
    const last = l.items[l.items.length - 1].start;
    const breath = m.pauses.find(([a]) => a > last)?.[0] ?? t.speech;
    const nextBig = bigStarts.find((s) => s > last) ?? Infinity;
    l.end = Math.min(lines[i + 1]?.start ?? t.speech, breath + 0.25, nextBig);
    // The window is about to move: leave before it does.
    if (l.start * t.fps < t.openAt) l.end = Math.min(l.end, t.openAt / t.fps);
  });
  return lines;
};

export const Captions = ({ m, t }: { m: Manifest; t: Timeline }) => {
  const frame = useCurrentFrame();
  const lines = useMemo(() => layout(m, t), [m, t]);
  const { fps } = t;
  const rtl = m.direction === "rtl";
  const sec = frame / fps;
  // Captions step aside while a big line holds the screen. Its 4-frame fade-out
  // is left as the crossfade into the next caption, as in the approved clip.
  if (bigAt(t, frame, 2, 0)) return null;
  const i = lines.findIndex((l) => sec >= l.start - 0.04 && sec < l.end);
  if (i < 0) return null;
  const line = lines[i];
  const start = Math.round(line.start * fps) - 1;
  const follows = i > 0 && line.start - lines[i - 1].end < 0.05;
  const settle = interpolate(frame, [start, start + 7], [0, 1], { ...clamp, easing: OUT });

  const boxWidth = (follows ? lines[i - 1].width + (line.width - lines[i - 1].width) * settle : line.width) + PAD * 2;
  const a = line.items.reduce((f, w, n) => (sec >= w.start - 0.02 ? n : f), 0);
  const now = line.items[a];
  // The pill grows out of the edge the line is read from.
  const from = a > 0 ? line.items[a - 1] : { x: rtl ? now.x + now.w : now.x, w: 0 };
  const slide = interpolate(frame, [now.start * fps - 1, now.start * fps + 4], [0, 1], { ...clamp, easing: OUT });
  const pillX = from.x + (now.x - from.x) * slide;
  const pillW = from.w + (now.w - from.w) * slide;

  // In the opening the captions sit inside the window.
  const top = frame < t.openAt + OPEN_FRAMES ? 1560 : 1270;
  const left = (boxWidth - line.width) / 2;
  const text = (color: string) =>
    line.items.map((w, n) => (
      <span
        key={n}
        style={{
          position: "absolute", left: left + w.x, width: w.w, top: 0, height: HEIGHT, lineHeight: `${HEIGHT - 4}px`,
          whiteSpace: "nowrap", fontFamily, fontWeight: 600, fontSize: SIZE, color,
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
            position: "absolute", inset: 0, background: SAFFRON,
            clipPath: `inset(${(HEIGHT - PILL) / 2}px ${boxWidth - (left + pillX + pillW + 18)}px ${(HEIGHT - PILL) / 2}px ${left + pillX - 18}px round 26px)`,
          }}
        >
          {text(INK)}
        </div>
      ) : null}
    </div>
  );
};
