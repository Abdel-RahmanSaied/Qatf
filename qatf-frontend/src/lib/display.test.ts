import { describe, expect, it } from "vitest";
import { finishNoteKind, videoName } from "./display";

describe("finishNoteKind", () => {
  it("never calls a Finished clip a fallback because of a note", () => {
    expect(finishNoteKind({ finish_used: "template", caption_style_used: "" })).toBe("finished");
    expect(finishNoteKind({ finish_used: "template" })).toBe("finished");
  });
  it("says so when some clips, or all of them, got captions instead", () => {
    expect(finishNoteKind({ finish_used: "template", caption_style_used: "box" })).toBe("partly");
    expect(finishNoteKind({ finish_used: "captions", caption_style_used: "box" })).toBe("captions");
    expect(finishNoteKind({ finish_used: "", caption_style_used: "" })).toBe("unknown");
  });
});

describe("videoName", () => {
  it("uses the file name from a path", () => {
    expect(videoName({ id: "a1", video: "/data/media/talks/keynote.mov" })).toBe("keynote.mov");
    expect(videoName({ id: "a1", video: "C:\\media\\talk.mp4" })).toBe("talk.mp4");
  });

  it("falls back to the id when there is no video name", () => {
    expect(videoName({ id: "a1", video: "" })).toBe("a1");
    expect(videoName({ id: "a1", video: "/" })).toBe("a1");
  });
});
