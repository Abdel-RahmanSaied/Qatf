import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { balanceLines, breakCaptionLines, coverOffset, endCardParts, titleLines, titleStack } from "../src/layout.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));
/** @type {(s: string) => number} */
const m = (s) => s.length * 40;

describe("layout", () => {
  it("gives the accent its own line", () => {
    expect(titleLines(sample.title, "وحده كافي", m, 840).find((l) => l.accent)?.text).toBe("وحده كافي");
  });
  it("ignores an accent that is not in the title", () => {
    expect(titleLines("a b c", "zzz", m, 840).some((l) => l.accent)).toBe(false);
  });
  it("splits at the accent's own words, not inside an earlier longer one", () => {
    const lines = titleLines("عندما تعرف ما تعرف", "ما تعرف", m, 840);
    expect(lines.map((l) => l.text)).toEqual(["عندما تعرف", "ما تعرف"]);
    expect(lines.map((l) => l.accent)).toEqual([false, true]);
    expect(titleLines("سر النجاح", "نجاح", m, 840).some((l) => l.accent)).toBe(false);
  });
  it("keeps the punctuation the accent carries on the accent's line", () => {
    for (const [title, accent] of [["هل السعي وحده كافي؟", "وحده كافي؟"], ["Is PHP dead?", "PHP dead?"]]) {
      const lines = titleLines(title, accent, m, 840);
      expect(lines.at(-1)).toEqual({ text: accent, accent: true });
      expect(lines).toHaveLength(2);
    }
  });
  it("draws on the end card only what there is to say", () => {
    const end = { label: "L", title: "T", handle: "@qatf.team" };
    expect(endCardParts(end)).toEqual({ title: true, handle: true });
    expect(endCardParts({ ...end, handle: "" })).toEqual({ title: true, handle: false });
    expect(endCardParts({ ...end, handle: "  " })).toEqual({ title: true, handle: false });
    expect(endCardParts({ ...end, title: "" })).toEqual({ title: false, handle: true });
  });
  it("never needs a fourth title line", () => {
    expect(titleLines("w ".repeat(60), "", m, 840).length).toBeLessThanOrEqual(3);
  });
  it("breaks captions without losing or duplicating a word", () => {
    const lines = breakCaptionLines(sample.words, sample.pauses, m, 840);
    expect(lines.flat()).toEqual(sample.words.map((/** @type {unknown} */ _, /** @type {number} */ i) => i).filter((/** @type {number} */ i) => sample.words[i].caption));
    expect(lines.every((l) => l.length >= 2 || lines.length === 1)).toBe(true);
  });
  it("keeps every line within the width", () => {
    const lines = breakCaptionLines(sample.words, sample.pauses, m, 840);
    for (const l of lines) {
      const w = l.reduce((/** @type {number} */ s, /** @type {number} */ i) => s + m(sample.words[i].text), 0) + 32 * (l.length - 1);
      expect(w <= 840 || l.length === 1).toBe(true);
    }
  });
  it("puts the focus where it is asked to be, unless that would uncover the window", () => {
    // The opening window: 920 wide, the video 1080 at 0.93, the face wanted at 460.
    const size = 1080 * 0.93;
    expect(coverOffset(920, size, 460, 0.5)).toBeCloseTo(460 - size * 0.5);
    // A face well right of centre: the video's right edge stops at the window's.
    for (const face of [0, 0.2, 0.458, 0.539, 0.6, 0.8, 1]) {
      const x = coverOffset(920, size, 460, face);
      expect(x).toBeLessThanOrEqual(0);
      expect(x + size).toBeGreaterThanOrEqual(920 - 1e-9);
    }
  });
  it("covers the accent line's whole ink, evenly, and touches no line beside it", () => {
    // Real ink of Alexandria at weight 800, per em: above and below the baseline.
    const ink = {
      yeh: { ascent: 0.92, descent: 0.593 }, kaf: { ascent: 0.928, descent: 0.302 },
      latin: { ascent: 0.803, descent: 0.012 }, tall: { ascent: 1.098, descent: 0.55 },
    };
    const all = Object.values(ink);
    for (const accentAt of [0, 1, 2])
      for (const a of all) for (const b of all) for (const c of all) {
        const lines = [a, b, c].map((l, i) => ({ ...l, accent: i === accentAt }));
        const { rows, bottom } = titleStack(lines, { ascent: 0.968, descent: 0.251 });
        const bar = rows[accentAt].bar;
        if (!bar) throw new Error("no bar");
        const { baseline } = rows[accentAt];
        const over = baseline - lines[accentAt].ascent - bar.top;
        const under = bar.bottom - (baseline + lines[accentAt].descent);
        expect(over).toBeGreaterThan(0.05);
        expect(under).toBeCloseTo(over, 6);
        if (accentAt > 0) expect(bar.top).toBeGreaterThan(rows[accentAt - 1].baseline + lines[accentAt - 1].descent);
        if (accentAt < 2) expect(bar.bottom).toBeLessThan(rows[accentAt + 1].baseline - lines[accentAt + 1].ascent);
        expect(bottom).toBeGreaterThanOrEqual(Math.max(bar.bottom, rows[2].baseline + lines[2].descent) - 1e-9);
        rows.forEach((r, i) => expect(r.bar !== undefined).toBe(i === accentAt));
      }
  });
  it("leaves a title's line spacing alone when there is room for the bar", () => {
    const line = { ascent: 0.8, descent: 0.1 };
    const { rows } = titleStack([{ ...line, accent: false }, { ...line, accent: true }], { ascent: 0.968, descent: 0.251 });
    expect(rows[1].baseline - rows[0].baseline).toBeCloseTo(1.46, 6);
  });
  it("balances a title so its widest line is as narrow as it can be", () => {
    expect(balanceLines("aaaaaaaa bb cc dddd", m, 2)).toEqual(["aaaaaaaa", "bb cc dddd"]);
    expect(balanceLines("aa bb cc dd", m, 2)).toEqual(["aa bb", "cc dd"]);
    expect(balanceLines("aa bb cc", m, 3)).toEqual(["aa", "bb", "cc"]);
    expect(balanceLines("one", m, 3)).toEqual(["one"]);
    expect(balanceLines("  ", m, 2)).toEqual([]);
  });
});
