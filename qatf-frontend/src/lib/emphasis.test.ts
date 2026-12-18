import { describe, expect, it } from "vitest";
import type { ClipModel } from "../api/types";
import {
  accentMissing, adoptEmphasis, clipForWire, EMPHASIS_PHRASE_MAX, lineFields, phraseTooLong, setLine,
} from "./emphasis";

const clip = (patch: Partial<ClipModel> = {}): ClipModel => ({
  start: 10, end: 40, title: "عنوان المقطع", hook: "", why: "", score: 0.5,
  emphasis: null, title_accent: null, ...patch,
});

describe("clipForWire", () => {
  it("sends a clip nobody touched back exactly as it came", () => {
    for (const emphasis of [null, [], ["أول جملة"], ["أول جملة", "تاني جملة"]]) {
      const original = clip({ emphasis, title_accent: "المقطع" });
      expect(clipForWire({ ...original })).toEqual(original);
    }
  });

  it("keeps null as null when only the title or the times were edited", () => {
    const sent = clipForWire({ ...clip(), title: "جديد", start: 11 });
    expect(sent.emphasis).toBeNull();
    expect(sent.title_accent).toBeNull();
  });

  it("sends [] when a person clears both lines", () => {
    let draft = { ...clip({ emphasis: ["واحد اتنين", "تلاتة أربعة"] }) };
    draft = setLine(draft, 0, "");
    draft = setLine(draft, 1, "   ");
    expect(clipForWire(draft).emphasis).toEqual([]);
  });

  it("drops a blank line and trims the rest — a blank phrase is a 422", () => {
    const draft = setLine(clip(), 1, "  تاني جملة ");
    expect(clipForWire(draft).emphasis).toEqual(["تاني جملة"]);
  });

  it("sends an emptied title highlight as null", () => {
    expect(clipForWire(clip({ title_accent: "  " })).title_accent).toBeNull();
    // the template looks for these exact characters in the title
    expect(clipForWire(clip({ title_accent: "المقطع " })).title_accent).toBe("المقطع");
  });

  it("never sends the editor's own fields", () => {
    expect(Object.keys(clipForWire(setLine(clip(), 0, "كلمة")))).not.toContain("lines");
  });
});

describe("lineFields", () => {
  it("always shows two fields, and typing keeps its place and its spaces", () => {
    expect(lineFields(clip())).toEqual(["", ""]);
    expect(lineFields(clip({ emphasis: ["أ ب"] }))).toEqual(["أ ب", ""]);
    expect(lineFields(setLine(clip(), 1, "كلمة "))).toEqual(["", "كلمة "]);
  });
});

describe("adoptEmphasis", () => {
  // The plan reaches the page BEFORE the server has chosen the big lines, so
  // the editor is seeded with null. Saving that null back would throw away
  // what the server chose a moment later.
  it("takes the lines the server chose after the editor was seeded", () => {
    const draft = [{ ...clip(), title: "اتغير" }];
    const next = adoptEmphasis(draft, [clip({ emphasis: ["جملة كبيرة"], title_accent: "المقطع" })]);
    expect(next[0].emphasis).toEqual(["جملة كبيرة"]);
    expect(next[0].title_accent).toBe("المقطع");
    expect(next[0].title).toBe("اتغير");
  });

  it("never replaces what a person typed or cleared", () => {
    const stored = [clip({ emphasis: ["من السيرفر"], title_accent: "المقطع" })];
    const typed = [setLine(clip(), 0, "بتاعي")];
    expect(adoptEmphasis(typed, stored)[0].lines).toEqual(["بتاعي", ""]);
    const cleared = [clip({ emphasis: [] })];
    expect(adoptEmphasis(cleared, stored)[0].emphasis).toEqual([]);
    const accent = [{ ...clip(), title_accent: "" }];
    expect(adoptEmphasis(accent, stored)[0].title_accent).toBe("");
  });

  it("matches clips by their times, so a reorder cannot cross them", () => {
    const a = clip(), b = clip({ start: 50, end: 80 });
    const next = adoptEmphasis([b, a], [
      { ...a, emphasis: ["أ"] }, { ...b, emphasis: ["ب"] },
    ]);
    expect(next.map((c) => c.emphasis)).toEqual([["ب"], ["أ"]]);
  });

  it("returns the same list when there is nothing to take", () => {
    const draft = [clip({ emphasis: ["أ ب"] }), clip({ start: 50, end: 80 })];
    expect(adoptEmphasis(draft, [clip({ emphasis: ["تاني"] })])).toBe(draft);
  });
});

describe("accentMissing", () => {
  it("says when the highlighted words are not in the title", () => {
    expect(accentMissing(clip({ title_accent: "المقطع " }))).toBe(false);
    expect(accentMissing(clip({ title_accent: "حاجة تانية" }))).toBe(true);
    expect(accentMissing(clip())).toBe(false);
  });
});

describe("phraseTooLong", () => {
  it("counts the way the server does: trimmed, by character", () => {
    expect(phraseTooLong(` ${"ب".repeat(EMPHASIS_PHRASE_MAX)} `)).toBe(false);
    expect(phraseTooLong("😀".repeat(EMPHASIS_PHRASE_MAX))).toBe(false);
    expect(phraseTooLong("ب".repeat(EMPHASIS_PHRASE_MAX + 1))).toBe(true);
  });
});
