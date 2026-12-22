import {expect, test} from "vitest";
import {directedZoom} from "../src/director.mjs";

test("director follows speech without stacking zoom or changing the static setting", () => {
  const cues = [{start: 4, until: 6}, {start: 5, until: 6}];
  expect(directedZoom(5, cues, "off", 1.25)).toBe(1);
  expect(directedZoom(5.5, cues, "auto", 1)).toBeCloseTo(1.1);
  expect(directedZoom(5, cues, "soft", 1)).toBeLessThan(directedZoom(5, cues, "bold", 1));
  expect(directedZoom(3, cues, "bold", 1)).toBe(1);
  expect(directedZoom(7, cues, "bold", 1)).toBe(1);
});
