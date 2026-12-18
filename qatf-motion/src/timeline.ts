import type { Manifest } from "./manifest.mjs";
import { BIG_FADE, BIG_HOLD, BIG_LEAD, type CaptionLine, endStart, frameAt, openFrame, screenPlan, shots } from "./schedule.mjs";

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
  captions: CaptionLine[];
};

/** Share `list` out evenly over `rows` rows, as the reference set its big lines. */
const spread = <T,>(list: T[], rows: number): T[][] => {
  const per = list.length / rows;
  return Array.from({ length: rows }, (_, r) => list.slice(Math.round(r * per), Math.round((r + 1) * per)));
};

/** `measure`: the width of a caption's text in the font it is drawn in. */
export const timeline = (m: Manifest, measure: (text: string) => number): Timeline => {
  const fps = m.fps;
  const plan = screenPlan(m, measure);
  const big = plan.big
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
    openAt: openFrame(m),
    closeAt: m.end_card ? Math.round(endStart(m) * fps) : Infinity,
    // A shot that starts with the clip has already landed: no zoom blur on the thumbnail.
    shots: shots(m.pauses, m.duration).map((s) => ({
      at: s.at > 0 ? Math.round(s.at * fps) - 2 : -SNAP_FRAMES,
      zoom: s.zoom,
    })),
    big,
    captions: plan.captions,
  };
};

/**
 * The big line up at `frame`, with `lead` frames before its first word and `tail`
 * after it leaves. Only ever one: a later line takes the screen from the fade of
 * the one before it.
 */
export const bigAt = (t: Timeline, frame: number, lead: number, tail: number) => {
  const b = t.big.filter((x) => frame >= x.start * t.fps - lead).at(-1);
  return b && frame < frameAt(b.until * t.fps + tail) ? b : undefined;
};

/** The caption line up at `frame`, or -1: `screenPlan` never puts one under a big line. */
export const captionAt = (t: Timeline, frame: number) => t.captions.findIndex((l) => frame >= l.from && frame < l.to);

/**
 * How dark the picture is behind a big line, 0 to 1. It stays dark between two
 * lines less than half a second apart: nothing is drawn there, and the picture
 * would only flash.
 */
export const dimAt = (t: Timeline, frame: number) => {
  const ramp = (from: number, frames: number) => Math.min(1, Math.max(0, (frame - from) / frames));
  return t.big.reduce((most, b, i) => {
    const up = ramp(b.start * t.fps - BIG_LEAD, BIG_LEAD * 2);
    const next = t.big[i + 1];
    const soon = next && next.start - b.until < BIG_HOLD;
    const down = soon ? next.until * t.fps : b.until * t.fps;
    return Math.max(most, Math.min(up, 1 - ramp(down, BIG_FADE)));
  }, 0);
};
