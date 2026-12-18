import type { Manifest } from "./manifest.mjs";
import { BIG_FADE, BIG_LEAD, bigLineWindows, endStart, expandAt, shots } from "./schedule.mjs";

// The manifest's seconds turned into the frames the components move on. Pure:
// computed once per manifest, read by every component on every frame.

export const OPEN_FRAMES = 17;
export const CLOSE_FRAMES = 18;
/** Frames a zoom takes to land; a shot is cut this early so it lands on the pause end. */
export const SNAP_FRAMES = 6;
/** Most rows a big line is set in. */
const BIG_ROWS = 3;
/** A word ending in a tatweel is the mark of a cut-off stutter: never drawn, captions on or off. */
const isStutter = (text: string) => text.trimEnd().endsWith("\u0640");

export type BigWindow = {
  /** Seconds. */
  start: number;
  /** Seconds. */
  until: number;
  /** Word indexes per row; cut-off stutters are left out. */
  rows: number[][];
  /** Every index the phrase covers, drawn or not: the captions leave them all to the big line. */
  covers: number[];
};

export type Timeline = {
  fps: number;
  /** Seconds of speech; the end card follows it. */
  speech: number;
  /** Frame on which the opening window starts to open. */
  openAt: number;
  /** Frame on which the frame starts to shrink into the end card; never, without one. */
  closeAt: number;
  /** Camera shots, in frames. */
  shots: { at: number; zoom: number }[];
  big: BigWindow[];
};

/** Share `list` out evenly over `rows` rows, as the reference set its big lines. */
const spread = <T,>(list: T[], rows: number): T[][] => {
  const per = list.length / rows;
  return Array.from({ length: rows }, (_, r) => list.slice(Math.round(r * per), Math.round((r + 1) * per)));
};

export const timeline = (m: Manifest): Timeline => {
  const fps = m.fps;
  const big = bigLineWindows(m.emphasis, m.words, m.pauses, m.duration, fps)
    .map(({ from, to, start, until }) => {
      const covers = Array.from({ length: to - from + 1 }, (_, i) => from + i);
      // Not `caption`: that flag is about the captions, and a job with captions off still has big lines.
      const shown = covers.filter((i) => !isStutter(m.words[i].text));
      return { start, until, covers, rows: spread(shown, Math.min(BIG_ROWS, shown.length)) };
    })
    .filter((b) => b.rows.length > 0);
  return {
    fps,
    speech: m.duration,
    openAt: Math.round(expandAt(m.pauses, m.duration) * fps) - 1,
    closeAt: m.end_card ? Math.round(endStart(m) * fps) : Infinity,
    // A shot that starts with the clip has already landed: no zoom blur on the thumbnail.
    shots: shots(m.pauses, m.duration).map((s) => ({
      at: s.at > 0 ? Math.round(s.at * fps) - 2 : -SNAP_FRAMES,
      zoom: s.zoom,
    })),
    big,
  };
};

/**
 * The big line up at `frame`, with `lead` frames before its first word and `tail`
 * after it leaves. Only ever one: a later line takes the screen from the fade of
 * the one before it.
 */
export const bigAt = (t: Timeline, frame: number, lead: number, tail: number) => {
  const b = t.big.filter((x) => frame >= x.start * t.fps - lead).at(-1);
  return b && frame < b.until * t.fps + tail ? b : undefined;
};

export type CaptionTime = {
  /** Seconds. */
  start: number;
  /** Seconds. */
  end: number;
  /** Frame the line arrives on. */
  from: number;
  /** Straight after a line that was on screen: the box changes shape instead of arriving again. */
  follows: boolean;
};

/**
 * When each caption line (`rows` of word indexes) is up. A line whose first word
 * is spoken while a big line holds the screen arrives as the big line goes, with
 * whatever is left of its time.
 */
export const captionTimes = (m: Manifest, t: Timeline, rows: number[][]): CaptionTime[] => {
  const bigStarts = t.big.map((b) => b.start - 0.1);
  const lines = rows.map((row) => ({ start: m.words[row[0]].start, last: m.words[row[row.length - 1]].start }));
  const out: CaptionTime[] = [];
  lines.forEach(({ start, last }, i) => {
    const breath = m.pauses.find(([a]) => a > last)?.[0] ?? t.speech;
    const nextBig = bigStarts.find((s) => s > last) ?? Infinity;
    let end = Math.min(lines[i + 1]?.start ?? t.speech, breath + 0.25, nextBig);
    // The window is about to move: leave before it does.
    if (start * t.fps < t.openAt) end = Math.min(end, t.openAt / t.fps);
    const big = bigAt(t, start * t.fps, 0, BIG_FADE);
    const from = big ? Math.ceil(big.until * t.fps + BIG_FADE) : Math.round(start * t.fps) - 1;
    const before = out[i - 1];
    const follows = !big && before !== undefined && start - before.end < 0.05 && before.end * t.fps > before.from;
    out.push({ start, end, from, follows });
  });
  return out;
};

/** The caption line up at `frame`, or -1: never while any of a big line is on screen. */
export const captionAt = (times: CaptionTime[], t: Timeline, frame: number) => {
  if (bigAt(t, frame, BIG_LEAD, BIG_FADE)) return -1;
  const sec = frame / t.fps;
  return times.findIndex((l) => sec >= l.start - 0.04 && sec < l.end);
};
