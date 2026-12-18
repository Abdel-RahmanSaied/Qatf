import { describe, expect, it } from "vitest";
import type { EditModel, WordModel } from "../api/types";
import { keepPending, spellingFixes } from "./spelling";

const words = (...texts: string[]): WordModel[] =>
  texts.map((text, i) => ({ text, start: i, end: i + 0.5 }));
const edit = (patch: Partial<EditModel>): EditModel =>
  ({ index: 1, was: "كفايه", text: "كفاية", by: "spelling", ...patch });

describe("spellingFixes", () => {
  it("marks an automatic fix that is in effect, with the word it replaced", () => {
    const fixes = spellingFixes({ words: words("دي", "كفاية"), edits: [edit({})] });
    expect([...fixes]).toEqual([[1, "كفايه"]]);
  });

  it("leaves a person's own correction unmarked", () => {
    expect(spellingFixes({ words: words("دي", "كفاية"), edits: [edit({ by: "hand" })] }).size).toBe(0);
  });

  it("leaves a stale fix unmarked: the server skipped it", () => {
    expect(spellingFixes({ words: words("دي", "تانية"), edits: [edit({})] }).size).toBe(0);
    expect(spellingFixes({ words: words("دي"), edits: [edit({})] }).size).toBe(0);
  });

  it("is empty for a server that sends no edits", () => {
    expect(spellingFixes({ words: words("دي") }).size).toBe(0);
  });
});

describe("keepPending", () => {
  it("keeps unsaved fixes when the same words come back with new text", () => {
    const before = words("دي", "كفايه", "من"), after = words("دي", "كفاية", "من");
    expect(keepPending({ 2: "مين" }, before, after)).toEqual({ 2: "مين" });
  });

  it("drops one the server has made itself", () => {
    expect(keepPending({ 1: "كفاية" }, words("دي", "كفايه"), words("دي", "كفاية"))).toEqual({});
  });

  it("drops them all when the words moved: an index would land on another word", () => {
    expect(keepPending({ 1: "مين" }, words("دي", "من"), words("دي", "يا", "من"))).toEqual({});
  });
});
