import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { bedEvents, composeBed } from "../music/compose.mjs";
import { bigLineWindows, endStart, expandAt, totalSeconds } from "../src/schedule.mjs";

const sample = JSON.parse(readFileSync(new URL("../sample/manifest.json", import.meta.url), "utf8"));

describe("music bed", () => {
  it("places events on the clip's own moments", () => {
    const ev = bedEvents(sample);
    expect(ev.find((e) => e.kind === "swell")?.at).toBeLessThan(expandAt(sample.pauses, 24.4));
    expect(ev.filter((e) => e.kind === "hit").map((e) => e.at)).toEqual(
      expect.arrayContaining([
        expandAt(sample.pauses, 24.4),
        ...bigLineWindows(sample.emphasis, sample.words, sample.pauses, sample.duration, sample.fps).map((w) => w.start),
      ]),
    );
    const plucks = ev.filter((e) => e.kind === "pluck").map((e) => e.at);
    expect(plucks.length).toBeGreaterThan(0);
    expect(plucks.every((t, i) => i === 0 || t - plucks[i - 1] >= 1.2)).toBe(true);
    expect(ev.find((e) => e.kind === "close")?.at).toBe(endStart(sample));
    expect(bedEvents({ ...sample, end_card: undefined }).some((e) => e.kind === "close")).toBe(false);
  });
  it("gives no hit to a phrase that starts before the title has left", () => {
    const hits = (/** @type {{ from: number, to: number }[]} */ emphasis) =>
      bedEvents({ ...sample, emphasis }).filter((e) => e.kind === "hit").map((e) => e.at);
    expect(hits(sample.emphasis)).toEqual([3.31, 3.88, 20.28]);
    expect(hits([{ from: 0, to: 2 }, sample.emphasis[1]])).toEqual([3.31, 20.28]);
  });
  it("hits as each big line arrives, and only then, however long the line holds", () => {
    // Two lines close together, speech running straight on after both.
    const words = Array.from({ length: 30 }, (_, i) => ({ start: 5 + i * 0.2 }));
    const m = { ...sample, words, pauses: [[3.31, 3.86]], emphasis: [{ from: 3, to: 5 }, { from: 8, to: 10 }] };
    const hits = bedEvents(m).filter((e) => e.kind === "hit").map((e) => e.at);
    expect(hits).toEqual([3.31, words[3].start, words[8].start]);
  });
  it("composes a deterministic, peak-normalised stereo bed", () => {
    const bed = composeBed(sample);
    expect(bed.left.length).toBe(Math.round(totalSeconds(sample) * 48000));
    expect(bed.right.length).toBe(bed.left.length);
    const peak = (/** @type {Float32Array} */ a) => a.reduce((/** @type {number} */ m, /** @type {number} */ v) => Math.max(m, Math.abs(v)), 0); // no spread: 1.3M samples
    expect(Math.max(peak(bed.left), peak(bed.right))).toBeCloseTo(0.8, 2);
    const again = composeBed(sample);
    expect(Buffer.from(again.left.buffer).equals(Buffer.from(bed.left.buffer))).toBe(true);
  });
});
