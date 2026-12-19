import { describe, expect, it } from "vitest";
import type { ClipModel, ClipOutput, JobState } from "../api/types";
import { earlierFiles, fileFor, filesFollowList, seedRows, tileFor } from "./clips";

const clip = (start: number, end: number): ClipModel =>
  ({ start, end, title: "t", hook: "", why: "", score: 0, emphasis: null, title_accent: null });

const file = (name: string): ClipOutput => ({ name, size_bytes: 1, url: `/clips/${name}` });

const THREE = [file("01-a.mp4"), file("02-b.mp4"), file("03-c.mp4")];

describe("seedRows", () => {
  it("gives every clip its place in the saved list and its own id", () => {
    const rows = seedRows([clip(0, 10), clip(20, 30)], 5);
    expect(rows.map((r) => [r.id, r.origin])).toEqual([[5, 0], [6, 1]]);
  });

  it("copies the clip, so editing a row cannot change the saved list", () => {
    const saved = [clip(0, 10)];
    const rows = seedRows(saved, 0);
    rows[0].clip.title = "changed";
    expect(saved[0].title).toBe("t");
  });
});

describe("filesFollowList", () => {
  it("trusts the files only while they are being made and once all are", () => {
    const trusted = (["queued", "fetching", "extracting", "transcribing", "selecting",
      "planned", "rendering", "done", "failed", "cancelled"] as JobState[])
      .filter(filesFollowList);
    expect(trusted).toEqual(["rendering", "done"]);
  });
});

describe("fileFor", () => {
  it("finds a clip's file by its place in the saved list", () => {
    expect(fileFor(1, "done", THREE)?.name).toBe("02-b.mp4");
  });

  it("gives a clip added since the last save no file", () => {
    expect(fileFor(null, "done", THREE)).toBeNull();
  });

  it("gives nothing when the files may be older than the list", () => {
    // Saved again, about to be replaced, or stopped before the render began.
    for (const state of ["planned", "queued", "cancelled", "failed"] as JobState[]) {
      expect(fileFor(0, state, THREE)).toBeNull();
    }
  });

  it("goes by the number in the name, so a missing file shifts nothing", () => {
    const gap = [file("01-a.mp4"), file("03-c.mp4")];
    expect(fileFor(1, "done", gap)).toBeNull();
    expect(fileFor(2, "done", gap)?.name).toBe("03-c.mp4");
  });

  it("falls back to list order for names without a number", () => {
    expect(fileFor(1, "done", [file("a.mp4"), file("b.mp4")])?.name).toBe("b.mp4");
  });

  it("has no file for a clip that is not made yet", () => {
    expect(fileFor(2, "rendering", THREE.slice(0, 2))).toBeNull();
  });
});

describe("tileFor", () => {
  it("shows no video column while the files cannot be trusted", () => {
    expect(tileFor(0, "planned", THREE)).toBeNull();
    expect(tileFor(0, "cancelled", THREE)).toBeNull();
  });

  it("names the clip being made, and the ones still waiting", () => {
    const made = THREE.slice(0, 1);
    expect(tileFor(0, "rendering", made)).toBe("video");
    expect(tileFor(1, "rendering", made)).toBe("making");
    expect(tileFor(2, "rendering", made)).toBe("waiting");
  });

  it("says every clip is waiting while a render waits to start", () => {
    // The old files are still on the record here, and must not be shown.
    expect(tileFor(0, "queued", THREE)).toBe("waiting");
    expect(tileFor(2, "queued", THREE)).toBe("waiting");
    expect(tileFor(null, "queued", THREE)).toBe("missing");
    expect(fileFor(0, "queued", THREE)).toBeNull();
  });

  it("says a clip added by hand is not made yet", () => {
    expect(tileFor(null, "done", THREE)).toBe("missing");
    expect(tileFor(null, "rendering", THREE)).toBe("missing");
  });
});

describe("earlierFiles", () => {
  it("shows the files on their own when they may be older than the list", () => {
    for (const state of ["planned", "failed", "cancelled"] as JobState[]) {
      expect(earlierFiles(state, THREE)).toBe(THREE);
    }
  });

  it("shows nothing apart when the cards hold them, or a render is about to delete them", () => {
    for (const state of ["done", "rendering", "queued"] as JobState[]) {
      expect(earlierFiles(state, THREE)).toEqual([]);
    }
  });

  it("puts every file either on a card or in the earlier group, never both", () => {
    const states: JobState[] = ["queued", "fetching", "extracting", "transcribing",
      "selecting", "planned", "rendering", "done", "failed", "cancelled"];
    for (const state of states) {
      const onCards = fileFor(0, state, THREE) !== null;
      const apart = earlierFiles(state, THREE).length > 0;
      expect(onCards && apart).toBe(false);
    }
  });
});
