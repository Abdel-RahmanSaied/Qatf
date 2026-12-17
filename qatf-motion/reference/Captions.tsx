import { interpolate, useCurrentFrame } from "remotion";
import { bigLines, FPS, pauses, SPEECH_SECONDS, words, type Word } from "./clip";
import { clamp, fontFamily, INK, OUT, SAFFRON, WHITE, widthOf } from "./look";
import { OPEN_AT, OPEN_FRAMES } from "./Speaker";

const SIZE = 80, GAP = 32, PAD = 40, MAX = 840, HEIGHT = 160, PILL = 118;
type Line = { items: (Word & { x: number; w: number })[]; width: number; start: number; end: number };

const big = new Set(bigLines.flatMap((b) => b.rows.flatMap(([a, z]) => Array.from({ length: z - a + 1 }, (_, i) => a + i))));

/** Lines break where the speaker breathes first, and where they stop fitting second. */
const layout = (): Line[] => {
  const groups: Word[][] = [];
  let prev = -2;
  words.forEach((w, i) => {
    if (big.has(i)) return;
    const breath = prev >= 0 && pauses.some(([a, b]) => words[prev].start < a && w.start >= b - 0.12);
    if (prev !== i - 1 || breath) groups.push([]);
    groups[groups.length - 1].push(w);
    prev = i;
  });
  const lines: Line[] = [];
  for (const group of groups) {
    const total = (ws: Word[]) => ws.reduce((s, w) => s + widthOf(w.text, SIZE, 600), 0) + GAP * (ws.length - 1);
    // Share the words out evenly, so a phrase never ends on one stray word.
    let rows = 1;
    let split: Word[][] = [group];
    while (split.some((r) => total(r) > MAX || r.length > 4)) {
      rows++;
      const per = group.length / rows;
      split = Array.from({ length: rows }, (_, r) => group.slice(Math.round(r * per), Math.round((r + 1) * per)));
    }
    for (const row of split) {
      const width = total(row);
      let x = width;
      const items = row.map((w) => {
        const ww = widthOf(w.text, SIZE, 600);
        x -= ww;
        const item = { ...w, x, w: ww };
        x -= GAP;
        return item;
      });
      lines.push({ items, width, start: row[0].start, end: 0 });
    }
  }
  lines.forEach((l, i) => {
    const last = l.items[l.items.length - 1].start;
    const breath = pauses.find(([a]) => a > last)?.[0] ?? SPEECH_SECONDS;
    const nextBig = bigLines.map((b) => words[b.rows[0][0]].start - 0.1).find((t) => t > last) ?? 1e9;
    l.end = Math.min(lines[i + 1]?.start ?? SPEECH_SECONDS, breath + 0.25, nextBig);
    // The window is about to move: leave before it does.
    if (l.start * FPS < OPEN_AT) l.end = Math.min(l.end, OPEN_AT / FPS);
  });
  return lines;
};

let cached: Line[] | null = null;

export const Captions = () => {
  const frame = useCurrentFrame();
  const t = frame / FPS;
  const lines = (cached ??= layout());
  const i = lines.findIndex((l) => t >= l.start - 0.04 && t < l.end);
  if (i < 0) return null;
  const line = lines[i];
  const start = Math.round(line.start * FPS) - 1;
  const follows = i > 0 && line.start - lines[i - 1].end < 0.05;
  const settle = interpolate(frame, [start, start + 7], [0, 1], { ...clamp, easing: OUT });

  const boxWidth = (follows ? lines[i - 1].width + (line.width - lines[i - 1].width) * settle : line.width) + PAD * 2;
  const a = line.items.reduce((f, w, n) => (t >= w.start - 0.02 ? n : f), 0);
  const now = line.items[a];
  const from = a > 0 ? line.items[a - 1] : { x: now.x + now.w, w: 0 };
  const slide = interpolate(frame, [now.start * FPS - 1, now.start * FPS + 4], [0, 1], { ...clamp, easing: OUT });
  const pillX = from.x + (now.x - from.x) * slide;
  const pillW = from.w + (now.w - from.w) * slide;

  // In the opening the captions sit inside the window.
  const top = frame < OPEN_AT + OPEN_FRAMES ? 1560 : 1270;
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
      dir="rtl"
      lang="ar"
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
