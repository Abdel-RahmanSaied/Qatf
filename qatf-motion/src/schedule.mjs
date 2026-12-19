// When things happen. Pure: no React and no font, so the music and the template
// share it. Seconds, except the captions, which are laid out on whole frames.
import { breakCaptionLines, breathBetween, CAPTION_WIDTH, MAX_WORDS, rowWidth } from "./layout.mjs";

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
 * gone as it landed. The clip's own end and the next big line's start cut it
 * short, and `layOut` does where the captions after it need the time.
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

/** Seconds a caption line stays up at the least: about what it takes to read two to four words. */
export const CAPTION_HOLD = 0.5;
/**
 * A caption's width in pixels without its font: a little over the average letter
 * of real transcripts (46), so a phrase is not kept on a guess the font then breaks.
 * Only `keptEmphasis` guesses; what is drawn is measured.
 * @param {string} text
 */
const roughWidth = (text) => text.length * 50;
/** The first frame at or after `x`, forgiving float noise. */
export const frameAt = (/** @type {number} */ x) => Math.ceil(x - 1e-6);

/** First frame a line whose first word starts at `start` may be up: a moment before it, as captions read best. */
const leadIn = (/** @type {number} */ start, /** @type {number} */ fps) => Math.max(0, frameAt((start - 0.04) * fps));

/**
 * @typedef {{ from: number, to: number }} Span
 * @typedef {{ fps: number, duration: number, words: { text: string, start: number, caption: boolean }[], pauses: Pause[], emphasis: Span[] }} Speech
 * @typedef {{
 *   row: number[],
 *   from: number, to: number,
 *   enter: number,
 *   follows: boolean,
 * }} CaptionLine `row`: word indexes. `from` to before `to`: the frames it is up.
 *   `enter`: the frame its entrance starts on. `follows`: straight after another line,
 *   so the box changes shape instead of arriving again.
 */

/**
 * The speaker's breaths by word: when the next one starts, and whether one comes
 * before the following word. Asked many times over, so worked out once.
 * @param {Speech} m
 */
const breathsOf = ({ words, pauses, duration }) => ({
  next: words.map((w) => pauses.find(([p]) => p > w.start)?.[0] ?? duration),
  after: words.map((_, i) => i + 1 < words.length && breathBetween(words, pauses, i, i + 1)),
});

/** Frame on which the opening window starts to open. */
export const openFrame = (/** @type {Speech} */ m) => Math.round(expandAt(m.pauses, m.duration) * m.fps) - 1;

/**
 * The frames each of `rows` is up, between `free` (the screen is theirs) and `end`.
 *
 * A line has the time its own words take, and never less than `least`: one that
 * would be shorter keeps the screen, and the next start late until there is room
 * to catch up. Where they run past `end` the last of them give time back, but
 * never to less than their own words took, and none starts before its words.
 * @param {Speech} m
 * @param {ReturnType<typeof breathsOf>} breaths
 * @param {number[][]} rows
 * @param {number} free
 * @param {number} end
 * @param {number} least
 */
const place = ({ fps, words, pauses, duration }, breaths, rows, free, end, least) => {
  const openAt = openFrame({ fps, words, pauses, duration, emphasis: [] });
  let at = free;
  const spans = rows.map((row, i) => {
    const start = words[row[0]].start;
    const breath = breaths.next[row[row.length - 1]];
    const next = rows[i + 1] ? words[rows[i + 1][0]].start : duration;
    let to = Math.min(frameAt(Math.min(next, breath + 0.25) * fps), end);
    // The window is about to move: leave before it does.
    if (start * fps < openAt) to = Math.min(to, openAt);
    const earliest = Math.max(leadIn(start, fps), free);
    const from = Math.max(earliest, at);
    at = Math.max(to, from + least);
    return { from, to: at, earliest };
  });
  let stop = end;
  for (const span of [...spans].reverse()) {
    span.to = Math.min(span.to, stop);
    span.from = Math.max(Math.min(span.from, span.to - least), span.earliest);
    stop = span.from;
  }
  return spans;
};

/**
 * The same words in lines chosen for time: each can be up for `least` frames and
 * all are gone by `end`. Of those, the lines that keep closest to the speech and
 * to the speaker's breaths. Null when there are none.
 * @param {Speech} m
 * @param {ReturnType<typeof breathsOf>} breaths
 * @param {number[]} list word indexes
 * @param {(text: string) => number} measure
 * @param {number} free
 * @param {number} end
 * @param {number} least
 * @returns {number[][] | null}
 */
const regroup = ({ fps, words }, breaths, list, measure, free, end, least) => {
  // Not enough screen time however they are grouped: no need to try.
  if (free + Math.ceil(list.length / MAX_WORDS) * least > end) return null;
  /** @typedef {{ at: number, cost: number, row: number[], before: Way | null }} Way */
  // ways[n]: the ways to set the first n words, none both later and worse than another.
  /** @type {Way[][]} */
  const ways = [[{ at: free, cost: 0, row: [], before: null }], ...list.map(() => [])];
  list.forEach((first, i) => {
    const start = words[first].start;
    for (let n = 1; n <= MAX_WORDS && i + n <= list.length; n++) {
      const row = list.slice(i, i + n);
      if (n > 1 && rowWidth(words, row, measure) > CAPTION_WIDTH) break;
      const crossed = row.slice(1).filter((w, k) => w !== row[k] + 1 || breaths.after[row[k]]).length;
      for (const way of ways[i]) {
        const from = Math.max(leadIn(start, fps), way.at);
        if (from + least > end) continue;
        // Nothing can follow before the next word is spoken, so ways that are done by then are equals.
        const at = i + n < list.length ? Math.max(from + least, leadIn(words[list[i + n]].start, fps)) : from + least;
        // Seconds late, then what a breath run over or a word on its own is worth against that.
        const cost = way.cost + Math.max(0, from / fps - start) + crossed * 0.3 + (n === 1 ? 0.2 : 0.05);
        const to = ways[i + n];
        if (to.some((w) => w.at <= at && w.cost <= cost)) continue;
        ways[i + n] = [...to.filter((w) => w.at < at || w.cost < cost), { at, cost, row, before: way }];
      }
    }
  });
  /** @type {Way | null | undefined} */
  let way = ways[list.length].sort((x, y) => x.cost - y.cost)[0];
  if (!way) return null;
  const rows = [];
  for (; way?.before; way = way.before) rows.push(way.row);
  return rows.reverse();
};

/**
 * Big lines and captions taking turns on the screen, for the phrases given.
 *
 * Between two big lines the captions break where they always do, if every line of
 * them can be read for CAPTION_HOLD. If not, the words there are regrouped by
 * time; then the big line before them gives up its hold, a frame at a time.
 * @param {Speech} m
 * @param {Span[]} phrases
 * @param {(text: string) => number} measure
 */
const layOut = (m, phrases, measure) => {
  const { fps, words, pauses, duration } = m;
  const big = bigLineWindows(phrases, words, pauses, duration, fps);
  const covered = new Set(big.flatMap((b) => Array.from({ length: b.to - b.from + 1 }, (_, i) => b.from + i)));
  const lines = breakCaptionLines(words, pauses, measure, CAPTION_WIDTH, covered);
  const least = frameAt(CAPTION_HOLD * fps);
  const breaths = breathsOf(m);
  /** @type {CaptionLine[]} */
  const captions = [];
  for (let s = 0; s <= big.length; s++) {
    const before = s > 0 ? big[s - 1] : undefined;
    const after = s < big.length ? big[s] : undefined;
    const usual = lines.filter((row) => (!before || row[0] > before.to) && (!after || row[0] < after.from));
    if (!usual.length) continue;
    const end = after
      ? Math.min(frameAt((after.start - 0.1) * fps), frameAt(after.start * fps - BIG_LEAD))
      : frameAt(duration * fps);
    const held = before ? frameAt(before.until * fps + BIG_FADE) : 0;
    // The hold is all there is to give up, so the search is never longer than it.
    const landed = before
      ? Math.max(0, held - frameAt(BIG_HOLD * fps), Math.min(held, frameAt(words[before.to].start * fps + BIG_ENTRANCE + BIG_FADE)))
      : 0;
    let rows = usual;
    let free = held;
    let spans = place(m, breaths, rows, free, end, least);
    const readable = () => spans.every((x) => x.to - x.from >= least);
    const list = usual.flat();
    const regrouped = (/** @type {number} */ at) => regroup(m, breaths, list, measure, at, end, least);
    if (!readable() && regrouped(landed)) {
      // The latest frame that works: more time never makes it harder, so halve the range.
      let [works, most] = [landed, held];
      while (works < most) {
        const at = Math.ceil((works + most) / 2);
        if (regrouped(at)) works = at;
        else most = at - 1;
      }
      for (const way of [usual, regrouped(works)]) {
        if (!way || readable()) continue;
        [rows, free, spans] = [way, works, place(m, breaths, way, works, end, least)];
      }
    }
    if (!readable()) [rows, free, spans] = [usual, held, place(m, breaths, usual, held, end, least)];
    if (before && free < held) before.until = (free - BIG_FADE) / fps;
    rows.forEach((row, i) => {
      const { from, to } = spans[i];
      const start = words[row[0]].start;
      const prev = spans[i - 1];
      captions.push({
        row, from, to,
        enter: from > frameAt(start * fps) ? from : Math.round(start * fps) - 1,
        follows: prev !== undefined && prev.to > prev.from && from <= prev.to + 1,
      });
    });
  }
  return { big, captions, least };
};

/** Words in a caption line that is up for less than CAPTION_HOLD. */
const unread = (/** @type {ReturnType<typeof layOut>} */ { captions, least }) =>
  new Set(captions.flatMap((l) => (l.to - l.from < least ? l.row : [])));

/** @typedef {"shown" | "title" | "captions"} Outcome */

/**
 * The phrases that get a big line, in the order they are spoken, and what became of
 * each one asked for.
 * @param {Speech} m
 * @returns {{ kept: Span[], outcome: Map<Span, Outcome> }}
 */
const chooseEmphasis = (m) => {
  const open = expandAt(m.pauses, m.duration);
  /** @type {Map<Span, Outcome>} */
  const outcome = new Map(m.emphasis.map((p) => [p, "title"]));
  const asked = m.emphasis.filter((p) => m.words[p.from].start >= open).sort((a, b) => a.from - b.from);
  /** @type {Span[]} */
  const kept = [];
  let now = layOut(m, kept, roughWidth);
  // Speech can be too quick to read with no big line at all: that is not a phrase's fault.
  const anyway = unread(now);
  for (const p of asked) {
    const next = layOut(m, [...kept, p], roughWidth);
    const held = now.big.every((b, i) => {
      const read = m.words[b.to].start + BIG_ENTRANCE / m.fps + BIG_HOLD;
      return next.big[i].until >= Math.min(read, b.until) - 1e-6;
    });
    const fits = held && ![...unread(next)].some((i) => !anyway.has(i));
    outcome.set(p, fits ? "shown" : "captions");
    if (!fits) continue;
    kept.push(p);
    now = next;
  }
  return { kept, outcome };
};

/**
 * The phrases that get a big line, in the order they are spoken. The words around
 * it outrank it: a phrase is dropped, back into the captions, where its big line
 * would leave any of them too little time to be read, or an earlier big line too
 * little time for its hold. The template, its dimming and the music all follow this.
 * @param {Speech} m
 * @returns {Span[]}
 */
export const keptEmphasis = (m) => chooseEmphasis(m).kept;

/**
 * What became of each of the manifest's phrases, in its order: `shown`, or why not.
 * `title`: spoken while the opening title is up. `captions`: see `keptEmphasis`.
 * The answer to a render carries this, so nobody has to watch a clip to find out.
 * @param {Speech} m
 * @returns {Outcome[]}
 */
export const phraseOutcomes = (m) => {
  const { outcome } = chooseEmphasis(m);
  return m.emphasis.map((p) => outcome.get(p) ?? "captions");
};

/**
 * What is on screen when: the big lines kept, and every caption line.
 * @param {Speech} m
 * @param {(text: string) => number} measure
 */
export const screenPlan = (m, measure) => {
  const { big, captions } = layOut(m, keptEmphasis(m), measure);
  return { big, captions };
};

/** @param {Timed} m */
export const endStart = (m) => m.duration;

/** @param {Timed} m */
export const totalSeconds = (m) => m.duration + (m.end_card ? END_SECONDS : 0);
