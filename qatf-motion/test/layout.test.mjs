import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { balanceLines, breakCaptionLines, titleLines } from "../src/layout.mjs";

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
  it("balances a title so its widest line is as narrow as it can be", () => {
    expect(balanceLines("aaaaaaaa bb cc dddd", m, 2)).toEqual(["aaaaaaaa", "bb cc dddd"]);
    expect(balanceLines("aa bb cc dd", m, 2)).toEqual(["aa bb", "cc dd"]);
    expect(balanceLines("aa bb cc", m, 3)).toEqual(["aa", "bb", "cc"]);
    expect(balanceLines("one", m, 3)).toEqual(["one"]);
    expect(balanceLines("  ", m, 2)).toEqual([]);
  });
});
