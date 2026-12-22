import { describe, expect, it } from "vitest";
import { futureTime, validMetadata, visibilityFields } from "./publishing";

describe("YouTube upload details", () => {
  it("sends the local wall clock time as a future instant, starting private", () => {
    const selected = new Date(2031, 2, 15, 15, 12);
    expect(visibilityFields("schedule", "2031-03-15T15:12", 0)).toEqual({
      privacy: "private", publish_at: selected.toISOString(),
    });
    expect(futureTime("2031-03-15T15:12", selected.getTime())).toBeNull();
    expect(futureTime("2031-02-30T12:30", 0)).toBeNull();
    expect(visibilityFields("schedule", "")).toBeNull();
  });
  it("does not reuse a date after switching to immediate upload", () => {
    for (const mode of ["public", "private", "unlisted"] as const)
      expect(visibilityFields(mode, "2031-03-15T15:12")).toEqual({ privacy: mode, publish_at: null });
  });
  it("counts title characters and description bytes independently", () => {
    expect(validMetadata("   ", "")).toBe(false);
    expect(validMetadata("ع".repeat(100), "س".repeat(2500))).toBe(true);
    expect(validMetadata("ع".repeat(101), "")).toBe(false);
    expect(validMetadata("عنوان", "س".repeat(2501))).toBe(false);
    expect(validMetadata("عنوان", "<")).toBe(false);
  });
});
