import { describe, expect, it } from "vitest";
import { DEFAULT_OPTIONS } from "../api/types";
import {
  channelHandleError, DURATION_SLACK, lengthIssue, optionsForWire,
  transcriptEditGuard, validateOptions,
} from "./rules";
import type { WordModel } from "../api/types";

describe("validateOptions", () => {
  it("accepts the defaults", () => {
    expect(validateOptions(DEFAULT_OPTIONS)).toEqual({});
  });

  it("mirrors min_len <= max_len", () => {
    const errors = validateOptions({ ...DEFAULT_OPTIONS, min_len: 60, max_len: 30 });
    expect(errors.min_len).toBeTruthy();
  });

  it("mirrors the language tag pattern (it is part of a cache FILENAME server-side)", () => {
    expect(validateOptions({ ...DEFAULT_OPTIONS, language: "ar" })).toEqual({});
    expect(validateOptions({ ...DEFAULT_OPTIONS, language: "en-US" })).toEqual({});
    expect(validateOptions({ ...DEFAULT_OPTIONS, language: "../x" }).language).toBeTruthy();
  });

  it("bounds clips, crf and per_line", () => {
    expect(validateOptions({ ...DEFAULT_OPTIONS, clips: 0 }).clips).toBeTruthy();
    expect(validateOptions({ ...DEFAULT_OPTIONS, clips: 51 }).clips).toBeTruthy();
    expect(validateOptions({ ...DEFAULT_OPTIONS, crf: 52 }).crf).toBeTruthy();
    expect(validateOptions({ ...DEFAULT_OPTIONS, per_line: 9 }).per_line).toBeTruthy();
  });

  it("accepts every resolution form the backend parses", () => {
    for (const r of ["source", "1080p", "1440p", "4k", "1080x1920", "1214x2160"]) {
      expect(validateOptions({ ...DEFAULT_OPTIONS, resolution: r })).toEqual({});
    }
    expect(validateOptions({ ...DEFAULT_OPTIONS, resolution: "huge" }).resolution).toBeTruthy();
  });

  it("normalises resolution the way parse_resolution does", () => {
    // The server strips and lowercases before matching, so refusing these
    // would reject input it accepts.
    for (const r of ["4K", " 1080p ", "SOURCE", "1080X1920"]) {
      expect(validateOptions({ ...DEFAULT_OPTIONS, resolution: r })).toEqual({});
    }
  });

  it("enforces the language max_length the schema also enforces", () => {
    // Matches LANGUAGE_RE (subtag chain) but exceeds the 32-char cap.
    const long = "en-AAAAAAAA-BBBBBBBB-CCCCCCCC-DDDDDDDD";
    expect(long.length).toBeGreaterThan(32);
    expect(validateOptions({ ...DEFAULT_OPTIONS, language: long }).language).toBeTruthy();
  });
});

describe("transcriptEditGuard", () => {
  const original: WordModel[] = [
    { text: "هو", start: 204.11, end: 204.29 },
    { text: "من", start: 204.29, end: 204.58 },
  ];

  it("allows a text-only correction", () => {
    const edited = [original[0], { ...original[1], text: "مين" }];
    expect(transcriptEditGuard(original, edited)).toBeNull();
  });

  it("refuses a changed word count", () => {
    expect(transcriptEditGuard(original, [original[0]])).toMatch(/word count/);
  });

  it("refuses a retiming", () => {
    const edited = [original[0], { ...original[1], start: 204.30 }];
    expect(transcriptEditGuard(original, edited)).toMatch(/timing/);
  });
});

describe("lengthIssue", () => {
  const clip = (start: number, end: number) => ({ start, end });

  it("accepts a clip inside the range, and the slack either side of it", () => {
    expect(lengthIssue(clip(0, 40), 30, 52)).toBeNull();
    expect(lengthIssue(clip(0, 52 + DURATION_SLACK), 30, 52)).toBeNull();
    expect(lengthIssue(clip(0, 30 - DURATION_SLACK), 30, 52)).toBeNull();
  });

  it("labels beyond the slack, by the same absolute rule classify_duration applies", () => {
    expect(lengthIssue(clip(0, 55), 30, 52)).toBe("long");
    expect(lengthIssue(clip(0, 24), 30, 52)).toBe("short");
  });

  it("puts an end at or before the start ahead of everything else", () => {
    expect(lengthIssue(clip(30, 30), 30, 52)).toBe("order");
    expect(lengthIssue(clip(30, 12), 30, 52)).toBe("order");
    expect(lengthIssue(clip(0, Number.NaN), 30, 52)).toBe("order");
  });
});

describe("channelHandleError", () => {
  it("mirrors HANDLE_PATTERN, and an empty handle is fine", () => {
    expect(channelHandleError("@qatf.team")).toBeNull();
    expect(channelHandleError("@a.b_c")).toBeNull();
    expect(channelHandleError("no-at")).not.toBeNull();
    expect(channelHandleError("@" + "a".repeat(31))).not.toBeNull();
    expect(channelHandleError("")).toBeNull();          // optional
  });

  it("accepts the longest handle the server accepts, and refuses a bare @", () => {
    expect(channelHandleError("@" + "a".repeat(30))).toBeNull();
    expect(channelHandleError("@")).not.toBeNull();
    expect(channelHandleError("@قطف")).not.toBeNull();
    expect(channelHandleError("@a b")).not.toBeNull();
  });
});

describe("the Finished options", () => {
  const finished = { ...DEFAULT_OPTIONS, finish: "template" as const };

  it("keeps captions-only as the default", () => {
    expect(DEFAULT_OPTIONS.finish).toBe("captions");
    expect(DEFAULT_OPTIONS.channel_handle).toBeNull();
    expect(DEFAULT_OPTIONS.music).toBe(true);
  });

  it("flags a bad handle only while the handle field is on screen", () => {
    expect(validateOptions({ ...finished, channel_handle: "nope" }).channel_handle).toBeTruthy();
    expect(validateOptions({ ...DEFAULT_OPTIONS, channel_handle: "nope" })).toEqual({});
  });

  it("never sends a handle the server would refuse from a field nobody can see", () => {
    // The server checks the pattern whatever `finish` is.
    expect(optionsForWire({ ...DEFAULT_OPTIONS, channel_handle: "nope" }).channel_handle).toBeNull();
    expect(optionsForWire({ ...finished, channel_handle: "@a" }).channel_handle).toBe("@a");
    expect(optionsForWire({ ...finished, channel_handle: "" }).channel_handle).toBeNull();
  });
});

describe("the promo's options", () => {
  const promo = { ...DEFAULT_OPTIONS, kind: "promo" as const };

  it("checks the promo's own fields, by the server's limits", () => {
    expect(validateOptions(promo)).toEqual({});
    for (const bad of [9, 46, 20.5, Number.NaN]) {
      expect(validateOptions({ ...promo, promo_seconds: bad }).promo_seconds).toBeTruthy();
    }
    expect(validateOptions({ ...promo, promo_seconds: 10 })).toEqual({});
    expect(validateOptions({ ...promo, promo_seconds: 45 })).toEqual({});
    expect(validateOptions({ ...promo, channel_handle: "nope" }).channel_handle).toBeTruthy();
    // Counted after trimming, and by character: an emoji is one, not two.
    expect(validateOptions({ ...promo, series: ` ${"😀".repeat(80)} ` })).toEqual({});
    expect(validateOptions({ ...promo, series: "x".repeat(81) }).series).toBeTruthy();
    expect(validateOptions({ ...promo, episode_title: "x".repeat(200) })).toEqual({});
    expect(validateOptions({ ...promo, episode_title: "x".repeat(201) }).episode_title).toBeTruthy();
  });

  it("flags nothing in a field the page has hidden", () => {
    expect(validateOptions({ ...promo, clips: 0, min_len: 90, per_line: 99 })).toEqual({});
    expect(validateOptions({ ...DEFAULT_OPTIONS, promo_seconds: 1, series: "x".repeat(99) })).toEqual({});
  });

  it("sends hidden fields as their defaults, since the server checks them all", () => {
    const sent = optionsForWire({
      ...promo, clips: 0, min_len: 90, per_line: 99, finish: "template", ten_bit: true,
      auto_render: true, series: " x ", episode_title: "  ", channel_handle: "@me", crf: 18,
    });
    expect(sent).toEqual({
      ...DEFAULT_OPTIONS, kind: "promo", series: "x", channel_handle: "@me", crf: 18,
    });
    const clips = optionsForWire({ ...DEFAULT_OPTIONS, promo_seconds: 1, series: "s", episode_title: "t" });
    expect(clips).toEqual(DEFAULT_OPTIONS);
  });
});
