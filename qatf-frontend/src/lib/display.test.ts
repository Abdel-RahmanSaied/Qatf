import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { en } from "../i18n/en";
import {
  awaitsReview, deviceKind, failureKind, finishNoteKind, firstClipTitle, problemText,
  providerName, safeLink, statusKind, videoName, youtubeId,
} from "./display";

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

  const fetched = { id: "a1", video: "/data/a1/source/source.mp4", source: "youtube" as const };

  it("calls a YouTube video by the title YouTube gave it", () => {
    const url = "https://youtu.be/dn9lgZJKwZQ";
    expect(videoName({ ...fetched, url, source_title: "  كيف تتعلم لغة جديدة  " }))
      .toBe("كيف تتعلم لغة جديدة");
  });

  it("uses the short link while there is no title, never source.mp4", () => {
    const url = "https://www.youtube.com/watch?v=dn9lgZJKwZQ&t=42";
    expect(videoName({ ...fetched, url, source_title: "" })).toBe("youtu.be/dn9lgZJKwZQ");
    expect(videoName({ ...fetched, url })).toBe("youtu.be/dn9lgZJKwZQ");
    expect(videoName({ ...fetched, video: "<pending fetch>", url })).toBe("youtu.be/dn9lgZJKwZQ");
  });

  it("falls back to the id when the link holds no video id", () => {
    expect(videoName({ ...fetched, url: "https://www.youtube.com/" })).toBe("a1");
    expect(videoName({ ...fetched, url: "" })).toBe("a1");
    expect(videoName({ ...fetched })).toBe("a1");
  });
});

describe("youtubeId", () => {
  it("finds the id in every shape the server lets through", () => {
    expect(youtubeId("https://youtu.be/Wal49rZjHMM?si=9PvHGJQCwftMQjWC")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://www.youtube.com/watch?v=Wal49rZjHMM&t=42")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://m.youtube.com/watch?t=42&v=Wal49rZjHMM")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://www.youtube.com/shorts/Wal49rZjHMM")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://www.youtube.com/live/Wal49rZjHMM?feature=share")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://www.youtube.com/embed/Wal49rZjHMM")).toBe("Wal49rZjHMM");
    expect(youtubeId("https://youtu.be/a-b_c1D2E3F")).toBe("a-b_c1D2E3F");
  });

  it("gives null where there is no id, or the text is not a link", () => {
    expect(youtubeId("")).toBeNull();
    expect(youtubeId("not a link")).toBeNull();
    expect(youtubeId("https://www.youtube.com/")).toBeNull();
    expect(youtubeId("https://www.youtube.com/watch")).toBeNull();
    expect(youtubeId("https://www.youtube.com/playlist?list=PL123")).toBeNull();
    expect(youtubeId("https://www.youtube.com/shorts/")).toBeNull();
  });

  it("refuses an id holding anything an id cannot", () => {
    expect(youtubeId("https://www.youtube.com/watch?v=<b>x</b>")).toBeNull();
    expect(youtubeId("https://www.youtube.com/watch?v=a b c d e f")).toBeNull();
    expect(youtubeId("https://youtu.be/abc")).toBeNull(); // too short to be one
  });
});

describe("safeLink", () => {
  it("lets an https address through", () => {
    expect(safeLink("https://youtu.be/dn9lgZJKwZQ")).toBe("https://youtu.be/dn9lgZJKwZQ");
  });

  it("keeps everything else as text", () => {
    expect(safeLink("javascript:alert(1)")).toBeNull();
    expect(safeLink("JaVaScRiPt:alert(1)")).toBeNull();
    expect(safeLink("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(safeLink("http://youtu.be/dn9lgZJKwZQ")).toBeNull();
    expect(safeLink("file:///etc/passwd")).toBeNull();
    expect(safeLink("youtu.be/dn9lgZJKwZQ")).toBeNull();
    expect(safeLink("")).toBeNull();
    expect(safeLink(null)).toBeNull();
    expect(safeLink(undefined)).toBeNull();
  });
});

describe("statusKind", () => {
  const job = (state: Parameters<typeof statusKind>[0]["state"], clips: number, outputs: number) =>
    ({ state, clips: Array(clips).fill(0), outputs: Array(outputs).fill(0) });

  it("is the state itself everywhere but planned", () => {
    expect(statusKind(job("transcribing", 0, 0))).toBe("transcribing");
    expect(statusKind(job("done", 3, 3))).toBe("done");
    expect(statusKind(job("failed", 0, 0))).toBe("failed");
    expect(statusKind(job("queued", 3, 3))).toBe("queued");
  });

  it("tells the three kinds of planned apart", () => {
    expect(statusKind(job("planned", 3, 0))).toBe("planned");
    expect(statusKind(job("planned", 0, 0))).toBe("plannedEmpty");
    expect(statusKind(job("planned", 3, 3))).toBe("plannedChanged");
    // nothing picked wins: there is no list for the files to differ from
    expect(statusKind(job("planned", 0, 2))).toBe("plannedEmpty");
  });
});

describe("awaitsReview", () => {
  const job = (state: Parameters<typeof awaitsReview>[0]["state"], clips: number, outputs: number) =>
    ({ state, clips: Array(clips).fill(0), outputs: Array(outputs).fill(0) });
  const plannedPromo = (pieces: number[]) => ({ ...job("planned", 0, 0), promo: { pieces } });

  it("holds while a plan is waiting and nothing was made from it", () => {
    expect(awaitsReview(job("planned", 3, 0))).toBe(true);
    expect(awaitsReview(plannedPromo([0]))).toBe(true);
    expect(awaitsReview(job("planned", 3, 3))).toBe(false);
    expect(awaitsReview(job("selecting", 0, 0))).toBe(false);
    expect(awaitsReview(job("done", 3, 0))).toBe(false);
  });

  it("holds when the model picked nothing, for clips as for a promo", () => {
    expect(awaitsReview(job("planned", 0, 0))).toBe(true);
    expect(awaitsReview(plannedPromo([]))).toBe(true);
  });
});

describe("failureKind", () => {
  it("reads the two failures on real job records", () => {
    expect(failureKind("SourceNotFetchable: could not fetch the video: DownloadError"))
      .toBe("download");
    expect(failureKind("interrupted by a server restart")).toBe("restart");
  });

  it("knows the server's own error classes", () => {
    expect(failureKind("NoSpeechFound: no speech found in the audio")).toBe("noSpeech");
    expect(failureKind("ProviderNotConfigured: OPENROUTER_API_KEY is not set")).toBe("aiSetup");
    expect(failureKind("ModelResponseError: the model returned no JSON")).toBe("aiAnswer");
    expect(failureKind("ModelRefused: the model declined")).toBe("aiAnswer");
    expect(failureKind("ThinkingRequired: turn llm_thinking on")).toBe("thinking");
    expect(failureKind("TranscriptTooLong: 410000 tokens")).toBe("tooLong");
    expect(failureKind("SeedTooLong: vocabulary is 500 tokens")).toBe("words");
    expect(failureKind("FFmpegNotFound: ffmpeg is not on PATH")).toBe("setup");
    expect(failureKind("TranscriberNotAvailable: faster-whisper is not installed")).toBe("setup");
    expect(failureKind("CommandFailed: ffmpeg exited 1")).toBe("tool");
  });

  it("knows what the AI client libraries raise", () => {
    expect(failureKind("AuthenticationError: Error code: 401")).toBe("aiSetup");
    expect(failureKind("BadRequestError: Error code: 400 - {'error': 'x'}")).toBe("aiRequest");
    expect(failureKind("NotFoundError: Error code: 404")).toBe("aiRequest");
    expect(failureKind("RateLimitError: Error code: 429")).toBe("aiBusy");
    expect(failureKind("APIConnectionError: Connection error.")).toBe("aiBusy");
    expect(failureKind("APITimeoutError: Request timed out.")).toBe("aiBusy");
  });

  it("lets what the text says win over the class that carried it", () => {
    expect(failureKind("CommandFailed: av_interleaved_write_frame(): No space left on device"))
      .toBe("disk");
    expect(failureKind("OSError: [Errno 28] No space left on device")).toBe("disk");
    expect(failureKind("RuntimeError: CUDA out of memory. Tried to allocate 2 GiB"))
      .toBe("memory");
    expect(failureKind("MemoryError: ")).toBe("memory");
    expect(failureKind("MemoryError")).toBe("memory");
  });

  it("never guesses: anything else is unknown", () => {
    expect(failureKind(null)).toBe("unknown");
    expect(failureKind(undefined)).toBe("unknown");
    expect(failureKind("")).toBe("unknown");
    expect(failureKind("   ")).toBe("unknown");
    expect(failureKind("KeyError: 'clips'")).toBe("unknown");
    expect(failureKind("something broke")).toBe("unknown");
    // a class named inside the message is not the class that was raised
    expect(failureKind("ValueError: wrapped NoSpeechFound: nothing")).toBe("unknown");
    // names every object answers to must not match
    expect(failureKind("constructor: x")).toBe("unknown");
    expect(failureKind("toString: x")).toBe("unknown");
    expect(failureKind("__proto__: x")).toBe("unknown");
  });
});

describe("deviceKind", () => {
  it("names a graphics card and a processor", () => {
    expect(deviceKind("cuda")).toBe("gpu");
    expect(deviceKind("cuda:0")).toBe("gpu");
    expect(deviceKind("CUDA")).toBe("gpu");
    expect(deviceKind("gpu")).toBe("gpu");
    expect(deviceKind("cpu")).toBe("cpu");
  });

  it("gives null for nothing, and for a name it does not know", () => {
    expect(deviceKind(null)).toBeNull();
    expect(deviceKind(undefined)).toBeNull();
    expect(deviceKind("")).toBeNull();
    expect(deviceKind("mps")).toBeNull();
    expect(deviceKind("auto")).toBeNull();
  });
});

describe("providerName", () => {
  it("writes a known service the way its maker does", () => {
    expect(providerName("openrouter")).toBe("OpenRouter");
    expect(providerName("openai")).toBe("OpenAI");
    expect(providerName("vllm")).toBe("vLLM");
  });

  it("shows an unknown key as it came", () => {
    expect(providerName("acme")).toBe("acme");
    expect(providerName("constructor")).toBe("constructor");
    expect(providerName("")).toBe("");
  });
});

describe("problemText", () => {
  it("says an unanswered request in the page's own words", () => {
    expect(problemText(new ApiError(0, "cannot reach the server"), en)).toBe(en.common.unreachable);
  });

  it("shows the server's reason as it came", () => {
    expect(problemText(new ApiError(409, "job is already done"), en)).toBe("job is already done");
    expect(problemText(new ApiError(500, "HTTP 500"), en)).toBe("HTTP 500");
  });

  it("never shows a person the page's own fault", () => {
    const fault = new TypeError("Cannot read properties of undefined (reading 'x')");
    expect(problemText(fault, en)).toBe(en.common.genericError);
    expect(problemText(fault, en, "Couldn't save.")).toBe("Couldn't save.");
    expect(problemText("a string", en)).toBe(en.common.genericError);
    // the fallback is for faults only: a server reason still wins
    expect(problemText(new ApiError(422, "title: too long"), en, "Couldn't save."))
      .toBe("title: too long");
  });
});

describe("firstClipTitle", () => {
  it("is the first title that says something", () => {
    expect(firstClipTitle([{ title: "  قالوا PHP ماتت  " }, { title: "b" }])).toBe("قالوا PHP ماتت");
    expect(firstClipTitle([{ title: "   " }, { title: "second" }])).toBe("second");
  });
  it("is null when there is nothing to show", () => {
    expect(firstClipTitle([])).toBeNull();
    expect(firstClipTitle([{ title: "" }])).toBeNull();
  });
});

describe("a promo job", () => {
  const promo = (state: "planned" | "done", pieces: number | null, outputs: number) => ({
    state, clips: [], outputs: Array(outputs).fill(0),
    promo: pieces === null ? null : { pieces: Array(pieces).fill(0) },
  });

  it("is ready for review because of its pieces, not of clips it never has", () => {
    expect(statusKind(promo("planned", 5, 0))).toBe("planned");
    expect(statusKind(promo("planned", 5, 1))).toBe("plannedChanged");
    expect(statusKind(promo("planned", 0, 0))).toBe("plannedEmpty");
    expect(statusKind(promo("planned", null, 0))).toBe("plannedEmpty");
    expect(statusKind(promo("done", 5, 1))).toBe("done");
  });

  it("has failures of its own", () => {
    expect(failureKind("PromoNotReady: piece 3 is not placed")).toBe("promoPlan");
    expect(failureKind("PromoNotReady: the header's label (badge) is empty: it is what says")).toBe("promoPlan");
    expect(failureKind("PromoNotReady: the end card's line (cta) is empty: it is what sends")).toBe("promoPlan");
    expect(failureKind("ThumbnailInvalid: the thumbnail could not be read as a picture")).toBe("thumbnail");
    expect(failureKind("MotionNotAvailable: the motion service is not ready")).toBe("motionDown");
    expect(failureKind("MotionFailed: the render stopped")).toBe("motion");
  });

  it("is never described as a fallback", () => {
    expect(finishNoteKind({ finish_used: "promo", caption_style_used: "" })).toBe("promo");
  });
});
