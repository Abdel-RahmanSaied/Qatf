// When things happen in a promo. Pure: no React and no font, so the template and
// the sounds share it. Seconds, on the promo's own timeline.
//
// The prepared video changes piece on the frame NEAREST a cut, which can come up to
// half a frame before the cut's own time. Everything that must change with the
// picture goes by that frame, or the new piece would open on one frame of the old
// zoom or the old caption.

/** @typedef {import("./promo-manifest.mjs").PromoManifest} PromoManifest */

/** Seconds of end card after the speech. The backend's `PROMO_END_SECONDS`; change both or neither. */
export const END_SECONDS = 5;
/** The punch-in of each piece, in order, then over again. From the approved promo. */
export const ZOOMS = [1.15, 1.3, 1.12, 1.22, 1.38, 1.15];
/** Words a caption page holds at the most. */
export const PAGE_WORDS = 3;
/** A word that ends a sentence, closing quotes and brackets included. */
const SENTENCE_END = /[.!?؟…]["'”’»)\]]*$/u;
/** Seconds a page stays after its last word, when nothing follows sooner. */
export const PAGE_HOLD = 0.5;
/** Seconds a caption word takes to pop in. */
export const POP_SECONDS = 0.16;
/** Frames the header takes to fade out, the last of them just before the end card. */
export const HEADER_FADE = 10;
/** Seconds before the end card that the whoosh starts. */
const WHOOSH_LEAD = 0.15;

/** @param {{ duration: number }} m */
export const promoTotal = (m) => m.duration + END_SECONDS;

/** The time of the frame nearest `t`. @param {number} t @param {number} fps */
const onFrame = (t, fps) => Math.round(t * fps) / fps;

/** When the end card takes the screen: the frame on which the prepared video has run out. @param {{ duration: number, fps: number }} m */
export const endCardAt = (m) => onFrame(m.duration, m.fps);

/**
 * Index in `cuts` of the piece on screen at `t`.
 * @param {Pick<PromoManifest, "cuts" | "fps">} m
 * @param {number} t
 */
export const pieceAt = (m, t) => Math.max(0, m.cuts.filter((c) => onFrame(c.at, m.fps) <= onFrame(t, m.fps)).length - 1);

/**
 * Index in `cuts` of the piece `word` was said in. A word that is over by a cut is the
 * earlier piece's, even when the frame nearest its start is already the next one's.
 * @param {Pick<PromoManifest, "cuts" | "fps">} m
 * @param {import("./manifest.mjs").ManifestWord} word
 */
const pieceOf = (m, word) => {
  const i = pieceAt(m, word.start);
  return i > 0 && word.end <= m.cuts[i].at ? i - 1 : i;
};

/**
 * @param {Pick<PromoManifest, "cuts" | "fps">} m
 * @param {number} t
 */
export const zoomAt = (m, t) => ZOOMS[pieceAt(m, t) % ZOOMS.length];

/**
 * @typedef {{ start: number, end: number, words: number[] }} Page `words`: indexes into the
 *   manifest's. It is up from `start` to before `end`.
 */

/**
 * The caption pages, in order. A page breaks at every cut, at the end of a
 * sentence and after PAGE_WORDS words.
 * It leaves when the next one starts or PAGE_HOLD after its last word, whichever comes
 * first, and never later than its own piece. Uncaptioned words are on none.
 * @param {PromoManifest} m
 * @returns {Page[]}
 */
export const pages = (m) => {
  /** @type {{ piece: number, words: number[] }[]} */
  const groups = [];
  m.words.forEach((w, i) => {
    if (!w.caption) return;
    const piece = pieceOf(m, w);
    const last = groups.at(-1);
    const ended = last && SENTENCE_END.test(m.words[last.words[last.words.length - 1]].text.trim());
    if (last && !ended && last.piece === piece && last.words.length < PAGE_WORDS) last.words.push(i);
    else groups.push({ piece, words: [i] });
  });
  return groups.map(({ piece, words }, k) => {
    const next = groups[k + 1];
    const start = m.words[words[0]].start;
    const end = Math.min(
      m.words[words[words.length - 1]].end + PAGE_HOLD,
      next ? m.words[next.words[0]].start : Infinity,
      piece + 1 < m.cuts.length ? onFrame(m.cuts[piece + 1].at, m.fps) : endCardAt(m),
    );
    return { start, end: Math.max(start, end), words };
  });
};

/**
 * What the `k`th word of a page is at `t`. One word is spoken at a time: until the
 * page's next one starts, or, for its last, until it ends.
 * @param {PromoManifest} m
 * @param {Page} page
 * @param {number} k
 * @param {number} t
 * @returns {"unspoken" | "speaking" | "spoken"}
 */
export const wordState = (m, page, k, t) => {
  const word = m.words[page.words[k]];
  if (t < word.start) return "unspoken";
  const until = k + 1 < page.words.length ? m.words[page.words[k + 1]].start : word.end;
  return t < until ? "speaking" : "spoken";
};

/**
 * The promo's two sounds: a boom on the last word of the beat, when a piece is one,
 * and a whoosh into the end card.
 * @param {PromoManifest} m
 * @returns {{ kind: "boom" | "whoosh", at: number }[]}
 */
export const sfxEvents = (m) => {
  const beat = m.cuts.findIndex((c) => c.beat);
  // A stutter is not captioned, and is not the word the beat lands on.
  const word = beat < 0 ? undefined : m.words.filter((w) => w.caption && pieceOf(m, w) === beat).at(-1);
  return [
    ...(word ? [{ kind: /** @type {const} */ ("boom"), at: Math.max(0, word.start) }] : []),
    { kind: "whoosh", at: Math.max(0, m.duration - WHOOSH_LEAD) },
  ];
};
