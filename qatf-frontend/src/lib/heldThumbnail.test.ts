import { describe, expect, it } from "vitest";
import { dropThumbnail, heldThumbnail, holdThumbnail, thumbnailFailure } from "./heldThumbnail";

describe("a thumbnail that did not arrive", () => {
  it("is kept for its own job until it is dropped", () => {
    const file = new File(["x"], "t.png");
    holdThumbnail("a", file);
    expect(heldThumbnail("a")).toBe(file);
    expect(heldThumbnail("b")).toBeNull();
    dropThumbnail("a");
    expect(heldThumbnail("a")).toBeNull();
  });

  it("is only reported from what New job put there", () => {
    expect(thumbnailFailure({ thumbnailFailed: "too large" })).toBe("too large");
    for (const other of [null, undefined, "x", 3, {}, { thumbnailFailed: 4 }]) {
      expect(thumbnailFailure(other)).toBeNull();
    }
  });
});
