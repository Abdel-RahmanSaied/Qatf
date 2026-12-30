import { describe, expect, it } from "vitest";
import type { JobResponse, PublicationReceipt } from "../api/types";
import { candidates, futureTime, initialSlot, localInput, slotAt, validMetadata, visibilityFields } from "./publishing";

describe("YouTube batch scheduling", () => {
  it("keeps the selected local hour across month boundaries and DST weekends", () => {
    expect(slotAt("2030-12-31T23:30", 3, 1)).toBe("2031-01-01T02:30");
    expect(slotAt("2032-02-28T18:00", 24, 1)).toBe("2032-02-29T18:00");
    expect(slotAt("2031-03-08T18:00", 24, 2)).toBe("2031-03-10T18:00");
    expect(slotAt("", 24, 0)).toBe("");
  });

  it("prefills the selected day and never suggests an elapsed evening", () => {
    const now = new Date(2030, 11, 31, 22, 30);
    expect(initialSlot("2031-01-01", now)).toBe("2031-01-01T18:00");
    expect(initialSlot("2030-12-31", now)).toBe("2030-12-31T23:30");
    expect(localInput(new Date(futureTime("2031-01-02T18:05", 0)!))).toBe("2031-01-02T18:05");
  });

  it("matches numbered files even with gaps and keeps uncertain retries out", () => {
    const job: Pick<JobResponse, "state" | "clips" | "outputs"> = {
      state: "done",
      clips: ["first", "skipped", "third"].map(title => ({
        start: 0, end: 15, title, hook: "", why: "", score: 0, emphasis: null, title_accent: null,
      })),
      outputs: ["01-a.mp4", "03-c.mp4"].map(name => ({ name, size_bytes: 1, url: name })),
    };
    const receipt = (name: string, state: PublicationReceipt["state"]): PublicationReceipt => ({
      name, state, platform: "youtube", privacy: "private", publish_at: null, error: null, remote_id: null,
    });
    for (const state of ["unknown", "review", "uploaded", "uploading", "updating"] as const) {
      expect(candidates(job, [receipt("01-a.mp4", state), receipt("03-c.mp4", "failed")]))
        .toEqual([{ name: "03-c.mp4", title: "third" }]);
    }
    expect(candidates({ ...job, state: "planned" }, [])).toEqual([]);
  });
});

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
