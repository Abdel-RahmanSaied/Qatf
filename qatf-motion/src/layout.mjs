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

/** Every block the backend's `textlayout.is_rtl` calls right-to-left, Arabic-Indic digits included. */
const RTL =
  "\\u0590-\\u05FF\\u0600-\\u06FF\\u0700-\\u074F\\u0750-\\u077F\\u0780-\\u07BF\\u07C0-\\u07FF\\u0800-\\u083F\\u08A0-\\u08FF\\uFB1D-\\uFB4F\\uFB50-\\uFDFF\\uFE70-\\uFEFF";
/** A stretch of non-RTL text, the spaces inside it included ("Visual Studio Code"). */
const LTR_RUN = new RegExp(`[^\\s${RTL}]+(?:\\s+[^\\s${RTL}]+)*`, "gu");
/** What belongs to the line and not to the run beside it: a mark that closes a sentence, or a sign standing alone. */
const LINE_BEFORE = /^[^\p{L}\p{N}\s]+\s+/u;
const LINE_AFTER = /(?:[.,:;!?\u2026]+|\s+[^\p{L}\p{N}\s]+|\s+)$/u;
const BRACKETS = [["(", ")"], ["[", "]"], ["«", "»"]];

/**
 * The part of a non-RTL stretch that keeps its own direction, or "". A bracket whose
 * other half is outside the stretch is the line's too.
 * @param {string} stretch
 */
const ltrCore = (stretch) => {
  let core = stretch;
  for (let before = ""; before !== core; ) {
    before = core;
    core = core.replace(LINE_BEFORE, "").replace(LINE_AFTER, "");
    for (const [open, close] of BRACKETS) {
      if (core.startsWith(open) && !core.includes(close)) core = core.slice(1);
      if (core.endsWith(close) && !core.includes(open)) core = core.slice(0, -1);
    }
  }
  return /[\p{L}\p{N}]/u.test(core) ? core : "";
};

/** @typedef {{ ltr: boolean, parts: { text: string, accent: boolean }[] }} BidiRun */

/**
 * `text` cut into the runs a browser needs to be told about: inside a right-to-left
 * line, Latin and numbers keep their own direction, as the backend's `embed_rtl` does. Left alone, the 1 of "#1" takes the Arabic before it and is drawn "1#".
 * The accent only colours part of a run: two runs would change places.
 * @param {string} text
 * @param {"rtl" | "ltr"} direction of the line
 * @param {[number, number]} [accent] from and to, in characters of `text`
 * @returns {BidiRun[]}
 */
export const bidiRuns = (text, direction, accent = [0, 0]) => {
  /** @type {BidiRun[]} */
  const runs = [];
  const add = (/** @type {number} */ from, /** @type {number} */ to, /** @type {boolean} */ ltr) => {
    const [a, b] = accent.map((x) => Math.min(to, Math.max(from, x)));
    const parts = [
      { text: text.slice(from, a), accent: false },
      { text: text.slice(a, b), accent: true },
      { text: text.slice(b, to), accent: false },
    ].filter((p) => p.text);
    if (parts.length) runs.push({ ltr, parts });
  };
  let done = 0;
  for (const run of direction === "rtl" ? text.matchAll(LTR_RUN) : []) {
    const core = ltrCore(run[0]);
    if (!core) continue; // a lone dash, say
    // Whatever is trimmed before the core has no letter, so the first match is the core itself.
    const from = run.index + run[0].indexOf(core);
    add(done, from, false);
    done = from + core.length;
    add(from, done, true);
  }
  add(done, text.length, false);
  return runs;
};

/** How much larger another break must set the text before the accent loses its own line. */
const ACCENT_LINE_WORTH = 1.25;

/**
 * `text` in the lines that set it largest inside a box, never above `max`. The fewest
 * lines win a tie, so a short text stays on one.
 * @param {string} text
 * @param {string} accent coloured where it stands in `text` as whole words
 * @param {{ measure: (text: string) => number, width: number, height: number, max: number, leading: number, maxLines: number, accentLine?: boolean }} box
 *   `measure`: width at size 1. `accentLine`: give the accent a line of its own.
 * @returns {{ size: number, lines: { text: string, accent?: [number, number] }[] }}
 */
export const fitText = (text, accent, { measure, width, height, max, leading, maxLines, accentLine = false }) => {
  const split = (/** @type {string} */ s) => s.split(/\s+/).filter(Boolean);
  const words = split(text), marked = split(accent);
  if (!words.length) return { size: max, lines: [] };
  const from = marked.length ? words.findIndex((_, i) => marked.every((w, k) => words[i + k] === w)) : -1;
  const to = from < 0 ? -1 : from + marked.length;

  // Breaking tries thousands of rows of the same few words, so each word is measured once.
  const widths = new Map(words.map((w) => [w, measure(w)]));
  const space = measure("a a") - measure("aa");
  const wide = (/** @type {string} */ row) => {
    const list = row.split(" ");
    return list.reduce((s, w) => s + (widths.get(w) ?? 0), space * (list.length - 1));
  };
  const set = (/** @type {string[]} */ rows) => ({
    rows,
    size: Math.min(max, width / Math.max(...rows.map(wide)), height / (rows.length * leading)),
  });

  let best = set([words.join(" ")]);
  for (let n = 2; n <= Math.min(maxLines, words.length); n++) {
    const next = set(balanceLines(text, wide, n));
    if (next.size > best.size) best = next;
  }
  if (accentLine && from >= 0) {
    const own = set([words.slice(0, from), words.slice(from, to), words.slice(to)].filter((r) => r.length).map((r) => r.join(" ")));
    if (own.size * ACCENT_LINE_WORTH >= best.size) best = own;
  }

  let first = 0;
  const lines = best.rows.map((row) => {
    const list = row.split(" ");
    const a = Math.max(from - first, 0), b = Math.min(to - first, list.length);
    first += list.length;
    if (from < 0 || a >= b) return { text: row };
    const start = a ? list.slice(0, a).join(" ").length + 1 : 0;
    return { text: row, accent: /** @type {[number, number]} */ ([start, start + list.slice(a, b).join(" ").length]) };
  });
  return { size: best.size, lines };
};

/**
 * The words of one caption page in rows, filled in reading order. The type shrinks
 * when a word is wider than the row, or the page would need more than `maxRows`.
 * @param {number[]} ems each word's width at size 1
 * @param {{ width: number, gap: number, max: number, maxRows: number }} box
 * @returns {{ size: number, rows: number[][] }} indexes into `ems`
 */
export const fitCaption = (ems, { width, gap, max, maxRows }) => {
  let size = Math.min(max, width / Math.max(...ems));
  for (;;) {
    /** @type {number[][]} */
    const rows = [];
    let used = Infinity;
    ems.forEach((em, i) => {
      if (used + gap + em * size > width + 1e-6) {
        rows.push([]);
        used = -gap;
      }
      rows[rows.length - 1].push(i);
      used += gap + em * size;
    });
    if (rows.length <= maxRows) return { size, rows };
    size *= 0.97;
  }
};
