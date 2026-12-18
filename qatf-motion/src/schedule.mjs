// When things happen. Pure: seconds in, seconds out, no frames and no React.

export const ZOOMS = [1, 1.17, 1.05, 1.24, 1.1];
export const END_SECONDS = 3.2;
const BIG_TAIL = 0.8;
/** Seconds the last row of a big line stays up once it has landed: about what two or three words take to read. */
export const BIG_HOLD = 0.5;
/** Frames a big line's word takes to land. */
export const BIG_ENTRANCE = 9;
/** Frames before its first word that a big line takes the screen. */
export const BIG_LEAD = 3;
/** Frames a big line takes to fade once it leaves. */
export const BIG_FADE = 4;
/**
 * A pause that starts later than this is too late to open on: the title would
 * sit over the speaker for as long as they talk without a break (26s on a real
 * clip). A chosen value; the approved clip opened at 3.31s.
 */
const OPEN_BY = 5;

/**
 * @typedef {{ duration: number, end_card?: unknown }} Timed
 * @typedef {[number, number]} Pause
 */

/** The opening window opens during the first pause after 2s, so the move lands in silence. */
const opening = (/** @type {Pause[]} */ pauses) => pauses.find(([a]) => a > 2 && a <= OPEN_BY);

/**
 * Second at which the opening window starts to open.
 * @param {Pause[]} pauses
 * @param {number} duration
 */
export const expandAt = (pauses, duration) => opening(pauses)?.[0] ?? Math.min(2.5, duration / 2);

/**
 * Camera shots: one per pause from the opening on, each starting as the pause ends.
 * With no pause to open on, the first shot starts with the clip.
 * @param {Pause[]} pauses
 * @param {number} duration
 * @returns {{ at: number, zoom: number }[]}
 */
export const shots = (pauses, duration) => {
  const open = expandAt(pauses, duration);
  const starts = pauses.filter(([a, b]) => a >= open && b < duration).map(([, b]) => b);
  if (!opening(pauses) || !starts.length) starts.unshift(0);
  return starts.map((at, i) => ({ at, zoom: ZOOMS[i % ZOOMS.length] }));
};

/**
 * When each big line shows. A phrase whose first word starts before the opening
 * window expands gets none: the title card is still up, and the two would overlap.
 *
 * It leaves at the end of the first pause that starts after its last word
 * starts, or when the next word starts, whichever comes first; with neither,
 * 0.8s after the last word starts. But never before its last row has been fully
 * on screen for BIG_HOLD: speech often runs straight on, and the row would be
 * gone as it landed. The captions wait that long (`captionTimes`). Two things
 * cut it shorter still: the clip's own end, and a big line close behind, which
 * keeps its start.
 *
 * A caption track gives word STARTS only (an end is the next start), so word
 * ends are not used here.
 * @param {{ from: number, to: number }[]} emphasis
 * @param {{ start: number }[]} words
 * @param {Pause[]} pauses
 * @param {number} duration
 * @param {number} fps
 */
export const bigLineWindows = (emphasis, words, pauses, duration, fps) => {
  const open = expandAt(pauses, duration);
  const kept = emphasis
    .filter(({ from }) => words[from].start >= open)
    .sort((a, b) => a.from - b.from);
  return kept.map(({ from, to }, i) => {
    const last = words[to].start;
    const pause = pauses.find(([a]) => a > last);
    const next = words[to + 1];
    const ends = [pause?.[1], next?.start].filter((x) => x !== undefined);
    const leave = ends.length ? Math.min(...ends) : last + BIG_TAIL;
    const read = last + BIG_ENTRANCE / fps + BIG_HOLD;
    const behind = i + 1 < kept.length ? words[kept[i + 1].from].start - BIG_LEAD / fps : Infinity;
    return { from, to, start: words[from].start, until: Math.min(Math.max(leave, read), behind, duration) };
  });
};

/** @param {Timed} m */
export const endStart = (m) => m.duration;

/** @param {Timed} m */
export const totalSeconds = (m) => m.duration + (m.end_card ? END_SECONDS : 0);
