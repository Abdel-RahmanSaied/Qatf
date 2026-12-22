import { describe, expect, it } from "vitest";
import {
  describeBatch, describeFetch, describeRender, formatBytes, formatSeconds,
  parseSeconds, STAGES, stageIndex, transcriptParagraphs,
} from "./format";

describe("transcriptParagraphs", () => {
  const words = Array.from({ length: 95 }, (_, i) => ({
    start: i, end: i + 0.5, text: i === 23 ? "لماذا؟" : "word",
  }));
  it("breaks at sentence boundaries and limits uninterrupted runs without losing positions", () => {
    const paragraphs = transcriptParagraphs(words);
    expect(paragraphs.map((line) => line.length)).toEqual([24, 65, 6]);
    expect(paragraphs.flat()).toEqual(words.map((_, i) => i));
  });
  it("handles pauses and an empty transcript", () => {
    expect(transcriptParagraphs([words[0], words[1], words[4]])).toEqual([[0, 1], [2]]);
    expect(transcriptParagraphs([])).toEqual([]);
  });
});

describe("formatBytes", () => {
  it("scales units", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(18_432_119)).toBe("17.6 MB");
    expect(formatBytes(2_147_483_648)).toBe("2.0 GB");
  });
});

describe("formatSeconds", () => {
  it("renders M:SS.d", () => {
    expect(formatSeconds(184.32)).toBe("3:04.3");
    expect(formatSeconds(12.12999)).toBe("0:12.1");
    expect(formatSeconds(0)).toBe("0:00.0");
  });
  it("carries before it splits", () => {
    expect(formatSeconds(59.96)).toBe("1:00.0"); // same trap as ts_ass
    expect(formatSeconds(3599.99)).toBe("60:00.0");
  });
  it("never writes a negative or a NaN", () => {
    expect(formatSeconds(-3)).toBe("0:00.0");
    expect(formatSeconds(Number.NaN)).toBe("0:00.0");
  });
});

describe("parseSeconds", () => {
  it("reads minutes and seconds", () => {
    expect(parseSeconds("1:23")).toBe(83);
    expect(parseSeconds("1:23.4")).toBeCloseTo(83.4);
    expect(parseSeconds(" 0:05 ")).toBe(5);
    expect(parseSeconds("1:02:03")).toBe(3723);
  });
  it("reads seconds alone", () => {
    expect(parseSeconds("83.5")).toBe(83.5);
    expect(parseSeconds("12")).toBe(12);
    expect(parseSeconds("12.")).toBe(12); // half typed
    expect(parseSeconds(".5")).toBe(0.5);
  });
  it("reads what it wrote", () => {
    for (const seconds of [0, 12.1, 59.9, 83.4, 3723.5]) {
      expect(parseSeconds(formatSeconds(seconds))).toBeCloseTo(seconds);
    }
  });
  it("reads what an Arabic keyboard types", () => {
    expect(parseSeconds("\u0661:\u0662\u0663")).toBe(83);
    expect(parseSeconds("\u06F1\u06F2\u066B\u0665")).toBe(12.5);
    expect(parseSeconds("12,5")).toBe(12.5);
  });
  it("refuses what is not a time", () => {
    for (const text of ["", " ", "abc", "1:75", "1:60", "-5", "1:2:3:4", "1::2", ":", "1e3", "Infinity"]) {
      expect(parseSeconds(text)).toBeNull();
    }
  });
});

describe("stageIndex", () => {
  it("orders the happy path", () => {
    expect(stageIndex("queued")).toBe(0);
    expect(stageIndex("transcribing")).toBe(3);
    expect(stageIndex("rendering")).toBe(6);
  });
  it("puts done past the last stage", () => {
    expect(stageIndex("done")).toBe(STAGES.length);
  });
  it("returns -1 for states off the happy path", () => {
    expect(stageIndex("failed")).toBe(-1);
    expect(stageIndex("cancelled")).toBe(-1);
  });
  it("covers every stage exactly once", () => {
    expect(new Set(STAGES).size).toBe(STAGES.length);
  });
});

// RECONSTRUCTED alongside describeFetch itself — these pin the contract
// FetchProgress.tsx depends on, not necessarily the original assertions.
describe("describeFetch", () => {
  it("has no percent when the total is unknown — a bar needs a denominator", () => {
    const r = describeFetch({ downloaded_bytes: 1024, total_bytes: null, file_index: 1 });
    expect(r.percent).toBeNull();
    expect(r.text).toBe("1.0 KB");
  });

  it("reports downloaded over total when the total is known", () => {
    const r = describeFetch({
      downloaded_bytes: 512 * 1024 ** 2, total_bytes: 1024 ** 3, file_index: 1,
    });
    expect(r.percent).toBe(50);
    expect(r.text).toBe("512.0 MB / 1.0 GB");
  });

  // yt-dlp's total is an estimate it can overshoot. Clamp the BAR at 100 and
  // leave the byte counts alone: the bytes are measured, the total may not be.
  it("clamps the bar at 100% without touching the byte counts", () => {
    const r = describeFetch({
      downloaded_bytes: 1200, total_bytes: 1000, file_index: 1,
    });
    expect(r.percent).toBe(100);
    expect(r.text).toBe("1.2 KB / 1000 B");
  });

  // A merged DASH fetch restarts downloaded_bytes at zero for the audio
  // stream. A counter that visibly resets with nothing explaining it is a bug
  // report waiting to happen.
  // file_index is 1-based on the wire. Adding 1 here showed a single-stream
  // download as "file 2" from its first byte — seen live as "file 3".
  it("does not name the first (or only) part", () => {
    const r = describeFetch({ downloaded_bytes: 0, total_bytes: 100, file_index: 1 });
    expect(r.part).toBeNull();
    expect(r.text).toBe("0 B / 100 B");
  });

  it("names the second part, unshifted, once a merged fetch moves to audio", () => {
    const r = describeFetch({ downloaded_bytes: 0, total_bytes: 100, file_index: 2 });
    expect(r.part).toBe(2);
    expect(r.text).toBe("0 B / 100 B");
  });
});

describe("describeBatch", () => {
  it("adds finished clips to the one in flight", () => {
    const r = describeBatch([100, 200, 300], 1, 50);
    expect(r.done).toBe(150);
    expect(r.total).toBe(600);
    expect(r.percent).toBe(25);
  });

  // One clip without a recorded size makes the whole denominator a guess.
  it("has no percent when any size is unknown", () => {
    const r = describeBatch([100, 0, 300], 2, 10);
    expect(r.percent).toBeNull();
    expect(r.total).toBeNull();
    expect(r.done).toBe(110);
  });

  it("clamps at 100 when the server sends more than was recorded", () => {
    expect(describeBatch([100, 100], 1, 150).percent).toBe(100);
  });

  it("has nothing to report for no clips", () => {
    expect(describeBatch([], 0, 0)).toEqual({ percent: null, done: 0, total: null });
  });
});

describe("describeRender", () => {
  const reading = (done: number, total: number, clip = 3, count = 8) => ({
    clip_index: clip, clip_count: count, done_seconds: done, total_seconds: total,
  });

  it("is the share of video encoded across every clip", () => {
    const r = describeRender(reading(70, 280));
    expect(r.percent).toBe(25);
    expect(r.clip).toBe(3);
    expect(r.count).toBe(8);
    expect(r.left).toBe(210);
  });

  // Rounding up would show 100% while the last frames are still encoding.
  it("rounds down, so it never says 100% before the end", () => {
    expect(describeRender(reading(279.9, 280)).percent).toBe(99);
    expect(describeRender(reading(280, 280)).percent).toBe(100);
  });

  it("clamps a reading past the end", () => {
    const r = describeRender(reading(300, 280));
    expect(r.percent).toBe(100);
    expect(r.left).toBe(0);
  });

  it("has no percent for an empty plan", () => {
    expect(describeRender(reading(0, 0, 1, 0)).percent).toBeNull();
  });
});
