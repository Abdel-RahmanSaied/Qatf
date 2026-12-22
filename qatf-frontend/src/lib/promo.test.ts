import { describe, expect, it } from "vitest";
import type { ClipOutput, JobState, PieceModel, PromoPlanModel } from "../api/types";
import {
  adoptPlan, blankPiece, draftOf, failedPiece, keepText, labelBad, MAX_PIECES, movePiece,
  pieceIssue, pieceNumbers, promoBlockers, promoDirty, promoFile, promoForWire, promoIssues,
  promoLength, promoSpeechSeconds, retime, saveProblem, setBeat, thumbnailTooBig, tooLongTexts,
} from "./promo";

const piece = (start: number | null, end: number | null, more: Partial<PieceModel> = {}): PieceModel => ({
  start, end, text: start === null ? "" : `words at ${start}`, quote: "q", role: "", beat: false,
  problem: start === null ? "unmatched" : null, ...more,
});

const plan = (pieces: PieceModel[], more: Partial<PromoPlanModel> = {}): PromoPlanModel => ({
  pieces, hook: "تطبيق بـ2000 جنيه؟", hook_accent: "بـ2000 جنيه؟", badge: "الحلقة كاملة على يوتيوب",
  cta: "شوف الحلقة كاملة على يوتيوب", cta_accent: "على يوتيوب", episode_title: "ليه التطبيق وقع؟",
  length_label: "9:03", total_seconds: 0, length: null, ...more,
});

const none = { series: null, channel_handle: null };
const good = plan([piece(0, 3), piece(10, 14.5, { beat: true }), piece(5, 8)]);

describe("movePiece", () => {
  it("keeps every piece, in the new order", () => {
    expect(movePiece(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"]);
    expect(movePiece(["a", "b", "c"], 2, 1)).toEqual(["a", "c", "b"]);
  });

  it("changes nothing when there is nowhere to go", () => {
    const list = ["a", "b"];
    expect(movePiece(list, 0, -1)).toBe(list);
    expect(movePiece(list, 1, 2)).toBe(list);
    expect(movePiece(list, 5, 0)).toBe(list);
  });
});

describe("setBeat", () => {
  it("leaves exactly one beat, wherever it was before", () => {
    expect(setBeat(good.pieces, 2).map((p) => p.beat)).toEqual([false, false, true]);
    expect(setBeat([piece(0, 1), piece(1, 2)], 0).map((p) => p.beat)).toEqual([true, false]);
  });
});

describe("promoSpeechSeconds", () => {
  it("adds up the placed pieces only", () => {
    expect(promoSpeechSeconds([...good.pieces, piece(null, null), piece(4, null)])).toBeCloseTo(10.5);
  });
});

describe("promoIssues", () => {
  it("finds nothing wrong with a good plan", () => {
    expect(promoIssues(good, none)).toEqual([]);
  });

  it("wants one of a title, a show name or a handle", () => {
    const untitled = { ...good, episode_title: "  " };
    expect(promoIssues(untitled, { series: " ", channel_handle: "" })).toEqual(["noDestination"]);
    expect(promoIssues(untitled, { ...none, series: "السوفتوير فين؟" })).toEqual([]);
    expect(promoIssues(untitled, { ...none, channel_handle: "@me" })).toEqual([]);
  });

  it("wants both lines that say YouTube", () => {
    expect(promoIssues({ ...good, badge: " " }, none)).toEqual(["noLabel"]);
    expect(promoIssues({ ...good, cta: "" }, none)).toEqual(["noLabel"]);
  });

  it("refuses a piece without both times", () => {
    expect(promoIssues(plan([piece(0, 3), piece(null, null)]), none)).toEqual(["unplaced"]);
    expect(promoIssues(plan([piece(3, null)]), none)).toEqual(["unplaced"]);
  });

  it("refuses a saved piece that says nothing, not one whose words are not known yet", () => {
    expect(promoIssues(plan([piece(0, 3, { text: "" })]), none)).toEqual(["noWords"]);
    expect(promoIssues(plan([piece(3, 3)]), none)).toEqual(["noWords"]);
    const draft = draftOf(good, 0);
    expect(promoIssues({ ...draft, pieces: [retime(blankPiece(9), { start: 1, end: 2 })] }, none))
      .toEqual([]);
  });

  it("refuses an empty plan and one with too many pieces", () => {
    expect(promoIssues(plan([]), none)).toEqual(["empty"]);
    const many = (n: number) => plan(Array.from({ length: n }, (_, i) => piece(i * 2, i * 2 + 1)));
    expect(promoIssues(many(MAX_PIECES), none)).toEqual([]);
    expect(promoIssues(many(MAX_PIECES + 1), none)).toEqual(["tooMany"]);
  });

  it("counts the holds in the 120 seconds, and allows exactly 120", () => {
    // 0.4 s after the last piece, 0.9 s after the beat, the longer of the two when
    // they are the same piece.
    expect(promoIssues(plan([piece(0, 119.6)]), none)).toEqual([]);
    expect(promoIssues(plan([piece(0, 119.7)]), none)).toEqual(["tooLong"]);
    expect(promoIssues(plan([piece(0, 119.1, { beat: true })]), none)).toEqual([]);
    expect(promoIssues(plan([piece(0, 60, { beat: true }), piece(60, 118.8)]), none))
      .toEqual(["tooLong"]);
  });

  it("never lets an overlap stop the promo: the server makes it", () => {
    expect(promoIssues(plan([piece(0, 5), piece(4, 9, { problem: "overlap" })]), none)).toEqual([]);
  });
});

describe("pieceIssue", () => {
  it("names what is wrong with one piece", () => {
    const pieces = [piece(0, 5), piece(null, null), piece(9, 8), piece(4, 6), piece(20, 21, { text: "" }),
      piece(5, 5.5)];
    // The last one repeats piece 4, not piece 1, which only touches it.
    expect(pieces.map((_, i) => pieceIssue(pieces, i)))
      .toEqual([null, "unplaced", "reversed", "overlap", "noWords", "overlap"]);
    expect(pieceIssue([piece(0, 5), piece(5, 6)], 1)).toBeNull();
  });

  it("is worked out from the times on screen, not from what the server said of the old ones", () => {
    expect(pieceIssue([piece(0, 5), piece(7, 9, { problem: "overlap" })], 1)).toBeNull();
  });

  it("numbers pieces as the server does, from one", () => {
    expect(pieceNumbers([piece(null, null), piece(0, 1), piece(null, 4)], "unplaced")).toEqual([1, 3]);
  });
});

describe("the draft", () => {
  const draft = draftOf(good, 10);

  it("is not dirty as it was loaded, or when an edit is taken back", () => {
    expect(promoDirty(good, draft)).toBe(false);
    const moved = { ...draft, pieces: movePiece(draft.pieces, 0, 1) };
    expect(promoDirty(good, moved)).toBe(true);
    expect(promoDirty(good, { ...moved, pieces: movePiece(moved.pieces, 1, 0) })).toBe(false);
  });

  it("sees a text, a time, the beat, an added piece and a removed one", () => {
    expect(promoDirty(good, { ...draft, hook: "x" })).toBe(true);
    expect(promoDirty(good, { ...draft, pieces: [retime(draft.pieces[0], { end: 3.1 }), ...draft.pieces.slice(1)] })).toBe(true);
    expect(promoDirty(good, { ...draft, pieces: setBeat(draft.pieces, 0) })).toBe(true);
    expect(promoDirty(good, { ...draft, pieces: [...draft.pieces, blankPiece(99)] })).toBe(true);
    expect(promoDirty(good, { ...draft, pieces: draft.pieces.slice(1) })).toBe(true);
  });

  it("does not call what the server works out an edit", () => {
    const changed: PromoPlanModel = { ...good, total_seconds: 99, length: "long" };
    expect(promoDirty(changed, draft)).toBe(false);
  });

  it("sends exact times, and nothing the server would not read", () => {
    const exact = draftOf(plan([piece(4.950000000000001, 5.95, { role: "problem", beat: true })]), 0);
    expect(promoForWire(exact).pieces).toEqual([
      { start: 4.950000000000001, end: 5.95, quote: "q", role: "problem", beat: true },
    ]);
    expect(Object.keys(promoForWire(draft)).sort()).toEqual([
      "badge", "cta", "cta_accent", "episode_title", "hook", "hook_accent", "length_label", "pieces",
    ]);
  });

  it("forgets a piece's words when its times change, and knows them again when they are put back", () => {
    const moved = retime(draft.pieces[0], { start: 1 });
    expect(moved.text).toBeNull();
    expect(retime(moved, { start: 0 }).text).toBe("words at 0");
  });
});

describe("adoptPlan", () => {
  const draft = draftOf(good, 0);

  it("leaves the draft alone when a poll brings the same plan", () => {
    expect(adoptPlan(draft, good, structuredClone(good), 50)).toBe(draft);
  });

  it("takes a changed plan while nobody has edited", () => {
    const next = plan([piece(0, 3, { text: "corrected" })]);
    expect(adoptPlan(draft, good, next, 50).pieces[0]).toMatchObject({ id: 50, text: "corrected" });
  });

  it("never throws an edit away", () => {
    const edited = { ...draft, hook: "mine" };
    expect(adoptPlan(edited, good, plan([piece(0, 1)]), 50)).toBe(edited);
  });
});

describe("promoBlockers", () => {
  const bad = plan([piece(0, 3), piece(null, null)]);

  it("goes by the saved plan, which is the one that gets made", () => {
    expect(promoBlockers(good, null, none)).toEqual([]);
    const broken = { ...draftOf(good, 0), badge: "" };
    expect(promoBlockers(good, broken, none)).toEqual([]);
  });

  it("asks for a save once the edits fix what the saved plan has wrong", () => {
    const draft = draftOf(bad, 0);
    expect(promoBlockers(bad, draft, none)).toEqual(["unplaced"]);
    expect(promoBlockers(bad, { ...draft, pieces: draft.pieces.slice(0, 1) }, none)).toEqual(["unsaved"]);
  });
});

describe("what a save would be refused for", () => {
  const draft = draftOf(good, 0);

  it("counts characters as the server does, not UTF-16 units", () => {
    expect(tooLongTexts({ ...draft, badge: "😀".repeat(60) })).toEqual([]);
    expect(tooLongTexts({ ...draft, badge: "😀".repeat(61), hook: "x".repeat(81) })).toEqual(["hook", "badge"]);
    expect(tooLongTexts({ ...draft, hook: "x".repeat(80), cta: "x".repeat(80), episode_title: "x".repeat(200) })).toEqual([]);
  });

  it("reads a length in any digits", () => {
    for (const ok of ["", "9:03", "1:02:03", "٩:٠٣", "12:59"]) expect(labelBad(ok)).toBe(false);
    for (const no of ["9", "9:3", "123:00", "1:02:03:04", "nine", " 9:03"]) expect(labelBad(no)).toBe(true);
  });

  it("names the first thing in the way, with its piece", () => {
    expect(saveProblem(draft)).toBeNull();
    expect(saveProblem({ ...draft, pieces: [draft.pieces[0], retime(draft.pieces[1], { end: 1 })] }))
      .toEqual({ kind: "reversed", piece: 2 });
    expect(saveProblem({ ...draft, hook: "x".repeat(81) })).toEqual({ kind: "text" });
    expect(saveProblem({ ...draft, length_label: "x" })).toEqual({ kind: "text" });
    const many = Array.from({ length: MAX_PIECES + 1 }, (_, i) => blankPiece(i));
    expect(saveProblem({ ...draft, pieces: many })).toEqual({ kind: "tooMany" });
  });

  it("lets a plan that cannot be made yet be saved", () => {
    expect(saveProblem({ ...draft, badge: "", pieces: [blankPiece(1)] })).toBeNull();
    expect(saveProblem({ ...draft, pieces: [] })).toBeNull();
    expect(saveProblem({ ...draft, pieces: [retime(blankPiece(1), { start: 3, end: 3 })] })).toBeNull();
  });
});

describe("promoLength", () => {
  it("mirrors the server's slack of three seconds either side", () => {
    expect(promoLength(17, 20)).toBeNull();
    expect(promoLength(16.9, 20)).toBe("short");
    expect(promoLength(23, 20)).toBeNull();
    expect(promoLength(23.1, 20)).toBe("long");
  });
});

describe("promoFile", () => {
  const out: ClipOutput = { name: "promo.mp4", size_bytes: 42, url: "/jobs/a/clips/promo.mp4" };

  it("is the result only once the job is done: before that it may be the earlier one", () => {
    const shown = (["queued", "selecting", "planned", "rendering", "done", "failed", "cancelled"] as JobState[])
      .filter((state) => promoFile(state, [out]) !== null);
    expect(shown).toEqual(["done"]);
    expect(promoFile("done", [])).toBeNull();
  });

  it("has an address that changes with the file, which is always called promo.mp4", () => {
    expect(promoFile("done", [out])?.url).toBe("/jobs/a/clips/promo.mp4?v=42");
    expect(promoFile("done", [out])?.name).toBe("promo.mp4");
  });
});

describe("small readings", () => {
  it("finds the piece a failed render named", () => {
    expect(failedPiece("PromoNotReady: piece 3 is not placed")).toBe(3);
    expect(failedPiece("PromoNotReady: the promo has no pieces")).toBeNull();
    expect(failedPiece("CommandFailed: piece 3")).toBeNull();
    expect(failedPiece(null)).toBeNull();
  });

  it("refuses a thumbnail only past the server's own limit", () => {
    expect(thumbnailTooBig({ size: 10 * 1024 * 1024 })).toBe(false);
    expect(thumbnailTooBig({ size: 10 * 1024 * 1024 + 1 })).toBe(true);
  });

  it("keeps an optional text as typed, and calls a blank one unset", () => {
    expect(keepText("a ")).toBe("a ");
    expect(keepText("  ")).toBeNull();
  });
});
