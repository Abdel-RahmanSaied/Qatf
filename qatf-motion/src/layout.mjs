// Where words and lines go. Pure: the caller supplies `measure`, so this runs
// in Node with a fake and in the template with one built from the real font.

const CAPTION_GAP = 32;
/** Widest a caption line may be, in pixels. */
export const CAPTION_WIDTH = 840;
export const MAX_WORDS = 4;
const BREATH_SLACK = 0.12;
const MAX_TITLE_LINES = 3;

/**
 * Where to put the start of a picture `size` long inside a window `win` long, so
 * that its `focus` (0..1 of the picture) sits at `at`. Held so the picture always
 * reaches both ends of the window: a face off to one side would otherwise leave
 * a bare strip down the other.
 * @param {number} win
 * @param {number} size
 * @param {number} at
 * @param {number} focus
 */
export const coverOffset = (win, size, at, focus) =>
  Math.min(0, Math.max(win - size, at - size * focus));

/**
 * Share `list` out evenly over `rows` rows, so a phrase never ends on one stray item.
 * @template T
 * @param {T[]} list
 * @param {number} rows
 * @returns {T[][]}
 */
const spread = (list, rows) => {
  const per = list.length / rows;
  return Array.from({ length: rows }, (_, r) => list.slice(Math.round(r * per), Math.round((r + 1) * per)));
};

/**
 * Smallest even split of `list` whose every row fits.
 * @template T
 * @param {T[]} list
 * @param {(row: T[]) => number} width
 * @param {number} maxWidth
 * @param {number} [maxItems]
 */
const fit = (list, width, maxWidth, maxItems = Infinity) => {
  let rows = 1;
  let split = [list];
  while (rows < list.length && split.some((r) => width(r) > maxWidth || r.length > maxItems)) {
    rows++;
    split = spread(list, rows);
  }
  return split;
};

/**
 * Whether the speaker takes a breath between words `a` and `b`.
 * @param {{ start: number }[]} words
 * @param {[number, number][]} pauses
 * @param {number} a
 * @param {number} b
 */
export const breathBetween = (words, pauses, a, b) =>
  pauses.some(([from, to]) => words[a].start < from && words[b].start >= to - BREATH_SLACK);

/**
 * Width of a caption line, the gaps between its words included.
 * @param {{ text: string }[]} words
 * @param {number[]} row
 * @param {(text: string) => number} measure
 */
export const rowWidth = (words, row, measure) =>
  row.reduce((s, i) => s + measure(words[i].text), 0) + CAPTION_GAP * (row.length - 1);

/**
 * Caption lines as groups of word indexes: the speaker's pauses split first,
 * then measured width, shared out evenly. Words with `caption: false` and any
 * index in `skip` are left out (and break the line they sit in).
 * @param {{ text: string, start: number, caption: boolean }[]} words
 * @param {[number, number][]} pauses
 * @param {(text: string) => number} measure
 * @param {number} maxWidth
 * @param {Set<number>} [skip]
 * @returns {number[][]}
 */
export const breakCaptionLines = (words, pauses, measure, maxWidth, skip = new Set()) => {
  /** @type {number[][]} */
  const groups = [];
  let prev = -2;
  words.forEach((w, i) => {
    if (!w.caption || skip.has(i)) return;
    const breath = prev >= 0 && breathBetween(words, pauses, prev, i);
    if (prev !== i - 1 || breath) groups.push([]);
    groups[groups.length - 1].push(i);
    prev = i;
  });
  const width = (/** @type {number[]} */ row) => rowWidth(words, row, measure);
  return groups.flatMap((g) => fit(g, width, maxWidth, MAX_WORDS));
};

/**
 * Where `run` stands in `text` as whole words, or -1. The manifest's accent is a
 * run of the title's own words; the same letters can also sit inside an earlier one.
 * @param {string} text
 * @param {string} run
 */
const wordsAt = (text, run) => {
  const gap = (/** @type {string | undefined} */ c) => c === undefined || /\s/.test(c);
  for (let at = run ? text.indexOf(run) : -1; at >= 0; at = text.indexOf(run, at + 1))
    if (gap(text[at - 1]) && gap(text[at + run.length])) return at;
  return -1;
};

/**
 * What the end card draws under its label. An empty field has no box of its own:
 * the handle's pill would otherwise be an empty dark bar on the card.
 * @param {{ title: string, handle: string }} end
 */
export const endCardParts = ({ title, handle }) => ({ title: title.trim() !== "", handle: handle.trim() !== "" });

/**
 * The title as at most three lines. The accent phrase, when it is in the title,
 * is its own line. Longer than three lines means the template shrinks the type.
 * @param {string} title
 * @param {string} accent
 * @param {(text: string) => number} measure
 * @param {number} maxWidth
 * @returns {{ text: string, accent: boolean }[]}
 */
export const titleLines = (title, accent, measure, maxWidth) => {
  const at = wordsAt(title, accent);
  const parts =
    at < 0
      ? [{ text: title, accent: false }]
      : [
          { text: title.slice(0, at), accent: false },
          { text: accent, accent: true },
          { text: title.slice(at + accent.length), accent: false },
        ];
  const segs = parts.map((p) => ({ ...p, words: p.text.split(/\s+/).filter(Boolean) })).filter((p) => p.words.length);
  const wide = (/** @type {string[]} */ row) => measure(row.join(" "));
  const split = segs.map((s) => (s.accent ? [s.words] : fit(s.words, wide, maxWidth)));
  // Over budget: take rows from the segment with the most, never from the accent.
  let total = split.reduce((n, r) => n + r.length, 0);
  while (total > MAX_TITLE_LINES) {
    let k = -1;
    split.forEach((r, n) => {
      if (!segs[n].accent && r.length > 1 && (k < 0 || r.length > split[k].length)) k = n;
    });
    if (k < 0) break;
    split[k] = spread(segs[k].words, split[k].length - 1);
    total--;
  }
  return segs.flatMap((s, n) => split[n].map((row) => ({ text: row.join(" "), accent: s.accent })));
};

/** A title's line pitch, in ems. */
export const TITLE_LEADING = 1.46;
/** How far the accent's bar reaches past its ink on every side, in ems. */
export const BAR_MARGIN = 0.14;
/** Clear space between the bar and the ink of the lines beside it, in ems. */
const BAR_GAP = 0.06;

/**
 * Where a title's baselines sit, and the accent's bar, in ems from the top of the
 * first line's box. The accent is the card's own colour, so any ink outside its
 * bar disappears: the bar is drawn round the line's real ink, and lines move
 * apart where it would otherwise touch one of them.
 * @param {{ ascent: number, descent: number, accent: boolean }[]} lines ink above and below the baseline
 * @param {{ ascent: number, descent: number }} font
 * @returns {{ rows: { baseline: number, bar?: { top: number, bottom: number } }[], bottom: number }}
 */
export const titleStack = (lines, font) => {
  let baseline = (TITLE_LEADING - font.ascent - font.descent) / 2 + font.ascent - TITLE_LEADING;
  let above = -Infinity;
  const rows = lines.map(({ ascent, descent, accent }, i) => {
    const margin = accent ? BAR_MARGIN : 0;
    baseline += TITLE_LEADING;
    if (accent || lines[i - 1]?.accent) baseline = Math.max(baseline, above + BAR_GAP + margin + ascent);
    above = baseline + descent + margin;
    return { baseline, ...(accent ? { bar: { top: baseline - ascent - margin, bottom: above } } : {}) };
  });
  return { rows, bottom: above };
};

/**
 * `text` in at most `lines` lines, broken where the widest line is narrowest:
 * the break a designer picks by eye when the widest line decides the type size.
 * @param {string} text
 * @param {(text: string) => number} measure
 * @param {number} lines
 * @returns {string[]}
 */
export const balanceLines = (text, measure, lines) => {
  const words = text.split(/\s+/).filter(Boolean);
  const n = words.length;
  const k = Math.min(lines, n);
  if (k <= 1) return n ? [words.join(" ")] : [];
  const cost = (/** @type {number} */ a, /** @type {number} */ b) => measure(words.slice(a, b).join(" "));
  // best[j][i]: the narrowest widest line for the first i words in j lines; cut[j][i]: where its last line starts.
  const best = Array.from({ length: k + 1 }, () => Array(n + 1).fill(Infinity));
  const cut = Array.from({ length: k + 1 }, () => Array(n + 1).fill(0));
  for (let i = 1; i <= n; i++) best[1][i] = cost(0, i);
  for (let j = 2; j <= k; j++)
    for (let i = j; i <= n; i++)
      for (let p = j - 1; p < i; p++) {
        const wide = Math.max(best[j - 1][p], cost(p, i));
        if (wide < best[j][i]) {
          best[j][i] = wide;
          cut[j][i] = p;
        }
      }
  /** @type {string[]} */
  const out = [];
  for (let j = k, i = n; j >= 1; j--) {
    const p = j === 1 ? 0 : cut[j][i];
    out.unshift(words.slice(p, i).join(" "));
    i = p;
  }
  return out;
};
