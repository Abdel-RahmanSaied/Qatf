import { describe, expect, it } from "vitest";
import { DEFAULT_OPTIONS } from "../api/types";
import type { ClipModel, JobOptions } from "../api/types";
import { setLine } from "./emphasis";
import { planChanged, renderChanges, renderErrors } from "./remake";

const saved: JobOptions = {
  ...DEFAULT_OPTIONS, language: "ar", clips: 8, crf: 18, channel_handle: "@mine",
};

describe("renderChanges", () => {
  it("sends a template change on Finished clips only", () => {
    const finished: JobOptions = { ...saved, finish: "template" };
    expect(renderChanges(finished, { ...finished, template: "pulse" })).toEqual({ template: "pulse" });
    expect(renderChanges(saved, { ...saved, template: "cinema" })).toEqual({});
    expect(renderChanges(saved, { ...finished, template: "cinema" }))
      .toEqual({ finish: "template", template: "cinema" });
  });

  it("sends nothing when nothing was changed", () => {
    expect(renderChanges(saved, { ...saved })).toEqual({});
  });

  it("sends only what was changed", () => {
    expect(renderChanges(saved, { ...saved, finish: "template" })).toEqual({ finish: "template" });
    expect(renderChanges(saved, { ...saved, codec: "h264", captions: false }))
      .toEqual({ codec: "h264", captions: false });
  });

  it("sends null for a handle that was cleared on a Finished job", () => {
    const finished: JobOptions = { ...saved, finish: "template" };
    expect(renderChanges(finished, { ...finished, channel_handle: null }))
      .toEqual({ channel_handle: null });
  });

  it("leaves out a half-typed handle once the look is captions only", () => {
    const finished: JobOptions = { ...saved, finish: "template" };
    expect(renderChanges(finished, { ...finished, finish: "captions", channel_handle: "@", music: false }))
      .toEqual({ finish: "captions" });
  });

  it("never sends an option of a step that is over", () => {
    expect(renderChanges(saved, { ...saved, language: "en", clips: 2, whisper: "small" })).toEqual({});
  });
});

describe("renderErrors", () => {
  it("keeps only errors the panel shows a field for", () => {
    expect(renderErrors({ crf: "bad", language: "bad", clips: "bad" })).toEqual({ crf: "bad" });
  });
});

describe("planChanged", () => {
  const clip: ClipModel = {
    start: 1, end: 31, title: "One", hook: "", why: "", score: 0.5,
    emphasis: null, title_accent: null,
  };

  it("is false for the list as it was loaded", () => {
    expect(planChanged([{ ...clip }], [clip])).toBe(false);
  });

  it("sees an added clip, an edit, a new order and a typed big line", () => {
    const other = { ...clip, start: 40, end: 70 };
    expect(planChanged([clip, other], [clip])).toBe(true);
    expect(planChanged([{ ...clip, title: "Two" }], [clip])).toBe(true);
    expect(planChanged([other, clip], [clip, other])).toBe(true);
    expect(planChanged([setLine(clip, 0, "a phrase")], [clip])).toBe(true);
  });

  it("is false again once an edit is taken back", () => {
    expect(planChanged([setLine(setLine(clip, 0, "a"), 0, "")], [clip])).toBe(false);
  });
});

describe("making a promo again", () => {
  const promo: JobOptions = { ...saved, kind: "promo", series: "Show" };

  it("sends the show name and handle, which are the job's and not the plan's", () => {
    expect(renderChanges(promo, { ...promo, series: null, channel_handle: "@other", crf: 22 }))
      .toEqual({ series: null, channel_handle: "@other", crf: 22 });
  });

  it("sends nothing a promo ignores, and never a promo's option from a clips job", () => {
    expect(renderChanges(promo, { ...promo, finish: "template", captions: false, ten_bit: true })).toEqual({});
    expect(renderChanges(saved, { ...saved, series: "x" })).toEqual({});
  });

  it("keeps only the errors its panel can show", () => {
    expect(renderErrors({ series: "bad", per_line: "bad", crf: "bad" }, "promo"))
      .toEqual({ series: "bad", crf: "bad" });
  });
});
