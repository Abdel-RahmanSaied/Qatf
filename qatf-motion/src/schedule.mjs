// When things happen. Pure: seconds in, seconds out, no frames and no React.

export const ZOOMS = [1, 1.17, 1.05, 1.24, 1.1];
export const END_SECONDS = 3.2;
const BIG_TAIL = 0.8;

/**
 * @typedef {{ duration: number, end_card?: unknown }} Timed
 * @typedef {[number, number]} Pause
 */

/** The opening window opens during the first pause after 2s, so the move lands in silence. */
const opening = (/** @type {Pause[]} */ pauses) => pauses.find(([a]) => a > 2);

/**
 * Second at which the opening window starts to open.
 * @param {Pause[]} pauses
 * @param {number} duration
 */
export const expandAt = (pauses, duration) => opening(pauses)?.[0] ?? Math.min(2.5, duration / 2);

/**
 * Camera shots: one per pause from the opening on, each starting as the pause ends.
 * @param {Pause[]} pauses
 * @param {number} duration
 * @returns {{ at: number, zoom: number }[]}
 */
export const shots = (pauses, duration) => {
  const open = opening(pauses);
  const list = open
    ? pauses
        .filter(([a, b]) => a >= open[0] && b < duration)
        .map(([, b], i) => ({ at: b, zoom: ZOOMS[i % ZOOMS.length] }))
    : [];
  return list.length ? list : [{ at: 0, zoom: 1 }];
};

/**
 * When each big line leaves. A caption track gives word STARTS only (an end is the
 * next start), so the end of a phrase is the pause that follows its last word.
 * @param {{ from: number, to: number }[]} emphasis
 * @param {{ start: number }[]} words
 * @param {Pause[]} pauses
 */
export const bigLineWindows = (emphasis, words, pauses) =>
  emphasis.map(({ from, to }) => {
    const last = words[to].start;
    const pause = pauses.find(([a]) => a > last);
    return { from, to, start: words[from].start, until: pause ? pause[1] : last + BIG_TAIL };
  });

/** @param {Timed} m */
export const endStart = (m) => m.duration;

/** @param {Timed} m */
export const totalSeconds = (m) => m.duration + (m.end_card ? END_SECONDS : 0);
