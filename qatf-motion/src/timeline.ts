import type { Manifest } from "./manifest.mjs";
import { bigLineWindows, endStart, expandAt, shots } from "./schedule.mjs";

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
  const big = bigLineWindows(m.emphasis, m.words, m.pauses, m.duration)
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

/** The big line up at `frame`, with `lead` frames before its first word and `tail` after it leaves. */
export const bigAt = (t: Timeline, frame: number, lead: number, tail: number) =>
  t.big.find((b) => frame >= b.start * t.fps - lead && frame < b.until * t.fps + tail);
