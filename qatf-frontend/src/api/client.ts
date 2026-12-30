import type {
  ClipModel,
  ClipOutput,
  Health,
  JobOptions,
  JobResponse,
  JobState,
  PromoPlanIn,
  PromoPlanModel,
  SettingsResponse,
  SuggestResponse,
  ThumbnailModel,
  TranscriptResponse,
  WordModel,
  YouTubeConnection,
  PublishRequest,
  PublicationReceipt,
} from "./types";

const API_BASE = "/api";

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
  }
}

/** Normalise any error body to one string. Handles ErrorResponse ({detail: str})
 * and FastAPI 422s ({detail: [{loc, msg}, ...]}); anything else -> fallback. */
export function detailFrom(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const parts = detail.map((item: unknown) => {
        if (item && typeof item === "object") {
          const { loc, msg } = item as { loc?: unknown; msg?: unknown };
          const where = Array.isArray(loc) ? loc.join(".") : "";
          const reason = typeof msg === "string" ? msg : JSON.stringify(item);
          return where ? `${where}: ${reason}` : reason;
        }
        return String(item);
      });
      if (parts.length) return parts.join("; ");
    }
  }
  return fallback;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(API_BASE + path, init);
  } catch {
    throw new ApiError(0, "cannot reach the server");
  }
  const text = await res.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null; // non-JSON body (proxy error page); fall back to status
    }
  }
  if (!res.ok) throw new ApiError(res.status, detailFrom(body, `HTTP ${res.status}`));
  return body as T;
}

function jsonInit(method: string, payload: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}

export function health(): Promise<Health> {
  return request<Health>("/healthz");
}

export type CalendarEntry = PublicationReceipt & { job_id: string; calendar_at: string; title: string };
export const publicationCalendar = () => request<CalendarEntry[]>("/publishing/calendar");
export const syncYouTube = (channel_id: string) =>
  request<{ review: number }>("/publishing/youtube/sync", jsonInit("POST", { channel_id }));
export const changeSchedule = (
  channel_id: string, remote_id: string, expected_publish_at: string | null, publish_at: string | null,
) => request<void>("/publishing/youtube/schedule",
  jsonInit("PATCH", { channel_id, remote_id, expected_publish_at, publish_at }));
export const scheduleClips = (id: string, clips: PublishRequest[]) =>
  request<PublicationReceipt[]>(`/publishing/jobs/${encodeURIComponent(id)}/schedule`,
    jsonInit("POST", { clips }));
export const youtubeConnection = () => request<YouTubeConnection>("/publishing/youtube");
export const startYouTube = () =>
  request<{ url: string }>("/publishing/youtube/connect", { method: "POST" });
export const finishYouTube = (code: string, state: string) =>
  request("/publishing/youtube/callback", jsonInit("POST", { code, state }));
export const disconnectYouTube = () =>
  request<{ revoked: boolean }>("/publishing/youtube", { method: "DELETE" });
export const publications = (id: string) =>
  request<PublicationReceipt[]>(`/publishing/jobs/${encodeURIComponent(id)}`);
export const publish = (id: string, post: PublishRequest) =>
  request<PublicationReceipt>(`/publishing/jobs/${encodeURIComponent(id)}`, jsonInit("POST", post));

export async function listJobs(state?: JobState): Promise<JobResponse[]> {
  const query = state ? `?state=${state}` : "";
  const { jobs } = await request<{ jobs: JobResponse[] }>(`/jobs${query}`);
  return jobs;
}

export function getJob(id: string): Promise<JobResponse> {
  return request<JobResponse>(`/jobs/${id}`);
}

export function createJobFromPath(path: string, options: JobOptions): Promise<JobResponse> {
  return request<JobResponse>("/jobs", jsonInit("POST", { path, ...options }));
}

export function createJobFromUrl(url: string, options: JobOptions): Promise<JobResponse> {
  return request<JobResponse>("/jobs/url", jsonInit("POST", { url, ...options }));
}

/** Multipart upload via XHR — fetch still has no upload-progress events. */
function sendForm<T>(
  method: string, path: string, form: FormData, onProgress?: (frac: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, API_BASE + path);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        body = null;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as T);
      } else {
        reject(new ApiError(xhr.status, detailFrom(body, `HTTP ${xhr.status}`)));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "cannot reach the server"));
    xhr.send(form);
  });
}

export function uploadJob(
  file: File,
  options: JobOptions,
  onProgress: (frac: number) => void,
  srt?: File | null,
): Promise<JobResponse> {
  const form = new FormData();
  form.append("file", file);
  if (srt) form.append("srt", srt);
  form.append("options", JSON.stringify(options));
  return sendForm<JobResponse>("POST", "/jobs/upload", form, onProgress);
}

export function cancelJob(id: string): Promise<JobResponse> {
  return request<JobResponse>(`/jobs/${id}/cancel`, { method: "POST" });
}

export function deleteJob(id: string): Promise<void> {
  return request<void>(`/jobs/${id}`, { method: "DELETE" });
}

export interface EditProposal {
  title: string;
  title_accent: string | null;
  emphasis: string[];
  zoom: NonNullable<ClipModel["zoom"]>;
  note: string;
  filtered: number;
}

export function suggestEdit(id: string, clip: ClipModel, language: string,
                            instruction: string, review = false) {
  return request<EditProposal>(`/jobs/${id}/editor`,
    jsonInit("POST", { clip, language, instruction, review }));
}

export function getTranscript(id: string): Promise<TranscriptResponse> {
  return request<TranscriptResponse>(`/jobs/${id}/transcript`);
}

export function putTranscript(id: string, words: WordModel[]): Promise<TranscriptResponse> {
  return request<TranscriptResponse>(`/jobs/${id}/transcript`, jsonInit("PUT", { words }));
}

/** snap is ALWAYS true — a typed second is a semantic guess, and the core
 * invariant says acoustic boundaries come from Whisper. No UI toggle. */
export function putPlan(id: string, clips: ClipModel[]): Promise<ClipModel[]> {
  return request<ClipModel[]>(`/jobs/${id}/plan`, jsonInit("PUT", { clips, snap: true }));
}

export function getPromo(id: string): Promise<PromoPlanModel> {
  return request<PromoPlanModel>(`/jobs/${id}/promo`);
}

/** The plan is replaced whole, and the answer is where the cuts really landed.
 * `snap` stays true everywhere in the UI, for the reason `putPlan` gives. */
export function putPromo(id: string, plan: PromoPlanIn, snap = true): Promise<PromoPlanModel> {
  return request<PromoPlanModel>(`/jobs/${id}/promo`, jsonInit("PUT", { plan, snap }));
}

export function uploadThumbnail(
  id: string, file: File, onProgress?: (frac: number) => void,
): Promise<ThumbnailModel> {
  const form = new FormData();
  form.append("file", file);
  return sendForm<ThumbnailModel>("PUT", `/jobs/${id}/thumbnail`, form, onProgress);
}

/** The address never changes, so an `<img>` already on the page needs a changing
 * query after an upload. */
export function thumbnailUrl(id: string): string {
  return `${API_BASE}/jobs/${id}/thumbnail`;
}

/** `changes` holds only the options to change; the server keeps the job's own
 * value for every other one. `{}` makes the clips again exactly as before. */
export function renderJob(id: string, changes: Partial<JobOptions> = {}): Promise<JobResponse> {
  return request<JobResponse>(`/jobs/${id}/render`, jsonInit("POST", changes));
}

/** ClipOutput.url is API-root-relative; the browser needs the /api prefix. */
export function clipUrl(output: ClipOutput): string {
  return API_BASE + output.url;
}

/** Stream a clip into memory, reporting bytes as they land.
 *
 * The mirror of `uploadJob`, and it needs the OPPOSITE mechanism. That function
 * drops to XHR because fetch has no upload-progress events; fetch does expose
 * the download side, as a ReadableStream on `res.body`, so there is no reason
 * to reach for XHR here.
 *
 * `total` is null when nothing knows the size, and callers must then render
 * bytes WITHOUT a percentage rather than invent a denominator — the same rule
 * the harvest strip follows in refusing to assume a source duration. A bar that
 * guesses its own total is the UI lying about the one thing it exists to report.
 *
 * The whole clip is buffered before it is handed back. A clip is bounded by
 * `--max-len`, so this is tens of MB; the streaming alternative
 * (`showSaveFilePicker`) is Chromium-only and not worth the split path.
 */
export async function downloadClip(
  output: ClipOutput,
  onProgress: (loaded: number, total: number | null) => void,
  signal?: AbortSignal,
): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(clipUrl(output), { signal });
  } catch (exc) {
    // A deliberate stop is not "cannot reach the server": let the caller see
    // the AbortError for what it is.
    if (exc instanceof DOMException && exc.name === "AbortError") throw exc;
    throw new ApiError(0, "cannot reach the server");
  }
  if (!res.ok) {
    const text = await res.text();
    let body: unknown = null;
    try {
      body = JSON.parse(text);
    } catch {
      body = null; // non-JSON body (proxy error page); fall back to status
    }
    throw new ApiError(res.status, detailFrom(body, `HTTP ${res.status}`));
  }

  // Content-Length is what is actually coming over THIS wire, so it wins over
  // the recorded size, which was read when the job record was last fetched.
  // `.get` returns null when absent and Number(null) is 0, so both fall through.
  const declared = Number(res.headers.get("Content-Length"));
  const total = declared > 0 ? declared
    : output.size_bytes > 0 ? output.size_bytes
    : null;

  const reader = res.body?.getReader();
  if (!reader) return res.blob(); // no stream to meter; the file still arrives

  const chunks: Uint8Array[] = [];
  let loaded = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    loaded += value.length;
    onProgress(loaded, total);
  }
  return new Blob(chunks, { type: res.headers.get("Content-Type") ?? "" });
}

// ---- server settings ------------------------------------------------------

export function getSettings(): Promise<SettingsResponse> {
  return request<SettingsResponse>("/settings");
}

/** Partial update — send ONLY what changed.
 *
 * Sending the whole form would revert any field somebody else altered between
 * the read and the write, which is why the endpoint is partial rather than a
 * wholesale replace. */
export function updateSettings(patch: Record<string, unknown>): Promise<SettingsResponse> {
  return request<SettingsResponse>("/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

/** Drop a saved override so the QATF_* variable takes over again.
 *
 * Not the same as saving "": an absent row means "not overridden", an empty
 * string means "explicitly blank, use the preset default". */
export function clearSetting(key: string): Promise<SettingsResponse> {
  return request<SettingsResponse>(`/settings/${encodeURIComponent(key)}`, {
    method: "DELETE",
  });
}

/** Ask the model which words look misheard.
 *
 * Read-only: it returns candidates and writes nothing. Applying them is a
 * normal `putTranscript`, so the server's word-count and timing contract is
 * enforced in exactly one place either way.
 *
 * Synchronous and slow by API standards — seconds to half a minute — because it
 * is one model call. The caller shows a spinner rather than polling. */
export function suggestCorrections(
  id: string, terms: string[],
): Promise<SuggestResponse> {
  return request<SuggestResponse>(`/jobs/${id}/transcript/suggest`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ terms }),
  });
}
