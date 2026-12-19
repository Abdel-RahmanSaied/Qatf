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

  it("keeps null when a person types in a never-asked clip's field and clears it again", () => {
    // [] would mean "asked, and none": no big line would ever be chosen for it.
    let draft = setLine(setLine(clip(), 0, "ج"), 1, " ");
    draft = setLine(setLine(draft, 0, ""), 1, "");
    expect(clipForWire(draft)).toEqual(clip());
    expect(clipForWire(setLine(setLine(clip(), 0, "ج"), 0, "  ")).emphasis).toBeNull();
    // and it can still take what the server chooses a moment later
    const stored = [clip({ emphasis: ["جملة كبيرة"], title_accent: "المقطع" })];
    expect(clipForWire(adoptEmphasis([draft], stored)[0]).emphasis).toEqual(["جملة كبيرة"]);
  });

  it("keeps null when the title highlight is typed and cleared", () => {
    expect(clipForWire({ ...clip(), title_accent: "" })).toEqual(clip());
  });

  it("keeps [] for a clip that was asked, however its fields are cleared", () => {
    const draft = setLine(setLine(clip({ emphasis: [] }), 0, "ج"), 0, "");
    expect(clipForWire(draft).emphasis).toEqual([]);
  });

  it("drops a blank line and trims the rest — a blank phrase is a 422", () => {
    const draft = setLine(clip(), 1, "  تاني جملة ");
    expect(clipForWire(draft).emphasis).toEqual(["تاني جملة"]);
  });

  it("sends an emptied title highlight as null", () => {
    expect(clipForWire(clip({ title_accent: "  " })).title_accent).toBeNull();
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

describe("accentMissing compares whole words, as the server does", () => {
  const missing = (title: string, title_accent: string) =>
    accentMissing(clip({ title, title_accent }));
  it("finds a word whatever is attached to it", () => {
    expect(missing("هل السعي وحده كافي؟", "وحده كافي")).toBe(false);
    expect(missing("Is PHP dead?", "php dead")).toBe(false);
    expect(missing("عندما تعرف ما تعرف", "ما تعرف")).toBe(false);
  });
  it("finds a word spelled with another alef, tatweel or marks", () => {
    expect(missing("أهم إجابة", "اهم اجابه")).toBe(false);
    expect(missing("مُهِمّ جـــدا", "مهم جدا")).toBe(false);
  });
  it("does not find a word inside a longer one", () => {
    expect(missing("سر النجاح", "نجاح")).toBe(true);
    expect(missing("عندما تعرف", "ما تعرف")).toBe(true);
  });
  it("says so when there is nothing but punctuation to find", () => {
    expect(missing("هل السعي كافي؟", "؟")).toBe(true);
  });
});

describe("phraseTooLong", () => {
  it("counts the way the server does: trimmed, by character", () => {
    expect(phraseTooLong(` ${"ب".repeat(EMPHASIS_PHRASE_MAX)} `)).toBe(false);
    expect(phraseTooLong("😀".repeat(EMPHASIS_PHRASE_MAX))).toBe(false);
    expect(phraseTooLong("ب".repeat(EMPHASIS_PHRASE_MAX + 1))).toBe(true);
  });
});
