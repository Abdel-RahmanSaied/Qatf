import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ApiError, clearSetting, detailFrom, downloadClip, getJob, getPromo, getSettings, listJobs,
  changeSchedule, putPromo, renderJob, scheduleClips, syncYouTube, thumbnailUrl, updateSettings, uploadJob, uploadThumbnail,
} from "./client";
import { DEFAULT_OPTIONS } from "./types";
import type { ClipOutput } from "./types";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("detailFrom", () => {
  it("uses a string detail verbatim", () => {
    expect(detailFrom({ detail: "job is running" }, "HTTP 409"))
      .toBe("job is running");
  });

  it("flattens FastAPI 422 detail lists to location: reason", () => {
    const body = {
      detail: [
        { loc: ["body", "min_len"], msg: "min_len must be <= max_len" },
        { loc: ["body", "language"], msg: "string does not match pattern" },
      ],
    };
    expect(detailFrom(body, "HTTP 422")).toBe(
      "body.min_len: min_len must be <= max_len; " +
      "body.language: string does not match pattern",
    );
  });

  it("falls back when the body is not an ErrorResponse", () => {
    expect(detailFrom(null, "HTTP 500")).toBe("HTTP 500");
    expect(detailFrom({ weird: true }, "HTTP 500")).toBe("HTTP 500");
  });
});

describe("request layer", () => {
  it("sends an explicit cancellation with the last confirmed time and handles a 204", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const when = "2031-01-01T15:00:00Z";
    await changeSchedule("channel", "video", when, null);
    expect(fetchMock).toHaveBeenCalledWith("/api/publishing/youtube/schedule", expect.objectContaining({
      method: "PATCH", body: JSON.stringify({
        channel_id: "channel", remote_id: "video", expected_publish_at: when, publish_at: null,
      }),
    }));
  });

  it("keeps sync and batch uploads on the cookie-scoped publishing paths", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(200, { review: 1 }))
      .mockResolvedValueOnce(jsonResponse(202, []));
    vi.stubGlobal("fetch", fetchMock);
    expect(await syncYouTube("channel")).toEqual({ review: 1 });
    await scheduleClips("job/id", []);
    expect(fetchMock).toHaveBeenCalledWith("/api/publishing/youtube/sync",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ channel_id: "channel" }) }));
    expect(fetchMock).toHaveBeenCalledWith("/api/publishing/jobs/job%2Fid/schedule",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ clips: [] }) }));
  });

  it("unwraps { jobs } from GET /jobs and prefixes /api", async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { jobs: [] }));
    vi.stubGlobal("fetch", fetchMock);
    const jobs = await listJobs();
    expect(jobs).toEqual([]);
    expect(fetchMock).toHaveBeenCalledWith("/api/jobs", undefined);
  });

  it("throws ApiError with the server's detail on a non-2xx", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      jsonResponse(404, { detail: "no such job" })));
    const err = await getJob("nope").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(404);
    expect((err as ApiError).message).toBe("no such job");
  });

  it("maps a network failure to ApiError status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    const err = await getJob("x").catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(0);
    expect((err as ApiError).message).toBe("cannot reach the server");
  });

  it("survives a non-JSON error body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      new Response("<html>bad gateway</html>", { status: 502 })));
    const err = await getJob("x").catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(502);
    expect((err as ApiError).message).toBe("HTTP 502");
  });
});

/** A response whose body arrives in pieces, like a real clip download. */
function streamResponse(chunks: Uint8Array[], init?: ResponseInit): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk);
      controller.close();
    },
  });
  return new Response(stream, init);
}

const CLIP: ClipOutput = {
  name: "01-clip.mp4",
  size_bytes: 10,
  url: "/jobs/j1/clips/01-clip.mp4",
};

describe("downloadClip", () => {
  it("reports bytes as they arrive, against the Content-Length total", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(
      [new Uint8Array(4), new Uint8Array(6)],
      { headers: { "Content-Length": "10" } },
    )));
    const seen: Array<[number, number | null]> = [];
    await downloadClip(CLIP, (loaded, total) => seen.push([loaded, total]));
    expect(seen).toEqual([[4, 10], [10, 10]]);
  });

  it("falls back to the recorded size_bytes when Content-Length is absent", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      streamResponse([new Uint8Array(4)])));
    const seen: Array<[number, number | null]> = [];
    await downloadClip(CLIP, (loaded, total) => seen.push([loaded, total]));
    expect(seen).toEqual([[4, 10]]);
  });

  it("reports a null total rather than inventing one when no size is known", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      streamResponse([new Uint8Array(4)])));
    const seen: Array<[number, number | null]> = [];
    await downloadClip({ ...CLIP, size_bytes: 0 },
      (loaded, total) => seen.push([loaded, total]));
    expect(seen).toEqual([[4, null]]);
  });

  it("resolves a blob holding the whole body, in order", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(streamResponse(
      [Uint8Array.from([1, 2]), Uint8Array.from([3, 4, 5])])));
    const blob = await downloadClip(CLIP, () => {});
    expect(blob.size).toBe(5);
    expect([...new Uint8Array(await blob.arrayBuffer())]).toEqual([1, 2, 3, 4, 5]);
  });

  it("prefixes /api on the clip url", async () => {
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([new Uint8Array(1)]));
    vi.stubGlobal("fetch", fetchMock);
    await downloadClip(CLIP, () => {});
    expect(fetchMock.mock.calls[0][0]).toBe("/api/jobs/j1/clips/01-clip.mp4");
  });

  // "Download all" stops a transfer by aborting it. That must reach the caller
  // as an abort, not be reported as the server being unreachable.
  it("lets an abort through instead of calling it a network failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new DOMException("aborted", "AbortError")));
    const err = await downloadClip(CLIP, () => {}, new AbortController().signal)
      .catch((e: unknown) => e);
    expect(err).toBeInstanceOf(DOMException);
    expect((err as DOMException).name).toBe("AbortError");
  });

  it("passes the abort signal to fetch", async () => {
    const fetchMock = vi.fn().mockResolvedValue(streamResponse([new Uint8Array(1)]));
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();
    await downloadClip(CLIP, () => {}, controller.signal);
    expect(fetchMock.mock.calls[0][1]).toEqual({ signal: controller.signal });
  });

  it("throws ApiError with the server's detail on a non-2xx", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      jsonResponse(404, { detail: "no such clip" })));
    const err = await downloadClip(CLIP, () => {}).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(404);
    expect((err as ApiError).message).toBe("no such clip");
  });

  it("maps a network failure to ApiError status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("fetch failed")));
    const err = await downloadClip(CLIP, () => {}).catch((e: unknown) => e);
    expect((err as ApiError).status).toBe(0);
    expect((err as ApiError).message).toBe("cannot reach the server");
  });
});

describe("settings client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends ONLY the changed keys, never the whole form", async () => {
    const seen: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
      seen.push(JSON.parse(String(init.body)));
      return jsonResponse(200, { items: [] });
    }));
    await updateSettings({ llm_model: "anthropic/claude-opus-5" });
    // A page that must send every field to change one silently reverts a field
    // somebody else changed between the read and the write.
    expect(seen[0]).toEqual({ llm_model: "anthropic/claude-opus-5" });
  });

  it("surfaces the server's 403 for a refused base_url rather than guessing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse(403, { detail: "base_url must be a known provider host" })));
    await expect(updateSettings({ llm_base_url: "https://nope.example.com/v1" }))
      .rejects.toThrow(ApiError);
  });

  it("encodes the key when clearing, so a stray slash cannot escape the path", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      return jsonResponse(200, { items: [] });
    }));
    await clearSetting("llm_model");
    expect(urls[0]).toContain("/settings/llm_model");
  });

  it("reads the settings list", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, {
      items: [{ key: "llm_model", value: "m", source: "saved", restart_required: false }],
    })));
    const r = await getSettings();
    expect(r.items[0].source).toBe("saved");
  });
});

describe("renderJob", () => {
  it("sends only the options it was given", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse(202, { id: "a1" }));
    vi.stubGlobal("fetch", fetchMock);
    await renderJob("a1", { finish: "template" });
    await renderJob("a1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/jobs/a1/render");
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"finish":"template"}');
    expect(fetchMock.mock.calls[1][1].body).toBe("{}");
  });
});

describe("the promo calls", () => {
  it("sends the plan whole and asks for it to be cut on words", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse(200, {}));
    vi.stubGlobal("fetch", fetchMock);
    const plan = {
      pieces: [], hook: "h", hook_accent: "", badge: "b", cta: "c", cta_accent: "",
      episode_title: "t", length_label: "",
    };
    await getPromo("a1");
    await putPromo("a1", plan);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/jobs/a1/promo");
    const [url, init] = fetchMock.mock.calls[1];
    expect([url, init.method]).toEqual(["/api/jobs/a1/promo", "PUT"]);
    expect(JSON.parse(init.body)).toEqual({ plan, snap: true });
  });

  /** Just enough of XMLHttpRequest: it answers as soon as it is sent. */
  function fakeXhr(status: number, body: unknown) {
    const seen: { method: string; url: string; form: FormData }[] = [];
    class Fake {
      upload: { onprogress?: (e: unknown) => void } = {};
      status = status;
      responseText = JSON.stringify(body);
      onload?: () => void;
      private at = ["", ""];
      open(method: string, url: string) { this.at = [method, url]; }
      send(form: FormData) {
        seen.push({ method: this.at[0], url: this.at[1], form });
        this.upload.onprogress?.({ lengthComputable: true, loaded: 1, total: 4 });
        this.onload?.();
      }
    }
    vi.stubGlobal("XMLHttpRequest", Fake);
    return seen;
  }

  it("sends the optional SRT with the video in one upload", async () => {
    const seen = fakeXhr(202, { id: "abc" });
    const file = new File(["x"], "talk.mp4");
    const srt = new File(["timed text"], "نص.srt");
    await uploadJob(file, DEFAULT_OPTIONS, vi.fn(), srt);
    await uploadJob(file, DEFAULT_OPTIONS, vi.fn());
    expect([seen[0].method, seen[0].url]).toEqual(["POST", "/api/jobs/upload"]);
    expect(seen[0].form.get("file")).toBe(file);
    expect(seen[0].form.get("srt")).toBe(srt);
    expect(seen[1].form.has("srt")).toBe(false);
  });

  it("uploads a thumbnail in the field the server reads, and reports progress", async () => {
    const seen = fakeXhr(200, { width: 1280, height: 720, size_bytes: 9 });
    const fractions: number[] = [];
    const stored = await uploadThumbnail("a1", new File(["x"], "t.png"), (f) => fractions.push(f));
    expect(stored.width).toBe(1280);
    expect([seen[0].method, seen[0].url]).toEqual(["PUT", "/api/jobs/a1/thumbnail"]);
    expect((seen[0].form.get("file") as File).name).toBe("t.png");
    expect(fractions).toEqual([0.25]);
    expect(thumbnailUrl("a1")).toBe("/api/jobs/a1/thumbnail");
  });

  it("gives the server's reason when a thumbnail is refused", async () => {
    fakeXhr(415, { detail: "the thumbnail could not be read as a picture" });
    await expect(uploadThumbnail("a1", new File(["x"], "t.png")))
      .rejects.toThrow("the thumbnail could not be read as a picture");
  });
});
